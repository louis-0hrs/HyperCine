// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S2 liveness for the synthetic scheduler (issue #195).
//
// Rule: once an admitted run() has returned -- success (true) or abort
// (false) -- no node is left non-terminal. Every node is Completed, Failed
// or Canceled, none is Pending/Ready/Running, and quiescent() is true.
//
// "Admitted" is the narrow definition: run(0), run(17) and a second run()
// are rejected in front of the first worker and are not an executed run, so
// this gate does not claim terminality for them; the retry fixture in
// tests/test_decode_task_graph.cpp guards those separately.
//
// Every fixture below is an S2 topology shape taken from the existing
// scheduler gates (linear chain, fan-in, multi-channel fan-in/fan-out,
// uncontracted pool, silent producer, false predicate, throwing producer,
// bounded consumer wait, cancel before/while running, corrupt predecessor
// count, worker-storage allocation failure, nested run). Each is executed at
// 1/2/4/16 workers, in both arms, so a completion that is silently
// discarded or a job left in the ready queue is observable as a stranded
// node instead of a green run.
//
// A BROKEN line exits non-zero. There is no partial pass.
#include "decode_task_graph.h"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <mutex>
#include <new>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace hypercine::detail {
// Test-only access. The header declares this struct as a friend of
// DecodeTaskGraph; only what this gate needs is exposed -- the node count,
// so the liveness rule can iterate over every node, and the corrupt
// predecessor count used by the fail-closed fixture.
struct DecodeTaskGraphTestAccess {
    static std::size_t node_count(const DecodeTaskGraph& graph) {
        return graph.nodes_.size();
    }
    static void corrupt_predecessor_count(DecodeTaskGraph& graph, std::size_t node) {
        std::lock_guard<std::mutex> lock(graph.mutex_);
        graph.nodes_.at(node).remaining = 0;
    }
};
} // namespace hypercine::detail

// Real allocation failure on the controlling thread only. Workers keep the
// default allocator, exactly as in tests/test_decode_task_graph.cpp, so the
// worker-storage fixture measures run()'s own failure path.
thread_local long allocation_budget = -1;
void* operator new(std::size_t size) {
    if (allocation_budget == 0) throw std::bad_alloc();
    if (allocation_budget > 0) --allocation_budget;
    if (void* p = std::malloc(size ? size : 1)) return p;
    throw std::bad_alloc();
}
void operator delete(void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }

namespace {

using namespace hypercine::detail;

const Generation kGeneration{11, 2, 195};

TaskKey key(std::uint32_t band, std::uint32_t channel = 0) {
    return {channel, 0, 0, 0, band};
}

int failures = 0;
int rules = 0;

bool terminal(TaskState state) {
    return state == TaskState::Completed || state == TaskState::Failed ||
           state == TaskState::Canceled;
}

const char* name(TaskState state) {
    switch (state) {
        case TaskState::Pending: return "Pending";
        case TaskState::Ready: return "Ready";
        case TaskState::Running: return "Running";
        case TaskState::Completed: return "Completed";
        case TaskState::Failed: return "Failed";
        case TaskState::Canceled: return "Canceled";
    }
    return "unknown";
}

// A publish that is refused because the generation was already stopped is not
// a callback failure; it is the expected outcome of an aborted run. A refusal
// with the generation still live is a real failure and is reported.
void publish_token(const TaskContext& context) {
    static constexpr unsigned char token = 1;
    if (!context.publish(&token, 1) && !context.cancellation_requested())
        throw std::runtime_error("token publish failed");
}

// The rule itself. `expect_success` is what the fixture claims: a successful
// run must report every node Completed; an aborted run must report a failure
// and every node terminal (some nodes may already have Completed before the
// abort, so Completed is not required to be zero).
void require_no_stranded(const char* rule, DecodeTaskGraph& graph,
                         std::size_t workers, bool ran, bool expect_success) {
    ++rules;
    const std::size_t count = DecodeTaskGraphTestAccess::node_count(graph);
    std::size_t stranded = 0, completed = 0;
    std::string states;
    for (std::size_t i = 0; i < count; ++i) {
        const TaskState state = graph.state(i);
        if (!terminal(state)) {
            ++stranded;
            states += " STRANDED[";
            states += std::to_string(i);
            states += "]=";
            states += name(state);
        }
        if (state == TaskState::Completed) ++completed;
        if (!states.empty()) states += ",";
        states += name(state);
    }
    if (states.empty()) states = "-";

    const bool ran_matches =
        expect_success ? (ran && graph.error() == GraphError::None &&
                          completed == count)
                       : (!ran && graph.error() != GraphError::None);
    const bool holds = graph.quiescent() && stranded == 0 && ran_matches;
    char detail[768];
    std::snprintf(detail, sizeof(detail),
                  "workers=%zu run=%d error=%d quiescent=%d stranded=%zu/%zu "
                  "completed=%zu states=%s",
                  workers, static_cast<int>(ran), static_cast<int>(graph.error()),
                  static_cast<int>(graph.quiescent()), stranded, count, completed,
                  states.c_str());
    if (holds) {
        std::printf("RULE %s HOLDS %s\n", rule, detail);
        return;
    }
    ++failures;
    std::printf("RULE %s BROKEN %s\n", rule, detail);
}

// 1 -- linear chain. Each node publishes, the next consumes; a completion
// that is discarded after publish() would strand the tail.
void fixture_chain(std::size_t workers) {
    std::atomic<int> runs{0};
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {},
                            [&](const TaskContext& context) {
                                ++runs;
                                publish_token(context);
                            }},
                           {key(2), {key(1)},
                            [&](const TaskContext& context) {
                                ++runs;
                                publish_token(context);
                            }},
                           {key(3), {key(2)}, [&](const TaskContext& context) {
                                ++runs;
                                publish_token(context);
                            }}});
    const bool ran = graph.run(workers);
    require_no_stranded("L1-chain", graph, workers, ran, true);
    if (runs.load() != 3) {
        ++failures;
        std::printf("RULE L1-chain BROKEN callbacks ran=%d (expected 3)\n", runs.load());
    }
}

// 2 -- fan-in. Three roots publish, one consumer waits on all three. A
// predecessor count that is decremented without reaching Ready would strand
// the consumer while the roots have Completed.
void fixture_fan_in(std::size_t workers) {
    std::atomic<int> runs{0};
    const auto produce = [&](const TaskContext& context) {
        ++runs;
        publish_token(context);
    };
    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{key(1), {}, produce},
         {key(2), {}, produce},
         {key(3), {}, produce},
         {key(4), {key(1), key(2), key(3)},
          [&](const TaskContext& context) {
              for (std::size_t i = 0; i < 3; ++i)
                  context.wait_for_input(i, std::chrono::milliseconds(2000));
              ++runs;
              publish_token(context);
          }}});
    const bool ran = graph.run(workers);
    require_no_stranded("L2-fan-in", graph, workers, ran, true);
    if (runs.load() != 4) {
        ++failures;
        std::printf("RULE L2-fan-in BROKEN callbacks ran=%d (expected 4)\n", runs.load());
    }
}

// 3 -- multi-channel fan-in/fan-out: three channels times three bands,
// one join per channel, one channel join. A wide, shallow graph at 16
// workers; a node left in the ready queue at the end is stranded.
void fixture_multi_channel(std::size_t workers) {
    std::vector<TaskSpec> tasks;
    for (std::uint32_t c = 0; c < 3; ++c) {
        for (std::uint32_t band = 1; band <= 3; ++band) {
            tasks.push_back({key(band, c), {},
                             [](const TaskContext& context) { publish_token(context); }});
        }
        tasks.push_back(
            {key(8, c),
             {key(1, c), key(2, c), key(3, c)},
             [](const TaskContext& context) {
                 for (std::size_t i = 0; i < 3; ++i)
                     context.wait_for_input(i, std::chrono::milliseconds(2000));
                 publish_token(context);
             }});
    }
    tasks.push_back({key(9),
                     {key(8, 0), key(8, 1), key(8, 2)},
                     [](const TaskContext& context) {
                         for (std::size_t i = 0; i < 3; ++i)
                             context.wait_for_input(i, std::chrono::milliseconds(2000));
                         publish_token(context);
                     }});
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, std::move(tasks));
    const bool ran = graph.run(workers);
    require_no_stranded("L3-multi-channel", graph, workers, ran, true);
}

// 4 -- uncontracted pool: GraphLimits::require_published_output = false.
// Such a graph Completes without a buffer; it still has to drain.
void fixture_uncontracted_pool(std::size_t workers) {
    std::atomic<int> runs{0};
    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{key(1), {}, [&](const TaskContext&) { ++runs; }},
         {key(2), {key(1)}, [&](const TaskContext&) { ++runs; }}},
        {4096, 65536, false});
    const bool ran = graph.run(workers);
    require_no_stranded("L4-uncontracted-pool", graph, workers, ran, true);
    if (runs.load() != 2 || graph.uncontracted_tasks() != 2) {
        ++failures;
        std::printf("RULE L4-uncontracted-pool BROKEN callbacks ran=%d uncontracted=%zu\n",
                    runs.load(), graph.uncontracted_tasks());
    }
}

// 5 -- silent producer, no predicate. OutputNotPublished fails the tail;
// the tail must be terminal, not Pending.
void fixture_noop_producer(std::size_t workers) {
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {}, [](const TaskContext&) {}},
                           {key(2), {key(1)}, [](const TaskContext&) {}}});
    const bool ran = graph.run(workers);
    require_no_stranded("L5-noop-producer", graph, workers, ran, false);
}

// 6 -- producer publishes but its predicate is false. Same fail-closed
// path, different trigger; the tail must still be terminal.
void fixture_false_predicate(std::size_t workers) {
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {}, publish_token, {[] { return false; }}},
                           {key(2), {key(1)}, publish_token},
                           {key(3), {key(2)}, publish_token}});
    const bool ran = graph.run(workers);
    require_no_stranded("L6-false-predicate", graph, workers, ran, false);
}

// 7 -- producer throws. Its dependents must be Failed at return, not
// Pending and not waiting on an edge that will never be published.
void fixture_producer_throws(std::size_t workers) {
    std::atomic<int> dependents{0};
    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{key(1), {},
          [](const TaskContext&) { throw std::runtime_error("synthetic"); }},
         {key(2), {key(1)}, [&](const TaskContext& context) {
              ++dependents;
              publish_token(context);
          }},
         {key(3), {key(2)}, [&](const TaskContext& context) {
              ++dependents;
              publish_token(context);
          }}});
    const bool ran = graph.run(workers);
    require_no_stranded("L7-producer-throws", graph, workers, ran, false);
    if (dependents.load() != 0) {
        ++failures;
        std::printf("RULE L7-producer-throws BROKEN dependents ran=%d (expected 0)\n",
                    dependents.load());
    }
}

// 8 -- bounded consumer wait expires. In an uncontracted pool a producer
// Completes without a buffer, so its edge is permanently unpublished: the
// consumer becomes Ready and its bounded wait must throw PublicationTimeout.
// That is the reachable Timeout arm through run() -- a held producer cannot
// produce it, because the consumer is only Ready after the producer
// Completes. The consumer must end terminal, not Running on a dead edge.
void fixture_consumer_timeout(std::size_t workers) {
    std::atomic<int> consumer_runs{0};
    DecodeTaskGraph graph(
        kGeneration, GraphProfile::Synthetic,
        {{key(1), {}, [](const TaskContext&) { /* completes, publishes nothing */ }},
         {key(2), {key(1)},
          [&](const TaskContext& context) {
              context.wait_for_input(0, std::chrono::milliseconds(5));
              ++consumer_runs;
          }},
         {key(3), {key(2)},
          [&](const TaskContext& context) {
              context.wait_for_input(0, std::chrono::milliseconds(5));
              ++consumer_runs;
          }}},
        {4096, 65536, false});
    const bool ran = graph.run(workers);
    require_no_stranded("L8-consumer-timeout", graph, workers, ran, false);
    if (consumer_runs.load() != 0 || graph.error() != GraphError::Timeout) {
        ++failures;
        std::printf("RULE L8-consumer-timeout BROKEN consumer_runs=%d error=%d "
                    "(expected 0, %d Timeout)\n",
                    consumer_runs.load(), static_cast<int>(graph.error()),
                    static_cast<int>(GraphError::Timeout));
    }
}

// 9 -- cancel before run. run() finds no runnable node and returns false;
// every node must be Canceled, none Pending.
void fixture_cancel_before_run(std::size_t workers) {
    std::atomic<int> runs{0};
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {}, [&](const TaskContext&) { ++runs; }}});
    const bool cancelled = graph.cancel(kGeneration);
    const bool ran = graph.run(workers);
    require_no_stranded("L9-cancel-before-run", graph, workers, ran, false);
    if (!cancelled || runs.load() != 0) {
        ++failures;
        std::printf("RULE L9-cancel-before-run BROKEN cancel=%d ran_callbacks=%d\n",
                    static_cast<int>(cancelled), runs.load());
    }
}

// A one-shot gate: the fixture holds its callback until this thread releases
// it, so cancel/timeout is issued from outside the graph at a defined point.
struct Gate {
    std::mutex mutex;
    std::condition_variable changed;
    bool entered = false, released = false;
    void hold() {
        std::unique_lock<std::mutex> lock(mutex);
        entered = true;
        changed.notify_all();
        if (!changed.wait_for(lock, std::chrono::seconds(3), [&] { return released; }))
            throw std::runtime_error("producer gate timed out");
    }
    bool await_entry() {
        std::unique_lock<std::mutex> lock(mutex);
        return changed.wait_for(lock, std::chrono::seconds(3), [&] { return entered; });
    }
    void release() {
        std::lock_guard<std::mutex> lock(mutex);
        released = true;
        changed.notify_all();
    }
};

// 10 -- cancel while a callback is inside the graph. The callback is
// released afterwards; its completion must not reopen the node, and the
// queued successor must be Canceled rather than left Ready.
void fixture_cancel_while_running(std::size_t workers) {
    Gate gate;
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {},
                            [&](const TaskContext& context) {
                                gate.hold();
                                publish_token(context);
                            }},
                           {key(2), {key(1)}, publish_token}});
    bool ran = false;
    std::thread runner([&] { ran = graph.run(workers); });
    const bool entered = gate.await_entry();
    const bool cancelled = entered && graph.cancel(kGeneration);
    gate.release();
    runner.join();
    if (!entered || !cancelled) {
        ++failures;
        std::printf("RULE L10-cancel-while-running BROKEN entered=%d cancelled=%d\n",
                    static_cast<int>(entered), static_cast<int>(cancelled));
    }
    require_no_stranded("L10-cancel-while-running", graph, workers, ran, false);
}

// 11 -- impossible predecessor count. run() records InvalidGraph from the
// worker; the caused node and every remaining node must be terminal.
void fixture_impossible_predecessor(std::size_t workers) {
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {}, publish_token},
                           {key(2), {key(1)}, publish_token},
                           {key(3), {key(2)}, publish_token}});
    DecodeTaskGraphTestAccess::corrupt_predecessor_count(graph, 1);
    const bool ran = graph.run(workers);
    require_no_stranded("L11-impossible-predecessor", graph, workers, ran, false);
}

// 12 -- allocation failure while run() starts its workers. The failure is
// recorded before any node Completed; every node must be Canceled, not
// Pending.
struct Budget {
    explicit Budget(long n) { allocation_budget = n; }
    ~Budget() { allocation_budget = -1; }
};

void fixture_worker_allocation_failure(std::size_t workers) {
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {}, publish_token},
                           {key(2), {key(1)}, publish_token}});
    bool ran = false;
    {
        Budget fault(0);
        ran = graph.run(workers);
    }
    require_no_stranded("L12-worker-allocation", graph, workers, ran, false);
}

// 13 -- nested run(). The inner run is rejected in front of a second
// worker; the outer run still has to drain every node.
void fixture_nested_run(std::size_t workers) {
    DecodeTaskGraph* self = nullptr;
    std::atomic<bool> inner_rejected{false};
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic,
                          {{key(1), {},
                            [&](const TaskContext& context) {
                                inner_rejected = !self->run(1);
                                publish_token(context);
                            }},
                           {key(2), {key(1)}, publish_token}});
    self = &graph;
    const bool ran = graph.run(workers);
    require_no_stranded("L13-nested-run", graph, workers, ran, true);
    if (!inner_rejected.load()) {
        ++failures;
        std::printf("RULE L13-nested-run BROKEN the second run() was admitted\n");
    }
}

void fixtures(std::size_t workers) {
    fixture_chain(workers);
    fixture_fan_in(workers);
    fixture_multi_channel(workers);
    fixture_uncontracted_pool(workers);
    fixture_noop_producer(workers);
    fixture_false_predicate(workers);
    fixture_producer_throws(workers);
    fixture_consumer_timeout(workers);
    fixture_cancel_before_run(workers);
    fixture_cancel_while_running(workers);
    fixture_impossible_predecessor(workers);
    fixture_worker_allocation_failure(workers);
    fixture_nested_run(workers);
}

} // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "usage: test_scheduler_progress_195 <workers>\n");
        return 2;
    }
    std::size_t workers = 0;
    try {
        workers = std::stoul(argv[1]);
    } catch (...) {
        std::fprintf(stderr, "FAIL invalid worker count '%s'\n", argv[1]);
        return 2;
    }
    if (workers != 1 && workers != 2 && workers != 4 && workers != 16) {
        std::fprintf(stderr, "FAIL unsupported worker count %zu\n", workers);
        return 2;
    }
    try {
        fixtures(workers);
    } catch (const std::exception& error) {
        std::printf("RULE L0-fixture-threw BROKEN %s\n", error.what());
        return 1;
    } catch (...) {
        std::printf("RULE L0-fixture-threw BROKEN unknown exception\n");
        return 1;
    }
    if (failures != 0) {
        std::printf("SCHEDULER-PROGRESS-195 FAIL rules=%d broken=%d workers=%zu\n",
                    rules, failures, workers);
        return 1;
    }
    std::printf("SCHEDULER-PROGRESS-195 PASS rules=%d workers=%zu\n", rules, workers);
    return 0;
}
