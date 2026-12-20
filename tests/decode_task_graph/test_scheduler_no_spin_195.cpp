// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S3 witness for issue #195: the scheduler gate's own wait must not spin.
//
// wait_for() in tests/test_scheduler_contract_195.cpp was a bounded
// std::this_thread::yield() spin, so the harness built to prove "beyond
// diagnostic spin" burned a core while it waited. It now lives in
// tests/scheduler_wait_195.h and parks on a condition variable.
//
// This test measures the property on Linux with getrusage(RUSAGE_SELF): a
// 250 ms window in which the predicate never becomes true must cost far less
// user+sys CPU time than wall time. A restored yield spin fails this
// witness while the scheduler contract rules in
// test_scheduler_contract_195 still HOLD, so the contract gate alone could
// not have detected it. Linux-only: getrusage semantics and the 50 ms bound
// are not claimed for Windows or macOS here.

#include "../scheduler_wait_195.h"

#include <sys/resource.h>

#include <atomic>
#include <chrono>
#include <cstdio>
#include <string>
#include <thread>

namespace {

using hypercine::rca195::wait_for;
using hypercine::rca195::wait_until;

// 250 ms of wall time may cost at most 50 ms of user+sys CPU. A yield spin
// spends roughly the whole window on CPU; a condition-variable wait spends
// almost none.
constexpr auto kUnpublishedWindow = std::chrono::milliseconds(250);
constexpr long long kCpuLimitMicroseconds = 50LL * 1000LL;

int failures = 0;

void required(const char* rule, bool holds, const std::string& detail) {
    if (holds) {
        std::printf("WITNESS %s HOLDS %s\n", rule, detail.c_str());
        return;
    }
    ++failures;
    std::printf("WITNESS %s BROKEN %s\n", rule, detail.c_str());
}

long long cpu_microseconds(const struct rusage& usage) {
    return (static_cast<long long>(usage.ru_utime.tv_sec) +
            static_cast<long long>(usage.ru_stime.tv_sec)) *
               1000000LL +
           static_cast<long long>(usage.ru_utime.tv_usec) +
           static_cast<long long>(usage.ru_stime.tv_usec);
}

long long to_microseconds(std::chrono::steady_clock::duration duration) {
    return std::chrono::duration_cast<std::chrono::microseconds>(duration).count();
}

}  // namespace

int main() {
    // 1. Unpublished wait: the predicate never becomes true, so the wait
    //    covers the whole 250 ms window. Only blocking (or a cheap timed
    //    wait) fits under the CPU ceiling; a yield spin cannot.
    {
        struct rusage before{};
        struct rusage after{};
        getrusage(RUSAGE_SELF, &before);
        const auto started = std::chrono::steady_clock::now();
        const bool published = wait_until([] { return false; }, kUnpublishedWindow);
        const auto elapsed = std::chrono::steady_clock::now() - started;
        getrusage(RUSAGE_SELF, &after);
        const long long cpu = cpu_microseconds(after) - cpu_microseconds(before);
        std::printf("S3-NO-SPIN unpublished window_us=%lld elapsed_us=%lld cpu_us=%lld "
                    "limit_us=%lld\n",
                    static_cast<long long>(to_microseconds(kUnpublishedWindow)),
                    to_microseconds(elapsed), cpu, kCpuLimitMicroseconds);
        required("unpublished-wait-is-bounded-and-parks",
                 !published && elapsed >= kUnpublishedWindow &&
                     cpu < kCpuLimitMicroseconds,
                 "a 250 ms wait with no publication returns false after the full "
                 "window and stays under 50 ms user+sys CPU time");
    }

    // 2. Positive control: the wait is a predicate wait, not a plain sleep.
    //    Another thread publishes after 40 ms; the wait must return true
    //    promptly, not after the 5 s budget.
    {
        std::atomic<bool> published_flag{false};
        const auto publish_after = std::chrono::milliseconds(40);
        std::thread publisher([&] {
            std::this_thread::sleep_for(publish_after);
            published_flag = true;
        });
        struct rusage before{};
        struct rusage after{};
        getrusage(RUSAGE_SELF, &before);
        const auto started = std::chrono::steady_clock::now();
        const bool observed = wait_for([&] { return published_flag.load(); }, 5);
        const auto elapsed = std::chrono::steady_clock::now() - started;
        getrusage(RUSAGE_SELF, &after);
        publisher.join();
        const long long cpu = cpu_microseconds(after) - cpu_microseconds(before);
        std::printf("S3-NO-SPIN published delay_us=%lld elapsed_us=%lld cpu_us=%lld\n",
                    static_cast<long long>(to_microseconds(publish_after)),
                    to_microseconds(elapsed), cpu);
        required("published-wait-returns-promptly",
                 observed && elapsed >= publish_after &&
                     elapsed < std::chrono::seconds(2) &&
                     cpu < kCpuLimitMicroseconds,
                 "a predicate published after 40 ms wakes the wait well before its "
                 "5 s budget and stays under 50 ms user+sys CPU time");
    }

    if (failures) {
        std::printf("S3-NO-SPIN FAIL\n");
        return 1;
    }
    std::printf("S3-NO-SPIN PASS\n");
    return 0;
}
