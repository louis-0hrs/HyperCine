// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

// Private research unit: wavelet4 bands 0..3 -> wavelet2 band 0 with descale 2
// (issue #144 slice 2). Synthetic only: no CFHD parsing, temporal inverse,
// output conversion or decoder profile. The arithmetic is transcribed from the
// frozen upstream/Codec/{spatial.c,InvertHorizontalStrip16s.c} and graded by
// the slice-1 rule oracle, tests/test_spatial_descale_contract.py.
//
// The existing OwnedSignedPlane rejects dimensions over 960, so it cannot own
// the 4K case's 1920x1080 output. OwnedDescalePlane is the stage-local
// move-only owner for that output; the existing owner and InverseWavelet5To4
// are not widened or changed.
#include "decode_spatial_scalar.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>

namespace hypercine::detail {

inline constexpr std::size_t kDescalePlaneAlign = 32;
inline constexpr std::uint32_t kDescaleMaxInputWidth = 960;
inline constexpr std::uint32_t kDescaleMaxInputHeight = 540;
inline constexpr std::uint32_t kDescaleMaxOutputWidth = 1920;
inline constexpr std::uint32_t kDescaleMaxOutputHeight = 1080;
// Four inputs (<= 2 MiB each) and the output (1920x1080 = 4,147,200 bytes
// fits in 4 MiB) are outside this unit's ownership; these are the per-plane
// extent ceilings.
inline constexpr std::size_t kDescaleMaxInputBytes = 2u * 1024u * 1024u;
inline constexpr std::size_t kDescaleMaxOutputBytes = 4u * 1024u * 1024u;

// Stage-local move-only owner for the doubled output and the four aligned
// intermediate rows. Same C++17 aligned allocation/deletion pattern as
// OwnedSignedPlane, with the 1920x1080 dimension and 4 MiB extent ceiling
// that owner does not have. Storage is value-initialised to zero.
class OwnedDescalePlane {
public:
    OwnedDescalePlane(std::uint32_t width, std::uint32_t height);
    OwnedDescalePlane(OwnedDescalePlane&& other) noexcept;
    OwnedDescalePlane& operator=(OwnedDescalePlane&& other) noexcept;
    OwnedDescalePlane(const OwnedDescalePlane&) = delete;
    OwnedDescalePlane& operator=(const OwnedDescalePlane&) = delete;
    MutableSignedPlaneView view() noexcept;
    SignedPlaneView view() const noexcept;
private:
    struct Delete { void operator()(std::int16_t*) const noexcept; };
    std::unique_ptr<std::int16_t[], Delete> data_;
    std::uint32_t width_ = 0, height_ = 0;
    std::size_t pitch_ = 0, bytes_ = 0;
};

// Input identity: wavelet 4, level 3, prescale 2, physical band 0..3 in order.
// Output identity: wavelet 2, level 2, prescale 0, band 0, same channel.
struct DescaleBandInput {
    SignedPlaneView plane;
    Generation generation;
    std::uint32_t channel, wavelet, band, level, prescale;
};
struct DescaleLowpassOutput {
    MutableSignedPlaneView plane;
    Generation generation;
    std::uint32_t channel, wavelet, band, level, prescale;
};
enum class DescaleStageResult { Complete, Canceled };

// Inputs are entropy-completed and dequantized wavelet4 bands 0..3 at
// level 3, prescale 2. Output is wavelet2 band 0 at level 2, prescale 0.
//
// Geometry: input width 8..960 and a multiple of 8; height 4..540. Output must
// be exactly twice the input width and height (<= 1920x1080). The four inputs
// must share the input extent; all five planes share one nonzero generation
// and channel (0..2).
//
// Storage: every data pointer and pitch is 32-byte aligned; pitch covers every
// compact row (input width*2 bytes, output width*2 bytes); bytes covers every
// pitched row and is at most 2 MiB for an input and 4 MiB for the output.
// The four inputs and the output must be distinct, non-overlapping ranges.
// Four aligned intermediate rows of the input width are allocated internally
// and released before the call returns; allocation failure throws bad_alloc.
//
// Every invalid request is rejected with std::invalid_argument before the
// output is written. Cancellation is cooperative and is polled before the
// first write and between row pairs; a Canceled result (or an exception) may
// leave partial output bytes, and callers MUST NOT publish them. Input rows
// are not modified, and bytes beyond the output's compact 2*width samples in
// each row are zero-filled rather than left from a previous call.
//
// The four inputs are read as (band 0, band 2) and (band 1, band 3), the
// vertical lowpass/highpass pair, then combined by the horizontal stage.
DescaleStageResult InverseWavelet4To2Descale(
    const std::array<DescaleBandInput, 4>& input, DescaleLowpassOutput output,
    const std::function<bool()>& canceled = {});

} // namespace hypercine::detail
