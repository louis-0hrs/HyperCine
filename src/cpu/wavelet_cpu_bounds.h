// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#ifndef HYPERCINE_CPU_WAVELET_BOUNDS_H
#define HYPERCINE_CPU_WAVELET_BOUNDS_H

#include <cstddef>
#include <cstdint>
#include <limits>

namespace hypercine::cpu_wavelet_detail {

// Call only after checking that the dimension satisfies the minimum.
constexpr bool CpuDimensionDoublingOverflows(int dimension) noexcept {
    return dimension > (std::numeric_limits<int>::max)() / 2;
}

// The scalar kernels below use int row offsets. Validate the entire active
// extent before any arithmetic, allocation or store, including output planes.
// Callers still own the buffers and must provide the declared storage.
constexpr bool CpuPlaneExtentFits(int columns, int rows, int stride) noexcept {
    if (columns <= 0 || rows <= 0 || stride < columns) return false;
    constexpr auto int_limit = static_cast<std::size_t>((std::numeric_limits<int>::max)());
    constexpr auto pointer_limit = static_cast<std::size_t>(
        (std::numeric_limits<std::ptrdiff_t>::max)()) / sizeof(std::int16_t);
    constexpr auto limit = int_limit < pointer_limit ? int_limit : pointer_limit;
    return static_cast<std::size_t>(columns) <= limit &&
        static_cast<std::size_t>(rows - 1) <=
            (limit - static_cast<std::size_t>(columns)) / static_cast<std::size_t>(stride);
}

} // namespace hypercine::cpu_wavelet_detail

#endif
