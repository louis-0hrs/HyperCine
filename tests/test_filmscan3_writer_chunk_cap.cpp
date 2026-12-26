// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #48 S3: the enclosing sample chunk of the *actual* FilmScan3 writer.
//
// Two different ceilings can stop a frame: the writer's geometric capacity
// `8*pixels+16384` and the wire sample-chunk count, which is 24-bit in
// four-byte units (`(2^24-1)*4 = 67,108,860` bytes). Which of them binds an
// admitted frame was previously worked out only against a model of the tag,
// not against bytes the encoder emits. This program encodes real synthetic
// frames, locates the emitted `0x2200` sample chunk by its own size
// arithmetic, and pins the relation between measured payloads, the geometric
// capacity and the wire cap.
//
// Scope: admitted FilmScan3 geometries only. 12K/17K, real GoPro bitstreams,
// SDK/FFmpeg parser behaviour and GPU backends are NOT measured here, and a
// green result is not a 17K feasibility or conformance PASS.

#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"

#include <cstdint>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {

using hypercine::standalone::FilmScan3Encoder;
using hypercine::standalone::FilmScan3Frame;
using hypercine::standalone::FilmScan3Geometry;
using hypercine::standalone::FilmScan3SampleCapacity;
using hypercine::standalone::kMaxPlaneElements;

// Wire sample chunk key and its 24-bit word count.
constexpr std::uint32_t kSampleChunkKey = 0x2200;
constexpr std::uint32_t kWireWordLimit = 0xFFFFFF;
constexpr std::uint64_t kWireContentLimit = std::uint64_t{kWireWordLimit} * 4;

int checks = 0;
int failures = 0;

void Check(bool ok, const std::string& what) {
    ++checks;
    if (!ok) {
        ++failures;
        std::printf("FAIL %s\n", what.c_str());
    }
}

// The writer's geometric capacity is the production helper; the crossover
// below is derived from its 8-bytes-per-pixel formula and stays a literal so
// a change to that formula breaks the crossover assertion.

// Smallest pixel count whose geometric capacity exceeds the wire cap:
// 8*p+16384 > (2^24-1)*4  =>  p > 8,386,559.5.
constexpr std::uint64_t kCapacityCrossoverPixels = 8386560;

// Decode one patched size tag the way the wire format defines it: the 16-bit
// tag holds the two's complement of the key with the high word-count byte in
// its low eight bits. Returns bytes of content, or 0 when the tag is not this
// key with a consistent count.
std::uint64_t DecodeSizeTag(std::uint32_t tag, std::uint32_t low, std::uint32_t key) {
    const std::uint32_t decoded = static_cast<std::uint32_t>(0u - tag) & 0xFFFFu;
    const std::uint32_t words = (low & 0xFFFFu) | ((decoded & 0xFFu) << 16);
    if ((decoded & 0xFF00u) != (key & 0xFF00u)) return 0;
    return std::uint64_t{words} * 4;
}

// Locate the one enclosing sample chunk. Every four-byte-aligned offset is
// tried, so the result does not depend on knowing the header length, and the
// count must describe exactly the bytes that follow the tag.
bool LocateSampleChunk(const std::vector<std::uint8_t>& sample,
                       std::size_t& at, std::uint64_t& content) {
    std::size_t matches = 0;
    for (std::size_t offset = 0; offset + 8 <= sample.size(); offset += 4) {
        const auto tag = (std::uint32_t{sample[offset]} << 8) | sample[offset + 1];
        const auto low = (std::uint32_t{sample[offset + 2]} << 8) | sample[offset + 3];
        const std::uint64_t bytes = DecodeSizeTag(tag, low, kSampleChunkKey);
        if (bytes == 0 || sample.size() - offset - 4 != bytes) continue;
        ++matches;
        at = offset;
        content = bytes;
    }
    return matches == 1;
}

// Deterministic xorshift32: no random_device, no clock, no platform entropy.
struct Noise {
    std::uint32_t state;
    explicit Noise(std::uint32_t seed) : state(seed) {}
    std::uint32_t Next() {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        return state;
    }
};

enum class Pattern { Flat, Ramp, Noise };

const char* PatternName(Pattern pattern) {
    switch (pattern) {
    case Pattern::Flat: return "flat";
    case Pattern::Ramp: return "ramp";
    case Pattern::Noise: return "noise";
    }
    return "?";
}

void Fill(std::vector<std::uint8_t>& bgra, int width, int height, Pattern pattern) {
    if (pattern == Pattern::Flat) {
        for (std::size_t i = 0; i < bgra.size(); ++i) bgra[i] = 0x80;
        return;
    }
    Noise noise(0x1337BEEFu);
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            std::uint8_t* p = &bgra[(static_cast<std::size_t>(y) * width + x) * 4];
            if (pattern == Pattern::Ramp) {
                // Near-boundary ramp: a flat field is the easy case, a full
                // range ramp still has long runs for the entropy stage.
                const auto value = static_cast<std::uint8_t>(
                    (static_cast<long long>(x) * 255) / (width - 1));
                p[0] = value;
                p[1] = static_cast<std::uint8_t>(255 - value);
                p[2] = value;
            } else {
                const std::uint32_t v = noise.Next();
                p[0] = static_cast<std::uint8_t>(v);
                p[1] = static_cast<std::uint8_t>(v >> 8);
                p[2] = static_cast<std::uint8_t>(v >> 16);
            }
            p[3] = 0xFF;
        }
    }
}

struct Measurement {
    std::vector<std::uint8_t> sample;
    std::uint64_t content = 0;
    bool located = false;
};

Measurement Encode(int width, int height, Pattern pattern) {
    const std::size_t stride = static_cast<std::size_t>(width) * 4;
    std::vector<std::uint8_t> bgra(stride * static_cast<std::size_t>(height));
    Fill(bgra, width, height, pattern);
    Check(reinterpret_cast<std::uintptr_t>(bgra.data()) % 16 == 0, "aligned BGRA storage");
    FilmScan3Encoder encoder(FilmScan3Geometry{width, height, 0});
    FilmScan3Frame frame = encoder.Encode(bgra.data(), bgra.size(), stride);
    Measurement result;
    std::size_t at = 0;
    result.located = LocateSampleChunk(frame.sample, at, result.content);
    result.sample = std::move(frame.sample);
    return result;
}

} // namespace

int main() {
    // The tag arithmetic this program relies on has one documented example.
    // A silent change here must fail rather than quietly re-label the payload.
    Check(DecodeSizeTag(0xDD01u, 0xFFFFu, kSampleChunkKey) == kWireContentLimit,
          "documented tag example decodes to the wire cap");
    // Negative controls: the decoder is not a reader that accepts anything.
    Check(DecodeSizeTag(0xDD01u, 0xFFFEu, kSampleChunkKey) == kWireContentLimit - 4,
          "one word less decodes one four-byte unit less");
    Check(DecodeSizeTag(0xDD01u, 0xFFFFu, 0x2300u) == 0, "wrong key rejected");

    // The geometric capacity, not the wire cap, is the smaller ceiling for
    // every admitted frame: the crossover is above the pixel budget.
    Check(FilmScan3SampleCapacity(kCapacityCrossoverPixels - 1) <= kWireContentLimit,
          "capacity at crossover-1 fits the wire cap");
    Check(FilmScan3SampleCapacity(kCapacityCrossoverPixels) > kWireContentLimit,
          "crossover is the first pixel count above the wire cap");
    Check(kCapacityCrossoverPixels > kMaxPlaneElements,
          "crossover is above the admitted pixel budget");

    // The locator binds the tag to the tail of the sample, so neither a
    // shorter sample nor a retagged one can still pass as well formed.
    {
        Measurement probe = Encode(128, 24, Pattern::Noise);
        Check(probe.located, "control sample located");
        // Fail cleanly instead of indexing below zero or past the sample when
        // the probe is too short or its enclosing chunk was not located.
        const bool probe_usable =
            probe.located && probe.sample.size() >= 8 &&
            probe.content <= probe.sample.size() - 4;
        Check(probe_usable, "control probe is safe to index");
        if (probe_usable) {
            std::vector<std::uint8_t> truncated = probe.sample;
            truncated.resize(truncated.size() - 4);
            std::size_t at = 0;
            std::uint64_t content = 0;
            Check(!LocateSampleChunk(truncated, at, content),
                  "truncated sample cannot pass as an enclosing chunk");
            const std::size_t offset =
                probe.sample.size() - 4 - static_cast<std::size_t>(probe.content);
            std::vector<std::uint8_t> retagged = probe.sample;
            retagged[offset] ^= 0x01; // the 16-bit tag now names a different key
            Check(!LocateSampleChunk(retagged, at, content),
                  "tampered tag cannot pass as the sample chunk");
        }
    }

    struct Geometry { int width; int height; };
    const Geometry geometries[] = {{128, 24}, {640, 360}, {1920, 1080}, {3840, 2160}};

    std::uint64_t max_content = 0;
    int max_width = 0, max_height = 0;
    const char* max_pattern = "";

    for (const Geometry& g : geometries) {
        const std::uint64_t pixels =
            static_cast<std::uint64_t>(g.width) * static_cast<std::uint64_t>(g.height);
        Check(pixels <= kMaxPlaneElements, "geometry inside the pixel budget");
        const std::uint64_t capacity = FilmScan3SampleCapacity(pixels);
        Check(capacity <= kWireContentLimit,
              "geometric capacity is below the wire cap at admitted geometry");
        const Pattern patterns[] = {Pattern::Flat, Pattern::Ramp, Pattern::Noise};
        std::uint64_t flat_content = 0, noise_content = 0;
        for (Pattern pattern : patterns) {
            const Measurement m = Encode(g.width, g.height, pattern);
            Check(m.located, "exactly one enclosing sample chunk describes the tail");
            if (!m.located) continue;
            Check(m.content % 4 == 0, "sample content is whole four-byte words");
            Check(m.content <= kWireContentLimit, "sample content inside the wire cap");
            Check(m.content < capacity, "sample content below the geometric capacity");
            std::printf("MEASURE %dx%d %-5s content=%llu of cap=%llu headroom=%llu\n",
                        g.width, g.height, PatternName(pattern),
                        static_cast<unsigned long long>(m.content),
                        static_cast<unsigned long long>(kWireContentLimit),
                        static_cast<unsigned long long>(kWireContentLimit - m.content));
            if (pattern == Pattern::Flat) flat_content = m.content;
            if (pattern == Pattern::Noise) noise_content = m.content;
            if (m.content > max_content) {
                max_content = m.content;
                max_width = g.width;
                max_height = g.height;
                max_pattern = PatternName(pattern);
            }
        }
        // A noise frame must be a genuinely harder payload than a flat one;
        // otherwise this measurement would not exercise the expensive case.
        Check(flat_content > 0 && noise_content >= 4 * flat_content,
              "noise content is at least four times the flat content");
    }

    // The largest observed payload must leave real room, not just a rounding
    // remainder: it stays below half the wire cap on this build.
    Check(max_content < kWireContentLimit / 2,
          "largest observed payload stays below half the wire cap");
    std::printf("MEASURE max %dx%d %s content=%llu of cap=%llu (%.2f%%)\n",
                max_width, max_height, max_pattern,
                static_cast<unsigned long long>(max_content),
                static_cast<unsigned long long>(kWireContentLimit),
                100.0 * static_cast<double>(max_content)
                    / static_cast<double>(kWireContentLimit));

    std::printf("CHUNK-CAP %s checks=%d failures=%d\n",
                failures == 0 ? "PASS" : "FAIL", checks, failures);
    return failures == 0 ? 0 : 1;
}
