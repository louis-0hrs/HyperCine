// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Active-device selection probe. Every enumerated CUDA device is selected with
// cudaSetDevice and matched against the runtime's own PCI bus ID and UUID, not
// just its name or compute capability. Each selected device also runs a real
// transform whose output is compared against the CPU reference. With two or
// more devices, their identities must be distinct and their outputs identical.
// A single-device host reports a named skip (exit 77); --require-two-devices
// turns that boundary into a failure.

#include "hypercine/phase2a_gpu.h"
#include "hypercine/wavelet.h"

#include <cuda_runtime.h>

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

// Public C ABI checks: the original HyperCineCUDADeviceInfo layout is
// unchanged (6 fields, 288 bytes on LP64) and the extended record appends the
// new identity fields after it rather than growing the old struct in place.
static_assert(offsetof(HyperCineCUDADeviceInfo, device_name) == 0,
              "device_name moved from the start of the original struct");
static_assert(offsetof(HyperCineCUDADeviceInfo, major) == sizeof(((HyperCineCUDADeviceInfo*)0)->device_name),
              "major moved out of the original layout");
static_assert(offsetof(HyperCineCUDADeviceInfo, minor) == offsetof(HyperCineCUDADeviceInfo, major) + sizeof(int),
              "minor moved out of the original layout");
static_assert(offsetof(HyperCineCUDADeviceInfo, multiprocessor_count) == offsetof(HyperCineCUDADeviceInfo, minor) + sizeof(int),
              "multiprocessor_count moved out of the original layout");
static_assert(offsetof(HyperCineCUDADeviceInfo, total_global_mem) > offsetof(HyperCineCUDADeviceInfo, multiprocessor_count),
              "total_global_mem moved out of the original layout");
static_assert(offsetof(HyperCineCUDADeviceInfo, cuda_driver_version) == offsetof(HyperCineCUDADeviceInfo, total_global_mem) + sizeof(size_t),
              "cuda_driver_version moved out of the original layout");
static_assert(offsetof(HyperCineCUDADeviceInfo, cuda_runtime_version) == offsetof(HyperCineCUDADeviceInfo, cuda_driver_version) + sizeof(int),
              "cuda_runtime_version moved out of the original layout");
static_assert(sizeof(HyperCineCUDADeviceInfo) == offsetof(HyperCineCUDADeviceInfo, cuda_runtime_version) + sizeof(int),
              "original struct has unexpected trailing padding");
static_assert(offsetof(HyperCineCUDADeviceInfoEx, base) == 0,
              "extended record does not start with the original struct");
static_assert(offsetof(HyperCineCUDADeviceInfoEx, pci_bus_id) == sizeof(HyperCineCUDADeviceInfo),
              "pci_bus_id is not appended after the original struct");
static_assert(offsetof(HyperCineCUDADeviceInfoEx, uuid) ==
                  offsetof(HyperCineCUDADeviceInfoEx, pci_bus_id) + sizeof(((HyperCineCUDADeviceInfoEx*)0)->pci_bus_id),
              "uuid is not appended after pci_bus_id");
static_assert(sizeof(HyperCineCUDADeviceInfoEx) ==
                  sizeof(HyperCineCUDADeviceInfo) + 32 + 16,
              "extended record has unexpected padding or fields");
#if UINTPTR_MAX == 0xffffffffffffffffULL
static_assert(sizeof(HyperCineCUDADeviceInfo) == 288,
              "LP64 baseline HyperCineCUDADeviceInfo size changed from 288");
static_assert(sizeof(HyperCineCUDADeviceInfoEx) == 336,
              "LP64 HyperCineCUDADeviceInfoEx size is not 336");
#endif

namespace {

uint64_t Fnv1a64(const void* data, size_t bytes) {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    uint64_t hash = 1469598103934665603ull;
    for (size_t i = 0; i < bytes; ++i) {
        hash ^= p[i];
        hash *= 1099511628211ull;
    }
    return hash;
}

bool Check(bool ok, const std::string& message) {
    if (!ok) std::cerr << "FAIL: " << message << "\n";
    return ok;
}

bool CheckOldDeviceInfoGuardBytes(int dev) {
    constexpr size_t kGuardBytes = 64;
    constexpr unsigned char kCanary = 0xA5;
    alignas(HyperCineCUDADeviceInfo)
        unsigned char storage[kGuardBytes + sizeof(HyperCineCUDADeviceInfo) + kGuardBytes];
    std::memset(storage, kCanary, sizeof(storage));
    HyperCineCUDADeviceInfo* info =
        reinterpret_cast<HyperCineCUDADeviceInfo*>(storage + kGuardBytes);
    const HyperCineStatus st = HyperCine_GetCUDADeviceInfo(info);
    if (!Check(st == HYPERCINE_STATUS_SUCCESS,
               "HyperCine_GetCUDADeviceInfo failed inside guard buffer on device " +
                   std::to_string(dev))) {
        return false;
    }
    for (size_t i = 0; i < kGuardBytes; ++i) {
        if (!Check(storage[i] == kCanary,
                   "HyperCine_GetCUDADeviceInfo wrote before the original struct on device " +
                       std::to_string(dev) + " at byte " + std::to_string(i))) {
            return false;
        }
        const size_t back = kGuardBytes + sizeof(HyperCineCUDADeviceInfo) + i;
        if (!Check(storage[back] == kCanary,
                   "HyperCine_GetCUDADeviceInfo wrote past sizeof(original struct) on device " +
                       std::to_string(dev) + " at offset " + std::to_string(i))) {
            return false;
        }
    }
    return true;
}

bool RunDevice(int dev, uint64_t* result_hash, std::string* identity) {
    cudaError_t err = cudaSetDevice(dev);
    if (!Check(err == cudaSuccess, "cudaSetDevice(" + std::to_string(dev) + ") failed: " +
                                       cudaGetErrorString(err))) {
        (void)cudaGetLastError();
        return false;
    }
    int active = -1;
    if (!Check(cudaGetDevice(&active) == cudaSuccess && active == dev,
               "active CUDA device is not " + std::to_string(dev))) {
        (void)cudaGetLastError();
        return false;
    }

    cudaDeviceProp prop{};
    if (!Check(cudaGetDeviceProperties(&prop, dev) == cudaSuccess,
               "cudaGetDeviceProperties(" + std::to_string(dev) + ") failed")) {
        (void)cudaGetLastError();
        return false;
    }
    char pci[64] = {};
    if (!Check(cudaDeviceGetPCIBusId(pci, static_cast<int>(sizeof(pci)), dev) == cudaSuccess,
               "cudaDeviceGetPCIBusId(" + std::to_string(dev) + ") failed")) {
        (void)cudaGetLastError();
        return false;
    }

    HyperCineCUDADeviceInfo info{};
    HyperCineCUDADeviceInfoEx info_ex{};
    if (!Check(HyperCine_GetCUDADeviceInfo(&info) == HYPERCINE_STATUS_SUCCESS,
               "HyperCine_GetCUDADeviceInfo failed for device " + std::to_string(dev)) ||
        !Check(HyperCine_GetCUDADeviceInfoEx(&info_ex) == HYPERCINE_STATUS_SUCCESS,
               "HyperCine_GetCUDADeviceInfoEx failed for device " + std::to_string(dev)) ||
        !Check(std::memcmp(&info, &info_ex.base, sizeof(info)) == 0,
               "extended base differs from original device info on device " +
                   std::to_string(dev))) {
        return false;
    }
    if (!Check(std::string(info_ex.base.device_name) == std::string(prop.name),
               "device name mismatch on device " + std::to_string(dev)) ||
        !Check(info_ex.base.major == prop.major && info_ex.base.minor == prop.minor,
               "compute capability mismatch on device " + std::to_string(dev)) ||
        !Check(info_ex.base.multiprocessor_count == prop.multiProcessorCount,
               "multiprocessor count mismatch on device " + std::to_string(dev)) ||
        !Check(info_ex.base.total_global_mem == prop.totalGlobalMem,
               "global memory mismatch on device " + std::to_string(dev)) ||
        !Check(std::string(info_ex.pci_bus_id) == std::string(pci),
               "PCI bus ID mismatch on device " + std::to_string(dev)) ||
        !Check(std::memcmp(info_ex.uuid, prop.uuid.bytes, sizeof(info_ex.uuid)) == 0,
               "UUID mismatch on device " + std::to_string(dev))) {
        return false;
    }
    if (!CheckOldDeviceInfoGuardBytes(dev)) return false;

    HyperCineDeviceLink link{};
    if (!Check(HyperCine_QueryDeviceLink(&link) == 0,
               "HyperCine_QueryDeviceLink failed for device " + std::to_string(dev)) ||
        !Check(link.pci_bus == prop.pciBusID && link.pci_device == prop.pciDeviceID,
               "QueryDeviceLink PCI identity mismatch on device " + std::to_string(dev)) ||
        !Check(link.sm_count == prop.multiProcessorCount &&
                   link.compute_major == prop.major && link.compute_minor == prop.minor &&
                   std::string(link.name) == std::string(prop.name),
               "QueryDeviceLink device facts mismatch on device " + std::to_string(dev))) {
        return false;
    }

    const int width = 64;
    const int height = 64;
    const int half_w = width / 2;
    const int half_h = height / 2;
    std::vector<int16_t> src(static_cast<size_t>(width) * height);
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            src[static_cast<size_t>(y) * width + x] =
                static_cast<int16_t>(((x * 3 + y * 5) % 251 - 125) * 53);
        }
    }
    std::vector<int16_t> ref_ll(static_cast<size_t>(half_w) * half_h);
    std::vector<int16_t> ref_lh(ref_ll.size());
    std::vector<int16_t> ref_hl(ref_ll.size());
    std::vector<int16_t> ref_hh(ref_ll.size());
    if (!Check(HyperCine_ForwardSpatial2D_CPU(
                   src.data(), width, height, width,
                   ref_ll.data(), half_w, ref_lh.data(), half_w,
                   ref_hl.data(), half_w, ref_hh.data(), half_w) == HYPERCINE_STATUS_SUCCESS,
               "CPU reference failed on device " + std::to_string(dev))) {
        return false;
    }
    // Deterministic pattern guaranteed to differ from every CPU band. Every
    // backend call is preceded by uploading it, so a backend that performs no
    // writes (optimized inheriting the reference outputs) cannot pass.
    std::vector<int16_t> poison_ll(ref_ll.size()), poison_lh(ref_lh.size()),
                         poison_hl(ref_hl.size()), poison_hh(ref_hh.size());
    for (size_t i = 0; i < ref_ll.size(); ++i) {
        poison_ll[i] = static_cast<int16_t>(ref_ll[i] ^ int16_t{0x5A5A});
        poison_lh[i] = static_cast<int16_t>(ref_lh[i] ^ int16_t{0x3C3C});
        poison_hl[i] = static_cast<int16_t>(ref_hl[i] ^ int16_t{0x7E7E});
        poison_hh[i] = static_cast<int16_t>(ref_hh[i] ^ int16_t{0x1111});
    }
    if (!Check(poison_ll != ref_ll && poison_lh != ref_lh &&
                   poison_hl != ref_hl && poison_hh != ref_hh,
               "no-write control poison matches a CPU band on device " +
                   std::to_string(dev))) {
        return false;
    }

    int16_t *d_src = nullptr, *d_ll = nullptr, *d_lh = nullptr, *d_hl = nullptr, *d_hh = nullptr;
    auto cleanup = [&]() {
        if (d_src) cudaFree(d_src);
        if (d_ll) cudaFree(d_ll);
        if (d_lh) cudaFree(d_lh);
        if (d_hl) cudaFree(d_hl);
        if (d_hh) cudaFree(d_hh);
    };
    if (cudaMalloc(&d_src, src.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_ll, ref_ll.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_lh, ref_lh.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_hl, ref_hl.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_hh, ref_hh.size() * sizeof(int16_t)) != cudaSuccess) {
        (void)cudaGetLastError();
        cleanup();
        return Check(false, "device buffers allocation failed on device " + std::to_string(dev));
    }
    if (cudaMemcpy(d_src, src.data(), src.size() * sizeof(int16_t), cudaMemcpyHostToDevice) != cudaSuccess) {
        (void)cudaGetLastError();
        cleanup();
        return Check(false, "device copy failed on device " + std::to_string(dev));
    }
    auto upload_poison = [&]() {
        return cudaMemcpy(d_ll, poison_ll.data(), poison_ll.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess &&
               cudaMemcpy(d_lh, poison_lh.data(), poison_lh.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess &&
               cudaMemcpy(d_hl, poison_hl.data(), poison_hl.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess &&
               cudaMemcpy(d_hh, poison_hh.data(), poison_hh.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess;
    };
    auto hash_bands = [](const std::vector<int16_t>& ll, const std::vector<int16_t>& lh,
                         const std::vector<int16_t>& hl, const std::vector<int16_t>& hh) {
        std::vector<int16_t> combined;
        combined.reserve(ll.size() + lh.size() + hl.size() + hh.size());
        combined.insert(combined.end(), ll.begin(), ll.end());
        combined.insert(combined.end(), lh.begin(), lh.end());
        combined.insert(combined.end(), hl.begin(), hl.end());
        combined.insert(combined.end(), hh.begin(), hh.end());
        return Fnv1a64(combined.data(), combined.size() * sizeof(int16_t));
    };

    const HyperCineTransformBackend backends[] = {
        HYPERCINE_BACKEND_CUDA_REFERENCE,
        HYPERCINE_BACKEND_CUDA_OPTIMIZED
    };
    const char* backend_names[] = {"CUDA_REFERENCE", "CUDA_OPTIMIZED"};
    bool ok = true;
    uint64_t first_backend_hash = 0;
    for (int b = 0; b < 2 && ok; ++b) {
        if (!upload_poison()) {
            ok = Check(false, "poison fill failed on device " + std::to_string(dev));
            break;
        }
        HyperCineStatus status = HyperCine_ForwardSpatial2D_CUDA(
            backends[b], d_src, width, height, width,
            d_ll, half_w, d_lh, half_w, d_hl, half_w, d_hh, half_w, nullptr);
        if (status != HYPERCINE_STATUS_SUCCESS) {
            ok = Check(false, std::string(backend_names[b]) + " failed on device " +
                                 std::to_string(dev));
            break;
        }
        if (cudaDeviceSynchronize() != cudaSuccess) {
            ok = Check(false, std::string(backend_names[b]) + " sync failed on device " +
                                 std::to_string(dev));
            break;
        }
        std::vector<int16_t> ll(ref_ll.size()), lh(ref_lh.size()),
                             hl(ref_hl.size()), hh(ref_hh.size());
        if (cudaMemcpy(ll.data(), d_ll, ll.size() * sizeof(int16_t), cudaMemcpyDeviceToHost) != cudaSuccess ||
            cudaMemcpy(lh.data(), d_lh, lh.size() * sizeof(int16_t), cudaMemcpyDeviceToHost) != cudaSuccess ||
            cudaMemcpy(hl.data(), d_hl, hl.size() * sizeof(int16_t), cudaMemcpyDeviceToHost) != cudaSuccess ||
            cudaMemcpy(hh.data(), d_hh, hh.size() * sizeof(int16_t), cudaMemcpyDeviceToHost) != cudaSuccess) {
            ok = Check(false, "readback failed on device " + std::to_string(dev));
            break;
        }
        ok = Check(ll == ref_ll && lh == ref_lh && hl == ref_hl && hh == ref_hh,
                   std::string(backend_names[b]) + " bit-exact mismatch on device " +
                       std::to_string(dev));
        if (ok) {
            const uint64_t actual_hash = hash_bands(ll, lh, hl, hh);
            if (b == 0) {
                first_backend_hash = actual_hash;
            } else {
                ok = Check(actual_hash == first_backend_hash,
                           "backend readback digest mismatch on device " +
                               std::to_string(dev));
            }
            *result_hash = actual_hash;
        }
    }
    if (ok) {
        // result_hash was computed from the actual backend readbacks above.
        *identity = std::string(pci) + ":" +
                    std::to_string(static_cast<unsigned>(prop.uuid.bytes[0])) + "-" +
                    std::to_string(static_cast<unsigned>(prop.uuid.bytes[1]));
        std::cout << "[+] Selected CUDA device " << dev << ": " << prop.name
                  << " PCI=" << pci << " SM=" << prop.multiProcessorCount
                  << " CC=" << prop.major << "." << prop.minor
                  << " output_hash=0x" << std::hex << *result_hash << std::dec << "\n";
    }
    cleanup();
    return ok;
}

}  // namespace

int main(int argc, char** argv) {
    bool require_two = false;
    for (int i = 1; i < argc; ++i) {
        if (std::string(argv[i]) == "--require-two-devices") require_two = true;
    }
    if (!Check(HyperCine_GetCUDADeviceInfoEx(nullptr) == HYPERCINE_STATUS_INVALID_ARGUMENT,
               "HyperCine_GetCUDADeviceInfoEx(nullptr) did not return INVALID_ARGUMENT")) {
        return 1;
    }
    if (!HyperCine_IsCUDAAvailable()) {
        std::cerr << "FAIL: CUDA is not available\n";
        return 1;
    }
    int dev_count = 0;
    if (cudaGetDeviceCount(&dev_count) != cudaSuccess || dev_count <= 0) {
        (void)cudaGetLastError();
        std::cerr << "FAIL: no CUDA devices reported\n";
        return 1;
    }
    int saved_device = -1;
    if (!Check(cudaGetDevice(&saved_device) == cudaSuccess, "cudaGetDevice failed")) {
        (void)cudaGetLastError();
        return 1;
    }

    std::vector<std::string> identities;
    std::vector<uint64_t> hashes;
    int selected = 0;
    for (int dev = 0; dev < dev_count; ++dev) {
        uint64_t hash = 0;
        std::string identity;
        if (!RunDevice(dev, &hash, &identity)) {
            (void)cudaSetDevice(saved_device);
            std::cerr << "CUDA_DEVICE_SELECTION selected=" << selected
                      << " total=" << dev_count << " failed_device=" << dev << "\n";
            return 1;
        }
        identities.push_back(identity);
        hashes.push_back(hash);
        ++selected;
    }
    if (cudaSetDevice(saved_device) != cudaSuccess) {
        (void)cudaGetLastError();
        std::cerr << "FAIL: could not restore the caller's CUDA device\n";
        return 1;
    }
    int restored = -1;
    if (!Check(cudaGetDevice(&restored) == cudaSuccess && restored == saved_device,
               "caller's CUDA device was not restored")) {
        (void)cudaGetLastError();
        return 1;
    }

    bool distinct = true;
    for (int i = 0; i < selected; ++i) {
        for (int j = i + 1; j < selected; ++j) {
            if (identities[i] == identities[j] || hashes[i] != hashes[j]) {
                distinct = false;
            }
        }
    }
    if (!Check(distinct, "selected devices did not have distinct identities or matching outputs")) {
        return 1;
    }
    std::cout << "CUDA_DEVICE_SELECTION selected=" << selected
              << " total=" << dev_count
              << " distinct_identities=" << (distinct ? "yes" : "no") << "\n";
    if (dev_count < 2) {
        std::cout << "TWO_GPU_SELECTION: SKIP (named) total_devices=" << dev_count
                  << " selected_devices=" << selected
                  << "; only one physical CUDA device is exposed, so selecting a second "
                     "device is not natively exercised (no MIG instance or duplicate "
                     "CUDA_VISIBLE_DEVICES device on this host).\n";
        if (require_two) {
            std::cerr << "FAIL: --require-two-devices requires at least two distinct CUDA devices\n";
            return 1;
        }
        return 77;
    }
    std::cout << "TWO_GPU_SELECTION: RAN selected=" << selected
              << " distinct_identities=yes\n";
    return 0;
}
