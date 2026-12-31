// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "filmscan3_memory.h"
#include <limits>
namespace hypercine { namespace standalone { namespace detail {
namespace {
using Size = std::size_t;
constexpr Size kMaxSize = std::numeric_limits<Size>::max();
bool Add(Size a, Size b, Size& out) noexcept {
    if (a > kMaxSize - b) return false;
    out = a + b;
    return true;
}
bool Mul(Size a, Size b, Size& out) noexcept {
    if (a != 0 && b > kMaxSize / a) return false;
    out = a * b;
    return true;
}
// Surface::Bytes() in the Metal source: 16-byte-aligned int16 row times height.
bool SurfaceBytes(Size width, Size height, Size& bytes) noexcept {
    if (width > kMaxSize - 7) return false;
    const Size stride = (width + 7) & ~Size{7};
    Size samples = 0;
    if (!Mul(stride, height, samples)) return false;
    return Mul(samples, 2, bytes);
}
struct Inventory {
    Size total = 0;
    Size largest = 0;
    bool ok = true;
    void AddBytes(Size bytes) noexcept {
        Size next = 0;
        if (!ok || !Add(total, bytes, next)) {
            ok = false;
            return;
        }
        total = next;
        if (bytes > largest) largest = bytes;
    }
};
} // namespace
FilmScan3WorkspaceModel ModelFilmScan3Workspace(
    Size width, Size height, Size padding, FilmScan3WorkspaceInput input) noexcept {
    FilmScan3WorkspaceModel model;
    model.width = width;
    model.height = height;
    model.input_padding_bytes = padding;
    if (width == 0 || height == 0) return model;
    Inventory inventory;
    if (input == FilmScan3WorkspaceInput::Bgra) {
        if (!Mul(width, 4, model.input_row_bytes)) return model;
        if (!Add(model.input_row_bytes, padding, model.input_stride)) return model;
        if (model.input_stride % kFilmScan3InputStrideAlignment != 0) return model;
        Size input_bytes = 0;
        Size tail_bytes = 0;
        if (!Mul(model.input_stride, height - 1, tail_bytes) ||
            !Add(tail_bytes, model.input_row_bytes, input_bytes))
            return model;
        inventory.AddBytes(input_bytes);
        model.input_buffers = 1;
    } else if (input != FilmScan3WorkspaceInput::NativePlanes || padding != 0) {
        return model;
    }
    for (int channel = 0; channel < 3; ++channel) {
        Size cw = channel ? width / 2 : width;
        Size ch = height;
        Size color_bytes = 0;
        if (!SurfaceBytes(cw, ch, color_bytes)) return model;
        inventory.AddBytes(color_bytes);
        ++model.color_buffers;
        for (int level = 0; level < 3; ++level) {
            cw /= 2;
            ch /= 2;
            Size band_bytes = 0;
            if (!SurfaceBytes(cw, ch, band_bytes)) return model;
            for (int band = 0; band < 4; ++band) {
                inventory.AddBytes(band_bytes);
                ++model.band_buffers;
            }
        }
    }
    Size scratch_bytes = 0;
    if (!SurfaceBytes(width / 2, height, scratch_bytes)) return model;
    for (int surface = 0; surface < 2; ++surface) {
        inventory.AddBytes(scratch_bytes);
        ++model.scratch_buffers;
    }
    model.buffer_count = model.input_buffers + model.color_buffers +
        model.band_buffers + model.scratch_buffers;
    const bool native = input == FilmScan3WorkspaceInput::NativePlanes;
    const Size expected = kFilmScan3WorkspaceBufferCount - (native ? kFilmScan3InputBufferCount : 0);
    if (!inventory.ok || model.buffer_count != expected) return model;
    model.resident_bytes = inventory.total;
    model.largest_buffer_bytes = inventory.largest;
    if (native)
        model.input_index_product = inventory.largest / sizeof(std::int16_t);
    else if (!Mul(model.input_stride, height, model.input_index_product))
        return model;
    model.input_index_fits_uint32 =
        model.input_index_product <= std::numeric_limits<std::uint32_t>::max();
    Size pixels = 0;
    Size eight_pixels = 0;
    if (!Mul(width, height, pixels) || !Mul(pixels, 8, eight_pixels) ||
        !Add(eight_pixels, kFilmScan3SampleOverheadBytes,
             model.sample_capacity_bytes))
        return model;
    model.sample_capacity_fits_writer =
        FilmScan3SampleCapacityFitsWriter(model.sample_capacity_bytes);
    model.ok = true;
    return model;
}
bool FilmScan3WorkspaceBufferCountOk(Size count) noexcept {
    return count == kFilmScan3WorkspaceBufferCount;
}
FilmScan3WorkspaceOverlap FilmScan3WorkspaceReplacementOverlap(
    const FilmScan3WorkspaceModel& old_workspace,
    const FilmScan3WorkspaceModel& next_workspace) noexcept {
    FilmScan3WorkspaceOverlap result;
    if (!old_workspace.ok || !next_workspace.ok) return result;
    if (!Add(old_workspace.resident_bytes, next_workspace.resident_bytes,
             result.bytes))
        return result;
    result.ok = true;
    return result;
}
bool FilmScan3WorkspaceOverlapOk(
    const FilmScan3WorkspaceModel& old_workspace,
    const FilmScan3WorkspaceModel& next_workspace,
    Size observed_overlap_bytes) noexcept {
    const auto expected =
        FilmScan3WorkspaceReplacementOverlap(old_workspace, next_workspace);
    return expected.ok && observed_overlap_bytes == expected.bytes;
}
bool FilmScan3SampleCapacityFitsWriter(Size sample_capacity_bytes) noexcept {
    return sample_capacity_bytes <= kFilmScan3WriterChunkByteLimit;
}
}}}
