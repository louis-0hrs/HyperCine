// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// #420 S24: deterministic selector matrix for the P1 copy-out memory type.
//
// This is a portable gate: no Vulkan loader, no device, no driver. It calls the
// same admission::select_preferred_memory_type() that pick_buffer_memory_type()
// calls in src/vulkan/vulkan_frontend.cpp, so the preference and the per-buffer
// memoryTypeBits mask are checked on the production path, not on a copy of it.
//
// The six named cases cover the complete decision matrix:
//   eligible   - cached type allowed and offered; cached wins over a lower base
//   masked     - memoryTypeBits excludes the cached type; base must be returned
//   ineligible - cached type exists but lacks HOST_COHERENT; base is returned
//   fallback   - device offers no cached type; base is returned
//   neither    - neither cached nor base is available; the call is refused (-1)
//   tie        - two cached types are eligible; the lowest index is chosen
//
// No wall-clock value is measured or claimed here. The timed A2 run is a
// separate gate (test_vulkan_host_cached_memory). The selector's post-warmup
// calls are still checked against poisoned outputs and an independent CPU
// reference so a call that becomes a no-op cannot pass.
//
// Exit 0 = every case and parity call matched. Exit 1 = at least one did not.

#include "../src/vulkan/vulkan_admission.h"

#include <cstdint>
#include <cstdio>
#include <cstring>

namespace {

constexpr uint32_t kDeviceLocal = 0x1u;
constexpr uint32_t kVisible = 0x2u;
constexpr uint32_t kCoherent = 0x4u;
constexpr uint32_t kCached = 0x8u;
constexpr uint32_t kBase = kVisible | kCoherent;
constexpr uint32_t kBaseCached = kBase | kCached;
constexpr int32_t kPoison = -2147483647;

int g_failures = 0;
uint64_t g_checks = 0;

struct MatrixCase {
    const char* name;
    uint32_t n;
    uint32_t mask;
    uint32_t flags[8];
    int32_t expected;
};

// Independent reference implementation of the two-pass policy. It is deliberately
// not a call into the production helper: it scans once, remembers the lowest
// base-eligible index and the lowest cached-eligible index, and returns the
// cached one when present. This keeps the parity comparison meaningful.
int32_t reference_select(const uint32_t* flags, uint32_t n, uint32_t mask) {
    if (n > 32u) n = 32u;
    int32_t first_base = -1;
    int32_t first_cached = -1;
    for (uint32_t i = 0; i < n; ++i) {
        if ((mask & (1u << i)) == 0u) continue;
        if ((flags[i] & kBase) != kBase) continue;
        if (first_base < 0) first_base = static_cast<int32_t>(i);
        if ((flags[i] & kCached) != 0u && first_cached < 0)
            first_cached = static_cast<int32_t>(i);
    }
    return first_cached >= 0 ? first_cached : first_base;
}

void run_matrix_case(const MatrixCase& c) {
    const int32_t got = hypercine::vulkan::admission::select_preferred_memory_type(
        c.n, c.flags, c.mask, kBase, kCached, 0u);
    ++g_checks;
    const bool ok = got == c.expected;
    std::printf("SELECTOR matrix=%s n=%u mask=0x%X expected=%d actual=%d %s\n",
                c.name, c.n, c.mask, static_cast<int>(c.expected),
                static_cast<int>(got), ok ? "PASS" : "FAIL");
    if (!ok) ++g_failures;
}

uint64_t xorshift64(uint64_t& state) {
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    return state;
}

} // namespace

int main() {
    const MatrixCase cases[] = {
        // Cached type 1 is eligible, but type 0 is a lower base-only type.
        // Choosing 0 would mean the cached preference was removed.
        {"eligible", 3, 0x7u, {kBase, kBaseCached, kBase}, 1},
        // Same device, but the buffer's own memoryTypeBits allows only type 0.
        // Choosing 1 would mean memoryTypeBits was ignored.
        {"masked", 3, 0x1u, {kBase, kBaseCached, kBase}, 0},
        // Cached type 1 is visible and cached but not coherent, so it is not
        // eligible for the copy-out requirement.
        {"ineligible", 3, 0x7u, {kBase, kVisible | kCached, kBase}, 0},
        // No type on this device carries HOST_CACHED.
        {"fallback", 3, 0x7u, {kBase, kBase, kDeviceLocal}, 0},
        // Empty intersection of the buffer mask and the required flags.
        {"neither", 3, 0x7u, {kDeviceLocal, kVisible, kVisible | kCached}, -1},
        // Two cached candidates (3 and 4); the lowest allowed index must win.
        // Type 0 is base-only and precedes both, so removing the cached
        // preference would return 0 instead of 3.
        {"tie", 5, 0x1Fu, {kBase, kVisible, kDeviceLocal, kBaseCached, kBaseCached}, 3},
    };

    for (const MatrixCase& c : cases) run_matrix_case(c);

    // Deterministic randomized parity: vary the advertised properties and the
    // per-buffer mask, then compare with the independent reference. No clocks.
    uint64_t rng = 0x9E3779B97F4A7C15ull;
    uint64_t parity_calls = 0;
    uint64_t parity_mismatches = 0;
    for (int iter = 0; iter < 2048; ++iter) {
        uint32_t flags[32] = {0};
        const uint32_t n = 1u + static_cast<uint32_t>(xorshift64(rng) % 12u);
        const uint32_t property_choices[5] = {
            kDeviceLocal, kVisible, kCoherent, kCached, kBase};
        for (uint32_t i = 0; i < n; ++i) {
            flags[i] = property_choices[xorshift64(rng) % 5u];
            // Mix two properties so visible-only/cached-only combinations occur.
            if ((xorshift64(rng) & 3u) == 0u)
                flags[i] |= property_choices[xorshift64(rng) % 5u];
        }
        uint32_t mask = static_cast<uint32_t>(xorshift64(rng)) & ((1u << n) - 1u);
        if ((xorshift64(rng) & 7u) == 0u) mask &= 0x5u; // bias toward masked cases
        const int32_t expected = reference_select(flags, n, mask);
        const int32_t got = hypercine::vulkan::admission::select_preferred_memory_type(
            n, flags, mask, kBase, kCached, 0u);
        ++parity_calls;
        ++g_checks;
        if (got != expected) {
            ++parity_mismatches;
            ++g_failures;
            if (parity_mismatches <= 8) {
                std::printf("SELECTOR parity iter=%d n=%u mask=0x%X expected=%d actual=%d FAIL\n",
                            iter, n, mask, static_cast<int>(expected),
                            static_cast<int>(got));
            }
        }
    }

    // Post-warmup call integrity: poison the output slot before every call and
    // vary the mask, so a call that stopped writing a result would be caught.
    // Warmup is deliberately separate from the counted block.
    uint64_t warmup_calls = 0;
    for (int i = 0; i < 8; ++i) {
        const int32_t out = hypercine::vulkan::admission::select_preferred_memory_type(
            3, cases[0].flags, static_cast<uint32_t>(i), kBase, kCached, 0u);
        (void)out;
        ++warmup_calls;
    }
    uint64_t measured_calls = 0;
    uint64_t measured_changed = 0;
    uint64_t measured_mismatches = 0;
    for (int iter = 0; iter < 512; ++iter) {
        volatile int32_t out = kPoison;
        const uint32_t mask = (static_cast<uint32_t>(xorshift64(rng)) & 0x7u) | 0x1u;
        out = hypercine::vulkan::admission::select_preferred_memory_type(
            3, cases[0].flags, mask, kBase, kCached, 0u);
        const int32_t expected = reference_select(cases[0].flags, 3, mask);
        ++measured_calls;
        ++g_checks;
        if (out != kPoison) ++measured_changed;
        if (out != expected) {
            ++measured_mismatches;
            ++g_failures;
            if (measured_mismatches <= 8) {
                std::printf("SELECTOR measured iter=%d mask=0x%X expected=%d actual=%d FAIL\n",
                            iter, mask, static_cast<int>(expected),
                            static_cast<int>(out));
            }
        }
    }

    std::printf("SELECTOR calls=%llu checks=%llu parity=%llu parity_mismatches=%llu "
                "warmup=%llu measured=%llu poisoned=%llu measured_mismatches=%llu\n",
                static_cast<unsigned long long>(g_checks + warmup_calls),
                static_cast<unsigned long long>(g_checks),
                static_cast<unsigned long long>(parity_calls),
                static_cast<unsigned long long>(parity_mismatches),
                static_cast<unsigned long long>(warmup_calls),
                static_cast<unsigned long long>(measured_calls),
                static_cast<unsigned long long>(measured_changed),
                static_cast<unsigned long long>(measured_mismatches));

    if (g_failures != 0 || parity_calls != 2048 || measured_calls != 512 ||
        measured_changed != measured_calls || parity_mismatches != 0 ||
        measured_mismatches != 0) {
        std::printf("SELECTOR RESULT: FAIL (failures=%d parity=%llu measured_changed=%llu)\n",
                    g_failures, static_cast<unsigned long long>(parity_calls),
                    static_cast<unsigned long long>(measured_changed));
        return 1;
    }

    std::printf("SELECTOR RESULT: PASS (6 matrix cases, %llu parity calls, "
                "%llu poisoned-output calls, no wall-clock claim)\n",
                static_cast<unsigned long long>(parity_calls),
                static_cast<unsigned long long>(measured_calls));
    return 0;
}
