// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Synthetic premature-read A/B for the #160 S3 slice (task graph only).
// This is not a decoder, not a GoPro/CFHD bitstream and not a pixel oracle.
//
// T1/T2/T4 already cover the graph-owned copy and the version release-store.
// This test models the remaining readiness shape: a consumer that does not
// require band 0 completion may run as soon as band 1 exists, look at the
// band-0 version before its release-store and read its pre-existing (stale)
// plane. With band 0 declared as an input and waited for, the stale read is
// gone and the fresh graph-owned plane is read. Deliberately removing that
// band-0 requirement restores the stale read as the induced positive control.
//
// The producer is held inside publish_plane() by the existing fault-injection
// seam, after the payload record and before the version release-store. The seam
// runs with the graph mutex held, so the premature reader is lock-free and
// does not call back into the graph.

#include "decode_task_graph.h"

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <limits>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace hypercine::detail {
struct DecodeTaskGraphTestAccess {
    static std::size_t find_node(const DecodeTaskGraph& g, const TaskKey& key) {
        for (std::size_t i = 0; i < g.nodes_.size(); ++i)
            if (g.nodes_[i].task.key == key) return i;
        return std::numeric_limits<std::size_t>::max();
    }
    static std::uint64_t version_acquire(const DecodeTaskGraph& g, std::size_t node) {
        if (node >= g.nodes_.size()) return 0;
        return g.nodes_[node].version.load(std::memory_order_acquire);
    }
    static const void* payload_after_acquire(const DecodeTaskGraph& g, std::size_t node,
                                            std::size_t* bytes) {
        *bytes = 0;
        if (node >= g.nodes_.size()) return nullptr;
        const auto version = g.nodes_[node].version.load(std::memory_order_acquire);
        if (version == 0) return nullptr;
        if (!(g.nodes_[node].published_generation == g.generation_)) return nullptr;
        *bytes = g.nodes_[node].payload_bytes.load(std::memory_order_relaxed);
        return g.nodes_[node].payload.load(std::memory_order_relaxed);
    }
};
}  // namespace hypercine::detail

namespace {

using namespace hypercine::detail;

const Generation kGen{160, 16, 1};
constexpr std::uint32_t kWidth = 16;
constexpr std::uint32_t kHeight = 4;
constexpr std::size_t kPitch = 32;
constexpr std::size_t kBytes = kPitch * kHeight;
constexpr std::size_t kSamples = kBytes / sizeof(std::int16_t);
constexpr std::size_t kNoNode = std::numeric_limits<std::size_t>::max();

int failures = 0;
int holds = 0;

void required(const char* rule, bool ok, const std::string& detail) {
    if (ok) {
        ++holds;
        std::printf("RULE %s HOLDS %s\n", rule, detail.c_str());
        return;
    }
    ++failures;
    std::printf("RULE %s BROKEN %s\n", rule, detail.c_str());
}

bool wait_until(const std::function<bool()>& predicate, int milliseconds) {
    const auto deadline =
        std::chrono::steady_clock::now() + std::chrono::milliseconds(milliseconds);
    while (!predicate()) {
        if (std::chrono::steady_clock::now() >= deadline) return false;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    return true;
}

std::int16_t fresh_sample(std::uint32_t band, std::size_t index) {
    return static_cast<std::int16_t>(1000 + static_cast<int>(band) * 1000 +
                                    static_cast<int>(index % 89));
}

std::int16_t stale_sample(std::size_t index) {
    return static_cast<std::int16_t>(30000 - static_cast<int>(index % 43));
}

struct alignas(32) HostPlane {
    std::int16_t samples[kSamples]{};
};

void fill_fresh(HostPlane& plane, std::uint32_t band) {
    for (std::size_t i = 0; i < kSamples; ++i) plane.samples[i] = fresh_sample(band, i);
}

void fill_stale(HostPlane& plane) {
    for (std::size_t i = 0; i < kSamples; ++i) plane.samples[i] = stale_sample(i);
}

bool matches_fresh(const std::int16_t* samples, std::size_t bytes, std::uint32_t band) {
    if (samples == nullptr || bytes != kBytes) return false;
    for (std::size_t i = 0; i < kSamples; ++i)
        if (samples[i] != fresh_sample(band, i)) return false;
    return true;
}

bool matches_stale(const std::int16_t* samples, std::size_t bytes) {
    if (samples == nullptr || bytes != kBytes) return false;
    for (std::size_t i = 0; i < kSamples; ++i)
        if (samples[i] != stale_sample(i)) return false;
    return true;
}

TaskKey plane_key(std::uint32_t channel, std::uint32_t level, std::uint32_t band,
                  std::uint32_t frame = 0) {
    return {channel, /*transform=*/0, level, frame, band};
}

PlaneIdentity identity_for(std::uint32_t band) {
    PlaneIdentity id;
    id.generation = kGen;
    id.channel = 0;
    id.wavelet = 5;
    id.band = band;
    id.transform = 0;
    id.frame = 0;
    id.width = kWidth;
    id.height = kHeight;
    id.pitch = kPitch;
    return id;
}

bool owned_fresh(const DecodeTaskGraph& graph, std::size_t node, std::uint32_t band) {
    std::size_t bytes = 0;
    const void* raw =
        DecodeTaskGraphTestAccess::payload_after_acquire(graph, node, &bytes);
    if (raw == nullptr) return false;
    return matches_fresh(static_cast<const std::int16_t*>(raw), bytes, band);
}

struct Hold {
    std::atomic<bool> entered{false};
    std::atomic<bool> release{false};
    std::atomic<bool> consumer_done{false};
    std::atomic<bool> timed_out{false};
};

Hold* active_hold = nullptr;
// Set for the duration of a publish call so the global seam can tell which
// publication it is interrupting without calling back into the graph.
thread_local int tls_publish_scope = -1;

void band0_publish_seam() {
    Hold* hold = active_hold;
    if (!hold || tls_publish_scope != 0) return;
    hold->entered.store(true);
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (!hold->release.load() && !hold->consumer_done.load()) {
        if (std::chrono::steady_clock::now() >= deadline) {
            hold->timed_out.store(true);
            return;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
}

struct CaseResult {
    bool ran = false;
    GraphError error = GraphError::InvalidGraph;
    bool quiescent = false;
    bool seam_entered = false;
    bool seam_timed_out = false;
    bool consumer_ran = false;
    bool consumer_ran_during_hold = false;
    bool version_zero_at_read = false;
    bool version_one_at_read = false;
    bool stale_read = false;
    bool fresh_read = false;
    bool producer_completed = false;
    bool producer_fresh_published = false;
    int bad = 0;
};

CaseResult run_case(std::size_t workers, bool require_band0) {
    CaseResult out;
    HostPlane stale_plane;
    fill_stale(stale_plane);
    Hold hold;
    DecodeTaskGraph* graph_ptr = nullptr;
    std::atomic<int> bad{0};
    std::atomic<int> consumer_runs{0};
    std::atomic<bool> consumer_started{false};
    std::atomic<bool> version_zero{false};
    std::atomic<bool> version_one{false};
    std::atomic<bool> stale_read{false};
    std::atomic<bool> fresh_read{false};
    const TaskKey band0_key = plane_key(0, 5, 0);

    std::vector<TaskSpec> tasks;
    tasks.push_back(TaskSpec{
        band0_key, {},
        [&](const TaskContext& context) {
            HostPlane plane;
            fill_fresh(plane, 0);
            // The seam holds the graph mutex, so the broken-arm consumer
            // must already be inside its callback before band 0 enters the
            // seam; otherwise no second worker could even pop it.
            if (!require_band0 &&
                !wait_until([&] { return consumer_started.load(); }, 3000))
                bad.fetch_add(1);
            tls_publish_scope = 0;
            const bool published =
                context.publish_plane(plane.samples, kBytes, kWidth, kHeight, kPitch);
            tls_publish_scope = -1;
            if (!published) bad.fetch_add(1);
        }});

    // The requirement under test is the declared band-0 input edge plus the
    // wait for its publication. The broken arm deliberately omits both, so its
    // decoder-shaped consumer is an independent root and runs at once.
    std::vector<TaskKey> inputs;
    if (require_band0) inputs = {band0_key};

    tasks.push_back(TaskSpec{
        plane_key(0, 4, 0), std::move(inputs),
        [&](const TaskContext& context) {
            if (require_band0) {
                try {
                    context.wait_for_input(0, std::chrono::milliseconds(5000));
                } catch (...) {
                    bad.fetch_add(1);
                    return;
                }
                const PlaneView p0 = context.input_plane(0, identity_for(0));
                if (p0.valid() && p0.bytes == kBytes) {
                    if (p0.version == 0) version_zero.store(true);
                    if (p0.version == 1) version_one.store(true);
                    const auto* samples = static_cast<const std::int16_t*>(p0.data);
                    if (matches_fresh(samples, p0.bytes, 0)) fresh_read.store(true);
                    if (matches_stale(samples, p0.bytes)) stale_read.store(true);
                }
                if (!(p0.valid() && p0.version != 0 &&
                      matches_fresh(static_cast<const std::int16_t*>(p0.data), p0.bytes, 0)))
                    bad.fetch_add(1);
            } else {
                // Premature read: band 0 is not an input and this consumer
                // does not wait for its release-store. It inspects the
                // version without the graph lock; seeing 0, it reads its
                // pre-existing stale plane instead of a published output.
                consumer_started.store(true);
                if (!wait_until([&] { return hold.entered.load(); }, 3000)) bad.fetch_add(1);
                if (graph_ptr) {
                    const std::size_t node =
                        DecodeTaskGraphTestAccess::find_node(*graph_ptr, band0_key);
                    if (node != kNoNode) {
                        const auto version =
                            DecodeTaskGraphTestAccess::version_acquire(*graph_ptr, node);
                        if (version == 0) {
                            version_zero.store(true);
                            if (matches_stale(stale_plane.samples, kBytes))
                                stale_read.store(true);
                            if (matches_fresh(stale_plane.samples, kBytes, 0))
                                fresh_read.store(true);
                        } else {
                            version_one.store(true);
                            std::size_t bytes = 0;
                            const auto* samples = static_cast<const std::int16_t*>(
                                DecodeTaskGraphTestAccess::payload_after_acquire(
                                    *graph_ptr, node, &bytes));
                            if (matches_fresh(samples, bytes, 0)) fresh_read.store(true);
                            if (matches_stale(samples, bytes)) stale_read.store(true);
                        }
                    } else {
                        bad.fetch_add(1);
                    }
                }
            }
            consumer_runs.fetch_add(1);
            hold.consumer_done.store(true);
            static constexpr unsigned char token = 1;
            tls_publish_scope = 2;
            const bool published = context.publish(&token, sizeof token);
            tls_publish_scope = -1;
            if (!published) bad.fetch_add(1);
        }});

    DecodeTaskGraph graph(kGen, GraphProfile::Synthetic, std::move(tasks));
    graph_ptr = &graph;
    active_hold = &hold;
    DecodeTaskGraph::set_publish_seam(&band0_publish_seam);
    bool ran = false;
    std::atomic<bool> finished{false};
    std::thread runner([&] {
        ran = graph.run(workers);
        finished.store(true);
    });
    const bool entered =
        wait_until([&] { return hold.entered.load() || finished.load(); }, 5000) &&
        hold.entered.load();
    if (require_band0 && entered) {
        // While band 0 is held inside publish_plane the consumer is blocked
        // on the graph mutex; the required input keeps it out until release.
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        out.consumer_ran_during_hold = consumer_runs.load() != 0;
        hold.release.store(true);
    } else if (!entered) {
        hold.release.store(true);
        hold.consumer_done.store(true);
    }
    const bool finished_in_time = wait_until([&] { return finished.load(); }, 5000);
    if (!finished_in_time) {
        hold.release.store(true);
        hold.consumer_done.store(true);
    }
    runner.join();
    DecodeTaskGraph::set_publish_seam(nullptr);
    active_hold = nullptr;

    out.ran = ran;
    out.error = graph.error();
    out.quiescent = graph.quiescent();
    out.seam_entered = hold.entered.load();
    out.seam_timed_out = hold.timed_out.load();
    out.consumer_ran = consumer_runs.load() == 1;
    out.version_zero_at_read = version_zero.load();
    out.version_one_at_read = version_one.load();
    out.stale_read = stale_read.load();
    out.fresh_read = fresh_read.load();
    out.bad = bad.load() + (finished_in_time ? 0 : 1);
    const std::size_t node = DecodeTaskGraphTestAccess::find_node(graph, band0_key);
    out.producer_completed =
        node != kNoNode && graph.state(node) == TaskState::Completed;
    out.producer_fresh_published = node != kNoNode && owned_fresh(graph, node, 0);
    return out;
}

void format_case(const CaseResult& r, char* detail, std::size_t size) {
    std::snprintf(detail, size,
                  "seam=%d timeout=%d consumer=%d during_hold=%d version_zero=%d "
                  "version_one=%d stale_read=%d fresh_read=%d producer_completed=%d "
                  "producer_fresh=%d bad=%d ran=%d error=%d",
                  r.seam_entered ? 1 : 0, r.seam_timed_out ? 1 : 0, r.consumer_ran ? 1 : 0,
                  r.consumer_ran_during_hold ? 1 : 0, r.version_zero_at_read ? 1 : 0,
                  r.version_one_at_read ? 1 : 0, r.stale_read ? 1 : 0, r.fresh_read ? 1 : 0,
                  r.producer_completed ? 1 : 0, r.producer_fresh_published ? 1 : 0, r.bad,
                  r.ran ? 1 : 0, static_cast<int>(r.error));
}

}  // namespace

int main(int argc, char** argv) {
    std::size_t workers = 2;
    if (argc > 1) workers = static_cast<std::size_t>(std::strtoul(argv[1], nullptr, 10));
    if (workers < 2 || workers > 16) {
        std::printf("usage: %s [workers 2..16] (a premature-read race needs at least two workers)\n",
                    argv[0]);
        return 2;
    }
    std::printf("INFO workers=%zu synthetic premature band read, stale vs band-0 requirement only\n",
                workers);

    const CaseResult broken = run_case(workers, /*require_band0=*/false);
    const CaseResult required_case = run_case(workers, /*require_band0=*/true);

    char broken_detail[512];
    char required_detail[512];
    char induced_detail[512];
    format_case(broken, broken_detail, sizeof broken_detail);
    format_case(required_case, required_detail, sizeof required_detail);

    const bool broken_ok =
        broken.ran && broken.error == GraphError::None && broken.quiescent &&
        broken.seam_entered && !broken.seam_timed_out && broken.consumer_ran &&
        broken.version_zero_at_read && !broken.version_one_at_read && broken.stale_read &&
        !broken.fresh_read && !broken.consumer_ran_during_hold &&
        broken.producer_completed && broken.producer_fresh_published && broken.bad == 0;
    required("S3-premature-read-stale", broken_ok,
             broken_ok
                 ? std::string("with band 0 held before its version release, the consumer "
                               "without a band-0 requirement read the stale pre-existing "
                               "plane; the producer's fresh plane was published")
                 : std::string(broken_detail));

    const bool required_ok =
        required_case.ran && required_case.error == GraphError::None &&
        required_case.quiescent && required_case.seam_entered &&
        !required_case.seam_timed_out && required_case.consumer_ran &&
        !required_case.consumer_ran_during_hold && required_case.version_one_at_read &&
        !required_case.version_zero_at_read && required_case.fresh_read &&
        !required_case.stale_read && required_case.producer_completed &&
        required_case.producer_fresh_published && required_case.bad == 0;
    required("S3-band0-required", required_ok,
             required_ok
                 ? std::string("with band 0 declared as an input and waited for, the "
                               "consumer did not run during the hold and read the fresh "
                               "graph-owned plane")
                 : std::string(required_detail));

    std::snprintf(induced_detail, sizeof induced_detail,
                  "broken_requirement stale=%d fresh=%d version_zero=%d; "
                  "required stale=%d fresh=%d version_one=%d",
                  broken.stale_read ? 1 : 0, broken.fresh_read ? 1 : 0,
                  broken.version_zero_at_read ? 1 : 0, required_case.stale_read ? 1 : 0,
                  required_case.fresh_read ? 1 : 0, required_case.version_one_at_read ? 1 : 0);
    const bool induced_ok =
        broken.stale_read && !broken.fresh_read && broken.version_zero_at_read &&
        required_case.fresh_read && !required_case.stale_read &&
        required_case.version_one_at_read && broken.consumer_ran &&
        required_case.consumer_ran;
    // The induced control deliberately breaks the requirement (the broken arm
    // above); the stale read must be present there and absent once restored.
    required("S3-induced-positive", induced_ok, std::string(induced_detail));

    std::printf("SUMMARY %d rule(s) hold, %d broken\n", holds, failures);
    if (failures) {
        std::printf("SCHEDULER-160-S3 FAIL\n");
        return 1;
    }
    std::printf("SCHEDULER-160-S3 PASS\n");
    return 0;
}
