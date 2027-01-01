// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #65: explicit ARM64 NEON inverse 2-6 wavelet, bit-exact against the
// scalar inverse. Builds without NEON still pass: invalid arguments keep the
// scalar error class, and a valid explicit NEON request is NOT_SUPPORTED
// without writing the destination. There is no skip status.

#include "hypercine/wavelet.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

namespace {

int g_failures = 0;
int g_checks = 0;

void check(bool ok, const std::string& what) {
    ++g_checks;
    if (ok) return;
    if (g_failures < 24) std::printf("FAIL %s\n", what.c_str());
    ++g_failures;
}

constexpr int16_t kSentinel = 0x5A5A;
constexpr int kIntMax = (std::numeric_limits<int>::max)();

struct Plane {
    int width = 0;
    int height = 0;
    int stride = 0;
    std::vector<int16_t> data;

    static Plane allocate(int width, int height, int stride, int16_t fill) {
        Plane plane;
        plane.width = width;
        plane.height = height;
        plane.stride = stride;
        plane.data.assign(static_cast<std::size_t>(stride) * static_cast<std::size_t>(height), fill);
        return plane;
    }
};

void paint(Plane& plane, unsigned pattern, uint32_t seed) {
    uint32_t state = seed;
    for (int y = 0; y < plane.height; ++y) {
        for (int x = 0; x < plane.width; ++x) {
            int16_t value = 0;
            switch (pattern) {
            case 0: value = 0; break;
            case 1: value = 1000; break;
            case 2: value = (x == 1 && y == 1) ? static_cast<int16_t>(-32768) : static_cast<int16_t>(32767); break;
            case 3: value = ((x + y) & 1) ? static_cast<int16_t>(32767) : static_cast<int16_t>(-32768); break;
            case 4:
                state = state * 1664525u + 1013904223u;
                value = static_cast<int16_t>(state >> 16);
                break;
            case 5: value = static_cast<int16_t>((x * 17 - y * 13) & 0xFFFF); break;
            default: value = 0; break;
            }
            plane.data[static_cast<std::size_t>(y) * plane.stride + x] = value;
        }
    }
}

void expect_untouched(const std::vector<int16_t>& data, const std::string& what) {
    for (int16_t value : data) {
        if (value != kSentinel) {
            check(false, what);
            return;
        }
    }
    check(true, what);
}

using Inverse1D = HyperCineStatus (*)(const int16_t*, int, const int16_t*, int, int, int, int16_t*, int);

void expect_status(Inverse1D scalar, Inverse1D neon, const char* name,
                   const int16_t* low, int low_stride, const int16_t* high, int high_stride,
                   int width, int height, int16_t* dst, int dst_stride, HyperCineStatus expected) {
    const auto got_scalar = scalar(low, low_stride, high, high_stride, width, height, dst, dst_stride);
    const auto got_neon = neon(low, low_stride, high, high_stride, width, height, dst, dst_stride);
    check(got_scalar == expected, std::string(name) + " scalar status");
    check(got_neon == expected, std::string(name) + " neon status");
}

void invalid_arguments() {
    int16_t low[8] = {};
    int16_t high[8] = {};
    int16_t dst[16];
    std::fill_n(dst, 16, kSentinel);

    const Inverse1D horizontal_scalar = HyperCine_InverseHorizontal26_CPU;
    const Inverse1D horizontal_neon = HyperCine_InverseHorizontal26_NEON;
    const Inverse1D vertical_scalar = HyperCine_InverseVertical26_CPU;
    const Inverse1D vertical_neon = HyperCine_InverseVertical26_NEON;

    expect_status(horizontal_scalar, horizontal_neon, "h null low",
                  nullptr, 3, high, 3, 3, 1, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h null high",
                  low, 3, nullptr, 3, 3, 1, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h null dst",
                  low, 3, high, 3, 3, 1, nullptr, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h width 2",
                  low, 3, high, 3, 2, 1, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h width 0",
                  low, 3, high, 3, 0, 1, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h height 0",
                  low, 3, high, 3, 3, 0, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h low stride",
                  low, 2, high, 3, 3, 1, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h high stride",
                  low, 3, high, 2, 3, 1, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h dst stride",
                  low, 3, high, 3, 3, 1, dst, 5, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(horizontal_scalar, horizontal_neon, "h huge width",
                  low, 3, high, 3, kIntMax, 1, dst, 6, HYPERCINE_STATUS_INVALID_ARGUMENT);

    expect_status(vertical_scalar, vertical_neon, "v null low",
                  nullptr, 1, high, 1, 1, 3, dst, 1, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(vertical_scalar, vertical_neon, "v height 2",
                  low, 1, high, 1, 1, 2, dst, 1, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(vertical_scalar, vertical_neon, "v width 0",
                  low, 1, high, 1, 0, 3, dst, 1, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(vertical_scalar, vertical_neon, "v huge height",
                  low, 1, high, 1, 1, kIntMax, dst, 1, HYPERCINE_STATUS_INVALID_ARGUMENT);
    expect_status(vertical_scalar, vertical_neon, "v dst stride",
                  low, 4, high, 4, 3, 3, dst, 2, HYPERCINE_STATUS_INVALID_ARGUMENT);

    std::vector<int16_t> spatial_dst(16, kSentinel);
    const auto spatial_scalar = HyperCine_InverseSpatial2D_CPU(
        low, 3, high, 3, low, 3, high, 3, 2, 3, spatial_dst.data(), 8);
    const auto spatial_neon = HyperCine_InverseSpatial2D_NEON(
        low, 3, high, 3, low, 3, high, 3, 2, 3, spatial_dst.data(), 8);
    check(spatial_scalar == HYPERCINE_STATUS_INVALID_ARGUMENT, "spatial width scalar");
    check(spatial_neon == HYPERCINE_STATUS_INVALID_ARGUMENT, "spatial width neon");
    const auto spatial_null = HyperCine_InverseSpatial2D_NEON(
        nullptr, 3, high, 3, low, 3, high, 3, 3, 3, spatial_dst.data(), 8);
    check(spatial_null == HYPERCINE_STATUS_INVALID_ARGUMENT, "spatial null neon");
    check(HyperCine_InverseSpatial2D_CPU(
              low, 3, high, 3, low, 3, high, 3, 3, kIntMax, spatial_dst.data(), 8) ==
              HYPERCINE_STATUS_INVALID_ARGUMENT,
          "spatial huge scalar");
    check(HyperCine_InverseSpatial2D_NEON(
              low, 3, high, 3, low, 3, high, 3, 3, kIntMax, spatial_dst.data(), 8) ==
              HYPERCINE_STATUS_INVALID_ARGUMENT,
          "spatial huge neon");
    expect_untouched(spatial_dst, "invalid spatial left destination untouched");
    expect_untouched(std::vector<int16_t>(dst, dst + 16), "invalid 1d left destination untouched");
}

void scalar_anchors() {
    const int16_t low_flat[3] = {8, 8, 8};
    const int16_t high_zero[3] = {0, 0, 0};
    int16_t dst[6] = {};
    check(HyperCine_InverseHorizontal26_CPU(low_flat, 3, high_zero, 3, 3, 1, dst, 6) ==
              HYPERCINE_STATUS_SUCCESS,
          "anchor flat status");
    for (int i = 0; i < 6; ++i) check(dst[i] == 4, "anchor flat sample");

    const int16_t low_neg[3] = {-1, -1, -1};
    const int16_t high_neg[3] = {-1, -1, -1};
    check(HyperCine_InverseHorizontal26_CPU(low_neg, 3, high_neg, 3, 3, 1, dst, 6) ==
              HYPERCINE_STATUS_SUCCESS,
          "anchor negative status");
    check(dst[0] == -1 && dst[1] == 0, "anchor leading negative rounding");

    const int16_t low_hi[3] = {32767, 32767, -32768};
    const int16_t high_hi[3] = {32767, 32767, 32767};
    check(HyperCine_InverseHorizontal26_CPU(low_hi, 3, high_hi, 3, 3, 1, dst, 6) ==
              HYPERCINE_STATUS_SUCCESS,
          "anchor saturate status");
    check(dst[2] == 32767 && dst[3] == -4096, "anchor interior saturation");

    const int16_t low_lo[3] = {-32768, -32768, 32767};
    const int16_t high_lo[3] = {-32768, -32768, -32768};
    check(HyperCine_InverseHorizontal26_CPU(low_lo, 3, high_lo, 3, 3, 1, dst, 6) ==
              HYPERCINE_STATUS_SUCCESS,
          "anchor low status");
    check(dst[2] == -32768 && dst[3] == 4096, "anchor interior negative saturation");

    int16_t again[6] = {};
    HyperCine_SetNEONWaveletEnabled(true);
    HyperCine_InverseHorizontal26_CPU(low_hi, 3, high_hi, 3, 3, 1, dst, 6);
    HyperCine_SetNEONWaveletEnabled(false);
    HyperCine_InverseHorizontal26_CPU(low_hi, 3, high_hi, 3, 3, 1, again, 6);
    HyperCine_SetNEONWaveletEnabled(true);
    check(std::memcmp(dst, again, sizeof(dst)) == 0, "cpu inverse ignores the forward NEON switch");
}

void refuse_without_writing(Inverse1D neon, int width, int height, int dst_width, int dst_height,
                            const char* what) {
    auto low = Plane::allocate(width, height, width, 7);
    auto high = Plane::allocate(width, height, width, -3);
    auto dst = Plane::allocate(dst_width, dst_height, dst_width, kSentinel);
    const auto status = neon(low.data.data(), low.stride, high.data.data(), high.stride,
                             width, height, dst.data.data(), dst.stride);
    check(status == HYPERCINE_STATUS_NOT_SUPPORTED, std::string(what) + " status");
    expect_untouched(dst.data, std::string(what) + " did not write");
}

void unavailable_contract() {
    check(!HyperCine_IsNEONWaveletAvailable(), "availability is false without NEON");
    HyperCine_SetNEONWaveletEnabled(true);
    check(!HyperCine_IsNEONWaveletEnabled(), "enabling NEON does not invent a kernel");
    HyperCine_SetNEONWaveletEnabled(false);

    refuse_without_writing(HyperCine_InverseHorizontal26_NEON, 3, 1, 6, 1, "horizontal minimum");
    refuse_without_writing(HyperCine_InverseVertical26_NEON, 1, 3, 1, 6, "vertical minimum");
    refuse_without_writing(HyperCine_InverseHorizontal26_NEON, 960, 4, 1920, 4, "horizontal tail width");

    auto ll = Plane::allocate(3, 3, 3, 8);
    auto zero = Plane::allocate(3, 3, 3, 0);
    auto dst = Plane::allocate(6, 6, 6, kSentinel);
    const auto status = HyperCine_InverseSpatial2D_NEON(
        ll.data.data(), 3, zero.data.data(), 3, zero.data.data(), 3, zero.data.data(), 3,
        3, 3, dst.data.data(), 6);
    check(status == HYPERCINE_STATUS_NOT_SUPPORTED, "spatial explicit neon without kernel");
    expect_untouched(dst.data, "spatial explicit neon wrote nothing");

    auto scalar_dst = Plane::allocate(6, 6, 6, kSentinel);
    const auto scalar = HyperCine_InverseSpatial2D_CPU(
        ll.data.data(), 3, zero.data.data(), 3, zero.data.data(), 3, zero.data.data(), 3,
        3, 3, scalar_dst.data.data(), 6);
    check(scalar == HYPERCINE_STATUS_SUCCESS, "scalar spatial still succeeds");

    auto hd_low = Plane::allocate(960, 8, 960 + 16, 0);
    auto hd_high = Plane::allocate(960, 8, 960 + 24, 0);
    paint(hd_low, 4, 0x20261223u);
    paint(hd_high, 4, 0x65A11Eu);
    auto hd_dst = Plane::allocate(1920, 8, 1920, 0);
    check(HyperCine_InverseHorizontal26_CPU(hd_low.data.data(), hd_low.stride, hd_high.data.data(),
                                            hd_high.stride, 960, 8, hd_dst.data.data(), hd_dst.stride) ==
              HYPERCINE_STATUS_SUCCESS,
          "scalar horizontal 1080-width subband still succeeds");
}

#if defined(__ARM_NEON)

bool same_storage(const std::vector<int16_t>& a, const std::vector<int16_t>& b) {
    return a.size() == b.size() && std::memcmp(a.data(), b.data(), a.size() * sizeof(int16_t)) == 0;
}

void compare_buffers(const char* what, const std::vector<int16_t>& scalar, const std::vector<int16_t>& neon) {
    check(scalar.size() == neon.size(), std::string(what) + " size");
    if (scalar.size() != neon.size()) return;
    for (std::size_t i = 0; i < scalar.size(); ++i) {
        if (scalar[i] != neon[i]) {
            check(false, std::string(what) + " mismatch at " + std::to_string(i) +
                             " scalar " + std::to_string(scalar[i]) +
                             " neon " + std::to_string(neon[i]));
            return;
        }
    }
    check(true, what);
}

void compare_horizontal(int width, int height, int low_stride, int high_stride, int dst_stride,
                        unsigned pattern, uint32_t seed) {
    auto low = Plane::allocate(width, height, low_stride, kSentinel);
    auto high = Plane::allocate(width, height, high_stride, kSentinel);
    paint(low, pattern, seed);
    paint(high, pattern, seed ^ 0x9E3779B9u);
    auto scalar = Plane::allocate(width * 2, height, dst_stride, kSentinel);
    auto neon = Plane::allocate(width * 2, height, dst_stride, kSentinel);
    const auto scalar_status = HyperCine_InverseHorizontal26_CPU(
        low.data.data(), low_stride, high.data.data(), high_stride, width, height,
        scalar.data.data(), dst_stride);
    const auto neon_status = HyperCine_InverseHorizontal26_NEON(
        low.data.data(), low_stride, high.data.data(), high_stride, width, height,
        neon.data.data(), dst_stride);
    const std::string label = "horizontal " + std::to_string(width) + "x" + std::to_string(height) +
                              " p" + std::to_string(pattern);
    check(scalar_status == HYPERCINE_STATUS_SUCCESS, label + " scalar");
    check(neon_status == HYPERCINE_STATUS_SUCCESS, label + " neon");
    compare_buffers(label.c_str(), scalar.data, neon.data);
}

void compare_vertical(int width, int height, int low_stride, int high_stride, int dst_stride,
                      unsigned pattern, uint32_t seed) {
    auto low = Plane::allocate(width, height, low_stride, kSentinel);
    auto high = Plane::allocate(width, height, high_stride, kSentinel);
    paint(low, pattern, seed);
    paint(high, pattern, seed ^ 0xA5A5u);
    auto scalar = Plane::allocate(width, height * 2, dst_stride, kSentinel);
    auto neon = Plane::allocate(width, height * 2, dst_stride, kSentinel);
    const auto scalar_status = HyperCine_InverseVertical26_CPU(
        low.data.data(), low_stride, high.data.data(), high_stride, width, height,
        scalar.data.data(), dst_stride);
    const auto neon_status = HyperCine_InverseVertical26_NEON(
        low.data.data(), low_stride, high.data.data(), high_stride, width, height,
        neon.data.data(), dst_stride);
    const std::string label = "vertical " + std::to_string(width) + "x" + std::to_string(height) +
                              " p" + std::to_string(pattern);
    check(scalar_status == HYPERCINE_STATUS_SUCCESS, label + " scalar");
    check(neon_status == HYPERCINE_STATUS_SUCCESS, label + " neon");
    compare_buffers(label.c_str(), scalar.data, neon.data);
}

void compare_spatial(int width, int height, int stride_pad, unsigned pattern, uint32_t seed) {
    const int low_stride = width + stride_pad;
    auto ll = Plane::allocate(width, height, low_stride, kSentinel);
    auto lh = Plane::allocate(width, height, low_stride + 3, kSentinel);
    auto hl = Plane::allocate(width, height, low_stride + 5, kSentinel);
    auto hh = Plane::allocate(width, height, low_stride + 9, kSentinel);
    paint(ll, pattern, seed);
    paint(lh, pattern, seed + 1);
    paint(hl, pattern, seed + 2);
    paint(hh, pattern, seed + 3);
    const int dst_stride = width * 2 + stride_pad;
    auto scalar = Plane::allocate(width * 2, height * 2, dst_stride, kSentinel);
    auto neon = Plane::allocate(width * 2, height * 2, dst_stride, kSentinel);
    const auto scalar_status = HyperCine_InverseSpatial2D_CPU(
        ll.data.data(), ll.stride, lh.data.data(), lh.stride, hl.data.data(), hl.stride,
        hh.data.data(), hh.stride, width, height, scalar.data.data(), dst_stride);
    const auto neon_status = HyperCine_InverseSpatial2D_NEON(
        ll.data.data(), ll.stride, lh.data.data(), lh.stride, hl.data.data(), hl.stride,
        hh.data.data(), hh.stride, width, height, neon.data.data(), dst_stride);
    const std::string label = "spatial " + std::to_string(width) + "x" + std::to_string(height);
    check(scalar_status == HYPERCINE_STATUS_SUCCESS, label + " scalar");
    check(neon_status == HYPERCINE_STATUS_SUCCESS, label + " neon");
    compare_buffers(label.c_str(), scalar.data, neon.data);
}

void full_range_horizontal() {
    constexpr int width = 17;
    std::vector<int16_t> low(width), high(width), scalar(width * 2), neon(width * 2);
    for (int fill = 0; fill < 3; ++fill) {
        for (int v = -32768; v <= 32767; ++v) {
            const auto sample = static_cast<int16_t>(v);
            std::fill(low.begin(), low.end(), fill == 0 ? sample : static_cast<int16_t>(fill == 1 ? 0 : 32767));
            std::fill(high.begin(), high.end(), fill == 2 ? sample : static_cast<int16_t>(fill == 0 ? sample : 0));
            if (fill == 1) low[0] = low[8] = low[width - 1] = sample;
            HyperCine_InverseHorizontal26_CPU(low.data(), width, high.data(), width, width, 1, scalar.data(), width * 2);
            HyperCine_InverseHorizontal26_NEON(low.data(), width, high.data(), width, width, 1, neon.data(), width * 2);
            if (!same_storage(scalar, neon)) {
                check(false, "full-range horizontal v=" + std::to_string(v) + " fill=" + std::to_string(fill));
                return;
            }
        }
    }
    check(true, "full-range horizontal");
}

void full_range_vertical() {
    constexpr int width = 9;
    constexpr int height = 8;
    std::vector<int16_t> low(static_cast<std::size_t>(width) * height);
    std::vector<int16_t> high = low;
    std::vector<int16_t> scalar(static_cast<std::size_t>(width) * height * 2);
    std::vector<int16_t> neon = scalar;
    for (int v : {-32768, -32767, -129, -1, 0, 1, 127, 255, 32766, 32767}) {
        std::fill(low.begin(), low.end(), static_cast<int16_t>(v));
        std::fill(high.begin(), high.end(), static_cast<int16_t>(-v - 1));
        HyperCine_InverseVertical26_CPU(low.data(), width, high.data(), width, width, height, scalar.data(), width);
        HyperCine_InverseVertical26_NEON(low.data(), width, high.data(), width, width, height, neon.data(), width);
        if (!same_storage(scalar, neon)) {
            check(false, "full-range vertical extreme " + std::to_string(v));
            return;
        }
    }
    for (int v = -32768; v <= 32767; v += 1) {
        std::fill(low.begin(), low.end(), static_cast<int16_t>(v));
        std::fill(high.begin(), high.end(), static_cast<int16_t>(v ^ 0x5A5A));
        HyperCine_InverseVertical26_CPU(low.data(), width, high.data(), width, width, height, scalar.data(), width);
        HyperCine_InverseVertical26_NEON(low.data(), width, high.data(), width, width, height, neon.data(), width);
        if (!same_storage(scalar, neon)) {
            check(false, "full-range vertical v=" + std::to_string(v));
            return;
        }
    }
    check(true, "full-range vertical");
}

void neon_parity() {
    const int16_t low_hi[3] = {32767, 32767, -32768};
    const int16_t high_hi[3] = {32767, 32767, 32767};
    int16_t scalar[6], neon[6];
    HyperCine_InverseHorizontal26_CPU(low_hi, 3, high_hi, 3, 3, 1, scalar, 6);
    HyperCine_InverseHorizontal26_NEON(low_hi, 3, high_hi, 3, 3, 1, neon, 6);
    check(std::memcmp(scalar, neon, sizeof(scalar)) == 0, "neon matches saturation anchor");

    for (int width = 3; width <= 40; ++width) {
        for (unsigned pattern = 0; pattern < 6; ++pattern) {
            compare_horizontal(width, 1, width, width, width * 2, pattern, 0x20261223u + width);
            compare_horizontal(width, 3, width + 7, width + 1, width * 2 + 5, pattern, 0x1000u + width);
        }
    }
    for (int height = 3; height <= 24; ++height) {
        for (int width : {1, 2, 7, 8, 9, 15, 16, 17, 31}) {
            compare_vertical(width, height, width + 3, width, width + 4, 4, 0x65u + height * 16 + width);
        }
    }
    for (unsigned pattern = 0; pattern < 6; ++pattern) {
        compare_spatial(3, 3, 0, pattern, 11u + pattern);
        compare_spatial(8, 5, 4, pattern, 40u + pattern);
        compare_spatial(17, 9, 1, pattern, 90u + pattern);
    }

    full_range_horizontal();
    full_range_vertical();

    compare_horizontal(960, 1080, 960 + 16, 960 + 8, 1920 + 32, 4, 0x1080u);
    compare_vertical(1920, 540, 1920 + 8, 1920, 1920 + 4, 4, 0x1081u);
    compare_spatial(960, 540, 0, 4, 0x1082u);
    compare_spatial(64, 32, 13, 3, 0xC0FFEEu);

    HyperCine_SetNEONWaveletEnabled(false);
    compare_horizontal(32, 2, 32, 40, 70, 5, 99u);
    HyperCine_SetNEONWaveletEnabled(true);
}

#endif

} // namespace

int main() {
    invalid_arguments();
    scalar_anchors();
    if (!HyperCine_IsNEONWaveletAvailable()) {
        unavailable_contract();
        if (g_failures) {
            std::printf("NEON-INVERSE-UNAVAILABLE-CONTRACT: FAIL (%d in %d checks)\n", g_failures, g_checks);
            return 1;
        }
        std::printf("NEON-INVERSE-UNAVAILABLE-CONTRACT: PASS (%d checks; NEON inverse refuses, scalar intact)\n",
                    g_checks);
        return 0;
    }
#if defined(__ARM_NEON)
    neon_parity();
#else
    check(false, "availability was true without a NEON kernel");
#endif
    if (g_failures) {
        std::printf("NEON-INVERSE-WAVELET: FAIL (%d in %d checks)\n", g_failures, g_checks);
        return 1;
    }
    std::printf("NEON-INVERSE-WAVELET: PASS (%d checks, scalar and NEON bit-exact)\n", g_checks);
    return 0;
}
