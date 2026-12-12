// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Deterministic submission-ownership controls for the Vulkan P1 frontend (#419).
//
// Why a fake driver instead of the real one: the arms below end in "the wait
// failed twice and completion is unknown". Provoking that on a live device means
// really destroying, or really leaking, work that may still be executing. The
// ledger therefore takes an abstract Sink, and this binary supplies a fake that
// records the exact call order. What is under test is the policy, not the driver.
//
// Arms:
//   A  unknown completion, then idle at teardown   -> release refused during
//      unwinding, nothing destroyed, teardown retry turns it into a complete
//      child-first disposal
//   B  confirmed VK_ERROR_DEVICE_LOST at submit    -> only device+instance are
//      destroyed; children are invalid, not freed, and the session admits no
//      further release
//   C  confirmed VK_ERROR_DEVICE_LOST at wait      -> same as B
//   D  persistent unknown completion               -> nothing destroyed at all,
//      everything is accounted as retained
//   E  no disposal path (missing vkDestroyDevice)  -> explicit retention, no call
//   F  partial constructor with a working destroy  -> device then instance
//   G  release of an already released handle       -> no duplicate driver call
//   H  device loss is terminal                     -> a later "complete" cannot
//      reopen the session or make a child releasable
//
// Exit codes: 0 = PASS, 1 = failure. No skip: this needs no Vulkan loader.

#include "../src/vulkan/vulkan_lifetime.h"

#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

namespace {

using namespace hypercine::vulkan::lifetime;

int g_failures = 0;
int g_cases = 0;

void check(const char* name, bool ok, const std::string& detail = std::string()) {
    ++g_cases;
    if (ok) return;
    std::printf("FAIL %-58s %s\n", name, detail.c_str());
    ++g_failures;
}

struct Call {
    Kind kind;
    std::uint64_t handle;
};

// Records every destroy the ledger allows through, in order.
struct FakeDriver : Sink {
    std::vector<Call> calls;
    void dispose(Kind kind, std::uint64_t handle) override {
        calls.push_back({kind, handle});
    }
    int count(Kind kind) const {
        int n = 0;
        for (const auto& c : calls) if (c.kind == kind) ++n;
        return n;
    }
    int index_of(Kind kind) const {
        for (size_t i = 0; i < calls.size(); ++i) if (calls[i].kind == kind) return static_cast<int>(i);
        return -1;
    }
    bool only_kinds(Kind a, Kind b) const {
        for (const auto& c : calls) if (!(c.kind == a || c.kind == b)) return false;
        return true;
    }
    std::string order() const {
        std::string s;
        for (const auto& c : calls) {
            if (!s.empty()) s += ",";
            s += kind_name(c.kind);
        }
        return s;
    }
};

// The object set one conversion creates, in creation order: instance, device,
// both pools, the query pool, the four buffers with their memory, the pipeline
// bundle, then the per-dispatch descriptor set and command buffer.
struct Session {
    Ledger ledger;
    void build() {
        ledger.record(Kind::Instance, 1);
        ledger.record(Kind::Device, 2);
        ledger.record(Kind::CommandPool, 3);
        ledger.record(Kind::DescriptorPool, 4);
        ledger.record(Kind::QueryPool, 5);
        for (std::uint64_t i = 0; i < 4; ++i) {
            ledger.record(Kind::Buffer, 100 + i * 2);
            ledger.record(Kind::DeviceMemory, 101 + i * 2);
        }
        ledger.record(Kind::ShaderModule, 200);
        ledger.record(Kind::DescriptorSetLayout, 201);
        ledger.record(Kind::PipelineLayout, 202);
        ledger.record(Kind::Pipeline, 203);
        ledger.record(Kind::DescriptorSet, 300);
        ledger.record(Kind::CommandBuffer, 301);
    }
};

// Every child must be gone before the device, and the device before the
// instance. This is the property that a "free during unwinding" guard breaks.
bool children_before_device(const FakeDriver& d) {
    const int dev = d.index_of(Kind::Device);
    const int inst = d.index_of(Kind::Instance);
    if (dev < 0 || inst < 0 || dev > inst) return false;
    for (int i = 0; i < dev; ++i) {
        if (d.calls[static_cast<size_t>(i)].kind == Kind::Instance) return false;
    }
    return true;
}

// The release calls a caller's guards make while unwinding.
std::vector<std::pair<Kind, std::uint64_t>> unwinding_bundle() {
    return {
        {Kind::CommandBuffer, 301},
        {Kind::DescriptorSet, 300},
        {Kind::Pipeline, 203},
        {Kind::PipelineLayout, 202},
        {Kind::DescriptorSetLayout, 201},
        {Kind::ShaderModule, 200},
        {Kind::Buffer, 106}, {Kind::DeviceMemory, 107},
        {Kind::Buffer, 104}, {Kind::DeviceMemory, 105},
        {Kind::Buffer, 102}, {Kind::DeviceMemory, 103},
        {Kind::Buffer, 100}, {Kind::DeviceMemory, 101},
    };
}

} // namespace

int main() {
    // --- A: unknown completion, then idle at teardown -----------------------
    {
        Session s;
        s.build();
        FakeDriver d;
        s.ledger.settle(Completion::Unknown);

        check("A: quarantined session is not disposable", !s.ledger.disposable());
        bool any_released = false;
        for (const auto& h : unwinding_bundle()) {
            if (s.ledger.release(d, h.first, h.second)) any_released = true;
        }
        check("A: unwinding releases nothing while completion is unknown",
              !any_released && d.calls.empty(), "calls=" + d.order());
        check("A: every unwinding object is still owned",
              s.ledger.live() == 19, "live=" + std::to_string(s.ledger.live()));

        // Teardown retries the wait once and it reports idle.
        s.ledger.settle(Completion::Complete);
        const Totals t = s.ledger.drain(d);
        check("A: deferred disposal completes after idle", t.disposed == 19 && t.abandoned == 0,
              "disposed=" + std::to_string(t.disposed) + " abandoned=" + std::to_string(t.abandoned));
        check("A: children disposed before the device and instance", children_before_device(d),
              d.order());
        check("A: nothing retained", s.ledger.live() == 0);
    }

    // --- B: device lost at submit ------------------------------------------
    {
        Session s;
        s.build();
        FakeDriver d;
        s.ledger.settle(Completion::DeviceLost);

        check("B: lost session is not disposable", !s.ledger.disposable());
        bool any_released = false;
        for (const auto& h : unwinding_bundle()) {
            if (s.ledger.release(d, h.first, h.second)) any_released = true;
        }
        check("B: lost device frees no child", !any_released && d.calls.empty(), "calls=" + d.order());

        const Totals t = s.ledger.drain(d);
        check("B: only device and instance are destroyed", d.only_kinds(Kind::Device, Kind::Instance),
              d.order());
        check("B: device then instance", d.calls.size() == 2 &&
                                             d.calls[0].kind == Kind::Device &&
                                             d.calls[1].kind == Kind::Instance,
              d.order());
        check("B: children counted lost, not disposed", t.disposed == 2 && t.lost == 17,
              "disposed=" + std::to_string(t.disposed) + " lost=" + std::to_string(t.lost));
        check("B: every object accounted for", t.recorded == t.disposed + t.lost + t.abandoned);
    }

    // --- C: device lost at wait --------------------------------------------
    {
        Session s;
        s.build();
        FakeDriver d;
        s.ledger.settle(Completion::Unknown);   // first wait failed for another reason
        s.ledger.settle(Completion::DeviceLost); // retry reported DEVICE_LOST
        check("C: loss is not demoted by a later unknown",
              s.ledger.completion() == Completion::DeviceLost);
        check("C: lost session is not disposable", !s.ledger.disposable());
        const Totals t = s.ledger.drain(d);
        check("C: device and instance only", d.calls.size() == 2, d.order());
        check("C: accounting closes", t.recorded == t.disposed + t.lost + t.abandoned);
    }

    // --- D: persistent unknown completion ----------------------------------
    {
        Session s;
        s.build();
        FakeDriver d;
        s.ledger.settle(Completion::Unknown);
        const Totals t = s.ledger.drain(d);
        check("D: no driver call at all", d.calls.empty(), "calls=" + d.order());
        check("D: whole bundle retained", t.abandoned == 19 && t.disposed == 0,
              "abandoned=" + std::to_string(t.abandoned));
        check("D: nothing live and unaccounted", s.ledger.live() == 0 &&
                                                     t.recorded == t.abandoned + t.lost + t.disposed);
    }

    // --- E: no disposal path (missing vkDestroyDevice) ---------------------
    {
        Ledger l;
        FakeDriver d;
        l.record(Kind::Instance, 1);
        l.record(Kind::Device, 2);
        const Totals t = l.abandon_all();
        check("E: missing destroy entry point calls nothing", d.calls.empty(), d.order());
        check("E: device and instance explicitly retained", t.abandoned == 2 && t.disposed == 0,
              "abandoned=" + std::to_string(t.abandoned));
        check("E: release after retention is refused", !l.release(d, Kind::Device, 2));
    }

    // --- F: partial constructor with a working destroy ---------------------
    {
        Ledger l;
        FakeDriver d;
        l.record(Kind::Instance, 1);
        l.record(Kind::Device, 2);
        // create_device threw after the device existed; no children yet.
        const Totals t = l.drain(d);
        check("F: partial construction destroys device then instance",
              d.calls.size() == 2 && d.calls[0].kind == Kind::Device &&
                  d.calls[1].kind == Kind::Instance,
              d.order());
        check("F: balanced", t.disposed == 2 && t.recorded == 2);
    }

    // --- G: no duplicate release -------------------------------------------
    {
        Ledger l;
        FakeDriver d;
        l.record(Kind::Buffer, 7);
        check("G: first release disposes", l.release(d, Kind::Buffer, 7) && d.count(Kind::Buffer) == 1);
        check("G: second release is a no-op", l.release(d, Kind::Buffer, 7) && d.count(Kind::Buffer) == 1);
    }

    // --- H: device loss is terminal ----------------------------------------
    // A stale "idle" observation, or any later settle(Complete), must not reopen
    // a session whose driver already reported VK_ERROR_DEVICE_LOST. Otherwise a
    // caller could be handed back a device that no longer exists.
    {
        Session s;
        s.build();
        FakeDriver d;
        s.ledger.settle(Completion::DeviceLost);
        s.ledger.settle(Completion::Complete);
        s.ledger.settle(Completion::Unknown);
        check("H: device loss survives a later complete and unknown",
              s.ledger.completion() == Completion::DeviceLost);
        check("H: session stays closed", !s.ledger.disposable());
        bool any_released = false;
        for (const auto& h : unwinding_bundle()) {
            if (s.ledger.release(d, h.first, h.second)) any_released = true;
        }
        check("H: no child becomes releasable afterwards",
              !any_released && d.calls.empty(), "calls=" + d.order());
        const Totals t = s.ledger.drain(d);
        check("H: teardown still device then instance only",
              d.calls.size() == 2 && d.calls[0].kind == Kind::Device &&
                  d.calls[1].kind == Kind::Instance,
              d.order());
        check("H: accounting closes", t.recorded == t.disposed + t.lost + t.abandoned,
              "recorded=" + std::to_string(t.recorded) + " disposed=" + std::to_string(t.disposed) +
                  " lost=" + std::to_string(t.lost) + " abandoned=" + std::to_string(t.abandoned));
    }

    std::printf("lifetime cases: %d, failures: %d\n", g_cases, g_failures);
    if (g_failures) {
        std::printf("RESULT: FAIL\n");
        return 1;
    }
    std::printf("RESULT: PASS\n");
    return 0;
}
