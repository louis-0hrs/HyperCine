// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #782 first slice: independent positive and negative tests for the
// test-only reduced-resolution geometry/subband-planning reference and its
// CPU synthetic-band reconstruction on progressive spatial GOP-1 YUV422 p10.
#include "reduced_decode_cpu.h"
#include "reduced_decode_plan.h"

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {

using hypercine::reduced_research::BandGeometry;
using hypercine::reduced_research::BuildSubbandPlan;
using hypercine::reduced_research::MakePlaneGeometry;
using hypercine::reduced_research::OutputPlane;
using hypercine::reduced_research::ParseReducedResolution;
using hypercine::reduced_research::PlaneGeometry;
using hypercine::reduced_research::ProgressiveYuv422P10;
using hypercine::reduced_research::ReconstructReduced;
using hypercine::reduced_research::ReducedResolution;
using hypercine::reduced_research::ReducedReconstructionResult;
using hypercine::reduced_research::ResolutionName;
using hypercine::reduced_research::StageDispatch;
using hypercine::reduced_research::StageObserver;
using hypercine::reduced_research::SubbandPlan;
using hypercine::reduced_research::SyntheticBandFrame;
using hypercine::reduced_research::SyntheticPlane;
using hypercine::reduced_research::ValidateProfile;
using hypercine::reduced_research::ValidateSubbandPlan;
using hypercine::reduced_research::WaveletChannel;

int checks = 0;

void check(bool condition, const std::string& what) {
    ++checks;
    if (!condition) throw std::runtime_error("check failed: " + what);
}

template <class F>
void expect_refused(F body, const std::string& needle, const std::string& label) {
    ++checks;
    try {
        body();
    } catch (const std::invalid_argument& error) {
        if (std::string(error.what()).find(needle) == std::string::npos)
            throw std::runtime_error(label + ": unexpected message: " + error.what());
        return;
    }
    throw std::runtime_error(label + ": expected std::invalid_argument");
}

ProgressiveYuv422P10 Profile(std::uint32_t width, std::uint32_t height) {
    ProgressiveYuv422P10 profile;
    profile.width = width;
    profile.height = height;
    return profile;
}

struct Dims {
    std::uint32_t width;
    std::uint32_t height;
};

bool SameDims(const PlaneGeometry& plane, Dims dims) {
    return plane.width == dims.width && plane.height == dims.height;
}

// Independent formulas used by the test (not shared with the implementation).
std::uint64_t TightSamples(std::uint32_t width, std::uint32_t height) {
    return static_cast<std::uint64_t>(width) * height;
}

std::uint64_t AlignedBytes(std::uint32_t width, std::uint32_t height) {
    const std::uint64_t row_bytes = (static_cast<std::uint64_t>(width) * 2 + 15) & ~std::uint64_t(15);
    return row_bytes * height;
}

std::uint64_t AlignedPitchSamples(std::uint32_t width) {
    return ((static_cast<std::uint64_t>(width) + 7) / 8) * 8;
}

Dims BandDims(std::uint32_t frame_width, std::uint32_t frame_height, int channel, int level) {
    const std::uint32_t base_width = channel == 0 ? frame_width : frame_width / 2;
    const std::uint32_t divisor = 1u << (level + 1);
    return {base_width / divisor, frame_height / divisor};
}

std::vector<std::uint8_t> Subbands(std::uint8_t first, std::uint8_t last_inclusive) {
    std::vector<std::uint8_t> out;
    for (std::uint8_t value = first; value <= last_inclusive; ++value) out.push_back(value);
    return out;
}

const std::vector<std::uint8_t>& Required(std::uint8_t last_inclusive) {
    static const std::vector<std::uint8_t> all = Subbands(0, 9);
    static const std::vector<std::uint8_t> half = Subbands(0, 6);
    static const std::vector<std::uint8_t> quarter = Subbands(0, 3);
    static const std::vector<std::uint8_t> eighth = Subbands(0, 0);
    if (last_inclusive == 9) return all;
    if (last_inclusive == 6) return half;
    if (last_inclusive == 3) return quarter;
    return eighth;
}

const BandGeometry& BandAt(const SubbandPlan& plan, int channel, int subband) {
    for (const auto& band : plan.bands) {
        if (static_cast<int>(band.channel) == channel && band.subband == subband) return band;
    }
    throw std::runtime_error("test expected a band descriptor");
}

void CheckProfilePlanGeometry(const SubbandPlan& plan, std::uint32_t width, std::uint32_t height,
                              Dims luma_output, Dims chroma_output, std::uint8_t last_required) {
    check(plan.output[static_cast<std::size_t>(WaveletChannel::Y)].width == luma_output.width &&
              plan.output[static_cast<std::size_t>(WaveletChannel::Y)].height == luma_output.height,
          "luma output geometry");
    check(plan.output[static_cast<std::size_t>(WaveletChannel::V)].width == chroma_output.width &&
              plan.output[static_cast<std::size_t>(WaveletChannel::V)].height == chroma_output.height,
          "V output geometry");
    check(plan.output[static_cast<std::size_t>(WaveletChannel::U)].width == chroma_output.width &&
              plan.output[static_cast<std::size_t>(WaveletChannel::U)].height == chroma_output.height,
          "U output geometry");
    check(plan.chroma.horizontal_shift == 1 && plan.chroma.vertical_shift == 0, "chroma sampling");
    check(plan.device_output[static_cast<std::size_t>(OutputPlane::Y)].width == luma_output.width &&
              plan.device_output[static_cast<std::size_t>(OutputPlane::U)].width == chroma_output.width &&
              plan.device_output[static_cast<std::size_t>(OutputPlane::V)].width == chroma_output.width &&
              plan.device_output[static_cast<std::size_t>(OutputPlane::U)].height == chroma_output.height &&
              plan.device_output[static_cast<std::size_t>(OutputPlane::V)].height == chroma_output.height,
          "device output order/geometry");
    check(plan.device_output[static_cast<std::size_t>(OutputPlane::U)].width ==
              plan.output[static_cast<std::size_t>(WaveletChannel::U)].width &&
              plan.device_output[static_cast<std::size_t>(OutputPlane::V)].width ==
                  plan.output[static_cast<std::size_t>(WaveletChannel::V)].width,
          "device output maps Y,U,V to Y,U,V");
    const auto& required = Required(last_required);
    for (std::size_t c = 0; c < 3; ++c) {
        check(plan.required_subbands[c] == required, "required subbands per channel");
        std::vector<std::uint8_t> skipped;
        for (std::uint8_t value = 0; value < 10; ++value)
            if (std::find(required.begin(), required.end(), value) == required.end())
                skipped.push_back(value);
        check(plan.skipped_subbands[c] == skipped, "skipped subbands per channel");
    }
    const std::size_t channels_with_required = 3;
    check(plan.bands.size() == channels_with_required * required.size(), "required band count");
    check(plan.work.visited_bands == plan.bands.size(), "visited band count");
    const std::uint32_t expected_stages =
        last_required == 9 ? 3 : last_required == 6 ? 2 : last_required == 3 ? 1 : 0;
    check(plan.stages.size() == 3 * expected_stages, "stage count");
    check(plan.work.stages_per_channel == expected_stages, "stages per channel");
    static const int level_for[10] = {2, 2, 2, 2, 1, 1, 1, 0, 0, 0};
    static const int band_for[10] = {0, 1, 2, 3, 1, 2, 3, 1, 2, 3};
    std::size_t index = 0;
    for (int channel = 0; channel < 3; ++channel) {
        for (std::uint8_t subband : required) {
            const auto& band = plan.bands[index++];
            const Dims dims = BandDims(width, height, channel, level_for[subband]);
            check(static_cast<int>(band.channel) == channel && band.subband == subband &&
                      band.level == level_for[subband] && band.band == band_for[subband],
                  "band descriptor identity");
            check(SameDims(band.plane, dims), "band descriptor geometry");
            check(band.plane.pitch_samples == AlignedPitchSamples(dims.width) &&
                      band.plane.bytes == AlignedBytes(dims.width, dims.height),
                  "band descriptor pitch/bytes");
        }
    }
    for (int channel = 0; channel < 3; ++channel) {
        for (std::uint32_t stage_index = 0; stage_index < expected_stages; ++stage_index) {
            const int level = static_cast<int>(2 - stage_index);
            const auto& stage = plan.stages[static_cast<std::size_t>(channel) * expected_stages +
                                            stage_index];
            const Dims input = BandDims(width, height, channel, level);
            check(static_cast<int>(stage.channel) == channel && stage.level == level, "stage identity");
            check(SameDims(stage.input, input), "stage input geometry");
            check(SameDims(stage.output, Dims{input.width * 2, input.height * 2}),
                  "stage output geometry");
            const std::uint8_t base = level == 2 ? 1 : level == 1 ? 4 : 7;
            check(stage.highpass_subbands[0] == base &&
                      stage.highpass_subbands[1] == static_cast<std::uint8_t>(base + 1) &&
                      stage.highpass_subbands[2] == static_cast<std::uint8_t>(base + 2),
                  "stage highpass subband mapping");
        }
    }
}

void SectionResolutionNames() {
    check(ParseReducedResolution("full") == ReducedResolution::Full, "parse full");
    check(ParseReducedResolution("Half") == ReducedResolution::Half, "parse Half");
    check(ParseReducedResolution("QUARTER") == ReducedResolution::Quarter, "parse QUARTER");
    check(ParseReducedResolution("eIgHtH") == ReducedResolution::Eighth, "parse eIgHtH");
    check(std::string(ResolutionName(ReducedResolution::Full)) == "full", "name full");
    check(std::string(ResolutionName(ReducedResolution::Half)) == "half", "name half");
    check(std::string(ResolutionName(ReducedResolution::Quarter)) == "quarter", "name quarter");
    check(std::string(ResolutionName(ReducedResolution::Eighth)) == "eighth", "name eighth");
    for (const char* bad : {"", "auto", "half ", " 1/2", "1/2", "eightht", "fullres", "0", "none"})
        expect_refused([&] { (void)ParseReducedResolution(bad); }, "reduced resolution",
                       std::string("parse refusal '") + bad + "'");
    expect_refused([] { (void)ParseReducedResolution(std::string_view("f\0ull", 5)); },
                   "reduced resolution", "parse embedded NUL");
    expect_refused([] { (void)ResolutionName(static_cast<ReducedResolution>(9)); },
                   "reduced resolution", "invalid resolution enum name");
    const auto profile = Profile(64, 64);
    check(BuildSubbandPlan(profile).resolution == ReducedResolution::Full,
          "default resolution is full");
    expect_refused([&] { (void)BuildSubbandPlan(profile, static_cast<ReducedResolution>(9)); },
                   "reduced resolution", "invalid resolution enum plan");
}

void SectionOutputGeometry() {
    // 3840x2160 nominal outputs required by #782: 1920x1080, 960x540, 480x270.
    const auto uhd = Profile(3840, 2160);
    const struct {
        ReducedResolution resolution;
        Dims luma;
        Dims chroma;
        std::uint8_t last_required;
    } uhd_rows[] = {
        {ReducedResolution::Full, {3840, 2160}, {1920, 2160}, 9},
        {ReducedResolution::Half, {1920, 1080}, {960, 1080}, 6},
        {ReducedResolution::Quarter, {960, 540}, {480, 540}, 3},
        {ReducedResolution::Eighth, {480, 270}, {240, 270}, 0},
    };
    for (const auto& row : uhd_rows) {
        const auto plan = BuildSubbandPlan(uhd, row.resolution);
        CheckProfilePlanGeometry(plan, 3840, 2160, row.luma, row.chroma, row.last_required);
    }
    // Explicit hard-coded band dimensions for 3840x2160.
    const auto uhd_full = BuildSubbandPlan(uhd);
    static const Dims luma_bands[3] = {{1920, 1080}, {960, 540}, {480, 270}};
    static const Dims chroma_bands[3] = {{960, 1080}, {480, 540}, {240, 270}};
    for (int level = 0; level < 3; ++level) {
        check(SameDims(BandAt(uhd_full, 0, level == 2 ? 0 : level == 1 ? 4 : 7).plane,
                       luma_bands[level]),
              "3840 luma band dims");
        check(SameDims(BandAt(uhd_full, 1, level == 2 ? 0 : level == 1 ? 4 : 7).plane,
                       chroma_bands[level]),
              "3840 chroma band dims");
    }

    // 1920x1080 geometry and nominal outputs.
    const auto hd = Profile(1920, 1080);
    const struct {
        ReducedResolution resolution;
        Dims luma;
        Dims chroma;
        std::uint8_t last_required;
    } hd_rows[] = {
        {ReducedResolution::Full, {1920, 1080}, {960, 1080}, 9},
        {ReducedResolution::Half, {960, 540}, {480, 540}, 6},
        {ReducedResolution::Quarter, {480, 270}, {240, 270}, 3},
        {ReducedResolution::Eighth, {240, 135}, {120, 135}, 0},
    };
    for (const auto& row : hd_rows) {
        const auto plan = BuildSubbandPlan(hd, row.resolution);
        CheckProfilePlanGeometry(plan, 1920, 1080, row.luma, row.chroma, row.last_required);
    }
    const auto hd_full = BuildSubbandPlan(hd);
    check(SameDims(BandAt(hd_full, 0, 0).plane, Dims{240, 135}) &&
              SameDims(BandAt(hd_full, 0, 3).plane, Dims{240, 135}) &&
              SameDims(BandAt(hd_full, 0, 4).plane, Dims{480, 270}) &&
              SameDims(BandAt(hd_full, 0, 7).plane, Dims{960, 540}),
          "1080p luma band dims");
    check(SameDims(BandAt(hd_full, 2, 0).plane, Dims{120, 135}) &&
              SameDims(BandAt(hd_full, 2, 4).plane, Dims{240, 270}) &&
              SameDims(BandAt(hd_full, 2, 7).plane, Dims{480, 540}),
          "1080p chroma band dims");

    // 64x64 fixture geometry.
    const auto tiny = Profile(64, 64);
    const struct {
        ReducedResolution resolution;
        Dims luma;
        Dims chroma;
        std::uint8_t last_required;
    } tiny_rows[] = {
        {ReducedResolution::Full, {64, 64}, {32, 64}, 9},
        {ReducedResolution::Half, {32, 32}, {16, 32}, 6},
        {ReducedResolution::Quarter, {16, 16}, {8, 16}, 3},
        {ReducedResolution::Eighth, {8, 8}, {4, 8}, 0},
    };
    for (const auto& row : tiny_rows) {
        const auto plan = BuildSubbandPlan(tiny, row.resolution);
        CheckProfilePlanGeometry(plan, 64, 64, row.luma, row.chroma, row.last_required);
    }
    const auto tiny_full = BuildSubbandPlan(tiny);
    check(SameDims(BandAt(tiny_full, 0, 0).plane, Dims{8, 8}) &&
              SameDims(BandAt(tiny_full, 0, 4).plane, Dims{16, 16}) &&
              SameDims(BandAt(tiny_full, 0, 7).plane, Dims{32, 32}),
          "64x64 luma band dims");
    check(SameDims(BandAt(tiny_full, 1, 0).plane, Dims{4, 8}) &&
              SameDims(BandAt(tiny_full, 1, 4).plane, Dims{8, 16}) &&
              SameDims(BandAt(tiny_full, 1, 7).plane, Dims{16, 32}),
          "64x64 chroma band dims");

    // 80x72 is a legal parser geometry with non-multiple-of-8 band widths.
    const auto odd = Profile(80, 72);
    const auto odd_eighth = BuildSubbandPlan(odd, ReducedResolution::Eighth);
    check(SameDims(odd_eighth.output[0], Dims{10, 9}) &&
              SameDims(odd_eighth.output[1], Dims{5, 9}) &&
              SameDims(odd_eighth.output[2], Dims{5, 9}),
          "80x72 eighth outputs");
    check(odd_eighth.output[0].pitch_samples == 16 && odd_eighth.output[0].bytes == 288,
          "80x72 eighth luma aligned storage");
    check(odd_eighth.output[1].pitch_samples == 8 && odd_eighth.output[1].bytes == 144,
          "80x72 eighth chroma aligned storage");
    check(SameDims(BandAt(odd_eighth, 0, 0).plane, Dims{10, 9}) &&
              SameDims(BandAt(odd_eighth, 1, 0).plane, Dims{5, 9}),
          "80x72 eighth band geometry");
    const auto odd_full = BuildSubbandPlan(odd);
    check(SameDims(BandAt(odd_full, 0, 4).plane, Dims{20, 18}) &&
              SameDims(BandAt(odd_full, 0, 7).plane, Dims{40, 36}) &&
              SameDims(BandAt(odd_full, 0, 1).plane, Dims{10, 9}) &&
              SameDims(BandAt(odd_full, 1, 1).plane, Dims{5, 9}) &&
              SameDims(BandAt(odd_full, 1, 4).plane, Dims{10, 18}) &&
              SameDims(BandAt(odd_full, 1, 7).plane, Dims{20, 36}),
          "80x72 full band geometry");
    check(MakePlaneGeometry(5, 9).pitch_samples == 8 && MakePlaneGeometry(5, 9).bytes == 144 &&
              MakePlaneGeometry(10, 18).pitch_samples == 16 &&
              MakePlaneGeometry(10, 18).bytes == 576,
          "make plane geometry alignment");
}

void SectionLevelSelectionAndAccounting() {
    const auto uhd = Profile(3840, 2160);
    struct Row {
        ReducedResolution resolution;
        std::uint8_t last_required;
        std::uint32_t stages;
        std::uint32_t bands;
        std::uint64_t band_samples;
        std::uint64_t band_bytes;
        std::uint64_t output_bytes;
        std::uint64_t largest_stage;
        std::uint64_t row_scratch;
        std::uint64_t peak;
    };
    const Row rows[] = {
        {ReducedResolution::Full, 9, 3, 30, 16588800, 33177600, 33177600, 16588800, 15360, 82959360},
        {ReducedResolution::Half, 6, 2, 21, 4147200, 8294400, 8294400, 4147200, 7680, 20743680},
        {ReducedResolution::Quarter, 3, 1, 12, 1036800, 2073600, 2073600, 1036800, 3840, 5187840},
        {ReducedResolution::Eighth, 0, 0, 3, 259200, 518400, 518400, 0, 0, 1036800},
    };
    for (const auto& row : rows) {
        const auto plan = BuildSubbandPlan(uhd, row.resolution);
        check(plan.work.visited_bands == row.bands, "uhd visited bands");
        check(plan.stages.size() == 3 * row.stages, "uhd stage count");
        check(plan.work.stages_per_channel == row.stages, "uhd stages per channel");
        check(plan.work.required_band_samples == row.band_samples, "uhd required band samples");
        check(plan.allocations.required_band_bytes == row.band_bytes, "uhd required band bytes");
        check(plan.allocations.output_bytes == row.output_bytes, "uhd output bytes");
        check(plan.allocations.largest_stage_buffer_bytes == row.largest_stage,
              "uhd largest stage buffer");
        check(plan.allocations.stage_row_scratch_bytes == row.row_scratch, "uhd row scratch");
        check(plan.allocations.peak_bytes == row.peak, "uhd peak bytes");
        check(plan.allocations.full_resolution_output_bytes == 33177600,
              "uhd full resolution output bytes");
        check(plan.work.stage_input_samples == plan.work.stage_output_samples,
              "stage input equals output samples (4 bands in, doubled plane out)");
        check(plan.work.total_stage_samples ==
                  plan.work.stage_input_samples + plan.work.stage_output_samples,
              "total stage samples sum");
        check(plan.allocations.peak_bytes ==
                  plan.allocations.required_band_bytes + plan.allocations.output_bytes +
                      plan.allocations.largest_stage_buffer_bytes +
                      plan.allocations.stage_row_scratch_bytes,
              "peak bytes sum");
        if (row.resolution == ReducedResolution::Eighth) {
            check(plan.work.stage_input_samples == 0 && plan.work.stage_output_samples == 0,
                  "eighth has no stage workload");
            check(plan.stages.empty(), "eighth has no inverse stages");
        } else {
            check(plan.work.stage_output_samples > 0, "stage workload positive");
        }
    }
    // (1/4, 1/16, 1/64) coefficient workload relationships.
    const auto full = BuildSubbandPlan(uhd, ReducedResolution::Full);
    const auto half = BuildSubbandPlan(uhd, ReducedResolution::Half);
    const auto quarter = BuildSubbandPlan(uhd, ReducedResolution::Quarter);
    const auto eighth = BuildSubbandPlan(uhd, ReducedResolution::Eighth);
    check(full.work.required_band_samples == 4 * half.work.required_band_samples &&
              full.work.required_band_samples == 16 * quarter.work.required_band_samples &&
              full.work.required_band_samples == 64 * eighth.work.required_band_samples,
          "work accounting quarters");
    check(full.allocations.peak_bytes > half.allocations.peak_bytes &&
              half.allocations.peak_bytes > quarter.allocations.peak_bytes &&
              quarter.allocations.peak_bytes > eighth.allocations.peak_bytes,
          "peak allocation strictly decreases");
    check(full.allocations.output_bytes > half.allocations.output_bytes &&
              half.allocations.output_bytes > quarter.allocations.output_bytes &&
              quarter.allocations.output_bytes > eighth.allocations.output_bytes,
          "output allocation strictly decreases");
    check(eighth.allocations.largest_stage_buffer_bytes == 0 &&
              eighth.allocations.stage_row_scratch_bytes == 0,
          "eighth has no stage allocation");
    check(eighth.allocations.peak_bytes ==
              eighth.allocations.required_band_bytes + eighth.allocations.output_bytes,
          "eighth peak is band plus output storage");

    // 1080p accounting.
    const auto hd = Profile(1920, 1080);
    struct HdRow {
        ReducedResolution resolution;
        std::uint64_t band_samples;
        std::uint64_t output_bytes;
    };
    const HdRow hd_rows[] = {
        {ReducedResolution::Full, 4147200, 8294400},
        {ReducedResolution::Half, 1036800, 2073600},
        {ReducedResolution::Quarter, 259200, 518400},
        {ReducedResolution::Eighth, 64800, 129600},
    };
    for (const auto& row : hd_rows) {
        const auto plan = BuildSubbandPlan(hd, row.resolution);
        check(plan.work.required_band_samples == row.band_samples, "1080p required band samples");
        check(plan.allocations.output_bytes == row.output_bytes, "1080p output bytes");
        check(plan.allocations.required_band_bytes == 2 * row.band_samples,
              "1080p aligned band bytes");
        check(plan.allocations.full_resolution_output_bytes == 8294400,
              "1080p full resolution output bytes");
    }

    // 80x72 aligned-padding accounting: tight samples diverge from aligned bytes.
    const auto odd = Profile(80, 72);
    const auto odd_full = BuildSubbandPlan(odd);
    const auto odd_half = BuildSubbandPlan(odd, ReducedResolution::Half);
    const auto odd_quarter = BuildSubbandPlan(odd, ReducedResolution::Quarter);
    const auto odd_eighth = BuildSubbandPlan(odd, ReducedResolution::Eighth);
    check(odd_full.work.required_band_samples == 11520 &&
              odd_half.work.required_band_samples == 2880 &&
              odd_quarter.work.required_band_samples == 720 &&
              odd_eighth.work.required_band_samples == 180,
          "80x72 tight sample accounting");
    check(odd_full.allocations.required_band_bytes ==
              [&] {
                  std::uint64_t total = 0;
                  for (const auto& band : odd_full.bands)
                      total += AlignedBytes(band.plane.width, band.plane.height);
                  return total;
              }(),
          "80x72 band bytes sum aligned");
    check(odd_eighth.allocations.required_band_bytes == 576 &&
              odd_eighth.allocations.output_bytes == 576 && odd_eighth.allocations.peak_bytes == 1152,
          "80x72 eighth allocation uses aligned row padding");
    check(odd_full.allocations.output_bytes ==
              AlignedBytes(80, 72) + 2 * AlignedBytes(40, 72),
          "80x72 full output bytes");
    check(odd_half.allocations.output_bytes ==
              AlignedBytes(40, 36) + 2 * AlignedBytes(20, 36),
          "80x72 half output bytes");
    check(odd_quarter.allocations.output_bytes ==
              AlignedBytes(20, 18) + 2 * AlignedBytes(10, 18),
          "80x72 quarter output bytes");
    check(odd_eighth.allocations.output_bytes ==
              AlignedBytes(10, 9) + 2 * AlignedBytes(5, 9),
          "80x72 eighth output bytes");
    check(odd_full.allocations.peak_bytes > odd_half.allocations.peak_bytes &&
              odd_half.allocations.peak_bytes > odd_quarter.allocations.peak_bytes &&
              odd_quarter.allocations.peak_bytes > odd_eighth.allocations.peak_bytes,
          "80x72 peak allocation strictly decreases");
}

void SectionProfileRefusals() {
    struct Case {
        ProgressiveYuv422P10 profile;
        const char* needle;
        const char* label;
    };
    ProgressiveYuv422P10 p = Profile(64, 64);
    std::vector<Case> cases;
    { auto bad = p; bad.channels = 4; cases.push_back({bad, "channels", "channels 4"}); }
    { auto bad = p; bad.channels = 2; cases.push_back({bad, "channels", "channels 2"}); }
    { auto bad = p; bad.precision = 12; cases.push_back({bad, "precision", "precision 12"}); }
    { auto bad = p; bad.precision = 8; cases.push_back({bad, "precision", "precision 8"}); }
    { auto bad = p; bad.spatial_levels = 2; cases.push_back({bad, "spatial levels", "levels 2"}); }
    { auto bad = p; bad.spatial_levels = 4; cases.push_back({bad, "spatial levels", "levels 4"}); }
    { auto bad = p; bad.progressive = false; cases.push_back({bad, "progressive", "interlaced"}); }
    { auto bad = p; bad.spatial_gop1 = false; cases.push_back({bad, "spatial GOP-1", "temporal"}); }
    { auto bad = p; bad.width = 48; cases.push_back({bad, "width", "width 48"}); }
    { auto bad = p; bad.width = 64 - 16; cases.push_back({bad, "width", "width 48b"}); }
    { auto bad = p; bad.width = 72; cases.push_back({bad, "multiple of 16", "width 72"}); }
    { auto bad = p; bad.width = 7696; cases.push_back({bad, "width", "width 7696"}); }
    { auto bad = p; bad.width = 0; cases.push_back({bad, "width", "width 0"}); }
    { auto bad = p; bad.height = 40; cases.push_back({bad, "height", "height 40"}); }
    { auto bad = p; bad.height = 68; cases.push_back({bad, "multiple of 8", "height 68"}); }
    { auto bad = p; bad.height = 4328; cases.push_back({bad, "height", "height 4328"}); }
    { auto bad = p; bad.height = 0; cases.push_back({bad, "height", "height 0"}); }
    for (const auto& item : cases) {
        expect_refused([&] { ValidateProfile(item.profile); }, item.needle, item.label);
        for (ReducedResolution resolution : {ReducedResolution::Full, ReducedResolution::Half,
                                             ReducedResolution::Quarter, ReducedResolution::Eighth})
            expect_refused([&] { (void)BuildSubbandPlan(item.profile, resolution); }, item.needle,
                           std::string(item.label) + " refuses every resolution");
    }
}

void SectionPlanValidationTamperControls() {
    const auto profile = Profile(64, 64);
    const SubbandPlan valid = BuildSubbandPlan(profile, ReducedResolution::Half);
    check(valid.bands.size() == 21 && valid.stages.size() == 6, "valid half base plan");

    auto mutate = [&](const char* needle, const char* label, const auto& change) {
        SubbandPlan tampered = valid;
        change(tampered);
        expect_refused([&] { ValidateSubbandPlan(tampered); }, needle, label);
    };
    mutate("invalid reduced resolution", "invalid resolution enum",
           [](SubbandPlan& p) { p.resolution = static_cast<ReducedResolution>(9); });
    mutate("required subbands", "missing required subband",
           [](SubbandPlan& p) { p.required_subbands[1].pop_back(); });
    mutate("required subbands", "duplicate required subband", [](SubbandPlan& p) {
        p.required_subbands[0][1] = p.required_subbands[0][0];
    });
    mutate("required subbands", "extra required subband",
           [](SubbandPlan& p) { p.required_subbands[0].push_back(7); });
    mutate("skipped subbands", "wrong skipped subband",
           [](SubbandPlan& p) { p.skipped_subbands[2].pop_back(); });
    mutate("skipped subbands", "skipped carries required subband",
           [](SubbandPlan& p) { p.skipped_subbands[0].push_back(6); });
    mutate("output geometry", "luma output width changed",
           [](SubbandPlan& p) { p.output[0].width += 1; });
    mutate("output geometry", "chroma output height changed",
           [](SubbandPlan& p) { p.output[2].height += 1; });
    mutate("output geometry", "output pitch changed",
           [](SubbandPlan& p) { p.output[0].pitch_samples += 8; });
    mutate("device output geometry", "device output width changed",
           [](SubbandPlan& p) { p.device_output[1].width += 1; });
    mutate("chroma sampling", "chroma horizontal shift changed",
           [](SubbandPlan& p) { p.chroma.horizontal_shift = 2; });
    mutate("chroma sampling", "chroma vertical shift changed",
           [](SubbandPlan& p) { p.chroma.vertical_shift = 1; });
    mutate("required bands", "missing band descriptor",
           [](SubbandPlan& p) { p.bands.pop_back(); });
    mutate("required bands", "band subband changed",
           [](SubbandPlan& p) { p.bands[3].subband = 2; });
    mutate("required bands", "band level changed",
           [](SubbandPlan& p) { p.bands[0].level = 1; });
    mutate("required bands", "band band changed",
           [](SubbandPlan& p) { p.bands[0].band = 1; });
    mutate("required bands", "band channel changed",
           [](SubbandPlan& p) { p.bands[0].channel = WaveletChannel::V; });
    mutate("required bands", "band width changed",
           [](SubbandPlan& p) { p.bands[0].plane.width += 1; });
    mutate("required bands", "band bytes changed",
           [](SubbandPlan& p) { p.bands[0].plane.bytes += 2; });
    mutate("required bands", "band order swapped",
           [](SubbandPlan& p) { std::swap(p.bands[0], p.bands[1]); });
    mutate("stage geometry", "missing stage", [](SubbandPlan& p) { p.stages.pop_back(); });
    mutate("stage geometry", "stage level changed",
           [](SubbandPlan& p) { p.stages[0].level = 1; });
    mutate("stage geometry", "stage channel changed",
           [](SubbandPlan& p) { p.stages[0].channel = WaveletChannel::V; });
    mutate("stage geometry", "stage highpass subband changed",
           [](SubbandPlan& p) { p.stages[0].highpass_subbands[1] = 0; });
    mutate("stage geometry", "stage input changed",
           [](SubbandPlan& p) { p.stages[0].input.width += 1; });
    mutate("stage geometry", "stage output changed",
           [](SubbandPlan& p) { p.stages[0].output.height += 1; });
    mutate("work accounting", "required band samples changed",
           [](SubbandPlan& p) { p.work.required_band_samples += 1; });
    mutate("work accounting", "stage input samples changed",
           [](SubbandPlan& p) { p.work.stage_input_samples += 1; });
    mutate("work accounting", "stage output samples changed",
           [](SubbandPlan& p) { p.work.stage_output_samples += 1; });
    mutate("work accounting", "total stage samples changed",
           [](SubbandPlan& p) { p.work.total_stage_samples += 1; });
    mutate("work accounting", "visited bands changed",
           [](SubbandPlan& p) { p.work.visited_bands += 1; });
    mutate("work accounting", "stages per channel changed",
           [](SubbandPlan& p) { p.work.stages_per_channel += 1; });
    mutate("allocation accounting", "required band bytes changed",
           [](SubbandPlan& p) { p.allocations.required_band_bytes += 1; });
    mutate("allocation accounting", "output bytes changed",
           [](SubbandPlan& p) { p.allocations.output_bytes += 1; });
    mutate("allocation accounting", "largest stage buffer changed",
           [](SubbandPlan& p) { p.allocations.largest_stage_buffer_bytes += 1; });
    mutate("allocation accounting", "row scratch changed",
           [](SubbandPlan& p) { p.allocations.stage_row_scratch_bytes += 1; });
    mutate("allocation accounting", "peak bytes changed",
           [](SubbandPlan& p) { p.allocations.peak_bytes += 1; });
    mutate("allocation accounting", "full resolution output changed",
           [](SubbandPlan& p) { p.allocations.full_resolution_output_bytes += 1; });
    mutate("channels", "profile channels changed",
           [](SubbandPlan& p) { p.profile.channels = 4; });

    // A resolution relabel without matching geometry/lists must fail too.
    SubbandPlan relabelled = BuildSubbandPlan(profile, ReducedResolution::Full);
    relabelled.resolution = ReducedResolution::Half;
    expect_refused([&] { ValidateSubbandPlan(relabelled); }, "plan validation failed",
                   "relabelled resolution");
}

struct SplitMix64 {
    std::uint64_t state;
    explicit SplitMix64(std::uint64_t seed) : state(seed) {}
    std::uint64_t next() {
        std::uint64_t z = (state += 0x9E3779B97F4A7C15ULL);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }
};

SyntheticBandFrame MakeSyntheticFrame(const SubbandPlan& full_plan) {
    SyntheticBandFrame frame;
    for (int channel = 0; channel < 3; ++channel) {
        for (int subband = 0; subband < 10; ++subband) {
            const auto& band = BandAt(full_plan, channel, subband);
            SyntheticPlane plane;
            plane.geometry = band.plane;
            const std::size_t count =
                static_cast<std::size_t>(band.plane.width) * band.plane.height;
            plane.samples.resize(count);
            SplitMix64 rng(0x1337BEEFULL ^ (std::uint64_t(channel + 1) * 0x9E3779B97F4A7C15ULL) ^
                           (std::uint64_t(subband + 1) * 0xBF58476D1CE4E5B9ULL));
            for (std::size_t i = 0; i < count; ++i) {
                const std::uint64_t value = rng.next();
                std::int16_t sample;
                switch (i % 13) {
                    case 0: sample = 32767; break;
                    case 1: sample = -32768; break;
                    case 2: sample = 0; break;
                    case 3: sample = (i & 1) ? 1 : -1; break;
                    default: sample = static_cast<std::int16_t>((value & 0x3FF) - 512); break;
                }
                if (channel == 1 && (i % 7) == 0) sample = static_cast<std::int16_t>(-int(sample));
                if (channel == 2 && (i % 5) == 0) sample = static_cast<std::int16_t>(sample ^ 0x155);
                plane.samples[i] = sample;
            }
            if (count) {
                plane.samples.front() = static_cast<std::int16_t>(channel == 0 ? 32767 : channel == 1 ? -32768 : 12321);
                plane.samples.back() = static_cast<std::int16_t>(channel == 0 ? -32768 : channel == 1 ? 32767 : -12321);
            }
            frame.bands[channel][subband] = std::move(plane);
        }
    }
    return frame;
}

bool SameSamples(const SyntheticPlane& a, const SyntheticPlane& b) {
    return a.samples == b.samples;
}

void CheckOutputMatches(const SyntheticPlane& got, const SyntheticPlane& want, Dims dims,
                        const std::string& label) {
    check(got.geometry.width == dims.width && got.geometry.height == dims.height,
          label + " output dims");
    check(got.geometry.pitch_samples == AlignedPitchSamples(dims.width) &&
              got.geometry.bytes == AlignedBytes(dims.width, dims.height),
          label + " output pitch/bytes");
    check(got.samples.size() == want.samples.size(), label + " sample count");
    check(SameSamples(got, want), label + " bit-exact samples");
}

void SectionReconstruction(std::uint32_t width, std::uint32_t height) {
    const auto profile = Profile(width, height);
    const auto full_plan = BuildSubbandPlan(profile, ReducedResolution::Full);
    const auto half_plan = BuildSubbandPlan(profile, ReducedResolution::Half);
    const auto quarter_plan = BuildSubbandPlan(profile, ReducedResolution::Quarter);
    const auto eighth_plan = BuildSubbandPlan(profile, ReducedResolution::Eighth);
    const SyntheticBandFrame full_frame = MakeSyntheticFrame(full_plan);

    struct Capture {
        std::array<std::vector<std::pair<std::uint8_t, SyntheticPlane>>, 3> stages;
    } capture;
    StageObserver observer = [&](WaveletChannel channel, std::uint8_t level,
                                 const SyntheticPlane& plane) {
        capture.stages[static_cast<std::size_t>(channel)].push_back({level, plane});
    };
    const auto full_result = ReconstructReduced(full_plan, full_frame, observer);
    check(full_result.activity.stages_dispatched.size() == 9, "full dispatch count");
    {
        static const std::uint8_t levels[9] = {2, 1, 0, 2, 1, 0, 2, 1, 0};
        for (std::size_t i = 0; i < full_result.activity.stages_dispatched.size(); ++i)
            check(static_cast<std::size_t>(full_result.activity.stages_dispatched[i].channel) ==
                          i / 3 &&
                      full_result.activity.stages_dispatched[i].level == levels[i],
                  "full dispatch order");
    }
    for (std::size_t c = 0; c < 3; ++c) {
        check(full_result.activity.bands_read[c] == Required(9), "full bands read");
        check(capture.stages[c].size() == 3, "full observer stage count");
        check(capture.stages[c][0].first == 2 && capture.stages[c][1].first == 1 &&
                  capture.stages[c][2].first == 0,
              "full observer stage levels");
        CheckOutputMatches(full_result.output[c], capture.stages[c][2].second,
                           {full_plan.output[c].width, full_plan.output[c].height},
                           "full final vs observer");
    }
    check(full_result.output[0].samples != full_result.output[1].samples &&
              full_result.output[0].samples != full_result.output[2].samples &&
              full_result.output[1].samples != full_result.output[2].samples,
          "synthetic channels stay asymmetric");
    bool frame_has_min = false, frame_has_max = false;
    for (const std::int16_t sample : full_frame.bands[0][0].samples) {
        frame_has_min = frame_has_min || sample == std::numeric_limits<std::int16_t>::min();
        frame_has_max = frame_has_max || sample == std::numeric_limits<std::int16_t>::max();
    }
    check(frame_has_min && frame_has_max, "synthetic LL band carries boundary extremes");

    const auto check_reduced = [&](const SubbandPlan& plan, std::uint8_t last_required,
                                   std::uint8_t observed_stage_count,
                                   const std::array<SyntheticPlane, 3>& expected,
                                   const char* label) {
        const auto result = ReconstructReduced(plan, full_frame);
        for (std::size_t c = 0; c < 3; ++c) {
            check(result.activity.bands_read[c] == Required(last_required),
                  std::string(label) + " bands read");
            CheckOutputMatches(result.output[c], expected[c],
                               {plan.output[c].width, plan.output[c].height},
                               std::string(label) + " reconstruction");
        }
        check(result.activity.stages_dispatched.size() ==
                  static_cast<std::size_t>(3 * observed_stage_count),
              std::string(label) + " dispatch count");
        std::vector<StageDispatch> expected_dispatches;
        for (std::size_t c = 0; c < 3; ++c) {
            for (int stage = 0; stage < observed_stage_count; ++stage) {
                expected_dispatches.push_back(
                    {static_cast<WaveletChannel>(c), static_cast<std::uint8_t>(2 - stage)});
            }
        }
        check(result.activity.stages_dispatched == expected_dispatches,
              std::string(label) + " dispatch order");
    };

    std::array<SyntheticPlane, 3> expected_quarter{};
    std::array<SyntheticPlane, 3> expected_half{};
    std::array<SyntheticPlane, 3> expected_eighth{};
    for (std::size_t c = 0; c < 3; ++c) {
        expected_quarter[c] = capture.stages[c][0].second;
        expected_half[c] = capture.stages[c][1].second;
        expected_eighth[c] = full_frame.bands[c][0];
    }
    check_reduced(quarter_plan, 3, 1, expected_quarter, "quarter");
    check_reduced(half_plan, 6, 2, expected_half, "half");
    check_reduced(eighth_plan, 0, 0, expected_eighth, "eighth");
    check(eighth_plan.stages.empty(), "eighth plan dispatches no stages");

    // Half is not a generic nearest-neighbour downscale of the full output.
    {
        const auto& full_y = full_result.output[0].samples;
        const auto& full_u = full_result.output[2].samples;
        const auto half_actual = ReconstructReduced(half_plan, full_frame);
        bool differs = false;
        const auto& half_y = half_actual.output[0].samples;
        const std::uint32_t fw = full_plan.output[0].width;
        const std::uint32_t hw = half_plan.output[0].width;
        for (std::uint32_t y = 0; y < half_plan.output[0].height; ++y)
            for (std::uint32_t x = 0; x < hw; ++x)
                differs = differs || half_y[std::size_t(y) * hw + x] !=
                                         full_y[std::size_t(y * 2) * fw + x * 2];
        check(differs, "half luma differs from nearest decimation");
        bool chroma_differs = false;
        const auto& half_u = half_actual.output[2].samples;
        const std::uint32_t fcw = full_plan.output[2].width;
        const std::uint32_t hcw = half_plan.output[2].width;
        for (std::uint32_t y = 0; y < half_plan.output[2].height; ++y)
            for (std::uint32_t x = 0; x < hcw; ++x)
                chroma_differs = chroma_differs ||
                                  half_u[std::size_t(y) * hcw + x] !=
                                      full_u[std::size_t(y * 2) * fcw + x * 2];
        check(chroma_differs, "half chroma differs from nearest decimation");
    }

    // Skipped bands are never read: absent and poisoned skipped bands produce
    // identical outputs to the full synthetic frame.
    struct ReducedCase {
        const SubbandPlan* plan;
        std::uint8_t last_required;
        std::uint8_t stage_count;
        const char* label;
    };
    for (const auto& item : std::vector<ReducedCase>{
             {&half_plan, 6, 2, "half"}, {&quarter_plan, 3, 1, "quarter"},
             {&eighth_plan, 0, 0, "eighth"}}) {
        SyntheticBandFrame absent = full_frame;
        SyntheticBandFrame poisoned = full_frame;
        for (int channel = 0; channel < 3; ++channel) {
            for (int subband = 0; subband < 10; ++subband) {
                if (static_cast<std::uint8_t>(subband) <= item.last_required) continue;
                absent.bands[channel][subband] = SyntheticPlane{};
                SyntheticPlane poison;
                poison.geometry = full_frame.bands[channel][subband].geometry;
                poison.samples.assign(full_frame.bands[channel][subband].samples.size(),
                                      static_cast<std::int16_t>(-32768));
                poisoned.bands[channel][subband] = std::move(poison);
            }
        }
        const auto absent_result = ReconstructReduced(*item.plan, absent);
        const auto poisoned_result = ReconstructReduced(*item.plan, poisoned);
        const auto reference_result = ReconstructReduced(*item.plan, full_frame);
        for (std::size_t c = 0; c < 3; ++c) {
            check(absent_result.output[c].samples == reference_result.output[c].samples,
                  std::string(item.label) + " absent skipped bands ignored");
            check(poisoned_result.output[c].samples == reference_result.output[c].samples,
                  std::string(item.label) + " poisoned skipped bands ignored");
            check(absent_result.activity.bands_read[c] == Required(item.last_required) &&
                      poisoned_result.activity.bands_read[c] == Required(item.last_required),
                  std::string(item.label) + " skipped bands never read");
        }
        check(absent_result.activity.stages_dispatched.size() ==
                  static_cast<std::size_t>(3 * item.stage_count),
              std::string(item.label) + " skipped absent dispatch count");
    }

    // Missing required bands and invalid band spans are refused, never silently
    // treated as zero or full decode.
    {
        SyntheticBandFrame missing = full_frame;
        missing.bands[1][4] = SyntheticPlane{};
        expect_refused([&] { (void)ReconstructReduced(half_plan, missing); },
                       "missing required band", "missing required band refusal");
        SyntheticBandFrame short_span = full_frame;
        short_span.bands[0][4].samples.pop_back();
        expect_refused([&] { (void)ReconstructReduced(half_plan, short_span); },
                       "sample span", "short sample span refusal");
        SyntheticBandFrame wrong_dims = full_frame;
        wrong_dims.bands[0][4].geometry.width += 1;
        expect_refused([&] { (void)ReconstructReduced(half_plan, wrong_dims); },
                       "band geometry differs", "band geometry mismatch refusal");
        SyntheticBandFrame wrong_level = full_frame;
        const auto level2 = full_plan.bands[1];  // channel 0 subband 1, level 2 dims
        check(static_cast<int>(level2.channel) == 0 && level2.subband == 1, "level2 band lookup");
        SyntheticPlane resized;
        resized.geometry = level2.plane;
        resized.samples.assign(static_cast<std::size_t>(level2.plane.width) * level2.plane.height,
                               int16_t{7});
        wrong_level.bands[0][4] = std::move(resized);
        expect_refused([&] { (void)ReconstructReduced(half_plan, wrong_level); },
                       "band geometry differs", "wrong level geometry refusal");
        auto tampered = half_plan;
        tampered.profile.channels = 4;
        expect_refused([&] { (void)ReconstructReduced(tampered, full_frame); }, "channels",
                       "tampered profile refusal");
        auto no_band = half_plan;
        no_band.bands.pop_back();
        expect_refused([&] { (void)ReconstructReduced(no_band, full_frame); }, "required bands",
                       "tampered plan refusal");
        expect_refused([&] {
            auto empty_frame = SyntheticBandFrame{};
            (void)ReconstructReduced(quarter_plan, empty_frame);
        }, "missing required band", "empty frame refusal");
        SyntheticBandFrame first_band_missing = full_frame;
        first_band_missing.bands[2][0] = SyntheticPlane{};
        expect_refused([&] { (void)ReconstructReduced(eighth_plan, first_band_missing); },
                       "missing required band", "eighth missing LL refusal");
    }

    // Analytic DC vector: LL=4000, all highpass zero. Each inverse stage halves
    // twice, so quarter is 1000, half is 250 and every output stays constant.
    {
        SyntheticBandFrame dc = full_frame;
        for (int channel = 0; channel < 3; ++channel) {
            for (int subband = 0; subband < 10; ++subband) {
                std::fill(dc.bands[channel][subband].samples.begin(),
                          dc.bands[channel][subband].samples.end(),
                          static_cast<std::int16_t>(subband == 0 ? 4000 : 0));
            }
        }
        const auto dc_quarter = ReconstructReduced(quarter_plan, dc);
        const auto dc_half = ReconstructReduced(half_plan, dc);
        const auto dc_full = ReconstructReduced(full_plan, dc);
        const auto dc_eighth = ReconstructReduced(eighth_plan, dc);
        for (std::size_t c = 0; c < 3; ++c) {
            check(std::all_of(dc_quarter.output[c].samples.begin(),
                              dc_quarter.output[c].samples.end(),
                              [](std::int16_t v) { return v == 1000; }),
                  "DC quarter is 1000");
            check(std::all_of(dc_half.output[c].samples.begin(),
                              dc_half.output[c].samples.end(),
                              [](std::int16_t v) { return v == 250; }),
                  "DC half is 250");
            check(std::all_of(dc_eighth.output[c].samples.begin(),
                              dc_eighth.output[c].samples.end(),
                              [](std::int16_t v) { return v == 4000; }),
                  "DC eighth passes the deepest LL through");
            const std::int16_t full_value = dc_full.output[c].samples.front();
            check(std::all_of(dc_full.output[c].samples.begin(),
                              dc_full.output[c].samples.end(),
                              [&](std::int16_t v) { return v == full_value; }),
                  "DC full is constant");
            check(full_value < 250 && full_value > 0, "DC full is a smaller constant");
        }
    }
    check(full_result.activity.stages_dispatched.size() == 9, "reconstruction section completed");
}

struct FixtureBand {
    int channel;
    int subband;
    int width;
    int height;
};

struct FixtureSummary {
    int transform_type = -1;
    int frames = -1;
    int channels = -1;
    int precision = -1;
    int width = -1;
    int height = -1;
    int flags = -1;
    std::vector<FixtureBand> bands;
};

FixtureSummary ParseFixture(const std::vector<std::uint8_t>& data) {
    FixtureSummary summary;
    std::size_t pos = 0;
    int channel = 0, band_width = 0, band_height = 0, subband = 0;
    int lowpass_width = 0, lowpass_height = 0;
    auto u16 = [&](std::size_t at) -> std::uint16_t {
        if (at + 2 > data.size()) throw std::runtime_error("fixture truncated");
        return static_cast<std::uint16_t>((static_cast<std::uint16_t>(data[at]) << 8) |
                                          static_cast<std::uint16_t>(data[at + 1]));
    };
    while (pos + 4 <= data.size()) {
        const int raw = static_cast<std::int16_t>(u16(pos));
        const std::uint16_t value = u16(pos + 2);
        pos += 4;
        const int tag = raw < 0 ? -raw : raw;
        if (tag == 2) {
            const std::size_t n = static_cast<std::size_t>(value) * 4;
            if (pos + n > data.size()) throw std::runtime_error("fixture index overrun");
            pos += n;
            continue;
        }
        if ((tag & 0xff00) == 0x2000) {
            const std::size_t chunk =
                ((static_cast<std::size_t>(tag & 0xff) << 16) | value) * 4;
            if (chunk < 4 || pos + chunk > data.size())
                throw std::runtime_error("fixture chunk overrun");
            const int sub_raw = static_cast<std::int16_t>(u16(pos));
            const std::uint16_t sub_value = u16(pos + 2);
            pos += 4;
            const int sub_tag = sub_raw < 0 ? -sub_raw : sub_raw;
            if (sub_tag == 4 && sub_value == 0x0f0f) {
                summary.bands.push_back({channel, 0, lowpass_width, lowpass_height});
            } else if (sub_tag == 55) {
                summary.bands.push_back({channel, subband, band_width, band_height});
            }
            pos += chunk - 4;
            continue;
        }
        if (tag >= 0x4000 && tag < 0x6000) {
            const std::size_t n = static_cast<std::size_t>(value) * 4;
            if (pos + n > data.size()) throw std::runtime_error("fixture custom chunk overrun");
            pos += n;
            continue;
        }
        switch (tag) {
            case 10: summary.transform_type = value; break;
            case 11: summary.frames = value; break;
            case 12: summary.channels = value; break;
            case 20: summary.width = value; break;
            case 21: summary.height = value; break;
            case 27: lowpass_width = value; break;
            case 28: lowpass_height = value; break;
            case 49: band_width = value; break;
            case 50: band_height = value; break;
            case 51: subband = value; break;
            case 62: channel = value; break;
            case 68: summary.flags = value; break;
            case 70: summary.precision = value; break;
            default: break;
        }
    }
    return summary;
}

void SectionFixtureCrossCheck() {
    const std::filesystem::path root = HYPERCINE_REDUCED_REFERENCE_SOURCE_DIR;
    const std::filesystem::path fixture =
        root / "tests/fixtures/phase3b0/YUV422-p10-ch3-spatial-prog-f1-bands30-fmt-1.cfhd";
    std::ifstream file(fixture, std::ios::binary);
    check(file.is_open(), "committed Phase 3B-0 fixture opens");
    const std::vector<std::uint8_t> data((std::istreambuf_iterator<char>(file)),
                                         std::istreambuf_iterator<char>());
    check(data.size() == 3284, "committed fixture byte length");
    const FixtureSummary summary = ParseFixture(data);
    check(summary.transform_type == 0 && summary.frames == 1 && summary.channels == 3 &&
              summary.precision == 10 && summary.width == 64 && summary.height == 64 &&
              (summary.flags & 1) == 1,
          "committed fixture progressive YUV422 p10 header");
    check(summary.bands.size() == 30, "committed fixture band count");
    const auto plan = BuildSubbandPlan(Profile(64, 64), ReducedResolution::Full);
    check(plan.bands.size() == summary.bands.size(), "fixture band count matches plan");
    for (std::size_t i = 0; i < summary.bands.size(); ++i) {
        const auto& got = summary.bands[i];
        const auto& want = plan.bands[i];
        check(got.channel == static_cast<int>(want.channel) && got.subband == want.subband &&
                  got.width == static_cast<int>(want.plane.width) &&
                  got.height == static_cast<int>(want.plane.height),
              "fixture declared band geometry matches plan at index " + std::to_string(i));
    }
    check(static_cast<int>(plan.output[0].width) == summary.width &&
              static_cast<int>(plan.output[0].height) == summary.height,
          "fixture frame matches full luma output");
}

void SectionLegalGeometrySweep() {
    struct Frame {
        std::uint32_t width;
        std::uint32_t height;
    };
    const Frame frames[] = {{64, 64},  {80, 72},    {128, 128}, {256, 256},
                            {1920, 1080}, {3840, 2160}, {4096, 2160}, {7680, 4320}};
    for (const auto& frame : frames) {
        const auto profile = Profile(frame.width, frame.height);
        const auto full = BuildSubbandPlan(profile, ReducedResolution::Full);
        const std::uint64_t full_samples = full.work.required_band_samples;
        check(full_samples == 2ULL * frame.width * frame.height, "full tight samples = 2WH");
        for (ReducedResolution resolution : {ReducedResolution::Full, ReducedResolution::Half,
                                             ReducedResolution::Quarter, ReducedResolution::Eighth}) {
            const auto plan = BuildSubbandPlan(profile, resolution);
            ValidateSubbandPlan(plan);
            const unsigned shift = static_cast<unsigned>(resolution);
            const std::uint32_t luma_width = frame.width >> shift;
            const std::uint32_t luma_height = frame.height >> shift;
            const std::uint32_t chroma_width = luma_width / 2;
            check(SameDims(plan.output[0], {luma_width, luma_height}), "sweep luma output");
            check(SameDims(plan.output[1], {chroma_width, luma_height}) &&
                      SameDims(plan.output[2], {chroma_width, luma_height}),
                  "sweep chroma output");
            check(plan.chroma.horizontal_shift == 1 && plan.chroma.vertical_shift == 0,
                  "sweep chroma shift");
            check(plan.device_output[static_cast<std::size_t>(OutputPlane::Y)].width == luma_width &&
                      plan.device_output[static_cast<std::size_t>(OutputPlane::U)].width ==
                          chroma_width &&
                      plan.device_output[static_cast<std::size_t>(OutputPlane::V)].width ==
                          chroma_width,
                  "sweep device output order");
            const std::uint64_t expected_output_bytes =
                AlignedBytes(luma_width, luma_height) +
                2 * AlignedBytes(chroma_width, luma_height);
            check(plan.allocations.output_bytes == expected_output_bytes, "sweep output bytes");
            check(plan.allocations.full_resolution_output_bytes ==
                      4ULL * frame.width * frame.height,
                  "sweep full resolution output bytes = 4WH");
            const std::uint64_t expected_band_samples = full_samples >> (2 * shift);
            check(plan.work.required_band_samples == expected_band_samples,
                  "sweep required band samples");
            std::uint64_t expected_band_bytes = 0;
            std::uint64_t expected_stage_buffer = 0;
            std::uint64_t expected_row_scratch = 0;
            for (const auto& band : plan.bands)
                expected_band_bytes += AlignedBytes(band.plane.width, band.plane.height);
            for (const auto& stage : plan.stages) {
                expected_stage_buffer =
                    std::max(expected_stage_buffer,
                             AlignedBytes(stage.output.width, stage.output.height));
                expected_row_scratch =
                    std::max(expected_row_scratch,
                             AlignedPitchSamples(stage.input.width) * 2 * 4);
            }
            check(plan.allocations.required_band_bytes == expected_band_bytes,
                  "sweep required band bytes");
            check(plan.allocations.largest_stage_buffer_bytes == expected_stage_buffer,
                  "sweep largest stage buffer");
            check(plan.allocations.stage_row_scratch_bytes == expected_row_scratch,
                  "sweep stage row scratch");
            check(plan.allocations.peak_bytes ==
                      expected_band_bytes + expected_output_bytes + expected_stage_buffer +
                          expected_row_scratch,
                  "sweep peak bytes");
            check(plan.allocations.peak_bytes > 0, "sweep peak positive");
            if (resolution != ReducedResolution::Full) {
                check(plan.allocations.output_bytes < plan.allocations.full_resolution_output_bytes,
                      "sweep reduced output storage smaller than full");
                check(plan.allocations.output_bytes > 0, "sweep output allocation nonzero");
            }
        }
        const auto full_plan = BuildSubbandPlan(profile, ReducedResolution::Full);
        const auto half_plan = BuildSubbandPlan(profile, ReducedResolution::Half);
        const auto quarter_plan = BuildSubbandPlan(profile, ReducedResolution::Quarter);
        const auto eighth_plan = BuildSubbandPlan(profile, ReducedResolution::Eighth);
        check(full_plan.allocations.peak_bytes > half_plan.allocations.peak_bytes &&
                  half_plan.allocations.peak_bytes > quarter_plan.allocations.peak_bytes &&
                  quarter_plan.allocations.peak_bytes > eighth_plan.allocations.peak_bytes,
              "sweep peak strictly decreases");
        for (std::size_t c = 0; c < 3; ++c) {
            check(eighth_plan.output[c].width == BandAt(full_plan, int(c), 0).plane.width &&
                      eighth_plan.output[c].height == BandAt(full_plan, int(c), 0).plane.height,
                  "sweep eighth output equals deepest LL band geometry");
            check(half_plan.output[c].width == full_plan.output[c].width / 2 &&
                      half_plan.output[c].height == full_plan.output[c].height / 2,
                  "sweep half output halves both axes");
            check(quarter_plan.output[c].width == full_plan.output[c].width / 4 &&
                      quarter_plan.output[c].height == full_plan.output[c].height / 4,
                  "sweep quarter output quarters both axes");
        }
    }
}

} // namespace

int main() {
    try {
        std::cout << "section resolution_names\n";
        SectionResolutionNames();
        std::cout << "section output_geometry\n";
        SectionOutputGeometry();
        std::cout << "section level_selection_and_accounting\n";
        SectionLevelSelectionAndAccounting();
        std::cout << "section profile_refusals\n";
        SectionProfileRefusals();
        std::cout << "section plan_validation_tamper_controls\n";
        SectionPlanValidationTamperControls();
        std::cout << "section fixture_cross_check\n";
        SectionFixtureCrossCheck();
        std::cout << "section legal_geometry_sweep\n";
        SectionLegalGeometrySweep();
        for (const auto& size : {std::pair<std::uint32_t, std::uint32_t>{256, 256},
                                 std::pair<std::uint32_t, std::uint32_t>{384, 216},
                                 std::pair<std::uint32_t, std::uint32_t>{256, 72}}) {
            std::cout << "section reconstruction_" << size.first << "x" << size.second << "\n";
            SectionReconstruction(size.first, size.second);
        }
        std::cout << "reduced_decode_reference: " << checks << " checks passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL: " << error.what() << "\n";
        return 1;
    }
}
