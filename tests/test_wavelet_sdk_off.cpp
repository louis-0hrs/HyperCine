// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Link the regular wavelet library, including the public entry point whose
// implementation normally calls the SDK. No frozen headers or symbols here.
#include "hypercine/wavelet.h"

#include <array>
#include <cstdio>

int main() {
    constexpr int width = 32, height = 16, stride = 24;
    constexpr int16_t marker = 12345;
    alignas(32) std::array<int16_t, width * height> src;
    alignas(32) std::array<std::array<int16_t, stride * height / 2>, 4> bands;
    src.fill(-7);
    for (auto& plane : bands) plane.fill(marker);
    const auto original = src;
    const auto untouched = bands;

    const auto status = HyperCine_ForwardSpatial2D_Upstream(
        src.data(), width, height, width, bands[0].data(), stride, bands[1].data(), stride,
        bands[2].data(), stride, bands[3].data(), stride, 1, 1, 1, 1);
    if (status != HYPERCINE_STATUS_NOT_SUPPORTED || src != original || bands != untouched) {
        std::fputs("SDK-off wavelet must refuse without modifying any plane\n", stderr);
        return 1;
    }

    // The scalar transform remains available. A constant survives two
    // pairwise sums in LL and cancels in every highpass.
    if (HyperCine_ForwardSpatial2D_CPU(
            src.data(), width, height, width, bands[0].data(), stride, bands[1].data(), stride,
            bands[2].data(), stride, bands[3].data(), stride) != HYPERCINE_STATUS_SUCCESS ||
        src != original) {
        std::fputs("SDK-off scalar wavelet failed\n", stderr);
        return 1;
    }
    for (std::size_t band = 0; band < bands.size(); ++band) {
        for (int y = 0; y < height / 2; ++y) {
            for (int x = 0; x < stride; ++x) {
                const int expected = x >= width / 2 ? marker : (band == 0 ? -28 : 0);
                if (bands[band][y * stride + x] != expected) {
                    std::fprintf(stderr, "Unexpected band %zu at (%d,%d)\n", band, x, y);
                    return 1;
                }
            }
        }
    }
    return 0;
}
