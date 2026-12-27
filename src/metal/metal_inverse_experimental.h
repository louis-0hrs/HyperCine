// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/wavelet.h"

namespace hypercine::detail {

// Experimental chain. Not a decoder entry, not a public API, and not a new
// kernel: the launches are inverse_vertical26 and inverse_horizontal26.
// Level 0 is the coarsest and the only level with a host lowpass. Each
// reconstructed plane stays in a shared buffer and is the next level's
// lowpass. Highpasses upload from the host. One command buffer covers the
// chain. Snapshots are written only after SUCCESS. A null snapshot keeps
// that plane resident and does not copy it to the host.
// Buffers are reused by exact size. One chain at a time; the idle list is
// process-global and unsynchronized. The first call of a new size allocates.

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
    int scale_after;
};

HyperCineStatus MetalInverseExperimentalChain(const MetalInverseChainLevel* levels, int count);

}  // namespace hypercine::detail
