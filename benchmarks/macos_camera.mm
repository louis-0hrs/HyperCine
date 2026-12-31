// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Manual #45 file benchmark. See docs/validation/METAL_CAMERA_20261230.md.
#import <Foundation/Foundation.h>
#include "../src/core/filmscan3_backend.h"
#include "../tools/filmscan3_output_transaction.h"
#include <CommonCrypto/CommonDigest.h>
#include <sys/resource.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using namespace hypercine::standalone;
using hypercine::EncodingQuality;
using Clock = std::chrono::steady_clock;
using Frames = std::vector<FilmScan3Frame>;
using Clip = AlignedVector<uint8_t>;
constexpr FilmScan3Geometry geometry{3840, 2160};
constexpr std::size_t pitch = 4 * geometry.width;
constexpr std::size_t picture = pitch * geometry.height;
constexpr unsigned count = 32;
constexpr std::size_t length = picture * count;
constexpr char inputSha[] = "a26c9627c86f048d1c64d5b3e7572a9be9280f27568e218887a30590b57d4931";

struct Failure : std::runtime_error { using std::runtime_error::runtime_error; };

void Check(bool ok, const char* reason) {
    if (!ok) throw Failure(reason);
}

std::string Sha(const void* ptr, std::size_t bytes) {
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    Check(bytes && bytes <= UINT32_MAX && CC_SHA256(ptr, static_cast<CC_LONG>(bytes), hash), "SHA");
    std::ostringstream result;
    result << std::hex << std::setfill('0');
    for (const auto v : hash) result << std::setw(2) << unsigned(v);
    Check(result.good(), "digest formatting");
    return result.str();
}

Clip ReadClip(const char* name) {
    Check(!std::filesystem::is_symlink(name), "linked input");
    hypercine_cli::Input input(name, length);
    Clip data(length);
    Check(reinterpret_cast<std::uintptr_t>(data.data()) % 16 == 0, "alignment");
    input.ReadExact(data.data(), data.size());
    input.RequireEnd();
    Check(Sha(data.data(), data.size()) == inputSha, "clip SHA");
    return data;
}

EncodingQuality Profile(const std::string& value) {
    for (auto q : {EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
                   EncodingQuality::FilmScan1, EncodingQuality::FilmScan2, EncodingQuality::FilmScan3})
        if (value == EncodingQualityName(q)) return q;
    throw Failure("profile");
}

bool Option(const std::string& value, const char* yes, const char* no) {
    Check(value == yes || value == no, "option");
    return value == yes;
}

double Ms(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

struct Run {
    const Clip& data;
    Frames packets;
    std::array<double, count> times{};
    double wall = 0, fill = 0;
    unsigned pulled = 0, completed = 0;
    bool ended = false;

    explicit Run(const Clip& clip) : data(clip) {}

    void Serial(FilmScan3Encoder& session) {
        packets.reserve(count);
        const auto start = Clock::now();
        for (unsigned i = 0; i < count; ++i) {
            const auto one = Clock::now();
            auto out = session.Encode(data.data() + picture * i, picture, pitch);
            times[i] = Ms(one);
            packets.push_back(std::move(out));
        }
        wall = Ms(start);
    }

    static bool Pull(void* context, const uint8_t*& ptr, std::size_t& size, std::size_t& stride) {
        auto& self = *static_cast<Run*>(context);
        Check(!self.ended, "extra pull");
        if (self.pulled == count) {
            self.ended = true;
            return false;
        }
        ptr = self.data.data() + picture * self.pulled++;
        size = picture;
        stride = pitch;
        return true;
    }

    static void Slot(void* context, int index, double time) {
        auto& self = *static_cast<Run*>(context);
        Check(time > 0 && std::isfinite(time), "slot time");
        if (index == -1) {
            Check(!self.fill && self.pulled == 1, "fill order");
            self.fill = time;
        } else {
            Check(self.fill && self.completed < count && index == int(self.completed), "slot order");
            self.times[self.completed++] = time;
        }
    }

    void Overlap(FilmScan3Encoder& session) {
        const auto start = Clock::now();
        packets = session.EncodeSequence(Pull, this, Slot, this);
        wall = Ms(start);
        Check(fill && ended && pulled == count && completed == count, "sequence coverage");
    }
};

bool Same(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.previous_sample_bytes == b.previous_sample_bytes && a.fs_overbitrate == b.fs_overbitrate;
}

void Skipped(const FilmScan3Frame& frame) {
    Check(frame.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff &&
          std::all_of(frame.coefficient_fnv64.begin(), frame.coefficient_fnv64.end(),
                      [](uint64_t v) { return v != 0; }), "hash mode");
}

void WriteFrames(std::ostream& out, const Run& cpu, const Run& gpu, bool full) {
    Check(cpu.packets.size() == count && gpu.packets.size() == count, "frame count");
    std::size_t previous = 0;
    for (unsigned i = 0; i < count; ++i) {
        const auto& a = cpu.packets[i];
        const auto& b = gpu.packets[i];
        Check(!a.sample.empty() && a.sample == b.sample, "packet mismatch");
        Check(Same(a.state, b.state) && a.state.frame_index == i &&
              a.state.previous_sample_bytes == previous, "rate state");
        Check(a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale, "profile tables");
        previous = a.sample.size();
        if (full) {
            Check(FilmScan3FullCoefficientHashesEqual(a, b), "coefficient hashes");
        } else {
            Skipped(a);
            Skipped(b);
        }
        // Canonical little-endian arrays on arm64. Exclude struct padding.
        std::array<uint32_t, 72> tables{};
        std::copy(a.tables.quant.begin(), a.tables.quant.end(), tables.begin());
        std::copy(a.tables.scale.begin(), a.tables.scale.end(), tables.begin() + 36);
        const auto& fnv = a.coefficient_fnv64;
        if (i) out << ',';
        out << "{\"index\":" << i << ",\"cpu_ms\":" << cpu.times[i] << ",\"metal_ms\":" << gpu.times[i]
            << ",\"input\":\"" << Sha(cpu.data.data() + picture * i, picture)
            << "\",\"packet\":\"" << Sha(a.sample.data(), a.sample.size())
            << "\",\"bytes\":" << a.sample.size() << ",\"limiter\":" << a.state.fs_rate_limiter
            << ",\"previous\":" << a.state.previous_sample_bytes << ",\"over\":" << a.state.fs_overbitrate
            << ",\"tables\":\"" << Sha(tables.data(), tables.size() * sizeof(uint32_t))
            << "\",\"coefficients\":\"" << (full ? Sha(fnv.data(), fnv.size() * sizeof(uint64_t)) : "-")
            << "\"}";
    }
}

void WriteCounters(std::ostream& out, const detail::MetalTiming& t, bool overlap) {
    const unsigned slots = overlap ? 2 : 1;
    Check(t.command_buffers == count && t.waits == count && t.color_dispatches == count &&
          t.wavelet_dispatches == count * 27 && t.upload_copies == count && t.uploaded_bytes == length &&
          !t.readback_copies && !t.readback_bytes && t.overlapped_upload_copies == (overlap ? count - 2 : 0) &&
          t.buffer_allocations == 42 * slots && t.workspace_generation == slots, "Metal dispatch");
    out << ",\"dispatch\":{\"commands\":" << t.command_buffers << ",\"waits\":" << t.waits
        << ",\"color\":" << t.color_dispatches << ",\"wavelets\":" << t.wavelet_dispatches
        << ",\"uploads\":" << t.upload_copies << ",\"overlapped_uploads\":" << t.overlapped_upload_copies
        << ",\"upload_bytes\":" << t.uploaded_bytes << ",\"readbacks\":" << t.readback_copies
        << ",\"readback_bytes\":" << t.readback_bytes << ",\"buffers\":" << t.buffer_allocations
        << ",\"generation\":" << t.workspace_generation << "}"
        << ",\"stage_ms\":{\"allocation\":" << t.allocation_ms << ",\"upload\":" << t.upload_ms
        << ",\"submit\":" << t.submit_ms << ",\"wait\":" << t.wait_ms
        << ",\"readback\":" << t.readback_ms << ",\"gpu_batch\":" << t.batch_gpu_ms
        << ",\"quant\":" << t.host.quant_ms << ",\"hash\":" << t.host.coefficient_hash_ms
        << ",\"entropy\":" << t.host.entropy_ms << ",\"framing\":" << t.host.framing_ms << "}"
        << ",\"workspace\":" << t.peak_buffer_bytes << ",\"device_peak\":" << t.peak_device_allocated_bytes;
}

// Sample outside the two wall intervals. Preserve adverse readings as well.
std::string Power() {
    auto* info = NSProcessInfo.processInfo;
    int low = -1;
    if (@available(macOS 12.0, *)) low = int(info.lowPowerModeEnabled);
    return "[" + std::to_string(int(info.thermalState)) + "," + std::to_string(low) + "]";
}

int Measure(int argc, char** argv) {
    Check(argc == 6, "expected CLIP QUALITY full|off serial|overlap cpu|metal");
    const auto quality = Profile(argv[2]);
    const bool full = Option(argv[3], "full", "off");
    const bool overlap = Option(argv[4], "overlap", "serial");
    const bool cpuFirst = Option(argv[5], "cpu", "metal");
    const auto clip = ReadClip(argv[1]);
    const auto host = detail::CpuFrontend(geometry, WaveletIsa::Neon, detail::Cg709Isa::Neon);
    const auto device = detail::MetalFrontend(geometry);
    Check(host->Backend() == detail::FrontendBackend::Cpu && host->Isa() == WaveletIsa::Neon &&
          device->Backend() == detail::FrontendBackend::Metal && device->OverlapsNextFrame(), "backend");
    FilmScan3Encoder cpu(geometry), metal(geometry);
    detail::FrontendAccess::Use(cpu, host);
    detail::FrontendAccess::Use(metal, device);
    for (auto* session : {&cpu, &metal}) {
        session->SetSessionQuality(quality);
        session->SetCoefficientHashing(full);
        Check(session->session_quality() == quality && session->coefficient_hashing() == full, "session");
    }
    Run c(clip), m(clip);
    auto measure = [&](bool onCpu) {
        if (onCpu) c.Serial(cpu);
        else if (overlap) m.Overlap(metal);
        else m.Serial(metal);
    };
    const auto before = Power();
    measure(cpuFirst);
    const auto middle = Power();
    measure(!cpuFirst);
    const auto after = Power();
    const auto& end = metal.state();
    Check(Same(end, cpu.state()) && end.frame_index == count && m.packets.size() == count &&
          end.previous_sample_bytes == m.packets.back().sample.size(), "final state");
    Check(Sha(clip.data(), length) == inputSha, "input changed");

    std::ostringstream result;
    result << std::setprecision(15) << "{\"clip\":\"" << inputSha << "\",\"quality\":\""
           << EncodingQualityName(quality) << "\",\"hash\":\"" << argv[3] << "\",\"schedule\":\"" << argv[4]
           << "\",\"first\":\"" << argv[5] << "\",\"cpu_wall\":" << c.wall << ",\"metal_wall\":" << m.wall
           << ",\"fill\":" << m.fill << ",\"frames\":[";
    WriteFrames(result, c, m, full);
    result << "],\"end\":[" << end.frame_index << ',' << end.fs_rate_limiter << ','
           << end.previous_sample_bytes << ',' << end.fs_overbitrate << ']';
    WriteCounters(result, detail::ReadMetalTiming(*device), overlap);
    result << ",\"power\":[" << before << ',' << middle << ',' << after << ']';
    rusage usage{};
    Check(getrusage(RUSAGE_SELF, &usage) == 0 && usage.ru_maxrss > 0, "RSS");
    result << ",\"rss\":" << usage.ru_maxrss << ",\"equal\":true}\n";
    Check(result.good(), "report");
    std::cout << result.str() << std::flush;
    Check(std::cout.good(), "output");
    return 0;
}
} // namespace

int main(int argc, char** argv) try {
    @autoreleasepool {
        return Measure(argc, argv);
    }
} catch (const Failure& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
} catch (...) {
    std::cerr << "FAIL camera benchmark\n";
    return 1;
}
