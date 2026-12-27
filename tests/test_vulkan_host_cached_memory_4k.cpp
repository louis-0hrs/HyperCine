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
// The ceilings are host-specific (NVIDIA A2 / llvmpipe). The default CTest
// entry runs only the device-independent correctness work (parity,
// poison/freshness and negative controls) and reports the timing section as
// NOT_RUN. The strict 260/150/170 ms ceilings and the exact device identity
// check run only in an explicit qualification lane:
//   * configure with HYPERCINE_ENABLE_VULKAN_S25_A2_QUALIFICATION=ON and run
//     with --require-a2: exact NVIDIA A2 identity (name, 10de:25b6, not
//     software);
//   * run the S26 software lane with --require-llvmpipe: software device with
//     an llvmpipe device name, timed with the same 260/150/170 ms ceilings.
// Both lanes are fail-closed: a missing, wrong or non-exact session is
// refused, never skipped (Exit 1, not 77).
//
// --measure-wall is the explicit timing gate without an identity check: it
// runs the same measured wall checks (full poison/freshness/parity and the
// 260/150/170 ms ceilings) and prints the legacy five-row summary format
// (wall_checks=3) for wrappers that do not pin the device. --require-a2
// verifies the exact NVIDIA A2 session; --require-llvmpipe pins a software
// llvmpipe session for the S26 lane.
//
// Wall-time hardening (PR #660): the parity cases above are checked against
// the CPU reference, and every measured repetition is preceded by a fully
// poison-verified output buffer, driven by a deterministically mutated input,
// timed alone, and then compared bit-exact with a fresh CPU reference after
// the timer closed. Each pass must also produce a new host timestamp pair and
// a finite positive individual sample, and the output hashes must change, so
// neither a post-warm-up no-op nor a cached/stale result or timestamp can pass
// as a fast measurement. Negative controls exercise the same parity predicate
// on every device.

#include "hypercine/vulkan_frontend.h"
#include "hypercine/standalone.h"
#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <chrono>
#include <cmath>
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

// The wall gates use the same fixed poison word as the parity section.
constexpr int16_t kPoison = static_cast<int16_t>(0x5A5A);
constexpr uint64_t kFnvOffset = 1469598103934665603ull;

uint64_t fnv1a64_update(uint64_t hash, const void* data, size_t bytes) {
    const auto* p = static_cast<const uint8_t*>(data);
    for (size_t i = 0; i < bytes; ++i) {
        hash ^= p[i];
        hash *= 1099511628211ull;
    }
    return hash;
}

uint64_t hash_plane_samples(uint64_t hash, const int16_t* plane, int w, int h,
                            int stride) {
    for (int y = 0; y < h; ++y) {
        hash = fnv1a64_update(hash, plane + static_cast<size_t>(y) * stride,
                              static_cast<size_t>(w) * sizeof(int16_t));
    }
    return hash;
}

// Compares every sample of the active width and height. It does not stop at
// the first difference: full per-iteration parity means no sample is skipped
// on the green path. Used by the wall gates and by the negative controls.
bool planes_equal(const int16_t* a, int a_stride, const int16_t* b,
                  int b_stride, int w, int h) {
    bool equal = true;
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            if (a[static_cast<size_t>(y) * a_stride + x] !=
                b[static_cast<size_t>(y) * b_stride + x]) {
                equal = false;
            }
        }
    }
    return equal;
}

// Reports the first difference between two differently padded planes and
// counts every compared sample. report=false turns it into a side-effect
// free predicate for the negative controls.
bool compare_plane2(const int16_t* cpu, int cpu_stride, const int16_t* gpu,
                    int gpu_stride, int w, int h, const char* path,
                    const char* plane, CompareStats& out, bool report = true) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            const int16_t e = cpu[static_cast<size_t>(y) * cpu_stride + x];
            const int16_t a = gpu[static_cast<size_t>(y) * gpu_stride + x];
            ++out.compared;
            if (e != a) {
                if (report) {
                    std::printf("MISMATCH case=%s,plane=%s,x=%d,y=%d,expected=%d,actual=%d\n",
                                path, plane, x, y,
                                static_cast<int>(e), static_cast<int>(a));
                    ++g_failures;
                }
                return false;
            }
        }
    }
    return true;
}

// Buffers for one measured color call. The input changes deterministically
// per generation; the outputs are poisoned before every call and every active
// sample of Y, Cr and Cb is compared bit-exact with the CPU reference outside
// the timer.
struct ColorWallCase {
    int w, h, y_stride, c_stride;
    std::vector<uint8_t> bgra;
    std::vector<int16_t> y, cr, cb;

    ColorWallCase(int width, int height, uint32_t seed)
        : w(width),
          h(height),
          y_stride((width + 7) & ~7),
          c_stride(((width / 2) + 7) & ~7),
          bgra(make_bgra(width, height, static_cast<size_t>(width) * 4u, seed)),
          y(static_cast<size_t>(y_stride) * height),
          cr(static_cast<size_t>(c_stride) * height),
          cb(static_cast<size_t>(c_stride) * height) {}

    void mutate_input(int gen) {
        const size_t pixels = static_cast<size_t>(w) * static_cast<size_t>(h);
        const size_t pixel = (static_cast<size_t>(gen) * 7919u + 17u) % pixels;
        uint8_t* p = bgra.data() + pixel * 4u;
        p[0] ^= 0x5Au;
        p[1] ^= 0xA5u;
        p[2] ^= static_cast<uint8_t>(0x80u | (static_cast<unsigned>(gen) & 0x7Fu));
        p[3] = 255u;
    }

    void poison() {
        std::fill(y.begin(), y.end(), kPoison);
        std::fill(cr.begin(), cr.end(), kPoison);
        std::fill(cb.begin(), cb.end(), kPoison);
    }

    bool all_poisoned() const {
        auto all = [](const std::vector<int16_t>& v) {
            return std::all_of(v.begin(), v.end(),
                               [](int16_t x) { return x == kPoison; });
        };
        return all(y) && all(cr) && all(cb);
    }

    void call(hypercine::vulkan::VulkanFrontend& vk) {
        vk.ConvertBgra(bgra.data(), bgra.size(), w, h,
                       static_cast<size_t>(w) * 4u, y.data(), y_stride,
                       cr.data(), cb.data(), c_stride);
    }

    uint64_t input_hash() const {
        return fnv1a64_update(kFnvOffset, bgra.data(), bgra.size());
    }

    uint64_t output_hash() const {
        uint64_t hash = hash_plane_samples(kFnvOffset, y.data(), w, h, y_stride);
        hash = hash_plane_samples(hash, cr.data(), w / 2, h, c_stride);
        return hash_plane_samples(hash, cb.data(), w / 2, h, c_stride);
    }

    bool verify_full(const char* tag, bool report, CompareStats& stats) {
        const auto cpu = hypercine::standalone::ConvertFilmScan3Bgra(
            bgra.data(), bgra.size(), w, h, static_cast<size_t>(w) * 4u);
        const bool ok =
            planes_equal(cpu[0].pixels.data(), cpu[0].stride, y.data(), y_stride, w, h) &&
            planes_equal(cpu[1].pixels.data(), cpu[1].stride, cr.data(), c_stride, w / 2, h) &&
            planes_equal(cpu[2].pixels.data(), cpu[2].stride, cb.data(), c_stride, w / 2, h);
        if (report) {
            compare_plane2(cpu[0].pixels.data(), cpu[0].stride, y.data(), y_stride,
                           w, h, tag, "Y", stats);
            compare_plane2(cpu[1].pixels.data(), cpu[1].stride, cr.data(), c_stride,
                           w / 2, h, tag, "Cr", stats);
            compare_plane2(cpu[2].pixels.data(), cpu[2].stride, cb.data(), c_stride,
                           w / 2, h, tag, "Cb", stats);
        } else {
            stats.compared += static_cast<uint64_t>(w) * h +
                              static_cast<uint64_t>(w / 2) * h * 2u;
        }
        return ok;
    }
};

// Buffers for one measured horizontal wavelet call.
struct WaveletHWallCase {
    int w, h, ostride;
    std::vector<int16_t> src, low, high, ref_low, ref_high;

    WaveletHWallCase(int width, int height, uint32_t seed)
        : w(width),
          h(height),
          ostride(((width / 2) + 7) & ~7),
          src(make_plane(width, height, width, seed)),
          low(static_cast<size_t>(ostride) * height),
          high(static_cast<size_t>(ostride) * height),
          ref_low(static_cast<size_t>(ostride) * height),
          ref_high(static_cast<size_t>(ostride) * height) {}

    void mutate_input(int gen) {
        const size_t n = src.size();
        for (unsigned k = 0; k < 4u; ++k) {
            const size_t pos =
                (static_cast<size_t>(gen) * 7919u + k * 104729u + 23u) % n;
            const uint16_t v = static_cast<uint16_t>(src[pos]);
            src[pos] = static_cast<int16_t>(
                v ^ static_cast<uint16_t>(0x4000u |
                                          (static_cast<unsigned>(gen) & 0x3FFu)));
        }
    }

    void poison() {
        std::fill(low.begin(), low.end(), kPoison);
        std::fill(high.begin(), high.end(), kPoison);
    }

    bool all_poisoned() const {
        auto all = [](const std::vector<int16_t>& v) {
            return std::all_of(v.begin(), v.end(),
                               [](int16_t x) { return x == kPoison; });
        };
        return all(low) && all(high);
    }

    void call(hypercine::vulkan::VulkanFrontend& vk) {
        vk.ForwardHorizontal26(src.data(), w, h, w, low.data(), ostride,
                               high.data(), ostride);
    }

    uint64_t input_hash() const {
        return fnv1a64_update(kFnvOffset, src.data(),
                              src.size() * sizeof(int16_t));
    }

    uint64_t output_hash() const {
        uint64_t hash = hash_plane_samples(kFnvOffset, low.data(), w / 2, h, ostride);
        return hash_plane_samples(hash, high.data(), w / 2, h, ostride);
    }

    bool verify_full(const char* tag, bool report, CompareStats& stats) {
        if (HyperCine_ForwardHorizontal26_CPU(
                src.data(), w, h, w, ref_low.data(), ostride,
                ref_high.data(), ostride) != HYPERCINE_STATUS_SUCCESS) {
            std::printf("S25 CPU REFERENCE FAIL: %s wavelet_h\n", tag);
            ++g_failures;
            return false;
        }
        const bool ok =
            planes_equal(ref_low.data(), ostride, low.data(), ostride, w / 2, h) &&
            planes_equal(ref_high.data(), ostride, high.data(), ostride, w / 2, h);
        if (report) {
            compare_plane2(ref_low.data(), ostride, low.data(), ostride, w / 2, h,
                           tag, "low", stats);
            compare_plane2(ref_high.data(), ostride, high.data(), ostride, w / 2, h,
                           tag, "high", stats);
        } else {
            stats.compared += static_cast<uint64_t>(w / 2) * h * 2u;
        }
        return ok;
    }
};

// Buffers for one measured vertical wavelet call.
struct WaveletVWallCase {
    int w, h, ostride;
    std::vector<int16_t> src, low, high, ref_low, ref_high;

    WaveletVWallCase(int width, int height, uint32_t seed)
        : w(width),
          h(height),
          ostride((width + 7) & ~7),
          src(make_plane(width, height, width, seed)),
          low(static_cast<size_t>(ostride) * (height / 2)),
          high(static_cast<size_t>(ostride) * (height / 2)),
          ref_low(static_cast<size_t>(ostride) * (height / 2)),
          ref_high(static_cast<size_t>(ostride) * (height / 2)) {}

    void mutate_input(int gen) {
        const size_t n = src.size();
        for (unsigned k = 0; k < 4u; ++k) {
            const size_t pos =
                (static_cast<size_t>(gen) * 7919u + k * 104729u + 23u) % n;
            const uint16_t v = static_cast<uint16_t>(src[pos]);
            src[pos] = static_cast<int16_t>(
                v ^ static_cast<uint16_t>(0x4000u |
                                          (static_cast<unsigned>(gen) & 0x3FFu)));
        }
    }

    void poison() {
        std::fill(low.begin(), low.end(), kPoison);
        std::fill(high.begin(), high.end(), kPoison);
    }

    bool all_poisoned() const {
        auto all = [](const std::vector<int16_t>& v) {
            return std::all_of(v.begin(), v.end(),
                               [](int16_t x) { return x == kPoison; });
        };
        return all(low) && all(high);
    }

    void call(hypercine::vulkan::VulkanFrontend& vk) {
        vk.ForwardVertical26(src.data(), w, h, w, low.data(), ostride,
                             high.data(), ostride);
    }

    uint64_t input_hash() const {
        return fnv1a64_update(kFnvOffset, src.data(),
                              src.size() * sizeof(int16_t));
    }

    uint64_t output_hash() const {
        uint64_t hash = hash_plane_samples(kFnvOffset, low.data(), w, h / 2, ostride);
        return hash_plane_samples(hash, high.data(), w, h / 2, ostride);
    }

    bool verify_full(const char* tag, bool report, CompareStats& stats) {
        if (HyperCine_ForwardVertical26_CPU(
                src.data(), w, h, w, ref_low.data(), ostride,
                ref_high.data(), ostride) != HYPERCINE_STATUS_SUCCESS) {
            std::printf("S25 CPU REFERENCE FAIL: %s wavelet_v\n", tag);
            ++g_failures;
            return false;
        }
        const bool ok =
            planes_equal(ref_low.data(), ostride, low.data(), ostride, w, h / 2) &&
            planes_equal(ref_high.data(), ostride, high.data(), ostride, w, h / 2);
        if (report) {
            compare_plane2(ref_low.data(), ostride, low.data(), ostride, w, h / 2,
                           tag, "low", stats);
            compare_plane2(ref_high.data(), ostride, high.data(), ostride, w, h / 2,
                           tag, "high", stats);
        } else {
            stats.compared += static_cast<uint64_t>(w) * (h / 2) * 2u;
        }
        return ok;
    }
};

// Per-iteration full parity for one measured wall path: deterministic input
// change, full poison precheck, timed call with fresh increasing host
// timestamps and a finite positive individual sample, then every active sample
// of every active plane compared with a fresh CPU reference while the clock is
// stopped. Warm-up uses the same preparation and verification and is not
// timed.
template <typename Case>
bool measure_wall_checked(Case& c, hypercine::vulkan::VulkanFrontend& vk,
                          const char* tag, int reps, double& median_ms,
                          uint64_t& checked, uint64_t& compared_samples) {
    checked = 0;
    compared_samples = 0;
    c.poison();
    if (!c.all_poisoned()) {
        std::printf("S25 PRECONDITION FAIL: %s outputs not fully poisoned before warm-up\n", tag);
        ++g_failures;
        return false;
    }
    c.call(vk);
    CompareStats warm_stats;
    if (!c.verify_full(tag, true, warm_stats)) {
        std::printf("S25 WALL PARITY FAIL: %s warm-up differs from CPU reference\n", tag);
        return false;
    }
    ++checked;
    compared_samples += warm_stats.compared;
    uint64_t prev_in = c.input_hash();
    uint64_t prev_out = c.output_hash();
    auto prev_t1 = std::chrono::steady_clock::now();

    std::vector<double> ms;
    ms.reserve(static_cast<size_t>(reps));
    for (int i = 0; i < reps; ++i) {
        const int gen = i + 1;
        c.mutate_input(gen);
        c.poison();
        if (!c.all_poisoned()) {
            std::printf("S25 PRECONDITION FAIL: %s outputs not fully poisoned before iteration %d\n",
                        tag, i);
            ++g_failures;
            return false;
        }
        const auto t0 = std::chrono::steady_clock::now();
        if (!(t0 > prev_t1)) {
            std::printf("S25 WALL FRESHNESS FAIL: %s timestamp did not advance at iteration %d\n",
                        tag, i);
            ++g_failures;
            return false;
        }
        c.call(vk);
        const auto t1 = std::chrono::steady_clock::now();
        if (!(t1 > t0)) {
            std::printf("S25 WALL FRESHNESS FAIL: %s timestamp did not advance within iteration %d\n",
                        tag, i);
            ++g_failures;
            return false;
        }
        prev_t1 = t1;
        const double elapsed =
            std::chrono::duration<double, std::milli>(t1 - t0).count();
        if (!std::isfinite(elapsed) || !(elapsed > 0.0)) {
            std::printf("S25 WALL FAIL: %s non-positive or non-finite sample at iteration %d\n",
                        tag, i);
            ++g_failures;
            return false;
        }
        ms.push_back(elapsed);
        // Everything below runs after the timer stopped.
        CompareStats iter_stats;
        if (!c.verify_full(tag, true, iter_stats)) {
            std::printf("S25 WALL PARITY FAIL: %s iteration %d differs from CPU reference\n",
                        tag, i);
            return false;
        }
        ++checked;
        compared_samples += iter_stats.compared;
        const uint64_t in_hash = c.input_hash();
        const uint64_t out_hash = c.output_hash();
        if (in_hash == prev_in) {
            std::printf("S25 WALL FRESHNESS FAIL: %s input did not change at iteration %d\n",
                        tag, i);
            ++g_failures;
            return false;
        }
        if (out_hash == prev_out) {
            std::printf("S25 WALL FRESHNESS FAIL: %s output did not change at iteration %d\n",
                        tag, i);
            ++g_failures;
            return false;
        }
        prev_in = in_hash;
        prev_out = out_hash;
    }
    std::sort(ms.begin(), ms.end());
    median_ms = ms[ms.size() / 2];
    if (!std::isfinite(median_ms) || !(median_ms > 0.0)) {
        std::printf("S25 WALL FAIL: %s non-positive or non-finite median\n", tag);
        ++g_failures;
        return false;
    }
    return true;
}

// Negative controls run as part of the committed CTest binary on every device.
// They construct the failure modes named in review (only one plane written,
// only one sample changed, no-op after warm-up) and require the same full
// parity predicate used by the wall gate to reject each of them. Weakening
// that gate back to any_of/one-plane turns these controls red.
bool run_negative_controls(hypercine::vulkan::VulkanFrontend& vk,
                           uint64_t& negative_checks) {
    const int nw = 128, nh = 24;
    bool ok = true;
    CompareStats dummy;

    auto expect_accepted = [&](bool accepted, const char* name) {
        if (!accepted) {
            std::printf("S25 NEGATIVE PRECONDITION FAIL: %s real call rejected\n", name);
            ++g_failures;
            ok = false;
        }
    };
    auto expect_rejected = [&](bool accepted, const char* name) {
        ++negative_checks;
        if (accepted) {
            std::printf("S25 NEGATIVE FAIL: %s accepted by parity\n", name);
            ++g_failures;
            ok = false;
        } else {
            std::fprintf(stderr, "S25 NEGATIVE: rejected %s\n", name);
        }
    };

    // The per-iteration input change and the full poison reset are mechanisms
    // the measured loop relies on. These controls keep them observable.
    auto check_mechanisms = [&](auto& c, const char* name) {
        ++negative_checks;
        c.poison();
        if (!c.all_poisoned()) {
            std::printf("S25 NEGATIVE FAIL: %s poison did not fill all outputs\n", name);
            ++g_failures;
            ok = false;
            return;
        }
        const uint64_t h0 = c.input_hash();
        c.mutate_input(1);
        const uint64_t h1 = c.input_hash();
        c.mutate_input(2);
        const uint64_t h2 = c.input_hash();
        if (h1 == h0 || h2 == h1) {
            std::printf("S25 NEGATIVE FAIL: %s input did not change per iteration\n", name);
            ++g_failures;
            ok = false;
            return;
        }
        std::fprintf(stderr, "S25 NEGATIVE: held %s poison+input change\n", name);
    };

    {
        ColorWallCase c(nw, nh, 0x4E4D4F00u);
        check_mechanisms(c, "color");
    }
    {
        WaveletHWallCase c(nw, nh, 0x4E4D4800u);
        check_mechanisms(c, "wavelet_h");
    }
    {
        WaveletVWallCase c(nw, nh, 0x4E4D5600u);
        check_mechanisms(c, "wavelet_v");
    }

    {
        ColorWallCase c(nw, nh, 0x4E454700u);
        c.poison();
        c.call(vk);
        expect_accepted(c.verify_full("negative/color", false, dummy),
                        "color real call");
        // Only Y written: Cr and Cb remain poisoned.
        c.poison();
        c.call(vk);
        std::fill(c.cr.begin(), c.cr.end(), kPoison);
        std::fill(c.cb.begin(), c.cb.end(), kPoison);
        expect_rejected(c.verify_full("negative/color", false, dummy),
                        "color partial planes (only Y written)");
        // Exactly one sample changed from the CPU-correct output.
        c.poison();
        c.call(vk);
        c.y[0] = static_cast<int16_t>(static_cast<uint16_t>(c.y[0]) ^ 1u);
        expect_rejected(c.verify_full("negative/color", false, dummy),
                        "color one sample changed");
        // Post-warm-up no-op: outputs stay poisoned.
        c.poison();
        expect_rejected(c.verify_full("negative/color", false, dummy),
                        "color post-warmup no-op");
    }
    {
        WaveletHWallCase c(nw, nh, 0x4E485700u);
        c.poison();
        c.call(vk);
        expect_accepted(c.verify_full("negative/wavelet_h", false, dummy),
                        "wavelet_h real call");
        // Only low written: high remains poisoned.
        c.poison();
        c.call(vk);
        std::fill(c.high.begin(), c.high.end(), kPoison);
        expect_rejected(c.verify_full("negative/wavelet_h", false, dummy),
                        "wavelet_h partial planes (only low written)");
        c.poison();
        c.call(vk);
        c.low[0] = static_cast<int16_t>(static_cast<uint16_t>(c.low[0]) ^ 1u);
        expect_rejected(c.verify_full("negative/wavelet_h", false, dummy),
                        "wavelet_h one sample changed");
        c.poison();
        expect_rejected(c.verify_full("negative/wavelet_h", false, dummy),
                        "wavelet_h post-warmup no-op");
    }
    {
        WaveletVWallCase c(nw, nh, 0x4E565700u);
        c.poison();
        c.call(vk);
        expect_accepted(c.verify_full("negative/wavelet_v", false, dummy),
                        "wavelet_v real call");
        // Only low written: high remains poisoned.
        c.poison();
        c.call(vk);
        std::fill(c.high.begin(), c.high.end(), kPoison);
        expect_rejected(c.verify_full("negative/wavelet_v", false, dummy),
                        "wavelet_v partial planes (only low written)");
        c.poison();
        c.call(vk);
        c.low[0] = static_cast<int16_t>(static_cast<uint16_t>(c.low[0]) ^ 1u);
        expect_rejected(c.verify_full("negative/wavelet_v", false, dummy),
                        "wavelet_v one sample changed");
        c.poison();
        expect_rejected(c.verify_full("negative/wavelet_v", false, dummy),
                        "wavelet_v post-warmup no-op");
    }
    return ok;
}

// ---- NVIDIA A2 qualification contract -------------------------------------
// The default entry keeps running correctness on every Vulkan device and
// reports A2 timing as NOT_RUN. The explicit --require-a2 entry accepts only a
// real NVIDIA A2 session (exact name, PCI id 10de:25b6, not software) and must
// run all three timed 4K calls within the calibrated ceilings.
constexpr const char* kA2DeviceName = "NVIDIA A2";
constexpr uint32_t kA2VendorId = 0x10de;
constexpr uint32_t kA2DeviceId = 0x25b6;
constexpr double kCeilingColorMs = 260.0;
constexpr double kCeilingHMs = 150.0;
constexpr double kCeilingVMs = 170.0;

// Returns nullptr when the device is an acceptable A2 session, otherwise a
// short refusal reason. Every check is independent and pinned by the synthetic
// self-test below, so removing any one of them turns qualification red.
const char* a2_identity_refusal(const hypercine::vulkan::DeviceInfo& device) {
    if (!device.available) return "no Vulkan device";
    if (device.software_device) return "software device";
    if (device.device_name != kA2DeviceName)
        return "device name is not exactly \"NVIDIA A2\"";
    if (device.vendor_id != kA2VendorId) return "vendor ID is not 0x10de";
    if (device.device_id != kA2DeviceId) return "device ID is not 0x25b6";
    return nullptr;
}

// llvmpipe qualification is the S26 software lane. It uses the same timed
// 4K calls and 260/150/170 ms ceilings, but accepts only a software device
// whose reported name is exactly canonical: "llvmpipe" or the recognized
// Mesa form "llvmpipe (LLVM <version>, <bits> bits)". Any other suffix,
// path character or control character is refused, and the accepted text is
// the canonical device string that the S25 rows publish.
bool llvmpipe_name_matches(const std::string& name) {
    if (name == "llvmpipe") return true;
    const std::string prefix = "llvmpipe (LLVM ";
    const std::string suffix = " bits)";
    if (name.size() < prefix.size() + suffix.size() + 4) return false;
    if (name.compare(0, prefix.size(), prefix) != 0) return false;
    if (name.compare(name.size() - suffix.size(), suffix.size(), suffix) != 0) {
        return false;
    }
    const std::string body =
        name.substr(prefix.size(), name.size() - prefix.size() - suffix.size());
    const std::string separator = ", ";
    const size_t comma = body.find(separator);
    if (comma == std::string::npos) return false;
    const std::string version = body.substr(0, comma);
    const std::string bits = body.substr(comma + separator.size());
    if (version.empty() || bits.empty()) return false;
    bool prev_dot = true;
    for (char ch : version) {
        if (ch >= '0' && ch <= '9') {
            prev_dot = false;
        } else if (ch == '.' && !prev_dot) {
            prev_dot = true;
        } else {
            return false;
        }
    }
    if (prev_dot) return false;
    for (char ch : bits) {
        if (ch < '0' || ch > '9') return false;
    }
    if (bits.find_first_not_of('0') == std::string::npos) return false;
    return true;
}

const char* llvmpipe_identity_refusal(const hypercine::vulkan::DeviceInfo& device) {
    if (!device.available) return "no Vulkan device";
    if (!device.software_device) return "not a software device";
    if (!llvmpipe_name_matches(device.device_name))
        return "device name is not llvmpipe";
    return nullptr;
}

bool a2_ceilings_ok(double color_ms, double h_ms, double v_ms) {
    return color_ms <= kCeilingColorMs && h_ms <= kCeilingHMs &&
           v_ms <= kCeilingVMs;
}

// Synthetic decisions pin the C++ llvmpipe device boundary against the same
// recognized Mesa format the Python parsers enforce. Success is silent so
// the S26 row count is unchanged; a relaxed boundary prints a FAIL row.
bool llvmpipe_synthetic_selftest() {
    struct Case {
        const char* name;
        bool expect_accept;
    };
    const Case cases[] = {
        {"llvmpipe", true},
        {"llvmpipe (LLVM 19.1.7, 256 bits)", true},
        {"llvmpipe (LLVM 18.0.0, 128 bits)", true},
        {"llvmpipeNOT_A_DEVICE/WRAPPER_SENTINEL_XY", false},
        {"llvmpipe (LLVM 19.1.7, 256 bits) extra", false},
        {"llvmpipe (LLVM 19.1.7, 256 bits", false},
        {"llvmpipe /usr/lib/llvmpipe", false},
        {"llvmpipe\n", false},
        {"llvmpipe (LLVM 19.1.7, 0 bits)", false},
        {"llvmpipe (LLVM , 256 bits)", false},
        {"llvmpipe (LLVM 19..1, 256 bits)", false},
        {"llvmpipe (garbage)", false},
    };
    bool ok = true;
    for (const Case& c : cases) {
        if (llvmpipe_name_matches(c.name) != c.expect_accept) {
            std::printf("S25 LLVMPIPE_SELFTEST FAIL: case %s accepted=%d expected=%d\n",
                        c.name, llvmpipe_name_matches(c.name) ? 1 : 0,
                        c.expect_accept ? 1 : 0);
            ok = false;
        }
    }
    return ok;
}

// Synthetic decisions pin every identity and ceiling branch without needing a
// second physical GPU. The ceiling cases use the documented 260/150/170 ms
// limits literally, so tightening or loosening a constant fails this self-test.
bool a2_synthetic_selftest() {
    using hypercine::vulkan::DeviceInfo;
    auto make = []() {
        DeviceInfo d;
        d.available = true;
        d.device_name = kA2DeviceName;
        d.vendor_id = kA2VendorId;
        d.device_id = kA2DeviceId;
        d.software_device = false;
        return d;
    };

    struct IdentityCase {
        const char* name;
        bool expect_accept;
        DeviceInfo device;
    };
    const IdentityCase identity_cases[] = {
        {"exact NVIDIA A2 GPU", true, make()},
        {"missing device", false,
         [&] { DeviceInfo d = make(); d.available = false; return d; }()},
        {"software llvmpipe", false,
         [&] { DeviceInfo d = make(); d.software_device = true; return d; }()},
        {"name with suffix", false,
         [&] { DeviceInfo d = make(); d.device_name = "NVIDIA A2 (extra)"; return d; }()},
        {"name with prefix", false,
         [&] { DeviceInfo d = make(); d.device_name = "NVIDIA A20"; return d; }()},
        {"name lowercase", false,
         [&] { DeviceInfo d = make(); d.device_name = "nvidia a2"; return d; }()},
        {"wrong vendor", false,
         [&] { DeviceInfo d = make(); d.vendor_id = 0x1002; return d; }()},
        {"wrong device", false,
         [&] { DeviceInfo d = make(); d.device_id = 0x25b7; return d; }()},
    };

    bool ok = true;
    int decisions = 0;
    for (const IdentityCase& c : identity_cases) {
        const bool accepted = a2_identity_refusal(c.device) == nullptr;
        ++decisions;
        if (accepted != c.expect_accept) {
            std::printf("S25 A2_SELFTEST FAIL: identity case %s accepted=%d expected=%d\n",
                        c.name, accepted ? 1 : 0, c.expect_accept ? 1 : 0);
            ok = false;
        }
    }

    struct CeilingCase {
        const char* name;
        double color_ms;
        double h_ms;
        double v_ms;
        bool expect_accept;
    };
    const CeilingCase ceiling_cases[] = {
        {"documented ceilings met", 240.0, 130.0, 140.0, true},
        {"exact 260/150/170", 260.0, 150.0, 170.0, true},
        {"color above 260", 260.1, 150.0, 170.0, false},
        {"wavelet_h above 150", 260.0, 150.1, 170.0, false},
        {"wavelet_v above 170", 260.0, 150.0, 170.1, false},
    };
    for (const CeilingCase& c : ceiling_cases) {
        const bool accepted = a2_ceilings_ok(c.color_ms, c.h_ms, c.v_ms);
        ++decisions;
        if (accepted != c.expect_accept) {
            std::printf("S25 A2_SELFTEST FAIL: ceiling case %s accepted=%d expected=%d\n",
                        c.name, accepted ? 1 : 0, c.expect_accept ? 1 : 0);
            ok = false;
        }
    }
    std::fprintf(stderr, "S25 A2_SELFTEST: %d synthetic identity/ceiling decisions %s\n",
                 decisions, ok ? "passed" : "FAILED");
    return ok;
}

} // namespace

int main(int argc, char** argv) {
    bool require_a2 = false;
    bool require_llvmpipe = false;
    bool measure_wall = false;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--require-a2") == 0) {
            require_a2 = true;
        } else if (std::strcmp(argv[i], "--require-llvmpipe") == 0) {
            require_llvmpipe = true;
        } else if (std::strcmp(argv[i], "--measure-wall") == 0) {
            measure_wall = true;
        } else {
            std::printf("S25 USAGE: %s [--require-a2] [--require-llvmpipe] [--measure-wall]\n", argv[0]);
            return 2;
        }
    }
    if (require_a2 && require_llvmpipe) {
        std::printf("S25 USAGE: %s [--require-a2] [--require-llvmpipe] [--measure-wall]\n", argv[0]);
        return 2;
    }
    const bool measure = require_a2 || require_llvmpipe || measure_wall;

    if (require_a2 && !a2_synthetic_selftest()) {
        std::printf("S25 A2_QUALIFICATION: FAIL (synthetic identity/ceiling decisions)\n");
        std::printf("S25 RESULT: FAIL (A2 qualification self-test)\n");
        return 1;
    }
    if (require_llvmpipe && !llvmpipe_synthetic_selftest()) {
        std::printf("S25 LLVMPIPE_QUALIFICATION: FAIL (synthetic device boundary)\n");
        std::printf("S25 RESULT: FAIL (llvmpipe device self-test)\n");
        return 1;
    }

    auto info = hypercine::vulkan::DiscoverDevice();
    if (!info.available) {
        if (require_a2) {
            std::printf("S25 A2_QUALIFICATION: FAIL (refused: no Vulkan device)\n");
        }
        std::printf("S25 RESULT: FAIL (no Vulkan device)\n");
        return 1;
    }

    hypercine::vulkan::VulkanFrontend vk;
    const hypercine::vulkan::DeviceInfo& session = vk.info();
    if (!session.available) {
        if (require_a2) {
            std::printf("S25 A2_QUALIFICATION: FAIL (refused: no Vulkan device)\n");
        }
        std::printf("S25 RESULT: FAIL (no Vulkan device)\n");
        return 1;
    }

    // The identity check stays early, but the successful SESSION and
    // IDENTITY rows are deferred until immediately before the summary so the
    // merged stdout/stderr protocol is deterministic under every buffering
    // mode: SELFTEST and the twelve NEGATIVE rows arrive on the unbuffered
    // negative-control stream first, then the summary stream.
    if (require_a2) {
        const char* refusal = a2_identity_refusal(session);
        if (refusal != nullptr) {
            std::printf("S25 SESSION: device_name=\"%s\" vendor_id=0x%04x device_id=0x%04x "
                        "device_type=%s software=%s api_version=0x%x driver_version=0x%x\n",
                        session.device_name.c_str(), session.vendor_id, session.device_id,
                        hypercine::vulkan::DeviceTypeName(session.device_type),
                        session.software_device ? "true" : "false",
                        session.api_version, session.driver_version);
            std::printf("S25 A2_QUALIFICATION: FAIL (refused: %s)\n", refusal);
            std::printf("S25 RESULT: FAIL (A2 qualification refused session)\n");
            return 1;
        }
    }
    if (require_llvmpipe) {
        const char* refusal = llvmpipe_identity_refusal(session);
        if (refusal != nullptr) {
            std::printf("S25 LLVMPIPE_QUALIFICATION: FAIL (refused: %s)\n", refusal);
            std::printf("S25 RESULT: FAIL (llvmpipe qualification refused session)\n");
            return 1;
        }
    }

    const int W = 3840, H = 2160;
    uint64_t samples = 0;

    bool parity_ok = true;
    parity_ok &= run_color_parity(vk, W, H, samples);
    parity_ok &= run_wavelet_h_parity(vk, W, H, samples);
    parity_ok &= run_wavelet_v_parity(vk, W, H, samples);

    const int reps = 7;
    double color_ms = 0.0, h_ms = 0.0, v_ms = 0.0;
    uint64_t checked_color = 0, checked_h = 0, checked_v = 0;
    uint64_t compared_color = 0, compared_h = 0, compared_v = 0;
    bool measured_ok = true;
    if (measure) {
        {
            ColorWallCase c(W, H, 0x52435701u);
            measured_ok &= measure_wall_checked(c, vk, "measured_color", reps,
                                                color_ms, checked_color, compared_color);
        }
        {
            WaveletHWallCase c(W, H, 0x52435702u);
            measured_ok &= measure_wall_checked(c, vk, "measured_wavelet_h", reps,
                                                h_ms, checked_h, compared_h);
        }
        {
            WaveletVWallCase c(W, H, 0x52435703u);
            measured_ok &= measure_wall_checked(c, vk, "measured_wavelet_v", reps,
                                                v_ms, checked_v, compared_v);
        }
    }

    uint64_t negative_checks = 0;
    const bool negative_ok = run_negative_controls(vk, negative_checks);

    const uint64_t expected_checks = static_cast<uint64_t>(reps + 1);
    const uint64_t expected_color = static_cast<uint64_t>(W) * H * 2u * expected_checks;
    const uint64_t expected_wavelet_h =
        static_cast<uint64_t>(W / 2) * H * 2u * expected_checks;
    const uint64_t expected_wavelet_v =
        static_cast<uint64_t>(W) * (H / 2) * 2u * expected_checks;
    const bool counts_ok =
        !measure ||
        (checked_color == expected_checks && checked_h == expected_checks &&
         checked_v == expected_checks &&
         compared_color == expected_color && compared_h == expected_wavelet_h &&
         compared_v == expected_wavelet_v);

    const bool wall_ok = !measure ||
                         (color_ms <= kCeilingColorMs && h_ms <= kCeilingHMs &&
                          v_ms <= kCeilingVMs);

    const uint64_t cases = 3;
    const uint64_t wall_checks = measure ? 3u : 0u;
    const uint64_t checks = cases + wall_checks + negative_checks;
    if (require_a2) {
        std::printf("S25 SESSION: device_name=\"%s\" vendor_id=0x%04x device_id=0x%04x "
                    "device_type=%s software=%s api_version=0x%x driver_version=0x%x\n",
                    session.device_name.c_str(), session.vendor_id, session.device_id,
                    hypercine::vulkan::DeviceTypeName(session.device_type),
                    session.software_device ? "true" : "false",
                    session.api_version, session.driver_version);
        std::printf("S25 A2_QUALIFICATION: IDENTITY PASS (exact NVIDIA A2, vendor=0x10de, device=0x25b6)\n");
    }
    std::printf("S25 cases=%llu samples=%llu wall_checks=%llu checks=%llu\n",
                static_cast<unsigned long long>(cases),
                static_cast<unsigned long long>(samples),
                static_cast<unsigned long long>(wall_checks),
                static_cast<unsigned long long>(checks));
    if (measure) {
        std::printf("S25 wall_ms color=%.1f wavelet_h=%.1f wavelet_v=%.1f ceilings=%.1f/%.1f/%.1f\n",
                    color_ms, h_ms, v_ms, kCeilingColorMs, kCeilingHMs, kCeilingVMs);
        std::printf("S25 measured_checks color=%llu/%llu wavelet_h=%llu/%llu wavelet_v=%llu/%llu\n",
                    static_cast<unsigned long long>(checked_color),
                    static_cast<unsigned long long>(reps + 1),
                    static_cast<unsigned long long>(checked_h),
                    static_cast<unsigned long long>(reps + 1),
                    static_cast<unsigned long long>(checked_v),
                    static_cast<unsigned long long>(reps + 1));
        std::printf("S25 measured_samples color=%llu wavelet_h=%llu wavelet_v=%llu poison=0x%04X\n",
                    static_cast<unsigned long long>(compared_color),
                    static_cast<unsigned long long>(compared_h),
                    static_cast<unsigned long long>(compared_v),
                    static_cast<unsigned int>(static_cast<uint16_t>(kPoison)));
        if (require_a2) {
            if (!wall_ok) {
                std::printf("S25 A2_QUALIFICATION: FAIL (ceiling check: measured %.1f/%.1f/%.1f > %.1f/%.1f/%.1f)\n",
                            color_ms, h_ms, v_ms, kCeilingColorMs, kCeilingHMs, kCeilingVMs);
            } else if (!counts_ok || !measured_ok) {
                std::printf("S25 A2_QUALIFICATION: FAIL (timed calls=%llu wall_ok=%d)\n",
                            static_cast<unsigned long long>(wall_checks), wall_ok ? 1 : 0);
            } else {
                std::printf("S25 A2_QUALIFICATION: PASS (3/3 timed calls within ceilings %.1f/%.1f/%.1f)\n",
                            kCeilingColorMs, kCeilingHMs, kCeilingVMs);
            }
        } else if (require_llvmpipe) {
            if (!wall_ok) {
                std::printf("S25 LLVMPIPE_QUALIFICATION: FAIL (ceiling check: measured %.1f/%.1f/%.1f > %.1f/%.1f/%.1f)\n",
                            color_ms, h_ms, v_ms, kCeilingColorMs, kCeilingHMs, kCeilingVMs);
            } else if (!counts_ok || !measured_ok) {
                std::printf("S25 LLVMPIPE_QUALIFICATION: FAIL (timed calls=%llu wall_ok=%d)\n",
                            static_cast<unsigned long long>(wall_checks), wall_ok ? 1 : 0);
            } else {
                std::printf("S25 LLVMPIPE_QUALIFICATION: PASS (software llvmpipe identity; 3/3 timed calls within ceilings %.1f/%.1f/%.1f)\n",
                            kCeilingColorMs, kCeilingHMs, kCeilingVMs);
            }
        }
    } else {
        std::printf("S25 A2_QUALIFICATION: NOT_RUN (device=%s; opt in with "
                    "HYPERCINE_ENABLE_VULKAN_S25_A2_QUALIFICATION=ON and --require-a2; "
                    "no timing claim)\n", session.device_name.c_str());
    }

    if (!parity_ok || !measured_ok || !wall_ok || !counts_ok || !negative_ok ||
        g_failures != 0 || samples != 33177600ull) {
        std::printf("S25 RESULT: FAIL (parity_ok=%d measured_ok=%d wall_ok=%d counts_ok=%d negative_ok=%d failures=%d samples=%llu)\n",
                    parity_ok ? 1 : 0, measured_ok ? 1 : 0, wall_ok ? 1 : 0,
                    counts_ok ? 1 : 0, negative_ok ? 1 : 0,
                    g_failures, static_cast<unsigned long long>(samples));
        return 1;
    }

    if (measure) {
        std::printf("S25 RESULT: PASS (3 parity cases, 33177600 samples, 3 host-cached 4K wall ceilings, %llu negative controls; host-specific %s)\n",
                    static_cast<unsigned long long>(negative_checks),
                    session.device_name.c_str());
    } else {
        std::printf("S25 RESULT: PASS (3 parity cases, 33177600 samples, %llu negative controls, A2 qualification NOT_RUN; host-specific %s)\n",
                    static_cast<unsigned long long>(negative_checks),
                    session.device_name.c_str());
    }
    return 0;
}
