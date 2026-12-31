// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "reduced_decode_plan.h"
#include "../../src/core/decode_spatial_geometry.h"

#include <cctype>
#include <limits>
#include <stdexcept>
#include <string>

namespace hypercine::reduced_research {
namespace {

using namespace HyperCine::decode_spatial;
constexpr std::uint32_t kChannels = ChannelCount;
constexpr std::uint32_t kPrecision = 10;
constexpr std::uint32_t kSpatialLevels = LevelCount;

[[noreturn]] void RefusePlan(const std::string& reason) {
    throw std::invalid_argument("plan validation failed: " + reason);
}

bool SamePlane(const PlaneGeometry& a, const PlaneGeometry& b) {
    return a.width == b.width && a.height == b.height &&
           a.pitch_samples == b.pitch_samples && a.bytes == b.bytes;
}

std::uint64_t Area(std::uint32_t width, std::uint32_t height) {
    return static_cast<std::uint64_t>(width) * height;
}

PlaneGeometry ReferencePlane(Extent plane) {
    return MakePlaneGeometry(static_cast<std::uint32_t>(plane.width),
                             static_cast<std::uint32_t>(plane.height));
}

SubbandPlan ConstructPlan(const ProgressiveYuv422P10& profile, ReducedResolution resolution) {
    const auto request = static_cast<HyperCine::DecodeResolution>(resolution);
    if (!ValidResolution(request)) throw std::invalid_argument("invalid reduced resolution");
    const Plan geometry{static_cast<int>(profile.width), static_cast<int>(profile.height), request};
    SubbandPlan plan;
    plan.resolution = resolution;
    plan.profile = profile;
    plan.chroma = ChromaSampling{};
    for (int channel = 0; channel < ChannelCount; ++channel) {
        plan.output[channel] = ReferencePlane(geometry.Output(channel));
        plan.device_output[PublicPlaneIndex(channel)] = plan.output[channel];
        for (int sb = 0; sb < SubbandsPerChannel; ++sb) {
            auto& list = sb < geometry.BandCount() ? plan.required_subbands[channel] : plan.skipped_subbands[channel];
            list.push_back(static_cast<std::uint8_t>(sb));
        }
        for (int step = 0; step < geometry.StageCount(); ++step) {
            const int level = LevelCount - 1 - step;
            const int base = FirstHighpass(level);
            StageGeometry stage;
            stage.channel = static_cast<WaveletChannel>(channel);
            stage.level = static_cast<std::uint8_t>(level);
            stage.input = ReferencePlane(geometry.BandPlane(channel, base));
            stage.output = ReferencePlane(geometry.Plane(channel, level));
            stage.highpass_subbands = {{static_cast<std::uint8_t>(base), static_cast<std::uint8_t>(base + 1),
                                        static_cast<std::uint8_t>(base + 2)}};
            plan.stages.push_back(stage);
        }
        for (std::uint8_t subband : plan.required_subbands[channel]) {
            BandGeometry band;
            band.channel = static_cast<WaveletChannel>(channel);
            band.subband = subband;
            band.level = static_cast<std::uint8_t>(BandLevel(subband));
            band.band = static_cast<std::uint8_t>(BandIndex(subband));
            band.plane = ReferencePlane(geometry.BandPlane(channel, subband));
            plan.bands.push_back(band);
            plan.work.required_band_samples += Area(band.plane.width, band.plane.height);
            plan.allocations.required_band_bytes += band.plane.bytes;
        }
    }
    for (const auto& stage : plan.stages) {
        plan.work.stage_input_samples += 4 * Area(stage.input.width, stage.input.height);
        plan.work.stage_output_samples += Area(stage.output.width, stage.output.height);
        if (stage.output.bytes > plan.allocations.largest_stage_buffer_bytes)
            plan.allocations.largest_stage_buffer_bytes = stage.output.bytes;
        const std::uint64_t scratch = static_cast<std::uint64_t>(stage.input.pitch_samples) * 4 * 2;
        if (scratch > plan.allocations.stage_row_scratch_bytes)
            plan.allocations.stage_row_scratch_bytes = scratch;
    }
    plan.work.total_stage_samples = plan.work.stage_input_samples + plan.work.stage_output_samples;
    plan.work.visited_bands = static_cast<std::uint32_t>(plan.bands.size());
    plan.work.stages_per_channel = static_cast<std::uint32_t>(plan.stages.size() / kChannels);
    for (const auto& plane : plan.output) plan.allocations.output_bytes += plane.bytes;
    plan.allocations.peak_bytes = plan.allocations.required_band_bytes +
                                  plan.allocations.output_bytes +
                                  plan.allocations.largest_stage_buffer_bytes +
                                  plan.allocations.stage_row_scratch_bytes;
    const PlaneGeometry full_luma = MakePlaneGeometry(profile.width, profile.height);
    const PlaneGeometry full_chroma = MakePlaneGeometry(profile.width / 2, profile.height);
    plan.allocations.full_resolution_output_bytes =
        static_cast<std::uint64_t>(full_luma.bytes) + 2 * static_cast<std::uint64_t>(full_chroma.bytes);
    return plan;
}

} // namespace

ReducedResolution ParseReducedResolution(std::string_view name) {
    std::string lowered;
    lowered.reserve(name.size());
    for (char c : name) {
        if (c == '\0' || static_cast<unsigned char>(c) > 0x7f)
            throw std::invalid_argument("unsupported reduced resolution");
        lowered.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
    }
    if (lowered == "full") return ReducedResolution::Full;
    if (lowered == "half") return ReducedResolution::Half;
    if (lowered == "quarter") return ReducedResolution::Quarter;
    if (lowered == "eighth") return ReducedResolution::Eighth;
    throw std::invalid_argument("unsupported reduced resolution");
}

const char* ResolutionName(ReducedResolution resolution) {
    switch (resolution) {
        case ReducedResolution::Full: return "full";
        case ReducedResolution::Half: return "half";
        case ReducedResolution::Quarter: return "quarter";
        case ReducedResolution::Eighth: return "eighth";
    }
    throw std::invalid_argument("invalid reduced resolution");
}

PlaneGeometry MakePlaneGeometry(std::uint32_t width, std::uint32_t height) {
    if (!width || !height) throw std::invalid_argument("plane geometry requires nonzero dimensions");
    const std::size_t pitch_bytes =
        PitchSamples(width) * 2;
    if (height > std::numeric_limits<std::size_t>::max() / pitch_bytes)
        throw std::invalid_argument("plane geometry overflows");
    PlaneGeometry geometry;
    geometry.width = width;
    geometry.height = height;
    geometry.pitch_samples = pitch_bytes / 2;
    geometry.bytes = pitch_bytes * height;
    return geometry;
}

void ValidateProfile(const ProgressiveYuv422P10& profile) {
    if (!profile.spatial_gop1)
        throw std::invalid_argument("reduced reference requires spatial GOP-1 transform");
    if (!profile.progressive)
        throw std::invalid_argument("reduced reference requires progressive sample flags");
    if (profile.channels != kChannels)
        throw std::invalid_argument("reduced reference requires three YUV422 channels");
    if (profile.precision != kPrecision)
        throw std::invalid_argument("reduced reference requires coded precision 10");
    if (profile.spatial_levels != kSpatialLevels)
        throw std::invalid_argument("reduced reference requires three spatial levels");
    if (profile.width < 64 || profile.width > 7680)
        throw std::invalid_argument("frame width outside supported range");
    if (profile.height < 64 || profile.height > 4320)
        throw std::invalid_argument("frame height outside supported range");
    if (profile.width % 16)
        throw std::invalid_argument("frame width is not a multiple of 16");
    if (profile.height % 8)
        throw std::invalid_argument("frame height is not a multiple of 8");
}

SubbandPlan BuildSubbandPlan(const ProgressiveYuv422P10& profile, ReducedResolution resolution) {
    ValidateProfile(profile);
    (void)ResolutionName(resolution);
    SubbandPlan plan = ConstructPlan(profile, resolution);
    ValidateSubbandPlan(plan);
    return plan;
}

void ValidateSubbandPlan(const SubbandPlan& plan) {
    ValidateProfile(plan.profile);
    (void)ResolutionName(plan.resolution);
    const SubbandPlan expected = ConstructPlan(plan.profile, plan.resolution);

    if (plan.chroma.horizontal_shift != expected.chroma.horizontal_shift ||
        plan.chroma.vertical_shift != expected.chroma.vertical_shift)
        RefusePlan("chroma sampling");
    for (std::size_t i = 0; i < plan.output.size(); ++i)
        if (!SamePlane(plan.output[i], expected.output[i])) RefusePlan("output geometry");
    for (std::size_t i = 0; i < plan.device_output.size(); ++i)
        if (!SamePlane(plan.device_output[i], expected.device_output[i]))
            RefusePlan("device output geometry");
    for (std::size_t c = 0; c < plan.required_subbands.size(); ++c) {
        if (plan.required_subbands[c] != expected.required_subbands[c])
            RefusePlan("required subbands");
        if (plan.skipped_subbands[c] != expected.skipped_subbands[c])
            RefusePlan("skipped subbands");
    }
    if (plan.bands.size() != expected.bands.size()) RefusePlan("required bands");
    for (std::size_t i = 0; i < plan.bands.size(); ++i) {
        const auto& got = plan.bands[i];
        const auto& want = expected.bands[i];
        if (got.channel != want.channel || got.subband != want.subband ||
            got.level != want.level || got.band != want.band ||
            !SamePlane(got.plane, want.plane))
            RefusePlan("required bands");
    }
    if (plan.stages.size() != expected.stages.size()) RefusePlan("stage geometry");
    for (std::size_t i = 0; i < plan.stages.size(); ++i) {
        const auto& got = plan.stages[i];
        const auto& want = expected.stages[i];
        if (got.channel != want.channel || got.level != want.level ||
            got.highpass_subbands != want.highpass_subbands ||
            !SamePlane(got.input, want.input) || !SamePlane(got.output, want.output))
            RefusePlan("stage geometry");
    }
    const auto& work = plan.work;
    const auto& expected_work = expected.work;
    if (work.required_band_samples != expected_work.required_band_samples ||
        work.stage_input_samples != expected_work.stage_input_samples ||
        work.stage_output_samples != expected_work.stage_output_samples ||
        work.total_stage_samples != expected_work.total_stage_samples ||
        work.visited_bands != expected_work.visited_bands ||
        work.stages_per_channel != expected_work.stages_per_channel)
        RefusePlan("work accounting");
    const auto& alloc = plan.allocations;
    const auto& expected_alloc = expected.allocations;
    if (alloc.required_band_bytes != expected_alloc.required_band_bytes ||
        alloc.output_bytes != expected_alloc.output_bytes ||
        alloc.largest_stage_buffer_bytes != expected_alloc.largest_stage_buffer_bytes ||
        alloc.stage_row_scratch_bytes != expected_alloc.stage_row_scratch_bytes ||
        alloc.peak_bytes != expected_alloc.peak_bytes ||
        alloc.full_resolution_output_bytes != expected_alloc.full_resolution_output_bytes)
        RefusePlan("allocation accounting");

    // Structural checks that do not depend on re-derivation: a reduced plan
    // must stay strictly smaller than the full frame and the stage chain must
    // land on the requested output geometry.
    if (plan.resolution != ReducedResolution::Full) {
        const auto& luma = plan.output[static_cast<std::size_t>(WaveletChannel::Y)];
        if (luma.width >= plan.profile.width || luma.height >= plan.profile.height)
            RefusePlan("reduced output is not smaller than the frame");
        if (alloc.output_bytes >= alloc.full_resolution_output_bytes)
            RefusePlan("reduced output allocation is not smaller than full");
    }
    for (std::size_t channel = 0; channel < kChannels; ++channel) {
        const auto& target = plan.output[channel];
        const StageGeometry* last = nullptr;
        for (const auto& stage : plan.stages)
            if (static_cast<std::size_t>(stage.channel) == channel) last = &stage;
        if (last) {
            if (!SamePlane(last->output, target))
                RefusePlan("final stage output geometry differs from requested output");
        } else {
            const BandGeometry* deepest = nullptr;
            for (const auto& band : plan.bands)
                if (static_cast<std::size_t>(band.channel) == channel && band.subband == 0)
                    deepest = &band;
            if (!deepest || !SamePlane(deepest->plane, target))
                RefusePlan("deepest LL geometry differs from reduced output");
        }
    }
}

} // namespace hypercine::reduced_research
