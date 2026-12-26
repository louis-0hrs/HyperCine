// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Internal reader for one PackHighpass payload. Not a decoder entry, not a
// public API, and not a new code. The codes are the existing table17 book.
// A coefficient comes back as the cubic knot ScaleFSM would store, not as the
// value that was packed when that value sat in a gap. Zero runs stay zero.
// The lowpass plane is the raw int16 samples, not a VLC payload. A FilmScan
// sample carries the same bands plus a sized metadata blob, which the walk
// skips. The existing CPU inverse then consumes the cubic knots and that
// lowpass. Those planes match the same inverse of the forward coefficients
// after the same quantizer and knot. They are not the source samples. The
// FilmScan planes then go through the same BGRA search the reconstruct test
// already uses. That search is not a decoder entry. Samples outside the
// 0..1024 code range are counted. Where the experimental Metal chain is
// compiled, its snapshots must match these CPU planes. Odd-pixel chroma stays
// unresolved. The derived code matches ConvertFilmScan3Bgra on the whole
// 8-bit cube: luma is 64..939 and the even-pixel chroma that is actually
// stored is Cr 64..957, Cb 64..959. Every odd pixel in that cube disagrees
// with the stored chroma. The exact map is injective, so a borrowed triple
// that lands in the image is a different pixel, not a collision. The
// existing search was run on that map. On the pinned stride it returns
// the other pixel, or no pixel. A hit there is still the wrong pixel. A reconstructed 1920x1080
// code is counted against that image. None of these reconstructed
// triples is in it. The prescale-2 inverse, before quantization, is
// counted separately. Neither count is a picture. Prescale 2 still does not return the source. The same
// walk runs for all six session qualities. The wavelet stays the 0,2,0
// prescale chain; only the quant tables change. A second frame is
// deterministic noise, so the 27 payloads are dense, and it uses the same
// checks. A 1920x1080 noise frame repeats the plane checks only. Its BGRA
// search is not run, and a skipped search is not a picture. That session then encodes a second
// frame, so the rate limiter can change the table. This standalone
// tree does not link the reference SDK, so DecodeBandRuns is not the oracle. A broken packet must be rejected,
// not parsed.

#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"
#if defined(HYPERCINE_EXPERIMENTAL_METAL_CHAIN)
#include "metal_inverse_experimental.h"
#endif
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


// Tag -80 is the session quality, written before the first sized chunk.
// The value is the enum 1..6. A missing or repeated tag is not that profile.
void ExpectQualityTag(const std::vector<uint8_t>& sample, unsigned quality) {
    int seen = 0;
    for (std::size_t at = 0; at + 4 <= sample.size(); at += 4) {
        const auto raw = static_cast<int16_t>(U16(sample, at));
        const unsigned tag = raw < 0 ? static_cast<unsigned>(-raw) : static_cast<unsigned>(raw);
        const unsigned value = U16(sample, at + 2);
        if ((tag & 0xff00u) == 0x2000u) break;
        if (tag != 80u) continue;
        if (value != quality) Fail("quality tag value");
        ++seen;
    }
    if (seen != 1) Fail("quality tag missing");
}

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

void RequireReject(const std::vector<uint8_t>& sample, const char* reason) {
    try {
        ReadSampleBands(sample);
    } catch (const std::exception& error) {
        if (std::string(error.what()).find(reason) == std::string::npos)
            Fail(std::string("rejected for the wrong reason: ") + error.what());
        return;
    }
    Fail(std::string("accepted a broken packet: ") + reason);
}

struct ChunkAt {
    std::size_t header = 0;
    std::size_t begin = 0;
    std::size_t end = 0;
};

// Same tag walk as the reader. 0x2100 and 0x2200 stay ordinary tags. Only a
// high byte of 0x20 is a band chunk, and 0x4002 is the metadata blob.
ChunkAt FindChunk(const std::vector<uint8_t>& sample, uint32_t marker) {
    for (std::size_t at = 20; at + 4 <= sample.size();) {
        const auto raw = static_cast<int16_t>(U16(sample, at));
        const unsigned tag = raw < 0 ? static_cast<unsigned>(-raw) : static_cast<unsigned>(raw);
        const unsigned value = U16(sample, at + 2);
        at += 4;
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
        if (U32(sample, at) == marker) return ChunkAt{at - 4, at, end};
        at = end;
    }
    Fail("coefficient chunk not found");
    return {};
}

std::size_t FindMetadata(const std::vector<uint8_t>& sample) {
    for (std::size_t at = 20; at + 4 <= sample.size();) {
        const auto raw = static_cast<int16_t>(U16(sample, at));
        const unsigned tag = raw < 0 ? static_cast<unsigned>(-raw) : static_cast<unsigned>(raw);
        const unsigned value = U16(sample, at + 2);
        const std::size_t header = at;
        at += 4;
        if (tag == 0x4002u) return header;
        if ((tag & 0xff00u) != 0x2000u) continue;
        const unsigned words = ((tag & 255u) << 16) | value;
        at += 4u * words;
    }
    Fail("metadata tag not found");
    return 0;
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

Plane FromSamples(int width, int height, const std::vector<int16_t>& samples) {
    if (width < 1 || height < 1 || static_cast<int>(samples.size()) != width * height)
        Fail("plane sample count");
    Plane plane(width, height);
    for (int y = 0; y < height; ++y)
        for (int x = 0; x < width; ++x)
            plane.pixels[static_cast<std::size_t>(y) * plane.stride + x] =
                samples[static_cast<std::size_t>(y) * static_cast<std::size_t>(width) + x];
    return plane;
}

Plane InverseOnce(const Plane& ll, const Plane& lh, const Plane& hl, const Plane& hh) {
    if (ll.width != lh.width || ll.width != hl.width || ll.width != hh.width ||
        ll.height != lh.height || ll.height != hl.height || ll.height != hh.height)
        Fail("inverse band shape");
    Plane dst(ll.width * 2, ll.height * 2);
    if (HyperCine_InverseSpatial2D_CPU(
            ll.pixels.data(), ll.stride, lh.pixels.data(), lh.stride,
            hl.pixels.data(), hl.stride, hh.pixels.data(), hh.stride,
            ll.width, ll.height, dst.pixels.data(), dst.stride) != HYPERCINE_STATUS_SUCCESS)
        Fail("CPU inverse failed");
    return dst;
}

// Highpass order is the packet order: coarse, then middle, then fine, and
// LH, HL, HH inside each level. Level 0 is the only one with a host lowpass.
Plane InverseThree(Plane current, const std::vector<Plane>& high) {
    if (high.size() != 9) Fail("inverse needs nine highpass bands");
    for (int level = 0; level < 3; ++level) {
        const Plane& lh = high[static_cast<std::size_t>(level * 3)];
        const Plane& hl = high[static_cast<std::size_t>(level * 3 + 1)];
        const Plane& hh = high[static_cast<std::size_t>(level * 3 + 2)];
        if (lh.width != current.width || hl.width != current.width || hh.width != current.width ||
            lh.height != current.height || hl.height != current.height || hh.height != current.height)
            Fail("inverse level shape");
        current = InverseOnce(current, lh, hl, hh);
    }
    return current;
}

std::size_t ActiveDiffer(const Plane& a, const Plane& b) {
    if (a.width != b.width || a.height != b.height) Fail("reconstructed shape diverged");
    std::size_t n = 0;
    for (int y = 0; y < a.height; ++y)
        for (int x = 0; x < a.width; ++x)
            if (a.pixels[static_cast<std::size_t>(y) * a.stride + x] !=
                b.pixels[static_cast<std::size_t>(y) * b.stride + x])
                ++n;
    return n;
}

int MaxAbs(const Plane& a, const Plane& b) {
    if (a.width != b.width || a.height != b.height) Fail("reconstructed shape diverged");
    int max_abs = 0;
    for (int y = 0; y < a.height; ++y)
        for (int x = 0; x < a.width; ++x) {
            const int delta = a.pixels[static_cast<std::size_t>(y) * a.stride + x] -
                              b.pixels[static_cast<std::size_t>(y) * b.stride + x];
            const int abs_delta = delta < 0 ? -delta : delta;
            if (abs_delta > max_abs) max_abs = abs_delta;
        }
    return max_abs;
}


int Term(int pixel, int coeff) {
    const long long product = static_cast<long long>(pixel) * coeff;
    if (product >= 0) return static_cast<int>(product / 512);
    return static_cast<int>(-(((-product) + 511) / 512));
}

int Code(int r, int g, int b, int c0, int c1, int c2, int offset) {
    const int value = Term(r, c0) + Term(g, c1) + Term(b, c2);
    const int scaled = 4 * value + offset;
    return scaled >= 0 ? scaled / 16 : -(((-scaled) + 15) / 16);
}

int Luma(int r, int g, int b) { return Code(r, g, b, 1499, 5029, 507, 1024); }
int CrOf(int r, int g, int b) { return Code(r, g, b, 3596, -3268, -327, 8192); }
int CbOf(int r, int g, int b) { return Code(r, g, b, -827, -2768, 3596, 8192); }

struct Rgb { int r = 0, g = 0, b = 0; int hits = 0; };

std::array<std::vector<int>, 400> BluesForLumaNeed() {
    std::array<std::vector<int>, 400> table;
    for (int b = 0; b < 256; ++b) {
        const int need = Term(b, 507);
        if (need < 0 || need >= static_cast<int>(table.size())) Fail("luma term left the table");
        table[static_cast<std::size_t>(need)].push_back(b);
    }
    return table;
}

// Same search as the reconstruct test. Not a new color converter.
Rgb InvertCode(int y, int cr, int cb, const std::array<std::vector<int>, 400>& blues) {
    int hits = 0;
    Rgb found;
    for (int extra = 0; extra < 4; ++extra) {
        const int value = 4 * (y - 64) + extra;
        for (int r = 0; r < 256; ++r) {
            const int red = Term(r, 1499);
            for (int g = 0; g < 256; ++g) {
                const int need = value - red - Term(g, 5029);
                if (need < 0 || need >= static_cast<int>(blues.size())) continue;
                for (int b : blues[static_cast<std::size_t>(need)]) {
                    if (CrOf(r, g, b) != cr || CbOf(r, g, b) != cb || Luma(r, g, b) != y) continue;
                    ++hits;
                    found = Rgb{r, g, b, 1};
                    if (hits > 1) return Rgb{0, 0, 0, 2};
                }
            }
        }
    }
    return hits == 1 ? found : Rgb{};
}

struct Picture {
    std::vector<uint8_t> bgra;
    std::size_t unresolved = 0;
    std::size_t absent = 0;
    std::size_t ambiguous = 0;
};

Picture ToBgra(const Plane& y, const Plane& cr, const Plane& cb, const std::array<std::vector<int>, 400>& blues) {
    if (cr.width * 2 != y.width || cb.width != cr.width || cr.height != y.height || cb.height != y.height)
        Fail("reconstructed color planes are not 4:2:2");
    Picture out;
    out.bgra.assign(static_cast<std::size_t>(y.width) * y.height * 4u, 0);
    for (int row = 0; row < y.height; ++row) {
        const int image_row = y.height - 1 - row;
        for (int x = 0; x < y.width; ++x) {
            const int chroma_x = x / 2;
            const Rgb rgb = InvertCode(
                y.pixels[static_cast<std::size_t>(row) * y.stride + x],
                cr.pixels[static_cast<std::size_t>(row) * cr.stride + chroma_x],
                cb.pixels[static_cast<std::size_t>(row) * cb.stride + chroma_x], blues);
            auto* pixel = out.bgra.data() + (static_cast<std::size_t>(image_row) * y.width + x) * 4u;
            if (rgb.hits != 1) {
                ++out.unresolved;
                if (rgb.hits == 0) ++out.absent;
                else ++out.ambiguous;
                continue;
            }
            pixel[0] = static_cast<uint8_t>(rgb.b);
            pixel[1] = static_cast<uint8_t>(rgb.g);
            pixel[2] = static_cast<uint8_t>(rgb.r);
            pixel[3] = 255;
        }
    }
    return out;
}

std::size_t ImageDiffer(const std::vector<uint8_t>& a, const std::vector<uint8_t>& b) {
    if (a.size() != b.size()) Fail("image size diverged");
    std::size_t n = 0;
    for (std::size_t i = 0; i < a.size(); i += 4)
        if (a[i] != b[i] || a[i + 1] != b[i + 1] || a[i + 2] != b[i + 2] || a[i + 3] != b[i + 3]) ++n;
    return n;
}


struct Span {
    int min = 32767;
    int max = -32768;
    std::size_t below = 0;
    std::size_t above = 0;
};

void Accumulate(Span& span, const Plane& plane) {
    for (int y = 0; y < plane.height; ++y)
        for (int x = 0; x < plane.width; ++x) {
            const int sample = plane.pixels[static_cast<std::size_t>(y) * plane.stride + x];
            if (sample < span.min) span.min = sample;
            if (sample > span.max) span.max = sample;
            if (sample < 0) ++span.below;
            if (sample > 1024) ++span.above;
        }
}

#if defined(HYPERCINE_EXPERIMENTAL_METAL_CHAIN)
// Same packet planes the CPU inverse just consumed. Level 0 is the only host
// lowpass. Later lowpasses stay on the device. Not a second kernel.
void MetalAgrees(const Plane& low, const std::vector<Plane>& high, const char* name) {
    if (high.size() != 9) Fail(std::string(name) + " metal bands");
    std::vector<Plane> cpu;
    std::vector<Plane> snaps;
    cpu.reserve(3);
    snaps.reserve(3);
    Plane current = low;
    for (int level = 0; level < 3; ++level) {
        const Plane& lh = high[static_cast<std::size_t>(level * 3)];
        const Plane& hl = high[static_cast<std::size_t>(level * 3 + 1)];
        const Plane& hh = high[static_cast<std::size_t>(level * 3 + 2)];
        if (level > 0) {
            const Plane& previous = high[static_cast<std::size_t>((level - 1) * 3)];
            if (lh.width != previous.width * 2 || lh.height != previous.height * 2)
                Fail(std::string(name) + " metal level did not double");
        }
        current = InverseOnce(current, lh, hl, hh);
        cpu.push_back(current);
        snaps.push_back(Plane(current.width, current.height));
    }
    hypercine::detail::MetalInverseChainLevel levels[3] = {};
    for (int level = 0; level < 3; ++level) {
        const Plane& lh = high[static_cast<std::size_t>(level * 3)];
        const Plane& hl = high[static_cast<std::size_t>(level * 3 + 1)];
        const Plane& hh = high[static_cast<std::size_t>(level * 3 + 2)];
        auto& slot = levels[level];
        if (level == 0) {
            slot.ll = low.pixels.data();
            slot.ll_stride = low.stride;
        }
        slot.lh = lh.pixels.data();
        slot.lh_stride = lh.stride;
        slot.hl = hl.pixels.data();
        slot.hl_stride = hl.stride;
        slot.hh = hh.pixels.data();
        slot.hh_stride = hh.stride;
        slot.width = lh.width;
        slot.height = lh.height;
        slot.snapshot = snaps[static_cast<std::size_t>(level)].pixels.data();
        slot.snapshot_stride = snaps[static_cast<std::size_t>(level)].stride;
    }
    if (hypercine::detail::MetalInverseExperimentalChain(levels, 3) != HYPERCINE_STATUS_SUCCESS)
        Fail(std::string(name) + " Metal chain failed");
    for (int level = 0; level < 3; ++level)
        if (ActiveDiffer(snaps[static_cast<std::size_t>(level)], cpu[static_cast<std::size_t>(level)]))
            Fail(std::string(name) + " Metal stage " + std::to_string(level) + " diverged");
}
#endif

const std::vector<uint64_t>& ExactOwners() {
    static const std::vector<uint64_t> owners = [] {
        std::vector<uint64_t> out;
        out.reserve(16'777'216);
        for (int n = 0; n < 16777216; ++n) {
            const int r = n & 255;
            const int g = (n >> 8) & 255;
            const int b = (n >> 16) & 255;
            const uint32_t key = (static_cast<uint32_t>(Luma(r, g, b)) << 20) |
                                 (static_cast<uint32_t>(CrOf(r, g, b)) << 10) |
                                 static_cast<uint32_t>(CbOf(r, g, b));
            out.push_back((static_cast<uint64_t>(key) << 32) | static_cast<uint32_t>(n));
        }
        std::sort(out.begin(), out.end());
        return out;
    }();
    return owners;
}

int OwnerOf(int y_code, int cr, int cb) {
    if (y_code < 0 || cr < 0 || cb < 0 || y_code > 1023 || cr > 1023 || cb > 1023) return -1;
    const uint32_t key = (static_cast<uint32_t>(y_code) << 20) |
                         (static_cast<uint32_t>(cr) << 10) |
                         static_cast<uint32_t>(cb);
    const auto& owners = ExactOwners();
    const auto it = std::lower_bound(owners.begin(), owners.end(), static_cast<uint64_t>(key) << 32);
    if (it == owners.end() || (*it >> 32) != key) return -1;
    return static_cast<int>(*it & 0xffffffffu);
}

struct Report {
    std::size_t source_gap = 0;
    std::size_t code_source = 0;
    std::size_t code_false = 0;
    std::size_t code_absent = 0;
    std::size_t loss_source = 0;
    std::size_t loss_false = 0;
    std::size_t loss_absent = 0;
    std::size_t loss_recovered = 0;
    std::size_t loss_neighbor = 0;
    std::size_t loss_stranger = 0;
    std::size_t loss_even = 0;
    std::size_t loss_odd = 0;
    std::size_t loss_search_agree = 0;
    std::size_t loss_search_wrong = 0;
    std::size_t loss_search_none = 0;
    std::size_t loss_search_many = 0;
    std::vector<int> loss_hits;
    int max_abs = 0;
    int unquant_max_abs = 0;
    std::size_t quant_gap = 0;
    int quant_max_abs = 0;
    std::size_t bgra_source_gap = 0;
    std::size_t bgra_even_gap = 0;
    std::size_t bgra_odd_gap = 0;
    std::size_t bgra_unresolved = 0;
    std::size_t bgra_absent = 0;
    std::size_t bgra_ambiguous = 0;
    std::size_t unquant_absent = 0;
    std::size_t unquant_ambiguous = 0;
    Span code;
    Span unquant_code;
};

// Values reproduced by the independent Linux x86_64 verification. Counts and
// code windows that come from integer arithmetic and a fixed table are pinned
// exactly. MaxAbs and quant-shift maxima are bounded instead of pinned by
// equality: they are maxima over a whole plane, and only one platform has
// reproduced them so far. The limits sit above every reproduced value.
struct ExpectedMetrics {
    const char* label;
    std::size_t source_gap;
    std::size_t quant_gap;
    int code_min;
    int code_max;
    bool picture;
    int table_changed;
};

void ExpectMetrics(const Report& report, const ExpectedMetrics& want) {
    const std::string label = want.label;
    if (report.source_gap != want.source_gap)
        Fail(label + " source_gap " + std::to_string(report.source_gap) + " != " +
             std::to_string(want.source_gap));
    if (report.quant_gap != want.quant_gap)
        Fail(label + " quant_gap " + std::to_string(report.quant_gap) + " != " +
             std::to_string(want.quant_gap));
    if (report.code.min != want.code_min || report.code.max != want.code_max)
        Fail(label + " code window " + std::to_string(report.code.min) + ".." +
             std::to_string(report.code.max) + " != " + std::to_string(want.code_min) + ".." +
             std::to_string(want.code_max));
    if (report.code.below || report.code.above)
        Fail(label + " reconstructed code left 0..1024: " + std::to_string(report.code.below) +
             " below, " + std::to_string(report.code.above) + " above");
    if (report.max_abs > 900)
        Fail(label + " max_abs above bound 900: " + std::to_string(report.max_abs));
    if (report.quant_max_abs > 650)
        Fail(label + " quant_max_abs above bound 650: " + std::to_string(report.quant_max_abs));
    if (want.picture) {
        if (report.bgra_absent != 3072 || report.bgra_ambiguous != 0 ||
            report.bgra_unresolved != 3072 || report.bgra_source_gap != 3072 ||
            report.bgra_even_gap != 1536 || report.bgra_odd_gap != 1536)
            Fail(label + " BGRA search counts changed");
    } else {
        if (report.bgra_source_gap || report.bgra_even_gap || report.bgra_odd_gap ||
            report.bgra_unresolved || report.bgra_absent || report.bgra_ambiguous)
            Fail(label + " skipped BGRA search reported a picture");
    }
}

// The production convert is the reference. Four 2048x2048 frames cover
// every 8-bit triple once. Chroma is written from the even pixel only.
void CheckForwardImage() {
    constexpr int kWidth = 2048;
    constexpr int kHeight = 2048;
    constexpr int kFrames = 4;
    const std::size_t pixels = static_cast<std::size_t>(kWidth) * static_cast<std::size_t>(kHeight);
    const std::size_t stride = static_cast<std::size_t>(kWidth) * 4u;
    AlignedVector<uint8_t> image(stride * static_cast<std::size_t>(kHeight));
    int y_min = 100000, y_max = -100000;
    int cr_min = 100000, cr_max = -100000, cb_min = 100000, cb_max = -100000;
    long long lost = 0;
    std::vector<uint64_t> owners;
    std::vector<uint64_t> borrowed;
    owners.reserve(16'777'216);
    borrowed.reserve(8'388'608);
    const auto pack = [](int y_code, int cr, int cb) {
        return (static_cast<uint32_t>(y_code) << 20) |
               (static_cast<uint32_t>(cr) << 10) |
               static_cast<uint32_t>(cb);
    };
    for (int frame = 0; frame < kFrames; ++frame) {
        const int base = frame * static_cast<int>(pixels);
        for (int y = 0; y < kHeight; ++y) {
            auto* row = image.data() + static_cast<std::size_t>(kHeight - 1 - y) * stride;
            for (int x = 0; x < kWidth; ++x) {
                const int n = base + y * kWidth + x;
                auto* pixel = row + static_cast<std::size_t>(x) * 4u;
                pixel[0] = static_cast<uint8_t>((n >> 16) & 255);
                pixel[1] = static_cast<uint8_t>((n >> 8) & 255);
                pixel[2] = static_cast<uint8_t>(n & 255);
                pixel[3] = 255;
            }
        }
        const auto planes = ConvertFilmScan3Bgra(image.data(), image.size(), kWidth, kHeight, stride);
        for (int y = 0; y < kHeight; ++y) {
            for (int x = 0; x < kWidth; ++x) {
                const int n = base + y * kWidth + x;
                const int r = n & 255;
                const int g = (n >> 8) & 255;
                const int b = (n >> 16) & 255;
                const int y_code = planes[0].pixels[static_cast<std::size_t>(y) * planes[0].stride + x];
                if (y_code != Luma(r, g, b)) Fail("production luma diverged from the derived code");
                y_min = std::min(y_min, y_code);
                y_max = std::max(y_max, y_code);
                const int chroma_x = x / 2;
                const int cr = planes[1].pixels[static_cast<std::size_t>(y) * planes[1].stride + chroma_x];
                const int cb = planes[2].pixels[static_cast<std::size_t>(y) * planes[2].stride + chroma_x];
                const int even = (x & 1) ? n - 1 : n;
                const int er = even & 255;
                const int eg = (even >> 8) & 255;
                const int eb = (even >> 16) & 255;
                if (cr != CrOf(er, eg, eb) || cb != CbOf(er, eg, eb))
                    Fail("production chroma diverged from the even pixel");
                const uint32_t exact = pack(y_code, CrOf(r, g, b), CbOf(r, g, b));
                owners.push_back((static_cast<uint64_t>(exact) << 32) | static_cast<uint32_t>(n));
                if (x & 1) {
                    if (cr == CrOf(r, g, b) && cb == CbOf(r, g, b))
                        Fail("odd pixel chroma survived 4:2:2");
                    const uint32_t stored = pack(y_code, cr, cb);
                    borrowed.push_back((static_cast<uint64_t>(stored) << 32) | static_cast<uint32_t>(n));
                    ++lost;
                } else {
                    cr_min = std::min(cr_min, cr);
                    cr_max = std::max(cr_max, cr);
                    cb_min = std::min(cb_min, cb);
                    cb_max = std::max(cb_max, cb);
                }
            }
        }
    }
    if (lost != 8388608) Fail("odd chroma loss changed");
    if (y_min != 64 || y_max != 939 || cr_min != 64 || cr_max != 957 || cb_min != 64 || cb_max != 959)
        Fail("8-bit CG709 image bounds changed");
    std::sort(owners.begin(), owners.end());
    for (std::size_t i = 1; i < owners.size(); ++i)
        if ((owners[i] >> 32) == (owners[i - 1] >> 32))
            Fail("CG709 codes are not injective");
    const auto owner_of = [&](uint32_t key) {
        const uint64_t needle = static_cast<uint64_t>(key) << 32;
        const auto it = std::lower_bound(owners.begin(), owners.end(), needle);
        if (it == owners.end() || (*it >> 32) != key) return -1;
        return static_cast<int>(*it & 0xffffffffu);
    };
    long long absent = 0, false_hit = 0, self = 0;
    for (uint64_t item : borrowed) {
        const int odd = static_cast<int>(item & 0xffffffffu);
        const int who = owner_of(static_cast<uint32_t>(item >> 32));
        if (who < 0) ++absent;
        else {
            ++false_hit;
            if (who == odd) ++self;
        }
    }
    if (owners.size() != 16777216 || false_hit != 2211839 || absent != 6176769 || self != 0)
        Fail("borrowed odd-pixel image changed");
    const auto blues = BluesForLumaNeed();
    int search_exact = 0;
    for (int i = 0; i < 64; ++i) {
        const int n = i * 262144;
        const int r = n & 255;
        const int g = (n >> 8) & 255;
        const int b = (n >> 16) & 255;
        const Rgb hit = InvertCode(Luma(r, g, b), CrOf(r, g, b), CbOf(r, g, b), blues);
        const int found = (hit.b << 16) | (hit.g << 8) | hit.r;
        if (hit.hits != 1 || found != n) Fail("exact CG709 search missed its pixel");
        ++search_exact;
    }
    int search_false = 0, search_absent = 0;
    for (int n = 1; n < 16777216; n += 8192) {
        const int r = n & 255;
        const int g = (n >> 8) & 255;
        const int b = (n >> 16) & 255;
        const int even = n - 1;
        const int er = even & 255;
        const int eg = (even >> 8) & 255;
        const int eb = (even >> 16) & 255;
        const int y_code = Luma(r, g, b);
        const int cr = CrOf(er, eg, eb);
        const int cb = CbOf(er, eg, eb);
        const int who = owner_of(pack(y_code, cr, cb));
        const Rgb hit = InvertCode(y_code, cr, cb, blues);
        const int found = (hit.b << 16) | (hit.g << 8) | hit.r;
        if (who < 0) {
            if (hit.hits != 0) Fail("absent borrowed code searched as a pixel");
            ++search_absent;
        } else if (hit.hits != 1 || found != who || found == n) {
            Fail("borrowed search did not return the other pixel");
        } else {
            ++search_false;
        }
    }
    if (search_exact != 64 || search_false != 1025 || search_absent != 1023)
        Fail("CG709 search sample changed");
}

}  // namespace

int main() {
    try {
        CheckForwardImage();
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
        if (gap != 28 || knot != 27) Fail("cubic gap changed");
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
                        bool film_quant, const uint8_t* bgra, std::size_t bgra_bytes, const char* name,
                        bool search_picture, bool search_hits) -> Report {
            if (bands.lowpass.size() != 3 || bands.highpass.size() != 27) Fail(std::string(name) + " band count");
            Report report;
            std::size_t high = 0;
            std::vector<Plane> exact_planes;
            std::vector<Plane> loss_planes;
            std::vector<Plane> packet_planes;
            for (int channel = 0; channel < 3; ++channel) {
                std::vector<Plane> packet_high;
                std::vector<Plane> knot_high;
                const Plane& source_plane = color[static_cast<std::size_t>(channel)];
                // Same LH/HL/HH order as the packet. Two prescale-0 levels
                // return when the sum fits in int16. A third level can
                // saturate, so it is not the guard. A swapped band fails here.
                const WaveletLevel exact_fine = ForwardLevel(source_plane, 0, WaveletIsa::Scalar);
                const WaveletLevel exact_middle = ForwardLevel(exact_fine.bands[0], 0, WaveletIsa::Scalar);
                const Plane exact = InverseOnce(
                    InverseOnce(exact_middle.bands[0], exact_middle.bands[1], exact_middle.bands[2],
                                exact_middle.bands[3]),
                    exact_fine.bands[1], exact_fine.bands[2], exact_fine.bands[3]);
                if (ActiveDiffer(exact, source_plane))
                    Fail(std::string(name) + " prescale-0 chain did not return");
                const WaveletLevel fine = ForwardLevel(source_plane, 0, WaveletIsa::Scalar);
                const WaveletLevel middle = ForwardLevel(fine.bands[0], 2, WaveletIsa::Scalar);
                const WaveletLevel coarse = ForwardLevel(middle.bands[0], 0, WaveletIsa::Scalar);
                Plane loss = InverseOnce(coarse.bands[0], coarse.bands[1], coarse.bands[2], coarse.bands[3]);
                loss = InverseOnce(loss, middle.bands[1], middle.bands[2], middle.bands[3]);
                loss = InverseOnce(loss, fine.bands[1], fine.bands[2], fine.bands[3]);
                if (!ActiveDiffer(loss, source_plane))
                    Fail(std::string(name) + " prescale-2 stage matched its source");
                report.unquant_max_abs = std::max(report.unquant_max_abs, MaxAbs(loss, source_plane));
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
                        packet_high.push_back(FromSamples(payload.width, payload.height, got));
                        knot_high.push_back(FromSamples(plane.width, plane.height, want));
                        ++high;
                    }
                const Plane packet_low = FromSamples(
                    low.width, low.height, ReadLowpass(low.bytes.data(), low.bytes.size(), low.width * low.height));
                const Plane from_packet = InverseThree(packet_low, packet_high);
#if defined(HYPERCINE_EXPERIMENTAL_METAL_CHAIN)
                MetalAgrees(packet_low, packet_high, name);
#endif
                const Plane from_forward = InverseThree(
                    FromSamples(coarse.bands[0].width, coarse.bands[0].height, Raw(coarse.bands[0])),
                    knot_high);
                if (ActiveDiffer(from_packet, from_forward))
                    Fail(std::string(name) + " packet inverse diverged from the quantized forward");
                if (from_packet.width != source_plane.width || from_packet.height != source_plane.height)
                    Fail(std::string(name) + " inverse size");
                report.source_gap += ActiveDiffer(from_packet, source_plane);
                report.max_abs = std::max(report.max_abs, MaxAbs(from_packet, source_plane));
                report.quant_gap += ActiveDiffer(from_packet, loss);
                report.quant_max_abs = std::max(report.quant_max_abs, MaxAbs(from_packet, loss));
                if (film_quant) {
                    Accumulate(report.code, from_packet);
                    Accumulate(report.unquant_code, loss);
                    Span source_code;
                    Accumulate(source_code, source_plane);
                    if (source_code.below || source_code.above) Fail("source left the 0..1024 code range");
                    exact_planes.push_back(exact);
                    loss_planes.push_back(loss);
                    packet_planes.push_back(from_packet);
                }
            }
            if (film_quant && (report.code.below || report.code.above))
                Fail(std::string(name) + " reconstructed code left 0..1024");
            if (!report.source_gap) Fail(std::string(name) + " reconstruction matched the source planes");
            if (film_quant) {
                if (packet_planes.size() != 3) Fail(std::string(name) + " color planes");
                const Plane& y_plane = packet_planes[0];
                const Plane& cr_plane = packet_planes[1];
                const Plane& cb_plane = packet_planes[2];
                const Plane& src_y = color[0];
                const Plane& src_cr = color[1];
                const Plane& src_cb = color[2];
                if (cr_plane.width * 2 != y_plane.width || cb_plane.width != cr_plane.width)
                    Fail(std::string(name) + " class shape");
                for (int row = 0; row < y_plane.height; ++row) {
                    for (int x = 0; x < y_plane.width; ++x) {
                        const int chroma_x = x / 2;
                        const int y_code = y_plane.pixels[static_cast<std::size_t>(row) * y_plane.stride + x];
                        const int cr = cr_plane.pixels[static_cast<std::size_t>(row) * cr_plane.stride + chroma_x];
                        const int cb = cb_plane.pixels[static_cast<std::size_t>(row) * cb_plane.stride + chroma_x];
                        const int source_y = src_y.pixels[static_cast<std::size_t>(row) * src_y.stride + x];
                        const int source_cr = src_cr.pixels[static_cast<std::size_t>(row) * src_cr.stride + chroma_x];
                        const int source_cb = src_cb.pixels[static_cast<std::size_t>(row) * src_cb.stride + chroma_x];
                        const bool encoded = y_code == source_y && cr == source_cr && cb == source_cb;
                        const int who = OwnerOf(y_code, cr, cb);
                        if (encoded) {
                            if (who < 0) Fail(std::string(name) + " encoded triple left the exact image");
                            ++report.code_source;
                        } else if (who >= 0) {
                            ++report.code_false;
                        } else {
                            ++report.code_absent;
                        }
                    }
                }
                const std::size_t class_pixels =
                    static_cast<std::size_t>(y_plane.width) * static_cast<std::size_t>(y_plane.height);
                if (report.code_source + report.code_false + report.code_absent != class_pixels)
                    Fail(std::string(name) + " code class count");
                if (report.code_source || report.code_false)
                    Fail(std::string(name) + " reconstructed triple landed in the exact image");
                if (loss_planes.size() != 3) Fail(std::string(name) + " loss planes");
                const Plane& loss_y = loss_planes[0];
                const Plane& loss_cr = loss_planes[1];
                const Plane& loss_cb = loss_planes[2];
                if (loss_y.width != y_plane.width || loss_cr.width != cr_plane.width || loss_cb.width != cb_plane.width)
                    Fail(std::string(name) + " loss shape");
                for (int row = 0; row < loss_y.height; ++row) {
                    for (int x = 0; x < loss_y.width; ++x) {
                        const int chroma_x = x / 2;
                        const int y_code = loss_y.pixels[static_cast<std::size_t>(row) * loss_y.stride + x];
                        const int cr = loss_cr.pixels[static_cast<std::size_t>(row) * loss_cr.stride + chroma_x];
                        const int cb = loss_cb.pixels[static_cast<std::size_t>(row) * loss_cb.stride + chroma_x];
                        const int source_y = src_y.pixels[static_cast<std::size_t>(row) * src_y.stride + x];
                        const int source_cr = src_cr.pixels[static_cast<std::size_t>(row) * src_cr.stride + chroma_x];
                        const int source_cb = src_cb.pixels[static_cast<std::size_t>(row) * src_cb.stride + chroma_x];
                        const bool encoded = y_code == source_y && cr == source_cr && cb == source_cb;
                        const int who = OwnerOf(y_code, cr, cb);
                        if (encoded) {
                            if (who < 0) Fail(std::string(name) + " prescale-2 triple left the exact image");
                            ++report.loss_source;
                        } else if (who >= 0) {
                            ++report.loss_false;
                            report.loss_hits.push_back(row * loss_y.width + x);
                            if (x & 1) ++report.loss_odd;
                            else ++report.loss_even;
                            if (search_hits) {
                                static const auto blues = BluesForLumaNeed();
                                const Rgb hit = InvertCode(y_code, cr, cb, blues);
                                const int found = (hit.b << 16) | (hit.g << 8) | hit.r;
                                if (hit.hits == 1 && found == who) ++report.loss_search_agree;
                                else if (hit.hits == 0) ++report.loss_search_none;
                                else if (hit.hits > 1) ++report.loss_search_many;
                                else ++report.loss_search_wrong;
                            }
                            if (bgra) {
                                const int image_row = loss_y.height - 1 - row;
                                const auto* pixel = bgra + (static_cast<std::size_t>(image_row) * loss_y.width + x) * 4u;
                                const int source_index = (int(pixel[0]) << 16) | (int(pixel[1]) << 8) | int(pixel[2]);
                                if (who == source_index) {
                                    ++report.loss_recovered;
                                } else if (x & 1) {
                                    const auto* even = pixel - 4;
                                    const int even_index = (int(even[0]) << 16) | (int(even[1]) << 8) | int(even[2]);
                                    if (who == even_index) ++report.loss_neighbor;
                                    else ++report.loss_stranger;
                                } else {
                                    ++report.loss_stranger;
                                }
                            }
                        } else {
                            ++report.loss_absent;
                        }
                    }
                }
                if (report.loss_source + report.loss_false + report.loss_absent != class_pixels)
                    Fail(std::string(name) + " prescale-2 class count");
            }
            if (!film_quant || !search_picture) return report;
            if (packet_planes.size() != 3 || !bgra ||
                bgra_bytes != static_cast<std::size_t>(packet_planes[0].width) * packet_planes[0].height * 4u)
                Fail("filmscan picture bytes");
            if (exact_planes.size() != 3 || loss_planes.size() != 3) Fail("picture planes");
            const auto blues = BluesForLumaNeed();
            const auto exact_picture = ToBgra(exact_planes[0], exact_planes[1], exact_planes[2], blues);
            const auto loss_picture = ToBgra(loss_planes[0], loss_planes[1], loss_planes[2], blues);
            const auto packet_picture = ToBgra(packet_planes[0], packet_planes[1], packet_planes[2], blues);
            const int width = packet_planes[0].width;
            const int height = packet_planes[0].height;
            for (int index : report.loss_hits) {
                const int x = index % width;
                const int row = index / width;
                const int image_row = height - 1 - row;
                const auto* pixel = loss_picture.bgra.data() +
                                    (static_cast<std::size_t>(image_row) * width + x) * 4u;
                const int y_code = loss_planes[0].pixels[static_cast<std::size_t>(row) * loss_planes[0].stride + x];
                const int cr = loss_planes[1].pixels[static_cast<std::size_t>(row) * loss_planes[1].stride + x / 2];
                const int cb = loss_planes[2].pixels[static_cast<std::size_t>(row) * loss_planes[2].stride + x / 2];
                const int who = OwnerOf(y_code, cr, cb);
                if (pixel[3] != 255) {
                    ++report.loss_search_none;
                    continue;
                }
                const int found = (int(pixel[0]) << 16) | (int(pixel[1]) << 8) | int(pixel[2]);
                if (found == who) ++report.loss_search_agree;
                else ++report.loss_search_wrong;
            }
            std::size_t even_miss = 0;
            for (int y = 0; y < height; ++y)
                for (int x = 0; x < width; x += 2) {
                    const auto at = (static_cast<std::size_t>(y) * width + x) * 4u;
                    if (exact_picture.bgra[at] != bgra[at] || exact_picture.bgra[at + 1] != bgra[at + 1] ||
                        exact_picture.bgra[at + 2] != bgra[at + 2])
                        ++even_miss;
                }
            if (even_miss) Fail("prescale-0 even pixels did not return: " + std::to_string(even_miss));
            // Odd pixels share the neighboring chroma, so a code can have no
            // 8-bit triple. Even pixels of the prescale-0 chain must return.
            if (!exact_picture.unresolved) Fail("4:2:2 odd pixels were all resolved");
            report.bgra_source_gap = ImageDiffer(packet_picture.bgra, std::vector<uint8_t>(bgra, bgra + bgra_bytes));
            report.bgra_unresolved = packet_picture.unresolved;
            report.bgra_absent = packet_picture.absent;
            report.bgra_ambiguous = packet_picture.ambiguous;
            report.unquant_absent = loss_picture.absent;
            report.unquant_ambiguous = loss_picture.ambiguous;
            // An unresolved pixel is stored as zeros. A source pixel that is
            // also zero in RGB is not a decoded match.
            for (int y = 0; y < height; ++y)
                for (int x = 0; x < width; ++x) {
                    const auto at = (static_cast<std::size_t>(y) * width + x) * 4u;
                    const bool resolved = packet_picture.bgra[at + 3] == 255;
                    const bool miss = !resolved || packet_picture.bgra[at] != bgra[at] ||
                                      packet_picture.bgra[at + 1] != bgra[at + 1] ||
                                      packet_picture.bgra[at + 2] != bgra[at + 2];
                    if (miss) (x & 1 ? report.bgra_odd_gap : report.bgra_even_gap) += 1;
                }
            if (!report.bgra_source_gap) Fail("packet picture matched the source");
            return report;
        };
        const auto standalone = ReadSampleBands(EncodeBgra(image.data(), image.size(), 128, 24, 128 * 4));
        const auto standalone_gap = check(standalone, ConvertBgra(image.data(), image.size(), 128, 24, 128 * 4),
              [](int, int, int) { return 2u; }, false, nullptr, 0, "standalone", false, false);
        for (const auto& band : standalone.highpass)
            if (band.quant != 2) Fail("standalone quant tag");

        struct QualityCase {
            hypercine::EncodingQuality quality;
            const char* name;
            const char* label;
            const char* frame2_label = nullptr;
        };
        struct Other {
            const char* label;
            Report report;
        };
        struct Frame2 {
            const char* label = nullptr;
            Report report;
            int table_changed = 0;
        };
        struct Batch {
            Report filmscan;
            std::vector<uint8_t> filmscan_sample;
            std::vector<Other> others;
            std::vector<Frame2> frame2;
        };
        // FilmScan3 keeps the historical check name. The other five are the
        // same reader and the same prescale chain, with that profile's table.
        const QualityCase cases[] = {
            {hypercine::EncodingQuality::Low, "low", "low"},
            {hypercine::EncodingQuality::Medium, "medium", "medium"},
            {hypercine::EncodingQuality::High, "high", "high"},
            {hypercine::EncodingQuality::FilmScan1, "filmscan1", "filmscan1"},
            {hypercine::EncodingQuality::FilmScan2, "filmscan2", "filmscan2"},
            {hypercine::EncodingQuality::FilmScan3, "filmscan", "filmscan3"},
        };
        const QualityCase noise_cases[] = {
            {hypercine::EncodingQuality::Low, "noise low", "noise_low"},
            {hypercine::EncodingQuality::Medium, "noise medium", "noise_medium"},
            {hypercine::EncodingQuality::High, "noise high", "noise_high"},
            {hypercine::EncodingQuality::FilmScan1, "noise filmscan1", "noise_filmscan1"},
            {hypercine::EncodingQuality::FilmScan2, "noise filmscan2", "noise_filmscan2"},
            {hypercine::EncodingQuality::FilmScan3, "noise", "noise_filmscan3"},
        };
        auto run = [&](const uint8_t* pixels, std::size_t bytes, int width, int height,
                       const hypercine::standalone::Planes& planes, const QualityCase* begin,
                       const QualityCase* end, bool search_picture, bool second_frame) {
            Batch batch;
            std::array<unsigned, 36> first_quant{};
            bool saw_quant = false;
            bool quant_differs = false;
            for (const QualityCase* item = begin; item != end; ++item) {
                FilmScan3Encoder encoder(FilmScan3Geometry{width, height});
                encoder.SetSessionQuality(item->quality);
                const auto frame = encoder.Encode(pixels, bytes, static_cast<std::size_t>(width) * 4u);
                if (encoder.session_quality() != item->quality) Fail("session quality did not stick");
                ExpectQualityTag(frame.sample, static_cast<unsigned>(static_cast<int>(item->quality)));
                if (!saw_quant) {
                    first_quant = frame.tables.quant;
                    saw_quant = true;
                } else if (frame.tables.quant != first_quant) {
                    quant_differs = true;
                }
                const auto bands = ReadSampleBands(frame.sample);
                if (bands.highpass[6].width != width / 2 || bands.highpass[6].height != height / 2)
                    Fail(std::string(item->name) + " fine band extent");
                if (bands.lowpass[0].width != width / 8 || bands.lowpass[0].height != height / 8)
                    Fail(std::string(item->name) + " lowpass extent");
                const auto gap = check(bands, planes,
                      [&](int channel, int level, int band) {
                          const unsigned quant =
                              frame.tables.quant[static_cast<std::size_t>(channel * 12 + level * 4 + band)];
                          if (quant < 1) Fail(std::string(item->name) + " quant table");
                          return quant;
                      },
                      true, pixels, bytes, item->name, search_picture, !search_picture && item == begin);
                if (item->quality == hypercine::EncodingQuality::FilmScan3) {
                    batch.filmscan = gap;
                    batch.filmscan_sample = frame.sample;
                } else {
                    batch.others.push_back(Other{item->label, gap});
                }
                if (!second_frame) continue;
                if (!item->frame2_label) Fail("frame2 label");
                if (encoder.state().frame_index != 1) Fail(std::string(item->name) + " frame index");
                const auto second = encoder.Encode(pixels, bytes, static_cast<std::size_t>(width) * 4u);
                if (encoder.state().frame_index != 2) Fail(std::string(item->name) + " second frame index");
                if (encoder.session_quality() != item->quality) Fail("session quality changed");
                if (second.sample == frame.sample) Fail(std::string(item->name) + " second packet matched the first");
                ExpectQualityTag(second.sample, static_cast<unsigned>(static_cast<int>(item->quality)));
                const auto second_bands = ReadSampleBands(second.sample);
                if (second_bands.highpass[6].width != width / 2 || second_bands.highpass[6].height != height / 2)
                    Fail(std::string(item->name) + " frame2 fine band extent");
                const std::string second_name = std::string(item->name) + " frame2";
                const auto gap2 = check(second_bands, planes,
                      [&](int channel, int level, int band) {
                          const unsigned quant =
                              second.tables.quant[static_cast<std::size_t>(channel * 12 + level * 4 + band)];
                          if (quant < 1) Fail(second_name + " quant table");
                          return quant;
                      },
                      true, pixels, bytes, second_name.c_str(), false, false);
                const bool changed = second.tables.quant != frame.tables.quant;
                if (!changed && (gap2.source_gap != gap.source_gap || gap2.max_abs != gap.max_abs ||
                                 gap2.quant_gap != gap.quant_gap || gap2.quant_max_abs != gap.quant_max_abs ||
                                 gap2.code.min != gap.code.min || gap2.code.max != gap.code.max ||
                                 gap2.code.below != gap.code.below || gap2.code.above != gap.code.above))
                    Fail(second_name + " unchanged table changed the planes");
                batch.frame2.push_back(Frame2{item->frame2_label, gap2, changed ? 1 : 0});
            }
            if (!quant_differs) Fail("session quality did not change the quant table");
            if (batch.others.size() != 5 || batch.filmscan_sample.empty()) Fail("quality count");
            if (second_frame && batch.frame2.size() != 6) Fail("frame2 count");
            return batch;
        };
        const auto color = ConvertFilmScan3Bgra(image.data(), image.size(), 128, 24, 128 * 4);
        const auto smooth = run(image.data(), image.size(), 128, 24, color, cases, cases + 6, true, false);
        const Report filmscan_gap = smooth.filmscan;
        const auto& others = smooth.others;

        AlignedVector<uint8_t> noise(image.size());
        uint32_t rng = 0x6d2b79f5u;
        for (int i = 0; i < 128 * 24; ++i) {
            auto* pixel = noise.data() + static_cast<std::size_t>(i) * 4u;
            for (int channel = 0; channel < 3; ++channel) {
                rng ^= rng << 13;
                rng ^= rng >> 17;
                rng ^= rng << 5;
                pixel[channel] = static_cast<uint8_t>(rng >> 24);
            }
            pixel[3] = 255;
        }
        const auto noise_color = ConvertFilmScan3Bgra(noise.data(), noise.size(), 128, 24, 128 * 4);
        const auto noise_batch = run(noise.data(), noise.size(), 128, 24, noise_color, noise_cases,
                                     noise_cases + 6, true, false);
        if (noise_batch.filmscan_sample == smooth.filmscan_sample)
            Fail("noise packet matched the smooth packet");

        constexpr int hd_width = 1920;
        constexpr int hd_height = 1080;
        AlignedVector<uint8_t> hd(static_cast<std::size_t>(hd_width) * hd_height * 4u);
        uint32_t hd_rng = 0x00c0ffeeu;
        for (int i = 0; i < hd_width * hd_height; ++i) {
            auto* pixel = hd.data() + static_cast<std::size_t>(i) * 4u;
            for (int channel = 0; channel < 3; ++channel) {
                hd_rng ^= hd_rng << 13;
                hd_rng ^= hd_rng >> 17;
                hd_rng ^= hd_rng << 5;
                pixel[channel] = static_cast<uint8_t>(hd_rng >> 24);
            }
            pixel[3] = 255;
        }
        const QualityCase hd_cases[] = {
            {hypercine::EncodingQuality::Low, "1080 noise low", "p1080_low", "p1080_f2_low"},
            {hypercine::EncodingQuality::Medium, "1080 noise medium", "p1080_medium", "p1080_f2_medium"},
            {hypercine::EncodingQuality::High, "1080 noise high", "p1080_high", "p1080_f2_high"},
            {hypercine::EncodingQuality::FilmScan1, "1080 noise filmscan1", "p1080_filmscan1", "p1080_f2_filmscan1"},
            {hypercine::EncodingQuality::FilmScan2, "1080 noise filmscan2", "p1080_filmscan2", "p1080_f2_filmscan2"},
            {hypercine::EncodingQuality::FilmScan3, "1080 noise", "p1080_filmscan3", "p1080_f2_filmscan3"},
        };
        const auto hd_color = ConvertFilmScan3Bgra(hd.data(), hd.size(), hd_width, hd_height, hd_width * 4);
        const auto hd_batch = run(hd.data(), hd.size(), hd_width, hd_height, hd_color, hd_cases, hd_cases + 6,
                                  false, true);
        if (hd_batch.filmscan_sample.size() <= noise_batch.filmscan_sample.size())
            Fail("1080 packet was not larger than the 128x24 packet");

        // Pin the concrete metrics that the Linux verification reproduced.
        // Integer counters, code windows and the table_changed pattern are
        // exact; MaxAbs and quant-shift maxima are bounded above (900 / 650)
        // rather than compared for equality.
        if (standalone_gap.source_gap != 6144) Fail("standalone source_gap changed");
        if (standalone_gap.max_abs > 600) Fail("standalone max_abs above bound 600");
        if (standalone_gap.unquant_max_abs > 600) Fail("standalone unquant max_abs above bound 600");
        if (standalone_gap.quant_gap != 1354) Fail("standalone quant_gap changed");
        if (standalone_gap.quant_max_abs > 4) Fail("standalone quant shift above bound 4");

        static const ExpectedMetrics smooth_expected[] = {
            {"low", 6144, 1555, 16, 178, true, -1},
            {"medium", 6144, 1555, 16, 178, true, -1},
            {"high", 6144, 1555, 16, 178, true, -1},
            {"filmscan1", 6144, 1555, 16, 178, true, -1},
            {"filmscan2", 6144, 1556, 16, 178, true, -1},
            {"filmscan3", 6144, 1556, 16, 178, true, -1},
        };
        const Report* smooth_reports[] = {&smooth.others[0].report, &smooth.others[1].report,
                                          &smooth.others[2].report, &smooth.others[3].report,
                                          &smooth.others[4].report, &filmscan_gap};
        for (int i = 0; i < 6; ++i) ExpectMetrics(*smooth_reports[i], smooth_expected[i]);

        static const ExpectedMetrics noise_expected[] = {
            {"noise_low", 6144, 6131, 92, 174, true, -1},
            {"noise_medium", 6143, 6128, 90, 175, true, -1},
            {"noise_high", 6144, 6127, 88, 178, true, -1},
            {"noise_filmscan1", 6144, 6131, 79, 186, true, -1},
            {"noise_filmscan2", 6144, 6119, 64, 199, true, -1},
            {"noise_filmscan3", 6144, 6127, 55, 205, true, -1},
        };
        const Report* noise_reports[] = {&noise_batch.others[0].report, &noise_batch.others[1].report,
                                         &noise_batch.others[2].report, &noise_batch.others[3].report,
                                         &noise_batch.others[4].report, &noise_batch.filmscan};
        for (int i = 0; i < 6; ++i) ExpectMetrics(*noise_reports[i], noise_expected[i]);

        static const ExpectedMetrics hd_expected[] = {
            {"p1080_low", 4146319, 4137921, 80, 166, false, -1},
            {"p1080_medium", 4146447, 4137850, 80, 169, false, -1},
            {"p1080_high", 4146509, 4137658, 75, 170, false, -1},
            {"p1080_filmscan1", 4146625, 4137570, 66, 180, false, -1},
            {"p1080_filmscan2", 4147058, 4136824, 38, 205, false, -1},
            {"p1080_filmscan3", 4147147, 4136295, 26, 218, false, -1},
        };
        const Report* hd_reports[] = {&hd_batch.others[0].report, &hd_batch.others[1].report,
                                      &hd_batch.others[2].report, &hd_batch.others[3].report,
                                      &hd_batch.others[4].report, &hd_batch.filmscan};
        for (int i = 0; i < 6; ++i) ExpectMetrics(*hd_reports[i], hd_expected[i]);

        static const ExpectedMetrics hd_frame2_expected[] = {
            {"p1080_f2_low", 4146319, 4137921, 80, 166, false, 0},
            {"p1080_f2_medium", 4146423, 4137990, 79, 167, false, 1},
            {"p1080_f2_high", 4146439, 4137790, 78, 169, false, 1},
            {"p1080_f2_filmscan1", 4146625, 4137570, 66, 180, false, 0},
            {"p1080_f2_filmscan2", 4146935, 4137161, 48, 195, false, 1},
            {"p1080_f2_filmscan3", 4147048, 4136764, 38, 205, false, 1},
        };
        for (int i = 0; i < 6; ++i) {
            const auto& frame2 = hd_batch.frame2[static_cast<std::size_t>(i)];
            ExpectMetrics(frame2.report, hd_frame2_expected[i]);
            if (frame2.table_changed != hd_frame2_expected[i].table_changed)
                Fail(std::string(hd_frame2_expected[i].label) + " table_changed " +
                     std::to_string(frame2.table_changed) + " != " +
                     std::to_string(hd_frame2_expected[i].table_changed));
        }

        auto expect_loss = [](const Report& report, std::size_t wrong, std::size_t absent, const char* label) {
            if (report.loss_source != 0 || report.loss_false != wrong || report.loss_absent != absent)
                Fail(std::string(label) + " prescale-2 image class changed");
            if (report.loss_recovered != 0 || report.loss_even != 0 || report.loss_odd != wrong)
                Fail(std::string(label) + " prescale-2 hit was not an unrecovered odd pixel");
            if (report.loss_neighbor != 0 || report.loss_stranger != wrong)
                Fail(std::string(label) + " prescale-2 hit was the even neighbor");
        };
        auto expect_search = [](const Report& report, bool searched, const char* label) {
            const std::size_t seen = report.loss_search_agree + report.loss_search_wrong +
                                     report.loss_search_none + report.loss_search_many;
            if (!searched) {
                if (seen != 0) Fail(std::string(label) + " searched a skipped frame");
                return;
            }
            if (report.loss_search_agree != report.loss_false || report.loss_search_wrong != 0 ||
                report.loss_search_none != 0 || report.loss_search_many != 0)
                Fail(std::string(label) + " search did not return the table owner");
        };
        for (int i = 0; i < 6; ++i) expect_loss(*smooth_reports[i], 0, 3072, smooth_expected[i].label);
        for (int i = 0; i < 6; ++i) expect_loss(*noise_reports[i], 3, 3069, noise_expected[i].label);
        for (int i = 0; i < 6; ++i) expect_loss(*hd_reports[i], 452, 2073148, hd_expected[i].label);
        for (int i = 0; i < 6; ++i)
            expect_loss(hd_batch.frame2[static_cast<std::size_t>(i)].report, 452, 2073148,
                        hd_frame2_expected[i].label);
        for (int i = 0; i < 6; ++i) expect_search(*smooth_reports[i], true, smooth_expected[i].label);
        for (int i = 0; i < 6; ++i) expect_search(*noise_reports[i], true, noise_expected[i].label);
        for (int i = 0; i < 6; ++i) expect_search(*hd_reports[i], i == 0, hd_expected[i].label);
        for (int i = 0; i < 6; ++i)
            expect_search(hd_batch.frame2[static_cast<std::size_t>(i)].report, false, hd_frame2_expected[i].label);
        for (int i = 1; i < 6; ++i) {
            if (noise_reports[i]->loss_hits != noise_reports[0]->loss_hits)
                Fail("noise prescale-2 hits moved between qualities");
            if (hd_reports[i]->loss_hits != hd_reports[0]->loss_hits)
                Fail("1080 prescale-2 hits moved between qualities");
            if (hd_batch.frame2[static_cast<std::size_t>(i)].report.loss_hits != hd_reports[0]->loss_hits)
                Fail("1080 frame2 prescale-2 hits moved");
        }
        if (hd_batch.frame2[0].report.loss_hits != hd_reports[0]->loss_hits)
            Fail("1080 frame2 prescale-2 hits moved");

        // The unquantized prescale-2 path is outside 0..1024 for noise and
        // 1080p; it is asserted separately from the reconstructed path.
        if (filmscan_gap.unquant_code.min != 15 || filmscan_gap.unquant_code.max != 178 ||
            filmscan_gap.unquant_code.below != 0 || filmscan_gap.unquant_code.above != 0)
            Fail("filmscan unquantized code range changed");
        if (filmscan_gap.unquant_max_abs > 600) Fail("filmscan unquant max_abs above bound 600");
        if (filmscan_gap.unquant_absent != 3072 || filmscan_gap.unquant_ambiguous != 0)
            Fail("filmscan unquantized BGRA search changed");
        if (noise_batch.filmscan.unquant_code.min != -343 ||
            noise_batch.filmscan.unquant_code.max != 609 ||
            noise_batch.filmscan.unquant_code.below != 1435 ||
            noise_batch.filmscan.unquant_code.above != 0)
            Fail("noise unquantized code range changed");
        if (hd_batch.filmscan.unquant_code.min != -449 ||
            hd_batch.filmscan.unquant_code.max != 658 ||
            hd_batch.filmscan.unquant_code.below != 967694 ||
            hd_batch.filmscan.unquant_code.above != 0)
            Fail("1080 unquantized code range changed");

        {
            auto broken = smooth.filmscan_sample;
            broken[0] ^= 0xff;
            RequireReject(broken, "sample header");
            broken = smooth.filmscan_sample;
            broken.resize(2);
            RequireReject(broken, "truncated tag");
            broken = smooth.filmscan_sample;
            const auto meta = FindMetadata(broken);
            broken[meta + 2] = 0xff;
            broken[meta + 3] = 0xff;
            RequireReject(broken, "metadata extent");
            broken = smooth.filmscan_sample;
            const auto high = FindChunk(broken, 0x00370000u);
            broken[high.header + 2] = 0;
            broken[high.header + 3] = 0;
            RequireReject(broken, "band chunk extent");
            broken = smooth.filmscan_sample;
            const auto high_trailer = FindChunk(broken, 0x00370000u);
            broken[high_trailer.end - 1] ^= 0xff;
            RequireReject(broken, "highpass trailer");
            broken = smooth.filmscan_sample;
            const auto low_trailer = FindChunk(broken, 0x00040F0Fu);
            broken[low_trailer.end - 1] ^= 0xff;
            RequireReject(broken, "lowpass trailer");
            broken = smooth.filmscan_sample;
            const auto marker = FindChunk(broken, 0x00370000u);
            broken[marker.begin + 3] ^= 0xff;
            RequireReject(broken, "unknown coefficient chunk");
            // 0x2100 and 0x2200 are ordinary tags. Their size word is not a
            // band extent, so corrupting it must not hide the bands.
            broken = smooth.filmscan_sample;
            bool parent = false;
            for (std::size_t at = 20; at + 4 <= broken.size(); at += 4) {
                const auto raw = static_cast<int16_t>(U16(broken, at));
                const unsigned tag = raw < 0 ? static_cast<unsigned>(-raw) : static_cast<unsigned>(raw);
                if ((tag & 0xff00u) == 0x2200u) {
                    broken[at + 3] ^= 0xff;
                    parent = true;
                    break;
                }
                if (tag == 0x4002u || (tag & 0xff00u) == 0x2000u) Fail("parent chunk was not ahead of the bands");
            }
            if (!parent) Fail("sample chunk not found");
            const auto ignored = ReadSampleBands(broken);
            if (ignored.lowpass.size() != 3 || ignored.highpass.size() != 27)
                Fail("corrupted sample-chunk size hid the bands");
        }

        std::cout << "PASS experimental band reader highpass=27 lowpass=3 filmscan=1 gap=" << gap
                  << " knot=" << knot
                  << " standalone_source_gap=" << standalone_gap.source_gap
                  << " standalone_maxabs=" << standalone_gap.max_abs
                  << " standalone_unquant_maxabs=" << standalone_gap.unquant_max_abs
                  << " standalone_quant_gap=" << standalone_gap.quant_gap
                  << " standalone_quant_maxabs=" << standalone_gap.quant_max_abs
                  << " filmscan_source_gap=" << filmscan_gap.source_gap
                  << " filmscan_maxabs=" << filmscan_gap.max_abs
                  << " filmscan_unquant_maxabs=" << filmscan_gap.unquant_max_abs
                  << " filmscan_quant_gap=" << filmscan_gap.quant_gap
                  << " filmscan_quant_maxabs=" << filmscan_gap.quant_max_abs
                  << " filmscan_bgra_source_gap=" << filmscan_gap.bgra_source_gap
                  << " filmscan_bgra_even=" << filmscan_gap.bgra_even_gap
                  << " filmscan_bgra_odd=" << filmscan_gap.bgra_odd_gap
                  << " filmscan_bgra_unresolved=" << filmscan_gap.bgra_unresolved
                  << " filmscan_bgra_absent=" << filmscan_gap.bgra_absent
                  << " filmscan_bgra_ambiguous=" << filmscan_gap.bgra_ambiguous
                  << " filmscan_unquant_absent=" << filmscan_gap.unquant_absent
                  << " filmscan_unquant_ambiguous=" << filmscan_gap.unquant_ambiguous
                  << " filmscan_code_min=" << filmscan_gap.code.min
                  << " filmscan_code_max=" << filmscan_gap.code.max
                  << " filmscan_code_source=" << filmscan_gap.code_source
                  << " filmscan_code_false=" << filmscan_gap.code_false
                  << " filmscan_code_absent=" << filmscan_gap.code_absent
                  << " filmscan_loss_source=" << filmscan_gap.loss_source
                  << " filmscan_loss_false=" << filmscan_gap.loss_false
                  << " filmscan_loss_absent=" << filmscan_gap.loss_absent
                  << " filmscan_loss_recovered=" << filmscan_gap.loss_recovered
                  << " filmscan_loss_neighbor=" << filmscan_gap.loss_neighbor
                  << " filmscan_loss_stranger=" << filmscan_gap.loss_stranger
                  << " filmscan_loss_even=" << filmscan_gap.loss_even
                  << " filmscan_loss_odd=" << filmscan_gap.loss_odd
                  << " filmscan_below=" << filmscan_gap.code.below
                  << " filmscan_above=" << filmscan_gap.code.above
                  << " filmscan_unquant_code_min=" << filmscan_gap.unquant_code.min
                  << " filmscan_unquant_code_max=" << filmscan_gap.unquant_code.max
                  << " filmscan_unquant_below=" << filmscan_gap.unquant_code.below
                  << " filmscan_unquant_above=" << filmscan_gap.unquant_code.above
#if defined(HYPERCINE_EXPERIMENTAL_METAL_CHAIN)
                  << " metal=1"
#else
                  << " metal=0"
#endif
                  << " qualities=6";
        auto print_extra = [](const char* label, const Report& report) {
            std::cout << " " << label << "_source_gap=" << report.source_gap
                      << " " << label << "_maxabs=" << report.max_abs
                      << " " << label << "_quant_gap=" << report.quant_gap
                      << " " << label << "_quant_maxabs=" << report.quant_max_abs
                      << " " << label << "_code_min=" << report.code.min
                      << " " << label << "_code_max=" << report.code.max
                      << " " << label << "_below=" << report.code.below
                      << " " << label << "_above=" << report.code.above
                      << " " << label << "_code_source=" << report.code_source
                      << " " << label << "_code_false=" << report.code_false
                      << " " << label << "_code_absent=" << report.code_absent
                      << " " << label << "_loss_source=" << report.loss_source
                      << " " << label << "_loss_false=" << report.loss_false
                      << " " << label << "_loss_absent=" << report.loss_absent
                      << " " << label << "_loss_recovered=" << report.loss_recovered
                      << " " << label << "_loss_neighbor=" << report.loss_neighbor
                      << " " << label << "_loss_stranger=" << report.loss_stranger
                      << " " << label << "_loss_even=" << report.loss_even
                      << " " << label << "_loss_odd=" << report.loss_odd
                      << " " << label << "_loss_search_agree=" << report.loss_search_agree
                      << " " << label << "_loss_search_wrong=" << report.loss_search_wrong
                      << " " << label << "_absent=" << report.bgra_absent
                      << " " << label << "_ambiguous=" << report.bgra_ambiguous;
        };
        for (const auto& extra : others) print_extra(extra.label, extra.report);
        std::cout << " noise_qualities=6";
        for (const auto& extra : noise_batch.others) print_extra(extra.label, extra.report);
        print_extra("noise_filmscan3", noise_batch.filmscan);
        std::cout << " noise_unquant_code_min=" << noise_batch.filmscan.unquant_code.min
                  << " noise_unquant_code_max=" << noise_batch.filmscan.unquant_code.max
                  << " noise_unquant_below=" << noise_batch.filmscan.unquant_code.below
                  << " noise_unquant_above=" << noise_batch.filmscan.unquant_code.above
                  << " p1080_qualities=6 p1080_picture=skipped";
        auto print_planes = [](const char* label, const Report& report) {
            std::cout << " " << label << "_source_gap=" << report.source_gap
                      << " " << label << "_maxabs=" << report.max_abs
                      << " " << label << "_quant_gap=" << report.quant_gap
                      << " " << label << "_quant_maxabs=" << report.quant_max_abs
                      << " " << label << "_code_min=" << report.code.min
                      << " " << label << "_code_max=" << report.code.max
                      << " " << label << "_below=" << report.code.below
                      << " " << label << "_above=" << report.code.above
                      << " " << label << "_code_source=" << report.code_source
                      << " " << label << "_code_false=" << report.code_false
                      << " " << label << "_code_absent=" << report.code_absent
                      << " " << label << "_loss_source=" << report.loss_source
                      << " " << label << "_loss_false=" << report.loss_false
                      << " " << label << "_loss_absent=" << report.loss_absent
                      << " " << label << "_loss_recovered=" << report.loss_recovered
                      << " " << label << "_loss_neighbor=" << report.loss_neighbor
                      << " " << label << "_loss_stranger=" << report.loss_stranger
                      << " " << label << "_loss_even=" << report.loss_even
                      << " " << label << "_loss_odd=" << report.loss_odd
                      << " " << label << "_loss_search_agree=" << report.loss_search_agree
                      << " " << label << "_loss_search_wrong=" << report.loss_search_wrong;
        };
        for (const auto& extra : hd_batch.others) print_planes(extra.label, extra.report);
        print_planes("p1080_filmscan3", hd_batch.filmscan);
        std::cout << " p1080_unquant_code_min=" << hd_batch.filmscan.unquant_code.min
                  << " p1080_unquant_code_max=" << hd_batch.filmscan.unquant_code.max
                  << " p1080_unquant_below=" << hd_batch.filmscan.unquant_code.below
                  << " p1080_unquant_above=" << hd_batch.filmscan.unquant_code.above
                  << " p1080_frame2=6 rejects=7 parent_size_ignored=1"
                  << " forward_y=64..939 forward_cr=64..957 forward_cb=64..959 odd_chroma_lost=8388608"
                  << " forward_unique=16777216 odd_false=2211839 odd_absent=6176769"
                  << " odd_self=0 search_exact=64 search_false=1025 search_absent=1023";
        for (const auto& extra : hd_batch.frame2) {
            print_planes(extra.label, extra.report);
            std::cout << " " << extra.label << "_table_changed=" << extra.table_changed;
        }
        std::cout << "\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
