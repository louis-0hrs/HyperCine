// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Manual #421 comparison driver for this revision and its parent. Build
// against each revision's own private OpenCL headers and library.
#include "opencl/filmscan3_opencl.h"
#include "reference_frame_generator.h"
#include "test_vectors.h"
#include <CommonCrypto/CommonDigest.h>
#include <sys/resource.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <iomanip>
#include <limits>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
using namespace hypercine::standalone;
using hypercine::opencl::FilmScanFrontend;
using Clock = std::chrono::steady_clock;

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

bool Same(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.fs_overbitrate == b.fs_overbitrate && a.previous_sample_bytes == b.previous_sample_bytes;
}

std::string Fingerprint(const FilmScan3Frame& frame) {
    const auto& packet = frame.sample;
    Require(!packet.empty() && packet.size() <= std::numeric_limits<CC_LONG>::max(), "packet size");
    std::array<unsigned char, CC_SHA256_DIGEST_LENGTH> digest{};
    Require(CC_SHA256(packet.data(), static_cast<CC_LONG>(packet.size()), digest.data()), "SHA-256");
    std::ostringstream s;
    s << std::hex << std::setfill('0') << std::setw(16)
      << HyperCineTest::ComputeFNV1a64(packet.data(), packet.size()) << ',';
    for (auto v : digest) s << std::setw(2) << unsigned(v);
    Require(s.good(), "fingerprint");
    return s.str();
}

void Measure(FilmScan3Geometry geometry, std::ostream& out) {
    using namespace reference_fixture;
    constexpr Phase3APattern patterns[] = {
        Phase3APattern::FlatMidGray, Phase3APattern::HorizontalGradient,
        Phase3APattern::HighDetailPhotographicSynthetic, Phase3APattern::DeterministicNoise
    };
    const int w = geometry.width, h = geometry.height, pitch = w * 4 + 32;
    AlignedVector<std::uint8_t> bgra(std::size_t(h) * pitch, 0xa5);
    auto a = std::make_shared<FilmScanFrontend>(geometry);
    auto b = std::make_shared<FilmScanFrontend>(geometry);
    Require(a->stages().info().is_gpu && b->stages().info().is_gpu &&
            a->DeviceName() == b->DeviceName() &&
            a->stages().KernelFingerprint() == b->stages().KernelFingerprint(), "GPU identity");
    std::fprintf(stderr, "%dx%d %s %s\n", w, h, a->DeviceName().c_str(),
                 a->stages().KernelFingerprint().c_str());
    const auto cpu = detail::CpuFrontend(geometry, WaveletIsa::Scalar, detail::Cg709Isa::Scalar);
    for (int q = 1; q <= 6; ++q) {
        const auto quality = static_cast<hypercine::EncodingQuality>(q);
        FilmScan3Encoder scalar(geometry);
        detail::FrontendAccess::Use(scalar, cpu, hypercine::detail::CpuIsa::Scalar);
        scalar.SetSessionQuality(quality);
        std::array<FilmScan3Encoder, 4> sessions;
        for (unsigned k = 0; k < sessions.size(); ++k) {
            detail::FrontendAccess::Use(sessions[k], k % 2 ? b : a);
            sessions[k].SetSessionQuality(quality);
            Require(sessions[k].coefficient_hashing(), "default diagnostics");
            if (k >= 2) sessions[k].SetCoefficientHashing(false);
        }
        std::size_t previous = 0;
        for (unsigned i = 0; i < 20; ++i) {
            GeneratePhase3AFrame(w, h, static_cast<int>(i), patterns[i % 4], bgra.data(), pitch, 0x1337beef);
            const auto planes = cpu->Convert(bgra.data(), bgra.size(), w, h, pitch);
            const auto ref = scalar.Encode(bgra.data(), bgra.size(), pitch);
            Require(ref.state.frame_index == i && ref.state.previous_sample_bytes == previous, "reference");
            const auto digest = Fingerprint(ref);
            previous = ref.sample.size();

            // Rotate position within each four-frame pattern cycle and across cycles.
            unsigned position = 0;
            for (unsigned offset : {0u, 1u, 3u, 2u}) {
                const unsigned k = (offset + i + i / 4) % 4;
                const bool native = k % 2 != 0;
                auto& encoder = sessions[k];
                const auto& stages = (native ? b : a)->stages();
                const auto before = stages.resources();
                const auto start = Clock::now();
                const auto packet = native ? encoder.Encode(planes) : encoder.Encode(bgra.data(), bgra.size(), pitch);
                const auto end = Clock::now();
                const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
                const auto after = stages.resources();
                const auto dispatches = after.dispatches - before.dispatches;
                const auto reads = after.reads - before.reads;
                const auto buffers = after.buffers_created - before.buffers_created;
                Require(ns > 0 && !stages.poisoned() && !after.buffers_live && !after.bytes_live &&
                        after.peak_bytes && dispatches == (native ? 27u : 28u) &&
                        reads == (native ? 54u : 57u) && buffers == (native ? 81u : 85u), "GPU work");
                Require(packet.sample == ref.sample && packet.tables.quant == ref.tables.quant &&
                        packet.tables.scale == ref.tables.scale && Same(ref.state, packet.state) &&
                        Same(scalar.state(), encoder.state()), "packet, tables or state");
                if (k < 2) {
                    Require(FilmScan3FullCoefficientHashesEqual(ref, packet), "coefficients");
                } else {
                    Require(packet.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff &&
                            std::all_of(packet.coefficient_fnv64.begin(), packet.coefficient_fnv64.end(),
                                        [](auto v) { return v != 0; }), "disabled diagnostics");
                }
                out << w << ',' << h << ',' << hypercine::EncodingQualityName(quality) << ',' << i << ','
                    << position++ << ',' << (native ? "p10" : "bgra") << ',' << (k < 2 ? "full" : "off")
                    << ',' << ns << ',' << digest << ',' << previous << ',' << ref.state.fs_rate_limiter
                    << ',' << ref.state.fs_overbitrate << ',' << dispatches << ',' << reads << ','
                    << buffers << ',' << after.peak_bytes << '\n';
            }
        }
        std::fprintf(stderr, "%d %s OK\n", w, hypercine::EncodingQualityName(quality));
    }
}
} // namespace

int main(int argc, char**) try {
    Require(argc == 1, "unexpected argument");
    std::ostringstream out;
    out << "width,height,quality,frame,position,input,hash,ns,packet_fnv64,packet_sha256,bytes,"
           "limiter,overrate,dispatches,reads,buffers,peak_bytes\n";
    for (auto g : {FilmScan3Geometry{1920, 1080}, FilmScan3Geometry{3840, 2160}}) Measure(g, out);
    rusage usage{};
    Require(getrusage(RUSAGE_SELF, &usage) == 0 && usage.ru_maxrss > 0 && out.good(), "process data");
    std::fprintf(stderr, "RSS %ld\n", usage.ru_maxrss);
    Require(std::fputs(out.str().c_str(), stdout) != EOF && std::fflush(stdout) == 0, "CSV");
    return 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "FAIL %s\n", e.what());
    return 1;
}
