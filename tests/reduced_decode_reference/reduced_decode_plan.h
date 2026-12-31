// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>
#include <vector>

// Issue #782 first slice. Test-only, SDK-free geometry and subband-planning
// reference for reduced-resolution output of progressive spatial GOP-1
// YUV 4:2:2 at coded precision 10. It selects required subbands and inverse
// stages; it does not parse packets, run entropy decoding, enable a production
// path or claim pixel/quality parity.
namespace hypercine::reduced_research {

// Requested output resolution. Reduced levels omit the finest highpass
// levels instead of downscaling a full-size reconstruction.
enum class ReducedResolution : std::uint8_t {
    Full = 0,
    Half = 1,
    Quarter = 2,
    Eighth = 3,
};

// The one profile this slice models: progressive spatial GOP-1 YUV 4:2:2,
// three wavelet channels, coded precision 10, three spatial levels.
struct ProgressiveYuv422P10 {
    std::uint32_t width = 0;
    std::uint32_t height = 0;
    std::uint32_t channels = 3;
    std::uint32_t precision = 10;
    std::uint32_t spatial_levels = 3;
    bool progressive = true;
    bool spatial_gop1 = true;
};

// Logical plane extents plus the 16-byte row alignment used by the decoder's
// band descriptors (pitch_bytes = (width * 2 + 15) & ~15).
struct PlaneGeometry {
    std::uint32_t width = 0;
    std::uint32_t height = 0;
    std::size_t pitch_samples = 0;
    std::size_t bytes = 0;
};

// Wavelet channel-group order follows GpuEntropyBandDescriptor: 0=Y, 1=V, 2=U.
enum class WaveletChannel : std::uint8_t { Y = 0, V = 1, U = 2 };
// Device output plane order documented for the decoder facade: Y, U, V.
enum class OutputPlane : std::uint8_t { Y = 0, U = 1, V = 2 };

struct ChromaSampling {
    std::uint8_t horizontal_shift = 1;
    std::uint8_t vertical_shift = 0;
};

struct BandGeometry {
    WaveletChannel channel = WaveletChannel::Y;
    std::uint8_t subband = 0;  // 0..9
    std::uint8_t level = 0;    // 2 deepest, 1, 0 finest
    std::uint8_t band = 0;     // 0 LL, 1 LH, 2 HL, 3 HH
    PlaneGeometry plane{};
};

struct StageGeometry {
    WaveletChannel channel = WaveletChannel::Y;
    std::uint8_t level = 0;
    PlaneGeometry input{};
    PlaneGeometry output{};
    std::array<std::uint8_t, 3> highpass_subbands{{0, 0, 0}};
};

// Geometry-only workload proxies. These are sample counts, not runtime or
// compressed-size measurements.
struct WorkAccounting {
    std::uint64_t required_band_samples = 0;
    std::uint64_t stage_input_samples = 0;
    std::uint64_t stage_output_samples = 0;
    std::uint64_t total_stage_samples = 0;
    std::uint32_t visited_bands = 0;
    std::uint32_t stages_per_channel = 0;
};

// Row-aligned storage model: required band buffers, requested output planes,
// one largest stage output buffer and the scalar stage's 4-row scratch.
struct AllocationAccounting {
    std::uint64_t required_band_bytes = 0;
    std::uint64_t output_bytes = 0;
    std::uint64_t largest_stage_buffer_bytes = 0;
    std::uint64_t stage_row_scratch_bytes = 0;
    std::uint64_t peak_bytes = 0;
    std::uint64_t full_resolution_output_bytes = 0;
};

struct SubbandPlan {
    ReducedResolution resolution = ReducedResolution::Full;
    ProgressiveYuv422P10 profile{};
    ChromaSampling chroma{};
    // Wavelet channel order (Y, V, U), matching `bands`.
    std::array<PlaneGeometry, 3> output{};
    // Device plane order (Y, U, V).
    std::array<PlaneGeometry, 3> device_output{};
    // Per channel (Y, V, U), ascending.
    std::array<std::vector<std::uint8_t>, 3> required_subbands{};
    std::array<std::vector<std::uint8_t>, 3> skipped_subbands{};
    // Per-channel inverse stages in execution order (deepest level first).
    std::vector<StageGeometry> stages{};
    // Required bands in parser descriptor order (channel, then subband).
    std::vector<BandGeometry> bands{};
    WorkAccounting work{};
    AllocationAccounting allocations{};
};

// Case-insensitive names "full", "half", "quarter", "eighth". Any other value
// is refused; there is no implicit fallback.
ReducedResolution ParseReducedResolution(std::string_view name);
const char* ResolutionName(ReducedResolution resolution);

PlaneGeometry MakePlaneGeometry(std::uint32_t width, std::uint32_t height);

// Throws std::invalid_argument with a named reason for an unsupported profile.
void ValidateProfile(const ProgressiveYuv422P10& profile);

// Builds and self-validates a plan. Throws std::invalid_argument on an
// unsupported profile, resolution value or geometry.
SubbandPlan BuildSubbandPlan(const ProgressiveYuv422P10& profile,
                             ReducedResolution resolution = ReducedResolution::Full);

// Re-derives geometry, required/skipped subbands, stages and accounting from
// the profile and resolution and compares them with the stored plan. Throws
// std::invalid_argument naming the first mismatch so tampered plans fail.
void ValidateSubbandPlan(const SubbandPlan& plan);

} // namespace hypercine::reduced_research
