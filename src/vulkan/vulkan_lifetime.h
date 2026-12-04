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
//   * Complete    -- every object is released, children before their parents.
//   * DeviceLost  -- the device and its children are invalid; only the device
//                    and the instance may be destroyed, children are not
//                    touched. Counted as `lost`, never as `disposed`. Loss is
//                    terminal: no later observation turns it back into a
//                    usable session, and no caller-side release is allowed.
//   * Unknown     -- completion could not be established and the driver was not
//                    lost. Nothing is destroyed and nothing is reused: the whole
//                    device-level bundle is retained and counted as
//                    `abandoned`. Destroying a device with live explicit
//                    children, or freeing a buffer whose work may be running,
//                    would be the very violation this ledger exists to prevent.

#ifndef HYPERCINE_VULKAN_LIFETIME_H
#define HYPERCINE_VULKAN_LIFETIME_H

#include <cstdint>
#include <vector>

namespace hypercine {
namespace vulkan {
namespace lifetime {

// Ordered from the outermost parent to the innermost child. drain() releases in
// reverse creation order, so reverse-recording already yields child-first.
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

// The driver calls the ledger is allowed to make. The frontend implements this
// over real Vulkan; the test implements it over a recording fake.
class Sink {
public:
    virtual ~Sink() = default;
    virtual void dispose(Kind kind, std::uint64_t handle) = 0;
};

struct Totals {
    std::uint64_t recorded = 0;   // creations handed to the ledger
    std::uint64_t disposed = 0;   // destroy calls that actually reached the sink
    std::uint64_t lost = 0;       // implicitly invalidated by a lost device
    std::uint64_t abandoned = 0;  // deliberately retained: completion unknown
};

class Ledger {
public:
    // A successful creation. The handle is now owned by the ledger.
    void record(Kind kind, std::uint64_t handle);

    // Dispose one object if the current completion state permits it.
    // Returns true when the object left the ledger (disposed). Returns false
    // when it must be retained; the caller then drops its own copy of the handle
    // because ownership stays here.
    bool release(Sink& sink, Kind kind, std::uint64_t handle);

    // Record the completion state of the session. Idempotent for Complete;
    // DeviceLost and Unknown are terminal until Complete is recorded after a
    // successful retry.
    void settle(Completion outcome);

    // Dispose everything still live, innermost first.
    Totals drain(Sink& sink);

    // No disposal path exists at all (for example the device destroy entry
    // point is missing). Nothing is called; everything live is counted as
    // retained.
    Totals abandon_all();

    // May a caller-side release happen right now? Only a session whose
    // completion was established may dispose. A lost device is deliberately not
    // "disposable": the only destruction still legal there is device-then-
    // instance inside drain(), so a caller must not think its handle was freed.
    bool disposable() const { return state_ == State::Normal; }
    Completion completion() const;
    std::uint64_t live() const { return static_cast<std::uint64_t>(entries_.size()); }
    const Totals& totals() const { return totals_; }

    // Live handles in creation order. Read-only view for diagnostics.
    const std::vector<std::pair<Kind, std::uint64_t>>& entries() const { return entries_; }

private:
    enum class State { Normal, Lost, Quarantined };

    bool remove(Kind kind, std::uint64_t handle);
    static bool is_spec_cleanup_kind(Kind k) {
        return k == Kind::Device || k == Kind::Instance;
    }

    std::vector<std::pair<Kind, std::uint64_t>> entries_;
    State state_ = State::Normal;
    bool lost_reported_ = false;
    Totals totals_;
};

} // namespace lifetime
} // namespace vulkan
} // namespace hypercine

#endif // HYPERCINE_VULKAN_LIFETIME_H
