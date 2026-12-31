// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Manual arm64 test. Relink only the two caller translation units as described
// in docs/validation/NEON_STAGES_20261230.md. All kernels are the ordinary ones.
#include "core/filmscan3_backend.h"
#include "hypercine/wavelet.h"
#include "reference_frame_generator.h"
#include "test_vectors.h"
#include <CommonCrypto/CommonDigest.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

#if !defined(__APPLE__) || !defined(__ARM_NEON) || __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error This manual probe requires little-endian Apple Silicon.
#endif

namespace {
namespace hc = hypercine::standalone;
constexpr int width = 1920, height = 1080, pitch = width * 4;
constexpr std::size_t tokenSize = 1 + CC_SHA256_DIGEST_LENGTH;
constexpr std::size_t inputBytes = pitch * height;

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

std::string Hex(const unsigned char* bytes, std::size_t size) {
    std::ostringstream s;
    s << std::hex << std::setfill('0');
    for (std::size_t i = 0; i < size; ++i) s << std::setw(2) << unsigned(bytes[i]);
    Require(s.good(), "hex formatting");
    return s.str();
}

std::string Digest(const void* ptr, std::size_t bytes) {
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    Require(bytes && bytes <= UINT32_MAX && CC_SHA256(ptr, static_cast<CC_LONG>(bytes), hash), "SHA-256");
    return Hex(hash, sizeof(hash));
}

// All intermediate widths in these two sequences are multiples of eight.
// Keep signed values in row order before any quantization or scratch reuse.
struct Image {
    int w = 0;
    HyperCineTest::AlignedVector<int16_t> values;

    void Save(const int16_t* p, int stride, int cols, int rows) {
        Require(p && reinterpret_cast<std::uintptr_t>(p) % 16 == 0 && stride == cols &&
                !(cols % 8) && values.empty(), "unexpected stage storage");
        w = cols;
        values.assign(p, p + std::size_t(cols) * rows);
    }
};

// Channel order Y, Cr, Cb. Within each channel retain color, six L1 planes,
// the scaled L2 taps, six L2 planes and six L3 planes. The vertical inputs
// are the final horizontal outputs, after the L2 lowpass rewrite.
struct Trace {
    bool neon = false;
    int colors = 0, calls = 0;
    std::array<Image, 60> images;

    void Color(bool vector, const hc::Planes& planes) {
        Require(vector == neon && colors == 0 && calls == 0, "converter selection");
        ++colors;
        for (int c = 0; c < 3; ++c) {
            const auto& p = planes[c];
            Require(p.width == width / (c ? 2 : 1) && p.height == height &&
                    p.pixels.size() == std::size_t(p.width) * height, "color dimensions");
            images[c * 20].Save(p.pixels.data(), p.stride, p.width, height);
        }
    }

    void Filter(bool vector, bool vertical, const int16_t* input, int w, int h, int stride,
                const int16_t* low, int ls, const int16_t* high, int hs) {
        const int c = calls / 9, level = calls / 3 % 3, pass = calls % 3;
        const int base = 20 * c, phase = base + (level == 0 ? 1 : (level == 1 ? 8 : 14));
        Require(colors == 1 && vector == neon && calls < 27 && vertical == (pass != 0),
                "wavelet selection or order");
        Require(w == ((width / (c ? 2 : 1)) >> (level + int(vertical))) &&
                h == (height >> level) && stride == w, "filter dimensions");
        if (!vertical) {
            if (level == 1) {
                images[base + 7].Save(input, stride, w, h);
            } else {
                const auto& prior = images[base + (level == 0 ? 0 : 10)];
                Require(prior.values.size() == std::size_t(w) * h &&
                        std::equal(prior.values.begin(), prior.values.end(), input), "propagation");
            }
        } else {
            const int slot = phase + pass - 1;
            images[slot].Save(input, stride, w, h);
            images[slot + 2].Save(low, ls, w, h / 2);
            images[slot + 4].Save(high, hs, w, h / 2);
        }
        ++calls;
    }
};

thread_local Trace* active = nullptr;
struct Observe {
    explicit Observe(Trace& t) {
        Require(!active, "nested observer");
        active = &t;
    }
    Observe(const Observe&) = delete;
    Observe& operator=(const Observe&) = delete;
    ~Observe() { active = nullptr; }
};

Trace& Current() {
    Require(active != nullptr, "callback outside observed encode");
    return *active;
}
} // namespace

namespace hypercine::standalone {
Planes ObservedScalarColor(const uint8_t* p, std::size_t n, int w, int h, std::size_t stride) {
    auto out = ConvertFilmScan3Bgra(p, n, w, h, stride);
    Current().Color(false, out);
    return out;
}

namespace detail {
Planes ObservedNeonColor(const uint8_t* p, std::size_t n, int w, int h, std::size_t stride) {
    auto out = ConvertFilmScan3BgraNeon(p, n, w, h, stride);
    Current().Color(true, out);
    return out;
}
} // namespace detail
} // namespace hypercine::standalone

// Only standalone_frontend.cpp sees the renamed wavelet calls. Observe
// successful calls before returning control to the unmodified orchestration.
#define OBSERVE_FILTER(symbol, kernel, vector, vertical)                                     \
    extern "C" HyperCineStatus symbol(const int16_t* p, int w, int h, int stride,             \
                                       int16_t* low, int ls, int16_t* high, int hs) {          \
        const auto status = kernel(p, w, h, stride, low, ls, high, hs);                       \
        if (status == HYPERCINE_STATUS_SUCCESS)                                               \
            Current().Filter(vector, vertical, p, w, h, stride, low, ls, high, hs);           \
        return status;                                                                        \
    }
OBSERVE_FILTER(ObserveScalarH, HyperCine_ForwardHorizontal26_CPU, false, false)
OBSERVE_FILTER(ObserveScalarV, HyperCine_ForwardVertical26_CPU, false, true)
OBSERVE_FILTER(ObserveNeonH, HyperCine_ForwardHorizontal26_NEON, true, false)
OBSERVE_FILTER(ObserveNeonV, HyperCine_ForwardVertical26_NEON, true, true)
#undef OBSERVE_FILTER

namespace {
[[noreturn]] void Difference(int count, int i, int slot, const Image& img, std::size_t p, int want, int got) {
    constexpr const char* channel[] = {"Y", "Cr", "Cb"};
    constexpr const char* stage[] = {"color", "L1-low", "L1-high", "L1-LL", "L1-LH", "L1-HL", "L1-HH",
                                    "L2-taps", "L2-low", "L2-high", "L2-LL", "L2-LH", "L2-HL", "L2-HH",
                                    "L3-low", "L3-high", "L3-LL", "L3-LH", "L3-HL", "L3-HH"};
    std::fprintf(stderr, "sequence=%d frame=%d plane=%s stage=%s x=%zu y=%zu byte=%zu expected=%d actual=%d\n",
                 count, i, channel[slot / 20], stage[slot % 20], p % img.w, p / img.w, p * 2, want, got);
    throw std::runtime_error("intermediate mismatch");
}

// Floor and ceiling via C++17 quotient and remainder. No signed shifts.
int Floor(int x, int n) { return x / n - int(x % n < 0); }
int Quarter(int x) { return x / 4 + int(x % 4 > 0); }

// Derive each stage from already verified predecessors. This tests a shared
// error even when both ISAs agree and quantization hides it from the packet.
struct Model {
    const Trace& t;
    const uint8_t* bgra;
    int count, frame;

    void Check(int slot, std::size_t p, int expected) const {
        const auto& img = t.images[slot];
        if (img.values[p] != expected)
            Difference(count, frame, slot, img, p, expected, img.values[p]);
    }

    void Color(int slot) const {
        // B, G, R and bias in quarter units. For uint8 inputs, every
        // possible biased sum is in [0,4095]. No clipping or wrap occurs.
        constexpr int matrix[3][4] = {{507,5029,1499,256}, {-327,-3268,3596,2048},
                                     {3596,-2768,-827,2048}};
        const int c = slot / 20;
        const auto& m = matrix[c];
        const int w = c ? width / 2 : width;
        const auto& img = t.images[slot];
        Require(img.w == w && img.values.size() == std::size_t(w) * height, "color shape");
        for (int y = 0; y < height; ++y) {
            const auto* row = bgra + (height - 1 - y) * pitch;
            for (int x = 0; x < w; ++x) {
                const auto* p = row + x * (c ? 8 : 4);
                const int v = m[3] + Floor(p[0]*m[0], 512) + Floor(p[1]*m[1], 512) + Floor(p[2]*m[2], 512);
                Require(v >= 0 && v < 4096, "color range");
                Check(slot, y*w+x, v/4);
            }
        }
    }

    void Verify(int slot) const {
        const int index = slot % 20, base = slot - index;
        const auto& dst = t.images[slot];
        if (index == 0) return Color(slot);
        if (index == 7) {
            const auto& ll = t.images[base + 3];
            Require(ll.w == dst.w && ll.values.size() == dst.values.size(), "L2 input");
            for (std::size_t p = 0; p < dst.values.size(); ++p)
                Check(slot, p, Quarter(ll.values[p]));
            return;
        }

        // Two horizontal planes followed by the four vertical outputs.
        const int start = index < 7 ? 1 : (index < 14 ? 8 : 14);
        const int band = index - start;
        const bool vertical = band >= 2, high = vertical ? band >= 4 : band == 1;
        const int input = start == 1 ? 0 : (start == 14 ? 10 : (high ? 7 : 3));
        const auto& src = t.images[base + (vertical ? start + band % 2 : input)];
        Require(src.w == dst.w * (vertical ? 1 : 2) && src.values.size() == 2*dst.values.size() &&
                dst.values.size() % dst.w == 0, "filter shape");
        const int rows = static_cast<int>(dst.values.size() / dst.w);
        const int pairs = vertical ? rows : dst.w;
        Require(pairs >= 3, "filter extent");
        for (int y = 0; y < rows; ++y) for (int x = 0; x < dst.w; ++x) {
            const int j = vertical ? y : x;
            const auto sample = [&](int i) -> int {
                return src.values[vertical ? i*src.w+x : y*src.w+i];
            };
            const auto sum = [&](int k) { return sample(2*k) + sample(2*k+1); };
            int v = sum(j);
            if (high) {
                // Correct each pair difference with the slope of adjacent
                // pair sums. At either edge use the one-sided derivative.
                int slope;
                if (j == 0) slope = 4*sum(1) - sum(2) - 3*sum(0);
                else if (j == pairs-1) slope = 3*sum(j) - 4*sum(j-1) + sum(j-2);
                else slope = sum(j+1) - sum(j-1);
                v = sample(2*j) - sample(2*j+1) + Floor(slope + 4, 8);
            } else if (index == 8) {
                v = Quarter(v); // L2 rounds the unscaled pair sum once.
            }
            Check(slot, y*dst.w+x, std::clamp(v, -32768, 32767));
        }
    }
};

void Compare(const Trace& a, const Trace& b, const uint8_t* source, int count, int frame, std::ostream& out) {
    const Model model{a, source, count, frame};
    for (int slot = 0; slot < 60; ++slot) {
        const auto& x = a.images[slot];
        const auto& y = b.images[slot];
        Require(x.w > 0 && x.w == y.w && !x.values.empty() &&
                x.values.size() == y.values.size(), "stage layout");
        const auto at = std::mismatch(x.values.begin(), x.values.end(), y.values.begin());
        if (at.first != x.values.end())
            Difference(count, frame, slot, x, at.first - x.values.begin(), *at.first, *at.second);
        model.Verify(slot);
        out << ',' << Digest(x.values.data(), x.values.size() * sizeof(int16_t));
    }
}

bool Same(const hc::FilmScan3State& a, const hc::FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.previous_sample_bytes == b.previous_sample_bytes && a.fs_overbitrate == b.fs_overbitrate;
}

hc::FilmScan3Frame Encode(hc::FilmScan3Encoder& session, const uint8_t* input, Trace& trace) {
    const auto before = hc::detail::WaveletDispatchSnapshot();
    Observe guard(trace);
    auto packet = session.Encode(input, inputBytes, pitch);
    const auto after = hc::detail::WaveletDispatchSnapshot();
    Require(trace.calls == 27 && trace.colors == 1 && after.scalar - before.scalar == (trace.neon ? 0u : 27u) &&
            after.neon - before.neon == (trace.neon ? 27u : 0u), "missing or unexpected dispatch");
    return packet;
}

void Sequence(int count, const uint8_t* plan, std::ostream& out) {
    using namespace reference_fixture;
    const hc::FilmScan3Geometry geometry{width, height};
    hc::FilmScan3Encoder scalar(geometry), neon(geometry);
    hc::detail::FrontendAccess::Use(scalar, hc::detail::CpuFrontend(
        geometry, hc::WaveletIsa::Scalar, hc::detail::Cg709Isa::Scalar));
    hc::detail::FrontendAccess::Use(neon, hc::detail::CpuFrontend(
        geometry, hc::WaveletIsa::Neon, hc::detail::Cg709Isa::Neon));
    // The generator writes uint32_t pixels. Only byte views reach the encoder.
    HyperCineTest::AlignedVector<uint32_t> words(width * height);
    auto* source = reinterpret_cast<uint8_t*>(words.data());
    for (int i = 0; i < count; ++i) {
        const auto* token = plan + i * tokenSize;
        const int id = token[0];
        Require(id <= 10, "pattern");
        const auto pattern = static_cast<Phase3APattern>(id);
        GeneratePhase3AFrame(width, height, id, pattern, source, pitch, 0x1337beef);
        StampFrameIdentityBlocks(source, width, height, pitch, i, pattern);
        const auto hash = Hex(token + 1, CC_SHA256_DIGEST_LENGTH);
        Require(Digest(source, inputBytes) == hash, "input");
        Trace a, b;
        b.neon = true;
        const auto first = Encode(scalar, source, a);
        Require(Digest(source, inputBytes) == hash, "scalar input changed");
        const auto second = Encode(neon, source, b);
        Require(Digest(source, inputBytes) == hash, "NEON input changed");
        const auto& s = first.state;
        const auto& next = scalar.state();
        Require(s.frame_index == unsigned(i) && next.frame_index == unsigned(i + 1) &&
                next.fs_rate_limiter == s.fs_rate_limiter && next.fs_overbitrate == s.fs_overbitrate &&
                next.previous_sample_bytes == first.sample.size(), "frame progression");
        out << count << ',' << i << ',' << hash << ',' << s.fs_rate_limiter << ',' << s.previous_sample_bytes
            << ',' << s.fs_overbitrate << ',' << first.sample.size() << ','
            << Digest(first.sample.data(), first.sample.size());
        for (auto v : first.tables.quant) out << ',' << v;
        for (auto v : first.tables.scale) out << ',' << v;
        out << std::hex << std::setfill('0');
        for (auto v : first.coefficient_fnv64) out << ',' << std::setw(16) << v;
        out << std::dec;
        Compare(a, b, source, count, i, out);
        Require(Same(s, second.state) && Same(scalar.state(), neon.state()), "state");
        Require(first.tables.quant == second.tables.quant && first.tables.scale == second.tables.scale &&
                hc::FilmScan3FullCoefficientHashesEqual(first, second), "tables or fingerprints");
        const auto byte = std::mismatch(first.sample.begin(), first.sample.end(),
                                        second.sample.begin(), second.sample.end());
        if (byte.first != first.sample.end() || byte.second != second.sample.end()) {
            std::fprintf(stderr, "sequence=%d frame=%d packet byte=%zu expected=%d actual=%d\n",
                         count, i, std::size_t(byte.first - first.sample.begin()),
                         byte.first == first.sample.end() ? -1 : int(*byte.first),
                         byte.second == second.sample.end() ? -1 : int(*byte.second));
            throw std::runtime_error("packet");
        }
        out << '\n';
    }
}
} // namespace

int main(int argc, char**) try {
    Require(argc == 1, "unexpected argument");
    std::array<uint8_t, (16 + 120) * tokenSize> plan{};
    std::cin.read(reinterpret_cast<char*>(plan.data()), plan.size());
    Require(std::cin && std::cin.peek() == std::char_traits<char>::eof() && !std::cin.bad() &&
            Digest(plan.data(), plan.size()) == "0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777",
            "expected the pinned 16 and 120 frame input orders");
    std::ostringstream result;
    Sequence(16, plan.data(), result);
    Sequence(120, plan.data() + 16 * tokenSize, result);
    Require(result.good(), "trace");
    std::cout << result.str() << std::flush;
    Require(std::cout.good(), "output");
    return 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "FAIL %s\n", e.what());
    return 1;
}
