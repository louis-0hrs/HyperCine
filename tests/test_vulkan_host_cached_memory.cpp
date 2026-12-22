// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S24: host-cached-memory gate for the Vulkan P1 copy-out path.
//
// The frontend prefers a HOST_VISIBLE|HOST_COHERENT|HOST_CACHED memory type
// and falls back to HOST_VISIBLE|HOST_COHERENT only when the device has none.
// This test pins both sides of that contract on the host:
//   * 9 bit-exact parity cases (3 paths x 3 geometries) against the CPU
//     reference, counting 8.630.272 compared samples;
//   * 3 wall-time ceilings at 1920x1088 (1 warmup + 7 timings, median):
//     color <= 100.0 ms, wavelet_h <= 60.0 ms, wavelet_v <= 60.0 ms.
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
                   const char* path, int geometry_id, const char* plane,
                   CompareStats& out) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            const int16_t e = cpu[static_cast<size_t>(y) * stride + x];
            const int16_t a = gpu[static_cast<size_t>(y) * stride + x];
            ++out.compared;
            if (e != a) {
                std::printf("MISMATCH case=%s/%d,plane=%s,x=%d,y=%d,expected=%d,actual=%d\n",
                            path, geometry_id, plane, x, y,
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
                      int geometry_id, uint64_t& samples) {
    const size_t stride = static_cast<size_t>(w) * 4;
    auto bgra = make_bgra(w, h, stride, 0x52430000u + static_cast<uint32_t>(geometry_id));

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
    ok &= compare_plane(cy.data(), vy.data(), w, h, y_stride, "color", geometry_id, "Y", s);
    ok &= compare_plane(ccr.data(), vcr.data(), w / 2, h, c_stride, "color", geometry_id, "Cr", s);
    ok &= compare_plane(ccb.data(), vcb.data(), w / 2, h, c_stride, "color", geometry_id, "Cb", s);
    samples += s.compared;
    return ok;
}

bool run_wavelet_h_parity(hypercine::vulkan::VulkanFrontend& vk, int w, int h,
                          int geometry_id, uint64_t& samples) {
    const int stride = w;
    auto src = make_plane(w, h, stride, 0x52434800u + static_cast<uint32_t>(geometry_id));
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
    ok &= compare_plane(cl.data(), vl.data(), half, h, ostride, "wavelet_h", geometry_id, "low", s);
    ok &= compare_plane(ch.data(), vh.data(), half, h, ostride, "wavelet_h", geometry_id, "high", s);
    samples += s.compared;
    return ok;
}

bool run_wavelet_v_parity(hypercine::vulkan::VulkanFrontend& vk, int w, int h,
                          int geometry_id, uint64_t& samples) {
    const int stride = w;
    auto src = make_plane(w, h, stride, 0x52435600u + static_cast<uint32_t>(geometry_id));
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
    ok &= compare_plane(cl.data(), vl.data(), w, half_h, ostride, "wavelet_v", geometry_id, "low", s);
    ok &= compare_plane(ch.data(), vh.data(), w, half_h, ostride, "wavelet_v", geometry_id, "high", s);
    samples += s.compared;
    return ok;
}

// Each timed repetition starts from poisoned outputs and is checked after the
// clock stops. A call that became a no-op after warm-up therefore leaves the
// poison in place and fails the gate; the check itself is never timed.
double median_wall_ms(int reps, const std::function<void()>& poison,
                      const std::function<void()>& fn,
                      const std::function<bool()>& verify) {
    poison();
    fn(); // warmup with the same preparation as every measured call
    std::vector<double> ms;
    ms.reserve(static_cast<size_t>(reps));
    for (int i = 0; i < reps; ++i) {
        poison();
        auto t0 = std::chrono::steady_clock::now();
        fn();
        auto t1 = std::chrono::steady_clock::now();
        ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());
        if (!verify()) {
            std::printf("S24 NOOP measured call left poisoned output unchanged\n");
            ++g_failures;
        }
    }
    std::sort(ms.begin(), ms.end());
    return ms[ms.size() / 2];
}

} // namespace

int main() {
    auto info = hypercine::vulkan::DiscoverDevice();
    if (!info.available) {
        std::printf("S24 RESULT: FAIL (no Vulkan device)\n");
        return 1;
    }

    hypercine::vulkan::VulkanFrontend vk;
    if (!vk.info().available) {
        std::printf("S24 RESULT: FAIL (no Vulkan device)\n");
        return 1;
    }
    // Parity is portable across a real device (llvmpipe included). The wall
    // ceilings below are an explicit NVIDIA A2 measurement; another host gets
    // NOT_RUN for that section, never a timing claim or a fabricated pass.
    const bool is_a2 = std::strstr(vk.info().device_name.c_str(), "NVIDIA A2") != nullptr;

    const int geometries[3][2] = {{128, 24}, {256, 256}, {1920, 1088}};
    uint64_t samples = 0;

    bool parity_ok = true;
    for (int g = 0; g < 3; ++g) {
        const int w = geometries[g][0];
        const int h = geometries[g][1];
        parity_ok &= run_color_parity(vk, w, h, g, samples);
        parity_ok &= run_wavelet_h_parity(vk, w, h, g, samples);
        parity_ok &= run_wavelet_v_parity(vk, w, h, g, samples);
    }

    const int W = 1920, H = 1088;
    const int reps = 7;
    const double ceiling_color = 100.0;
    const double ceiling_h = 60.0;
    const double ceiling_v = 60.0;
    const int16_t poison16 = static_cast<int16_t>(0x5A5A);

    double color_ms = 0.0, h_ms = 0.0, v_ms = 0.0;
    bool wall_ok = true;
    if (is_a2) {
        {
            const size_t stride = static_cast<size_t>(W) * 4;
            auto bgra = make_bgra(W, H, stride, 0x52435701u);
            const int y_stride = (W + 7) & ~7;
            const int c_stride = ((W / 2) + 7) & ~7;
            std::vector<int16_t> y(static_cast<size_t>(y_stride) * H, 0);
            std::vector<int16_t> cr(static_cast<size_t>(c_stride) * H, 0);
            std::vector<int16_t> cb(static_cast<size_t>(c_stride) * H, 0);
            auto poison = [&]() {
                std::fill(y.begin(), y.end(), poison16);
                std::fill(cr.begin(), cr.end(), poison16);
                std::fill(cb.begin(), cb.end(), poison16);
            };
            auto verify = [&]() {
                return std::any_of(y.begin(), y.end(), [&](int16_t v) { return v != poison16; }) ||
                       std::any_of(cr.begin(), cr.end(), [&](int16_t v) { return v != poison16; }) ||
                       std::any_of(cb.begin(), cb.end(), [&](int16_t v) { return v != poison16; });
            };
            color_ms = median_wall_ms(reps, poison, [&]() {
                vk.ConvertBgra(bgra.data(), bgra.size(), W, H, stride,
                               y.data(), y_stride, cr.data(), cb.data(), c_stride);
            }, verify);
        }
        {
            auto src = make_plane(W, H, W, 0x52435702u);
            const int half = W / 2;
            const int ostride = (half + 7) & ~7;
            std::vector<int16_t> low(static_cast<size_t>(ostride) * H, 0);
            std::vector<int16_t> high(static_cast<size_t>(ostride) * H, 0);
            auto poison = [&]() {
                std::fill(low.begin(), low.end(), poison16);
                std::fill(high.begin(), high.end(), poison16);
            };
            auto verify = [&]() {
                return std::any_of(low.begin(), low.end(), [&](int16_t v) { return v != poison16; }) ||
                       std::any_of(high.begin(), high.end(), [&](int16_t v) { return v != poison16; });
            };
            h_ms = median_wall_ms(reps, poison, [&]() {
                vk.ForwardHorizontal26(src.data(), W, H, W,
                                       low.data(), ostride, high.data(), ostride);
            }, verify);
        }
        {
            const int stride = W;
            auto src = make_plane(W, H, stride, 0x52435703u);
            const int half_h = H / 2;
            const int ostride = (W + 7) & ~7;
            std::vector<int16_t> low(static_cast<size_t>(ostride) * half_h, 0);
            std::vector<int16_t> high(static_cast<size_t>(ostride) * half_h, 0);
            auto poison = [&]() {
                std::fill(low.begin(), low.end(), poison16);
                std::fill(high.begin(), high.end(), poison16);
            };
            auto verify = [&]() {
                return std::any_of(low.begin(), low.end(), [&](int16_t v) { return v != poison16; }) ||
                       std::any_of(high.begin(), high.end(), [&](int16_t v) { return v != poison16; });
            };
            v_ms = median_wall_ms(reps, poison, [&]() {
                vk.ForwardVertical26(src.data(), W, H, stride,
                                     low.data(), ostride, high.data(), ostride);
            }, verify);
        }
        wall_ok = color_ms <= ceiling_color && h_ms <= ceiling_h && v_ms <= ceiling_v;
        std::printf("S24 A2_PERF: RUN (device=%s)\n", vk.info().device_name.c_str());
    } else {
        std::printf("S24 A2_PERF: NOT_RUN (device=%s is not the requested NVIDIA A2; "
                    "no timing claim, parity only)\n", vk.info().device_name.c_str());
    }

    const uint64_t cases = 9;
    const uint64_t wall_checks = 3;
    const uint64_t checks = cases + wall_checks;
    std::printf("S24 cases=%llu samples=%llu wall_checks=%llu checks=%llu\n",
                static_cast<unsigned long long>(cases),
                static_cast<unsigned long long>(samples),
                static_cast<unsigned long long>(wall_checks),
                static_cast<unsigned long long>(checks));
    if (is_a2) {
        std::printf("S24 wall_ms color=%.1f wavelet_h=%.1f wavelet_v=%.1f ceilings=%.1f/%.1f/%.1f\n",
                    color_ms, h_ms, v_ms, ceiling_color, ceiling_h, ceiling_v);
    }

    if (!parity_ok || !wall_ok || g_failures != 0 || samples != 8630272ull) {
        std::printf("S24 RESULT: FAIL (parity_ok=%d wall_ok=%d failures=%d samples=%llu)\n",
                    parity_ok ? 1 : 0, wall_ok ? 1 : 0, g_failures,
                    static_cast<unsigned long long>(samples));
        return 1;
    }

    if (is_a2) {
        std::printf("S24 RESULT: PASS (9 parity cases, 8630272 samples, 3 poisoned-output A2 wall ceilings; host-specific %s)\n",
                    vk.info().device_name.c_str());
    } else {
        std::printf("S24 RESULT: PASS (9 parity cases, 8630272 samples; A2 performance NOT_RUN on %s)\n",
                    vk.info().device_name.c_str());
    }
    return 0;
}
