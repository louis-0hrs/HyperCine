// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "core/inverse_spatial_admission.h"

#include <limits>

namespace hypercine {
namespace detail {
const char* RefusalName(Refusal refusal) noexcept {
    switch (refusal) {
        case Refusal::None: return "none";
        case Refusal::NullPointer: return "null pointer";
        case Refusal::MinimumGeometry: return "minimum geometry";
        case Refusal::GeometryOverflow: return "geometry overflow";
        case Refusal::OddWidth: return "odd width";
        case Refusal::OddHeight: return "odd height";
        case Refusal::StrideNegative: return "negative stride";
        case Refusal::StrideTooSmall: return "short stride";
        case Refusal::StrideAlignment: return "stride alignment";
        case Refusal::ShortBuffer: return "short buffer";
        case Refusal::MisalignedPointer: return "misaligned pointer";
        case Refusal::RangeOverflow: return "range overflow";
        case Refusal::PlaneAlias: return "plane alias";
    }
    return "unknown refusal";
}

PlaneExtent SubbandExtent(const SpatialLevelRequest& request) noexcept {
    return PlaneExtent{request.subband_width, request.subband_height};
}

PlaneExtent DestinationExtent(const SpatialLevelRequest& request) noexcept {
    // Direct callers may pass nonpositive or extreme extents; keep the helper
    // total and never evaluate an overflowing multiply. ValidateLevel rejects
    // nonpositive geometry and 2*extent overflow in rules 2 and 3 first.
    const auto limit = (std::numeric_limits<int>::max)() / 2;
    if (request.subband_width <= 0 || request.subband_height <= 0 ||
        request.subband_width > limit || request.subband_height > limit)
        return PlaneExtent{0, 0};
    return PlaneExtent{request.subband_width * 2, request.subband_height * 2};
}

bool RequiredSamples(int columns, int rows, int stride, std::size_t& samples) noexcept {
    if (columns <= 0 || rows <= 0 || stride < columns) return false;
    const auto columns_size = static_cast<std::size_t>(columns);
    const auto stride_size = static_cast<std::size_t>(stride);
    const auto rows_size = static_cast<std::size_t>(rows - 1);
    const auto max = (std::numeric_limits<std::size_t>::max)();
    if (rows_size > (max - columns_size) / stride_size) return false;
    samples = rows_size * stride_size + columns_size;
    return true;
}

bool PlaneByteRange(const PlaneSpan& plane, int columns, int rows,
                    std::uintptr_t& begin, std::uintptr_t& end) noexcept {
    if (!plane.data) return false;
    std::size_t samples = 0;
    if (!RequiredSamples(columns, rows, plane.stride, samples)) return false;
    if (samples > (std::numeric_limits<std::size_t>::max)() / sizeof(int16_t))
        return false;
    const auto bytes = samples * sizeof(int16_t);
    const auto base = reinterpret_cast<std::uintptr_t>(plane.data);
    if (bytes > (std::numeric_limits<std::uintptr_t>::max)() - base) return false;
    begin = base;
    end = base + bytes;
    return true;
}

bool RangesOverlap(std::uintptr_t first_begin, std::uintptr_t first_end,
                   std::uintptr_t second_begin, std::uintptr_t second_end) noexcept {
    if (first_begin >= first_end || second_begin >= second_end) return false;
    return first_begin < second_end && second_begin < first_end;
}

Refusal ValidateLevel(const SpatialLevelRequest& request) noexcept {
    const PlaneSpan* planes[5] = {
        &request.ll, &request.lh, &request.hl, &request.hh, &request.dst
    };

    // 1. Null bases: never dereference or range-check an unknown address.
    for (const auto* plane : planes)
        if (!plane->data) return Refusal::NullPointer;

    // 2. Minimum geometry, identical lower bound to the scalar oracle.
    if (request.subband_width < kMinimumSubbandExtent ||
        request.subband_height < kMinimumSubbandExtent)
        return Refusal::MinimumGeometry;

    // 3. Overflow: the reconstruction extent must stay representable.
    const auto int_limit = (std::numeric_limits<int>::max)() / 2;
    if (request.subband_width > int_limit || request.subband_height > int_limit)
        return Refusal::GeometryOverflow;

    // 4./5. Even extents keep the level chain's pitch defined.
    if (request.subband_width % 2 != 0) return Refusal::OddWidth;
    if (request.subband_height % 2 != 0) return Refusal::OddHeight;

    // 6. Negative strides precede the short-stride rule (documented order).
    for (const auto* plane : planes)
        if (plane->stride < 0) return Refusal::StrideNegative;

    // 7. Short strides: a stride below the row extent would make rows overlap
    // inside one plane.
    const int extents[5] = {
        request.subband_width, request.subband_width, request.subband_width,
        request.subband_width, request.subband_width * 2
    };
    for (int index = 0; index < 5; ++index)
        if (planes[index]->stride < extents[index]) return Refusal::StrideTooSmall;

    // 8. Row pitch alignment: each row starts at a 32-byte boundary offset
    // from an already aligned base, so the shader's row offset stays aligned.
    for (const auto* plane : planes)
        if (plane->stride % kStrideAlignmentSamples != 0)
            return Refusal::StrideAlignment;

    // 9. Short buffers: the caller's byte count must cover the active extent
    // including every padded row.
    const PlaneExtent subband = SubbandExtent(request);
    const PlaneExtent destination = DestinationExtent(request);
    const PlaneExtent extents_by_plane[5] = {
        subband, subband, subband, subband, destination
    };
    for (int index = 0; index < 5; ++index) {
        std::size_t samples = 0;
        if (!RequiredSamples(extents_by_plane[index].columns,
                             extents_by_plane[index].rows,
                             planes[index]->stride, samples))
            return Refusal::ShortBuffer;
        if (samples > (std::numeric_limits<std::size_t>::max)() / sizeof(int16_t))
            return Refusal::ShortBuffer;
        if (planes[index]->bytes < samples * sizeof(int16_t))
            return Refusal::ShortBuffer;
    }

    // 10. Base alignment, checked only after the span is known to be valid.
    for (const auto* plane : planes)
        if (reinterpret_cast<std::uintptr_t>(plane->data) % kPointerAlignmentBytes != 0)
            return Refusal::MisalignedPointer;

    // 11./12. Disjoint planes: every byte range must be representable and no
    // two planes may share a byte, in either direction.
    std::uintptr_t begins[5] = {};
    std::uintptr_t ends[5] = {};
    for (int index = 0; index < 5; ++index) {
        const auto& extent = extents_by_plane[index];
        if (!PlaneByteRange(*planes[index], extent.columns, extent.rows,
                            begins[index], ends[index]))
            return Refusal::RangeOverflow;
    }
    for (int first = 0; first < 5; ++first) {
        for (int second = first + 1; second < 5; ++second) {
            if (RangesOverlap(begins[first], ends[first],
                              begins[second], ends[second]))
                return Refusal::PlaneAlias;
        }
    }

    return Refusal::None;
}

} // namespace detail
} // namespace hypercine
