// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// T6 gate: cancellation and error across a chain of two stages. Issues #144 /
// #195, after slice 4 (#620).
//
// What this measures, and why it is not already covered:
//
// T5 proves that publish() after cancel() or after a recorded error is refused
// for a *single* stage, and that a refused publish retains nothing and wakes no
// waiter. Slice 3 and slice 4 prove that a real spatial->temporal chain runs
// and fits the two-stage budget. None of them measures the chain once a
// decision lands between the two stages: whether the second stage can still
// install its publication after the first stage already published, whether a
// stopped generation releases the stage-1 result that a consumer may still be
// holding a view of, or whether a stage-2 error after a stage-1 error replaces
// the first error code.
//
// The contract under test:
//
//   T6-A  cancel while stage 2 is executing: stage-2 publish refused (typed
//         and untyped), no version, no downstream readiness, no sink run;
//         wait_for_input() throws PublicationTimeout even though stage 1
//         already published a readable version; every probe is closed.
//   T6-B  a stage-1 producer that published and then failed is Failed, its
//         unstarted stage-2 consumer is never Ready and never executes, the
//         sink never runs, and the abandoned stage-1 copy is released when
//         run() returns.
//   T6-C  first error stays sticky: the side-branch Allocation recorded before
//         stage 2 throws Callback remains error(); cancel() after the first
//         error returns false and does not replace the code.
//   T6-D  run() joins every worker: after cancellation over three gated
//         chains no callback is still active, every started callback returned,
//         no sink ran, and the completed stage-1 copies are the only owned
//         bytes left.
//   T6-E  positive control: the same keys, extents and planes as T6-A complete
//         without a cancel, stage 2 reads stage 1's typed and untyped versions,
//         the sink reads stage 2's plane and all three nodes are Completed.
//
// The controls are not decoration. T6-E uses the SAME keys, extent, pitch and
// plane buffers as T6-A and T6-B, so a refusal in T6-A cannot be explained by
// an illegal key or a broken fixture, and T6-B's abandoned-copy release is
// measured against a chain that is known to publish.
//
// Negative controls (mutations), verified by hand on this branch:
//   - check the source version before stop/error in DecodeTaskGraph::
//     wait_for_input() -> T6-A reports BROKEN (the wait returns instead of
//     throwing PublicationTimeout) and the exit code is 1.
//   - drop the `else if (stop_)` branch in DecodeTaskGraph::complete() ->
//     T6-A reports BROKEN (stage 2 becomes Completed / OutputNotPublished
//     instead of Canceled).
//
// Synthetic only. No SDK, no upstream/, no decoder, no bitstream.
#include "decode_task_graph.h"

#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <mutex>
#include <new>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace hypercine::detail {

struct DecodeTaskGraphTestAccess {
    static bool published_output(const DecodeTaskGraph& g, std::size_t node) {
        return g.published_output(node);
    }
    static unsigned long long version(const DecodeTaskGraph& g, std::size_t node) {
        std::lock_guard<std::mutex> lock(g.mutex_);
        return g.nodes_.at(node).version.load(std::memory_order_relaxed);
    }
};

} // namespace hypercine::detail

namespace {

using namespace hypercine::detail;

const Generation kGeneration{144, 5, 17};
// A legal S3 plane extent shared with the T5 test: width 16..480 step 8,
// height 4..270, pitch a multiple of 32 (kS3PlaneAlign), bytes == pitch*height.
constexpr std::uint32_t kWidth = 16;
constexpr std::uint32_t kHeight = 4;
constexpr std::size_t kPitch = 32;
constexpr std::size_t kPlaneBytes = kPitch * kHeight;

// The same keys and shapes in every graph so T6-A/B refusals can be compared
// directly with T6-E's passing control.
//   stage1: wavelet4 band 0, a legal plane key
//   stage2: wavelet4 band 1, a legal plane key
//   sink:   untyped token only; its key is never used for a plane publish
TaskKey stage1_key(std::uint32_t channel = 0) {
    return TaskKey{channel, /*transform=*/0, /*level=*/4, /*frame=*/0, /*band=*/0};
}
TaskKey stage2_key(std::uint32_t channel = 0) {
    return TaskKey{channel, /*transform=*/0, /*level=*/4, /*frame=*/0, /*band=*/1};
}
TaskKey sink_key(std::uint32_t channel = 0) {
    return TaskKey{channel, /*transform=*/0, /*level=*/0, /*frame=*/0, /*band=*/3};
}
TaskKey stray_key() { return TaskKey{0, /*transform=*/0, /*level=*/5, /*frame=*/0, /*band=*/2}; }

int failures = 0;
int holds = 0;

void required(const char* rule, bool holds_now, const std::string& detail) {
    if (holds_now) {
        ++holds;
        std::printf("RULE %s HOLDS %s\n", rule, detail.c_str());
        return;
    }
    ++failures;
    std::printf("RULE %s BROKEN %s\n", rule, detail.c_str());
}

void* AllocateAligned(std::size_t bytes, std::size_t alignment) {
#if defined(_WIN32)
    return _aligned_malloc(bytes, alignment);
#else
    void* memory = nullptr;
    return posix_memalign(&memory, alignment, bytes) == 0 ? memory : nullptr;
#endif
}
void FreeAligned(void* memory) {
#if defined(_WIN32)
    _aligned_free(memory);
#else
    std::free(memory);
#endif
}

// 32-byte aligned signed plane storage (kOwnedBufferAlign) for one publish.
struct PlaneBuffer {
    std::int16_t* data = nullptr;
    PlaneBuffer() {
        void* memory = AllocateAligned(kPlaneBytes, 32);
        if (!memory) throw std::bad_alloc();
        data = static_cast<std::int16_t*>(memory);
        fill(0);
    }
    PlaneBuffer(const PlaneBuffer&) = delete;
    PlaneBuffer& operator=(const PlaneBuffer&) = delete;
    ~PlaneBuffer() { FreeAligned(data); }
    void fill(std::int16_t value) {
        for (std::size_t i = 0; i < kPlaneBytes / sizeof(std::int16_t); ++i) data[i] = value;
    }
};

// A producer or consumer that blocks inside its callback until released, so
// the decision is recorded by another thread while this frame is still live.
struct Gate {
    std::atomic<bool> entered{false};
    std::atomic<bool> release{false};
    void hold() {
        entered.store(true);
        const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(5);
        while (!release.load() && std::chrono::steady_clock::now() < until)
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    bool await_entry() {
        const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(5);
        while (!entered.load() && std::chrono::steady_clock::now() < until)
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        return entered.load();
    }
};

// ---------------------------------------------------------------------------
// T6-A: cancel while stage 2 is running, after stage 1 completed and
// published. The stop decision must close the already-published input to a
// waiting stage 2 (PublicationTimeout), refuse both publication forms, and
// leave the sink unreadied. Only stage 1's completed copy stays owned.
// ---------------------------------------------------------------------------
void rule_cancel_between_stages_publishes_nothing(std::size_t workers) {
    Gate gate;
    std::atomic<int> stage1_accepted{0}, stage1_refused{0};
    std::atomic<int> stage2_view_bad{0}, cancel_requested{0}, timeout_seen{0};
    std::atomic<int> publish_accepted{0}, publish_refused{0};
    std::atomic<int> plane_accepted{0}, plane_refused{0};
    std::atomic<int> probes_open_after_cancel{0};
    std::atomic<int> sink_runs{0};
    std::atomic<std::size_t> owned_after_cancel{0};
    PlaneBuffer stage1_plane, stage2_plane;
    stage1_plane.fill(1234);
    stage2_plane.fill(-1234);

    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{stage1_key(), {},
          [&](const TaskContext& context) {
              if (context.publish_plane(stage1_plane.data, kPlaneBytes, kWidth,
                                        kHeight, kPitch))
                  ++stage1_accepted;
              else
                  ++stage1_refused;
          },
          {[] { return true; }}},
         {stage2_key(), {stage1_key()},
          [&](const TaskContext& context) {
              const PlaneIdentity expected{kGeneration, 0, 4, 0, 0, 0, kWidth, kHeight,
                                           kPitch};
              const PlaneView view = context.input_plane(0, expected);
              const BufferVersion bytes = context.input(0);
              std::int16_t first = 0;
              if (bytes.valid() && bytes.bytes >= 2) std::memcpy(&first, bytes.data, 2);
              if (!view.valid() || view.version != 1 ||
                  view.sample != PlaneSample::Signed16LittleEndian ||
                  view.wavelet != 4 || view.band != 0 || !bytes.valid() ||
                  !(bytes.generation == kGeneration) || bytes.version != 1 ||
                  bytes.bytes != kPlaneBytes || first != 1234)
                  ++stage2_view_bad;
              gate.hold();
              if (context.cancellation_requested()) cancel_requested.store(1);
              bool timed_out = false;
              try {
                  context.wait_for_input(0, std::chrono::milliseconds(100));
              } catch (const PublicationTimeout&) {
                  timed_out = true;
              }
              if (timed_out) timeout_seen.store(1);
              // Stop closes every probe, even for the version stage 1 already published.
              if (context.input_published(0) || context.input(0).valid() ||
                  context.input_plane(0, expected).valid())
                  ++probes_open_after_cancel;
              if (context.publish_plane(stage2_plane.data, kPlaneBytes, kWidth, kHeight,
                                        kPitch))
                  ++plane_accepted;
              else
                  ++plane_refused;
              static constexpr unsigned char token = 0x33;
              if (context.publish(&token, sizeof(token)))
                  ++publish_accepted;
              else
                  ++publish_refused;
          },
          {[] { return true; }}},
         {sink_key(), {stage2_key()},
          [&](const TaskContext& context) {
              ++sink_runs;
              static constexpr unsigned char token = 1;
              (void)context.publish(&token, sizeof(token));
          },
          {[] { return true; }}}});

    bool ran = true;
    std::thread runner([&] { ran = graph.run(workers); });
    const bool saw = gate.await_entry();
    const bool canceled = saw && graph.cancel(kGeneration);
    owned_after_cancel.store(graph.owned_publication_bytes());
    gate.release.store(true);
    runner.join();

    const bool p1_completed = graph.state(0) == TaskState::Completed;
    const bool p2_canceled = graph.state(1) == TaskState::Canceled;
    const bool sink_canceled =
        graph.state(2) == TaskState::Canceled && sink_runs.load() == 0;
    const auto version = DecodeTaskGraphTestAccess::version(graph, 1);
    const bool p2_not_published =
        !DecodeTaskGraphTestAccess::published_output(graph, 1) && version == 0;
    char detail[640];
    std::snprintf(detail, sizeof detail,
                  "workers=%zu saw=%d canceled=%d s1_acc=%d s1_ref=%d s2_view_bad=%d "
                  "cancel_seen=%d timeout=%d probes_open=%d plane_acc=%d plane_ref=%d "
                  "untyped_acc=%d untyped_ref=%d sink=%d v2=%llu "
                  "owned_after_cancel=%zu owned_final=%zu p1_done=%d p2_cancel=%d "
                  "sink_cancel=%d ready=%zu error=%d ran=%d quiescent=%d",
                  workers, static_cast<int>(saw), static_cast<int>(canceled),
                  stage1_accepted.load(), stage1_refused.load(), stage2_view_bad.load(),
                  cancel_requested.load(), timeout_seen.load(),
                  probes_open_after_cancel.load(), plane_accepted.load(),
                  plane_refused.load(), publish_accepted.load(), publish_refused.load(),
                  sink_runs.load(), version, owned_after_cancel.load(),
                  graph.owned_publication_bytes(),
                  static_cast<int>(p1_completed), static_cast<int>(p2_canceled),
                  static_cast<int>(sink_canceled), graph.ready_transitions(),
                  static_cast<int>(graph.error()), static_cast<int>(ran),
                  static_cast<int>(graph.quiescent()));
    const bool ok = saw && canceled && stage1_accepted.load() == 1 &&
                    stage1_refused.load() == 0 && stage2_view_bad.load() == 0 &&
                    cancel_requested.load() == 1 && timeout_seen.load() == 1 &&
                    probes_open_after_cancel.load() == 0 && plane_accepted.load() == 0 &&
                    plane_refused.load() == 1 && publish_accepted.load() == 0 &&
                    publish_refused.load() == 1 && sink_runs.load() == 0 &&
                    p1_completed && p2_canceled && sink_canceled && p2_not_published &&
                    owned_after_cancel.load() == kPlaneBytes &&
                    graph.owned_publication_bytes() == kPlaneBytes &&
                    graph.ready_transitions() == 2 &&
                    graph.error() == GraphError::Canceled && !ran && graph.quiescent();
    required("T6-A-cancel-between-stages-publishes-nothing", ok, detail);
}

// ---------------------------------------------------------------------------
// T6-B: stage 1 publishes a valid version and then fails. Even though that
// version exists, the unstarted stage-2 consumer must never become Ready and
// the sink must never run; after run() returns the abandoned copy is released.
// ---------------------------------------------------------------------------
void rule_failed_producer_never_readies_downstream(std::size_t workers) {
    std::atomic<int> stage1_published{0}, stage2_runs{0}, sink_runs{0};
    PlaneBuffer stage1_plane;
    stage1_plane.fill(4321);

    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{stage1_key(), {},
          [&](const TaskContext& context) {
              if (context.publish_plane(stage1_plane.data, kPlaneBytes, kWidth,
                                        kHeight, kPitch))
                  ++stage1_published;
              throw std::runtime_error("stage one fails after publishing");
          },
          {[] { return true; }}},
         {stage2_key(), {stage1_key()},
          [&](const TaskContext&) { ++stage2_runs; }, {[] { return true; }}},
         {sink_key(), {stage2_key()},
          [&](const TaskContext&) { ++sink_runs; }, {[] { return true; }}}});

    const bool ran = graph.run(workers);
    const bool states_failed = graph.state(0) == TaskState::Failed &&
                               graph.state(1) == TaskState::Failed &&
                               graph.state(2) == TaskState::Failed;
    const auto version = DecodeTaskGraphTestAccess::version(graph, 0);
    const bool released =
        !DecodeTaskGraphTestAccess::published_output(graph, 0) && version == 0 &&
        graph.owned_publication_bytes() == 0;
    char detail[512];
    std::snprintf(detail, sizeof detail,
                  "workers=%zu ran=%d s1_published=%d s2_runs=%d sink_runs=%d "
                  "states_failed=%d error=%d ready=%zu owned=%zu v1=%llu released=%d "
                  "quiescent=%d",
                  workers, static_cast<int>(ran), stage1_published.load(),
                  stage2_runs.load(), sink_runs.load(), static_cast<int>(states_failed),
                  static_cast<int>(graph.error()), graph.ready_transitions(),
                  graph.owned_publication_bytes(), version, static_cast<int>(released),
                  static_cast<int>(graph.quiescent()));
    const bool ok = !ran && stage1_published.load() == 1 && stage2_runs.load() == 0 &&
                    sink_runs.load() == 0 && states_failed &&
                    graph.error() == GraphError::Callback &&
                    graph.ready_transitions() == 1 && released && graph.quiescent();
    required("T6-B-failed-producer-never-readies-downstream", ok, detail);
}

// ---------------------------------------------------------------------------
// T6-C: the first error is sticky across the chain. A side-branch root records
// Allocation while stage 2 is running after stage 1 completed. Stage 2 then
// throws Callback, and a cancel attempt follows the first error. The recorded
// error must remain Allocation; the later Callback and the cancel must not
// replace it. With one worker the side branch times out before stage 2 runs,
// so stage 2 stays unstarted; the first error is still Allocation.
// ---------------------------------------------------------------------------
void rule_first_error_stays_sticky_across_stages(std::size_t workers) {
    Gate gate;
    std::atomic<int> stage2_entered{0};
    std::atomic<int> stage2_runs{0}, stage2_threw{0}, sink_runs{0};
    std::atomic<GraphError> error_after_first{GraphError::None};
    PlaneBuffer stage1_plane;
    stage1_plane.fill(99);

    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{stage1_key(), {},
          [&](const TaskContext& context) {
              if (!context.publish_plane(stage1_plane.data, kPlaneBytes, kWidth,
                                         kHeight, kPitch))
                  throw std::runtime_error("stage one publish refused");
          },
          {[] { return true; }}},
         {stray_key(), {},
          [&](const TaskContext&) {
              // Bounded wait: only a second worker can start stage 2 before this
              // root throws. One worker reaches the timeout and throws first.
              const auto until =
                  std::chrono::steady_clock::now() + std::chrono::milliseconds(1000);
              while (!stage2_entered.load() && std::chrono::steady_clock::now() < until)
                  std::this_thread::sleep_for(std::chrono::milliseconds(1));
              throw std::bad_alloc();
          },
          {[] { return true; }}},
         {stage2_key(), {stage1_key()},
          [&](const TaskContext&) {
              ++stage2_runs;
              stage2_entered.store(1);
              gate.hold();
              try {
                  throw std::runtime_error("stage two fails after first error");
              } catch (...) {
                  ++stage2_threw;
                  throw;
              }
          },
          {[] { return true; }}},
         {sink_key(), {stage2_key()},
          [&](const TaskContext&) { ++sink_runs; }, {[] { return true; }}}});

    bool ran = true;
    std::thread runner([&] { ran = graph.run(workers); });
    const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(10);
    while (graph.error() == GraphError::None && std::chrono::steady_clock::now() < until)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    error_after_first.store(graph.error());
    const bool cancel_after_error = graph.cancel(kGeneration);
    gate.release.store(true);
    runner.join();

    const bool stage1_completed = graph.state(0) == TaskState::Completed;
    const bool stray_failed = graph.state(1) == TaskState::Failed;
    const bool stage2_not_done =
        graph.state(2) != TaskState::Ready && graph.state(2) != TaskState::Completed &&
        graph.state(2) != TaskState::Running;
    const bool sink_not_done =
        graph.state(3) != TaskState::Ready && graph.state(3) != TaskState::Completed &&
        graph.state(3) != TaskState::Running && sink_runs.load() == 0;
    const bool stage2_consistent =
        stage2_runs.load() == 0 || (stage2_runs.load() == 1 && stage2_threw.load() == 1);
    char detail[512];
    std::snprintf(detail, sizeof detail,
                  "workers=%zu first_error=%d final_error=%d cancel_after_error=%d "
                  "s2_runs=%d s2_threw=%d sink_runs=%d s1_done=%d stray_failed=%d "
                  "s2_not_done=%d sink_not_done=%d ready=%zu owned=%zu ran=%d "
                  "quiescent=%d",
                  workers, static_cast<int>(error_after_first.load()),
                  static_cast<int>(graph.error()), static_cast<int>(cancel_after_error),
                  stage2_runs.load(), stage2_threw.load(), sink_runs.load(),
                  static_cast<int>(stage1_completed), static_cast<int>(stray_failed),
                  static_cast<int>(stage2_not_done), static_cast<int>(sink_not_done),
                  graph.ready_transitions(), graph.owned_publication_bytes(),
                  static_cast<int>(ran), static_cast<int>(graph.quiescent()));
    const bool ok = error_after_first.load() == GraphError::Allocation &&
                    graph.error() == GraphError::Allocation &&
                    !cancel_after_error && stage2_consistent && sink_runs.load() == 0 &&
                    stage1_completed && stray_failed && stage2_not_done &&
                    sink_not_done && graph.ready_transitions() == 3 &&
                    graph.owned_publication_bytes() == kPlaneBytes && !ran &&
                    graph.quiescent();
    required("T6-C-first-error-stays-sticky-across-stages", ok, detail);
}

// ---------------------------------------------------------------------------
// T6-D: run() joins every worker. Three independent gated chains are canceled
// while their stage-2 callbacks are live. Right after run() returns no callback
// may still be active, every started stage-2 callback must have returned, no
// sink may have run, every worker must be drained, and only the stage-1 copies
// that completed before the cancel may remain owned. A later observation window
// must see no further callback entry.
// ---------------------------------------------------------------------------
void rule_run_joins_every_worker(std::size_t workers) {
    struct ActiveGuard {
        std::atomic<int>& active;
        explicit ActiveGuard(std::atomic<int>& counter) : active(counter) {
            active.fetch_add(1);
        }
        ~ActiveGuard() { active.fetch_sub(1); }
    };
    std::atomic<int> active{0};
    std::atomic<int> entered{0};
    std::atomic<int> stage2_returns{0};
    std::atomic<int> sink_runs{0};
    std::atomic<int> plane_refused{0}, plane_unexpectedly_accepted{0};
    std::array<Gate, 3> gates;
    std::array<PlaneBuffer, 3> stage1_planes;
    std::array<PlaneBuffer, 3> stage2_planes;
    for (std::size_t ch = 0; ch < 3; ++ch) {
        stage1_planes[ch].fill(static_cast<std::int16_t>(100 + ch));
        stage2_planes[ch].fill(static_cast<std::int16_t>(-100 - ch));
    }

    std::vector<TaskSpec> tasks;
    for (std::uint32_t ch = 0; ch < 3; ++ch) {
        const std::uint32_t channel = ch;
        tasks.push_back({stage1_key(channel), {},
                         [&, channel](const TaskContext& context) {
                             ActiveGuard guard(active);
                             (void)context.publish_plane(stage1_planes[channel].data,
                                                         kPlaneBytes, kWidth, kHeight,
                                                         kPitch);
                         },
                         {[] { return true; }}});
    }
    for (std::uint32_t ch = 0; ch < 3; ++ch) {
        const std::uint32_t channel = ch;
        tasks.push_back({stage2_key(channel), {stage1_key(channel)},
                         [&, channel](const TaskContext& context) {
                             ActiveGuard guard(active);
                             entered.fetch_add(1);
                             gates[channel].hold();
                             if (context.cancellation_requested()) {
                                 if (context.publish_plane(stage2_planes[channel].data,
                                                           kPlaneBytes, kWidth, kHeight,
                                                           kPitch))
                                     ++plane_unexpectedly_accepted;
                                 else
                                     ++plane_refused;
                             }
                             stage2_returns.fetch_add(1);
                         },
                         {[] { return true; }}});
    }
    for (std::uint32_t ch = 0; ch < 3; ++ch) {
        const std::uint32_t channel = ch;
        tasks.push_back({sink_key(channel), {stage2_key(channel)},
                         [&](const TaskContext& context) {
                             ActiveGuard guard(active);
                             ++sink_runs;
                             static constexpr unsigned char token = 1;
                             (void)context.publish(&token, sizeof(token));
                         },
                         {[] { return true; }}});
    }

    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, std::move(tasks));
    bool ran = true;
    std::thread runner([&] { ran = graph.run(workers); });
    const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(10);
    while (entered.load() == 0 && std::chrono::steady_clock::now() < until)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    const bool saw = entered.load() > 0;
    const bool canceled = saw && graph.cancel(kGeneration);
    for (auto& gate : gates) gate.release.store(true);
    runner.join();

    const int active_after_join = active.load();
    const int entries = entered.load();
    const int returns = stage2_returns.load();
    const int sinks = sink_runs.load();
    std::size_t completed_stage1 = 0;
    bool all_terminal = true;
    for (std::size_t ch = 0; ch < 3; ++ch)
        if (graph.state(ch) == TaskState::Completed) ++completed_stage1;
    for (std::size_t node = 0; node < 9; ++node) {
        const TaskState state = graph.state(node);
        if (state == TaskState::Pending || state == TaskState::Ready ||
            state == TaskState::Running)
            all_terminal = false;
    }
    // Observe a short window after join: no callback may enter or exit anymore.
    std::this_thread::sleep_for(std::chrono::milliseconds(20));
    const bool quiet_after_join = active.load() == 0 && entered.load() == entries &&
                                  stage2_returns.load() == returns &&
                                  sink_runs.load() == sinks;
    char detail[512];
    std::snprintf(detail, sizeof detail,
                  "workers=%zu saw=%d canceled=%d active=%d entered=%d returns=%d "
                  "sinks=%d refused=%d accepted_after_cancel=%d completed_s1=%zu owned=%zu "
                  "terminal=%d quiet=%d error=%d ran=%d quiescent=%d",
                  workers, static_cast<int>(saw), static_cast<int>(canceled),
                  active_after_join, entries, returns, sinks, plane_refused.load(),
                  plane_unexpectedly_accepted.load(), completed_stage1,
                  graph.owned_publication_bytes(), static_cast<int>(all_terminal),
                  static_cast<int>(quiet_after_join), static_cast<int>(graph.error()),
                  static_cast<int>(ran), static_cast<int>(graph.quiescent()));
    const bool ok = saw && canceled && active_after_join == 0 && entries >= 1 &&
                    returns == entries && sinks == 0 && plane_refused.load() == entries &&
                    plane_unexpectedly_accepted.load() == 0 && all_terminal &&
                    graph.owned_publication_bytes() == completed_stage1 * kPlaneBytes &&
                    quiet_after_join && graph.error() == GraphError::Canceled && !ran &&
                    graph.quiescent();
    required("T6-D-run-joins-every-worker", ok, detail);
}

// ---------------------------------------------------------------------------
// T6-E: positive control. Same keys, extent, pitch and plane shapes as T6-A/B,
// without a cancel. Stage 2 must admit stage 1's typed plane and untyped
// version, the sink must admit stage 2's plane, and all three nodes complete.
// ---------------------------------------------------------------------------
void rule_chain_completes_without_cancel(std::size_t workers) {
    std::atomic<int> stage1_accepted{0}, stage2_accepted{0};
    std::atomic<int> stage2_view_bad{0}, sink_view_bad{0}, sink_runs{0};
    PlaneBuffer stage1_plane, stage2_plane;
    stage1_plane.fill(1234);
    stage2_plane.fill(-4321);

    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{stage1_key(), {},
          [&](const TaskContext& context) {
              if (context.publish_plane(stage1_plane.data, kPlaneBytes, kWidth,
                                        kHeight, kPitch))
                  ++stage1_accepted;
          },
          {[] { return true; }}},
         {stage2_key(), {stage1_key()},
          [&](const TaskContext& context) {
              const PlaneIdentity expected{kGeneration, 0, 4, 0, 0, 0, kWidth, kHeight,
                                           kPitch};
              const PlaneView view = context.input_plane(0, expected);
              const BufferVersion bytes = context.input(0);
              std::int16_t first = 0;
              if (bytes.valid() && bytes.bytes >= 2) std::memcpy(&first, bytes.data, 2);
              if (!view.valid() || view.version != 1 ||
                  view.sample != PlaneSample::Signed16LittleEndian ||
                  view.wavelet != 4 || view.band != 0 || view.channel != 0 ||
                  !bytes.valid() || !(bytes.generation == kGeneration) ||
                  bytes.version != 1 || bytes.bytes != kPlaneBytes || first != 1234)
                  ++stage2_view_bad;
              PlaneIdentity foreign = expected;
              foreign.generation.value++;
              if (context.input_plane(0, foreign).valid()) ++stage2_view_bad;
              if (context.publish_plane(stage2_plane.data, kPlaneBytes, kWidth, kHeight,
                                        kPitch))
                  ++stage2_accepted;
          },
          {[] { return true; }}},
         {sink_key(), {stage2_key()},
          [&](const TaskContext& context) {
              ++sink_runs;
              const PlaneIdentity expected{kGeneration, 0, 4, 1, 0, 0, kWidth, kHeight,
                                           kPitch};
              const PlaneView view = context.input_plane(0, expected);
              std::int16_t first = 0;
              if (view.valid())
                  std::memcpy(&first, static_cast<const unsigned char*>(view.data), 2);
              if (!view.valid() || view.version != 1 || view.wavelet != 4 ||
                  view.band != 1 || first != -4321)
                  ++sink_view_bad;
              static constexpr unsigned char token = 0x33;
              if (!context.publish(&token, sizeof(token))) ++sink_view_bad;
          },
          {[] { return true; }}}});

    const bool ran = graph.run(workers);
    const bool all_completed = graph.state(0) == TaskState::Completed &&
                               graph.state(1) == TaskState::Completed &&
                               graph.state(2) == TaskState::Completed;
    char detail[512];
    std::snprintf(detail, sizeof detail,
                  "workers=%zu ran=%d error=%d completed=%d s1_acc=%d s2_acc=%d "
                  "s2_view_bad=%d sink_view_bad=%d sink_runs=%d ready=%zu owned=%zu "
                  "expected_owned=%zu quiescent=%d",
                  workers, static_cast<int>(ran), static_cast<int>(graph.error()),
                  static_cast<int>(all_completed), stage1_accepted.load(),
                  stage2_accepted.load(), stage2_view_bad.load(), sink_view_bad.load(),
                  sink_runs.load(), graph.ready_transitions(),
                  graph.owned_publication_bytes(), 2 * kPlaneBytes + 1,
                  static_cast<int>(graph.quiescent()));
    const bool ok = ran && graph.error() == GraphError::None && all_completed &&
                    stage1_accepted.load() == 1 && stage2_accepted.load() == 1 &&
                    stage2_view_bad.load() == 0 && sink_view_bad.load() == 0 &&
                    sink_runs.load() == 1 && graph.ready_transitions() == 3 &&
                    graph.owned_publication_bytes() == 2 * kPlaneBytes + 1 &&
                    graph.quiescent();
    required("T6-E-chain-completes-without-cancel", ok, detail);
}

} // namespace

int main(int argc, char** argv) {
    std::size_t workers = 1;
    if (argc > 1) workers = static_cast<std::size_t>(std::strtoul(argv[1], nullptr, 10));
    if (workers == 0 || workers > 16) {
        std::printf("usage: %s [workers 1..16]\n", argv[0]);
        return 2;
    }
    std::printf("INFO workers=%zu synthetic T6 two-stage chain cancellation only\n",
                 workers);
    rule_cancel_between_stages_publishes_nothing(workers);
    rule_failed_producer_never_readies_downstream(workers);
    rule_first_error_stays_sticky_across_stages(workers);
    rule_run_joins_every_worker(workers);
    rule_chain_completes_without_cancel(workers);
    std::printf("SUMMARY %d rule(s) hold, %d broken\n", holds, failures);
    if (failures) {
        std::printf("SCHEDULER-T6 FAIL\n");
        return 1;
    }
    std::printf("SCHEDULER-T6 PASS\n");
    return 0;
}
