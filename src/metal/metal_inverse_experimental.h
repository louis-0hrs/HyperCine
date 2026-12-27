// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/wavelet.h"

namespace hypercine::detail {

// Experimental chain. Not a decoder entry and not a public API. It launches
// the existing inverse_vertical26 and inverse_horizontal26 kernels and, only
// when scale_after is 2, the scale_plane4 kernel. Level 0 is the coarsest and
// the only level with a host lowpass. Each reconstructed plane stays in a
// shared buffer and is the next level's lowpass. Highpasses upload from the
// host. One command buffer covers the chain. Snapshots are written only after
// SUCCESS. A null snapshot keeps that plane resident and does not copy it to
// the host. Host input uploads read only active rows and columns, so the last
// row need not reserve its stride suffix. Buffers are reused by exact size.
// One chain at a time; the idle list is process-global and unsynchronized. The
// first call of a new size allocates.

struct MetalInverseChainLevel {
    const int16_t* ll;
    int ll_stride;
    const int16_t* lh;
    int lh_stride;
    const int16_t* hl;
    int hl_stride;
    const int16_t* hh;
    int hh_stride;
    int width;
    int height;
    int16_t* snapshot;
    int snapshot_stride;
    // 0 keeps the unscaled inverse. 2 multiplies the reconstructed plane by 4
    // before it is carried to the next level. No other value is valid.
    int scale_after = 0;
};

HyperCineStatus MetalInverseExperimentalChain(const MetalInverseChainLevel* levels, int count);

// Test seam only. Set before the Metal pipeline library is first used to make
// the scale pipeline absent while the unscaled device, 1D, spatial and chain
// entries stay available.
void MetalInverseTestForceScaleUnavailable(bool force);

}  // namespace hypercine::detail
