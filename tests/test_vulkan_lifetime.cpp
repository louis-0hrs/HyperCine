// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Deterministic submission-ownership controls for the Vulkan P1 frontend (#419).
//
// Why a fake driver instead of the real one: the arms below end in "the wait
// failed twice and completion is unknown", or in a confirmed device loss whose
// cleanup must be ordered. Provoking that on a live device means really
// destroying, or really leaking, work that may still be executing. The ledger
// therefore takes an abstract Sink, and this binary supplies a fake that records
// the exact call order. What is under test is the policy, not the driver.
//
// Arms:
//   A  unknown completion, then idle at teardown   -> release refused during
//      unwinding, nothing destroyed, teardown retry turns it into a complete
//      child-first disposal
//   B  confirmed VK_ERROR_DEVICE_LOST at submit    -> caller release still
//      refused during unwinding; teardown performs the explicit dependency-
//      ordered child-first cleanup
//   C  confirmed VK_ERROR_DEVICE_LOST at wait      -> same as B
//   D  persistent unknown completion               -> nothing unmapped or
//      destroyed, everything accounted as retained, and abandonment is sticky
//   E  no disposal path (missing vkDestroyDevice)  -> explicit retention, no call
//   F  partial constructor with a working destroy  -> device then instance
//   G  release of an already released handle       -> no duplicate driver call
//   H  device loss is terminal                     -> a later "complete" cannot
//      reopen the session or make a child releasable
//   M  mappings are ledger-owned                   -> unmap exactly once before
//      buffer/memory release for Complete and DeviceLost; none under Unknown
//   N  missing destroy entry point                 -> cleanup stops before
//      parents; affected and remaining objects abandoned
//   O  failed vkFreeDescriptorSets                 -> cleanup stops, no parent
//      destroyed, failed set and remaining abandoned
//   P  production completion observer              -> non-loss + DEVICE_LOST
//      is DeviceLost, teardown loss is not discarded, Unknown needs a retry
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

struct Event {
    bool unmap;
    Kind kind;
    std::uint64_t handle;
};

// Records every driver call the ledger allows through, in order.
struct FakeDriver : Sink {
    std::vector<Call> calls;
    std::vector<Event> events;
    std::vector<std::uint64_t> unmapped;
    Kind missing = Kind::Count; // entry point unavailable for this kind
    Kind failing = Kind::Count; // destroy call ran but reported failure
    bool unmap_missing = false;

    SinkReply dispose(Kind kind, std::uint64_t handle) override {
        events.push_back({false, kind, handle});
        if (kind == missing) return {false, false};
        calls.push_back({kind, handle});
        if (kind == failing) return {true, false};
        return {true, true};
    }
    SinkReply unmap(std::uint64_t memory) override {
        events.push_back({true, Kind::DeviceMemory, memory});
        if (unmap_missing) return {false, false};
        unmapped.push_back(memory);
        return {true, true};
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
    int unmap_count(std::uint64_t memory) const {
        int n = 0;
        for (std::uint64_t m : unmapped) if (m == memory) ++n;
        return n;
    }
};

// Explicit dependency order expected by the contract: child before parent, each
// buffer before its memory, pools/query pool before device, device before
// instance. The test keeps its own copy so a ledger order regression fails.
int rank(Kind k) {
    switch (k) {
        case Kind::CommandBuffer: return 0;
        case Kind::DescriptorSet: return 1;
        case Kind::Pipeline: return 2;
        case Kind::PipelineLayout: return 3;
        case Kind::DescriptorSetLayout: return 4;
        case Kind::ShaderModule: return 5;
        case Kind::Buffer: return 6;
        case Kind::DeviceMemory: return 7;
        case Kind::QueryPool: return 8;
        case Kind::DescriptorPool: return 9;
        case Kind::CommandPool: return 10;
        case Kind::Device: return 11;
        case Kind::Instance: return 12;
        default: return 13;
    }
}

bool ordered_child_first(const FakeDriver& d, size_t expected) {
    if (d.calls.size() != expected) return false;
    int last = -1;
    for (const auto& c : d.calls) {
        const int r = rank(c.kind);
        if (r < last) return false;
        last = r;
    }
    return true;
}

bool children_before_device(const FakeDriver& d) {
    const int dev = d.index_of(Kind::Device);
    const int inst = d.index_of(Kind::Instance);
    if (dev < 0 || inst < 0 || dev > inst) return false;
    for (int i = 0; i < dev; ++i) {
        if (d.calls[static_cast<size_t>(i)].kind == Kind::Instance) return false;
    }
    return true;
}

bool unique_handles(const FakeDriver& d) {
    for (size_t i = 0; i < d.calls.size(); ++i) {
        for (size_t j = 0; j < i; ++j) {
            if (d.calls[i].kind == d.calls[j].kind &&
                d.calls[i].handle == d.calls[j].handle) {
                return false;
            }
        }
    }
    return true;
}

// Every unmap must be recorded before the first buffer or memory dispose.
bool unmaps_before_release(const FakeDriver& d) {
    int first_dispose = -1;
    for (size_t i = 0; i < d.events.size(); ++i) {
        if (!d.events[i].unmap &&
            (d.events[i].kind == Kind::Buffer || d.events[i].kind == Kind::DeviceMemory)) {
            first_dispose = static_cast<int>(i);
            break;
        }
    }
    for (size_t i = 0; i < d.events.size(); ++i) {
        if (d.events[i].unmap && first_dispose >= 0 &&
            static_cast<int>(i) > first_dispose) {
            return false;
        }
    }
    return true;
}

// The object set one conversion creates, in creation order: instance, device,
// both pools, the query pool, the four buffers with their memory, the pipeline
// bundle, then the per-dispatch descriptor set and command buffer.
void build_session(Ledger& ledger) {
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

void mark_all_mapped(Ledger& ledger) {
    for (std::uint64_t i = 0; i < 4; ++i) {
        ledger.map_memory(101 + i * 2);
    }
}

struct Session {
    Ledger ledger;
    void build() { build_session(ledger); }
    void map_all() { mark_all_mapped(ledger); }
};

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

struct Production {
    Ledger ledger;
    CompletionObserver observer;
    void build() { build_session(ledger); }
    void map_all() { mark_all_mapped(ledger); }
    void observe(std::int32_t result) { observe_result(ledger, observer, result); }
    void observe_pair(std::int32_t first, std::int32_t second) {
        observe_failed_pair_result(ledger, observer, first, second);
    }
    void observe_teardown(std::int32_t result) {
        observe_teardown_result(ledger, observer, result);
    }
};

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
        check("A: ordered dependency cleanup", ordered_child_first(d, 19), d.order());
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
        check("B: lost device frees no child while unwinding", !any_released && d.calls.empty(),
              "calls=" + d.order());

        const Totals t = s.ledger.drain(d);
        check("B: explicit child-first cleanup disposes all 19",
              d.calls.size() == 19 && t.disposed == 19 && t.lost == 0 && t.abandoned == 0 &&
                  t.recorded == t.disposed,
              "calls=" + std::to_string(d.calls.size()) + " disposed=" + std::to_string(t.disposed) +
                  " lost=" + std::to_string(t.lost) + " abandoned=" + std::to_string(t.abandoned));
        check("B: no parent before a child", ordered_child_first(d, 19), d.order());
        check("B: every handle appears exactly once", unique_handles(d), d.order());
        check("B: device then instance", d.calls.size() == 19 &&
                                             d.calls[17].kind == Kind::Device &&
                                             d.calls[18].kind == Kind::Instance,
              d.order());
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
        check("C: ordered cleanup disposes all 19", ordered_child_first(d, 19) &&
                                                       t.disposed == 19 && t.lost == 0 &&
                                                       t.abandoned == 0,
              d.order());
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
        check("D: whole bundle retained", t.abandoned == 19 && t.disposed == 0 && t.lost == 0,
              "abandoned=" + std::to_string(t.abandoned));
        check("D: nothing live and unaccounted", s.ledger.live() == 0 &&
                                                     t.recorded == t.abandoned + t.lost + t.disposed);
        s.ledger.settle(Completion::Complete);
        check("D: abandonment is sticky", s.ledger.completion() == Completion::Unknown &&
                                              !s.ledger.disposable());
        check("D: release after abandonment is refused", !s.ledger.release(d, Kind::Device, 2) &&
                                                            d.calls.empty());
    }

    // --- E: no disposal path (missing vkDestroyDevice) ---------------------
    {
        Ledger l;
        FakeDriver d;
        l.record(Kind::Instance, 1);
        l.record(Kind::Device, 2);
        const Totals t = l.abandon_all();
        check("E: missing destroy entry point calls nothing", d.calls.empty(), d.order());
        check("E: device and instance explicitly retained",
              t.abandoned == 2 && t.disposed == 0 && t.lost == 0,
              "abandoned=" + std::to_string(t.abandoned));
        check("E: release after retention is refused", !l.release(d, Kind::Device, 2));
        l.settle(Completion::Complete);
        check("E: abandonment is sticky", l.completion() == Completion::Unknown && !l.disposable());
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
        check("F: balanced", t.disposed == 2 && t.recorded == 2 && t.lost == 0 && t.abandoned == 0);
    }

    // --- G: no duplicate release and mapping removal -----------------------
    {
        Ledger l;
        FakeDriver d;
        l.record(Kind::Buffer, 7);
        check("G: first release disposes", l.release(d, Kind::Buffer, 7) && d.count(Kind::Buffer) == 1);
        check("G: second release is a no-op", l.release(d, Kind::Buffer, 7) && d.count(Kind::Buffer) == 1);
    }
    {
        Ledger l;
        FakeDriver d;
        l.record(Kind::Buffer, 7);
        l.record(Kind::DeviceMemory, 8);
        l.map_memory(8);
        check("G: mapped buffer and memory release",
              l.release(d, Kind::Buffer, 7) && l.release(d, Kind::DeviceMemory, 8), d.order());
        check("G: mapping removed exactly once before release",
              d.unmapped.size() == 1 && d.unmapped[0] == 8 && d.calls.size() == 2 &&
                  d.calls[0].kind == Kind::Buffer && d.calls[1].kind == Kind::DeviceMemory,
              d.order());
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
        check("H: teardown still cleans up child-first in dependency order",
              ordered_child_first(d, 19) && t.disposed == 19 && t.lost == 0 && t.abandoned == 0,
              d.order());
        check("H: accounting closes", t.recorded == t.disposed + t.lost + t.abandoned,
              "recorded=" + std::to_string(t.recorded) + " disposed=" + std::to_string(t.disposed) +
                  " lost=" + std::to_string(t.lost) + " abandoned=" + std::to_string(t.abandoned));
    }

    // --- M: mappings are owned by the ledger -------------------------------
    {
        Session s;
        s.build();
        s.map_all();
        FakeDriver d;
        const Totals t = s.ledger.drain(d);
        check("M: complete drain unmaps all four memories once",
              d.unmapped.size() == 4 && d.unmap_count(101) == 1 && d.unmap_count(103) == 1 &&
                  d.unmap_count(105) == 1 && d.unmap_count(107) == 1,
              "unmapped=" + std::to_string(d.unmapped.size()));
        check("M: unmap precedes buffer/memory release", unmaps_before_release(d));
        check("M: complete drain still disposes 19",
              ordered_child_first(d, 19) && t.disposed == 19 && t.lost == 0 && t.abandoned == 0,
              d.order());
    }
    {
        Session s;
        s.build();
        s.map_all();
        FakeDriver d;
        s.ledger.settle(Completion::DeviceLost);
        const Totals t = s.ledger.drain(d);
        check("M: lost drain unmaps all four memories once",
              d.unmapped.size() == 4 && d.unmap_count(101) == 1 && d.unmap_count(103) == 1 &&
                  d.unmap_count(105) == 1 && d.unmap_count(107) == 1,
              "unmapped=" + std::to_string(d.unmapped.size()));
        check("M: lost unmap precedes buffer/memory release", unmaps_before_release(d));
        check("M: lost drain disposes 19 in order",
              ordered_child_first(d, 19) && t.disposed == 19 && t.lost == 0 && t.abandoned == 0,
              d.order());
    }
    {
        Session s;
        s.build();
        s.map_all();
        FakeDriver d;
        s.ledger.settle(Completion::Unknown);
        const Totals t = s.ledger.drain(d);
        check("M: unknown completion makes no unmap call",
              d.unmapped.empty() && d.calls.empty(), "calls=" + d.order());
        check("M: unknown completion retains everything",
              t.abandoned == 19 && t.disposed == 0 && t.lost == 0);
    }
    {
        Session s;
        s.build();
        s.map_all();
        FakeDriver d;
        d.unmap_missing = true;
        const Totals t = s.ledger.drain(d);
        check("M: missing unmap entry point frees nothing",
              d.calls.empty() && d.unmapped.empty(), "calls=" + d.order());
        check("M: missing unmap entry point retains everything",
              t.abandoned == 19 && t.disposed == 0 && t.lost == 0 && s.ledger.live() == 0,
              "abandoned=" + std::to_string(t.abandoned));
    }

    // --- N: missing destroy entry point stops cleanup before parents ------
    {
        Session s;
        s.build();
        FakeDriver d;
        d.missing = Kind::ShaderModule;
        const Totals t = s.ledger.drain(d);
        check("N: missing entry point stops before any parent",
              d.count(Kind::Device) == 0 && d.count(Kind::Instance) == 0 &&
                  d.count(Kind::CommandPool) == 0 && d.count(Kind::DescriptorPool) == 0 &&
                  d.count(Kind::QueryPool) == 0 && d.count(Kind::DeviceMemory) == 0,
              d.order());
        check("N: affected and remaining objects are abandoned",
              t.disposed == 5 && t.abandoned == 14 && t.lost == 0 &&
                  t.recorded == t.disposed + t.lost + t.abandoned && s.ledger.live() == 0,
              "disposed=" + std::to_string(t.disposed) + " abandoned=" + std::to_string(t.abandoned));
        check("N: no duplicate destroy calls", unique_handles(d), d.order());
        check("N: later release is refused", !s.ledger.release(d, Kind::Device, 2) &&
                                                d.count(Kind::Device) == 0);
    }

    // --- O: failed vkFreeDescriptorSets stops cleanup before parents ------
    {
        Session s;
        s.build();
        FakeDriver d;
        d.failing = Kind::DescriptorSet;
        const Totals t = s.ledger.drain(d);
        check("O: failed free stops before any parent",
              d.count(Kind::DescriptorPool) == 0 && d.count(Kind::QueryPool) == 0 &&
                  d.count(Kind::CommandPool) == 0 && d.count(Kind::Device) == 0 &&
                  d.count(Kind::Instance) == 0 && d.count(Kind::DeviceMemory) == 0,
              d.order());
        check("O: failed set and remaining objects are abandoned",
              t.disposed == 1 && t.abandoned == 18 && t.lost == 0 &&
                  t.recorded == t.disposed + t.lost + t.abandoned && s.ledger.live() == 0,
              "disposed=" + std::to_string(t.disposed) + " abandoned=" + std::to_string(t.abandoned));
        check("O: failed free is not retried as disposed", d.count(Kind::DescriptorSet) == 1,
              d.order());
        check("O: no duplicate destroy calls", unique_handles(d), d.order());
    }

    // --- P: production completion observer ---------------------------------
    check("P: result 0 is complete", completion_from_result(0) == Completion::Complete);
    check("P: result -4 is device lost", completion_from_result(-4) == Completion::DeviceLost);
    check("P: other results are unknown", completion_from_result(-1) == Completion::Unknown);
    {
        Production p;
        p.build();
        p.observe_pair(-1, -4);
        check("P: non-loss then DEVICE_LOST is DeviceLost",
              p.observer.completion() == Completion::DeviceLost &&
                  p.ledger.completion() == Completion::DeviceLost && !p.ledger.disposable());
        FakeDriver d;
        const Totals t = p.ledger.drain(d);
        check("P: DeviceLost production path cleans up ordered 19",
              ordered_child_first(d, 19) && t.disposed == 19 && t.lost == 0 && t.abandoned == 0,
              d.order());
    }
    {
        Production p;
        p.build();
        p.observe_pair(-1, -2);
        check("P: two non-loss waits are Unknown",
              p.observer.completion() == Completion::Unknown && !p.ledger.disposable());
        p.observe_teardown(-4); // teardown reports DEVICE_LOST
        check("P: teardown DEVICE_LOST is not discarded",
              p.observer.completion() == Completion::DeviceLost &&
                  p.ledger.completion() == Completion::DeviceLost);
        FakeDriver d;
        const Totals t = p.ledger.drain(d);
        check("P: teardown-loss production path cleans up ordered 19",
              ordered_child_first(d, 19) && t.disposed == 19 && t.lost == 0 && t.abandoned == 0,
              d.order());
    }
    {
        Production p;
        p.build();
        p.observe_pair(-1, -2);
        p.observe_teardown(0); // successful retry at teardown
        check("P: successful retry closes Unknown",
              p.observer.completion() == Completion::Complete && p.ledger.disposable());
        FakeDriver d;
        const Totals t = p.ledger.drain(d);
        check("P: teardown-success production path cleans up ordered 19",
              ordered_child_first(d, 19) && t.disposed == 19 && t.lost == 0 && t.abandoned == 0,
              d.order());
    }
    {
        Production p;
        p.build();
        p.observe_pair(-1, -2);
        p.observe_teardown(-3); // teardown still reports a non-loss failure
        FakeDriver d;
        const Totals t = p.ledger.drain(d);
        check("P: unresolved wait at teardown makes no driver call",
              d.calls.empty() && d.unmapped.empty(), d.order());
        check("P: unresolved wait at teardown retains everything",
              t.abandoned == 19 && t.disposed == 0 && t.lost == 0);
        p.ledger.settle(Completion::Complete);
        check("P: teardown abandonment is sticky",
              p.ledger.completion() == Completion::Unknown && !p.ledger.disposable());
    }
    {
        CompletionObserver o;
        o.observe(Completion::Unknown);
        o.observe(Completion::Complete);
        check("P: bare Complete does not reopen Unknown",
              o.completion() == Completion::Unknown);
        o.observe_result(0);
        check("P: successful retry opens Unknown", o.completion() == Completion::Complete);
        o.observe_result(-4);
        o.observe_result(0);
        check("P: DeviceLost is never reopened by success",
              o.completion() == Completion::DeviceLost);
    }

    std::printf("lifetime cases: %d, failures: %d\n", g_cases, g_failures);
    if (g_failures) {
        std::printf("RESULT: FAIL\n");
        return 1;
    }
    std::printf("RESULT: PASS\n");
    return 0;
}
