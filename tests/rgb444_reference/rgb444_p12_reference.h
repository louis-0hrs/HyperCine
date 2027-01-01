// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/quality_state.h"
#include "hypercine/rgb444.h"
#include "hypercine/standalone.h"

#include <array>
#include <cstdint>

namespace hypercine { namespace rgb444 { namespace reference {

// Issue #17 S2: research-only scalar reference model for one RGB444 p12
// three-level, three-channel pyramid. It starts from synthetic quantized bands
// and produces canonical unsigned p12 source planes. It performs no entropy
// decoding, packet parsing, SDK comparison or production dispatch.
//
// The model binds two per-band declarations to every one of the 30 bands:
//   * B_QUANT from the measured p12 profile table, used to dequantize with the
//     signed midpoint rounding (upstream/Codec/quantize.c DequantizeBandRow16s);
//   * B_SCALE from the measured per-level/orientation shape, checked against
//     the profile table before any sample is transformed.
// The prescale sequence is the p12 level sequence {0, 2, 2} from
// TransformRgb444P12; a prescaled level is restored by the same factor of four
// with signed 16-bit clamping. The 2D inverse is the existing scalar 2-6
// spatial inverse (HyperCine_InverseSpatial2D_CPU), and the final signed values
// are clamped to the unsigned 12-bit source range 0..4095.

inline constexpr int kChannels = 3;
inline constexpr int kLevels = 3;
inline constexpr int kSubbandsPerChannel = 10;
inline constexpr int kBandsPerFrame = 30;

// One synthetic or reconstructed quantized band. `stride` is in int16 elements
// and must be positive, a multiple of 8 (16-byte rows) and at least `width`.
struct QuantizedBand {
    int width = 0;
    int height = 0;
    int stride = 0;
    standalone::AlignedVector<std::int16_t> coefficients;
};

// Bands are in measured stream order: channel G, R, B; per channel the lowpass
// (level 0), then level 3 LH/HL/HH, level 2 LH/HL/HH, level 1 LH/HL/HH. This
// is the same order as BandsFromQualityState/MeasuredProfileContract.
//
// `quantization` and `scale` hold the bound B_QUANT/B_SCALE tags in that same
// stream order. They must equal the measured table for `quality`; a p10 table,
// a lowpass carrying B_SCALE, or a profile mismatch is rejected.
//
// `prescale` is in finest-first level order (index 0 = level 1) and must equal
// the p12 sequence {0, 2, 2}.
struct QuantizedRgb444Frame {
    int width = 0;
    int height = 0;
    int precision = 12;
    int num_channels = kChannels;
    int num_levels = kLevels;
    int num_subbands = kSubbandsPerChannel;
    EncodingQuality quality = EncodingQuality::FilmScan3;
    std::array<QuantizedBand, kBandsPerFrame> bands{};
    std::array<int, kBandsPerFrame> quantization{};
    std::array<int, kBandsPerFrame> scale{};
    std::array<int, kLevels> prescale{{0, 2, 2}};
};

// Stream-order index helpers. `stream_channel` is 0=G, 1=R, 2=B.
// `level` is 1..3 (finest to coarsest), `orientation` is 1=LH, 2=HL, 3=HH.
// Both throw std::invalid_argument outside their declared domains.
int LowpassIndex(int stream_channel);
int BandIndex(int stream_channel, int level, int orientation);

// Reconstructs full-resolution R/G/B source planes from 30 synthetic quantized
// bands. Returns a canonical source-ordered Rgb444Frame (R, G, B), mapping the
// stream's G/R/B order explicitly to Red/Green/Blue. Throws
// std::invalid_argument for malformed geometry, storage, band counts,
// precision, prescale, or B_QUANT/B_SCALE bindings; throws std::runtime_error
// if the scalar inverse wavelet stage reports an error.
Rgb444Frame SynthesizeRgb444P12(const QuantizedRgb444Frame& quantized);

}}} // namespace hypercine::rgb444::reference
