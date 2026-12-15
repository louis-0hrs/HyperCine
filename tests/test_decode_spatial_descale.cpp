// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Synthetic tests for the private Descale2 unit (issue #144 slice 2):
// wavelet4 bands 0..3 -> wavelet2 band 0 with descale 2. No decoder, original
// corpus bytes, SDK or GPU execution is involved here.
#include "decode_spatial_descale.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <memory>
#include <mutex>
#include <new>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>
#ifdef _WIN32
#include <malloc.h>
#endif

// Actual aligned allocations can fail deterministically at every position.
thread_local long aligned_budget = -1;
std::atomic<int> aligned_live{0};
void* operator new(std::size_t size, std::align_val_t alignment) {
    if (aligned_budget == 0) throw std::bad_alloc();
    if (aligned_budget > 0) --aligned_budget;
    void* p = nullptr;
#ifdef _WIN32
    p = _aligned_malloc(size ? size : 1, std::size_t(alignment));
#else
    if (posix_memalign(&p, std::size_t(alignment), size ? size : 1) != 0) p = nullptr;
#endif
    if (!p) throw std::bad_alloc();
    ++aligned_live;
    return p;
}
void operator delete(void* p, std::align_val_t) noexcept {
    if (!p) return;
    --aligned_live;
#ifdef _WIN32
    _aligned_free(p);
#else
    std::free(p);
#endif
}
void operator delete(void* p, std::size_t, std::align_val_t a) noexcept {
    ::operator delete(p, a);
}

using namespace hypercine::detail;
namespace {
constexpr Generation kGen{144, 2, 1};
int checks = 0;
void check(bool v) {
    ++checks;
    if (!v) throw std::runtime_error("Descale unit contract failed");
}
template <class F> void invalid(F f) {
    bool caught = false;
    try { f(); } catch (const std::invalid_argument&) { caught = true; }
    check(caught);
}

std::int16_t sample(SignedPlaneView p, unsigned x, unsigned y) {
    return p.data[std::size_t(y) * (p.pitch / 2) + x];
}

struct Frame {
    std::array<OwnedSignedPlane, 4> input;
    OwnedDescalePlane output;
    Frame(unsigned w, unsigned h)
        : input{OwnedSignedPlane(w, h), OwnedSignedPlane(w, h),
                OwnedSignedPlane(w, h), OwnedSignedPlane(w, h)},
          output(w * 2, h * 2) {}
    std::array<DescaleBandInput, 4> bands(Generation g = kGen, unsigned channel = 0) const {
        return {{{input[0].view(), g, channel, 4, 0, 3, 2},
                 {input[1].view(), g, channel, 4, 1, 3, 2},
                 {input[2].view(), g, channel, 4, 2, 3, 2},
                 {input[3].view(), g, channel, 4, 3, 3, 2}}};
    }
    DescaleLowpassOutput out(Generation g = kGen, unsigned channel = 0) {
        return {output.view(), g, channel, 2, 0, 2, 0};
    }
};

void fill_all(MutableSignedPlaneView p, std::int16_t value) {
    std::fill_n(p.data, p.bytes / 2, value);
}
void fill_compact(MutableSignedPlaneView p, std::int16_t value) {
    for (unsigned y = 0; y < p.height; ++y)
        std::fill_n(p.data + std::size_t(y) * (p.pitch / 2), p.width, value);
}
void copy_compact(MutableSignedPlaneView p, const std::vector<std::int16_t>& values) {
    check(values.size() == std::size_t(p.width) * p.height);
    for (unsigned y = 0; y < p.height; ++y)
        std::copy_n(values.data() + std::size_t(y) * p.width, p.width,
                    p.data + std::size_t(y) * (p.pitch / 2));
}
void expect_compact(SignedPlaneView p, const std::vector<std::int16_t>& values) {
    check(values.size() == std::size_t(p.width) * p.height);
    for (unsigned y = 0; y < p.height; ++y) {
        for (unsigned x = 0; x < p.width; ++x)
            check(p.data[std::size_t(y) * (p.pitch / 2) + x] == values[std::size_t(y) * p.width + x]);
        for (std::size_t x = p.width; x < p.pitch / 2; ++x)
            check(p.data[std::size_t(y) * (p.pitch / 2) + x] == 0);
    }
}

// The horizontal stage's input rows come from the vertical pair. For an
// interior vertical row (L[r-1] = L[r+1] = 0) the source's even pair is
// sat((L[r] + H[r]) >> 1), so L[r] = H[r] = v yields the exact horizontal
// input value v for every v in int16. This embeds the slice-1 horizontal
// vectors in a full plane without reimplementing the vertical rule.
void place_horizontal_row(Frame& f, unsigned row,
                          const std::vector<int>& low, const std::vector<int>& high) {
    auto l0 = f.input[0].view();
    auto l2 = f.input[2].view();
    auto h1 = f.input[1].view();
    auto h3 = f.input[3].view();
    const std::size_t p = l0.pitch / 2;
    for (std::size_t x = 0; x < low.size(); ++x) {
        l0.data[row * p + x] = static_cast<std::int16_t>(low[x]);
        l2.data[row * p + x] = static_cast<std::int16_t>(low[x]);
    }
    for (std::size_t x = 0; x < high.size(); ++x) {
        h1.data[row * p + x] = static_cast<std::int16_t>(high[x]);
        h3.data[row * p + x] = static_cast<std::int16_t>(high[x]);
    }
}

std::vector<std::int16_t> lcg_full(std::uint32_t seed, std::size_t n) {
    std::vector<std::int16_t> out(n);
    std::uint32_t s = seed;
    for (std::size_t i = 0; i < n; ++i) {
        s = s * 1664525u + 1013904223u;
        out[i] = static_cast<std::int16_t>(-32768 + ((s >> 8) & 0xFFFF));
    }
    return out;
}

// ---------------------------------------------------------------------------
// Arithmetic: slice-1 oracle vectors, analytic cases, padded strides and the
// deterministic full-range vector pinned from the frozen-source probe.
// ---------------------------------------------------------------------------
void arithmetic() {
    using R = DescaleStageResult;
    // Slice-1 rule oracle values (tests/test_spatial_descale_contract.py):
    // border_point = (INT16_MIN, 32767), the W insert before saturated doubling.
    {
        Frame f(16, 4);
        place_horizontal_row(f, 1, {0, -32768, 0}, {32767, 0, 0});
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        check(sample(o, 0, 2) == -32768);
        check(sample(o, 1, 2) == 32767);
        // The saturated insert alternative would give 32767 at out[0].
        check(sample(o, 0, 2) != 32767);
    }
    // rounding_point = 36; limit_point = -8192; positive overflow = 8190
    // (the wide tail alternative would give 16384).
    {
        Frame f(16, 4);
        place_horizontal_row(f, 1, {0, 100, 5, 0, 0}, {});
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        check(sample(f.output.view(), 4, 2) == 36);
    }
    {
        Frame f(16, 4);
        place_horizontal_row(f, 1, {0, -32768, 0, 32767, 0}, {});
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        check(sample(f.output.view(), 4, 2) == -8192);
    }
    {
        Frame f(16, 4);
        place_horizontal_row(f, 1, {0, 32767, 0, -32768, 0}, {});
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        check(sample(f.output.view(), 4, 2) == 8190);
        check(sample(f.output.view(), 4, 2) != 16384);
    }
    // right_border_points = (2000, -2000) and saturated (32767, -32768).
    {
        std::vector<int> high(16, 0);
        high[15] = 1000;
        Frame f(16, 4);
        place_horizontal_row(f, 1, {}, high);
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        check(sample(f.output.view(), 30, 2) == 2000);
        check(sample(f.output.view(), 31, 2) == -2000);
        high[15] = 20000;
        Frame g(16, 4);
        place_horizontal_row(g, 1, {}, high);
        check(InverseWavelet4To2Descale(g.bands(), g.out()) == R::Complete);
        check(sample(g.output.view(), 30, 2) == 32767);
        check(sample(g.output.view(), 31, 2) == -32768);
    }
    // post_column(16) = 8: x=8 is the last saturated interior sample and
    // x=9 is the wide tail; the two rules give different values.
    {
        Frame f(16, 4);
        place_horizontal_row(f, 1, {0, 0, 0, 0, 0, 0, 0, 32767, 0, -32768}, {});
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        check(sample(f.output.view(), 16, 2) == 8190);
        Frame g(16, 4);
        place_horizontal_row(g, 1, {0, 0, 0, 0, 0, 0, 0, 0, 32767, 0, -32768}, {});
        check(InverseWavelet4To2Descale(g.bands(), g.out()) == R::Complete);
        check(sample(g.output.view(), 18, 2) == 16384);
        check(sample(g.output.view(), 18, 2) != 8190);
        Frame h(16, 4);
        place_horizontal_row(h, 1, {0, 0, 0, 0, 0, 0, 0, 0, -32768, 0, 32767}, {});
        check(InverseWavelet4To2Descale(h.bands(), h.out()) == R::Complete);
        check(sample(h.output.view(), 18, 2) == -16384);
    }
    // post_column(24) = 16: x=16 saturated, x=17 wide tail.
    {
        Frame f(24, 4);
        std::vector<int> low(24, 0);
        low[15] = 32767; low[17] = -32768;
        place_horizontal_row(f, 1, low, {});
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        check(sample(f.output.view(), 32, 2) == 8190);
        Frame g(24, 4);
        std::vector<int> low2(24, 0);
        low2[16] = 32767; low2[18] = -32768;
        place_horizontal_row(g, 1, low2, {});
        check(InverseWavelet4To2Descale(g.bands(), g.out()) == R::Complete);
        check(sample(g.output.view(), 34, 2) == 16384);
    }
    // Vertical top border 4000 at row 0: (11,-4,1) taps, then the horizontal
    // stage doubles the constant rows.
    {
        Frame f(16, 4);
        auto v = f.input[0].view();
        for (unsigned x = 0; x < 16; ++x) v.data[x] = 4000;
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        check(sample(o, 0, 0) == 5500 && sample(o, 15, 0) == 5500);
        check(sample(o, 0, 1) == 2500 && sample(o, 15, 1) == 2500);
        check(sample(o, 0, 2) == 500 && sample(o, 15, 2) == 500);
    }
    // Vertical bottom anchor h-1 (h=5): oracle bottom_point = (3150, 4950),
    // doubled by the constant horizontal pass to (6300, 9900).
    {
        Frame f(16, 5);
        auto v = f.input[0].view();
        const std::int16_t ramp[5] = {100, 300, 900, 2700, 8100};
        for (unsigned y = 0; y < 5; ++y)
            for (unsigned x = 0; x < 16; ++x)
                v.data[std::size_t(y) * (v.pitch / 2) + x] = ramp[y];
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        for (unsigned x = 0; x < 32; ++x) {
            check(sample(o, x, 6) == 1800);
            check(sample(o, x, 7) == 3600);
            check(sample(o, x, 8) == 6300);
            check(sample(o, x, 9) == 9900);
        }
    }
    // Analytic DC: LL=4000 gives a 4000 output plane. Each highpass band alone
    // gives its own sign pattern, so the four bands cannot be swapped.
    {
        Frame f(16, 4);
        fill_compact(f.input[0].view(), 4000);
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        for (unsigned y = 0; y < 8; ++y)
            for (unsigned x = 0; x < 32; ++x) check(sample(o, x, y) == 4000);
    }
    {
        Frame f(16, 4);
        fill_compact(f.input[2].view(), 4000);
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        for (unsigned y = 0; y < 8; ++y)
            for (unsigned x = 0; x < 32; ++x)
                check(sample(o, x, y) == (y % 2 == 0 ? 4000 : -4000));
    }
    {
        Frame f(16, 4);
        fill_compact(f.input[1].view(), 4000);
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        for (unsigned y = 0; y < 8; ++y)
            for (unsigned x = 0; x < 32; ++x)
                check(sample(o, x, y) == (x % 2 == 0 ? 4000 : -4000));
    }
    {
        Frame f(16, 4);
        fill_compact(f.input[3].view(), 4000);
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        for (unsigned y = 0; y < 8; ++y)
            for (unsigned x = 0; x < 32; ++x)
                check(sample(o, x, y) == ((x + y) % 2 == 0 ? 4000 : -4000));
    }
    // Padded strides: compact input pitch 32, padded pitch 96; compact output
    // pitch 64, padded pitch 128. Input padding is poisoned and must be
    // ignored; output padding is zero-filled; the compact result matches the
    // compact-stride frame.
    {
        const unsigned w = 16, h = 4;
        std::vector<std::int16_t> values, low, high;
        for (unsigned y = 0; y < h; ++y)
            for (unsigned x = 0; x < w; ++x) {
                low.push_back(static_cast<std::int16_t>(
                    ((y + 1) * 37 + (x + 1) * 53) % 700 - 350));
                high.push_back(static_cast<std::int16_t>(
                    ((y + 2) * 29 + (x + 3) * 41) % 300 - 150));
            }
        Frame compact(w, h);
        copy_compact(compact.input[0].view(), low);
        copy_compact(compact.input[2].view(), low);
        copy_compact(compact.input[1].view(), high);
        copy_compact(compact.input[3].view(), high);
        check(InverseWavelet4To2Descale(compact.bands(), compact.out()) == R::Complete);
        auto expected = compact.output.view();

        std::array<OwnedDescalePlane, 4> input_storage{
            OwnedDescalePlane(48, h), OwnedDescalePlane(48, h),
            OwnedDescalePlane(48, h), OwnedDescalePlane(48, h)};
        OwnedDescalePlane output_storage(64, 8);
        fill_all(output_storage.view(), 12345);
        std::array<DescaleBandInput, 4> bands{};
        for (unsigned b = 0; b < 4; ++b) {
            const auto s = input_storage[b].view();
            MutableSignedPlaneView v{s.data, s.bytes, 96, w, h};
            fill_all(v, -22222);
            auto l0 = v;
            const auto& src = (b == 1 || b == 3) ? high : low;
            for (unsigned y = 0; y < h; ++y)
                std::copy_n(src.data() + std::size_t(y) * w, w,
                            l0.data + std::size_t(y) * 48);
            bands[b] = {SignedPlaneView{l0.data, l0.bytes, 96, w, h},
                        kGen, 0, 4, b, 3, 2};
        }
        {
            const auto s = output_storage.view();
            MutableSignedPlaneView o{s.data, s.bytes, 128, 32, 8};
            DescaleLowpassOutput out{o, kGen, 0, 2, 0, 2, 0};
            check(InverseWavelet4To2Descale(bands, out) == R::Complete);
            for (unsigned y = 0; y < 8; ++y) {
                for (unsigned x = 0; x < 32; ++x)
                    check(sample(o, x, y) == sample(expected, x, y));
                for (unsigned x = 32; x < 64; ++x)
                    check(sample(o, x, y) == 0);
            }
        }
        // The padded input rows keep every poisoned padding sample.
        for (unsigned b = 0; b < 4; ++b) {
            const auto s = input_storage[b].view();
            MutableSignedPlaneView v{s.data, s.bytes, 96, w, h};
            for (unsigned y = 0; y < h; ++y)
                for (unsigned x = w; x < 48; ++x)
                    check(v.data[std::size_t(y) * 48 + x] == -22222);
        }
    }
    // Deterministic full-range vector at the real 240x270 packet geometry.
    // The pinned samples were read from the frozen-source probe compiled from
    // the prepared source (prepared-source SHA-256 241d2dd1...a8dd) over the
    // same LCG input; the probe and this unit agreed on all 259,200 samples.
    {
        const unsigned w = 240, h = 270;
        Frame f(w, h);
        for (unsigned b = 0; b < 4; ++b)
            copy_compact(f.input[b].view(), lcg_full(0xC0FFEE00u + b, std::size_t(w) * h));
        check(InverseWavelet4To2Descale(f.bands(), f.out()) == R::Complete);
        const auto o = f.output.view();
        struct Pinned { unsigned x, y; std::int16_t value; };
        const Pinned pinned[] = {
            {0, 0, 32767}, {1, 0, 7222}, {2, 0, -25230}, {15, 0, 32767},
            {16, 0, 5328}, {238, 0, -22380}, {239, 0, -32768}, {0, 1, -10298},
            {1, 1, 18462}, {2, 1, 4420}, {239, 1, 1074}, {0, 100, 4},
            {123, 100, -23770}, {232, 100, -12518}, {233, 100, 32767},
            {238, 100, 2914}, {239, 100, -19524}, {0, 269, -32768},
            {1, 269, 7012}, {2, 269, -610}, {239, 269, -6046}, {0, 538, 28604},
            {239, 539, 14512}, {16, 200, -32768}, {100, 200, 26354},
        };
        for (const auto& p : pinned) check(sample(o, p.x, p.y) == p.value);
    }
}

// ---------------------------------------------------------------------------
// Rejection: identity, geometry, alignment, extent, alias and allocation
// arithmetic are all decided before the output is written.
// ---------------------------------------------------------------------------
void rejection() {
    Frame f(24, 4);
    auto run = [&](auto edit) {
        auto in = f.bands();
        auto out = f.out();
        edit(in, out);
        invalid([&] { (void)InverseWavelet4To2Descale(in, out); });
        auto v = f.output.view();
        for (std::size_t i = 0; i < v.bytes / 2; ++i) check(v.data[i] == 12345);
    };
    fill_all(f.output.view(), 12345);
    for (std::size_t b = 0; b < 4; ++b) {
        run([&](auto& i, auto&) { i[b].plane.data = nullptr; });
        run([&](auto& i, auto&) { i[b].plane.data += 1; });
        run([&](auto& i, auto&) { --i[b].plane.bytes; });
        run([&](auto& i, auto&) { i[b].plane.pitch = 48; });
        run([&](auto& i, auto&) { i[b].plane.pitch = std::size_t(2) * 1024 * 1024;
                                  i[b].plane.bytes = std::size_t(16) * 1024 * 1024; });
        run([&](auto& i, auto&) { i[b].plane.bytes = std::size_t(2) * 1024 * 1024 + 32; });
        run([&](auto& i, auto&) { i[b].plane.width = 16; });
        run([&](auto& i, auto&) { i[b].plane.height = 3; });
        run([&](auto& i, auto&) { ++i[b].generation.value; });
        run([&](auto& i, auto&) { i[b].generation = {0, 2, 1}; });
        run([&](auto& i, auto&) { ++i[b].channel; });
        run([&](auto& i, auto&) { i[b].channel = 3; });
        run([&](auto& i, auto&) { i[b].wavelet = 5; });
        run([&](auto& i, auto&) { i[b].band = 9; });
        run([&](auto& i, auto&) { i[b].band = (b + 1) % 4; });
        run([&](auto& i, auto&) { i[b].level = 4; });
        run([&](auto& i, auto&) { i[b].prescale = 1; });
    }
    run([&](auto&, auto& o) { o.plane.data = nullptr; });
    run([&](auto&, auto& o) { o.plane.data += 1; });
    run([&](auto&, auto& o) { --o.plane.bytes; });
    run([&](auto&, auto& o) { o.plane.pitch = 48; });
    run([&](auto&, auto& o) { o.plane.pitch = 64; });
    run([&](auto&, auto& o) { o.plane.pitch = std::size_t(4) * 1024 * 1024;
                              o.plane.bytes = std::size_t(32) * 1024 * 1024; });
    run([&](auto&, auto& o) { o.plane.bytes = std::size_t(4) * 1024 * 1024 + 32; });
    run([&](auto&, auto& o) { o.plane.width = 47; });
    run([&](auto&, auto& o) { o.plane.height = 7; });
    run([&](auto&, auto& o) { o.plane.width = 50; });
    run([&](auto&, auto& o) { o.plane.width = 1936; });
    run([&](auto&, auto& o) { o.plane.height = 1082; });
    run([&](auto&, auto& o) { ++o.generation.value; });
    run([&](auto&, auto& o) { ++o.generation.slot; });
    run([&](auto&, auto& o) { ++o.channel; });
    run([&](auto&, auto& o) { o.channel = 3; });
    run([&](auto&, auto& o) { o.wavelet = 4; });
    run([&](auto&, auto& o) { o.band = 1; });
    run([&](auto&, auto& o) { o.level = 3; });
    run([&](auto&, auto& o) { o.prescale = 2; });
    run([&](auto& i, auto& o) { for (auto& b : i) b.generation = {0, 1, 1};
                                o.generation = {0, 1, 1}; });
    run([&](auto& i, auto& o) { for (auto& b : i) b.generation = {144, 2, 0};
                                o.generation = {144, 2, 0}; });
    run([&](auto& i, auto& o) { for (auto& b : i) b.channel = 3; o.channel = 3; });
    // Overlapping ranges: two equal inputs, a shifted input, output aliasing an
    // input or starting inside an input's pitched rows.
    run([&](auto& i, auto&) { i[1].plane = i[0].plane; });
    run([&](auto& i, auto&) { i[1].plane.data = i[0].plane.data + 32; });
    run([&](auto& i, auto& o) {
        o.plane.data = const_cast<std::int16_t*>(i[0].plane.data);
    });
    run([&](auto& i, auto& o) {
        o.plane.data = const_cast<std::int16_t*>(i[0].plane.data + 32);
    });
    run([&](auto& i, auto& o) {
        o.plane.data = const_cast<std::int16_t*>(i[3].plane.data + 32);
    });
    // Pointer-plus-extent overflow.
    run([&](auto& i, auto&) {
        i[0].plane.data = reinterpret_cast<const std::int16_t*>(
            std::numeric_limits<std::uintptr_t>::max() - 31);
        i[0].plane.pitch = 64;
        i[0].plane.bytes = 1024;
    });
    // Frames outside the admitted geometry. The 16x541 output owner rejects
    // its own 1082-row request before the unit sees it.
    for (auto size : std::vector<std::pair<unsigned, unsigned>>{
             {7, 4}, {17, 4}, {16, 3}, {16, 2}, {16, 541}, {16, 600}}) {
        invalid([&] {
            Frame other(size.first, size.second);
            (void)InverseWavelet4To2Descale(other.bands(), other.out());
        });
    }
    invalid([&] { Frame big(960, 541); });
    invalid([&] { Frame wide(968, 4); });
}

// ---------------------------------------------------------------------------
// Cancellation, allocation failure and the stage-local owner.
// ---------------------------------------------------------------------------
void cancellation() {
    using R = DescaleStageResult;
    Frame f(24, 4);
    fill_all(f.output.view(), 12345);
    // Admission cancel: no write and one poll.
    {
        int polls = 0;
        check(InverseWavelet4To2Descale(f.bands(), f.out(),
                [&] { ++polls; return true; }) == R::Canceled);
        check(polls == 1);
        const auto v = f.output.view();
        for (std::size_t i = 0; i < v.bytes / 2; ++i) check(v.data[i] == 12345);
    }
    // h=4: poll 1 admission, polls 2..5 row starts, poll 6 the final check.
    // Polls 1 and 2 are before the first write; later polls may leave partial
    // private output bytes, which callers must not publish.
    for (int cancel_at = 1; cancel_at <= 7; ++cancel_at) {
        int polls = 0;
        fill_all(f.output.view(), 12345);
        const auto result = InverseWavelet4To2Descale(f.bands(), f.out(),
            [&] { return ++polls == cancel_at; });
        if (cancel_at <= 6) {
            check(result == R::Canceled);
            if (cancel_at <= 2) {
                const auto v = f.output.view();
                for (std::size_t i = 0; i < v.bytes / 2; ++i) check(v.data[i] == 12345);
            }
        } else {
            check(result == R::Complete && polls == 6);
        }
    }
    // The four aligned intermediate rows allocate per call: budget 0..3 fails
    // before any write and leaves no live aligned allocation.
    const auto live = aligned_live.load();
    for (long budget = 0; budget < 4; ++budget) {
        bool failed = false;
        fill_all(f.output.view(), 12345);
        aligned_budget = budget;
        try { (void)InverseWavelet4To2Descale(f.bands(), f.out()); }
        catch (const std::bad_alloc&) { failed = true; }
        aligned_budget = -1;
        check(failed && aligned_live.load() == live);
        const auto v = f.output.view();
        for (std::size_t i = 0; i < v.bytes / 2; ++i) check(v.data[i] == 12345);
    }
    // An exception from the cancellation callback propagates; the scratch rows
    // are released during unwinding and no output is published as complete.
    {
        int polls = 0;
        bool threw = false;
        fill_all(f.output.view(), 12345);
        try {
            (void)InverseWavelet4To2Descale(f.bands(), f.out(), [&] {
                if (++polls == 3) throw std::runtime_error("Synthetic callback exception");
                return false;
            });
        } catch (const std::runtime_error&) { threw = true; }
        check(threw && aligned_live.load() == live);
    }
    // Stage-local owner: dimensions, 4 MiB extent ceiling, alignment, zero
    // value-initialisation and the move lifecycle.
    invalid([] { OwnedDescalePlane p(0, 1); });
    invalid([] { OwnedDescalePlane p(1, 0); });
    invalid([] { OwnedDescalePlane p(kDescaleMaxOutputWidth + 1, 1); });
    invalid([] { OwnedDescalePlane p(1, kDescaleMaxOutputHeight + 1); });
    {
        OwnedDescalePlane p(1920, 1080);
        const auto v = p.view();
        check(v.width == 1920 && v.height == 1080 && v.pitch == 3840 && v.bytes == 4147200);
        check(reinterpret_cast<std::uintptr_t>(v.data) % 32 == 0);
        for (std::size_t i = 0; i < v.bytes / 2; ++i) check(v.data[i] == 0);
        OwnedDescalePlane q(1919, 1080);
        check(q.view().pitch == 3840 && q.view().bytes == 4147200);
        OwnedDescalePlane r(17, 3);
        const auto before = r.view().data;
        OwnedDescalePlane s(std::move(r));
        check(!r.view().data && !r.view().bytes && s.view().data == before);
        r = std::move(s);
        check(!s.view().data && !s.view().pitch && r.view().data == before);
        const auto owner_live = aligned_live.load();
        aligned_budget = 0;
        bool failed = false;
        try { OwnedDescalePlane no_memory(24, 4); }
        catch (const std::bad_alloc&) { failed = true; }
        aligned_budget = -1;
        check(failed && aligned_live.load() == owner_live);
    }
}

// ---------------------------------------------------------------------------
// Graph callbacks: workers 1/2/4/16, held producer, cancellation, producer
// failure and a stale generation. Worker-pool graphs write into caller-owned
// storage and never publish, so the graph-wide S2 rule is opted out explicitly.
// ---------------------------------------------------------------------------
struct Gate {
    std::mutex m;
    std::condition_variable cv;
    bool entered = false, released = false;
    void hold() {
        std::unique_lock<std::mutex> lock(m);
        entered = true;
        cv.notify_all();
        if (!cv.wait_for(lock, std::chrono::seconds(3), [&] { return released; }))
            throw std::runtime_error("Synthetic gate deadline");
    }
    bool await() {
        std::unique_lock<std::mutex> lock(m);
        return cv.wait_for(lock, std::chrono::seconds(3), [&] { return entered; });
    }
    void release() {
        std::lock_guard<std::mutex> lock(m);
        released = true;
        cv.notify_all();
    }
};

TaskKey input_key(unsigned band) { return {0, 0, 4, 0, band}; }
TaskKey stage_key() { return {0, 0, 2, 0, 0}; }
TaskKey consume_key() { return {0, 0, 2, 0, 1}; }

void graph_tests(unsigned workers) {
    const auto four = [] {
        return std::vector<TaskKey>{input_key(0), input_key(1), input_key(2), input_key(3)};
    };
    for (std::uint64_t generation = 1; generation <= 4; ++generation) {
        Generation g{144, 2, generation};
        auto owner = std::make_shared<Frame>(24, 4);
        std::weak_ptr<Frame> weak = owner;
        Gate gate;
        bool published = false;
        std::vector<TaskSpec> tasks;
        tasks.push_back({stage_key(), four(), [owner, g](const TaskContext& context) {
            const auto result = InverseWavelet4To2Descale(owner->bands(g), owner->out(g),
                [&] { return context.cancellation_requested(); });
            if (result != DescaleStageResult::Complete)
                throw std::runtime_error("Canceled descale callback");
        }});
        for (unsigned b = 0; b < 4; ++b)
            tasks.push_back({input_key(b), {}, [owner, &gate, b](const TaskContext&) {
                if (b == 0) gate.hold();
                fill_compact(owner->input[b].view(), b == 0 ? std::int16_t{4000} : std::int16_t{0});
            }});
        tasks.push_back({consume_key(), {stage_key()}, [owner, &published](const TaskContext&) {
            const auto p = owner->output.view();
            for (unsigned y = 0; y < p.height; ++y)
                for (unsigned x = 0; x < p.width; ++x)
                    check(sample(p, x, y) == 4000);
            published = true;
        }});
        {
            DecodeTaskGraph graph(g, GraphProfile::Synthetic, std::move(tasks),
                                  {4096, 65536, false});
            owner.reset();
            bool ok = false;
            std::thread thread([&] { ok = graph.run(workers); });
            const bool entered = gate.await();
            const bool pending = graph.state(0) == TaskState::Pending;
            const bool untouched = !published;
            gate.release();
            thread.join();
            check(entered && pending && untouched && ok && published && graph.quiescent());
            check(!graph.cancel({144, 2, generation + 1}));
            check(!weak.expired());
        }
        check(weak.expired());
    }
    // Cancellation with a completed private row pair and live callback scratch.
    for (bool fail_producer : {false, true}) {
        auto owner = std::make_shared<Frame>(24, 4);
        std::weak_ptr<Frame> weak = owner;
        Gate gate;
        bool published = false;
        std::vector<TaskSpec> tasks;
        tasks.push_back({stage_key(), four(), [owner, &gate](const TaskContext& context) {
            int polls = 0;
            const auto result = InverseWavelet4To2Descale(owner->bands(), owner->out(), [&] {
                if (++polls == 3) gate.hold(); // first row pair written, scratch live
                return context.cancellation_requested();
            });
            if (result == DescaleStageResult::Complete)
                throw std::runtime_error("Cancellation fixture escaped");
        }});
        for (unsigned b = 0; b < 4; ++b)
            tasks.push_back({input_key(b), {}, [&, b](const TaskContext&) {
                if (fail_producer && b == 0)
                    throw std::runtime_error("Synthetic producer failure");
            }});
        tasks.push_back({consume_key(), {stage_key()}, [&](const TaskContext&) { published = true; }});
        {
            DecodeTaskGraph graph(kGen, GraphProfile::Synthetic, std::move(tasks),
                                  {4096, 65536, false});
            owner.reset();
            bool ok = false;
            std::thread thread([&] { ok = graph.run(workers); });
            if (!fail_producer) {
                const bool entered = gate.await();
                const bool stopped = graph.cancel(kGen);
                gate.release();
                thread.join();
                check(entered && stopped);
            } else {
                thread.join();
            }
            check(!ok && !published && graph.quiescent());
            check(graph.state(0) == (fail_producer ? TaskState::Failed : TaskState::Canceled));
            check(graph.state(5) == (fail_producer ? TaskState::Failed : TaskState::Canceled));
            check(!weak.expired());
        }
        check(weak.expired());
    }
    // A wrong-generation actual callback is rejected by the unit before any
    // output write; the graph fails closed and no consumer runs.
    {
        Frame f(24, 4);
        bool consumed = false;
        DecodeTaskGraph wrong(kGen, GraphProfile::Synthetic, {
            {stage_key(), four(), [&](const TaskContext&) {
                (void)InverseWavelet4To2Descale(f.bands({144, 2, 2}), f.out());
            }},
            {input_key(0), {}, [](const TaskContext&) {}},
            {input_key(1), {}, [](const TaskContext&) {}},
            {input_key(2), {}, [](const TaskContext&) {}},
            {input_key(3), {}, [](const TaskContext&) {}},
            {consume_key(), {stage_key()}, [&](const TaskContext&) { consumed = true; }}},
            {4096, 65536, false});
        check(!wrong.run(workers) && !consumed && wrong.quiescent());
    }
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::invalid_argument("Expected mode or worker count");
        const std::string mode = argv[1];
        if (mode == "arithmetic") arithmetic();
        else if (mode == "rejection") rejection();
        else if (mode == "cancellation") cancellation();
        else {
            const auto workers = std::stoul(mode);
            if (workers != 1 && workers != 2 && workers != 4 && workers != 16)
                throw std::invalid_argument("Worker count");
            graph_tests(static_cast<unsigned>(workers));
        }
        check(aligned_live == 0);
        std::cout << "PASS SYNTHETIC descale unit checks=" << checks
                  << "; original corpus NOT TESTED\n";
        return 0;
    } catch (...) {
        std::cerr << "Descale unit test failed (details redacted).\n";
        return 1;
    }
}
