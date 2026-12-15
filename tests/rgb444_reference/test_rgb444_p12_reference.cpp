// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #17 S2: deterministic synthetic fixtures for the research-only RGB444
// p12 reference model. All bands are synthetic; no packet, corpus or SDK data is
// read. The JSON companion records only hashes, lengths and offsets.
#include "rgb444_p12_reference.h"

#include "hypercine/rgb444.h"
#include "hypercine/rgb444_quality.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using hypercine::EncodingQuality;
using hypercine::rgb444::Channel;
using hypercine::rgb444::MeasuredProfileContract;
using hypercine::rgb444::ProfileContract;
using hypercine::rgb444::Rgb444Frame;
using hypercine::rgb444::reference::BandIndex;
using hypercine::rgb444::reference::LowpassIndex;
using hypercine::rgb444::reference::QuantizedRgb444Frame;
using hypercine::rgb444::reference::SynthesizeRgb444P12;

int checks = 0;

void Require(bool condition, const std::string& message) {
    ++checks;
    if (!condition) throw std::runtime_error(message);
}

template <class Error, class Function>
void Reject(Function action, const std::string& message) {
    bool rejected = false;
    try {
        action();
    } catch (const Error&) {
        rejected = true;
    }
    Require(rejected, message);
}

// --- SHA-256, independent of the platform libraries -------------------------

std::uint32_t Rotr(std::uint32_t x, std::uint32_t n) {
    return (x >> n) | (x << (32 - n));
}

std::string Sha256(const std::uint8_t* data, std::size_t len) {
    static const std::uint32_t K[64] = {
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
    std::uint32_t h[8] = {
        0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
        0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    const std::uint64_t bitlen = static_cast<std::uint64_t>(len) * 8;
    std::vector<std::uint8_t> m(data, data + len);
    m.push_back(0x80);
    while ((m.size() % 64) != 56) m.push_back(0);
    for (int i = 7; i >= 0; --i)
        m.push_back(static_cast<std::uint8_t>(bitlen >> (i * 8)));
    for (std::size_t off = 0; off < m.size(); off += 64) {
        std::uint32_t w[64];
        for (int i = 0; i < 16; ++i)
            w[i] = (static_cast<std::uint32_t>(m[off + 4 * i]) << 24) |
                   (static_cast<std::uint32_t>(m[off + 4 * i + 1]) << 16) |
                   (static_cast<std::uint32_t>(m[off + 4 * i + 2]) << 8) |
                   static_cast<std::uint32_t>(m[off + 4 * i + 3]);
        for (int i = 16; i < 64; ++i) {
            const std::uint32_t s0 =
                Rotr(w[i - 15], 7) ^ Rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
            const std::uint32_t s1 =
                Rotr(w[i - 2], 17) ^ Rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        std::uint32_t a = h[0], b = h[1], c = h[2], d = h[3];
        std::uint32_t e = h[4], f = h[5], g = h[6], hh = h[7];
        for (int i = 0; i < 64; ++i) {
            const std::uint32_t s1 =
                Rotr(e, 6) ^ Rotr(e, 11) ^ Rotr(e, 25);
            const std::uint32_t ch = (e & f) ^ ((~e) & g);
            const std::uint32_t t1 = hh + s1 + ch + K[i] + w[i];
            const std::uint32_t s0 =
                Rotr(a, 2) ^ Rotr(a, 13) ^ Rotr(a, 22);
            const std::uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
            hh = g; g = f; f = e; e = d + t1;
            d = c; c = b; b = a; a = t1 + s0 + maj;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d;
        h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }
    static const char* hex = "0123456789abcdef";
    std::string out(64, '0');
    for (int i = 0; i < 8; ++i)
        for (int shift = 28; shift >= 0; shift -= 4)
            out[i * 8 + (28 - shift) / 4] = hex[(h[i] >> shift) & 15];
    return out;
}

void AppendLe32(std::vector<std::uint8_t>* bytes, std::uint32_t value) {
    for (int i = 0; i < 4; ++i)
        bytes->push_back(static_cast<std::uint8_t>(value >> (i * 8)));
}

void AppendText(std::vector<std::uint8_t>* bytes, const char* text) {
    bytes->insert(bytes->end(), text, text + std::strlen(text));
}

// --- Fixtures -----------------------------------------------------------------

struct FixtureSpec {
    const char* name;
    int width;
    int height;
    EncodingQuality quality;
    std::uint32_t seed;
    bool extreme;
};

const std::array<FixtureSpec, 12> kFixtures{{
    {"64x64-low", 64, 64, EncodingQuality::Low, 0x1337BEEFu, false},
    {"64x64-medium", 64, 64, EncodingQuality::Medium, 0x1337BEF0u, false},
    {"64x64-high", 64, 64, EncodingQuality::High, 0x1337BEF1u, false},
    {"64x64-filmscan1", 64, 64, EncodingQuality::FilmScan1, 0x1337BEF2u, false},
    {"64x64-filmscan2", 64, 64, EncodingQuality::FilmScan2, 0x1337BEF3u, false},
    {"64x64-filmscan3", 64, 64, EncodingQuality::FilmScan3, 0x1337BEF4u, false},
    {"64x64-filmscan3-extreme", 64, 64, EncodingQuality::FilmScan3, 0x1337BEF5u, true},
    {"64x64-filmscan3-alt", 64, 64, EncodingQuality::FilmScan3, 0x1337BEF6u, false},
    {"1920x1080-high", 1920, 1080, EncodingQuality::High, 0x1337BEF7u, false},
    {"1920x1080-filmscan1", 1920, 1080, EncodingQuality::FilmScan1, 0x1337BEF8u, false},
    {"1920x1080-filmscan2", 1920, 1080, EncodingQuality::FilmScan2, 0x1337BEF9u, false},
    {"1920x1080-filmscan3", 1920, 1080, EncodingQuality::FilmScan3, 0x1337BEFAu, false},
}};

const char* QualityName(EncodingQuality quality) {
    switch (quality) {
    case EncodingQuality::Low: return "low";
    case EncodingQuality::Medium: return "medium";
    case EncodingQuality::High: return "high";
    case EncodingQuality::FilmScan1: return "filmscan1";
    case EncodingQuality::FilmScan2: return "filmscan2";
    case EncodingQuality::FilmScan3: return "filmscan3";
    }
    return "unknown";
}

int LocalLevel(int local) {
    if (local == 0) return 0;
    if (local <= 3) return 3;
    if (local <= 6) return 2;
    return 1;
}

int LocalDivisor(int local) {
    const int level = LocalLevel(local);
    return level == 0 ? 8 : (1 << level);
}

QuantizedRgb444Frame MakeEmptyInput(int width, int height, EncodingQuality quality) {
    QuantizedRgb444Frame input;
    input.width = width;
    input.height = height;
    input.quality = quality;
    const ProfileContract contract = MeasuredProfileContract(quality);
    for (int index = 0; index < 30; ++index) {
        const int local = index % 10;
        const int divisor = LocalDivisor(local);
        auto& band = input.bands[static_cast<std::size_t>(index)];
        band.width = width / divisor;
        band.height = height / divisor;
        band.stride = (band.width + 7) & ~7;
        band.coefficients.assign(
            static_cast<std::size_t>(band.stride) * static_cast<std::size_t>(band.height), 0);
        input.quantization[static_cast<std::size_t>(index)] =
            contract.bands[static_cast<std::size_t>(index)].quantization;
        input.scale[static_cast<std::size_t>(index)] =
            contract.bands[static_cast<std::size_t>(index)].scale;
    }
    input.prescale = {{0, 2, 2}};
    return input;
}

void FillFixture(QuantizedRgb444Frame* input, const FixtureSpec& spec) {
    for (int index = 0; index < 30; ++index) {
        const int channel = index / 10;
        const int local = index % 10;
        const int quant = input->quantization[static_cast<std::size_t>(index)];
        auto& band = input->bands[static_cast<std::size_t>(index)];
        std::uint32_t state =
            spec.seed ^ (static_cast<std::uint32_t>(channel + 1) * 0x9e3779b9u) ^
            (static_cast<std::uint32_t>(local + 1) * 0x85ebca6bu);
        for (int y = 0; y < band.height; ++y) {
            for (int x = 0; x < band.width; ++x) {
                state = state * 1664525u + 1013904223u;
                std::int32_t value = 0;
                if (spec.extreme) {
                    value = ((state >> 16) & 1u) ? 32767 : -32768;
                } else {
                    int limit = 20000 / quant;
                    if (limit < 1) limit = 1;
                    if (limit > 4000) limit = 4000;
                    value = static_cast<std::int32_t>(state % static_cast<std::uint32_t>(2 * limit + 1)) -
                            limit;
                    if (value == 0) value = 1;
                }
                band.coefficients[static_cast<std::size_t>(y) * static_cast<std::size_t>(band.stride) +
                                   static_cast<std::size_t>(x)] =
                    static_cast<std::int16_t>(value);
            }
        }
    }
}

std::string ChannelHash(const Rgb444Frame& frame, Channel channel) {
    const auto& plane = frame.plane(channel);
    const std::size_t stride = frame.stride_bytes() / sizeof(std::uint16_t);
    std::vector<std::uint8_t> bytes;
    bytes.reserve(static_cast<std::size_t>(frame.width()) *
                  static_cast<std::size_t>(frame.height()) * 2);
    for (int y = 0; y < frame.height(); ++y) {
        const auto* row = plane.data() + static_cast<std::size_t>(y) * stride;
        for (int x = 0; x < frame.width(); ++x) {
            const std::uint16_t value = row[x];
            bytes.push_back(static_cast<std::uint8_t>(value & 0xffu));
            bytes.push_back(static_cast<std::uint8_t>(value >> 8));
        }
    }
    return Sha256(bytes.data(), bytes.size());
}

std::string FrameHash(const Rgb444Frame& frame) {
    std::vector<std::uint8_t> bytes;
    AppendText(&bytes, "HC-RGB444-P12-REF-FRAME/1");
    AppendLe32(&bytes, static_cast<std::uint32_t>(frame.width()));
    AppendLe32(&bytes, static_cast<std::uint32_t>(frame.height()));
    constexpr std::array<Channel, 3> kOrder{
        Channel::Red, Channel::Green, Channel::Blue};
    for (Channel channel : kOrder) {
        const auto& plane = frame.plane(channel);
        const std::size_t stride = frame.stride_bytes() / sizeof(std::uint16_t);
        const std::size_t length =
            static_cast<std::size_t>(frame.width()) *
            static_cast<std::size_t>(frame.height()) * 2;
        AppendLe32(&bytes, static_cast<std::uint32_t>(length));
        for (int y = 0; y < frame.height(); ++y) {
            const auto* row = plane.data() + static_cast<std::size_t>(y) * stride;
            for (int x = 0; x < frame.width(); ++x) {
                const std::uint16_t value = row[x];
                bytes.push_back(static_cast<std::uint8_t>(value & 0xffu));
                bytes.push_back(static_cast<std::uint8_t>(value >> 8));
            }
        }
    }
    return Sha256(bytes.data(), bytes.size());
}

std::string BindingHash(const QuantizedRgb444Frame& input) {
    std::vector<std::uint8_t> bytes;
    AppendText(&bytes, "HC-RGB444-P12-QS/1");
    for (int index = 0; index < 30; ++index) {
        AppendLe32(&bytes, static_cast<std::uint32_t>(
            input.quantization[static_cast<std::size_t>(index)]));
        AppendLe32(&bytes, static_cast<std::uint32_t>(
            input.scale[static_cast<std::size_t>(index)]));
    }
    return Sha256(bytes.data(), bytes.size());
}

struct FixtureResult {
    const FixtureSpec* spec = nullptr;
    std::string binding_sha;
    std::array<std::string, 3> channel_sha;
    std::string frame_sha;
};

void CheckFrameShape(const Rgb444Frame& frame, int width, int height) {
    Require(frame.width() == width && frame.height() == height,
            "reference output dimensions changed");
    Require(frame.stride_bytes() % 16 == 0, "reference output stride is not 16-byte aligned");
    for (Channel channel : {Channel::Red, Channel::Green, Channel::Blue}) {
        const auto& plane = frame.plane(channel);
        Require(plane.size() ==
                    (frame.stride_bytes() / sizeof(std::uint16_t)) *
                        static_cast<std::size_t>(frame.height()),
                "reference output plane is not full resolution");
        bool p12_bounded = true;
        for (int y = 0; y < frame.height(); ++y) {
            const auto* row = plane.data() +
                static_cast<std::size_t>(y) * (frame.stride_bytes() / sizeof(std::uint16_t));
            for (int x = 0; x < frame.width(); ++x)
                if (row[x] > 4095) p12_bounded = false;
        }
        Require(p12_bounded, "reference output exceeds unsigned p12");
    }
}

std::array<std::string, 3> ChannelHashes(const Rgb444Frame& frame) {
    return {{ChannelHash(frame, Channel::Red),
             ChannelHash(frame, Channel::Green),
             ChannelHash(frame, Channel::Blue)}};
}

std::vector<FixtureResult> RunFixtures() {
    std::vector<FixtureResult> results;
    results.reserve(kFixtures.size());
    for (const FixtureSpec& spec : kFixtures) {
        QuantizedRgb444Frame input = MakeEmptyInput(spec.width, spec.height, spec.quality);
        FillFixture(&input, spec);
        const Rgb444Frame frame = SynthesizeRgb444P12(input);
        CheckFrameShape(frame, spec.width, spec.height);
        FixtureResult result;
        result.spec = &spec;
        result.binding_sha = BindingHash(input);
        result.channel_sha = ChannelHashes(frame);
        result.frame_sha = FrameHash(frame);
        Require(!result.binding_sha.empty() && !result.frame_sha.empty(),
                "reference hash is empty");
        Require(result.channel_sha[0] != result.channel_sha[1] &&
                    result.channel_sha[1] != result.channel_sha[2] &&
                    result.channel_sha[0] != result.channel_sha[2],
                std::string("asymmetric source channels collapsed to equal hashes for ") +
                    spec.name + ": " + result.channel_sha[0] + " " +
                    result.channel_sha[1] + " " + result.channel_sha[2]);
        results.push_back(std::move(result));
    }
    return results;
}

// --- Asymmetry swaps: six channel swaps must change the frame hash -----------

void CheckAsymmetrySwaps(const std::vector<FixtureResult>& results) {
    struct Swap {
        int fixture;
        int first_channel;
        int second_channel;
    };
    const std::array<Swap, 6> swaps{{
        {0, 0, 1}, {1, 0, 2}, {2, 1, 2},
        {3, 0, 1}, {4, 0, 2}, {5, 1, 2},
    }};
    int swapped_count = 0;
    for (const Swap& swap : swaps) {
        const FixtureSpec& spec = *results[static_cast<std::size_t>(swap.fixture)].spec;
        QuantizedRgb444Frame input = MakeEmptyInput(spec.width, spec.height, spec.quality);
        FillFixture(&input, spec);
        for (int local = 0; local < 10; ++local) {
            const int first = swap.first_channel * 10 + local;
            const int second = swap.second_channel * 10 + local;
            std::swap(input.bands[static_cast<std::size_t>(first)].coefficients,
                      input.bands[static_cast<std::size_t>(second)].coefficients);
        }
        const Rgb444Frame swapped = SynthesizeRgb444P12(input);
        const std::string swapped_hash = FrameHash(swapped);
        Require(swapped_hash != results[static_cast<std::size_t>(swap.fixture)].frame_sha,
                "asymmetry channel swap did not change the frame hash");
        ++swapped_count;
    }
    Require(swapped_count == 6, "six asymmetry swaps must be checked");
}

// --- Stream G/R/B -> source R/G/B mapping -----------------------------------

void CheckStreamToSourceMapping() {
    struct Mapping {
        int stream_channel;
        Channel source_channel;
    };
    const std::array<Mapping, 3> mappings{{
        {0, Channel::Green},
        {1, Channel::Red},
        {2, Channel::Blue},
    }};
    for (const Mapping& mapping : mappings) {
        QuantizedRgb444Frame input =
            MakeEmptyInput(64, 64, EncodingQuality::FilmScan3);
        const int lowpass = LowpassIndex(mapping.stream_channel);
        auto& band = input.bands[static_cast<std::size_t>(lowpass)];
        for (int y = 0; y < band.height; ++y)
            for (int x = 0; x < band.width; ++x)
                band.coefficients[static_cast<std::size_t>(y) * static_cast<std::size_t>(band.stride) +
                                   static_cast<std::size_t>(x)] = 1000;
        const Rgb444Frame frame = SynthesizeRgb444P12(input);
        for (Channel source : {Channel::Red, Channel::Green, Channel::Blue}) {
            const auto& plane = frame.plane(source);
            const std::size_t stride = frame.stride_bytes() / sizeof(std::uint16_t);
            bool nonzero = false;
            for (int y = 0; y < frame.height(); ++y) {
                const auto* row = plane.data() + static_cast<std::size_t>(y) * stride;
                for (int x = 0; x < frame.width(); ++x)
                    if (row[x] != 0) nonzero = true;
            }
            if (source == mapping.source_channel)
                Require(nonzero, "stream channel did not reach its source channel");
            else
                Require(!nonzero, "stream channel leaked into another source channel");
        }
    }
}

// --- Basic rejection controls ------------------------------------------------

void CheckRejections() {
    const auto base = [] {
        QuantizedRgb444Frame input = MakeEmptyInput(64, 64, EncodingQuality::FilmScan3);
        FixtureSpec spec{"base", 64, 64, EncodingQuality::FilmScan3, 0x1337BEEFu, false};
        FillFixture(&input, spec);
        return input;
    };
    {
        auto input = base(); input.precision = 10;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "p10 precision must be rejected");
    }
    {
        auto input = base(); input.num_channels = 4;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "four channels must be rejected");
    }
    {
        auto input = base(); input.num_subbands = 9;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "wrong subband count must be rejected");
    }
    {
        auto input = base(); input.num_levels = 2;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "wrong level count must be rejected");
    }
    {
        auto input = base(); input.bands[1].width += 1;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "wrong band geometry must be rejected");
    }
    {
        auto input = base(); input.bands[0].stride += 1;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "unaligned band stride must be rejected");
    }
    {
        auto input = base(); input.bands[0].coefficients.resize(
            input.bands[0].coefficients.size() - 1);
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "truncated band payload must be rejected");
    }
    {
        auto input = base(); input.quantization[0] = 2;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "lowpass B_QUANT mismatch must be rejected");
    }
    {
        auto input = base(); input.scale[1] = 0;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "wrong B_SCALE must be rejected");
    }
    {
        auto input = base(); input.prescale = {{0, 2, 0}};
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "p10 prescale on p12 must be rejected");
    }
    {
        auto input = MakeEmptyInput(64, 64, EncodingQuality::Low);
        FixtureSpec spec{"low", 64, 64, EncodingQuality::Low, 0x1337BEEFu, false};
        FillFixture(&input, spec);
        // Bands are valid for Low; substituting FilmScan3 must be refused.
        input.quality = EncodingQuality::FilmScan3;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "mismatched profile B_QUANT/B_SCALE must be rejected");
    }
    {
        auto input = base(); input.width = 60;
        Reject<std::invalid_argument>([&] { SynthesizeRgb444P12(input); },
                                     "dimensions not divisible by 8 must be rejected");
    }
}

// --- JSON report -------------------------------------------------------------

// The committed report is a text pin. A Windows checkout with core.autocrlf
// rewrites its LF line endings to CRLF, while the generated report always uses
// LF; the hashes and all other content stay identical. Compare content rather
// than checkout line endings so the pin does not depend on Git's configuration.
std::string NormalizeLineEndings(std::string text) {
    text.erase(std::remove(text.begin(), text.end(), '\r'), text.end());
    return text;
}

std::string BuildReport(const std::vector<FixtureResult>& results) {
    std::ostringstream out;
    out << "{\n";
    out << "  \"copyright\": \"Copyright (c) 2026 HyperCine Contributors.\",\n";
    out << "  \"license\": \"MIT OR Apache-2.0\",\n";
    out << "  \"issue\": 17,\n";
    out << "  \"slice\": \"S2\",\n";
    out << "  \"status\": \"RESEARCH_REFERENCE_MODEL_ONLY\",\n";
    out << "  \"scope\": \"Synthetic quantized 30-band RGB444 p12 frames to full-resolution p12 source pixels. No entropy, packet, SDK, corpus or production result.\",\n";
    out << "  \"model\": \"rgb444_p12_reference_v1\",\n";
    out << "  \"hash_domain\": \"channel: active little-endian uint16 samples top-down; frame: header, dimensions and R/G/B channel lengths plus active bytes; binding: 30 B_QUANT/B_SCALE pairs\",\n";
    out << "  \"fixture_count\": " << results.size() << ",\n";
    out << "  \"channel_hash_count\": " << results.size() * 3 << ",\n";
    out << "  \"frame_hash_count\": " << results.size() << ",\n";
    out << "  \"asymmetry_swap_count\": 6,\n";
    out << "  \"fixtures\": [\n";
    for (std::size_t i = 0; i < results.size(); ++i) {
        const FixtureResult& result = results[i];
        const FixtureSpec& spec = *result.spec;
        const std::size_t plane_bytes =
            static_cast<std::size_t>(spec.width) * static_cast<std::size_t>(spec.height) * 2;
        out << "    {\n";
        out << "      \"name\": \"" << spec.name << "\",\n";
        out << "      \"width\": " << spec.width << ",\n";
        out << "      \"height\": " << spec.height << ",\n";
        out << "      \"quality\": \"" << QualityName(spec.quality) << "\",\n";
        out << "      \"seed\": \"0x" << std::hex << spec.seed << std::dec << "\",\n";
        out << "      \"band_count\": 30,\n";
        out << "      \"quant_scale_binding_sha256\": \"" << result.binding_sha << "\",\n";
        out << "      \"channel_byte_lengths\": {\"R\": " << plane_bytes
            << ", \"G\": " << plane_bytes << ", \"B\": " << plane_bytes << "},\n";
        out << "      \"channel_byte_offsets\": {\"R\": 0, \"G\": " << plane_bytes
            << ", \"B\": " << (plane_bytes * 2) << "},\n";
        out << "      \"channel_sha256\": {\"R\": \"" << result.channel_sha[0]
            << "\", \"G\": \"" << result.channel_sha[1]
            << "\", \"B\": \"" << result.channel_sha[2] << "\"},\n";
        out << "      \"frame_sha256\": \"" << result.frame_sha << "\"\n";
        out << "    }" << (i + 1 < results.size() ? "," : "") << "\n";
    }
    out << "  ]\n";
    out << "}\n";
    return out.str();
}

std::string ReadFile(const char* path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open reference report");
    return std::string(std::istreambuf_iterator<char>(in),
                      std::istreambuf_iterator<char>());
}

void WriteFile(const char* path, const std::string& text) {
    std::ofstream out(path, std::ios::binary);
    if (!out) throw std::runtime_error("cannot create reference report");
    out.write(text.data(), static_cast<std::streamsize>(text.size()));
    if (!out) throw std::runtime_error("cannot write reference report");
}

} // namespace

int main(int argc, char** argv) {
    try {
        const std::vector<FixtureResult> results = RunFixtures();
        CheckAsymmetrySwaps(results);
        CheckStreamToSourceMapping();
        CheckRejections();

        const std::string report = BuildReport(results);
        if (argc == 3 && std::string(argv[1]) == "--emit-report") {
            WriteFile(argv[2], report);
            std::cout << "rgb444 p12 reference model: report emitted\n";
            return 0;
        }
        if (argc == 2) {
            const std::string expected = ReadFile(argv[1]);
            Require(NormalizeLineEndings(report) == NormalizeLineEndings(expected),
                    "reference model report drifted from the committed hash pins");
        } else if (argc != 1) {
            throw std::invalid_argument("usage: test_rgb444_p12_reference [--emit-report path | report]");
        }
        std::cout << "rgb444 p12 reference model: " << checks << " checks passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "rgb444 p12 reference model failed: " << error.what() << "\n";
        return 1;
    }
}
