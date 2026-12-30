// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "metal_inverse.h"
#include "metal_inverse_experimental.h"
#include "hypercine/wavelet.h"

#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace testchain {

using hypercine::detail::MetalInverseChainLevel;

constexpr int16_t kSentinel = 0x5a5a;

inline std::size_t ActiveSamples(int rows, int columns, int stride) {
    return static_cast<std::size_t>(rows - 1) * static_cast<std::size_t>(stride) +
           static_cast<std::size_t>(columns);
}

// Host input bands allocate and expose only the last active sample. The last
// row does not reserve its unused stride suffix.
struct Band {
    int width = 0;
    int height = 0;
    int stride = 0;
    std::vector<int16_t> samples;

    static Band Minimal(int width, int height, int stride, int16_t fill) {
        if (width <= 0 || height <= 0 || stride < width) throw std::logic_error("bad band");
        Band band;
        band.width = width;
        band.height = height;
        band.stride = stride;
        band.samples.assign(ActiveSamples(height, width, stride), fill);
        return band;
    }
    int16_t At(int x, int y) const { return samples[static_cast<std::size_t>(y) * stride + x]; }
    void Set(int x, int y, int16_t value) { samples[static_cast<std::size_t>(y) * stride + x] = value; }
};

struct Plane {
    int width = 0;
    int height = 0;
    int stride = 0;
    std::vector<int16_t> samples;

    Plane() = default;
    Plane(int width, int height, int extra, int16_t fill)
        : width(width), height(height), stride(width + extra),
          samples(static_cast<std::size_t>(stride) * static_cast<std::size_t>(height), fill) {}
    int16_t At(int x, int y) const { return samples[static_cast<std::size_t>(y) * stride + x]; }
    int16_t& At(int x, int y) { return samples[static_cast<std::size_t>(y) * stride + x]; }
};

struct LevelBands {
    Band ll;
    Band lh;
    Band hl;
    Band hh;
};

inline void Fail(const std::string& message) { throw std::runtime_error(message); }

inline int16_t Scale16(int16_t value) {
    int scaled = static_cast<int>(value) * 4;
    if (scaled > 32767) scaled = 32767;
    if (scaled < -32768) scaled = -32768;
    return static_cast<int16_t>(scaled);
}

inline void Pattern(Band& band, uint32_t seed, int span) {
    uint32_t state = seed;
    for (int y = 0; y < band.height; ++y) {
        for (int x = 0; x < band.width; ++x) {
            state = state * 1664525u + 1013904223u;
            int value = static_cast<int>((state >> 16) & 0x7fffu) - 16384;
            value = (value * span) / 16384;
            band.Set(x, y, static_cast<int16_t>(value));
        }
    }
}

inline void Flat(Band& band, int16_t value) {
    for (int y = 0; y < band.height; ++y)
        for (int x = 0; x < band.width; ++x) band.Set(x, y, value);
}

inline LevelBands MakeLevel(int width, int height, int extra, uint32_t seed, int span, int16_t ll_flat = 0,
                            bool flat_ll_only = false) {
    if (extra < 0) throw std::logic_error("bad extra");
    LevelBands level;
    level.ll = Band::Minimal(width, height, width + extra, 0);
    level.lh = Band::Minimal(width, height, width + extra + 1, 0);
    level.hl = Band::Minimal(width, height, width + extra + 2, 0);
    level.hh = Band::Minimal(width, height, width + extra + 3, 0);
    if (flat_ll_only) {
        Flat(level.ll, ll_flat);
        Flat(level.lh, 0);
        Flat(level.hl, 0);
        Flat(level.hh, 0);
    } else {
        Pattern(level.ll, seed + 1u, span);
        Pattern(level.lh, seed + 2u, span);
        Pattern(level.hl, seed + 3u, span);
        Pattern(level.hh, seed + 4u, span);
        if (ll_flat) Flat(level.ll, ll_flat);
    }
    return level;
}

inline std::vector<Plane> ModelChain(const std::vector<LevelBands>& bands, const std::vector<int>& scales) {
    if (bands.size() != scales.size() || bands.empty() || bands.size() > 6) Fail("bad model request");
    std::vector<Plane> stages;
    Plane carried;
    for (std::size_t i = 0; i < bands.size(); ++i) {
        const Band& lh = bands[i].lh;
        const Band& hl = bands[i].hl;
        const Band& hh = bands[i].hh;
        if (lh.width != hl.width || lh.width != hh.width || lh.height != hl.height || lh.height != hh.height)
            Fail("fixture band shape diverged");
        const int width = lh.width;
        const int height = lh.height;
        const int16_t* ll = i == 0 ? bands[i].ll.samples.data() : carried.samples.data();
        const int ll_stride = i == 0 ? bands[i].ll.stride : carried.stride;
        Plane out(width * 2, height * 2, 0, 0);
        const auto status = HyperCine_InverseSpatial2D_CPU(
            ll, ll_stride, lh.samples.data(), lh.stride, hl.samples.data(), hl.stride, hh.samples.data(), hh.stride,
            width, height, out.samples.data(), out.stride);
        if (status != HYPERCINE_STATUS_SUCCESS) Fail("CPU inverse failed in model");
        if (scales[i] == 2) {
            for (int16_t& sample : out.samples) sample = Scale16(sample);
        } else if (scales[i] != 0) {
            Fail("model only accepts scale 0 or 2");
        }
        stages.push_back(out);
        carried = std::move(out);
    }
    return stages;
}

inline HyperCineStatus RunChain(const std::vector<LevelBands>& bands, const std::vector<int>& scales,
                                const std::vector<Plane*>& snapshots) {
    if (bands.size() != scales.size() || bands.size() != snapshots.size() || bands.empty() || bands.size() > 6)
        Fail("bad chain request");
    MetalInverseChainLevel levels[6] = {};
    for (std::size_t i = 0; i < bands.size(); ++i) {
        const Band& lh = bands[i].lh;
        MetalInverseChainLevel& level = levels[i];
        level = {};
        if (i == 0) {
            level.ll = bands[i].ll.samples.data();
            level.ll_stride = bands[i].ll.stride;
        }
        level.lh = lh.samples.data();
        level.lh_stride = lh.stride;
        level.hl = bands[i].hl.samples.data();
        level.hl_stride = bands[i].hl.stride;
        level.hh = bands[i].hh.samples.data();
        level.hh_stride = bands[i].hh.stride;
        level.width = lh.width;
        level.height = lh.height;
        if (snapshots[i]) {
            level.snapshot = snapshots[i]->samples.data();
            level.snapshot_stride = snapshots[i]->stride;
        }
        level.scale_after = scales[i];
    }
    return hypercine::detail::MetalInverseExperimentalChain(levels, static_cast<int>(bands.size()));
}

inline void CompareActive(const std::string& name, const Plane& actual, const Plane& expected,
                          int16_t padding_sentinel) {
    if (actual.width != expected.width || actual.height != expected.height)
        Fail(name + ": shape mismatch");
    if (actual.stride < actual.width) Fail(name + ": short stride");
    for (int y = 0; y < actual.height; ++y) {
        for (int x = 0; x < actual.width; ++x) {
            if (actual.At(x, y) != expected.At(x, y))
                Fail(name + ": sample (" + std::to_string(x) + "," + std::to_string(y) + ") expected " +
                     std::to_string(expected.At(x, y)) + " got " + std::to_string(actual.At(x, y)));
        }
        for (int x = actual.width; x < actual.stride; ++x) {
            if (actual.At(x, y) != padding_sentinel)
                Fail(name + ": padding written at (" + std::to_string(x) + "," + std::to_string(y) + ")");
        }
    }
}

inline bool AllEqual(const Plane& plane, int16_t value) {
    for (int16_t sample : plane.samples)
        if (sample != value) return false;
    return true;
}

inline std::size_t CountValue(const Plane& plane, int16_t value) {
    std::size_t count = 0;
    for (int y = 0; y < plane.height; ++y)
        for (int x = 0; x < plane.width; ++x)
            if (plane.At(x, y) == value) ++count;
    return count;
}

}  // namespace testchain
