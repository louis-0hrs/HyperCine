// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Scalar CPU arithmetic witness for issue #47. This pins only the behaviour of
// the existing HyperCine_InverseSpatial2D_CPU operator on a synthetic flat
// 4:2:2 fixture with prescale {0, 2, 0}; it makes no wire-contract or Metal
// claim. A pair-sum model would split LL=8200 into 8192 samples of 512 and
// 8192 samples of 513, while the successive scalar stages stay uniformly 512.
#include "hypercine/wavelet.h"
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace {

void Require(bool ok, const char* message) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

struct Plane {
    int width;
    int height;
    std::vector<int16_t> samples;
};

// One 2D inverse stage with all three highpass bands zero.
Plane InverseFlatLevel(const Plane& low) {
    Require(low.width >= 3 && low.height >= 3, "flat stage geometry");
    const int width = low.width;
    const int height = low.height;
    const int out_width = width * 2;
    const int out_height = height * 2;
    Plane output{out_width, out_height,
                 std::vector<int16_t>(static_cast<std::size_t>(out_width) * out_height, 0)};
    std::vector<int16_t> zeros(static_cast<std::size_t>(width) * height, 0);
    const HyperCineStatus status = HyperCine_InverseSpatial2D_CPU(
        low.samples.data(), width,
        zeros.data(), width,
        zeros.data(), width,
        zeros.data(), width,
        width, height,
        output.samples.data(), out_width);
    Require(status == HYPERCINE_STATUS_SUCCESS, "flat inverse stage failed");
    return output;
}

// Three-level inverse with prescale {0, 2, 0}: the 10-bit prescale-2 middle
// level applies x4 once, after the middle stage only.
Plane InverseFlat422Plane(int final_width, int final_height, int16_t ll) {
    Require(final_width % 8 == 0 && final_height % 8 == 0, "fixture geometry");
    const int width = final_width / 8;
    const int height = final_height / 8;
    Plane plane{width, height, std::vector<int16_t>(static_cast<std::size_t>(width) * height, ll)};
    plane = InverseFlatLevel(plane);  // coarsest, prescale 0
    plane = InverseFlatLevel(plane);  // middle, prescale 2
    for (int16_t& value : plane.samples) {
        const int32_t scaled = static_cast<int32_t>(value) * 4;
        Require(scaled >= -32768 && scaled <= 32767, "middle x4 overflow");
        value = static_cast<int16_t>(scaled);
    }
    plane = InverseFlatLevel(plane);  // finest, prescale 0
    return plane;
}

void Count(const Plane& plane, long& total, long& at_512, long& at_513, long& other) {
    for (int16_t value : plane.samples) {
        ++total;
        if (value == 512) {
            ++at_512;
        } else if (value == 513) {
            ++at_513;
        } else {
            ++other;
        }
    }
}

}  // namespace

int main() {
    // A 128x64 yuv422 flat frame: Y 128x64 plus Cb and Cr at 64x64. Every
    // highpass is zero. With LL=8192 both arithmetic models agree on 512;
    // LL=8200 separates the scalar stages from the pair-sum model.
    for (int16_t ll : {int16_t{8192}, int16_t{8200}}) {
        long total = 0;
        long at_512 = 0;
        long at_513 = 0;
        long other = 0;
        Count(InverseFlat422Plane(128, 64, ll), total, at_512, at_513, other);
        Count(InverseFlat422Plane(64, 64, ll), total, at_512, at_513, other);
        Count(InverseFlat422Plane(64, 64, ll), total, at_512, at_513, other);
        Require(total == 16384, "flat 4:2:2 fixture must hold 16,384 samples");
        Require(at_512 == 16384 && at_513 == 0 && other == 0,
                "successive scalar stages must give 16,384 samples of 512");
    }

    // Middle level low=1025, high=0: the order of the split and x4 matters.
    {
        Plane low{64, 32, std::vector<int16_t>(static_cast<std::size_t>(64) * 32, 1025)};
        const Plane split = InverseFlatLevel(low);
        for (int16_t value : split.samples) {
            Require(value == 256, "split of constant low=1025 must be 256");
            Require(static_cast<int32_t>(value) * 4 == 1024, "split then x4 must be 1024");
        }
        Plane prescaled{64, 32, std::vector<int16_t>(static_cast<std::size_t>(64) * 32, 4100)};
        const Plane scaled_first = InverseFlatLevel(prescaled);
        for (int16_t value : scaled_first.samples)
            Require(value == 1025, "x4 then split must be 1025");
    }

    std::printf("PASS: inverse CPU scalar arithmetic (16384x512; split/x4 order 1024/1025)\n");
    return 0;
}
