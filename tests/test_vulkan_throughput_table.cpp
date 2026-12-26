// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// #420 S5a: Vulkan throughput table for the three 1080p P1 paths.
//
// Test-only slice. S5b (rollback accounting, byte budget, peak live handles)
// is BLOCKED on #423 (ordered lost-device cleanup and the shared fault seam)
// and is deliberately not implemented here. No second fault-injection seam
// is added. This binary does not claim #423, #544/#545 or #554 are done.
//
// Contract:
//   * 1920x1088, N=50 measured repetitions per path after one warm-up.
//   * Exactly three result rows on stdout: color, horizontal wavelet,
//     vertical wavelet.
//   * Median gpu_kernel_ms (VkQueryPool timestamp window), median wall_ms
//     (steady_clock around the call), and fps = 1000 / median_wall_ms.
//   * Every measured iteration is bound to a fresh execution by output
//     freshness, not by timestamp variation: the input changes per
//     iteration, the outputs are poisoned before the call, and the output is
//     compared bit-exact against the CPU reference after the timing window.
//     Input/output fingerprints must also change from one iteration to the
//     next. A no-op or partial-write dispatch cannot leave the poisoned
//     output matching the CPU reference. A valid dispatch may report the
//     same quantized GPU duration as the preceding dispatch, so an equal
//     last_dispatch_gpu_ns value is not treated as evidence of staleness.
//   * Every individual timing sample must be finite and positive, GPU time
//     must not exceed wall time, and the 50 samples may not all be constant.
//   * Deterministic host-only controls run before device discovery against
//     the real measurement loop and CPU references with a test-local
//     timestamp sequence (no Vulkan seam and no production change): two
//     valid adjacent dispatches with equal quantized durations are accepted,
//     while a no-op (stale or fresh timestamp) and a post-warm-up partial
//     write are rejected by the output proof.
//   * No FPS threshold and no FPS prediction. A software device (llvmpipe and
//     friends) is reported as software=yes and its rows are software timing,
//     not a hardware qualification. Unsupported device timestamps produce no
//     timing or qualification claim: one NOT_RUN line and exit 2.
//   * Without a Vulkan device: exactly one line
//     "S5 throughput: not provable on this host (no Vulkan device)" and
//     exit 2. Without supported device timestamps: exactly one line
//     "S5 throughput: not provable on this host (device timestamps unavailable)"
//     and exit 2. Neither is a skip (never 77) and neither is a green run.
//
// Exit codes: 0 = three positive rows, 1 = failure, 2 = not provable.

#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"
#include "hypercine/vulkan_frontend.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <vector>

namespace {

constexpr int kWidth = 1920;
constexpr int kHeight = 1088;
constexpr int kReps = 50;
constexpr int16_t kPoisonSample = static_cast<int16_t>(0x5A5A);
constexpr uint64_t kFnvOffset = 1469598103934665603ull;

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    const size_t n = values.size();
    return (n % 2u) ? values[n / 2u]
                    : 0.5 * (values[n / 2u - 1u] + values[n / 2u]);
}

bool all_same(const std::vector<double>& values) {
    for (size_t i = 1; i < values.size(); ++i) {
        if (values[i] != values[0]) return false;
    }
    return true;
}

uint64_t fnv1a64_update(uint64_t hash, const void* data, size_t bytes) {
    const auto* p = static_cast<const uint8_t*>(data);
    for (size_t i = 0; i < bytes; ++i) {
        hash ^= p[i];
        hash *= 1099511628211ull;
    }
    return hash;
}

uint64_t fnv1a64(const void* data, size_t bytes) {
    return fnv1a64_update(kFnvOffset, data, bytes);
}

uint64_t hash_plane(uint64_t hash, const int16_t* plane, int width, int height,
                    int stride) {
    for (int y = 0; y < height; ++y) {
        hash = fnv1a64_update(hash, plane + static_cast<size_t>(y) * stride,
                              static_cast<size_t>(width) * sizeof(int16_t));
    }
    return hash;
}

bool compare_plane(const int16_t* ref, int ref_stride, const int16_t* got,
                   int got_stride, int width, int height, const char* what,
                   bool quiet = false) {
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const int16_t e = ref[static_cast<size_t>(y) * ref_stride + x];
            const int16_t a = got[static_cast<size_t>(y) * got_stride + x];
            if (e != a) {
                if (!quiet) {
                    std::fprintf(stderr,
                                 "S5 throughput ERROR: %s output mismatch "
                                 "x=%d y=%d expected=%d actual=%d\n",
                                 what, x, y, static_cast<int>(e),
                                 static_cast<int>(a));
                }
                return false;
            }
        }
    }
    return true;
}

struct Freshness {
    const char* name;
    bool have_prev = false;
    uint64_t prev_in = 0;
    uint64_t prev_out = 0;

    bool check(uint64_t in_hash, uint64_t out_hash) {
        if (have_prev) {
            if (in_hash == prev_in) {
                std::fprintf(stderr,
                             "S5 throughput ERROR: %s input did not change "
                             "between measured iterations\n",
                             name);
                return false;
            }
            if (out_hash == prev_out) {
                std::fprintf(stderr,
                             "S5 throughput ERROR: %s output did not change "
                             "between measured iterations\n",
                             name);
                return false;
            }
        }
        prev_in = in_hash;
        prev_out = out_hash;
        have_prev = true;
        return true;
    }
};

struct Timing {
    double gpu_kernel_ms = 0.0;
    double wall_ms = 0.0;
    std::vector<double> gpu_samples;
    std::vector<double> wall_samples;
};

enum class MeasureStatus { Ok, Failed, TimestampsUnsupported };

void print_samples(const char* path, const Timing& t) {
    std::fprintf(stderr, "S5 throughput samples path=%s gpu_kernel_ms=", path);
    for (size_t i = 0; i < t.gpu_samples.size(); ++i) {
        std::fprintf(stderr, "%s%.6f", i ? "," : "", t.gpu_samples[i]);
    }
    std::fprintf(stderr, " wall_ms=");
    for (size_t i = 0; i < t.wall_samples.size(); ++i) {
        std::fprintf(stderr, "%s%.6f", i ? "," : "", t.wall_samples[i]);
    }
    std::fprintf(stderr, "\n");
}

template <typename Frontend>
MeasureStatus measure(Frontend& vk, const char* path,
                      const std::function<void(int)>& arm,
                      const std::function<void()>& call,
                      const std::function<bool(int)>& verify, Timing& out) {
    // Warm-up, excluded from the N measured repetitions, also establishes the
    // first generation of input/output fingerprints.
    arm(0);
    call();
    const double warm_ns = vk.last_dispatch_gpu_ns();
    if (!std::isfinite(warm_ns)) {
        std::fprintf(stderr,
                     "S5 throughput ERROR: %s non-finite warm-up timestamp\n",
                     path);
        return MeasureStatus::Failed;
    }
    if (warm_ns < 0.0) {
        std::fprintf(stderr,
                     "S5 throughput NOT_RUN path=%s: device timestamps "
                     "unsupported (last_dispatch_gpu_ns=%.6f)\n",
                     path, warm_ns);
        return MeasureStatus::TimestampsUnsupported;
    }
    if (warm_ns == 0.0) {
        std::fprintf(stderr,
                     "S5 throughput ERROR: %s non-positive warm-up sample "
                     "(gpu_ns=%.6f)\n",
                     path, warm_ns);
        return MeasureStatus::Failed;
    }
    if (!verify(0)) return MeasureStatus::Failed;

    std::vector<double> gpu(kReps), wall(kReps);
    for (int i = 0; i < kReps; ++i) {
        const int gen = i + 1;
        arm(gen);
        const auto t0 = std::chrono::steady_clock::now();
        call();
        const auto t1 = std::chrono::steady_clock::now();
        const double ns = vk.last_dispatch_gpu_ns();
        const double ms =
            std::chrono::duration<double, std::milli>(t1 - t0).count();
        if (!std::isfinite(ns) || !(ns > 0.0)) {
            std::fprintf(stderr,
                         "S5 throughput ERROR: %s non-positive or non-finite "
                         "sample (gpu_ns=%.6f at iteration %d)\n",
                         path, ns, i);
            return MeasureStatus::Failed;
        }
        if (!std::isfinite(ms) || !(ms > 0.0)) {
            std::fprintf(stderr,
                         "S5 throughput ERROR: %s non-positive or non-finite "
                         "wall sample (wall_ms=%.6f at iteration %d)\n",
                         path, ms, i);
            return MeasureStatus::Failed;
        }
        const double gpu_ms = ns / 1e6;
        if (gpu_ms > ms) {
            std::fprintf(stderr,
                         "S5 throughput ERROR: %s implausible sample "
                         "(gpu_kernel_ms=%.6f > wall_ms=%.6f at iteration %d)\n",
                         path, gpu_ms, ms, i);
            return MeasureStatus::Failed;
        }
        // The CPU reference and output comparison stay outside the timing
        // window; only the dispatch inside call() is timed.
        if (!verify(gen)) return MeasureStatus::Failed;
        gpu[i] = gpu_ms;
        wall[i] = ms;
    }
    if (all_same(gpu) || all_same(wall)) {
        std::fprintf(stderr,
                     "S5 throughput ERROR: %s produced constant samples\n",
                     path);
        return MeasureStatus::Failed;
    }
    out.gpu_kernel_ms = median(gpu);
    out.wall_ms = median(wall);
    out.gpu_samples = gpu;
    out.wall_samples = wall;
    return MeasureStatus::Ok;
}

bool emit_row(const char* path, const hypercine::vulkan::DeviceInfo& info,
              const Timing& t) {
    const double fps = 1000.0 / t.wall_ms;
    if (!(t.gpu_kernel_ms > 0.0) || !(t.wall_ms > 0.0) ||
        !std::isfinite(t.gpu_kernel_ms) || !std::isfinite(t.wall_ms) ||
        !std::isfinite(fps) || !(fps > 0.0)) {
        std::fprintf(stderr,
                     "S5 throughput ERROR: %s produced invalid timing "
                     "(gpu_kernel_ms=%.6f wall_ms=%.6f fps=%.6f)\n",
                     path, t.gpu_kernel_ms, t.wall_ms, fps);
        return false;
    }
    std::printf("S5 throughput path=%s %dx%d reps=%d gpu_kernel_ms=%.3f wall_ms=%.3f "
                "fps=%.3f device=\"%s\" vendor_id=0x%04x device_id=0x%04x software=%s\n",
                path, kWidth, kHeight, kReps, t.gpu_kernel_ms, t.wall_ms, fps,
                info.device_name.c_str(), info.vendor_id, info.device_id,
                info.software_device ? "yes" : "no");
    return true;
}

template <typename Frontend>
MeasureStatus record(const char* path, Frontend& vk,
                     const std::function<void(int)>& arm,
                     const std::function<void()>& call,
                     const std::function<bool(int)>& verify, int& rows) {
    Timing t;
    const MeasureStatus status = measure(vk, path, arm, call, verify, t);
    if (status != MeasureStatus::Ok) return status;
    print_samples(path, t);
    if (!emit_row(path, vk.info(), t)) return MeasureStatus::Failed;
    ++rows;
    return MeasureStatus::Ok;
}

struct ColorPath {
    int w;
    int h;
    int y_stride;
    int c_stride;
    std::vector<uint8_t> bgra;
    std::vector<int16_t> y;
    std::vector<int16_t> cr;
    std::vector<int16_t> cb;
    Freshness fresh{"color"};

    ColorPath(int width, int height)
        : w(width),
          h(height),
          y_stride((width + 7) & ~7),
          c_stride(((width / 2) + 7) & ~7),
          bgra(static_cast<size_t>(width) * height * 4u),
          y(static_cast<size_t>(y_stride) * height),
          cr(static_cast<size_t>(c_stride) * height),
          cb(static_cast<size_t>(c_stride) * height) {
        for (size_t i = 0; i < bgra.size(); i += 4u) {
            const size_t p = i / 4u;
            bgra[i] = static_cast<uint8_t>((p * 7u) & 0xFFu);
            bgra[i + 1u] = static_cast<uint8_t>((p * 13u) & 0xFFu);
            bgra[i + 2u] = static_cast<uint8_t>((p * 29u) & 0xFFu);
            bgra[i + 3u] = 255u;
        }
    }

    void arm(int gen) {
        const size_t pixels = static_cast<size_t>(w) * h;
        const size_t pixel = (static_cast<size_t>(gen) * 7919u) % pixels;
        uint8_t* p = bgra.data() + pixel * 4u;
        p[0] = static_cast<uint8_t>((gen * 37 + 11) & 0xFF);
        p[1] = static_cast<uint8_t>((gen * 91 + 23) & 0xFF);
        p[2] = static_cast<uint8_t>((gen * 53 + 47) & 0xFF);
        p[3] = 255u;
        std::fill(y.begin(), y.end(), kPoisonSample);
        std::fill(cr.begin(), cr.end(), kPoisonSample);
        std::fill(cb.begin(), cb.end(), kPoisonSample);
    }

    void call(hypercine::vulkan::VulkanFrontend& vk) {
        vk.ConvertBgra(bgra.data(), bgra.size(), w, h,
                       static_cast<size_t>(w) * 4u, y.data(), y_stride,
                       cr.data(), cb.data(), c_stride);
    }

    bool verify(bool quiet = false) {
        const auto ref = hypercine::standalone::ConvertFilmScan3Bgra(
            bgra.data(), bgra.size(), w, h, static_cast<size_t>(w) * 4u);
        if (!compare_plane(ref[0].pixels.data(), ref[0].stride, y.data(),
                           y_stride, w, h, "color Y", quiet)) {
            return false;
        }
        if (!compare_plane(ref[1].pixels.data(), ref[1].stride, cr.data(),
                           c_stride, w / 2, h, "color Cr", quiet)) {
            return false;
        }
        if (!compare_plane(ref[2].pixels.data(), ref[2].stride, cb.data(),
                           c_stride, w / 2, h, "color Cb", quiet)) {
            return false;
        }
        const uint64_t in_hash = fnv1a64(bgra.data(), bgra.size());
        uint64_t out_hash = hash_plane(kFnvOffset, y.data(), w, h, y_stride);
        out_hash = hash_plane(out_hash, cr.data(), w / 2, h, c_stride);
        out_hash = hash_plane(out_hash, cb.data(), w / 2, h, c_stride);
        return fresh.check(in_hash, out_hash);
    }
};

std::vector<int16_t> make_src(int w, int h) {
    const size_t plane_size = static_cast<size_t>(w) * h;
    std::vector<int16_t> src(plane_size);
    for (size_t i = 0; i < plane_size; ++i) {
        src[i] = static_cast<int16_t>(
            static_cast<int>((i * 37u + (i >> 7u) * 13u) & 0x7FFFu) - 16384);
    }
    return src;
}

void mutate_src(std::vector<int16_t>& src, int gen) {
    const size_t pos = (static_cast<size_t>(gen) * 7919u) % src.size();
    src[pos] = static_cast<int16_t>(
        static_cast<int>((static_cast<size_t>(gen) * 4099u + 1000u) % 65536u) -
        32768);
}

struct WaveletHPath {
    int w;
    int h;
    int out_stride;
    std::vector<int16_t> src;
    std::vector<int16_t> low;
    std::vector<int16_t> high;
    std::vector<int16_t> ref_low;
    std::vector<int16_t> ref_high;
    Freshness fresh{"wavelet_h"};

    WaveletHPath(int width, int height)
        : w(width),
          h(height),
          out_stride(((width / 2) + 7) & ~7),
          src(make_src(width, height)),
          low(static_cast<size_t>(out_stride) * height),
          high(static_cast<size_t>(out_stride) * height),
          ref_low(static_cast<size_t>(out_stride) * height),
          ref_high(static_cast<size_t>(out_stride) * height) {}

    void arm(int gen) {
        mutate_src(src, gen);
        std::fill(low.begin(), low.end(), kPoisonSample);
        std::fill(high.begin(), high.end(), kPoisonSample);
    }

    void call(hypercine::vulkan::VulkanFrontend& vk) {
        vk.ForwardHorizontal26(src.data(), w, h, w, low.data(), out_stride,
                               high.data(), out_stride);
    }

    bool verify(bool quiet = false) {
        if (HyperCine_ForwardHorizontal26_CPU(
                src.data(), w, h, w, ref_low.data(), out_stride,
                ref_high.data(), out_stride) != HYPERCINE_STATUS_SUCCESS) {
            if (!quiet) {
                std::fprintf(stderr,
                             "S5 throughput ERROR: wavelet_h CPU reference failed\n");
            }
            return false;
        }
        if (!compare_plane(ref_low.data(), out_stride, low.data(), out_stride,
                           w / 2, h, "wavelet_h low", quiet)) {
            return false;
        }
        if (!compare_plane(ref_high.data(), out_stride, high.data(), out_stride,
                           w / 2, h, "wavelet_h high", quiet)) {
            return false;
        }
        const uint64_t in_hash =
            fnv1a64(src.data(), src.size() * sizeof(int16_t));
        uint64_t out_hash =
            hash_plane(kFnvOffset, low.data(), w / 2, h, out_stride);
        out_hash = hash_plane(out_hash, high.data(), w / 2, h, out_stride);
        return fresh.check(in_hash, out_hash);
    }
};

struct WaveletVPath {
    int w;
    int h;
    int out_stride;
    int out_height;
    std::vector<int16_t> src;
    std::vector<int16_t> low;
    std::vector<int16_t> high;
    std::vector<int16_t> ref_low;
    std::vector<int16_t> ref_high;
    Freshness fresh{"wavelet_v"};

    WaveletVPath(int width, int height)
        : w(width),
          h(height),
          out_stride((width + 7) & ~7),
          out_height(height / 2),
          src(make_src(width, height)),
          low(static_cast<size_t>(out_stride) * out_height),
          high(static_cast<size_t>(out_stride) * out_height),
          ref_low(static_cast<size_t>(out_stride) * out_height),
          ref_high(static_cast<size_t>(out_stride) * out_height) {}

    void arm(int gen) {
        mutate_src(src, gen);
        std::fill(low.begin(), low.end(), kPoisonSample);
        std::fill(high.begin(), high.end(), kPoisonSample);
    }

    void call(hypercine::vulkan::VulkanFrontend& vk) {
        vk.ForwardVertical26(src.data(), w, h, w, low.data(), out_stride,
                             high.data(), out_stride);
    }

    bool verify(bool quiet = false) {
        if (HyperCine_ForwardVertical26_CPU(
                src.data(), w, h, w, ref_low.data(), out_stride,
                ref_high.data(), out_stride) != HYPERCINE_STATUS_SUCCESS) {
            if (!quiet) {
                std::fprintf(stderr,
                             "S5 throughput ERROR: wavelet_v CPU reference failed\n");
            }
            return false;
        }
        if (!compare_plane(ref_low.data(), out_stride, low.data(), out_stride,
                           w, out_height, "wavelet_v low", quiet)) {
            return false;
        }
        if (!compare_plane(ref_high.data(), out_stride, high.data(), out_stride,
                           w, out_height, "wavelet_v high", quiet)) {
            return false;
        }
        const uint64_t in_hash =
            fnv1a64(src.data(), src.size() * sizeof(int16_t));
        uint64_t out_hash =
            hash_plane(kFnvOffset, low.data(), w, out_height, out_stride);
        out_hash = hash_plane(out_hash, high.data(), w, out_height, out_stride);
        return fresh.check(in_hash, out_hash);
    }
};

// Host-only timestamp source for the deterministic controls. It is not a
// Vulkan seam: the real frontend and its driver calls stay untouched, and
// only the measurement loop, its acceptance checks and the CPU references
// run against a controlled sequence of quantized dispatch durations.
struct DeterministicTimestamps {
    std::vector<double> dispatch_ns; // completed calls: warm-up, then kReps
    size_t next = 0;
    double current = -1.0;

    double last_dispatch_gpu_ns() const { return current; }

    // Models a dispatch that completed and published its timestamp.
    void complete() {
        current = next < dispatch_ns.size() ? dispatch_ns[next] : -1.0;
        ++next;
    }
};

void write_color_reference(ColorPath& p) {
    const auto ref = hypercine::standalone::ConvertFilmScan3Bgra(
        p.bgra.data(), p.bgra.size(), p.w, p.h, static_cast<size_t>(p.w) * 4u);
    for (int y = 0; y < p.h; ++y) {
        const size_t row = static_cast<size_t>(y);
        std::copy_n(ref[0].pixels.data() + row * ref[0].stride, p.w,
                    p.y.data() + row * p.y_stride);
        std::copy_n(ref[1].pixels.data() + row * ref[1].stride, p.w / 2,
                    p.cr.data() + row * p.c_stride);
        std::copy_n(ref[2].pixels.data() + row * ref[2].stride, p.w / 2,
                    p.cb.data() + row * p.c_stride);
    }
}

bool run_deterministic_controls() {
    // 1. Valid adjacent dispatches that report the same quantized GPU
    //    duration as the warm-up and as each other must be accepted; the
    //    outputs are fresh and verified bit-exact on every iteration.
    {
        ColorPath color(kWidth, kHeight);
        DeterministicTimestamps ts;
        ts.dispatch_ns.reserve(static_cast<size_t>(kReps) + 1u);
        ts.dispatch_ns.push_back(20000.0); // warm-up
        ts.dispatch_ns.push_back(20000.0); // measured 0 equals the warm-up
        ts.dispatch_ns.push_back(20000.0); // measured 1 equals measured 0
        for (int i = 2; i < kReps; ++i) {
            ts.dispatch_ns.push_back(20000.0 + 250.0 * ((i % 9) + 1));
        }
        Timing timing;
        int verified = 0;
        const MeasureStatus status = measure(
            ts, "control_equal_duration",
            [&](int gen) { color.arm(gen); },
            [&] {
                write_color_reference(color);
                ts.complete();
            },
            [&](int) {
                ++verified;
                return color.verify();
            },
            timing);
        const bool accepted =
            status == MeasureStatus::Ok && verified == kReps + 1 &&
            timing.gpu_samples.size() == static_cast<size_t>(kReps) &&
            timing.gpu_samples[0] == timing.gpu_samples[1] &&
            timing.gpu_samples[0] == 20000.0 / 1e6 &&
            std::isfinite(timing.gpu_kernel_ms) &&
            timing.gpu_kernel_ms > 0.0 && std::isfinite(timing.wall_ms) &&
            timing.wall_ms > 0.0;
        if (!accepted) {
            std::fprintf(stderr,
                         "S5 throughput ERROR: deterministic control did not "
                         "accept two valid equal-duration dispatches\n");
            return false;
        }
    }

    // 2. A no-op dispatch must be rejected by the output proof, whether it
    //    leaves the previous timestamp visible (stale) or publishes a new
    //    duration value. Timestamp variation must not make it pass.
    for (int fresh_timestamp = 0; fresh_timestamp < 2; ++fresh_timestamp) {
        ColorPath color(kWidth, kHeight);
        DeterministicTimestamps ts;
        ts.dispatch_ns = {1.0, 2.0, 3.0};
        int calls = 0;
        int failed_verify = 0;
        Timing timing;
        const MeasureStatus status = measure(
            ts, fresh_timestamp ? "control_no_op_fresh"
                                : "control_no_op_stale",
            [&](int gen) { color.arm(gen); },
            [&] {
                if (calls++ == 0) {
                    write_color_reference(color);
                    ts.complete();
                } else if (fresh_timestamp) {
                    ts.complete();
                }
            },
            [&](int) {
                if (!color.verify(true)) {
                    ++failed_verify;
                    return false;
                }
                return true;
            },
            timing);
        if (status != MeasureStatus::Failed || failed_verify != 1) {
            std::fprintf(stderr,
                         "S5 throughput ERROR: deterministic control did not "
                         "reject the %s no-op dispatch through the output proof\n",
                         fresh_timestamp ? "fresh-timestamp"
                                          : "stale-timestamp");
            return false;
        }
    }

    // 3. A post-warm-up dispatch that writes only one sample and reports a
    //    new duration must still be rejected by the output proof.
    {
        ColorPath color(kWidth, kHeight);
        DeterministicTimestamps ts;
        ts.dispatch_ns = {1.0, 2.0, 3.0};
        int calls = 0;
        int failed_verify = 0;
        Timing timing;
        const MeasureStatus status = measure(
            ts, "control_partial_write",
            [&](int gen) { color.arm(gen); },
            [&] {
                if (calls++ == 0) {
                    write_color_reference(color);
                    ts.complete();
                } else {
                    color.y[0] = static_cast<int16_t>(kPoisonSample + 1);
                    ts.complete();
                }
            },
            [&](int) {
                if (!color.verify(true)) {
                    ++failed_verify;
                    return false;
                }
                return true;
            },
            timing);
        if (status != MeasureStatus::Failed || failed_verify != 1) {
            std::fprintf(stderr,
                         "S5 throughput ERROR: deterministic control did not "
                         "reject the partial-write dispatch through the output proof\n");
            return false;
        }
    }

    std::fprintf(stderr,
                 "S5 throughput controls: PASS (equal-duration valid dispatches "
                 "accepted; stale no-op, fresh no-op and partial-write rejected "
                 "by the output proof)\n");
    return true;
}

} // namespace

int main() {
    if (!run_deterministic_controls()) return 1;
    hypercine::vulkan::VulkanFrontend vk;
    if (!vk.info().available) {
        std::printf("S5 throughput: not provable on this host (no Vulkan device)\n");
        return 2;
    }

    const int w = kWidth, h = kHeight;
    ColorPath color(w, h);
    WaveletHPath wavelet_h(w, h);
    WaveletVPath wavelet_v(w, h);

    int rows = 0;
    bool ok = true;
    bool timestamps_unsupported = false;
    auto handle = [&](MeasureStatus status) -> bool {
        if (status == MeasureStatus::TimestampsUnsupported) {
            timestamps_unsupported = true;
            return false;
        }
        return status == MeasureStatus::Ok;
    };

    try {
        ok &= handle(record(
            "color", vk, [&](int gen) { color.arm(gen); },
            [&] { color.call(vk); }, [&](int) { return color.verify(); }, rows));
        if (!timestamps_unsupported) {
            ok &= handle(record(
                "wavelet_h", vk, [&](int gen) { wavelet_h.arm(gen); },
                [&] { wavelet_h.call(vk); },
                [&](int) { return wavelet_h.verify(); }, rows));
        }
        if (!timestamps_unsupported) {
            ok &= handle(record(
                "wavelet_v", vk, [&](int gen) { wavelet_v.arm(gen); },
                [&] { wavelet_v.call(vk); },
                [&](int) { return wavelet_v.verify(); }, rows));
        }
    } catch (const std::exception& e) {
        std::fprintf(stderr, "S5 throughput ERROR: %s\n", e.what());
        return 1;
    }

    if (timestamps_unsupported) {
        std::printf("S5 throughput: not provable on this host "
                    "(device timestamps unavailable)\n");
        return 2;
    }
    if (!ok || rows != 3) {
        std::fprintf(stderr,
                     "S5 throughput ERROR: expected exactly 3 positive rows, got %d\n",
                     rows);
        return 1;
    }
    if (vk.info().software_device) {
        std::fprintf(stderr,
                     "S5 throughput NOTE: software device; rows are software "
                     "timing, not a hardware qualification\n");
    } else {
        std::fprintf(stderr,
                     "S5 throughput NOTE: device-timed rows; measurements, "
                     "not a hardware qualification\n");
    }
    return 0;
}
