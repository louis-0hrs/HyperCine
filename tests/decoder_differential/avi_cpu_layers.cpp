// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Manual #381 layer diagnostic. Use the paired driver and the pinned
// 24-picture records from check_avi_p10.py only. No public decode path.
#include "decode_cpu.h"
#include "standalone_codebook.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {
namespace hc = HyperCine;
using Bytes = hypercine::standalone::AlignedVector<uint8_t>;
using Bands = std::vector<hc::GpuEntropyBandDescriptor>;
using Record = std::array<uint32_t, 30 * 6>;

void Check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// Compare all four stops with the test-only reader used by the Full
// observation. This path shares the codebook but uses its own VLC walk,
// double-precision floor arithmetic and separate descriptor inventory.
namespace arithmetic {
namespace table = hypercine::standalone::detail;
void Require(bool ok, const char* message) { Check(ok, message); }

// Minimal storage for the existing test arithmetic. Every plane here has
// width divisible by eight and a tight, 16-byte aligned row pitch.
namespace hc {
struct Plane {
    int width, height, stride;
    hypercine::standalone::AlignedVector<int16_t> pixels;
    Plane(int w, int h) : width(w), height(h), stride(w), pixels(size_t(w) * h) {}
};
}

struct GpuEntropyBandDescriptor {
    int subband, width, height, quantization;
    size_t payload_offset, payload_bytes;
};

#include "avi_p10_inverse.inc"

uint32_t Compare(const Bytes& p, const Record& rows,
                 const std::array<HyperCine::CpuDecodedFrame, 4>& frames) {
    constexpr int divisor[] = {1, 4, 4, 16};
    constexpr int plane[] = {0, 2, 1}; // Wire order Y, Cr, Cb to public Y, Cb, Cr.
    size_t nonzero = 0;
    for (int c = 0; c < 3; ++c) {
        auto read = [&](int s, int w, int h) {
            const uint32_t* row = rows.data() + 6 * (10 * c + s);
            const GpuEntropyBandDescriptor d{int(row[0]), int(row[1]), int(row[2]),
                                             int(row[3]), row[4], row[5]};
            return ReadBand(p, d, w, h, s, nonzero);
        };
        auto coarse = read(0, c ? 120 : 240, 135);
        auto compare = [&](int stop) {
            const auto& dst = frames[stop].planes[plane[c]];
            Check(coarse.width == dst.width && coarse.height == dst.height &&
                  coarse.pixels.size() == dst.samples.size(), "test inverse geometry");
            for (size_t i = 0; i < coarse.pixels.size(); ++i) {
                const int code = std::clamp(int(coarse.pixels[i]) / divisor[stop], 0, 1023);
                Check(dst.samples[i] == code, "test inverse sample");
            }
        };
        compare(3);
        for (int level = 2; level >= 0; --level) {
            auto detail = [&](int band) {
                return read(3 * (2 - level) + band, coarse.width, coarse.height);
            };
            const auto low = Expand(coarse, detail(2), false, false);
            const auto high = Expand(detail(1), detail(3), false, false);
            coarse = Expand(low, high, true, level == 1);
            compare(level);
        }
    }
    Check(nonzero <= 1920u * 1080 * 2, "nonzero count");
    return uint32_t(nonzero);
}
} // namespace arithmetic

void Read(std::istream& stream, void* data, size_t bytes) {
    Check(bool(stream.read(static_cast<char*>(data), std::streamsize(bytes))), "short read");
}

void Write(const void* data, size_t bytes) {
    Check(bool(std::cout.write(static_cast<const char*>(data), std::streamsize(bytes))), "short write");
}

void CheckBands(const Bands& bands, const Record& reference, int offset, size_t bytes) {
    Check(bands.size() == 30, "band count");
    size_t end = 0;
    for (size_t i = 0; i < bands.size(); ++i) {
        const auto& d = bands[i];
        const int c = int(i / 10), s = int(i % 10);
        const int level = s <= 3 ? 2 : s <= 6 ? 1 : 0;
        const int divisor = 2 << level;
        const int w = (c ? 960 : 1920) / divisor, h = 1080 / divisor;
        Check(d.channel == c && d.subband == s && d.level == level &&
              d.band == (s ? (s - 1) % 3 + 1 : 0) && d.precision == 10 &&
              d.width == w && d.height == h && d.pitch_samples == size_t(w) &&
              d.pitch_bytes == 2 * size_t(w) && d.coefficient_count == size_t(w) * h,
              "band geometry");
        Check(!d.difference_coding && !d.has_peaks && d.quantization > 0 && d.quantization <= 160 &&
              d.prescale == (level == 1 ? 2 : 0) && d.payload_offset >= end &&
              d.payload_offset < bytes && d.payload_bytes && d.payload_bytes <= bytes - d.payload_offset &&
              d.safe_upper_bound >= d.payload_bytes && d.safe_upper_bound <= bytes - d.payload_offset,
              "band extent or coding");
        if (s == 0) {
            Check(d.method == hc::BandEncodingMethod::LowPass16S && d.quantization == 1 &&
                  d.channel_offset == offset && d.payload_bytes == 2 * d.coefficient_count,
                  "lowpass");
        } else {
            Check(d.method == hc::BandEncodingMethod::RunLengthVLC && d.codebook_id == 1 &&
                  d.companding == hc::CompandingPolicy::Cubic && !d.initial_fsm_state &&
                  !d.channel_offset && d.payload_bytes % 4 == 0, "detail");
        }
        const uint32_t* row = reference.data() + 6 * i;
        Check(row[0] == uint32_t(s) && row[1] == uint32_t(w) && row[2] == uint32_t(h) &&
              row[3] == uint32_t(d.quantization) && row[4] == d.payload_offset &&
              row[5] == d.payload_bytes, "independent descriptor");
        end = d.payload_offset + d.payload_bytes;
    }
}

Bands Parse(const Bytes& p, const Record& reference, int offset) {
    Bands bands;
    hc::DecodeError status = hc::DecodeError::InvalidSample;
    Check(hc::ParseCineFormSampleValidated(p.data(), p.size(), offset, bands, nullptr, &status) &&
          status == hc::DecodeError::None, "descriptor parser");
    CheckBands(bands, reference, offset, p.size());
    return bands;
}

using Resolution = hc::DecodeResolution;

void Observe(const Bytes& p, const Record& reference) {
    // The production parser still refuses the unmodified packets. Revisit
    // this observation if that profile changes. Never retry through the API.
    Bands strict;
    hc::DecodeError status = hc::DecodeError::None;
    Check(!hc::ParseCineFormCpuHostSample(p.data(), p.size(), strict, &status) &&
          status == hc::DecodeError::InvalidSample && strict.empty(), "review CPU profile");

    // Offset 24 describes BGRA. It must not be used for native p10.
    const auto bgra = Parse(p, reference, 24);
    const auto native = Parse(p, reference, 4);
    hc::CpuDecodedFrame unused;
    hc::CpuDecodeTrace negative{};
    Check(!hc::ReconstructCpuHostFrame(p.data(), p.size(), bgra, Resolution::Full, unused, &negative) &&
          negative.entropy == std::array<unsigned, 3>{} &&
          negative.inverse == std::array<unsigned, 3>{}, "wrong offset accepted");

    constexpr Resolution res[] = {Resolution::Full, Resolution::Half, Resolution::Quarter, Resolution::Eighth};
    constexpr unsigned entropy[] = {1023, 127, 15, 1};
    constexpr unsigned inverse[] = {7, 6, 4, 0};
    std::array<hc::CpuDecodedFrame, 4> frames;
    for (size_t k = 0; k < frames.size(); ++k) {
        auto& frame = frames[k];
        hc::CpuDecodeTrace trace{};
        Check(hc::ReconstructCpuHostFrame(p.data(), p.size(), native, res[k], frame, &trace),
              "internal reconstruction");
        for (size_t c = 0; c < 3; ++c) {
            Check(trace.entropy[c] == entropy[k] && trace.inverse[c] == inverse[k], "trace masks");
            const auto& plane = frame.planes[c];
            Check(plane.width == ((c ? 960 : 1920) >> k) && plane.height == (1080 >> k) &&
                  plane.stride == size_t(plane.width) && plane.samples.size() == plane.stride * plane.height &&
                  (reinterpret_cast<uintptr_t>(plane.samples.data()) & 15u) == 0 &&
                  std::all_of(plane.samples.begin(), plane.samples.end(), [](uint16_t x) { return x < 1024; }),
                  "active p10 plane");
        }
    }
    const auto nonzero = arithmetic::Compare(p, reference, frames);
    // Echo the exact record used, the test detail count and four tight
    // Y, Cb, Cr images. Only run through the bounded private driver.
    const auto size = uint32_t(p.size());
    Write(&size, sizeof(size));
    Write(p.data(), p.size());
    Write(reference.data(), sizeof(reference));
    Write(&nonzero, sizeof(nonzero));
    for (const auto& frame : frames)
        for (const auto& plane : frame.planes)
            Write(plane.samples.data(), plane.samples.size() * sizeof(uint16_t));
}
} // namespace

int main(int argc, char** argv) try {
    Check(argc == 3, "use the AVI reconstruction driver");
    const uint16_t one = 1;
    Check(*reinterpret_cast<const unsigned char*>(&one) == 1, "little endian required");
#ifdef _WIN32
    Check(_setmode(_fileno(stdout), _O_BINARY) != -1, "binary output");
#endif
    static_assert(sizeof(Record) == 720);
    std::ifstream input(argv[1], std::ios::binary | std::ios::ate);
    Check(input && input.tellg() == std::streampos(6881780), "record extent");
    input.seekg(0);
    Bytes packet;
    Record reference{};
    for (int i = 0; i < 24; ++i) {
        uint32_t n = 0;
        Read(input, &n, sizeof(n));
        Check(n >= 784 && n <= 703168 && n % 4 == 0, "packet size");
        if (std::to_string(i) != argv[2]) {
            input.seekg(std::streamoff(n + sizeof(Record)), std::ios::cur);
            continue;
        }
        packet.resize(n);
        Read(input, packet.data(), n);
        Read(input, reference.data(), sizeof(reference));
        break;
    }
    Check(!packet.empty(), "picture index");
    auto field = [&](size_t i, int tag, int value) {
        return packet[i] * 256 + packet[i + 1] == int(uint16_t(tag)) &&
               packet[i + 2] * 256 + packet[i + 3] == value;
    };
    Check(field(32, 71, 120) && field(96, -93, 0) && field(780, 68, 1), "profile fields");
    Observe(packet, reference);
    return std::cout.flush() ? 0 : 1;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
