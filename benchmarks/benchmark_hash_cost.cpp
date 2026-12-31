// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Hashing cost matrix for FilmScan3 (issue #257, slice S1).
//
// This is a benchmark only. It does not change production behaviour; the
// default coefficient hashing policy remains true. For every quality profile,
// geometry and picture type it encodes the same frame twice: once with the
// default full 30-word coefficient hash, once with SetCoefficientHashing(false).
// The pair must produce byte-identical samples. A mismatch fails the gate
// closed instead of reporting a number for a path that computed something
// different.
//
// Host stage timings come from the existing Frontend::ProfileHost() /
// RecordHostTiming() seam, measured inside the encoder. total_ms wraps the
// complete Encode call, so conversion and wavelet time is included there even
// though it is not part of the host timing breakdown. coefficient_hash_ms
// covers only the dedicated hash spans. For large bands the encoder may
// quantize and hash on the packing workers inside entropy_ms.
// wall_pairs_ms holds [full, off] in repetition order. paired_wall_delta_ms
// is the median of those full-minus-off Encode times, including other costs.
#include "hash_cost_samples.h"
#include "hypercine/filmscan3.h"
#include "hypercine/quality_state.h"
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
using hypercine::EncodingQuality;
using hypercine::hash_cost::Measurements;
using hypercine::hash_cost::Sample;
using Clock = std::chrono::steady_clock;

namespace {

double MsSince(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

// Wraps a real CPU frontend solely to capture the HostTiming the encoder
// already produces. Every call is forwarded unchanged.
class Meter final : public detail::Frontend {
    std::shared_ptr<detail::Frontend> inner_;
public:
    detail::HostTiming last{};
    unsigned records = 0;
    explicit Meter(std::shared_ptr<detail::Frontend> inner) : inner_(std::move(inner)) {}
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
    void RecordHostTiming(const detail::HostTiming& timing) override {
        last = timing;
        ++records;
    }
};

struct ProfileSpec {
    const char* name;
    EncodingQuality quality;
};

struct PatternSpec {
    const char* name;
    reference_fixture::Phase3APattern pattern;
};

struct GeometrySpec {
    std::string name;
    int width;
    int height;
};

struct Cell {
    std::string profile;
    std::string pattern;
    int width = 0;
    int height = 0;
    Measurements measurements;
};

std::string JsonEscape(const std::string& value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (char ch : value) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (static_cast<unsigned char>(ch) < 0x20) {
                    std::ostringstream hex;
                    hex << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                        << static_cast<unsigned>(static_cast<unsigned char>(ch));
                    out += hex.str();
                } else {
                    out += ch;
                }
        }
    }
    return out;
}

std::vector<std::string> Split(const std::string& value, char separator) {
    std::vector<std::string> parts;
    std::size_t begin = 0;
    while (begin <= value.size()) {
        const auto at = value.find(separator, begin);
        const auto end = at == std::string::npos ? value.size() : at;
        parts.push_back(value.substr(begin, end - begin));
        if (at == std::string::npos) break;
        begin = at + 1;
    }
    return parts;
}

const ProfileSpec kProfiles[] = {
    {"low", EncodingQuality::Low},
    {"medium", EncodingQuality::Medium},
    {"high", EncodingQuality::High},
    {"filmscan1", EncodingQuality::FilmScan1},
    {"filmscan2", EncodingQuality::FilmScan2},
    {"filmscan3", EncodingQuality::FilmScan3},
};

const PatternSpec kPatterns[] = {
    {"flat", reference_fixture::Phase3APattern::FlatMidGray},
    {"gradient", reference_fixture::Phase3APattern::HorizontalGradient},
    {"noise", reference_fixture::Phase3APattern::DeterministicNoise},
    {"checker", reference_fixture::Phase3APattern::Checkerboard},
};

const GeometrySpec kGeometries[] = {
    {"1920x1080", 1920, 1080},
    {"3840x2160", 3840, 2160},
};

std::vector<ProfileSpec> SelectProfiles(const std::string& value) {
    std::vector<ProfileSpec> out;
    if (value == "all") {
        for (const auto& p : kProfiles) out.push_back(p);
        return out;
    }
    for (const auto& raw : Split(value, ',')) {
        bool found = false;
        for (const auto& p : kProfiles) {
            if (raw == p.name) {
                out.push_back(p);
                found = true;
                break;
            }
        }
        if (!found) throw std::invalid_argument("unknown profile: " + raw);
    }
    return out;
}

std::vector<PatternSpec> SelectPatterns(const std::string& value) {
    std::vector<PatternSpec> out;
    if (value == "all") {
        for (const auto& p : kPatterns) out.push_back(p);
        return out;
    }
    for (const auto& raw : Split(value, ',')) {
        bool found = false;
        for (const auto& p : kPatterns) {
            if (raw == p.name) {
                out.push_back(p);
                found = true;
                break;
            }
        }
        if (!found) throw std::invalid_argument("unknown pattern: " + raw);
    }
    return out;
}

int ParseDimension(const std::string& text) {
    if (text.empty() || text.find_first_not_of("0123456789") != std::string::npos)
        throw std::invalid_argument("invalid geometry dimension: " + text);
    const long value = std::stol(text);
    if (value <= 0 || value > 65535)
        throw std::invalid_argument("geometry dimension out of range: " + text);
    return static_cast<int>(value);
}

std::vector<GeometrySpec> SelectGeometries(const std::string& value) {
    std::vector<GeometrySpec> out;
    if (value == "all") {
        for (const auto& g : kGeometries) out.push_back(g);
        return out;
    }
    for (const auto& raw : Split(value, ',')) {
        const auto at = raw.find('x');
        if (at == std::string::npos || raw.find('x', at + 1) != std::string::npos)
            throw std::invalid_argument("--geometries expects WIDTHxHEIGHT: " + raw);
        GeometrySpec g;
        g.name = raw;
        g.width = ParseDimension(raw.substr(0, at));
        g.height = ParseDimension(raw.substr(at + 1));
        FilmScan3Geometry geometry;
        geometry.width = g.width;
        geometry.height = g.height;
        ValidateFilmScan3Geometry(geometry);
        out.push_back(g);
    }
    return out;
}

int ParseRepeat(const std::string& value) {
    if (value.empty() || value.find_first_not_of("0123456789") != std::string::npos)
        throw std::invalid_argument("--repeat expects a positive integer");
    const long repeat = std::stol(value);
    if (repeat <= 0 || repeat > 1000)
        throw std::invalid_argument("--repeat out of range");
    return static_cast<int>(repeat);
}

}  // namespace

int main(int argc, char** argv) {
    std::string profile_arg = "all";
    std::string geometry_arg = "all";
    std::string pattern_arg = "all";
    std::string repeat_arg = "5";
    try {
        int begin = 1;
        while (begin < argc) {
            const std::string flag = argv[begin++];
            if (flag == "--profiles" && begin < argc) profile_arg = argv[begin++];
            else if (flag == "--geometries" && begin < argc) geometry_arg = argv[begin++];
            else if (flag == "--patterns" && begin < argc) pattern_arg = argv[begin++];
            else if (flag == "--repeat" && begin < argc) repeat_arg = argv[begin++];
            else throw std::invalid_argument("unknown or incomplete option: " + flag);
        }
        const auto profiles = SelectProfiles(profile_arg);
        const auto geometries = SelectGeometries(geometry_arg);
        const auto patterns = SelectPatterns(pattern_arg);
        const int repeat = ParseRepeat(repeat_arg);

        std::vector<Cell> cells;
        cells.reserve(profiles.size() * geometries.size() * patterns.size());
        for (const auto& p : profiles) {
            for (const auto& g : geometries) {
                for (const auto& pat : patterns) {
                    Cell c;
                    c.profile = p.name;
                    c.pattern = pat.name;
                    c.width = g.width;
                    c.height = g.height;
                    cells.push_back(c);
                }
            }
        }
        auto cell_at = [&](std::size_t pi, std::size_t gi, std::size_t ti) -> Cell& {
            return cells[(pi * geometries.size() + gi) * patterns.size() + ti];
        };

        bool default_ok = true;
        bool gate = true;
        std::vector<std::string> failures;

        for (std::size_t gi = 0; gi < geometries.size(); ++gi) {
            const auto& g = geometries[gi];
            for (std::size_t ti = 0; ti < patterns.size(); ++ti) {
                const auto& pat = patterns[ti];
                AlignedVector<uint8_t> input(static_cast<std::size_t>(g.width) *
                                             static_cast<std::size_t>(g.height) * 4);
                const std::size_t stride = static_cast<std::size_t>(g.width) * 4;
                reference_fixture::GeneratePhase3AFrame(
                    g.width, g.height, 0, pat.pattern, input.data(),
                    static_cast<int>(stride), 0x1337beefu);
                for (int r = 0; r < repeat; ++r) {
                    for (std::size_t pi = 0; pi < profiles.size(); ++pi) {
                        auto& cell = cell_at(pi, gi, ti);
                        const FilmScan3Geometry geometry{g.width, g.height};
                        // Alternate the order so a systematic cache effect cannot
                        // be mistaken for a hashing cost.
                        FilmScan3Encoder full(geometry);
                        const bool default_on = full.coefficient_hashing();
                        if (!default_on) default_ok = false;
                        full.SetSessionQuality(profiles[pi].quality);
                        auto full_meter = std::make_shared<Meter>(detail::CpuFrontend(geometry));
                        detail::FrontendAccess::Use(full, full_meter);
                        FilmScan3Encoder off(geometry);
                        off.SetCoefficientHashing(false);
                        off.SetSessionQuality(profiles[pi].quality);
                        auto off_meter = std::make_shared<Meter>(detail::CpuFrontend(geometry));
                        detail::FrontendAccess::Use(off, off_meter);
                        auto run = [&](FilmScan3Encoder& enc, const Meter& meter,
                                       FilmScan3Frame& frame) {
                            const auto start = Clock::now();
                            frame = enc.Encode(input.data(), input.size(), stride);
                            const double total = MsSince(start);
                            if (meter.records != 1)
                                throw std::runtime_error("host timing was not recorded exactly once");
                            Sample s;
                            s.total_ms = total;
                            s.coefficient_hash_ms = meter.last.coefficient_hash_ms;
                            s.quant_ms = meter.last.quant_ms;
                            s.entropy_ms = meter.last.entropy_ms;
                            s.framing_ms = meter.last.framing_ms;
                            return s;
                        };
                        FilmScan3Frame full_frame, off_frame;
                        Sample full_sample, off_sample;
                        if (r % 2 == 0) {
                            full_sample = run(full, *full_meter, full_frame);
                            off_sample = run(off, *off_meter, off_frame);
                        } else {
                            off_sample = run(off, *off_meter, off_frame);
                            full_sample = run(full, *full_meter, full_frame);
                        }
                        cell.measurements.Add(full_frame, off_frame, full_sample, off_sample, default_on);
                    }
                }
            }
        }

        for (const auto& cell : cells) {
            if (!cell.measurements.Complete(static_cast<std::size_t>(repeat))) {
                gate = false;
                std::ostringstream detail;
                detail << "profile=" << cell.profile << " geometry=" << cell.width << 'x'
                       << cell.height << " pattern=" << cell.pattern;
                const auto& reason = cell.measurements.Failure();
                detail << " (" << (reason.empty() ? "incomplete sample count" : reason) << ')';
                failures.push_back(detail.str());
            }
        }
        if (!default_ok) {
            gate = false;
            failures.push_back("default coefficient hashing is not true");
        }

        std::ostringstream out;
        out << std::setprecision(std::numeric_limits<double>::max_digits10);
        out << "{\"schema\":1,\"tool\":\"benchmark_hash_cost\",\"profiles\":[";
        for (std::size_t i = 0; i < profiles.size(); ++i) {
            if (i) out << ',';
            out << '"' << profiles[i].name << '"';
        }
        out << "],\"geometries\":[";
        for (std::size_t i = 0; i < geometries.size(); ++i) {
            if (i) out << ',';
            out << '"' << geometries[i].name << '"';
        }
        out << "],\"patterns\":[";
        for (std::size_t i = 0; i < patterns.size(); ++i) {
            if (i) out << ',';
            out << '"' << patterns[i].name << '"';
        }
        out << "],\"repeat\":" << repeat
            << ",\"default_coefficient_hashing\":" << (default_ok ? "true" : "false")
            << ",\"gate\":\"" << (gate ? "PASS" : "FAIL") << "\",\"cells\":[";
        for (std::size_t i = 0; i < cells.size(); ++i) {
            const auto& c = cells[i];
            if (i) out << ',';
            out << "{\"profile\":\"" << c.profile << "\",\"width\":" << c.width
                << ",\"height\":" << c.height << ",\"pattern\":\"" << c.pattern << '"';
            c.measurements.WriteFields(out, static_cast<std::size_t>(repeat));
            out << '}';
        }
        out << ']';
        if (!failures.empty()) {
            out << ",\"failures\":[";
            for (std::size_t i = 0; i < failures.size(); ++i) {
                if (i) out << ',';
                out << '"' << JsonEscape(failures[i]) << '"';
            }
            out << ']';
        }
        out << "}\n";
        std::cout << out.str();
        return gate ? 0 : 1;
    } catch (const std::exception& e) {
        std::ostringstream out;
        out << "{\"schema\":1,\"tool\":\"benchmark_hash_cost\",\"gate\":\"FAIL\",\"error\":\""
            << JsonEscape(e.what()) << "\"}\n";
        std::cout << out.str();
        std::cerr << "benchmark_hash_cost: " << e.what() << '\n';
        return 1;
    }
}
