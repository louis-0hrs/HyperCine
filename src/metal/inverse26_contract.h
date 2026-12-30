// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>

namespace hypercine::detail {

// Internal plane contract for the opt-in inverse 2-6 Metal entries.
//
// A plane has `rows` rows of `stride` int16_t samples, where `columns` active
// samples at the start of each row are meaningful and `columns <= stride`.
// Only those active columns are read from a caller input or written to a
// caller output. The unused suffix of every row, including the final row, is
// neither read nor written. A caller may therefore allocate exactly
// ActiveSpanBytes(rows, columns, stride) bytes, i.e. through the last active
// sample, with no trailing suffix after it.
//
// Transfers stage only the active columns into tight Metal buffers
// (ActiveBytes(rows, columns)) and publish only the active output columns
// after the command completed successfully. An implementation that transfers
// rows * stride bytes including the final-row suffix would read or write past
// that minimal allocation.

inline bool ExtentFits(int columns, int rows, int stride) noexcept {
    if (columns <= 0 || rows <= 0 || stride < columns) return false;
    constexpr auto int_limit = static_cast<std::size_t>((std::numeric_limits<int>::max)());
    constexpr auto pointer_limit =
        static_cast<std::size_t>((std::numeric_limits<std::ptrdiff_t>::max)()) / sizeof(int16_t);
    constexpr auto limit = int_limit < pointer_limit ? int_limit : pointer_limit;
    return static_cast<std::size_t>(columns) <= limit &&
           static_cast<std::size_t>(rows - 1) <=
               (limit - static_cast<std::size_t>(columns)) / static_cast<std::size_t>(stride);
}

inline bool IndexFits(int rows, int stride, int columns) noexcept {
    if (rows <= 0 || stride <= 0 || columns <= 0) return false;
    const auto last = static_cast<uint64_t>(rows - 1) * static_cast<uint64_t>(stride) +
                      static_cast<uint64_t>(columns - 1);
    return last <= 0xffffffffu;
}

enum class InverseKind { Vertical, Horizontal };

inline bool Reject1D(InverseKind kind, const int16_t* low, int low_stride, const int16_t* high,
                     int high_stride, int width, int height, int16_t* dst, int dst_stride) noexcept {
    if (!low || !high || !dst) return true;
    if (kind == InverseKind::Vertical) {
        if (width <= 0 || height < 3 || height > (std::numeric_limits<int>::max)() / 2) return true;
        if (!ExtentFits(width, height, low_stride) || !ExtentFits(width, height, high_stride) ||
            !ExtentFits(width, 2 * height, dst_stride))
            return true;
        if (!IndexFits(height, low_stride, width) || !IndexFits(height, high_stride, width) ||
            !IndexFits(2 * height, dst_stride, width))
            return true;
    } else {
        if (width < 3 || width > (std::numeric_limits<int>::max)() / 2 || height <= 0) return true;
        if (!ExtentFits(width, height, low_stride) || !ExtentFits(width, height, high_stride) ||
            !ExtentFits(2 * width, height, dst_stride))
            return true;
        if (!IndexFits(height, low_stride, width) || !IndexFits(height, high_stride, width) ||
            !IndexFits(height, dst_stride, 2 * width))
            return true;
    }
    return false;
}

// Smallest caller allocation covering every active sample with the given stride.
inline std::size_t ActiveSpanBytes(int rows, int columns, int stride) noexcept {
    if (rows <= 0 || columns <= 0 || stride < columns) return 0;
    return (static_cast<std::size_t>(rows - 1) * static_cast<std::size_t>(stride) +
            static_cast<std::size_t>(columns)) *
           sizeof(int16_t);
}

// Tight staging size for the active columns only (internal buffers).
inline std::size_t ActiveBytes(int rows, int columns) noexcept {
    if (rows <= 0 || columns <= 0) return 0;
    return static_cast<std::size_t>(rows) * static_cast<std::size_t>(columns) * sizeof(int16_t);
}

inline void StageActiveRows(int16_t* tight, const int16_t* source, int rows, int columns,
                            int stride) noexcept {
    if (!tight || !source || rows <= 0 || columns <= 0) return;
    const std::size_t row_bytes = static_cast<std::size_t>(columns) * sizeof(int16_t);
    for (int r = 0; r < rows; ++r) {
        std::memcpy(tight + static_cast<std::size_t>(r) * static_cast<std::size_t>(columns),
                    source + static_cast<std::size_t>(r) * static_cast<std::size_t>(stride), row_bytes);
    }
}

inline void PublishActiveRows(int16_t* destination, const int16_t* tight, int rows, int columns,
                              int stride) noexcept {
    if (!destination || !tight || rows <= 0 || columns <= 0) return;
    const std::size_t row_bytes = static_cast<std::size_t>(columns) * sizeof(int16_t);
    for (int r = 0; r < rows; ++r) {
        std::memcpy(destination + static_cast<std::size_t>(r) * static_cast<std::size_t>(stride),
                    tight + static_cast<std::size_t>(r) * static_cast<std::size_t>(columns), row_bytes);
    }
}

}  // namespace hypercine::detail
