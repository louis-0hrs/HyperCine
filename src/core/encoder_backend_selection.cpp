// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "encoder_backend_selection.h"

namespace hypercine { namespace standalone { namespace detail {
namespace {
bool BackendOnlyRefusal(const EncoderCapabilityResult& capability) {
    const auto& flags = capability.reasons;
    // Backend fallback is not permission to repair a format, profile, resource,
    // or reference failure. A different CPU budget is checked again below.
    //
    // The profile flag is repeated here as a second gate even though the primary
    // check below already excludes ProfileNotQualifiedForBackend: if a future
    // revision ever raises another reason above the profile axis, a request with
    // an unproven profile must still not become fallback-eligible merely because
    // that other reason looks backend-only. Note the intended asymmetry: profile
    // admission is judged on the effective backend, so an absent or
    // geometry-unqualified backend may still fall back to an ordinary CPU
    // session, and the CPU matrix then decides the profile.
    return !flags.format_mathematically_invalid && !flags.valid_but_not_implemented &&
           !flags.memory_budget_exceeded && !flags.profile_not_qualified_for_backend &&
           capability.primary != CapabilityReason::ReferenceMissing &&
           (capability.primary == CapabilityReason::BackendNotPresent ||
            capability.primary == CapabilityReason::BackendNotQualifiedForGeometry);
}
BackendSelection RequireSelection(BackendSelection selection) {
    if (!selection) throw BackendSelectionError(selection);
    return selection;
}
}

EncoderCapabilityResult CheckSessionSourceCapability(const EncoderSessionConfig& config,
                                                     const EncoderDevice& device) {
    return config.pixel_format == SourcePixelFormat::Yuv422p10Native
        ? CheckNativePlaneCapability(config, device) : CheckEncoderCapability(config, device);
}

BackendSelection SelectBackend(const EncoderSessionConfig& config, const EncoderDevice& device) {
    return SelectBackend(config, device, BackendFactories{});
}

BackendSelection SelectBackend(const EncoderSessionConfig& config, const EncoderDevice& device,
                               ScalarFrontendFactory factory) {
    auto factories = BackendFactories{};
    factories.scalar = factory;
    return SelectBackend(config, device, factories);
}

BackendSelection SelectBackend(const EncoderSessionConfig& config, const EncoderDevice& device,
                               const BackendFactories& factories) {
    BackendSelection result;
    result.requested = CheckSessionSourceCapability(config, device);
    result.effective = result.requested;
    if (!result.effective.allocation_permitted && config.allow_cpu_scalar_fallback &&
        config.backend != SessionBackend::CpuScalar && BackendOnlyRefusal(result.requested)) {
        auto scalar = config;
        scalar.backend = SessionBackend::CpuScalar;
        scalar.allow_cpu_scalar_fallback = false;
        result.effective = CheckSessionSourceCapability(scalar, device);
        result.fallback = result.requested.primary == CapabilityReason::BackendNotPresent
            ? ScalarFallbackReason::BackendNotPresent : ScalarFallbackReason::BackendNotQualified;
    }
    if (!result.effective.allocation_permitted) return result;
    // The capability query may already have selected the explicitly permitted
    // scalar fallback for an absent backend. Keep that origin observable.
    if (result.requested.fell_back_to_cpu_scalar)
        result.fallback = ScalarFallbackReason::BackendNotPresent;
    // Do not acquire a new product backend implicitly when a future capability
    // revision changes. It needs its own reviewed factory/qualification wiring.
    if (result.effective.effective_backend != SessionBackend::CpuScalar &&
        result.effective.effective_backend != SessionBackend::Metal &&
        result.effective.effective_backend != SessionBackend::Cuda) {
        result.effective.allocation_permitted = false;
        result.effective.primary = CapabilityReason::ValidButNotImplemented;
        result.effective.reasons.valid_but_not_implemented = true;
        result.effective.detail = "backend has no reviewed session factory";
        return result;
    }
    const FilmScan3Geometry geometry{static_cast<int>(config.width), static_cast<int>(config.height),
                                    static_cast<std::size_t>(config.max_sample_bytes)};
    try {
        // Explicit scalar policy is session-bound; never Auto/process-global.
        const auto backend = result.effective.effective_backend;
        const bool metal = backend == SessionBackend::Metal;
        const bool cuda = backend == SessionBackend::Cuda;
        if (metal || cuda) {
            const auto factory = metal ? factories.metal : factories.cuda;
            if (factory) result.frontend = factory(geometry);
        } else if (factories.scalar) {
            result.frontend = factories.scalar(geometry, WaveletIsa::Scalar);
        }
#ifdef HYPERCINE_CUDA_AVAILABLE
        // A probe can predate a device switch. Treat a mismatched CUDA
        // binding like any other failed initialization, without fallback.
        if (cuda && result.frontend && !CudaSessionMatchesProbe(*result.frontend, device))
            result.frontend.reset();
#endif
        // GPU backends are not a CPU ISA: only the scalar session pins Scalar and
        // only Metal claims Auto. Anything else would let one GPU frontend pass
        // for another or for the scalar reference.
        const auto expected_backend = metal ? FrontendBackend::Metal
            : (cuda ? FrontendBackend::Cuda : FrontendBackend::Cpu);
        const auto expected_isa = metal || cuda ? WaveletIsa::Auto : WaveletIsa::Scalar;
        if (!result.frontend || result.frontend->Geometry().width != geometry.width ||
            result.frontend->Geometry().height != geometry.height ||
            result.frontend->Geometry().sample_capacity_bytes != geometry.sample_capacity_bytes ||
            result.frontend->Backend() != expected_backend ||
            result.frontend->Isa() != expected_isa) {
            result.frontend.reset();
            result.status = BackendSelectionStatus::InitializationFailed;
            return result;
        }
    } catch (const std::runtime_error&) {
        // Availability/initialization failures are typed; bad_alloc and logic
        // errors propagate rather than being hidden as an unavailable backend.
        result.status = BackendSelectionStatus::InitializationFailed;
        return result;
    }
    result.status = BackendSelectionStatus::Selected;
    return result;
}

BackendSelectionError::BackendSelectionError(const BackendSelection& result)
    : std::runtime_error(result.status == BackendSelectionStatus::InitializationFailed
          ? "encoder backend initialization failed" : result.effective.detail),
      status_(result.status), reason_(result.effective.primary), capability_(result.effective) {}

EncoderSession::EncoderSession(const EncoderSessionConfig& config, const EncoderDevice& device)
    : config_(config), selection_(RequireSelection(SelectBackend(config_, device))) {
    // S3: the already-admitted caller ceiling must reach the Metal workspace
    // precheck before the first frame, not only the capability gate. Only the
    // effective Metal backend is touched; no capability or fallback policy change.
    if (selection_.effective.effective_backend == SessionBackend::Metal)
        SetMetalWorkspaceBudget(*selection_.frontend, config_.gpu_memory_budget_bytes);
    FrontendAccess::Use(encoder_, selection_.frontend);
    // The profile travels through the one existing writer entry point, and only
    // after capability permission admitted this profile for the selected
    // backend. Setting it before the frontend existed would let a refused
    // session still hold a profile the contract never authorized.
    encoder_.SetSessionQuality(config_.quality);
    encoder_.SetCoefficientHashing(config_.diagnostic == DiagnosticMode::CoefficientFnv64);
}

EncoderSession::EncoderSession(EncoderSession&& other) noexcept
    : config_(other.config_), selection_(std::move(other.selection_)),
      encoder_(std::move(other.encoder_)) {
    other.config_ = EncoderSessionConfig{};
    other.selection_ = BackendSelection{};
}

EncoderSession& EncoderSession::operator=(EncoderSession&& other) noexcept {
    if (this == &other) return *this;
    config_ = other.config_;
    selection_ = std::move(other.selection_);
    encoder_ = std::move(other.encoder_);
    other.config_ = EncoderSessionConfig{};
    other.selection_ = BackendSelection{};
    return *this;
}

FilmScan3Frame EncoderSession::Encode(const uint8_t* data, std::size_t bytes, std::size_t stride) {
    if (!active()) throw std::logic_error("moved-from encoder session is inactive");
    if (config_.pixel_format != SourcePixelFormat::Bgra8)
        throw std::invalid_argument("BGRA input does not match the session source domain");
    if (config_.input_stride_bytes != 0 &&
        (stride != config_.input_stride_bytes || bytes < config_.input_bytes))
        throw std::invalid_argument("input does not match the session storage contract");
    // Still validate the actual pointer, extent and alignment on every frame;
    // a successful preallocation query is not proof of caller-owned storage.
    ValidateFilmScan3Input(data, bytes, geometry().width, geometry().height, stride);
    return encoder_.Encode(data, bytes, stride);
}

FilmScan3Frame EncoderSession::Encode(const Planes& planes) {
    if (!active()) throw std::logic_error("moved-from encoder session is inactive");
    if (config_.pixel_format != SourcePixelFormat::Yuv422p10Native)
        throw std::invalid_argument("native planes do not match the session source domain");
    if (planes[1].stride != planes[2].stride)
        throw std::invalid_argument("native chroma strides do not match the session storage contract");
    if (config_.native_planes.luma_stride_samples != 0 &&
        (planes[0].stride != config_.native_planes.luma_stride_samples ||
         planes[1].stride != config_.native_planes.chroma_stride_samples))
        throw std::invalid_argument("native planes do not match the session storage contract");

    // Shape-only admission does not bind caller-owned storage. Check the real
    // strides on every frame so extra padding cannot bypass the caller's memory
    // ceiling. The selected native backend is already CPU scalar; use that
    // effective identity without re-probing hardware or retrying a GPU factory.
    auto bound = config_;
    bound.backend = selection_.effective.effective_backend;
    bound.allow_cpu_scalar_fallback = false;
    bound.native_planes = {planes[0].stride, planes[1].stride};
    BackendSelection actual;
    actual.requested = CheckNativePlaneCapability(bound, EncoderDevice{});
    actual.effective = actual.requested;
    if (!actual.effective.allocation_permitted) throw BackendSelectionError(actual);
    // The CPU pyramid copies whole vectors, including any inactive tail. The
    // capability ceiling charges stride*height, so accepting a larger vector
    // would allocate bytes that were never admitted. Exact storage also makes
    // truncated planes fail here before any sample is read.
    for (const auto& plane : planes) {
        const auto extent = static_cast<std::size_t>(plane.stride) *
                            static_cast<std::size_t>(geometry().height);
        if (plane.pixels.size() != extent)
            throw std::invalid_argument("native plane storage must equal stride times session height");
    }

    // The existing planes entry checks geometry, allocation extent, alignment
    // and every active sample before TransformPlanes and the one shared writer.
    // Rejections therefore preserve both caller planes and encoder state.
    return encoder_.Encode(planes);
}

}}}
