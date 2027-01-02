// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/core/encoder_backend_selection.h"
#include "../src/cuda/filmscan3_cuda_stats.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <set>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

namespace {
using namespace hypercine;
using namespace hypercine::standalone;
namespace session = hypercine::standalone::detail;
namespace fs = std::filesystem;

void Require(bool condition, const std::string& message) {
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

// High-entropy deterministic 10-bit native {Y, Cr, Cb} stimulus (seed 0x1337BEEF)
// that drives Low/Medium/High rate control and overbitrate hysteresis.
Planes MakeNoisePlanes(FilmScan3Geometry geometry, unsigned frame) {
    const auto w = geometry.width;
    const auto h = geometry.height;
    Planes planes{Plane(w, h), Plane(w / 2, h), Plane(w / 2, h)};
    std::uint32_t state = 0x1337BEEFu ^ (frame * 0x9E3779B9u) ^
                          (static_cast<std::uint32_t>(w) * 0x85EBCA6Bu);
    for (int channel = 0; channel < 3; ++channel) {
        auto& plane = planes[channel];
        for (int y = 0; y < h; ++y) {
            auto* row = plane.pixels.data() + static_cast<std::size_t>(y) * plane.stride;
            for (int x = 0; x < plane.width; ++x) {
                state = state * 1664525u + 1013904223u;
                row[x] = static_cast<std::int16_t>((state >> 16) % 1025u);
            }
        }
    }
    planes[0].pixels[0] = 1024;
    planes[2].pixels[0] = 1024;
    return planes;
}

AlignedVector<std::uint8_t> MakeSaturatedColorBarsBgra(int width, int height, std::size_t stride) {
    // Full-frame 8-bar saturated primary stimulus in BGRA8 order:
    // White, Yellow, Cyan, Green, Magenta, Red, Blue, Black.
    // Blue ({255, 0, 0, 255}) drives CG709 Cb to exact 1024.
    static constexpr std::array<std::array<std::uint8_t, 4>, 8> kBars{{
        {255, 255, 255, 255},  // White
        {0, 255, 255, 255},    // Yellow
        {255, 255, 0, 255},    // Cyan
        {0, 255, 0, 255},      // Green
        {255, 0, 255, 255},    // Magenta
        {0, 0, 255, 255},      // Red
        {255, 0, 0, 255},      // Blue
        {0, 0, 0, 255}         // Black
    }};
    AlignedVector<std::uint8_t> bgra(stride * static_cast<std::size_t>(height), 0x5au);
    for (int y = 0; y < height; ++y) {
        auto* row = bgra.data() + static_cast<std::size_t>(y) * stride;
        for (int x = 0; x < width; ++x) {
            const auto bar = static_cast<std::size_t>((x * 8) / width);
            const auto& color = kBars[bar < 8 ? bar : 7];
            row[4 * x + 0] = color[0];
            row[4 * x + 1] = color[1];
            row[4 * x + 2] = color[2];
            row[4 * x + 3] = color[3];
        }
    }
    return bgra;
}

Planes MakeUniformPlanes(FilmScan3Geometry geometry, std::int16_t y_code,
                         std::int16_t cr_code, std::int16_t cb_code) {
    Planes planes{Plane(geometry.width, geometry.height),
                  Plane(geometry.width / 2, geometry.height),
                  Plane(geometry.width / 2, geometry.height)};
    const std::array<std::int16_t, 3> codes{{y_code, cr_code, cb_code}};
    for (std::size_t c = 0; c < 3; ++c) {
        std::fill(planes[c].pixels.begin(), planes[c].pixels.end(), codes[c]);
    }
    return planes;
}

Planes MakeAlternatingExtremePlanes(FilmScan3Geometry geometry) {
    Planes planes{Plane(geometry.width, geometry.height),
                  Plane(geometry.width / 2, geometry.height),
                  Plane(geometry.width / 2, geometry.height)};
    for (int c = 0; c < 3; ++c) {
        auto& plane = planes[static_cast<std::size_t>(c)];
        for (int y = 0; y < plane.height; ++y) {
            auto* row = plane.pixels.data() + static_cast<std::size_t>(y) * plane.stride;
            for (int x = 0; x < plane.width; ++x) {
                row[x] = ((x + y + c) & 1) ? static_cast<std::int16_t>(1024)
                                           : static_cast<std::int16_t>(0);
            }
        }
    }
    return planes;
}

Planes Pad(const Planes& packed) {
    auto padded = packed;
    for (std::size_t channel = 0; channel < padded.size(); ++channel) {
        auto& plane = padded[channel];
        const auto& input = packed[channel];
        const int candidate_stride = plane.stride + (channel == 0 ? 16 : 8);
        // At 3840x2160, luma is already at kMaxPlaneElements (3840*2160), so only
        // chroma planes (1920*2160 each) fit padded strides within PlaneStorageFits.
        if (PlaneStorageFits(candidate_stride, plane.height)) {
            plane.stride = candidate_stride;
        }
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

// Asymmetric 8-sample-aligned (16-byte-aligned) padding with Cr.stride != Cb.stride
// and out-of-range sentinel codes in every inactive padding slot.
Planes PadUnequalChroma(const Planes& packed, int y_pad, int cr_pad, int cb_pad) {
    const std::array<int, 3> pads{{y_pad, cr_pad, cb_pad}};
    const std::array<std::int16_t, 3> poisons{{-1, -32768, 2047}};
    auto padded = packed;
    for (std::size_t channel = 0; channel < padded.size(); ++channel) {
        auto& plane = padded[channel];
        const auto& input = packed[channel];
        const int candidate_stride = input.width + pads[channel];
        plane.stride = PlaneStorageFits(candidate_stride, plane.height) ? candidate_stride
                                                                        : input.width;
        plane.pixels.assign(static_cast<std::size_t>(plane.stride) * plane.height, poisons[channel]);
        for (int y = 0; y < plane.height; ++y) {
            std::copy_n(input.pixels.data() + static_cast<std::size_t>(y) * input.stride,
                        input.width,
                        plane.pixels.data() + static_cast<std::size_t>(y) * plane.stride);
        }
    }
    return padded;
}

unsigned HeaderQualityStamp(const std::vector<std::uint8_t>& sample) {
    std::size_t at = 0;
    while (at + 4 <= sample.size()) {
        const int tag = static_cast<std::int16_t>((sample[at] << 8) | sample[at + 1]);
        const unsigned value = (static_cast<unsigned>(sample[at + 2]) << 8) | sample[at + 3];
        if (tag == -80) return value;
        if (tag < 0) {
            const int code = -tag;
            const int group = code & 0xff00;
            if (group == 0x2000) {
                at += 4 + static_cast<std::size_t>(((code & 255) << 16) | value) * 4;
                continue;
            }
            if (group == 0x4000) {
                at += 4 + static_cast<std::size_t>(value) * 4;
                continue;
            }
            if (group == 0x2100 || group == 0x2200) {
                at += 4;
                continue;
            }
        }
        at += 4;
    }
    throw std::runtime_error("emitted native CUDA packet carries no quality stamp");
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
    const auto scalar_frontend = session::CpuFrontend(geometry, WaveletIsa::Scalar);
    FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
    session::FrontendAccess::Use(gpu, frontend);
    for (int frame = 0; frame < 3; ++frame) {
        const auto packed = MakeFrame(geometry, frame);
        const auto planes = frame == 0 ? packed
                                       : (frame == 1 ? Pad(packed)
                                                     : PadUnequalChroma(packed, 24, 8, 32));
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
    invalid[1].stride = invalid[1].width + 4;
    invalid[1].pixels.assign(static_cast<std::size_t>(invalid[1].stride) * invalid[1].height, 512);
    reject(invalid, "native CUDA accepted an 8-byte (non-16-byte) chroma stride");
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

    // At 3840x2160, luma active samples equal kMaxPlaneElements (3840*2160), so
    // any padded 4K luma stride (3848*2160) exceeds PlaneStorageFits and must
    // be refused before touching CUDA, whereas padded 4K chroma strides fit.
    const FilmScan3Geometry uhd{3840, 2160};
    auto uhd_fe = session::CudaSessionFrontend(uhd);
    FilmScan3Encoder uhd_gpu(uhd, WaveletIsa::Scalar);
    session::FrontendAccess::Use(uhd_gpu, uhd_fe);
    auto uhd_over_budget = MakeUniformPlanes(uhd, 512, 512, 512);
    uhd_over_budget[0].stride = 3848;
    uhd_over_budget[0].pixels.assign(static_cast<std::size_t>(3848) * 2160u, 512);
    RejectInvalid([&] { return uhd_fe->TransformPlanes(uhd_over_budget); },
                  "native CUDA accepted 4K padded luma exceeding kMaxPlaneElements");
    RejectInvalid([&] { return uhd_gpu.Encode(uhd_over_budget); },
                  "native CUDA encoder accepted 4K padded luma exceeding kMaxPlaneElements");
    Require(session::CudaSpatialDispatchCount(*uhd_fe) == 0,
            "over-budget 4K padded luma reached CUDA");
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

// C4 Gap 2: Unequal 16-byte-aligned chroma strides (Cr.stride != Cb.stride) with
// poisoned padding are accepted and bit-exact on CudaSessionFrontend / FilmScan3Encoder,
// while EncoderSession::Encode(const Planes&) enforces its equal-chroma-stride contract.
void CheckUnequalChromaStrides() {
    for (const auto geometry : {FilmScan3Geometry{128, 24},
                                FilmScan3Geometry{1280, 720},
                                FilmScan3Geometry{1920, 1080}}) {
        auto frontend = session::CudaSessionFrontend(geometry);
        const auto scalar_frontend = session::CpuFrontend(geometry, WaveletIsa::Scalar);
        FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
        session::FrontendAccess::Use(gpu, frontend);

        const auto packed0 = MakeFrame(geometry, 0);
        const auto unequal_cr_lt_cb = PadUnequalChroma(packed0, 24, 8, 32);
        Require(unequal_cr_lt_cb[1].stride != unequal_cr_lt_cb[2].stride,
                "unequal test fixture kept equal chroma strides");
        auto before = session::CudaSpatialDispatchCount(*frontend);
        EqualPyramids(frontend->TransformPlanes(unequal_cr_lt_cb, true),
                      scalar_frontend->TransformPlanes(packed0, true));
        CheckDispatch(*frontend, before);
        before = session::CudaSpatialDispatchCount(*frontend);
        const auto gpu_f0 = gpu.Encode(unequal_cr_lt_cb);
        const auto cpu_f0 = cpu.Encode(packed0);
        CheckDispatch(*frontend, before);
        EqualPacket(gpu_f0, cpu_f0);
        Require(FilmScan3FullCoefficientHashesEqual(gpu_f0, cpu_f0),
                "unequal Cr<Cb CUDA hashes differ");

        const auto packed1 = MakeFrame(geometry, 1);
        const auto unequal_cr_gt_cb = PadUnequalChroma(packed1, 16, 40, 16);
        Require(unequal_cr_gt_cb[1].stride != unequal_cr_gt_cb[2].stride,
                "reverse unequal test fixture kept equal chroma strides");
        before = session::CudaSpatialDispatchCount(*frontend);
        EqualPyramids(frontend->TransformPlanes(unequal_cr_gt_cb, true),
                      scalar_frontend->TransformPlanes(packed1, true));
        CheckDispatch(*frontend, before);
        before = session::CudaSpatialDispatchCount(*frontend);
        const auto gpu_f1 = gpu.Encode(unequal_cr_gt_cb);
        const auto cpu_f1 = cpu.Encode(packed1);
        CheckDispatch(*frontend, before);
        EqualPacket(gpu_f1, cpu_f1);
        Require(FilmScan3FullCoefficientHashesEqual(gpu_f1, cpu_f1),
                "unequal Cr>Cb CUDA hashes differ");
        EqualState(gpu.state(), cpu.state());

        // Contrast against EncoderSession::Encode(const Planes&), which models a
        // single chroma_stride_samples binding and refuses unequal chroma strides.
        EncoderSessionConfig session_cfg;
        session_cfg.backend = SessionBackend::Cuda;
        session_cfg.allow_cpu_scalar_fallback = true;
        session_cfg.pixel_format = SourcePixelFormat::Yuv422p10Native;
        session_cfg.width = geometry.width;
        session_cfg.height = geometry.height;
        EncoderDevice absent;
        absent.cpu_scalar_available = true;
        session::EncoderSession session_fallback(session_cfg, absent);
        bool refused_unequal = false;
        try {
            (void)session_fallback.Encode(unequal_cr_lt_cb);
        } catch (const std::invalid_argument& err) {
            refused_unequal = std::string_view(err.what()).find(
                                  "native chroma strides do not match the session storage contract") !=
                              std::string_view::npos;
        }
        Require(refused_unequal,
                "EncoderSession::Encode(Planes) did not refuse unequal chroma strides");
    }
    std::cout << "PASS native CUDA unequal chroma strides (Cr!=Cb poisoned padding) + session refusal contrast\n";
}

// C4 Gap 1b: Native YUV422P10 {Y, Cr, Cb} across all six quality profiles
// (Low, Medium, High, FilmScan1, FilmScan2, FilmScan3) on CudaSessionFrontend vs scalar CPU,
// while verifying CheckNativePlaneCapability keeps refusing present CUDA across all 6 profiles.
void CheckNativeProfiles(const EncoderDevice& available) {
    const EncodingQuality kProfiles[] = {
        EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
        EncodingQuality::FilmScan1, EncodingQuality::FilmScan2, EncodingQuality::FilmScan3};
    const FilmScan3Geometry geometry{1280, 720};
    constexpr unsigned kProfileFrames = 6;
    std::set<std::array<unsigned, 36>> distinct_frame0_quant;

    for (const auto quality : kProfiles) {
        EncoderSessionConfig cuda_cfg;
        cuda_cfg.quality = quality;
        cuda_cfg.backend = SessionBackend::Cuda;
        cuda_cfg.pixel_format = SourcePixelFormat::Yuv422p10Native;
        cuda_cfg.width = geometry.width;
        cuda_cfg.height = geometry.height;
        const auto cuda_cap = CheckNativePlaneCapability(cuda_cfg, available);
        Require(!cuda_cap.allocation_permitted &&
                    cuda_cap.primary == CapabilityReason::ValidButNotImplemented,
                "CheckNativePlaneCapability admitted CUDA for profile " +
                    std::string(EncodingQualityName(quality)));

        EncoderSessionConfig cpu_cfg = cuda_cfg;
        cpu_cfg.backend = SessionBackend::CpuScalar;
        const auto cpu_cap = CheckNativePlaneCapability(cpu_cfg, EncoderDevice{});
        Require(cpu_cap.allocation_permitted && cpu_cap.profile_admitted,
                "CheckNativePlaneCapability dropped CPU scalar for profile " +
                    std::string(EncodingQualityName(quality)));

        session::EncoderSession cpu_session(cpu_cfg, EncoderDevice{});
        auto cuda_frontend = session::CudaSessionFrontend(geometry);
        Require(cuda_frontend && cuda_frontend->Backend() == session::FrontendBackend::Cuda,
                "native profile matrix lost CUDA frontend");
        FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar);
        session::FrontendAccess::Use(gpu, cuda_frontend);
        gpu.SetSessionQuality(quality);
        gpu.SetCoefficientHashing(true);

        int max_overbitrate = 0;
        for (unsigned frame = 0; frame < kProfileFrames; ++frame) {
            const auto packed = MakeNoisePlanes(geometry, frame);
            const auto unequal = PadUnequalChroma(packed, 24, 8, 32);
            const auto before = session::CudaSpatialDispatchCount(*cuda_frontend);
            const auto cpu_out = cpu_session.Encode(packed);
            const auto gpu_out = gpu.Encode(unequal);
            CheckDispatch(*cuda_frontend, before);
            EqualPacket(gpu_out, cpu_out);
            Require(FilmScan3FullCoefficientHashesEqual(gpu_out, cpu_out),
                    "native profile coefficient hashes differ");
            const auto expected_stamp = static_cast<unsigned>(static_cast<int>(quality));
            Require(HeaderQualityStamp(gpu_out.sample) == expected_stamp,
                    "native CUDA packet tag -80 quality stamp mismatch");
            if (frame == 0) distinct_frame0_quant.insert(gpu_out.tables.quant);
            if (gpu_out.state.fs_overbitrate > max_overbitrate)
                max_overbitrate = gpu_out.state.fs_overbitrate;
        }
        if (quality == EncodingQuality::Low || quality == EncodingQuality::Medium ||
            quality == EncodingQuality::High) {
            Require(max_overbitrate > 1,
                    std::string("native profile did not exercise overbitrate>1 on ") +
                        EncodingQualityName(quality));
        }
    }
    Require(distinct_frame0_quant.size() == 6,
            "native CUDA profile matrix did not emit 6 distinct frame-0 quant tables");
    std::cout << "PASS native CUDA 6-profile matrix (Low..FilmScan3) at 1280x720 with overbitrate>1 and unequal chroma strides\n";
}

// Minimal portable AVI container + subprocess helpers for independent FFmpeg rawvideo decode.
void Append(std::vector<std::uint8_t>& out, const void* data, std::size_t size) {
    const auto* bytes = static_cast<const std::uint8_t*>(data);
    out.insert(out.end(), bytes, bytes + size);
}
void AppendU16(std::vector<std::uint8_t>& out, std::uint16_t value) {
    out.push_back(static_cast<std::uint8_t>(value));
    out.push_back(static_cast<std::uint8_t>(value >> 8));
}
void AppendU32(std::vector<std::uint8_t>& out, std::uint32_t value) {
    for (int shift = 0; shift < 32; shift += 8)
        out.push_back(static_cast<std::uint8_t>(value >> shift));
}
void AppendI32(std::vector<std::uint8_t>& out, std::int32_t value) {
    AppendU32(out, static_cast<std::uint32_t>(value));
}
std::vector<std::uint8_t> Chunk(const char* tag, const std::vector<std::uint8_t>& data) {
    std::vector<std::uint8_t> out;
    Append(out, tag, 4);
    AppendU32(out, static_cast<std::uint32_t>(data.size()));
    out.insert(out.end(), data.begin(), data.end());
    if (data.size() & 1u) out.push_back(0);
    return out;
}

std::vector<std::uint8_t> Avi(const std::vector<std::uint8_t>& packet, int width, int height) {
    std::vector<std::uint8_t> avih;
    const std::uint32_t avih_words[] = {
        40000, 0, 0, 0, 1, 0, 1, static_cast<std::uint32_t>(packet.size()),
        static_cast<std::uint32_t>(width), static_cast<std::uint32_t>(height), 0, 0, 0, 0};
    for (std::uint32_t word : avih_words) AppendU32(avih, word);
    std::vector<std::uint8_t> strh;
    Append(strh, "vids", 4);
    Append(strh, "CFHD", 4);
    AppendU32(strh, 0);
    AppendU16(strh, 0);
    AppendU16(strh, 0);
    const std::uint32_t strh_words[] = {
        0, 1, 25, 0, 1, static_cast<std::uint32_t>(packet.size()), 0xffffffffu, 0};
    for (std::uint32_t word : strh_words) AppendU32(strh, word);
    AppendU16(strh, 0);
    AppendU16(strh, 0);
    AppendU16(strh, static_cast<std::uint16_t>(width));
    AppendU16(strh, static_cast<std::uint16_t>(height));
    std::vector<std::uint8_t> strf;
    AppendU32(strf, 40);
    AppendI32(strf, width);
    AppendI32(strf, height);
    AppendU16(strf, 1);
    AppendU16(strf, 24);
    Append(strf, "CFHD", 4);
    AppendU32(strf, static_cast<std::uint32_t>(packet.size()));
    AppendI32(strf, 0);
    AppendI32(strf, 0);
    AppendU32(strf, 0);
    AppendU32(strf, 0);
    std::vector<std::uint8_t> strl_body;
    Append(strl_body, "strl", 4);
    const auto strh_chunk = Chunk("strh", strh);
    const auto strf_chunk = Chunk("strf", strf);
    strl_body.insert(strl_body.end(), strh_chunk.begin(), strh_chunk.end());
    strl_body.insert(strl_body.end(), strf_chunk.begin(), strf_chunk.end());
    std::vector<std::uint8_t> hdrl_body;
    Append(hdrl_body, "hdrl", 4);
    const auto avih_chunk = Chunk("avih", avih);
    const auto strl_chunk = Chunk("LIST", strl_body);
    hdrl_body.insert(hdrl_body.end(), avih_chunk.begin(), avih_chunk.end());
    hdrl_body.insert(hdrl_body.end(), strl_chunk.begin(), strl_chunk.end());
    std::vector<std::uint8_t> movi_body;
    Append(movi_body, "movi", 4);
    const auto frame = Chunk("00dc", packet);
    movi_body.insert(movi_body.end(), frame.begin(), frame.end());
    std::vector<std::uint8_t> riff_body;
    Append(riff_body, "AVI ", 4);
    const auto hdrl = Chunk("LIST", hdrl_body);
    const auto movi = Chunk("LIST", movi_body);
    riff_body.insert(riff_body.end(), hdrl.begin(), hdrl.end());
    riff_body.insert(riff_body.end(), movi.begin(), movi.end());
    return Chunk("RIFF", riff_body);
}

std::string ShellQuote(const std::string& value) {
    std::string quoted = "\"";
    for (const char c : value) {
        if (c == '"') quoted += '\\';
        quoted += c;
    }
    quoted += '"';
    return quoted;
}

int SystemStatusToExitCode(int status) {
#ifdef _WIN32
    return status;
#else
    if (status == -1) return -1;
    if ((status & 0x7f) == 0) return (status >> 8) & 0xff;
    return 128 + (status & 0x7f);
#endif
}

struct ChildOutput {
    int exit_code = -1;
    std::string text;
};

ChildOutput RunTool(const std::vector<std::string>& args, const fs::path& capture_path) {
    std::string command;
    for (const auto& arg : args) {
        if (!command.empty()) command += ' ';
        command += ShellQuote(arg);
    }
    command += " > " + ShellQuote(capture_path.string()) + " 2>&1";
#ifdef _WIN32
    command = "\"" + command + "\"";
#endif
    const int status = std::system(command.c_str());
    ChildOutput out;
    out.exit_code = SystemStatusToExitCode(status);
    std::ifstream stream(capture_path, std::ios::binary);
    if (stream) {
        out.text.assign(std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>());
    }
    return out;
}

struct TempDirGuard {
    fs::path dir;
    TempDirGuard() {
        static std::atomic<unsigned> seq{0};
        const auto base = fs::temp_directory_path();
        for (unsigned attempt = 0; attempt < 128; ++attempt) {
            const auto tick = std::chrono::steady_clock::now().time_since_epoch().count();
            const auto candidate = base / ("hypercine-cuda-native-" + std::to_string(tick) + "-" +
                                           std::to_string(++seq) + "-" + std::to_string(attempt));
            std::error_code ec;
            if (fs::create_directory(candidate, ec)) {
                dir = candidate;
                return;
            }
            if (!ec || ec == std::errc::file_exists) continue;
            throw fs::filesystem_error("cannot create temp directory", candidate, ec);
        }
        throw std::runtime_error("exhausted temp directory creation attempts");
    }
    ~TempDirGuard() {
        if (!dir.empty()) {
            std::error_code ignored;
            fs::remove_all(dir, ignored);
        }
    }
    TempDirGuard(const TempDirGuard&) = delete;
    TempDirGuard& operator=(const TempDirGuard&) = delete;
};

void WriteBytes(const fs::path& path, const std::vector<std::uint8_t>& bytes) {
    std::ofstream stream(path, std::ios::binary);
    stream.write(reinterpret_cast<const char*>(bytes.data()),
                 static_cast<std::streamsize>(bytes.size()));
    stream.close();
    Require(static_cast<bool>(stream), "failed writing temporary AVI artifact");
}

std::vector<std::uint8_t> ReadBytes(const fs::path& path) {
    std::ifstream stream(path, std::ios::binary);
    Require(static_cast<bool>(stream), "failed reading temporary rawvideo artifact");
    return std::vector<std::uint8_t>(std::istreambuf_iterator<char>(stream),
                                     std::istreambuf_iterator<char>());
}

struct PlaneMetrics {
    double psnr_db = 0.0;
    int max_abs_diff = 0;
};

PlaneMetrics CompareRawPlane10Le(const Plane& expected_hypercine,
                                 const std::uint8_t* raw_le_bytes) {
    const std::size_t samples =
        static_cast<std::size_t>(expected_hypercine.width) *
        static_cast<std::size_t>(expected_hypercine.height);
    double sum_sq = 0.0;
    int max_diff = 0;
    std::size_t idx = 0;
    for (int y = 0; y < expected_hypercine.height; ++y) {
        const auto* row = expected_hypercine.pixels.data() +
                          static_cast<std::size_t>(y) * expected_hypercine.stride;
        for (int x = 0; x < expected_hypercine.width; ++x, ++idx) {
            const int decoded = static_cast<int>(raw_le_bytes[2 * idx]) |
                                (static_cast<int>(raw_le_bytes[2 * idx + 1]) << 8);
            // FFmpeg 10-bit yuv422p10le represents [0, 1023]; HyperCine CG709 allows 1024.
            const int ref = std::min<int>(1023, std::max<int>(0, row[x]));
            const int diff = std::abs(decoded - ref);
            if (diff > max_diff) max_diff = diff;
            sum_sq += static_cast<double>(diff) * static_cast<double>(diff);
        }
    }
    const double mse = sum_sq / static_cast<double>(samples);
    const double psnr = mse == 0.0 ? 99.0 : (10.0 * std::log10((1023.0 * 1023.0) / mse));
    return {psnr, max_diff};
}

// C4 Gap 3: Explicit HyperCine {Y, Cr, Cb} vs FFmpeg yuv422p10le {Y, Cb, Cr}
// chroma-order verification, BGRA8 <-> Native equivalence, and negative Cb<->Cr swap control.
void CheckChromaOrderAndFfmpegDecode(bool spawn_external, bool require_ffmpeg,
                                     bool force_negative_swap) {
    const FilmScan3Geometry geometry{1280, 720};
    const std::size_t bgra_stride = static_cast<std::size_t>(geometry.width) * 4u + 64u;
    const auto bgra = MakeSaturatedColorBarsBgra(geometry.width, geometry.height, bgra_stride);
    const auto native_y_cr_cb = ConvertFilmScan3Bgra(
        bgra.data(), bgra.size(), geometry.width, geometry.height, bgra_stride);

    // Pin the exact {Y, Cr, Cb} domain order on saturated Red (bar 5), Blue (bar 6), and Cyan (bar 2).
    // Studio-range CG709 maps Red {0,0,255} -> Cr=959, Cb=409; Blue {255,0,0} -> Cr=471, Cb=959;
    // Cyan {255,255,0} -> Cr=65, Cb=615.
    const int cyan_cx = ((2 * geometry.width) / 8 + 16) / 2;
    const int red_cx = ((5 * geometry.width) / 8 + 16) / 2;
    const int blue_cx = ((6 * geometry.width) / 8 + 16) / 2;
    const auto cyan_cr = native_y_cr_cb[1].pixels[cyan_cx];
    const auto cyan_cb = native_y_cr_cb[2].pixels[cyan_cx];
    const auto red_cr = native_y_cr_cb[1].pixels[red_cx];
    const auto red_cb = native_y_cr_cb[2].pixels[red_cx];
    const auto blue_cr = native_y_cr_cb[1].pixels[blue_cx];
    const auto blue_cb = native_y_cr_cb[2].pixels[blue_cx];
    Require(red_cr == 959 && red_cb == 409,
            "ConvertFilmScan3Bgra Red bar did not place Cr=959 in plane[1] and Cb=409 in plane[2]");
    Require(blue_cb == 959 && blue_cr == 471,
            "ConvertFilmScan3Bgra Blue bar did not place Cr=471 in plane[1] and Cb=959 in plane[2]");
    Require(cyan_cr <= 66 && cyan_cb >= 612,
            "ConvertFilmScan3Bgra Cyan bar did not place low Cr in plane[1] and high Cb in plane[2]");

    auto gpu_native_fe = session::CudaSessionFrontend(geometry);
    auto gpu_bgra_fe = session::CudaSessionFrontend(geometry);
    FilmScan3Encoder gpu_native(geometry, WaveletIsa::Scalar);
    FilmScan3Encoder gpu_bgra(geometry, WaveletIsa::Scalar);
    FilmScan3Encoder cpu_native(geometry, WaveletIsa::Scalar);
    session::FrontendAccess::Use(gpu_native, gpu_native_fe);
    session::FrontendAccess::Use(gpu_bgra, gpu_bgra_fe);

    const auto unequal_native = PadUnequalChroma(native_y_cr_cb, 24, 8, 32);
    const auto before_native = session::CudaSpatialDispatchCount(*gpu_native_fe);
    const auto out_gpu_native = gpu_native.Encode(unequal_native);
    CheckDispatch(*gpu_native_fe, before_native);

    const auto before_bgra = session::CudaSpatialDispatchCount(*gpu_bgra_fe);
    const auto out_gpu_bgra = gpu_bgra.Encode(bgra.data(), bgra.size(), bgra_stride);
    CheckDispatch(*gpu_bgra_fe, before_bgra);

    const auto out_cpu_native = cpu_native.Encode(native_y_cr_cb);
    EqualPacket(out_gpu_native, out_cpu_native);
    EqualPacket(out_gpu_native, out_gpu_bgra);
    Require(FilmScan3FullCoefficientHashesEqual(out_gpu_native, out_cpu_native) &&
                FilmScan3FullCoefficientHashesEqual(out_gpu_native, out_gpu_bgra),
            "CUDA native {Y,Cr,Cb} packet/hashes diverged from CUDA BGRA8 or scalar CPU");

    // In-process negative Cb <-> Cr swap control: feeding {Y, Cb, Cr} into the
    // {Y, Cr, Cb} native-plane entry must swap chroma subband hashes and alter the packet.
    const Planes swapped_input{native_y_cr_cb[0], native_y_cr_cb[2], native_y_cr_cb[1]};
    auto gpu_swapped_fe = session::CudaSessionFrontend(geometry);
    FilmScan3Encoder gpu_swapped(geometry, WaveletIsa::Scalar);
    session::FrontendAccess::Use(gpu_swapped, gpu_swapped_fe);
    const auto out_swapped = gpu_swapped.Encode(swapped_input);
    Require(out_swapped.sample != out_gpu_native.sample,
            "negative Cb<->Cr swap control failed: swapped input emitted identical CFHD packet");
    Require(!FilmScan3FullCoefficientHashesEqual(out_swapped, out_gpu_native),
            "negative Cb<->Cr swap control failed: swapped input emitted identical 30-band hashes");
    for (std::size_t slot = 0; slot < 10; ++slot) {
        Require(out_swapped.coefficient_fnv64[slot] == out_gpu_native.coefficient_fnv64[slot],
                "luma coefficient hashes changed under chroma-only swap");
        Require(out_swapped.coefficient_fnv64[10 + slot] == out_gpu_native.coefficient_fnv64[20 + slot] &&
                    out_swapped.coefficient_fnv64[20 + slot] == out_gpu_native.coefficient_fnv64[10 + slot],
                "chroma coefficient hash slots did not transpose under Cb<->Cr swap");
    }

    if (!spawn_external) {
        std::cout << "FFMPEG_CHROMA_ORDER status=not_run_under_memcheck counted_as_pass=no"
                  << " in_process_cb_cr_swap_negative=FIRED\n";
        return;
    }

    const char* env_ffmpeg = std::getenv("HYPERCINE_FFMPEG_EXECUTABLE");
    const bool env_configured = env_ffmpeg != nullptr && *env_ffmpeg != '\0';
    const std::string ffmpeg_bin = env_configured ? std::string(env_ffmpeg) : std::string("ffmpeg");
    const bool must_decode = env_configured || require_ffmpeg || force_negative_swap;

    TempDirGuard temp;
    const auto probe = RunTool({ffmpeg_bin, "-version"}, temp.dir / "ffmpeg_version.txt");
    if (probe.exit_code != 0) {
        Require(!must_decode, "required FFmpeg executable is unavailable for native chroma-order decode");
        std::cout << "FFMPEG_CHROMA_ORDER status=not_installed counted_as_pass=no"
                  << " in_process_cb_cr_swap_negative=FIRED\n";
        return;
    }

    const auto avi_path = temp.dir / "native_bars.avi";
    const auto yuv_path = temp.dir / "native_bars.yuv";
    WriteBytes(avi_path, Avi(out_gpu_native.sample, geometry.width, geometry.height));
    const auto decode = RunTool(
        {ffmpeg_bin, "-v", "error", "-xerror", "-y", "-i", avi_path.string(),
         "-frames:v", "1", "-c:v", "rawvideo", "-pix_fmt", "yuv422p10le",
         "-f", "rawvideo", yuv_path.string()},
        temp.dir / "ffmpeg_decode.txt");
    Require(decode.exit_code == 0,
            "FFmpeg failed decoding CUDA native-plane CFHD packet:\n" + decode.text);

    const auto raw = ReadBytes(yuv_path);
    const std::size_t y_bytes =
        static_cast<std::size_t>(geometry.width) * static_cast<std::size_t>(geometry.height) * 2u;
    const std::size_t c_bytes = y_bytes / 2u;
    Require(raw.size() == y_bytes + 2u * c_bytes,
            "FFmpeg yuv422p10le byte count mismatch");

    // FFmpeg yuv422p10le planar order is {Y, Cb, Cr}:
    //   plane 0 (offset 0)               -> Y  (matches HyperCine planes[0])
    //   plane 1 (offset y_bytes)         -> Cb (matches HyperCine planes[2])
    //   plane 2 (offset y_bytes+c_bytes) -> Cr (matches HyperCine planes[1])
    const std::uint8_t* ffmpeg_y = raw.data();
    const std::uint8_t* ffmpeg_cb = raw.data() + y_bytes;
    const std::uint8_t* ffmpeg_cr = raw.data() + y_bytes + c_bytes;

    const auto y_metrics = CompareRawPlane10Le(native_y_cr_cb[0], ffmpeg_y);
    const auto cr_metrics = CompareRawPlane10Le(
        native_y_cr_cb[1], force_negative_swap ? ffmpeg_cb : ffmpeg_cr);
    const auto cb_metrics = CompareRawPlane10Le(
        native_y_cr_cb[2], force_negative_swap ? ffmpeg_cr : ffmpeg_cb);

    Require(y_metrics.psnr_db >= 50.0, "FFmpeg decoded Y PSNR fell below 50 dB");
    Require(cr_metrics.psnr_db >= 45.0 && cb_metrics.psnr_db >= 45.0,
            "FFmpeg decoded chroma PSNR failed {Y,Cr,Cb}<->{Y,Cb,Cr} verification (cr_psnr=" +
                std::to_string(cr_metrics.psnr_db) + " cb_psnr=" +
                std::to_string(cb_metrics.psnr_db) + " cr_max_diff=" +
                std::to_string(cr_metrics.max_abs_diff) + " cb_max_diff=" +
                std::to_string(cb_metrics.max_abs_diff) + ")");

    // Built-in negative control: omitting the {Cr,Cb} <-> {Cb,Cr} transpose on
    // saturated Red/Cyan/Blue/Yellow bars produces massive (>500 code, <15 dB) chroma mismatch.
    const auto wrong_cr = CompareRawPlane10Le(native_y_cr_cb[1], ffmpeg_cb);
    const auto wrong_cb = CompareRawPlane10Le(native_y_cr_cb[2], ffmpeg_cr);
    Require(wrong_cr.max_abs_diff >= 500 && wrong_cb.max_abs_diff >= 500 &&
                wrong_cr.psnr_db < 15.0 && wrong_cb.psnr_db < 15.0,
            "FFmpeg negative Cb<->Cr plane-order control did not diverge strongly");

    std::cout << "PASS native CUDA {Y,Cr,Cb} <-> FFmpeg yuv422p10le {Y,Cb,Cr} external decode"
              << " psnr_y=" << y_metrics.psnr_db
              << " psnr_cr=" << cr_metrics.psnr_db
              << " psnr_cb=" << cb_metrics.psnr_db
              << " negative_swapped_max_diff=" << wrong_cr.max_abs_diff << '\n';
}

// C4 Gap 4b: Full-frame 1024-code boundary, 0-code minimum, saturated primary color bars,
// and 0/1024 alternating extreme native-plane stimuli at 1920x1080 and 3840x2160.
void CheckBoundaryAndBarStimuli(bool include_4k) {
    const std::vector<FilmScan3Geometry> geometries =
        include_4k ? std::vector<FilmScan3Geometry>{{1920, 1080}, {3840, 2160}}
                   : std::vector<FilmScan3Geometry>{{1920, 1080}};
    for (const auto geometry : geometries) {
        auto frontend = session::CudaSessionFrontend(geometry);
        const auto scalar_frontend = session::CpuFrontend(geometry, WaveletIsa::Scalar);
        FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
        session::FrontendAccess::Use(gpu, frontend);

        const std::size_t bgra_stride = static_cast<std::size_t>(geometry.width) * 4u + 64u;
        const auto bars_bgra = MakeSaturatedColorBarsBgra(geometry.width, geometry.height, bgra_stride);
        const std::array<Planes, 4> stimuli{{
            MakeUniformPlanes(geometry, 1024, 1024, 1024),
            MakeUniformPlanes(geometry, 0, 0, 0),
            ConvertFilmScan3Bgra(bars_bgra.data(), bars_bgra.size(),
                                 geometry.width, geometry.height, bgra_stride),
            MakeAlternatingExtremePlanes(geometry)
        }};

        for (std::size_t i = 0; i < stimuli.size(); ++i) {
            const auto& packed = stimuli[i];
            const auto unequal = PadUnequalChroma(packed, 24, 8, 32);
            if (geometry.width == 1920 || i == 0 || i == 3) {
                const auto before_audit = session::CudaSpatialDispatchCount(*frontend);
                EqualPyramids(frontend->TransformPlanes(unequal, true),
                              scalar_frontend->TransformPlanes(packed, true));
                CheckDispatch(*frontend, before_audit);
            }
            const auto before = session::CudaSpatialDispatchCount(*frontend);
            const auto actual = gpu.Encode(unequal);
            const auto expected = cpu.Encode(packed);
            CheckDispatch(*frontend, before);
            EqualPacket(actual, expected);
            EqualState(gpu.state(), cpu.state());
            Require(FilmScan3FullCoefficientHashesEqual(actual, expected),
                    "native boundary/color-bar stimulus hashes differ");
        }
        std::cout << "PASS native CUDA 1024-boundary & saturated primary stimuli "
                  << geometry.width << 'x' << geometry.height << '\n';
    }
}

}  // namespace

int main(int argc, char** argv) try {
    bool memcheck = false;
    bool require_ffmpeg = false;
    bool force_negative_swap = false;
    for (int i = 1; i < argc; ++i) {
        const std::string_view arg(argv[i]);
        if (arg == "--no-fault-injection") memcheck = true;
        else if (arg == "--require-ffmpeg") require_ffmpeg = true;
        else if (arg == "--negative-swap-ffmpeg-chroma") force_negative_swap = true;
        else throw std::runtime_error(
            "usage: test_encoder_cuda_native_planes [--no-fault-injection] [--require-ffmpeg] [--negative-swap-ffmpeg-chroma]");
    }
    const auto device = session::ProbeCudaEncoderDevice();
    Require(device.cuda_available && device.cuda_hardware_observed,
            "native FilmScan3 plane test requires real CUDA hardware");
    const FilmScan3Geometry minimum{128, 24};
    std::cout << "Frontend: " << session::CudaSessionFrontend(minimum)->DeviceName() << '\n';
    CheckInputRefusals();
    CheckSessionAdmission(device);
    for (const auto geometry : {minimum,
                                FilmScan3Geometry{256, 256},
                                FilmScan3Geometry{1280, 720},
                                FilmScan3Geometry{1920, 1080},
                                FilmScan3Geometry{2048, 1080},
                                FilmScan3Geometry{3840, 2160}}) {
        CheckSequence(geometry, !memcheck);
    }
    CheckUnequalChromaStrides();
    CheckNativeProfiles(device);
    CheckChromaOrderAndFfmpegDecode(!memcheck, require_ffmpeg, force_negative_swap);
    CheckBoundaryAndBarStimuli(!memcheck);
    return 0;
} catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
}
