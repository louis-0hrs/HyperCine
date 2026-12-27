// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include <atomic>
#include <stdexcept>
#include <thread>
#include <utility>
#include <vector>

namespace hypercine { namespace standalone { namespace detail {

enum class LaunchSite : int {
    DensePack = 0,
    HorizontalNeon = 1,
    VerticalNeon = 2
};

// A thread constructor failed, or a test asked the next launch of this site
// to fail after N successful constructors. Workers are joined before this
// leaves LaunchJoin, and they have not been released to touch outputs.
struct LaunchFailure : std::runtime_error {
    LaunchFailure() : std::runtime_error("injected thread launch failure") {}
};

inline std::atomic<int>& LaunchFaultSlot(LaunchSite site) {
    static std::atomic<int> slots[3]{};
    return slots[static_cast<int>(site)];
}

// Test seam. after_successes == 1 constructs one worker, then throws before
// any worker runs. Zero is the production path. Consumed by the next launch
// of that site. Not a process-wide production switch.
inline void ArmLaunchFault(LaunchSite site, int after_successes) {
    LaunchFaultSlot(site).store(after_successes, std::memory_order_relaxed);
}

// One-shot horizontal NEON scratch fault, injected before any worker runs.
// A positive value fails after that many strip buffers have been reserved.
inline std::atomic<int>& HorizontalNeonScratchFault() {
    static std::atomic<int> after{0};
    return after;
}

// `body(index)` runs only after every worker exists. A later constructor
// exception joins the earlier workers before it propagates; those workers
// leave without calling body.
template <class Body>
void LaunchJoin(LaunchSite site, unsigned count, Body&& body) {
    struct Guard {
        std::vector<std::thread>& pool;
        std::atomic<int>& gate;
        bool release = false;
        ~Guard() {
            if (!release) gate.store(-1, std::memory_order_release);
            for (auto& worker : pool) {
                if (worker.joinable()) worker.join();
            }
        }
    };

    std::atomic<int> gate{0};
    std::vector<std::thread> pool;
    pool.reserve(count);
    Guard guard{pool, gate};
    const int fault = LaunchFaultSlot(site).exchange(0, std::memory_order_relaxed);
    for (unsigned i = 0; i < count; ++i) {
        if (fault > 0 && static_cast<int>(i) == fault) throw LaunchFailure();
        pool.emplace_back([&, i] {
            while (gate.load(std::memory_order_acquire) == 0) {
#if defined(__aarch64__)
                asm volatile("yield" ::: "memory");
#elif defined(__x86_64__) || defined(__i386__)
                asm volatile("pause" ::: "memory");
#endif
            }
            if (gate.load(std::memory_order_acquire) < 0) return;
            body(i);
        });
    }
    gate.store(1, std::memory_order_release);
    guard.release = true;
    for (auto& worker : pool) worker.join();
}

}}}
