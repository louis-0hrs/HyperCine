// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "rgb444_p12_reference.h"

#include "hypercine/rgb444_quality.h"
#include "hypercine/rgb444_transform.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <cstddef>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>

namespace hypercine { namespace rgb444 { namespace reference {
namespace {

constexpr int kMinDimension = 24;

int BandLevel(int local) {
    if (local == 0) return 0;
    if (local <= 3) return 3;
    if (local <= 6) return 2;
    return 1;
}

int BandOrientation(int local) {
    if (local == 0) return 0;
    if (local <= 3) return local;
    if (local <= 6) return local - 3;
    return local - 6;
}

void ValidateGeometry(int width, int height) {
    if (width < kMinDimension || height < kMinDimension ||
        width > kMaxFrameDimension || height > kMaxFrameDimension ||
        width % 8 != 0 || height % 8 != 0)
        throw std::invalid_argument(
            "RGB444 p12 reference requires dimensions divisible by 8 and at least 24");
    if (static_cast<std::size_t>(width) * static_cast<std::size_t>(height) >
        kMaxFramePixels)
        throw std::invalid_argument(
            "RGB444 p12 reference exceeds the RGB444 frame pixel budget");
}

void ValidateBand(const QuantizedBand& band, int expected_width,
                  int expected_height, int index) {
    if (band.width != expected_width || band.height != expected_height)
        throw std::invalid_argument(
            "RGB444 p12 reference band geometry mismatch at band " +
            std::to_string(index));
    if (band.stride < band.width || band.stride % 8 != 0)
        throw std::invalid_argument(
            "RGB444 p12 reference band stride is not 16-byte aligned at band " +
            std::to_string(index));
    const std::size_t required =
        static_cast<std::size_t>(band.stride) * static_cast<std::size_t>(band.height);
    if (band.coefficients.size() < required)
        throw std::invalid_argument(
            "RGB444 p12 reference band coefficients are truncated at band " +
            std::to_string(index));
}

std::int16_t ClampInt16(std::int32_t value) {
    if (value < std::numeric_limits<std::int16_t>::min())
        return std::numeric_limits<std::int16_t>::min();
    if (value > std::numeric_limits<std::int16_t>::max())
        return std::numeric_limits<std::int16_t>::max();
    return static_cast<std::int16_t>(value);
}

// Signed midpoint dequantization from upstream DequantizeBandRow16s, with an
// explicit saturation rather than a narrowing cast.
std::int16_t Dequantize(std::int16_t coefficient, int quantization) {
    if (quantization < 1 || quantization > 32768)
        throw std::invalid_argument("RGB444 p12 reference B_QUANT is out of range");
    const std::int32_t value = coefficient;
    std::int32_t dequantized = 0;
    if (value > 0) {
        dequantized = value * quantization + quantization / 2;
    } else if (value < 0) {
        dequantized = -((-value) * quantization + quantization / 2);
    }
    return ClampInt16(dequantized);
}

standalone::Plane DequantizeBand(const QuantizedBand& band, int quantization) {
    standalone::Plane plane(band.width, band.height);
    for (int y = 0; y < band.height; ++y) {
        const auto* source = band.coefficients.data() +
            static_cast<std::size_t>(y) * static_cast<std::size_t>(band.stride);
        auto* destination = plane.pixels.data() +
            static_cast<std::size_t>(y) * static_cast<std::size_t>(plane.stride);
        for (int x = 0; x < band.width; ++x)
            destination[x] = Dequantize(source[x], quantization);
        for (int x = band.width; x < plane.stride; ++x)
            destination[x] = 0;
    }
    return plane;
}

void RestorePrescale(standalone::Plane* plane, int prescale) {
    if (prescale == 0) return;
    if (prescale != 2)
        throw std::invalid_argument("RGB444 p12 reference prescale must be 0 or 2");
    for (int y = 0; y < plane->height; ++y) {
        auto* row = plane->pixels.data() +
            static_cast<std::size_t>(y) * static_cast<std::size_t>(plane->stride);
        for (int x = 0; x < plane->width; ++x)
            row[x] = ClampInt16(static_cast<std::int32_t>(row[x]) * 4);
        for (int x = plane->width; x < plane->stride; ++x)
            row[x] = 0;
    }
}

std::uint16_t ClampP12(std::int16_t value) {
    if (value < 0) return 0;
    if (value > 4095) return 4095;
    return static_cast<std::uint16_t>(value);
}

} // namespace

int LowpassIndex(int stream_channel) {
    if (stream_channel < 0 || stream_channel >= kChannels)
        throw std::invalid_argument("RGB444 stream channel must be 0..2");
    return stream_channel * kSubbandsPerChannel;
}

int BandIndex(int stream_channel, int level, int orientation) {
    if (stream_channel < 0 || stream_channel >= kChannels)
        throw std::invalid_argument("RGB444 stream channel must be 0..2");
    if (level < 1 || level > kLevels)
        throw std::invalid_argument("RGB444 band level must be 1..3");
    if (orientation < 1 || orientation > 3)
        throw std::invalid_argument("RGB444 band orientation must be 1..3");
    const int level_slot = level == 3 ? 0 : level == 2 ? 3 : 6;
    return stream_channel * kSubbandsPerChannel + 1 + level_slot + orientation - 1;
}

Rgb444Frame SynthesizeRgb444P12(const QuantizedRgb444Frame& quantized) {
    if (quantized.precision != 12)
        throw std::invalid_argument("RGB444 reference accepts only p12 precision");
    if (quantized.num_channels != kChannels ||
        quantized.num_levels != kLevels ||
        quantized.num_subbands != kSubbandsPerChannel)
        throw std::invalid_argument("RGB444 reference requires 3 channels, 3 levels and 10 subbands");
    ValidateGeometry(quantized.width, quantized.height);

    const ProfileContract contract = MeasuredProfileContract(quantized.quality);
    std::array<Prescale, kLevels> sequence{};
    if (!PrescaleSequenceForPrecision(12, &sequence))
        throw std::runtime_error("p12 prescale sequence is unavailable");
    for (int level = 0; level < kLevels; ++level) {
        if (quantized.prescale[static_cast<std::size_t>(level)] !=
            static_cast<int>(sequence[static_cast<std::size_t>(level)]))
            throw std::invalid_argument(
                "RGB444 reference prescale does not equal the p12 sequence");
    }

    for (int index = 0; index < kBandsPerFrame; ++index) {
        const BandContract& expected = contract.bands[static_cast<std::size_t>(index)];
        if (quantized.quantization[static_cast<std::size_t>(index)] !=
                expected.quantization ||
            quantized.scale[static_cast<std::size_t>(index)] != expected.scale)
            throw std::invalid_argument(
                "RGB444 reference B_QUANT/B_SCALE does not bind to the measured profile table at band " +
                std::to_string(index));
        const int local = index % kSubbandsPerChannel;
        const int level = BandLevel(local);
        const int divisor = level == 0 ? 8 : (1 << level);
        const int expected_width = quantized.width / divisor;
        const int expected_height = quantized.height / divisor;
        ValidateBand(quantized.bands[static_cast<std::size_t>(index)],
                     expected_width, expected_height, index);
    }

    const std::size_t source_stride_bytes =
        (static_cast<std::size_t>(quantized.width) * sizeof(std::uint16_t) + 15) &
        ~std::size_t{15};
    const std::size_t source_stride_elements = source_stride_bytes / sizeof(std::uint16_t);
    std::array<standalone::AlignedVector<std::uint16_t>, 3> source_planes{};
    for (auto& plane : source_planes)
        plane.assign(source_stride_elements * static_cast<std::size_t>(quantized.height), 0);

    // Stream channel order is G/R/B; source planes are R/G/B.
    constexpr std::array<int, kChannels> kSourceOrder{{1, 0, 2}};
    for (int stream_channel = 0; stream_channel < kChannels; ++stream_channel) {
        standalone::Plane ll = DequantizeBand(
            quantized.bands[static_cast<std::size_t>(LowpassIndex(stream_channel))],
            quantized.quantization[static_cast<std::size_t>(LowpassIndex(stream_channel))]);

        for (int level = 3; level >= 1; --level) {
            const int lh_index = BandIndex(stream_channel, level, 1);
            const int hl_index = BandIndex(stream_channel, level, 2);
            const int hh_index = BandIndex(stream_channel, level, 3);
            standalone::Plane lh = DequantizeBand(
                quantized.bands[static_cast<std::size_t>(lh_index)],
                quantized.quantization[static_cast<std::size_t>(lh_index)]);
            standalone::Plane hl = DequantizeBand(
                quantized.bands[static_cast<std::size_t>(hl_index)],
                quantized.quantization[static_cast<std::size_t>(hl_index)]);
            standalone::Plane hh = DequantizeBand(
                quantized.bands[static_cast<std::size_t>(hh_index)],
                quantized.quantization[static_cast<std::size_t>(hh_index)]);

            if (ll.width != lh.width || ll.height != lh.height ||
                ll.width != hl.width || ll.height != hl.height ||
                ll.width != hh.width || ll.height != hh.height)
                throw std::invalid_argument("RGB444 p12 reference level geometries diverge");

            standalone::Plane next(ll.width * 2, ll.height * 2);
            const HyperCineStatus status = HyperCine_InverseSpatial2D_CPU(
                ll.pixels.data(), ll.stride,
                lh.pixels.data(), lh.stride,
                hl.pixels.data(), hl.stride,
                hh.pixels.data(), hh.stride,
                ll.width, ll.height,
                next.pixels.data(), next.stride);
            if (status != HYPERCINE_STATUS_SUCCESS)
                throw std::runtime_error("RGB444 p12 reference inverse wavelet failed");
            RestorePrescale(
                &next,
                quantized.prescale[static_cast<std::size_t>(level - 1)]);
            ll = std::move(next);
        }
        if (ll.width != quantized.width || ll.height != quantized.height)
            throw std::runtime_error("RGB444 p12 reference reconstruction geometry mismatch");

        auto& source = source_planes[static_cast<std::size_t>(kSourceOrder[static_cast<std::size_t>(stream_channel)])];
        for (int y = 0; y < quantized.height; ++y) {
            const auto* row = ll.pixels.data() +
                static_cast<std::size_t>(y) * static_cast<std::size_t>(ll.stride);
            auto* destination = source.data() +
                static_cast<std::size_t>(y) * source_stride_elements;
            for (int x = 0; x < quantized.width; ++x)
                destination[x] = ClampP12(row[x]);
        }
    }

    if (static_cast<std::size_t>(quantized.width) * quantized.height >
            kMaxFramePixels ||
        source_stride_bytes * static_cast<std::size_t>(quantized.height) * 3 >
            kMaxFrameStorageBytes)
        throw std::invalid_argument("RGB444 p12 reference exceeds the RGB444 storage budget");

    FrameView view;
    view.width = quantized.width;
    view.height = quantized.height;
    view.red = {source_planes[0].data(), source_planes[0].size() * sizeof(std::uint16_t),
                source_stride_bytes};
    view.green = {source_planes[1].data(), source_planes[1].size() * sizeof(std::uint16_t),
                  source_stride_bytes};
    view.blue = {source_planes[2].data(), source_planes[2].size() * sizeof(std::uint16_t),
                 source_stride_bytes};
    return Rgb444Frame::Copy(view);
}

}}} // namespace hypercine::rgb444::reference
