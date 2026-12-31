// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
// #257 S2. HostTiming.entropy_ms is an elapsed packing interval. Depending
// on band size and density it also includes quantization, coefficient
// hashes, launch, sorting and synchronization. It cannot isolate the writer.
#include "entropy_pack_samples.h"
#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"
#include "../src/core/filmscan3_backend.h"
#include "../tests/reference_frame_generator.h"

#include <chrono>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using namespace hypercine::standalone;
using hypercine::pack_cost::Trial;

namespace {
using Clock = std::chrono::steady_clock;

class TimingProbe final : public detail::Frontend {
    std::shared_ptr<detail::Frontend> inner_;
public:
    detail::HostTiming timing{};
    unsigned records = 0;
    explicit TimingProbe(std::shared_ptr<detail::Frontend> inner) : inner_(std::move(inner)) {}
    detail::FrontendBackend Backend() const noexcept override { return inner_->Backend(); }
    FilmScan3Geometry Geometry() const noexcept override { return inner_->Geometry(); }
    WaveletIsa Isa() const noexcept override { return inner_->Isa(); }
    detail::BlockQuantizer Quantizer() const noexcept override { return inner_->Quantizer(); }
    Planes Convert(const uint8_t* p, std::size_t n, int w, int h, std::size_t s) override {
        return inner_->Convert(p, n, w, h, s);
    }
    WaveletLevel Forward(const Plane& p, int prescale) override {
        return inner_->Forward(p, prescale);
    }
    std::string DeviceName() const override { return inner_->DeviceName(); }
    detail::FrontendFrame Transform(const uint8_t* p, std::size_t n, int w, int h,
                                    std::size_t s, bool audit) override {
        return inner_->Transform(p, n, w, h, s, audit);
    }
    detail::FrontendFrame TransformPlanes(const Planes& planes, bool audit) override {
        return inner_->TransformPlanes(planes, audit);
    }
    bool ProfileHost() const override { return true; }
    void RecordHostTiming(const detail::HostTiming& value) override {
        timing = value;
        ++records;
    }
};

struct Pattern { const char* name; reference_fixture::Phase3APattern value; };
const Pattern kPatterns[] = {
    {"flat", reference_fixture::Phase3APattern::FlatMidGray},
    {"gradient", reference_fixture::Phase3APattern::HorizontalGradient},
    {"noise", reference_fixture::Phase3APattern::DeterministicNoise},
    {"checker", reference_fixture::Phase3APattern::Checkerboard},
};

uint64_t PacketFnv1a64(const std::vector<uint8_t>& bytes) {
    uint64_t hash = 14695981039346656037ull;
    for (uint8_t b : bytes) {
        hash ^= b;
        hash *= 1099511628211ull;
    }
    return hash;
}

int Number(const std::string& value) {
    if (value.empty() || value.find_first_not_of("0123456789") != std::string::npos)
        throw std::invalid_argument("expected an unsigned decimal integer");
    return std::stoi(value);
}

template<class Select> auto SelectList(const std::string& list, Select select) {
    std::vector<decltype(select(list))> choices;
    std::size_t start = 0;
    for (;;) {
        const auto comma = list.find(',', start);
        choices.push_back(select(list.substr(start, comma - start)));
        if (comma == std::string::npos) return choices;
        start = comma + 1;
    }
}

Pattern ParsePattern(const std::string& name) {
    for (const auto& pattern : kPatterns)
        if (name == pattern.name) return pattern;
    throw std::invalid_argument("unknown pattern");
}

FilmScan3Geometry ParseGeometry(const std::string& item) {
    const auto x = item.find('x');
    if (x == std::string::npos) throw std::invalid_argument("geometry must be WxH");
    FilmScan3Geometry geometry{Number(item.substr(0, x)), Number(item.substr(x + 1))};
    ValidateFilmScan3Geometry(geometry);
    return geometry;
}

void Measure(std::ostream& out, FilmScan3Geometry geometry, const Pattern& pattern,
             int warmups, int repeat) {
    const int w = geometry.width, h = geometry.height;
    const auto stride = static_cast<std::size_t>(w) * 4;
    AlignedVector<uint8_t> frame(stride * h);
    reference_fixture::GeneratePhase3AFrame(w, h, 0, pattern.value, frame.data(),
                                           static_cast<int>(stride), 0x1337beefu);

    std::vector<uint8_t> first;
    std::vector<Trial> samples;
    for (int i = -warmups; i < repeat; ++i) {
        FilmScan3Encoder encoder(geometry);
        auto probe = std::make_shared<TimingProbe>(detail::CpuFrontend(geometry));
        detail::FrontendAccess::Use(encoder, probe);
        const auto start = Clock::now();
        auto result = encoder.Encode(frame.data(), frame.size(), stride);
        const double wall = std::chrono::duration<double, std::milli>(Clock::now() - start).count();

        if (probe->records != 1 || result.coefficient_hash != FilmScan3CoefficientHash::Full)
            throw std::runtime_error("expected one timing record and full diagnostics");
        if (result.sample.empty() || (!first.empty() && result.sample != first))
            throw std::runtime_error("empty or inconsistent FilmScan3 packet");
        if (first.empty()) first = std::move(result.sample);

        const auto& t = probe->timing;
        Trial trial{wall, t.entropy_ms, t.quant_ms, t.coefficient_hash_ms, t.framing_ms};
        trial.Validate();
        if (i >= 0) samples.push_back(trial);
    }

    const auto m = hypercine::pack_cost::Summarize(samples);
    out << "{\"stage\":\"packing_interval\",\"pattern\":\"" << pattern.name
        << "\",\"width\":" << w << ",\"height\":" << h
        << ",\"encode_wall_median_ms\":" << m.wall_ms
        << ",\"packing_interval_median_ms\":" << m.packing_ms
        << ",\"dedicated_quant_median_ms\":" << m.quant_ms
        << ",\"dedicated_hash_median_ms\":" << m.hash_ms
        << ",\"host_remainder_median_ms\":" << m.remainder_ms
        << ",\"host_total_median_ms\":" << m.host_ms
        << ",\"packing_share_wall_median_percent\":" << m.packing_wall_percent
        << ",\"packing_share_host_median_percent\":" << m.packing_host_percent
        << ",\"sample_bytes\":" << first.size()
        << ",\"sample_fnv1a64\":\"0x" << std::hex << std::setfill('0') << std::setw(16)
        << PacketFnv1a64(first) << std::dec << "\""
        << ",\"packet_equal\":" << (repeat + warmups > 1 ? "true" : "null")
        << ",\"trials\":[";
    for (std::size_t i = 0; i < samples.size(); ++i) {
        const auto& t = samples[i];
        if (i) out << ',';
        out << '[' << t.wall_ms << ',' << t.packing_ms << ',' << t.quant_ms << ','
            << t.hash_ms << ',' << t.remainder_ms << ']';
    }
    out << "]}\n";
}
} // namespace

int main(int argc, char** argv) try {
    std::string geometries = "3840x2160";
    std::string patterns = "flat,gradient,noise,checker";
    int repeat = 5, warmups = 3;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (i + 1 == argc) throw std::invalid_argument("missing option value");
        if (arg == "--geometry") geometries = argv[++i];
        else if (arg == "--patterns") patterns = argv[++i];
        else if (arg == "--repeat") repeat = Number(argv[++i]);
        else if (arg == "--warmups") warmups = Number(argv[++i]);
        else throw std::invalid_argument("unknown option");
    }
    if (repeat < 1 || repeat > 1000 || warmups > 1000)
        throw std::invalid_argument("repeat must be 1..1000 and warmups 0..1000");

    const auto selected = SelectList(patterns, ParsePattern);
    std::ostringstream out;
    out << std::setprecision(std::numeric_limits<double>::max_digits10);
    out << "{\"schema\":2,\"tool\":\"benchmark_entropy_pack\",\"clock\":\"steady_clock\""
        << ",\"seed\":\"0x1337beef\",\"warmups\":" << warmups << ",\"repeat\":" << repeat
        << ",\"packing_source\":\"HostTiming.entropy_ms includes fused worker work and waits\""
        << ",\"trial_fields_ms\":[\"encode_wall\",\"packing_interval\",\"dedicated_quant\","
           "\"dedicated_hash\",\"host_remainder\"]}\n";
    for (const auto& geometry : SelectList(geometries, ParseGeometry))
        for (const auto& pattern : selected)
            Measure(out, geometry, pattern, warmups, repeat);
    std::cout << out.str();
    return 0;
} catch (const std::exception& e) {
    std::cerr << "benchmark_entropy_pack failed with " << e.what() << '\n';
    return 1;
}
