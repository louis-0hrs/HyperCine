// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include <cstddef>
#include <cstdint>
namespace hypercine { namespace standalone { namespace detail {
// Read-only arithmetic model of the resident Metal workspace in
// src/metal/filmscan3_metal.mm (Metal::Prepare/Transform). Each field below
// mirrors one source check; this header owns no admission policy, allocates
// nothing and does not include Metal.
//
// Inventory: 1 input + 3 color + 36 bands (3 channels * 3 levels * 4 bands)
// + 2 horizontal scratch surfaces = 42 buffers. Native input uses the same
// surfaces without the single BGRA input allocation.
enum class FilmScan3WorkspaceInput { Bgra, NativePlanes };
inline constexpr std::size_t kFilmScan3WorkspaceBufferCount = 42;
inline constexpr std::size_t kFilmScan3InputBufferCount = 1;
inline constexpr std::size_t kFilmScan3ColorBufferCount = 3;
inline constexpr std::size_t kFilmScan3BandBufferCount = 36;
inline constexpr std::size_t kFilmScan3ScratchBufferCount = 2;
inline constexpr std::size_t kFilmScan3InputStrideAlignment = 16;
inline constexpr std::size_t kFilmScan3WriterChunkWordLimit = 0xffffffu;
inline constexpr std::size_t kFilmScan3WriterChunkByteLimit =
    kFilmScan3WriterChunkWordLimit * 4u;
inline constexpr std::size_t kFilmScan3SampleOverheadBytes = 16384u;
struct FilmScan3WorkspaceModel {
    // ok is true only when every arithmetic step completed without overflow,
    // the BGRA stride (if present) is aligned and the inventory matches the input.
    // Metal's uint32 addressing limit is independent of valid host byte counts.
    // The writer limit also stays separate so large rows can be modeled without
    // becoming admitted.
    bool ok = false;
    std::size_t width = 0;
    std::size_t height = 0;
    std::size_t input_row_bytes = 0;
    std::size_t input_padding_bytes = 0;
    std::size_t input_stride = 0;
    std::size_t input_buffers = 0;
    std::size_t color_buffers = 0;
    std::size_t band_buffers = 0;
    std::size_t scratch_buffers = 0;
    std::size_t buffer_count = 0;
    std::size_t resident_bytes = 0;
    std::size_t largest_buffer_bytes = 0;
    // BGRA byte extent or highest native surface extent in int16 elements.
    std::size_t input_index_product = 0;
    bool input_index_fits_uint32 = false;
    std::size_t sample_capacity_bytes = 0;
    bool sample_capacity_fits_writer = false;
};
// Padding is extra bytes per BGRA row. Native pitches are host-only and
// independent of the resident surfaces, so native padding must be zero here.
// Returns ok=false for zero dimensions, misalignment or any size_t overflow.
FilmScan3WorkspaceModel ModelFilmScan3Workspace(
    std::size_t width, std::size_t height, std::size_t padding = 0,
    FilmScan3WorkspaceInput input = FilmScan3WorkspaceInput::Bgra) noexcept;
bool FilmScan3WorkspaceBufferCountOk(std::size_t count) noexcept;
struct FilmScan3WorkspaceOverlap {
    bool ok = false;
    std::size_t bytes = 0;
};
// Atomic workspace replacement keeps old and new resident buffers alive
// together until assignment completes.
FilmScan3WorkspaceOverlap FilmScan3WorkspaceReplacementOverlap(
    const FilmScan3WorkspaceModel& old_workspace,
    const FilmScan3WorkspaceModel& next_workspace) noexcept;
// Reject an observed overlap that omits either side (for example 0, old only,
// new only or one byte short of the checked old+new sum).
bool FilmScan3WorkspaceOverlapOk(
    const FilmScan3WorkspaceModel& old_workspace,
    const FilmScan3WorkspaceModel& next_workspace,
    std::size_t observed_overlap_bytes) noexcept;
bool FilmScan3SampleCapacityFitsWriter(
    std::size_t sample_capacity_bytes) noexcept;
}}}
