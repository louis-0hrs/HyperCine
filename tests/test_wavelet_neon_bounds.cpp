// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #362 S2: the direct ARM64 NEON forward entry points apply the same
// plane-extent/stride preflight as the scalar CPU paths, and the horizontal
// scratch allocation is contained as OUT_OF_MEMORY. On builds without NEON the
// test asserts the stub contract instead; that is not native NEON evidence.
#include "hypercine/wavelet.h"
#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <new>

namespace {
int fail_after = -1;
int allocation_attempts = 0;
int live_allocations = 0;
int rejected_cases = 0;
constexpr int16_t canary = 12345;
constexpr int int_max = (std::numeric_limits<int>::max)();
using Buffer = std::array<int16_t, 128>;
struct Buffers {
    alignas(32) Buffer input{};
    alignas(32) std::array<Buffer, 4> output{};
    Buffers() { input.fill(8); Clear(); }
    void Clear() { for (auto& plane : output) plane.fill(canary); }
    void Pattern() {
        for (std::size_t i = 0; i < input.size(); ++i) {
            input[i] = static_cast<int16_t>(
                (static_cast<int>(i) * 37 + 11) % 1001 - 500);
        }
    }
    bool Untouched() const {
        for (const auto& plane : output)
            if (!std::all_of(plane.begin(), plane.end(),
                             [](int16_t v) { return v == canary; })) return false;
        return std::all_of(input.begin(), input.end(),
                           [](int16_t v) { return v == 8; });
    }
};
void Require(bool ok, const char* message) {
    if (!ok) { std::fprintf(stderr, "FAIL: %s\n", message); std::exit(1); }
}
struct AllocationFailure {
    explicit AllocationFailure(int ordinal) { fail_after = ordinal; allocation_attempts = 0; }
    ~AllocationFailure() { fail_after = -1; }
    AllocationFailure(const AllocationFailure&) = delete;
    AllocationFailure& operator=(const AllocationFailure&) = delete;
};
template<class Call> void Rejected(Buffers& b, Call call) {
    b.Clear();
    const auto live_before = live_allocations;
    HyperCineStatus status;
    {
        // Invalid input must be rejected before even trying to reserve scratch.
        AllocationFailure failure(0);
        status = call();
    }
    Require(status == HYPERCINE_STATUS_INVALID_ARGUMENT, "malformed NEON call was not rejected");
    Require(allocation_attempts == 0 && live_allocations == live_before,
            "malformed NEON call allocated scratch");
    Require(b.Untouched(), "rejected NEON call changed input/output");
    ++rejected_cases;
}
void CheckPadding(const Buffer& p, int columns, int rows, int stride) {
    for (std::size_t i = 0; i < p.size(); ++i) {
        const bool active = i / static_cast<std::size_t>(stride) <
                                static_cast<std::size_t>(rows) &&
                            i % static_cast<std::size_t>(stride) <
                                static_cast<std::size_t>(columns);
        Require(active || p[i] == canary, "valid NEON result changed output padding");
    }
}
void CheckPlane(const Buffer& p, int columns, int rows, int stride, int16_t value) {
    for (std::size_t i = 0; i < p.size(); ++i) {
        const bool active = i / static_cast<std::size_t>(stride) <
                                static_cast<std::size_t>(rows) &&
                            i % static_cast<std::size_t>(stride) <
                                static_cast<std::size_t>(columns);
        Require(p[i] == (active ? value : canary), "scalar smoke result or padding changed");
    }
}
} // namespace

// Executable-local deterministic allocation failure. No codec test seam or
// process-global production state is introduced by this single-threaded test.
void* operator new(std::size_t bytes) {
    if (fail_after >= 0) {
        ++allocation_attempts;
        if (fail_after == 0) throw std::bad_alloc();
        --fail_after;
    }
    void* memory = std::malloc(bytes ? bytes : 1);
    if (!memory) throw std::bad_alloc();
    ++live_allocations;
    return memory;
}
void operator delete(void* memory) noexcept {
    if (memory) { --live_allocations; std::free(memory); }
}
void operator delete(void* memory, std::size_t) noexcept { ::operator delete(memory); }

#if defined(__ARM_NEON)
namespace {
void InvalidCallsNEON() {
    Buffers b;
    auto h = HyperCine_ForwardHorizontal26_NEON;
    auto v = HyperCine_ForwardVertical26_NEON;

    // Horizontal: null pointers, minimum/parity and strides below width/half-width.
    Rejected(b, [&] { return h(nullptr, 6, 6, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return h(b.input.data(), 6, 6, 8, nullptr, 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return h(b.input.data(), 6, 6, 8, b.output[0].data(), 8, nullptr, 8); });
    Rejected(b, [&] { return h(b.input.data(), 5, 6, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return h(b.input.data(), 6, 0, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return h(b.input.data(), 0, 6, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    for (int stride : {-1, 0, 2}) {
        Rejected(b, [&] { return h(b.input.data(), 6, 6, stride, b.output[0].data(), 8, b.output[1].data(), 8); });
        Rejected(b, [&] { return h(b.input.data(), 6, 6, 8, b.output[0].data(), stride, b.output[1].data(), 8); });
        Rejected(b, [&] { return h(b.input.data(), 6, 6, 8, b.output[0].data(), 8, b.output[1].data(), stride); });
    }
    // Overflowing extents/strides that pass the old minimum-only checks.
    Rejected(b, [&] { return h(b.input.data(), 6, 2, int_max, b.output[0].data(), 3, b.output[1].data(), 3); });
    Rejected(b, [&] { return h(b.input.data(), 6, 2, 8, b.output[0].data(), int_max, b.output[1].data(), 3); });
    Rejected(b, [&] { return h(b.input.data(), 6, 2, 8, b.output[0].data(), 3, b.output[1].data(), int_max); });
    Rejected(b, [&] { return h(b.input.data(), 6, int_max, 8, b.output[0].data(), 3, b.output[1].data(), 3); });

    // Vertical: null pointers, minimum/parity and strides below width.
    Rejected(b, [&] { return v(nullptr, 6, 6, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return v(b.input.data(), 6, 6, 8, nullptr, 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return v(b.input.data(), 6, 6, 8, b.output[0].data(), 8, nullptr, 8); });
    Rejected(b, [&] { return v(b.input.data(), 6, 5, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return v(b.input.data(), 6, 7, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return v(b.input.data(), 6, 0, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return v(b.input.data(), 0, 6, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    Rejected(b, [&] { return v(b.input.data(), -1, 6, 8, b.output[0].data(), 8, b.output[1].data(), 8); });
    for (int stride : {-1, 0, 2, 5}) {
        Rejected(b, [&] { return v(b.input.data(), 6, 6, stride, b.output[0].data(), 8, b.output[1].data(), 8); });
        Rejected(b, [&] { return v(b.input.data(), 6, 6, 8, b.output[0].data(), stride, b.output[1].data(), 8); });
        Rejected(b, [&] { return v(b.input.data(), 6, 6, 8, b.output[0].data(), 8, b.output[1].data(), stride); });
    }
    // Overflowing extents/strides that pass the old minimum-only checks.
    Rejected(b, [&] { return v(b.input.data(), 6, 6, int_max, b.output[0].data(), 6, b.output[1].data(), 6); });
    Rejected(b, [&] { return v(b.input.data(), 6, 6, 8, b.output[0].data(), int_max, b.output[1].data(), 6); });
    Rejected(b, [&] { return v(b.input.data(), 6, 6, 8, b.output[0].data(), 6, b.output[1].data(), int_max); });
    Rejected(b, [&] { return v(b.input.data(), int_max, 6, int_max, b.output[0].data(), int_max, b.output[1].data(), int_max); });
}
void ValidPaddedNEON() {
    Buffers src;
    src.Pattern();
    const Buffer input_before = src.input;
    Buffers scalar;
    Buffers neon;

    // Horizontal: 6x6 source, stride 8; low/high stride 5 and 8 with padding.
    scalar.Clear();
    neon.Clear();
    Require(HyperCine_ForwardHorizontal26_CPU(src.input.data(), 6, 6, 8,
                scalar.output[0].data(), 5, scalar.output[1].data(), 8) == HYPERCINE_STATUS_SUCCESS,
            "scalar horizontal reference refused");
    Require(HyperCine_ForwardHorizontal26_NEON(src.input.data(), 6, 6, 8,
                neon.output[0].data(), 5, neon.output[1].data(), 8) == HYPERCINE_STATUS_SUCCESS,
            "valid padded horizontal NEON refused");
    Require(scalar.output[0] == neon.output[0] && scalar.output[1] == neon.output[1],
            "padded horizontal NEON differs from scalar");
    CheckPadding(neon.output[0], 3, 6, 5);
    CheckPadding(neon.output[1], 3, 6, 8);
    Require(neon.output[0][0] != canary, "padded horizontal NEON produced no output");
    Require(src.input == input_before, "horizontal NEON changed the source");

    // Vertical: 6x6 source, stride 8; low/high stride 8 with padding.
    scalar.Clear();
    neon.Clear();
    Require(HyperCine_ForwardVertical26_CPU(src.input.data(), 6, 6, 8,
                scalar.output[0].data(), 8, scalar.output[1].data(), 8) == HYPERCINE_STATUS_SUCCESS,
            "scalar vertical reference refused");
    Require(HyperCine_ForwardVertical26_NEON(src.input.data(), 6, 6, 8,
                neon.output[0].data(), 8, neon.output[1].data(), 8) == HYPERCINE_STATUS_SUCCESS,
            "valid padded vertical NEON refused");
    Require(scalar.output[0] == neon.output[0] && scalar.output[1] == neon.output[1],
            "padded vertical NEON differs from scalar");
    CheckPadding(neon.output[0], 6, 3, 8);
    CheckPadding(neon.output[1], 6, 3, 8);
    Require(src.input == input_before, "vertical NEON changed the source");
}
void AllocationFailureNEON() {
    Buffers src;
    Buffers expected;
    Require(HyperCine_ForwardHorizontal26_CPU(src.input.data(), 6, 6, 8,
                expected.output[0].data(), 5, expected.output[1].data(), 8) == HYPERCINE_STATUS_SUCCESS,
            "scalar horizontal reference refused");
    Buffers out;
    const auto live_before = live_allocations;
    HyperCineStatus status;
    {
        AllocationFailure failure(0);
        status = HyperCine_ForwardHorizontal26_NEON(src.input.data(), 6, 6, 8,
            out.output[0].data(), 5, out.output[1].data(), 8);
    }
    Require(status == HYPERCINE_STATUS_OUT_OF_MEMORY,
            "NEON scratch failure escaped the status contract");
    Require(allocation_attempts == 1,
            "horizontal NEON did not attempt exactly one scratch allocation");
    Require(live_allocations == live_before, "failed NEON scratch allocation changed live count");
    Require(out.Untouched(), "NEON allocation failure changed caller storage");
    Require(HyperCine_ForwardHorizontal26_NEON(src.input.data(), 6, 6, 8,
                out.output[0].data(), 5, out.output[1].data(), 8) == HYPERCINE_STATUS_SUCCESS,
            "retry after NEON allocation failure failed");
    Require(out.output[0] == expected.output[0] && out.output[1] == expected.output[1],
            "NEON retry differs from scalar");
    Require(live_allocations == live_before, "successful NEON retry leaked scratch");
    CheckPadding(out.output[0], 3, 6, 5);
    CheckPadding(out.output[1], 3, 6, 8);
}
} // namespace
#else
namespace {
void StubContract() {
    Require(!HyperCine_IsNEONWaveletAvailable(), "non-NEON build reported NEON available");
    Buffers b;
    const auto live_before = live_allocations;
    {
        AllocationFailure failure(0);
        // Valid arguments.
        Require(HyperCine_ForwardHorizontal26_NEON(b.input.data(), 6, 6, 8,
                    b.output[0].data(), 5, b.output[1].data(), 8) == HYPERCINE_STATUS_NOT_SUPPORTED,
                "NEON stub horizontal did not return NOT_SUPPORTED");
        Require(HyperCine_ForwardVertical26_NEON(b.input.data(), 6, 6, 8,
                    b.output[0].data(), 8, b.output[1].data(), 8) == HYPERCINE_STATUS_NOT_SUPPORTED,
                "NEON stub vertical did not return NOT_SUPPORTED");
        // Overflowing arguments that the real NEON path must reject.
        Require(HyperCine_ForwardHorizontal26_NEON(b.input.data(), 6, 2, int_max,
                    b.output[0].data(), 3, b.output[1].data(), 3) == HYPERCINE_STATUS_NOT_SUPPORTED,
                "NEON stub horizontal overflow did not return NOT_SUPPORTED");
        Require(HyperCine_ForwardHorizontal26_NEON(b.input.data(), 6, 2, 8,
                    b.output[0].data(), int_max, b.output[1].data(), 3) == HYPERCINE_STATUS_NOT_SUPPORTED,
                "NEON stub horizontal low-stride overflow did not return NOT_SUPPORTED");
        Require(HyperCine_ForwardHorizontal26_NEON(b.input.data(), 6, int_max, 8,
                    b.output[0].data(), 3, b.output[1].data(), 3) == HYPERCINE_STATUS_NOT_SUPPORTED,
                "NEON stub horizontal height overflow did not return NOT_SUPPORTED");
        Require(HyperCine_ForwardVertical26_NEON(b.input.data(), 6, 6, int_max,
                    b.output[0].data(), 6, b.output[1].data(), 6) == HYPERCINE_STATUS_NOT_SUPPORTED,
                "NEON stub vertical overflow did not return NOT_SUPPORTED");
        Require(HyperCine_ForwardVertical26_NEON(b.input.data(), int_max, 6, int_max,
                    b.output[0].data(), int_max, b.output[1].data(), int_max) == HYPERCINE_STATUS_NOT_SUPPORTED,
                "NEON stub vertical width overflow did not return NOT_SUPPORTED");
    }
    Require(allocation_attempts == 0 && live_allocations == live_before,
            "NEON stub allocated memory");
    Require(b.Untouched(), "NEON stub stored into caller storage");

    // Scalar smoke stays intact on the same build.
    b.Clear();
    Require(HyperCine_ForwardHorizontal26_CPU(b.input.data(), 6, 6, 8,
                b.output[0].data(), 5, b.output[1].data(), 5) == HYPERCINE_STATUS_SUCCESS,
            "scalar horizontal smoke refused");
    CheckPlane(b.output[0], 3, 6, 5, 16);
    CheckPlane(b.output[1], 3, 6, 5, 0);
    b.Clear();
    Require(HyperCine_ForwardVertical26_CPU(b.input.data(), 6, 6, 8,
                b.output[0].data(), 8, b.output[1].data(), 8) == HYPERCINE_STATUS_SUCCESS,
            "scalar vertical smoke refused");
    CheckPlane(b.output[0], 6, 3, 8, 16);
    CheckPlane(b.output[1], 6, 3, 8, 0);
}
} // namespace
#endif

int main() {
    try {
#if defined(__ARM_NEON)
        Require(HyperCine_IsNEONWaveletAvailable(), "ARM64 NEON build reported NEON unavailable");
        InvalidCallsNEON();
        ValidPaddedNEON();
        AllocationFailureNEON();
        std::printf("PASS: NEON forward extent preflight rejected %d calls before allocation/stores, "
                    "padded transforms bit-exact, horizontal scratch OOM contained\n", rejected_cases);
#else
        StubContract();
        std::printf("PASS: non-NEON NEON-forward stub returns NOT_SUPPORTED for valid and overflowing "
                    "arguments with no allocation/store; scalar smoke intact\n");
#endif
        return 0;
    } catch (...) {
        std::fputs("FAIL: C++ exception escaped NEON wavelet status API\n", stderr);
        return 1;
    }
}
