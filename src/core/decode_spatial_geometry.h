// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "hypercine/decoder.h"

namespace HyperCine::decode_spatial {
// Shared geometry for the #782 reference and native progressive GOP1 p10.
// Channel groups are Y/Cr/Cb; both public planar views are Y/Cb/Cr.
constexpr int ChannelCount = 3;
constexpr int LevelCount = 3;
constexpr int SubbandsPerChannel = 1 + 3 * LevelCount;
constexpr bool ValidResolution(DecodeResolution r) {
    return static_cast<unsigned>(r) <= static_cast<unsigned>(DecodeResolution::Eighth);
}
constexpr int PublicPlaneIndex(int channel) { return channel == 0 ? 0 : 3 - channel; }
constexpr int FirstHighpass(int level) { return 1 + 3 * (LevelCount - 1 - level); }
constexpr int BandLevel(int subband) {
    return LevelCount - 1 - (subband == 0 ? 0 : (subband - 1) / 3);
}
constexpr int BandIndex(int subband) { return subband == 0 ? 0 : 1 + (subband - 1) % 3; }
struct Extent {
    int width;
    int height;
};
constexpr size_t PitchSamples(size_t width) { return (width + 7) & ~size_t(7); }

// Requires a validated resolution and validated wavelet-aligned coded size.
// Admission policy (profile and resource ceilings) belongs to the caller.
struct Plan {
    int width;
    int height;
    DecodeResolution resolution;
    constexpr int StageCount() const { return LevelCount - static_cast<int>(resolution); }
    constexpr int BandCount() const { return 1 + 3 * StageCount(); }
    constexpr Extent Plane(int channel, int shift) const {
        return {width / (1 << (shift + (channel != 0))), height / (1 << shift)};
    }
    constexpr Extent BandPlane(int channel, int subband) const {
        return Plane(channel, BandLevel(subband) + 1);
    }
    constexpr Extent Output(int channel) const { return Plane(channel, static_cast<int>(resolution)); }
};
} // namespace HyperCine::decode_spatial
