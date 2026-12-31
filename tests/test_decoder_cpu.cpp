// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/decoder.h"
#include "hypercine/research/decode_phase2d.h"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace {

using HyperCine::DecoderWorkerPool;

// Runs one lifecycle scenario under a bounded wait so a pool hang fails the
// test instead of consuming the whole CTest timeout.
bool RunBounded(const char* name, int timeout_ms, const std::function<bool()>& scenario) {
    struct State {
        std::mutex mutex;
        std::condition_variable cv;
        bool finished = false;
        bool passed = false;
    };
    auto state = std::make_shared<State>();
    std::cout << "  scenario " << name << " running\n" << std::flush;
    std::thread runner([state, scenario] {
        const bool passed = scenario();
        {
            std::lock_guard<std::mutex> lock(state->mutex);
            state->finished = true;
            state->passed = passed;
        }
        state->cv.notify_all();
    });

    bool finished = false;
    bool passed = false;
    {
        std::unique_lock<std::mutex> lock(state->mutex);
        finished = state->cv.wait_for(lock, std::chrono::milliseconds(timeout_ms),
                                      [&] { return state->finished; });
        passed = state->passed;
    }
    if (!finished) {
        std::cerr << "FAIL: scenario '" << name << "' hung past " << timeout_ms << " ms\n";
        std::cerr.flush();
        std::_Exit(1);
    }
    runner.join();
    if (!passed) {
        std::cerr << "FAIL: scenario '" << name << "' returned false\n";
        return false;
    }
    std::cout << "  scenario " << name << " PASS\n";
    return true;
}

// Runs a batch and requires every task index to execute exactly once.
bool RunBatchOnce(DecoderWorkerPool& pool, int num_tasks,
                  std::atomic<bool>* abort_flag = nullptr) {
    std::vector<std::atomic<int>> hits(static_cast<size_t>(num_tasks));
    for (auto& hit : hits) hit.store(0, std::memory_order_relaxed);
    pool.ExecuteBatch(
        num_tasks,
        [&](int idx, int) {
            if (idx >= 0 && idx < num_tasks) {
                hits[static_cast<size_t>(idx)].fetch_add(1, std::memory_order_relaxed);
            }
        },
        abort_flag);
    for (auto& hit : hits) {
        if (hit.load(std::memory_order_relaxed) != 1) return false;
    }
    return true;
}

// Lets a freshly spawned worker consume any stale batch state before the next
// submission, matching the restart precondition of the pre-fix crash.
void AllowWorkerStartup() {
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
}

bool MoveAssignActivePool() {
    DecoderWorkerPool destination;
    DecoderWorkerPool source;
    if (!destination.Initialize(1) || !source.Initialize(2)) return false;
    if (!RunBatchOnce(destination, 4)) return false;
    destination = std::move(source);
    if (!destination.IsRunning()) return false;
    if (!RunBatchOnce(destination, 8)) return false;
    destination.Shutdown();
    return !destination.IsRunning();
}

bool MovedFromReuse() {
    DecoderWorkerPool original;
    if (!original.Initialize(2)) return false;
    if (!RunBatchOnce(original, 4)) return false;

    DecoderWorkerPool moved(std::move(original));
    if (!RunBatchOnce(moved, 4)) return false;
    if (!original.Initialize(1)) return false;
    if (!RunBatchOnce(original, 3)) return false;

    DecoderWorkerPool assigned;
    assigned = std::move(original);  // empty destination: isolates moved-from reuse
    if (!assigned.IsRunning()) return false;
    if (!original.Initialize(2)) return false;
    if (!RunBatchOnce(original, 5)) return false;
    if (!RunBatchOnce(assigned, 5)) return false;
    return true;
}

bool SelfMove() {
    DecoderWorkerPool pool;
    if (!pool.Initialize(2)) return false;
    if (!RunBatchOnce(pool, 4)) return false;
    DecoderWorkerPool& alias = pool;
    pool = std::move(alias);
    if (!pool.IsRunning()) return false;
    if (!RunBatchOnce(pool, 6)) return false;

    DecoderWorkerPool moved;
    moved = std::move(pool);
    DecoderWorkerPool& moved_alias = moved;
    moved = std::move(moved_alias);  // self-move of the moved-from pool
    if (!moved.IsRunning()) return false;
    if (!RunBatchOnce(moved, 4)) return false;
    return true;
}

bool CancelThenRestart() {
    DecoderWorkerPool pool;
    if (!pool.Initialize(1)) return false;
    std::atomic<bool> abort{true};
    pool.ExecuteBatch(
        4, [](int, int) {}, &abort);  // pre-cancelled: no task runs
    pool.Shutdown();
    if (!pool.Initialize(1)) return false;
    AllowWorkerStartup();
    return RunBatchOnce(pool, 4) && RunBatchOnce(pool, 4);
}

bool CancelThenResize() {
    DecoderWorkerPool pool;
    if (!pool.Initialize(1)) return false;
    std::atomic<bool> abort{true};
    pool.ExecuteBatch(4, [](int, int) {}, &abort);
    if (!pool.Initialize(2)) return false;  // resize without Shutdown
    AllowWorkerStartup();
    return pool.WorkerCount() == 2 && RunBatchOnce(pool, 7);
}

bool NormalRestart() {
    DecoderWorkerPool pool;
    if (!pool.Initialize(2)) return false;
    if (!RunBatchOnce(pool, 4)) return false;
    pool.Shutdown();
    if (pool.IsRunning()) return false;
    if (!pool.Initialize(1)) return false;
    AllowWorkerStartup();
    return RunBatchOnce(pool, 5);
}

bool ResizeAfterBatch() {
    DecoderWorkerPool pool;
    if (!pool.Initialize(1)) return false;
    if (!RunBatchOnce(pool, 4)) return false;
    if (!pool.Initialize(3)) return false;
    AllowWorkerStartup();
    if (pool.WorkerCount() != 3) return false;
    if (!RunBatchOnce(pool, 6)) return false;
    if (!pool.Initialize(2)) return false;
    AllowWorkerStartup();
    return pool.WorkerCount() == 2 && RunBatchOnce(pool, 6);
}

}  // namespace

int main(int argc, char** argv) {
    using namespace HyperCine;
    Decoder d;
    DecodeError e{};
    if (d.QueueDecode(nullptr, 0, {}, &e) || e != DecodeError::NotInitialized) return 1;
    if (d.Initialize() != DecodeError::BackendUnavailable || d.IsInitialized() || d.Capabilities().device_backend_available) return 1;
    DeviceOutput out;
    if (d.GetDeviceOutput({}, &out) || out.plane_count || d.ReleaseOutput({}) || d.StreamWait({}, {})) return 1;
    DecoderConfig invalid; invalid.slot_count = 5;
    Decoder bad(invalid);
    if (bad.Initialize() != DecodeError::InvalidConfig) return 1;
    std::cout << "CPU-only production header, unavailable backend and invalid config PASS\n" << std::flush;

    struct Scenario {
        const char* name;
        std::function<bool()> fn;
    };
    const Scenario scenarios[] = {
        {"move_assign_active", MoveAssignActivePool},
        {"moved_from_reuse", MovedFromReuse},
        {"self_move", SelfMove},
        {"cancel_then_restart", CancelThenRestart},
        {"cancel_then_resize", CancelThenResize},
        {"normal_restart", NormalRestart},
        {"resize_after_batch", ResizeAfterBatch},
    };

    const int timeout_ms = 10000;
    bool lifecycle_passed = true;
    if (argc > 1) {
        const std::string wanted = argv[1];
        bool found = false;
        for (const auto& scenario : scenarios) {
            if (wanted == scenario.name) {
                found = true;
                lifecycle_passed = RunBounded(scenario.name, timeout_ms, scenario.fn);
                break;
            }
        }
        if (!found) {
            std::cerr << "unknown scenario: " << wanted << "\n";
            return 2;
        }
    } else {
        for (const auto& scenario : scenarios) {
            if (!RunBounded(scenario.name, timeout_ms, scenario.fn)) lifecycle_passed = false;
        }
    }
    if (!lifecycle_passed) return 1;
    std::cout << "worker pool lifecycle (move, reuse, self-move, cancel/restart/resize) PASS\n";
}
