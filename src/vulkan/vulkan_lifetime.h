// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Submission-scoped ownership ledger for the Vulkan P1 frontend (#419).
//
// The defect this replaces: a failed vkQueueWaitIdle poisoned the session but
// the caller's pipeline and buffer guards still ran their destructors during
// unwinding, so they destroyed a pipeline, buffers and device memory that could
// still have been executing. The teardown then called vkDestroyDevice with live
// child pools. Both are invalid Vulkan no matter what the wait reported.
//
// The fix is not another flag in the guards. Ownership of a created object moves
// into this ledger the moment the driver returns it, and every destroy goes
// through release()/drain(). The ledger alone decides whether a release is
// allowed, so "free while a submission may be pending" is not expressible: the
// guard has nothing left to decide.
//
// The module deliberately includes no Vulkan header. It operates on opaque
// uint64_t handles and calls back through Sink, which is what makes the
// call-order controls in tests/test_vulkan_lifetime.cpp deterministic: a fake
// driver can drive every arm without a live device and without the risk of
// injecting a loss into a real driver and then destroying pending work.
//
// Completion policy (Vulkan spec, device loss):
//   * Complete    -- every object is released child-first in dependency order;
//                    tracked mappings are removed before any buffer or memory
//                    release. Counted as `disposed`.
//   * DeviceLost  -- the device and its children are invalid and every child
//                    applicable to explicit cleanup must still be destroyed
//                    before its parent. Teardown performs that explicit
//                    dependency-ordered cleanup; loss is terminal for
//                    admission and caller-side ownership. Counted as
//                    `disposed`, never as `lost`.
//   * Unknown     -- completion could not be established and the driver was not
//                    lost. Nothing is unmapped or destroyed and nothing is
//                    reused: the whole device-level bundle is retained and
//                    counted as `abandoned`. Destroying a device with live
//                    explicit children, or freeing a buffer whose work may be
//                    running, would be the very violation this ledger exists
//                    to prevent.
// A missing destroy entry point or a failed free/release call stops cleanup:
// the affected object and every not-yet-released object are retained and
// counted as `abandoned`, never as `disposed` or `lost`. Abandonment is
// sticky: a later idle observation does not reopen it.

#ifndef HYPERCINE_VULKAN_LIFETIME_H
#define HYPERCINE_VULKAN_LIFETIME_H

#include <cstddef>
#include <cstdint>
#include <vector>

namespace hypercine {
namespace vulkan {
namespace lifetime {

// Ordered from the outermost parent to the innermost child. The explicit
// dependency order in drain() is not reverse creation order: a buffer recorded
// before its memory must still be destroyed before that memory.
enum class Kind : int {
    Instance = 0,
    Device,
    CommandPool,
    DescriptorPool,
    QueryPool,
    ShaderModule,
    DescriptorSetLayout,
    PipelineLayout,
    Pipeline,
    Buffer,
    DeviceMemory,
    DescriptorSet,
    CommandBuffer,
    Count
};

const char* kind_name(Kind k);

enum class Completion : int {
    Complete = 0,
    DeviceLost,
    Unknown
};

const char* completion_name(Completion c);

// Maps a driver wait answer to the completion it establishes. Zero is
// Complete, -4 (VK_ERROR_DEVICE_LOST) is DeviceLost, anything else is Unknown.
// This module stays Vulkan-header-free, so the value is passed numerically.
Completion completion_from_result(std::int32_t result);

// Maximum live objects in one frontend session: the instance, device, three
// pools, four buffers with their memories, the four-object pipeline bundle and
// the per-dispatch descriptor set and command buffer.
constexpr std::size_t kSessionCapacity = 19;

// What Sink reports back for one destroy/free or unmap call.
struct SinkReply {
    bool entry_point = false; // the driver entry point exists
    bool executed = false;    // the call actually ran and succeeded
};

// The driver calls the ledger is allowed to make. The frontend implements this
// over real Vulkan; the test implements it over a recording fake.
class Sink {
public:
    virtual ~Sink() = default;

    // Issue one destroy/free. `executed` is true only when the driver call ran
    // and returned success.
    virtual SinkReply dispose(Kind kind, std::uint64_t handle) = 0;

    // Remove a mapping recorded by map_memory(). `executed` is false when the
    // entry point is unavailable; a mapping without an unmap is retained.
    virtual SinkReply unmap(std::uint64_t memory) = 0;
};

// Monotonic completion observation shared by run() and teardown(). DeviceLost
// beats Unknown and Complete and is never weakened. A bare Complete observation
// does not reopen Unknown; only a successful retry (observe_result(0)) does.
class CompletionObserver {
public:
    Completion observe(Completion outcome);
    Completion observe_result(std::int32_t result);
    Completion completion() const { return state_; }

private:
    Completion state_ = Completion::Complete;
};

struct Totals {
    std::uint64_t recorded = 0;   // creations handed to the ledger
    std::uint64_t disposed = 0;   // destroy calls that actually reached the sink
    std::uint64_t lost = 0;       // retained for compatibility; explicit
                                  // cleanup reports children as disposed or
                                  // unavailable cleanup as abandoned
    std::uint64_t abandoned = 0;  // deliberately retained: completion unknown
                                  // or cleanup unavailable
};

class Ledger {
public:
    struct Entry {
        Kind kind;
        std::uint64_t handle;
        bool mapped = false;
    };

    // Reserve storage before the first session child is created, so record()
    // does not allocate after this succeeds. Returns false when the reservation
    // itself fails.
    bool reserve(std::size_t capacity);

    // A successful creation. The handle is now owned by the ledger.
    void record(Kind kind, std::uint64_t handle);

    // A successful vkMapMemory. The ledger removes this mapping exactly once
    // through Sink::unmap before releasing a buffer or its device memory.
    void map_memory(std::uint64_t memory);

    // Dispose one object if the current completion state permits it.
    // Returns true when the object left the ledger (disposed). Returns false
    // when it must be retained; the caller then drops its own copy of the handle
    // because ownership stays here.
    bool release(Sink& sink, Kind kind, std::uint64_t handle);

    // Record the completion state of the session. Idempotent for Complete;
    // DeviceLost and Unknown are terminal until a successful retry establishes
    // Complete. Abandonment is sticky.
    void settle(Completion outcome);

    // Remove tracked mappings and dispose everything still live, child-first
    // in explicit dependency order. Used for Complete and confirmed DeviceLost
    // alike.
    Totals drain(Sink& sink);

    // No disposal path exists at all (for example the device destroy entry
    // point is missing). Nothing is called; everything live is counted as
    // retained.
    Totals abandon_all();

    // May a caller-side release happen right now? Only a session whose
    // completion was established and whose cleanup has not failed may dispose.
    // A lost device is deliberately not "disposable": a caller must not think
    // its handle was freed while the ledger still owns it.
    bool disposable() const { return state_ == State::Normal && !blocked_; }
    Completion completion() const;
    std::uint64_t live() const { return static_cast<std::uint64_t>(entries_.size()); }
    const Totals& totals() const { return totals_; }

    // Live handles in creation order. Read-only view for diagnostics.
    const std::vector<Entry>& entries() const { return entries_; }

private:
    enum class State { Normal, Lost, Quarantined };

    bool flush_mappings(Sink& sink);
    void abandon_entries();
    bool remove(Kind kind, std::uint64_t handle);
    static int dependency_order(Kind k);

    std::vector<Entry> entries_;
    State state_ = State::Normal;
    bool lost_reported_ = false;
    bool blocked_ = false;
    bool abandoned_sticky_ = false;
    Totals totals_;
};

// Route one observed driver result through the shared observer into the ledger.
// This is the production helper used by run() and teardown().
Completion observe_result(Ledger& ledger, CompletionObserver& observer, std::int32_t result);

// Production helper for a failed wait pair: the first non-loss failure and the
// retry's answer are combined so a second-wait DeviceLost is not lost behind the
// first diagnosis.
Completion observe_failed_pair_result(Ledger& ledger, CompletionObserver& observer,
                                      std::int32_t first, std::int32_t second);

// Production helper for the teardown idle observation: a successful retry
// closes Unknown, DeviceLost is never discarded, and any other failure keeps
// Unknown.
Completion observe_teardown_result(Ledger& ledger, CompletionObserver& observer,
                                   std::int32_t result);

} // namespace lifetime
} // namespace vulkan
} // namespace hypercine

#endif // HYPERCINE_VULKAN_LIFETIME_H
