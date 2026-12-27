// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Committed caller coverage for the experimental inverse chain:
// signed preflight bounds, scale_after 0/2/0 semantics, post-scale snapshots,
// null-snapshot carry, zero-only data, signed scale saturation and the
// arithmetic LL=8200 discriminator. This pins the operator; it does not decide
// the wire/format contract.

#include "experimental_chain_test_helpers.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <string>
#include <vector>

namespace {
using namespace testchain;
using hypercine::detail::MetalInverseChainLevel;
using hypercine::detail::MetalInverseDevicePresent;
using hypercine::detail::MetalInverseExperimentalChain;
using hypercine::detail::MetalInverseLastError;

void RequireStatus(HyperCineStatus got, HyperCineStatus want, const std::string& name) {
    if (got != want)
        Fail(name + ": status " + std::to_string(static_cast<int>(got)) + " expected " +
             std::to_string(static_cast<int>(want)) + " (" + MetalInverseLastError() + ")");
}

std::size_t PreflightBoundaryControls() {
    alignas(16) int16_t dummy[8] = {};
    std::size_t controls = 0;
    const int widths[] = {1073741820, 1073741821, 1073741822, 1073741823, 1073741824};
    const int modes[] = {0, 2};
    const int strides[] = {0, 8};  // 0 selects stride = width.
    for (int width : widths) {
        for (int mode : modes) {
            for (int stride_choice : strides) {
                const int stride = stride_choice == 0 ? width : stride_choice;
                MetalInverseChainLevel level = {};
                level.ll = dummy;
                level.ll_stride = stride;
                level.lh = dummy;
                level.lh_stride = stride;
                level.hl = dummy;
                level.hl_stride = stride;
                level.hh = dummy;
                level.hh_stride = stride;
                level.width = width;
                level.height = 3;
                level.scale_after = mode;
                const auto status = MetalInverseExperimentalChain(&level, 1);
                if (status != HYPERCINE_STATUS_INVALID_ARGUMENT)
                    Fail("boundary width " + std::to_string(width) + " mode " + std::to_string(mode) +
                         " stride " + std::to_string(stride) + " returned " + std::to_string(status));
                if (std::string(MetalInverseLastError()) != "invalid argument")
                    Fail("boundary refusal lost its diagnostic");
                ++controls;
            }
        }
    }

    LevelBands band = MakeLevel(3, 3, 2, 0x1234u, 900);
    for (int mode : {0, 2}) {
        Plane snap(6, 6, 3, kSentinel);
        const auto expected = ModelChain({band}, {mode});
        const std::vector<Plane*> snaps = {&snap};
        const auto status = RunChain({band}, {mode}, snaps);
        RequireStatus(status, HYPERCINE_STATUS_SUCCESS, "width 3 scale " + std::to_string(mode));
        CompareActive("width 3 scale " + std::to_string(mode), snap, expected[0], kSentinel);
        ++controls;
    }
    for (int mode : {-1, 1, 3}) {
        Plane snap(6, 6, 3, kSentinel);
        const std::vector<Plane*> snaps = {&snap};
        const auto status = RunChain({band}, {mode}, snaps);
        RequireStatus(status, HYPERCINE_STATUS_INVALID_ARGUMENT, "invalid scale " + std::to_string(mode));
        if (!AllEqual(snap, kSentinel)) Fail("invalid scale wrote a snapshot");
        if (std::string(MetalInverseLastError()) != "invalid argument")
            Fail("invalid scale lost its diagnostic");
        ++controls;
    }
    return controls;
}

std::size_t MixedScaleAndCarry() {
    std::vector<LevelBands> bands;
    for (int i = 0; i < 3; ++i) {
        const int size = 4 << i;
        bands.push_back(MakeLevel(size, size, 2, 0x7000u + static_cast<uint32_t>(i) * 101u, 1400));
    }
    const std::vector<int> scales = {0, 2, 0};
    std::vector<Plane> snaps;
    for (int i = 0; i < 3; ++i) {
        const int size = (4 << i) * 2;
        snaps.emplace_back(size, size, 3, kSentinel);
    }
    std::vector<Plane*> snap_ptrs;
    for (Plane& snap : snaps) snap_ptrs.push_back(&snap);
    const auto expected = ModelChain(bands, scales);
    const auto status = RunChain(bands, scales, snap_ptrs);
    RequireStatus(status, HYPERCINE_STATUS_SUCCESS, "mixed 0/2/0 chain");
    for (int i = 0; i < 3; ++i)
        CompareActive("mixed 0/2/0 stage " + std::to_string(i), snaps[i], expected[i], kSentinel);

    const auto unscaled = ModelChain(bands, {0, 0, 0});
    std::size_t changed = 0;
    for (int y = 0; y < expected[1].height; ++y)
        for (int x = 0; x < expected[1].width; ++x)
            if (expected[1].At(x, y) != unscaled[1].At(x, y)) ++changed;
    if (!changed) Fail("scale-2 stage did not differ from the unscaled stage");

    // The middle level carries its scaled plane with no host snapshot.
    Plane first(8, 8, 3, kSentinel);
    Plane last(32, 32, 3, kSentinel);
    std::vector<Plane*> carry_snaps = {&first, nullptr, &last};
    const auto carry_status = RunChain(bands, scales, carry_snaps);
    RequireStatus(carry_status, HYPERCINE_STATUS_SUCCESS, "null-snapshot carry chain");
    CompareActive("null-snapshot carry first", first, expected[0], kSentinel);
    CompareActive("null-snapshot carry last", last, expected[2], kSentinel);
    if (last.samples != snaps[2].samples) Fail("null-snapshot carry changed the final plane");

    // Zero-only data still traverses the scale-2 dispatch.
    std::vector<LevelBands> zero_bands;
    std::vector<Plane> zero_snaps;
    std::vector<Plane*> zero_ptrs;
    for (int i = 0; i < 3; ++i) {
        const int size = 3 << i;
        zero_bands.push_back(MakeLevel(size, size, 1, 1u, 0, 0, true));
        const int out = size * 2;
        zero_snaps.emplace_back(out, out, 2, kSentinel);
    }
    for (Plane& snap : zero_snaps) zero_ptrs.push_back(&snap);
    const auto zero_status = RunChain(zero_bands, scales, zero_ptrs);
    RequireStatus(zero_status, HYPERCINE_STATUS_SUCCESS, "zero-only 0/2/0 chain");
    for (int i = 0; i < 3; ++i) {
        Plane zeros(zero_snaps[i].width, zero_snaps[i].height, 0, 0);
        CompareActive("zero-only stage " + std::to_string(i), zero_snaps[i], zeros, kSentinel);
    }
    return changed;
}

std::size_t SaturationCases() {
    struct Case {
        const char* name;
        int16_t ll;
        int16_t hl;
        std::array<int16_t, 2> pre;
        int pre_count;
        std::array<int16_t, 2> post;
        int post_count;
    };
    const Case cases[] = {
        {"negative below -8192", -32767, -3, {-8193, -8191}, 2, {-32768, -32764}, 2},
        {"negative at -8192", -32767, 0, {-8192, 0}, 1, {-32768, 0}, 1},
        {"positive at 8192", 32767, 1, {8192, 8191}, 2, {32767, 32764}, 2},
        {"positive above 8192", 32767, 5, {8193, 8190}, 2, {32767, 32760}, 2},
    };
    std::size_t ran = 0;
    for (const Case& item : cases) {
        LevelBands band;
        band.ll = Band::Minimal(3, 3, 5, 0);
        band.lh = Band::Minimal(3, 3, 6, 0);
        band.hl = Band::Minimal(3, 3, 7, 0);
        band.hh = Band::Minimal(3, 3, 8, 0);
        Flat(band.ll, item.ll);
        Flat(band.lh, 0);
        Flat(band.hl, item.hl);
        Flat(band.hh, 0);
        const auto unscaled = ModelChain({band}, {0});
        for (int i = 0; i < item.pre_count; ++i)
            if (!CountValue(unscaled[0], item.pre[i]))
                Fail(std::string(item.name) + ": fixture missed pre-scale value " +
                     std::to_string(item.pre[i]));
        Plane snap(6, 6, 3, kSentinel);
        const auto expected = ModelChain({band}, {2});
        for (int i = 0; i < item.post_count; ++i)
            if (!CountValue(expected[0], item.post[i]))
                Fail(std::string(item.name) + ": expected scaled value missing " +
                     std::to_string(item.post[i]));
        const std::vector<Plane*> snaps = {&snap};
        const auto status = RunChain({band}, {2}, snaps);
        RequireStatus(status, HYPERCINE_STATUS_SUCCESS, item.name);
        CompareActive(item.name, snap, expected[0], kSentinel);
        ++ran;
    }
    return ran;
}

std::size_t Llp8200Discriminator() {
    struct Case {
        int16_t ll;
        std::array<int16_t, 3> stages;
    };
    const Case cases[] = {
        {8192, {2048, 2048, 512}},
        {8200, {2050, 2048, 512}},
    };
    std::size_t ran = 0;
    for (const Case& item : cases) {
        std::vector<LevelBands> bands;
        for (int i = 0; i < 3; ++i) {
            const int width = 16 << i;
            const int height = 8 << i;
            bands.push_back(MakeLevel(width, height, 0, 0, 0, i == 0 ? item.ll : 0, true));
        }
        const std::vector<int> scales = {0, 2, 0};
        std::vector<Plane> snaps;
        for (int i = 0; i < 3; ++i) {
            const int width = (16 << i) * 2;
            const int height = (8 << i) * 2;
            snaps.emplace_back(width, height, 2, kSentinel);
        }
        std::vector<Plane*> ptrs;
        for (Plane& snap : snaps) ptrs.push_back(&snap);
        const auto expected = ModelChain(bands, scales);
        const auto status = RunChain(bands, scales, ptrs);
        RequireStatus(status, HYPERCINE_STATUS_SUCCESS, "LL=" + std::to_string(item.ll));
        for (int i = 0; i < 3; ++i) {
            const std::size_t active =
                static_cast<std::size_t>(expected[i].width) * static_cast<std::size_t>(expected[i].height);
            if (CountValue(expected[i], item.stages[i]) != active)
                Fail("LL=" + std::to_string(item.ll) + " scalar stage " + std::to_string(i) + " not uniform");
            CompareActive("LL=" + std::to_string(item.ll) + " stage " + std::to_string(i), snaps[i], expected[i],
                          kSentinel);
        }
        const std::size_t final_samples =
            static_cast<std::size_t>(snaps[2].width) * static_cast<std::size_t>(snaps[2].height);
        if (CountValue(snaps[2], 512) != final_samples) Fail("LL=8200 final plane is not all 512");
        std::cout << "PASS ll" << item.ll << " arithmetic stages=" << item.stages[0] << ',' << item.stages[1] << ','
                  << item.stages[2] << " final_samples=" << final_samples << " final_512="
                  << CountValue(snaps[2], 512) << " format_decision=separate\n";
        ++ran;
    }
    return ran;
}

}  // namespace

int main() {
    try {
        if (!MetalInverseDevicePresent()) {
            std::cerr << "SKIP: no Metal device\n";
            return 77;
        }
        const auto boundaries = PreflightBoundaryControls();
        const auto mixed = MixedScaleAndCarry();
        const auto saturation = SaturationCases();
        const auto arith = Llp8200Discriminator();
        std::cout << "PASS experimental chain scale preflight_controls=" << boundaries
                  << " mixed_scale2_changed_samples=" << mixed << " saturation_cases=" << saturation
                  << " ll8200_cases=" << arith << '\n';
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "FAIL: " << ex.what() << '\n';
        return 1;
    }
}
