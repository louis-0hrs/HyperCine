// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <cstdio>

#if defined(__ARM_NEON) && (defined(__APPLE__) || defined(__linux__))
#include "../src/core/filmscan3_backend.h"
#include "../tests/reference_frame_generator.h"
#include "../tests/test_vectors.h"
#include "hypercine/wavelet.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <sys/resource.h>

namespace neon_sessions {
using namespace hypercine::standalone;
using hypercine::EncodingQuality;
using Timer = std::chrono::steady_clock;
constexpr unsigned warmup = 4;
constexpr unsigned measured = 32;

inline void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

inline bool Same(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.previous_sample_bytes == b.previous_sample_bytes &&
           a.fs_rate_limiter == b.fs_rate_limiter && a.fs_overbitrate == b.fs_overbitrate;
}

struct Mode {
    FilmScan3Encoder encoder;
    bool neon = false;
    bool hashing = false;
    detail::WaveletDispatchCounts calls{};
    std::array<std::int64_t, measured> ns{};

    void Bind(FilmScan3Geometry geometry, EncodingQuality quality, bool vector, bool full) {
        neon = vector;
        hashing = full;
        const auto wavelet = neon ? WaveletIsa::Neon : WaveletIsa::Scalar;
        const auto color = neon ? detail::Cg709Isa::Neon : detail::Cg709Isa::Scalar;
        auto cpu = detail::CpuFrontend(geometry, wavelet, color);
        Require(cpu->Isa() == wavelet, "unexpected CPU wavelet selection");
        // Both configurations use the same host block quantizer and writer.
        detail::FrontendAccess::Use(encoder, cpu);
        encoder.SetSessionQuality(quality);
        Require(encoder.coefficient_hashing(), "coefficient hashing default changed");
        if (!hashing) encoder.SetCoefficientHashing(false);
    }

    FilmScan3Frame Encode(const AlignedVector<uint8_t>& input, std::size_t pitch, unsigned i) {
        const auto before = detail::WaveletDispatchSnapshot();
        const auto start = Timer::now();
        auto packet = encoder.Encode(input.data(), input.size(), pitch);
        const auto stop = Timer::now();
        const auto after = detail::WaveletDispatchSnapshot();
        const auto scalar = after.scalar - before.scalar;
        const auto vector = after.neon - before.neon;
        Require(scalar == (neon ? 0u : 27u) && vector == (neon ? 27u : 0u),
                "wrong wavelet dispatch or fallback");
        calls.scalar += scalar;
        calls.neon += vector;
        if (!hashing) {
            Require(packet.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff &&
                    std::all_of(packet.coefficient_fnv64.begin(), packet.coefficient_fnv64.end(),
                                [](std::uint64_t t) { return t != 0; }), "bad disabled hash status");
        }
        if (i >= warmup) {
            auto& elapsed = ns[i - warmup];
            elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(stop - start).count();
            Require(elapsed > 0, "missing encode duration");
        }
        return packet;
    }

    void Write(std::ostream& out) const {
        out << "{\"frontend\":\"" << (neon ? "neon" : "scalar")
            << "\",\"coefficient_hash\":\"" << (hashing ? "full" : "diagnostic_off")
            << "\",\"scalar_calls\":" << calls.scalar << ",\"neon_calls\":" << calls.neon << ",\"ns\":[";
        for (unsigned i = 0; i < measured; ++i) out << (i ? "," : "") << ns[i];
        out << "]}";
    }
};

inline void Measure(std::ostream& out, FilmScan3Geometry g, EncodingQuality quality) {
    using namespace reference_fixture;
    constexpr Phase3APattern patterns[] = {
        Phase3APattern::FlatMidGray, Phase3APattern::HorizontalGradient,
        Phase3APattern::HighDetailPhotographicSynthetic, Phase3APattern::DeterministicNoise
    };
    const int pitch = g.width * 4 + 32;
    AlignedVector<uint8_t> input(static_cast<std::size_t>(pitch) * g.height, 0xa5);
    std::array<Mode, 4> modes;
    for (unsigned k = 0; k < modes.size(); ++k) modes[k].Bind(g, quality, k % 2 != 0, k < 2);
    out << "{\"width\":" << g.width << ",\"height\":" << g.height << ",\"quality\":\""
        << hypercine::EncodingQualityName(quality) << "\",\"packet_fnv64\":[";
    std::size_t previous = 0;
    for (unsigned i = 0; i < warmup + measured; ++i) {
        GeneratePhase3AFrame(g.width, g.height, static_cast<int>(i), patterns[i % 4],
                             input.data(), pitch, 0x1337beefu);
        // Rotate the four positions between pictures and again between cycles.
        // Each measured pattern sees each mode in each position twice.
        std::array<FilmScan3Frame, 4> frames;
        for (unsigned position : {0u, 1u, 3u, 2u}) {
            const auto k = (position + i + i / 4) % 4;
            frames[k] = modes[k].Encode(input, pitch, i);
        }
        const auto& ref = frames[0];
        Require(!ref.sample.empty() && ref.state.frame_index == i &&
                ref.state.previous_sample_bytes == previous, "broken reference sequence");
        Require(FilmScan3FullCoefficientHashesEqual(ref, frames[1]), "full coefficient mismatch");
        const FilmScan3State next{i + 1, ref.state.fs_rate_limiter, ref.sample.size(), ref.state.fs_overbitrate};
        for (unsigned k = 0; k < modes.size(); ++k) {
            const auto& packet = frames[k];
            Require(packet.sample == ref.sample && packet.tables.quant == ref.tables.quant &&
                    packet.tables.scale == ref.tables.scale, "packet or table mismatch");
            Require(Same(packet.state, ref.state) && Same(modes[k].encoder.state(), next),
                    "frame or committed state mismatch");
        }
        previous = ref.sample.size();
        out << (i ? ",\"" : "\"") << std::hex << std::setfill('0') << std::setw(16)
            << HyperCineTest::ComputeFNV1a64(ref.sample.data(), ref.sample.size()) << std::dec << '"';
    }
    out << "],\"modes\":[";
    for (unsigned k = 0; k < modes.size(); ++k) {
        if (k) out << ',';
        modes[k].Write(out);
    }
    out << "]}";
}

inline int Run() try {
    Require(HyperCine_IsNEONWaveletAvailable(), "native NEON required");
    // Keep partial data private if any timed packet or dispatch fails.
    std::ostringstream out;
    out << "{\"schema\":\"hypercine-neon-sessions-v1\",\"warmup_frames\":" << warmup
        << ",\"measured_frames\":" << measured << ",\"runs\":[";
    bool first = true;
    for (auto g : {FilmScan3Geometry{1920, 1080}, FilmScan3Geometry{3840, 2160}}) {
        for (auto quality : {EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
                             EncodingQuality::FilmScan1, EncodingQuality::FilmScan2, EncodingQuality::FilmScan3}) {
            if (!first) out << ",\n";
            first = false;
            Measure(out, g, quality);
        }
    }
    struct rusage usage{};
    Require(getrusage(RUSAGE_SELF, &usage) == 0 && usage.ru_maxrss > 0, "missing peak RSS");
    std::uint64_t peak = static_cast<std::uint64_t>(usage.ru_maxrss);
#if defined(__linux__)
    peak *= 1024;
#endif
    out << "],\"peak_rss_bytes\":" << peak << "}";
    Require(out.good(), "could not format session report");
    return std::puts(out.str().c_str()) == EOF || std::fflush(stdout) != 0 ? 1 : 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "NEON session measurement failed: %s\n", e.what());
    return 1;
}
} // namespace neon_sessions
#else
namespace neon_sessions {
inline int Run() {
    std::fprintf(stderr, "Explicit NEON session measurement requires a native macOS or Linux NEON build\n");
    return 1;
}
}
#endif
