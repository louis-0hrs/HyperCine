// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/core/encoder_backend_selection.h"
#include "../src/cuda/filmscan3_cuda_stats.h"
#include "test_cuda_level2_prescale2.h"
#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <string_view>

namespace {
using namespace hypercine::standalone;
namespace session = hypercine::standalone::detail;

void Require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

Planes MakeFrame(FilmScan3Geometry geometry, int frame) {
    const auto w = geometry.width;
    const auto h = geometry.height;
    Planes planes{Plane(w, h), Plane(w / 2, h), Plane(w / 2, h)};
    for (int channel = 0; channel < 3; ++channel) {
        auto& plane = planes[channel];
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < plane.width; ++x) {
                plane.pixels[static_cast<std::size_t>(y) * plane.stride + x] =
                    static_cast<int16_t>((x * 13 + y * 7 + (x * y) % 257 +
                                          channel * 131 + frame * 97) % 1025);
            }
        }
    }
    planes[0].pixels.front() = 1024;
    return planes;
}

Planes Pad(const Planes& packed) {
    auto padded = packed;
    for (std::size_t channel = 0; channel < padded.size(); ++channel) {
        auto& plane = padded[channel];
        const auto& input = packed[channel];
        plane.stride += channel == 0 ? 16 : 8;
        // The padding has invalid active codes so it cannot pass as a sample.
        plane.pixels.assign(static_cast<std::size_t>(plane.stride) * plane.height, -1);
        for (int y = 0; y < plane.height; ++y) {
            std::copy_n(input.pixels.data() + static_cast<std::size_t>(y) * input.stride,
                        input.width,
                        plane.pixels.data() + static_cast<std::size_t>(y) * plane.stride);
        }
    }
    return padded;
}

void EqualActive(const Plane& actual, const Plane& expected, const char* message) {
    Require(actual.width == expected.width && actual.height == expected.height, message);
    for (int y = 0; y < expected.height; ++y) {
        const auto* row = expected.pixels.data() + static_cast<std::size_t>(y) * expected.stride;
        const auto* actual_row = actual.pixels.data() + static_cast<std::size_t>(y) * actual.stride;
        Require(std::equal(row, row + expected.width, actual_row), message);
    }
}

void EqualPyramids(const session::FrontendFrame& actual, const session::FrontendFrame& expected) {
    for (std::size_t channel = 0; channel < actual.color.size(); ++channel) {
        EqualActive(actual.color[channel], expected.color[channel], "native CUDA active input differs");
        for (std::size_t level = 0; level < actual.levels[channel].size(); ++level) {
            const auto& bands = actual.levels[channel][level].bands;
            const auto& reference = expected.levels[channel][level].bands;
            for (std::size_t band = 0; band < bands.size(); ++band) {
                EqualActive(bands[band], reference[band], "native CUDA active wavelet band differs");
            }
        }
    }
}

void EqualState(const FilmScan3State& actual, const FilmScan3State& expected) {
    Require(actual.frame_index == expected.frame_index &&
                actual.fs_rate_limiter == expected.fs_rate_limiter &&
                actual.previous_sample_bytes == expected.previous_sample_bytes &&
                actual.fs_overbitrate == expected.fs_overbitrate,
            "native CUDA rate/frame state differs");
}

void EqualPacket(const FilmScan3Frame& actual, const FilmScan3Frame& expected) {
    Require(!actual.sample.empty() && actual.sample == expected.sample,
            "native CUDA packet differs from scalar");
    Require(actual.tables.quant == expected.tables.quant && actual.tables.scale == expected.tables.scale,
            "native CUDA quantization tables differ");
    EqualState(actual.state, expected.state);
}

void CheckDispatch(const session::Frontend& frontend, std::uint64_t before) {
    // Three channels, with levels 1 and 3 on CUDA and the prescale-2 level on CPU.
    Require(session::CudaSpatialDispatchCount(frontend) == before + 6,
            "native frame did not execute six CUDA spatial launches");
    Require(session::CudaLevel2SpatialDispatchCount(frontend) == 0,
            "default native frontend unexpectedly dispatched CUDA Level-2");
}

void CheckOptInLevel2NativeSequence(FilmScan3Geometry geometry) {
    auto frontend = session::CudaLevel2OptInFrontend(geometry);
    Require(frontend && frontend->Backend() == session::FrontendBackend::Cuda,
            "opt-in Level-2 native test lost its CUDA frontend");
    const auto scalar_frontend = session::CpuFrontend(geometry, WaveletIsa::Scalar);
    FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
    session::FrontendAccess::Use(gpu, frontend);

    // Invalid native inputs must be refused with zero total and zero L2 dispatches.
    auto invalid = Pad(MakeFrame(geometry, 0));
    invalid[2].pixels.front() = 1025;
    bool rejected = false;
    try { (void)gpu.Encode(invalid); } catch (const std::invalid_argument&) { rejected = true; }
    Require(rejected &&
            session::CudaSpatialDispatchCount(*frontend) == 0 &&
            session::CudaLevel2SpatialDispatchCount(*frontend) == 0,
            "invalid native input reached opt-in Level-2 CUDA");

    for (int frame = 0; frame < 2; ++frame) {
        const auto packed = MakeFrame(geometry, frame);
        const auto planes = (frame == 0) ? packed : Pad(packed);
        const auto b_tot = session::CudaSpatialDispatchCount(*frontend);
        const auto b_l2 = session::CudaLevel2SpatialDispatchCount(*frontend);
        const auto actual_pyr = frontend->TransformPlanes(planes, true);
        const auto expected_pyr = scalar_frontend->TransformPlanes(packed, true);
        Require(session::CudaSpatialDispatchCount(*frontend) == b_tot + 9 &&
                session::CudaLevel2SpatialDispatchCount(*frontend) == b_l2 + 3,
                "opt-in Level-2 TransformPlanes did not execute 9 total / 3 L2 CUDA dispatches");
        EqualPyramids(actual_pyr, expected_pyr);

        const auto e_tot = session::CudaSpatialDispatchCount(*frontend);
        const auto e_l2 = session::CudaLevel2SpatialDispatchCount(*frontend);
        const auto actual = gpu.Encode(planes);
        const auto expected = cpu.Encode(packed);
        Require(session::CudaSpatialDispatchCount(*frontend) == e_tot + 9 &&
                session::CudaLevel2SpatialDispatchCount(*frontend) == e_l2 + 3,
                "opt-in Level-2 native Encode did not execute 9 total / 3 L2 CUDA dispatches");
        EqualPacket(actual, expected);
        EqualState(gpu.state(), cpu.state());
        Require(FilmScan3FullCoefficientHashesEqual(actual, expected),
                "opt-in Level-2 native CUDA coefficient hashes differ");
    }
    std::cout << "PASS opt-in Level-2 native FilmScan3 CUDA " << geometry.width << 'x' << geometry.height
              << " packed/padded active bands, packets, state and 9-launch/3-L2 counters\n";
}

void CheckInjectedFailure(session::Frontend& frontend, FilmScan3Encoder& gpu, const Planes& planes) {
    const auto state = gpu.state();
    const auto before = session::CudaSpatialDispatchCount(frontend);
    session::ArmCudaMidframeFailureAfter(frontend, before + 1);
    bool injected = false;
    try { (void)gpu.Encode(planes); }
    catch (const std::runtime_error& error) {
        const std::string_view message(error.what());
        injected = message.find("CUDA FilmScan3 mid-frame failure: ") == 0 &&
                   message.find(" code=") != std::string_view::npos;
    }
    session::ArmCudaMidframeFailureAfter(frontend, 0);
    Require(injected && session::CudaSpatialDispatchCount(frontend) == before + 1,
            "native CUDA injection did not fail after one real spatial launch");
    EqualState(gpu.state(), state);
}

void CheckSequence(FilmScan3Geometry geometry, bool inject_failure) {
    auto frontend = session::CudaSessionFrontend(geometry);
    Require(frontend->Backend() == session::FrontendBackend::Cuda, "native test lost its CUDA frontend");
    const auto scalar_frontend = session::CpuFrontend(geometry, WaveletIsa::Scalar);
    FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
    session::FrontendAccess::Use(gpu, frontend);
    for (int frame = 0; frame < 3; ++frame) {
        const auto packed = MakeFrame(geometry, frame);
        const auto planes = frame == 0 ? packed : Pad(packed);
        if (frame < 2) {
            const auto before = session::CudaSpatialDispatchCount(*frontend);
            const auto actual = frontend->TransformPlanes(planes, true);
            const auto expected = scalar_frontend->TransformPlanes(packed, true);
            CheckDispatch(*frontend, before);
            EqualPyramids(actual, expected);
        } else {
            gpu.SetCoefficientHashing(false);
            if (inject_failure) {
                CheckInjectedFailure(*frontend, gpu, planes);
            }
        }
        const auto before = session::CudaSpatialDispatchCount(*frontend);
        const auto actual = gpu.Encode(planes);
        const auto expected = cpu.Encode(packed);
        CheckDispatch(*frontend, before);
        EqualPacket(actual, expected);
        EqualState(gpu.state(), cpu.state());
        if (frame < 2) {
            Require(FilmScan3FullCoefficientHashesEqual(actual, expected),
                    "native CUDA coefficient hashes differ");
        } else {
            Require(actual.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff,
                    "native retry lost its diagnostic policy");
            const auto identity = actual.coefficient_fnv64.front() & 0xffffffffffffull;
            Require((identity & 0xffffffu) == 1, "failed native frame consumed a diagnostic serial");
            for (std::size_t slot = 0; slot < actual.coefficient_fnv64.size(); ++slot) {
                const auto stamp = actual.coefficient_fnv64[slot];
                Require((stamp >> 48) == (0xd100u | slot) &&
                            (stamp & 0xffffffffffffull) == identity,
                        "native retry emitted a malformed diagnostic stamp");
            }
        }
    }
    std::cout << "PASS native FilmScan3 CUDA " << geometry.width << 'x' << geometry.height
              << " packed/padded active bands, packets and state"
              << (inject_failure ? " with failure/retry" : " with fault injection disabled")
              << '\n';
}

template <typename Encode>
void RejectInvalid(Encode encode, const char* message) {
    try { (void)encode(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error(message);
}

void CheckInputRefusals() {
    const FilmScan3Geometry geometry{128, 24};
    auto frontend = session::CudaSessionFrontend(geometry);
    FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar);
    session::FrontendAccess::Use(gpu, frontend);
    const auto valid = Pad(MakeFrame(geometry, 0));
    const auto reject = [&](const Planes& planes, const char* message) {
        RejectInvalid([&] { return frontend->TransformPlanes(planes); }, message);
        RejectInvalid([&] { return gpu.Encode(planes); }, message);
    };
    auto invalid = valid;
    invalid[1].width -= 8;
    reject(invalid, "native CUDA accepted the wrong chroma width");
    invalid = valid;
    ++invalid[0].stride;
    reject(invalid, "native CUDA accepted an unaligned stride");
    invalid = valid;
    invalid[1].pixels.pop_back();
    reject(invalid, "native CUDA accepted truncated storage");
    invalid = valid;
    invalid[2].pixels.push_back(1024);
    reject(invalid, "native CUDA copied storage beyond its declared plane extent");
    invalid = valid;
    invalid[2].pixels.front() = 1025;
    reject(invalid, "native CUDA accepted an out-of-range active code");
    Require(session::CudaSpatialDispatchCount(*frontend) == 0, "invalid native inputs reached CUDA");
    EqualState(gpu.state(), FilmScan3State{});
}

void CheckSessionAdmission(const EncoderDevice& available) {
    EncoderSessionConfig config;
    config.backend = SessionBackend::Cuda;
    config.pixel_format = SourcePixelFormat::Yuv422p10Native;
    const FilmScan3Geometry geometry{128, 24};
    config.width = geometry.width;
    config.height = geometry.height;
    config.native_planes.luma_stride_samples = geometry.width;
    config.native_planes.chroma_stride_samples = geometry.width / 2;
    for (bool fallback : {false, true}) {
        config.allow_cpu_scalar_fallback = fallback;
        const auto refused = session::SelectBackend(config, available);
        Require(!refused && !refused.frontend && refused.requested.requested_backend_present &&
                    refused.effective.primary == CapabilityReason::ValidButNotImplemented,
                "present CUDA was admitted by the native session gate");
    }
    EncoderDevice absent;
    absent.cpu_scalar_available = true;
    session::EncoderSession fallback(config, absent);
    Require(fallback.selection().fallback == session::ScalarFallbackReason::BackendNotPresent &&
                fallback.selection().effective.effective_backend == SessionBackend::CpuScalar,
            "absent CUDA lost its explicit scalar fallback");
    FilmScan3Encoder scalar(geometry, WaveletIsa::Scalar);
    const auto planes = MakeFrame(geometry, 0);
    EqualPacket(fallback.Encode(planes), scalar.Encode(planes));
}
}  // namespace

int main(int argc, char** argv) try {
    const bool memcheck = argc == 2 && std::string_view(argv[1]) == "--no-fault-injection";
    Require(argc == 1 || memcheck, "usage: test_encoder_cuda_native_planes [--no-fault-injection]");
    const auto device = session::ProbeCudaEncoderDevice();
    Require(device.cuda_available && device.cuda_hardware_observed,
            "native FilmScan3 plane test requires real CUDA hardware");
    const FilmScan3Geometry minimum{128, 24};
    std::cout << "Frontend: " << session::CudaSessionFrontend(minimum)->DeviceName() << '\n';
    CheckInputRefusals();
    CheckSessionAdmission(device);
    CheckSequence(minimum, !memcheck);
    CheckSequence({256, 256}, !memcheck);
    CheckSequence({1920, 1080}, !memcheck);
    hypercine::cuda_level2_test::RunLevel2EdgeCaseVectorSuite();
    CheckOptInLevel2NativeSequence(minimum);
    CheckOptInLevel2NativeSequence({256, 256});
    CheckOptInLevel2NativeSequence({1920, 1080});
    return 0;
} catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
}
