// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "decoder_backend.h"
#include "hypercine/standalone.h" // Shared aligned allocator only.

namespace HyperCine {
struct CpuDecodePlane {
    using Samples = hypercine::standalone::AlignedVector<int16_t>;
    int width = 0;
    int height = 0;
    size_t stride = 0;
    Samples samples;
    void Allocate(int w, int h);
};
struct CpuDecodedFrame {
    struct Plane {
        int width = 0;
        int height = 0;
        size_t stride = 0;
        hypercine::standalone::AlignedVector<uint16_t> samples;
    };
    std::array<Plane, 3> planes; // Y, Cb, Cr.
};
constexpr int CpuHostMaximumWidth = 1920;
constexpr int CpuHostMaximumHeight = 1088;
// Legacy p10 GOP1 YU64 reads pairs on even LL widths and individual
// words on odd widths. The DC correction follows the read path.
constexpr int CpuHostLowpassBias(int width) { return (width & 1) ? 5 : 4; }

// Internal stages, called only with checked profile geometry. Exposed here so
// the SDK-free test can compare the same stages used by the production path.
bool DecodeCpuHostBand(const uint8_t*, size_t, const GpuEntropyBandDescriptor&, CpuDecodePlane&);
// Optional scratch-row observation for independent arithmetic verification.
// Row order in the borrowed block: low-even, low-odd, high-even, high-odd.
using CpuVerticalObserver = void (*)(const CpuDecodePlane& rows, void* context);
bool InverseCpuHostStage(const CpuDecodePlane& ll, const CpuDecodePlane& lh,
                         const CpuDecodePlane& hl, const CpuDecodePlane& hh,
                         bool descale, CpuDecodePlane& output,
                         CpuVerticalObserver observe = nullptr, void* context = nullptr);
// Optional internal witness. Bits record successful calls in packet-channel
// order (subband 0..9 and inverse level 0..2, respectively).
struct CpuDecodeTrace {
    std::array<unsigned, 3> entropy{};
    std::array<unsigned, 3> inverse{};
};
bool ReconstructCpuHostFrame(const uint8_t*, size_t, const std::vector<GpuEntropyBandDescriptor>&,
                             DecodeResolution, CpuDecodedFrame&, CpuDecodeTrace* trace = nullptr);
}  // namespace HyperCine
