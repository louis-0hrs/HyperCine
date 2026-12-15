// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "decode_spatial_descale.h"

#include <algorithm>
#include <limits>
#include <new>
#include <stdexcept>
#include <utility>

namespace hypercine::detail {
namespace {

// Checked arithmetic: every extent is decided before any write.
std::size_t product(std::size_t a, std::size_t b) {
    if (b && a > std::numeric_limits<std::size_t>::max() / b)
        throw std::invalid_argument("Descale stage storage overflow");
    return a * b;
}

// Explicit floor division. The frozen source uses signed >> and integer
// DivideByShift; C++17 negative signed shifts are not portable.
std::int32_t floor_shift(std::int64_t v, int shift) {
    const std::int64_t d = std::int64_t{1} << shift;
    return static_cast<std::int32_t>(v >= 0 ? v / d : -((-v + d - 1) / d));
}

std::int16_t saturate(std::int64_t v) {
    return static_cast<std::int16_t>(
        std::max<std::int64_t>(-32768, std::min<std::int64_t>(32767, v)));
}

// Fused saturated SSE2 lanes: each operation clamps to signed16.
std::int32_t saturated_lane(std::int64_t v) {
    return static_cast<std::int32_t>(
        std::max<std::int64_t>(-32768, std::min<std::int64_t>(32767, v)));
}

// S(2*W(v)): the left border inserts the signed low16 bits before the
// saturated doubling, unlike the saturated interior path.
std::int16_t wrap(std::int64_t v) {
    auto r = v % 65536;
    if (r < 0) r += 65536;
    return static_cast<std::int16_t>(r >= 32768 ? r - 65536 : r);
}

struct Range { std::uintptr_t begin, end; };

Range validate(SignedPlaneView p, std::size_t cap) {
    if (!p.data || !p.width || !p.height || p.pitch % kDescalePlaneAlign ||
        p.pitch < product(p.width, 2) ||
        reinterpret_cast<std::uintptr_t>(p.data) % kDescalePlaneAlign)
        throw std::invalid_argument("Descale stage alignment or dimensions invalid");
    if (p.pitch > std::numeric_limits<std::size_t>::max() / p.height)
        throw std::invalid_argument("Descale stage extent invalid");
    const auto required = product(p.pitch, p.height);
    const auto begin = reinterpret_cast<std::uintptr_t>(p.data);
    if (required > cap || p.bytes < required || p.bytes > cap ||
        required > std::numeric_limits<std::uintptr_t>::max() - begin)
        throw std::invalid_argument("Descale stage extent invalid");
    return {begin, begin + required};
}

bool overlap(Range a, Range b) { return a.begin < b.end && b.begin < a.end; }

std::int64_t at(SignedPlaneView p, std::uint32_t x, std::uint32_t y) {
    return p.data[std::size_t(y) * (p.pitch / 2) + x];
}

// Vertical descale lowpass pair for one output row pair. The frozen source's
// lowlow pointer lags one row (spatial.c:22608 leaves `//lowlow +=
// lowlow_pitch;` commented out and advances at the end of the interior loop),
// so the interior pair at output row r reads lowlow rows r-1, r, r+1 and
// highlow row r. Everything is wide int32 until the final signed16 store.
void vertical_row(SignedPlaneView low, SignedPlaneView high,
                  std::uint32_t row, std::uint32_t height,
                  std::int16_t* even, std::int16_t* odd) {
    const auto w = low.width;
    const auto r = row;
    for (std::uint32_t x = 0; x < w; ++x) {
        std::int64_t e, o;
        if (r == 0) {
            e = floor_shift(11 * at(low, x, 0) - 4 * at(low, x, 1) + at(low, x, 2) + 4, 3)
                + at(high, x, 0);
            o = floor_shift(5 * at(low, x, 0) + 4 * at(low, x, 1) - at(low, x, 2) + 4, 3)
                - at(high, x, 0);
        } else if (r + 1 == height) {
            e = floor_shift(5 * at(low, x, r) + 4 * at(low, x, r - 1)
                            - at(low, x, r - 2) + 4, 3) + at(high, x, r);
            o = floor_shift(11 * at(low, x, r) - 4 * at(low, x, r - 1)
                            + at(low, x, r - 2) + 4, 3) - at(high, x, r);
        } else {
            e = floor_shift(at(low, x, r - 1) - at(low, x, r + 1) + 4, 3)
                + at(low, x, r) + at(high, x, r);
            o = floor_shift(at(low, x, r + 1) - at(low, x, r - 1) + 4, 3)
                + at(low, x, r) - at(high, x, r);
        }
        even[x] = saturate(floor_shift(e, 1));
        odd[x] = saturate(floor_shift(o, 1));
    }
}

// Horizontal descale row. The fast interior keeps every intermediate in the
// saturated signed16 lane (:1843-1911), the wide tail computes in int32 and
// only saturates at the store (:2074-2116), and both borders use S(2*v). The
// left border inserts W(v) first; the right border saturates after doubling
// (InvertHorizontalStrip16s.c:1762-1795, :2118-2155).
void horizontal_row(SignedPlaneView low, SignedPlaneView high,
                    std::int16_t* out, std::uint32_t width,
                    std::size_t row_pitch_samples) {
    const std::uint32_t last = width - 1;
    const std::uint32_t aligned = last - (last % 8);
    const std::uint32_t post = aligned == last ? aligned - 8 : aligned;
    const auto L = [&](std::uint32_t x) { return std::int64_t(low.data[x]); };
    const auto H = [&](std::uint32_t x) { return std::int64_t(high.data[x]); };

    {
        const auto e = floor_shift(11 * L(0) - 4 * L(1) + L(2) + 4, 3) + H(0);
        const auto o = floor_shift(5 * L(0) + 4 * L(1) - L(2) + 4, 3) - H(0);
        out[0] = saturate(2 * std::int64_t(wrap(e)));
        out[1] = saturate(2 * std::int64_t(wrap(o)));
    }
    for (std::uint32_t x = 1; x <= post; ++x) {
        auto e = saturated_lane(L(x - 1) - L(x + 1));
        e = floor_shift(saturated_lane(std::int64_t(e) + 4), 3);
        e = saturated_lane(std::int64_t(e) + L(x));
        e = saturated_lane(std::int64_t(e) + H(x));
        out[2 * x] = saturate(2 * std::int64_t(e));
        auto o = saturated_lane(L(x + 1) - L(x - 1));
        o = floor_shift(saturated_lane(std::int64_t(o) + 4), 3);
        o = saturated_lane(std::int64_t(o) + L(x));
        o = saturated_lane(std::int64_t(o) - H(x));
        out[2 * x + 1] = saturate(2 * std::int64_t(o));
    }
    for (std::uint32_t x = post + 1; x < last; ++x) {
        const auto e = std::int64_t(floor_shift(L(x - 1) - L(x + 1) + 4, 3))
                       + L(x) + H(x);
        out[2 * x] = saturate(e << 1);
        const auto o = std::int64_t(floor_shift(L(x + 1) - L(x - 1) + 4, 3))
                       + L(x) - H(x);
        out[2 * x + 1] = saturate(o << 1);
    }
    {
        const auto e = floor_shift(5 * L(last) + 4 * L(last - 1) - L(last - 2) + 4, 3)
                       + H(last);
        const auto o = floor_shift(11 * L(last) - 4 * L(last - 1) + L(last - 2) + 4, 3)
                       - H(last);
        out[2 * last] = saturate(e << 1);
        out[2 * last + 1] = saturate(o << 1);
    }
    std::fill(out + 2 * std::size_t(width), out + row_pitch_samples, std::int16_t{0});
}

} // namespace

OwnedDescalePlane::OwnedDescalePlane(std::uint32_t width, std::uint32_t height) {
    if (!width || !height || width > kDescaleMaxOutputWidth ||
        height > kDescaleMaxOutputHeight)
        throw std::invalid_argument("Owned descale plane dimensions invalid");
    width_ = width;
    height_ = height;
    pitch_ = (product(width, 2) + kDescalePlaneAlign - 1)
             / kDescalePlaneAlign * kDescalePlaneAlign;
    bytes_ = product(pitch_, height);
    if (bytes_ > kDescaleMaxOutputBytes)
        throw std::invalid_argument("Owned descale plane extent invalid");
    data_.reset(static_cast<std::int16_t*>(
        ::operator new(bytes_, std::align_val_t{kDescalePlaneAlign})));
    std::uninitialized_value_construct_n(data_.get(), bytes_ / 2);
}
void OwnedDescalePlane::Delete::operator()(std::int16_t* p) const noexcept {
    ::operator delete(p, std::align_val_t{kDescalePlaneAlign});
}
OwnedDescalePlane::OwnedDescalePlane(OwnedDescalePlane&& other) noexcept {
    *this = std::move(other);
}
OwnedDescalePlane& OwnedDescalePlane::operator=(OwnedDescalePlane&& other) noexcept {
    if (this != &other) {
        data_ = std::move(other.data_);
        width_ = std::exchange(other.width_, 0);
        height_ = std::exchange(other.height_, 0);
        pitch_ = std::exchange(other.pitch_, 0);
        bytes_ = std::exchange(other.bytes_, 0);
    }
    return *this;
}
MutableSignedPlaneView OwnedDescalePlane::view() noexcept {
    return {data_.get(), bytes_, pitch_, width_, height_};
}
SignedPlaneView OwnedDescalePlane::view() const noexcept {
    return {data_.get(), bytes_, pitch_, width_, height_};
}

DescaleStageResult InverseWavelet4To2Descale(
    const std::array<DescaleBandInput, 4>& input, DescaleLowpassOutput output,
    const std::function<bool()>& canceled) {
    const auto& first = input[0];
    const auto w = first.plane.width;
    const auto h = first.plane.height;
    if (w < 8 || w > kDescaleMaxInputWidth || w % 8 ||
        h < 4 || h > kDescaleMaxInputHeight ||
        first.channel > 2 || !first.generation.session || !first.generation.value ||
        first.wavelet != 4 || first.level != 3 || first.prescale != 2)
        throw std::invalid_argument("Descale stage identity or geometry invalid");
    if (output.channel != first.channel || !(output.generation == first.generation) ||
        output.wavelet != 2 || output.band != 0 || output.level != 2 ||
        output.prescale != 0 || output.plane.width != w * 2 ||
        output.plane.height != h * 2)
        throw std::invalid_argument("Descale stage output identity or geometry invalid");
    for (std::size_t b = 0; b < input.size(); ++b) {
        const auto& item = input[b];
        if (item.wavelet != 4 || item.level != 3 || item.prescale != 2 ||
            item.band != b || item.channel != first.channel ||
            !(item.generation == first.generation) ||
            item.plane.width != w || item.plane.height != h)
            throw std::invalid_argument("Descale stage input identity differs");
    }
    std::array<Range, 5> ranges{};
    for (std::size_t b = 0; b < input.size(); ++b)
        ranges[b] = validate(input[b].plane, kDescaleMaxInputBytes);
    ranges[4] = validate(output.plane, kDescaleMaxOutputBytes);
    for (std::size_t a = 0; a < ranges.size(); ++a)
        for (std::size_t b = 0; b < a; ++b)
            if (overlap(ranges[a], ranges[b]))
                throw std::invalid_argument("Descale stage planes overlap");
    if (canceled && canceled()) return DescaleStageResult::Canceled;
    std::array<OwnedDescalePlane, 4> rows{
        OwnedDescalePlane(w, 1), OwnedDescalePlane(w, 1),
        OwnedDescalePlane(w, 1), OwnedDescalePlane(w, 1)};
    const std::size_t out_pitch = output.plane.pitch / 2;
    for (std::uint32_t row = 0; row < h; ++row) {
        if (canceled && canceled()) return DescaleStageResult::Canceled;
        // Pair (band 0, band 2) is the vertical lowpass, (band 1, band 3) the
        // vertical highpass; horizontal combines them into one output row.
        vertical_row(input[0].plane, input[2].plane, row, h,
                     rows[0].view().data, rows[2].view().data);
        vertical_row(input[1].plane, input[3].plane, row, h,
                     rows[1].view().data, rows[3].view().data);
        std::int16_t* even = output.plane.data + std::size_t(2 * row) * out_pitch;
        std::int16_t* odd = even + out_pitch;
        horizontal_row(rows[0].view(), rows[1].view(), even, w, out_pitch);
        horizontal_row(rows[2].view(), rows[3].view(), odd, w, out_pitch);
    }
    if (canceled && canceled()) return DescaleStageResult::Canceled;
    return DescaleStageResult::Complete;
}

} // namespace hypercine::detail
