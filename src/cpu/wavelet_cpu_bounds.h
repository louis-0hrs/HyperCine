// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#ifndef HYPERCINE_CPU_WAVELET_BOUNDS_H
#define HYPERCINE_CPU_WAVELET_BOUNDS_H

#include <cstddef>
#include <cstdint>
#include <limits>

namespace hypercine::cpu_wavelet_detail {

// Largest element offset the scalar kernels may form with int row products.
constexpr std::size_t CpuElementIndexLimit() noexcept {
    constexpr auto int_limit = static_cast<std::size_t>((std::numeric_limits<int>::max)());
    constexpr auto pointer_limit = static_cast<std::size_t>(
        (std::numeric_limits<std::ptrdiff_t>::max)()) / sizeof(std::int16_t);
    return int_limit < pointer_limit ? int_limit : pointer_limit;
}

// The scalar kernels below use int row offsets. Validate the entire active
// extent before any arithmetic, allocation or store, including output planes.
// Callers still own the buffers and must provide the declared storage.
constexpr bool CpuPlaneExtentFits(int columns, int rows, int stride) noexcept {
    if (columns <= 0 || rows <= 0 || stride < columns) return false;
    const auto limit = CpuElementIndexLimit();
    return static_cast<std::size_t>(columns) <= limit &&
        static_cast<std::size_t>(rows - 1) <=
            (limit - static_cast<std::size_t>(columns)) / static_cast<std::size_t>(stride);
}

// Validates a plane whose active subband is scaled by the given integer
// factors (the inverse passes use 2 for the reconstructed dimension).
//
// The multiplication and the row count are evaluated in std::size_t, so a doubled
// dimension cannot overflow the signed int the callers used to compute. That
// makes the rejection a plain extent check instead of a signed-overflow guard
// that must run before the doubled dimension is formed.
constexpr bool CpuScaledPlaneExtentFits(
    int columns, int rows, int stride, int column_scale, int row_scale) noexcept {
    if (columns <= 0 || rows <= 0 || stride < columns) return false;
    if (column_scale <= 0 || row_scale <= 0) return false;
    const auto limit = CpuElementIndexLimit();
    const auto scaled_columns = static_cast<std::size_t>(columns) *
        static_cast<std::size_t>(column_scale);
    const auto scaled_rows = static_cast<std::size_t>(rows) *
        static_cast<std::size_t>(row_scale);
    if (scaled_columns > limit) return false;
    if (static_cast<std::size_t>(stride) < scaled_columns) return false;
    return scaled_rows - 1 <= (limit - scaled_columns) / static_cast<std::size_t>(stride);
}

} // namespace hypercine::cpu_wavelet_detail

#endif
