// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Multilevel composition of the frozen 1-level 2-6 spatial inverse.
//
// Issue #542 asks for the inverse 2-6 spatial reconstruction to be compared
// against the scalar stages over minimum and multi-level geometry. Slices S1/S2
// (Draft #555) freeze exactly one level and the host admission; the host still
// owns the level loop, and no multistage driver exists in src/. This test pins
// what that host loop may and may not assume about the frozen level contract,
// so an opt-in backend stage can be compared against a defined expectation:
//
//   1. Geometry. A base side S supports L levels exactly while S is divisible
//      by 2^L and S >= 3 * 2^L (the forward requires an even side >= 6 at
//      every level and the inverse requires a subband side >= 3).
//   2. Exactness on the observed fixed vectors. Composing the frozen level
//      over L levels reproduces the input bit-exactly on the measured vectors
//      whenever no saved band of the forward equals the int16 bound.
//   3. A bound-value association, not a causal proof. On the fixed vectors
//      swept below, every differing output has at least one saved band value
//      equal to the int16 bound. A value sitting at the bound is not proof
//      that it was narrowed, and the sweep does not establish that narrowing
//      is the only cause; it records the association for these vectors only.
//
// Every claim below is measured on the scalar kernels; nothing is assumed.

#include "hypercine/wavelet.h"
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

int checks = 0;

void check(bool value) {
    ++checks;
    if (!value) throw std::runtime_error("Multilevel spatial inverse contract failed");
}

using Plane = std::vector<std::int16_t>;

bool forward_level(const Plane& src, int width, int height,
                   Plane& ll, Plane& lh, Plane& hl, Plane& hh) {
    const int half_w = width / 2;
    const int half_h = height / 2;
    ll.assign(static_cast<std::size_t>(half_w) * half_h, 0);
    lh.assign(static_cast<std::size_t>(half_w) * half_h, 0);
    hl.assign(static_cast<std::size_t>(half_w) * half_h, 0);
    hh.assign(static_cast<std::size_t>(half_w) * half_h, 0);
    return HyperCine_ForwardSpatial2D_CPU(
               src.data(), width, height, width,
               ll.data(), half_w, lh.data(), half_w,
               hl.data(), half_w, hh.data(), half_w) == HYPERCINE_STATUS_SUCCESS;
}

struct Pyramid {
    std::vector<Plane> ll, lh, hl, hh;
    std::vector<int> subband;
    Plane coarsest;
    int coarsest_w = 0;
    int coarsest_h = 0;
};

// Composes the frozen one-level forward exactly `levels` times.
bool forward_pyramid(const Plane& image, int base, int levels, Pyramid& out) {
    out = Pyramid{};
    Plane current = image;
    int width = base;
    int height = base;
    for (int level = 0; level < levels; ++level) {
        if (width < 6 || height < 6 || (width % 2) != 0 || (height % 2) != 0) return false;
        Plane ll, lh, hl, hh;
        if (!forward_level(current, width, height, ll, lh, hl, hh)) return false;
        out.ll.push_back(ll);
        out.lh.push_back(lh);
        out.hl.push_back(hl);
        out.hh.push_back(hh);
        out.subband.push_back(width / 2);
        current = ll;
        width /= 2;
        height /= 2;
    }
    out.coarsest = current;
    out.coarsest_w = width;
    out.coarsest_h = height;
    return true;
}

// Composes the frozen one-level inverse exactly `levels` times. Each step feeds
// the propagated LL from the deeper level, with its dimensions and row stride
// validated against that level's subband size.
bool inverse_pyramid(const Pyramid& pyramid, Plane& out) {
    const std::size_t level_count = pyramid.subband.size();
    if (pyramid.ll.size() != level_count || pyramid.lh.size() != level_count ||
        pyramid.hl.size() != level_count || pyramid.hh.size() != level_count) {
        return false;
    }
    Plane current = pyramid.coarsest;
    int width = pyramid.coarsest_w;
    int height = pyramid.coarsest_h;
    if (width < 3 || height < 3 ||
        current.size() != static_cast<std::size_t>(width) * height) {
        return false;
    }
    for (int level = static_cast<int>(level_count) - 1; level >= 0; --level) {
        const std::size_t index = static_cast<std::size_t>(level);
        const int subband = pyramid.subband[index];
        if (subband < 3 || subband != width || subband != height) return false;
        const std::size_t subband_size = static_cast<std::size_t>(subband) * subband;
        if (pyramid.ll[index].size() != subband_size ||
            pyramid.lh[index].size() != subband_size ||
            pyramid.hl[index].size() != subband_size ||
            pyramid.hh[index].size() != subband_size ||
            current.size() != subband_size) {
            return false;
        }
        Plane dst(static_cast<std::size_t>(width * 2) * (height * 2), 0);
        const HyperCineStatus status = HyperCine_InverseSpatial2D_CPU(
            current.data(), subband,
            pyramid.lh[index].data(), subband,
            pyramid.hl[index].data(), subband,
            pyramid.hh[index].data(), subband,
            subband, subband, dst.data(), width * 2);
        if (status != HYPERCINE_STATUS_SUCCESS) return false;
        current = dst;
        width *= 2;
        height *= 2;
    }
    out = current;
    return true;
}

long max_error(const Plane& a, const Plane& b) {
    check(a.size() == b.size());
    long worst = 0;
    for (std::size_t i = 0; i < a.size(); ++i) {
        worst = std::max(worst, std::labs(static_cast<long>(a[i]) - static_cast<long>(b[i])));
    }
    return worst;
}

bool at_int16_bound(const Plane& values) {
    for (const auto value : values) {
        if (value == 32767 || value == -32768) return true;
    }
    return false;
}

bool any_band_at_bound(const Pyramid& pyramid) {
    for (std::size_t level = 0; level < pyramid.ll.size(); ++level) {
        if (at_int16_bound(pyramid.ll[level]) || at_int16_bound(pyramid.lh[level]) ||
            at_int16_bound(pyramid.hl[level]) || at_int16_bound(pyramid.hh[level])) {
            return true;
        }
    }
    return false;
}

// Portable fixed fixture generator: std::mt19937 has a standardised output
// sequence, and the modulo mapping is explicit so the vectors do not depend on
// a library's std::uniform_int_distribution implementation.
Plane make_image(int base, int amplitude, unsigned seed) {
    std::mt19937 rng(seed);
    const unsigned span = static_cast<unsigned>(2 * amplitude + 1);
    Plane image(static_cast<std::size_t>(base) * base);
    for (auto& value : image) {
        value = static_cast<std::int16_t>(
            static_cast<int>(rng() % span) - amplitude);
    }
    return image;
}

// Claim 1: the composable geometry. A base side supports L levels only while
// it is divisible by 2^L and at least 3 * 2^L.
void geometry_contract() {
    // Smallest level: an even side of 6 yields 3x3 subbands, which is exactly
    // the inverse minimum. Smaller or odd input is rejected by the forward;
    // every rejection probe has full-size storage for its declared geometry.
    Plane image(6 * 6, 0);
    Plane ll, lh, hl, hh;
    check(!forward_level(Plane(4 * 4, 0), 4, 4, ll, lh, hl, hh));
    check(!forward_level(Plane(7 * 6, 0), 7, 6, ll, lh, hl, hh));
    check(!forward_level(Plane(6 * 7, 0), 6, 7, ll, lh, hl, hh));
    check(forward_level(image, 6, 6, ll, lh, hl, hh));

    // The inverse minimum is a 3x3 subband and a stride covering 2 * width.
    Plane dst(6 * 6, 0);
    check(HyperCine_InverseSpatial2D_CPU(
              ll.data(), 3, lh.data(), 3, hl.data(), 3, hh.data(), 3,
              3, 3, dst.data(), 6) == HYPERCINE_STATUS_SUCCESS);
    check(HyperCine_InverseSpatial2D_CPU(
              ll.data(), 3, lh.data(), 3, hl.data(), 3, hh.data(), 3,
              2, 3, dst.data(), 4) == HYPERCINE_STATUS_INVALID_ARGUMENT);
    check(HyperCine_InverseSpatial2D_CPU(
              ll.data(), 3, lh.data(), 3, hl.data(), 3, hh.data(), 3,
              3, 2, dst.data(), 6) == HYPERCINE_STATUS_INVALID_ARGUMENT);
    check(HyperCine_InverseSpatial2D_CPU(
              ll.data(), 3, lh.data(), 3, hl.data(), 3, hh.data(), 3,
              3, 3, dst.data(), 5) == HYPERCINE_STATUS_INVALID_ARGUMENT);

    // Feasible level count per base side: the largest L with base % 2^L == 0
    // and base >= 3 * 2^L, i.e. the last forward input stays even and >= 6.
    // Bases 10, 14 and 28 distinguish divisibility from floor(log2(base / 3)).
    Pyramid pyramid;
    check(!forward_pyramid(make_image(4, 0, 11), 4, 1, pyramid));
    for (const int base : {6, 8, 10, 12, 14, 24, 28, 48, 96}) {
        int expected = 0;
        int side = base;
        while (side >= 6 && (side % 2) == 0) {
            ++expected;
            side /= 2;
        }
        const Plane input = make_image(base, 100, 11);
        check(forward_pyramid(input, base, expected, pyramid));
        check(!forward_pyramid(input, base, expected + 1, pyramid));
    }

    // 96 supports five levels and not six, so the deepest level of a 6-level
    // comparison needs a base of at least 192.
    check(forward_pyramid(make_image(96, 100, 12), 96, 5, pyramid));
    check(!forward_pyramid(make_image(96, 100, 12), 96, 6, pyramid));
}

// Claim 2: on the measured fixed vectors, the composition is bit-exact at the
// supported depth for 10-bit input when no saved band equals the int16 bound.
void exact_for_supported_depth() {
    constexpr int base = 96;
    for (int levels = 1; levels <= 4; ++levels) {
        for (const int amplitude : {255, 1023}) {
            const Plane image = make_image(base, amplitude, 21u + static_cast<unsigned>(levels));
            Pyramid pyramid;
            check(forward_pyramid(image, base, levels, pyramid));
            check(!any_band_at_bound(pyramid));
            Plane reconstructed;
            check(inverse_pyramid(pyramid, reconstructed));
            check(max_error(image, reconstructed) == 0);
        }
    }
}

// Claim 3 (observed vectors only): in this deterministic sweep, every output
// that differs from its input has at least one saved band value equal to the
// int16 bound. That is observed association, not proof of causal narrowing:
// a value at the bound may be legitimate, and the reverse direction (a band
// at the bound implies an inexact output) is deliberately not asserted.
void sweep_band_bound_relation() {
    constexpr int base_sides[] = {12, 24, 48, 96};
    constexpr int amplitudes[] = {100, 1023, 4096, 8192, 16384};
    int cases = 0;
    int at_bound = 0;
    int inexact = 0;
    for (const int base : base_sides) {
        for (const int amplitude : amplitudes) {
            for (int levels = 1; levels <= 5; ++levels) {
                for (unsigned seed = 1; seed <= 3; ++seed) {
                    const Plane image = make_image(base, amplitude, seed * 7919u);
                    Pyramid pyramid;
                    if (!forward_pyramid(image, base, levels, pyramid)) continue;
                    Plane reconstructed;
                    check(inverse_pyramid(pyramid, reconstructed));
                    ++cases;
                    const bool bound = any_band_at_bound(pyramid);
                    const long error = max_error(image, reconstructed);
                    if (bound) ++at_bound;
                    if (error != 0) {
                        ++inexact;
                        // Observed in this sweep: a differing output has a
                        // saved band equal to the int16 bound.
                        check(bound);
                    }
                }
            }
        }
    }
    std::cout << "sweep cases=" << cases << " at_bound=" << at_bound
              << " inexact=" << inexact << "\n";
    // Re-measured on the fixed portable generator (Windows x86_64 MSVC lane).
    check(cases == 210);
    check(at_bound == 101);
    check(inexact == 101);
}

// Claim 4 (observed vectors): at the production three-level depth, the fixed
// 10-bit vectors below stay exact with no band value at the bound, while a
// measured vector above the 10-bit range has a band value at the bound and an
// output that differs from the input, at unchanged geometry and depth.
void boundary_reachable_at_production_depth() {
    constexpr int base = 96;
    constexpr int levels = 3;
    constexpr int amplitude = 1023;

    for (unsigned seed = 1; seed <= 8; ++seed) {
        const Plane image = make_image(base, amplitude, seed);
        Pyramid pyramid;
        check(forward_pyramid(image, base, levels, pyramid));
        check(!any_band_at_bound(pyramid));
        Plane reconstructed;
        check(inverse_pyramid(pyramid, reconstructed));
        check(max_error(image, reconstructed) == 0);
    }

    bool found = false;
    for (unsigned seed = 1; seed <= 8 && !found; ++seed) {
        const Plane image = make_image(base, 8192, seed);
        Pyramid pyramid;
        check(forward_pyramid(image, base, levels, pyramid));
        if (!any_band_at_bound(pyramid)) continue;
        Plane reconstructed;
        check(inverse_pyramid(pyramid, reconstructed));
        if (max_error(image, reconstructed) == 0) continue;
        found = true;
    }
    check(found);
}

// Depth >= 2 control: start from a coarsest plane whose coefficient differs
// from the saved forward output while every saved LL/detail plane stays
// unchanged. A composition that feeds the propagated LL propagates the change
// to the output; one that substitutes the saved LL at the current level
// reproduces the unmodified baseline.
void coarsest_perturbation_propagates_through_depth() {
    constexpr int base = 96;
    constexpr int levels = 3;
    const Plane image = make_image(base, 100, 41u);
    Pyramid pyramid;
    check(forward_pyramid(image, base, levels, pyramid));
    Plane baseline;
    check(inverse_pyramid(pyramid, baseline));

    Pyramid perturbed = pyramid;
    const std::size_t index = perturbed.coarsest.size() / 2;
    const int original = perturbed.coarsest[index];
    const int changed_value = original + 97 <= 32767 ? original + 97 : original - 97;
    perturbed.coarsest[index] = static_cast<std::int16_t>(changed_value);
    check(perturbed.ll == pyramid.ll);
    check(perturbed.lh == pyramid.lh);
    check(perturbed.hl == pyramid.hl);
    check(perturbed.hh == pyramid.hh);
    check(perturbed.coarsest != pyramid.coarsest);

    Plane changed;
    check(inverse_pyramid(perturbed, changed));
    check(max_error(baseline, changed) > 0);
}

// Intermediate-level detail control: perturb one coefficient at level 1 of the
// 3-level pyramid (neither the finest nor the coarsest level) and require the
// composed output to change.
void intermediate_detail_perturbation_changes_output() {
    constexpr int base = 96;
    constexpr int levels = 3;
    const Plane image = make_image(base, 100, 43u);
    Pyramid pyramid;
    check(forward_pyramid(image, base, levels, pyramid));
    Plane baseline;
    check(inverse_pyramid(pyramid, baseline));

    const std::size_t level = 1;
    check(level + 1 < static_cast<std::size_t>(levels));
    Pyramid perturbed = pyramid;
    check(!perturbed.lh[level].empty());
    const std::size_t index = perturbed.lh[level].size() / 2;
    const int original = perturbed.lh[level][index];
    const int changed_value = original + 97 <= 32767 ? original + 97 : original - 97;
    perturbed.lh[level][index] = static_cast<std::int16_t>(changed_value);
    check(perturbed.lh[level] != pyramid.lh[level]);

    Plane changed;
    check(inverse_pyramid(perturbed, changed));
    check(max_error(baseline, changed) > 0);
}

void run_named(const char* name, void (*test)()) {
    const int before = checks;
    try {
        test();
    } catch (...) {
        std::cerr << "FAIL " << name << " (details redacted)\n";
        throw;
    }
    std::cout << "PASS " << name << " checks=" << (checks - before) << "\n";
}

} // namespace

int main() {
    try {
        run_named("geometry_contract", geometry_contract);
        run_named("exact_for_supported_depth", exact_for_supported_depth);
        run_named("coarsest_perturbation_propagates_through_depth",
                  coarsest_perturbation_propagates_through_depth);
        run_named("intermediate_detail_perturbation_changes_output",
                  intermediate_detail_perturbation_changes_output);
        run_named("sweep_band_bound_relation", sweep_band_bound_relation);
        run_named("boundary_reachable_at_production_depth",
                  boundary_reachable_at_production_depth);
        std::cout << "Multilevel spatial inverse contract: "
                  << checks << " checks passed\n";
        return 0;
    } catch (...) {
        std::cerr << "Multilevel spatial inverse contract failed (details redacted).\n";
        return 1;
    }
}
