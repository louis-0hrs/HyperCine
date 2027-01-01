// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #542, slice S1: frozen contract for one generic 2-6 inverse spatial
// level. The oracle is exactly one level: HyperCine_InverseSpatial2D_CPU
// in src/cpu/wavelet_cpu.cpp, LL/LH/HL/HH -> 2x2 frame. There is no
// multistage driver in src/; the level loop is host business and upstream only
// has the signature TransformInverseSpatial(..., int scale)
// (upstream/Codec/wavelet.h:580). This test therefore asserts nothing about
// level chains.
//
// Padding decision (see docs/validation/SCALAR_INVERSE_2D_CONTRACT_542.md):
// the generic scalar path only requires every stride to cover its extent
// (CpuPlaneExtentFits in HyperCine_InverseSpatial2D_CPU) and guarantees
// nothing about the output padding bytes. The comparison contract is therefore
// the active 2*width x 2*height region only; padding is excluded. This test
// additionally pins today's observed behaviour that the oracle leaves the
// destination padding untouched, so a future change of that observation fails
// here instead of silently invalidating the comparison rule.
//
// Reference hashes were captured at origin/main head
// 4334d3aca9701347be7648d871ff2659557349c8 and are reproducible with
//   test_inverse_spatial26_contract --emit-golden
#include "core/inverse_spatial_admission.h"
#include "hypercine/wavelet.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#if defined(_WIN32)
#include <malloc.h>
#endif
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <vector>

namespace {

using hypercine::detail::Refusal;
using hypercine::detail::RefusalName;
using hypercine::detail::ValidateLevel;
using hypercine::detail::SpatialLevelRequest;
using hypercine::detail::PlaneSpan;

// One frozen case: input subband geometry and the row padding in samples.
// The destination pitch is 2*subband_width + pad.
struct FrozenCase {
    int subband_width;
    int subband_height;
    int pad;
    std::uint64_t total;
    std::uint64_t top_row;
    std::uint64_t bottom_row;
    std::uint64_t left_column;
    std::uint64_t right_column;
    std::uint64_t interior;
};

const FrozenCase kCases[] = {
// @@GOLDEN_BEGIN@@
    {3, 3, 0, 0xf3cf59d00fd1b808ull, 0x99e524e95b05781bull, 0xd7f27cfa525d0d8dull, 0x5902c3c723b64ccfull, 0x28bec1e73b89dcb8ull, 0x8191bd0cf55751acull},
    {4, 4, 0, 0x94dad353bad35d1cull, 0xbdc79523c9bff4a5ull, 0x7cb00f031e4fdd83ull, 0x2680989e8a14f209ull, 0x871f3949b2c5e5d9ull, 0x96d50db7158062e1ull},
    {5, 4, 0, 0x18471b35a8a0b0fcull, 0x6801c87579633af1ull, 0x327c515ff8227335ull, 0x2680989e8a14f209ull, 0x791890b232c5bff6ull, 0x414213dc66bff932ull},
    {5, 7, 0, 0x030ea8bb810bde70ull, 0x6801c87579633af1ull, 0x382a0f140022ee08ull, 0x420bcd7864e4acaaull, 0x78dba1ed15cdef54ull, 0x6d24bfa73ed89c1eull},
    {8, 8, 0, 0xcf27fa2c40a44fc4ull, 0x5cd29b462bc0b51eull, 0x6659da97bb36a3b8ull, 0x1195966c3713ca49ull, 0xcd258779e7b16a43ull, 0x2465e61df4dc5434ull},
    {17, 9, 0, 0xcbb8a056a7a1323full, 0x9b7ce3f881988e80ull, 0x01c861b2236785f8ull, 0x4fa1f8e5acb1a387ull, 0x4808d8012bcf7c31ull, 0xf1413e8342ed16a2ull},
    {32, 17, 0, 0xd425ca4b4a149bfbull, 0x9c5a630ba3374a70ull, 0x718db043d0c99b4aull, 0x0bb1d5e91c41c3daull, 0x07ba6837457baeafull, 0x3b376be0dd9b3a73ull},
    {64, 36, 0, 0x504f652bc8b7c23eull, 0xceddb8481a148160ull, 0x8f6248c8110808c3ull, 0x76abffdf45d95ff4ull, 0x4ed75fb799bf5861ull, 0xf2e66c9e3233eeb1ull},
    {128, 72, 0, 0x8ac1c56f132b2c0full, 0xd5c53005f722d870ull, 0xd0634bd2478f6427ull, 0x20ae2e4c740c4b95ull, 0x906a6205498303ebull, 0x9f5edd714e63a852ull},
    {960, 540, 0, 0x3f747227cd2c0b93ull, 0xc959076bb729c6d0ull, 0x4d139e7503c41a7full, 0xffea8d9bce88bd4dull, 0x141351c59a2e102cull, 0x6ef61271d6607113ull},
// @@GOLDEN_END@@
};

constexpr int16_t kPaddingSentinel = 0x5A5A;
constexpr std::uint64_t kFnvOffset = 1469598103934665603ull;
constexpr std::uint64_t kFnvPrime = 1099511628211ull;

// The host admission requires 32-byte aligned bases; the default vector
// allocator only guarantees alignof(std::max_align_t) = 16 on x86-64.
template<class T, std::size_t Alignment>
struct AlignedAllocator {
    using value_type = T;
    template<class U> struct rebind { using other = AlignedAllocator<U, Alignment>; };
    AlignedAllocator() = default;
    template<class U> AlignedAllocator(const AlignedAllocator<U, Alignment>&) {}
    T* allocate(std::size_t count) {
        const std::size_t bytes =
            ((count * sizeof(T) + Alignment - 1) / Alignment) * Alignment;
        // MSVC has no std::aligned_alloc (no C11 Annex K), and this test is
        // built by the Windows CI jobs. One place keeps the platform
        // difference and the matching free path together.
#if defined(_WIN32)
        void* memory = _aligned_malloc(bytes ? bytes : 1, Alignment);
#else
        void* memory = std::aligned_alloc(Alignment, bytes);
#endif
        if (!memory) throw std::bad_alloc();
        return static_cast<T*>(memory);
    }
    void deallocate(T* pointer, std::size_t) noexcept {
#if defined(_WIN32)
        _aligned_free(pointer);
#else
        std::free(pointer);
#endif
    }
    template<class U> bool operator==(const AlignedAllocator<U, Alignment>&) const {
        return true;
    }
    template<class U> bool operator!=(const AlignedAllocator<U, Alignment>&) const {
        return false;
    }
};

int g_checks = 0;

void Check(bool ok, const char* message) {
    ++g_checks;
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

void FailCase(const FrozenCase& test_case, const char* region, const char* message) {
    std::fprintf(stderr, "FAIL: %dx%d pad %d %s: %s\n",
                 test_case.subband_width, test_case.subband_height,
                 test_case.pad, region, message);
    std::exit(1);
}

// Deterministic full-range pattern: exercises saturation, both phases and every
// border tap without depending on a random seed.
int16_t Sample(int plane, int y, int x) {
    std::uint32_t value = static_cast<std::uint32_t>(plane) * 0x9E3779B1u;
    value += static_cast<std::uint32_t>(y) * 0x85EBCA6Bu;
    value += static_cast<std::uint32_t>(x) * 0xC2B2AE35u;
    value ^= value >> 15;
    value *= 0x2545F491u;
    value ^= value >> 13;
    return static_cast<int16_t>(value & 0xFFFFu);
}

std::uint64_t HashSample(std::uint64_t hash, int16_t sample) {
    const auto value = static_cast<std::uint16_t>(sample);
    hash = (hash ^ (value & 0xFFu)) * kFnvPrime;
    hash = (hash ^ ((value >> 8) & 0xFFu)) * kFnvPrime;
    return hash;
}

struct Plane {
    std::vector<int16_t, AlignedAllocator<int16_t, 32>> data;
    int stride = 0;
    int columns = 0;
    int rows = 0;

    void Resize(int columns_value, int rows_value, int stride_value, int16_t fill) {
        columns = columns_value;
        rows = rows_value;
        stride = stride_value;
        // Rows are allocated with their padding, including the last row, so
        // the padding check never reads past the buffer.
        data.assign(static_cast<std::size_t>(rows) * stride, fill);
        (void)columns;
    }
    int16_t* Row(int y) { return data.data() + static_cast<std::size_t>(y) * stride; }
    const int16_t* Row(int y) const {
        return data.data() + static_cast<std::size_t>(y) * stride;
    }
    int16_t At(int y, int x) const { return Row(y)[x]; }
};

struct Level {
    Plane ll, lh, hl, hh, dst;
    int width = 0;
    int height = 0;
};

void PrepareEx(Level& level, int width, int height, int pad, int dst_pad) {
    level.width = width;
    level.height = height;
    level.ll.Resize(width, height, width + pad, 0);
    level.lh.Resize(width, height, width + pad, 0);
    level.hl.Resize(width, height, width + pad, 0);
    level.hh.Resize(width, height, width + pad, 0);
    level.dst.Resize(width * 2, height * 2, width * 2 + dst_pad, kPaddingSentinel);
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            level.ll.Row(y)[x] = Sample(0, y, x);
            level.lh.Row(y)[x] = Sample(1, y, x);
            level.hl.Row(y)[x] = Sample(2, y, x);
            level.hh.Row(y)[x] = Sample(3, y, x);
        }
    }
}

void Prepare(Level& level, int width, int height, int pad) {
    PrepareEx(level, width, height, pad, pad);
}

HyperCineStatus Oracle(Level& level) {
    return HyperCine_InverseSpatial2D_CPU(
        level.ll.data.data(), level.ll.stride,
        level.lh.data.data(), level.lh.stride,
        level.hl.data.data(), level.hl.stride,
        level.hh.data.data(), level.hh.stride,
        level.width, level.height,
        level.dst.data.data(), level.dst.stride);
}

std::uint64_t HashRegion(const Plane& plane, int x_begin, int x_end,
                         int y_begin, int y_end) {
    std::uint64_t hash = kFnvOffset;
    for (int y = y_begin; y < y_end; ++y) {
        for (int x = x_begin; x < x_end; ++x)
            hash = HashSample(hash, plane.At(y, x));
    }
    return hash;
}

struct Regions {
    std::uint64_t total;
    std::uint64_t top_row;
    std::uint64_t bottom_row;
    std::uint64_t left_column;
    std::uint64_t right_column;
    std::uint64_t interior;
};

Regions Measure(const Level& level) {
    const int width = level.width * 2;
    const int height = level.height * 2;
    Regions regions{};
    regions.total = HashRegion(level.dst, 0, width, 0, height);
    regions.top_row = HashRegion(level.dst, 0, width, 0, 1);
    regions.bottom_row = HashRegion(level.dst, 0, width, height - 1, height);
    regions.left_column = HashRegion(level.dst, 0, 1, 0, height);
    regions.right_column = HashRegion(level.dst, width - 1, width, 0, height);
    regions.interior = HashRegion(level.dst, 1, width - 1, 1, height - 1);
    return regions;
}

bool PaddingUntouched(const Level& level) {
    const int active_columns = level.width * 2;
    for (int y = 0; y < level.dst.rows; ++y) {
        const int16_t* row = level.dst.Row(y);
        for (int x = active_columns; x < level.dst.stride; ++x)
            if (row[x] != kPaddingSentinel) return false;
    }
    return true;
}

bool ActiveRegionEqual(const Level& first, const Level& second) {
    const int active_columns = first.width * 2;
    const int active_rows = first.height * 2;
    if (second.width != first.width || second.height != first.height) return false;
    for (int y = 0; y < active_rows; ++y)
        for (int x = 0; x < active_columns; ++x)
            if (first.dst.At(y, x) != second.dst.At(y, x)) return false;
    return true;
}

void EmitGolden() {
    for (const auto& test_case : kCases) {
        Level level;
        Prepare(level, test_case.subband_width, test_case.subband_height,
                test_case.pad);
        if (Oracle(level) != HYPERCINE_STATUS_SUCCESS) {
            std::fprintf(stderr, "FAIL: oracle rejected %dx%d\n",
                         test_case.subband_width, test_case.subband_height);
            std::exit(1);
        }
        const Regions regions = Measure(level);
        std::printf("    {%d, %d, %d, 0x%016llxull, 0x%016llxull, "
                    "0x%016llxull, 0x%016llxull, 0x%016llxull, "
                    "0x%016llxull},\n",
                    test_case.subband_width, test_case.subband_height,
                    test_case.pad,
                    static_cast<unsigned long long>(regions.total),
                    static_cast<unsigned long long>(regions.top_row),
                    static_cast<unsigned long long>(regions.bottom_row),
                    static_cast<unsigned long long>(regions.left_column),
                    static_cast<unsigned long long>(regions.right_column),
                    static_cast<unsigned long long>(regions.interior));
    }
}

void CheckFrozenRegions() {
    for (const auto& test_case : kCases) {
        Level level;
        Prepare(level, test_case.subband_width, test_case.subband_height,
                test_case.pad);
        const auto status = Oracle(level);
        if (status != HYPERCINE_STATUS_SUCCESS)
            FailCase(test_case, "call", "oracle rejected a valid level");
        ++g_checks;

        const Regions regions = Measure(level);
        if (regions.total != test_case.total)
            FailCase(test_case, "total", "frozen total hash changed");
        if (regions.top_row != test_case.top_row)
            FailCase(test_case, "top row", "frozen top-row hash changed");
        if (regions.bottom_row != test_case.bottom_row)
            FailCase(test_case, "bottom row", "frozen bottom-row hash changed");
        if (regions.left_column != test_case.left_column)
            FailCase(test_case, "left column", "frozen left-column hash changed");
        if (regions.right_column != test_case.right_column)
            FailCase(test_case, "right column", "frozen right-column hash changed");
        if (regions.interior != test_case.interior)
            FailCase(test_case, "interior", "frozen interior hash changed");
        g_checks += 6;

        // Padding is outside the comparison contract. Today's observation that
        // it stays untouched is pinned here separately.
        Check(PaddingUntouched(level), "oracle wrote into destination padding");
    }
}

void CheckStrideIndependence() {
    for (const auto& test_case : kCases) {
        Level reference;
        Level padded;
        Prepare(reference, test_case.subband_width, test_case.subband_height,
                test_case.pad);
        Prepare(padded, test_case.subband_width, test_case.subband_height,
                test_case.pad + 8);
        if (Oracle(reference) != HYPERCINE_STATUS_SUCCESS)
            FailCase(test_case, "stride", "padded oracle rejected the level");
        if (Oracle(padded) != HYPERCINE_STATUS_SUCCESS)
            FailCase(test_case, "stride", "wider-pitch oracle rejected the level");
        Check(ActiveRegionEqual(reference, padded),
              "active region depends on the destination pitch");
        Check(PaddingUntouched(padded),
              "wider destination padding was modified");
    }
}

// Analytic borders/corners, independent of any hash: a constant LL plane and
// three zero highpass planes reconstruct to LL/4 at every position, because
// each of the two passes halves once (vertical, then horizontal). This covers
// the first and last row and column, including all four corners.
void CheckConstantRamp() {
    const int geometries[][2] = {{4, 4}, {8, 8}, {17, 9}};
    for (const auto& geometry : geometries) {
        Level level;
        Prepare(level, geometry[0], geometry[1], 8);
        for (int y = 0; y < level.height; ++y) {
            for (int x = 0; x < level.width; ++x) {
                level.ll.Row(y)[x] = 1000;
                level.lh.Row(y)[x] = 0;
                level.hl.Row(y)[x] = 0;
                level.hh.Row(y)[x] = 0;
            }
        }
        const auto status = Oracle(level);
        Check(status == HYPERCINE_STATUS_SUCCESS, "constant case was rejected");
        for (int y = 0; y < level.height * 2; ++y) {
            for (int x = 0; x < level.width * 2; ++x) {
                if (level.dst.At(y, x) != 250) {
                    std::fprintf(stderr,
                                 "FAIL: constant case %dx%d at (%d,%d) is %d,"
                                 " expected 250\n",
                                 level.width, level.height, x, y,
                                 static_cast<int>(level.dst.At(y, x)));
                    std::exit(1);
                }
            }
        }
        g_checks += level.height * 2;
        Check(PaddingUntouched(level), "constant case wrote into padding");
    }
}

// The documented scalar refusals stay refusals; the even-extent rule is a host
// rule only and must not be attributed to the oracle.
void CheckScalarRefusals() {
    const int int_max = (std::numeric_limits<int>::max)();
    {
        Level level;
        Prepare(level, 2, 4, 0);
        Check(Oracle(level) == HYPERCINE_STATUS_INVALID_ARGUMENT,
              "2x4 below the documented scalar minimum");
    }
    {
        Level level;
        Prepare(level, 4, 4, 0);
        Check(HyperCine_InverseSpatial2D_CPU(
                  nullptr, level.ll.stride, level.lh.data.data(), level.lh.stride,
                  level.hl.data.data(), level.hl.stride,
                  level.hh.data.data(), level.hh.stride,
                  level.width, level.height,
                  level.dst.data.data(), level.dst.stride) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
              "null LL accepted");
    }
    {
        Level level;
        Prepare(level, 4, 4, 0);
        // A stride shorter than the extent is refused by the scalar guards.
        Check(HyperCine_InverseSpatial2D_CPU(
                  level.ll.data.data(), level.width - 1,
                  level.lh.data.data(), level.lh.stride,
                  level.hl.data.data(), level.hl.stride,
                  level.hh.data.data(), level.hh.stride,
                  level.width, level.height,
                  level.dst.data.data(), level.dst.stride) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
              "short stride accepted");
    }
    {
        Level level;
        Prepare(level, 3, 4, 0);
        // Odd extents are accepted by the scalar oracle; evenness is host-only.
        Check(Oracle(level) == HYPERCINE_STATUS_SUCCESS,
              "odd width rejected by the scalar oracle");
    }
    {
        Level level;
        Prepare(level, 8, 8, 0);
        Check(HyperCine_InverseSpatial2D_CPU(
                  level.ll.data.data(), level.ll.stride,
                  level.lh.data.data(), level.lh.stride,
                  level.hl.data.data(), level.hl.stride,
                  level.hh.data.data(), level.hh.stride,
                  int_max, level.height,
                  level.dst.data.data(), level.dst.stride) ==
                  HYPERCINE_STATUS_INVALID_ARGUMENT,
              "geometry overflow accepted");
    }
}

// Every level admitted by the S2 host admission must still succeed in the
// scalar oracle: the host layer may reject earlier but must never relax the
// arithmetic contract.
void CheckAdmissionAgreement() {
    const int geometries[][2] = {{4, 4}, {8, 8}, {16, 8}, {32, 17}, {3, 4}};
    for (const auto& geometry : geometries) {
        Level level;
        const int input_pad = (16 - geometry[0] % 16) % 16;
        const int dst_pad = (16 - (geometry[0] * 2) % 16) % 16;
        PrepareEx(level, geometry[0], geometry[1], input_pad, dst_pad);
        const int input_stride = level.ll.stride;
        const int dst_stride = level.dst.stride;
        SpatialLevelRequest request{};
        request.subband_width = level.width;
        request.subband_height = level.height;
        request.ll = PlaneSpan{level.ll.data.data(),
            level.ll.data.size() * sizeof(int16_t), input_stride};
        request.lh = PlaneSpan{level.lh.data.data(),
            level.lh.data.size() * sizeof(int16_t), input_stride};
        request.hl = PlaneSpan{level.hl.data.data(),
            level.hl.data.size() * sizeof(int16_t), input_stride};
        request.hh = PlaneSpan{level.hh.data.data(),
            level.hh.data.size() * sizeof(int16_t), input_stride};
        request.dst = PlaneSpan{level.dst.data.data(),
            level.dst.data.size() * sizeof(int16_t), dst_stride};
        const Refusal refusal = ValidateLevel(request);
        const bool odd = (level.width % 2 != 0) || (level.height % 2 != 0);
        if (refusal != Refusal::None && !odd) {
            std::fprintf(stderr, "FAIL: admission refused %dx%d: %s\n",
                         level.width, level.height, RefusalName(refusal));
            std::exit(1);
        }
        Check(Oracle(level) == HYPERCINE_STATUS_SUCCESS,
              "admitted level rejected by the scalar oracle");
    }
}

} // anonymous namespace

int main(int argc, char** argv) {
    for (int index = 1; index < argc; ++index) {
        if (std::strcmp(argv[index], "--emit-golden") == 0) {
            EmitGolden();
            return 0;
        }
        std::fprintf(stderr, "usage: %s [--emit-golden]\n", argv[0]);
        return 2;
    }
    if (sizeof(kCases) == 0) {
        std::fprintf(stderr, "FAIL: no frozen case is registered\n");
        return 1;
    }
    CheckFrozenRegions();
    CheckStrideIndependence();
    CheckConstantRamp();
    CheckScalarRefusals();
    CheckAdmissionAgreement();
    std::printf("inverse_spatial26 contract: %d checks, 0 failures\n", g_checks);
    return 0;
}
