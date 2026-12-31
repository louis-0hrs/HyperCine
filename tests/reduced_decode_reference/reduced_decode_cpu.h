// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "reduced_decode_plan.h"

#include <array>
#include <cstdint>
#include <functional>
#include <vector>

// Issue #782 first slice: test-only CPU reduced reconstruction over synthetic
// signed-16 bands. It reuses the existing scalar research inverse stage and
// executes only the bands and stages named by a validated SubbandPlan.
namespace hypercine::reduced_research {

// Tight row-major signed-16 plane with the plan's 16-byte geometry model.
struct SyntheticPlane {
    PlaneGeometry geometry{};
    std::vector<std::int16_t> samples;
};

// All ten band planes per wavelet channel for one synthetic progressive
// spatial GOP-1 frame. Bands not required by a plan may be absent.
struct SyntheticBandFrame {
    std::array<std::array<SyntheticPlane, 10>, 3> bands{};
};

struct StageDispatch {
    WaveletChannel channel = WaveletChannel::Y;
    std::uint8_t level = 0;
    bool operator==(const StageDispatch& other) const noexcept {
        return channel == other.channel && level == other.level;
    }
};

struct ReconstructionActivity {
    std::array<std::vector<std::uint8_t>, 3> bands_read{};
    std::vector<StageDispatch> stages_dispatched{};
};

struct ReducedReconstructionResult {
    std::array<SyntheticPlane, 3> output{};
    ReconstructionActivity activity{};
};

// Called with a copy of every completed stage output, per channel.
using StageObserver =
    std::function<void(WaveletChannel, std::uint8_t, const SyntheticPlane&)>;

// Runs only the required subbands and inverse stages of `plan`. Throws
// std::invalid_argument for an invalid/tampered plan, absent required band,
// band geometry or sample span mismatch, or scalar-stage refusal. Never
// falls back to a full decode.
ReducedReconstructionResult ReconstructReduced(
    const SubbandPlan& plan, const SyntheticBandFrame& frame,
    const StageObserver& on_stage = {});

} // namespace hypercine::reduced_research
