// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Internal reader for one PackHighpass payload. Not a decoder entry, not a
// public API, and not a new code. The codes are the existing table17 book.
// A coefficient comes back as the cubic knot ScaleFSM would store, not as the
// value that was packed when that value sat in a gap. Zero runs stay zero.
// The lowpass plane is the raw int16 samples, not a VLC payload. A FilmScan
// sample carries the same bands plus a sized metadata blob, which the walk
// skips. This is still not a picture: prescale 2 and quantization are not
// inverted here. This standalone tree does not link the reference SDK, so
// DecodeBandRuns is not the oracle.

#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"
#include "../src/core/standalone_codebook.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using hypercine::standalone::AlignedVector;
using hypercine::standalone::ConvertBgra;
using hypercine::standalone::ConvertFilmScan3Bgra;
using hypercine::standalone::EncodeBgra;
using hypercine::standalone::FilmScan3Encoder;
using hypercine::standalone::FilmScan3Geometry;
using hypercine::standalone::QuantizeFilmScan3;
using hypercine::standalone::ForwardLevel;
using hypercine::standalone::PackHighpass;
using hypercine::standalone::Plane;
using hypercine::standalone::Quantize;
using hypercine::standalone::WaveletIsa;
using hypercine::standalone::WaveletLevel;
namespace detail = hypercine::standalone::detail;

void Fail(const std::string& message) { throw std::runtime_error(message); }

struct Node {
    int child[2] = {-1, -1};
    int kind = 0;
    int arg = 0;
};

std::vector<Node>& Trie() {
    static std::vector<Node> trie(1);
    return trie;
}

void Insert(uint32_t bits, unsigned size, int kind, int arg) {
    if (size < 1 || size > 32) Fail("code size");
    auto& trie = Trie();
    int at = 0;
    for (unsigned i = 0; i < size; ++i) {
        const int bit = static_cast<int>((bits >> (size - 1 - i)) & 1u);
        if (trie[static_cast<std::size_t>(at)].kind) Fail("code is a prefix");
        int next = trie[static_cast<std::size_t>(at)].child[bit];
        if (next < 0) {
            next = static_cast<int>(trie.size());
            trie.push_back(Node{});
            trie[static_cast<std::size_t>(at)].child[bit] = next;
        }
        at = next;
    }
    Node& node = trie[static_cast<std::size_t>(at)];
    if (node.kind || node.child[0] >= 0 || node.child[1] >= 0) Fail("code collision");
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
    const int mag = index + static_cast<int>(cubic);
    return mag > 1023 ? 1023 : mag;
}

const std::array<unsigned, 1024>& InverseCubic() {
    static const auto table = [] {
        std::array<unsigned, 1024> cubic{};
        for (unsigned i = 1; i < 256; ++i) {
            const unsigned m = std::min(
                1023u, i + static_cast<unsigned>((uint64_t{768} * i * i * i) / (256u * 256u * 256u)));
            cubic[m] = i;
        }
        unsigned previous = 0;
        for (auto& x : cubic) {
            if (x) previous = x;
            else x = previous;
        }
        return cubic;
    }();
    return table;
}

void Build() {
    static bool ready = false;
    if (ready) return;
    for (const auto& run : detail::runs17)
        Insert(run.code.bits, run.code.size, 1, static_cast<int>(run.count));
    for (unsigned index = 1; index < 256; ++index) {
        const auto& code = detail::magnitude17[index];
        const int mag = Cubic(static_cast<int>(index));
        Insert((code.bits << 1) | 0u, code.size + 1, 2, mag);
        Insert((code.bits << 1) | 1u, code.size + 1, 2, -mag);
    }
    Insert(detail::band_end17.bits, detail::band_end17.size, 3, 0);
    ready = true;
}

struct Reader {
    const uint8_t* bytes;
    std::size_t size;
    std::size_t index = 0;
    uint32_t cache = 0;
    int have = 0;
    int Bit() {
        if (!have) {
            if (index + 4 > size) Fail("truncated word");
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
    if (count < 1) Fail("empty band");
    Build();
    Reader reader{bytes, size};
    const auto& trie = Trie();
    std::vector<int16_t> out;
    out.reserve(static_cast<std::size_t>(count));
    auto symbol = [&]() -> Node {
        int at = 0;
        for (int step = 0; step < 32; ++step) {
            const int next = trie[static_cast<std::size_t>(at)].child[reader.Bit()];
            if (next < 0) Fail("unknown code");
            at = next;
            if (trie[static_cast<std::size_t>(at)].kind) return trie[static_cast<std::size_t>(at)];
        }
        Fail("code longer than 32 bits");
        return {};
    };
    while (static_cast<int>(out.size()) < count) {
        const Node node = symbol();
        if (node.kind == 3) Fail("end marker before the band was full");
        if (node.kind == 1) {
            if (static_cast<int>(out.size()) + node.arg > count) Fail("zero run past the band");
            out.insert(out.end(), static_cast<std::size_t>(node.arg), 0);
        } else {
            out.push_back(static_cast<int16_t>(node.arg));
        }
    }
    if (symbol().kind != 3) Fail("missing end marker");
    while (reader.have) {
        if (reader.Bit()) Fail("nonzero pad");
    }
    if (reader.index != size) Fail("bytes after the final word");
    return out;
}

int16_t Knot(int16_t value) {
    if (!value) return 0;
    int mag = value < 0 ? -static_cast<int>(value) : static_cast<int>(value);
    if (mag > 1023) mag = 1023;
    const int out = Cubic(static_cast<int>(InverseCubic()[static_cast<unsigned>(mag)]));
    return static_cast<int16_t>(value < 0 ? -out : out);
}

std::vector<uint8_t> Packed(const Plane& plane) {
    return PackHighpass(plane, 4 * (static_cast<std::size_t>(plane.width) * plane.height + 1));
}

void Expect(const char* name, const Plane& plane, const std::vector<int16_t>& want) {
    const auto packed = Packed(plane);
    const auto got = ReadPackedBand(packed.data(), packed.size(), plane.width * plane.height);
    if (got != want) Fail(std::string(name) + " diverged");
}

unsigned U16(const std::vector<uint8_t>& bytes, std::size_t at) {
    if (at + 2 > bytes.size()) Fail("truncated tag");
    return (unsigned{bytes[at]} << 8) | bytes[at + 1];
}
uint32_t U32(const std::vector<uint8_t>& bytes, std::size_t at) {
    return (uint32_t{U16(bytes, at)} << 16) | U16(bytes, at + 2);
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
};

SampleBands ReadSampleBands(const std::vector<uint8_t>& sample) {
    if (U32(sample, 0) != 0x00010009u || U32(sample, 4) != 0x00020003u) Fail("sample header");
    SampleBands out;
    int high_w = 0, high_h = 0, low_w = 0, low_h = 0;
    unsigned high_q = 0, low_q = 0;
    for (std::size_t at = 20; at < sample.size();) {
        const auto raw = static_cast<int16_t>(U16(sample, at));
        const unsigned tag = raw < 0 ? static_cast<unsigned>(-raw) : static_cast<unsigned>(raw);
        const unsigned value = U16(sample, at + 2);
        at += 4;
        if (tag == 27) low_w = static_cast<int>(value);
        if (tag == 28) low_h = static_cast<int>(value);
        if (tag == 34) low_q = value;
        if (tag == 49) high_w = static_cast<int>(value);
        if (tag == 50) high_h = static_cast<int>(value);
        if (tag == 53) high_q = value;
        // FilmScan writes a sized metadata blob under tag 0x4002. The following
        // words are records, not tags. Skipping them keeps the coefficient walk aligned.
        if (tag == 0x4002u) {
            const std::size_t blob = static_cast<std::size_t>(value) * 4u;
            if (at + blob > sample.size()) Fail("metadata extent");
            at += blob;
            continue;
        }
        if ((tag & 0xff00u) != 0x2000u) continue;
        const unsigned words = ((tag & 255u) << 16) | value;
        const std::size_t end = at + 4u * words;
        if (end > sample.size() || end < at + 8) Fail("band chunk extent");
        const uint32_t marker = U32(sample, at);
        Payload payload;
        if (marker == 0x00370000u) {
            if (U32(sample, end - 4) != 0x00380000u) Fail("highpass trailer");
            if (high_w < 1 || high_h < 1 || high_q < 1) Fail("highpass tags");
            payload.width = high_w;
            payload.height = high_h;
            payload.quant = high_q;
        } else if (marker == 0x00040F0Fu) {
            if (U32(sample, end - 4) != 0x00041B4Bu) Fail("lowpass trailer");
            if (low_w < 1 || low_h < 1 || low_q != 1) Fail("lowpass tags");
            payload.width = low_w;
            payload.height = low_h;
            payload.quant = low_q;
        } else {
            Fail("unknown coefficient chunk");
        }
        payload.bytes.assign(sample.begin() + static_cast<std::ptrdiff_t>(at + 4),
                              sample.begin() + static_cast<std::ptrdiff_t>(end - 4));
        (marker == 0x00040F0Fu ? out.lowpass : out.highpass).push_back(std::move(payload));
        at = end;
    }
    return out;
}

std::vector<int16_t> ReadLowpass(const uint8_t* bytes, std::size_t size, int count) {
    if (count < 1 || size != static_cast<std::size_t>(count) * 2) Fail("lowpass byte count");
    std::vector<int16_t> out(static_cast<std::size_t>(count));
    for (int i = 0; i < count; ++i) {
        const unsigned word = (unsigned{bytes[2 * i]} << 8) | bytes[2 * i + 1];
        out[static_cast<std::size_t>(i)] = static_cast<int16_t>(word);
    }
    return out;
}

std::vector<int16_t> Raw(const Plane& band) {
    std::vector<int16_t> out;
    out.reserve(static_cast<std::size_t>(band.width) * band.height);
    for (int y = 0; y < band.height; ++y)
        for (int x = 0; x < band.width; ++x)
            out.push_back(band.pixels[static_cast<std::size_t>(y) * band.stride + x]);
    return out;
}

}

int main() {
    try {
        for (int index = 1; index < 256; ++index) {
            const unsigned integer = std::min(
                1023u, static_cast<unsigned>(index) +
                           static_cast<unsigned>((uint64_t{768} * index * index * index) / (256u * 256u * 256u)));
            if (Cubic(index) != static_cast<int>(integer)) Fail("cubic formulas diverged");
        }
        for (unsigned magnitude = 1; magnitude < 1024; ++magnitude)
            if (InverseCubic()[magnitude] == 0) Fail("nonzero magnitude mapped to index 0");

        const std::vector<uint8_t> zero_bytes{0x00, 0xC4, 0x52, 0xE8, 0xC0, 0x00, 0x00, 0x00};
        Plane zeros(8, 1);
        if (Packed(zeros) != zero_bytes) Fail("frozen zero payload changed");
        if (ReadPackedBand(zero_bytes.data(), zero_bytes.size(), 8) != std::vector<int16_t>(8, 0))
            Fail("frozen zero payload did not read as zeros");

        Plane one(8, 1);
        one.pixels[0] = 1;
        const auto positive = Packed(one);
        one.pixels[0] = -1;
        const auto negative = Packed(one);
        if (positive.empty() || negative.empty() || positive[0] != 0x80 || negative[0] != 0xA0)
            Fail("frozen sign byte changed");
        one.pixels[0] = 1;
        Expect("one", one, {1, 0, 0, 0, 0, 0, 0, 0});
        one.pixels[0] = 0;
        one.pixels[3] = -1;
        Expect("negative", one, {0, 0, 0, -1, 0, 0, 0, 0});

        int gap = 0;
        int knot = 0;
        for (int magnitude = 1; magnitude <= 1023; ++magnitude) {
            const int back = Cubic(static_cast<int>(InverseCubic()[static_cast<unsigned>(magnitude)]));
            if (back != magnitude) {
                gap = magnitude;
                knot = back;
                break;
            }
        }
        if (gap == 0 || knot == gap) Fail("cubic table has no gap");
        Plane gapped(8, 1);
        gapped.pixels[2] = static_cast<int16_t>(gap);
        auto want = std::vector<int16_t>(8, 0);
        want[2] = static_cast<int16_t>(knot);
        Expect("gap", gapped, want);

        Plane saturated(8, 1);
        saturated.pixels[0] = -32768;
        const auto wide = Packed(saturated);
        saturated.pixels[0] = -1023;
        if (Packed(saturated) != wide) Fail("magnitude clamp changed");
        if (ReadPackedBand(wide.data(), wide.size(), 8)[0] != Knot(-1023)) Fail("clamped magnitude");

        Plane runs(8, 41);
        runs.pixels[320] = 1;
        want.assign(328, 0);
        want[320] = 1;
        Expect("run320", runs, want);

        Plane dense(16, 8);
        dense.stride += 8;
        dense.pixels.resize(static_cast<std::size_t>(dense.stride) * dense.height);
        std::fill(dense.pixels.begin(), dense.pixels.end(), int16_t{32767});
        want.clear();
        for (int i = 0; i < 16 * 8; ++i) {
            const int magnitude = (i * 17) % 1024;
            const int value = (i & 1) ? -magnitude : magnitude;
            dense.pixels[static_cast<std::size_t>((i / 16) * dense.stride + (i % 16))] = static_cast<int16_t>(value);
            want.push_back(Knot(static_cast<int16_t>(value)));
        }
        Expect("dense", dense, want);

        bool rejected = false;
        try {
            ReadPackedBand(positive.data(), positive.size() - 1, 8);
        } catch (const std::exception&) {
            rejected = true;
        }
        if (!rejected) Fail("truncated payload was accepted");
        auto extra = positive;
        extra.insert(extra.end(), 4, 0);
        rejected = false;
        try {
            ReadPackedBand(extra.data(), extra.size(), 8);
        } catch (const std::exception&) {
            rejected = true;
        }
        if (!rejected) Fail("trailing word was accepted");

        AlignedVector<uint8_t> image(static_cast<std::size_t>(128 * 24 * 4));
        for (int y = 0; y < 24; ++y)
            for (int x = 0; x < 128; ++x) {
                auto* pixel = image.data() + (static_cast<std::size_t>(y) * 128 + x) * 4u;
                pixel[0] = static_cast<uint8_t>(x);
                pixel[1] = static_cast<uint8_t>(y * 8);
                pixel[2] = static_cast<uint8_t>(x + y);
                pixel[3] = 255;
            }
        auto check = [](const SampleBands& bands, const hypercine::standalone::Planes& color, auto quant_of,
                        bool film_quant, const char* name) {
            if (bands.lowpass.size() != 3 || bands.highpass.size() != 27) Fail(std::string(name) + " band count");
            std::size_t high = 0;
            for (int channel = 0; channel < 3; ++channel) {
                const WaveletLevel fine = ForwardLevel(color[static_cast<std::size_t>(channel)], 0, WaveletIsa::Scalar);
                const WaveletLevel middle = ForwardLevel(fine.bands[0], 2, WaveletIsa::Scalar);
                const WaveletLevel coarse = ForwardLevel(middle.bands[0], 0, WaveletIsa::Scalar);
                const auto& low = bands.lowpass[static_cast<std::size_t>(channel)];
                if (low.width != coarse.bands[0].width || low.height != coarse.bands[0].height || low.quant != 1)
                    Fail(std::string(name) + " lowpass tags");
                if (ReadLowpass(low.bytes.data(), low.bytes.size(), low.width * low.height) != Raw(coarse.bands[0]))
                    Fail(std::string(name) + " lowpass diverged");
                const WaveletLevel* levels[] = {&fine, &middle, &coarse};
                for (int level = 2; level >= 0; --level)
                    for (int band = 1; band < 4; ++band) {
                        const auto& payload = bands.highpass[high];
                        const auto& plane = levels[level]->bands[static_cast<std::size_t>(band)];
                        const unsigned quant = quant_of(channel, level, band);
                        if (payload.quant != quant || payload.width != plane.width || payload.height != plane.height)
                            Fail(std::string(name) + " highpass tags");
                        std::vector<int16_t> want;
                        want.reserve(static_cast<std::size_t>(plane.width) * plane.height);
                        for (int row = 0; row < plane.height; ++row)
                            for (int column = 0; column < plane.width; ++column) {
                                const auto sample = plane.pixels[static_cast<std::size_t>(row) * plane.stride + column];
                                const int16_t quantized = film_quant ? QuantizeFilmScan3(sample, quant)
                                                                        : Quantize(sample, quant);
                                want.push_back(Knot(quantized));
                            }
                        const auto got = ReadPackedBand(payload.bytes.data(), payload.bytes.size(),
                                                         payload.width * payload.height);
                        if (got != want) Fail(std::string(name) + " highpass " + std::to_string(high) + " diverged");
                        ++high;
                    }
            }
        };
        const auto standalone = ReadSampleBands(EncodeBgra(image.data(), image.size(), 128, 24, 128 * 4));
        check(standalone, ConvertBgra(image.data(), image.size(), 128, 24, 128 * 4),
              [](int, int, int) { return 2u; }, false, "standalone");
        for (const auto& band : standalone.highpass)
            if (band.quant != 2) Fail("standalone quant tag");

        FilmScan3Encoder encoder(FilmScan3Geometry{128, 24});
        const auto frame = encoder.Encode(image.data(), image.size(), 128 * 4);
        const auto filmscan = ReadSampleBands(frame.sample);
        check(filmscan, ConvertFilmScan3Bgra(image.data(), image.size(), 128, 24, 128 * 4),
              [&](int channel, int level, int band) {
                  const unsigned quant = frame.tables.quant[static_cast<std::size_t>(channel * 12 + level * 4 + band)];
                  if (quant < 1) Fail("filmscan quant table");
                  return quant;
              },
              true, "filmscan");
        std::cout << "PASS experimental band reader highpass=27 lowpass=3 filmscan=1 gap=" << gap
                  << " knot=" << knot << "\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
