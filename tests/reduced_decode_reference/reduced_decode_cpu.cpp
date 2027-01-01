// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "reduced_decode_cpu.h"

#include "decode_spatial_scalar.h"

#include <algorithm>
#include <memory>
#include <stdexcept>
#include <string>

namespace hypercine::reduced_research {
namespace {

using detail::Generation;
using detail::InverseWavelet5To4;
using detail::OwnedSignedPlane;
using detail::SignedPlaneView;
using detail::SpatialBandInput;
using detail::SpatialLowpassOutput;
using detail::SpatialStageResult;

constexpr std::uint64_t kSyntheticSession = 0x782;

bool SameExtent(const PlaneGeometry& a, const PlaneGeometry& b) {
    return a.width == b.width && a.height == b.height;
}

bool SameGeometry(const PlaneGeometry& a, const PlaneGeometry& b) {
    return SameExtent(a, b) && a.pitch_samples == b.pitch_samples && a.bytes == b.bytes;
}

std::unique_ptr<OwnedSignedPlane> Materialize(const SyntheticPlane& band,
                                              const PlaneGeometry& geometry,
                                              std::size_t channel, std::uint8_t subband) {
    const std::string where = " (channel " + std::to_string(channel) + ", subband " +
                              std::to_string(unsigned(subband)) + ")";
    if (band.geometry.width == 0 && band.geometry.height == 0 && band.samples.empty())
        throw std::invalid_argument("missing required band" + where);
    if (!SameGeometry(band.geometry, geometry))
        throw std::invalid_argument("band geometry differs from plan" + where);
    const std::size_t samples = static_cast<std::size_t>(geometry.width) * geometry.height;
    if (band.samples.size() != samples)
        throw std::invalid_argument("band sample span differs from geometry" + where);
    auto plane = std::make_unique<OwnedSignedPlane>(geometry.width, geometry.height);
    const auto view = plane->view();
    const std::size_t pitch = view.pitch / 2;
    for (std::uint32_t y = 0; y < geometry.height; ++y)
        std::copy_n(band.samples.data() + static_cast<std::size_t>(y) * geometry.width,
                    geometry.width, view.data + static_cast<std::size_t>(y) * pitch);
    return plane;
}

SyntheticPlane CopyPlane(const SignedPlaneView& view, const PlaneGeometry& geometry) {
    if (view.width != geometry.width || view.height != geometry.height)
        throw std::invalid_argument("stage output geometry differs from requested output");
    SyntheticPlane plane;
    plane.geometry = geometry;
    plane.samples.resize(static_cast<std::size_t>(geometry.width) * geometry.height);
    const std::size_t pitch = view.pitch / 2;
    for (std::uint32_t y = 0; y < geometry.height; ++y)
        std::copy_n(view.data + static_cast<std::size_t>(y) * pitch, geometry.width,
                    plane.samples.begin() + static_cast<std::size_t>(y) * geometry.width);
    return plane;
}

SignedPlaneView ConstView(const OwnedSignedPlane& plane) {
    return plane.view();
}

} // namespace

ReducedReconstructionResult ReconstructReduced(const SubbandPlan& plan,
                                               const SyntheticBandFrame& frame,
                                               const StageObserver& on_stage) {
    ValidateSubbandPlan(plan);
    ReducedReconstructionResult result;
    for (std::size_t c = 0; c < 3; ++c) {
        const auto channel = static_cast<WaveletChannel>(c);
        const auto& required = plan.required_subbands[c];
        std::array<std::unique_ptr<OwnedSignedPlane>, 10> owned{};
        for (std::uint8_t subband : required) {
            const BandGeometry* band_geometry = nullptr;
            for (const auto& candidate : plan.bands)
                if (static_cast<std::size_t>(candidate.channel) == c &&
                    candidate.subband == subband)
                    band_geometry = &candidate;
            if (!band_geometry)
                throw std::invalid_argument("plan is missing a required band descriptor");
            owned[subband] = Materialize(frame.bands[c][subband], band_geometry->plane, c, subband);
            result.activity.bands_read[c].push_back(subband);
        }

        std::vector<const StageGeometry*> channel_stages;
        for (const auto& stage : plan.stages)
            if (static_cast<std::size_t>(stage.channel) == c) channel_stages.push_back(&stage);

        std::unique_ptr<OwnedSignedPlane> previous;
        for (std::size_t index = 0; index < channel_stages.size(); ++index) {
            const auto& stage = *channel_stages[index];
            const Generation generation{kSyntheticSession, static_cast<std::uint64_t>(c),
                                        static_cast<std::uint64_t>(index + 1)};
            const SignedPlaneView low =
                index == 0 ? ConstView(*owned[0]) : ConstView(*previous);
            if (!SameExtent(PlaneGeometry{low.width, low.height, 0, 0}, stage.input))
                throw std::invalid_argument("stage LL input geometry differs from plan");
            std::array<SignedPlaneView, 3> highs{};
            for (std::size_t h = 0; h < highs.size(); ++h) {
                const std::uint8_t subband = stage.highpass_subbands[h];
                if (subband >= owned.size() || !owned[subband])
                    throw std::invalid_argument("stage highpass band is not required by the plan");
                highs[h] = ConstView(*owned[subband]);
                if (!SameExtent(PlaneGeometry{highs[h].width, highs[h].height, 0, 0}, stage.input))
                    throw std::invalid_argument("stage highpass geometry differs from plan");
            }
            auto output = std::make_unique<OwnedSignedPlane>(stage.output.width, stage.output.height);
            if (output->view().width != stage.output.width ||
                output->view().height != stage.output.height)
                throw std::invalid_argument("stage output geometry differs from plan");
            const std::array<SpatialBandInput, 4> inputs{{
                {low, generation, static_cast<std::uint32_t>(c), 5, 0},
                {highs[0], generation, static_cast<std::uint32_t>(c), 5, 1},
                {highs[1], generation, static_cast<std::uint32_t>(c), 5, 2},
                {highs[2], generation, static_cast<std::uint32_t>(c), 5, 3},
            }};
            SpatialLowpassOutput destination{output->view(), generation,
                                             static_cast<std::uint32_t>(c), 4, 0};
            SpatialStageResult stage_result = SpatialStageResult::Canceled;
            try {
                stage_result = InverseWavelet5To4(inputs, destination);
            } catch (const std::invalid_argument& error) {
                throw std::invalid_argument(std::string("scalar inverse refused stage: ") +
                                            error.what());
            }
            if (stage_result != SpatialStageResult::Complete)
                throw std::invalid_argument("scalar inverse stage did not complete");
            result.activity.stages_dispatched.push_back({channel, stage.level});
            if (on_stage) on_stage(channel, stage.level, CopyPlane(ConstView(*output), stage.output));
            previous = std::move(output);
        }

        if (!channel_stages.empty()) {
            result.output[c] = CopyPlane(ConstView(*previous), plan.output[c]);
        } else {
            if (!owned[0])
                throw std::invalid_argument("reduced plan requires the deepest LL band");
            result.output[c] = CopyPlane(ConstView(*owned[0]), plan.output[c]);
        }
    }
    return result;
}

} // namespace hypercine::reduced_research
