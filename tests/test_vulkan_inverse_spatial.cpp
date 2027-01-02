// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "vulkan_inverse.h"
#include "vulkan_test_seam.h"
#include "vulkan_test_device.h"
#include "hypercine/wavelet.h"
#include "../src/cpu/decode_spatial_scalar.h"
#include "reference_scalar_inverse/synthetic_vectors.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using hypercine::standalone::Plane;
using hypercine::standalone::WaveletLevel;
using hypercine::vulkan::InverseMode;
using hypercine::vulkan::InverseSpatial26;
using hypercine::vulkan::InverseSpatial26Unavailable;
using hypercine::vulkan::VulkanFrontend;

WaveletLevel fixture(int w, int h, uint32_t seed, int16_t padding = -23456) {
    WaveletLevel level{{Plane(w, h), Plane(w, h), Plane(w, h), Plane(w, h)}};
    for (std::size_t b = 0; b < level.bands.size(); ++b) {
        auto& band = level.bands[b];
        band.stride += 8 * static_cast<int>(b + 1);
        band.pixels.assign(static_cast<std::size_t>(band.stride) * h, padding);
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                seed = seed * 1664525u + 1013904223u;
                band.pixels[static_cast<std::size_t>(y) * band.stride + x] =
                    static_cast<int16_t>(static_cast<int32_t>(seed >> 16) - 32768);
            }
        }
    }
    return level;
}

Plane scalar(const WaveletLevel& level) {
    const auto& b = level.bands;
    Plane out(2 * b[0].width, 2 * b[0].height);
    if (HyperCine_InverseSpatial2D_CPU(b[0].pixels.data(), b[0].stride,
                                    b[1].pixels.data(), b[1].stride,
                                    b[2].pixels.data(), b[2].stride,
                                    b[3].pixels.data(), b[3].stride,
                                    b[0].width, b[0].height, out.pixels.data(), out.stride)
        != HYPERCINE_STATUS_SUCCESS)
        throw std::runtime_error("scalar inverse rejected the fixture");
    return out;
}

// Edge-heavy, 32-byte aligned bands for the CFHD research stage and its
// synthetic vectors (the scalar stage requires 32-byte aligned rows).
WaveletLevel Bands(int w, int h) {
    WaveletLevel in{{Plane(w, h), Plane(w, h), Plane(w, h), Plane(w, h)}};
    constexpr std::int16_t edges[] = {-32768, 32767, -16385, 16384, -9, -4, -1, 0, 3, 8};
    std::uint32_t seed = 0x1337beef;
    for (int b = 0; b < 4; ++b) {
        auto& p = in.bands[b];
        p.stride = ((w + 15) & ~15) + 16 * (b + 1);
        p.pixels.assign(p.stride * h, static_cast<std::int16_t>(-22222 + b));
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                seed = 1664525u * seed + 1013904223u;
                const bool edge = !x || !y || x == w - 1 || y == h - 1;
                p.pixels[y * p.stride + x] = edge ? edges[(x + 3 * y + b) % 10]
                    : static_cast<std::int16_t>(static_cast<int>(seed >> 16) - 32768);
            }
        }
    }
    return in;
}

Plane ScalarCfhd(const WaveletLevel& in) {
    using namespace hypercine::detail;
    constexpr Generation generation{144, 1, 1};
    const auto w = static_cast<std::uint32_t>(in.bands[0].width);
    const auto h = static_cast<std::uint32_t>(in.bands[0].height);
    std::array<SpatialBandInput, 4> inputs{};
    for (unsigned b = 0; b < inputs.size(); ++b) {
        const auto& p = in.bands[b];
        inputs[b] = {{p.pixels.data(), p.pixels.size() * 2, std::size_t(p.stride) * 2, w, h},
                     generation, 0, 5, b};
    }
    Plane out(2 * w, 2 * h);
    SpatialLowpassOutput output{{out.pixels.data(), out.pixels.size() * 2, std::size_t(out.stride) * 2,
                                 2 * w, 2 * h}, generation, 0, 4, 0};
    if (InverseWavelet5To4(inputs, output) != SpatialStageResult::Complete)
        throw std::runtime_error("scalar CFHD 5-to-4 stage failed");
    return out;
}

Plane CheckCfhd(VulkanFrontend& gpu, const WaveletLevel& in, InverseMode mode, const Plane& expected) {
    const auto before = gpu.completed_dispatches();
    auto actual = InverseSpatial26(gpu, in, mode);
    if (gpu.completed_dispatches() != before + 1)
        throw std::runtime_error("expected one Vulkan inverse dispatch");
    if (actual.width != expected.width || actual.height != expected.height ||
        actual.stride != expected.stride || actual.pixels.size() != expected.pixels.size())
        throw std::runtime_error("inverse plane layout mismatch");
    const auto mismatch = std::mismatch(actual.pixels.begin(), actual.pixels.end(), expected.pixels.begin());
    if (mismatch.first != actual.pixels.end()) {
        const auto index = mismatch.first - actual.pixels.begin();
        std::cerr << (mode == InverseMode::Spatial26 ? "Spatial26" : "CFHD 5-to-4")
                  << " " << actual.width << "x" << actual.height << " at "
                  << index % actual.stride << "," << index / actual.stride
                  << " expected " << *mismatch.second << " got " << *mismatch.first << '\n';
        throw std::runtime_error("inverse sample mismatch");
    }
    return actual;
}

struct Coverage {
    // The outer two samples per axis are produced by the border taps.
    std::array<std::size_t, 9> regions{};
    std::size_t negative = 0, positive = 0, padding = 0, dispatches = 0;

    void compare(const std::string& name, const Plane& expected, const Plane& actual) {
        if (expected.width != actual.width || expected.height != actual.height ||
            actual.stride < actual.width || actual.stride % 8 ||
            actual.pixels.size() != static_cast<std::size_t>(actual.stride) * actual.height)
            throw std::runtime_error(name + ": invalid output shape or storage");
        // Active region and output padding are tracked independently per the #916 contract:
        // active signed samples must match bit-for-bit; Vulkan wrapper zero-padding is checked separately.
        std::array<std::size_t, 9> local_regions{};
        std::size_t local_neg = 0, local_pos = 0, local_pad = 0;
        for (int y = 0; y < actual.height; ++y) {
            for (int x = 0; x < actual.width; ++x) {
                const int rx = x < 2 ? 0 : (x >= actual.width - 2 ? 2 : 1);
                const int ry = y < 2 ? 0 : (y >= actual.height - 2 ? 2 : 1);
                const auto want = expected.pixels[static_cast<std::size_t>(y) * expected.stride + x];
                const auto got = actual.pixels[static_cast<std::size_t>(y) * actual.stride + x];
                if (got != want)
                    throw std::runtime_error(name + ": exact S16 mismatch at (" +
                        std::to_string(x) + "," + std::to_string(y) + "), expected " +
                        std::to_string(want) + ", got " + std::to_string(got));
                ++local_regions[3 * ry + rx];
                local_neg += got < 0;
                local_pos += got > 0;
            }
            for (int x = actual.width; x < actual.stride; ++x) {
                if (actual.pixels[static_cast<std::size_t>(y) * actual.stride + x] != 0)
                    throw std::runtime_error(name + ": nonzero output padding at (" +
                        std::to_string(x) + "," + std::to_string(y) + ")");
                ++local_pad;
            }
        }
        for (std::size_t i = 0; i < regions.size(); ++i) regions[i] += local_regions[i];
        negative += local_neg;
        positive += local_pos;
        padding += local_pad;
        ++dispatches;
    }
};

void compare_case(VulkanFrontend& gpu, Coverage& coverage, const std::string& name,
                  const WaveletLevel& level) {
    coverage.compare(name, scalar(level), InverseSpatial26(gpu, level));
}

void invalid_inputs(VulkanFrontend& gpu) {
    std::size_t count = 0;
    auto check = [&](const char* name, const char* expected, auto edit) {
        auto level = fixture(9, 5, 0x1337beefu);
        edit(level);
        try {
            (void)InverseSpatial26(gpu, level);
        } catch (const std::invalid_argument& e) {
            if (std::string(e.what()).find(expected) == std::string::npos)
                throw std::runtime_error(std::string(name) + ": wrong refusal: " + e.what());
            ++count;
            return;
        }
        throw std::runtime_error(std::string(name) + ": invalid input accepted");
    };
    check("minimum width", "geometry", [](auto& l) { l.bands[0].width = 2; });
    check("minimum height", "geometry", [](auto& l) { l.bands[0].height = 2; });
    check("maximum width", "geometry", [](auto& l) { l.bands[0].width = 961; });
    check("maximum height", "geometry", [](auto& l) { l.bands[0].height = 541; });
    check("width overflow", "geometry", [](auto& l) { l.bands[0].width = (std::numeric_limits<int>::max)(); });
    check("negative height", "geometry", [](auto& l) { l.bands[0].height = -1; });
    check("inconsistent width", "shapes", [](auto& l) { --l.bands[1].width; });
    check("inconsistent height", "shapes", [](auto& l) { --l.bands[2].height; });
    check("negative stride", "stride", [](auto& l) { l.bands[3].stride = -8; });
    check("short stride", "stride", [](auto& l) { l.bands[3].stride = 8; });
    check("unaligned stride", "stride", [](auto& l) { ++l.bands[2].stride; });
    check("stride exceeds budget", "stride", [](auto& l) { l.bands[2].stride = (std::numeric_limits<int>::max)() & ~7; });
    check("empty storage", "storage", [](auto& l) { l.bands[2].pixels.clear(); });
    for (std::size_t b = 0; b < 4; ++b)
        check("truncated storage", "storage", [b](auto& l) { l.bands[b].pixels.pop_back(); });
    std::cout << "PASS invalid input refusals=" << count << '\n';
}

// Frozen S1 contract constants & golden hashes copied verbatim from
// tests/test_inverse_spatial26_contract.cpp (merged #916, origin/main d2f86270).
// Note the exact 19-digit offset basis used by the frozen S1 contract.
constexpr std::uint64_t kS1FnvOffset = 1469598103934665603ull;
constexpr std::uint64_t kS1FnvPrime = 1099511628211ull;

int16_t S1Sample(int plane, int y, int x) {
    std::uint32_t value = static_cast<std::uint32_t>(plane) * 0x9E3779B1u;
    value += static_cast<std::uint32_t>(y) * 0x85EBCA6Bu;
    value += static_cast<std::uint32_t>(x) * 0xC2B2AE35u;
    value ^= value >> 15;
    value *= 0x2545F491u;
    value ^= value >> 13;
    return static_cast<int16_t>(value & 0xFFFFu);
}

std::uint64_t S1HashRegion(const Plane& plane, int x_begin, int x_end,
                           int y_begin, int y_end) {
    std::uint64_t hash = kS1FnvOffset;
    for (int y = y_begin; y < y_end; ++y) {
        for (int x = x_begin; x < x_end; ++x) {
            const auto value = static_cast<std::uint16_t>(
                plane.pixels[static_cast<std::size_t>(y) * plane.stride + x]);
            hash = (hash ^ (value & 0xFFu)) * kS1FnvPrime;
            hash = (hash ^ ((value >> 8) & 0xFFu)) * kS1FnvPrime;
        }
    }
    return hash;
}

struct S1FrozenCase {
    int width;
    int height;
    std::uint64_t total;
    std::uint64_t top_row;
    std::uint64_t bottom_row;
    std::uint64_t left_column;
    std::uint64_t right_column;
    std::uint64_t interior;
};

const S1FrozenCase kS1Cases[] = {
    {3, 3, 0xf3cf59d00fd1b808ull, 0x99e524e95b05781bull, 0xd7f27cfa525d0d8dull, 0x5902c3c723b64ccfull, 0x28bec1e73b89dcb8ull, 0x8191bd0cf55751acull},
    {4, 4, 0x94dad353bad35d1cull, 0xbdc79523c9bff4a5ull, 0x7cb00f031e4fdd83ull, 0x2680989e8a14f209ull, 0x871f3949b2c5e5d9ull, 0x96d50db7158062e1ull},
    {5, 4, 0x18471b35a8a0b0fcull, 0x6801c87579633af1ull, 0x327c515ff8227335ull, 0x2680989e8a14f209ull, 0x791890b232c5bff6ull, 0x414213dc66bff932ull},
    {5, 7, 0x030ea8bb810bde70ull, 0x6801c87579633af1ull, 0x382a0f140022ee08ull, 0x420bcd7864e4acaaull, 0x78dba1ed15cdef54ull, 0x6d24bfa73ed89c1eull},
    {8, 8, 0xcf27fa2c40a44fc4ull, 0x5cd29b462bc0b51eull, 0x6659da97bb36a3b8ull, 0x1195966c3713ca49ull, 0xcd258779e7b16a43ull, 0x2465e61df4dc5434ull},
    {17, 9, 0xcbb8a056a7a1323full, 0x9b7ce3f881988e80ull, 0x01c861b2236785f8ull, 0x4fa1f8e5acb1a387ull, 0x4808d8012bcf7c31ull, 0xf1413e8342ed16a2ull},
    {32, 17, 0xd425ca4b4a149bfbull, 0x9c5a630ba3374a70ull, 0x718db043d0c99b4aull, 0x0bb1d5e91c41c3daull, 0x07ba6837457baeafull, 0x3b376be0dd9b3a73ull},
    {64, 36, 0x504f652bc8b7c23eull, 0xceddb8481a148160ull, 0x8f6248c8110808c3ull, 0x76abffdf45d95ff4ull, 0x4ed75fb799bf5861ull, 0xf2e66c9e3233eeb1ull},
    {128, 72, 0x8ac1c56f132b2c0full, 0xd5c53005f722d870ull, 0xd0634bd2478f6427ull, 0x20ae2e4c740c4b95ull, 0x906a6205498303ebull, 0x9f5edd714e63a852ull},
    {960, 540, 0x3f747227cd2c0b93ull, 0xc959076bb729c6d0ull, 0x4d139e7503c41a7full, 0xffea8d9bce88bd4dull, 0x141351c59a2e102cull, 0x6ef61271d6607113ull},
};

WaveletLevel s1_fixture(int w, int h, int extra_pad = 0, int16_t sentinel = 0x5A5A) {
    WaveletLevel level{{Plane(w, h), Plane(w, h), Plane(w, h), Plane(w, h)}};
    for (int b = 0; b < 4; ++b) {
        auto& p = level.bands[b];
        p.stride = ((w + 7) & ~7) + extra_pad * (b + 1);
        p.pixels.assign(static_cast<std::size_t>(p.stride) * h, sentinel);
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < w; ++x)
                p.pixels[static_cast<std::size_t>(y) * p.stride + x] = S1Sample(b, y, x);
    }
    return level;
}

void frozen_s1_contract_parity(VulkanFrontend& gpu, Coverage& coverage) {
    for (const auto& c : kS1Cases) {
        const auto tight = s1_fixture(c.width, c.height, 0, 0x5A5A);
        const auto wide = s1_fixture(c.width, c.height, 16, -21234);
        const Plane cpu = scalar(tight);
        const Plane gpu_tight = InverseSpatial26(gpu, tight);
        const Plane gpu_wide = InverseSpatial26(gpu, wide);
        const std::string name = "S1 frozen " + std::to_string(c.width) + "x" + std::to_string(c.height);
        coverage.compare(name + " tight", cpu, gpu_tight);
        coverage.compare(name + " wide", scalar(wide), gpu_wide);
        const int w = c.width * 2, h = c.height * 2;
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < w; ++x)
                if (gpu_tight.pixels[static_cast<std::size_t>(y) * gpu_tight.stride + x] !=
                    gpu_wide.pixels[static_cast<std::size_t>(y) * gpu_wide.stride + x])
                    throw std::runtime_error(name + ": stride independence mismatch at (" +
                                             std::to_string(x) + "," + std::to_string(y) + ")");
        for (const Plane* p : {&gpu_tight, &gpu_wide}) {
            if (S1HashRegion(*p, 0, w, 0, h) != c.total ||
                S1HashRegion(*p, 0, w, 0, 1) != c.top_row ||
                S1HashRegion(*p, 0, w, h - 1, h) != c.bottom_row ||
                S1HashRegion(*p, 0, 1, 0, h) != c.left_column ||
                S1HashRegion(*p, w - 1, w, 0, h) != c.right_column ||
                S1HashRegion(*p, 1, w - 1, 1, h - 1) != c.interior)
                throw std::runtime_error(name + ": frozen #916 FNV-1a-64 region hash mismatch on GPU output");
        }
    }
    std::cout << "PASS #916 S1 frozen geometries=10 (tight + wide asymmetric stride, 6 region hashes each)\n";
}

void analytic_constant_parity(VulkanFrontend& gpu, Coverage& coverage) {
    // Analytic constant LL=1000 with zero highpass planes reconstructs to 250 everywhere
    // (including all four borders and corners), independently of hashes.
    for (const auto shape : {std::pair<int, int>{4, 4}, {8, 8}, {17, 9}}) {
        WaveletLevel level{{Plane(shape.first, shape.second), Plane(shape.first, shape.second),
                            Plane(shape.first, shape.second), Plane(shape.first, shape.second)}};
        for (int b = 0; b < 4; ++b) {
            auto& p = level.bands[b];
            p.stride = ((shape.first + 7) & ~7) + 8;
            p.pixels.assign(static_cast<std::size_t>(p.stride) * shape.second,
                            b == 0 ? int16_t{1000} : int16_t{0});
            for (int y = 0; y < shape.second; ++y)
                for (int x = shape.first; x < p.stride; ++x)
                    p.pixels[static_cast<std::size_t>(y) * p.stride + x] = static_cast<int16_t>(0x5A5A);
        }
        const Plane cpu = scalar(level);
        const Plane actual = InverseSpatial26(gpu, level);
        const std::string name = "S1 analytic constant " + std::to_string(shape.first) + "x" +
                                 std::to_string(shape.second);
        coverage.compare(name, cpu, actual);
        for (int y = 0; y < actual.height; ++y)
            for (int x = 0; x < actual.width; ++x)
                if (actual.pixels[static_cast<std::size_t>(y) * actual.stride + x] != 250)
                    throw std::runtime_error(name + ": expected 250 at (" + std::to_string(x) +
                                             "," + std::to_string(y) + ")");
    }
    std::cout << "PASS #916 S1 analytic constant=3\n";
}

Plane pyramid(VulkanFrontend& gpu, Coverage& coverage, bool perturb) {
    auto cpu_coeffs = fixture(240, 135, 0xcafe1234u);
    auto gpu_coeffs = fixture(240, 135, 0xcafe1234u);
    if (perturb) {
        const int16_t orig = cpu_coeffs.bands[0].pixels[0];
        const int16_t changed = static_cast<int16_t>(orig + 97 <= 32767 ? orig + 97 : orig - 97);
        if (changed == orig) throw std::runtime_error("LL perturbation did not alter sample");
        cpu_coeffs.bands[0].pixels[0] = changed;
        gpu_coeffs.bands[0].pixels[0] = changed;
    }
    for (int depth = 0; depth < 3; ++depth) {
        // CPU and GPU pyramids each propagate strictly from their OWN previous level.
        Plane cpu_ll = scalar(cpu_coeffs);
        Plane gpu_ll = InverseSpatial26(gpu, gpu_coeffs);
        coverage.compare((perturb ? "perturbed pyramid level " : "pyramid level ") +
                         std::to_string(depth + 1), cpu_ll, gpu_ll);
        if (depth == 2) return gpu_ll;
        const int next_w = cpu_ll.width;
        const int next_h = cpu_ll.height;
        const auto next_seed = 0x9e3779b9u + static_cast<uint32_t>(depth);
        cpu_coeffs = fixture(next_w, next_h, next_seed);
        gpu_coeffs = fixture(next_w, next_h, next_seed);
        cpu_coeffs.bands[0] = std::move(cpu_ll);
        gpu_coeffs.bands[0] = std::move(gpu_ll);
    }
    throw std::logic_error("unreachable pyramid level");
}

struct ForwardPyramid {
    std::vector<Plane> ll, lh, hl, hh;
    std::vector<int> side;
    Plane coarsest{1, 1};
    int coarsest_side = 0;
};

Plane make_mt_image(int base, int amplitude, unsigned seed) {
    Plane img(base, base);
    std::mt19937 rng(seed);
    const unsigned span = static_cast<unsigned>(2 * amplitude + 1);
    for (int y = 0; y < base; ++y)
        for (int x = 0; x < base; ++x)
            img.pixels[static_cast<std::size_t>(y) * img.stride + x] =
                static_cast<int16_t>(static_cast<int>(rng() % span) - amplitude);
    return img;
}

bool at_int16_bound(const Plane& p) {
    for (int y = 0; y < p.height; ++y)
        for (int x = 0; x < p.width; ++x) {
            const auto v = p.pixels[static_cast<std::size_t>(y) * p.stride + x];
            if (v == -32768 || v == 32767) return true;
        }
    return false;
}

bool any_band_at_bound(const ForwardPyramid& p) {
    if (at_int16_bound(p.coarsest)) return true;
    for (std::size_t i = 0; i < p.side.size(); ++i)
        if (at_int16_bound(p.ll[i]) || at_int16_bound(p.lh[i]) ||
            at_int16_bound(p.hl[i]) || at_int16_bound(p.hh[i]))
            return true;
    return false;
}

ForwardPyramid build_forward_pyramid(const Plane& input, int levels) {
    ForwardPyramid out;
    Plane cur = input;
    for (int l = 0; l < levels; ++l) {
        const int hw = cur.width / 2, hh = cur.height / 2;
        Plane ll(hw, hh), lh(hw, hh), hl(hw, hh), hh_b(hw, hh);
        if (HyperCine_ForwardSpatial2D_CPU(
                cur.pixels.data(), cur.width, cur.height, cur.stride,
                ll.pixels.data(), ll.stride, lh.pixels.data(), lh.stride,
                hl.pixels.data(), hl.stride, hh_b.pixels.data(), hh_b.stride)
            != HYPERCINE_STATUS_SUCCESS)
            throw std::runtime_error("HyperCine_ForwardSpatial2D_CPU failed");
        out.ll.push_back(ll);
        out.lh.push_back(std::move(lh));
        out.hl.push_back(std::move(hl));
        out.hh.push_back(std::move(hh_b));
        out.side.push_back(hw);
        cur = std::move(ll);
    }
    out.coarsest_side = cur.width;
    out.coarsest = std::move(cur);
    return out;
}

std::pair<Plane, Plane> run_independent_inverse(VulkanFrontend& gpu, Coverage& coverage,
                                                const std::string& tag, const ForwardPyramid& p) {
    Plane cpu_ll = p.coarsest;
    Plane gpu_ll = p.coarsest;
    for (int l = static_cast<int>(p.side.size()) - 1; l >= 0; --l) {
        const auto idx = static_cast<std::size_t>(l);
        WaveletLevel cpu_in{{cpu_ll, p.lh[idx], p.hl[idx], p.hh[idx]}};
        WaveletLevel gpu_in{{gpu_ll, p.lh[idx], p.hl[idx], p.hh[idx]}};
        cpu_ll = scalar(cpu_in);
        gpu_ll = InverseSpatial26(gpu, gpu_in);
        coverage.compare(tag + " level=" + std::to_string(l) +
                         " sub=" + std::to_string(p.side[idx]), cpu_ll, gpu_ll);
    }
    return {std::move(cpu_ll), std::move(gpu_ll)};
}

long max_active_error(const Plane& a, const Plane& b) {
    if (a.width != b.width || a.height != b.height)
        throw std::runtime_error("plane dimensions differ for error check");
    long worst = 0;
    for (int y = 0; y < a.height; ++y)
        for (int x = 0; x < a.width; ++x)
            worst = std::max(worst, std::labs(
                static_cast<long>(a.pixels[static_cast<std::size_t>(y) * a.stride + x]) -
                static_cast<long>(b.pixels[static_cast<std::size_t>(y) * b.stride + x])));
    return worst;
}

void forward_multilevel_parity(VulkanFrontend& gpu, Coverage& coverage) {
    // 1. #916 exact 3-level 10-bit round-trip (96x96, amp=1023, seed=24).
    {
        const Plane input = make_mt_image(96, 1023, 24u);
        const auto fwd = build_forward_pyramid(input, 3);
        if (any_band_at_bound(fwd))
            throw std::runtime_error("96x96 10-bit pyramid unexpectedly hit int16 bound");
        const auto [cpu_out, gpu_out] = run_independent_inverse(gpu, coverage, "rt96x3", fwd);
        if (max_active_error(input, cpu_out) != 0 || max_active_error(input, gpu_out) != 0)
            throw std::runtime_error("96x96 3-level 10-bit round-trip was not bit-exact");
    }
    // 2. #916 coarsest LL perturbation propagates through depth 3 (96x96, amp=100, seed=41).
    {
        const Plane input = make_mt_image(96, 100, 41u);
        const auto base_fwd = build_forward_pyramid(input, 3);
        const auto [cpu_base, gpu_base] = run_independent_inverse(gpu, coverage, "llp96", base_fwd);
        auto pert_fwd = base_fwd;
        const int px = pert_fwd.coarsest.width / 2, py = pert_fwd.coarsest.height / 2;
        auto& cell = pert_fwd.coarsest.pixels[static_cast<std::size_t>(py) * pert_fwd.coarsest.stride + px];
        cell = static_cast<int16_t>(cell + 97 <= 32767 ? cell + 97 : cell - 97);
        const auto [cpu_pert, gpu_pert] = run_independent_inverse(gpu, coverage, "llp96+", pert_fwd);
        if (max_active_error(cpu_base, cpu_pert) == 0 || max_active_error(gpu_base, gpu_pert) == 0)
            throw std::runtime_error("coarsest LL perturbation did not propagate on 96x96");
    }
    // 3. #916 intermediate-level detail (LH level 1 of 3) perturbation (96x96, amp=100, seed=43).
    {
        const Plane input = make_mt_image(96, 100, 43u);
        const auto base_fwd = build_forward_pyramid(input, 3);
        const auto [cpu_base, gpu_base] = run_independent_inverse(gpu, coverage, "lhp96", base_fwd);
        auto pert_fwd = base_fwd;
        auto& lh = pert_fwd.lh[1];
        auto& cell = lh.pixels[static_cast<std::size_t>(lh.height / 2) * lh.stride + lh.width / 2];
        cell = static_cast<int16_t>(cell + 97 <= 32767 ? cell + 97 : cell - 97);
        const auto [cpu_pert, gpu_pert] = run_independent_inverse(gpu, coverage, "lhp96+", pert_fwd);
        if (max_active_error(cpu_base, cpu_pert) == 0 || max_active_error(gpu_base, gpu_pert) == 0)
            throw std::runtime_error("intermediate LH perturbation did not propagate on 96x96");
    }
    // 4. 6-level minimum-dimension exact round-trip (192x192, amp=100 -> coarsest 3x3, no saturation).
    {
        const Plane input = make_mt_image(192, 100, 61u);
        const auto fwd = build_forward_pyramid(input, 6);
        if (fwd.coarsest_side != 3)
            throw std::runtime_error("expected 3x3 coarsest subband for 6-level 192x192 exact chain");
        if (any_band_at_bound(fwd))
            throw std::runtime_error("192x192 amp=100 6-level pyramid unexpectedly hit int16 bound");
        const auto [cpu_out, gpu_out] = run_independent_inverse(gpu, coverage, "rt192x6", fwd);
        if (max_active_error(input, cpu_out) != 0 || max_active_error(input, gpu_out) != 0)
            throw std::runtime_error("192x192 6-level exact round-trip failed");
    }
    // 5. 6-level saturated CPU-vs-GPU parity (192x192, amp=1023 -> hits int16 bound at deep levels).
    {
        const Plane input = make_mt_image(192, 1023, 61u);
        const auto fwd = build_forward_pyramid(input, 6);
        if (fwd.coarsest_side != 3 || !any_band_at_bound(fwd))
            throw std::runtime_error("expected saturated 3x3 coarsest subband for 6-level 192x192 amp=1023");
        (void)run_independent_inverse(gpu, coverage, "sat192x6", fwd);
    }
    std::cout << "PASS #916 forward->inverse multilevel chains (96x3 rt + LL/LH pert + 192x6 exact + 192x6 sat)\n";
}

void gpu_parity(VulkanFrontend& gpu, Coverage& coverage) {
    compare_case(gpu, coverage, "minimum 3x3", fixture(3, 3, 0x1337beefu));
    compare_case(gpu, coverage, "minimum width", fixture(3, 11, 0x505da5u));
    compare_case(gpu, coverage, "minimum height", fixture(17, 3, 0x1c3f55u));
    compare_case(gpu, coverage, "padded 17x10 A", fixture(17, 10, 0x1337beefu, -23456));
    compare_case(gpu, coverage, "padded 17x10 B", fixture(17, 10, 0x1337beefu, 23456));

    // Force both signs through the vertical S16 clamp at the top and bottom.
    auto extreme = fixture(5, 4, 0x678aa77u);
    for (auto& band : extreme.bands) {
        for (int y = 0; y < band.height; ++y)
            for (int x = 0; x < band.width; ++x)
                band.pixels[static_cast<std::size_t>(y) * band.stride + x] =
                    (x + y) % 2 ? -32768 : 32767;
    }
    compare_case(gpu, coverage, "vertical saturation", extreme);
    frozen_s1_contract_parity(gpu, coverage);
    analytic_constant_parity(gpu, coverage);
    const auto base = pyramid(gpu, coverage, false);
    const auto perturbed = pyramid(gpu, coverage, true);
    if (base.width != 1920 || base.height != 1080 || base.pixels == perturbed.pixels)
        throw std::runtime_error("coarsest LL perturbation must propagate to 1920x1080");
    forward_multilevel_parity(gpu, coverage);
}

// A forward call creates the full session bundle and dispatches once. Its wait
// is where the existing fault seam makes the session lost or quarantines it.
void forward_convert(VulkanFrontend& gpu) {
    constexpr int width = 64, height = 16, c_stride = 32;
    std::vector<uint8_t> bgra(static_cast<std::size_t>(width) * 4u * height, 0x40);
    std::vector<int16_t> y(static_cast<std::size_t>(width) * height, 0);
    std::vector<int16_t> cr(static_cast<std::size_t>(c_stride) * height, 0);
    std::vector<int16_t> cb(static_cast<std::size_t>(c_stride) * height, 0);
    gpu.ConvertBgra(bgra.data(), bgra.size(), width, height,
                    static_cast<std::size_t>(width) * 4u,
                    y.data(), width, cr.data(), cb.data(), c_stride);
}

void check_reopen(const VulkanFrontend& baseline, const VulkanFrontend& session) {
    const auto& want = baseline.info();
    const auto& got = session.info();
    if (!got.available || got.physical_device_index != want.physical_device_index ||
        got.vendor_id != want.vendor_id || got.device_id != want.device_id ||
        got.device_type != want.device_type || got.device_name != want.device_name ||
        got.api_version != want.api_version || got.driver_version != want.driver_version ||
        got.compute_queue_family != want.compute_queue_family ||
        got.software_device != want.software_device || got.device_local_memory != want.device_local_memory)
        throw std::runtime_error("inverse control reopened a different Vulkan device");
    std::cout << "PASS reopened device index=" << got.physical_device_index
              << " name=" << got.device_name << '\n';
}

void quarantine_arm(const VulkanFrontend& baseline, bool lost) {
    using hypercine::vulkan::detail::Stage;
    using hypercine::vulkan::detail::counters;
    const std::string name = lost ? "lost-wait" : "unknown-wait";
    const auto base = counters();
    {
        VulkanFrontend session(baseline.info().physical_device_index);
        if (!session.info().available)
            throw std::runtime_error(name + ": a second frontend session is unavailable: " +
                                     session.info().notes);
        check_reopen(baseline, session);

        if (lost) {
            hypercine::vulkan::detail::fail_next_result(Stage::QueueWaitIdle, -4);
        } else {
            hypercine::vulkan::detail::fail_next_result(Stage::QueueWaitIdle, -1);
            hypercine::vulkan::detail::fail_retry_result(Stage::QueueWaitIdle, -1);
        }
        bool forward_threw = false;
        std::string forward_why;
        try {
            forward_convert(session);
        } catch (const std::exception& e) {
            forward_threw = true;
            forward_why = e.what();
        }
        if (!forward_threw)
            throw std::runtime_error(name + ": forward wait fault did not throw");
        const auto after_forward = counters();
        const uint64_t faults = after_forward.faults - base.faults;
        if (faults != (lost ? 1u : 2u))
            throw std::runtime_error(name + ": wait faults fired=" + std::to_string(faults));
        const std::string forward_marker = lost ? "VK_ERROR_DEVICE_LOST" : "completion is unknown";
        if (forward_why.find(forward_marker) == std::string::npos)
            throw std::runtime_error(name + ": forward refusal did not name '" + forward_marker +
                                     "': " + forward_why);

        // The entry guard must refuse before any driver object is created and
        // before a submit or wait can reach the queue.
        const auto before = counters();
        bool threw = false;
        std::string why;
        try {
            (void)InverseSpatial26(session, fixture(9, 5, 0x1337beefu));
        } catch (const std::exception& e) {
            threw = true;
            why = e.what();
        }
        const auto after = counters();
        if (!threw)
            throw std::runtime_error(name + ": inverse accepted a quarantined session");
        const std::string marker = lost ? "VK_ERROR_DEVICE_LOST" : "unresolved wait";
        if (why.find(marker) == std::string::npos)
            throw std::runtime_error(name + ": inverse refusal did not name '" + marker + "': " + why);
        if (after.created != before.created || after.destroyed != before.destroyed ||
            after.abandoned != before.abandoned)
            throw std::runtime_error(name + ": inverse refusal touched a driver object: created " +
                                     std::to_string(after.created - before.created) + " destroyed " +
                                     std::to_string(after.destroyed - before.destroyed) + " abandoned " +
                                     std::to_string(after.abandoned - before.abandoned));
        if (after.idle_waits != before.idle_waits || after.faults != before.faults)
            throw std::runtime_error(name + ": inverse refusal reached the queue: idle_waits " +
                                     std::to_string(after.idle_waits - before.idle_waits) + " faults " +
                                     std::to_string(after.faults - before.faults));
    }

    const auto after = counters();
    const uint64_t created = after.created - base.created;
    const uint64_t destroyed = after.destroyed - base.destroyed;
    const uint64_t lost_objects = after.lost - base.lost;
    const uint64_t abandoned = after.abandoned - base.abandoned;
    if (created != destroyed + lost_objects + abandoned || created != 20 ||
        lost_objects != 0 || abandoned != 0)
        throw std::runtime_error(name + ": teardown accounting does not close: created=" +
                                 std::to_string(created) + " destroyed=" + std::to_string(destroyed) +
                                 " lost=" + std::to_string(lost_objects) + " abandoned=" +
                                 std::to_string(abandoned));
    std::cout << "PASS " << name << " quarantine control created=" << created << '\n';
}

void quarantine_controls(const VulkanFrontend& baseline) {
    quarantine_arm(baseline, true);
    quarantine_arm(baseline, false);
}

// Independent mirror of the seam's restriction policy: a positive ceiling may
// only lower a known positive device limit.
uint64_t lower_limit(uint64_t actual, uint64_t ceiling) {
    if (ceiling == 0) return actual;
    if (actual == 0) return ceiling;
    return ceiling < actual ? ceiling : actual;
}

// Native A2 controls for the artificially lowered per-axis dispatch limits on
// the inverse stage. A 16x16 inverse level dispatches ceil(16/8)=2 workgroups on
// X and Y and 1 on Z, far inside the real A2 limits (2147483647, 65535, 65535).
// The seam can only lower limits, so every refused geometry is also a legal
// hardware geometry: the unforced retry below proves the refusal was caused by
// the restriction, never by exceeding the real device limits.
void forced_axis_controls(const VulkanFrontend& baseline) {
    using hypercine::vulkan::detail::force_next_dispatch_axis_limits;
    using hypercine::vulkan::detail::counters;
    const auto& real = baseline.info().max_compute_work_group_count;
    const uint64_t rx = real[0], ry = real[1], rz = real[2];
    std::cout << "forced-axis real limits=" << rx << ',' << ry << ',' << rz << '\n';
    const WaveletLevel level = fixture(16, 16, 0x1337beefu);
    const Plane expected = scalar(level);

    auto report_matches = [](const VulkanFrontend& s, uint64_t x, uint64_t y, uint64_t z) {
        const auto& g = s.info().max_compute_work_group_count;
        return g[0] == x && g[1] == y && g[2] == z;
    };

    // Refusal: the report must show the mixed override, the request must throw
    // the limit refusal, and no driver object or dispatch may be recorded.
    auto expect_refusal = [&](const char* name, uint64_t cx, uint64_t cy, uint64_t cz,
                              uint64_t want_x, uint64_t want_y, uint64_t want_z) {
        force_next_dispatch_axis_limits(cx, cy, cz);
        VulkanFrontend s(baseline.info().physical_device_index);
        if (!s.info().available)
            throw std::runtime_error(std::string(name) + ": session unavailable: " + s.info().notes);
        check_reopen(baseline, s);
        if (!s.is_hardware_gpu() || s.info().software_device)
            throw std::runtime_error(std::string(name) + ": reopened session is not hardware: " +
                                     s.info().device_name);
        if (!report_matches(s, want_x, want_y, want_z))
            throw std::runtime_error(std::string(name) + ": report axis limits " +
                                     std::to_string(s.info().max_compute_work_group_count[0]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[1]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[2]));
        const auto base = counters();
        const uint64_t d0 = s.completed_dispatches();
        bool threw = false;
        std::string why;
        try {
            (void)InverseSpatial26(s, level);
        } catch (const std::exception& e) {
            threw = true;
            why = e.what();
        }
        if (!threw)
            throw std::runtime_error(std::string(name) + ": inverse accepted an over-limit dispatch");
        if (why.find("Vulkan inverse exceeds device dispatch limits") == std::string::npos)
            throw std::runtime_error(std::string(name) + ": wrong refusal: " + why);
        const auto after = counters();
        if (after.created != base.created || after.destroyed != base.destroyed ||
            after.faults != base.faults || after.abandoned != base.abandoned ||
            after.lost != base.lost || after.idle_waits != base.idle_waits)
            throw std::runtime_error(std::string(name) + ": refusal touched the driver: created " +
                                     std::to_string(after.created - base.created) + " destroyed " +
                                     std::to_string(after.destroyed - base.destroyed) + " idle_waits " +
                                     std::to_string(after.idle_waits - base.idle_waits));
        const uint64_t dispatched = s.completed_dispatches() - d0;
        if (dispatched != 0)
            throw std::runtime_error(std::string(name) + ": refusal dispatched " +
                                     std::to_string(dispatched));
        std::cout << "PASS " << name << " reported=" << want_x << ',' << want_y << ',' << want_z
                  << " created=0 destroyed=0 dispatches=0\n";
    };

    // Exact-at-limit: 2x2x1 groups against the lowered ceiling 2x2x1 succeeds
    // and records exactly one real dispatch with balanced resources.
    auto expect_exact = [&](const char* name, uint64_t cx, uint64_t cy, uint64_t cz,
                            uint64_t want_x, uint64_t want_y, uint64_t want_z) {
        force_next_dispatch_axis_limits(cx, cy, cz);
        VulkanFrontend s(baseline.info().physical_device_index);
        if (!s.info().available)
            throw std::runtime_error(std::string(name) + ": session unavailable: " + s.info().notes);
        check_reopen(baseline, s);
        if (!s.is_hardware_gpu() || s.info().software_device)
            throw std::runtime_error(std::string(name) + ": reopened session is not hardware: " +
                                     s.info().device_name);
        if (!report_matches(s, want_x, want_y, want_z))
            throw std::runtime_error(std::string(name) + ": report axis limits " +
                                     std::to_string(s.info().max_compute_work_group_count[0]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[1]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[2]));
        const auto base = counters();
        const uint64_t d0 = s.completed_dispatches();
        const Plane out = InverseSpatial26(s, level);
        Coverage coverage;
        coverage.compare(std::string(name) + " parity", expected, out);
        if (s.completed_dispatches() != d0 + 1)
            throw std::runtime_error(std::string(name) + ": dispatches " +
                                     std::to_string(s.completed_dispatches() - d0));
        const auto after = counters();
        if (after.created - base.created != after.destroyed - base.destroyed ||
            after.created == base.created)
            throw std::runtime_error(std::string(name) + ": resources not balanced: created " +
                                     std::to_string(after.created - base.created) + " destroyed " +
                                     std::to_string(after.destroyed - base.destroyed));
        std::cout << "PASS " << name << " reported=" << want_x << ',' << want_y << ',' << want_z
                  << " created=" << (after.created - base.created)
                  << " destroyed=" << (after.destroyed - base.destroyed) << " dispatches=1\n";
    };

    // Mixed-axis report: only Y and Z are lowered; X keeps the actual limit.
    expect_refusal("inverse mixed X=actual Y=1 refuses Y=2", 0, 1, 1,
                   rx, lower_limit(ry, 1), lower_limit(rz, 1));
    // Exact at the lowered ceiling on all three axes.
    expect_exact("inverse exact 2x2x1 at lowered ceiling", 2, 2, 1,
                 lower_limit(rx, 2), lower_limit(ry, 2), lower_limit(rz, 1));
    // One beyond on X with Y exact at its lowered ceiling.
    expect_refusal("inverse X=1 refuses X=2", 1, 2, 1,
                   lower_limit(rx, 1), lower_limit(ry, 2), lower_limit(rz, 1));
    // One beyond on Y with X exact at its lowered ceiling.
    expect_refusal("inverse Y=1 refuses Y=2", 2, 1, 1,
                   lower_limit(rx, 2), lower_limit(ry, 1), lower_limit(rz, 1));

    // Causal bypass control and retry after reset: a fresh unforced session
    // reports the real hardware limits and dispatches the same 2x2x1 geometry
    // that the restrictions above refused. The geometry is therefore within
    // the real hardware limits; only the artificial ceiling caused the refusal.
    {
        VulkanFrontend s(baseline.info().physical_device_index);
        if (!s.info().available)
            throw std::runtime_error("unforced retry session unavailable: " + s.info().notes);
        check_reopen(baseline, s);
        if (!s.is_hardware_gpu() || s.info().software_device)
            throw std::runtime_error("unforced retry reopened session is not hardware: " +
                                     s.info().device_name);
        if (!report_matches(s, rx, ry, rz))
            throw std::runtime_error("unforced retry did not reset to real axis limits");
        const auto base = counters();
        const uint64_t d0 = s.completed_dispatches();
        const Plane out = InverseSpatial26(s, level);
        Coverage coverage;
        coverage.compare("unforced retry parity", expected, out);
        if (s.completed_dispatches() != d0 + 1)
            throw std::runtime_error("unforced retry dispatches " +
                                     std::to_string(s.completed_dispatches() - d0));
        const auto after = counters();
        if (after.created - base.created != after.destroyed - base.destroyed)
            throw std::runtime_error("unforced retry resources not balanced");
        std::cout << "PASS inverse unforced retry after reset reported=" << rx << ',' << ry << ',' << rz
                  << " created=" << (after.created - base.created)
                  << " destroyed=" << (after.destroyed - base.destroyed) << " dispatches=1\n";
    }
}

void Cfhd(VulkanFrontend& gpu) {
    constexpr auto mode = InverseMode::CfhdWavelet5To4;
    const auto before = gpu.completed_dispatches();
    for (const auto& fixture_case : ScalarSynthetic::cases) {
        auto in = Bands(static_cast<int>(fixture_case.width), static_cast<int>(fixture_case.height));
        for (unsigned b = 0; b < 4; ++b) {
            auto& p = in.bands[b];
            for (int y = 0; y < p.height; ++y)
                std::copy_n(fixture_case.input[b].data() + y * p.width, p.width,
                            p.pixels.data() + y * p.stride);
        }
        const auto expected = ScalarCfhd(in);
        if (expected.stride != expected.width || fixture_case.expected.size() != expected.pixels.size() ||
            !std::equal(fixture_case.expected.begin(), fixture_case.expected.end(),
                        expected.pixels.begin()))
            throw std::runtime_error("scalar CFHD result differs from the synthetic vector");
        CheckCfhd(gpu, in, mode, expected);
    }
    for (const auto& in : {Bands(120, 135), Bands(480, 270)})
        CheckCfhd(gpu, in, mode, ScalarCfhd(in));

    // The asymmetric last LL row selects a different endpoint in these modes.
    auto ramp = Bands(16, 4);
    for (auto& p : ramp.bands) std::fill(p.pixels.begin(), p.pixels.end(), 0);
    auto& ll = ramp.bands[0];
    for (int y = 0; y < ll.height; ++y)
        std::fill_n(ll.pixels.data() + y * ll.stride, ll.width, 8 * y);
    const auto cfhd = CheckCfhd(gpu, ramp, mode, ScalarCfhd(ramp));
    const auto cfhd_dispatches = gpu.completed_dispatches() - before;
    const auto generic = CheckCfhd(gpu, ramp, InverseMode::Spatial26, scalar(ramp));
    if (cfhd_dispatches != 6 || gpu.completed_dispatches() - before != cfhd_dispatches + 1)
        throw std::runtime_error("unexpected CFHD or generic comparator dispatch count");
    if (cfhd.pixels[6 * cfhd.stride] != 3 || cfhd.pixels[7 * cfhd.stride] != 4 ||
        generic.pixels[6 * generic.stride] != 5 || generic.pixels[7 * generic.stride] != 6)
        throw std::runtime_error("inverse modes lost their distinct LL endpoint");
    std::cout << "PASS CFHD 5-to-4 dispatches=" << cfhd_dispatches << '\n';
}

void cfhd_invalid_inputs(VulkanFrontend& gpu) {
    constexpr auto cfhd = InverseMode::CfhdWavelet5To4;
    const auto before = gpu.completed_dispatches();
    auto reject = [&](const WaveletLevel& in, InverseMode mode = InverseMode::Spatial26) {
        try {
            (void)InverseSpatial26(gpu, in, mode);
        } catch (const std::invalid_argument&) {
            return;
        }
        throw std::runtime_error("invalid inverse request accepted");
    };
    reject(Bands(2, 4));
    reject(Bands(4, 2));
    reject(Bands(961, 4));
    reject(Bands(4, 541));
    reject(Bands(16, 4), static_cast<InverseMode>(99));
    reject(Bands(8, 4), cfhd);
    reject(Bands(17, 4), cfhd);
    reject(Bands(16, 3), cfhd);
    reject(Bands(488, 4), cfhd);
    reject(Bands(16, 271), cfhd);
    for (unsigned b = 0; b < 4; ++b) {
        auto in = Bands(16, 4);
        auto& p = in.bands[b];
        --p.width;
        reject(in);
        ++p.width;
        --p.height;
        reject(in);
        ++p.height;
        const int stride = p.stride;
        p.stride = 8;
        reject(in);
        p.stride = 17;
        reject(in);
        p.stride = -8;
        reject(in);
        p.stride = stride;
        p.pixels.pop_back();
        reject(in);
    }
    if (gpu.completed_dispatches() != before)
        throw std::runtime_error("invalid inverse request reached the GPU");
    std::cout << "PASS invalid mode and CFHD refusals\n";
}
} // namespace

int main(int argc, char** argv) {
    bool required = false;
    uint32_t device_index = UINT32_MAX;
    std::string mode;
    try {
        if (argc >= 2 && std::string(argv[1]) == "--gpu-required") {
            const auto options = hypercine_test::ParseVulkanOptions(argc, argv);
            required = options.required;
            device_index = options.index;
            mode = "--gpu-required";
        } else {
            mode = argc == 2 ? argv[1] : "";
            if (argc > 2 || (argc == 2 && mode != "--invalid-only" && mode != "--expect-no-device" &&
                             mode != "--quarantine-only")) {
                std::cerr << "invalid test argument\n";
                return 1;
            }
        }
    } catch (const std::exception& e) {
        std::cerr << "invalid test argument: " << e.what() << '\n';
        return 1;
    }
    try {
        VulkanFrontend gpu(device_index);
        if (gpu.info().available && (gpu.info().physical_device_index == UINT32_MAX ||
            (device_index != UINT32_MAX && gpu.info().physical_device_index != device_index)))
            throw std::runtime_error("Vulkan session does not match the requested device index");
        if (mode == "--gpu-required") {
            if (!gpu.info().available)
                throw std::runtime_error("GPU REQUIRED: opened session unavailable: " + gpu.info().notes);
            if (!gpu.is_hardware_gpu() || gpu.info().software_device ||
                gpu.info().device_type < 1u || gpu.info().device_type > 2u)
                throw std::runtime_error("GPU REQUIRED: opened session is not a discrete or integrated GPU: " +
                                         gpu.info().device_name + " type=" +
                                         hypercine::vulkan::DeviceTypeName(gpu.info().device_type));
            if (!gpu.info().device_local_memory)
                throw std::runtime_error("GPU REQUIRED: opened session reports no device-local memory");
        }
        if (mode == "--invalid-only") {
            invalid_inputs(gpu);
            cfhd_invalid_inputs(gpu);
            return 0;
        }
        if (mode == "--expect-no-device") {
            if (gpu.info().available) throw std::runtime_error("expected no Vulkan device from the loader");
            try {
                (void)InverseSpatial26(gpu, fixture(3, 3, 0x1337beefu));
            } catch (const InverseSpatial26Unavailable& e) {
                std::cout << "PASS no-device refusal: " << e.what() << '\n';
                return 0;
            }
            throw std::runtime_error("valid inverse succeeded without a device");
        }
        if (mode == "--quarantine-only") {
            if (!gpu.info().available)
                throw InverseSpatial26Unavailable("Vulkan quarantine controls have no usable device: " +
                                                  gpu.info().notes);
            quarantine_controls(gpu);
            return 0;
        }
        if (gpu.info().available) {
            if (required && !gpu.is_hardware_gpu())
                throw std::runtime_error("GPU required but selected device is not a hardware GPU: " +
                                         gpu.info().device_name);
            quarantine_controls(gpu);
        }
        if (gpu.info().available && !gpu.info().software_device &&
            (gpu.info().device_type == 1 || gpu.info().device_type == 2))
            forced_axis_controls(gpu);
        Coverage coverage;
        gpu_parity(gpu, coverage);
        Cfhd(gpu);
        if (coverage.dispatches != 62 || gpu.completed_dispatches() != 69)
            throw std::runtime_error("unexpected inverse dispatch inventory: coverage=" +
                                     std::to_string(coverage.dispatches) + " total=" +
                                     std::to_string(gpu.completed_dispatches()));
        if (!coverage.positive || !coverage.negative || !coverage.padding ||
            std::find(coverage.regions.begin(), coverage.regions.end(), 0) != coverage.regions.end())
            throw std::runtime_error("missing signed, padding or edge/corner coverage");
        const auto& device = gpu.info();
        std::cout << "Vulkan device: " << device.device_name << " vendor=" << std::hex << device.vendor_id
                  << " device=" << device.device_id << " driver(raw)=" << device.driver_version
                  << " api(raw)=" << device.api_version << std::dec
                  << " hardware=" << gpu.is_hardware_gpu() << '\n' << gpu.ShaderFingerprint();
        std::cout << "PASS generic 2-6 dispatches=" << coverage.dispatches + 1
                  << " (coverage + one endpoint comparator)"
                  << " positive=" << coverage.positive << " negative=" << coverage.negative
                  << " output-padding=" << coverage.padding
                  << " total-dispatches=" << gpu.completed_dispatches() << '\n';
        std::cout << "Active samples by region (top-left to bottom-right):";
        for (auto count : coverage.regions) std::cout << ' ' << count;
        std::cout << '\n';
        return 0;
    } catch (const InverseSpatial26Unavailable& e) {
        const bool optional = !required && (argc == 1 || mode == "--quarantine-only");
        std::cerr << (optional ? "SKIP: " : "FAIL: ") << e.what() << '\n';
        return optional ? 77 : 1;
    } catch (const std::exception& e) {
        std::cerr << "FAIL: " << e.what() << '\n';
        return 1;
    }
}
