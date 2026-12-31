// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #47 diagnostic: replay the actual encoded wavelet bands of the
// gradient/canonical fixtures through the existing scalar 2-6 inverse and pin
// the remaining p10-plane differences at the divergent tail/border pixels.
// This is a diagnostic fixture, not a production inverse change. It makes no
// Apple, wire-contract or qualified-picture claim.
#include "hypercine/wavelet.h"
#include "../src/core/standalone_codebook.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#ifndef HYPERCINE_INVERSE_TAIL_FIXTURES
#define HYPERCINE_INVERSE_TAIL_FIXTURES "tests/fixtures"
#endif

namespace detail = hypercine::standalone::detail;

namespace {

constexpr std::size_t kMaxFixtureBytes = 1u << 20;
constexpr std::size_t kP10Bytes = 65536;
constexpr std::size_t kP10Samples = 32768;
constexpr unsigned kP10Max = 1023;

enum class FixtureId {
    kGradientPacket,
    kCanonicalPacket,
    kFlatPacket,
    kGradientP10,
    kCanonicalP10,
    kFlatP10,
};

const char* FixtureName(FixtureId id) {
    switch (id) {
        case FixtureId::kGradientPacket: return "gradient.cfhd";
        case FixtureId::kCanonicalPacket: return "canonical.cfhd";
        case FixtureId::kFlatPacket: return "flat.cfhd";
        case FixtureId::kGradientP10: return "gradient.sdk-p10";
        case FixtureId::kCanonicalP10: return "canonical.sdk-p10";
        case FixtureId::kFlatP10: return "flat.sdk-p10";
    }
    return "fixture";
}

std::string FixtureDiagnostic(const char* code, FixtureId id) {
    return std::string(code) + ":" + FixtureName(id);
}

void Require(bool ok, const std::string& message) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message.c_str());
        std::exit(1);
    }
}

// Explicit floor shift; C++17 signed right shift is implementation-defined.
int32_t FloorShift(int32_t value, unsigned shift) {
    if (value >= 0) return value >> shift;
    const int32_t magnitude = -value;
    const int32_t divisor = int32_t{1} << shift;
    return -((magnitude + divisor - 1) / divisor);
}

int16_t Saturate16(int32_t value) {
    if (value > 32767) return 32767;
    if (value < -32768) return -32768;
    return static_cast<int16_t>(value);
}

// ---------------------------------------------------------------------------
// Table-17 entropy reader for the fixture packets. Mirrors the existing
// standalone codebook data and the cubic decompanding used by the decoder.
// ---------------------------------------------------------------------------
struct Node {
    int child[2] = {-1, -1};
    int kind = 0;  // 1 = zero run, 2 = magnitude, 3 = band end
    int arg = 0;
};

std::vector<Node>& Trie() {
    static std::vector<Node> trie(1);
    return trie;
}

void Insert(uint32_t bits, unsigned size, int kind, int arg) {
    if (size < 1 || size > 32) Require(false, "invalid code size");
    auto& trie = Trie();
    int at = 0;
    for (unsigned i = 0; i < size; ++i) {
        const int bit = static_cast<int>((bits >> (size - 1 - i)) & 1u);
        if (trie[static_cast<std::size_t>(at)].kind) Require(false, "code prefix");
        int next = trie[static_cast<std::size_t>(at)].child[bit];
        if (next < 0) {
            next = static_cast<int>(trie.size());
            trie.push_back(Node{});
            trie[static_cast<std::size_t>(at)].child[bit] = next;
        }
        at = next;
    }
    Node& node = trie[static_cast<std::size_t>(at)];
    Require(!node.kind && node.child[0] < 0 && node.child[1] < 0, "code collision");
    node.kind = kind;
    node.arg = arg;
}

int Cubic(int index) {
    if (index <= 0) return 0;
    double cubic = index;
    cubic *= index;
    cubic *= index;
    cubic *= 768.0;
    cubic /= 256.0 * 256.0 * 256.0;
    const int magnitude = index + static_cast<int>(cubic);
    return magnitude > 1023 ? 1023 : magnitude;
}

void BuildCodebook() {
    static bool ready = false;
    if (ready) return;
    for (const auto& run : detail::runs17)
        Insert(run.code.bits, run.code.size, 1, static_cast<int>(run.count));
    for (unsigned index = 1; index < 256; ++index) {
        const auto& code = detail::magnitude17[index];
        const int magnitude = Cubic(static_cast<int>(index));
        Insert((code.bits << 1) | 0u, code.size + 1, 2, magnitude);
        Insert((code.bits << 1) | 1u, code.size + 1, 2, -magnitude);
    }
    Insert(detail::band_end17.bits, detail::band_end17.size, 3, 0);
    ready = true;
}

struct BitReader {
    const uint8_t* bytes;
    std::size_t size;
    std::size_t index = 0;
    uint32_t cache = 0;
    int have = 0;

    int Bit() {
        if (!have) {
            Require(index + 4 <= size, "truncated VLC word");
            cache = (uint32_t{bytes[index]} << 24) | (uint32_t{bytes[index + 1]} << 16) |
                    (uint32_t{bytes[index + 2]} << 8) | bytes[index + 3];
            index += 4;
            have = 32;
        }
        --have;
        return static_cast<int>((cache >> have) & 1u);
    }
};

std::vector<int16_t> ReadPackedBand(const uint8_t* bytes, std::size_t size, int count) {
    Require(count >= 1, "empty band");
    BuildCodebook();
    BitReader reader{bytes, size};
    const auto& trie = Trie();
    std::vector<int16_t> out;
    out.reserve(static_cast<std::size_t>(count));
    auto symbol = [&]() -> Node {
        int at = 0;
        for (int step = 0; step < 32; ++step) {
            const int next = trie[static_cast<std::size_t>(at)].child[reader.Bit()];
            Require(next >= 0, "unknown table-17 code");
            at = next;
            if (trie[static_cast<std::size_t>(at)].kind) return trie[static_cast<std::size_t>(at)];
        }
        Require(false, "table-17 code longer than 32 bits");
        return {};
    };
    while (static_cast<int>(out.size()) < count) {
        const Node node = symbol();
        Require(node.kind != 3, "early band end");
        if (node.kind == 1) {
            Require(static_cast<int>(out.size()) + node.arg <= count, "zero run past band");
            out.insert(out.end(), static_cast<std::size_t>(node.arg), 0);
        } else {
            out.push_back(static_cast<int16_t>(node.arg));
        }
    }
    Require(symbol().kind == 3, "missing band end");
    while (reader.have) Require(reader.Bit() == 0, "nonzero pad");
    Require(reader.index == size, "bytes after final word");
    return out;
}

// ---------------------------------------------------------------------------
// Fixture packet parser (three channels x ten subbands, raw lowpass, table-17
// highpass). Only the fixture format is accepted; malformed framing fails.
// ---------------------------------------------------------------------------
unsigned ReadU16(const std::vector<uint8_t>& bytes, std::size_t at) {
    Require(at + 2 <= bytes.size(), "truncated tag");
    return (unsigned{bytes[at]} << 8) | bytes[at + 1];
}

uint32_t ReadU32(const std::vector<uint8_t>& bytes, std::size_t at) {
    return (uint32_t{ReadU16(bytes, at)} << 16) | ReadU16(bytes, at + 2);
}

struct Payload {
    int width = 0;
    int height = 0;
    unsigned quant = 0;
    std::vector<uint8_t> bytes;
};

struct SampleBands {
    std::vector<Payload> lowpass;
    std::vector<Payload> highpass;
    unsigned prescale_count = 0;
    unsigned prescale_value = 0;
};

SampleBands ReadSampleBands(const std::vector<uint8_t>& sample) {
    Require(ReadU32(sample, 0) == 0x00010009u && ReadU32(sample, 4) == 0x00020003u,
            "fixture sample header");
    SampleBands out;
    int high_w = 0, high_h = 0, low_w = 0, low_h = 0;
    unsigned high_q = 0, low_q = 0;
    for (std::size_t at = 20; at < sample.size();) {
        const auto raw = static_cast<int16_t>(ReadU16(sample, at));
        const unsigned tag = raw < 0 ? unsigned(-raw) : unsigned(raw);
        const unsigned value = ReadU16(sample, at + 2);
        at += 4;
        if (tag == 27) low_w = static_cast<int>(value);
        if (tag == 28) low_h = static_cast<int>(value);
        if (tag == 34) low_q = value;
        if (tag == 49) high_w = static_cast<int>(value);
        if (tag == 50) high_h = static_cast<int>(value);
        if (tag == 53) high_q = value;
        if (tag == 83) {
            ++out.prescale_count;
            out.prescale_value = value;
        }
        if (tag == 0x4002u) {
            const std::size_t blob = std::size_t{value} * 4u;
            Require(at + blob <= sample.size(), "metadata extent");
            at += blob;
            continue;
        }
        if ((tag & 0xff00u) != 0x2000u) continue;
        const unsigned words = ((tag & 255u) << 16) | value;
        const std::size_t end = at + 4u * words;
        Require(end <= sample.size() && end >= at + 8, "band chunk extent");
        const uint32_t marker = ReadU32(sample, at);
        Payload payload;
        if (marker == 0x00370000u) {
            Require(ReadU32(sample, end - 4) == 0x00380000u, "highpass trailer");
            Require(high_w >= 1 && high_h >= 1 && high_q >= 1, "highpass tags");
            payload.width = high_w;
            payload.height = high_h;
            payload.quant = high_q;
        } else if (marker == 0x00040F0Fu) {
            Require(ReadU32(sample, end - 4) == 0x00041B4Bu, "lowpass trailer");
            Require(low_w >= 1 && low_h >= 1 && low_q == 1, "lowpass tags");
            payload.width = low_w;
            payload.height = low_h;
            payload.quant = low_q;
        } else {
            Require(false, "unknown coefficient chunk");
        }
        payload.bytes.assign(sample.begin() + static_cast<std::ptrdiff_t>(at + 4),
                             sample.begin() + static_cast<std::ptrdiff_t>(end - 4));
        (marker == 0x00040F0Fu ? out.lowpass : out.highpass).push_back(std::move(payload));
        at = end;
    }
    return out;
}

std::vector<int16_t> ReadLowpass(const uint8_t* bytes, std::size_t size, int count) {
    Require(count >= 1 && size == static_cast<std::size_t>(count) * 2,
            "lowpass byte count");
    std::vector<int16_t> out(static_cast<std::size_t>(count));
    for (int i = 0; i < count; ++i) {
        const unsigned word = (unsigned{bytes[2 * i]} << 8) | bytes[2 * i + 1];
        out[static_cast<std::size_t>(i)] = static_cast<int16_t>(word);
    }
    return out;
}

std::vector<uint8_t> ReadFile(const std::string& path, FixtureId id,
                              std::size_t expected_size, std::size_t max_size) {
    std::ifstream file(path, std::ios::binary);
    Require(bool(file), FixtureDiagnostic("fixture-open", id));
    file.seekg(0, std::ios::end);
    Require(bool(file), FixtureDiagnostic("fixture-seek", id));
    const std::streampos end = file.tellg();
    Require(end != std::streampos(-1), FixtureDiagnostic("fixture-tell", id));
    const std::streamoff length = static_cast<std::streamoff>(end);
    Require(length >= 0, FixtureDiagnostic("fixture-tell", id));
    const std::uintmax_t bounded_length = static_cast<std::uintmax_t>(length);
    Require(bounded_length <= max_size, FixtureDiagnostic("fixture-size-limit", id));
    const std::size_t size = static_cast<std::size_t>(length);
    if (expected_size) {
        Require(size == expected_size, FixtureDiagnostic("fixture-size", id));
    }
    file.seekg(0, std::ios::beg);
    Require(bool(file), FixtureDiagnostic("fixture-seek", id));
    std::vector<uint8_t> out(size);
    file.read(reinterpret_cast<char*>(out.data()), static_cast<std::streamsize>(size));
    Require(bool(file) && file.gcount() == static_cast<std::streamsize>(size),
            FixtureDiagnostic("fixture-read", id));
    return out;
}

std::vector<uint16_t> ReadP10(const std::string& path, FixtureId id) {
    const auto bytes = ReadFile(path, id, kP10Bytes, kMaxFixtureBytes);
    std::vector<uint16_t> out(kP10Samples);
    for (std::size_t i = 0; i < out.size(); ++i) {
        const uint16_t sample =
            uint16_t{bytes[2 * i]} | (uint16_t{bytes[2 * i + 1]} << 8);
        Require(sample <= kP10Max, FixtureDiagnostic("p10-range", id));
        out[i] = sample;
    }
    return out;
}

// ---------------------------------------------------------------------------
// Scalar inverse models.
// ---------------------------------------------------------------------------
struct Plane {
    int width = 0;
    int height = 0;
    int stride = 0;
    std::vector<int16_t> samples;
    Plane() = default;
    Plane(int w, int h) : width(w), height(h), stride((w + 7) & ~7),
                          samples(static_cast<std::size_t>(stride) * h, 0) {}
    int16_t At(int x, int y) const {
        return samples[static_cast<std::size_t>(y) * stride + x];
    }
    int16_t& At(int x, int y) { return samples[static_cast<std::size_t>(y) * stride + x]; }
};

Plane PlaneFromBand(const std::vector<int16_t>& values, int width, int height) {
    Require(static_cast<int>(values.size()) == width * height, "band sample count");
    Plane plane(width, height);
    for (int y = 0; y < height; ++y)
        for (int x = 0; x < width; ++x)
            plane.At(x, y) = values[static_cast<std::size_t>(y) * width + x];
    return plane;
}

Plane InverseLibrary(const Plane& ll, const Plane& lh, const Plane& hl, const Plane& hh) {
    Plane out(ll.width * 2, ll.height * 2);
    const auto status = HyperCine_InverseSpatial2D_CPU(
        ll.samples.data(), ll.stride, lh.samples.data(), lh.stride,
        hl.samples.data(), hl.stride, hh.samples.data(), hh.stride,
        ll.width, ll.height, out.samples.data(), out.stride);
    Require(status == HYPERCINE_STATUS_SUCCESS, "library inverse failed");
    return out;
}

Plane Scale4(const Plane& plane) {
    Plane out(plane.width, plane.height);
    for (int y = 0; y < plane.height; ++y) {
        for (int x = 0; x < plane.width; ++x) {
            const int value = static_cast<int>(plane.At(x, y)) * 4;
            Require(value >= -32768 && value <= 32767, "middle x4 overflow");
            out.At(x, y) = static_cast<int16_t>(value);
        }
    }
    return out;
}

// vshift_mode 0 = floor(sum/2), 1 = round half away from zero (positive odd
// sums round up, negative odd sums floor).
void InverseVerticalModel(const int16_t* lowpass, int low_stride,
                          const int16_t* highpass, int high_stride,
                          int width, int height, int16_t* dst, int dst_stride,
                          int vshift_mode) {
    for (int r = 0; r < height; ++r) {
        int16_t* even_row = dst + (2 * r) * dst_stride;
        int16_t* odd_row = dst + (2 * r + 1) * dst_stride;
        for (int x = 0; x < width; ++x) {
            int32_t even = 0;
            int32_t odd = 0;
            if (r == 0) {
                even = FloorShift(11 * int32_t(lowpass[0 * low_stride + x]) -
                                  4 * int32_t(lowpass[1 * low_stride + x]) +
                                  int32_t(lowpass[2 * low_stride + x]) + 4, 3);
                even += int32_t(highpass[0 * high_stride + x]);
                odd = FloorShift(5 * int32_t(lowpass[0 * low_stride + x]) +
                                 4 * int32_t(lowpass[1 * low_stride + x]) -
                                 int32_t(lowpass[2 * low_stride + x]) + 4, 3);
                odd -= int32_t(highpass[0 * high_stride + x]);
            } else if (r < height - 1) {
                even = FloorShift(int32_t(lowpass[(r - 1) * low_stride + x]) -
                                  int32_t(lowpass[(r + 1) * low_stride + x]) + 4, 3);
                even += int32_t(lowpass[r * low_stride + x]) +
                        int32_t(highpass[r * high_stride + x]);
                odd = FloorShift(-int32_t(lowpass[(r - 1) * low_stride + x]) +
                                 int32_t(lowpass[(r + 1) * low_stride + x]) + 4, 3);
                odd += int32_t(lowpass[r * low_stride + x]) -
                       int32_t(highpass[r * high_stride + x]);
            } else {
                even = FloorShift(5 * int32_t(lowpass[r * low_stride + x]) +
                                  4 * int32_t(lowpass[(r - 1) * low_stride + x]) -
                                  int32_t(lowpass[(r - 2) * low_stride + x]) + 4, 3);
                even += int32_t(highpass[r * high_stride + x]);
                odd = FloorShift(11 * int32_t(lowpass[r * low_stride + x]) -
                                 4 * int32_t(lowpass[(r - 1) * low_stride + x]) +
                                 int32_t(lowpass[(r - 2) * low_stride + x]) + 4, 3);
                odd -= int32_t(highpass[r * high_stride + x]);
            }
            if (vshift_mode == 1) {
                even = even >= 0 ? (even + 1) >> 1 : FloorShift(even, 1);
                odd = odd >= 0 ? (odd + 1) >> 1 : FloorShift(odd, 1);
            } else {
                even = FloorShift(even, 1);
                odd = FloorShift(odd, 1);
            }
            even_row[x] = Saturate16(even);
            odd_row[x] = Saturate16(odd);
        }
    }
}

void InverseHorizontalModel(const int16_t* lowpass, int low_stride,
                            const int16_t* highpass, int high_stride,
                            int width, int height, int16_t* dst, int dst_stride,
                            bool shift_left) {
    for (int y = 0; y < height; ++y) {
        const int16_t* low_row = lowpass + y * low_stride;
        const int16_t* high_row = highpass + y * high_stride;
        int16_t* out_row = dst + y * dst_stride;
        for (int c = 0; c < width; ++c) {
            int32_t even = 0;
            int32_t odd = 0;
            if (c == 0) {
                even = FloorShift(11 * int32_t(low_row[0]) -
                                  4 * int32_t(low_row[1]) +
                                  int32_t(low_row[2]) + 4, 3);
                even += int32_t(high_row[0]);
                odd = FloorShift(5 * int32_t(low_row[0]) +
                                 4 * int32_t(low_row[1]) -
                                 int32_t(low_row[2]) + 4, 3);
                odd -= int32_t(high_row[0]);
            } else if (c < width - 1) {
                even = FloorShift(int32_t(low_row[c - 1]) -
                                  int32_t(low_row[c + 1]) + 4, 3);
                even += int32_t(low_row[c]) + int32_t(high_row[c]);
                odd = FloorShift(-int32_t(low_row[c - 1]) +
                                 int32_t(low_row[c + 1]) + 4, 3);
                odd += int32_t(low_row[c]) - int32_t(high_row[c]);
            } else {
                even = FloorShift(5 * int32_t(low_row[c]) +
                                  4 * int32_t(low_row[c - 1]) -
                                  int32_t(low_row[c - 2]) + 4, 3);
                even += int32_t(high_row[c]);
                odd = FloorShift(11 * int32_t(low_row[c]) -
                                 4 * int32_t(low_row[c - 1]) +
                                 int32_t(low_row[c - 2]) + 4, 3);
                odd -= int32_t(high_row[c]);
            }
            if (shift_left) {
                out_row[2 * c] = Saturate16(even * 2);
                out_row[2 * c + 1] = Saturate16(odd * 2);
            } else {
                out_row[2 * c] = Saturate16(FloorShift(even, 1));
                out_row[2 * c + 1] = Saturate16(FloorShift(odd, 1));
            }
        }
    }
}

Plane InverseModel(const Plane& ll, const Plane& lh, const Plane& hl, const Plane& hh,
                   bool middle_shift_left, int middle_vshift_mode) {
    const int width = ll.width;
    const int height = ll.height * 2;
    std::vector<int16_t> horizontal_low(static_cast<std::size_t>(width) * height);
    std::vector<int16_t> horizontal_high(static_cast<std::size_t>(width) * height);
    InverseVerticalModel(ll.samples.data(), ll.stride, hl.samples.data(), hl.stride,
                         width, ll.height, horizontal_low.data(), width, middle_vshift_mode);
    InverseVerticalModel(lh.samples.data(), lh.stride, hh.samples.data(), hh.stride,
                         width, ll.height, horizontal_high.data(), width, middle_vshift_mode);
    Plane out(ll.width * 2, ll.height * 2);
    InverseHorizontalModel(horizontal_low.data(), width, horizontal_high.data(), width,
                           width, height, out.samples.data(), out.stride, middle_shift_left);
    return out;
}

enum class Model { kPostMultiply, kMiddleShift, kMiddleShiftVerticalRound };

struct StagePlanes {
    Plane final_plane;
    std::array<Plane, 3> stages;
};

struct ChannelBands {
    std::vector<int16_t> lowpass;
    int lowpass_width = 0;
    int lowpass_height = 0;
    std::array<Plane, 9> highpass;
};

struct Shape {
    int width;
    int height;
};

int BandSampleCount(int width, int height, FixtureId id) {
    Require(width >= 1 && height >= 1, FixtureDiagnostic("band-sample-count", id));
    const uint64_t count = static_cast<uint64_t>(static_cast<unsigned>(width)) *
                           static_cast<uint64_t>(static_cast<unsigned>(height));
    Require(count <= 4096u, FixtureDiagnostic("band-sample-count", id));
    return static_cast<int>(count);
}

std::vector<ChannelBands> DecodeFixtureBands(const std::string& packet_path,
                                             FixtureId id) {
    const auto sample = ReadFile(packet_path, id, 0, kMaxFixtureBytes);
    const auto bands = ReadSampleBands(sample);
    // Fixture binding: each packet must declare the 10-bit prescale table as
    // one tag 83 with value 0x2000. The frozen SDK reads that word as
    // (value >> (14 - 2 * level)) & 3, which is {0, 2, 0} for levels 1..3.
    // The replay below hard-codes the resulting middle-level prescale, so a
    // drift in this packet field must fail here before any band is replayed.
    Require(bands.prescale_count == 1,
            FixtureDiagnostic("prescale-tag83-count", id));
    Require(bands.prescale_value == 0x2000u,
            FixtureDiagnostic("prescale-tag83-value", id));
    for (int level = 0; level < 3; ++level) {
        const unsigned shift = (bands.prescale_value >> (14 - 2 * level)) & 3u;
        Require(shift == (level == 1 ? 2u : 0u),
                FixtureDiagnostic("prescale-tag83-shifts", id));
    }
    Require(bands.lowpass.size() == 3 && bands.highpass.size() == 27,
            FixtureDiagnostic("band-count", id));

    // Check the complete packet geometry before any dimension is multiplied
    // or used to allocate storage. Dimensions are 16-bit packet fields, so a
    // malformed 0xffff x 0xffff pair must fail before signed overflow can
    // occur. Both dimensions of every sibling band/channel are pinned.
    constexpr Shape kLowpassShape[3] = {{16, 16}, {8, 16}, {8, 16}};
    constexpr Shape kHighpassShape[3][3] = {
        {{16, 16}, {32, 32}, {64, 64}},
        {{8, 16}, {16, 32}, {32, 64}},
        {{8, 16}, {16, 32}, {32, 64}},
    };
    for (int ch = 0; ch < 3; ++ch) {
        const auto& lp = bands.lowpass[ch];
        Require(lp.quant == 1 && lp.width == kLowpassShape[ch].width &&
                    lp.height == kLowpassShape[ch].height,
                FixtureDiagnostic("lowpass-geometry", id));
        for (int level = 0; level < 3; ++level) {
            for (int sibling = 0; sibling < 3; ++sibling) {
                const auto& hp = bands.highpass[ch * 9 + level * 3 + sibling];
                Require(hp.quant == 2 && hp.width == kHighpassShape[ch][level].width &&
                            hp.height == kHighpassShape[ch][level].height,
                        FixtureDiagnostic("highpass-geometry", id));
            }
        }
    }

    std::vector<ChannelBands> channels(3);
    for (int ch = 0; ch < 3; ++ch) {
        const auto& lp = bands.lowpass[ch];
        channels[ch].lowpass_width = lp.width;
        channels[ch].lowpass_height = lp.height;
        channels[ch].lowpass = ReadLowpass(lp.bytes.data(), lp.bytes.size(),
                                           BandSampleCount(lp.width, lp.height, id));
        for (int hb = 0; hb < 9; ++hb) {
            const auto& hp = bands.highpass[ch * 9 + hb];
            auto values = ReadPackedBand(hp.bytes.data(), hp.bytes.size(),
                                         BandSampleCount(hp.width, hp.height, id));
            for (int16_t& value : values)
                value = static_cast<int16_t>(static_cast<int>(value) *
                                             static_cast<int>(hp.quant));
            channels[ch].highpass[hb] = PlaneFromBand(values, hp.width, hp.height);
        }
    }
    return channels;
}

StagePlanes ReconstructChannel(const ChannelBands& channel, Model model) {
    StagePlanes result;
    Plane current = PlaneFromBand(channel.lowpass, channel.lowpass_width,
                                  channel.lowpass_height);
    for (int level = 0; level < 3; ++level) {
        const Plane& lh = channel.highpass[level * 3 + 0];
        const Plane& hl = channel.highpass[level * 3 + 1];
        const Plane& hh = channel.highpass[level * 3 + 2];
        if (model == Model::kPostMultiply) {
            current = InverseLibrary(current, lh, hl, hh);
            if (level == 1) current = Scale4(current);
        } else {
            const bool middle = level == 1;
            const int vshift = (model == Model::kMiddleShiftVerticalRound && middle) ? 1 : 0;
            current = InverseModel(current, lh, hl, hh, middle, vshift);
        }
        result.stages[static_cast<std::size_t>(level)] = current;
    }
    result.final_plane = std::move(current);
    return result;
}

struct Stats {
    long samples = 0;
    long mismatches = 0;
    int max_abs = 0;
    long positive = 0;
    long negative = 0;
    long hist[4] = {0, 0, 0, 0};
};

int ClampP10(int value) {
    if (value < 0) return 0;
    if (value > 1023) return 1023;
    return value;
}

void RequireP10Access(const std::vector<uint16_t>& sdk, int plane_offset,
                      int width, int height) {
    Require(plane_offset >= 0 && width >= 1 && height >= 1, "p10 extent");
    const uint64_t offset = static_cast<uint64_t>(static_cast<unsigned>(plane_offset));
    const uint64_t count = static_cast<uint64_t>(static_cast<unsigned>(width)) *
                           static_cast<uint64_t>(static_cast<unsigned>(height));
    const uint64_t available = static_cast<uint64_t>(sdk.size());
    Require(offset <= available && count <= available - offset, "p10 extent");
}

int ExpectedP10(const std::vector<uint16_t>& sdk, std::size_t index) {
    Require(index < sdk.size(), "p10 extent");
    return sdk[index];
}

Stats ComparePlane(const Plane& plane, const std::vector<uint16_t>& sdk,
                   int plane_offset) {
    RequireP10Access(sdk, plane_offset, plane.width, plane.height);
    Stats stats;
    const int width = plane.width;
    const int height = plane.height;
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const int actual = ClampP10(plane.At(x, y));
            const int expected = ExpectedP10(
                sdk, static_cast<std::size_t>(plane_offset) +
                         static_cast<std::size_t>(y) * width + x);
            const int diff = actual - expected;
            ++stats.samples;
            if (diff == 0) continue;
            ++stats.mismatches;
            if (diff > 0) ++stats.positive;
            else ++stats.negative;
            const int magnitude = diff < 0 ? -diff : diff;
            if (magnitude > stats.max_abs) stats.max_abs = magnitude;
            if (magnitude <= 3) ++stats.hist[magnitude];
        }
    }
    return stats;
}

int PixelDiff(const Plane& plane, const std::vector<uint16_t>& sdk,
              int plane_offset, int x, int y) {
    RequireP10Access(sdk, plane_offset, plane.width, plane.height);
    Require(x >= 0 && x < plane.width && y >= 0 && y < plane.height,
            "pixel extent");
    const int actual = ClampP10(plane.At(x, y));
    const int expected = ExpectedP10(
        sdk, static_cast<std::size_t>(plane_offset) +
                 static_cast<std::size_t>(y) * plane.width + x);
    return actual - expected;
}

void RequireStats(const Stats& stats, long mismatches, int max_abs,
                  long positive, long negative,
                  long hist1, long hist2, long hist3,
                  const std::string& label) {
    Require(stats.mismatches == mismatches, label + " mismatch count");
    Require(stats.max_abs == max_abs, label + " max abs");
    Require(stats.positive == positive && stats.negative == negative,
            label + " signed split");
    Require(stats.hist[1] == hist1, label + " hist1");
    Require(stats.hist[2] == hist2, label + " hist2");
    Require(stats.hist[3] == hist3, label + " hist3");
}

}  // namespace

int main(int argc, char** argv) {
    const std::string root = argc > 1 ? argv[1] : std::string(HYPERCINE_INVERSE_TAIL_FIXTURES);
    const std::string fixtures = root + "/standalone";
    const std::string oracle = root + "/windows-oracle";

    const auto gradient_sdk =
        ReadP10(oracle + "/gradient.sdk-p10", FixtureId::kGradientP10);
    const auto gradient_bands =
        DecodeFixtureBands(fixtures + "/gradient.cfhd", FixtureId::kGradientPacket);
    // The fixture's actual lowpass and band geometry, not a synthetic stand-in.
    Require(gradient_bands[0].lowpass_width == 16 && gradient_bands[0].lowpass_height == 16,
            "gradient Y lowpass geometry");
    Require(gradient_bands[0].lowpass[0] == 2302, "gradient Y lowpass sample 0");
    Require(gradient_bands[0].highpass[0].width == 16 &&
            gradient_bands[0].highpass[3].width == 32 &&
            gradient_bands[0].highpass[6].width == 64,
            "gradient Y highpass pyramid geometry");

    const auto gradient_base = ReconstructChannel(gradient_bands[0], Model::kPostMultiply);
    const auto gradient_shift = ReconstructChannel(gradient_bands[0], Model::kMiddleShift);
    const auto gradient_round =
        ReconstructChannel(gradient_bands[0], Model::kMiddleShiftVerticalRound);

    const Stats base = ComparePlane(gradient_base.final_plane, gradient_sdk, 0);
    RequireStats(base, 8217, 3, 409, 7808, 7922, 293, 2, "gradient Y post-multiply");
    Require(PixelDiff(gradient_base.final_plane, gradient_sdk, 0, 65, 46) == -3,
            "post-multiply Y tail pixel (46,65)");
    Require(PixelDiff(gradient_base.final_plane, gradient_sdk, 0, 0, 62) == -3,
            "post-multiply Y tail pixel (62,0)");

    const Stats shift = ComparePlane(gradient_shift.final_plane, gradient_sdk, 0);
    RequireStats(shift, 5074, 2, 520, 4554, 5043, 31, 0, "gradient Y middle shift");

    // The tail columns x >= 96 and border columns retain their own counts.
    long tail_mismatches = 0;
    long left_border_mismatches = 0;
    long right_border_mismatches = 0;
    for (int y = 0; y < 128; ++y) {
        for (int x = 96; x < 128; ++x)
            tail_mismatches += PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y) != 0;
        for (int x = 0; x < 2; ++x)
            left_border_mismatches += PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y) != 0;
        for (int x = 126; x < 128; ++x)
            right_border_mismatches += PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y) != 0;
    }
    Require(tail_mismatches == 1229, "gradient Y tail x>=96 mismatch count");
    Require(left_border_mismatches == 80, "gradient Y left border 0..1 mismatch count");
    Require(right_border_mismatches == 96, "gradient Y right border 126..127 mismatch count");
    long base_tail_mismatches = 0;
    for (int y = 0; y < 128; ++y)
        for (int x = 96; x < 128; ++x)
            base_tail_mismatches +=
                PixelDiff(gradient_base.final_plane, gradient_sdk, 0, x, y) != 0;
    Require(base_tail_mismatches == 1994,
            "gradient Y post-multiply tail x>=96 mismatch count");

    // The 14 max-2 tail pixels (x >= 96) under the middle-shift model. All are
    // -2 there, so the SDK plane is above the model by two counts.
    const std::array<std::pair<int, int>, 14> tail_outliers{{
        {16, 110}, {48, 115}, {72, 127}, {73, 127}, {74, 127}, {86, 127},
        {87, 127}, {98, 98}, {98, 99}, {104, 127}, {106, 127}, {113, 127},
        {127, 123}, {127, 127},
    }};
    for (const auto& pixel : tail_outliers) {
        const int x = pixel.second;
        const int y = pixel.first;
        Require(PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y) == -2,
                "gradient Y tail max-2 pixel");
    }
    long tail_max_two = 0;
    for (int y = 0; y < 128; ++y)
        for (int x = 96; x < 128; ++x)
            tail_max_two +=
                std::abs(PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y)) == 2;
    Require(tail_max_two == 14, "gradient Y tail max-2 pixel count");

    // The six left-border x = 0 max-2 pixels (y, x); complete set for x = 0.
    const std::array<std::pair<int, int>, 6> left_edge_max_two{{
        {28, 0}, {61, 0}, {62, 0}, {71, 0}, {95, 0}, {102, 0},
    }};
    for (const auto& pixel : left_edge_max_two) {
        const int y = pixel.first;
        const int x = pixel.second;
        Require(std::abs(PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y)) == 2,
                "gradient Y left-edge max-2 pixel (y,x)");
    }
    long left_edge_max_two_count = 0;
    for (int y = 0; y < 128; ++y)
        left_edge_max_two_count +=
            std::abs(PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, 0, y)) == 2;
    Require(left_edge_max_two_count == 6,
            "gradient Y left-edge max-2 pixel count");

    long max_two_total = 0;
    for (int y = 0; y < 128; ++y)
        for (int x = 0; x < 128; ++x)
            max_two_total += std::abs(PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y)) == 2;
    Require(max_two_total == 31, "gradient Y max-2 pixel count");

    // Cross-tab the post-multiply and middle-shift models against the SDK.
    long both_match = 0, both_miss = 0, shift_only_match = 0, base_only_match = 0;
    long same_output_but_wrong = 0, different_output = 0;
    for (int y = 0; y < 128; ++y) {
        for (int x = 0; x < 128; ++x) {
            const bool base_ok = PixelDiff(gradient_base.final_plane, gradient_sdk, 0, x, y) == 0;
            const bool shift_ok = PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y) == 0;
            if (base_ok && shift_ok) ++both_match;
            else if (!base_ok && !shift_ok) ++both_miss;
            else if (shift_ok) ++shift_only_match;
            else ++base_only_match;
            if (!shift_ok) {
                const int base_value = ClampP10(gradient_base.final_plane.At(x, y));
                const int shift_value = ClampP10(gradient_shift.final_plane.At(x, y));
                if (base_value == shift_value) ++same_output_but_wrong;
                else ++different_output;
            }
        }
    }
    Require(both_match == 7695 && both_miss == 4602 &&
            shift_only_match == 3615 && base_only_match == 472,
            "gradient Y base/shift cross-tab");
    Require(same_output_but_wrong == 4325 && different_output == 749,
            "gradient Y residual attribution");

    // Diagnostic rounding change at the middle-level vertical final /2 only:
    // round half away from zero instead of floor. No production change.
    const Stats round = ComparePlane(gradient_round.final_plane, gradient_sdk, 0);
    RequireStats(round, 3081, 2, 1581, 1500, 3075, 6, 0,
                 "gradient Y middle shift + vertical round");
    long fixed_tail = 0, lowered_tail = 0;
    long fixed_max_two = 0;
    for (int y = 0; y < 128; ++y) {
        for (int x = 0; x < 128; ++x) {
            if (std::abs(PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y)) == 2 &&
                PixelDiff(gradient_round.final_plane, gradient_sdk, 0, x, y) == 0)
                ++fixed_max_two;
        }
    }
    Require(fixed_max_two == 21, "max-2 pixels fixed by middle vertical rounding");
    for (const auto& pixel : tail_outliers) {
        const int x = pixel.second;
        const int y = pixel.first;
        const int diff = PixelDiff(gradient_round.final_plane, gradient_sdk, 0, x, y);
        if (diff == 0) ++fixed_tail;
        else if (diff == -1) ++lowered_tail;
        else Require(false, "unexpected tail pixel under middle vertical rounding");
    }
    Require(fixed_tail == 11 && lowered_tail == 3,
            "tail max-2 pixels fixed by middle vertical rounding");
    Require(PixelDiff(gradient_round.final_plane, gradient_sdk, 0, 110, 16) == -1,
            "residual -1 tail pixel (16,110)");
    Require(PixelDiff(gradient_round.final_plane, gradient_sdk, 0, 123, 127) == -1,
            "residual -1 tail pixel (127,123)");
    Require(PixelDiff(gradient_round.final_plane, gradient_sdk, 0, 127, 127) == -1,
            "residual -1 tail pixel (127,127)");

    // Whole-plane transition counts for the diagnostic vertical rounding.
    long fixed_total = 0, introduced_total = 0;
    for (int y = 0; y < 128; ++y) {
        for (int x = 0; x < 128; ++x) {
            const int shift_diff =
                PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, x, y);
            const int round_diff =
                PixelDiff(gradient_round.final_plane, gradient_sdk, 0, x, y);
            if (shift_diff != 0 && round_diff == 0) ++fixed_total;
            if (shift_diff == 0 && round_diff != 0) ++introduced_total;
        }
    }
    Require(fixed_total == 4110 && introduced_total == 2117,
            "gradient Y vertical-round fixed/introduced counts");

    // Intermediate-value witness for a right-border tail outlier (72,127):
    // the middle stage plane is identical at the coarsest level, and the 3x3
    // middle-plane neighborhood feeding this output changes with vertical
    // rounding. These are actual inverse intermediate values, not derivatives.
    const Plane& middle_base = gradient_shift.stages[1];
    const Plane& middle_round = gradient_round.stages[1];
    const std::array<int, 9> expected_base_middle{{2498, 2490, 2486,
                                                   2486, 2488, 2488,
                                                   2474, 2486, 2498}};
    const std::array<int, 9> expected_round_middle{{2500, 2490, 2486,
                                                    2486, 2490, 2492,
                                                    2472, 2486, 2502}};
    std::size_t slot = 0;
    for (int row = 35; row <= 37; ++row) {
        for (int col = 61; col <= 63; ++col) {
            Require(middle_base.At(col, row) == expected_base_middle[slot],
                    "middle-plane base intermediate");
            Require(middle_round.At(col, row) == expected_round_middle[slot],
                    "middle-plane rounded intermediate");
            ++slot;
        }
    }
    long coarsest_differences = 0;
    const Plane& coarsest_base = gradient_shift.stages[0];
    const Plane& coarsest_round = gradient_round.stages[0];
    Require(coarsest_base.width == 32 && coarsest_base.height == 32,
            "coarsest intermediate geometry");
    for (int y = 0; y < 32; ++y)
        for (int x = 0; x < 32; ++x)
            coarsest_differences += coarsest_base.At(x, y) != coarsest_round.At(x, y);
    Require(coarsest_differences == 0,
            "middle vertical rounding must not alter the coarsest stage");
    Require(PixelDiff(gradient_shift.final_plane, gradient_sdk, 0, 127, 72) == -2,
            "tail pixel (72,127) middle shift");
    Require(PixelDiff(gradient_round.final_plane, gradient_sdk, 0, 127, 72) == 0,
            "tail pixel (72,127) after middle vertical rounding");
    Require(ClampP10(gradient_shift.final_plane.At(127, 72)) == 622,
            "tail pixel (72,127) middle-shift absolute value");
    Require(ClampP10(gradient_round.final_plane.At(127, 72)) == 624,
            "tail pixel (72,127) vertical-round absolute value");
    Require(ExpectedP10(gradient_sdk, static_cast<std::size_t>(72) * 128 + 127) == 624,
            "tail pixel (72,127) SDK absolute value");

    // Canonical Y shows the same shape, and the same diagnostic rounding moves
    // it much closer. Chroma is included as a second-plane sanity check.
    const auto canonical_sdk =
        ReadP10(oracle + "/canonical.sdk-p10", FixtureId::kCanonicalP10);
    const auto canonical_bands =
        DecodeFixtureBands(fixtures + "/canonical.cfhd", FixtureId::kCanonicalPacket);
    const auto canonical_base = ReconstructChannel(canonical_bands[0], Model::kPostMultiply);
    const auto canonical_shift = ReconstructChannel(canonical_bands[0], Model::kMiddleShift);
    const auto canonical_round =
        ReconstructChannel(canonical_bands[0], Model::kMiddleShiftVerticalRound);
    const Stats canonical_base_stats = ComparePlane(canonical_base.final_plane, canonical_sdk, 0);
    const Stats canonical_shift_stats = ComparePlane(canonical_shift.final_plane, canonical_sdk, 0);
    const Stats canonical_round_stats = ComparePlane(canonical_round.final_plane, canonical_sdk, 0);
    Require(canonical_base_stats.mismatches == 8250 && canonical_base_stats.max_abs == 3 &&
            canonical_base_stats.positive == 355 && canonical_base_stats.negative == 7895,
            "canonical Y post-multiply");
    Require(canonical_shift_stats.mismatches == 5104 && canonical_shift_stats.max_abs == 2 &&
            canonical_shift_stats.positive == 454 && canonical_shift_stats.negative == 4650,
            "canonical Y middle shift");
    Require(canonical_round_stats.mismatches == 1352 && canonical_round_stats.max_abs == 2 &&
            canonical_round_stats.positive == 679 && canonical_round_stats.negative == 673,
            "canonical Y middle shift + vertical round");
    const auto canonical_cb_shift =
        ReconstructChannel(canonical_bands[2], Model::kMiddleShift);
    const Stats canonical_cb_shift_stats =
        ComparePlane(canonical_cb_shift.final_plane, canonical_sdk, 16384);
    Require(canonical_cb_shift_stats.mismatches == 2232 &&
            canonical_cb_shift_stats.max_abs == 2,
            "canonical Cb middle shift");
    const auto canonical_cb_round =
        ReconstructChannel(canonical_bands[2], Model::kMiddleShiftVerticalRound);
    const Stats canonical_cb_stats = ComparePlane(canonical_cb_round.final_plane, canonical_sdk, 16384);
    Require(canonical_cb_stats.mismatches == 32 && canonical_cb_stats.max_abs == 1 &&
            canonical_cb_stats.positive == 15 && canonical_cb_stats.negative == 17,
            "canonical Cb middle shift + vertical round");

    // Flat stays exact for every model (its highpass bands are zero).
    const auto flat_sdk = ReadP10(oracle + "/flat.sdk-p10", FixtureId::kFlatP10);
    const auto flat_bands =
        DecodeFixtureBands(fixtures + "/flat.cfhd", FixtureId::kFlatPacket);
    for (int ch = 0; ch < 3; ++ch) {
        const auto flat_base = ReconstructChannel(flat_bands[ch], Model::kPostMultiply);
        const auto flat_shift = ReconstructChannel(flat_bands[ch], Model::kMiddleShift);
        const int offset = ch == 0 ? 0 : (ch == 1 ? 24576 : 16384);
        Require(ComparePlane(flat_base.final_plane, flat_sdk, offset).mismatches == 0,
                "flat post-multiply plane exact");
        Require(ComparePlane(flat_shift.final_plane, flat_sdk, offset).mismatches == 0,
                "flat middle-shift plane exact");
    }

    std::printf("PASS: inverse plane tail diagnostic "
                "(gradient Y base=8217/3 shift=5074/2 vertical-round=3081/2; "
                "canonical Y base=8250/3 shift=5104/2 vertical-round=1352/2; "
                "tail max-2 pixels=14, actual band and intermediate values)\n");
    return 0;
}
