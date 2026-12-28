// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Resident buffers and batching for the Vulkan P1 chain (issue #420, the
// milestone after PR #545). No stage arithmetic is reimplemented here: the test
// drives the existing color and 2-6 wavelet shaders through one session and
// compares every frame against the SDK-free CPU reference.
//
// What this proves, per real run:
//   * device-local storage is allocated once per geometry; all frames of the
//     color -> L1 horizontal -> L1 vertical chain share it;
//   * a batch of frames is one command buffer, one queue submit and one wait,
//     instead of one submit/wait per stage and frame;
//   * HostUploaded and DeviceResident inputs are distinguished and counted,
//     so no zero-copy claim is made without measurement;
//   * diagnostic read-back (hashing) on and off is measured, not assumed;
//   * per-buffer and total resource limits are refused, not silently resized.
//
// Usage: test_vulkan_resident [--gpu-required] [--bench]
// Exit codes: 0 = PASS, 1 = failure, 77 = skipped (no Vulkan device).

#include "hypercine/vulkan_frontend.h"
#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <random>
#include <string>
#include <vector>

namespace {

int g_failures = 0;

uint64_t fnv1a64(const void* data, size_t n, uint64_t h) {
    const auto* p = static_cast<const uint8_t*>(data);
    for (size_t i = 0; i < n; ++i) { h ^= p[i]; h *= 1099511628211ull; }
    return h;
}

void fail(const char* what) {
    std::printf("FAIL %s\n", what);
    ++g_failures;
}

bool check_allocations(const hypercine::vulkan::ResidentStats& stats, bool gpu_required) {
    if (stats.device_bytes == 0 || stats.staging_bytes == 0) {
        fail("resident allocation byte counts must be nonzero");
        return false;
    }
    if (gpu_required && !stats.device_local) {
        fail("GPU REQUIRED: every resident allocation must be DEVICE_LOCAL and not HOST_VISIBLE");
        return false;
    }
    return true;
}

// Deterministic BGRA generator, same shapes as the P1 parity harness.
std::vector<uint8_t> make_bgra(int w, int h, size_t stride, int pattern, uint32_t seed) {
    std::vector<uint8_t> buf(stride * static_cast<size_t>(h), 0);
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> noise(0, 255);
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            uint8_t* p = buf.data() + static_cast<size_t>(y) * stride + static_cast<size_t>(x) * 4;
            switch (pattern) {
                case 0: p[0] = 20; p[1] = 128; p[2] = 200; p[3] = 255; break;
                case 1: p[0] = static_cast<uint8_t>(x); p[1] = static_cast<uint8_t>(y);
                        p[2] = static_cast<uint8_t>(x + y); p[3] = 255; break;
                case 2: p[0] = static_cast<uint8_t>((x * 7 + y * 13) & 0xFF);
                        p[1] = static_cast<uint8_t>((x * 3 - y * 5) & 0xFF);
                        p[2] = static_cast<uint8_t>((x ^ y) & 0xFF); p[3] = 255; break;
                case 3: { bool imp = (x == w / 2 && y == h / 2);
                          p[0] = p[1] = p[2] = imp ? 255 : 0; p[3] = 255; break; }
                case 4: { uint8_t c = ((x / 8 + y / 8) & 1) ? 255 : 0;
                          p[0] = p[1] = p[2] = c; p[3] = 255; break; }
                default: p[0] = static_cast<uint8_t>(noise(rng));
                         p[1] = static_cast<uint8_t>(noise(rng));
                         p[2] = static_cast<uint8_t>(noise(rng)); p[3] = 255; break;
            }
        }
    }
    return buf;
}

// Compares `w` samples of `h` rows with independent row strides.
bool compare_rows(const int16_t* cpu, int cstride, const int16_t* gpu, int gstride,
                  int w, int h, const char* what, int frame) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            const int16_t e = cpu[static_cast<size_t>(y) * cstride + x];
            const int16_t a = gpu[static_cast<size_t>(y) * gstride + x];
            if (e != a) {
                std::printf("MISMATCH frame=%d,what=%s,x=%d,y=%d,expected=%d,actual=%d\n",
                            frame, what, x, y, static_cast<int>(e), static_cast<int>(a));
                ++g_failures;
                return false;
            }
        }
    }
    return true;
}

// CPU reference for one frame: color conversion + ForwardLevel(prescale=0).
// Plane/WaveletLevel have no default constructor, so the references live in
// parallel vectors that are filled with move-only push_back.
struct CpuReference {
    std::vector<std::vector<uint8_t>> bgra;
    std::vector<hypercine::standalone::Planes> planes;
    std::vector<hypercine::standalone::WaveletLevel> levels;

    void Add(int w, int h, int pattern, uint32_t seed) {
        const size_t stride = static_cast<size_t>(w) * 4u;
        bgra.push_back(make_bgra(w, h, stride, pattern, seed));
        planes.push_back(hypercine::standalone::ConvertFilmScan3Bgra(
            bgra.back().data(), bgra.back().size(), w, h, stride));
        levels.push_back(hypercine::standalone::ForwardLevel(planes.back()[0], 0));
    }
};

// ---------------------------------------------------------------------------
// Parity: every configured frame, both input domains, against the CPU reference.
// ---------------------------------------------------------------------------
bool run_comparison(hypercine::vulkan::VulkanFrontend& vk, int w, int h,
                    hypercine::vulkan::InputDomain domain, const char* label,
                    bool* zero_upload_in_batch, bool gpu_required) {
    const int patterns = 6;
    CpuReference refs;
    for (int i = 0; i < patterns; ++i)
        refs.Add(w, h, i, 0xC0FFEEu + static_cast<uint32_t>(w) + static_cast<uint32_t>(i));

    hypercine::vulkan::ResidentConfig cfg;
    cfg.width = w;
    cfg.height = h;
    cfg.frames = patterns;
    cfg.input = domain;
    cfg.download_color = true;
    cfg.download_bands = true;

    std::unique_ptr<hypercine::vulkan::VulkanFrontend::ResidentSession> s;
    try {
        s = vk.CreateResidentSession(cfg);
    } catch (const std::exception& e) {
        std::printf("FAIL %s: session refused: %s\n", label, e.what());
        ++g_failures;
        return false;
    }

    const auto before_all = s->stats();
    for (int i = 0; i < patterns; ++i) {
        const size_t stride = static_cast<size_t>(w) * 4u;
        s->UploadColorFrame(i, refs.bgra[static_cast<size_t>(i)].data(),
                            refs.bgra[static_cast<size_t>(i)].size(), stride);
    }
    const auto before_batch = s->stats();
    if (domain == hypercine::vulkan::InputDomain::DeviceResident) s->SeedResidentInput();
    const auto after_seed = s->stats();
    const uint64_t seed_transfers = after_seed.host_transfer_bytes - before_batch.host_transfer_bytes;

    auto t0 = std::chrono::steady_clock::now();
    s->RunBatch();
    auto t1 = std::chrono::steady_clock::now();
    const auto after_batch = s->stats();
    const double wall_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    const int hw = w / 2, hh = h / 2;
    const int y_stride = (w + 7) & ~7, c_stride = (hw + 7) & ~7;
    const int band_stride = (hw + 7) & ~7;
    std::vector<int16_t> y(static_cast<size_t>(y_stride) * h), cr(static_cast<size_t>(c_stride) * h),
        cb(static_cast<size_t>(c_stride) * h);
    std::vector<int16_t> ll(static_cast<size_t>(band_stride) * hh), lh(static_cast<size_t>(band_stride) * hh),
        hl(static_cast<size_t>(band_stride) * hh), hhb(static_cast<size_t>(band_stride) * hh);

    bool ok = check_allocations(before_all, gpu_required);
    if (after_batch.dispatches - after_seed.dispatches != static_cast<uint64_t>(4 * patterns) ||
        after_batch.submits - after_seed.submits != 1 ||
        after_batch.queue_waits - after_seed.queue_waits != 1) {
        fail("parity batch must record four stages per frame and complete one submit/wait");
        ok = false;
    }
    for (int i = 0; i < patterns; ++i) {
        s->DownloadColor(i, y.data(), y_stride, cr.data(), cb.data(), c_stride);
        s->DownloadBands(i, ll.data(), lh.data(), hl.data(), hhb.data(), band_stride);
        const auto& rp = refs.planes[static_cast<size_t>(i)];
        const auto& rl = refs.levels[static_cast<size_t>(i)];
        ok &= compare_rows(rp[0].pixels.data(), rp[0].stride, y.data(), y_stride, w, h, "Y", i);
        ok &= compare_rows(rp[1].pixels.data(), rp[1].stride, cr.data(), c_stride, hw, h, "Cr", i);
        ok &= compare_rows(rp[2].pixels.data(), rp[2].stride, cb.data(), c_stride, hw, h, "Cb", i);
        ok &= compare_rows(rl.bands[0].pixels.data(), rl.bands[0].stride,
                           ll.data(), band_stride, hw, hh, "LL", i);
        ok &= compare_rows(rl.bands[1].pixels.data(), rl.bands[1].stride,
                           lh.data(), band_stride, hw, hh, "LH", i);
        ok &= compare_rows(rl.bands[2].pixels.data(), rl.bands[2].stride,
                           hl.data(), band_stride, hw, hh, "HL", i);
        ok &= compare_rows(rl.bands[3].pixels.data(), rl.bands[3].stride,
                           hhb.data(), band_stride, hw, hh, "HH", i);
    }

    const auto after_reads = s->stats();
    const uint64_t writes = after_batch.host_write_bytes - before_all.host_write_bytes;
    const uint64_t transfers = after_batch.host_transfer_bytes - after_seed.host_transfer_bytes;
    const uint64_t expected =
        static_cast<uint64_t>(patterns) * 4ull * static_cast<uint64_t>(w) * static_cast<uint64_t>(h);
    if (writes != expected) {
        std::printf("FAIL %s: host write bytes %llu != %llu\n", label,
                    static_cast<unsigned long long>(writes),
                    static_cast<unsigned long long>(expected));
        ++g_failures;
        ok = false;
    }
    if (domain == hypercine::vulkan::InputDomain::HostUploaded) {
        if (transfers != expected) {
            std::printf("FAIL %s: host->device transfer bytes %llu != %llu\n", label,
                        static_cast<unsigned long long>(transfers),
                        static_cast<unsigned long long>(expected));
            ++g_failures;
            ok = false;
        }
    } else {
        if (seed_transfers != expected) {
            std::printf("FAIL %s: seed transfer bytes %llu != %llu\n", label,
                        static_cast<unsigned long long>(seed_transfers),
                        static_cast<unsigned long long>(expected));
            ++g_failures;
            ok = false;
        }
        if (transfers != 0) {
            std::printf("FAIL %s: device-resident batch transferred %llu bytes from the host\n", label,
                        static_cast<unsigned long long>(transfers));
            ++g_failures;
            ok = false;
        }
        if (after_seed.submits != before_batch.submits + 1 ||
            after_seed.queue_waits != before_batch.queue_waits + 1) {
            fail("device-resident seed was not one submit and one wait");
            ok = false;
        }
    }
    if (zero_upload_in_batch) *zero_upload_in_batch = (transfers == 0);

    std::printf("%s %dx%d frames=%d domain=%s wall_ms=%.3f dispatches=%llu submits=%llu waits=%llu "
                "host_writes=%llu host_transfers_in_batch=%llu reads_after_batch=%llu "
                "diag_staged_bytes=%llu gpu_batch_ms=%.3f device_bytes=%llu staging_bytes=%llu "
                "device_local=%s\n",
                ok ? "resident PASS" : "resident FAIL", w, h, patterns,
                domain == hypercine::vulkan::InputDomain::HostUploaded ? "host-uploaded" : "device-resident",
                wall_ms, static_cast<unsigned long long>(after_batch.dispatches - after_seed.dispatches),
                static_cast<unsigned long long>(after_batch.submits - after_seed.submits),
                static_cast<unsigned long long>(after_batch.queue_waits - after_seed.queue_waits),
                static_cast<unsigned long long>(writes),
                static_cast<unsigned long long>(transfers),
                static_cast<unsigned long long>(after_reads.host_read_bytes - before_all.host_read_bytes),
                static_cast<unsigned long long>(after_batch.diagnostic_bytes_staged),
                after_batch.gpu_batch_ns / 1e6,
                static_cast<unsigned long long>(after_batch.device_bytes),
                static_cast<unsigned long long>(after_batch.staging_bytes),
                after_batch.device_local ? "true" : "false");
    if (!ok) ++g_failures;
    return ok;
}

// ---------------------------------------------------------------------------
// Resource limits: refused before allocation, never silently resized.
// ---------------------------------------------------------------------------
void run_limit_checks(hypercine::vulkan::VulkanFrontend& vk, const hypercine::vulkan::DeviceInfo& info) {
    auto refused = [&](const hypercine::vulkan::ResidentConfig& cfg, const char* what) {
        try {
            auto s = vk.CreateResidentSession(cfg);
            std::printf("FAIL limit %s: session was created\n", what);
            ++g_failures;
        } catch (const std::exception& e) {
            std::printf("limit PASS %s: %s\n", what, e.what());
        }
    };
    hypercine::vulkan::ResidentConfig base;
    base.width = 1920; base.height = 1088; base.frames = 8;
    auto c = base; c.width = 1919; refused(c, "odd width");
    c = base; c.height = 1084; refused(c, "height not multiple of 8");
    c = base; c.frames = 0; refused(c, "zero frames");
    c = base; c.frames = 65; refused(c, "frames over 64");
    c = base; c.width = 4096; c.height = 4096; refused(c, "geometry over capacity");

    // Wire-limit refusal. The capacity gate bounds the widest single buffer, so
    // whether an over-wire request is reachable depends on the device: 4 GiB on
    // the A2 needs more frames than the session allows, 128 MiB on llvmpipe does
    // not. Compute the needed frame count from the real limit instead of
    // assuming a device.
    const uint64_t gw = 4096, gh = 2024;
    const uint64_t in_frame = 4ull * gw * gh;
    const uint64_t wire = static_cast<uint64_t>(info.max_storage_buffer_range);
    const uint64_t frames_needed = wire / in_frame + 1ull;
    std::printf("limit envelope: 4096x2024 in_frame=%llu bytes maxStorageBufferRange=%llu "
                "over_wire_frames_needed=%llu frames_max=64\n",
                static_cast<unsigned long long>(in_frame),
                static_cast<unsigned long long>(wire),
                static_cast<unsigned long long>(frames_needed));
    if (frames_needed <= 64) {
        auto c = base;
        c.width = static_cast<int>(gw);
        c.height = static_cast<int>(gh);
        c.frames = static_cast<int>(frames_needed);
        refused(c, "single buffer over maxStorageBufferRange");
    } else {
        std::printf("limit NOT_REACHABLE over-wire: needs %llu frames, the session allows 64\n",
                    static_cast<unsigned long long>(frames_needed));
    }
}

// ---------------------------------------------------------------------------
// Measurement: the current P1 calls versus resident batching, hashing on/off.
// ---------------------------------------------------------------------------
void run_measurements(hypercine::vulkan::VulkanFrontend& vk, int w, int h, int frames,
                      bool gpu_required) {
    const size_t stride = static_cast<size_t>(w) * 4u;
    const int hw = w / 2, hh = h / 2;
    const int y_stride = (w + 7) & ~7, c_stride = (hw + 7) & ~7;
    const int lstride = (hw + 7) & ~7, band_stride = (hw + 7) & ~7;

    std::vector<std::vector<uint8_t>> inputs;
    for (int i = 0; i < frames; ++i)
        inputs.push_back(make_bgra(w, h, stride, i % 6, 0xBEEF0000u + static_cast<uint32_t>(i)));

    // --- P1: color + horizontal + two vertical passes per frame, as today ---
    std::vector<int16_t> y(static_cast<size_t>(y_stride) * h), cr(static_cast<size_t>(c_stride) * h),
        cb(static_cast<size_t>(c_stride) * h);
    std::vector<int16_t> low(static_cast<size_t>(lstride) * h), high(static_cast<size_t>(lstride) * h);
    std::vector<int16_t> ll(static_cast<size_t>(band_stride) * hh), lh(static_cast<size_t>(band_stride) * hh),
        hl(static_cast<size_t>(band_stride) * hh), hhb(static_cast<size_t>(band_stride) * hh);
    auto p1_chain = [&](int i) {
        vk.ConvertBgra(inputs[static_cast<size_t>(i)].data(), inputs[static_cast<size_t>(i)].size(),
                       w, h, stride, y.data(), y_stride, cr.data(), cb.data(), c_stride);
        vk.ForwardHorizontal26(y.data(), w, h, y_stride, low.data(), lstride, high.data(), lstride);
        vk.ForwardVertical26(low.data(), hw, h, lstride, ll.data(), band_stride, hl.data(), band_stride);
        vk.ForwardVertical26(high.data(), hw, h, lstride, lh.data(), band_stride, hhb.data(), band_stride);
    };
    p1_chain(0);
    vk.ResetCounters();
    auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < frames; ++i) p1_chain(i);
    auto t1 = std::chrono::steady_clock::now();
    const auto p1 = vk.counters();
    const double p1_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    std::printf("measured P1 %dx%d frames=%d wall_ms=%.3f fps=%.3f dispatches=%llu submits=%llu "
                "waits=%llu host_copies=%llu upload_bytes=%llu download_bytes=%llu\n",
                w, h, frames, p1_ms, frames / (p1_ms / 1000.0),
                static_cast<unsigned long long>(p1.dispatches),
                static_cast<unsigned long long>(p1.submits),
                static_cast<unsigned long long>(p1.queue_waits),
                static_cast<unsigned long long>(p1.host_copy_calls),
                static_cast<unsigned long long>(p1.host_write_bytes),
                static_cast<unsigned long long>(p1.host_read_bytes));

    // --- resident batching, hashing off and on, both input domains ---
    for (int hashing = 0; hashing < 2; ++hashing) {
        for (int d = 0; d < 2; ++d) {
            const auto domain = d ? hypercine::vulkan::InputDomain::DeviceResident
                                  : hypercine::vulkan::InputDomain::HostUploaded;
            hypercine::vulkan::ResidentConfig cfg;
            cfg.width = w; cfg.height = h; cfg.frames = frames; cfg.input = domain;
            cfg.download_color = hashing != 0;
            cfg.download_bands = hashing != 0;
            std::unique_ptr<hypercine::vulkan::VulkanFrontend::ResidentSession> s;
            try {
                s = vk.CreateResidentSession(cfg);
            } catch (const std::exception& e) {
                std::printf("FAIL measurement: %s\n", e.what());
                ++g_failures;
                continue;
            }
            const auto before_all = s->stats();
            check_allocations(before_all, gpu_required);
            const int hw = w / 2, hh = h / 2;
            const int hy_stride = w, hc_stride = hw, hb_stride = hw;
            std::vector<int16_t> hy(static_cast<size_t>(hy_stride) * h),
                hcr(static_cast<size_t>(hc_stride) * h), hcb(static_cast<size_t>(hc_stride) * h);
            std::vector<int16_t> hll(static_cast<size_t>(hb_stride) * hh),
                hlh(static_cast<size_t>(hb_stride) * hh), hhl(static_cast<size_t>(hb_stride) * hh),
                hhh(static_cast<size_t>(hb_stride) * hh);

            auto u0 = std::chrono::steady_clock::now();
            hypercine::vulkan::ResidentStats before;
            if (domain == hypercine::vulkan::InputDomain::HostUploaded) {
                // Host input: capture the counters first so the uploads fall
                // inside the measured batch window, not outside it.
                before = s->stats();
                for (int i = 0; i < frames; ++i)
                    s->UploadColorFrame(i, inputs[static_cast<size_t>(i)].data(),
                                        inputs[static_cast<size_t>(i)].size(), stride);
            } else {
                // Device input: seed once through a real submit; the seed is
                // measured as setup and excluded from the batch window.
                for (int i = 0; i < frames; ++i)
                    s->UploadColorFrame(i, inputs[static_cast<size_t>(i)].data(),
                                        inputs[static_cast<size_t>(i)].size(), stride);
                s->SeedResidentInput();
                before = s->stats();
            }
            const double setup_ms = std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - u0).count();
            auto b0 = std::chrono::steady_clock::now();
            s->RunBatch();
            auto b1 = std::chrono::steady_clock::now();
            const auto after_batch = s->stats();
            const double ms = std::chrono::duration<double, std::milli>(b1 - b0).count();

            uint64_t hash = 1469598103934665603ull;
            double hash_ms = 0.0;
            if (hashing) {
                auto r0 = std::chrono::steady_clock::now();
                for (int i = 0; i < frames; ++i) {
                    s->DownloadColor(i, hy.data(), hy_stride, hcr.data(), hcb.data(), hc_stride);
                    s->DownloadBands(i, hll.data(), hlh.data(), hhl.data(), hhh.data(), hb_stride);
                    hash = fnv1a64(hll.data(), hll.size() * sizeof(int16_t), hash);
                    hash = fnv1a64(hlh.data(), hlh.size() * sizeof(int16_t), hash);
                    hash = fnv1a64(hhl.data(), hhl.size() * sizeof(int16_t), hash);
                    hash = fnv1a64(hhh.data(), hhh.size() * sizeof(int16_t), hash);
                }
                hash_ms = std::chrono::duration<double, std::milli>(
                    std::chrono::steady_clock::now() - r0).count();
            }
            const auto after = s->stats();
            const auto& dev = vk.info();
            const double e2e_ms = setup_ms + ms + hash_ms;
            std::printf("measured resident %dx%d frames=%d domain=%s hashing=%s "
                        "setup_ms=%.3f batch_ms=%.3f hash_ms=%.3f end_to_end_ms=%.3f "
                        "batch_fps=%.3f end_to_end_fps=%.3f "
                        "dispatches=%llu submits=%llu waits=%llu host_copies=%llu host_writes=%llu "
                        "host_transfers_in_batch=%llu host_reads=%llu diag_staged_bytes=%llu "
                        "gpu_batch_ms=%.3f device_bytes=%llu staging_bytes=%llu device_local=%s "
                        "maxStorageBufferRange=%llu hash=%016llx\n",
                        w, h, frames,
                        domain == hypercine::vulkan::InputDomain::HostUploaded ? "host-uploaded" : "device-resident",
                        hashing ? "on" : "off", setup_ms, ms, hash_ms, e2e_ms,
                        frames / (ms / 1000.0), frames / (e2e_ms / 1000.0),
                        static_cast<unsigned long long>(after.dispatches - before.dispatches),
                        static_cast<unsigned long long>(after.submits - before.submits),
                        static_cast<unsigned long long>(after.queue_waits - before.queue_waits),
                        static_cast<unsigned long long>(after.host_copy_calls - before_all.host_copy_calls),
                        static_cast<unsigned long long>(after.host_write_bytes - before_all.host_write_bytes),
                        static_cast<unsigned long long>(after.host_transfer_bytes - before.host_transfer_bytes),
                        static_cast<unsigned long long>(after.host_read_bytes - before_all.host_read_bytes),
                        static_cast<unsigned long long>(after.diagnostic_bytes_staged - before_all.diagnostic_bytes_staged),
                        after_batch.gpu_batch_ns / 1e6,
                        static_cast<unsigned long long>(after.device_bytes),
                        static_cast<unsigned long long>(after.staging_bytes),
                        after.device_local ? "true" : "false",
                        static_cast<unsigned long long>(dev.max_storage_buffer_range),
                        static_cast<unsigned long long>(hash));
            // Checked guarantees, so a broken one makes this red.
            if (after_batch.dispatches - before.dispatches != static_cast<uint64_t>(4 * frames))
                fail("resident batch did not dispatch 4 stages per frame");
            if (after_batch.submits - before.submits != 1 ||
                after_batch.queue_waits - before.queue_waits != 1)
                fail("resident batch was not exactly one submit and one wait");
            if (domain == hypercine::vulkan::InputDomain::HostUploaded) {
                if (after_batch.host_transfer_bytes - before.host_transfer_bytes == 0)
                    fail("host-uploaded batch did not transfer inside the window");
            } else if (after_batch.host_transfer_bytes != before.host_transfer_bytes) {
                fail("device-resident batch transferred from the host");
            }
            if (!hashing && after.host_read_bytes != before.host_read_bytes)
                fail("hashing off still read bytes back");
            if (hashing && after.host_read_bytes == before.host_read_bytes)
                fail("hashing on read nothing back");
            // Hashing off must not copy anything back.
            if (!hashing && after.host_read_bytes != before.host_read_bytes)
                fail("hashing off still read bytes back");
        }
    }
}

} // namespace

int main(int argc, char** argv) {
    bool gpu_required = false, do_bench = false;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--gpu-required") == 0 && !gpu_required) gpu_required = true;
        else if (std::strcmp(argv[i], "--bench") == 0 && !do_bench) do_bench = true;
        else {
            std::fprintf(stderr, "Usage: test_vulkan_resident [--gpu-required] [--bench]\n");
            return 1;
        }
    }

    hypercine::vulkan::VulkanFrontend vk;
    const auto& info = vk.info();
    if (!info.available) {
        std::printf("%s (Vulkan frontend unavailable: %s)\n",
                    gpu_required ? "GPU REQUIRED: FAIL" : "SKIP", info.notes.c_str());
        return gpu_required ? 1 : 77;
    }
    const bool hardware = vk.is_hardware_gpu();
    std::printf("Vulkan session: %s vendor=0x%04x device=0x%04x type=%s hardware=%s "
                "api=%u.%u.%u driver=0x%08x queue_family=%u maxStorageBufferRange=%llu\n",
                info.device_name.c_str(), info.vendor_id, info.device_id,
                hypercine::vulkan::DeviceTypeName(info.device_type), hardware ? "true" : "false",
                (info.api_version >> 22) & 0x7Fu, (info.api_version >> 12) & 0x3FFu,
                info.api_version & 0xFFFu, info.driver_version, info.compute_queue_family,
                static_cast<unsigned long long>(info.max_storage_buffer_range));
    if (gpu_required && !hardware) {
        std::printf("GPU REQUIRED: FAIL (opened session is not a discrete or integrated GPU)\n");
        return 1;
    }

    bool zero_upload = false;
    run_comparison(vk, 1920, 1088, hypercine::vulkan::InputDomain::HostUploaded,
                   "chain 1080p host-uploaded", nullptr, gpu_required);
    run_comparison(vk, 1920, 1088, hypercine::vulkan::InputDomain::DeviceResident,
                   "chain 1080p device-resident", &zero_upload, gpu_required);
    if (!zero_upload) fail("device-resident batch uploaded from the host");
    run_comparison(vk, 256, 256, hypercine::vulkan::InputDomain::HostUploaded,
                   "chain 256 host-uploaded", nullptr, gpu_required);
    run_comparison(vk, 256, 256, hypercine::vulkan::InputDomain::DeviceResident,
                   "chain 256 device-resident", nullptr, gpu_required);

    run_limit_checks(vk, info);

    // A read-back before the batch must fail closed, not silently return stale data.
    {
        hypercine::vulkan::ResidentConfig cfg;
        cfg.width = 256; cfg.height = 256; cfg.frames = 1;
        cfg.download_bands = true;
        try {
            auto s = vk.CreateResidentSession(cfg);
            int16_t dump[128 * 128];
            s->DownloadBands(0, dump, dump, dump, dump, 128);
            fail("read-back before RunBatch was accepted");
        } catch (const std::exception& e) {
            if (std::strstr(e.what(), "RunBatch has not completed"))
                std::printf("guard PASS read-back before batch: %s\n", e.what());
            else {
                std::printf("guard FAIL unexpected refusal: %s\n", e.what());
                ++g_failures;
            }
        }
    }

    if (do_bench) {
        std::printf("--- measurement (real counters, no estimate) ---\n");
        run_measurements(vk, 1920, 1088, 8, gpu_required);
    }

    if (g_failures) {
        std::printf("RESULT: FAIL (%d problems)\n", g_failures);
        return 1;
    }
    std::printf("RESULT: PASS (resident frames bit-exact, counters measured)\n");
    return 0;
}
