// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "hypercine/wavelet.h"
#include "../core/scoped_launch.h"
#include <array>
#include <system_error>
#include <atomic>
#include <cstddef>
#include <thread>
#include <vector>
#include <cstring>
#include <cstdlib>
#include <limits>
#include <new>
#include <stdexcept>

namespace {

// The scalar kernels below use int row offsets. Validate the entire active
// extent before any arithmetic, allocation or store, including output planes.
// Callers still own the buffers and must provide the declared storage.
bool CpuPlaneExtentFits(int columns, int rows, int stride) noexcept {
    if (columns <= 0 || rows <= 0 || stride < columns) return false;
    constexpr auto int_limit = static_cast<std::size_t>((std::numeric_limits<int>::max)());
    constexpr auto pointer_limit = static_cast<std::size_t>(
        (std::numeric_limits<std::ptrdiff_t>::max)()) / sizeof(int16_t);
    constexpr auto limit = int_limit < pointer_limit ? int_limit : pointer_limit;
    return static_cast<std::size_t>(columns) <= limit &&
        static_cast<std::size_t>(rows - 1) <=
            (limit - static_cast<std::size_t>(columns)) / static_cast<std::size_t>(stride);
}

// C++17 signed shifts are implementation-defined; use exact floor division.
inline int32_t FloorDivide8(int32_t value) { return value>=0 ? value/8 : -((-value+7)/8); }

inline int16_t Saturate16S(int32_t val) {
    if (val > 32767) return 32767;
    if (val < -32768) return -32768;
    return static_cast<int16_t>(val);
}

} // anonymous namespace

// ---------------------------------------------------------------------------
// ARM64 NEON path (issue #70). Bit-exact against the scalar kernels above.
//
// Two identities make this vectorisable without changing a single result:
//
//   Saturate16S(v)  == vqmovn_s32(v)            (saturating narrow, exactly)
//   FloorDivide8(v) == v >> 3                  (arithmetic shift == floor
//                                               division by 8 for all int32)
//
// The interior horizontal highpass is -in[x-2]-in[x-1]+in[x+2]+in[x+3]. With
// x = 2c and pair[k] = in[2k]+in[2k+1] (the unclamped terms the lowpass already
// forms) that is exactly pair[c+1] - pair[c-1]. The remaining taps are
// +in[x] - in[x+1], which is even[c] - odd[c]. Interior vertical rows use the
// same shape over whole rows.
//
// Border coefficients stay scalar on purpose: there are two of them per row (or
// two whole rows in the vertical pass) and their taps fall outside the interior
// identity, so vectorising them would risk correctness for no measurable gain.
// ---------------------------------------------------------------------------
#if defined(__ARM_NEON)
#include <arm_neon.h>

namespace {

// Process-wide dispatch state, deliberately atomic.
//
// Several encoder sessions can run concurrently, and a plain bool here is a data
// race as soon as one session flips the switch while another reads it. Making it
// atomic fixes the race, but it does NOT make the setting per-session: session A
// can still change which kernel session B runs. That limitation is why the header
// documents this as a process-wide default and not as the final architecture.
std::atomic<bool> g_neon_enabled{true};

// FloorDivide8(v + 4) in the scalar code is exactly (v + 4) >> 3.
inline int32x4_t Shift8x4(int32x4_t v) { return vshrq_n_s32(v, 3); }

} // anonymous namespace

bool HyperCine_IsNEONWaveletAvailable(void) { return true; } // baseline on arm64
void HyperCine_SetNEONWaveletEnabled(bool enabled) {
    g_neon_enabled.store(enabled, std::memory_order_release);
}
bool HyperCine_IsNEONWaveletEnabled(void) {
    return g_neon_enabled.load(std::memory_order_acquire);
}

// The public entry validates every extent and reserves the scratch before
// calling a strip. Workers therefore cannot run out of memory after a peer
// has started writing output.
static void ForwardHorizontalNeonStrip(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride, int16_t* highpass, int high_stride,
    int32_t* pair
) noexcept {
    const int half_w = width / 2;
    for (int y = 0; y < height; ++y) {
        const int16_t* in_row = src + y * src_stride;
        int16_t* low_row = lowpass + y * low_stride;
        int16_t* high_row = highpass + y * high_stride;

        // Pass 1: deinterleave, form pair sums, write saturating lowpass.
        int c = 0;
        for (; c + 8 <= half_w; c += 8) {
            const int16x8x2_t ab = vld2q_s16(in_row + 2 * c);
            const int32x4_t p_lo = vaddq_s32(vmovl_s16(vget_low_s16(ab.val[0])),
                                             vmovl_s16(vget_low_s16(ab.val[1])));
            const int32x4_t p_hi = vaddq_s32(vmovl_s16(vget_high_s16(ab.val[0])),
                                             vmovl_s16(vget_high_s16(ab.val[1])));
            vst1q_s32(pair + c, p_lo);
            vst1q_s32(pair + c + 4, p_hi);
            vst1q_s16(low_row + c, vqmovn_high_s32(vqmovn_s32(p_lo), p_hi));
        }
        for (; c < half_w; ++c) {
            const int32_t p = static_cast<int32_t>(in_row[2 * c]) + in_row[2 * c + 1];
            pair[c] = p;
            low_row[c] = Saturate16S(p);
        }

        // Pass 2: interior highpass, 8 lanes per step.
        // sum = ((pair[c+1] - pair[c-1] + 4) >> 3) + even[c] - odd[c]
        const int interior_end = half_w - 1; // exclusive: last is a border case
        c = 1;
        for (; c + 8 <= interior_end; c += 8) {
            const int32x4_t prev_lo = vld1q_s32(pair + c - 1);
            const int32x4_t prev_hi = vld1q_s32(pair + c + 3);
            const int32x4_t next_lo = vld1q_s32(pair + c + 1);
            const int32x4_t next_hi = vld1q_s32(pair + c + 5);

            const int32x4_t hp_lo = Shift8x4(vaddq_s32(vsubq_s32(next_lo, prev_lo),
                                                        vdupq_n_s32(4)));
            const int32x4_t hp_hi = Shift8x4(vaddq_s32(vsubq_s32(next_hi, prev_hi),
                                                        vdupq_n_s32(4)));

            const int16x8x2_t ab = vld2q_s16(in_row + 2 * c);
            const int32x4_t diff_lo = vsubq_s32(vmovl_s16(vget_low_s16(ab.val[0])),
                                                vmovl_s16(vget_low_s16(ab.val[1])));
            const int32x4_t diff_hi = vsubq_s32(vmovl_s16(vget_high_s16(ab.val[0])),
                                                vmovl_s16(vget_high_s16(ab.val[1])));

            const int32x4_t sum_lo = vaddq_s32(hp_lo, diff_lo);
            const int32x4_t sum_hi = vaddq_s32(hp_hi, diff_hi);
            vst1q_s16(high_row + c, vqmovn_high_s32(vqmovn_s32(sum_lo), sum_hi));
        }
        for (; c < interior_end; ++c) {
            int32_t hp = -pair[c - 1] + pair[c + 1];
            hp = FloorDivide8(hp + 4);
            high_row[c] = Saturate16S(hp + static_cast<int32_t>(in_row[2 * c])
                                         - static_cast<int32_t>(in_row[2 * c + 1]));
        }

        // Pass 3: the two border coefficients, scalar.
        {
            const int32_t sum = 5 * static_cast<int32_t>(in_row[0])
                              - 11 * static_cast<int32_t>(in_row[1])
                              + 4 * static_cast<int32_t>(in_row[2])
                              + 4 * static_cast<int32_t>(in_row[3])
                              - static_cast<int32_t>(in_row[4])
                              - static_cast<int32_t>(in_row[5]);
            high_row[0] = Saturate16S(FloorDivide8(sum + 4));
        }
        {
            const int x = (half_w - 1) * 2;
            const int32_t sum = 11 * static_cast<int32_t>(in_row[x])
                              - 5 * static_cast<int32_t>(in_row[x + 1])
                              - 4 * static_cast<int32_t>(in_row[x - 1])
                              - 4 * static_cast<int32_t>(in_row[x - 2])
                              + static_cast<int32_t>(in_row[x - 3])
                              + static_cast<int32_t>(in_row[x - 4]);
            high_row[half_w - 1] = Saturate16S(FloorDivide8(sum + 4));
        }
    }
}

HyperCineStatus HyperCine_ForwardHorizontal26_NEON(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
) {
    // Public pointers, geometry and strides are checked before any strip
    // pointer is formed. A null base plus a wide y offset is not a status
    // return if the arithmetic happens first.
    if (!src || !lowpass || !highpass) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height <= 0) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CpuPlaneExtentFits(width, height, src_stride) ||
        !CpuPlaneExtentFits(width / 2, height, low_stride) ||
        !CpuPlaneExtentFits(width / 2, height, high_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
    // Each row carries its own borders, so horizontal strips do not share
    // coefficients. 1920-wide levels pay for the join; narrower ones stay
    // on the single core that already fits in L2.
    using namespace hypercine::standalone::detail;
    try {
        const auto half_w = static_cast<std::size_t>(width / 2);
        if (width >= 1920 && height >= 512) {
            constexpr unsigned threads = 8;
            std::array<std::vector<int32_t>, threads> scratch;
            const int fault = HorizontalNeonScratchFault().exchange(0, std::memory_order_relaxed);
            for (unsigned t = 0; t < threads; ++t) {
                if (fault > 0 && static_cast<int>(t) == fault) throw std::bad_alloc();
                scratch[t].resize(half_w);
            }
            const int base = height / static_cast<int>(threads);
            LaunchJoin(LaunchSite::HorizontalNeon, threads, [&](unsigned t) {
                const int y0 = static_cast<int>(t) * base;
                const int y1 = (t + 1 == threads) ? height : y0 + base;
                ForwardHorizontalNeonStrip(
                    src + static_cast<std::ptrdiff_t>(y0) * src_stride, width, y1 - y0, src_stride,
                    lowpass + static_cast<std::ptrdiff_t>(y0) * low_stride, low_stride,
                    highpass + static_cast<std::ptrdiff_t>(y0) * high_stride, high_stride, scratch[t].data());
            });
        } else {
            std::vector<int32_t> pair(half_w);
            ForwardHorizontalNeonStrip(src, width, height, src_stride, lowpass, low_stride,
                                      highpass, high_stride, pair.data());
        }
        return HYPERCINE_STATUS_SUCCESS;
    } catch (const LaunchFailure&) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    } catch (const std::system_error&) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    } catch (const std::bad_alloc&) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    } catch (const std::length_error&) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    }
}

HyperCineStatus HyperCine_ForwardVertical26_NEON(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
) {
    if (!src || !lowpass || !highpass) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (height < 6 || (height % 2) != 0 || width <= 0) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (src_stride < width || low_stride < width || high_stride < width) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
    if (!CpuPlaneExtentFits(width, height, src_stride) ||
        !CpuPlaneExtentFits(width, height / 2, low_stride) ||
        !CpuPlaneExtentFits(width, height / 2, high_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int half_h = height / 2;

    auto vertical_rows = [&](int r_begin, int r_end) {
    for (int r = r_begin; r < r_end; ++r) {
        const int y = r * 2;
        const int16_t* row0 = src + y * src_stride;
        const int16_t* row1 = src + (y + 1) * src_stride;
        int16_t* low_row = lowpass + r * low_stride;
        int16_t* high_row = highpass + r * high_stride;

        if (r == 0 || r == half_h - 1) {
            // Border rows: whole row scalar, matching the reference exactly.
            const bool top = (r == 0);
            for (int x = 0; x < width; ++x) {
                low_row[x] = Saturate16S(static_cast<int32_t>(row0[x]) + row1[x]);
                int32_t sum;
                if (top) {
                    sum = 5 * static_cast<int32_t>(src[x])
                        - 11 * static_cast<int32_t>(src[src_stride + x])
                        + 4 * static_cast<int32_t>(src[2 * src_stride + x])
                        + 4 * static_cast<int32_t>(src[3 * src_stride + x])
                        - static_cast<int32_t>(src[4 * src_stride + x])
                        - static_cast<int32_t>(src[5 * src_stride + x]);
                } else {
                    sum = 11 * static_cast<int32_t>(row0[x])
                        - 5 * static_cast<int32_t>(row1[x])
                        - 4 * static_cast<int32_t>(src[(y - 1) * src_stride + x])
                        - 4 * static_cast<int32_t>(src[(y - 2) * src_stride + x])
                        + static_cast<int32_t>(src[(y - 3) * src_stride + x])
                        + static_cast<int32_t>(src[(y - 4) * src_stride + x]);
                }
                high_row[x] = Saturate16S(FloorDivide8(sum + 4));
            }
            continue;
        }

        const int16_t* m2 = src + (y - 2) * src_stride;
        const int16_t* m1 = src + (y - 1) * src_stride;
        const int16_t* p2 = src + (y + 2) * src_stride;
        const int16_t* p3 = src + (y + 3) * src_stride;

        int x = 0;
        for (; x + 8 <= width; x += 8) {
            const int16x8_t s0 = vld1q_s16(row0 + x);
            const int16x8_t s1 = vld1q_s16(row1 + x);

            const int32x4_t p_lo = vaddq_s32(vmovl_s16(vget_low_s16(s0)),
                                             vmovl_s16(vget_low_s16(s1)));
            const int32x4_t p_hi = vaddq_s32(vmovl_s16(vget_high_s16(s0)),
                                             vmovl_s16(vget_high_s16(s1)));
            vst1q_s16(low_row + x, vqmovn_high_s32(vqmovn_s32(p_lo), p_hi));

            const int16x8_t a = vld1q_s16(m2 + x);
            const int16x8_t b = vld1q_s16(m1 + x);
            const int16x8_t c = vld1q_s16(p2 + x);
            const int16x8_t d = vld1q_s16(p3 + x);

            const int32x4_t hp_lo = Shift8x4(vaddq_s32(
                vsubq_s32(vaddq_s32(vmovl_s16(vget_low_s16(c)), vmovl_s16(vget_low_s16(d))),
                          vaddq_s32(vmovl_s16(vget_low_s16(a)), vmovl_s16(vget_low_s16(b)))),
                vdupq_n_s32(4)));
            const int32x4_t hp_hi = Shift8x4(vaddq_s32(
                vsubq_s32(vaddq_s32(vmovl_s16(vget_high_s16(c)), vmovl_s16(vget_high_s16(d))),
                          vaddq_s32(vmovl_s16(vget_high_s16(a)), vmovl_s16(vget_high_s16(b)))),
                vdupq_n_s32(4)));

            const int32x4_t sum_lo = vaddq_s32(hp_lo, vsubq_s32(vmovl_s16(vget_low_s16(s0)),
                                                                vmovl_s16(vget_low_s16(s1))));
            const int32x4_t sum_hi = vaddq_s32(hp_hi, vsubq_s32(vmovl_s16(vget_high_s16(s0)),
                                                                vmovl_s16(vget_high_s16(s1))));
            vst1q_s16(high_row + x, vqmovn_high_s32(vqmovn_s32(sum_lo), sum_hi));
        }
        for (; x < width; ++x) {
            low_row[x] = Saturate16S(static_cast<int32_t>(row0[x]) + row1[x]);
            int32_t sum = -static_cast<int32_t>(m2[x])
                          - static_cast<int32_t>(m1[x])
                          + static_cast<int32_t>(p2[x])
                          + static_cast<int32_t>(p3[x]);
            sum = FloorDivide8(sum + 4) + static_cast<int32_t>(row0[x]) - row1[x];
            high_row[x] = Saturate16S(sum);
        }
    }
    };
    // Output rows do not depend on each other. r == 0 and r == half_h - 1
    // stay the real borders, so a strip edge does not grow a new one.
    if (width >= 960 && half_h >= 768) {
        constexpr unsigned threads = 8;
        const int base = half_h / static_cast<int>(threads);
        try {
            hypercine::standalone::detail::LaunchJoin(
                hypercine::standalone::detail::LaunchSite::VerticalNeon, threads,
                [&](unsigned t) {
                    const int r0 = static_cast<int>(t) * base;
                    const int r1 = (t + 1 == threads) ? half_h : r0 + base;
                    vertical_rows(r0, r1);
                });
        } catch (const hypercine::standalone::detail::LaunchFailure&) {
            return HYPERCINE_STATUS_OUT_OF_MEMORY;
        } catch (const std::system_error&) {
            return HYPERCINE_STATUS_OUT_OF_MEMORY;
        }
    } else {
        vertical_rows(0, half_h);
    }
    return HYPERCINE_STATUS_SUCCESS;
}

namespace {

// Interior inverse, 8 coefficients. Scalar form, in order:
//   even = (((lm - lp) + 4) >> 3) + lc + hc;  result = sat(even >> 1)
//   odd  = (((lp - lm) + 4) >> 3) + lc - hc;  result = sat(odd >> 1)
// vshr is the arithmetic shift the scalar `>>` already uses. The add happens
// before the final shift; narrowing saturates only the shifted result.
inline void InverseInterior8(int16x8_t low_m, int16x8_t low_c, int16x8_t low_p, int16x8_t high_c,
                             int16x8_t* even_out, int16x8_t* odd_out) {
    const int32x4_t four = vdupq_n_s32(4);
    const int32x4_t lm_lo = vmovl_s16(vget_low_s16(low_m));
    const int32x4_t lm_hi = vmovl_s16(vget_high_s16(low_m));
    const int32x4_t lc_lo = vmovl_s16(vget_low_s16(low_c));
    const int32x4_t lc_hi = vmovl_s16(vget_high_s16(low_c));
    const int32x4_t lp_lo = vmovl_s16(vget_low_s16(low_p));
    const int32x4_t lp_hi = vmovl_s16(vget_high_s16(low_p));
    const int32x4_t hc_lo = vmovl_s16(vget_low_s16(high_c));
    const int32x4_t hc_hi = vmovl_s16(vget_high_s16(high_c));

    const int32x4_t even_lo = vshrq_n_s32(vaddq_s32(
        vshrq_n_s32(vaddq_s32(vsubq_s32(lm_lo, lp_lo), four), 3),
        vaddq_s32(lc_lo, hc_lo)), 1);
    const int32x4_t even_hi = vshrq_n_s32(vaddq_s32(
        vshrq_n_s32(vaddq_s32(vsubq_s32(lm_hi, lp_hi), four), 3),
        vaddq_s32(lc_hi, hc_hi)), 1);
    const int32x4_t odd_lo = vshrq_n_s32(vaddq_s32(
        vshrq_n_s32(vaddq_s32(vsubq_s32(lp_lo, lm_lo), four), 3),
        vsubq_s32(lc_lo, hc_lo)), 1);
    const int32x4_t odd_hi = vshrq_n_s32(vaddq_s32(
        vshrq_n_s32(vaddq_s32(vsubq_s32(lp_hi, lm_hi), four), 3),
        vsubq_s32(lc_hi, hc_hi)), 1);
    *even_out = vqmovn_high_s32(vqmovn_s32(even_lo), even_hi);
    *odd_out = vqmovn_high_s32(vqmovn_s32(odd_lo), odd_hi);
}

inline void InverseLeadingScalar(int32_t l0, int32_t l1, int32_t l2, int32_t high,
                                 int16_t* even, int16_t* odd) {
    int32_t e = (11 * l0 - 4 * l1 + 1 * l2 + 4) >> 3;
    e += high;
    int32_t o = (5 * l0 + 4 * l1 - 1 * l2 + 4) >> 3;
    o -= high;
    *even = Saturate16S(e >> 1);
    *odd = Saturate16S(o >> 1);
}

inline void InverseTrailingScalar(int32_t l2, int32_t l1, int32_t l0, int32_t high,
                                  int16_t* even, int16_t* odd) {
    int32_t e = (5 * l0 + 4 * l1 - 1 * l2 + 4) >> 3;
    e += high;
    int32_t o = (11 * l0 - 4 * l1 + 1 * l2 + 4) >> 3;
    o -= high;
    *even = Saturate16S(e >> 1);
    *odd = Saturate16S(o >> 1);
}

inline void InverseInteriorScalar(int32_t prev, int32_t cur, int32_t next, int32_t high,
                                  int16_t* even, int16_t* odd) {
    int32_t e = (prev - next + 4) >> 3;
    e += cur + high;
    int32_t o = (-prev + next + 4) >> 3;
    o += cur - high;
    *even = Saturate16S(e >> 1);
    *odd = Saturate16S(o >> 1);
}

void InverseHorizontalRowNEON(const int16_t* low_row, const int16_t* high_row,
                              int width, int16_t* out_row) {
    int16_t even, odd;
    InverseLeadingScalar(low_row[0], low_row[1], low_row[2], high_row[0], &even, &odd);
    out_row[0] = even;
    out_row[1] = odd;

    int c = 1;
    const int interior_end = width - 1;
    for (; c + 8 <= interior_end; c += 8) {
        int16x8_t even8, odd8;
        InverseInterior8(vld1q_s16(low_row + c - 1), vld1q_s16(low_row + c),
                         vld1q_s16(low_row + c + 1), vld1q_s16(high_row + c),
                         &even8, &odd8);
        int16x8x2_t interleaved;
        interleaved.val[0] = even8;
        interleaved.val[1] = odd8;
        vst2q_s16(out_row + 2 * c, interleaved);
    }
    for (; c < interior_end; ++c) {
        InverseInteriorScalar(low_row[c - 1], low_row[c], low_row[c + 1], high_row[c],
                              &even, &odd);
        out_row[2 * c] = even;
        out_row[2 * c + 1] = odd;
    }

    const int last = width - 1;
    InverseTrailingScalar(low_row[last - 2], low_row[last - 1], low_row[last], high_row[last],
                          &even, &odd);
    out_row[2 * last] = even;
    out_row[2 * last + 1] = odd;
}

void InverseVerticalNEON(const int16_t* lowpass, int low_stride,
                         const int16_t* highpass, int high_stride,
                         int width, int height,
                         int16_t* dst, int dst_stride) {
    for (int r = 0; r < height; ++r) {
        int16_t* even_row = dst + (2 * r) * dst_stride;
        int16_t* odd_row = dst + (2 * r + 1) * dst_stride;
        if (r == 0 || r == height - 1) {
            for (int x = 0; x < width; ++x) {
                int16_t even, odd;
                if (r == 0) {
                    InverseLeadingScalar(lowpass[x],
                                         lowpass[low_stride + x],
                                         lowpass[2 * low_stride + x],
                                         highpass[x],
                                         &even, &odd);
                } else {
                    InverseTrailingScalar(lowpass[(r - 2) * low_stride + x],
                                          lowpass[(r - 1) * low_stride + x],
                                          lowpass[r * low_stride + x],
                                          highpass[r * high_stride + x],
                                          &even, &odd);
                }
                even_row[x] = even;
                odd_row[x] = odd;
            }
            continue;
        }

        const int16_t* low_m = lowpass + (r - 1) * low_stride;
        const int16_t* low_c = lowpass + r * low_stride;
        const int16_t* low_p = lowpass + (r + 1) * low_stride;
        const int16_t* high_c = highpass + r * high_stride;
        int x = 0;
        for (; x + 8 <= width; x += 8) {
            int16x8_t even8, odd8;
            InverseInterior8(vld1q_s16(low_m + x), vld1q_s16(low_c + x),
                             vld1q_s16(low_p + x), vld1q_s16(high_c + x),
                             &even8, &odd8);
            vst1q_s16(even_row + x, even8);
            vst1q_s16(odd_row + x, odd8);
        }
        for (; x < width; ++x) {
            int16_t even, odd;
            InverseInteriorScalar(low_m[x], low_c[x], low_p[x], high_c[x], &even, &odd);
            even_row[x] = even;
            odd_row[x] = odd;
        }
    }
}

} // namespace

#else

bool HyperCine_IsNEONWaveletAvailable(void) { return false; }
void HyperCine_SetNEONWaveletEnabled(bool) {}
bool HyperCine_IsNEONWaveletEnabled(void) { return false; }
HyperCineStatus HyperCine_ForwardHorizontal26_NEON(
    const int16_t*, int, int, int, int16_t*, int, int16_t*, int)
{ return HYPERCINE_STATUS_NOT_SUPPORTED; }
HyperCineStatus HyperCine_ForwardVertical26_NEON(
    const int16_t*, int, int, int, int16_t*, int, int16_t*, int)
{ return HYPERCINE_STATUS_NOT_SUPPORTED; }

#endif

HyperCineStatus HyperCine_ForwardHorizontal26_CPU(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
) {
    if (!src || !lowpass || !highpass) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height <= 0) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CpuPlaneExtentFits(width, height, src_stride) ||
        !CpuPlaneExtentFits(width / 2, height, low_stride) ||
        !CpuPlaneExtentFits(width / 2, height, high_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int half_w = width / 2;

    for (int y = 0; y < height; ++y) {
        const int16_t* in_row = src + y * src_stride;
        int16_t* low_row = lowpass + y * low_stride;
        int16_t* high_row = highpass + y * high_stride;

        for (int c = 0; c < half_w; ++c) {
            const int x = c * 2;

            // Lowpass: sum of adjacent pair
            int32_t low_sum = static_cast<int32_t>(in_row[x]) + static_cast<int32_t>(in_row[x + 1]);
            low_row[c] = Saturate16S(low_sum);

            // Highpass: 2-6 biorthogonal wavelet filter
            if (c == 0) {
                // Left border filter: [5, -11, 4, 4, -1, -1] / 8
                int32_t sum = 5 * static_cast<int32_t>(in_row[0])
                            - 11 * static_cast<int32_t>(in_row[1])
                            + 4 * static_cast<int32_t>(in_row[2])
                            + 4 * static_cast<int32_t>(in_row[3])
                            - 1 * static_cast<int32_t>(in_row[4])
                            - 1 * static_cast<int32_t>(in_row[5]);
                sum = FloorDivide8(sum + 4);
                high_row[0] = Saturate16S(sum);
            } else if (c < half_w - 1) {
                // Interior filter: [-1, -1, 8, -8, 1, 1] / 8
                int32_t hp_sum = - static_cast<int32_t>(in_row[x - 2])
                                 - static_cast<int32_t>(in_row[x - 1])
                                 + static_cast<int32_t>(in_row[x + 2])
                                 + static_cast<int32_t>(in_row[x + 3]);
                hp_sum = FloorDivide8(hp_sum + 4);
                int32_t sum = hp_sum + static_cast<int32_t>(in_row[x]) - static_cast<int32_t>(in_row[x + 1]);
                high_row[c] = Saturate16S(sum);
            } else {
                // Right border filter: [1, 1, -4, -4, 11, -5] / 8
                int32_t sum = 11 * static_cast<int32_t>(in_row[x])
                            - 5 * static_cast<int32_t>(in_row[x + 1])
                            - 4 * static_cast<int32_t>(in_row[x - 1])
                            - 4 * static_cast<int32_t>(in_row[x - 2])
                            + 1 * static_cast<int32_t>(in_row[x - 3])
                            + 1 * static_cast<int32_t>(in_row[x - 4]);
                sum = FloorDivide8(sum + 4);
                high_row[c] = Saturate16S(sum);
            }
        }
    }

    return HYPERCINE_STATUS_SUCCESS;
}

HyperCineStatus HyperCine_ForwardVertical26_CPU(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
) {
    if (!src || !lowpass || !highpass) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (height < 6 || (height % 2) != 0 || width <= 0) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CpuPlaneExtentFits(width, height, src_stride) ||
        !CpuPlaneExtentFits(width, height / 2, low_stride) ||
        !CpuPlaneExtentFits(width, height / 2, high_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int half_h = height / 2;

    for (int r = 0; r < half_h; ++r) {
        const int y = r * 2;
        int16_t* low_row = lowpass + r * low_stride;
        int16_t* high_row = highpass + r * high_stride;

        for (int x = 0; x < width; ++x) {
            // Lowpass: sum of adjacent pair in column
            int32_t low_sum = static_cast<int32_t>(src[y * src_stride + x])
                            + static_cast<int32_t>(src[(y + 1) * src_stride + x]);
            low_row[x] = Saturate16S(low_sum);

            // Highpass
            if (r == 0) {
                // Top border filter
                int32_t sum = 5 * static_cast<int32_t>(src[0 * src_stride + x])
                            - 11 * static_cast<int32_t>(src[1 * src_stride + x])
                            + 4 * static_cast<int32_t>(src[2 * src_stride + x])
                            + 4 * static_cast<int32_t>(src[3 * src_stride + x])
                            - 1 * static_cast<int32_t>(src[4 * src_stride + x])
                            - 1 * static_cast<int32_t>(src[5 * src_stride + x]);
                sum = FloorDivide8(sum + 4);
                high_row[x] = Saturate16S(sum);
            } else if (r < half_h - 1) {
                // Interior filter
                int32_t hp_sum = - static_cast<int32_t>(src[(y - 2) * src_stride + x])
                                 - static_cast<int32_t>(src[(y - 1) * src_stride + x])
                                 + static_cast<int32_t>(src[(y + 2) * src_stride + x])
                                 + static_cast<int32_t>(src[(y + 3) * src_stride + x]);
                hp_sum = FloorDivide8(hp_sum + 4);
                int32_t sum = hp_sum + static_cast<int32_t>(src[y * src_stride + x])
                                     - static_cast<int32_t>(src[(y + 1) * src_stride + x]);
                high_row[x] = Saturate16S(sum);
            } else {
                // Bottom border filter
                int32_t sum = 11 * static_cast<int32_t>(src[y * src_stride + x])
                            - 5 * static_cast<int32_t>(src[(y + 1) * src_stride + x])
                            - 4 * static_cast<int32_t>(src[(y - 1) * src_stride + x])
                            - 4 * static_cast<int32_t>(src[(y - 2) * src_stride + x])
                            + 1 * static_cast<int32_t>(src[(y - 3) * src_stride + x])
                            + 1 * static_cast<int32_t>(src[(y - 4) * src_stride + x]);
                sum = FloorDivide8(sum + 4);
                high_row[x] = Saturate16S(sum);
            }
        }
    }

    return HYPERCINE_STATUS_SUCCESS;
}

HyperCineStatus HyperCine_ForwardSpatial2D_CPU(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* ll, int ll_stride,
    int16_t* lh, int lh_stride,
    int16_t* hl, int hl_stride,
    int16_t* hh, int hh_stride
) try {
    if (!src || !ll || !lh || !hl || !hh) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height < 6 || (height % 2) != 0) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int half_w = width / 2;
    const int half_h = height / 2;
    if (!CpuPlaneExtentFits(width, height, src_stride) ||
        !CpuPlaneExtentFits(half_w, half_h, ll_stride) ||
        !CpuPlaneExtentFits(half_w, half_h, lh_stride) ||
        !CpuPlaneExtentFits(half_w, half_h, hl_stride) ||
        !CpuPlaneExtentFits(half_w, half_h, hh_stride))
        return HYPERCINE_STATUS_INVALID_ARGUMENT;

    // Intermediate horizontal lowpass and highpass buffers
    std::vector<int16_t> horiz_low(static_cast<size_t>(half_w) * height);
    std::vector<int16_t> horiz_high(static_cast<size_t>(half_w) * height);

    HyperCineStatus status = HyperCine_ForwardHorizontal26_CPU(
        src, width, height, src_stride,
        horiz_low.data(), half_w,
        horiz_high.data(), half_w
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Vertical pass on horizontal lowpass: LL and HL
    status = HyperCine_ForwardVertical26_CPU(
        horiz_low.data(), half_w, height, half_w,
        ll, ll_stride,
        hl, hl_stride
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Vertical pass on horizontal highpass: LH and HH
    status = HyperCine_ForwardVertical26_CPU(
        horiz_high.data(), half_w, height, half_w,
        lh, lh_stride,
        hh, hh_stride
    );
    return status;
} catch (const std::bad_alloc&) {
    return HYPERCINE_STATUS_OUT_OF_MEMORY;
} catch (const std::length_error&) {
    // Geometry was checked above; a smaller implementation-specific vector
    // maximum is a resource refusal, not an exception across the C API.
    return HYPERCINE_STATUS_OUT_OF_MEMORY;
}

HyperCineStatus HyperCine_InverseVertical26_CPU(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
) {
    if (!lowpass || !highpass || !dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width <= 0 || height < 3 || height > (std::numeric_limits<int>::max)() / 2)
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CpuPlaneExtentFits(width, height, low_stride) ||
        !CpuPlaneExtentFits(width, height, high_stride) ||
        !CpuPlaneExtentFits(width, 2 * height, dst_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    for (int r = 0; r < height; ++r) {
        int16_t* even_row = dst + (2 * r) * dst_stride;
        int16_t* odd_row = dst + (2 * r + 1) * dst_stride;

        for (int x = 0; x < width; ++x) {
            int32_t even = 0;
            int32_t odd = 0;

            if (r == 0) {
                // Top border inverse
                even = (11 * static_cast<int32_t>(lowpass[0 * low_stride + x])
                       - 4 * static_cast<int32_t>(lowpass[1 * low_stride + x])
                       + 1 * static_cast<int32_t>(lowpass[2 * low_stride + x])
                       + 4) >> 3;
                even += static_cast<int32_t>(highpass[0 * high_stride + x]);

                odd = (5 * static_cast<int32_t>(lowpass[0 * low_stride + x])
                      + 4 * static_cast<int32_t>(lowpass[1 * low_stride + x])
                      - 1 * static_cast<int32_t>(lowpass[2 * low_stride + x])
                      + 4) >> 3;
                odd -= static_cast<int32_t>(highpass[0 * high_stride + x]);
            } else if (r < height - 1) {
                // Interior inverse
                even = (static_cast<int32_t>(lowpass[(r - 1) * low_stride + x])
                       - static_cast<int32_t>(lowpass[(r + 1) * low_stride + x])
                       + 4) >> 3;
                even += static_cast<int32_t>(lowpass[r * low_stride + x])
                      + static_cast<int32_t>(highpass[r * high_stride + x]);

                odd = (- static_cast<int32_t>(lowpass[(r - 1) * low_stride + x])
                       + static_cast<int32_t>(lowpass[(r + 1) * low_stride + x])
                       + 4) >> 3;
                odd += static_cast<int32_t>(lowpass[r * low_stride + x])
                     - static_cast<int32_t>(highpass[r * high_stride + x]);
            } else {
                // Bottom border inverse
                even = (5 * static_cast<int32_t>(lowpass[r * low_stride + x])
                       + 4 * static_cast<int32_t>(lowpass[(r - 1) * low_stride + x])
                       - 1 * static_cast<int32_t>(lowpass[(r - 2) * low_stride + x])
                       + 4) >> 3;
                even += static_cast<int32_t>(highpass[r * high_stride + x]);

                odd = (11 * static_cast<int32_t>(lowpass[r * low_stride + x])
                      - 4 * static_cast<int32_t>(lowpass[(r - 1) * low_stride + x])
                      + 1 * static_cast<int32_t>(lowpass[(r - 2) * low_stride + x])
                      + 4) >> 3;
                odd -= static_cast<int32_t>(highpass[r * high_stride + x]);
            }

            even_row[x] = Saturate16S(even >> 1);
            odd_row[x] = Saturate16S(odd >> 1);
        }
    }

    return HYPERCINE_STATUS_SUCCESS;
}

HyperCineStatus HyperCine_InverseHorizontal26_CPU(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
) {
    if (!lowpass || !highpass || !dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 3 || width > (std::numeric_limits<int>::max)() / 2 || height <= 0)
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CpuPlaneExtentFits(width, height, low_stride) ||
        !CpuPlaneExtentFits(width, height, high_stride) ||
        !CpuPlaneExtentFits(2 * width, height, dst_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    for (int y = 0; y < height; ++y) {
        const int16_t* low_row = lowpass + y * low_stride;
        const int16_t* high_row = highpass + y * high_stride;
        int16_t* out_row = dst + y * dst_stride;

        for (int c = 0; c < width; ++c) {
            int32_t even = 0;
            int32_t odd = 0;

            if (c == 0) {
                // Left border inverse
                even = (11 * static_cast<int32_t>(low_row[0])
                       - 4 * static_cast<int32_t>(low_row[1])
                       + 1 * static_cast<int32_t>(low_row[2])
                       + 4) >> 3;
                even += static_cast<int32_t>(high_row[0]);

                odd = (5 * static_cast<int32_t>(low_row[0])
                      + 4 * static_cast<int32_t>(low_row[1])
                      - 1 * static_cast<int32_t>(low_row[2])
                      + 4) >> 3;
                odd -= static_cast<int32_t>(high_row[0]);
            } else if (c < width - 1) {
                // Interior inverse
                even = (static_cast<int32_t>(low_row[c - 1])
                       - static_cast<int32_t>(low_row[c + 1])
                       + 4) >> 3;
                even += static_cast<int32_t>(low_row[c])
                      + static_cast<int32_t>(high_row[c]);

                odd = (- static_cast<int32_t>(low_row[c - 1])
                       + static_cast<int32_t>(low_row[c + 1])
                       + 4) >> 3;
                odd += static_cast<int32_t>(low_row[c])
                     - static_cast<int32_t>(high_row[c]);
            } else {
                // Right border inverse
                even = (5 * static_cast<int32_t>(low_row[c])
                       + 4 * static_cast<int32_t>(low_row[c - 1])
                       - 1 * static_cast<int32_t>(low_row[c - 2])
                       + 4) >> 3;
                even += static_cast<int32_t>(high_row[c]);

                odd = (11 * static_cast<int32_t>(low_row[c])
                      - 4 * static_cast<int32_t>(low_row[c - 1])
                      + 1 * static_cast<int32_t>(low_row[c - 2])
                      + 4) >> 3;
                odd -= static_cast<int32_t>(high_row[c]);
            }

            out_row[2 * c] = Saturate16S(even >> 1);
            out_row[2 * c + 1] = Saturate16S(odd >> 1);
        }
    }

    return HYPERCINE_STATUS_SUCCESS;
}

HyperCineStatus HyperCine_InverseSpatial2D_CPU(
    const int16_t* ll, int ll_stride,
    const int16_t* lh, int lh_stride,
    const int16_t* hl, int hl_stride,
    const int16_t* hh, int hh_stride,
    int subband_width, int subband_height,
    int16_t* dst, int dst_stride
) try {
    if (!ll || !lh || !hl || !hh || !dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (subband_width < 3 || subband_height < 3 ||
        subband_width > (std::numeric_limits<int>::max)() / 2 ||
        subband_height > (std::numeric_limits<int>::max)() / 2)
        return HYPERCINE_STATUS_INVALID_ARGUMENT;

    const int recon_h = subband_height * 2;
    const int recon_w = subband_width * 2;
    if (!CpuPlaneExtentFits(subband_width, subband_height, ll_stride) ||
        !CpuPlaneExtentFits(subband_width, subband_height, lh_stride) ||
        !CpuPlaneExtentFits(subband_width, subband_height, hl_stride) ||
        !CpuPlaneExtentFits(subband_width, subband_height, hh_stride) ||
        !CpuPlaneExtentFits(recon_w, recon_h, dst_stride))
        return HYPERCINE_STATUS_INVALID_ARGUMENT;

    // Intermediate vertical inverse results: horiz_low (from LL and HL) and horiz_high (from LH and HH)
    std::vector<int16_t> horiz_low(static_cast<size_t>(subband_width) * recon_h);
    std::vector<int16_t> horiz_high(static_cast<size_t>(subband_width) * recon_h);

    // Reconstruct vertical lowpass
    HyperCineStatus status = HyperCine_InverseVertical26_CPU(
        ll, ll_stride,
        hl, hl_stride,
        subband_width, subband_height,
        horiz_low.data(), subband_width
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Reconstruct vertical highpass
    status = HyperCine_InverseVertical26_CPU(
        lh, lh_stride,
        hh, hh_stride,
        subband_width, subband_height,
        horiz_high.data(), subband_width
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Reconstruct final image from horiz_low and horiz_high
    return HyperCine_InverseHorizontal26_CPU(
        horiz_low.data(), subband_width,
        horiz_high.data(), subband_width,
        subband_width, recon_h,
        dst, dst_stride
    );
} catch (const std::bad_alloc&) {
    return HYPERCINE_STATUS_OUT_OF_MEMORY;
} catch (const std::length_error&) {
    return HYPERCINE_STATUS_OUT_OF_MEMORY;
}

// Explicit inverse NEON entry points (issue #65). Validation matches the scalar
// inverse on every build. The kernels run only when NEON is compiled in; a valid
// request otherwise returns NOT_SUPPORTED and does not write dst. These functions
// do not consult WaveletIsa::Auto or HyperCine_SetNEONWaveletEnabled.
HyperCineStatus HyperCine_InverseVertical26_NEON(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
) {
    if (!lowpass || !highpass || !dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width <= 0 || height < 3 || height > (std::numeric_limits<int>::max)() / 2)
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CpuPlaneExtentFits(width, height, low_stride) ||
        !CpuPlaneExtentFits(width, height, high_stride) ||
        !CpuPlaneExtentFits(width, 2 * height, dst_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
#if defined(__ARM_NEON)
    InverseVerticalNEON(lowpass, low_stride, highpass, high_stride,
                        width, height, dst, dst_stride);
    return HYPERCINE_STATUS_SUCCESS;
#else
    return HYPERCINE_STATUS_NOT_SUPPORTED;
#endif
}

HyperCineStatus HyperCine_InverseHorizontal26_NEON(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
) {
    if (!lowpass || !highpass || !dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 3 || width > (std::numeric_limits<int>::max)() / 2 || height <= 0)
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CpuPlaneExtentFits(width, height, low_stride) ||
        !CpuPlaneExtentFits(width, height, high_stride) ||
        !CpuPlaneExtentFits(2 * width, height, dst_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
#if defined(__ARM_NEON)
    for (int y = 0; y < height; ++y) {
        InverseHorizontalRowNEON(lowpass + y * low_stride, highpass + y * high_stride,
                                 width, dst + y * dst_stride);
    }
    return HYPERCINE_STATUS_SUCCESS;
#else
    return HYPERCINE_STATUS_NOT_SUPPORTED;
#endif
}

HyperCineStatus HyperCine_InverseSpatial2D_NEON(
    const int16_t* ll, int ll_stride,
    const int16_t* lh, int lh_stride,
    const int16_t* hl, int hl_stride,
    const int16_t* hh, int hh_stride,
    int subband_width, int subband_height,
    int16_t* dst, int dst_stride
) try {
    if (!ll || !lh || !hl || !hh || !dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (subband_width < 3 || subband_height < 3 ||
        subband_width > (std::numeric_limits<int>::max)() / 2 ||
        subband_height > (std::numeric_limits<int>::max)() / 2)
        return HYPERCINE_STATUS_INVALID_ARGUMENT;

    const int recon_h = subband_height * 2;
    const int recon_w = subband_width * 2;
    if (!CpuPlaneExtentFits(subband_width, subband_height, ll_stride) ||
        !CpuPlaneExtentFits(subband_width, subband_height, lh_stride) ||
        !CpuPlaneExtentFits(subband_width, subband_height, hl_stride) ||
        !CpuPlaneExtentFits(subband_width, subband_height, hh_stride) ||
        !CpuPlaneExtentFits(recon_w, recon_h, dst_stride))
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
#if !defined(__ARM_NEON)
    return HYPERCINE_STATUS_NOT_SUPPORTED;
#else
    std::vector<int16_t> horiz_low(static_cast<size_t>(subband_width) * recon_h);
    std::vector<int16_t> horiz_high(static_cast<size_t>(subband_width) * recon_h);

    HyperCineStatus status = HyperCine_InverseVertical26_NEON(
        ll, ll_stride, hl, hl_stride,
        subband_width, subband_height,
        horiz_low.data(), subband_width);
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    status = HyperCine_InverseVertical26_NEON(
        lh, lh_stride, hh, hh_stride,
        subband_width, subband_height,
        horiz_high.data(), subband_width);
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    return HyperCine_InverseHorizontal26_NEON(
        horiz_low.data(), subband_width,
        horiz_high.data(), subband_width,
        subband_width, recon_h,
        dst, dst_stride);
#endif
} catch (const std::bad_alloc&) {
    return HYPERCINE_STATUS_OUT_OF_MEMORY;
} catch (const std::length_error&) {
    return HYPERCINE_STATUS_OUT_OF_MEMORY;
}
