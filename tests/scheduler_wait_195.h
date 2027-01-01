// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Shared bounded wait for the RCA-195 scheduler gates (issue #195 S3).
//
// The graph itself parks on a condition variable, so the gate that exists to
// prove "beyond diagnostic spin" must not itself burn a core in a
// std::this_thread::yield() loop. The wait below is a bounded predicate wait
// on a condition variable: the waiting thread parks between checks.
//
// The graph exposes no completion notification for an arbitrary predicate, so
// each step is a timed wait (1 ms) on a local condition variable; the total
// wait is still bounded by the caller's budget. The measurements that pin
// this property live in tests/decode_task_graph/test_scheduler_no_spin_195.cpp.
#ifndef HYPERCINE_TESTS_SCHEDULER_WAIT_195_H
#define HYPERCINE_TESTS_SCHEDULER_WAIT_195_H

#include <chrono>
#include <condition_variable>
#include <mutex>

namespace hypercine::rca195 {

// Bounded wait for a predicate. Returns true when the predicate held within
// the budget, false on timeout. The budget covers the whole wait, not one step.
template <typename Predicate>
bool wait_until(Predicate predicate, std::chrono::steady_clock::duration limit) {
    const auto deadline = std::chrono::steady_clock::now() + limit;
    std::mutex mutex;
    std::condition_variable condition;
    std::unique_lock<std::mutex> lock(mutex);
    while (!predicate()) {
        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) return false;
        const auto step = deadline - now;
        condition.wait_for(lock, step < std::chrono::milliseconds(1)
                                    ? step
                                    : std::chrono::milliseconds(1));
    }
    return true;
}

// Second-granularity form used by the S3 cancel handshake and the S6 witness
// waits. A handshake that cannot complete fails its rule instead of wedging
// the gate.
template <typename Predicate>
bool wait_for(Predicate predicate, int seconds) {
    return wait_until(predicate, std::chrono::seconds(seconds));
}

}  // namespace hypercine::rca195

#endif  // HYPERCINE_TESTS_SCHEDULER_WAIT_195_H
