// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "../src/vulkan/vulkan_inverse.h"
#include "../src/cpu/decode_spatial_scalar.h"
#include "hypercine/wavelet.h"
#include "reference_scalar_inverse/synthetic_vectors.h"

#include "vulkan_test_device.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
using hypercine::standalone::Plane;
using hypercine::standalone::WaveletLevel;
using hypercine::vulkan::InverseMode;
using hypercine::vulkan::InverseSpatial26;
using hypercine::vulkan::VulkanFrontend;

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// Different 32-byte pitches for the four bands, with nonzero padding.
// The scalar CFHD research stage also requires 32-byte aligned input.
WaveletLevel Bands(int w, int h) {
    WaveletLevel in{{Plane(w,h), Plane(w,h), Plane(w,h), Plane(w,h)}};
    constexpr std::int16_t edges[] = {-32768, 32767, -16385, 16384, -9, -4, -1, 0, 3, 8};
    std::uint32_t seed = 0x1337beef;
    for (int b = 0; b < 4; ++b) {
        auto& p = in.bands[b];
        p.stride = ((w + 15) & ~15) + 16 * (b + 1);
        p.pixels.assign(p.stride * h, static_cast<std::int16_t>(-22222 + b));
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                seed = 1664525u * seed + 1013904223u;
                const bool edge = !x || !y || x == w - 1 || y == h - 1;
                p.pixels[y*p.stride+x] = edge ? edges[(x + 3*y + b) % 10]
                    : static_cast<std::int16_t>(static_cast<int>(seed >> 16) - 32768);
            }
        }
    }
    return in;
}

Plane Scalar26(const WaveletLevel& in) {
    const auto& b = in.bands;
    Plane out(2*b[0].width, 2*b[0].height);
    const auto status = HyperCine_InverseSpatial2D_CPU(
        b[0].pixels.data(), b[0].stride, b[1].pixels.data(), b[1].stride,
        b[2].pixels.data(), b[2].stride, b[3].pixels.data(), b[3].stride,
        b[0].width, b[0].height, out.pixels.data(), out.stride);
    Require(status == HYPERCINE_STATUS_SUCCESS, "scalar inverse failed");
    return out;
}

Plane ScalarCfhd(const WaveletLevel& in) {
    using namespace hypercine::detail;
    constexpr Generation generation{144, 1, 1};
    const auto w = static_cast<std::uint32_t>(in.bands[0].width);
    const auto h = static_cast<std::uint32_t>(in.bands[0].height);
    std::array<SpatialBandInput, 4> inputs{};
    for (unsigned b = 0; b < inputs.size(); ++b) {
        const auto& p = in.bands[b];
        inputs[b] = {{p.pixels.data(), p.pixels.size()*2, std::size_t(p.stride)*2, w, h},
                     generation, 0, 5, b};
    }
    Plane out(2*w, 2*h);
    SpatialLowpassOutput output{{out.pixels.data(), out.pixels.size()*2, std::size_t(out.stride)*2,
                                 2*w, 2*h}, generation, 0, 4, 0};
    Require(InverseWavelet5To4(inputs, output) == SpatialStageResult::Complete,
            "scalar CFHD 5-to-4 stage failed");
    return out;
}

Plane Check(VulkanFrontend& gpu, const WaveletLevel& in, InverseMode mode, const Plane& expected) {
    const auto before = gpu.completed_dispatches();
    auto actual = InverseSpatial26(gpu, in, mode);
    Require(gpu.completed_dispatches() == before + 1, "expected one Vulkan inverse dispatch");
    Require(actual.width == expected.width && actual.height == expected.height &&
            actual.stride == expected.stride && actual.pixels.size() == expected.pixels.size(),
            "inverse plane layout mismatch");
    // Include all zero-initialized padding in the comparison.
    const auto mismatch = std::mismatch(actual.pixels.begin(), actual.pixels.end(), expected.pixels.begin());
    if (mismatch.first != actual.pixels.end()) {
        const auto index = mismatch.first - actual.pixels.begin();
        std::cerr << (mode == InverseMode::Spatial26 ? "Spatial26" : "CFHD 5-to-4")
                  << " " << actual.width << "x" << actual.height << " at "
                  << index % actual.stride << "," << index / actual.stride
                  << " expected " << *mismatch.second << " got " << *mismatch.first << '\n';
        throw std::runtime_error("inverse sample mismatch");
    }
    return actual;
}

void Generic(VulkanFrontend& gpu) {
    auto minimum = Bands(3, 3);
    Check(gpu, minimum, InverseMode::Spatial26, Scalar26(minimum));
    // Reconstruct from signed coefficients and use each verified GPU output
    // as the LL input at the next level. Final output is 1920 x 1080.
    auto in = Bands(240, 135);
    for (int level = 3; level >= 1; --level) {
        auto out = Check(gpu, in, InverseMode::Spatial26, Scalar26(in));
        if (level > 1) {
            in = Bands(out.width, out.height);
            in.bands[0] = std::move(out);
        }
    }
}

void Cfhd(VulkanFrontend& gpu) {
    constexpr auto mode = InverseMode::CfhdWavelet5To4;
    for (const auto& fixture : ScalarSynthetic::cases) {
        auto in = Bands(fixture.width, fixture.height);
        for (unsigned b = 0; b < 4; ++b) {
            auto& p = in.bands[b];
            for (int y = 0; y < p.height; ++y)
                std::copy_n(fixture.input[b].data() + y*p.width, p.width, p.pixels.data() + y*p.stride);
        }
        const auto expected = ScalarCfhd(in);
        Require(expected.stride == expected.width && fixture.expected.size() == expected.pixels.size() &&
                std::equal(fixture.expected.begin(), fixture.expected.end(), expected.pixels.begin()),
                "scalar CFHD result differs from the synthetic vector");
        Check(gpu, in, mode, expected);
    }
    for (const auto& in : {Bands(120, 135), Bands(480, 270)})
        Check(gpu, in, mode, ScalarCfhd(in));

    // The asymmetric last LL row selects a different endpoint in these modes.
    auto ramp = Bands(16, 4);
    for (auto& p : ramp.bands) std::fill(p.pixels.begin(), p.pixels.end(), 0);
    auto& ll = ramp.bands[0];
    for (int y = 0; y < ll.height; ++y) std::fill_n(ll.pixels.data() + y*ll.stride, ll.width, 8*y);
    const auto cfhd = Check(gpu, ramp, mode, ScalarCfhd(ramp));
    const auto generic = Check(gpu, ramp, InverseMode::Spatial26, Scalar26(ramp));
    Require(cfhd.pixels[6*cfhd.stride] == 3 && cfhd.pixels[7*cfhd.stride] == 4 &&
            generic.pixels[6*generic.stride] == 5 && generic.pixels[7*generic.stride] == 6,
            "inverse modes lost their distinct LL endpoint");
}

void RejectInvalid(VulkanFrontend& gpu) {
    constexpr auto cfhd = InverseMode::CfhdWavelet5To4;
    const auto before = gpu.completed_dispatches();
    auto reject = [&](const WaveletLevel& in, InverseMode mode = InverseMode::Spatial26) {
        try { (void)InverseSpatial26(gpu, in, mode); }
        catch (const std::invalid_argument&) { return; }
        throw std::runtime_error("invalid inverse request accepted");
    };
    reject(Bands(2, 4));
    reject(Bands(4, 2));
    reject(Bands(961, 4));
    reject(Bands(4, 541));
    reject(Bands(16, 4), static_cast<InverseMode>(99));
    reject(Bands(8, 4), cfhd);
    reject(Bands(17, 4), cfhd);
    reject(Bands(16, 3), cfhd);
    reject(Bands(488, 4), cfhd);
    reject(Bands(16, 271), cfhd);
    for (unsigned b = 0; b < 4; ++b) {
        auto in = Bands(16, 4);
        auto& p = in.bands[b];
        --p.width; reject(in); ++p.width;
        --p.height; reject(in); ++p.height;
        const int stride = p.stride;
        p.stride = 8; reject(in);
        p.stride = 17; reject(in);
        p.stride = -8; reject(in);
        p.stride = stride;
        p.pixels.pop_back(); reject(in);
    }
    Require(gpu.completed_dispatches() == before, "invalid inverse request reached the GPU");
}
} // namespace

int main(int argc, char** argv) try {
    const auto options = hypercine_test::ParseVulkanOptions(argc, argv);
    const bool required = options.required;
    const auto info = hypercine::vulkan::DiscoverDevice();
    if (!info.available) {
        std::cerr << "Vulkan unavailable: " << info.notes << '\n';
        return required ? 1 : 77;
    }
    VulkanFrontend gpu(options.index);
    if (!gpu.info().available) throw std::runtime_error("Vulkan init failed: " + gpu.info().notes);
    std::cout << "Vulkan device: " << gpu.info().device_name
              << " hardware=" << gpu.is_hardware_gpu() << '\n' << gpu.ShaderFingerprint();
    Require(!required || gpu.is_hardware_gpu(), "GPU required but device is not a hardware GPU");
    RejectInvalid(gpu);
    Generic(gpu);
    Cfhd(gpu);
    std::cout << "RESULT: PASS (spatial 2-6 and CFHD 5-to-4, dispatches="
              << gpu.completed_dispatches() << ")\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "RESULT: FAIL " << e.what() << '\n';
    return 1;
}
