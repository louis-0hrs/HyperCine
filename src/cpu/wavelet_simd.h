// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "cpu_isa.h"
#include "hypercine/wavelet.h"

namespace hypercine { namespace detail {
// Experimental explicit kernel seam. Auto remains scalar; this does not
// register a validated production codec backend or change public dispatch.
bool WaveletSimdAvailable(CpuIsa isa) noexcept;
HyperCineStatus ForwardHorizontal26(CpuIsa isa, const int16_t* src,
    int width, int height, int src_stride, int16_t* low, int low_stride,
    int16_t* high, int high_stride);
HyperCineStatus ForwardHorizontal26Prescale2(CpuIsa isa, const int16_t* src,
    int width, int height, int src_stride, int16_t* low, int low_stride,
    int16_t* high, int high_stride);
HyperCineStatus ForwardVertical26(CpuIsa isa, const int16_t* src,
    int width, int height, int src_stride, int16_t* low, int low_stride,
    int16_t* high, int high_stride);
// Per-thread entry count, incremented inside each targeted inverse translation unit.
std::uint64_t InverseAvxDispatchCount(CpuIsa isa) noexcept;
// Inverse dimensions are per subband. The destination doubles the filtered
// axis. All three planes must be disjoint, with strides in int16_t elements.
HyperCineStatus InverseHorizontal26(CpuIsa isa, const int16_t* low, int low_stride,
    const int16_t* high, int high_stride, int width, int height, int16_t* dst, int dst_stride);
HyperCineStatus InverseVertical26(CpuIsa isa, const int16_t* low, int low_stride,
    const int16_t* high, int high_stride, int width, int height, int16_t* dst, int dst_stride);
}} // namespace hypercine::detail
