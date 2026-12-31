// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Fault injection: the shared device keeps the old pipelines available when
// only the optional scale pipeline is absent. Unscaled 1D, spatial and chain
// calls work; a chain requesting scale fails before submission without
// writing a snapshot; a subsequent unscaled call still works.

#include "experimental_chain_test_helpers.h"

#include <cstdint>
#include <iostream>
#include <string>
#include <vector>

namespace {
using namespace testchain;
using hypercine::detail::MetalInverseDeviceName;
using hypercine::detail::MetalInverseDevicePresent;
using hypercine::detail::MetalInverseHorizontal26;
using hypercine::detail::MetalInverseLastError;
using hypercine::detail::MetalInverseSpatial2D;
using hypercine::detail::MetalInverseTestForceScaleUnavailable;
using hypercine::detail::MetalInverseVertical26;

void FillFull(Plane& plane, uint32_t seed, int span) {
    uint32_t state = seed;
    for (int y = 0; y < plane.height; ++y) {
        for (int x = 0; x < plane.width; ++x) {
            state = state * 1664525u + 1013904223u;
            int value = static_cast<int>((state >> 16) & 0x7fffu) - 16384;
            value = (value * span) / 16384;
            plane.At(x, y) = static_cast<int16_t>(value);
        }
    }
}

void RequireStatus(HyperCineStatus got, HyperCineStatus want, const std::string& name) {
    if (got != want)
        Fail(name + ": status " + std::to_string(static_cast<int>(got)) + " expected " +
             std::to_string(static_cast<int>(want)) + " (" + MetalInverseLastError() + ")");
}

void CompareFull(const std::string& name, const Plane& actual, const Plane& expected, int16_t pad) {
    if (actual.width != expected.width || actual.height != expected.height || actual.stride != expected.stride)
        Fail(name + ": shape mismatch");
    for (int y = 0; y < actual.height; ++y) {
        for (int x = 0; x < actual.width; ++x)
            if (actual.At(x, y) != expected.At(x, y))
                Fail(name + ": active mismatch at (" + std::to_string(x) + "," + std::to_string(y) + ")");
        for (int x = actual.width; x < actual.stride; ++x)
            if (actual.At(x, y) != pad) Fail(name + ": padding written at (" + std::to_string(x) + ")");
    }
}

std::size_t UnscaledEntries() {
    constexpr int16_t pad = -23456;
    std::size_t count = 0;

    Plane low(4, 3, 2, pad);
    Plane high(4, 3, 3, pad);
    FillFull(low, 0x1111u, 900);
    FillFull(high, 0x2222u, 900);
    {
        Plane dst(4, 6, 4, pad);
        Plane cpu = dst;
        RequireStatus(HyperCine_InverseVertical26_CPU(low.samples.data(), low.stride, high.samples.data(), high.stride,
                                                      4, 3, cpu.samples.data(), cpu.stride),
                      HYPERCINE_STATUS_SUCCESS, "vertical cpu");
        RequireStatus(MetalInverseVertical26(low.samples.data(), low.stride, high.samples.data(), high.stride, 4, 3,
                                             dst.samples.data(), dst.stride),
                      HYPERCINE_STATUS_SUCCESS, "vertical missing-scale");
        CompareFull("vertical missing-scale", dst, cpu, pad);
        ++count;
    }
    {
        Plane dst(8, 3, 2, pad);
        Plane cpu = dst;
        RequireStatus(HyperCine_InverseHorizontal26_CPU(low.samples.data(), low.stride, high.samples.data(),
                                                        high.stride, 4, 3, cpu.samples.data(), cpu.stride),
                      HYPERCINE_STATUS_SUCCESS, "horizontal cpu");
        RequireStatus(MetalInverseHorizontal26(low.samples.data(), low.stride, high.samples.data(), high.stride, 4, 3,
                                               dst.samples.data(), dst.stride),
                      HYPERCINE_STATUS_SUCCESS, "horizontal missing-scale");
        CompareFull("horizontal missing-scale", dst, cpu, pad);
        ++count;
    }
    {
        Plane ll(4, 4, 2, pad), lh(4, 4, 3, pad), hl(4, 4, 4, pad), hh(4, 4, 5, pad);
        FillFull(ll, 0x3333u, 900);
        FillFull(lh, 0x4444u, 900);
        FillFull(hl, 0x5555u, 900);
        FillFull(hh, 0x6666u, 900);
        Plane dst(8, 8, 4, pad);
        Plane cpu = dst;
        RequireStatus(HyperCine_InverseSpatial2D_CPU(ll.samples.data(), ll.stride, lh.samples.data(), lh.stride,
                                                     hl.samples.data(), hl.stride, hh.samples.data(), hh.stride, 4, 4,
                                                     cpu.samples.data(), cpu.stride),
                      HYPERCINE_STATUS_SUCCESS, "spatial cpu");
        RequireStatus(MetalInverseSpatial2D(ll.samples.data(), ll.stride, lh.samples.data(), lh.stride,
                                            hl.samples.data(), hl.stride, hh.samples.data(), hh.stride, 4, 4,
                                            dst.samples.data(), dst.stride),
                      HYPERCINE_STATUS_SUCCESS, "spatial missing-scale");
        CompareFull("spatial missing-scale", dst, cpu, pad);
        ++count;
    }
    return count;
}

std::size_t ZeroOnlyChain() {
    std::vector<LevelBands> bands;
    for (int i = 0; i < 2; ++i) {
        const int size = 3 << i;
        bands.push_back(MakeLevel(size, size, 1, 1u, 0, 0, true));
    }
    const std::vector<int> scales = {0, 0};
    Plane first(6, 6, 2, kSentinel);
    Plane second(12, 12, 2, kSentinel);
    const std::vector<Plane*> snaps = {&first, &second};
    RequireStatus(RunChain(bands, scales, snaps), HYPERCINE_STATUS_SUCCESS, "zero-only unscaled chain");
    Plane zero_first(6, 6, 0, 0);
    Plane zero_second(12, 12, 0, 0);
    CompareActive("zero-only chain first", first, zero_first, kSentinel);
    CompareActive("zero-only chain second", second, zero_second, kSentinel);
    return 1;
}

std::size_t NonzeroUnscaledChain() {
    std::vector<LevelBands> bands;
    bands.push_back(MakeLevel(3, 3, 2, 0xaaaau, 900));
    bands.push_back(MakeLevel(6, 6, 2, 0xbbbbu, 900));
    const std::vector<int> scales = {0, 0};
    Plane first(6, 6, 3, kSentinel);
    Plane second(12, 12, 3, kSentinel);
    const std::vector<Plane*> snaps = {&first, &second};
    const auto expected = ModelChain(bands, scales);
    RequireStatus(RunChain(bands, scales, snaps), HYPERCINE_STATUS_SUCCESS, "nonzero unscaled chain");
    CompareActive("nonzero unscaled first", first, expected[0], kSentinel);
    CompareActive("nonzero unscaled second", second, expected[1], kSentinel);
    return 1;
}

}  // namespace

int main() {
    try {
        if (!MetalInverseDevicePresent()) {
            std::cerr << "SKIP: no Metal device\n";
            return 77;
        }
        MetalInverseTestForceScaleUnavailable(true);
        const auto entries = UnscaledEntries();
        const auto zero = ZeroOnlyChain();
        const auto unscaled = NonzeroUnscaledChain();

        std::vector<LevelBands> bands;
        bands.push_back(MakeLevel(3, 3, 2, 0xccccu, 900));
        bands.push_back(MakeLevel(6, 6, 2, 0xdddddu, 900));
        const std::vector<int> scaled = {0, 2};
        Plane first(6, 6, 3, kSentinel);
        Plane second(12, 12, 3, kSentinel);
        const std::vector<Plane*> snap_ptrs = {&first, &second};
        const auto scaled_status = RunChain(bands, scaled, snap_ptrs);
        RequireStatus(scaled_status, HYPERCINE_STATUS_NOT_SUPPORTED, "scaled chain with missing pipeline");
        if (!AllEqual(first, kSentinel) || !AllEqual(second, kSentinel))
            Fail("scaled chain wrote a snapshot without the scale pipeline");
        if (std::string(MetalInverseLastError()) != "Metal scale pipeline unavailable")
            Fail(std::string("scaled chain diagnostic was: ") + MetalInverseLastError());

        Plane after_first(6, 6, 3, kSentinel);
        Plane after_second(12, 12, 3, kSentinel);
        const std::vector<int> unscaled_again = {0, 0};
        const std::vector<Plane*> after_snaps = {&after_first, &after_second};
        const auto expected = ModelChain(bands, unscaled_again);
        RequireStatus(RunChain(bands, unscaled_again, after_snaps), HYPERCINE_STATUS_SUCCESS,
                      "unscaled chain after failed scaled call");
        CompareActive("after failure first", after_first, expected[0], kSentinel);
        CompareActive("after failure second", after_second, expected[1], kSentinel);

        if (!MetalInverseDeviceName() || !*MetalInverseDeviceName()) Fail("device name was cleared");
        std::cout << "PASS missing-scale-pipeline unscaled_entries=" << entries << " zero_only=" << zero
                  << " unscaled_chain=" << unscaled << " scaled_refused=1 unscaled_after=1 device="
                  << MetalInverseDeviceName() << '\n';
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "FAIL: " << ex.what() << '\n';
        return 1;
    }
}
