// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "reduced_decode_plan.h"

#include <cctype>
#include <limits>
#include <stdexcept>
#include <string>

namespace hypercine::reduced_research {
namespace {

constexpr std::uint32_t kChannels = 3;
constexpr std::uint32_t kPrecision = 10;
constexpr std::uint32_t kSpatialLevels = 3;
constexpr std::uint8_t kSubbandsPerChannel = 10;
constexpr std::uint8_t kSubbandLevel[kSubbandsPerChannel] = {2, 2, 2, 2, 1, 1, 1, 0, 0, 0};
constexpr std::uint8_t kSubbandBand[kSubbandsPerChannel] = {0, 1, 2, 3, 1, 2, 3, 1, 2, 3};

[[noreturn]] void RefusePlan(const std::string& reason) {
    throw std::invalid_argument("plan validation failed: " + reason);
}

std::uint8_t HighpassBase(std::uint8_t level) {
    switch (level) {
        case 2: return 1;
        case 1: return 4;
        case 0: return 7;
        default: throw std::invalid_argument("invalid spatial level");
    }
}

const std::vector<std::uint8_t>& RequiredFor(ReducedResolution resolution) {
    static const std::vector<std::uint8_t> full{0, 1, 2, 3, 4, 5, 6, 7, 8, 9};
    static const std::vector<std::uint8_t> half{0, 1, 2, 3, 4, 5, 6};
    static const std::vector<std::uint8_t> quarter{0, 1, 2, 3};
    static const std::vector<std::uint8_t> eighth{0};
    switch (resolution) {
        case ReducedResolution::Full: return full;
        case ReducedResolution::Half: return half;
        case ReducedResolution::Quarter: return quarter;
        case ReducedResolution::Eighth: return eighth;
    }
    throw std::invalid_argument("invalid reduced resolution");
}

std::vector<std::uint8_t> SkippedFor(ReducedResolution resolution) {
    const auto& required = RequiredFor(resolution);
    std::vector<std::uint8_t> skipped;
    for (std::uint8_t subband = 0; subband < kSubbandsPerChannel; ++subband) {
        bool present = false;
        for (std::uint8_t item : required) present = present || item == subband;
        if (!present) skipped.push_back(subband);
    }
    return skipped;
}

const std::vector<std::uint8_t>& StageLevelsFor(ReducedResolution resolution) {
    static const std::vector<std::uint8_t> full{2, 1, 0};
    static const std::vector<std::uint8_t> half{2, 1};
    static const std::vector<std::uint8_t> quarter{2};
    static const std::vector<std::uint8_t> eighth{};
    switch (resolution) {
        case ReducedResolution::Full: return full;
        case ReducedResolution::Half: return half;
        case ReducedResolution::Quarter: return quarter;
        case ReducedResolution::Eighth: return eighth;
    }
    throw std::invalid_argument("invalid reduced resolution");
}

bool SamePlane(const PlaneGeometry& a, const PlaneGeometry& b) {
    return a.width == b.width && a.height == b.height &&
           a.pitch_samples == b.pitch_samples && a.bytes == b.bytes;
}

std::uint64_t Area(std::uint32_t width, std::uint32_t height) {
    return static_cast<std::uint64_t>(width) * height;
}

PlaneGeometry BandGeometryFor(const ProgressiveYuv422P10& profile, std::uint32_t channel,
                              std::uint8_t level) {
    const std::uint32_t base_width = channel == 0 ? profile.width : profile.width / 2;
    const std::uint32_t divisor = 1u << (level + 1);
    return MakePlaneGeometry(base_width / divisor, profile.height / divisor);
}

SubbandPlan ConstructPlan(const ProgressiveYuv422P10& profile, ReducedResolution resolution) {
    (void)ResolutionName(resolution);
    SubbandPlan plan;
    plan.resolution = resolution;
    plan.profile = profile;
    plan.chroma = ChromaSampling{};
    const unsigned shift = static_cast<unsigned>(resolution);
    const std::uint32_t luma_width = profile.width / (1u << shift);
    const std::uint32_t luma_height = profile.height / (1u << shift);
    plan.output[static_cast<std::size_t>(WaveletChannel::Y)] =
        MakePlaneGeometry(luma_width, luma_height);
    const PlaneGeometry chroma = MakePlaneGeometry(luma_width / 2, luma_height);
    plan.output[static_cast<std::size_t>(WaveletChannel::V)] = chroma;
    plan.output[static_cast<std::size_t>(WaveletChannel::U)] = chroma;
    plan.device_output[static_cast<std::size_t>(OutputPlane::Y)] =
        plan.output[static_cast<std::size_t>(WaveletChannel::Y)];
    plan.device_output[static_cast<std::size_t>(OutputPlane::U)] =
        plan.output[static_cast<std::size_t>(WaveletChannel::U)];
    plan.device_output[static_cast<std::size_t>(OutputPlane::V)] =
        plan.output[static_cast<std::size_t>(WaveletChannel::V)];

    const auto& required = RequiredFor(resolution);
    const auto skipped = SkippedFor(resolution);
    for (std::size_t channel = 0; channel < kChannels; ++channel) {
        plan.required_subbands[channel] = required;
        plan.skipped_subbands[channel] = skipped;
    }

    const auto& stage_levels = StageLevelsFor(resolution);
    for (std::size_t channel = 0; channel < kChannels; ++channel) {
        for (std::uint8_t level : stage_levels) {
            StageGeometry stage;
            stage.channel = static_cast<WaveletChannel>(channel);
            stage.level = level;
            stage.input = BandGeometryFor(profile, static_cast<std::uint32_t>(channel), level);
            stage.output = MakePlaneGeometry(stage.input.width * 2, stage.input.height * 2);
            const std::uint8_t base = HighpassBase(level);
            stage.highpass_subbands = {{base, static_cast<std::uint8_t>(base + 1),
                                        static_cast<std::uint8_t>(base + 2)}};
            plan.stages.push_back(stage);
        }
    }

    for (std::size_t channel = 0; channel < kChannels; ++channel) {
        for (std::uint8_t subband : required) {
            BandGeometry band;
            band.channel = static_cast<WaveletChannel>(channel);
            band.subband = subband;
            band.level = kSubbandLevel[subband];
            band.band = kSubbandBand[subband];
            band.plane = BandGeometryFor(profile, static_cast<std::uint32_t>(channel), band.level);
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
        (static_cast<std::size_t>(width) * 2 + 15) & ~static_cast<std::size_t>(15);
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
