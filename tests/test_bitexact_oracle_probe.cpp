// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34 slice S3: CPU-only bit-exactness oracle probe. It regenerates the
// deterministic Phase 3A sequence inputs, encodes them with the SDK-free CPU
// default FilmScan3 writer, and prints the 30-band FNV-64 words, the fully
// normalized CFHD SHA-256 and the metadata mask ranges of every frame. The
// companion Python gate compares those values with the committed corpus
// manifests; this binary only reports what the writer produced.
//
// The normalization repeats MaskCfhdVolatileMetadata (src/core/phase2d_encoder.cpp)
// byte for byte: it zeroes the aligned value bytes of TAG_CLIP_GUID,
// TAG_ENCODE_DATE, TAG_ENCODE_TIME and TAG_TIMECODE in a copy, because this
// standalone executable cannot link the codec library that owns that function.
//
// Usage:
//   test_bitexact_oracle_probe --self-test
//   test_bitexact_oracle_probe --sequence WIDTH HEIGHT FRAMES QUALITY
//   test_bitexact_oracle_probe --profiles WIDTH HEIGHT FRAMES
#include "hypercine/filmscan3.h"
#include "hypercine/quality_state.h"
#include "reference_frame_generator.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#include "test_vectors.h"

namespace {
using hypercine::EncodingQuality;
using hypercine::standalone::FilmScan3CoefficientHash;
using hypercine::standalone::FilmScan3Encoder;
using hypercine::standalone::FilmScan3Frame;
using hypercine::standalone::FilmScan3FullCoefficientHashesEqual;
using hypercine::standalone::FilmScan3Geometry;

uint32_t Rotr(uint32_t x, uint32_t n) { return (x >> n) | (x << (32 - n)); }

std::string Sha256Hex(const uint8_t* data, std::size_t len) {
    static const uint32_t K[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
    uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                     0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    const uint64_t bitlen = static_cast<uint64_t>(len) * 8;
    std::vector<uint8_t> m(data, data + len);
    m.push_back(0x80);
    while ((m.size() % 64) != 56) m.push_back(0);
    for (int i = 7; i >= 0; --i) m.push_back(static_cast<uint8_t>(bitlen >> (i * 8)));
    for (std::size_t off = 0; off < m.size(); off += 64) {
        uint32_t w[64];
        for (int i = 0; i < 16; ++i)
            w[i] = (uint32_t(m[off + 4 * i]) << 24) | (uint32_t(m[off + 4 * i + 1]) << 16) |
                   (uint32_t(m[off + 4 * i + 2]) << 8) | uint32_t(m[off + 4 * i + 3]);
        for (int i = 16; i < 64; ++i) {
            const uint32_t s0 = Rotr(w[i - 15], 7) ^ Rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
            const uint32_t s1 = Rotr(w[i - 2], 17) ^ Rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
        for (int i = 0; i < 64; ++i) {
            const uint32_t s1 = Rotr(e, 6) ^ Rotr(e, 11) ^ Rotr(e, 25);
            const uint32_t ch = (e & f) ^ ((~e) & g);
            const uint32_t t1 = hh + s1 + ch + K[i] + w[i];
            const uint32_t s0 = Rotr(a, 2) ^ Rotr(a, 13) ^ Rotr(a, 22);
            const uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
            hh = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + s0 + maj;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }
    static const char* hex = "0123456789abcdef";
    std::string out(64, '0');
    for (int i = 0; i < 8; ++i)
        for (int shift = 28; shift >= 0; shift -= 4)
            out[static_cast<std::size_t>(i * 8 + (28 - shift) / 4)] = hex[(h[i] >> shift) & 15];
    return out;
}

std::string Hex64(uint64_t value) {
    static const char* hex = "0123456789abcdef";
    std::string out(16, '0');
    for (int i = 0; i < 16; ++i) out[static_cast<std::size_t>(i)] = hex[(value >> (60 - 4 * i)) & 15];
    return out;
}

// Mirror of upstream Common/CFHDMetadataTags.h MAKETAG(d,c,b,a) for the four
// volatile tags (lines 203, 226, 227, 234).
constexpr uint32_t MakeTag(char d, char c, char b, char a) {
    return (uint32_t(static_cast<uint8_t>(a)) << 24) | (uint32_t(static_cast<uint8_t>(b)) << 16) |
           (uint32_t(static_cast<uint8_t>(c)) << 8) | uint32_t(static_cast<uint8_t>(d));
}
constexpr uint32_t kTagClipGuid = MakeTag('G', 'U', 'I', 'D');
constexpr uint32_t kTagEncodeDate = MakeTag('D', 'A', 'T', 'E');
constexpr uint32_t kTagEncodeTime = MakeTag('T', 'I', 'M', 'E');
constexpr uint32_t kTagTimecode = MakeTag('T', 'I', 'M', 'C');

struct MaskRange {
    std::string name;
    std::size_t offset = 0;
    std::size_t length = 0;
};

// Exact copy of MaskCfhdVolatileMetadata (src/core/phase2d_encoder.cpp).
std::vector<uint8_t> MaskCfhdVolatileMetadata(const std::vector<uint8_t>& bitstream,
                                             std::vector<MaskRange>* out_ranges) {
    std::vector<uint8_t> masked = bitstream;
    if (out_ranges) out_ranges->clear();
    if (masked.size() < 64) return masked;
    const std::size_t scan_limit = std::min<std::size_t>(masked.size() - 8, 4096u);
    for (std::size_t off = 0; off + 8 <= scan_limit; off += 4) {
        uint32_t tag = 0;
        uint32_t typesize = 0;
        std::memcpy(&tag, masked.data() + off, sizeof(uint32_t));
        std::memcpy(&typesize, masked.data() + off + 4, sizeof(uint32_t));
        const uint32_t sz = typesize & 0x00FFFFFFu;
        const uint32_t aligned_sz = (sz + 3u) & ~3u;
        const char* name = nullptr;
        bool match = false;
        if (tag == kTagClipGuid && sz == 16u) {
            name = "TAG_CLIP_GUID"; match = true;
        } else if (tag == kTagEncodeDate && sz == 10u) {
            name = "TAG_ENCODE_DATE"; match = true;
        } else if (tag == kTagEncodeTime && sz == 8u) {
            name = "TAG_ENCODE_TIME"; match = true;
        } else if (tag == kTagTimecode && sz == 11u) {
            name = "TAG_TIMECODE"; match = true;
        }
        if (match && off + 8u + aligned_sz <= masked.size()) {
            std::memset(masked.data() + off + 8u, 0, aligned_sz);
            if (out_ranges) out_ranges->push_back(MaskRange{name, off + 8u, aligned_sz});
            off += 4u + aligned_sz;
        }
    }
    return masked;
}

// Mirror of SelectSequencePattern (src/core/phase3a_encoder.cpp), the pattern
// order the committed corpus exporter used for every exported sequence.
reference_fixture::Phase3APattern SelectSequencePattern(int frame_index) {
    using P = reference_fixture::Phase3APattern;
    const int c = ((frame_index % 40) + 40) % 40;
    switch (c) {
    case 0: return P::FlatBlack;
    case 1: return P::FlatMidGray;
    case 2: return P::FlatWhite;
    case 3: return P::HorizontalGradient;
    case 4: return P::VerticalGradient;
    case 5: return P::LowDetailPhotographicSynthetic;
    case 6: return P::DeterministicNoise;
    case 7: return P::HighFrequencyPattern;
    case 8: return P::DeterministicNoise;
    case 9: return P::HighFrequencyPattern;
    case 10: return P::DeterministicNoise;
    case 11: return P::HighFrequencyPattern;
    case 12: return P::Checkerboard;
    case 13: return P::HardEdges;
    case 14: return P::HighDetailPhotographicSynthetic;
    case 15: return P::Checkerboard;
    case 16: return P::FlatBlack;
    case 17: return P::FlatWhite;
    case 18: return P::HorizontalGradient;
    case 19: return P::VerticalGradient;
    case 20: return P::LowDetailPhotographicSynthetic;
    case 21: return P::FlatMidGray;
    default: return static_cast<P>((frame_index * 7 + 3) % 11);
    }
}

const char* PatternName(reference_fixture::Phase3APattern pattern) {
    using P = reference_fixture::Phase3APattern;
    switch (pattern) {
    case P::FlatBlack: return "FlatBlack";
    case P::FlatMidGray: return "FlatMidGray";
    case P::FlatWhite: return "FlatWhite";
    case P::HorizontalGradient: return "HorizontalGradient";
    case P::VerticalGradient: return "VerticalGradient";
    case P::Checkerboard: return "Checkerboard";
    case P::HardEdges: return "HardEdges";
    case P::DeterministicNoise: return "DeterministicNoise";
    case P::HighFrequencyPattern: return "HighFrequencyPattern";
    case P::LowDetailPhotographicSynthetic: return "LowDetailPhotographicSynthetic";
    case P::HighDetailPhotographicSynthetic: return "HighDetailPhotographicSynthetic";
    }
    return "Unknown";
}

const char* HashStatusName(FilmScan3CoefficientHash status) {
    switch (status) {
    case FilmScan3CoefficientHash::Full: return "full";
    case FilmScan3CoefficientHash::DiagnosticOff: return "diagnostic_off";
    case FilmScan3CoefficientHash::Absent: return "absent";
    }
    return "unknown";
}

bool ParseQuality(const std::string& name, EncodingQuality* quality) {
    if (name == "low") *quality = EncodingQuality::Low;
    else if (name == "medium") *quality = EncodingQuality::Medium;
    else if (name == "high") *quality = EncodingQuality::High;
    else if (name == "filmscan1") *quality = EncodingQuality::FilmScan1;
    else if (name == "filmscan2") *quality = EncodingQuality::FilmScan2;
    else if (name == "filmscan3") *quality = EncodingQuality::FilmScan3;
    else return false;
    return true;
}

// The longest committed reference run has 120 frames.
bool ReadDimensions(char** argv, int& width, int& height, int& frames) {
    auto number = [](const std::string& value) {
        if (value.empty() || value.find_first_not_of("0123456789") != std::string::npos)
            return 0;
        return std::stoi(value);
    };
    try {
        width = number(argv[2]);
        height = number(argv[3]);
        frames = number(argv[4]);
        if (frames < 1 || frames > 120) return false;
        hypercine::standalone::ValidateFilmScan3Geometry(FilmScan3Geometry{width, height});
    } catch (const std::logic_error&) {
        return false;
    }
    return true;
}

// Generates and encodes one deterministic sequence, emitting one line per
// frame. The encoder starts at its initial rate state and is fed frames in
// order, the same contract phase3a's VerifyPhase3ASequence120 uses.
//
// The committed corpus exporter builds each input from the 11 pre-generated
// archetypes (one per pattern, generated with that pattern as frame_index) and
// then stamps the per-frame identity blocks on top. Reproducing that order is
// what makes the regenerated input SHA-256 equal the manifest's input_sha256.
bool RunSequence(int width, int height, int frames, EncodingQuality quality) {
    using P = reference_fixture::Phase3APattern;
    const int pitch = width * 4;
    const std::size_t input_bytes = static_cast<std::size_t>(width) * height * 4;
    std::vector<HyperCineTest::AlignedVector<uint8_t>> archetypes(11);
    for (int p = 0; p < 11; ++p) {
        archetypes[static_cast<std::size_t>(p)].resize(input_bytes);
        reference_fixture::GeneratePhase3AFrame(width, height, p, static_cast<P>(p),
                                                archetypes[static_cast<std::size_t>(p)].data(),
                                                pitch, 0x1337BEEFu);
    }
    FilmScan3Encoder encoder(FilmScan3Geometry{width, height});
    encoder.SetSessionQuality(quality);
    HyperCineTest::AlignedVector<uint8_t> bgra(input_bytes);
    for (int f = 0; f < frames; ++f) {
        const auto pattern = SelectSequencePattern(f);
        std::memcpy(bgra.data(), archetypes[static_cast<std::size_t>(pattern)].data(), input_bytes);
        reference_fixture::StampFrameIdentityBlocks(bgra.data(), width, height, pitch, f, pattern);
        const FilmScan3Frame frame = encoder.Encode(bgra.data(), input_bytes, pitch);
        std::vector<MaskRange> ranges;
        const std::vector<uint8_t> normalized = MaskCfhdVolatileMetadata(frame.sample, &ranges);
        std::cout << "frame i=" << f << " pattern=" << PatternName(pattern)
                  << " status=" << HashStatusName(frame.coefficient_hash)
                  << " full=" << (FilmScan3FullCoefficientHashesEqual(frame, frame) ? 1 : 0)
                  << " sample_bytes=" << frame.sample.size()
                  << " input_sha256=" << Sha256Hex(bgra.data(), input_bytes)
                  << " raw_sha256=" << Sha256Hex(frame.sample.data(), frame.sample.size())
                  << " normalized_sha256=" << Sha256Hex(normalized.data(), normalized.size())
                  << " masks=";
        for (std::size_t i = 0; i < ranges.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << ranges[i].name << ':' << ranges[i].offset << ':' << ranges[i].length;
        }
        std::cout << " fnv=";
        for (std::size_t i = 0; i < frame.coefficient_fnv64.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << Hex64(frame.coefficient_fnv64[i]);
        }
        std::cout << '\n';
    }
    std::cout << "sequence status=ok quality=" << hypercine::EncodingQualityName(quality)
              << " width=" << width << " height=" << height << " frames=" << frames << '\n';
    return std::cout.good();
}

int SelfTest() {
    int checks = 0;
    bool ok = true;
    const auto expect = [&](bool value, const char* label) {
        ++checks;
        if (!value) {
            ok = false;
            std::cerr << "self-test failed: " << label << '\n';
        }
    };

    expect(Sha256Hex(reinterpret_cast<const uint8_t*>("abc"), 3) ==
               "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
           "SHA-256 known vector");
    expect(Sha256Hex(reinterpret_cast<const uint8_t*>(""), 0) ==
               "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
           "SHA-256 empty vector");

    // The 30-band gate decision: only Full/Full may pass, and the 30 words must
    // actually be compared. Absent, DiagnosticOff, equal zero arrays and unknown
    // status values are never a pass.
    FilmScan3Frame full;
    full.coefficient_hash = FilmScan3CoefficientHash::Full;
    full.coefficient_fnv64.fill(0x123456789abcdef0ull);
    auto full_same = full;
    auto full_diff = full;
    full_diff.coefficient_fnv64[29] ^= 1ull;
    auto off = full;
    off.coefficient_hash = FilmScan3CoefficientHash::DiagnosticOff;
    auto off_same = off;
    FilmScan3Frame absent, absent_same;
    auto absent_words = full;
    absent_words.coefficient_hash = FilmScan3CoefficientHash::Absent;
    auto garbage = full;
    garbage.coefficient_hash = static_cast<FilmScan3CoefficientHash>(255);
    expect(FilmScan3FullCoefficientHashesEqual(full, full_same), "Full/Full equal passes");
    expect(FilmScan3FullCoefficientHashesEqual(full_same, full), "Full/Full symmetric");
    expect(!FilmScan3FullCoefficientHashesEqual(full, full_diff), "one flipped word fails");
    expect(!FilmScan3FullCoefficientHashesEqual(full, off), "Full vs DiagnosticOff fails");
    expect(!FilmScan3FullCoefficientHashesEqual(off, full), "DiagnosticOff vs Full fails");
    expect(!FilmScan3FullCoefficientHashesEqual(off, off_same), "DiagnosticOff pair fails");
    expect(!FilmScan3FullCoefficientHashesEqual(absent, absent_same), "two zero arrays fail");
    expect(!FilmScan3FullCoefficientHashesEqual(absent_words, absent_words),
           "Absent with equal words fails");
    expect(!FilmScan3FullCoefficientHashesEqual(full, absent_words),
           "Full vs Absent with equal words fails");
    expect(!FilmScan3FullCoefficientHashesEqual(garbage, garbage), "unknown status fails");

    // A live CPU pair: two independent sessions agree bit-exactly on the
    // 30 Full words and the normalized bytes; disabling hashing is not a pass.
    const int width = 128, height = 24, pitch = width * 4;
    const std::size_t bytes = static_cast<std::size_t>(width) * height * 4;
    HyperCineTest::AlignedVector<uint8_t> input(bytes);
    reference_fixture::GeneratePhase3AFrame(width, height, 0,
                                            reference_fixture::Phase3APattern::DeterministicNoise,
                                            input.data(), pitch, 0x1337BEEFu);
    FilmScan3Encoder first(FilmScan3Geometry{width, height});
    FilmScan3Encoder second(FilmScan3Geometry{width, height});
    const auto a = first.Encode(input.data(), bytes, pitch);
    const auto b = second.Encode(input.data(), bytes, pitch);
    expect(a.coefficient_hash == FilmScan3CoefficientHash::Full, "live frame is Full");
    expect(FilmScan3FullCoefficientHashesEqual(a, b), "two sessions agree bit-exactly");
    expect(a.sample == b.sample, "raw samples are identical");
    expect(a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale,
           "tables are identical");
    for (uint64_t word : a.coefficient_fnv64) expect(word != 0, "live Full word is nonzero");
    FilmScan3Encoder quiet(FilmScan3Geometry{width, height});
    quiet.SetCoefficientHashing(false);
    const auto c = quiet.Encode(input.data(), bytes, pitch);
    expect(c.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff,
           "disabled session is DiagnosticOff");
    expect(!FilmScan3FullCoefficientHashesEqual(a, c),
           "DiagnosticOff frame is not a Full pass");
    expect(c.sample == a.sample, "DiagnosticOff sample bytes equal the Full sample");

    if (!ok) return 1;
    std::cout << "selftest checks=" << checks << " status=PASS\n";
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string(argv[1]) == "--self-test") return SelfTest();
        if (argc == 6 && std::string(argv[1]) == "--sequence") {
            int width, height, frames;
            EncodingQuality quality = EncodingQuality::FilmScan3;
            if (!ReadDimensions(argv, width, height, frames) || !ParseQuality(argv[5], &quality)) {
                std::cerr << "invalid sequence arguments\n";
                return 2;
            }
            return RunSequence(width, height, frames, quality) ? 0 : 1;
        }
        if (argc == 5 && std::string(argv[1]) == "--profiles") {
            int width, height, frames;
            if (!ReadDimensions(argv, width, height, frames)) {
                std::cerr << "invalid profiles arguments\n";
                return 2;
            }
            for (int q = 1; q <= 6; ++q) {
                const auto quality = static_cast<EncodingQuality>(q);
                std::cout << "profile quality=" << hypercine::EncodingQualityName(quality) << '\n';
                if (!RunSequence(width, height, frames, quality)) return 1;
            }
            return 0;
        }
        std::cerr << "usage: test_bitexact_oracle_probe --self-test | --sequence W H FRAMES QUALITY"
                     " | --profiles W H FRAMES\n";
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "probe error: " << error.what() << '\n';
        return 1;
    }
}
