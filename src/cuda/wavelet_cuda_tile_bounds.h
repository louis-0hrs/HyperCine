// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#ifndef HYPERCINE_WAVELET_CUDA_TILE_BOUNDS_H
#define HYPERCINE_WAVELET_CUDA_TILE_BOUNDS_H

#if defined(__CUDACC__)
#define HYPERCINE_CUDA_TILE_BOUNDS_HD __host__ __device__
#else
#define HYPERCINE_CUDA_TILE_BOUNDS_HD
#endif

namespace hypercine {
namespace cuda_wavelet {

// Returns tile_start + offset when the sample lies inside [0, extent), or -1
// when it is outside. The remaining extent is checked before the addition so
// signed int cannot overflow for extents up to INT_MAX (for example the last
// 256-sample tile of a one-row plane starts at 2,147,483,392 and its first
// right halo sample would be 2,147,483,648).
HYPERCINE_CUDA_TILE_BOUNDS_HD inline int TileSampleIndex(
    int tile_start, int offset, int extent) {
    if (tile_start < 0 || offset < 0 || extent <= 0 || tile_start >= extent) {
        return -1;
    }
    const int remaining = extent - tile_start;
    return offset < remaining ? tile_start + offset : -1;
}

}  // namespace cuda_wavelet
}  // namespace hypercine

#endif  // HYPERCINE_WAVELET_CUDA_TILE_BOUNDS_H
