// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"
#include "scoped_launch.h"
#include "filmscan3_backend.h"
#include "reference_frame_generator.h"
#include <atomic>
#include <cstdint>
#include <stdexcept>
#include <iostream>
#include <string>
#include <vector>
using namespace hypercine::standalone;
namespace {
void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
struct Arm {
    detail::LaunchSite site;
    explicit Arm(detail::LaunchSite s, int after = 1) : site(s) { detail::ArmLaunchFault(s, after); }
    ~Arm() { detail::LaunchFaultSlot(site).store(0, std::memory_order_relaxed); }
};
void GuardJoinsBeforeRelease() {
    std::atomic<int> ran{0};
    bool caught = false;
    try {
        Arm arm(detail::LaunchSite::DensePack);
        detail::LaunchJoin(detail::LaunchSite::DensePack, 4, [&](unsigned) { ran.fetch_add(1); });
    } catch (const detail::LaunchFailure&) {
        caught = true;
    }
    Require(caught, "launch fault did not throw");
    Require(ran.load() == 0, "worker ran before the launch was released");
}
void UnavailableNeonRefuses() {
    // The stub never forms a strip pointer. Its contract is NOT_SUPPORTED for
    // every argument, including null, rather than the validating NEON kernel.
    int16_t dummy = 7;
    Require(HyperCine_ForwardHorizontal26_NEON(nullptr, 1920, 512, 1920, &dummy, 960, &dummy, 960)
                == HYPERCINE_STATUS_NOT_SUPPORTED,
            "unavailable horizontal NEON did not refuse");
    Require(HyperCine_ForwardVertical26_NEON(&dummy, 960, 1536, 960, nullptr, 960, &dummy, 960)
                == HYPERCINE_STATUS_NOT_SUPPORTED,
            "unavailable vertical NEON did not refuse");
}
void HorizontalRejectsBeforePointers() {
    const int width = 1920;
    const int height = 512;
    const int half = width / 2;
    int16_t dummy = 7;
    Require(HyperCine_ForwardHorizontal26_NEON(nullptr, width, height, width, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "null source accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width, nullptr, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "null lowpass accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width, &dummy, half, nullptr, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "null highpass accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width + 1, height, width + 1, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "odd width accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, 0, width, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "zero height accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width - 1, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "short source stride accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width, &dummy, half - 1, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "short lowpass stride accepted");
}
void Fill(std::vector<int16_t>& plane, int seed) {
    for (std::size_t i = 0; i < plane.size(); ++i)
        plane[i] = static_cast<int16_t>((static_cast<int>(i) * seed) % 20001 - 10000);
}
void HorizontalLaunchLeavesBuffers() {
    const int width = 1920;
    const int height = 512;
    const int half = width / 2;
    std::vector<int16_t> src(static_cast<std::size_t>(width) * height);
    std::vector<int16_t> low(static_cast<std::size_t>(half) * height, 0x5a5a);
    std::vector<int16_t> high(low.size(), static_cast<int16_t>(0xa5a5));
    Fill(src, 17);
    const auto low_before = low;
    const auto high_before = high;
    {
        Arm arm(detail::LaunchSite::HorizontalNeon);
        const auto status = HyperCine_ForwardHorizontal26_NEON(
            src.data(), width, height, width, low.data(), half, high.data(), half);
        Require(status == HYPERCINE_STATUS_OUT_OF_MEMORY, "horizontal launch fault was not a resource refusal");
    }
    Require(low == low_before && high == high_before, "horizontal launch fault wrote an output");
    Require(HyperCine_ForwardHorizontal26_NEON(src.data(), width, height, width, low.data(), half, high.data(), half)
                == HYPERCINE_STATUS_SUCCESS,
            "horizontal retry failed");
    std::vector<int16_t> low_cpu(low.size()), high_cpu(high.size());
    Require(HyperCine_ForwardHorizontal26_CPU(src.data(), width, height, width, low_cpu.data(), half, high_cpu.data(), half)
                == HYPERCINE_STATUS_SUCCESS,
            "horizontal scalar failed");
    Require(low == low_cpu && high == high_cpu, "horizontal retry diverged from scalar");
}
void VerticalLaunchLeavesBuffers() {
    const int width = 960;
    const int height = 1536;
    std::vector<int16_t> src(static_cast<std::size_t>(width) * height);
    std::vector<int16_t> low(static_cast<std::size_t>(width) * (height / 2), 0x5a5a);
    std::vector<int16_t> high(low.size(), static_cast<int16_t>(0xa5a5));
    Fill(src, 29);
    const auto low_before = low;
    const auto high_before = high;
    {
        Arm arm(detail::LaunchSite::VerticalNeon);
        const auto status = HyperCine_ForwardVertical26_NEON(
            src.data(), width, height, width, low.data(), width, high.data(), width);
        Require(status == HYPERCINE_STATUS_OUT_OF_MEMORY, "vertical launch fault was not a resource refusal");
    }
    Require(low == low_before && high == high_before, "vertical launch fault wrote an output");
    Require(HyperCine_ForwardVertical26_NEON(src.data(), width, height, width, low.data(), width, high.data(), width)
                == HYPERCINE_STATUS_SUCCESS,
            "vertical retry failed");
    std::vector<int16_t> low_cpu(low.size()), high_cpu(high.size());
    Require(HyperCine_ForwardVertical26_CPU(src.data(), width, height, width, low_cpu.data(), width, high_cpu.data(), width)
                == HYPERCINE_STATUS_SUCCESS,
            "vertical scalar failed");
    Require(low == low_cpu && high == high_cpu, "vertical retry diverged from scalar");
}
FilmScan3Geometry Hd() {
    FilmScan3Geometry geom;
    geom.width = 1920;
    geom.height = 1080;
    return geom;
}
std::vector<uint8_t> NoiseFrame(FilmScan3Geometry geom, int frame) {
    std::vector<uint8_t> input(static_cast<std::size_t>(geom.width) * geom.height * 4);
    reference_fixture::GeneratePhase3AFrame(
        geom.width, geom.height, frame, reference_fixture::Phase3APattern::DeterministicNoise,
        input.data(), geom.width * 4, 0x1337beef);
    return input;
}
void EncoderFaultDoesNotAdvance() {
    const auto geom = Hd();
    const auto input = NoiseFrame(geom, 0);
    FilmScan3Encoder enc{geom};
    enc.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
    enc.SetCoefficientHashing(false);
    bool caught = false;
    try {
        Arm arm(detail::LaunchSite::DensePack);
        enc.Encode(input.data(), input.size(), static_cast<std::size_t>(geom.width) * 4);
    } catch (const detail::LaunchFailure&) {
        caught = true;
    }
    Require(caught, "encoder did not refuse the injected launch failure");
    Require(enc.state().frame_index == 0, "failed encode advanced the frame index");
    Require(enc.state().previous_sample_bytes == 0, "failed encode stored a sample size");
    Require(detail::FrontendAccess::DiagnosticSerial(enc) == 1, "failed encode stamped a diagnostic serial");
    Require(detail::FrontendAccess::HashSession(enc) == 0, "failed encode minted a hash session");
    enc.SetSessionQuality(hypercine::EncodingQuality::Low);
}
void SameState(const FilmScan3State& a, const FilmScan3State& b, const char* what) {
    Require(a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
                a.previous_sample_bytes == b.previous_sample_bytes && a.fs_overbitrate == b.fs_overbitrate,
            what);
}
void EncoderRetryMatchesClean() {
    const auto geom = Hd();
    const auto input = NoiseFrame(geom, 3);
    const auto stride = static_cast<std::size_t>(geom.width) * 4;
    FilmScan3Encoder retry{geom};
    retry.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
    retry.SetCoefficientHashing(true);
    try {
        Arm arm(detail::LaunchSite::DensePack);
        retry.Encode(input.data(), input.size(), stride);
        throw std::runtime_error("armed encoder returned a packet");
    } catch (const detail::LaunchFailure&) {
    }
    const auto again = retry.Encode(input.data(), input.size(), stride);
    FilmScan3Encoder clean{geom};
    clean.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
    clean.SetCoefficientHashing(true);
    const auto expected = clean.Encode(input.data(), input.size(), stride);
    Require(again.sample == expected.sample, "retry packet diverged from a clean session");
    SameState(again.state, expected.state, "retry frame state diverged");
    SameState(retry.state(), clean.state(), "retry session state diverged");
    Require(FilmScan3FullCoefficientHashesEqual(again, expected), "retry coefficient hashes diverged");
}
void Cg709CompositionMatches() {
    FilmScan3Geometry geom;
    geom.width = 3840;
    geom.height = 2160;
    const auto stride = static_cast<std::size_t>(geom.width) * 4;
    std::vector<uint8_t> input(stride * geom.height);
    const reference_fixture::Phase3APattern patterns[] = {
        reference_fixture::Phase3APattern::FlatMidGray,
        reference_fixture::Phase3APattern::HorizontalGradient,
        reference_fixture::Phase3APattern::DeterministicNoise
    };
    for (const auto pattern : patterns) {
        FilmScan3Encoder scalar{geom};
        FilmScan3Encoder neon{geom};
        scalar.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
        neon.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
        scalar.SetCoefficientHashing(true);
        neon.SetCoefficientHashing(true);
        detail::FrontendAccess::Use(scalar, detail::CpuFrontend(geom, WaveletIsa::Neon, detail::Cg709Isa::Scalar));
        detail::FrontendAccess::Use(neon, detail::CpuFrontend(geom, WaveletIsa::Neon, detail::Cg709Isa::Neon));
        for (int frame = 0; frame < 2; ++frame) {
            reference_fixture::GeneratePhase3AFrame(
                geom.width, geom.height, frame, pattern, input.data(), static_cast<int>(stride), 0x1337beef);
            const auto a = scalar.Encode(input.data(), input.size(), stride);
            const auto b = neon.Encode(input.data(), input.size(), stride);
            Require(a.sample == b.sample, "CG709 NEON packet diverged from scalar");
            SameState(a.state, b.state, "CG709 NEON frame state diverged");
            Require(a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale, "CG709 tables diverged");
            Require(FilmScan3FullCoefficientHashesEqual(a, b), "CG709 per-band hashes diverged");
        }
        SameState(scalar.state(), neon.state(), "CG709 session state diverged");
    }
}
}
void DefaultColorMatchesExplicitScalar() {
    // The ordinary constructor is the Apple default: CG709 NEON there, scalar
    // everywhere else. The other session is the same wavelet policy with the
    // color conversion forced to scalar. Packets, rate state and full
    // coefficient hashes have to match for every session quality, not only
    // FilmScan 1. Geometry is validated in the constructor, before any
    // pyramid or retained highpass payload exists.
#if defined(__APPLE__) && defined(__ARM_NEON)
    Require(detail::DefaultCpuCg709() == detail::Cg709Isa::Neon,
            "Apple default CG709 is not NEON");
#else
    Require(detail::DefaultCpuCg709() == detail::Cg709Isa::Scalar,
            "non-Apple default CG709 is not scalar");
#endif
    FilmScan3Geometry geom;
    geom.width = 1920;
    geom.height = 1080;
    const auto stride = static_cast<std::size_t>(geom.width) * 4;
    std::vector<uint8_t> input(stride * geom.height);
    const hypercine::EncodingQuality qualities[] = {
        hypercine::EncodingQuality::Low, hypercine::EncodingQuality::Medium,
        hypercine::EncodingQuality::High, hypercine::EncodingQuality::FilmScan1,
        hypercine::EncodingQuality::FilmScan2, hypercine::EncodingQuality::FilmScan3};
    for (const auto quality : qualities) {
        FilmScan3Encoder ordinary{geom};
        FilmScan3Encoder scalar{geom};
        ordinary.SetSessionQuality(quality);
        scalar.SetSessionQuality(quality);
        ordinary.SetCoefficientHashing(true);
        scalar.SetCoefficientHashing(true);
        detail::FrontendAccess::Use(
            scalar, detail::CpuFrontend(geom, WaveletIsa::Auto, detail::Cg709Isa::Scalar));
        for (int frame = 0; frame < 3; ++frame) {
            reference_fixture::GeneratePhase3AFrame(
                geom.width, geom.height, frame, reference_fixture::Phase3APattern::DeterministicNoise,
                input.data(), static_cast<int>(stride), 0x1337beef);
            const auto a = ordinary.Encode(input.data(), input.size(), stride);
            const auto b = scalar.Encode(input.data(), input.size(), stride);
            Require(a.sample == b.sample, "default CG709 packet diverged from explicit scalar");
            SameState(a.state, b.state, "default CG709 frame state diverged");
            Require(a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale,
                    "default CG709 tables diverged");
            Require(a.coefficient_hash == FilmScan3CoefficientHash::Full &&
                        FilmScan3FullCoefficientHashesEqual(a, b),
                    "default CG709 hashes diverged");
        }
        SameState(ordinary.state(), scalar.state(), "default CG709 session state diverged");
    }
    bool budget = false;
    try {
        FilmScan3Encoder refused{FilmScan3Geometry{12288, 8040}};
    } catch (const std::length_error&) {
        budget = true;
    }
    Require(budget, "12K encoder constructor did not refuse on the pixel budget");
    bool format = false;
    try {
        FilmScan3Encoder refused{FilmScan3Geometry{17520, 8040}};
    } catch (const std::invalid_argument&) {
        format = true;
    }
    Require(format, "17K encoder constructor did not refuse the unaligned width");
}
void Cg709RequestMatchesBuild() {
    FilmScan3Geometry probe;
    probe.width = 128;
    probe.height = 24;
    bool neon_color = false;
    try {
        neon_color = detail::CpuFrontend(probe, WaveletIsa::Auto, detail::Cg709Isa::Neon) != nullptr;
    } catch (const std::runtime_error&) {
        neon_color = false;
    }
    if (!neon_color) {
        Require(detail::DefaultCpuCg709() == detail::Cg709Isa::Scalar,
                "non-NEON CG709 default is not scalar");
        return;
    }
    Cg709CompositionMatches();
}
int main() {
    try {
        GuardJoinsBeforeRelease();
        if (HyperCine_IsNEONWaveletAvailable()) {
            HorizontalRejectsBeforePointers();
            HorizontalLaunchLeavesBuffers();
            VerticalLaunchLeavesBuffers();
        } else {
            UnavailableNeonRefuses();
        }
        EncoderFaultDoesNotAdvance();
        EncoderRetryMatchesClean();
        Cg709RequestMatchesBuild();
        DefaultColorMatchesExplicitScalar();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
    std::cout << "PASS\n";
    return 0;
}
