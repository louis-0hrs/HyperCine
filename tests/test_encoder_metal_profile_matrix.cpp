// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issues #7/#324/#330: CPU session vs measurement-only Metal writer, 1080p and 4K,
// frames 0..19, all six regular profiles. Each frame compares full packet
// bytes, 36 quant entries, 36 scale entries, fs_rate_limiter, fs_overbitrate,
// previous_sample_bytes, the exact frame index, tag -80 and all 30 coefficient
// hashes. At 1080p Low/Medium/High noise must exceed overbitrate 1 on frames
// 8 and 17. Separate HD inputs drive enter/hold/exit and two retries (#46).
// Above HD the original limiter is disabled on every frame.
//
// Non-Darwin hosts cannot execute Metal. They print the reason and return 77
// so CTest records Skipped. That skip is not a pass. The original SDK is not
// linked here; that axis is not a PASS either. Not a SMPTE/VC-5 claim.
#include "../src/core/encoder_backend_selection.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

using namespace hypercine;
using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;

namespace {
constexpr int kWidth = 1920;
constexpr int kHeight = 1080;
constexpr unsigned kFrames = 20;

void Require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
}

std::string Hex(std::uint64_t value) {
    std::ostringstream out;
    out << std::hex << std::setfill('0') << std::setw(16) << value;
    return out.str();
}

std::string Join(const std::array<unsigned, 36>& table) {
    std::ostringstream out;
    for (std::size_t i = 0; i < table.size(); ++i) {
        if (i) out << ',';
        out << table[i];
    }
    return out.str();
}

std::string JoinHashes(const std::array<std::uint64_t, 30>& hashes) {
    std::ostringstream out;
    for (std::size_t i = 0; i < hashes.size(); ++i) {
        if (i) out << ',';
        out << Hex(hashes[i]);
    }
    return out.str();
}

std::string JoinInts(const std::vector<int>& values) {
    std::ostringstream out;
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i) out << ',';
        out << values[i];
    }
    return out.str();
}

std::uint64_t ActiveRowDigest(const AlignedVector<std::uint8_t>& input, const EncoderSessionConfig& config) {
    std::uint64_t hash = 1469598103934665603ull;
    const std::size_t row = static_cast<std::size_t>(config.width) * 4u;
    for (int y = 0; y < config.height; ++y) {
        const auto* pixel = input.data() + static_cast<std::size_t>(y) * config.input_stride_bytes;
        for (std::size_t x = 0; x < row; ++x) {
            hash ^= pixel[x];
            hash *= 1099511628211ull;
        }
    }
    return hash;
}

bool RecordFrameDigest(std::set<std::uint64_t>& seen, std::uint64_t digest) {
    return seen.insert(digest).second;
}

struct DispatchDelta {
    unsigned color = 0;
    unsigned wavelet = 0;
    unsigned command_buffers = 0;
    unsigned waits = 0;
};

DispatchDelta Delta(const MetalTiming& before, const MetalTiming& after) {
    DispatchDelta delta;
    delta.color = after.color_dispatches - before.color_dispatches;
    delta.wavelet = after.wavelet_dispatches - before.wavelet_dispatches;
    delta.command_buffers = after.command_buffers - before.command_buffers;
    delta.waits = after.waits - before.waits;
    return delta;
}

bool RealDispatchDelta(const DispatchDelta& delta) {
    return delta.color == 1 && delta.wavelet == 27 && delta.command_buffers == 1 && delta.waits == 1;
}

bool CommittedStateMatches(const FilmScan3State& committed, const FilmScan3Frame& frame) {
    return committed.frame_index == frame.state.frame_index + 1 &&
           committed.fs_rate_limiter == frame.state.fs_rate_limiter &&
           committed.fs_overbitrate == frame.state.fs_overbitrate &&
           committed.previous_sample_bytes == frame.sample.size();
}

bool UsesOverbitrateCounter(EncodingQuality quality) {
    return quality == EncodingQuality::Low || quality == EncodingQuality::Medium ||
           quality == EncodingQuality::High;
}

unsigned HeaderQualityStamp(const std::vector<std::uint8_t>& sample) {
    std::size_t at = 0;
    while (at + 4 <= sample.size()) {
        const int tag = static_cast<std::int16_t>((sample[at] << 8) | sample[at + 1]);
        const unsigned value = (static_cast<unsigned>(sample[at + 2]) << 8) | sample[at + 3];
        if (tag == -80) return value;
        if (tag < 0) {
            const int code = -tag;
            const int group = code & 0xff00;
            if (group == 0x2000) {
                at += 4 + static_cast<std::size_t>(((code & 255) << 16) | value) * 4;
                continue;
            }
            if (group == 0x4000) {
                at += 4 + static_cast<std::size_t>(value) * 4;
                continue;
            }
            if (group == 0x2100 || group == 0x2200) {
                at += 4;
                continue;
            }
        }
        at += 4;
    }
    throw std::runtime_error("emitted packet carries no quality stamp");
}

EncoderSessionConfig MakeConfig(EncodingQuality quality, SessionBackend backend, int width = kWidth, int height = kHeight) {
    EncoderSessionConfig config;
    config.quality = quality;
    config.backend = backend;
    config.width = width;
    config.height = height;
    config.input_stride_bytes = static_cast<std::uint64_t>(width) * 4u + 64u;
    config.input_bytes = config.input_stride_bytes * static_cast<std::uint64_t>(height);
    config.max_sample_bytes = 8u * static_cast<std::uint64_t>(width) * static_cast<std::uint64_t>(height) + 16384u;
    config.diagnostic = DiagnosticMode::CoefficientFnv64;
    return config;
}

void Fill(AlignedVector<std::uint8_t>& input, const EncoderSessionConfig& config, unsigned frame, bool noise) {
    // Noise is the deterministic LCG from seed 0x1337BEEF. The gradient alone
    // never pushes Medium or High through the 120% bitrate step, so it cannot
    // demand an overbitrate counter above 1.
    std::uint32_t state = 0x1337BEEFu ^ (frame * 0x9E3779B9u);
    for (int y = 0; y < config.height; ++y) {
        for (int x = 0; x < config.width; ++x) {
            auto* pixel = input.data() + static_cast<std::size_t>(y) * config.input_stride_bytes + 4u * static_cast<unsigned>(x);
            if (noise) {
                state = state * 1664525u + 1013904223u;
                pixel[0] = static_cast<std::uint8_t>(state);
                pixel[1] = static_cast<std::uint8_t>(state >> 8);
                pixel[2] = static_cast<std::uint8_t>(state >> 16);
            } else {
                pixel[0] = static_cast<std::uint8_t>(x + frame * 17);
                pixel[1] = static_cast<std::uint8_t>(y + frame * 31);
                pixel[2] = static_cast<std::uint8_t>((x ^ y) + frame * 7);
            }
            pixel[3] = 255;
        }
    }
}

void CompareFrame(const FilmScan3Frame& cpu, const FilmScan3Frame& metal, unsigned frame,
                   std::size_t carried, EncodingQuality quality) {
    const auto name = std::string(EncodingQualityName(quality)) + " frame " + std::to_string(frame);
    Require(cpu.state.frame_index == frame, name + " CPU frame index is not the requested index");
    Require(metal.state.frame_index == frame, name + " Metal frame index is not the requested index");
    Require(cpu.state.previous_sample_bytes == carried, name + " CPU previous_sample_bytes broke the chain");
    Require(metal.state.previous_sample_bytes == carried, name + " Metal previous_sample_bytes broke the chain");
    Require(cpu.state.fs_rate_limiter == metal.state.fs_rate_limiter, name + " fs_rate_limiter differs");
    Require(cpu.state.fs_overbitrate == metal.state.fs_overbitrate, name + " fs_overbitrate differs");
    Require(cpu.tables.quant.size() == 36 && metal.tables.quant.size() == 36, name + " quant table length");
    Require(cpu.tables.scale.size() == 36 && metal.tables.scale.size() == 36, name + " scale table length");
    for (std::size_t slot = 0; slot < 36; ++slot) {
        Require(cpu.tables.quant[slot] == metal.tables.quant[slot], name + " quant slot " + std::to_string(slot));
        Require(cpu.tables.scale[slot] == metal.tables.scale[slot], name + " scale slot " + std::to_string(slot));
    }
    Require(!cpu.sample.empty() && cpu.sample == metal.sample, name + " packet bytes differ");
    const unsigned stamp = static_cast<unsigned>(static_cast<int>(quality));
    Require(HeaderQualityStamp(cpu.sample) == stamp, name + " CPU tag -80 does not name the profile");
    Require(HeaderQualityStamp(metal.sample) == stamp, name + " Metal tag -80 does not name the profile");
    Require(cpu.coefficient_fnv64.size() == 30 && metal.coefficient_fnv64.size() == 30, name + " hash length");
    Require(FilmScan3FullCoefficientHashesEqual(cpu, metal), name + " coefficient hash declaration");
    for (std::size_t slot = 0; slot < 30; ++slot)
        Require(cpu.coefficient_fnv64[slot] == metal.coefficient_fnv64[slot],
                name + " coefficient hash " + std::to_string(slot));
}

bool SameState(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.previous_sample_bytes == b.previous_sample_bytes && a.fs_overbitrate == b.fs_overbitrate;
}

// A shared writer bug can keep the CPU and Metal bytes equal. Reproduce
// the counter trace from test_overbitrate_hysteresis with synthetic HD
// packets. Control the rate by changing the number of noisy BGRA rows.
void CheckHold(EncoderSession& cpu, FilmScan3Encoder& metal, Frontend& frontend,
               AlignedVector<std::uint8_t>& input) {
    const auto& config = cpu.config();
    const auto quality = config.quality;
    Require(config.width == kWidth && config.height == kHeight, "hold fixture requires HD");
    struct Pattern {
        int rows;
        std::uint64_t ceiling;
        unsigned base_y, held_y, base_chroma, held_chroma;
    };
    // First luma highpass and first-level diagonal chroma, in calculator order.
    static constexpr std::array<Pattern, 3> patterns{{
        {112, 110000000, 128, 128, 192, 192}, // Low has identical tables.
        {128, 130000000,  64,  96, 128, 160},
        {120, 150000000,  32,  48,  64,  96},
    }};
    const auto& pattern = patterns.at(static_cast<unsigned>(quality) - 1);
    constexpr std::array<int, 7> expected{0, 2, 3, 2, 1, 1, 0};
    cpu.Reset();
    metal.Reset();
    std::set<std::uint64_t> seen;
    std::array<FilmScan3Tables, 2> tables{};
    std::size_t carried = 0;
    for (unsigned f = 0; f < expected.size(); ++f) {
        const auto where = std::string(EncodingQualityName(quality)) + " hold frame " + std::to_string(f);
        Fill(input, config, f, true);
        const int rows = f < 2 ? kHeight : (f < 5 ? pattern.rows : 20);
        for (int y = rows; y < kHeight; ++y)
            std::fill_n(input.data() + y * config.input_stride_bytes, kWidth * 4, std::uint8_t{128});
        Require(RecordFrameDigest(seen, ActiveRowDigest(input, config)), where + " repeated input");

        // Rate control sees the preceding packet at 30 fps. Stay well
        // inside the 80..100% band so float rounding cannot select a branch.
        const std::uint64_t rate = carried * 8ull * 30;
        if (f == 1 || f == 2)
            Require(rate * 10 > pattern.ceiling * 12, where + " missed entry");
        if (f >= 3 && f <= 5)
            Require(rate * 100 > pattern.ceiling * 85 && rate * 100 < pattern.ceiling * 95,
                    where + " missed hold band");
        if (f == 6) Require(rate * 10 < pattern.ceiling * 8, where + " missed exit");

        auto before = ReadMetalTiming(frontend);
        if (f == 3 || f == 5) {
            const auto prior = metal.state();
            FailNextMetalCompletion(frontend);
            bool failed = false;
            try { (void)metal.Encode(input.data(), input.size(), config.input_stride_bytes); }
            catch (const std::runtime_error& error) {
                failed = std::string(error.what()) == "Injected Metal completion failure after GPU completion";
            }
            const auto after = ReadMetalTiming(frontend);
            Require(failed && RealDispatchDelta(Delta(before, after)) && SameState(prior, metal.state()),
                    where + " completion rollback");
            before = after;
        }
        const auto reference = cpu.Encode(input.data(), input.size(), config.input_stride_bytes);
        const auto actual = metal.Encode(input.data(), input.size(), config.input_stride_bytes);
        Require(RealDispatchDelta(Delta(before, ReadMetalTiming(frontend))), where + " dispatch");
        CompareFrame(reference, actual, f, carried, quality);
        Require(CommittedStateMatches(metal.state(), actual), where + " committed state");
        Require(actual.state.fs_rate_limiter == 0 && actual.state.fs_overbitrate == expected[f],
                where + " wrong counter");
        // Frames 0 and 1 select the base and overrate tables. A stale
        // single slot can escape both the anchors below and CPU parity.
        if (f < 2) tables[f] = actual.tables;
        const bool held = expected[f] > 0;
        Require(actual.tables.quant[1] == (held ? pattern.held_y : pattern.base_y) &&
                actual.tables.quant[15] == (held ? pattern.held_chroma : pattern.base_chroma) &&
                actual.tables.quant[27] == actual.tables.quant[15] &&
                actual.tables.quant == tables[held ? 1 : 0].quant &&
                actual.tables.scale == tables[0].scale, where + " wrong table");
        std::cout << "HOLD profile=" << EncodingQualityName(quality) << " index=" << f
                  << " previous_bytes=" << carried << " bytes=" << actual.sample.size()
                  << " overbitrate=" << actual.state.fs_overbitrate
                  << " quant_y=" << actual.tables.quant[1] << " quant_chroma=" << actual.tables.quant[15]
                  << " retried=" << (f == 3 || f == 5) << '\n';
        carried = actual.sample.size();
    }
}

struct ProfileRecord {
    std::array<unsigned, 36> quant{};
    bool frame8_compared = false;
    bool frame17_compared = false;
    unsigned overbitrate_gt1_frames = 0;
    int max_overbitrate = 0;
    std::size_t max_packet_bytes = 0;
    std::vector<int> over_trace;
    std::vector<int> limiter_trace;
    unsigned wavelet_dispatches = 0;
};

void RunProfile(const char* pattern, bool noise, EncodingQuality quality, const EncoderDevice& metal_device, ProfileRecord& record,
                int width = kWidth, int height = kHeight, unsigned frames = kFrames) {
    const auto cpu_config = MakeConfig(quality, SessionBackend::CpuScalar, width, height);
    const auto metal_config = MakeConfig(quality, SessionBackend::Metal, width, height);
    EncoderSession cpu(cpu_config, EncoderDevice{});
    // Test-only qualification: the canonical production refusal stays binding.
    const auto capability = CheckEncoderCapability(metal_config, metal_device);
    const bool admitted = quality == EncodingQuality::FilmScan3;
    Require(capability.profile_admitted == admitted, "Metal profile admission changed during measurement");
    Require(admitted ? capability.allocation_permitted :
            (!capability.allocation_permitted &&
             capability.primary == CapabilityReason::ProfileNotQualifiedForBackend),
            "Metal measurement lost the typed production refusal");
    const FilmScan3Geometry geometry{width, height, 0};
    const auto metal_frontend = MetalFrontend(geometry);
    Require(metal_frontend && metal_frontend->Backend() == FrontendBackend::Metal,
            "measurement factory did not create a Metal frontend");
    FilmScan3Encoder metal(geometry, WaveletIsa::Scalar);
    FrontendAccess::Use(metal, metal_frontend);
    metal.SetSessionQuality(quality);
    metal.SetCoefficientHashing(true);
    std::cout << "MEASUREMENT_ONLY backend=metal profile=" << EncodingQualityName(quality)
              << " session_admitted=" << (admitted ? 1 : 0) << " fallback=none\n";
    Require(cpu.selection().effective.effective_backend == SessionBackend::CpuScalar &&
            cpu.wavelet_isa() == WaveletIsa::Scalar, "CPU session was not scalar");
    Require(cpu.config().quality == quality && metal.session_quality() == quality,
            "measurement dropped the requested profile");
    AlignedVector<std::uint8_t> input(static_cast<std::size_t>(cpu_config.input_bytes), 0xa5);
    std::size_t carried = 0;
    std::set<std::uint64_t> input_digests;
    FilmScan3Frame first_cpu;
    FilmScan3Frame first_metal;
    bool first_retained = false;
    bool token_mutant_detected = false;
    std::cout << "PROFILE pattern=" << pattern << " name=" << EncodingQualityName(quality)
              << " id=" << static_cast<int>(quality)
              << " geometry=" << width << 'x' << height
              << " frames=" << frames << "\n";
    for (unsigned frame = 0; frame < frames; ++frame) {
        Fill(input, cpu_config, frame, noise);
        Require(RecordFrameDigest(input_digests, ActiveRowDigest(input, cpu_config)),
                std::string(EncodingQualityName(quality)) + " repeated input frame was accepted on frame " +
                    std::to_string(frame));
        auto before = ReadMetalTiming(*metal_frontend);
        if (frame == frames / 2) {
            const auto saved = metal.state();
            bool invalid_refused = false;
            try { (void)metal.Encode(input.data(), input.size(), static_cast<std::size_t>(width) * 4 - 1); }
            catch (const std::invalid_argument&) { invalid_refused = true; }
            Require(invalid_refused && SameState(saved, metal.state()), "invalid input changed Metal state");
            Require(ReadMetalTiming(*metal_frontend).command_buffers == before.command_buffers,
                    "invalid input reached Metal");
            FailNextMetalCompletion(*metal_frontend);
            bool failed = false;
            try { (void)metal.Encode(input.data(), input.size(), metal_config.input_stride_bytes); }
            catch (const std::runtime_error&) { failed = true; }
            const auto completed = ReadMetalTiming(*metal_frontend);
            Require(failed && SameState(saved, metal.state()), "Metal completion failure changed state");
            Require(completed.command_buffers > before.command_buffers && completed.waits > before.waits,
                    "completion failure did not follow real Metal work");
            before = completed;
        }
        const auto cpu_frame = cpu.Encode(input.data(), input.size(), cpu_config.input_stride_bytes);
        const auto metal_frame = metal.Encode(input.data(), input.size(), metal_config.input_stride_bytes);
        const auto after = ReadMetalTiming(*metal_frontend);
        Require(RealDispatchDelta(Delta(before, after)),
                std::string(EncodingQualityName(quality)) + " did not execute real Metal work on frame " +
                    std::to_string(frame));
        const unsigned wavelet = after.wavelet_dispatches - before.wavelet_dispatches;
        record.wavelet_dispatches += wavelet;
        std::cout << "DISPATCH pattern=" << pattern << " frame=" << frame
                  << " color=" << after.color_dispatches - before.color_dispatches
                  << " wavelet=" << wavelet
                  << " command_buffers=" << after.command_buffers - before.command_buffers
                  << " waits=" << after.waits - before.waits << std::endl;
        CompareFrame(cpu_frame, metal_frame, frame, carried, quality);
        // Frozen quantize.c disables this limiter above HD. Check the rule
        // independently of parity, since both encoders share rate control.
        if (width > 1920 || height > 1080)
            Require(cpu_frame.state.fs_overbitrate == 0 && metal_frame.state.fs_overbitrate == 0,
                    "overbitrate limiter active above HD");
        Require(CommittedStateMatches(metal.state(), metal_frame),
                "post-frame Metal state differs from returned frame");
        if (frame == 0) {
            first_cpu = cpu_frame;
            first_metal = metal_frame;
            first_retained = true;
        }
        if (metal_frame.state.fs_overbitrate > 0) {
            auto mutant = metal_frame;
            mutant.state.fs_overbitrate = 0;
            bool rejected = false;
            try { CompareFrame(cpu_frame, mutant, frame, carried, quality); }
            catch (const std::runtime_error&) { rejected = true; }
            Require(rejected, "reset-overbitrate mutant escaped frame comparison");
            token_mutant_detected = true;
        }
        carried = cpu_frame.sample.size();
        if (frame == 0) record.quant = cpu_frame.tables.quant;
        record.over_trace.push_back(cpu_frame.state.fs_overbitrate);
        record.limiter_trace.push_back(cpu_frame.state.fs_rate_limiter);
        if (cpu_frame.state.fs_overbitrate > record.max_overbitrate)
            record.max_overbitrate = cpu_frame.state.fs_overbitrate;
        if (cpu_frame.sample.size() > record.max_packet_bytes)
            record.max_packet_bytes = cpu_frame.sample.size();
        if (frame == 8) record.frame8_compared = true;
        if (frame == 17) record.frame17_compared = true;
        const bool over_gt1 = cpu_frame.state.fs_overbitrate > 1;
        if (over_gt1) ++record.overbitrate_gt1_frames;
        std::cout << "FRAME pattern=" << pattern << " profile=" << EncodingQualityName(quality)
                  << " index=" << frame
                  << " geometry=" << width << 'x' << height
                  << " packet_bytes=" << cpu_frame.sample.size()
                  << " limiter=" << cpu_frame.state.fs_rate_limiter
                  << " overbitrate=" << cpu_frame.state.fs_overbitrate
                  << " previous_sample_bytes=" << cpu_frame.state.previous_sample_bytes
                  << " stamp=" << HeaderQualityStamp(cpu_frame.sample)
                  << " metal_wavelet_dispatches=" << wavelet
                  << " packet_equal=1 quant_equal=1 scale_equal=1 limiter_equal=1"
                  << " overbitrate_equal=1 index_equal=1 hash_equal=1 equal=cpu_metal\n"
                  << "QUANT pattern=" << pattern << " profile=" << EncodingQualityName(quality) << " index=" << frame
                  << " geometry=" << width << 'x' << height
                  << " values=" << Join(cpu_frame.tables.quant) << '\n'
                  << "SCALE pattern=" << pattern << " profile=" << EncodingQualityName(quality) << " index=" << frame
                  << " geometry=" << width << 'x' << height
                  << " values=" << Join(cpu_frame.tables.scale) << '\n'
                  << "HASHES pattern=" << pattern << " profile=" << EncodingQualityName(quality) << " index=" << frame
                  << " geometry=" << width << 'x' << height
                  << " count=30 values=" << JoinHashes(cpu_frame.coefficient_fnv64) << '\n';
        if (frame == 8 || frame == 17 || over_gt1) {
            std::cout << "CHECKED pattern=" << pattern << " profile=" << EncodingQualityName(quality)
                      << " index=" << frame
                      << " geometry=" << width << 'x' << height
                      << " packet_bytes=" << cpu_frame.sample.size()
                      << " limiter=" << cpu_frame.state.fs_rate_limiter
                      << " overbitrate=" << cpu_frame.state.fs_overbitrate
                      << " metal_wavelet_dispatches=" << wavelet
                      << " fields=packet,quant36,scale36,limiter,overbitrate,index,hash30"
                      << " equal=cpu_metal\n";
        }
    }
    Require(input_digests.size() == frames, "active-row input digests were not distinct");
    // Targeted negative control: a repeated-frame fixture (same active rows,
    // regardless of the writer's changing tag/UFRM/timecode) must be rejected.
    {
        std::set<std::uint64_t> control = input_digests;
        bool duplicate_rejected = false;
        try {
            Require(RecordFrameDigest(control, ActiveRowDigest(input, cpu_config)), "repeated input accepted");
        } catch (const std::runtime_error&) {
            duplicate_rejected = true;
        }
        Require(duplicate_rejected, "repeated-frame fixture mutation escaped the digest check");
    }
    if (record.max_overbitrate > 0) Require(token_mutant_detected, "missing nonzero token mutation control");
    if (noise && width == kWidth && height == kHeight && UsesOverbitrateCounter(quality)) {
        Require(record.over_trace.at(8) > 1 && record.over_trace.at(17) > 1,
                std::string(EncodingQualityName(quality)) + " noise at " + std::to_string(width) +
                "x" + std::to_string(height) + " missed overbitrate > 1 at frame 8 or 17");
        // Change from high-entropy packets to a deterministic flat field. The
        // already-entered overrate state must remain selected during decay and
        // eventually leave; compare each real Metal frame against scalar.
        bool decayed = false, left = false;
        int previous_over = metal.state().fs_overbitrate;
        for (unsigned step = 0; step < 32; ++step) {
            std::fill(input.begin(), input.end(), std::uint8_t{0});
            const auto tail_before = ReadMetalTiming(*metal_frontend);
            const auto tail_cpu = cpu.Encode(input.data(), input.size(), cpu_config.input_stride_bytes);
            const auto tail_metal = metal.Encode(input.data(), input.size(), metal_config.input_stride_bytes);
            const auto tail_after = ReadMetalTiming(*metal_frontend);
            Require(RealDispatchDelta(Delta(tail_before, tail_after)), "tail frame did not execute Metal work");
            Require(CommittedStateMatches(metal.state(), tail_metal),
                    "tail committed state differs from returned frame");
            CompareFrame(tail_cpu, tail_metal, frames + step, carried, quality);
            const int current_over = tail_metal.state.fs_overbitrate;
            std::cout << "TAIL pattern=" << pattern << " profile=" << EncodingQualityName(quality)
                      << " geometry=" << width << 'x' << height << " index=" << (frames + step)
                      << " color=1 wavelet=27 command_buffers=1 waits=1 committed=1"
                      << " overbitrate=" << current_over << "\n";
            decayed = decayed || (current_over > 0 && current_over < previous_over);
            previous_over = current_over;
            carried = tail_cpu.sample.size();
            if (current_over == 0) { left = true; break; }
        }
        Require(decayed && left, "real Metal overbitrate state failed to decay and leave");
        std::cout << "COUNTER_TRANSITION profile=" << EncodingQualityName(quality)
                  << " geometry=" << width << 'x' << height
                  << " entered=1 decayed=1 left=1 cpu_metal_equal=1\n";
        CheckHold(cpu, metal, *metal_frontend, input);
    }
    cpu.Reset(); metal.Reset();
    Require(SameState(metal.state(), FilmScan3State{}), "Reset did not clear complete Metal state");
    Require(first_retained, std::string(EncodingQualityName(quality)) + " did not retain the first frame");
    Fill(input, cpu_config, 0, noise);
    const auto reset_before = ReadMetalTiming(*metal_frontend);
    const auto reset_cpu = cpu.Encode(input.data(), input.size(), cpu_config.input_stride_bytes);
    const auto reset_metal = metal.Encode(input.data(), input.size(), metal_config.input_stride_bytes);
    const auto reset_after = ReadMetalTiming(*metal_frontend);
    Require(RealDispatchDelta(Delta(reset_before, reset_after)), "reset replay did not execute Metal work");
    Require(CommittedStateMatches(metal.state(), reset_metal),
            "reset committed state differs from returned frame");
    CompareFrame(reset_cpu, reset_metal, 0, 0, quality);
    Require(reset_cpu.sample == first_cpu.sample && reset_metal.sample == first_metal.sample &&
            SameState(reset_cpu.state, first_cpu.state) && SameState(reset_metal.state, first_metal.state),
            "reset replay differs from the retained first frame");
    std::cout << "RESET pattern=" << pattern << " profile=" << EncodingQualityName(quality)
              << " geometry=" << width << 'x' << height
              << " color=1 wavelet=27 command_buffers=1 waits=1 committed=1"
              << " first_frame_equal=1 cpu_metal_equal=1\n";
    // Targeted negative control: a missing dispatch delta or a missing
    // committed-state update must be rejected by the same checks.
    Require(!RealDispatchDelta(Delta(reset_before, reset_before)), "missing dispatch delta was accepted");
    auto bad_committed = metal.state();
    bad_committed.previous_sample_bytes += 1;
    Require(!CommittedStateMatches(bad_committed, reset_metal), "missing committed state was accepted");
    cpu.Reset(); metal.Reset();
    metal.SetCoefficientHashing(false);
    const auto hash_before = ReadMetalTiming(*metal_frontend);
    const auto hash_cpu = cpu.Encode(input.data(), input.size(), cpu_config.input_stride_bytes);
    const auto hash_metal = metal.Encode(input.data(), input.size(), metal_config.input_stride_bytes);
    const auto hash_after = ReadMetalTiming(*metal_frontend);
    Require(RealDispatchDelta(Delta(hash_before, hash_after)), "hash-off replay did not execute Metal work");
    Require(CommittedStateMatches(metal.state(), hash_metal),
            "hash-off committed state differs from returned frame");
    Require(hash_cpu.sample == hash_metal.sample && hash_cpu.tables.quant == hash_metal.tables.quant &&
            hash_cpu.tables.scale == hash_metal.tables.scale && SameState(hash_cpu.state, hash_metal.state),
            "disabling diagnostic hashing changed packet, tables or state");
    Require(hash_cpu.coefficient_hash == FilmScan3CoefficientHash::Full &&
            hash_metal.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff,
            "diagnostic-off policy was not preserved");
    Require(hash_cpu.sample == reset_cpu.sample && hash_metal.sample == reset_metal.sample,
            "hash-off did not keep the same input packet as the reset replay");
    std::cout << "HASH_OFF pattern=" << pattern << " profile=" << EncodingQualityName(quality)
              << " geometry=" << width << 'x' << height
              << " color=1 wavelet=27 command_buffers=1 waits=1 committed=1"
              << " packet_equal=1 tables_equal=1 state_equal=1"
              << " hash_full_vs_diagnostic_off=1\n";
    Require(record.over_trace.size() == frames, std::string(EncodingQualityName(quality)) + " frame count differs");
    if (frames > 8) Require(record.frame8_compared, std::string(EncodingQualityName(quality)) + " frame 8 was not compared");
    if (frames > 17) Require(record.frame17_compared, std::string(EncodingQualityName(quality)) + " frame 17 was not compared");
    std::cout << "PARITY pattern=" << pattern << " profile=" << EncodingQualityName(quality)
              << " geometry=" << width << 'x' << height
              << " cpu_metal_frames=" << frames
              << " status=match fields=packet,quant36,scale36,limiter,overbitrate,overrate_quant,index,hash30"
              << " frame8=" << (record.frame8_compared ? "compared" : "not_run")
              << " frame17=" << (record.frame17_compared ? "compared" : "not_run")
              << " overbitrate_gt1_frames=" << record.overbitrate_gt1_frames
              << " max_overbitrate=" << record.max_overbitrate
              << " metal_wavelet_dispatches=" << record.wavelet_dispatches
              << " over_trace=" << JoinInts(record.over_trace)
              << " limiter_trace=" << JoinInts(record.limiter_trace) << '\n';
}
void RunOrderedProfiles(const std::array<EncodingQuality,6>& profiles, const EncoderDevice& device,
                        int width, int height) {
    std::cout << "PROFILE_MATRIX backend=metal geometry=" << width << 'x' << height
              << " frames=" << kFrames << " indices=0..19\n";
    std::set<std::array<unsigned,36>> distinct;
    unsigned wavelet_dispatches = 0;
    unsigned ordered_frames = 0;
    for (const auto quality : profiles) {
        ProfileRecord gradient, noise;
        RunProfile("gradient", false, quality, device, gradient, width, height);
        RunProfile("noise", true, quality, device, noise, width, height);
        distinct.insert(noise.quant);
        ordered_frames += static_cast<unsigned>(gradient.over_trace.size() + noise.over_trace.size());
        wavelet_dispatches += gradient.wavelet_dispatches + noise.wavelet_dispatches;
        std::cout << "COVERAGE profile=" << EncodingQualityName(quality)
                  << " geometry=" << width << 'x' << height
                  << " frames=" << kFrames
                  << " frame8=" << (noise.frame8_compared ? "compared" : "missing")
                  << " frame17=" << (noise.frame17_compared ? "compared" : "missing")
                  << " overbitrate8=" << noise.over_trace.at(8)
                  << " overbitrate17=" << noise.over_trace.at(17)
                  << " overbitrate_gt1_frames=" << noise.overbitrate_gt1_frames
                  << " max_overbitrate=" << noise.max_overbitrate
                  << " max_noise_packet_bytes=" << noise.max_packet_bytes << '\n';
    }
    Require(distinct.size() == profiles.size(), "six profiles did not produce six distinct quant tables");
    Require(ordered_frames == 2 * profiles.size() * kFrames && wavelet_dispatches == 27 * ordered_frames,
            "incomplete ordered Metal workload");
    // Exclude the injected failure, decay, reset and diagnostic-off replays.
    std::cout << "GPU_EXECUTION backend=metal scope=ordered_frames_only geometry=" << width << 'x' << height
              << " wavelet_dispatches=" << wavelet_dispatches << " frames_executed=" << ordered_frames << '\n';
    std::cout << "DISCRIMINATOR distinct_frame0_quant_tables=" << distinct.size()
              << " backend=metal frame_index=0 geometry=" << width << 'x' << height << '\n';
}
}  // namespace

int main() try {
#if !defined(__APPLE__)
    std::cout << "SKIP encoder_metal_profile_matrix"
              << " reason=host_is_not_darwin"
              << " metal_sdk_unavailable"
              << " frames_requested=" << kFrames
              << " indices=0..19"
              << " not_executed=1"
              << " counted_as_pass=no\n";
    return 77;
#endif
    const std::array<EncodingQuality,6> profiles = {
        EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
        EncodingQuality::FilmScan1, EncodingQuality::FilmScan2, EncodingQuality::FilmScan3};
    for (const auto quality : profiles) {
        const auto capability = CheckEncoderCapability(MakeConfig(quality, SessionBackend::CpuScalar), EncoderDevice{});
        Require(capability.profile_admitted && capability.allocation_permitted,
                "CPU scalar dropped a regular profile");
    }
    for (const auto invalid : {0, 7}) {
        const auto capability = CheckEncoderCapability(
            MakeConfig(static_cast<EncodingQuality>(invalid), SessionBackend::Metal), EncoderDevice{});
        Require(capability.primary == CapabilityReason::FormatMathematicallyInvalid &&
                !capability.allocation_permitted, "Metal admitted an invalid profile enum");
    }
    const auto device = ProbeMetalEncoderDevice();
    Require(device.metal_available && device.metal_max_buffer_length_bytes != 0 &&
            device.metal_recommended_working_set_bytes != 0,
            "real Metal device facts unavailable");
    // Small geometry coverage precedes the two 20-frame gates.
    // Do not require high bitrate hysteresis on these intentionally tiny frames.
    for (const auto size : {std::pair<int,int>{128,24}, {256,256}}) {
        for (const auto quality : profiles) {
            ProfileRecord gradient, noise;
            RunProfile("small-gradient", false, quality, device, gradient, size.first, size.second, 4);
            RunProfile("small-noise", true, quality, device, noise, size.first, size.second, 4);
        }
    }
    RunOrderedProfiles(profiles, device, kWidth, kHeight);
    RunOrderedProfiles(profiles, device, 3840, 2160);
    std::cout << "SDK_COMPARE status=not_compared"
              << " reason=sdk_free_standalone_encoder_is_linked_original_sdk_is_not"
              << " and_no_source_bound_original_sdk_packet_fixture_is_compiled_in"
              << " counted_as_pass=no\n";
    std::cout << "PASS metal profile matrix 6/6 cpu-vs-metal frames=" << kFrames
              << " geometries=1920x1080,3840x2160 sdk=not_compared\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
}
