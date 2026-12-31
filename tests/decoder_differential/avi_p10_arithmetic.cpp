// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Manual #381 comparison for the pinned 24-picture AVI. Link no decoder.
// check_avi_p10.py prepares the descriptors and the exact test-side inverse.
#include "hypercine/standalone.h"
#include "standalone_codebook.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <unordered_map>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {
namespace table = hypercine::standalone::detail;
using hypercine::standalone::AlignedVector;
using Bytes = AlignedVector<uint8_t>;

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// Minimal storage for the existing test arithmetic. Every plane here has
// width divisible by eight and a tight, 16-byte aligned row pitch.
namespace hc {
struct Plane {
    int width, height, stride;
    AlignedVector<int16_t> pixels;
    Plane(int w, int h) : width(w), height(h), stride(w), pixels(size_t(w) * h) {}
};
}

struct GpuEntropyBandDescriptor {
    int subband, width, height, quantization;
    size_t payload_offset, payload_bytes;
};

#include "avi_p10_inverse.inc"

int Word(std::istream& in) {
    uint32_t v = 0;
    Require(bool(in.read(reinterpret_cast<char*>(&v), 4)) && v <= 703168, "invalid field");
    return int(v);
}

void End(std::istream& in) {
    Require(in.peek() == std::char_traits<char>::eof() && !in.bad(), "trailing data");
}

using Bands = std::array<GpuEntropyBandDescriptor, 30>;

hc::Plane Reconstruct(const Bytes& packet, const Bands& bands, int c, size_t& nonzero) {
    const int w = c ? 960 : 1920;
    auto coarse = ReadBand(packet, bands[10 * c], w / 8, 135, 0, nonzero);
    for (int level = 2; level >= 0; --level) {
        auto detail = [&](int band) {
            const int s = band + 3 * (2 - level);
            return ReadBand(packet, bands[10 * c + s], coarse.width, coarse.height, s, nonzero);
        };
        const auto low = Expand(coarse, detail(2), false, false);
        const auto high = Expand(detail(1), detail(3), false, false);
        coarse = Expand(low, high, true, level == 1);
    }
    Require(coarse.width == w && coarse.height == 1080 && coarse.stride == w, "geometry");
    return coarse;
}

size_t Compare(std::istream& in, const hc::Plane& plane, int frame, const char* name) {
    AlignedVector<uint16_t> actual(plane.pixels.size());
    Require(bool(in.read(reinterpret_cast<char*>(actual.data()), std::streamsize(2 * actual.size()))),
            "short picture");
    for (size_t i = 0; i < actual.size(); ++i) {
        const int expected = std::clamp(int(plane.pixels[i]), 0, 1023);
        if (expected == actual[i]) continue;
        std::cerr << "frame=" << frame << " plane=" << name << " x=" << i % plane.width
                  << " y=" << i / plane.width << " expected=" << expected << " actual=" << actual[i] << '\n';
        throw std::runtime_error("p10 mismatch");
    }
    return actual.size();
}
} // namespace

int main(int argc, char** argv) try {
    Require(argc == 3, "expected records and picture directory");
    const uint16_t one = 1;
    Require(*reinterpret_cast<const unsigned char*>(&one) == 1, "little-endian host required");
#ifdef _WIN32
    Require(_setmode(_fileno(stdout), _O_BINARY) != -1, "binary output");
#endif
    std::ifstream input(argv[1], std::ios::binary);
    size_t nonzero = 0, total = 0;
    for (int frame = 0; frame < 24; ++frame) {
        const int n = Word(input);
        Require(n >= 36 && n % 4 == 0, "packet size");
        Bytes packet(n);
        Require(bool(input.read(reinterpret_cast<char*>(packet.data()), n)), "packet");
        Require(packet[32] == 0 && packet[33] == 71 && packet[34] == 0 && packet[35] == 120,
                "unexpected input format");
        Bands bands{};
        for (auto& d : bands) {
            d.subband = Word(input);
            d.width = Word(input);
            d.height = Word(input);
            d.quantization = Word(input);
            d.payload_offset = Word(input);
            d.payload_bytes = Word(input);
        }
        char name[32];
        std::snprintf(name, sizeof(name), "frame_%04d.p10", frame);
        std::ifstream picture(std::filesystem::path(argv[2]) / name, std::ios::binary);
        // Packet channel order is Y, Cr, Cb. The planar file is Y, Cb, Cr.
        constexpr const char* labels[] = {"Y", "Cr", "Cb"};
        for (int c : {0, 2, 1})
            total += Compare(picture, Reconstruct(packet, bands, c, nonzero), frame, labels[c]);
        End(picture);
    }
    End(input);
    Require(total == 99532800 && nonzero == 3523451, "incomplete comparison");
    std::cout << "active=" << total << " nonzero=" << nonzero << '\n';
    return std::cout.flush() ? 0 : 1;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
