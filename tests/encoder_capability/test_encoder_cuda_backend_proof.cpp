// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34 slice S5: one real native CUDA backend proof, fail-closed.
//
// This is a GPU-required gate in the SDK-free standalone CUDA build. It binds
// the existing ProbeCudaEncoderDevice/SelectBackend/EncoderSession path to the
// actual device and driver on this host and records:
//   - device name, compute capability, memory, PCI identity, driver/runtime
//     version and multiprocessor count from the runtime;
//   - all six qualified geometries through real SelectBackend/factory
//     construction, with 3840x2160 as the maximum qualified geometry;
//   - refusal of unqualified 4096x2024 and over-budget 4096x4096;
//   - required-GPU abort without silent CPU fallback when no usable CUDA
//     session is bound;
//   - explicit opt-in CPU fallback with its recorded reason, and no fallback
//     for a profile that is not qualified on CUDA;
//   - one real CUDA frame at 128x24 and at the maximum 3840x2160 geometry,
//     comparing the complete packet, tables, state and coefficient hashes
//     against an independent explicit-scalar session.
//
// A host with the toolkit but no usable GPU fails (no skip exit). This is a
// native backend-admission proof only: not a product qualification, not an
// original-SDK reference comparison and not a VC-5/SMPTE conformance claim.
#include "../../src/core/encoder_backend_selection.h"
#include "../../src/cuda/filmscan3_cuda_stats.h"
#include "hypercine/wavelet.h"

#include <cuda_runtime.h>

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

using namespace hypercine;
using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;

namespace {
void Require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
}

std::string ShapeName(int width, int height) {
    return std::to_string(width) + "x" + std::to_string(height);
}

EncoderSessionConfig Config(int width, int height) {
    EncoderSessionConfig config;
    config.width = width;
    config.height = height;
    config.backend = SessionBackend::Cuda;
    config.input_stride_bytes = static_cast<std::uint64_t>(width) * 4u + 64u;
    config.input_bytes = config.input_stride_bytes * static_cast<std::uint64_t>(height);
    config.max_sample_bytes = 8u * static_cast<std::uint64_t>(width) *
                              static_cast<std::uint64_t>(height) + 16384u;
    config.diagnostic = DiagnosticMode::CoefficientFnv64;
    return config;
}

void Fill(AlignedVector<std::uint8_t>& input, const EncoderSessionConfig& config, unsigned frame) {
    for (int y = 0; y < config.height; ++y) {
        auto* row = input.data() + static_cast<std::size_t>(y) *
                                    static_cast<std::size_t>(config.input_stride_bytes);
        for (int x = 0; x < config.width; ++x) {
            auto* pixel = row + 4u * static_cast<std::size_t>(x);
            pixel[0] = static_cast<std::uint8_t>(x + frame * 17u);
            pixel[1] = static_cast<std::uint8_t>(y + frame * 31u);
            pixel[2] = static_cast<std::uint8_t>((x ^ y) + frame * 7);
            pixel[3] = 255;
        }
    }
}

void EqualFrame(const FilmScan3Frame& actual, const FilmScan3Frame& expected,
                const std::string& label) {
    Require(!actual.sample.empty() && actual.sample == expected.sample,
            label + ": complete packet differs from scalar");
    Require(actual.tables.quant == expected.tables.quant &&
            actual.tables.scale == expected.tables.scale,
            label + ": quant/scale tables differ from scalar");
    Require(actual.state.frame_index == expected.state.frame_index &&
            actual.state.fs_rate_limiter == expected.state.fs_rate_limiter &&
            actual.state.previous_sample_bytes == expected.state.previous_sample_bytes,
            label + ": frame/rate state differs from scalar");
    Require(FilmScan3FullCoefficientHashesEqual(actual, expected),
            label + ": 30 coefficient hashes differ from scalar");
}

void DeviceIdentity(const EncoderDevice& probe) {
    Require(probe.cuda_available && probe.cuda_hardware_observed &&
            probe.cuda_total_global_memory_bytes != 0,
            "real probed CUDA device facts unavailable");
    Require(HyperCine_IsCUDAAvailable(), "runtime reported no CUDA device");
    HyperCineCUDADeviceInfo info{};
    Require(HyperCine_GetCUDADeviceInfo(&info) == HYPERCINE_STATUS_SUCCESS,
            "HyperCine_GetCUDADeviceInfo failed");
    cudaDeviceProp properties{};
    Require(cudaGetDeviceProperties(&properties, 0) == cudaSuccess,
            "cudaGetDeviceProperties failed");
    int driver = 0, runtime = 0;
    Require(cudaDriverGetVersion(&driver) == cudaSuccess &&
            cudaRuntimeGetVersion(&runtime) == cudaSuccess,
            "CUDA driver/runtime version query failed");
    Require(info.device_name[0] != '\0', "device name is empty");
    Require(info.major == properties.major && info.minor == properties.minor &&
            info.multiprocessor_count == properties.multiProcessorCount &&
            info.total_global_mem == properties.totalGlobalMem,
            "device info disagrees with cudaGetDeviceProperties");
    Require(info.total_global_mem == probe.cuda_total_global_memory_bytes,
            "probe memory disagrees with device info");
    Require(info.cuda_driver_version == driver && info.cuda_runtime_version == runtime,
            "device info disagrees with CUDA driver/runtime versions");
    Require(info.cuda_driver_version > 0 && info.cuda_runtime_version > 0,
            "driver/runtime version is zero");
    std::cout << "CUDA_IDENTITY device=" << info.device_name
              << " compute=" << info.major << '.' << info.minor
              << " multiprocessors=" << info.multiprocessor_count
              << " memory_bytes=" << info.total_global_mem
              << " driver_version=" << info.cuda_driver_version
              << " runtime_version=" << info.cuda_runtime_version
              << " pci_domain=" << properties.pciDomainID
              << " pci_bus=" << properties.pciBusID
              << " pci_device=" << properties.pciDeviceID << '\n';
}

void ExpectGeometryRefused(const EncoderDevice& device, int width, int height,
                           CapabilityReason expected) {
    const auto config = Config(width, height);
    const auto capability = CheckEncoderCapability(config, device);
    Require(capability.primary == expected && !capability.allocation_permitted &&
            !capability.evidence_record && capability.effective_backend == SessionBackend::Cuda &&
            !capability.fell_back_to_cpu_scalar,
            ShapeName(width, height) + ": capability refusal changed");
    const auto selection = SelectBackend(config, device);
    Require(selection.status == BackendSelectionStatus::CapabilityRefused &&
            !selection && !selection.frontend &&
            selection.fallback == ScalarFallbackReason::None &&
            selection.effective.effective_backend == SessionBackend::Cuda &&
            selection.effective.primary == expected,
            ShapeName(width, height) + ": selection was not refused cleanly");
    bool threw = false;
    try {
        EncoderSession session(config, device);
    } catch (const BackendSelectionError& error) {
        threw = error.status() == BackendSelectionStatus::CapabilityRefused &&
                error.reason() == expected &&
                error.capability().effective_backend == SessionBackend::Cuda;
    }
    Require(threw, ShapeName(width, height) + ": EncoderSession did not throw typed refusal");
    std::cout << "CUDA_GEOMETRY_REFUSED geometry=" << ShapeName(width, height)
              << " primary=" << CapabilityReasonName(expected)
              << " fallback=none frontend=none\n";
}

void QualifiedGeometries(const EncoderDevice& device) {
    const struct { int width, height; } qualified[] = {
        {128, 24}, {256, 256}, {1280, 720}, {1920, 1080}, {2048, 1080}, {3840, 2160}
    };
    int admitted = 0;
    int max_width = 0, max_height = 0;
    for (const auto& shape : qualified) {
        const auto config = Config(shape.width, shape.height);
        const auto capability = CheckEncoderCapability(config, device);
        Require(capability.primary == CapabilityReason::ExperimentallySupported &&
                capability.allocation_permitted &&
                capability.effective_backend == SessionBackend::Cuda &&
                capability.requested_backend_present && !capability.fell_back_to_cpu_scalar &&
                capability.profile_admitted && capability.evidence_record,
                ShapeName(shape.width, shape.height) + ": qualified CUDA geometry was not admitted");
        const auto selection = SelectBackend(config, device);
        Require(selection.status == BackendSelectionStatus::Selected && selection &&
                selection.frontend && selection.fallback == ScalarFallbackReason::None &&
                selection.effective.effective_backend == SessionBackend::Cuda &&
                selection.effective.primary == CapabilityReason::ExperimentallySupported &&
                selection.frontend->Backend() == FrontendBackend::Cuda &&
                selection.frontend->Isa() == WaveletIsa::Auto &&
                selection.frontend->Geometry().width == shape.width &&
                selection.frontend->Geometry().height == shape.height &&
                selection.frontend->Geometry().sample_capacity_bytes == config.max_sample_bytes,
                ShapeName(shape.width, shape.height) + ": qualified CUDA selection failed");
        ++admitted;
        if (static_cast<std::int64_t>(shape.width) * shape.height >
            static_cast<std::int64_t>(max_width) * max_height) {
            max_width = shape.width;
            max_height = shape.height;
        }
    }
    Require(admitted == 6, "qualified CUDA geometry count changed");
    Require(max_width == 3840 && max_height == 2160,
            "maximum qualified CUDA geometry changed");
    std::cout << "CUDA_MAX_GEOMETRY qualified=" << admitted
              << " geometry=" << ShapeName(max_width, max_height) << '\n';
    ExpectGeometryRefused(device, 4096, 2024, CapabilityReason::BackendNotQualifiedForGeometry);
    ExpectGeometryRefused(device, 4096, 4096, CapabilityReason::MemoryBudgetExceeded);
}

void ExpectRequiredGpuRefused(const EncoderDevice& device, CapabilityReason expected,
                              const char* label, bool observed_detail) {
    const auto config = Config(128, 24);
    const auto capability = CheckEncoderCapability(config, device);
    Require(capability.primary == expected && !capability.allocation_permitted &&
            !capability.fell_back_to_cpu_scalar &&
            capability.effective_backend == SessionBackend::Cuda &&
            !capability.requested_backend_present,
            std::string(label) + ": required CUDA request was not refused");
    if (observed_detail) {
        Require(std::string(capability.detail).find("observed") != std::string::npos,
                std::string(label) + ": refusal detail lost the observed-hardware boundary");
    }
    const auto selection = SelectBackend(config, device);
    Require(selection.status == BackendSelectionStatus::CapabilityRefused &&
            !selection && !selection.frontend &&
            selection.fallback == ScalarFallbackReason::None &&
            selection.requested.primary == expected &&
            selection.effective.primary == expected &&
            selection.effective.effective_backend == SessionBackend::Cuda,
            std::string(label) + ": required-GPU selection was not refused cleanly");
    bool threw = false;
    try {
        EncoderSession session(config, device);
    } catch (const BackendSelectionError& error) {
        threw = error.status() == BackendSelectionStatus::CapabilityRefused &&
                error.reason() == expected &&
                error.capability().effective_backend == SessionBackend::Cuda;
    }
    Require(threw, std::string(label) + ": EncoderSession did not throw typed refusal");
    std::cout << "CUDA_REQUIRED_GPU_ABORT case=" << label
              << " primary=" << CapabilityReasonName(expected)
              << " fallback=none frontend=none\n";
}

void RequiredGpuFailClosed(const EncoderDevice& probed) {
    EncoderDevice absent;
    ExpectRequiredGpuRefused(absent, CapabilityReason::BackendNotPresent, "absent", false);
    EncoderDevice observed_only;
    observed_only.cuda_hardware_observed = true;
    ExpectRequiredGpuRefused(observed_only, CapabilityReason::BackendNotPresent,
                             "observed_only", true);
    EncoderDevice probe_without_availability = probed;
    probe_without_availability.cuda_available = false;
    ExpectRequiredGpuRefused(probe_without_availability, CapabilityReason::BackendNotPresent,
                             "probed_but_unavailable", true);
}

void OptInFallback(const EncoderDevice& probed) {
    const EncoderDevice absent;
    const auto required = Config(128, 24);
    const auto refused = SelectBackend(required, absent);
    Require(refused.status == BackendSelectionStatus::CapabilityRefused && !refused &&
            !refused.frontend && refused.effective.primary == CapabilityReason::BackendNotPresent &&
            refused.fallback == ScalarFallbackReason::None,
            "required-GPU session silently fell back without opt-in");

    auto fallback = required;
    fallback.allow_cpu_scalar_fallback = true;
    const auto capability = CheckEncoderCapability(fallback, absent);
    Require(capability.primary == CapabilityReason::ExperimentallySupported &&
            capability.allocation_permitted && capability.fell_back_to_cpu_scalar &&
            capability.effective_backend == SessionBackend::CpuScalar &&
            !capability.requested_backend_present,
            "explicit opt-in fallback did not resolve to CPU scalar");
    const auto selection = SelectBackend(fallback, absent);
    Require(selection.status == BackendSelectionStatus::Selected && selection &&
            selection.frontend && selection.effective.effective_backend == SessionBackend::CpuScalar &&
            selection.effective.primary == CapabilityReason::ExperimentallySupported &&
            selection.requested.primary == CapabilityReason::ExperimentallySupported &&
            selection.requested.fell_back_to_cpu_scalar &&
            selection.requested.effective_backend == SessionBackend::CpuScalar &&
            selection.fallback == ScalarFallbackReason::BackendNotPresent &&
            selection.frontend->Backend() == FrontendBackend::Cpu &&
            selection.frontend->Isa() == WaveletIsa::Scalar,
            "explicit opt-in fallback lost its recorded reason or CPU identity");
    EncoderSession session(fallback, absent);
    FilmScan3Encoder scalar({128, 24, static_cast<std::size_t>(fallback.max_sample_bytes)},
                            WaveletIsa::Scalar);
    AlignedVector<std::uint8_t> input(static_cast<std::size_t>(fallback.input_bytes), 0xa5);
    Fill(input, fallback, 0);
    const auto actual = session.Encode(input.data(), input.size(), fallback.input_stride_bytes);
    const auto expected = scalar.Encode(input.data(), input.size(), fallback.input_stride_bytes);
    EqualFrame(actual, expected, "opt-in CPU fallback");
    std::cout << "CUDA_FALLBACK_OPT_IN reason=BackendNotPresent effective=cpu"
              << " packet_equal=yes required_without_opt_in=CapabilityRefused\n";

    auto unqualified = Config(4096, 2024);
    unqualified.allow_cpu_scalar_fallback = true;
    const auto unqualified_capability = CheckEncoderCapability(unqualified, probed);
    Require(unqualified_capability.primary == CapabilityReason::BackendNotQualifiedForGeometry &&
            !unqualified_capability.allocation_permitted &&
            !unqualified_capability.fell_back_to_cpu_scalar,
            "present-GPU unqualified geometry was admitted or fell back");
    const auto unqualified_selection = SelectBackend(unqualified, probed);
    Require(unqualified_selection.status == BackendSelectionStatus::CapabilityRefused &&
            !unqualified_selection && !unqualified_selection.frontend &&
            unqualified_selection.effective.primary ==
                CapabilityReason::BackendNotQualifiedForGeometry &&
            unqualified_selection.fallback == ScalarFallbackReason::BackendNotQualified,
            "present-GPU unqualified geometry lost its recorded fallback refusal");
    std::cout << "CUDA_FALLBACK_REFUSED reason=BackendNotQualifiedForGeometry"
              << " fallback_recorded=BackendNotQualified frontend=none\n";

    const EncodingQuality non_filmscan3[] = {
        EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
        EncodingQuality::FilmScan1, EncodingQuality::FilmScan2
    };
    for (const auto quality : non_filmscan3) {
        auto config = Config(128, 24);
        config.quality = quality;
        config.allow_cpu_scalar_fallback = true;
        const auto profile_capability = CheckEncoderCapability(config, probed);
        Require(profile_capability.primary == CapabilityReason::ProfileNotQualifiedForBackend &&
                !profile_capability.allocation_permitted &&
                profile_capability.effective_backend == SessionBackend::Cuda &&
                !profile_capability.fell_back_to_cpu_scalar &&
                !profile_capability.profile_admitted,
                "present CUDA admitted or fell back for a non-FilmScan3 profile");
        const auto profile_selection = SelectBackend(config, probed);
        Require(profile_selection.status == BackendSelectionStatus::CapabilityRefused &&
                !profile_selection && !profile_selection.frontend &&
                profile_selection.effective.effective_backend == SessionBackend::Cuda &&
                profile_selection.fallback == ScalarFallbackReason::None,
                "present CUDA profile refusal became a CPU fallback");
        bool threw = false;
        try {
            EncoderSession session(config, probed);
        } catch (const BackendSelectionError& error) {
            threw = error.status() == BackendSelectionStatus::CapabilityRefused &&
                    error.reason() == CapabilityReason::ProfileNotQualifiedForBackend;
        }
        Require(threw, "present CUDA profile refusal did not throw typed error");
        auto cpu_control = config;
        cpu_control.backend = SessionBackend::CpuScalar;
        cpu_control.allow_cpu_scalar_fallback = false;
        const auto cpu_capability = CheckEncoderCapability(cpu_control, probed);
        Require(cpu_capability.primary == CapabilityReason::ExperimentallySupported &&
                cpu_capability.allocation_permitted && cpu_capability.profile_admitted,
                "CPU profile control was refused");
    }
    std::cout << "CUDA_PROFILE_NO_FALLBACK profiles=5 primary=ProfileNotQualifiedForBackend"
              << " fallback=none cpu_control=admitted\n";
}

void RealDispatch(const EncoderDevice& device) {
    const struct { int width, height; } shapes[] = {{128, 24}, {3840, 2160}};
    for (const auto& shape : shapes) {
        const auto config = Config(shape.width, shape.height);
        EncoderSession session(config, device);
        Require(session.selection().effective.effective_backend == SessionBackend::Cuda &&
                session.selection().fallback == ScalarFallbackReason::None &&
                session.selection().frontend &&
                session.selection().frontend->Backend() == FrontendBackend::Cuda &&
                session.selection().frontend->Isa() == WaveletIsa::Auto,
                ShapeName(shape.width, shape.height) + ": required CUDA session did not select CUDA");
        FilmScan3Encoder scalar({shape.width, shape.height,
                                 static_cast<std::size_t>(config.max_sample_bytes)},
                                WaveletIsa::Scalar);
        AlignedVector<std::uint8_t> input(static_cast<std::size_t>(config.input_bytes), 0xa5);
        Fill(input, config, 0);
        const auto before = CudaSpatialDispatchCount(*session.selection().frontend);
        const auto actual = session.Encode(input.data(), input.size(),
                                           static_cast<std::size_t>(config.input_stride_bytes));
        const auto after = CudaSpatialDispatchCount(*session.selection().frontend);
        const auto expected = scalar.Encode(input.data(), input.size(),
                                            static_cast<std::size_t>(config.input_stride_bytes));
        Require(after > before && after - before == 6u,
                ShapeName(shape.width, shape.height) + ": unexpected CUDA spatial launch count");
        EqualFrame(actual, expected, ShapeName(shape.width, shape.height) + " CUDA dispatch");
        std::cout << "CUDA_DISPATCH geometry=" << ShapeName(shape.width, shape.height)
                  << " spatial_launches=" << (after - before)
                  << " packet_bytes=" << actual.sample.size()
                  << " cpu_packet_equal=yes tables_state_hash30_equal=yes\n";
    }
}
}  // namespace

int main() try {
    const auto device = ProbeCudaEncoderDevice();
    DeviceIdentity(device);
    QualifiedGeometries(device);
    RequiredGpuFailClosed(device);
    OptInFallback(device);
    RealDispatch(device);
    std::cout << "PASS CUDA backend proof: real device/driver identity, max 3840x2160,"
              << " required-GPU abort, opt-in fallback reason, real dispatch\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
}
