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
//   * Exactly three rows: color, horizontal wavelet, vertical wavelet.
//   * Median gpu_kernel_ms (VkQueryPool timestamp window), median wall_ms
//     (steady_clock around the call), and fps = 1000 / median_wall_ms.
//   * No FPS threshold and no FPS prediction. llvmpipe is software; this is
//     not a hardware qualification. DeviceInfo has no software_device on
//     main, so the row says software=unknown.
//   * Without a Vulkan device: exactly one line
//     "S5 throughput: not provable on this host (no Vulkan device)" and
//     exit 2. This is not a skip (never 77) and never a green run.
//
// Exit codes: 0 = three positive rows, 1 = failure, 2 = not provable.

#include "hypercine/vulkan_frontend.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <vector>

namespace {

constexpr int kWidth = 1920;
constexpr int kHeight = 1088;
constexpr int kReps = 50;

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    const size_t n = values.size();
    return (n % 2u) ? values[n / 2u]
                    : 0.5 * (values[n / 2u - 1u] + values[n / 2u]);
}

struct Timing {
    double gpu_kernel_ms = 0.0;
    double wall_ms = 0.0;
};

bool measure(hypercine::vulkan::VulkanFrontend& vk,
             const std::function<void()>& call, Timing& out) {
    call(); // warm-up, excluded from the N measured repetitions
    std::vector<double> gpu(kReps), wall(kReps);
    for (int i = 0; i < kReps; ++i) {
        const auto t0 = std::chrono::steady_clock::now();
        call();
        const auto t1 = std::chrono::steady_clock::now();
        const double ns = vk.last_dispatch_gpu_ns();
        const double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        if (!(ns > 0.0) || !(ms > 0.0)) {
            std::fprintf(stderr, "S5 throughput ERROR: non-positive sample (gpu_ns=%.6f wall_ms=%.6f)\n",
                         ns, ms);
            return false;
        }
        gpu[i] = ns / 1e6;
        wall[i] = ms;
    }
    out.gpu_kernel_ms = median(gpu);
    out.wall_ms = median(wall);
    return out.gpu_kernel_ms > 0.0 && out.wall_ms > 0.0;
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
                "fps=%.3f device=\"%s\" vendor_id=0x%04x device_id=0x%04x software=unknown\n",
                path, kWidth, kHeight, kReps, t.gpu_kernel_ms, t.wall_ms, fps,
                info.device_name.c_str(), info.vendor_id, info.device_id);
    return true;
}

bool record(const char* path, hypercine::vulkan::VulkanFrontend& vk,
            const std::function<void()>& call, int& rows) {
    Timing t;
    if (!measure(vk, call, t)) return false;
    if (!emit_row(path, vk.info(), t)) return false;
    ++rows;
    return true;
}

} // namespace

int main() {
    hypercine::vulkan::VulkanFrontend vk;
    if (!vk.info().available) {
        std::printf("S5 throughput: not provable on this host (no Vulkan device)\n");
        return 2;
    }

    const int w = kWidth, h = kHeight;
    const size_t bgra_bytes = static_cast<size_t>(w) * h * 4u;
    std::vector<uint8_t> bgra(bgra_bytes);
    for (size_t i = 0; i < bgra_bytes; i += 4u) {
        const size_t p = i / 4u;
        bgra[i] = static_cast<uint8_t>((p * 7u) & 0xFFu);
        bgra[i + 1u] = static_cast<uint8_t>((p * 13u) & 0xFFu);
        bgra[i + 2u] = static_cast<uint8_t>((p * 29u) & 0xFFu);
        bgra[i + 3u] = 255u;
    }

    const int y_stride = (w + 7) & ~7;
    const int c_stride = ((w / 2) + 7) & ~7;
    std::vector<int16_t> y(static_cast<size_t>(y_stride) * h, 0);
    std::vector<int16_t> cr(static_cast<size_t>(c_stride) * h, 0);
    std::vector<int16_t> cb(static_cast<size_t>(c_stride) * h, 0);

    const size_t plane_size = static_cast<size_t>(w) * h;
    std::vector<int16_t> src(plane_size);
    for (size_t i = 0; i < plane_size; ++i) {
        src[i] = static_cast<int16_t>(
            static_cast<int>((i * 37u + (i >> 7u) * 13u) & 0x7FFFu) - 16384);
    }
    const int half_w = w / 2, half_h = h / 2;
    const int h_stride = (half_w + 7) & ~7;
    std::vector<int16_t> hlow(static_cast<size_t>(h_stride) * h, 0);
    std::vector<int16_t> hhigh(static_cast<size_t>(h_stride) * h, 0);
    std::vector<int16_t> vlow(static_cast<size_t>(w) * half_h, 0);
    std::vector<int16_t> vhigh(static_cast<size_t>(w) * half_h, 0);

    int rows = 0;
    bool ok = true;
    try {
        ok &= record("color", vk, [&] {
            vk.ConvertBgra(bgra.data(), bgra.size(), w, h, static_cast<size_t>(w) * 4u,
                           y.data(), y_stride, cr.data(), cb.data(), c_stride);
        }, rows);
        ok &= record("wavelet_h", vk, [&] {
            vk.ForwardHorizontal26(src.data(), w, h, w, hlow.data(), h_stride,
                                   hhigh.data(), h_stride);
        }, rows);
        ok &= record("wavelet_v", vk, [&] {
            vk.ForwardVertical26(src.data(), w, h, w, vlow.data(), w,
                                 vhigh.data(), w);
        }, rows);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "S5 throughput ERROR: %s\n", e.what());
        return 1;
    }

    if (!ok || rows != 3) {
        std::fprintf(stderr, "S5 throughput ERROR: expected exactly 3 positive rows, got %d\n", rows);
        return 1;
    }
    return 0;
}
