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
// Exit codes: 0 = PASS, 1 = failure, 77 = no Vulkan device (skipped).

#include "hypercine/vulkan_frontend.h"
#include "../src/vulkan/vulkan_test_seam.h"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <exception>
#include <string>
#include <vector>

namespace {

using hypercine::vulkan::VulkanFrontend;
using hypercine::vulkan::detail::Stage;
using hypercine::vulkan::detail::counters;

int g_failures = 0;
int g_cases = 0;

constexpr int16_t kSentinel = 0x5A5A;

struct Request {
    std::vector<uint8_t> bgra;
    std::vector<int16_t> y, cr, cb;
    int width = 64;
    int height = 16;
    int c_stride = 32;
};

Request make_request() {
    Request r;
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

std::string balance_text(uint64_t created, uint64_t destroyed) {
    return std::string("created=") + std::to_string(created) +
           " destroyed=" + std::to_string(destroyed);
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
    {
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("device-loss arm has a device", false, vk.info().notes.c_str());
            return;
        }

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
    // Construction probes the device once (DiscoverDevice) and destroys that
    // probe instance; the lost session's teardown explicitly destroys all
    // nineteen session objects in dependency order. Twenty disposals of twenty
    // created objects is therefore the expected number, with no lost or
    // abandoned objects when every entry point is available.
    std::snprintf(label, sizeof(label), "%s: twenty disposals, nineteen session objects", name);
    check(label, destroyed == 20 && lost == 0 && abandoned == 0,
          ("destroyed=" + std::to_string(destroyed) + " lost=" + std::to_string(lost) +
           " abandoned=" + std::to_string(abandoned)).c_str());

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
    char label[160];
    {
        VulkanFrontend vk;
        if (!vk.info().available) {
            check("second-wait-loss arm has a device", false, vk.info().notes.c_str());
            return;
        }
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
    check("second-wait-loss: teardown accounts for every object",
          created == destroyed + lost + abandoned && created == 20 && destroyed == 20 &&
              lost == 0 && abandoned == 0,
          ("created=" + std::to_string(created) + " destroyed=" + std::to_string(destroyed) +
           " lost=" + std::to_string(lost) + " abandoned=" + std::to_string(abandoned))
              .c_str());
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

} // namespace

int main() {
    const auto info = hypercine::vulkan::DiscoverDevice();
    if (!info.available) {
        std::printf("SKIP (no Vulkan device: %s)\n", info.notes.c_str());
        return 77;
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
        std::printf("SKIP (frontend unavailable: %s)\n", vk.info().notes.c_str());
        return 77;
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
