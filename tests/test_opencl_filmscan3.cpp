// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "../src/opencl/opencl_frontend.h"
#include "hypercine/standalone.h"
#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"
#include <vector>
#include "test_vectors.h"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <exception>
#include <limits>
#include <stdexcept>
#include <utility>

namespace {
using HyperCineTest::AlignedVector;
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
        else { pixel[0] = x == 0 ? 255 : 0; pixel[1] = y == height - 1 ? 255 : 0; pixel[2] = x >= width / 2 ? 255 : 0; }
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
        else value = ((x + y) & 1) ? 32767 : -32768;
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

template <class F> void reject(const char* name, F call, const AlignedVector<int16_t>& output,
                               const AlignedVector<int16_t>& other, const AlignedVector<int16_t>& third) {
    bool threw = false;
    try { call(); } catch (const std::invalid_argument&) { threw = true; }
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
    reject("null color input", [&] { cl.ConvertBgra(nullptr, bgra.size(), w, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("truncated color input", [&] { cl.ConvertBgra(bgra.data(), 1, w, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("odd color width", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w - 1, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("short color stride", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4 - 1, out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("short chroma stride", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, out.data(), w, other.data(), third.data(), w / 2 - 1); }, out, other, third);
    reject("null wavelet input", [&] { cl.ForwardHorizontal26(nullptr, w, h, w, out.data(), w / 2, other.data(), w / 2); }, out, other, third);
    reject("short horizontal source stride", [&] { cl.ForwardHorizontal26(src.data(), w, h, w - 1, out.data(), w / 2, other.data(), w / 2); }, out, other, third);
    reject("short horizontal output stride", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, out.data(), w / 2 - 1, other.data(), w / 2); }, out, other, third);
    reject("short horizontal high stride", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, out.data(), w / 2, other.data(), w / 2 - 1); }, out, other, third);
    reject("short vertical source stride", [&] { cl.ForwardVertical26(src.data(), w, h, w - 1, out.data(), w, other.data(), w); }, out, other, third);
    reject("short vertical output stride", [&] { cl.ForwardVertical26(src.data(), w, h, w, out.data(), w - 1, other.data(), w); }, out, other, third);
    reject("short vertical high stride", [&] { cl.ForwardVertical26(src.data(), w, h, w, out.data(), w, other.data(), w - 1); }, out, other, third);
    reject("negative source stride", [&] { cl.ForwardVertical26(src.data(), w, h, -1, out.data(), w, other.data(), w); }, out, other, third);
    reject("null color output", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, nullptr, w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("null Cr output", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, out.data(), w, nullptr, third.data(), w / 2); }, out, other, third);
    reject("null Cb output", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, h, w * 4, out.data(), w, other.data(), nullptr, w / 2); }, out, other, third);
    reject("zero color width", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), 0, h, w * 4, out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("zero color height", [&] { cl.ConvertBgra(bgra.data(), bgra.size(), w, 0, w * 4, out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("null horizontal low", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, nullptr, w / 2, other.data(), w / 2); }, out, other, third);
    reject("null horizontal high", [&] { cl.ForwardHorizontal26(src.data(), w, h, w, out.data(), w / 2, nullptr, w / 2); }, out, other, third);
    reject("null vertical input", [&] { cl.ForwardVertical26(nullptr, w, h, w, out.data(), w, other.data(), w); }, out, other, third);
    reject("null vertical low", [&] { cl.ForwardVertical26(src.data(), w, h, w, nullptr, w, other.data(), w); }, out, other, third);
    reject("null vertical high", [&] { cl.ForwardVertical26(src.data(), w, h, w, out.data(), w, nullptr, w); }, out, other, third);
    reject("zero horizontal height", [&] { cl.ForwardHorizontal26(src.data(), w, 0, w, out.data(), w / 2, other.data(), w / 2); }, out, other, third);
    reject("zero vertical width", [&] { cl.ForwardVertical26(src.data(), 0, h, w, out.data(), w, other.data(), w); }, out, other, third);
    reject("odd horizontal width", [&] { cl.ForwardHorizontal26(src.data(), w - 1, h, w, out.data(), w / 2, other.data(), w / 2); }, out, other, third);
    reject("odd vertical height", [&] { cl.ForwardVertical26(src.data(), w, h - 1, w, out.data(), w, other.data(), w); }, out, other, third);
    reject("short horizontal width", [&] { cl.ForwardHorizontal26(src.data(), 4, h, w, out.data(), w / 2, other.data(), w / 2); }, out, other, third);
    reject("short vertical height", [&] { cl.ForwardVertical26(src.data(), w, 4, w, out.data(), w, other.data(), w); }, out, other, third);
    reject("overflow color stride", [&] { cl.ConvertBgra(bgra.data(), std::numeric_limits<size_t>::max(), w, h, std::numeric_limits<size_t>::max(), out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("extreme color extent", [&] { cl.ConvertBgra(bgra.data(), std::numeric_limits<size_t>::max(), w, std::numeric_limits<int>::max(), w * 4, out.data(), w, other.data(), third.data(), w / 2); }, out, other, third);
    reject("extreme wavelet extent", [&] { cl.ForwardHorizontal26(src.data(), w, std::numeric_limits<int>::max(), std::numeric_limits<int>::max(), out.data(), w / 2, other.data(), w / 2); }, out, other, third);
    if (cl.dispatch_count() != before) { std::printf("FAIL invalid input dispatched a kernel\n"); ++failures; }
}
} // namespace

int main(int argc, char** argv) {
    const bool required = argc > 1 && std::strcmp(argv[1], "--gpu-required") == 0;
    try {
        const auto device = hypercine::opencl::DiscoverDevice(required);
        if (!device.available || (required && !device.is_gpu)) {
            std::printf("OpenCL device unavailable: %s\n", device.notes.c_str());
            return required ? 1 : 77;
        }
        OpenCLFrontend cl(required);
        if (required && !cl.info().is_gpu) { std::printf("FAIL: selected device is not a GPU\n"); return 1; }
        std::printf("OpenCL platform=%s device=%s driver=%s gpu=%d\n", cl.info().platform_name.c_str(),
                    cl.info().device_name.c_str(), cl.info().driver_version.c_str(), cl.info().is_gpu ? 1 : 0);
        invalid_cases(cl);
        for (const auto geometry : {std::pair<int,int>{128, 24}, {256, 256}, {1920, 1080}, {130, 26}, {6, 6}}) {
            for (bool padded : {false, true}) for (int pattern = 0; pattern != 4; ++pattern) {
                if (geometry.first >= 128 && geometry.first != 130 && pattern != 3) color_case(cl, geometry.first, geometry.second, padded, pattern);
                wavelet_case(cl, geometry.first, geometry.second, padded, pattern);
            }
        }
    } catch (const std::exception& e) { std::printf("FAIL: %s\n", e.what()); return 1; }
    if (failures) { std::printf("FAIL: %d mismatches\n", failures); return 1; }
    std::printf("PASS: OpenCL color and wavelet active pixels and padding\n");
    return 0;
}
