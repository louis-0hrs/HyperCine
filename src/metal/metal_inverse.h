// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/wavelet.h"

namespace hypercine::detail {

// Opt-in inverse 2-6. Not used by Auto, FilmScan3, or the decoder pipeline.
// Arithmetic matches HyperCine_Inverse*26_CPU (floor-shift, then saturate).
// HYPERCINE_STATUS_NOT_SUPPORTED: no Metal device, or the test seam below.
// A device/command failure also returns NOT_SUPPORTED and does not write dst.
// HYPERCINE_STATUS_INVALID_ARGUMENT: same geometry checks as the scalar entry.
// HYPERCINE_STATUS_OUT_OF_MEMORY: the plane does not fit a Metal buffer.
// Caller output is left unchanged unless the status is SUCCESS.
//
// Internal plane contract: each row has `stride` samples, of which the first
// `columns` are active (`columns <= stride`). For inputs `columns = width`;
// for outputs it is `width` (vertical) or `2 * width` (horizontal and
// spatial). Only active columns are read from inputs and written to outputs.
// The unused suffix of every row, including the final row, is neither read nor
// written, so a caller may allocate as few as
// (rows - 1) * stride + columns samples. Output padding is preserved because
// only active output columns are published after SUCCESS.

bool MetalInverseDevicePresent();
const char* MetalInverseDeviceName();
const char* MetalInverseLastError();

// Test seam only. When set, valid calls fail closed before any device object
// is created. Invalid arguments still return INVALID_ARGUMENT.
void MetalInverseTestForceUnavailable(bool force);

HyperCineStatus MetalInverseVertical26(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride);

HyperCineStatus MetalInverseHorizontal26(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride);

HyperCineStatus MetalInverseSpatial2D(
    const int16_t* ll, int ll_stride,
    const int16_t* lh, int lh_stride,
    const int16_t* hl, int hl_stride,
    const int16_t* hh, int hh_stride,
    int subband_width, int subband_height,
    int16_t* dst, int dst_stride);

}  // namespace hypercine::detail
