// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Session admission for the 12K/17K rasters, measured without allocating them.
//
// The shape gate already classifies 17520x8040 as "not %128" and 12288x8040 /
// 17536x8040 as legal-but-over-budget (#48 S1). What was never bound is the
// *session* answer a caller actually receives: the capability flags a 12K/17K
// request produces, and that the encoder constructor refuses those geometries
// before it allocates a single plane. A refusal that first allocates ~0.4 GB is
// not a usable admission gate on a 47 GB host, let alone on a small laptop.
//
// Contract proven here:
//   17520x8040 -> format refusal (width not %128), no allocation
//   12288x8040 and 17536x8040 -> legal shape, budget refusal, no allocation
//   the same constructor still encodes a 128x24 session, so the refusal is the
//   budget axis and not a broken session
//   the peak-RSS delta of every refusal stays under 64 MiB
//
// This measures admission only. It is not a 12K/17K encode, pixel or format
// qualification, and it says nothing about an original CineForm encoder.

#include "../src/core/encoder_session_config.h"
#include "hypercine/filmscan3.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#if defined(_WIN32)
#define NOMINMAX
#include <windows.h>
#include <psapi.h>
#else
#include <sys/resource.h>
#endif

using namespace hypercine::standalone;

namespace {

using hypercine::standalone::FilmScan3Encoder;
using hypercine::standalone::FilmScan3Geometry;

void Require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

std::uint64_t PeakRssBytes() {
#if defined(_WIN32)
    PROCESS_MEMORY_COUNTERS counters{};
    if (!GetProcessMemoryInfo(GetCurrentProcess(), &counters, sizeof(counters)))
        throw std::runtime_error("GetProcessMemoryInfo failed");
    return static_cast<std::uint64_t>(counters.PeakWorkingSetSize);
#else
    rusage usage{};
    if (getrusage(RUSAGE_SELF, &usage) != 0) throw std::runtime_error("getrusage failed");
#if defined(__APPLE__)
    return static_cast<std::uint64_t>(usage.ru_maxrss); // bytes on Darwin
#else
    return static_cast<std::uint64_t>(usage.ru_maxrss) * 1024u; // KiB on Linux
#endif
#endif
}

EncoderDevice CpuHost() {
    EncoderDevice device;
    device.cpu_scalar_available = true;
    device.cpu_simd_selectable = false;
    device.metal_available = false;
    device.cuda_available = false;
    device.vulkan_available = false;
    // This host has an A2. The flag must not qualify a CUDA encoder.
    device.cuda_hardware_observed = true;
    return device;
}

EncoderSessionConfig Film(std::int64_t width, std::int64_t height,
                          std::size_t stride_bytes = 0, std::size_t input_bytes = 0) {
    EncoderSessionConfig config;
    config.codec = CodecFamily::FilmScan3;
    config.quality = hypercine::EncodingQuality::FilmScan3;
    config.pixel_format = SourcePixelFormat::Bgra8;
    config.width = width;
    config.height = height;
    config.frame_rate = {30, 1};
    config.gop = GopMode::IntraGop1;
    config.progressive = true;
    config.backend = SessionBackend::CpuScalar;
    config.diagnostic = DiagnosticMode::CoefficientFnv64;
    config.input_stride_bytes = stride_bytes;
    config.input_bytes = input_bytes;
    return config;
}

EncoderCapabilityResult Capability(const char* name, const EncoderSessionConfig& config) {
    const auto result = CheckEncoderCapability(config, CpuHost());
    std::cout << "EXTREME " << name
              << " primary=" << CapabilityReasonName(result.primary)
              << " allocation=" << result.allocation_permitted
              << " validator=" << result.geometry_validator_passed
              << " validator_invoked=" << result.geometry_validator_invoked
              << " envelope=" << result.outside_qualified_dimension_envelope
              << " memory=" << result.reasons.memory_budget_exceeded
              << " format=" << result.reasons.format_mathematically_invalid
              << " detail=" << result.detail << '\n';
    Require(!result.allocation_permitted, std::string(name) + " allocation was permitted");
    return result;
}

// Waits for the constructor to refuse, never for it to build the session.
void RequireBudgetRefusal(int width, int height) {
    const FilmScan3Geometry geometry{width, height};
    try {
        FilmScan3Encoder encoder(geometry);
        throw std::runtime_error(std::to_string(width) + "x" + std::to_string(height) +
                                 " constructed a session");
    } catch (const std::length_error&) {
    } catch (const std::exception& error) {
        throw std::runtime_error(std::to_string(width) + "x" + std::to_string(height) +
                                 " refusal was not the budget axis: " + error.what());
    }
}

void RequireFormatRefusal(int width, int height) {
    const FilmScan3Geometry geometry{width, height};
    try {
        FilmScan3Encoder encoder(geometry);
        throw std::runtime_error(std::to_string(width) + "x" + std::to_string(height) +
                                 " constructed a session");
    } catch (const std::invalid_argument&) {
    } catch (const std::exception& error) {
        throw std::runtime_error(std::to_string(width) + "x" + std::to_string(height) +
                                 " refusal was not the format axis: " + error.what());
    }
}

} // namespace

int main() {
    try {
        Require(hypercine::standalone::kMaxPlaneElements == 3840u * 2160u, "pixel budget constant");
        Require(hypercine::standalone::kMaxDimension == 4096, "qualified envelope constant");
        Require(17520 % 128 == 112, "17K width is not wavelet-aligned");
        Require(17536 == 137 * 128, "17536 is the aligned neighbour");
        Require(12288ull * 8040ull > hypercine::standalone::kMaxPlaneElements, "12K over budget");
        Require(17536ull * 8040ull > hypercine::standalone::kMaxPlaneElements, "17K over budget");

        // A real small session first: the refusals below must come from the
        // budget/format axes, not from a session path that refuses everything.
        std::vector<std::uint8_t> baseline_frame(128u * 24u * 4u, 0);
        FilmScan3Encoder baseline(FilmScan3Geometry{128, 24});
        Require(!baseline.Encode(baseline_frame.data(), baseline_frame.size(), 128u * 4u).sample.empty(),
                "128x24 baseline session encoded nothing");

        const auto baseline_peak = PeakRssBytes();

        // Constructor refusals first: this is the path a caller reaches
        // without asking the capability query, and it is the one whose
        // allocation would be paid for by the caller.
        RequireBudgetRefusal(12288, 8040);
        RequireBudgetRefusal(17536, 8040);
        RequireFormatRefusal(17520, 8040);

        const auto refusal_peak = PeakRssBytes();
        Require(refusal_peak >= baseline_peak, "peak RSS moved backwards");
        const auto delta = refusal_peak - baseline_peak;
        const auto limit = 64ull * 1024ull * 1024ull;
        Require(delta < limit, "a refused geometry allocated: peak RSS rose by " +
                               std::to_string(delta) + " bytes");

        // The primary of a legal-shape/over-budget geometry is the envelope
        // axis, not the budget axis: an unqualified 12288 raster stays
        // unqualified even if a later build could afford it. Both flags are
        // asserted, so a caller reading either one gets the truth.
        auto twelve = Capability("12288x8040", Film(12288, 8040, 12288u * 4u, 12288u * 4u * 8040u));
        Require(twelve.primary == CapabilityReason::BackendNotQualifiedForGeometry, "12K primary reason");
        Require(twelve.geometry_validator_invoked && !twelve.geometry_validator_passed, "12K validator");
        Require(twelve.reasons.memory_budget_exceeded && !twelve.reasons.format_mathematically_invalid,
                "12K budget axis");
        Require(twelve.outside_qualified_dimension_envelope &&
                twelve.reasons.backend_not_qualified_for_geometry, "12K envelope axis");

        auto seventeen_aligned = Capability("17536x8040", Film(17536, 8040, 17536u * 4u, 17536u * 4u * 8040u));
        Require(seventeen_aligned.primary == CapabilityReason::BackendNotQualifiedForGeometry,
                "17536 primary reason");
        Require(seventeen_aligned.reasons.memory_budget_exceeded &&
                !seventeen_aligned.reasons.format_mathematically_invalid, "17536 budget axis");
        Require(seventeen_aligned.outside_qualified_dimension_envelope, "17536 outside the envelope");

        auto seventeen_native = Capability("17520x8040", Film(17520, 8040, 17520u * 4u, 17520u * 4u * 8040u));
        Require(seventeen_native.primary == CapabilityReason::FormatMathematicallyInvalid,
                "17K native primary reason");
        // 17520 carries both axes in this revision: the shape gate rejects it
        // and its pixel product is over budget. The format axis is primary
        // because no budget change could ever make it legal, so the row does
        // not claim "memory=0".
        Require(seventeen_native.reasons.format_mathematically_invalid, "17K native format axis");
        Require(seventeen_native.reasons.memory_budget_exceeded, "17K native budget flag");

        std::cout << "EXTREME-REFUSAL PASS geometries=3 baseline=128x24 refusal_peak_rss_delta_bytes="
                  << delta << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL " << error.what() << '\n';
        return 1;
    }
}
