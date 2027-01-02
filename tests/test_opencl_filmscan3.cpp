// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Consolidated #421 OpenCL stage parity harness: #426's strict validation,
// guard-zone checks and injected failed-final-read/poison controls plus #442's
// broader pixel corpus, exception-type-specific negatives, resource accounting
// and three-way device policy checks. Also compare the full three-level
// pyramid and six quality profiles through the shared writer.
//
// Exit codes: 0 = PASS, 1 = mismatch/failure (required run with no GPU included),
// 77 = no device on an optional run (.exe --gpu-required is the registered gate).

#include "../src/opencl/opencl_frontend.h"
#include "hypercine/standalone.h"
#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"
#include <vector>
#include "test_vectors.h"
#include "opencl_pyramid.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <exception>
#include <limits>
#include <stdexcept>
#include <utility>

namespace {
using HyperCineTest::AlignedVector;
using hypercine::opencl::DevicePolicy;
using hypercine::opencl::OpenCLFrontend;
constexpr int16_t kSentinel = -12345;
constexpr size_t kGuard = 8; // 16 bytes; preserves the aligned active pointer.
int failures = 0;

int align8(int n) { return (n + 7) & ~7; }

bool check_plane(const char* name, const int16_t* expected, int expected_stride,
                 const AlignedVector<int16_t>& actual, int stride, int width, int height) {
    for (size_t i = 0; i < kGuard; ++i) {
        if (actual[i] != kSentinel || actual[actual.size() - kGuard + i] != kSentinel) {
            std::printf("FAIL %s guard zone at %zu\n", name, i);
            ++failures;
            return false;
        }
    }
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < stride; ++x) {
            int16_t want = x < width ? expected[static_cast<size_t>(y) * expected_stride + x] : kSentinel;
            int16_t got = actual[kGuard + static_cast<size_t>(y) * stride + x];
            if (want != got) {
                std::printf("FAIL %s at (%d,%d): expected %d got %d\n", name, x, y, int(want), int(got));
                ++failures;
                return false;
            }
        }
    }
    return true;
}

void color_case(OpenCLFrontend& cl, int width, int height, bool padded, int pattern) {
    const size_t stride = (static_cast<size_t>(width) * 4 + 15u) / 16u * 16u + (padded ? 16 : 0);
    AlignedVector<uint8_t> input(stride * height, 0xA5);
    HyperCineTest::DeterministicPRNG rng(0x1337BEEF + width + pattern);
    for (int y = 0; y < height; ++y) for (int x = 0; x < width; ++x) {
        auto* pixel = input.data() + static_cast<size_t>(y) * stride + 4 * x;
        if (pattern == 0) { pixel[0] = x; pixel[1] = y; pixel[2] = x + y * 3; }
        else if (pattern == 1) { pixel[0] = rng.NextByte(); pixel[1] = rng.NextByte(); pixel[2] = rng.NextByte(); }
        else if (pattern == 2) { pixel[0] = x == 0 ? 255 : 0; pixel[1] = y == height - 1 ? 255 : 0; pixel[2] = x >= width / 2 ? 255 : 0; }
        else if (pattern == 3) { const uint8_t c = ((x / 8 + y / 8) & 1) ? 255 : 0; pixel[0] = c; pixel[1] = c; pixel[2] = c; }
        else if (pattern == 4) { pixel[0] = 20; pixel[1] = 128; pixel[2] = 200; }
        else { const bool hot = x == width / 2 && y == height / 2; pixel[0] = pixel[1] = pixel[2] = hot ? 255 : 0; }
        pixel[3] = 255;
    }
    auto reference = hypercine::standalone::ConvertFilmScan3Bgra(input.data(), input.size(), width, height, stride);
    const int ys = align8(width) + (padded ? 8 : 0), cs = align8(width / 2) + (padded ? 8 : 0);
    AlignedVector<int16_t> y(static_cast<size_t>(ys) * height + 2 * kGuard, kSentinel);
    AlignedVector<int16_t> cr(static_cast<size_t>(cs) * height + 2 * kGuard, kSentinel);
    AlignedVector<int16_t> cb(static_cast<size_t>(cs) * height + 2 * kGuard, kSentinel);
    const auto before = cl.dispatch_count();
    cl.ConvertBgra(input.data(), input.size(), width, height, stride, y.data() + kGuard, ys, cr.data() + kGuard, cb.data() + kGuard, cs);
    if (cl.dispatch_count() != before + 1) { std::printf("FAIL color kernel was not dispatched\n"); ++failures; }
    check_plane("Y", reference[0].pixels.data(), reference[0].stride, y, ys, width, height);
    check_plane("Cr", reference[1].pixels.data(), reference[1].stride, cr, cs, width / 2, height);
    check_plane("Cb", reference[2].pixels.data(), reference[2].stride, cb, cs, width / 2, height);
}

void wavelet_case(OpenCLFrontend& cl, int width, int height, bool padded, int pattern) {
    const int stride = align8(width) + (padded ? 8 : 0);
    AlignedVector<int16_t> input(static_cast<size_t>(stride) * height, kSentinel);
    HyperCineTest::DeterministicPRNG rng(0x1337BEEF + height + pattern);
    for (int y = 0; y < height; ++y) for (int x = 0; x < width; ++x) {
        int value;
        if (pattern == 0) value = ((x * 11 + y * 29) & 2047) - 1024;
        else if (pattern == 1) value = static_cast<int>(rng.Next() & 2047) - 1024;
        else if (pattern == 2) value = (x == 0 || y == height - 1) ? -1024 : ((x + y) & 1 ? 1024 : -1);
        else if (pattern == 3) value = ((x + y) & 1) ? 32767 : -32768;
        else if (pattern == 4) value = 0;
        else value = static_cast<int>(rng.Next() & 0xFFFFu) - 32768;
        input[static_cast<size_t>(y) * stride + x] = static_cast<int16_t>(value);
    }
    const int hs = align8(width / 2) + (padded ? 8 : 0);
    const size_t hsize = static_cast<size_t>(hs) * height;
    AlignedVector<int16_t> hlow(hsize + 2 * kGuard, kSentinel), hhigh(hlow.size(), kSentinel);
    AlignedVector<int16_t> hlow_ref(hsize, kSentinel), hhigh_ref(hsize, kSentinel);
    if (HyperCine_ForwardHorizontal26_CPU(input.data(), width, height, stride, hlow_ref.data(), hs, hhigh_ref.data(), hs) != HYPERCINE_STATUS_SUCCESS) {
        std::printf("FAIL horizontal CPU reference\n"); ++failures; return;
    }
    const auto before_h = cl.dispatch_count();
    cl.ForwardHorizontal26(input.data(), width, height, stride, hlow.data() + kGuard, hs, hhigh.data() + kGuard, hs);
    if (cl.dispatch_count() != before_h + 1) { std::printf("FAIL horizontal kernel was not dispatched\n"); ++failures; }
    check_plane("horizontal low", hlow_ref.data(), hs, hlow, hs, width / 2, height);
    check_plane("horizontal high", hhigh_ref.data(), hs, hhigh, hs, width / 2, height);

    const int vs = align8(width) + (padded ? 8 : 0);
    const size_t vsize = static_cast<size_t>(vs) * (height / 2);
    AlignedVector<int16_t> vlow(vsize + 2 * kGuard, kSentinel), vhigh(vlow.size(), kSentinel);
    AlignedVector<int16_t> vlow_ref(vsize, kSentinel), vhigh_ref(vsize, kSentinel);
    if (HyperCine_ForwardVertical26_CPU(input.data(), width, height, stride, vlow_ref.data(), vs, vhigh_ref.data(), vs) != HYPERCINE_STATUS_SUCCESS) {
        std::printf("FAIL vertical CPU reference\n"); ++failures; return;
    }
    const auto before_v = cl.dispatch_count();
    cl.ForwardVertical26(input.data(), width, height, stride, vlow.data() + kGuard, vs, vhigh.data() + kGuard, vs);
    if (cl.dispatch_count() != before_v + 1) { std::printf("FAIL vertical kernel was not dispatched\n"); ++failures; }
    check_plane("vertical low", vlow_ref.data(), vs, vlow, vs, width, height / 2);
    check_plane("vertical high", vhigh_ref.data(), vs, vhigh, vs, width, height / 2);
}

// Compose the actual OpenCL 1-D stages. The scalar ForwardLevel oracle is
// independent of this wiring and defines band order LL, LH, HL, HH.
void l1_plane(OpenCLFrontend& cl, const int16_t* input, int input_stride,
              const hypercine::standalone::Plane& reference, const char* domain) {
    const int width = reference.width, height = reference.height;
    const int half_width = width / 2, half_height = height / 2;
    const int horizontal_stride = align8(half_width) + 8;
    const int band_stride = align8(half_width) + 16;
    const size_t hsize = static_cast<size_t>(horizontal_stride) * height;
    const size_t bsize = static_cast<size_t>(band_stride) * half_height;
    AlignedVector<int16_t> low(hsize + 2 * kGuard, kSentinel), high(hsize + 2 * kGuard, kSentinel);
    AlignedVector<int16_t> cpu_low(hsize, kSentinel), cpu_high(hsize, kSentinel);
    if (HyperCine_ForwardHorizontal26_CPU(reference.pixels.data(), width, height, reference.stride,
                                           cpu_low.data(), horizontal_stride, cpu_high.data(), horizontal_stride)
        != HYPERCINE_STATUS_SUCCESS) {
        std::printf("FAIL %s L1 scalar horizontal reference\n", domain); ++failures; return;
    }
    std::array<AlignedVector<int16_t>, 4> bands{{
        AlignedVector<int16_t>(bsize + 2 * kGuard, kSentinel),
        AlignedVector<int16_t>(bsize + 2 * kGuard, kSentinel),
        AlignedVector<int16_t>(bsize + 2 * kGuard, kSentinel),
        AlignedVector<int16_t>(bsize + 2 * kGuard, kSentinel)}};
    const auto cpu = hypercine::standalone::ForwardLevel(reference, 0, hypercine::standalone::WaveletIsa::Scalar);
    const auto before = cl.dispatch_count();
    cl.ForwardHorizontal26(input, width, height, input_stride,
                           low.data() + kGuard, horizontal_stride, high.data() + kGuard, horizontal_stride);
    cl.ForwardVertical26(low.data() + kGuard, half_width, height, horizontal_stride,
                         bands[0].data() + kGuard, band_stride, bands[2].data() + kGuard, band_stride);
    cl.ForwardVertical26(high.data() + kGuard, half_width, height, horizontal_stride,
                         bands[1].data() + kGuard, band_stride, bands[3].data() + kGuard, band_stride);
    if (cl.dispatch_count() != before + 3) {
        std::printf("FAIL %s L1 expected three wavelet dispatches\n", domain); ++failures;
    }
    check_plane("L1 horizontal low", cpu_low.data(), horizontal_stride, low, horizontal_stride, half_width, height);
    check_plane("L1 horizontal high", cpu_high.data(), horizontal_stride, high, horizontal_stride, half_width, height);
    const char* names[] = {"L1 LL", "L1 LH", "L1 HL", "L1 HH"};
    for (size_t i = 0; i < bands.size(); ++i)
        check_plane(names[i], cpu.bands[i].pixels.data(), cpu.bands[i].stride,
                    bands[i], band_stride, half_width, half_height);
}

void l1_color_chain(OpenCLFrontend& cl, int width, int height, int pattern) {
    const size_t bgra_stride = static_cast<size_t>(width) * 4 + 16;
    AlignedVector<uint8_t> bgra(bgra_stride * height, 0xA5);
    HyperCineTest::DeterministicPRNG rng(0x1337BEEF + width + pattern);
    for (int y = 0; y < height; ++y) for (int x = 0; x < width; ++x) {
        auto* p = bgra.data() + static_cast<size_t>(y) * bgra_stride + 4 * x;
        if (pattern == 0) { p[0] = x * 7 + y; p[1] = y * 3 + x; p[2] = x + y * 11; }
        else { p[0] = rng.NextByte(); p[1] = rng.NextByte(); p[2] = rng.NextByte(); }
        p[3] = 255;
    }
    auto cpu = hypercine::standalone::ConvertFilmScan3Bgra(bgra.data(), bgra.size(), width, height, bgra_stride);
    const int ys = align8(width) + 8, cs = align8(width / 2) + 16;
    AlignedVector<int16_t> y(static_cast<size_t>(ys) * height + 2 * kGuard, kSentinel);
    AlignedVector<int16_t> cr(static_cast<size_t>(cs) * height + 2 * kGuard, kSentinel);
    AlignedVector<int16_t> cb(static_cast<size_t>(cs) * height + 2 * kGuard, kSentinel);
    const auto before = cl.dispatch_count();
    cl.ConvertBgra(bgra.data(), bgra.size(), width, height, bgra_stride,
                   y.data() + kGuard, ys, cr.data() + kGuard, cb.data() + kGuard, cs);
    if (cl.dispatch_count() != before + 1) { std::printf("FAIL L1 color dispatch count\n"); ++failures; }
    check_plane("L1 Y", cpu[0].pixels.data(), cpu[0].stride, y, ys, width, height);
    check_plane("L1 Cr", cpu[1].pixels.data(), cpu[1].stride, cr, cs, width / 2, height);
    check_plane("L1 Cb", cpu[2].pixels.data(), cpu[2].stride, cb, cs, width / 2, height);
    l1_plane(cl, y.data() + kGuard, ys, cpu[0], "color Y");
    l1_plane(cl, cr.data() + kGuard, cs, cpu[1], "color Cr");
    l1_plane(cl, cb.data() + kGuard, cs, cpu[2], "color Cb");
    if (cl.dispatch_count() != before + 10) { std::printf("FAIL color-to-L1 dispatch count\n"); ++failures; }
}

void l1_native_planes(OpenCLFrontend& cl, int width, int height, int pattern) {
    const auto before = cl.dispatch_count();
    for (int channel = 0; channel < 3; ++channel) {
        const int plane_width = channel == 0 ? width : width / 2;
        hypercine::standalone::Plane plane(plane_width, height);
        HyperCineTest::DeterministicPRNG rng(0x1337BEEF + width + 19 * channel + pattern);
        for (int y = 0; y < height; ++y) for (int x = 0; x < plane_width; ++x) {
            const int value = pattern == 0 ? (x * 13 + y * 31 + channel * 113) % 1025
                                           : static_cast<int>(rng.Next() % 1025);
            plane.pixels[static_cast<size_t>(y) * plane.stride + x] = static_cast<int16_t>(value);
        }
        l1_plane(cl, plane.pixels.data(), plane.stride, plane, "native plane");
    }
    if (cl.dispatch_count() != before + 9) { std::printf("FAIL native-plane L1 dispatch count\n"); ++failures; }
}

template <class Exception, class F>
void reject(const char* name, F call, const AlignedVector<int16_t>& output,
            const AlignedVector<int16_t>& other, const AlignedVector<int16_t>& third) {
    bool threw = false;
    try { call(); } catch (const Exception&) { threw = true; }
    if (!threw) { std::printf("FAIL accepted invalid %s\n", name); ++failures; }
    for (const auto* plane : {&output, &other, &third}) {
        for (auto v : *plane) if (v != kSentinel) {
            std::printf("FAIL modified output after invalid %s\n", name); ++failures; break;
        }
    }
}

void invalid_cases(OpenCLFrontend& cl) {
    constexpr int w = 128, h = 24;
    AlignedVector<uint8_t> bgra(static_cast<size_t>(w) * h * 4);
    AlignedVector<int16_t> src(static_cast<size_t>(w) * h), out(static_cast<size_t>(w) * h, kSentinel);
    AlignedVector<int16_t> other(static_cast<size_t>(w) * h, kSentinel);
    AlignedVector<int16_t> third(static_cast<size_t>(w) * h, kSentinel);
    const auto before = cl.dispatch_count();
    auto bad = [&](const char* name, auto call) {
        reject<std::invalid_argument>(name, call, out, other, third);
    };
    auto too_large = [&](const char* name, auto call) {
        reject<std::length_error>(name, call, out, other, third);
    };
    bad("null color input", [&] { cl.ConvertBgra(nullptr, bgra.size(), w, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); });
    bad("truncated color input", [&] { cl.ConvertBgra(bgra.data(), 1, w, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); });
    bad("odd color width", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w - 1, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); });
    bad("short color stride", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4 - 1, out.data(), w, other.data(), third.data(), w / 2); });
    bad("short luma output stride", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, out.data(), w - 1, other.data(), third.data(), w / 2); });
    bad("short chroma stride", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, out.data(), w, other.data(), third.data(), w / 2 - 1); });
    bad("null wavelet input", [&] { cl.ForwardHorizontal26(nullptr, w, h, w, out.data(), w / 2, other.data(), w / 2); });
    bad("unsupported prescale", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, out.data(), w / 2, other.data(), w / 2, 1); });
    bad("short horizontal source stride", [&] { cl.ForwardHorizontal26(src.data(), w, h, w - 1, out.data(), w / 2, other.data(), w / 2); });
    bad("short horizontal output stride", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, out.data(), w / 2 - 1, other.data(), w / 2); });
    bad("short horizontal high stride", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, out.data(), w / 2, other.data(), w / 2 - 1); });
    bad("short vertical source stride", [&] { cl.ForwardVertical26(src.data(), w, h, w - 1, out.data(), w, other.data(), w); });
    bad("short vertical output stride", [&] { cl.ForwardVertical26(src.data(), w, h, w, out.data(), w - 1, other.data(), w); });
    bad("short vertical high stride", [&] { cl.ForwardVertical26(src.data(), w, h, w, out.data(), w, other.data(), w - 1); });
    bad("negative source stride", [&] { cl.ForwardVertical26(src.data(), w, h, -1, out.data(), w, other.data(), w); });
    bad("null color output", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, nullptr, w, other.data(), third.data(), w / 2); });
    bad("null Cr output", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, out.data(), w, nullptr, third.data(), w / 2); });
    bad("null Cb output", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, out.data(), w, other.data(), nullptr, w / 2); });
    bad("zero color width", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), 0, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); });
    bad("zero color height", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, 0, w * 4, out.data(), w, other.data(), third.data(), w / 2); });
    bad("null horizontal low", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, nullptr, w / 2, other.data(), w / 2); });
    bad("null horizontal high", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, out.data(), w / 2, nullptr, w / 2); });
    bad("null vertical input", [&] { cl.ForwardVertical26(nullptr, w, h, w, out.data(), w, other.data(), w); });
    bad("null vertical low", [&] { cl.ForwardVertical26(src.data(), w, h, w, nullptr, w, other.data(), w); });
    bad("null vertical high", [&] { cl.ForwardVertical26(src.data(), w, h, w, out.data(), w, nullptr, w); });
    bad("zero horizontal height", [&] { cl.ForwardHorizontal26(src.data(), w, 0, w, out.data(), w / 2, other.data(), w / 2); });
    bad("zero vertical width", [&] { cl.ForwardVertical26(src.data(), 0, h, w, out.data(), w, other.data(), w); });
    bad("odd horizontal width", [&] { cl.ForwardHorizontal26(src.data(), w - 1, h, w, out.data(), w / 2, other.data(), w / 2); });
    bad("odd vertical height", [&] { cl.ForwardVertical26(src.data(), w, h - 1, w, out.data(), w, other.data(), w); });
    bad("short horizontal width", [&] { cl.ForwardHorizontal26(src.data(), 4, h, w, out.data(), w / 2, other.data(), w / 2); });
    bad("short vertical height", [&] { cl.ForwardVertical26(src.data(), w, 4, w, out.data(), w, other.data(), w); });
    too_large("overflow color stride", [&] { cl.ConvertBgra(bgra.data(), std::numeric_limits<size_t>::max(), w, h, std::numeric_limits<size_t>::max(), out.data(), w, other.data(), third.data(), w / 2); });
    too_large("extreme color extent", [&] { cl.ConvertBgra(bgra.data(), std::numeric_limits<size_t>::max(), w, std::numeric_limits<int>::max(), w * 4, out.data(), w, other.data(), third.data(), w / 2); });
    too_large("extreme wavelet extent", [&] { cl.ForwardHorizontal26(src.data(), w, std::numeric_limits<int>::max(), std::numeric_limits<int>::max(), out.data(), w / 2, other.data(), w / 2); });
    too_large("over-budget horizontal extent", [&] { cl.ForwardHorizontal26(src.data(), 8192, 32768, 8192, out.data(), 4096, other.data(), 4096); });
    if (cl.dispatch_count() != before) { std::printf("FAIL invalid input dispatched a kernel\n"); ++failures; }
}

// Fail either before the final read or after copying its map to staging.
// No caller buffer may be partially published in either case.
void final_read_failure_case(DevicePolicy policy, int mode, void (OpenCLFrontend::*inject)(),
                             bool tight = false) {
    constexpr int width = 128, height = 24;
    const int stride = tight ? width : width + 8;
    const int half_stride = tight ? width / 2 : stride;
    const size_t bgra_stride = static_cast<size_t>(width) * 4 + (tight ? 0 : 16);
    AlignedVector<uint8_t> bgra(bgra_stride * height, 0xA5);
    AlignedVector<int16_t> src(static_cast<size_t>(stride) * height, 0);
    for (int y = 0; y < height; ++y) for (int x = 0; x < width; ++x) {
        auto* p = bgra.data() + static_cast<size_t>(y) * bgra_stride + 4 * x;
        p[0] = x * 7 + y; p[1] = y * 3 + x; p[2] = x + y * 11; p[3] = 255;
        src[static_cast<size_t>(y) * stride + x] = static_cast<int16_t>((x * 13 + y * 31) % 1025);
    }
    const size_t output_size = static_cast<size_t>(stride) * height + 2 * kGuard;
    AlignedVector<int16_t> first(output_size, kSentinel), second(output_size, kSentinel), third(output_size, kSentinel);
    OpenCLFrontend cl(policy);
    const char* name = mode == 0 ? "color" : mode == 1 ? "horizontal" : "vertical";
    auto call = [&] {
        if (mode == 0) {
            cl.ConvertBgra(bgra.data(), bgra.size(), width, height, bgra_stride,
                           first.data() + kGuard, stride, second.data() + kGuard, third.data() + kGuard, half_stride);
        } else if (mode == 1) {
            cl.ForwardHorizontal26(src.data(), width, height, stride,
                                   first.data() + kGuard, half_stride, second.data() + kGuard, half_stride);
        } else {
            cl.ForwardVertical26(src.data(), width, height, stride,
                                 first.data() + kGuard, stride, second.data() + kGuard, stride);
        }
    };
    const auto dispatches = cl.dispatch_count();
    const auto reads = cl.successful_read_count();
    const auto injections = cl.injected_failure_count();
    if (cl.poisoned()) { std::printf("FAIL %s fresh instance poisoned\n", name); ++failures; }
    (cl.*inject)();
    bool threw = false;
    try { call(); } catch (const std::runtime_error&) { threw = true; }
    if (!threw || !cl.poisoned() || cl.dispatch_count() != dispatches + 1 ||
        cl.successful_read_count() != reads + (mode == 0 ? 2 : 1) ||
        cl.injected_failure_count() != injections + 1) {
        std::printf("FAIL %s final-read injection or preceding reads\n", name); ++failures;
    }
    for (const auto* output : {&first, &second, &third}) for (auto v : *output) {
        if (v != kSentinel) { std::printf("FAIL %s failed read published output\n", name); ++failures; break; }
    }
    const auto resources = cl.resources();
#if defined(__APPLE__)
    if (resources.direct_uploads != (tight ? 1u : 0u) || resources.private_reads ||
        resources.private_read_bytes) {
        std::printf("FAIL %s caller buffer staging counters\n", name); ++failures;
    }
#endif
    if (resources.buffers_live != 0 || resources.bytes_live != 0 ||
        resources.dispatches != cl.dispatch_count() || resources.reads != cl.successful_read_count()) {
        std::printf("FAIL %s resource accounting after failed read\n", name); ++failures;
    }

    // Poisoned sessions must reject even a valid retry before dispatch/read.
    const auto poisoned_dispatches = cl.dispatch_count(), poisoned_reads = cl.successful_read_count();
    threw = false;
    try { call(); } catch (const std::runtime_error&) { threw = true; }
    if (!threw || !cl.poisoned() || cl.dispatch_count() != poisoned_dispatches ||
        cl.successful_read_count() != poisoned_reads || cl.injected_failure_count() != injections + 1) {
        std::printf("FAIL %s poisoned retry was not refused before dispatch\n", name); ++failures;
    }
    for (const auto* output : {&first, &second, &third}) for (auto v : *output) {
        if (v != kSentinel) { std::printf("FAIL %s poisoned retry published output\n", name); ++failures; break; }
    }
}

void policy_control(const OpenCLFrontend& cl, bool gpu_required) {
    if (gpu_required && !cl.info().is_gpu) {
        std::printf("FAIL: --gpu-required selected a non-GPU device\n"); ++failures;
    }
    const auto cpu = hypercine::opencl::DiscoverDevice(DevicePolicy::CpuOnly);
    if (!cpu.available) {
        bool threw = false;
        try { OpenCLFrontend refused(DevicePolicy::CpuOnly); } catch (const std::runtime_error&) { threw = true; }
        if (!threw) { std::printf("FAIL: CpuOnly policy did not refuse an unavailable class\n"); ++failures; }
        else std::printf("policy PASS CpuOnly unavailable and refused\n");
    } else {
        OpenCLFrontend cpu_frontend(DevicePolicy::CpuOnly);
        if (cpu_frontend.info().is_gpu) { std::printf("FAIL: CpuOnly selected a GPU\n"); ++failures; }
        else std::printf("policy PASS CpuOnly selected a CPU device\n");
    }
}

// #421 O2: verify unequal padded native plane strides (Cr.stride != Cb.stride)
// with poisoned sentinels, verifying input & padding immutability, all 36
// pyramid bands, and complete CFHD packet parity.
void unequal_padded_native_planes_case(DevicePolicy policy, int w, int h) {
    using namespace hypercine::standalone;
    const FilmScan3Geometry geometry{w, h};
    const auto cpu = detail::CpuFrontend(geometry, WaveletIsa::Scalar, detail::Cg709Isa::Scalar);
    const auto gpu = std::make_shared<hypercine::opencl::FilmScanFrontend>(geometry, policy);
    const int pads[3] = {16, 8, 24};
    const int16_t sentinels[3] = {-11111, -22222, 22222};
    Planes planes{Plane(w, h), Plane(w / 2, h), Plane(w / 2, h)};
    HyperCineTest::DeterministicPRNG rng(0x1337BEEFu + static_cast<uint32_t>(w * 13 + h));
    for (int c = 0; c < 3; ++c) {
        auto& p = planes[c];
        p.stride = align8(p.width) + pads[c];
        p.pixels.assign(static_cast<size_t>(p.stride) * h, sentinels[c]);
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < p.width; ++x)
                p.pixels[static_cast<size_t>(y) * p.stride + x] =
                    static_cast<int16_t>(rng.Next() % 1025);
        p.pixels[0] = c == 0 ? 1024 : 0;
        p.pixels[static_cast<size_t>(h - 1) * p.stride + p.width - 1] = c == 2 ? 1024 : 512;
    }
    const std::array<hypercine::standalone::AlignedVector<int16_t>, 3> saved{
        {planes[0].pixels, planes[1].pixels, planes[2].pixels}};
    const auto cpu_pyr = cpu->TransformPlanes(planes, true);
    const auto gpu_pyr = gpu->TransformPlanes(planes, true);
    opencl_test::pyramid(cpu_pyr, gpu_pyr);
    FilmScan3Encoder enc_cpu(geometry), enc_gpu(geometry);
    detail::FrontendAccess::Use(enc_cpu, cpu, hypercine::detail::CpuIsa::Scalar);
    detail::FrontendAccess::Use(enc_gpu, gpu);
    enc_cpu.SetSessionQuality(hypercine::EncodingQuality::FilmScan3);
    enc_gpu.SetSessionQuality(hypercine::EncodingQuality::FilmScan3);
    const auto pkt_cpu = enc_cpu.Encode(planes);
    const auto pkt_gpu = enc_gpu.Encode(planes);
    opencl_test::packet(pkt_cpu, pkt_gpu, 0, 0);
    for (int c = 0; c < 3; ++c) {
        if (planes[c].pixels != saved[c]) {
            std::printf("FAIL unequal padded native plane %d modified input/padding at %dx%d\n", c, w, h);
            ++failures;
        }
    }
    const auto res = gpu->stages().resources();
    if (res.buffers_live != 0 || res.bytes_live != 0) {
        std::printf("FAIL unequal padded native live buffers %u at %dx%d\n", res.buffers_live, w, h);
        ++failures;
    }
    std::printf("O2 PASS unequal-padded native %dx%d strides=%d/%d/%d\n",
                w, h, planes[0].stride, planes[1].stride, planes[2].stride);
}

// #421 O2: temporal 6-frame varied sequence across all 6 quality profiles,
// plus diagnostics on/off parity and post-error fresh-session recovery.
void temporal_diag_and_recovery_cases(DevicePolicy policy, int w, int h) {
    using namespace hypercine::standalone;
    using Q = hypercine::EncodingQuality;
    const FilmScan3Geometry geometry{w, h};
    const auto cpu = detail::CpuFrontend(geometry, WaveletIsa::Scalar, detail::Cg709Isa::Scalar);
    const auto gpu = std::make_shared<hypercine::opencl::FilmScanFrontend>(geometry, policy);
    const size_t pitch = static_cast<size_t>(w) * 4;
    AlignedVector<uint8_t> bgra(pitch * h, 0);
    HyperCineTest::DeterministicPRNG rng(0x1337BEEFu + static_cast<uint32_t>(w));
    auto fill_frame = [&](int f) {
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                auto* p = bgra.data() + static_cast<size_t>(y) * pitch + 4 * x;
                const int m = f % 3;
                if (m == 0) {
                    p[0] = static_cast<uint8_t>((x * 5 + y * 3 + f * 37) & 255);
                    p[1] = static_cast<uint8_t>((x * 7 + y * 11 + f * 19) & 255);
                    p[2] = static_cast<uint8_t>((x * 13 + y * 2 + f * 53) & 255);
                } else if (m == 1) {
                    p[0] = rng.NextByte(); p[1] = rng.NextByte(); p[2] = rng.NextByte();
                } else {
                    const uint8_t bar = static_cast<uint8_t>(((x / 16 + f) & 1) ? 240 : 16);
                    p[0] = bar;
                    p[1] = static_cast<uint8_t>(255 - bar);
                    p[2] = static_cast<uint8_t>(((y / 8 + f) & 1) ? 220 : 35);
                }
                p[3] = 255;
            }
        }
    };
    unsigned total_packets = 0;
    for (Q q : {Q::Low, Q::Medium, Q::High, Q::FilmScan1, Q::FilmScan2, Q::FilmScan3}) {
        FilmScan3Encoder enc_cpu(geometry), enc_gpu(geometry), enc_off(geometry);
        detail::FrontendAccess::Use(enc_cpu, cpu, hypercine::detail::CpuIsa::Scalar);
        detail::FrontendAccess::Use(enc_gpu, gpu);
        detail::FrontendAccess::Use(enc_off, gpu);
        enc_cpu.SetSessionQuality(q);
        enc_gpu.SetSessionQuality(q);
        enc_off.SetSessionQuality(q);
        enc_off.SetCoefficientHashing(false);
        size_t prev = 0;
        for (int f = 0; f < 6; ++f) {
            fill_frame(f);
            const auto r_cpu = enc_cpu.Encode(bgra.data(), bgra.size(), pitch);
            const auto r_gpu = enc_gpu.Encode(bgra.data(), bgra.size(), pitch);
            opencl_test::packet(r_cpu, r_gpu, static_cast<unsigned>(f), prev);
            // Diagnostics-off parity on frame 0 and 5.
            if (f == 0 || f == 5) {
                const auto r_off = enc_off.Encode(bgra.data(), bgra.size(), pitch);
                if (r_off.coefficient_hash != FilmScan3CoefficientHash::DiagnosticOff ||
                    r_off.sample != r_cpu.sample ||
                    r_off.tables.quant != r_cpu.tables.quant ||
                    r_off.tables.scale != r_cpu.tables.scale ||
                    !opencl_test::same(r_off.state, r_cpu.state)) {
                    std::printf("FAIL diagnostics-off parity %dx%d frame=%d\n", w, h, f);
                    ++failures;
                }
            } else {
                (void)enc_off.Encode(bgra.data(), bgra.size(), pitch);
            }
            prev = r_gpu.sample.size();
            ++total_packets;
        }
    }
    // Post-error fresh-session recovery: poison one frontend, verify state
    // rollback and refused retry, then bind a fresh frontend and confirm exact output.
    {
        auto poisoned = std::make_shared<hypercine::opencl::FilmScanFrontend>(geometry, policy);
        FilmScan3Encoder enc_cpu(geometry), enc_gpu(geometry);
        detail::FrontendAccess::Use(enc_cpu, cpu, hypercine::detail::CpuIsa::Scalar);
        detail::FrontendAccess::Use(enc_gpu, poisoned);
        enc_cpu.SetSessionQuality(Q::FilmScan3);
        enc_gpu.SetSessionQuality(Q::FilmScan3);
        fill_frame(0);
        const auto p0_cpu = enc_cpu.Encode(bgra.data(), bgra.size(), pitch);
        const auto p0_gpu = enc_gpu.Encode(bgra.data(), bgra.size(), pitch);
        opencl_test::packet(p0_cpu, p0_gpu, 0, 0);
        const auto saved_state = enc_gpu.state();
        fill_frame(1);
        poisoned->fail_next_final_read_for_testing();
        bool threw = false;
        try { (void)enc_gpu.Encode(bgra.data(), bgra.size(), pitch); } catch (const std::runtime_error&) { threw = true; }
        if (!threw || !poisoned->stages().poisoned() || !opencl_test::same(enc_gpu.state(), saved_state) ||
            poisoned->stages().resources().buffers_live != 0 ||
            poisoned->stages().resources().bytes_live != 0) {
            std::printf("FAIL post-error poison contract at %dx%d\n", w, h);
            ++failures;
        }
        const auto disp_after = poisoned->stages().dispatch_count();
        threw = false;
        try { (void)enc_gpu.Encode(bgra.data(), bgra.size(), pitch); } catch (const std::runtime_error&) { threw = true; }
        if (!threw || poisoned->stages().dispatch_count() != disp_after) {
            std::printf("FAIL poisoned frontend allowed retry dispatch at %dx%d\n", w, h);
            ++failures;
        }
        // Recover using a fresh session bound to the same encoder.
        auto fresh = std::make_shared<hypercine::opencl::FilmScanFrontend>(geometry, policy);
        detail::FrontendAccess::Use(enc_gpu, fresh);
        const auto p1_cpu = enc_cpu.Encode(bgra.data(), bgra.size(), pitch);
        const auto p1_gpu = enc_gpu.Encode(bgra.data(), bgra.size(), pitch);
        opencl_test::packet(p1_cpu, p1_gpu, 1, p0_gpu.sample.size());
    }
    std::printf("O2 PASS temporal %dx%d profiles=6 frames=6 packets=%u diag-off+recovery=OK\n",
                w, h, total_packets);
}
} // namespace

int main(int argc, char** argv) {
    bool required = false, uhd = false;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--gpu-required") == 0) required = true;
        else if (std::strcmp(argv[i], "--uhd") == 0) uhd = required = true;
        else {
            std::fprintf(stderr, "usage: test_opencl_filmscan3 [--gpu-required] [--uhd]\n");
            return 1;
        }
    }
    const DevicePolicy policy = required ? DevicePolicy::GpuOnly : DevicePolicy::PreferGpu;
    try {
        const auto device = hypercine::opencl::DiscoverDevice(policy);
        if (!device.available) {
            std::printf("OpenCL device unavailable: %s\n", device.notes.c_str());
            return required ? 1 : 77;
        }
        OpenCLFrontend cl(policy);
        std::printf("OpenCL platform=%s device=%s type=%s driver=%s gpu=%d\n",
                    cl.info().platform_name.c_str(), cl.info().device_name.c_str(),
                    cl.info().device_type.c_str(), cl.info().driver_version.c_str(),
                    cl.info().is_gpu ? 1 : 0);
        const auto& info = cl.info();
        std::printf("OpenCL vendor=%s version=%s compiler=%s compute_units=%u "
                    "global_bytes=%llu max_alloc_bytes=%llu\n",
                    info.device_vendor.c_str(), info.device_version.c_str(),
                    info.opencl_c_version.c_str(), info.max_compute_units,
                    static_cast<unsigned long long>(info.global_mem_bytes),
                    static_cast<unsigned long long>(info.max_alloc_bytes));
        std::printf("%s\n", cl.KernelFingerprint().c_str());
        if (!cl.BuildLog().empty()) std::printf("build log:\n%s\n", cl.BuildLog().c_str());
        invalid_cases(cl);
        for (int mode = 0; mode < 3; ++mode) {
            final_read_failure_case(policy, mode, &OpenCLFrontend::fail_next_final_read_for_testing);
#if defined(__APPLE__)
            final_read_failure_case(policy, mode, &OpenCLFrontend::fail_next_final_unmap_for_testing);
            // Tight caller buffers must still remain untouched on every failed stage.
            final_read_failure_case(policy, mode, &OpenCLFrontend::fail_next_final_read_for_testing, true);
            final_read_failure_case(policy, mode, &OpenCLFrontend::fail_next_final_unmap_for_testing, true);
#endif
        }
        for (const auto geometry : {std::pair<int,int>{128, 24}, {256, 256}, {1920, 1080},
                                    {1920, 1088}, {130, 26}, {6, 6}}) {
            for (bool padded : {false, true}) for (int pattern = 0; pattern != 6; ++pattern) {
                if (geometry.first >= 128 && geometry.first != 130) color_case(cl, geometry.first, geometry.second, padded, pattern);
                wavelet_case(cl, geometry.first, geometry.second, padded, pattern);
            }
        }
        for (const auto geometry : {std::pair<int,int>{128, 24}, {256, 256}, {1920, 1080}, {1920, 1088}}) {
            for (int pattern = 0; pattern < 2; ++pattern) {
                l1_color_chain(cl, geometry.first, geometry.second, pattern);
                l1_native_planes(cl, geometry.first, geometry.second, pattern);
            }
        }
        policy_control(cl, required);
        for (const auto geometry : {std::pair<int,int>{128, 24}, {256, 256}, {1920, 1080}})
            unequal_padded_native_planes_case(policy, geometry.first, geometry.second);
        for (const auto geometry : {std::pair<int,int>{256, 256}, {1920, 1080}})
            temporal_diag_and_recovery_cases(policy, geometry.first, geometry.second);
        opencl_test::run(policy, required, uhd);
        const auto resources = cl.resources();
        if (resources.buffers_live != 0 || resources.bytes_live != 0 ||
            resources.buffers_created == 0 || resources.peak_bytes == 0 ||
            resources.dispatches == 0 || resources.reads == 0 ||
            resources.dispatches != cl.dispatch_count() ||
            resources.reads != cl.successful_read_count()) {
            std::printf("FAIL resource accounting live=%u bytes=%zu created=%u peak=%zu dispatches=%llu reads=%llu\n",
                        resources.buffers_live, resources.bytes_live, resources.buffers_created,
                        resources.peak_bytes, static_cast<unsigned long long>(resources.dispatches),
                        static_cast<unsigned long long>(resources.reads));
            ++failures;
        } else {
            std::printf("resources PASS buffers_created=%u peak_bytes=%zu dispatches=%llu reads=%llu live=0\n",
                        resources.buffers_created, resources.peak_bytes,
                        static_cast<unsigned long long>(resources.dispatches),
                        static_cast<unsigned long long>(resources.reads));
        }
    } catch (const std::exception& e) { std::printf("FAIL: %s\n", e.what()); return 1; }
    if (failures) { std::printf("FAIL: %d mismatches\n", failures); return 1; }
    std::printf("PASS: OpenCL color, wavelets, padding and six-profile packet parity\n");
    return 0;
}
