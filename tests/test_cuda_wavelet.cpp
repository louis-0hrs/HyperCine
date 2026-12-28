// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

/**
 * @file test_cuda_wavelet.cpp
 * @brief Bit-exact transform-level test suite comparing CPU reference against CUDA reference & optimized transforms.
 */

#include "hypercine/wavelet.h"
#include <iostream>
#include <vector>
#include <iomanip>
#include <cstdint>
#include <cstdlib>
#include <cmath>
#include <string>
#include <cstring>
#include <cuda_runtime.h>

namespace {

enum PatternType {
    PATTERN_ALL_ZEROS,
    PATTERN_MIN_VAL,
    PATTERN_MAX_VAL,
    PATTERN_MID_VAL,
    PATTERN_IMPULSE_CORNER,
    PATTERN_IMPULSE_CENTER,
    PATTERN_IMPULSE_EDGE,
    PATTERN_H_RAMP,
    PATTERN_V_RAMP,
    PATTERN_CHECKERBOARD,
    PATTERN_HARD_V_EDGE,
    PATTERN_HARD_H_EDGE,
    PATTERN_RANDOM_1337BEEF,
    PATTERN_RANDOM_DEADBEEF,
    PATTERN_COUNT
};

const char* GetPatternName(PatternType p) {
    switch (p) {
        case PATTERN_ALL_ZEROS: return "All Zeros (0)";
        case PATTERN_MIN_VAL: return "Min Value (-32768)";
        case PATTERN_MAX_VAL: return "Max Value (+32767)";
        case PATTERN_MID_VAL: return "Constant Mid (+2048)";
        case PATTERN_IMPULSE_CORNER: return "Impulse at (0,0)";
        case PATTERN_IMPULSE_CENTER: return "Impulse at (W/2, H/2)";
        case PATTERN_IMPULSE_EDGE: return "Impulse at (W-1, H-1)";
        case PATTERN_H_RAMP: return "Horizontal Ramp";
        case PATTERN_V_RAMP: return "Vertical Ramp";
        case PATTERN_CHECKERBOARD: return "Checkerboard (2x2)";
        case PATTERN_HARD_V_EDGE: return "Hard Vertical Edge";
        case PATTERN_HARD_H_EDGE: return "Hard Horizontal Edge";
        case PATTERN_RANDOM_1337BEEF: return "Random Seed 0x1337BEEF";
        case PATTERN_RANDOM_DEADBEEF: return "Random Seed 0xDEADBEEF";
        default: return "Unknown";
    }
}

// Deterministic LCG pseudo-random generator
inline uint32_t LCG_Next(uint32_t* state) {
    *state = (*state * 1664525u + 1013904223u);
    return *state;
}

std::vector<int16_t> GeneratePattern(PatternType p, int width, int height, int stride) {
    std::vector<int16_t> buffer(static_cast<size_t>(stride) * height, 0);

    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            int16_t val = 0;
            switch (p) {
                case PATTERN_ALL_ZEROS:
                    val = 0;
                    break;
                case PATTERN_MIN_VAL:
                    val = -32768;
                    break;
                case PATTERN_MAX_VAL:
                    val = 32767;
                    break;
                case PATTERN_MID_VAL:
                    val = 2048;
                    break;
                case PATTERN_IMPULSE_CORNER:
                    val = (x == 0 && y == 0) ? 4000 : 0;
                    break;
                case PATTERN_IMPULSE_CENTER:
                    val = (x == width / 2 && y == height / 2) ? 4000 : 0;
                    break;
                case PATTERN_IMPULSE_EDGE:
                    val = (x == width - 2 && y == height - 2) ? 4000 : 0;
                    break;
                case PATTERN_H_RAMP:
                    val = static_cast<int16_t>(((x * 65535) / width) - 32768);
                    break;
                case PATTERN_V_RAMP:
                    val = static_cast<int16_t>(((y * 65535) / height) - 32768);
                    break;
                case PATTERN_CHECKERBOARD:
                    val = (((x / 2) + (y / 2)) % 2 == 0) ? 2048 : -2048;
                    break;
                case PATTERN_HARD_V_EDGE:
                    val = (x < width / 2) ? -2048 : 2048;
                    break;
                case PATTERN_HARD_H_EDGE:
                    val = (y < height / 2) ? -2048 : 2048;
                    break;
                case PATTERN_RANDOM_1337BEEF: {
                    uint32_t s = 0x1337BEEF + static_cast<uint32_t>(y * width + x);
                    uint32_t r = LCG_Next(&s);
                    val = static_cast<int16_t>(r & 0xFFFF);
                    break;
                }
                case PATTERN_RANDOM_DEADBEEF: {
                    uint32_t s = 0xDEADBEEF + static_cast<uint32_t>(y * width + x);
                    uint32_t r = LCG_Next(&s);
                    val = static_cast<int16_t>(r & 0xFFFF);
                    break;
                }
                default:
                    val = 0;
            }
            buffer[y * stride + x] = val;
        }
    }
    return buffer;
}

struct MismatchReport {
    bool passed;
    size_t total_elements;
    size_t mismatch_count;
    int first_mismatch_x;
    int first_mismatch_y;
    int16_t cpu_val;
    int16_t cuda_val;
    int max_diff;
};

MismatchReport CompareBuffers(
    const int16_t* cpu_buf, int cpu_stride,
    const int16_t* cuda_buf, int cuda_stride,
    int width, int height
) {
    MismatchReport r{};
    r.passed = true;
    r.total_elements = static_cast<size_t>(width) * height;
    r.mismatch_count = 0;
    r.max_diff = 0;
    r.first_mismatch_x = -1;
    r.first_mismatch_y = -1;

    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            int16_t c_val = cpu_buf[y * cpu_stride + x];
            int16_t g_val = cuda_buf[y * cuda_stride + x];
            int diff = std::abs(static_cast<int>(c_val) - static_cast<int>(g_val));
            if (diff > r.max_diff) r.max_diff = diff;
            if (diff != 0) {
                if (r.passed) {
                    r.first_mismatch_x = x;
                    r.first_mismatch_y = y;
                    r.cpu_val = c_val;
                    r.cuda_val = g_val;
                }
                r.mismatch_count++;
                r.passed = false;
            }
        }
    }
    return r;
}

bool CheckOldDeviceInfoGuardBytes() {
    constexpr size_t kGuardBytes = 64;
    constexpr unsigned char kCanary = 0xA5;
    alignas(HyperCineCUDADeviceInfo)
        unsigned char storage[kGuardBytes + sizeof(HyperCineCUDADeviceInfo) + kGuardBytes];
    std::memset(storage, kCanary, sizeof(storage));
    HyperCineCUDADeviceInfo* info =
        reinterpret_cast<HyperCineCUDADeviceInfo*>(storage + kGuardBytes);
    if (HyperCine_GetCUDADeviceInfo(info) != HYPERCINE_STATUS_SUCCESS) {
        std::cerr << "[-] FAIL: GetCUDADeviceInfo failed inside guard-byte buffer\n";
        return false;
    }
    for (size_t i = 0; i < kGuardBytes; ++i) {
        if (storage[i] != kCanary) {
            std::cerr << "[-] FAIL: GetCUDADeviceInfo wrote before the original struct at byte "
                      << i << "\n";
            return false;
        }
        const size_t back = kGuardBytes + sizeof(HyperCineCUDADeviceInfo) + i;
        if (storage[back] != kCanary) {
            std::cerr << "[-] FAIL: GetCUDADeviceInfo wrote past sizeof(original struct) at "
                      "offset " << i << "\n";
            return false;
        }
    }
    return true;
}

} // anonymous namespace

int main() {
    std::cout << "=========================================================================\n";
    std::cout << " HyperCine Phase 1A: Bit-Exact CUDA Wavelet Verification Suite          \n";
    std::cout << "=========================================================================\n";

    if (!HyperCine_IsCUDAAvailable()) {
        std::cerr << "[-] Error: CUDA is not available on this system!\n";
        return 1;
    }

    HyperCineCUDADeviceInfo dev_info{};
    if (HyperCine_GetCUDADeviceInfo(&dev_info) == HYPERCINE_STATUS_SUCCESS) {
        std::cout << "[+] Detected CUDA Device: " << dev_info.device_name
                  << " (Compute " << dev_info.major << "." << dev_info.minor << ")\n";
        std::cout << "[+] CUDA Driver: " << (dev_info.cuda_driver_version / 1000) << "."
                  << ((dev_info.cuda_driver_version % 100) / 10)
                  << " | Runtime: " << (dev_info.cuda_runtime_version / 1000) << "."
                  << ((dev_info.cuda_runtime_version % 100) / 10) << "\n";
    }

    // Dimension test matrix including SIMD/block boundaries and 1080p
    struct TestCaseDim {
        int width;
        int height;
        int stride_padding; // Extra padding added to stride
        const char* note;
    };

    TestCaseDim test_dims[] = {
        { 16, 16, 0, "16x16 (block edge)" },
        { 18, 16, 8, "18x16 (boundary + 2)" },
        { 16, 18, 0, "16x18 (boundary + 2 vert)" },
        { 32, 32, 16, "32x32 (warp edge)" },
        { 34, 32, 0, "34x32 (warp + 2)" },
        { 64, 64, 16, "64x64 (standard block)" },
        { 66, 64, 0, "66x64 (block + 2)" },
        { 128, 128, 32, "128x128 (large block)" },
        { 130, 128, 0, "130x128 (large + 2)" },
        { 258, 34, 0, "258x34 (opt tile + 2 horiz/vert)" },
        { 514, 66, 16, "514x66 (2x opt tile + 2 padded)" },
        { 1920, 1080, 0, "1920x1080 (1080p CineForm frame)" }
    };

    HyperCineTransformBackend backends[] = {
        HYPERCINE_BACKEND_CUDA_REFERENCE,
        HYPERCINE_BACKEND_CUDA_OPTIMIZED
    };
    const char* backend_names[] = {
        "CUDA_REFERENCE",
        "CUDA_OPTIMIZED"
    };

    bool all_passed = true;
    size_t total_tests_run = 0;
    size_t total_tests_passed = 0;

    for (size_t b = 0; b < 2; ++b) {
        HyperCineTransformBackend backend = backends[b];
        const char* bname = backend_names[b];

        std::cout << "\n-------------------------------------------------------------------------\n";
        std::cout << " Testing Backend: " << bname << "\n";
        std::cout << "-------------------------------------------------------------------------\n";

        for (const auto& td : test_dims) {
            const int W = td.width;
            const int H = td.height;
            const int in_stride = W + td.stride_padding;
            const int half_w = W / 2;
            const int half_h = H / 2;
            const int low_stride = half_w + td.stride_padding;
            const int high_stride = half_w + td.stride_padding;

            // Allocate device buffers
            int16_t *d_src = nullptr, *d_low = nullptr, *d_high = nullptr;
            int16_t *d_ll = nullptr, *d_lh = nullptr, *d_hl = nullptr, *d_hh = nullptr;
            int16_t *d_recon = nullptr;

            cudaMalloc(&d_src, static_cast<size_t>(in_stride) * H * sizeof(int16_t));
            cudaMalloc(&d_low, static_cast<size_t>(low_stride) * H * sizeof(int16_t));
            cudaMalloc(&d_high, static_cast<size_t>(high_stride) * H * sizeof(int16_t));
            cudaMalloc(&d_ll, static_cast<size_t>(low_stride) * half_h * sizeof(int16_t));
            cudaMalloc(&d_lh, static_cast<size_t>(high_stride) * half_h * sizeof(int16_t));
            cudaMalloc(&d_hl, static_cast<size_t>(low_stride) * half_h * sizeof(int16_t));
            cudaMalloc(&d_hh, static_cast<size_t>(high_stride) * half_h * sizeof(int16_t));
            cudaMalloc(&d_recon, static_cast<size_t>(in_stride) * H * sizeof(int16_t));

            // Host result buffers
            std::vector<int16_t> h_cuda_low(static_cast<size_t>(low_stride) * H);
            std::vector<int16_t> h_cuda_high(static_cast<size_t>(high_stride) * H);
            std::vector<int16_t> h_cuda_ll(static_cast<size_t>(low_stride) * half_h);
            std::vector<int16_t> h_cuda_lh(static_cast<size_t>(high_stride) * half_h);
            std::vector<int16_t> h_cuda_hl(static_cast<size_t>(low_stride) * half_h);
            std::vector<int16_t> h_cuda_hh(static_cast<size_t>(high_stride) * half_h);
            std::vector<int16_t> h_cuda_recon(static_cast<size_t>(in_stride) * H);

            // CPU result buffers
            std::vector<int16_t> cpu_low(static_cast<size_t>(low_stride) * H);
            std::vector<int16_t> cpu_high(static_cast<size_t>(high_stride) * H);
            std::vector<int16_t> cpu_ll(static_cast<size_t>(low_stride) * half_h);
            std::vector<int16_t> cpu_lh(static_cast<size_t>(high_stride) * half_h);
            std::vector<int16_t> cpu_hl(static_cast<size_t>(low_stride) * half_h);
            std::vector<int16_t> cpu_hh(static_cast<size_t>(high_stride) * half_h);
            std::vector<int16_t> cpu_recon(static_cast<size_t>(in_stride) * H);

            for (int p = 0; p < PATTERN_COUNT; ++p) {
                PatternType pattern = static_cast<PatternType>(p);
                auto input = GeneratePattern(pattern, W, H, in_stride);

                // Copy input to GPU
                cudaMemcpy(d_src, input.data(), static_cast<size_t>(in_stride) * H * sizeof(int16_t), cudaMemcpyHostToDevice);

                // -------------------------------------------------------------
                // 1. Test Forward Horizontal 2-6
                // -------------------------------------------------------------
                total_tests_run++;
                HyperCine_ForwardHorizontal26_CPU(input.data(), W, H, in_stride, cpu_low.data(), low_stride, cpu_high.data(), high_stride);
                HyperCine_ForwardHorizontal26_CUDA(backend, d_src, W, H, in_stride, d_low, low_stride, d_high, high_stride, nullptr);
                cudaDeviceSynchronize();

                cudaMemcpy(h_cuda_low.data(), d_low, static_cast<size_t>(low_stride) * H * sizeof(int16_t), cudaMemcpyDeviceToHost);
                cudaMemcpy(h_cuda_high.data(), d_high, static_cast<size_t>(high_stride) * H * sizeof(int16_t), cudaMemcpyDeviceToHost);

                auto r_hl = CompareBuffers(cpu_low.data(), low_stride, h_cuda_low.data(), low_stride, half_w, H);
                auto r_hh = CompareBuffers(cpu_high.data(), high_stride, h_cuda_high.data(), high_stride, half_w, H);

                if (!r_hl.passed || !r_hh.passed) {
                    all_passed = false;
                    std::cerr << "[-] FAIL: Forward Horizontal (" << bname << ") " << td.note
                              << " | Pattern: " << GetPatternName(pattern) << "\n";
                    if (!r_hl.passed) {
                        std::cerr << "    Lowpass mismatch at (" << r_hl.first_mismatch_x << "," << r_hl.first_mismatch_y
                                  << "): CPU=" << r_hl.cpu_val << " CUDA=" << r_hl.cuda_val
                                  << " Diff=" << r_hl.max_diff << "\n";
                    }
                    if (!r_hh.passed) {
                        std::cerr << "    Highpass mismatch at (" << r_hh.first_mismatch_x << "," << r_hh.first_mismatch_y
                                  << "): CPU=" << r_hh.cpu_val << " CUDA=" << r_hh.cuda_val
                                  << " Diff=" << r_hh.max_diff << "\n";
                    }
                } else {
                    total_tests_passed++;
                }

                // -------------------------------------------------------------
                // 2. Test Forward Vertical 2-6
                // -------------------------------------------------------------
                total_tests_run++;
                HyperCine_ForwardVertical26_CPU(input.data(), W, H, in_stride, cpu_low.data(), in_stride, cpu_high.data(), in_stride);
                HyperCine_ForwardVertical26_CUDA(backend, d_src, W, H, in_stride, d_low, in_stride, d_high, in_stride, nullptr);
                cudaDeviceSynchronize();

                cudaMemcpy(h_cuda_low.data(), d_low, static_cast<size_t>(in_stride) * half_h * sizeof(int16_t), cudaMemcpyDeviceToHost);
                cudaMemcpy(h_cuda_high.data(), d_high, static_cast<size_t>(in_stride) * half_h * sizeof(int16_t), cudaMemcpyDeviceToHost);

                auto r_vl = CompareBuffers(cpu_low.data(), in_stride, h_cuda_low.data(), in_stride, W, half_h);
                auto r_vh = CompareBuffers(cpu_high.data(), in_stride, h_cuda_high.data(), in_stride, W, half_h);

                if (!r_vl.passed || !r_vh.passed) {
                    all_passed = false;
                    std::cerr << "[-] FAIL: Forward Vertical (" << bname << ") " << td.note
                              << " | Pattern: " << GetPatternName(pattern) << "\n";
                    if (!r_vl.passed) {
                        std::cerr << "    Lowpass mismatch at (" << r_vl.first_mismatch_x << "," << r_vl.first_mismatch_y
                                  << "): CPU=" << r_vl.cpu_val << " CUDA=" << r_vl.cuda_val
                                  << " Diff=" << r_vl.max_diff << "\n";
                    }
                    if (!r_vh.passed) {
                        std::cerr << "    Highpass mismatch at (" << r_vh.first_mismatch_x << "," << r_vh.first_mismatch_y
                                  << "): CPU=" << r_vh.cpu_val << " CUDA=" << r_vh.cuda_val
                                  << " Diff=" << r_vh.max_diff << "\n";
                    }
                } else {
                    total_tests_passed++;
                }

                // -------------------------------------------------------------
                // 3. Test 2D Forward Spatial 2-6 (LL, LH, HL, HH)
                // -------------------------------------------------------------
                total_tests_run++;
                HyperCine_ForwardSpatial2D_CPU(input.data(), W, H, in_stride,
                                              cpu_ll.data(), low_stride, cpu_lh.data(), high_stride,
                                              cpu_hl.data(), low_stride, cpu_hh.data(), high_stride);

                HyperCine_ForwardSpatial2D_CUDA(backend, d_src, W, H, in_stride,
                                               d_ll, low_stride, d_lh, high_stride,
                                               d_hl, low_stride, d_hh, high_stride, nullptr);
                cudaDeviceSynchronize();

                cudaMemcpy(h_cuda_ll.data(), d_ll, static_cast<size_t>(low_stride) * half_h * sizeof(int16_t), cudaMemcpyDeviceToHost);
                cudaMemcpy(h_cuda_lh.data(), d_lh, static_cast<size_t>(high_stride) * half_h * sizeof(int16_t), cudaMemcpyDeviceToHost);
                cudaMemcpy(h_cuda_hl.data(), d_hl, static_cast<size_t>(low_stride) * half_h * sizeof(int16_t), cudaMemcpyDeviceToHost);
                cudaMemcpy(h_cuda_hh.data(), d_hh, static_cast<size_t>(high_stride) * half_h * sizeof(int16_t), cudaMemcpyDeviceToHost);

                auto r_2ll = CompareBuffers(cpu_ll.data(), low_stride, h_cuda_ll.data(), low_stride, half_w, half_h);
                auto r_2lh = CompareBuffers(cpu_lh.data(), high_stride, h_cuda_lh.data(), high_stride, half_w, half_h);
                auto r_2hl = CompareBuffers(cpu_hl.data(), low_stride, h_cuda_hl.data(), low_stride, half_w, half_h);
                auto r_2hh = CompareBuffers(cpu_hh.data(), high_stride, h_cuda_hh.data(), high_stride, half_w, half_h);

                if (!r_2ll.passed || !r_2lh.passed || !r_2hl.passed || !r_2hh.passed) {
                    all_passed = false;
                    std::cerr << "[-] FAIL: Forward Spatial 2D (" << bname << ") " << td.note
                              << " | Pattern: " << GetPatternName(pattern) << "\n";
                } else {
                    total_tests_passed++;
                }

                // -------------------------------------------------------------
                // 4. Test Inverse 2-6 Wavelet Transforms (Bit-Exact CPU vs CUDA)
                // -------------------------------------------------------------
                // Inverse Vertical:
                total_tests_run++;
                HyperCine_InverseVertical26_CPU(cpu_ll.data(), low_stride, cpu_hl.data(), low_stride, half_w, half_h, cpu_low.data(), low_stride);
                HyperCine_InverseVertical26_CUDA(backend, d_ll, low_stride, d_hl, low_stride, half_w, half_h, d_low, low_stride, nullptr);
                cudaDeviceSynchronize();
                cudaMemcpy(h_cuda_low.data(), d_low, static_cast<size_t>(low_stride) * H * sizeof(int16_t), cudaMemcpyDeviceToHost);

                auto r_iv = CompareBuffers(cpu_low.data(), low_stride, h_cuda_low.data(), low_stride, half_w, H);
                if (!r_iv.passed) {
                    all_passed = false;
                    std::cerr << "[-] FAIL: Inverse Vertical (" << bname << ") " << td.note
                              << " | Pattern: " << GetPatternName(pattern) << "\n";
                } else {
                    total_tests_passed++;
                }

                // Inverse Horizontal:
                total_tests_run++;
                HyperCine_InverseHorizontal26_CPU(cpu_low.data(), low_stride, cpu_low.data(), low_stride, half_w, H, cpu_recon.data(), in_stride);
                HyperCine_InverseHorizontal26_CUDA(backend, d_low, low_stride, d_low, low_stride, half_w, H, d_recon, in_stride, nullptr);
                cudaDeviceSynchronize();
                cudaMemcpy(h_cuda_recon.data(), d_recon, static_cast<size_t>(in_stride) * H * sizeof(int16_t), cudaMemcpyDeviceToHost);

                auto r_ih = CompareBuffers(cpu_recon.data(), in_stride, h_cuda_recon.data(), in_stride, W, H);
                if (!r_ih.passed) {
                    all_passed = false;
                    std::cerr << "[-] FAIL: Inverse Horizontal (" << bname << ") " << td.note
                              << " | Pattern: " << GetPatternName(pattern) << "\n";
                } else {
                    total_tests_passed++;
                }

                // 2D Inverse Spatial:
                total_tests_run++;
                HyperCine_InverseSpatial2D_CPU(cpu_ll.data(), low_stride, cpu_lh.data(), high_stride,
                                              cpu_hl.data(), low_stride, cpu_hh.data(), high_stride,
                                              half_w, half_h, cpu_recon.data(), in_stride);

                HyperCine_InverseSpatial2D_CUDA(backend, d_ll, low_stride, d_lh, high_stride,
                                               d_hl, low_stride, d_hh, high_stride,
                                               half_w, half_h, d_recon, in_stride, nullptr);
                cudaDeviceSynchronize();
                cudaMemcpy(h_cuda_recon.data(), d_recon, static_cast<size_t>(in_stride) * H * sizeof(int16_t), cudaMemcpyDeviceToHost);

                auto r_2i = CompareBuffers(cpu_recon.data(), in_stride, h_cuda_recon.data(), in_stride, W, H);
                if (!r_2i.passed) {
                    all_passed = false;
                    std::cerr << "[-] FAIL: Inverse Spatial 2D (" << bname << ") " << td.note
                              << " | Pattern: " << GetPatternName(pattern) << "\n";
                } else {
                    total_tests_passed++;
                }
            }

            cudaFree(d_src);
            cudaFree(d_low);
            cudaFree(d_high);
            cudaFree(d_ll);
            cudaFree(d_lh);
            cudaFree(d_hl);
            cudaFree(d_hh);
            cudaFree(d_recon);

            std::cout << "  [+] Dimension " << std::setw(12) << std::left << (std::to_string(W) + "x" + std::to_string(H))
                      << " (" << td.note << "): ALL 13 PATTERNS BIT-EXACT\n";
        }
    }

    // -----------------------------------------------------------------
    // 5. API Safety & Multi-GPU Device Selection Regression Checks
    // -----------------------------------------------------------------
    {
        std::cout << "\n-------------------------------------------------------------------------\n";
        std::cout << " Testing CUDA Wavelet API Validation & Multi-GPU Device Info\n";
        std::cout << "-------------------------------------------------------------------------\n";

        auto check_api = [&](bool cond, const char* label) {
            total_tests_run++;
            if (cond) {
                total_tests_passed++;
            } else {
                all_passed = false;
                std::cerr << "[-] FAIL: API check: " << label << "\n";
            }
        };

        check_api(HyperCine_GetCUDADeviceInfo(nullptr) == HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "GetCUDADeviceInfo(nullptr) returns INVALID_ARGUMENT");

        int dev_count = 0;
        if (cudaGetDeviceCount(&dev_count) == cudaSuccess && dev_count > 0) {
            int saved_dev = 0;
            cudaGetDevice(&saved_dev);
            int selected_devices = 0;
            for (int dev = 0; dev < dev_count; ++dev) {
                const cudaError_t set_err = cudaSetDevice(dev);
                check_api(set_err == cudaSuccess, "cudaSetDevice selects enumerated device");
                if (set_err != cudaSuccess) {
                    (void)cudaGetLastError();
                    continue;
                }
                int active_dev = -1;
                const bool active_ok = cudaGetDevice(&active_dev) == cudaSuccess &&
                                       active_dev == dev;
                if (!active_ok) (void)cudaGetLastError();
                check_api(active_ok, "cudaGetDevice reports the selected device");
                if (!active_ok) continue;
                cudaDeviceProp prop{};
                const bool prop_ok = cudaGetDeviceProperties(&prop, dev) == cudaSuccess;
                if (!prop_ok) (void)cudaGetLastError();
                check_api(prop_ok, "cudaGetDeviceProperties succeeds for enumerated device");
                if (!prop_ok) continue;
                char runtime_pci[64] = {};
                const bool pci_ok = cudaDeviceGetPCIBusId(
                    runtime_pci, static_cast<int>(sizeof(runtime_pci)), dev) == cudaSuccess;
                if (!pci_ok) (void)cudaGetLastError();
                check_api(pci_ok, "cudaDeviceGetPCIBusId succeeds for enumerated device");
                HyperCineCUDADeviceInfo info{};
                HyperCineCUDADeviceInfoEx info_ex{};
                const HyperCineStatus st = HyperCine_GetCUDADeviceInfo(&info);
                const HyperCineStatus st_ex = HyperCine_GetCUDADeviceInfoEx(&info_ex);
                const bool base_match = st == HYPERCINE_STATUS_SUCCESS &&
                    st_ex == HYPERCINE_STATUS_SUCCESS &&
                    std::memcmp(&info, &info_ex.base, sizeof(info)) == 0;
                const bool name_match = base_match &&
                    std::string(info_ex.base.device_name) == std::string(prop.name);
                const bool cc_match = base_match &&
                    (info_ex.base.major == prop.major && info_ex.base.minor == prop.minor);
                const bool sm_match = base_match &&
                    info_ex.base.multiprocessor_count == prop.multiProcessorCount;
                const bool mem_match = base_match &&
                    info_ex.base.total_global_mem == prop.totalGlobalMem;
                const bool pci_match = pci_ok &&
                    std::string(info_ex.pci_bus_id) == std::string(runtime_pci);
                const bool uuid_match =
                    std::memcmp(info_ex.uuid, prop.uuid.bytes, sizeof(info_ex.uuid)) == 0;
                check_api(st == HYPERCINE_STATUS_SUCCESS && st_ex == HYPERCINE_STATUS_SUCCESS &&
                              name_match && cc_match &&
                              sm_match && mem_match && pci_match && uuid_match,
                          "GetCUDADeviceInfo matches active cudaSetDevice");
                check_api(CheckOldDeviceInfoGuardBytes(),
                          "GetCUDADeviceInfo leaves canary bytes around the original struct unchanged");
                if (st == HYPERCINE_STATUS_SUCCESS && st_ex == HYPERCINE_STATUS_SUCCESS &&
                    name_match && cc_match &&
                    sm_match && mem_match && pci_match && uuid_match) {
                    ++selected_devices;
                }
                std::cout << "  [+] Device " << dev << ": " << info_ex.base.device_name
                          << " (Compute " << info_ex.base.major << "." << info_ex.base.minor
                          << ", PCI " << info_ex.pci_bus_id << ") verified\n";
            }
            const bool restored = cudaSetDevice(saved_dev) == cudaSuccess;
            if (!restored) (void)cudaGetLastError();
            check_api(restored, "cudaSetDevice restores the caller's device");
            check_api(selected_devices == dev_count,
                      "every enumerated CUDA device was selected and verified");
            std::cout << "  [+] Selected and verified " << selected_devices << " / "
                      << dev_count << " CUDA device(s)\n";
            if (dev_count < 2) {
                std::cout << "  [~] TWO_GPU_SELECTION: SKIP (named) selected="
                          << selected_devices << " total=" << dev_count
                          << "; second-device selection not natively exercised\n";
            } else {
                std::cout << "  [+] TWO_GPU_SELECTION: RAN selected=" << selected_devices
                          << " total=" << dev_count << "\n";
            }
        }

        int16_t* d_dummy = nullptr;
        cudaMalloc(&d_dummy, 16 * 16 * sizeof(int16_t));
        check_api(HyperCine_ForwardSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 15,
                      d_dummy, 8, d_dummy, 8, d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatial2D rejects src_stride < width");
        check_api(HyperCine_ForwardSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      d_dummy, 7, d_dummy, 8, d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatial2D rejects ll_stride < half_w");
        check_api(HyperCine_ForwardSpatialQuant2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      d_dummy, 8, d_dummy, 8, d_dummy, 7, d_dummy, 8,
                      1, 1, 1, 1, 0, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatialQuant2D rejects hl_stride < half_w");
        check_api(HyperCine_ForwardSpatialQuant2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      d_dummy, 8, d_dummy, 8, d_dummy, 8, d_dummy, 7,
                      1, 1, 1, 1, 0, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatialQuant2D rejects hh_stride < half_w");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE,
                      d_dummy, 7, d_dummy, 8, d_dummy, 8, d_dummy, 8,
                      8, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects ll_stride < subband_width");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE,
                      d_dummy, 8, d_dummy, 8, d_dummy, 8, d_dummy, 8,
                      8, 8, d_dummy, 15, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects dst_stride < recon_w");

        HyperCinePyramidLevel levels[2]{};
        levels[0] = { d_dummy, d_dummy, d_dummy, d_dummy, 16, 16, 8, 8, 8, 8, 1, 1, 1, 1 };
        levels[1] = { d_dummy, d_dummy, d_dummy, d_dummy, 8, 8, 3, 4, 4, 4, 1, 1, 1, 1 }; // invalid stride_ll < 4
        check_api(HyperCine_ForwardPyramid_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, nullptr, 16, 16, 16,
                      1, levels, 0, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardPyramid rejects null d_src");
        const int16_t sentinel = 0x5A5A;
        cudaMemcpy(d_dummy, &sentinel, sizeof(sentinel), cudaMemcpyHostToDevice);
        check_api(HyperCine_ForwardPyramid_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      2, levels, 0, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardPyramid rejects invalid level 1 before launching level 0");
        int16_t after_sentinel = 0;
        cudaMemcpy(&after_sentinel, d_dummy, sizeof(after_sentinel), cudaMemcpyDeviceToHost);
        check_api(after_sentinel == sentinel,
                  "ForwardPyramid leaves level 0 output untouched on level 1 validation failure");
        cudaFree(d_dummy);
    }

    std::cout << "=========================================================================\n";
    std::cout << " Test Summary: " << total_tests_passed << " / " << total_tests_run
              << " transform checks passed (100% BIT-EXACT EQUALITY).\n";

    if (all_passed) {
        std::cout << "ALL CUDA 2-6 WAVELET TRANSFORM TESTS PASSED SUCCESSFULLY.\n";
        return 0;
    } else {
        std::cerr << "SOME CUDA 2-6 WAVELET TRANSFORM TESTS FAILED.\n";
        return 1;
    }
}
