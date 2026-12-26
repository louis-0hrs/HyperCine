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
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <optional>
#include <thread>

namespace {

using hypercine::rca195::wait_for;
using hypercine::rca195::wait_until;
using Clock = std::chrono::steady_clock;

// 250 ms of wall time may cost at most 50 ms of user+sys CPU. A yield spin
// spends roughly the whole window on CPU; a condition-variable wait spends
// almost none.
constexpr auto kUnpublishedWindow = std::chrono::milliseconds(250);
constexpr long long kCpuLimitMicroseconds = 50LL * 1000LL;

int failures = 0;

void required(const char* rule, bool holds, const char* detail) {
    if (holds) {
        std::printf("WITNESS %s HOLDS %s\n", rule, detail);
        return;
    }
    ++failures;
    std::printf("WITNESS %s BROKEN %s\n", rule, detail);
}

long long cpu_microseconds(const struct rusage& usage) {
    return (static_cast<long long>(usage.ru_utime.tv_sec) +
            static_cast<long long>(usage.ru_stime.tv_sec)) *
               1000000LL +
           static_cast<long long>(usage.ru_utime.tv_usec) +
           static_cast<long long>(usage.ru_stime.tv_usec);
}

long long to_microseconds(Clock::duration duration) {
    return std::chrono::duration_cast<std::chrono::microseconds>(duration).count();
}

int process_usage(struct rusage* usage) {
    return getrusage(RUSAGE_SELF, usage);
}

template <typename Work, typename ReadUsage = decltype(&process_usage)>
std::optional<long long> measure_cpu(const char* name, Work work,
                                     ReadUsage read_usage = process_usage) {
    struct rusage before{};
    struct rusage after{};
    if (read_usage(&before) != 0) {
        const int error = errno;
        std::printf("S3-NO-SPIN %s getrusage(before) failed: errno=%d\n", name, error);
        return std::nullopt;
    }
    work();
    if (read_usage(&after) != 0) {
        const int error = errno;
        std::printf("S3-NO-SPIN %s getrusage(after) failed: errno=%d\n", name, error);
        return std::nullopt;
    }
    return cpu_microseconds(after) - cpu_microseconds(before);
}

bool within_cpu_limit(std::optional<long long> cpu) {
    return cpu && *cpu >= 0 && *cpu < kCpuLimitMicroseconds;
}

void check_published_wait(bool delayed_observer) {
    const char* name = delayed_observer ? "delayed-observer" : "published";
    const auto publish_after = std::chrono::milliseconds(40);
    bool observed = false;
    Clock::duration elapsed{};
    Clock::duration wait_elapsed{};
    const auto cpu = measure_cpu(name, [&] {
        std::atomic<bool> published_flag{false};
        // Take the baseline CPU sample and a common wall-clock epoch before
        // the publisher can run. A descheduled observer may see the flag on
        // its first check; only latency from this epoch is a verdict input.
        const auto epoch = Clock::now();
        std::thread publisher([&] {
            std::this_thread::sleep_until(epoch + publish_after);
            published_flag = true;
        });
        // Force publication before the first predicate check, without using
        // a second timer to guess when that publication has happened.
        if (delayed_observer) publisher.join();
        const auto entered = Clock::now();
        observed = wait_for([&] { return published_flag.load(); }, 5);
        const auto finished = Clock::now();
        elapsed = finished - epoch;
        wait_elapsed = finished - entered;
        if (!delayed_observer) publisher.join();
    });
    if (cpu) {
        std::printf("S3-NO-SPIN %s delay_us=%lld elapsed_us=%lld wait_us=%lld cpu_us=%lld\n",
                    name, to_microseconds(publish_after), to_microseconds(elapsed),
                    to_microseconds(wait_elapsed), *cpu);
    }
    required(delayed_observer ? "delayed-observer-uses-common-epoch"
                              : "published-wait-returns-promptly",
             observed && elapsed >= publish_after && elapsed < std::chrono::seconds(2) &&
                 within_cpu_limit(cpu),
             "publication at or after 40 ms is observed within 2 s of the common "
             "epoch (5 s wait budget), using under 50 ms user+sys CPU time");
}

void check_sampling_failure(int fail_at, const char* name) {
    int samples = 0;
    int waits = 0;
    const auto cpu = measure_cpu(name, [&] { ++waits; }, [&](struct rusage*) {
        if (++samples != fail_at) return 0;
        errno = EINVAL;
        return -1;
    });
    required(name, samples == fail_at && waits == fail_at - 1 && !within_cpu_limit(cpu),
             "a failed sample cannot satisfy the CPU ceiling");
}

}  // namespace

int main() {
    // 1. Unpublished wait: the predicate never becomes true, so the wait
    //    covers the whole 250 ms window. Only blocking (or a cheap timed
    //    wait) fits under the CPU ceiling; a yield spin cannot.
    {
        bool published = false;
        Clock::duration elapsed{};
        const auto cpu = measure_cpu("unpublished", [&] {
            const auto started = Clock::now();
            published = wait_until([] { return false; }, kUnpublishedWindow);
            elapsed = Clock::now() - started;
        });
        if (cpu) {
            std::printf("S3-NO-SPIN unpublished window_us=%lld elapsed_us=%lld cpu_us=%lld "
                        "limit_us=%lld\n",
                        to_microseconds(kUnpublishedWindow), to_microseconds(elapsed),
                        *cpu, kCpuLimitMicroseconds);
        }
        required("unpublished-wait-is-bounded-and-parks",
                 !published && elapsed >= kUnpublishedWindow && within_cpu_limit(cpu),
                 "a 250 ms wait with no publication returns false after the full "
                 "window and stays under 50 ms user+sys CPU time");
    }

    // The positive control must observe the predicate rather than sleep for
    // the entire budget, even if publication precedes the observer's entry.
    check_published_wait(false);
    check_published_wait(true);

    check_sampling_failure(1, "injected-before-sample-failure");
    check_sampling_failure(2, "injected-after-sample-failure");

    if (failures) {
        std::printf("S3-NO-SPIN FAIL\n");
        return 1;
    }
    std::printf("S3-NO-SPIN PASS\n");
    return 0;
}
