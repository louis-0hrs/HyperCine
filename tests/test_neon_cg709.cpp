// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/core/filmscan3_backend.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <cstdio>
#include <limits>
#include <stdexcept>

using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;

namespace {
struct Image {
    FilmScan3Geometry geometry;
    std::size_t stride;
    AlignedVector<uint8_t> data;

    Image(int w, int h, std::size_t padding)
        : geometry{w, h}, stride(static_cast<std::size_t>(w) * 4 + padding),
          data(stride * (h - 1) + static_cast<std::size_t>(w) * 4, 0xA5) {}

    uint8_t* pixel(int x, int y) { return data.data() + stride * y + x * 4; }
    Planes reference() const {
        return ConvertFilmScan3Bgra(data.data(), data.size(), geometry.width, geometry.height, stride);
    }
    Planes convert(Frontend& frontend) const {
        return frontend.Convert(data.data(), data.size(), geometry.width, geometry.height, stride);
    }
};

std::uint64_t samples = 0;

void CompareSample(int16_t expected, int16_t actual, const char* pattern, int c, int x, int y) {
    if (expected != actual) {
        std::fprintf(stderr, "%s plane=%d x=%d y=%d: expected %d, got %d\n",
                     pattern, c, x, y, expected, actual);
        throw std::runtime_error("CG709 sample mismatch");
    }
    ++samples;
}

void Compare(const Planes& expected, const Planes& actual, const char* pattern) {
    for (int c = 0; c < 3; ++c) {
        const auto& a = expected[c];
        const auto& b = actual[c];
        if (a.width != b.width || a.height != b.height || a.stride != b.stride ||
            a.pixels.size() != b.pixels.size())
            throw std::runtime_error("CG709 plane layout mismatch");
        for (int y = 0; y < a.height; ++y) {
            const auto row = static_cast<std::size_t>(y) * a.stride;
            for (int x = 0; x < a.width; ++x)
                CompareSample(a.pixels[row + x], b.pixels[row + x], pattern, c, x, y);
        }
    }
}

void FillNoise(Image& image, uint32_t seed) {
    for (int y = 0; y < image.geometry.height; ++y)
        for (int x = 0; x < image.geometry.width; ++x) {
            auto* p = image.pixel(x, y);
            for (int c = 0; c < 4; ++c) {
                seed ^= seed << 13;
                seed ^= seed >> 17;
                seed ^= seed << 5;
                p[c] = static_cast<uint8_t>(seed >> 24);
            }
        }
}

void CheckStripes(Cg709Isa isa) {
    // Frozen codes for the 8 RGB-cube corners, in Y/Cr/Cb order. Chroma comes
    // from even x; each odd x has complementary RGB and different alpha.
    constexpr int16_t codes[8][3] = {{64, 512, 512}, {250, 959, 409}, {690, 105, 167},
        {876, 552, 64}, {127, 471, 959}, {313, 918, 856}, {753, 64, 614}, {939, 511, 511}};
    Image image(128, 24, 16);
    const auto stripe = [](int x, int source_y) { return (x / 8 + source_y) % 8; };
    for (int y = 0; y < image.geometry.height; ++y)
        for (int x = 0; x < image.geometry.width; ++x) {
            const int code = stripe(x, y) ^ ((x & 1) ? 7 : 0);
            auto* p = image.pixel(x, y);
            p[0] = (code & 4) ? 255 : 0;
            p[1] = (code & 2) ? 255 : 0;
            p[2] = (code & 1) ? 255 : 0;
            p[3] = (x & 1) ? 255 : 0;
        }
    const auto frontend = CpuFrontend(image.geometry, WaveletIsa::Auto, isa);
    const auto actual = image.convert(*frontend);
    Compare(image.reference(), actual, "stripes / frontend");
    for (int c = 0; c < 3; ++c)
        for (int y = 0; y < actual[c].height; ++y)
            for (int x = 0; x < actual[c].width; ++x) {
                const int src_x = c == 0 ? x : x * 2;
                const int code = stripe(src_x, image.geometry.height - 1 - y) ^ ((src_x & 1) ? 7 : 0);
                CompareSample(codes[code][c], actual[c].pixels[y * actual[c].stride + x],
                              "stripes / frozen codes", c, x, y);
            }
}

template <typename Error, typename Call>
void RequireThrow(Call call, const char* name) {
    try { call(); }
    catch (const Error&) { return; }
    throw std::runtime_error(name);
}

void CheckInputValidation(Frontend& frontend, const Image& image) {
    const auto w = image.geometry.width, h = image.geometry.height;
    const auto* p = image.data.data();
    const auto n = image.data.size(), s = image.stride;
    RequireThrow<std::invalid_argument>([&] { frontend.Convert(nullptr, n, w, h, s); }, "null BGRA accepted");
    RequireThrow<std::invalid_argument>([&] { frontend.Convert(p + 1, n - 1, w, h, s); }, "unaligned BGRA accepted");
    RequireThrow<std::invalid_argument>([&] { frontend.Convert(p, n - 1, w, h, s); }, "truncated BGRA accepted");
    RequireThrow<std::invalid_argument>([&] { frontend.Convert(p, n, w, h, s - 1); }, "unaligned stride accepted");
    RequireThrow<std::invalid_argument>([&] { frontend.Convert(p, n, w, h, w * 4 - 16); }, "short stride accepted");
    const auto overflow_stride = std::numeric_limits<std::size_t>::max() & ~std::size_t{15};
    RequireThrow<std::invalid_argument>([&] { frontend.Convert(p, n, w, h, overflow_stride); }, "overflowing stride accepted");
    RequireThrow<std::invalid_argument>([&] { frontend.Convert(p, n, w - 2, h, s); }, "invalid frame width accepted");
}

#if defined(__ARM_NEON)
void CheckAllRgb() {
    // Cover every RGB triple at a chroma-bearing pixel. Odd pixels use
    // complementary RGB; a swapped decimation origin cannot pass by chance.
    Image tile(1024, 1024, 0);
    const auto frontend = CpuFrontend(tile.geometry, WaveletIsa::Scalar, Cg709Isa::Neon);
    constexpr uint32_t rgb_count = 1u << 24;
    uint32_t rgb = 0;
    while (rgb < rgb_count) {
        for (int y = 0; y < tile.geometry.height; ++y)
            for (int x = 0; x < tile.geometry.width; x += 2, ++rgb) {
                auto* p = tile.pixel(x, y);
                for (int c = 0; c < 3; ++c) {
                    p[c] = static_cast<uint8_t>(rgb >> (c * 8));
                    p[c + 4] = static_cast<uint8_t>(p[c] ^ 255);
                }
                p[3] = static_cast<uint8_t>(x);
                p[7] = static_cast<uint8_t>(y);
            }
        Compare(tile.reference(), tile.convert(*frontend), "full RGB cube");
    }
    if (rgb != rgb_count) throw std::runtime_error("incomplete RGB cube");
    std::printf("NEON CG709: %u RGB triples at chroma positions\n", rgb);
}

void CheckRowTails() {
    Image image(256, 24, 0);
    FillNoise(image, 0xFFB2DDA9u);
    const auto oracle = image.reference();
    const auto* src = image.pixel(0, image.geometry.height - 1);
    for (int w : {2, 14, 16, 18, 30, 32, 34, 126, 128, 130}) {
        const AlignedVector<uint8_t> exact(src, src + w * 4);
        constexpr int16_t guard = -1234;
        AlignedVector<int16_t> y(w + 2, guard), cr(w / 2 + 2, guard), cb(w / 2 + 2, guard);
        ConvertCg709NeonRow(exact.data(), w, y.data() + 1, cr.data() + 1, cb.data() + 1);
        for (const auto* dest : {&y, &cr, &cb})
            if (dest->front() != guard || dest->back() != guard)
                throw std::runtime_error("CG709 row wrote outside a destination");
        for (int x = 0; x < w; ++x) CompareSample(oracle[0].pixels[x], y[x + 1], "row tail", 0, x, 0);
        for (int x = 0; x < w / 2; ++x) {
            CompareSample(oracle[1].pixels[x], cr[x + 1], "row tail", 1, x, 0);
            CompareSample(oracle[2].pixels[x], cb[x + 1], "row tail", 2, x, 0);
        }
    }
}

void CheckPackets() {
    Image image(128, 24, 32);
    FilmScan3Encoder scalar(image.geometry, WaveletIsa::Scalar), neon(image.geometry, WaveletIsa::Scalar);
    FrontendAccess::Use(neon, CpuFrontend(image.geometry, WaveletIsa::Scalar, Cg709Isa::Neon));
    const bool saved = HyperCine_IsNEONWaveletEnabled();
    struct RestorePreference {
        bool saved;
        ~RestorePreference() { HyperCine_SetNEONWaveletEnabled(saved); }
    } restore{saved};
    for (unsigned frame = 0; frame < 3; ++frame) {
        HyperCine_SetNEONWaveletEnabled((frame & 1) != 0);
        FillNoise(image, 0x1456E0BCu + frame);
        const auto a = scalar.Encode(image.data.data(), image.data.size(), image.stride);
        const auto b = neon.Encode(image.data.data(), image.data.size(), image.stride);
        if (a.sample.empty() || a.sample != b.sample || !FilmScan3FullCoefficientHashesEqual(a, b) ||
            scalar.wavelet_isa() != WaveletIsa::Scalar || neon.wavelet_isa() != WaveletIsa::Scalar)
            throw std::runtime_error("CG709 packet/hash or wavelet policy mismatch");
    }
}
#endif
} // namespace

int main() {
    try {
        const Image small(128, 24, 16);
        RequireThrow<std::invalid_argument>([&] {
            CpuFrontend(small.geometry, WaveletIsa::Auto, static_cast<Cg709Isa>(-1));
        }, "unknown CG709 ISA accepted");
        CheckStripes(Cg709Isa::Scalar);
        Image hd(1920, 1080, 48);
        FillNoise(hd, 0xD6CE0FABu);
        const auto default_frontend = CpuFrontend(hd.geometry);
#if defined(__APPLE__) && defined(__ARM_NEON)
        if (DefaultCpuCg709() != Cg709Isa::Neon)
            throw std::runtime_error("Apple CPU CG709 default is not NEON");
#else
        if (DefaultCpuCg709() != Cg709Isa::Scalar)
            throw std::runtime_error("non-Apple CG709 default is not scalar");
#endif
        Compare(hd.reference(), hd.convert(*default_frontend), "1080p / default");
        CheckInputValidation(*default_frontend, hd);
#if defined(__ARM_NEON)
        CheckStripes(Cg709Isa::Neon);
        const auto neon = CpuFrontend(hd.geometry, WaveletIsa::Scalar, Cg709Isa::Neon);
        CheckInputValidation(*neon, hd);
        Compare(hd.reference(), hd.convert(*neon), "1080p / NEON");
        CheckRowTails();
        CheckAllRgb();
        CheckPackets();
        std::printf("NEON CG709: PASS (%llu sample checks, 3 exact packets)\n",
                    static_cast<unsigned long long>(samples));
#else
        RequireThrow<std::runtime_error>([&] {
            CpuFrontend(small.geometry, WaveletIsa::Auto, Cg709Isa::Neon);
        }, "unsupported NEON CG709 request did not fail closed");
        std::printf("NEON CG709: NOT_SUPPORTED; scalar and refusal PASS (%llu sample checks)\n",
                    static_cast<unsigned long long>(samples));
#endif
    } catch (const std::exception& e) {
        std::fprintf(stderr, "NEON CG709: FAIL: %s\n", e.what());
        return 1;
    }
}
