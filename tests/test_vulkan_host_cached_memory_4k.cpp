// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S25: 4K qualification of the Vulkan P1 copy-out HOST_CACHED path.
//
// The S24 gate (tests/test_vulkan_host_cached_memory.cpp) prefers a
// HOST_VISIBLE|HOST_COHERENT|HOST_CACHED memory type and falls back to
// HOST_VISIBLE|HOST_COHERENT only when the device has none. S25 pins that
// same contract at the 3840x2160 boundary (8.294.400 pixels, the largest
// geometry a resident session admits) on one host:
//   * 3 bit-exact parity cases (color, wavelet_h, wavelet_v) against the CPU
//     reference, counting 33.177.600 compared samples;
//   * 3 wall-time ceilings at 3840x2160 (1 warmup + 7 timings, median):
//     color <= 260.0 ms, wavelet_h <= 150.0 ms, wavelet_v <= 170.0 ms;
//     total 6 checks.
// The ceilings are host-specific (NVIDIA A2). Another host is red, never a
// skip: a missing device is a failure with Exit 1, not 77.

#include "hypercine/vulkan_frontend.h"
#include "hypercine/standalone.h"
#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <random>
#include <string>
#include <vector>

namespace {

int g_failures = 0;

struct CompareStats {
    uint64_t compared = 0;
};

// Reports the first difference with a stable, unambiguous location line.
bool compare_plane(const int16_t* cpu, const int16_t* gpu, int w, int h, int stride,
                   const char* path, const char* plane, CompareStats& out) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            const int16_t e = cpu[static_cast<size_t>(y) * stride + x];
            const int16_t a = gpu[static_cast<size_t>(y) * stride + x];
            ++out.compared;
            if (e != a) {
                std::printf("MISMATCH case=%s,plane=%s,x=%d,y=%d,expected=%d,actual=%d\n",
                            path, plane, x, y,
                            static_cast<int>(e), static_cast<int>(a));
                ++g_failures;
                return false;
            }
        }
    }
    return true;
}

std::vector<uint8_t> make_bgra(int w, int h, size_t stride, uint32_t seed) {
    std::vector<uint8_t> buf(stride * static_cast<size_t>(h), 0);
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> noise(0, 255);
    for (int y = 0; y < h; ++y) {
        uint8_t* row = buf.data() + static_cast<size_t>(y) * stride;
        for (int x = 0; x < w; ++x) {
            uint8_t* p = row + static_cast<size_t>(x) * 4u;
            p[0] = static_cast<uint8_t>(noise(rng));
            p[1] = static_cast<uint8_t>(noise(rng));
            p[2] = static_cast<uint8_t>(noise(rng));
            p[3] = 255;
        }
    }
    return buf;
}

std::vector<int16_t> make_plane(int w, int h, int stride, uint32_t seed) {
    std::vector<int16_t> plane(static_cast<size_t>(stride) * h, 0);
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> full(-32768, 32767);
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            plane[static_cast<size_t>(y) * stride + x] = static_cast<int16_t>(full(rng));
        }
    }
    return plane;
}

bool run_color_parity(hypercine::vulkan::VulkanFrontend& vk, int w, int h,
                      uint64_t& samples) {
    const size_t stride = static_cast<size_t>(w) * 4;
    auto bgra = make_bgra(w, h, stride, 0x52530000u);

    const int y_stride = (w + 7) & ~7;
    const int c_stride = ((w / 2) + 7) & ~7;
    std::vector<int16_t> cy(static_cast<size_t>(y_stride) * h, 0);
    std::vector<int16_t> ccr(static_cast<size_t>(c_stride) * h, 0);
    std::vector<int16_t> ccb(static_cast<size_t>(c_stride) * h, 0);
    std::vector<int16_t> vy(static_cast<size_t>(y_stride) * h, 0);
    std::vector<int16_t> vcr(static_cast<size_t>(c_stride) * h, 0);
    std::vector<int16_t> vcb(static_cast<size_t>(c_stride) * h, 0);

    auto cpu = hypercine::standalone::ConvertFilmScan3Bgra(bgra.data(), bgra.size(), w, h, stride);
    for (int y = 0; y < h; ++y) {
        std::memcpy(&cy[static_cast<size_t>(y) * y_stride],
                    &cpu[0].pixels[static_cast<size_t>(y) * cpu[0].stride],
                    sizeof(int16_t) * static_cast<size_t>(w));
        std::memcpy(&ccr[static_cast<size_t>(y) * c_stride],
                    &cpu[1].pixels[static_cast<size_t>(y) * cpu[1].stride],
                    sizeof(int16_t) * static_cast<size_t>(w / 2));
        std::memcpy(&ccb[static_cast<size_t>(y) * c_stride],
                    &cpu[2].pixels[static_cast<size_t>(y) * cpu[2].stride],
                    sizeof(int16_t) * static_cast<size_t>(w / 2));
    }

    vk.ConvertBgra(bgra.data(), bgra.size(), w, h, stride,
                   vy.data(), y_stride, vcr.data(), vcb.data(), c_stride);

    CompareStats s;
    bool ok = true;
    ok &= compare_plane(cy.data(), vy.data(), w, h, y_stride, "color", "Y", s);
    ok &= compare_plane(ccr.data(), vcr.data(), w / 2, h, c_stride, "color", "Cr", s);
    ok &= compare_plane(ccb.data(), vcb.data(), w / 2, h, c_stride, "color", "Cb", s);
    samples += s.compared;
    return ok;
}

bool run_wavelet_h_parity(hypercine::vulkan::VulkanFrontend& vk, int w, int h,
                          uint64_t& samples) {
    const int stride = w;
    auto src = make_plane(w, h, stride, 0x52434800u);
    const int half = w / 2;
    const int ostride = (half + 7) & ~7;

    std::vector<int16_t> cl(static_cast<size_t>(ostride) * h, 0);
    std::vector<int16_t> ch(static_cast<size_t>(ostride) * h, 0);
    std::vector<int16_t> vl(static_cast<size_t>(ostride) * h, 0);
    std::vector<int16_t> vh(static_cast<size_t>(ostride) * h, 0);

    HyperCine_ForwardHorizontal26_CPU(src.data(), w, h, stride,
                                     cl.data(), ostride, ch.data(), ostride);
    vk.ForwardHorizontal26(src.data(), w, h, stride,
                           vl.data(), ostride, vh.data(), ostride);

    CompareStats s;
    bool ok = true;
    ok &= compare_plane(cl.data(), vl.data(), half, h, ostride, "wavelet_h", "low", s);
    ok &= compare_plane(ch.data(), vh.data(), half, h, ostride, "wavelet_h", "high", s);
    samples += s.compared;
    return ok;
}

bool run_wavelet_v_parity(hypercine::vulkan::VulkanFrontend& vk, int w, int h,
                          uint64_t& samples) {
    const int stride = w;
    auto src = make_plane(w, h, stride, 0x52435600u);
    const int half_h = h / 2;
    const int ostride = (w + 7) & ~7;

    std::vector<int16_t> cl(static_cast<size_t>(ostride) * half_h, 0);
    std::vector<int16_t> ch(static_cast<size_t>(ostride) * half_h, 0);
    std::vector<int16_t> vl(static_cast<size_t>(ostride) * half_h, 0);
    std::vector<int16_t> vh(static_cast<size_t>(ostride) * half_h, 0);

    HyperCine_ForwardVertical26_CPU(src.data(), w, h, stride,
                                   cl.data(), ostride, ch.data(), ostride);
    vk.ForwardVertical26(src.data(), w, h, stride,
                         vl.data(), ostride, vh.data(), ostride);

    CompareStats s;
    bool ok = true;
    ok &= compare_plane(cl.data(), vl.data(), w, half_h, ostride, "wavelet_v", "low", s);
    ok &= compare_plane(ch.data(), vh.data(), w, half_h, ostride, "wavelet_v", "high", s);
    samples += s.compared;
    return ok;
}

double median_wall_ms(int reps, const std::function<void()>& fn) {
    fn(); // warmup
    std::vector<double> ms;
    ms.reserve(static_cast<size_t>(reps));
    for (int i = 0; i < reps; ++i) {
        auto t0 = std::chrono::steady_clock::now();
        fn();
        auto t1 = std::chrono::steady_clock::now();
        ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());
    }
    std::sort(ms.begin(), ms.end());
    return ms[ms.size() / 2];
}

} // namespace

int main() {
    auto info = hypercine::vulkan::DiscoverDevice();
    if (!info.available) {
        std::printf("S25 RESULT: FAIL (no Vulkan device)\n");
        return 1;
    }

    hypercine::vulkan::VulkanFrontend vk;
    if (!vk.info().available) {
        std::printf("S25 RESULT: FAIL (no Vulkan device)\n");
        return 1;
    }

    const int W = 3840, H = 2160;
    uint64_t samples = 0;

    bool parity_ok = true;
    parity_ok &= run_color_parity(vk, W, H, samples);
    parity_ok &= run_wavelet_h_parity(vk, W, H, samples);
    parity_ok &= run_wavelet_v_parity(vk, W, H, samples);

    const int reps = 7;
    const double ceiling_color = 260.0;
    const double ceiling_h = 150.0;
    const double ceiling_v = 170.0;

    double color_ms = 0.0, h_ms = 0.0, v_ms = 0.0;
    {
        const size_t stride = static_cast<size_t>(W) * 4;
        auto bgra = make_bgra(W, H, stride, 0x52435701u);
        const int y_stride = (W + 7) & ~7;
        const int c_stride = ((W / 2) + 7) & ~7;
        std::vector<int16_t> y(static_cast<size_t>(y_stride) * H, 0);
        std::vector<int16_t> cr(static_cast<size_t>(c_stride) * H, 0);
        std::vector<int16_t> cb(static_cast<size_t>(c_stride) * H, 0);
        color_ms = median_wall_ms(reps, [&]() {
            vk.ConvertBgra(bgra.data(), bgra.size(), W, H, stride,
                           y.data(), y_stride, cr.data(), cb.data(), c_stride);
        });
    }
    {
        auto src = make_plane(W, H, W, 0x52435702u);
        const int half = W / 2;
        const int ostride = (half + 7) & ~7;
        std::vector<int16_t> low(static_cast<size_t>(ostride) * H, 0);
        std::vector<int16_t> high(static_cast<size_t>(ostride) * H, 0);
        h_ms = median_wall_ms(reps, [&]() {
            vk.ForwardHorizontal26(src.data(), W, H, W,
                                   low.data(), ostride, high.data(), ostride);
        });
    }
    {
        const int stride = W;
        auto src = make_plane(W, H, stride, 0x52435703u);
        const int half_h = H / 2;
        const int ostride = (W + 7) & ~7;
        std::vector<int16_t> low(static_cast<size_t>(ostride) * half_h, 0);
        std::vector<int16_t> high(static_cast<size_t>(ostride) * half_h, 0);
        v_ms = median_wall_ms(reps, [&]() {
            vk.ForwardVertical26(src.data(), W, H, stride,
                                 low.data(), ostride, high.data(), ostride);
        });
    }

    const bool wall_ok = color_ms <= ceiling_color && h_ms <= ceiling_h && v_ms <= ceiling_v;

    const uint64_t cases = 3;
    const uint64_t wall_checks = 3;
    const uint64_t checks = cases + wall_checks;
    std::printf("S25 cases=%llu samples=%llu wall_checks=%llu checks=%llu\n",
                static_cast<unsigned long long>(cases),
                static_cast<unsigned long long>(samples),
                static_cast<unsigned long long>(wall_checks),
                static_cast<unsigned long long>(checks));
    std::printf("S25 wall_ms color=%.1f wavelet_h=%.1f wavelet_v=%.1f ceilings=%.1f/%.1f/%.1f\n",
                color_ms, h_ms, v_ms, ceiling_color, ceiling_h, ceiling_v);

    if (!parity_ok || !wall_ok || g_failures != 0 || samples != 33177600ull) {
        std::printf("S25 RESULT: FAIL (parity_ok=%d wall_ok=%d failures=%d samples=%llu)\n",
                    parity_ok ? 1 : 0, wall_ok ? 1 : 0, g_failures,
                    static_cast<unsigned long long>(samples));
        return 1;
    }

    std::printf("S25 RESULT: PASS (3 parity cases, 33177600 samples, 3 host-cached 4K wall ceilings; host-specific %s)\n",
                vk.info().device_name.c_str());
    return 0;
}
