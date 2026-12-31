// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Host-only boundary control for the optimized CUDA wavelet tile arithmetic.
// It needs no CUDA device or allocation: the boundary helper is shared with the
// kernels, and the extreme extents only exercise the index arithmetic.

#include "wavelet_cuda_tile_bounds.h"

#include <cstdio>
#include <cstdlib>
#include <limits>

namespace {

int checks_run = 0;

void Require(bool ok, const char* message) {
    ++checks_run;
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

int TileIndex(int tile_start, int offset, int extent) {
    return hypercine::cuda_wavelet::TileSampleIndex(tile_start, offset, extent);
}

}  // namespace

int main() {
    constexpr int kIntMax = (std::numeric_limits<int>::max)();

    // Basic inside/outside and argument guards.
    Require(TileIndex(0, 0, 16) == 0, "first sample of a tile is in bounds");
    Require(TileIndex(0, 15, 16) == 15, "last sample of a tile is in bounds");
    Require(TileIndex(0, 16, 16) == -1, "sample at extent is outside");
    Require(TileIndex(-1, 0, 16) == -1, "negative tile start is rejected");
    Require(TileIndex(0, -1, 16) == -1, "negative offset is rejected");
    Require(TileIndex(0, 0, 0) == -1, "zero extent is rejected");
    Require(TileIndex(4, 0, 4) == -1, "tile start at extent is outside");

    // Signed-int edge near INT_MAX without wrapping.
    Require(TileIndex(kIntMax - 1, 0, kIntMax) == kIntMax - 1,
            "sample just below INT_MAX is in bounds");
    Require(TileIndex(kIntMax - 1, 1, kIntMax) == -1,
            "sample at INT_MAX is outside an extent of INT_MAX");
    Require(TileIndex(kIntMax, 0, kIntMax) == -1,
            "tile start at INT_MAX is outside an extent of INT_MAX");
    Require(TileIndex(1, kIntMax - 2, kIntMax) == kIntMax - 1,
            "widest in-bounds offset does not overflow");
    Require(TileIndex(1, kIntMax - 1, kIntMax) == -1,
            "first out-of-bounds offset near INT_MAX is rejected");

    // Reproduce the PR #890 review shape: one even row of width 2,147,483,646.
    // 128-output-thread tiles are 256 input samples wide, giving 8,388,608
    // blocks; the last block starts at 2,147,483,392 and its right halo starts
    // at 2,147,483,648, which is outside signed int before the comparison.
    constexpr int kWidth = kIntMax - 1;  // 2,147,483,646
    constexpr int kHalfWidth = kWidth / 2;
    constexpr int kThreadsX = 128;
    constexpr int kTileInWidth = 256;
    constexpr int kGridX = (kHalfWidth + kThreadsX - 1) / kThreadsX;
    Require(kGridX == 8388608, "one-row boundary shape has 8,388,608 blocks");
    constexpr int kLastBx = kGridX - 1;
    constexpr int kLastStart = kLastBx * kTileInWidth;
    Require(kLastStart == 2147483392,
            "last horizontal tile starts at 2,147,483,392");
    Require(TileIndex(kLastStart, kTileInWidth - 3, kWidth) ==
                kWidth - 1,
            "last in-bounds sample before the right halo");
    Require(TileIndex(kLastStart, kTileInWidth, kWidth) == -1,
            "first right halo index is outside signed int range");
    Require(TileIndex(kLastStart, kTileInWidth + 1, kWidth) == -1,
            "second right halo index is outside signed int range");
    Require(TileIndex(kLastStart, 254, kWidth) == -1,
            "overflowing main-load column is outside");
    Require(TileIndex(kLastStart, 255, kWidth) == -1,
            "adjacent overflowing main-load column is outside");

    // Corresponding vertical lower-halo shape: one column, height 2,147,483,646.
    constexpr int kHeight = kIntMax - 1;
    constexpr int kHalfHeight = kHeight / 2;
    constexpr int kThreadsY = 16;
    constexpr int kTileInHeight = 32;
    constexpr int kGridY = (kHalfHeight + kThreadsY - 1) / kThreadsY;
    Require(kGridY == 67108864, "one-column boundary shape has 67,108,864 blocks");
    constexpr int kLastBy = kGridY - 1;
    constexpr int kLastStartY = kLastBy * kTileInHeight;
    Require(kLastStartY == 2147483616,
            "last vertical tile starts at 2,147,483,616");
    Require(TileIndex(kLastStartY, kTileInHeight - 3, kHeight) ==
                kHeight - 1,
            "last in-bounds input row before the lower halo");
    Require(TileIndex(kLastStartY, kTileInHeight - 2, kHeight) == -1,
            "overflowing main-load row is outside");
    Require(TileIndex(kLastStartY, kTileInHeight - 1, kHeight) == -1,
            "adjacent overflowing main-load row is outside");
    Require(TileIndex(kLastStartY, kTileInHeight, kHeight) == -1,
            "first lower halo index is outside signed int range");
    Require(TileIndex(kLastStartY, kTileInHeight + 1, kHeight) == -1,
            "second lower halo index is outside signed int range");

    std::printf("[+] cuda_wavelet_tile_bounds_host: %d boundary checks passed\n",
                checks_run);
    return 0;
}
