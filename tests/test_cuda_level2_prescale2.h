// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #259 (C2): Deterministic edge-case test vectors and intermediate-stage
// + pre-quantization subband + opt-in frontend parity harness for the isolated
// CUDA Level-2 signed prescale-2 spatial wavelet.
//
// Every comparison checks all active samples of intermediate horizontal stages
// (horiz_low, horiz_high), pre-quantization 2D subbands (LL, LH, HL, HH),
// surrounding guard/padding sentinels, and full 3-level pyramids/packets, while
// reporting first_index, channel, band, level, seed, frame, and both scalar and
// CUDA values on any mismatch.

#pragma once

#include "../src/core/encoder_backend_selection.h"
#include "../src/cuda/filmscan3_cuda_stats.h"
#include "../src/cuda/wavelet_cuda_internal.h"
#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"
#include "hypercine/wavelet.h"

#include <cuda_runtime.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace hypercine { namespace cuda_level2_test {

using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;

constexpr int16_t kGuardSentinel = -12345;
constexpr std::size_t kGuardElements = 16; // 32 bytes (preserves 32-byte alignment)

inline void CheckCudaCall(cudaError_t err, const char* op) {
    if (err != cudaSuccess) {
        std::ostringstream out;
        out << op << ": " << cudaGetErrorString(err);
        throw std::runtime_error(out.str());
    }
}

[[noreturn]] inline void FailMismatch(
    const char* context,
    std::size_t first_index,
    int x,
    int y,
    int channel,
    int level,
    int band,
    const char* band_name,
    std::uint32_t seed,
    unsigned frame,
    int16_t scalar_val,
    int16_t cuda_val
) {
    std::ostringstream out;
    out << context
        << " mismatch: first_index=" << first_index
        << " (x=" << x << ",y=" << y << ")"
        << " channel=" << channel
        << " level=" << level
        << " band=" << band << "(" << band_name << ")"
        << " seed=0x" << std::hex << std::uppercase << std::setw(8) << std::setfill('0') << seed
        << std::dec << std::nouppercase
        << " frame=" << frame
        << " scalar=" << scalar_val
        << " cuda=" << cuda_val;
    throw std::runtime_error(out.str());
}

// Independent scalar C++ reference for Level-2 prescale-2 horizontal stage,
// matching src/cpu/standalone_frontend.cpp::ForwardLevel(in, 2, WaveletIsa::Scalar).
inline void ScalarForwardHorizontal26Prescale2(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* low_out, int low_stride,
    int16_t* high_out, int high_stride
) {
    auto floor_div4 = [](int v) -> int16_t {
        return static_cast<int16_t>(v >= 0 ? v / 4 : -((-v + 3) / 4));
    };
    const int scaled_stride = (width + 7) & ~7;
    AlignedVector<int16_t> scaled(static_cast<std::size_t>(scaled_stride) * height, 0);
    for (int y = 0; y < height; ++y) {
        const int16_t* row = src + static_cast<std::size_t>(y) * src_stride;
        int16_t* dst = scaled.data() + static_cast<std::size_t>(y) * scaled_stride;
        for (int x = 0; x < width; ++x) {
            dst[x] = floor_div4(static_cast<int>(row[x]) + 3);
        }
    }
    const HyperCineStatus st = HyperCine_ForwardHorizontal26_CPU(
        scaled.data(), width, height, scaled_stride,
        low_out, low_stride,
        high_out, high_stride
    );
    if (st != HYPERCINE_STATUS_SUCCESS) {
        throw std::runtime_error("ScalarForwardHorizontal26Prescale2 CPU horizontal failed");
    }
    const int half_w = width / 2;
    for (int y = 0; y < height; ++y) {
        const int16_t* row = src + static_cast<std::size_t>(y) * src_stride;
        int16_t* dst = low_out + static_cast<std::size_t>(y) * low_stride;
        for (int c = 0; c < half_w; ++c) {
            dst[c] = floor_div4(static_cast<int>(row[2 * c]) + static_cast<int>(row[2 * c + 1]) + 3);
        }
    }
}

enum class EdgePattern : int {
    Zero = 0,
    FlatPositive,
    FlatNegativeNonMult4,
    ImpulseLeftEven,
    ImpulseLeftOdd,
    ImpulseRightEven,
    ImpulseRightOdd,
    ImpulseTopBottomBorders,
    AlternatingExtremes,
    PairSumExtremes,
    BorderAccumulatorExtremes,
    SignedRoundingBoundaries,
    ExhaustiveMod4ResiduePairs,
    SeededRandom1337BeefFull16,
    SeededRandom1337BeefL1Range,
    Count
};

inline const char* EdgePatternName(EdgePattern p) noexcept {
    switch (p) {
    case EdgePattern::Zero: return "zero";
    case EdgePattern::FlatPositive: return "flat_pos_2045";
    case EdgePattern::FlatNegativeNonMult4: return "flat_neg_-2049";
    case EdgePattern::ImpulseLeftEven: return "impulse_left_x0";
    case EdgePattern::ImpulseLeftOdd: return "impulse_left_x1";
    case EdgePattern::ImpulseRightEven: return "impulse_right_w_minus_2";
    case EdgePattern::ImpulseRightOdd: return "impulse_right_w_minus_1";
    case EdgePattern::ImpulseTopBottomBorders: return "impulse_top_bottom";
    case EdgePattern::AlternatingExtremes: return "alternating_extremes";
    case EdgePattern::PairSumExtremes: return "pair_sum_extremes";
    case EdgePattern::BorderAccumulatorExtremes: return "border_accumulator_extremes";
    case EdgePattern::SignedRoundingBoundaries: return "signed_rounding_boundaries";
    case EdgePattern::ExhaustiveMod4ResiduePairs: return "exhaustive_mod4_residue_pairs";
    case EdgePattern::SeededRandom1337BeefFull16: return "prng_1337beef_full_int16";
    case EdgePattern::SeededRandom1337BeefL1Range: return "prng_1337beef_l1_range";
    case EdgePattern::Count: break;
    }
    return "unknown";
}

inline std::uint32_t FillEdgePlane(
    Plane& plane,
    EdgePattern pattern,
    unsigned frame = 0,
    int channel = 0
) {
    const std::uint32_t seed = 0x1337BEEFu ^ (frame * 0x9E3779B9u) ^
                               (static_cast<std::uint32_t>(channel) * 0x85EBCA6Bu) ^
                               (static_cast<std::uint32_t>(pattern) * 0xC2B2AE35u);
    std::fill(plane.pixels.begin(), plane.pixels.end(), kGuardSentinel);

    // Boundary table spanning +/- mod-4 and mod-8 rounding transitions and int16 limits.
    static constexpr int16_t kRoundingValues[] = {
        -32768, -32767, -32766, -32765, -32764,
        -2049, -1025, -1024, -1023,
        -17, -16, -15, -14, -13, -12, -11, -10, -9, -8, -7, -6, -5, -4, -3, -2, -1,
        0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17,
        1023, 1024, 1025, 2047, 2048, 2049,
        32764, 32765, 32766, 32767
    };
    static constexpr std::size_t kNumRounding = sizeof(kRoundingValues) / sizeof(kRoundingValues[0]);

    // Worst-case 6-tap border pattern maximizing |5*t0 - 11*t1 + 4*t2 + 4*t3 - t4 - t5|
    static constexpr int16_t kBorderExtremeRow[6] = {
        32767, -32768, 32767, 32767, -32768, -32768
    };

    std::uint32_t rng = seed;
    for (int y = 0; y < plane.height; ++y) {
        int16_t* row = plane.pixels.data() + static_cast<std::size_t>(y) * plane.stride;
        for (int x = 0; x < plane.width; ++x) {
            int16_t v = 0;
            switch (pattern) {
            case EdgePattern::Zero:
                v = 0;
                break;
            case EdgePattern::FlatPositive:
                v = 2045; // 2045 % 4 == 1; pair sum 4090 + 3 = 4093
                break;
            case EdgePattern::FlatNegativeNonMult4:
                v = -2049; // negative non-multiple of 4 (-2049 + 3 = -2046)
                break;
            case EdgePattern::ImpulseLeftEven:
                v = (x == 0) ? ((y & 1) ? -4093 : 4093) : 0;
                break;
            case EdgePattern::ImpulseLeftOdd:
                v = (x == 1) ? ((y & 1) ? 4095 : -4095) : 0;
                break;
            case EdgePattern::ImpulseRightEven:
                v = (x == plane.width - 2) ? ((y & 1) ? -4091 : 4091) : 0;
                break;
            case EdgePattern::ImpulseRightOdd:
                v = (x == plane.width - 1) ? ((y & 1) ? 4094 : -4094) : 0;
                break;
            case EdgePattern::ImpulseTopBottomBorders:
                if (y == 0 || y == plane.height - 1) v = (x & 1) ? -3333 : 3333;
                else if (y == 1 || y == plane.height - 2) v = (x & 1) ? 1777 : -1777;
                else v = 0;
                break;
            case EdgePattern::AlternatingExtremes:
                v = ((x + y) & 1) ? 32767 : -32768;
                break;
            case EdgePattern::PairSumExtremes:
                // Even pairs sum to +65534, odd pairs sum to -65536
                v = (((x / 2) + y) & 1) ? -32768 : 32767;
                break;
            case EdgePattern::BorderAccumulatorExtremes:
                if (x < 6) {
                    v = (y & 1) ? static_cast<int16_t>(-1 - kBorderExtremeRow[x]) : kBorderExtremeRow[x];
                } else if (x >= plane.width - 6) {
                    const int rx = plane.width - 1 - x;
                    v = (y & 1) ? kBorderExtremeRow[rx] : static_cast<int16_t>(-1 - kBorderExtremeRow[rx]);
                } else {
                    v = ((x & 2) != 0) ? 32767 : -32768;
                }
                break;
            case EdgePattern::SignedRoundingBoundaries:
                v = kRoundingValues[(static_cast<std::size_t>(x) + static_cast<std::size_t>(y) * 7u + frame) % kNumRounding];
                break;
            case EdgePattern::ExhaustiveMod4ResiduePairs: {
                // Sweep all pairs (a, b) from [-9..+9] across adjacent even/odd columns
                const int pair_idx = (y * (plane.width / 2) + (x / 2));
                const int a = (pair_idx % 19) - 9;
                const int b = ((pair_idx / 19) % 19) - 9;
                v = static_cast<int16_t>((x & 1) == 0 ? a : b);
                break;
            }
            case EdgePattern::SeededRandom1337BeefFull16:
                rng = rng * 1664525u + 1013904223u;
                v = static_cast<int16_t>(rng >> 16);
                break;
            case EdgePattern::SeededRandom1337BeefL1Range:
                rng = rng * 1664525u + 1013904223u;
                v = static_cast<int16_t>(static_cast<int>(rng % 8193u) - 2048);
                break;
            case EdgePattern::Count:
                break;
            }
            row[x] = v;
        }
    }
    return seed;
}

class ScopedDevI16 {
public:
    explicit ScopedDevI16(std::size_t elements) : elements_(elements) {
        CheckCudaCall(cudaMalloc(reinterpret_cast<void**>(&ptr_), elements * sizeof(int16_t)), "cudaMalloc");
    }
    ~ScopedDevI16() {
        if (ptr_) cudaFree(ptr_);
    }
    ScopedDevI16(const ScopedDevI16&) = delete;
    ScopedDevI16& operator=(const ScopedDevI16&) = delete;
    int16_t* data() const noexcept { return ptr_; }
    std::size_t size() const noexcept { return elements_; }
private:
    int16_t* ptr_ = nullptr;
    std::size_t elements_ = 0;
};

inline void CompareGuardedPlane(
    const char* context,
    const int16_t* expected, int expected_stride,
    const AlignedVector<int16_t>& actual_guarded, int actual_stride,
    int active_w, int active_h,
    int channel, int level, int band, const char* band_name,
    std::uint32_t seed, unsigned frame
) {
    for (std::size_t g = 0; g < kGuardElements; ++g) {
        if (actual_guarded[g] != kGuardSentinel) {
            FailMismatch(context, g, -1, -1, channel, level, band, band_name,
                         seed, frame, kGuardSentinel, actual_guarded[g]);
        }
        const std::size_t tail = actual_guarded.size() - kGuardElements + g;
        if (actual_guarded[tail] != kGuardSentinel) {
            FailMismatch(context, tail, -2, -2, channel, level, band, band_name,
                         seed, frame, kGuardSentinel, actual_guarded[tail]);
        }
    }
    const int16_t* actual = actual_guarded.data() + kGuardElements;
    for (int y = 0; y < active_h; ++y) {
        for (int x = 0; x < actual_stride; ++x) {
            const int16_t got = actual[static_cast<std::size_t>(y) * actual_stride + x];
            if (x < active_w) {
                const int16_t want = expected[static_cast<std::size_t>(y) * expected_stride + x];
                if (got != want) {
                    const std::size_t linear = static_cast<std::size_t>(y) * active_w + x;
                    FailMismatch(context, linear, x, y, channel, level, band, band_name,
                                 seed, frame, want, got);
                }
            } else if (got != kGuardSentinel) {
                const std::size_t linear = static_cast<std::size_t>(y) * actual_stride + x;
                FailMismatch("CUDA L2 stride padding overwrite", linear, x, y, channel, level,
                             band, band_name, seed, frame, kGuardSentinel, got);
            }
        }
    }
}

// 1. Transform-level edge-case matrix: compares EVERY active sample (and stride/guard
// sentinels) of BOTH intermediate horizontal buffers (horiz_low, horiz_high) AND all
// four pre-quantization 2D subbands (LL, LH, HL, HH) across minimum legal dimensions,
// odd workgroup/tile tails, and Reference + Optimized CUDA backends.
inline std::size_t RunLevel2EdgeCaseVectorSuite() {
    struct ShapeCase {
        int width;
        int height;
        int extra_stride;
    };
    static constexpr ShapeCase kShapes[] = {
        {6, 6, 0},       // minimum legal 2D 2-6 spatial wavelet dimensions
        {6, 8, 8},       // minimum width with padded stride
        {8, 6, 8},       // minimum height with padded stride
        {10, 10, 0},     // odd half-dimensions (5x5), < 16x16 reference block
        {16, 6, 0},      // exact 128x24 chroma Level-2 dimensions (16x6)!
        {18, 18, 8},     // 16 + 2 tail with padding
        {34, 34, 0},     // 32 + 2 warp tail & 16 + 1 half-dim reference block tail
        {64, 12, 8},     // exact 128x24 luma Level-2 dimensions (64x12) padded!
        {66, 38, 8},     // half_w=33, half_h=19 (32x16 vertical opt tile + 1 in X and Y)
        {130, 26, 0},    // half_w=65, half_h=13
        {258, 34, 8},    // half_w=129 (128+1 horizontal opt tile right-border fallback sx=2!)
        {514, 66, 16},   // 2x opt tile + 1 in both X and Y with wide stride padding
        {960, 540, 0}    // 1080p luma Level-2 plane
    };

    static constexpr HyperCineTransformBackend kBackends[] = {
        HYPERCINE_BACKEND_CUDA_REFERENCE,
        HYPERCINE_BACKEND_CUDA_OPTIMIZED
    };

    std::size_t cases_passed = 0;

    // Argument validation negative controls before running positive vectors.
    {
        ScopedDevI16 dummy(64);
        if (HyperCine_ForwardHorizontal26Prescale2_CUDA(
                HYPERCINE_BACKEND_CUDA_REFERENCE, nullptr, 8, 8, 8,
                dummy.data(), 4, dummy.data(), 4, nullptr) != HYPERCINE_STATUS_INVALID_ARGUMENT ||
            HyperCine_ForwardHorizontal26Prescale2_CUDA(
                HYPERCINE_BACKEND_CUDA_REFERENCE, dummy.data(), 4, 8, 8,
                dummy.data(), 2, dummy.data(), 2, nullptr) != HYPERCINE_STATUS_INVALID_ARGUMENT ||
            HyperCine_ForwardHorizontal26Prescale2_CUDA(
                HYPERCINE_BACKEND_CUDA_REFERENCE, dummy.data(), 7, 8, 8,
                dummy.data(), 3, dummy.data(), 3, nullptr) != HYPERCINE_STATUS_INVALID_ARGUMENT ||
            HyperCine_ForwardSpatial2DPrescale2_CUDA(
                HYPERCINE_BACKEND_CUDA_REFERENCE, dummy.data(), 8, 4, 8,
                dummy.data(), 4, dummy.data(), 4, dummy.data(), 4, dummy.data(), 4, nullptr) !=
                HYPERCINE_STATUS_INVALID_ARGUMENT) {
            throw std::runtime_error("CUDA prescale-2 entry points accepted an invalid argument");
        }
        ++cases_passed;
    }

    for (const auto backend : kBackends) {
        const char* bname = (backend == HYPERCINE_BACKEND_CUDA_OPTIMIZED)
            ? "CUDA_L2_OPTIMIZED"
            : "CUDA_L2_REFERENCE";

        for (const auto& shape : kShapes) {
            const int w = shape.width;
            const int h = shape.height;
            const int half_w = w / 2;
            const int half_h = h / 2;

            // Keep 960x540 focused on key boundary/random vectors so CTest runtime stays fast.
            const bool full_Frame = (w >= 960);

            Plane input(w, h);
            input.stride = ((w + 7) & ~7) + shape.extra_stride;
            input.pixels.assign(static_cast<std::size_t>(input.stride) * h, kGuardSentinel);

            const int h_stride = ((half_w + 7) & ~7) + shape.extra_stride;
            const int b_stride = ((half_w + 7) & ~7) + shape.extra_stride;

            ScopedDevI16 d_src(kGuardElements * 2 + static_cast<std::size_t>(input.stride) * h);
            ScopedDevI16 d_hlow(kGuardElements * 2 + static_cast<std::size_t>(h_stride) * h);
            ScopedDevI16 d_hhigh(kGuardElements * 2 + static_cast<std::size_t>(h_stride) * h);
            ScopedDevI16 d_ll(kGuardElements * 2 + static_cast<std::size_t>(b_stride) * half_h);
            ScopedDevI16 d_lh(kGuardElements * 2 + static_cast<std::size_t>(b_stride) * half_h);
            ScopedDevI16 d_hl(kGuardElements * 2 + static_cast<std::size_t>(b_stride) * half_h);
            ScopedDevI16 d_hh(kGuardElements * 2 + static_cast<std::size_t>(b_stride) * half_h);

            AlignedVector<int16_t> cpu_hlow(static_cast<std::size_t>(h_stride) * h, kGuardSentinel);
            AlignedVector<int16_t> cpu_hhigh(static_cast<std::size_t>(h_stride) * h, kGuardSentinel);

            AlignedVector<int16_t> gpu_hlow(d_hlow.size(), kGuardSentinel);
            AlignedVector<int16_t> gpu_hhigh(d_hhigh.size(), kGuardSentinel);
            AlignedVector<int16_t> gpu_ll(d_ll.size(), kGuardSentinel);
            AlignedVector<int16_t> gpu_lh(d_lh.size(), kGuardSentinel);
            AlignedVector<int16_t> gpu_hl(d_hl.size(), kGuardSentinel);
            AlignedVector<int16_t> gpu_hh(d_hh.size(), kGuardSentinel);

            for (int p = 0; p < static_cast<int>(EdgePattern::Count); ++p) {
                const auto pattern = static_cast<EdgePattern>(p);
                if (full_Frame &&
                    pattern != EdgePattern::SignedRoundingBoundaries &&
                    pattern != EdgePattern::AlternatingExtremes &&
                    pattern != EdgePattern::SeededRandom1337BeefL1Range) {
                    continue;
                }

                const unsigned frame = static_cast<unsigned>(p % 4);
                const int channel = p % 3;
                const std::uint32_t seed = FillEdgePlane(input, pattern, frame, channel);
                const auto saved_input = input.pixels;

                // Expected intermediate horizontal stage (scalar C++)
                ScalarForwardHorizontal26Prescale2(
                    input.pixels.data(), w, h, input.stride,
                    cpu_hlow.data(), h_stride,
                    cpu_hhigh.data(), h_stride
                );
                // Expected 2D pre-quantization subbands (independent scalar ForwardLevel(in, 2))
                const WaveletLevel cpu_2d = ForwardLevel(input, 2, WaveletIsa::Scalar);
                if (input.pixels != saved_input) {
                    throw std::runtime_error("scalar reference mutated input plane");
                }

                // Fill device buffers with guard sentinel before kernel execution
                AlignedVector<int16_t> src_guarded(d_src.size(), kGuardSentinel);
                std::copy(input.pixels.begin(), input.pixels.end(), src_guarded.begin() + kGuardElements);
                CheckCudaCall(cudaMemcpy(d_src.data(), src_guarded.data(),
                                         d_src.size() * sizeof(int16_t), cudaMemcpyHostToDevice),
                              "upload d_src");

                auto reset_dev = [](ScopedDevI16& buf, AlignedVector<int16_t>& host_mirror) {
                    std::fill(host_mirror.begin(), host_mirror.end(), kGuardSentinel);
                    CheckCudaCall(cudaMemcpy(buf.data(), host_mirror.data(),
                                             buf.size() * sizeof(int16_t), cudaMemcpyHostToDevice),
                                  "sentinel init");
                };
                reset_dev(d_hlow, gpu_hlow);
                reset_dev(d_hhigh, gpu_hhigh);
                reset_dev(d_ll, gpu_ll);
                reset_dev(d_lh, gpu_lh);
                reset_dev(d_hl, gpu_hl);
                reset_dev(d_hh, gpu_hh);

                // 1A. Test intermediate Horizontal Prescale-2 stage
                const HyperCineStatus st_h = HyperCine_ForwardHorizontal26Prescale2_CUDA(
                    backend,
                    d_src.data() + kGuardElements, w, h, input.stride,
                    d_hlow.data() + kGuardElements, h_stride,
                    d_hhigh.data() + kGuardElements, h_stride,
                    nullptr
                );
                if (st_h != HYPERCINE_STATUS_SUCCESS) {
                    throw std::runtime_error(std::string(bname) + " horizontal prescale-2 returned error");
                }
                CheckCudaCall(cudaDeviceSynchronize(), "sync horizontal prescale-2");
                CheckCudaCall(cudaMemcpy(gpu_hlow.data(), d_hlow.data(),
                                         d_hlow.size() * sizeof(int16_t), cudaMemcpyDeviceToHost),
                              "readback d_hlow");
                CheckCudaCall(cudaMemcpy(gpu_hhigh.data(), d_hhigh.data(),
                                         d_hhigh.size() * sizeof(int16_t), cudaMemcpyDeviceToHost),
                              "readback d_hhigh");

                const std::string ctx_h = std::string(bname) + " " + EdgePatternName(pattern) +
                                          " " + std::to_string(w) + "x" + std::to_string(h);
                CompareGuardedPlane(ctx_h.c_str(), cpu_hlow.data(), h_stride, gpu_hlow, h_stride,
                                    half_w, h, channel, 2, -1, "horiz_low", seed, frame);
                CompareGuardedPlane(ctx_h.c_str(), cpu_hhigh.data(), h_stride, gpu_hhigh, h_stride,
                                    half_w, h, channel, 2, -2, "horiz_high", seed, frame);

                // 1B. Test full 2D Spatial Prescale-2 pre-quantization subbands (LL, LH, HL, HH)
                const HyperCineStatus st_2d = HyperCine_ForwardSpatial2DPrescale2_CUDA(
                    backend,
                    d_src.data() + kGuardElements, w, h, input.stride,
                    d_ll.data() + kGuardElements, b_stride,
                    d_lh.data() + kGuardElements, b_stride,
                    d_hl.data() + kGuardElements, b_stride,
                    d_hh.data() + kGuardElements, b_stride,
                    nullptr
                );
                if (st_2d != HYPERCINE_STATUS_SUCCESS) {
                    throw std::runtime_error(std::string(bname) + " spatial 2D prescale-2 returned error");
                }
                CheckCudaCall(cudaDeviceSynchronize(), "sync spatial 2D prescale-2");
                CheckCudaCall(cudaMemcpy(gpu_ll.data(), d_ll.data(),
                                         d_ll.size() * sizeof(int16_t), cudaMemcpyDeviceToHost),
                              "readback d_ll");
                CheckCudaCall(cudaMemcpy(gpu_lh.data(), d_lh.data(),
                                         d_lh.size() * sizeof(int16_t), cudaMemcpyDeviceToHost),
                              "readback d_lh");
                CheckCudaCall(cudaMemcpy(gpu_hl.data(), d_hl.data(),
                                         d_hl.size() * sizeof(int16_t), cudaMemcpyDeviceToHost),
                              "readback d_hl");
                CheckCudaCall(cudaMemcpy(gpu_hh.data(), d_hh.data(),
                                         d_hh.size() * sizeof(int16_t), cudaMemcpyDeviceToHost),
                              "readback d_hh");

                CompareGuardedPlane(ctx_h.c_str(), cpu_2d.bands[0].pixels.data(), cpu_2d.bands[0].stride,
                                    gpu_ll, b_stride, half_w, half_h, channel, 2, 0, "LL", seed, frame);
                CompareGuardedPlane(ctx_h.c_str(), cpu_2d.bands[1].pixels.data(), cpu_2d.bands[1].stride,
                                    gpu_lh, b_stride, half_w, half_h, channel, 2, 1, "LH", seed, frame);
                CompareGuardedPlane(ctx_h.c_str(), cpu_2d.bands[2].pixels.data(), cpu_2d.bands[2].stride,
                                    gpu_hl, b_stride, half_w, half_h, channel, 2, 2, "HL", seed, frame);
                CompareGuardedPlane(ctx_h.c_str(), cpu_2d.bands[3].pixels.data(), cpu_2d.bands[3].stride,
                                    gpu_hh, b_stride, half_w, half_h, channel, 2, 3, "HH", seed, frame);
                ++cases_passed;
            }
        }
    }
    return cases_passed;
}

inline void CompareAuditPyramids(
    const FrontendFrame& cpu,
    const FrontendFrame& gpu,
    std::uint32_t seed,
    unsigned frame
) {
    static constexpr const char* kBandNames[4] = {"LL", "LH", "HL", "HH"};
    for (int c = 0; c < 3; ++c) {
        const Plane& ac = cpu.color[static_cast<std::size_t>(c)];
        const Plane& gc = gpu.color[static_cast<std::size_t>(c)];
        if (ac.width != gc.width || ac.height != gc.height) {
            throw std::runtime_error("audit color plane dimensions differ");
        }
        for (int y = 0; y < ac.height; ++y) {
            for (int x = 0; x < ac.width; ++x) {
                const int16_t sv = ac.pixels[static_cast<std::size_t>(y) * ac.stride + x];
                const int16_t gv = gc.pixels[static_cast<std::size_t>(y) * gc.stride + x];
                if (sv != gv) {
                    FailMismatch("Opt-in CUDA L2 color stage",
                                 static_cast<std::size_t>(y) * ac.width + x,
                                 x, y, c, 0, 0, "color", seed, frame, sv, gv);
                }
            }
        }
        for (int lv = 0; lv < 3; ++lv) {
            for (int b = 0; b < 4; ++b) {
                const Plane& ab = cpu.levels[static_cast<std::size_t>(c)][static_cast<std::size_t>(lv)].bands[static_cast<std::size_t>(b)];
                const Plane& gb = gpu.levels[static_cast<std::size_t>(c)][static_cast<std::size_t>(lv)].bands[static_cast<std::size_t>(b)];
                if (ab.width != gb.width || ab.height != gb.height) {
                    throw std::runtime_error("audit wavelet subband dimensions differ");
                }
                for (int y = 0; y < ab.height; ++y) {
                    for (int x = 0; x < ab.width; ++x) {
                        const int16_t sv = ab.pixels[static_cast<std::size_t>(y) * ab.stride + x];
                        const int16_t gv = gb.pixels[static_cast<std::size_t>(y) * gb.stride + x];
                        if (sv != gv) {
                            FailMismatch("Opt-in CUDA L2 pre-quantization subband",
                                         static_cast<std::size_t>(y) * ab.width + x,
                                         x, y, c, lv + 1, b, kBandNames[b], seed, frame, sv, gv);
                        }
                    }
                }
            }
        }
    }
}

// 2. Private opt-in frontend verification across BGRA8 and Native YUV422p10 Planes:
//    - Proves default CudaSessionFrontend keeps 6 spatial launches + 0 L2 launches.
//    - Proves opt-in CudaLevel2OptInFrontend executes 9 spatial launches + 3 L2 launches.
//    - Compares all 36 pre-quantization subbands, complete CFHD packets, 36 quant/scale
//      entries, 30 FNV-64 hashes, rate-control state, and mid-frame L2 failure rollback.
inline void VerifyOptInFrontendParityAndCounters() {
    static constexpr std::pair<int, int> kGeometries[] = {
        {128, 24}, {256, 256}, {1920, 1080}
    };
    const auto proc_total_before = ProcessCudaSpatialDispatchTotal();
    const auto proc_l2_before = ProcessCudaLevel2SpatialDispatchTotal();
    std::uint64_t expected_proc_delta = 0;
    std::uint64_t expected_proc_l2_delta = 0;

    for (const auto& shape : kGeometries) {
        const int w = shape.first;
        const int h = shape.second;
        const FilmScan3Geometry geometry{w, h, 0};
        const std::size_t bgra_stride = static_cast<std::size_t>(w) * 4 + 64;

        auto default_cuda = CudaSessionFrontend(geometry);
        auto optin_cuda = CudaLevel2OptInFrontend(geometry);
        auto scalar_cpu = CpuFrontend(geometry, WaveletIsa::Scalar, Cg709Isa::Scalar);

        if (!optin_cuda || optin_cuda->Backend() != FrontendBackend::Cuda) {
            throw std::runtime_error("CudaLevel2OptInFrontend did not report FrontendBackend::Cuda");
        }

        FilmScan3Encoder enc_default(geometry, WaveletIsa::Scalar);
        FilmScan3Encoder enc_optin(geometry, WaveletIsa::Scalar);
        FilmScan3Encoder enc_cpu(geometry, WaveletIsa::Scalar);
        FrontendAccess::Use(enc_default, default_cuda);
        FrontendAccess::Use(enc_optin, optin_cuda);
        FrontendAccess::Use(enc_cpu, scalar_cpu, hypercine::detail::CpuIsa::Scalar);

        const unsigned frames = (w == 1920) ? 2u : 3u;
        AlignedVector<uint8_t> bgra(bgra_stride * h, 0xa5);

        for (unsigned f = 0; f < frames; ++f) {
            const std::uint32_t seed = 0x1337BEEFu ^ (f * 0x9E3779B9u);
            std::uint32_t rng = seed;
            for (int y = 0; y < h; ++y) {
                auto* row = bgra.data() + static_cast<std::size_t>(y) * bgra_stride;
                for (int x = 0; x < w; ++x) {
                    rng = rng * 1664525u + 1013904223u;
                    row[4 * x + 0] = static_cast<uint8_t>(rng);
                    row[4 * x + 1] = static_cast<uint8_t>(rng >> 8);
                    row[4 * x + 2] = static_cast<uint8_t>(rng >> 16);
                    row[4 * x + 3] = 255;
                }
            }

            // Audit all 36 pre-quantization subbands on frame 0 (both BGRA8 and padded Native Planes)
            if (f == 0) {
                const auto d0 = CudaSpatialDispatchCount(*optin_cuda);
                const auto l2_0 = CudaLevel2SpatialDispatchCount(*optin_cuda);
                const auto cpu_pyr = scalar_cpu->Transform(bgra.data(), bgra.size(), w, h, bgra_stride, true);
                const auto gpu_pyr = optin_cuda->Transform(bgra.data(), bgra.size(), w, h, bgra_stride, true);
                if (CudaSpatialDispatchCount(*optin_cuda) - d0 != 9u ||
                    CudaLevel2SpatialDispatchCount(*optin_cuda) - l2_0 != 3u) {
                    throw std::runtime_error("opt-in BGRA Transform did not execute 9 total / 3 L2 CUDA dispatches");
                }
                expected_proc_delta += 9u;
                expected_proc_l2_delta += 3u;
                CompareAuditPyramids(cpu_pyr, gpu_pyr, seed, f);

                // Padded native YUV422p10 planes with -1 padding sentinel
                Planes native = ConvertFilmScan3Bgra(bgra.data(), bgra.size(), w, h, bgra_stride);
                Planes padded = native;
                for (std::size_t c = 0; c < 3; ++c) {
                    padded[c].stride += (c == 0) ? 16 : 8;
                    padded[c].pixels.assign(static_cast<std::size_t>(padded[c].stride) * padded[c].height, -1);
                    for (int y = 0; y < padded[c].height; ++y) {
                        std::copy_n(native[c].pixels.data() + static_cast<std::size_t>(y) * native[c].stride,
                                    native[c].width,
                                    padded[c].pixels.data() + static_cast<std::size_t>(y) * padded[c].stride);
                    }
                }
                const auto np_d0 = CudaSpatialDispatchCount(*optin_cuda);
                const auto np_l2_0 = CudaLevel2SpatialDispatchCount(*optin_cuda);
                const auto cpu_np_pyr = scalar_cpu->TransformPlanes(native, true);
                const auto gpu_np_pyr = optin_cuda->TransformPlanes(padded, true);
                if (CudaSpatialDispatchCount(*optin_cuda) - np_d0 != 9u ||
                    CudaLevel2SpatialDispatchCount(*optin_cuda) - np_l2_0 != 3u) {
                    throw std::runtime_error("opt-in TransformPlanes did not execute 9 total / 3 L2 CUDA dispatches");
                }
                expected_proc_delta += 9u;
                expected_proc_l2_delta += 3u;
                CompareAuditPyramids(cpu_np_pyr, gpu_np_pyr, seed, f);
            }

            // Mid-frame failure right before the first Level-2 launch (after 1 L1 launch)
            if (w == 128 && f == 1) {
                const auto committed = enc_optin.state();
                const auto b_tot = CudaSpatialDispatchCount(*optin_cuda);
                const auto b_l2 = CudaLevel2SpatialDispatchCount(*optin_cuda);
                ArmCudaMidframeFailureAfter(*optin_cuda, b_tot + 1);
                bool injected = false;
                try {
                    (void)enc_optin.Encode(bgra.data(), bgra.size(), bgra_stride);
                } catch (const std::runtime_error& err) {
                    injected = std::string(err.what()).find("CUDA FilmScan3 mid-frame failure: ") == 0;
                }
                ArmCudaMidframeFailureAfter(*optin_cuda, 0);
                if (!injected ||
                    CudaSpatialDispatchCount(*optin_cuda) != b_tot + 1 ||
                    CudaLevel2SpatialDispatchCount(*optin_cuda) != b_l2 ||
                    enc_optin.state().frame_index != committed.frame_index ||
                    enc_optin.state().fs_rate_limiter != committed.fs_rate_limiter ||
                    enc_optin.state().previous_sample_bytes != committed.previous_sample_bytes) {
                    throw std::runtime_error("opt-in L2 mid-frame failure injection or state rollback failed");
                }
                expected_proc_delta += 1u;
            }

            const auto def_before = CudaSpatialDispatchCount(*default_cuda);
            const auto def_l2_before = CudaLevel2SpatialDispatchCount(*default_cuda);
            const auto opt_before = CudaSpatialDispatchCount(*optin_cuda);
            const auto opt_l2_before = CudaLevel2SpatialDispatchCount(*optin_cuda);

            const auto cpu_frame = enc_cpu.Encode(bgra.data(), bgra.size(), bgra_stride);
            const auto def_frame = enc_default.Encode(bgra.data(), bgra.size(), bgra_stride);
            const auto opt_frame = enc_optin.Encode(bgra.data(), bgra.size(), bgra_stride);

            // Default contract MUST remain strictly 6 spatial dispatches and 0 L2 dispatches!
            if (CudaSpatialDispatchCount(*default_cuda) - def_before != 6u ||
                CudaLevel2SpatialDispatchCount(*default_cuda) - def_l2_before != 0u) {
                throw std::runtime_error("default CudaSessionFrontend 6-launch / 0-L2 contract changed!");
            }
            // Opt-in frontend MUST execute 9 spatial dispatches and 3 L2 dispatches!
            if (CudaSpatialDispatchCount(*optin_cuda) - opt_before != 9u ||
                CudaLevel2SpatialDispatchCount(*optin_cuda) - opt_l2_before != 3u) {
                throw std::runtime_error("opt-in CudaLevel2OptInFrontend did not execute 9 total / 3 L2 dispatches!");
            }
            expected_proc_delta += 6u + 9u;
            expected_proc_l2_delta += 3u;

            if (opt_frame.sample.empty() || opt_frame.sample != cpu_frame.sample ||
                def_frame.sample != cpu_frame.sample ||
                opt_frame.tables.quant != cpu_frame.tables.quant ||
                opt_frame.tables.scale != cpu_frame.tables.scale ||
                !FilmScan3FullCoefficientHashesEqual(opt_frame, cpu_frame) ||
                opt_frame.state.frame_index != cpu_frame.state.frame_index ||
                opt_frame.state.fs_rate_limiter != cpu_frame.state.fs_rate_limiter ||
                opt_frame.state.fs_overbitrate != cpu_frame.state.fs_overbitrate ||
                opt_frame.state.previous_sample_bytes != cpu_frame.state.previous_sample_bytes) {
                throw std::runtime_error("opt-in CUDA Level-2 packet, tables, hashes or state differed from scalar CPU");
            }
        }
    }

    if (ProcessCudaSpatialDispatchTotal() - proc_total_before != expected_proc_delta ||
        ProcessCudaLevel2SpatialDispatchTotal() - proc_l2_before != expected_proc_l2_delta) {
        throw std::runtime_error("process-wide CUDA total/L2 dispatch counters did not match executed launches");
    }
}

}} // namespace hypercine::cuda_level2_test
