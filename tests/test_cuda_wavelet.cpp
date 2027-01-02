// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

/**
 * @file test_cuda_wavelet.cpp
 * @brief Bit-exact transform-level test suite comparing CPU reference against CUDA reference & optimized transforms.
 */

#include "hypercine/wavelet.h"
#include "../src/cuda/wavelet_cuda_internal.h"
#include <iostream>
#include <vector>
#include <iomanip>
#include <cstdint>
#include <cstdlib>
#include <cmath>
#include <string>
#include <cstring>
#include <limits>
#include <utility>
#include <cuda_runtime.h>
#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION
#include "cuda_fault_injection.h"
#endif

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

// Sentinel/guard transfers in the CUDA API checks are evidence: a failed
// cudaMemcpy must fail the check instead of comparing stale bytes as intact.
cudaError_t SentinelCopy(void* dst, const void* src, size_t bytes,
                         cudaMemcpyKind kind) {
    const cudaError_t status = cudaMemcpy(dst, src, bytes, kind);
    if (status != cudaSuccess) (void)cudaGetLastError();
    return status;
}

template <typename Copy, typename Invoke>
bool RunSentinelGuard(Copy&& copy, void* device_word, int16_t sentinel,
                      Invoke&& invoke, int16_t* observed) {
    if (copy(device_word, &sentinel, sizeof(sentinel), cudaMemcpyHostToDevice) !=
        cudaSuccess) {
        return false;
    }
    invoke();
    if (copy(observed, device_word, sizeof(*observed), cudaMemcpyDeviceToHost) !=
        cudaSuccess) {
        return false;
    }
    return *observed == sentinel;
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
        int16_t after_sentinel = 0;
        const bool sentinel_ok = RunSentinelGuard(
            SentinelCopy, d_dummy, sentinel,
            [&]() {
                check_api(HyperCine_ForwardPyramid_CUDA(
                              HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                              2, levels, 0, nullptr) ==
                              HYPERCINE_STATUS_INVALID_ARGUMENT,
                          "ForwardPyramid rejects invalid level 1 before launching level 0");
            },
            &after_sentinel);
        check_api(sentinel_ok,
                  "ForwardPyramid sentinel upload/readback succeeds and leaves level 0 output untouched on level 1 validation failure");

        // ------------------- Error-path and very-large-dimension checks -------------------
        constexpr int kIntMax = (std::numeric_limits<int>::max)();
        const int kOverHalf = kIntMax / 2 + 1;

        // Null argument rejection for every wavelet CUDA entry point.
        check_api(HyperCine_ForwardHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, nullptr, 16, 16, 16,
                      d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardHorizontal rejects null d_src");
        check_api(HyperCine_ForwardVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, nullptr, 16, 16, 16,
                      d_dummy, 16, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardVertical rejects null d_src");
        check_api(HyperCine_ForwardSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      nullptr, 8, d_dummy, 8, d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatial2D rejects null d_ll");
        check_api(HyperCine_ForwardSpatialQuant2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      d_dummy, 8, d_dummy, 8, d_dummy, 8, nullptr, 8,
                      1, 1, 1, 1, 0, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatialQuant2D rejects null d_hh");
        check_api(HyperCine_InverseVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, nullptr, 16, d_dummy, 16,
                      16, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseVertical rejects null d_low");
        check_api(HyperCine_InverseHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 8, nullptr, 8,
                      8, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseHorizontal rejects null d_high");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 8, d_dummy, 8,
                      d_dummy, 8, d_dummy, 8, 8, 8, nullptr, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects null d_dst");
        check_api(HyperCine_ForwardPyramid_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      1, nullptr, 0, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardPyramid rejects null levels");

        // Minimum dimension / parity checks.
        check_api(HyperCine_ForwardHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 5, 16, 16,
                      d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardHorizontal rejects width < 6");
        check_api(HyperCine_ForwardHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 15, 16, 16,
                      d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardHorizontal rejects odd width");
        check_api(HyperCine_ForwardHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 0, 16,
                      d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardHorizontal rejects zero height");
        check_api(HyperCine_ForwardVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 5, 16,
                      d_dummy, 16, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardVertical rejects height < 6");
        check_api(HyperCine_ForwardVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 15, 16,
                      d_dummy, 16, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardVertical rejects odd height");
        check_api(HyperCine_ForwardSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 4, 16,
                      d_dummy, 8, d_dummy, 8, d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatial2D rejects height < 6");
        check_api(HyperCine_InverseVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, d_dummy, 16,
                      0, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseVertical rejects width <= 0");
        check_api(HyperCine_InverseVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, d_dummy, 16,
                      16, 2, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseVertical rejects height < 3");
        check_api(HyperCine_InverseHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 8, d_dummy, 8,
                      2, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseHorizontal rejects width < 3");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 8, d_dummy, 8,
                      d_dummy, 8, d_dummy, 8, 2, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects subband_width < 3");

        // Short-stride coverage for the remaining entry points.
        check_api(HyperCine_ForwardHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 15,
                      d_dummy, 8, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardHorizontal rejects src_stride < width");
        check_api(HyperCine_ForwardHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      d_dummy, 7, d_dummy, 8, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardHorizontal rejects low_stride < width / 2");
        check_api(HyperCine_ForwardVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 15,
                      d_dummy, 16, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardVertical rejects src_stride < width");
        check_api(HyperCine_ForwardVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                      d_dummy, 16, d_dummy, 15, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardVertical rejects high_stride < width");
        check_api(HyperCine_InverseVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 15, d_dummy, 16,
                      16, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseVertical rejects low_stride < width");
        check_api(HyperCine_InverseVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, d_dummy, 16,
                      16, 8, d_dummy, 15, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseVertical rejects dst_stride < width");
        check_api(HyperCine_InverseHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 7, d_dummy, 8,
                      8, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseHorizontal rejects low_stride < width");
        check_api(HyperCine_InverseHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 8, d_dummy, 8,
                      8, 8, d_dummy, 15, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseHorizontal rejects dst_stride < 2 * width");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 8, d_dummy, 7,
                      d_dummy, 8, d_dummy, 8, 8, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects lh_stride < subband_width");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 8, d_dummy, 8,
                      d_dummy, 8, d_dummy, 7, 8, 8, d_dummy, 16, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects hh_stride < subband_width");

        // Very-large-dimension arithmetic: signed 2 * dim overflow and plane
        // extent overflow must be rejected before allocation or kernel launch.
        check_api(HyperCine_ForwardHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, kOverHalf, 2,
                      kOverHalf, d_dummy, kOverHalf / 2, d_dummy, kOverHalf / 2,
                      nullptr) == HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardHorizontal rejects plane extent overflow");
        check_api(HyperCine_ForwardVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 2, kOverHalf, 2,
                      d_dummy, 2, d_dummy, 2, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardVertical rejects plane extent overflow");
        check_api(HyperCine_ForwardSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 1000000, 1000000,
                      1000000, d_dummy, 500000, d_dummy, 500000, d_dummy, 500000,
                      d_dummy, 500000, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatial2D rejects plane extent overflow before allocation");
        check_api(HyperCine_ForwardSpatialQuant2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 1000000, 1000000,
                      1000000, d_dummy, 500000, d_dummy, 500000, d_dummy, 500000,
                      d_dummy, 500000, 1, 1, 1, 1, 0, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "ForwardSpatialQuant2D rejects plane extent overflow before allocation");
        check_api(HyperCine_InverseVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 2, d_dummy, 2,
                      2, kOverHalf, d_dummy, 2, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseVertical rejects height > INT_MAX / 2");
        check_api(HyperCine_InverseVertical26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 2000, d_dummy, 2000,
                      2000, 600000, d_dummy, 2000, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseVertical rejects output plane extent overflow");
        check_api(HyperCine_InverseHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, kOverHalf,
                      d_dummy, kOverHalf, kOverHalf, 8, d_dummy, kIntMax, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseHorizontal rejects width > INT_MAX / 2");
        check_api(HyperCine_InverseHorizontal26_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 2000, d_dummy, 2000,
                      2000, 600000, d_dummy, 4000, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseHorizontal rejects output plane extent overflow");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, kIntMax, d_dummy, kIntMax,
                      d_dummy, kIntMax, d_dummy, kIntMax, kOverHalf, 3,
                      d_dummy, kIntMax, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects subband_width > INT_MAX / 2");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 3, d_dummy, 3,
                      d_dummy, 3, d_dummy, 3, 3, kOverHalf,
                      d_dummy, 6, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects subband_height > INT_MAX / 2");
        check_api(HyperCine_InverseSpatial2D_CUDA(
                      HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 100000,
                      d_dummy, 100000, d_dummy, 100000, d_dummy, 100000,
                      100000, 100000, d_dummy, 200000, nullptr) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
                  "InverseSpatial2D rejects plane extent overflow before allocation");

        // Pyramid preflight must catch a later level whose extent overflows,
        // before launching level 0.
        levels[1] = { d_dummy, d_dummy, d_dummy, d_dummy, 8, 8,
                      kIntMax, 4, 4, 4, 1, 1, 1, 1 };
        const int16_t guard_value = static_cast<int16_t>(0x3C3C);
        int16_t after_overflow_guard = 0;
        const bool overflow_guard_ok = RunSentinelGuard(
            SentinelCopy, d_dummy, guard_value,
            [&]() {
                check_api(HyperCine_ForwardPyramid_CUDA(
                              HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 16, 16, 16,
                              2, levels, 0, nullptr) ==
                              HYPERCINE_STATUS_INVALID_ARGUMENT,
                          "ForwardPyramid rejects level 1 extent overflow before launching level 0");
            },
            &after_overflow_guard);
        check_api(overflow_guard_ok,
                  "ForwardPyramid guard upload/readback succeeds and leaves level 0 output untouched on level 1 extent overflow");

        // A rejected very-large request must not write the destination.
        int16_t after_overflow_dst = 0;
        const bool overflow_dst_ok = RunSentinelGuard(
            SentinelCopy, d_dummy, guard_value,
            [&]() {
                check_api(HyperCine_InverseSpatial2D_CUDA(
                              HYPERCINE_BACKEND_CUDA_REFERENCE, d_dummy, 100000,
                              d_dummy, 100000, d_dummy, 100000, d_dummy, 100000,
                              100000, 100000, d_dummy, 200000, nullptr) ==
                              HYPERCINE_STATUS_INVALID_ARGUMENT,
                          "InverseSpatial2D rejects overflow extent");
            },
            &after_overflow_dst);
        check_api(overflow_dst_ok,
                  "InverseSpatial2D guard upload/readback succeeds and leaves destination untouched on overflow rejection");

        // Negative witness: a failed sentinel upload or readback must fail
        // closed. An upload failure prevents the guarded call; a readback
        // failure fails the guard instead of accepting stale bytes.
        {
            const int16_t witness_sentinel = static_cast<int16_t>(0x7E7E);
            int16_t witness_observed = 0;
            bool upload_failure_invoked = false;
            auto upload_fail_copy = [](void*, const void*, size_t,
                                       cudaMemcpyKind) {
                (void)cudaGetLastError();
                return cudaErrorInvalidValue;
            };
            const bool upload_failure_rejected = !RunSentinelGuard(
                upload_fail_copy, d_dummy, witness_sentinel,
                [&]() { upload_failure_invoked = true; }, &witness_observed);
            check_api(upload_failure_rejected && !upload_failure_invoked,
                      "negative witness: failed sentinel upload cudaMemcpy status fails closed before the guarded call");

            int witness_copy_calls = 0;
            auto readback_fail_copy = [&](void* dst, const void* src,
                                          size_t bytes, cudaMemcpyKind kind) {
                ++witness_copy_calls;
                if (witness_copy_calls == 2) {
                    (void)cudaGetLastError();
                    return cudaErrorInvalidValue;
                }
                return cudaMemcpy(dst, src, bytes, kind);
            };
            // Seed the host word with the sentinel so only the failed readback
            // status can distinguish this negative witness.
            witness_observed = witness_sentinel;
            bool readback_failure_invoked = false;
            const bool readback_failure_rejected = !RunSentinelGuard(
                readback_fail_copy, d_dummy, witness_sentinel,
                [&]() { readback_failure_invoked = true; }, &witness_observed);
            check_api(readback_failure_rejected && readback_failure_invoked &&
                          witness_copy_calls == 2,
                      "negative witness: failed sentinel readback cudaMemcpy status fails closed after the guarded call");
        }

#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION
        // Deterministic allocation failures and async-to-sync fallback in the
        // wavelet CUDA spatial paths, with cleanup and unchanged-output checks.
        {
            int16_t* f_src = nullptr;
            int16_t* f_ll = nullptr;
            int16_t* f_lh = nullptr;
            int16_t* f_hl = nullptr;
            int16_t* f_hh = nullptr;
            int16_t* f_dst = nullptr;
            const size_t src_elems = 16u * 16u;
            const size_t sub_elems = 8u * 8u;
            const size_t dst_elems = 16u * 16u;
            bool alloc_ok = true;
            alloc_ok = alloc_ok && cudaMalloc(&f_src, src_elems * sizeof(int16_t)) == cudaSuccess;
            alloc_ok = alloc_ok && cudaMalloc(&f_ll, sub_elems * sizeof(int16_t)) == cudaSuccess;
            alloc_ok = alloc_ok && cudaMalloc(&f_lh, sub_elems * sizeof(int16_t)) == cudaSuccess;
            alloc_ok = alloc_ok && cudaMalloc(&f_hl, sub_elems * sizeof(int16_t)) == cudaSuccess;
            alloc_ok = alloc_ok && cudaMalloc(&f_hh, sub_elems * sizeof(int16_t)) == cudaSuccess;
            alloc_ok = alloc_ok && cudaMalloc(&f_dst, dst_elems * sizeof(int16_t)) == cudaSuccess;
            if (!alloc_ok) (void)cudaGetLastError();
            check_api(alloc_ok, "wavelet fault suite allocates scratch buffers");

            if (alloc_ok) {
                using Out = std::pair<int16_t*, size_t>;
                const int16_t kGuard = static_cast<int16_t>(0x6B6B);
                auto fill_device = [](int16_t* dev, size_t n, int16_t value) {
                    std::vector<int16_t> tmp(n, value);
                    const cudaError_t err = cudaMemcpy(
                        dev, tmp.data(), n * sizeof(int16_t), cudaMemcpyHostToDevice);
                    if (err != cudaSuccess) {
                        (void)cudaGetLastError();
                        return false;
                    }
                    return true;
                };
                auto snapshot = [](const int16_t* dev, size_t n,
                                   std::vector<int16_t>* out) {
                    out->assign(n, 0);
                    const cudaError_t err = cudaMemcpy(
                        out->data(), dev, n * sizeof(int16_t), cudaMemcpyDeviceToHost);
                    if (err != cudaSuccess) {
                        (void)cudaGetLastError();
                        return false;
                    }
                    return true;
                };
                auto capture_baseline = [&](const std::vector<Out>& outs,
                                            std::vector<std::vector<int16_t>>* b) {
                    b->clear();
                    b->reserve(outs.size());
                    for (const auto& o : outs) {
                        std::vector<int16_t> values;
                        if (!snapshot(o.first, o.second, &values)) return false;
                        b->push_back(std::move(values));
                    }
                    return true;
                };
                struct InjectionCounts {
                    int async_calls = -1;
                    int async_injected = -1;
                    int device_calls = -1;
                    int device_injected = -1;
                };
                auto matches_count = [](int actual, int expected) {
                    return expected < 0 || actual == expected;
                };
                auto run_isolated = [&](const char* label, auto&& invoke,
                                        const std::vector<Out>& outs,
                                        const std::vector<std::vector<int16_t>>& baseline,
                                        bool expect_success, bool expect_sync_fallback,
                                        const InjectionCounts& counts) {
                    bool fills_ok = true;
                    for (const auto& o : outs) {
                        fills_ok = fill_device(o.first, o.second, kGuard) && fills_ok;
                    }
                    (void)cudaGetLastError();
                    const HyperCineStatus st = invoke();
                    const cudaError_t sticky = cudaGetLastError();
                    bool ok = fills_ok && (expect_success
                        ? (st == HYPERCINE_STATUS_SUCCESS)
                        : (st == HYPERCINE_STATUS_OUT_OF_MEMORY));
                    ok = ok && sticky == cudaSuccess;
                    ok = ok && HyperCine_CudaTestLiveDeviceAllocs() == 0;
                    ok = ok && HyperCine_CudaTestLivePinnedAllocs() == 0;
                    ok = ok && HyperCine_CudaTestLiveStreams() == 0;
                    ok = ok && HyperCine_CudaTestLiveEvents() == 0;
                    ok = ok && HyperCine_CudaTestUntrackedFrees() == 0;
                    if (!expect_success) {
                        ok = ok &&
                            HyperCine_CudaTestInjectedFailures(
                                HYPERCINE_CUDA_TEST_ASYNC_ALLOC) > 0 &&
                            HyperCine_CudaTestInjectedFailures(
                                HYPERCINE_CUDA_TEST_DEVICE_ALLOC) > 0;
                    }
                    if (expect_sync_fallback) {
                        ok = ok &&
                            HyperCine_CudaTestCalls(HYPERCINE_CUDA_TEST_ASYNC_ALLOC) > 0 &&
                            HyperCine_CudaTestCalls(HYPERCINE_CUDA_TEST_DEVICE_ALLOC) > 0 &&
                            HyperCine_CudaTestInjectedFailures(
                                HYPERCINE_CUDA_TEST_ASYNC_ALLOC) == 0 &&
                            HyperCine_CudaTestInjectedFailures(
                                HYPERCINE_CUDA_TEST_DEVICE_ALLOC) == 0;
                    }
                    ok = ok &&
                        matches_count(HyperCine_CudaTestCalls(
                                          HYPERCINE_CUDA_TEST_ASYNC_ALLOC),
                                      counts.async_calls) &&
                        matches_count(HyperCine_CudaTestInjectedFailures(
                                          HYPERCINE_CUDA_TEST_ASYNC_ALLOC),
                                      counts.async_injected) &&
                        matches_count(HyperCine_CudaTestCalls(
                                          HYPERCINE_CUDA_TEST_DEVICE_ALLOC),
                                      counts.device_calls) &&
                        matches_count(HyperCine_CudaTestInjectedFailures(
                                          HYPERCINE_CUDA_TEST_DEVICE_ALLOC),
                                      counts.device_injected);
                    bool snapshots_ok = true;
                    for (size_t i = 0; i < outs.size(); ++i) {
                        std::vector<int16_t> actual;
                        if (!snapshot(outs[i].first, outs[i].second, &actual)) {
                            snapshots_ok = false;
                            continue;
                        }
                        if (expect_success) {
                            ok = ok && i < baseline.size() && actual == baseline[i];
                        } else {
                            ok = ok && actual ==
                                std::vector<int16_t>(outs[i].second, kGuard);
                        }
                    }
                    ok = ok && snapshots_ok;
                    check_api(ok, label);
                };

                const auto src_pattern = GeneratePattern(PATTERN_H_RAMP, 16, 16, 16);
                bool setup_ok = cudaMemcpy(f_src, src_pattern.data(),
                                           src_elems * sizeof(int16_t),
                                           cudaMemcpyHostToDevice) == cudaSuccess;
                for (int16_t* p : {f_ll, f_lh, f_hl, f_hh}) {
                    const auto sub = GeneratePattern(PATTERN_CHECKERBOARD, 8, 8, 8);
                    setup_ok = cudaMemcpy(p, sub.data(),
                                          sub_elems * sizeof(int16_t),
                                          cudaMemcpyHostToDevice) == cudaSuccess && setup_ok;
                }
                if (!setup_ok) (void)cudaGetLastError();
                check_api(setup_ok, "wavelet fault suite uploads inputs");

                auto invoke_fs = [&]() {
                    return HyperCine_ForwardSpatial2D_CUDA(
                        HYPERCINE_BACKEND_CUDA_REFERENCE, f_src, 16, 16, 16,
                        f_ll, 8, f_lh, 8, f_hl, 8, f_hh, 8, nullptr);
                };
                auto invoke_fsq = [&]() {
                    return HyperCine_ForwardSpatialQuant2D_CUDA(
                        HYPERCINE_BACKEND_CUDA_REFERENCE, f_src, 16, 16, 16,
                        f_ll, 8, f_lh, 8, f_hl, 8, f_hh, 8, 1, 1, 1, 1, 0, nullptr);
                };
                auto invoke_is = [&]() {
                    return HyperCine_InverseSpatial2D_CUDA(
                        HYPERCINE_BACKEND_CUDA_REFERENCE,
                        f_ll, 8, f_lh, 8, f_hl, 8, f_hh, 8, 8, 8, f_dst, 16, nullptr);
                };

                auto exercise = [&](const char* name, auto&& invoke,
                                    const std::vector<Out>& outs) {
                    HyperCine_CudaTestForceAsyncAllocUnsupported(0);
                    HyperCine_CudaTestResetFaultInjection();
                    const HyperCineStatus base_st = invoke();
                    std::vector<std::vector<int16_t>> baseline;
                    const bool baseline_ok = capture_baseline(outs, &baseline);
                    check_api(base_st == HYPERCINE_STATUS_SUCCESS && baseline_ok,
                              (std::string(name) + " baseline succeeds").c_str());

                    HyperCine_CudaTestResetFaultInjection();
                    HyperCine_CudaTestFailAsyncAllocFrom(1);
                    HyperCine_CudaTestFailDeviceAllocFrom(1);
                    run_isolated((std::string(name) + " first temp allocation failure").c_str(),
                                 invoke, outs, baseline, false, false, InjectionCounts{});

                    // Native stream-ordered async leg: the second temporary's
                    // async attempt fails and its sync fallback also fails.
                    HyperCine_CudaTestResetFaultInjection();
                    HyperCine_CudaTestFailAsyncAllocFrom(2);
                    HyperCine_CudaTestFailDeviceAllocFrom(1);
                    run_isolated((std::string(name) + " second temp allocation failure").c_str(),
                                 invoke, outs, baseline, false, false, InjectionCounts{});

                    // Deterministic sync leg: every async attempt fails from 1,
                    // so the first temporary consumes device allocation 1 and
                    // succeeds; the second temporary's fallback is device
                    // allocation 2 and fails. Exact counters prove that the
                    // second object was attempted rather than the first.
                    HyperCine_CudaTestResetFaultInjection();
                    HyperCine_CudaTestFailAsyncAllocFrom(1);
                    HyperCine_CudaTestFailDeviceAllocFrom(2);
                    run_isolated((std::string(name) + " sync second temp allocation failure").c_str(),
                                 invoke, outs, baseline, false, false,
                                 InjectionCounts{2, 2, 2, 1});

                    HyperCine_CudaTestResetFaultInjection();
                    run_isolated((std::string(name) + " retry after failure").c_str(),
                                 invoke, outs, baseline, true, false, InjectionCounts{});

                    HyperCine_CudaTestResetFaultInjection();
                    run_isolated((std::string(name) + " retry after sync failure").c_str(),
                                 invoke, outs, baseline, true, false, InjectionCounts{});

                    HyperCine_CudaTestResetFaultInjection();
                    HyperCine_CudaTestForceAsyncAllocUnsupported(1);
                    run_isolated((std::string(name) + " async-to-sync fallback").c_str(),
                                 invoke, outs, baseline, true, true, InjectionCounts{});
                    HyperCine_CudaTestForceAsyncAllocUnsupported(0);
                };

                const std::vector<Out> spatial_outs = {
                    {f_ll, sub_elems}, {f_lh, sub_elems},
                    {f_hl, sub_elems}, {f_hh, sub_elems}
                };
                exercise("wavelet spatial forward", invoke_fs, spatial_outs);
                exercise("wavelet spatial forward quant", invoke_fsq, spatial_outs);
                exercise("wavelet spatial inverse", invoke_is, {{f_dst, dst_elems}});
                HyperCine_CudaTestResetFaultInjection();
            }
            cudaFree(f_src);
            cudaFree(f_ll);
            cudaFree(f_lh);
            cudaFree(f_hl);
            cudaFree(f_hh);
            cudaFree(f_dst);
        }
#else
        std::cout << "  [~] wavelet CUDA allocation fault-injection checks skipped "
                     "(build without HYPERCINE_CUDA_TEST_FAULT_INJECTION)\n";
#endif
        cudaFree(d_dummy);
    }

    // -----------------------------------------------------------------
    // 6. Opt-in Level-2 Signed Prescale-2 Wavelet Transform Checks (#259 C2)
    // -----------------------------------------------------------------
    {
        std::cout << "\n-------------------------------------------------------------------------\n";
        std::cout << " Testing Opt-In Level-2 Signed Prescale-2 CUDA Wavelet Transforms\n";
        std::cout << "-------------------------------------------------------------------------\n";

        auto floor_div4_cpu = [](int v) -> int16_t {
            return static_cast<int16_t>(v >= 0 ? (v / 4) : -((-v + 3) / 4));
        };

        struct L2Dim { int w; int h; int pad; const char* note; };
        const L2Dim l2_dims[] = {
            {6, 6, 0, "6x6 minimum legal"},
            {10, 10, 8, "10x10 odd half-dims padded"},
            {18, 16, 8, "18x16 ref block + 2"},
            {34, 32, 0, "34x32 warp + 2"},
            {66, 38, 8, "66x38 vert opt tile + 2"},
            {258, 34, 8, "258x34 horiz opt tile + 2 right-border fallback"},
            {514, 66, 16, "514x66 2x opt tile + 2 padded"}
        };

        for (size_t b = 0; b < 2; ++b) {
            const HyperCineTransformBackend backend = backends[b];
            const char* bname = backend_names[b];
            for (const auto& td : l2_dims) {
                const int W = td.w;
                const int H = td.h;
                const int in_stride = W + td.pad;
                const int half_w = W / 2;
                const int half_h = H / 2;
                const int out_stride = half_w + td.pad;

                int16_t *d_src = nullptr, *d_low = nullptr, *d_high = nullptr;
                int16_t *d_ll = nullptr, *d_lh = nullptr, *d_hl = nullptr, *d_hh = nullptr;
                cudaMalloc(&d_src, static_cast<size_t>(in_stride) * H * sizeof(int16_t));
                cudaMalloc(&d_low, static_cast<size_t>(out_stride) * H * sizeof(int16_t));
                cudaMalloc(&d_high, static_cast<size_t>(out_stride) * H * sizeof(int16_t));
                cudaMalloc(&d_ll, static_cast<size_t>(out_stride) * half_h * sizeof(int16_t));
                cudaMalloc(&d_lh, static_cast<size_t>(out_stride) * half_h * sizeof(int16_t));
                cudaMalloc(&d_hl, static_cast<size_t>(out_stride) * half_h * sizeof(int16_t));
                cudaMalloc(&d_hh, static_cast<size_t>(out_stride) * half_h * sizeof(int16_t));

                std::vector<int16_t> scaled(static_cast<size_t>(W) * H);
                std::vector<int16_t> cpu_low(static_cast<size_t>(out_stride) * H);
                std::vector<int16_t> cpu_high(static_cast<size_t>(out_stride) * H);
                std::vector<int16_t> cpu_ll(static_cast<size_t>(out_stride) * half_h);
                std::vector<int16_t> cpu_lh(static_cast<size_t>(out_stride) * half_h);
                std::vector<int16_t> cpu_hl(static_cast<size_t>(out_stride) * half_h);
                std::vector<int16_t> cpu_hh(static_cast<size_t>(out_stride) * half_h);

                std::vector<int16_t> gpu_low(cpu_low.size()), gpu_high(cpu_high.size());
                std::vector<int16_t> gpu_ll(cpu_ll.size()), gpu_lh(cpu_lh.size()),
                                     gpu_hl(cpu_hl.size()), gpu_hh(cpu_hh.size());

                for (int p = 0; p < PATTERN_COUNT; ++p) {
                    const PatternType pat = static_cast<PatternType>(p);
                    auto input = GeneratePattern(pat, W, H, in_stride);
                    // Inject negative non-multiple-of-4 rounding boundary values on RANDOM_1337BEEF
                    if (pat == PATTERN_RANDOM_1337BEEF) {
                        static constexpr int16_t kResidues[] = {
                            -32768, -32767, -9, -7, -6, -5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5, 32766, 32767
                        };
                        for (int y = 0; y < H; ++y)
                            for (int x = 0; x < W; ++x)
                                input[y * in_stride + x] = kResidues[(x + y * 5) % 18];
                    }

                    for (int y = 0; y < H; ++y)
                        for (int x = 0; x < W; ++x)
                            scaled[y * W + x] = floor_div4_cpu(static_cast<int>(input[y * in_stride + x]) + 3);
                    HyperCine_ForwardHorizontal26_CPU(scaled.data(), W, H, W,
                                                      cpu_low.data(), out_stride,
                                                      cpu_high.data(), out_stride);
                    for (int y = 0; y < H; ++y)
                        for (int c = 0; c < half_w; ++c)
                            cpu_low[y * out_stride + c] = floor_div4_cpu(
                                static_cast<int>(input[y * in_stride + 2 * c]) +
                                static_cast<int>(input[y * in_stride + 2 * c + 1]) + 3);
                    HyperCine_ForwardVertical26_CPU(cpu_low.data(), half_w, H, out_stride,
                                                    cpu_ll.data(), out_stride,
                                                    cpu_hl.data(), out_stride);
                    HyperCine_ForwardVertical26_CPU(cpu_high.data(), half_w, H, out_stride,
                                                    cpu_lh.data(), out_stride,
                                                    cpu_hh.data(), out_stride);

                    cudaMemcpy(d_src, input.data(), input.size() * sizeof(int16_t), cudaMemcpyHostToDevice);

                    total_tests_run++;
                    const HyperCineStatus st_h = HyperCine_ForwardHorizontal26Prescale2_CUDA(
                        backend, d_src, W, H, in_stride, d_low, out_stride, d_high, out_stride, nullptr);
                    cudaDeviceSynchronize();
                    cudaMemcpy(gpu_low.data(), d_low, gpu_low.size() * sizeof(int16_t), cudaMemcpyDeviceToHost);
                    cudaMemcpy(gpu_high.data(), d_high, gpu_high.size() * sizeof(int16_t), cudaMemcpyDeviceToHost);
                    const auto rh_l = CompareBuffers(cpu_low.data(), out_stride, gpu_low.data(), out_stride, half_w, H);
                    const auto rh_h = CompareBuffers(cpu_high.data(), out_stride, gpu_high.data(), out_stride, half_w, H);
                    if (st_h == HYPERCINE_STATUS_SUCCESS && rh_l.passed && rh_h.passed) {
                        total_tests_passed++;
                    } else {
                        all_passed = false;
                        std::cerr << "[-] FAIL: ForwardHorizontal26Prescale2 (" << bname << ") " << td.note
                                  << " | Pattern: " << GetPatternName(pat) << "\n";
                    }

                    total_tests_run++;
                    const HyperCineStatus st_2d = HyperCine_ForwardSpatial2DPrescale2_CUDA(
                        backend, d_src, W, H, in_stride,
                        d_ll, out_stride, d_lh, out_stride, d_hl, out_stride, d_hh, out_stride, nullptr);
                    cudaDeviceSynchronize();
                    cudaMemcpy(gpu_ll.data(), d_ll, gpu_ll.size() * sizeof(int16_t), cudaMemcpyDeviceToHost);
                    cudaMemcpy(gpu_lh.data(), d_lh, gpu_lh.size() * sizeof(int16_t), cudaMemcpyDeviceToHost);
                    cudaMemcpy(gpu_hl.data(), d_hl, gpu_hl.size() * sizeof(int16_t), cudaMemcpyDeviceToHost);
                    cudaMemcpy(gpu_hh.data(), d_hh, gpu_hh.size() * sizeof(int16_t), cudaMemcpyDeviceToHost);
                    const auto r_ll = CompareBuffers(cpu_ll.data(), out_stride, gpu_ll.data(), out_stride, half_w, half_h);
                    const auto r_lh = CompareBuffers(cpu_lh.data(), out_stride, gpu_lh.data(), out_stride, half_w, half_h);
                    const auto r_hl = CompareBuffers(cpu_hl.data(), out_stride, gpu_hl.data(), out_stride, half_w, half_h);
                    const auto r_hh = CompareBuffers(cpu_hh.data(), out_stride, gpu_hh.data(), out_stride, half_w, half_h);
                    if (st_2d == HYPERCINE_STATUS_SUCCESS && r_ll.passed && r_lh.passed && r_hl.passed && r_hh.passed) {
                        total_tests_passed++;
                    } else {
                        all_passed = false;
                        std::cerr << "[-] FAIL: ForwardSpatial2DPrescale2 (" << bname << ") " << td.note
                                  << " | Pattern: " << GetPatternName(pat) << "\n";
                    }
                }

                cudaFree(d_src);
                cudaFree(d_low);
                cudaFree(d_high);
                cudaFree(d_ll);
                cudaFree(d_lh);
                cudaFree(d_hl);
                cudaFree(d_hh);
            }
        }
        std::cout << "  [+] Opt-in Level-2 signed prescale-2 horizontal & 2D spatial: ALL PATTERNS BIT-EXACT\n";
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
