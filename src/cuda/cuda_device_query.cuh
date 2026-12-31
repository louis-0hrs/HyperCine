// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#ifndef HYPERCINE_CUDA_DEVICE_QUERY_CUH
#define HYPERCINE_CUDA_DEVICE_QUERY_CUH

#include <cuda_runtime.h>

// Report the CUDA device currently bound to the calling host thread. On
// failure, clear the sticky runtime error before returning false so callers
// can surface their own status without inheriting a stale error.
inline bool HyperCineCudaActiveDevice(int* device) {
    if (!device) return false;
    if (cudaGetDevice(device) != cudaSuccess) {
        (void)cudaGetLastError();
        return false;
    }
    return true;
}

#endif  // HYPERCINE_CUDA_DEVICE_QUERY_CUH
