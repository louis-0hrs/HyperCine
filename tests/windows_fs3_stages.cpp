// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Manual Windows reference test for #23. Only the HyperCine caller is
// recompiled with two observer names. The SDK and CPU kernels are unchanged.
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#include <fcntl.h>
#include <io.h>

#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"
#include "reference_frame_generator.h"
#include "test_vectors.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <climits>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <memory>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

extern "C" {
#include "config.h"
#include "codec.h"
#include "frame.h"
#include "spatial.h"
#include "wavelet.h"
}

namespace {
namespace hc = hypercine::standalone;
using hc::Plane;
using HyperCineTest::AlignedVector;
constexpr int width = 1920, height = 1080, pitch = 4 * width;
constexpr int tokenBytes = 33;
constexpr char planHash[] = "0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777";

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

std::string Hex(const uint8_t* bytes) {
    constexpr char digits[] = "0123456789abcdef";
    std::string hex;
    for (int i = 0; i < 32; ++i) {
        hex += digits[bytes[i] >> 4];
        hex += digits[bytes[i] & 15];
    }
    return hex;
}

std::string Digest(const void* data, size_t bytes) {
    uint8_t hash[32];
    Require(bytes <= ULONG_MAX &&
            BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0,
                       const_cast<PUCHAR>(static_cast<const uint8_t*>(data)), ULONG(bytes),
                       hash, sizeof(hash)) == 0, "SHA-256 failed");
    return Hex(hash);
}

Plane Copy(const int16_t* p, int w, int h, int stride) {
    Require(p && w > 0 && h > 0 && stride >= w, "invalid signed plane");
    Plane out(w, h);
    for (int y = 0; y < h; ++y)
        std::copy_n(p + y * stride, w, out.samples() + y * out.stride);
    return out;
}

// A vertical input observes the *final* horizontal result, including the
// production L2 lowpass rewrite after the horizontal kernel returns.
struct Observation {
    std::optional<Plane> input, low, high;
};
thread_local Observation observed;
} // namespace

extern "C" HyperCineStatus ObserveInput(const int16_t* p, int w, int h, int stride,
                                       int16_t* lo, int ls, int16_t* hi, int hs) {
    Require(!observed.input, "extra horizontal call");
    observed.input = Copy(p, w, h, stride);
    return HyperCine_ForwardHorizontal26_CPU(p, w, h, stride, lo, ls, hi, hs);
}

extern "C" HyperCineStatus ObserveHorizontal(const int16_t* p, int w, int h, int stride,
                                            int16_t* lo, int ls, int16_t* hi, int hs) {
    Require(observed.input && !observed.high, "unexpected vertical call");
    (observed.low ? observed.high : observed.low) = Copy(p, w, h, stride);
    return HyperCine_ForwardVertical26_CPU(p, w, h, stride, lo, ls, hi, hs);
}

namespace {
struct Trace {
    int order, index;
    std::ostringstream& hashes;
    std::vector<uint8_t>* dump;
    int planes = 0;
    size_t samples = 0;

    void Check(const Plane& peer, const Plane& actual) {
        const int w = peer.width, h = peer.height;
        Require(actual.width == w && actual.height == h && peer.stride == w &&
                actual.stride >= w, "plane shape");
        for (int y = 0; y < h; ++y) {
            const auto* a = peer.samples() + y * w;
            const auto* b = actual.samples() + y * actual.stride;
            if (std::memcmp(a, b, w * sizeof(int16_t)) == 0) continue;
            const int x = int(std::mismatch(a, a + w, b).first - a);
            std::cerr << "order=" << order << " frame=" << index << " channel=" << planes / 20
                      << " stage=" << planes % 20 << " x=" << x << " y=" << y
                      << " byte=" << 2 * (y*w+x) << " reference=" << a[x] << " actual=" << b[x] << "\n";
            throw std::runtime_error("signed plane mismatch");
        }
        const auto* bytes = reinterpret_cast<const uint8_t*>(peer.samples());
        const size_t n = size_t(w) * h * sizeof(int16_t);
        hashes << ',' << Digest(bytes, n);
        if (dump) dump->insert(dump->end(), bytes, bytes + n);
        ++planes;
        samples += size_t(w) * h;
    }
};

// Only these two planes use a derived value on the reference side. L2's
// highpass rounds individual taps. The lowpass rounds each original pair once.
int16_t Quarter(int v) { return int16_t(v / 4 + int(v % 4 > 0)); }

struct ReleaseImage {
    void operator()(IMAGE* image) const { DeleteImage(nullptr, image); }
};
using Image = std::unique_ptr<IMAGE, ReleaseImage>;

Image Level(IMAGE* previous, int level, Trace& trace, AlignedVector<int16_t>& scratch) {
    const int scale = level == 2 ? 2 : 0;
    const int w = previous->width, h = previous->height;
    auto src = Copy(previous->band[0], w, h, previous->pitch/2);
    const int sw = w / 2, sh = h / 2;
    Require(src.stride == w && sw % 8 == 0 && h % 2 == 0, "unexpected HD shape");
    observed = {};
    auto cpu = hc::ForwardLevel(src, scale, hc::WaveletIsa::Scalar);
    Require(observed.input && observed.low && observed.high, "missing scalar calls");
    Plane low(sw, h), high(sw, h);
    std::optional<Plane> taps;
    if (scale) {
        taps.emplace(w, h);
        std::transform(src.samples(), src.samples() + w*h, taps->samples(), Quarter);
        trace.Check(*taps, *observed.input);
    } else {
        Require(observed.input->width == w && observed.input->height == h &&
                observed.input->stride == w && observed.input->pixels == src.pixels, "horizontal input");
    }
    for (int y = 0; y < h; ++y) {
        auto* row = src.samples() + y*w;
        auto* lo = low.samples() + y*low.stride;
        FilterHorizontalRow16s(taps ? taps->samples() + y*w : row, lo,
                               high.samples() + y*high.stride, w);
        if (scale)
            for (int x = 0; x < sw; ++x) lo[x] = Quarter(int(row[2*x]) + row[2*x+1]);
    }
    trace.Check(low, *observed.low);
    trace.Check(high, *observed.high);

    // Independent spatial primitive, with its own prescaling and unit divisors.
    // No calculated tap or horizontal result above is passed to this call.
    Image wave(CreateWavelet(nullptr, sw, sh, level));
    Require(wave && wave->width == sw && wave->height == sh && wave->pitch % 16 == 0,
            "reference wavelet shape");
    int q[4] = {1, 1, 1, 1};
    Require(TransformForwardSpatial(nullptr, previous, 0, wave.get(), level, scratch.data(),
                                    scratch.size()*sizeof(int16_t), scale, q, 0) == wave.get(),
            "reference transform failed");
    for (int band = 0; band < 4; ++band)
        trace.Check(Copy(wave->band[band], sw, sh, wave->pitch/2), cpu.bands[band]);
    return wave;
}

void Frame(const uint8_t* token, Trace& trace, AlignedVector<int16_t>& scratch) {
    using namespace reference_fixture;
    const int id = token[0];
    const auto pattern = static_cast<Phase3APattern>(id);
    AlignedVector<uint32_t> pixels(width*height);
    auto* bytes = reinterpret_cast<uint8_t*>(pixels.data());
    GeneratePhase3AFrame(width, height, id, pattern, bytes, pitch, 0x1337beef);
    StampFrameIdentityBlocks(bytes, width, height, pitch, trace.index, pattern);
    const auto expected = Hex(token + 1);
    Require(Digest(bytes, pitch*height) == expected, "input digest");
    trace.hashes << trace.order << ',' << trace.index << ',' << expected;
    const auto converted = hc::ConvertFilmScan3Bgra(bytes, pitch*height, width, height, pitch);
    Require(Digest(bytes, pitch*height) == expected, "CPU input changed");

    auto close = [](FRAME* f) { DeleteFrame(nullptr, f); };
    std::unique_ptr<FRAME, decltype(close)> frame(
        CreateFrame(nullptr, width, height, height, FRAME_FORMAT_YUV), close);
    Require(bool(frame), "reference frame allocation");
    ConvertRGB32to10bitYUVFrame(bytes, pitch, frame.get(), reinterpret_cast<uint8_t*>(scratch.data()),
                                int(scratch.size()*sizeof(int16_t)), COLOR_SPACE_CG_709, 10, 1, 0);
    Require(Digest(bytes, pitch*height) == expected, "reference input changed");
    for (int c = 0; c < 3; ++c) {
        auto* img = frame->channel[c];
        const int w = c ? width/2 : width;
        Require(img && img->width == w && img->height == height && img->pitch % 16 == 0,
                "reference plane shape");
        auto input = Copy(img->band[0], w, height, img->pitch/2);
        trace.Check(input, converted[c]);
        Image previous;
        for (int level = 1; level <= 3; ++level)
            previous = Level(previous ? previous.get() : img, level, trace, scratch);
    }
    Require(trace.planes == 60 && trace.samples == 16070400, "incomplete frame");
    trace.hashes << '\n';
}

int Number(const char* arg) {
    int value = 0;
    const char* end = arg + std::strlen(arg);
    const auto result = std::from_chars(arg, end, value);
    Require(result.ec == std::errc{} && result.ptr == end, "invalid number");
    return value;
}
} // namespace

int main(int argc, char** argv) try {
    static_assert(sizeof(PIXEL) == 2 && PIXEL(-1) < 0, "signed 16-bit build required");
    Require(argc == 1 || (argc == 4 && std::string(argv[1]) == "--dump"), "unexpected arguments");
    const bool dump = argc == 4;
    const int selected = dump ? Number(argv[2]) : 0;
    const int index = dump ? Number(argv[3]) : 0;
    Require(!dump || ((selected == 16 || selected == 120) && index >= 0 && index < selected),
            "invalid frame");
    Require(_setmode(_fileno(stdin), _O_BINARY) != -1 && _setmode(_fileno(stdout), _O_BINARY) != -1,
            "binary streams");
    std::array<uint8_t, (16+120)*tokenBytes> plan{};
    std::cin.read(reinterpret_cast<char*>(plan.data()), plan.size());
    Require(std::cin && std::cin.peek() == EOF && Digest(plan.data(), plan.size()) == planHash,
            "input plan");
    AlignedVector<int16_t> scratch((64u << 20)/sizeof(int16_t));
    std::ostringstream hashes;
    std::vector<uint8_t> raw;
    size_t pos = 0;
    for (int order : {16, 120}) {
        for (int i = 0; i < order; ++i, pos += tokenBytes) {
            if (dump && (order != selected || i != index)) continue;
            Trace trace{order, i, hashes, dump ? &raw : nullptr};
            Frame(plan.data() + pos, trace, scratch);
        }
    }
    if (dump) std::cout.write(reinterpret_cast<const char*>(raw.data()), raw.size());
    else std::cout << hashes.str();
    std::cout.flush();
    Require(bool(std::cout), "trace write");
    return 0;
} catch (const std::exception& e) {
    std::cerr << "Windows stage comparison failed: " << e.what() << '\n';
    return 1;
}
