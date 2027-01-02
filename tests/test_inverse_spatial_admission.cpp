// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #542, slice S2: refusal table for the pure host-admission checks of
// one generic 2-6 inverse spatial level. Links only the admission module, so the
// whole table runs without a loader, without a driver and without any Vulkan
// header. Every rule is also the target of the mutation control recorded in the
// S2 section of docs/validation/SCALAR_INVERSE_2D_CONTRACT_542.md.
#include "core/inverse_spatial_admission.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>

using hypercine::detail::DestinationExtent;
using hypercine::detail::PlaneSpan;
using hypercine::detail::Refusal;
using hypercine::detail::RefusalName;
using hypercine::detail::RequiredSamples;
using hypercine::detail::RangesOverlap;
using hypercine::detail::SpatialLevelRequest;
using hypercine::detail::ValidateLevel;

namespace {

constexpr int kInputCapacity = 4096;  // int16 samples
constexpr int kDstCapacity = 16384;   // int16 samples
constexpr int kAlignmentBytes = 64;

alignas(kAlignmentBytes) int16_t g_ll[kInputCapacity];
alignas(kAlignmentBytes) int16_t g_lh[kInputCapacity];
alignas(kAlignmentBytes) int16_t g_hl[kInputCapacity];
alignas(kAlignmentBytes) int16_t g_hh[kInputCapacity];
alignas(kAlignmentBytes) int16_t g_dst[kDstCapacity];

int g_checks = 0;

void Check(bool ok, const char* message) {
    ++g_checks;
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

// Bytes the caller must provide for one plane of `columns x rows` at `stride`.
std::size_t PlaneBytes(int columns, int rows, int stride) {
    std::size_t samples = 0;
    if (!RequiredSamples(columns, rows, stride, samples)) return 0;
    return samples * sizeof(int16_t);
}

SpatialLevelRequest Make(int width, int height, int input_stride, int dst_stride) {
    SpatialLevelRequest request{};
    request.subband_width = width;
    request.subband_height = height;
    request.ll = PlaneSpan{g_ll, PlaneBytes(width, height, input_stride), input_stride};
    request.lh = PlaneSpan{g_lh, PlaneBytes(width, height, input_stride), input_stride};
    request.hl = PlaneSpan{g_hl, PlaneBytes(width, height, input_stride), input_stride};
    request.hh = PlaneSpan{g_hh, PlaneBytes(width, height, input_stride), input_stride};
    request.dst = PlaneSpan{g_dst, PlaneBytes(width * 2, height * 2, dst_stride), dst_stride};
    return request;
}

void Expect(Refusal expected, const SpatialLevelRequest& request, const char* what) {
    const Refusal actual = ValidateLevel(request);
    if (actual != expected) {
        std::fprintf(stderr, "FAIL: %s: expected refusal '%s', observed '%s'\n",
                     what, RefusalName(expected), RefusalName(actual));
        std::exit(1);
    }
    // Pure and deterministic: a second pass must agree and must not mutate.
    Check(ValidateLevel(request) == expected, what);
    ++g_checks;
}

void CheckSupportedGeometry() {
    Expect(Refusal::None, Make(4, 4, 16, 16), "4x4 minimum even level");
    Expect(Refusal::None, Make(8, 8, 16, 16), "8x8 level");
    Expect(Refusal::None, Make(16, 8, 16, 32), "16x8 level");
    Expect(Refusal::None, Make(32, 32, 32, 64), "32x32 level");
    // The documented scalar lower bound is 3, but the GPU stage needs even
    // extents; 3x4 and 4x3 are therefore refused as odd, not as too small.
    const auto three_by_four = Make(3, 4, 16, 16);
    Expect(Refusal::OddWidth, three_by_four, "3x4 is odd width");
    Expect(Refusal::OddHeight, Make(4, 3, 16, 16), "4x3 is odd height");
    Expect(Refusal::MinimumGeometry, Make(2, 4, 16, 16), "2x4 below minimum");
}

void CheckNullPointers() {
    Expect(Refusal::None, Make(8, 8, 16, 16), "baseline valid");
    {
        auto request = Make(8, 8, 16, 16);
        request.ll.data = nullptr;
        Expect(Refusal::NullPointer, request, "null LL");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.lh.data = nullptr;
        Expect(Refusal::NullPointer, request, "null LH");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.hl.data = nullptr;
        Expect(Refusal::NullPointer, request, "null HL");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.hh.data = nullptr;
        Expect(Refusal::NullPointer, request, "null HH");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.data = nullptr;
        Expect(Refusal::NullPointer, request, "null destination");
    }
    {
        SpatialLevelRequest request{};
        Expect(Refusal::NullPointer, request, "zero request");
    }
    {
        // A null base must win over every later rule, including a short buffer.
        auto request = Make(8, 8, 16, 16);
        request.hh.data = nullptr;
        request.hh.bytes = 0;
        Expect(Refusal::NullPointer, request, "null base precedes short buffer");
    }
}

void CheckGeometry() {
    Expect(Refusal::MinimumGeometry, Make(2, 2, 16, 16), "2x2 below minimum");
    Expect(Refusal::MinimumGeometry, Make(0, 8, 16, 16), "zero width");
    Expect(Refusal::MinimumGeometry, Make(8, 0, 16, 16), "zero height");
    Expect(Refusal::MinimumGeometry, Make(-8, 8, 16, 16), "negative width");
    Expect(Refusal::MinimumGeometry, Make(8, -8, 16, 16), "negative height");
    {
        // Minimum geometry wins over the odd-extent rule on a 3x3 level.
        Expect(Refusal::OddWidth, Make(3, 3, 16, 16), "3x3 is odd width");
    }
    const int int_max = (std::numeric_limits<int>::max)();
    {
        auto request = Make(8, 8, 16, 16);
        request.subband_width = int_max;
        request.subband_height = 8;
        Expect(Refusal::GeometryOverflow, request, "width overflow");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.subband_width = 8;
        request.subband_height = int_max - 1;
        Expect(Refusal::GeometryOverflow, request, "height overflow");
    }
    {
        // Largest even, 16-sample-aligned extent below 2 * extent <= INT_MAX:
        // the geometry passes, the caller's buffers are far too short.
        auto request = Make(8, 8, 16, 16);
        request.subband_width = 1073741808;
        request.subband_height = 8;
        request.ll.stride = 1073741808;
        request.lh.stride = 1073741808;
        request.hl.stride = 1073741808;
        request.hh.stride = 1073741808;
        request.dst.stride = 2147483616;
        Expect(Refusal::ShortBuffer, request, "limit geometry is representable");
    }
}

void CheckStrides() {
    {
        auto request = Make(8, 8, 16, 16);
        request.ll.stride = -16;
        Expect(Refusal::StrideNegative, request, "negative input stride");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.stride = -32;
        Expect(Refusal::StrideNegative, request, "negative destination stride");
    }
    {
        auto request = Make(16, 8, 8, 32);
        Expect(Refusal::StrideTooSmall, request, "input stride below width");
    }
    {
        auto request = Make(8, 8, 16, 8);
        Expect(Refusal::StrideTooSmall, request, "destination stride below 2x width");
    }
    {
        // A tight input stride is only admissible when it is also 32-byte
        // aligned: for width 8 the minimum legal input pitch is 16 samples.
        Expect(Refusal::StrideAlignment, Make(8, 8, 8, 16),
               "tight unaligned input pitch");
        Expect(Refusal::None, Make(16, 8, 16, 32), "tight aligned input pitch");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.hl.stride = 12;
        Expect(Refusal::StrideAlignment, request, "unaligned input stride");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.stride = 24;
        Expect(Refusal::StrideAlignment, request, "unaligned destination stride");
    }
    {
        auto request = Make(8, 8, 16, 16);
        // The destination needs 16 samples per row; a 32-sample pitch is legal.
        request.dst = PlaneSpan{g_dst, PlaneBytes(16, 16, 32), 32};
        Expect(Refusal::None, request, "wider destination pitch");
    }
}

void CheckBuffers() {
    {
        auto request = Make(8, 8, 16, 16);
        request.ll.bytes -= sizeof(int16_t);
        Expect(Refusal::ShortBuffer, request, "one sample short in LL");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.hh.bytes = PlaneBytes(8, 8, 16) - 2 * sizeof(int16_t);
        Expect(Refusal::ShortBuffer, request, "two samples short in HH");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.bytes -= sizeof(int16_t);
        Expect(Refusal::ShortBuffer, request, "one sample short in destination");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.ll.bytes = 0;
        Expect(Refusal::ShortBuffer, request, "empty LL buffer");
    }
    {
        // Exact byte counts are admitted; one byte more is still admitted.
        auto request = Make(8, 8, 16, 16);
        Expect(Refusal::None, request, "exact byte counts");
        request.dst.bytes += 64;
        Expect(Refusal::None, request, "spare destination bytes");
    }
}

void CheckAlignment() {
    {
        // 16-byte alignment is not enough: the rule requires 32-byte bases.
        // g_ll is 64-byte aligned, so base + 16 is 16- but not 32-byte aligned.
        auto request = Make(8, 8, 16, 16);
        const auto base = reinterpret_cast<std::uintptr_t>(g_ll);
        Check(base % 32 == 0, "g_ll is 32-byte aligned for the offset probe");
        request.ll.data = reinterpret_cast<void*>(base + 16);
        Expect(Refusal::MisalignedPointer, request,
               "16-byte aligned LL is not 32-byte aligned");
        request.ll.data = reinterpret_cast<void*>(base + 32);
        Expect(Refusal::None, request, "32-byte aligned LL base");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.ll.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_ll) + sizeof(int16_t));
        Expect(Refusal::MisalignedPointer, request, "2-byte misaligned LL");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_dst) + 4);
        Expect(Refusal::MisalignedPointer, request, "4-byte misaligned destination");
    }
    {
        // A 32-byte aligned base is the documented minimum, not 64.
        auto request = Make(8, 8, 16, 16);
        request.hh.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_hh) + 32);
        Expect(Refusal::None, request, "32-byte aligned interior base");
    }
}

void CheckAliasing() {
    {
        auto request = Make(8, 8, 16, 16);
        request.lh.data = g_ll;
        Expect(Refusal::PlaneAlias, request, "identical LL/LH base");
    }
    {
        auto request = Make(16, 8, 16, 32);
        // Four 32-byte-aligned planes at 256-byte steps are disjoint.
        Expect(Refusal::None, request, "disjoint 16x8 planes");
        request.hl.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_ll) + 32);
        Expect(Refusal::PlaneAlias, request, "partial LL/HL overlap");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.data = g_ll;
        Expect(Refusal::PlaneAlias, request, "destination aliases LL");
    }
    {
        // Touching but disjoint byte ranges are admitted.
        auto request = Make(16, 8, 16, 32);
        const std::size_t ll_bytes = PlaneBytes(16, 8, 16);
        Check(ll_bytes % 32 == 0, "adjacency base is 32-byte aligned");
        request.lh.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_ll) + ll_bytes);
        Expect(Refusal::None, request, "adjacent planes touch without overlap");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_ll) + 64);
        Expect(Refusal::PlaneAlias, request, "destination overlaps LL tail");
    }
}

void CheckRangeOverflow() {
    if (sizeof(std::uintptr_t) < 8) return;  // fabricated top address needs 64 bit
    auto request = Make(8, 8, 16, 16);
    const std::uintptr_t top = (std::numeric_limits<std::uintptr_t>::max)() - 31;
    request.ll.data = reinterpret_cast<void*>(top);
    Expect(Refusal::RangeOverflow, request, "base plus bytes overflows");
}

void CheckPrecedence() {
    {
        // Order: null, minimum geometry, overflow, odd, stride, buffer,
        // alignment, range, alias.
        auto request = Make(8, 8, 16, 16);
        request.ll.data = nullptr;
        request.subband_width = 2;
        Expect(Refusal::NullPointer, request, "null before minimum geometry");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.subband_width = 9;
        request.ll.stride = -16;
        Expect(Refusal::OddWidth, request, "odd width before negative stride");
    }
    {
        // Documented order: negative stride precedes short stride even when the
        // short stride is on an earlier plane.
        auto request = Make(16, 8, 8, 32);
        request.ll.stride = 8;
        request.dst.stride = -32;
        Expect(Refusal::StrideNegative, request, "negative stride before short stride");
    }
    {
        // Documented order: stride alignment before buffer length.
        auto request = Make(8, 8, 16, 16);
        request.ll.stride = 12;
        request.ll.bytes = 0;
        Expect(Refusal::StrideAlignment, request, "stride alignment before short buffer");
    }
    {
        // Documented order: buffer length before pointer alignment.
        auto request = Make(8, 8, 16, 16);
        request.lh.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_lh) + sizeof(int16_t));
        request.lh.bytes = 0;
        Expect(Refusal::ShortBuffer, request, "short buffer before misalignment");
    }
    {
        auto request = Make(8, 8, 16, 16);
        request.dst.data = reinterpret_cast<void*>(
            reinterpret_cast<std::uintptr_t>(g_dst) + 4);
        request.lh.data = g_ll;
        Expect(Refusal::MisalignedPointer, request, "alignment before alias");
    }
}

void CheckDirectExtents() {
    auto request = Make(8, 6, 16, 16);
    auto extent = DestinationExtent(request);
    Check(extent.columns == 16 && extent.rows == 12,
          "direct destination doubles valid extents");
    const auto expect_zero = [](SpatialLevelRequest probe, const char* message) {
        const auto result = DestinationExtent(probe);
        Check(result.columns == 0 && result.rows == 0, message);
    };
    request = Make(8, 8, 16, 16);
    request.subband_width = 0;
    expect_zero(request, "direct destination rejects zero width");
    request = Make(8, 8, 16, 16);
    request.subband_height = -1;
    expect_zero(request, "direct destination rejects negative height");
    request = Make(8, 8, 16, 16);
    request.subband_width = (std::numeric_limits<int>::min)();
    expect_zero(request, "direct destination rejects minimum int width");
    request = Make(8, 8, 16, 16);
    request.subband_height = (std::numeric_limits<int>::min)();
    expect_zero(request, "direct destination rejects minimum int height");
    request = Make(8, 8, 16, 16);
    request.subband_width = (std::numeric_limits<int>::max)();
    expect_zero(request, "direct destination rejects largest int width");
    const int limit = (std::numeric_limits<int>::max)() / 2;
    request = Make(8, 8, 16, 16);
    request.subband_height = limit + 1;
    expect_zero(request, "direct destination rejects unrepresentable height");
    request = Make(8, 8, 16, 16);
    request.subband_width = limit;
    request.subband_height = limit;
    extent = DestinationExtent(request);
    Check(extent.columns == limit * 2 && extent.rows == limit * 2,
          "direct destination keeps representable extreme extents");
}

void CheckHelpers() {
    std::size_t samples = 0;
    Check(RequiredSamples(8, 8, 16, samples) && samples == 7 * 16 + 8,
          "required samples formula");
    Check(!RequiredSamples(0, 8, 16, samples), "no zero columns");
    Check(!RequiredSamples(8, 0, 16, samples), "no zero rows");
    Check(!RequiredSamples(8, 8, 4, samples), "no stride below columns");
    Check(RangesOverlap(0, 8, 8, 16) == false, "touching ranges do not overlap");
    Check(RangesOverlap(0, 9, 8, 16) == true, "overlapping ranges");
    Check(RangesOverlap(8, 16, 0, 8) == false, "overlap is symmetric");
    Check(RangesOverlap(8, 16, 0, 9) == true, "overlap is symmetric on overlap");
    Check(RangesOverlap(0, 0, 0, 8) == false, "empty range never overlaps");
}

} // anonymous namespace

int main() {
    CheckSupportedGeometry();
    CheckNullPointers();
    CheckGeometry();
    CheckStrides();
    CheckBuffers();
    CheckAlignment();
    CheckAliasing();
    CheckRangeOverflow();
    CheckPrecedence();
    CheckDirectExtents();
    CheckHelpers();
    std::printf("inverse_spatial26 admission: %d checks, 0 failures\n", g_checks);
    return 0;
}
