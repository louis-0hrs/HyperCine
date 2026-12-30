// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "hypercine/wavelet.h"

// An explicit SDK request must never silently select the scalar transform.
HyperCineStatus HyperCine_ForwardSpatial2D_Upstream(
    const int16_t*, int, int, int,
    int16_t*, int, int16_t*, int,
    int16_t*, int, int16_t*, int,
    int, int, int, int
) {
    return HYPERCINE_STATUS_NOT_SUPPORTED;
}
