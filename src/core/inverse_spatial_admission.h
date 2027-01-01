// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <cstddef>
#include <cstdint>

namespace hypercine {
namespace detail {

// Issue #542, slice S2: host admission for one generic 2-6 inverse spatial
// level (LL/LH/HL/HH -> 2x2 frame), evaluated as pure functions.
//
// Deliberately Vulkan-header-free and loader-free: this translation unit and its
// test build with HYPERCINE_ENABLE_VULKAN=OFF and import no Vk type, so every
// refusal rule below is unit- and mutation-testable without a driver. The scalar
// arithmetic it guards is HyperCine_InverseSpatial2D_CPU
// (src/cpu/wavelet_cpu.cpp) with its own null, minimum/overflow and
// CpuPlaneExtentFits checks; this layer neither widens nor relaxes them, it
// only rejects earlier.
//
// Scope: geometry, pointer, stride, buffer and alias checks for one level. The
// multistage driver is host business and stays out of src/: upstream only has
// the signature TransformInverseSpatial(..., int scale)
// (upstream/Codec/wavelet.h:580), and no multistage driver is added here.
// Device limits (max storage size, workgroup limits) are a device-time check
// and are not asserted here, because no device is queried in this layer.

// First failing rule wins; the order below is the documented evaluation order
// and is exercised by the tests.
enum class Refusal : int {
    None = 0,
    NullPointer,       // any of the five plane bases is null
    MinimumGeometry,   // subband_width < 3 or subband_height < 3
    GeometryOverflow,  // 2 * extent is not representable in int
    OddWidth,          // subband_width is odd
    OddHeight,         // subband_height is odd
    StrideNegative,    // a plane stride is negative
    StrideTooSmall,    // a plane stride is shorter than its row extent
    StrideAlignment,   // a plane stride is not 16-sample (32-byte) aligned
    ShortBuffer,       // declared bytes do not cover the active extent
    MisalignedPointer, // a plane base is not 32-byte aligned
    RangeOverflow,     // base + bytes is not representable in uintptr_t
    PlaneAlias         // two plane byte ranges overlap
};

const char* RefusalName(Refusal refusal) noexcept;

// The scalar oracle accepts every extent >= 3; the GPU stage additionally needs
// an even extent so that each level's output width is exactly 2*width and the
// multistage pitch stays defined. Evenness is therefore a host rule, not a
// relaxation of the scalar contract.
constexpr int kMinimumSubbandExtent = 3;
// 16 int16 samples = 32 bytes; every row start keeps the base alignment.
constexpr int kStrideAlignmentSamples = 16;
constexpr std::size_t kPointerAlignmentBytes = 32;

// One caller-supplied plane: base pointer, accessible byte count and row pitch
// in int16 samples (not bytes).
struct PlaneSpan {
    void* data;
    std::size_t bytes;
    int stride;
};

// Five disjoint planes for one level. ll/lh/hl/hh are
// subband_width x subband_height; dst holds 2*subband_width x 2*subband_height
// active samples.
struct SpatialLevelRequest {
    int subband_width;
    int subband_height;
    PlaneSpan ll;
    PlaneSpan lh;
    PlaneSpan hl;
    PlaneSpan hh;
    PlaneSpan dst;
};

// Active extents of one plane in int16 samples, without any stride padding.
struct PlaneExtent {
    int columns;
    int rows;
};

PlaneExtent SubbandExtent(const SpatialLevelRequest& request) noexcept;
// Returns {0,0} for nonpositive or unrepresentable (2*extent > int) inputs, so
// direct callers never evaluate an overflowing multiply.
PlaneExtent DestinationExtent(const SpatialLevelRequest& request) noexcept;

// True when `columns x rows` at `stride` is representable in std::size_t;
// false on a negative/short stride or on multiplication overflow.
bool RequiredSamples(int columns, int rows, int stride, std::size_t& samples) noexcept;

// Full admission check. Returns Refusal::None only when every rule holds.
// Pure: no allocation, no I/O, no global state, no device query.
Refusal ValidateLevel(const SpatialLevelRequest& request) noexcept;

// Byte interval of a plane's active extent: [begin, end), end exclusive.
// Returns false when the span does not describe a representable interval.
bool PlaneByteRange(const PlaneSpan& plane, int columns, int rows,
                    std::uintptr_t& begin, std::uintptr_t& end) noexcept;

// True when two non-empty byte intervals share at least one byte.
bool RangesOverlap(std::uintptr_t first_begin, std::uintptr_t first_end,
                   std::uintptr_t second_begin, std::uintptr_t second_end) noexcept;

} // namespace detail
} // namespace hypercine
