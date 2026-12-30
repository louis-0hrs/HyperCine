// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Internal test seam for the Vulkan P1 frontend resource lifetime (#419).
//
// Not installed, not part of the public API: the header lives under src/ and is
// included only by the fault-control test. With no plan installed, every
// function here is a no-op that costs one relaxed load, so the production path
// is unchanged.
//
// The counters are the point of the seam. A create/destroy pair is counted at
// exactly the two places that reach the driver, so "balanced after a failure"
// is an observed number rather than a claim about the code structure.

#ifndef HYPERCINE_VULKAN_TEST_SEAM_H
#define HYPERCINE_VULKAN_TEST_SEAM_H

#include <cstdint>

namespace hypercine {
namespace vulkan {
namespace detail {

// Ordered so a test can sweep every stage and name the one that failed.
enum class Stage : int {
    None = 0,
    ReserveLedger,
    CreateBuffer,
    AllocateMemory,
    BindBufferMemory,
    MapMemory,
    CreateShaderModule,
    CreateDescriptorSetLayout,
    CreatePipelineLayout,
    CreateComputePipelines,
    AllocateDescriptorSets,
    AllocateCommandBuffers,
    BeginCommandBuffer,
    EndCommandBuffer,
    QueueSubmit,
    QueueWaitIdle,
    Count
};

const char* stage_name(Stage s);

// Make the next call belonging to exactly this stage fail. Cleared when it
// fires, so a second identical request is unaffected.
void fail_next(Stage s);

// Make the next call belonging to exactly this stage return `result` (a VkResult
// value) instead of succeeding. Used to model the one driver answer the generic
// failure above cannot express: VK_ERROR_DEVICE_LOST. A zero result behaves like
// fail_next: the call is not made and the frontend throws its injected error.
void fail_next_result(Stage s, int32_t result);

// Make the retry of a failed wait report `result` instead of calling the
// driver. A second failure pair such as [non-loss, VK_ERROR_DEVICE_LOST] needs
// this to carry the second wait's answer into the completions decision.
void fail_retry_result(Stage s, int32_t result);

// Number of live driver objects the frontend owns. created - destroyed must be
// zero after a successful teardown and after a failed construction.
struct Counters {
    uint64_t created = 0;
    uint64_t destroyed = 0;
    // Objects whose creation the driver never got to make because a fault fired
    // before the call: recorded so a test can prove the fault was reached at all.
    uint64_t faults = 0;
    // Objects deliberately retained after an unknown completion (deferred
    // disposal), and objects invalidated by a confirmed device loss. A session
    // that ends normally leaves created - destroyed == 0; a quarantined or lost
    // session must leave created - destroyed == abandoned + lost, i.e. every
    // recorded object is accounted for and no leak is silent.
    uint64_t abandoned = 0;
    uint64_t lost = 0;
    // Real (not injected) vkQueueWaitIdle calls issued by the frontend. A
    // device-loss teardown must observe the queue idle once before it starts
    // its child-first cleanup, so the test can assert that call deterministically.
    uint64_t idle_waits = 0;
};

Counters counters();
void reset_counters();

// Restrict the next constructed frontend session's maxComputeWorkGroupCount
// axes to at most these test values. The tuple is thread-local and one-shot:
// the force and the consuming constructor must run on the same thread, and
// another thread keeps its own tuple unchanged. Each axis is min(actual,
// ceiling) for positive values; a zero ceiling adds no restriction and never
// disables the actual device limit, and a ceiling above the actual device limit
// is clamped to it. The consuming session's `info().max_compute_work_group_count`
// reports those effective axes. Used to prove that an axis-limit refusal
// allocates nothing, dispatches nothing and writes no output without ever
// issuing an invalid native dispatch.
void force_next_dispatch_axis_limits(uint64_t x, uint64_t y, uint64_t z);

// Thread-local, one-shot minimum for the next resident layout check.
// A power of two can only tighten the device's actual offset alignment.
void force_next_resident_alignment(uint64_t bytes);

} // namespace detail
} // namespace vulkan
} // namespace hypercine

#endif // HYPERCINE_VULKAN_TEST_SEAM_H
