// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/core/encoder_backend_selection.h"
#include "../src/cuda/filmscan3_cuda_stats.h"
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
    const auto init_ws = session::ReadCudaWorkspaceStats(*frontend);
    Require(init_ws.stream_creations == 0 && init_ws.buffer_allocations == 0 &&
                init_ws.workspace_bytes == 0,
            "native CUDA frontend allocated stream or workspace before first frame");
    const auto scalar_frontend = session::CpuFrontend(geometry, WaveletIsa::Scalar);
    FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
    session::FrontendAccess::Use(gpu, frontend);
    std::size_t expected_ws_bytes = 0;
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
        const auto ws = session::ReadCudaWorkspaceStats(*frontend);
        if (frame == 0) expected_ws_bytes = ws.workspace_bytes;
        Require(ws.stream_creations == 1 && ws.buffer_allocations == 1 &&
                    ws.workspace_bytes > 0 && ws.workspace_bytes == expected_ws_bytes,
                "native CUDA packed/padded sequence reallocated stream or workspace");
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
    // Reset and encode a distinct padded native frame (frame=9) to verify zero
    // stale workspace contamination and zero reallocation across Reset().
    gpu.Reset();
    cpu.Reset();
    gpu.SetCoefficientHashing(true);
    const auto post_reset_packed = MakeFrame(geometry, 9);
    const auto post_reset_padded = Pad(post_reset_packed);
    const auto reset_before = session::CudaSpatialDispatchCount(*frontend);
    const auto reset_actual = gpu.Encode(post_reset_padded);
    const auto reset_expected = cpu.Encode(post_reset_packed);
    CheckDispatch(*frontend, reset_before);
    EqualPacket(reset_actual, reset_expected);
    Require(FilmScan3FullCoefficientHashesEqual(reset_actual, reset_expected),
            "post-Reset native CUDA coefficient hashes differ");
    const auto final_ws = session::ReadCudaWorkspaceStats(*frontend);
    Require(final_ws.stream_creations == 1 && final_ws.buffer_allocations == 1 &&
                final_ws.workspace_bytes == expected_ws_bytes,
            "post-Reset native CUDA reallocated stream or workspace");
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
    return 0;
} catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
}
