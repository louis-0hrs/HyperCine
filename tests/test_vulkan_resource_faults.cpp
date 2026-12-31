// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Deterministic resource-lifetime controls for the Vulkan P1 frontend (#419).
//
// For every stage that can fail inside one conversion, this binary makes exactly
// that one call fail and then asserts three things about the real driver state:
//
//   1. the request throws instead of pretending to succeed
//   2. no caller-visible output was written (sentinel planes are unchanged)
//   3. created - destroyed returns to the value it had before the request,
//      i.e. every object the failed request had already made was released
//
// It also proves the positive control: with no fault installed the same request
// succeeds and the counters still return to their baseline.
//
// Two further arms model the one answer that must not be treated as recoverable:
// an injected VK_ERROR_DEVICE_LOST at submit and at wait. A lost device is
// terminal for the session -- the next request must be refused before it
// allocates, writes or touches the driver -- and teardown explicitly destroys
// every child in dependency order before the device and the instance. A third
// arm models [non-loss, DEVICE_LOST] at the first wait and its retry, and a
// final arm models a failed ledger reservation during construction.
//
// --timestamp-required: additionally require working GPU timestamps on a
// known-capable device. May be combined with --gpu-required for native runs.
// Exit codes: 0 = PASS, 1 = failure, 77 = no Vulkan device (skipped).

#include "hypercine/vulkan_frontend.h"
#include "../src/vulkan/vulkan_test_seam.h"

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <cstdio>
#include <cstring>
#include <exception>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace {

using hypercine::vulkan::VulkanFrontend;
using hypercine::vulkan::detail::Stage;
using hypercine::vulkan::detail::counters;

int g_failures = 0;
int g_cases = 0;
bool g_gpu_required = false;

constexpr int16_t kSentinel = 0x5A5A;

struct Request {
    std::vector<uint8_t> bgra;
    std::vector<int16_t> y, cr, cb;
    int width = 64;
    int height = 16;
    int c_stride = 32;
};

Request make_request(int width = 64, int height = 16) {
    Request r;
    r.width = width;
    r.height = height;
    r.bgra.assign(static_cast<size_t>(r.width) * 4u * static_cast<size_t>(r.height), 0x40);
    r.y.assign(static_cast<size_t>(r.width) * r.height, kSentinel);
    r.cr.assign(static_cast<size_t>(r.c_stride) * r.height, kSentinel);
    r.cb.assign(static_cast<size_t>(r.c_stride) * r.height, kSentinel);
    return r;
}

bool outputs_untouched(const Request& r) {
    for (int16_t v : r.y) if (v != kSentinel) return false;
    for (int16_t v : r.cr) if (v != kSentinel) return false;
    for (int16_t v : r.cb) if (v != kSentinel) return false;
    return true;
}

void run(VulkanFrontend& vk, Request& r) {
    vk.ConvertBgra(r.bgra.data(), r.bgra.size(), r.width, r.height,
                   static_cast<size_t>(r.width) * 4u,
                   r.y.data(), r.width, r.cr.data(), r.cb.data(), r.c_stride);
}

void check(const char* name, bool ok, const char* detail = nullptr) {
    ++g_cases;
    if (ok) return;
    std::printf("FAIL %-46s %s\n", name, detail ? detail : "");
    ++g_failures;
}

// Discovery alone is not enough for a --gpu-required run: the session reports
// the identity of the physical device it actually reopened. Software devices
// (llvmpipe and friends) must not satisfy the GPU-required route.
void check_hardware_session(const char* name, const VulkanFrontend& vk) {
    if (!g_gpu_required) return;
    const auto& identity = vk.info();
    const bool hardware = vk.is_hardware_gpu() && !identity.software_device &&
                          (identity.device_type == 1u || identity.device_type == 2u);
    const std::string detail = std::string(identity.device_name) + " type=" +
                               hypercine::vulkan::DeviceTypeName(identity.device_type) +
                               " software=" + (identity.software_device ? "1" : "0");
    check(name, hardware, detail.c_str());
}

std::string balance_text(uint64_t created, uint64_t destroyed) {
    return std::string("created=") + std::to_string(created) +
           " destroyed=" + std::to_string(destroyed);
}

// Observe the optional query pool on this exact session, before any dispatch
// can allocate objects. The constructor creates a discovery instance, the
// session instance, device, command pool and descriptor pool. The only possible
// extra object is the timestamp query pool: the frontend records it only when
// the selected queue has valid timestamp bits, the query entry points exist,
// and vkCreateQueryPool succeeds. Do not infer this from the accessor under
// test or from some other device/queue. Fail on any unrecognized inventory.
constexpr uint64_t kSessionCreatesWithoutTimestampPool = 5;
// One BGRA dispatch creates 14 objects in addition to the session inventory.
constexpr uint64_t kSessionAndDispatchCreatesWithoutTimestampPool =
    kSessionCreatesWithoutTimestampPool + 14;

bool opened_timestamp_pool(const hypercine::vulkan::detail::Counters& base,
                           const char* name) {
    const uint64_t created = counters().created - base.created;
    if (created == kSessionCreatesWithoutTimestampPool + 1) return true;
    if (created != kSessionCreatesWithoutTimestampPool) {
        const std::string label = std::string(name) + ": recognized session inventory";
        check(label.c_str(), false, ("created=" + std::to_string(created)).c_str());
    }
    return false;
}

bool plane_untouched(const std::vector<int16_t>& p) {
    for (int16_t v : p) if (v != kSentinel) return false;
    return true;
}

bool plane_written(const std::vector<int16_t>& p) {
    for (int16_t v : p) if (v != kSentinel) return true;
    return false;
}

// Fake per-axis device limits: exact-at-limit runs normally; one-beyond is
// refused by admission before any buffer, pipeline or output write exists, so
// no invalid native dispatch can ever be issued.
void fake_limit_color_arm() {
    using hypercine::vulkan::detail::force_next_dispatch_axis_limits;

    {
        force_next_dispatch_axis_limits(8, 2, 1); // 64x16 -> ceil(64/8)=8, ceil(16/8)=2
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("fake-limit color exact has a device", false, vk.info().notes.c_str());
            return;
        }
        check_hardware_session("fake-limit color exact reopened session is hardware", vk);
        Request r = make_request();
        const auto base = counters();
        bool ok = true;
        std::string why;
        try {
            run(vk, r);
        } catch (const std::exception& e) {
            ok = false;
            why = e.what();
        }
        const auto after = counters();
        check("fake-limit color exact 8x2x1 succeeds", ok, why.c_str());
        check("fake-limit color exact writes output", !outputs_untouched(r));
        check("fake-limit color exact balances",
              after.created - base.created == after.destroyed - base.destroyed,
              balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
    }

    struct Refusal {
        const char* name;
        uint64_t x, y, z;
        const char* reason;
    };
    const Refusal refusals[] = {
        {"fake-limit color X=7 refuses X=8", 7, 2, 1, "exceeds-max-compute-work-group-count-x"},
        {"fake-limit color Y=1 refuses Y=2", 8, 1, 1, "exceeds-max-compute-work-group-count-y"},
    };
    for (const auto& c : refusals) {
        force_next_dispatch_axis_limits(c.x, c.y, c.z);
        VulkanFrontend vk;
        if (!vk.info().available) {
            check(c.name, false, vk.info().notes.c_str());
            continue;
        }
        check_hardware_session("fake-limit color refusal reopened session is hardware", vk);
        Request r = make_request();
        const auto base = counters();
        bool threw = false;
        std::string why;
        try {
            run(vk, r);
        } catch (const std::exception& e) {
            threw = true;
            why = e.what();
        }
        const auto after = counters();
        check(c.name, threw && why.find(c.reason) != std::string::npos, why.c_str());
        check("fake-limit color refusal allocates nothing",
              after.created == base.created && after.destroyed == base.destroyed,
              balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
        check("fake-limit color refusal writes no output", outputs_untouched(r));
    }
}

void fake_limit_wavelet_success() {
    using hypercine::vulkan::detail::force_next_dispatch_axis_limits;

    {
        force_next_dispatch_axis_limits(2, 2, 1); // 32x16 half width 16 -> 2x2x1
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("fake-limit wavelet h exact has a device", false, vk.info().notes.c_str());
            return;
        }
        check_hardware_session("fake-limit wavelet h reopened session is hardware", vk);
        const int w = 32, h = 16;
        std::vector<int16_t> src(static_cast<size_t>(w) * h, 0x11);
        std::vector<int16_t> low(static_cast<size_t>(w / 2) * h, kSentinel);
        std::vector<int16_t> high(static_cast<size_t>(w / 2) * h, kSentinel);
        const auto base = counters();
        bool ok = true;
        std::string why;
        try {
            vk.ForwardHorizontal26(src.data(), w, h, w, low.data(), w / 2, high.data(), w / 2);
        } catch (const std::exception& e) {
            ok = false;
            why = e.what();
        }
        const auto after = counters();
        check("fake-limit wavelet h exact 2x2x1 succeeds", ok, why.c_str());
        check("fake-limit wavelet h exact writes output", plane_written(low) && plane_written(high));
        check("fake-limit wavelet h exact balances",
              after.created - base.created == after.destroyed - base.destroyed,
              balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
    }
    {
        force_next_dispatch_axis_limits(2, 2, 1); // 16x32 half height 16 -> 2x2x1
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("fake-limit wavelet v exact has a device", false, vk.info().notes.c_str());
            return;
        }
        check_hardware_session("fake-limit wavelet v reopened session is hardware", vk);
        const int w = 16, h = 32;
        std::vector<int16_t> src(static_cast<size_t>(w) * h, 0x11);
        std::vector<int16_t> low(static_cast<size_t>(w) * (h / 2), kSentinel);
        std::vector<int16_t> high(static_cast<size_t>(w) * (h / 2), kSentinel);
        const auto base = counters();
        bool ok = true;
        std::string why;
        try {
            vk.ForwardVertical26(src.data(), w, h, w, low.data(), w, high.data(), w);
        } catch (const std::exception& e) {
            ok = false;
            why = e.what();
        }
        const auto after = counters();
        check("fake-limit wavelet v exact 2x2x1 succeeds", ok, why.c_str());
        check("fake-limit wavelet v exact writes output", plane_written(low) && plane_written(high));
        check("fake-limit wavelet v exact balances",
              after.created - base.created == after.destroyed - base.destroyed,
              balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
    }
}

void fake_limit_wavelet_refusal(const char* name, bool horizontal,
                                uint64_t lx, uint64_t ly, uint64_t lz,
                                const char* reason) {
    using hypercine::vulkan::detail::force_next_dispatch_axis_limits;
    force_next_dispatch_axis_limits(lx, ly, lz);
    VulkanFrontend vk;
    if (!vk.info().available) {
        check(name, false, vk.info().notes.c_str());
        return;
    }
    check_hardware_session("fake-limit wavelet refusal reopened session is hardware", vk);
    const int w = horizontal ? 32 : 16;
    const int h = horizontal ? 16 : 32;
    std::vector<int16_t> src(static_cast<size_t>(w) * h, 0x11);
    std::vector<int16_t> low(static_cast<size_t>(horizontal ? w / 2 : w) * (horizontal ? h : h / 2), kSentinel);
    std::vector<int16_t> high(low.size(), kSentinel);
    const auto base = counters();
    bool threw = false;
    std::string why;
    try {
        if (horizontal) {
            vk.ForwardHorizontal26(src.data(), w, h, w, low.data(), w / 2, high.data(), w / 2);
        } else {
            vk.ForwardVertical26(src.data(), w, h, w, low.data(), w, high.data(), w);
        }
    } catch (const std::exception& e) {
        threw = true;
        why = e.what();
    }
    const auto after = counters();
    check(name, threw && why.find(reason) != std::string::npos, why.c_str());
    check("fake-limit wavelet refusal allocates nothing",
          after.created == base.created && after.destroyed == base.destroyed,
          balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
    check("fake-limit wavelet refusal writes no output",
          plane_untouched(low) && plane_untouched(high));
}

struct AxisLimits {
    uint64_t v[3] = {0, 0, 0};
};

AxisLimits actual_axis_limits(const hypercine::vulkan::DeviceInfo& info) {
    return AxisLimits{{info.max_compute_work_group_count[0],
                       info.max_compute_work_group_count[1],
                       info.max_compute_work_group_count[2]}};
}

bool axes_equal(const VulkanFrontend& vk, const AxisLimits& want) {
    const auto& got = vk.info().max_compute_work_group_count;
    return got[0] == want.v[0] && got[1] == want.v[1] && got[2] == want.v[2];
}

// Expected restriction-only policy, computed here independently of the seam call.
uint64_t restricted(uint64_t actual, uint64_t ceiling) {
    if (ceiling == 0) return actual;
    if (actual == 0) return ceiling;
    return ceiling < actual ? ceiling : actual;
}

// The override may only lower the actual device limits. Zero adds no
// restriction; an above-real ceiling is clamped; a below-real ceiling refuses
// before the driver without any invalid native dispatch.
void fake_limit_restriction_arm(const hypercine::vulkan::DeviceInfo& info) {
    using hypercine::vulkan::detail::force_next_dispatch_axis_limits;
    const AxisLimits real = actual_axis_limits(info);

    {
        force_next_dispatch_axis_limits(0, 0, 0);
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("zero override has a device", false, vk.info().notes.c_str());
        } else {
            check_hardware_session("zero override reopened session is hardware", vk);
            check("zero override keeps actual X/Y/Z limits", axes_equal(vk, real));
            Request r = make_request();
            bool ok = true;
            std::string why;
            try {
                run(vk, r);
            } catch (const std::exception& e) {
                ok = false;
                why = e.what();
            }
            check("zero override runs a normal request", ok, why.c_str());
            check("zero override normal request writes output", !outputs_untouched(r));
        }
    }

    {
        const auto above = [](uint64_t v) { return v == UINT64_MAX ? v : v + 1; };
        force_next_dispatch_axis_limits(above(real.v[0]), above(real.v[1]), above(real.v[2]));
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("above-real override has a device", false, vk.info().notes.c_str());
        } else {
            check_hardware_session("above-real override reopened session is hardware", vk);
            check("above-real override clamps X to actual",
                  vk.info().max_compute_work_group_count[0] == real.v[0]);
            check("above-real override clamps Y to actual",
                  vk.info().max_compute_work_group_count[1] == real.v[1]);
            check("above-real override clamps Z to actual",
                  vk.info().max_compute_work_group_count[2] == real.v[2]);
            Request r = make_request();
            bool ok = true;
            std::string why;
            try {
                run(vk, r);
            } catch (const std::exception& e) {
                ok = false;
                why = e.what();
            }
            check("above-real override runs normal request", ok, why.c_str());
        }
    }

    {
        force_next_dispatch_axis_limits(0, 1, 0);
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("mixed override has a device", false, vk.info().notes.c_str());
        } else {
            check_hardware_session("mixed override reopened session is hardware", vk);
            check("mixed override keeps X actual",
                  vk.info().max_compute_work_group_count[0] == real.v[0]);
            check("mixed override lowers Y to 1",
                  vk.info().max_compute_work_group_count[1] == restricted(real.v[1], 1));
            check("mixed override keeps Z actual",
                  vk.info().max_compute_work_group_count[2] == real.v[2]);
            Request r = make_request(); // 8x2x1 groups: Y is refused at 1
            const auto base = counters();
            bool threw = false;
            std::string why;
            try {
                run(vk, r);
            } catch (const std::exception& e) {
                threw = true;
                why = e.what();
            }
            const auto after = counters();
            check("mixed override refuses restricted Y",
                  threw && why.find("exceeds-max-compute-work-group-count-y") != std::string::npos,
                  why.c_str());
            check("mixed override refusal allocates nothing",
                  after.created == base.created && after.destroyed == base.destroyed,
                  balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
            check("mixed override refusal writes no output", outputs_untouched(r));

            // The refusal is non-fatal: the same session still runs a request
            // whose Y group count (1) fits the lowered ceiling.
            Request fit = make_request(64, 8);
            bool fit_ok = true;
            std::string fit_why;
            try {
                run(vk, fit);
            } catch (const std::exception& e) {
                fit_ok = false;
                fit_why = e.what();
            }
            check("mixed override retry fitting request in same session", fit_ok, fit_why.c_str());
            check("mixed override retry writes output", !outputs_untouched(fit));
        }
    }

    // Retry after reset: a fresh unforced session sees the real axis limits and
    // accepts the same 64x16 request that the lowered Y ceiling refused.
    {
        VulkanFrontend restored;
        if (!restored.info().available) {
            check("reset retry has a device", false, restored.info().notes.c_str());
        } else {
            check_hardware_session("reset retry reopened session is hardware", restored);
            check("reset retry sees actual axis limits", axes_equal(restored, real));
            Request r = make_request();
            bool ok = true;
            std::string why;
            try {
                run(restored, r);
            } catch (const std::exception& e) {
                ok = false;
                why = e.what();
            }
            check("reset retry accepts the previously refused request", ok, why.c_str());
            check("reset retry writes output", !outputs_untouched(r));
        }
    }

    {
        const AxisLimits ceiling{{restricted(real.v[0], 2), restricted(real.v[1], 3),
                                  restricted(real.v[2], 1)}};
        force_next_dispatch_axis_limits(2, 3, 1);
        VulkanFrontend first;
        VulkanFrontend second;
        if (!first.info().available || !second.info().available) {
            check("one-shot override has two devices", false,
                  first.info().available ? second.info().notes.c_str() : first.info().notes.c_str());
        } else {
            check_hardware_session("one-shot first reopened session is hardware", first);
            check_hardware_session("one-shot second reopened session is hardware", second);
            check("one-shot first session sees ceiling", axes_equal(first, ceiling));
            check("one-shot second session sees actual", axes_equal(second, real));
        }
    }
}

// The one-shot tuple is thread-local: two workers arm distinct tuples before
// either consumes one; the main thread constructs while both are pending and
// must still see the real limits. Each worker then consumes only its own tuple.
// The frontend lifetime is serialized in this test: every VulkanFrontend
// constructor calls open_instance, which writes the same six global g_api
// function pointers, so concurrent frontends would race on those globals.
void thread_axis_limit_contract(const hypercine::vulkan::DeviceInfo& info) {
    using hypercine::vulkan::detail::force_next_dispatch_axis_limits;
    const AxisLimits real = actual_axis_limits(info);
    const uint64_t tuples[2][3] = {{2, 3, 1}, {3, 2, 1}};
    AxisLimits expected[2];
    for (int t = 0; t < 2; ++t) {
        expected[t] = AxisLimits{{restricted(real.v[0], tuples[t][0]),
                                  restricted(real.v[1], tuples[t][1]),
                                  restricted(real.v[2], tuples[t][2])}};
    }
    std::atomic<int> forced{0};
    std::atomic<int> release{0};
    std::atomic<int> failures{0};
    std::mutex lifetime_mutex;
    bool available[2] = {false, false};
    std::string notes[2];
    std::vector<std::thread> threads;
    for (int t = 0; t < 2; ++t) {
        threads.emplace_back([&, t] {
            force_next_dispatch_axis_limits(tuples[t][0], tuples[t][1], tuples[t][2]);
            forced.fetch_add(1);
            while (release.load() == 0) std::this_thread::yield();
            std::lock_guard<std::mutex> lock(lifetime_mutex);
            {
                VulkanFrontend vk;
                available[t] = vk.info().available;
                if (!available[t]) {
                    notes[t] = vk.info().notes;
                    failures.fetch_add(1);
                    return;
                }
                if (g_gpu_required &&
                    (!vk.is_hardware_gpu() || vk.info().software_device)) {
                    notes[t] = "reopened worker session is not hardware";
                    failures.fetch_add(1);
                    return;
                }
                if (!axes_equal(vk, expected[t])) failures.fetch_add(1);
            }
        });
    }
    while (forced.load() != 2) std::this_thread::yield();
    bool main_ok = true;
    std::string main_why;
    {
        std::lock_guard<std::mutex> lock(lifetime_mutex);
        VulkanFrontend vk;
        if (!vk.info().available) {
            main_ok = false;
            main_why = vk.info().notes;
        } else {
            if (g_gpu_required && (!vk.is_hardware_gpu() || vk.info().software_device)) {
                main_ok = false;
                main_why = "reopened main session is not hardware";
            } else if (!axes_equal(vk, real)) {
                main_ok = false;
                main_why = "limits changed while tuples were pending";
            }
        }
    }
    check("thread force leaves main at actual limits", main_ok, main_why.c_str());
    release.store(1);
    for (auto& thread : threads) thread.join();
    check("worker 0 consumes own tuple", available[0] && failures.load() == 0, notes[0].c_str());
    check("worker 1 consumes own tuple", available[1] && failures.load() == 0, notes[1].c_str());
}

// One stage: install the fault, run, verify the three properties.
//
// `expect_recovery` covers the one stage where a single failure is not fatal by
// design: a wait that reports failure is retried once, and if the retry succeeds
// the request must still produce correct output rather than abort.
void sweep_stage(VulkanFrontend& vk, Stage stage, bool expect_recovery = false) {
    const char* name = hypercine::vulkan::detail::stage_name(stage);
    Request r = make_request();

    const auto base = counters();
    hypercine::vulkan::detail::fail_next(stage);

    bool threw = false;
    try {
        run(vk, r);
    } catch (const std::exception& e) {
        threw = true;
        (void)e;
    }
    const auto after = counters();

    char label[128];
    std::snprintf(label, sizeof(label), expect_recovery ? "%s recovered" : "%s throws", name);
    check(label, threw == !expect_recovery);

    std::snprintf(label, sizeof(label), expect_recovery ? "%s wrote output" : "%s writes no output", name);
    check(label, outputs_untouched(r) != expect_recovery);

    // The fault must actually have fired: a stage name that no longer exists in
    // the path would otherwise look like a clean pass.
    std::snprintf(label, sizeof(label), "%s fault fired", name);
    check(label, after.faults == base.faults + 1);

    // Every object created by the failed request must be gone again.
    const uint64_t created_delta = after.created - base.created;
    const uint64_t destroyed_delta = after.destroyed - base.destroyed;
    std::snprintf(label, sizeof(label), "%s releases every object", name);
    check(label, created_delta == destroyed_delta,
          balance_text(created_delta, destroyed_delta).c_str());
}


// One confirmed device loss: the driver's answer at `where` is
// VK_ERROR_DEVICE_LOST (-4). The request must throw, write nothing, and leave
// the session unusable; the following request must be refused before any driver
// object is created. Everything the failed request had already created is
// invalidated with the device and must be accounted as lost, not disposed.
void device_lost_arm(Stage where, const char* name) {
    const auto base = counters();
    char label[160];
    uint64_t idle_waits_before_teardown = 0;
    bool has_timestamp_pool;
    {
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("device-loss arm has a device", false, vk.info().notes.c_str());
            return;
        }
        has_timestamp_pool = opened_timestamp_pool(base, name);

        Request r = make_request();
        hypercine::vulkan::detail::fail_next_result(where, -4 /* VK_ERROR_DEVICE_LOST */);
        bool threw = false;
        std::string why;
        try {
            run(vk, r);
        } catch (const std::exception& e) {
            threw = true;
            why = e.what();
        }
        std::snprintf(label, sizeof(label), "%s: first request throws", name);
        check(label, threw, why.c_str());
        std::snprintf(label, sizeof(label), "%s: first request writes no output", name);
        check(label, outputs_untouched(r));
        std::snprintf(label, sizeof(label), "%s: first refusal names device loss", name);
        check(label, why.find("VK_ERROR_DEVICE_LOST") != std::string::npos, why.c_str());

        // The session is now lost. This request must be rejected by the entry
        // guard itself: no allocation, no output, and the same named reason.
        Request r2 = make_request();
        const auto before_second = counters();
        bool threw2 = false;
        std::string why2;
        try {
            run(vk, r2);
        } catch (const std::exception& e) {
            threw2 = true;
            why2 = e.what();
        }
        const auto after_second = counters();
        idle_waits_before_teardown = after_second.idle_waits;
        std::snprintf(label, sizeof(label), "%s: lost session refuses a second request", name);
        check(label, threw2, why2.c_str());
        std::snprintf(label, sizeof(label), "%s: refusal precedes any driver object", name);
        check(label,
              after_second.created == before_second.created &&
                  after_second.destroyed == before_second.destroyed,
              balance_text(after_second.created - before_second.created,
                           after_second.destroyed - before_second.destroyed).c_str());
        std::snprintf(label, sizeof(label), "%s: second refusal names device loss", name);
        check(label, why2.find("VK_ERROR_DEVICE_LOST") != std::string::npos, why2.c_str());
        std::snprintf(label, sizeof(label), "%s: second request writes no output", name);
        check(label, outputs_untouched(r2));
    }

    const auto after = counters();
    std::snprintf(label, sizeof(label), "%s: teardown observes the queue idle once", name);
    check(label, after.idle_waits == idle_waits_before_teardown + 1,
          ("idle_waits=" + std::to_string(after.idle_waits - idle_waits_before_teardown)).c_str());
    const uint64_t created = after.created - base.created;
    const uint64_t destroyed = after.destroyed - base.destroyed;
    const uint64_t lost = after.lost - base.lost;
    const uint64_t abandoned = after.abandoned - base.abandoned;
    std::snprintf(label, sizeof(label), "%s: teardown accounts for every object", name);
    check(label, created == destroyed + lost + abandoned,
          ("created=" + std::to_string(created) + " destroyed=" + std::to_string(destroyed) +
           " lost=" + std::to_string(lost) + " abandoned=" + std::to_string(abandoned))
              .c_str());
    // The total includes the discovery instance disposed during construction
    // as well as every session/dispatch object, including the pool if opened.
    const uint64_t expected =
        kSessionAndDispatchCreatesWithoutTimestampPool + (has_timestamp_pool ? 1u : 0u);
    std::snprintf(label, sizeof(label), "%s: exact disposal count", name);
    check(label, destroyed == expected && lost == 0 && abandoned == 0,
          ("destroyed=" + std::to_string(destroyed) + " expected=" + std::to_string(expected) +
           " lost=" + std::to_string(lost) + " abandoned=" + std::to_string(abandoned)).c_str());

    // The injected loss is a property of this session, not of the process: a
    // freshly constructed frontend must still do real work afterwards.
    {
        VulkanFrontend fresh;
        Request r = make_request();
        bool ok = true;
        std::string why;
        try {
            run(fresh, r);
        } catch (const std::exception& e) {
            ok = false;
            why = e.what();
        }
        std::snprintf(label, sizeof(label), "%s: a fresh session still works", name);
        check(label, ok, why.c_str());
    }
}

// A non-loss first wait failure followed by VK_ERROR_DEVICE_LOST on the retry.
// The strongest observation must decide: the session is lost (not quarantined),
// the next request is refused before any driver object, and teardown performs
// the explicit ordered cleanup.
void second_wait_loss_arm() {
    const auto base = counters();
    bool has_timestamp_pool;
    {
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("second-wait-loss arm has a device", false, vk.info().notes.c_str());
            return;
        }
        has_timestamp_pool = opened_timestamp_pool(base, "second-wait-loss");
        Request r = make_request();
        hypercine::vulkan::detail::fail_next_result(Stage::QueueWaitIdle, -1 /* non-loss */);
        hypercine::vulkan::detail::fail_retry_result(Stage::QueueWaitIdle, -4 /* DEVICE_LOST */);
        bool threw = false;
        std::string why;
        try {
            run(vk, r);
        } catch (const std::exception& e) {
            threw = true;
            why = e.what();
        }
        check("second-wait-loss: first request throws", threw, why.c_str());
        check("second-wait-loss: first request writes no output", outputs_untouched(r));
        check("second-wait-loss: refusal names device loss",
              why.find("VK_ERROR_DEVICE_LOST") != std::string::npos, why.c_str());
        const auto after_first = counters();
        check("second-wait-loss: both wait faults fired",
              after_first.faults - base.faults == 2,
              ("faults=" + std::to_string(after_first.faults - base.faults)).c_str());

        Request r2 = make_request();
        const auto before_second = counters();
        bool threw2 = false;
        std::string why2;
        try {
            run(vk, r2);
        } catch (const std::exception& e) {
            threw2 = true;
            why2 = e.what();
        }
        const auto after_second = counters();
        check("second-wait-loss: lost session refuses a second request", threw2, why2.c_str());
        check("second-wait-loss: second refusal names device loss",
              why2.find("VK_ERROR_DEVICE_LOST") != std::string::npos, why2.c_str());
        check("second-wait-loss: refusal precedes any driver object",
              after_second.created == before_second.created &&
                  after_second.destroyed == before_second.destroyed,
              balance_text(after_second.created - before_second.created,
                           after_second.destroyed - before_second.destroyed).c_str());
        check("second-wait-loss: second request writes no output", outputs_untouched(r2));
    }
    const auto after = counters();
    const uint64_t created = after.created - base.created;
    const uint64_t destroyed = after.destroyed - base.destroyed;
    const uint64_t lost = after.lost - base.lost;
    const uint64_t abandoned = after.abandoned - base.abandoned;
    // Keep the exact teardown expectation, excluding only the optional pool
    // when construction did not create one.
    const uint64_t expected =
        kSessionAndDispatchCreatesWithoutTimestampPool + (has_timestamp_pool ? 1u : 0u);
    check("second-wait-loss: teardown accounts for every object",
          created == destroyed + lost + abandoned && created == expected && destroyed == expected &&
              lost == 0 && abandoned == 0,
          ("created=" + std::to_string(created) + " destroyed=" + std::to_string(destroyed) +
           " expected=" + std::to_string(expected) + " lost=" + std::to_string(lost) +
           " abandoned=" + std::to_string(abandoned))
              .c_str());
}

// Each arm first produces readable output in two resident sessions sharing
// one frontend. Inject into the selected submission, then require both sessions
// (and the ordinary P1 path on that frontend) to reject work before any driver
// calls. A separately opened frontend must continue to work.
void resident_loss_arm(const char* label, Stage stage, bool retry, bool seed) {
    using hypercine::vulkan::InputDomain;
    using hypercine::vulkan::ResidentConfig;
    using hypercine::vulkan::detail::fail_next_result;
    using hypercine::vulkan::detail::fail_retry_result;
    constexpr int32_t kDeviceLost = -4;
    constexpr int32_t kOutOfHostMemory = -1;
    const auto base = counters();
    const int failures_before = g_failures;
    const auto verify = [&](const char* description, bool ok, const char* detail = nullptr) {
        const std::string name = std::string(label) + ": " + description;
        check(name.c_str(), ok, detail);
    };
    const auto refused_as_lost = [&](const char* description, auto&& operation) {
        try {
            operation();
            verify(description, false, "operation succeeded");
        } catch (const std::exception& e) {
            verify(description, std::strstr(e.what(), "VK_ERROR_DEVICE_LOST") != nullptr, e.what());
        }
    };
    {
        auto owner = std::make_unique<VulkanFrontend>();
        VulkanFrontend independent;
        if (!owner->info().available || !independent.info().available) {
            verify("both frontends open", false);
            return;
        }
        ResidentConfig cfg{};
        cfg.width = 128;
        cfg.height = 24;
        cfg.frames = 1;
        cfg.download_color = cfg.download_bands = true;
        cfg.input = seed ? InputDomain::DeviceResident : InputDomain::HostUploaded;
        auto batch = owner->CreateResidentSession(cfg);
        auto sibling = owner->CreateResidentSession(cfg);
        std::vector<uint8_t> bgra(cfg.width * cfg.height * 4, 0x40);
        const auto upload = [&](auto& resident) {
            resident.UploadColorFrame(0, bgra.data(), bgra.size(), cfg.width * 4);
        };
        const auto download_color = [&](auto& resident, Request& r) {
            resident.DownloadColor(0, r.y.data(), cfg.width, r.cr.data(), r.cb.data(), cfg.width / 2);
        };
        for (auto* resident : {batch.get(), sibling.get()}) {
            upload(*resident);
            if (seed) resident->SeedResidentInput();
            resident->RunBatch();
            Request r;
            r.y.assign(cfg.width * cfg.height, kSentinel);
            r.cr.assign(cfg.width * cfg.height / 2, kSentinel);
            r.cb = r.cr;
            download_color(*resident, r);
            verify("warmup produces readable data", !outputs_untouched(r));
            const auto stats = resident->stats();
            verify("warmup completes four dispatches in one batch submit/wait",
                   stats.dispatches == 4 && stats.submits == (seed ? 2u : 1u) &&
                   stats.queue_waits == stats.submits);
        }
        auto control = make_request();
        run(independent, control);
        const auto before_fault = counters();
        const auto before_batch = batch->stats();
        const auto completed_before = owner->completed_dispatches();
        verify("owner records both successful batches", completed_before == 8);
        fail_next_result(stage, retry ? kOutOfHostMemory : kDeviceLost);
        if (retry) fail_retry_result(stage, kDeviceLost);
        refused_as_lost("injected driver loss propagates", [&] {
            if (seed) batch->SeedResidentInput();
            else batch->RunBatch();
        });
        const auto after_fault = counters();
        verify("exact fault(s) fired", after_fault.faults == before_fault.faults + (retry ? 2 : 1));
        verify("one command retained; no premature driver frees or real waits",
               after_fault.created == before_fault.created + 1 &&
               after_fault.destroyed == before_fault.destroyed &&
               after_fault.idle_waits == before_fault.idle_waits);
        verify("failed operation publishes no completion",
               owner->completed_dispatches() == completed_before &&
               batch->stats().queue_waits == before_batch.queue_waits &&
               batch->stats().submits == before_batch.submits + (stage == Stage::QueueWaitIdle ? 1 : 0));

        for (auto* resident : {batch.get(), sibling.get()}) {
            const auto stats = resident->stats();
            Request r;
            r.y.assign(cfg.width * cfg.height, kSentinel);
            r.cr.assign(cfg.width * cfg.height / 2, kSentinel);
            r.cb = r.cr;
            std::vector<int16_t> band(cfg.width * cfg.height / 4, kSentinel);
            refused_as_lost("refuses stale color", [&] { download_color(*resident, r); });
            refused_as_lost("refuses stale bands", [&] {
                resident->DownloadBands(0, band.data(), band.data(), band.data(), band.data(), cfg.width / 2);
            });
            refused_as_lost("refuses later batch", [&] { resident->RunBatch(); });
            refused_as_lost("refuses later staging upload", [&] { upload(*resident); });
            refused_as_lost("refuses later seed", [&] { resident->SeedResidentInput(); });
            verify("refusals leave outputs and counters untouched",
                   outputs_untouched(r) &&
                   std::all_of(band.begin(), band.end(), [](int16_t v) { return v == kSentinel; }) &&
                   resident->stats().dispatches == stats.dispatches &&
                   resident->stats().host_copy_calls == stats.host_copy_calls);
        }
        refused_as_lost("refuses new resident session", [&] { owner->CreateResidentSession(cfg); });
        auto ordinary = make_request();
        refused_as_lost("ordinary dispatch shares the sticky loss", [&] { run(*owner, ordinary); });
        verify("ordinary refusal leaves output untouched", outputs_untouched(ordinary));
        const auto after_refusals = counters();
        verify("refusals precede any driver allocation, free or wait",
               after_refusals.created == after_fault.created && after_refusals.destroyed == after_fault.destroyed &&
               after_refusals.faults == after_fault.faults && after_refusals.idle_waits == after_fault.idle_waits);
        verify("no further completed dispatch", owner->completed_dispatches() == completed_before);

        batch.reset();
        const auto before_teardown = counters();
        verify("child teardown leaves all pending resources in owner's ledger",
               before_teardown.destroyed == after_fault.destroyed);
        owner.reset(); // sibling survives the frontend object, not its device
        const auto after_teardown = counters();
        verify("owner observes idleness once and cleans retained resources",
               after_teardown.idle_waits == before_teardown.idle_waits + 1 &&
               after_teardown.destroyed > before_teardown.destroyed);
        try {
            sibling->RunBatch();
            verify("orphaned resident refuses work", false);
        } catch (const std::runtime_error& e) {
            verify("orphaned resident refuses work", std::strstr(e.what(), "frontend was destroyed"), e.what());
        }
        sibling.reset();
        verify("orphan destruction does not call the driver again",
               counters().destroyed == after_teardown.destroyed);
        auto after_loss = make_request();
        run(independent, after_loss);
        verify("other frontend still returns the same output",
               independent.completed_dispatches() == 2 && !outputs_untouched(after_loss) &&
               after_loss.y == control.y &&
               after_loss.cr == control.cr && after_loss.cb == control.cb);
    }
    const auto after = counters();
    const uint64_t created = after.created - base.created;
    const uint64_t destroyed = after.destroyed - base.destroyed;
    const uint64_t lost = after.lost - base.lost;
    const uint64_t abandoned = after.abandoned - base.abandoned;
    verify("all resources destroyed, none lost or abandoned",
           created == destroyed && lost == 0 && abandoned == 0);
    std::printf("%s: %s faults=%llu created=%llu destroyed=%llu lost=%llu abandoned=%llu\n",
                label, g_failures == failures_before ? "PASS" : "FAIL",
                static_cast<unsigned long long>(after.faults - base.faults),
                static_cast<unsigned long long>(created), static_cast<unsigned long long>(destroyed),
                static_cast<unsigned long long>(lost), static_cast<unsigned long long>(abandoned));
}

// A failed ledger reservation during construction must create no device child
// and release the already created probe instance through the instance guard.
void reserve_failure_arm() {
    const auto base = counters();
    {
        hypercine::vulkan::detail::fail_next(Stage::ReserveLedger);
        VulkanFrontend vk;
        check("reserve failure: frontend is unavailable", !vk.info().available);
        check("reserve failure: refusal names capacity",
              vk.info().notes.find("capacity") != std::string::npos, vk.info().notes.c_str());
    }
    const auto after = counters();
    const uint64_t created = after.created - base.created;
    const uint64_t destroyed = after.destroyed - base.destroyed;
    const uint64_t lost = after.lost - base.lost;
    const uint64_t abandoned = after.abandoned - base.abandoned;
    check("reserve failure: probe instances are released and nothing is retained",
          created == 2 && destroyed == 2 && lost == 0 && abandoned == 0 &&
              after.faults == base.faults + 1,
          ("created=" + std::to_string(created) + " destroyed=" + std::to_string(destroyed) +
           " lost=" + std::to_string(lost) + " abandoned=" + std::to_string(abandoned) +
           " faults=" + std::to_string(after.faults - base.faults))
              .c_str());
}

// A failed submission or completion wait must not leave the previous dispatch's
// GPU time readable as if it belonged to the failed request. If the opened
// session supports timestamps, seed a positive value, then require the fault
// to invalidate it. An untimed session still runs all non-timestamp checks.
void timestamp_invalidation_case(Stage stage, const char* name, bool timestamp_required) {
    const auto base = counters();
    const bool wait_case = stage == Stage::QueueWaitIdle;
    const uint64_t expected_faults = wait_case ? 2u : 1u;
    char label[200];
    {
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("timestamp-invalidation arm has a device", false, vk.info().notes.c_str());
            return;
        }
        const bool has_timestamp_pool = opened_timestamp_pool(base, name);
        const bool check_timestamp = has_timestamp_pool || timestamp_required;
        if (!check_timestamp) {
            std::printf("SKIP timestamp-only (%s): compute queue family %u has no usable "
                        "timestamp query pool\n", name, vk.info().compute_queue_family);
        }
        Request seed = make_request();
        bool seeded = true;
        std::string why;
        try {
            run(vk, seed);
        } catch (const std::exception& e) {
            seeded = false;
            why = e.what();
        }
        const std::string seed_name = std::string(name) + ": seed dispatch succeeds";
        check(seed_name.c_str(), seeded, why.c_str());
        if (check_timestamp) {
            const double before = vk.last_dispatch_gpu_ns();
            std::snprintf(label, sizeof(label), "queue family=%u timestamp pool=%s seed ns=%.6f",
                          vk.info().compute_queue_family, has_timestamp_pool ? "yes" : "no", before);
            const std::string seed_ts_name =
                std::string(name) + ": seed yields a positive GPU timestamp";
            check(seed_ts_name.c_str(), has_timestamp_pool && before > 0.0, label);
        }

        Request failed = make_request();
        if (wait_case) {
            // A single wait failure is retried by design; fail both the wait
            // and its retry (non-loss) so the wait path itself throws.
            hypercine::vulkan::detail::fail_next_result(Stage::QueueWaitIdle, -1);
            hypercine::vulkan::detail::fail_retry_result(Stage::QueueWaitIdle, -1);
        } else {
            hypercine::vulkan::detail::fail_next(stage);
        }
        bool threw = false;
        std::string failed_why;
        try {
            run(vk, failed);
        } catch (const std::exception& e) {
            threw = true;
            failed_why = e.what();
        }
        const std::string throws_name = std::string(name) + ": failed request throws";
        check(throws_name.c_str(), threw, failed_why.c_str());
        const std::string output_name =
            std::string(name) + ": failed request writes no output";
        check(output_name.c_str(), outputs_untouched(failed));

        if (check_timestamp) {
            const double after = vk.last_dispatch_gpu_ns();
            std::snprintf(label, sizeof(label), "after=%.6f", after);
            const std::string clear_name =
                std::string(name) + ": failed request clears last GPU time";
            check(clear_name.c_str(), after == -1.0, label);
        }
    }
    const auto after = counters();
    const uint64_t created = after.created - base.created;
    const uint64_t destroyed = after.destroyed - base.destroyed;
    const uint64_t lost = after.lost - base.lost;
    const uint64_t abandoned = after.abandoned - base.abandoned;
    // A double non-loss wait failure is quarantined until teardown's real idle
    // observation re-establishes completion, so both paths release normally.
    const bool accounted =
        created == destroyed + lost + abandoned && lost == 0 && abandoned == 0;
    const std::string balance_name = std::string(name) + ": teardown balances";
    check(balance_name.c_str(), accounted,
          ("created=" + std::to_string(created) + " destroyed=" + std::to_string(destroyed) +
           " lost=" + std::to_string(lost) + " abandoned=" + std::to_string(abandoned))
              .c_str());
    const std::string fault_name = std::string(name) + ": fault(s) fired";
    check(fault_name.c_str(), after.faults == base.faults + expected_faults,
          ("faults=" + std::to_string(after.faults - base.faults) +
           " expected=" + std::to_string(expected_faults))
              .c_str());
}

void timestamp_invalidation_arm(bool timestamp_required) {
    timestamp_invalidation_case(Stage::QueueSubmit,
                                "timestamp-invalidation submit", timestamp_required);
    timestamp_invalidation_case(Stage::QueueWaitIdle,
                                "timestamp-invalidation wait", timestamp_required);
}

} // namespace

int main(int argc, char** argv) {
    bool gpu_required = false;
    bool timestamp_required = false;
    for (int i = 1; i < argc; ++i) {
        if (!gpu_required && std::strcmp(argv[i], "--gpu-required") == 0) {
            gpu_required = true;
        } else if (!timestamp_required && std::strcmp(argv[i], "--timestamp-required") == 0) {
            timestamp_required = true;
        } else {
            std::printf("usage: test_vulkan_resource_faults [--gpu-required] [--timestamp-required]\n");
            return 1;
        }
    }
    g_gpu_required = gpu_required;
    const bool device_required = gpu_required || timestamp_required;
    const auto info = hypercine::vulkan::DiscoverDevice();
    if (!info.available) {
        std::printf("%s (no Vulkan device: %s)\n",
                    device_required ? "FAIL" : "SKIP", info.notes.c_str());
        return device_required ? 1 : 77;
    }
    std::printf("device: %s (%s, software=%d)\n", info.device_name.c_str(),
                hypercine::vulkan::DeviceTypeName(info.device_type),
                info.software_device ? 1 : 0);
    std::printf("device axis limits: maxComputeWorkGroupCount=%llu,%llu,%llu\n",
                static_cast<unsigned long long>(info.max_compute_work_group_count[0]),
                static_cast<unsigned long long>(info.max_compute_work_group_count[1]),
                static_cast<unsigned long long>(info.max_compute_work_group_count[2]));
    check("discover reports non-zero X/Y/Z axis limits",
          info.max_compute_work_group_count[0] != 0 &&
              info.max_compute_work_group_count[1] != 0 &&
              info.max_compute_work_group_count[2] != 0);
    VulkanFrontend vk;
    if (!vk.info().available) {
        std::printf("%s (frontend unavailable: %s)\n",
                    device_required ? "FAIL" : "SKIP",
                    vk.info().notes.c_str());
        return device_required ? 1 : 77;
    }
    std::printf("session: %s (vendor=0x%04x device=0x%04x type=%s, software=%d, hardware=%d, "
                "device_local_memory=%d)\n",
                vk.info().device_name.c_str(), vk.info().vendor_id, vk.info().device_id,
                hypercine::vulkan::DeviceTypeName(vk.info().device_type),
                vk.info().software_device ? 1 : 0, vk.is_hardware_gpu() ? 1 : 0,
                vk.info().device_local_memory ? 1 : 0);
    check("opened session reports the discovered physical device",
          !vk.info().device_name.empty() && vk.info().device_name == info.device_name &&
              vk.info().vendor_id == info.vendor_id && vk.info().device_id == info.device_id);
    if (gpu_required) {
        check("opened session is a discrete or integrated GPU",
              vk.is_hardware_gpu() && !vk.info().software_device &&
                  (vk.info().device_type == 1u || vk.info().device_type == 2u),
              (std::string("opened ") + vk.info().device_name + " type=" +
               hypercine::vulkan::DeviceTypeName(vk.info().device_type) + " software=" +
               (vk.info().software_device ? "1" : "0"))
                  .c_str());
        check("opened session reports device-local memory", vk.info().device_local_memory);
        if (!vk.is_hardware_gpu() || vk.info().software_device ||
            vk.info().device_type < 1u || vk.info().device_type > 2u) {
            std::printf("GPU REQUIRED: FAIL (opened session is not a discrete or integrated GPU)\n");
            return 1;
        }
    }
    check("frontend reports the same X/Y/Z axis limits",
          vk.info().max_compute_work_group_count[0] == info.max_compute_work_group_count[0] &&
              vk.info().max_compute_work_group_count[1] == info.max_compute_work_group_count[1] &&
              vk.info().max_compute_work_group_count[2] == info.max_compute_work_group_count[2]);

    // Positive control first: the same request must succeed with no fault, and
    // must leave the counters balanced.
    {
        Request r = make_request();
        const auto base = counters();
        bool ok = true;
        std::string why;
        try {
            run(vk, r);
        } catch (const std::exception& e) {
            ok = false;
            why = e.what();
        }
        const auto after = counters();
        check("positive control succeeds", ok, why.c_str());
        check("positive control writes output", !outputs_untouched(r));
        check("positive control balances",
              after.created - base.created == after.destroyed - base.destroyed,
              balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
    }

    // Failed submit and double non-loss wait invalidate the last GPU time.
    timestamp_invalidation_arm(timestamp_required);

    // A rejected request must not reach the driver at all.
    {
        Request r = make_request();
        r.c_stride = 1; // short chroma stride
        const auto base = counters();
        bool threw = false;
        try {
            run(vk, r);
        } catch (const std::exception&) {
            threw = true;
        }
        const auto after = counters();
        check("rejected request throws", threw);
        check("rejected request allocates nothing",
              after.created == base.created && after.destroyed == base.destroyed,
              balance_text(after.created - base.created, after.destroyed - base.destroyed).c_str());
        check("rejected request writes no output", outputs_untouched(r));
    }

    // Fake per-axis limits: exact-at-limit and one-beyond X/Y for color and
    // both wavelets, with no allocation, dispatch or output write on refusal.
    fake_limit_color_arm();
    fake_limit_wavelet_success();
    fake_limit_wavelet_refusal("fake-limit wavelet h X=1 refuses X=2", true,
                               1, 2, 1, "exceeds-max-compute-work-group-count-x");
    fake_limit_wavelet_refusal("fake-limit wavelet h Y=1 refuses Y=2", true,
                               2, 1, 1, "exceeds-max-compute-work-group-count-y");
    fake_limit_wavelet_refusal("fake-limit wavelet v X=1 refuses X=2", false,
                               1, 2, 1, "exceeds-max-compute-work-group-count-x");
    fake_limit_wavelet_refusal("fake-limit wavelet v Y=1 refuses Y=2", false,
                               2, 1, 1, "exceeds-max-compute-work-group-count-y");
    fake_limit_restriction_arm(info);
    thread_axis_limit_contract(info);

    // Every stage that can fail inside one conversion.
    const Stage stages[] = {
        Stage::CreateBuffer,
        Stage::AllocateMemory,
        Stage::BindBufferMemory,
        Stage::MapMemory,
        Stage::CreateShaderModule,
        Stage::CreateDescriptorSetLayout,
        Stage::CreatePipelineLayout,
        Stage::CreateComputePipelines,
        Stage::AllocateDescriptorSets,
        Stage::AllocateCommandBuffers,
        Stage::BeginCommandBuffer,
        Stage::EndCommandBuffer,
        Stage::QueueSubmit,
        Stage::QueueWaitIdle,
    };
    for (Stage s : stages) sweep_stage(vk, s, s == Stage::QueueWaitIdle);

    // A confirmed device loss is terminal, at submit and at wait alike.
    device_lost_arm(Stage::QueueSubmit, "device-lost-at-submit");
    device_lost_arm(Stage::QueueWaitIdle, "device-lost-at-wait");
    second_wait_loss_arm();
    reserve_failure_arm();
    try {
        resident_loss_arm("resident-loss-at-submit", Stage::QueueSubmit, false, false);
        resident_loss_arm("resident-loss-at-wait", Stage::QueueWaitIdle, false, false);
        resident_loss_arm("resident-loss-at-retry", Stage::QueueWaitIdle, true, false);
        resident_loss_arm("resident-seed-loss-at-wait", Stage::QueueWaitIdle, false, true);
    } catch (const std::exception& e) {
        check("unexpected resident fault test exception", false, e.what());
    }

    // After everything has been released, tearing the session down must not
    // leave an object behind either.
    {
        const auto before = counters();
        {
            VulkanFrontend scoped;
            Request r = make_request();
            if (scoped.info().available) run(scoped, r);
        }
        const auto after = counters();
        check("session teardown balances",
              after.created - before.created == after.destroyed - before.destroyed,
              balance_text(after.created - before.created, after.destroyed - before.destroyed).c_str());
    }

    std::printf("fault cases: %d, failures: %d\n", g_cases, g_failures);
    if (g_failures) {
        std::printf("RESULT: FAIL\n");
        return 1;
    }
    std::printf("RESULT: PASS\n");
    return 0;
}
