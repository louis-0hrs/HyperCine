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

#include <algorithm>
#include <cstdint>
#include <memory>
#include <stdexcept>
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

    VulkanFrontend vk;
    if (!vk.info().available) {
        std::printf("SKIP (frontend unavailable: %s)\n", vk.info().notes.c_str());
        return 77;
    }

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
