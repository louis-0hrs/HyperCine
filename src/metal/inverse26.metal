// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include <metal_stdlib>
using namespace metal;

// Scalar inverse adds this bias before the arithmetic floor-shift by 3.
// One token so a mutation of the rounding constant is obvious in review.
#define kInverseRoundBias 4

int sat16(int v) { return clamp(v, -32768, 32767); }

// Even, odd. Matches the scalar inverse: bias and >> 3, then +/- highpass,
// then >> 1, then saturating narrow. No earlier narrow.
int2 synthesize(int center, int a, int b, int high, uint index, uint last) {
    int even;
    int odd;
    if (index == 0u) {
        even = (11 * center - 4 * a + b + kInverseRoundBias) >> 3;
        odd = (5 * center + 4 * a - b + kInverseRoundBias) >> 3;
    } else if (index == last) {
        even = (5 * center + 4 * a - b + kInverseRoundBias) >> 3;
        odd = (11 * center - 4 * a + b + kInverseRoundBias) >> 3;
    } else {
        even = center + ((a - b + kInverseRoundBias) >> 3);
        odd = center + ((b - a + kInverseRoundBias) >> 3);
    }
    even += high;
    odd -= high;
    return int2(sat16(even >> 1), sat16(odd >> 1));
}

struct Inverse1DArgs {
    uint width;
    uint height;
    uint low_stride;
    uint high_stride;
    uint dst_stride;
};

kernel void inverse_vertical26(device const short* low [[buffer(0)]],
                               device const short* high [[buffer(1)]],
                               device short* dst [[buffer(2)]],
                               constant Inverse1DArgs& a [[buffer(3)]],
                               uint2 pos [[thread_position_in_grid]]) {
    if (pos.x >= a.width || pos.y >= a.height) return;
    uint last = a.height - 1u;
    uint y = pos.y;
    uint x = pos.x;
    uint ya = y == 0u ? 1u : y - 1u;
    uint yb = y == last ? y - 2u : (y == 0u ? 2u : y + 1u);
    int2 pair = synthesize(low[y * a.low_stride + x],
                           low[ya * a.low_stride + x],
                           low[yb * a.low_stride + x],
                           high[y * a.high_stride + x],
                           y, last);
    dst[(2u * y) * a.dst_stride + x] = short(pair.x);
    dst[(2u * y + 1u) * a.dst_stride + x] = short(pair.y);
}

kernel void inverse_horizontal26(device const short* low [[buffer(0)]],
                                 device const short* high [[buffer(1)]],
                                 device short* dst [[buffer(2)]],
                                 constant Inverse1DArgs& a [[buffer(3)]],
                                 uint2 pos [[thread_position_in_grid]]) {
    if (pos.x >= a.width || pos.y >= a.height) return;
    uint last = a.width - 1u;
    uint x = pos.x;
    uint y = pos.y;
    uint xa = x == 0u ? 1u : x - 1u;
    uint xb = x == last ? x - 2u : (x == 0u ? 2u : x + 1u);
    uint row = y * a.low_stride;
    uint high_row = y * a.high_stride;
    int2 pair = synthesize(low[row + x], low[row + xa], low[row + xb],
                           high[high_row + x], x, last);
    uint out = y * a.dst_stride + 2u * x;
    dst[out] = short(pair.x);
    dst[out + 1u] = short(pair.y);
}

kernel void scale_plane4(device short* dst [[buffer(0)]],
                         constant Inverse1DArgs& a [[buffer(1)]],
                         uint2 pos [[thread_position_in_grid]]) {
    if (pos.x >= a.width || pos.y >= a.height) return;
    int v = int(dst[pos.y * a.dst_stride + pos.x]) * 4;
    if (v > 32767) v = 32767;
    if (v < -32768) v = -32768;
    dst[pos.y * a.dst_stride + pos.x] = short(v);
}
