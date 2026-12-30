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
// though it is not part of the host timing breakdown.
//
// Sample validation: both packets must be nonempty, every duration must be
// finite and nonnegative, wall time must be positive, the full arm must report
// positive dedicated coefficient-hash time and the off arm zero dedicated
// coefficient-hash time. Stages that are legitimately fused (quantization on
// the wide-band worker path, or hashing inside the entropy workers) may report
// zero dedicated time; their work is counted in the surrounding entropy wall
// time and is not isolated by the dedicated counter. Invalid samples are not
// admitted to medians or JSON, and any invalid sample fails the gate.
// ``--fault NAME`` injects one of the six sample faults for the regression test.
#include "hypercine/filmscan3.h"
#include "hypercine/quality_state.h"
#include "../src/core/filmscan3_backend.h"
#include "../tests/reference_frame_generator.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

using namespace hypercine::standalone;
using hypercine::EncodingQuality;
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
    FilmScan3Geometry Geometry() const noexcept override { return inner_->Geometry(); }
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

struct Sample {
    double total_ms = 0;
    double coefficient_hash_ms = 0;
    double quant_ms = 0;
    double entropy_ms = 0;
    double framing_ms = 0;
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
    std::vector<Sample> full;
    std::vector<Sample> off;
    bool packet_equal = true;
    bool gate = true;
    std::size_t sample_bytes = 0;
    std::string failure;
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

bool SameBytes(const std::vector<uint8_t>& a, const std::vector<uint8_t>& b) {
    return a.size() == b.size() &&
           (a.empty() || std::memcmp(a.data(), b.data(), a.size()) == 0);
}

double Median(std::vector<double> values) {
    if (values.empty()) return 0;
    std::sort(values.begin(), values.end());
    const auto mid = values.size() / 2;
    if (values.size() % 2) return values[mid];
    return (values[mid - 1] + values[mid]) / 2.0;
}

Sample MedianSample(const std::vector<Sample>& samples) {
    std::vector<double> total, hash, quant, entropy, framing;
    for (const auto& s : samples) {
        total.push_back(s.total_ms);
        hash.push_back(s.coefficient_hash_ms);
        quant.push_back(s.quant_ms);
        entropy.push_back(s.entropy_ms);
        framing.push_back(s.framing_ms);
    }
    Sample out;
    out.total_ms = Median(total);
    out.coefficient_hash_ms = Median(hash);
    out.quant_ms = Median(quant);
    out.entropy_ms = Median(entropy);
    out.framing_ms = Median(framing);
    return out;
}

void PrintSample(std::ostream& out, const Sample& s) {
    out << "{\"total_ms\":" << s.total_ms
        << ",\"coefficient_hash_ms\":" << s.coefficient_hash_ms
        << ",\"quant_ms\":" << s.quant_ms
        << ",\"entropy_ms\":" << s.entropy_ms
        << ",\"framing_ms\":" << s.framing_ms << '}';
}

bool Finite(const Sample& s) {
    return std::isfinite(s.total_ms) && std::isfinite(s.coefficient_hash_ms) &&
           std::isfinite(s.quant_ms) && std::isfinite(s.entropy_ms) &&
           std::isfinite(s.framing_ms);
}

std::string SampleProblem(const Sample& s, bool full_arm, const char* arm) {
    if (!Finite(s)) return std::string(arm) + " arm timing is not finite";
    if (s.total_ms < 0 || s.coefficient_hash_ms < 0 || s.quant_ms < 0 ||
        s.entropy_ms < 0 || s.framing_ms < 0)
        return std::string(arm) + " arm timing is negative";
    if (!(s.total_ms > 0)) return std::string(arm) + " arm wall time is not positive";
    if (full_arm) {
        if (!(s.coefficient_hash_ms > 0))
            return "full arm dedicated coefficient-hash instrumentation is not positive";
    } else {
        if (s.coefficient_hash_ms != 0)
            return "off arm dedicated coefficient-hash time is not zero";
    }
    return "";
}

bool KnownFault(const std::string& name) {
    return name.empty() || name == "full-hash-zero" || name == "off-hash-one" ||
           name == "timings-zero" || name == "negative-wall" ||
           name == "empty-packets" || name == "nan-timing";
}

void ApplyFault(const std::string& name, Sample& full, Sample& off,
                FilmScan3Frame& full_frame, FilmScan3Frame& off_frame) {
    if (name == "full-hash-zero") {
        full.coefficient_hash_ms = 0;
    } else if (name == "off-hash-one") {
        off.coefficient_hash_ms = 1;
    } else if (name == "timings-zero") {
        full = Sample{};
        off = Sample{};
    } else if (name == "negative-wall") {
        full.total_ms = -1;
    } else if (name == "empty-packets") {
        full_frame.sample.clear();
        off_frame.sample.clear();
    } else if (name == "nan-timing") {
        full.coefficient_hash_ms = std::numeric_limits<double>::quiet_NaN();
    }
}

}  // namespace

int main(int argc, char** argv) {
    std::string profile_arg = "all";
    std::string geometry_arg = "all";
    std::string pattern_arg = "all";
    std::string repeat_arg = "5";
    std::string fault_arg;
    try {
        int begin = 1;
        while (begin < argc) {
            const std::string flag = argv[begin++];
            if (flag == "--profiles" && begin < argc) profile_arg = argv[begin++];
            else if (flag == "--geometries" && begin < argc) geometry_arg = argv[begin++];
            else if (flag == "--patterns" && begin < argc) pattern_arg = argv[begin++];
            else if (flag == "--repeat" && begin < argc) repeat_arg = argv[begin++];
            else if (flag == "--fault" && begin < argc) fault_arg = argv[begin++];
            else throw std::invalid_argument("unknown or incomplete option: " + flag);
        }
        if (!KnownFault(fault_arg))
            throw std::invalid_argument("unknown fault: " + fault_arg);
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
                        if (!full.coefficient_hashing()) default_ok = false;
                        full.SetSessionQuality(profiles[pi].quality);
                        auto full_meter = std::make_shared<Meter>(detail::CpuFrontend(geometry));
                        auto* full_raw = full_meter.get();
                        detail::FrontendAccess::Use(full, full_meter);
                        FilmScan3Encoder off(geometry);
                        off.SetCoefficientHashing(false);
                        off.SetSessionQuality(profiles[pi].quality);
                        auto off_meter = std::make_shared<Meter>(detail::CpuFrontend(geometry));
                        auto* off_raw = off_meter.get();
                        detail::FrontendAccess::Use(off, off_meter);
                        auto run = [&](FilmScan3Encoder& enc, Meter* meter,
                                       FilmScan3Frame& frame) {
                            const auto start = Clock::now();
                            frame = enc.Encode(input.data(), input.size(), stride);
                            const double total = MsSince(start);
                            if (meter->records != 1)
                                throw std::runtime_error("host timing was not recorded exactly once");
                            Sample s;
                            s.total_ms = total;
                            s.coefficient_hash_ms = meter->last.coefficient_hash_ms;
                            s.quant_ms = meter->last.quant_ms;
                            s.entropy_ms = meter->last.entropy_ms;
                            s.framing_ms = meter->last.framing_ms;
                            return s;
                        };
                        FilmScan3Frame full_frame, off_frame;
                        Sample full_sample, off_sample;
                        if (r % 2 == 0) {
                            full_sample = run(full, full_raw, full_frame);
                            off_sample = run(off, off_raw, off_frame);
                        } else {
                            off_sample = run(off, off_raw, off_frame);
                            full_sample = run(full, full_raw, full_frame);
                        }
                        ApplyFault(fault_arg, full_sample, off_sample,
                                   full_frame, off_frame);
                        auto fail = [&](const std::string& message) {
                            cell.gate = false;
                            if (cell.failure.empty()) {
                                cell.failure = message;
                            } else if (cell.failure.find(message) == std::string::npos) {
                                cell.failure += "; " + message;
                            }
                        };
                        if (full_frame.coefficient_hash != FilmScan3CoefficientHash::Full)
                            fail("full arm did not stamp Full");
                        if (off_frame.coefficient_hash != FilmScan3CoefficientHash::DiagnosticOff)
                            fail("off arm did not stamp DiagnosticOff");
                        if (full_frame.sample.empty() || off_frame.sample.empty()) {
                            std::ostringstream detail;
                            detail << "packet is empty: full_bytes="
                                   << full_frame.sample.size()
                                   << " off_bytes=" << off_frame.sample.size();
                            fail(detail.str());
                        }
                        const bool equal = SameBytes(full_frame.sample, off_frame.sample);
                        if (!equal) {
                            cell.packet_equal = false;
                            std::ostringstream detail;
                            detail << "packet mismatch: full_bytes=" << full_frame.sample.size()
                                   << " off_bytes=" << off_frame.sample.size();
                            fail(detail.str());
                        }
                        const std::string full_problem =
                            SampleProblem(full_sample, true, "full");
                        const std::string off_problem =
                            SampleProblem(off_sample, false, "off");
                        if (!full_problem.empty()) fail(full_problem);
                        if (!off_problem.empty()) fail(off_problem);
                        cell.sample_bytes = full_frame.sample.size();
                        if (full_problem.empty()) cell.full.push_back(full_sample);
                        if (off_problem.empty()) cell.off.push_back(off_sample);
                    }
                }
            }
        }

        for (const auto& cell : cells) {
            if (!cell.packet_equal || !cell.gate) {
                gate = false;
                std::ostringstream detail;
                detail << "profile=" << cell.profile << " geometry=" << cell.width << 'x'
                       << cell.height << " pattern=" << cell.pattern;
                if (!cell.failure.empty()) detail << " (" << cell.failure << ')';
                failures.push_back(detail.str());
            }
        }
        if (!default_ok) {
            gate = false;
            failures.push_back("default coefficient hashing is not true");
        }

        std::ostringstream out;
        out << std::setprecision(10);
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
                << ",\"height\":" << c.height << ",\"pattern\":\"" << c.pattern
                << "\",\"sample_bytes\":" << c.sample_bytes
                << ",\"packet_equal\":" << (c.packet_equal ? "true" : "false")
                << ",\"full\":";
            PrintSample(out, MedianSample(c.full));
            out << ",\"off\":";
            PrintSample(out, MedianSample(c.off));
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
