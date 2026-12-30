// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "encoder_session_config.h"
#include "filmscan3_backend.h"

namespace hypercine { namespace standalone { namespace detail {

// Internal only: public constructors retain their existing compatibility policy.
// Presence is not qualification. Only the admitted effective backend may
// reach its matching factory after complete capability validation.
enum class BackendSelectionStatus { Selected, CapabilityRefused, InitializationFailed };
enum class ScalarFallbackReason { None, BackendNotPresent, BackendNotQualified };
struct BackendSelection {
    BackendSelectionStatus status = BackendSelectionStatus::CapabilityRefused;
    ScalarFallbackReason fallback = ScalarFallbackReason::None;
    EncoderCapabilityResult requested{};
    EncoderCapabilityResult effective{};
    std::shared_ptr<Frontend> frontend;
    explicit operator bool() const noexcept {
        return status == BackendSelectionStatus::Selected && frontend != nullptr;
    }
};

// Per-call injection only, never global mutable dispatch. Invoked only AFTER
// capability permission. Production uses the existing shared CPU frontend.
using ScalarFrontendFactory = std::shared_ptr<Frontend>(*)(FilmScan3Geometry, WaveletIsa);
using MetalSessionFactory = std::shared_ptr<Frontend>(*)(FilmScan3Geometry);
// Same shape as the Metal seam: geometry only, no test mode. A production or
// test CUDA injection cannot reach a fault-injection mode through this table.
using CudaSessionFactory = std::shared_ptr<Frontend>(*)(FilmScan3Geometry);
struct BackendFactories {
    ScalarFrontendFactory scalar = [](FilmScan3Geometry geometry, WaveletIsa isa) {
        return CpuFrontend(geometry, isa, Cg709Isa::Scalar);
    };
    MetalSessionFactory metal = MetalFrontend;
    CudaSessionFactory cuda = CudaSessionFrontend;
};
// Hardware/build facts only; never allocates frame-sized storage.
EncoderDevice ProbeMetalEncoderDevice();
// Real runtime probe. Presence, device name and total device memory are read
// from the driver; nothing is allocated and no kernel is launched. A build
// without CUDA reports the backend absent rather than pretending it is ready.
EncoderDevice ProbeCudaEncoderDevice();
#ifdef HYPERCINE_CUDA_AVAILABLE
// Compare the actual frontend to the facts used for memory preflight.
bool CudaSessionMatchesProbe(const Frontend&, const EncoderDevice&) noexcept;
#endif
BackendSelection SelectBackend(const EncoderSessionConfig&, const EncoderDevice&);
BackendSelection SelectBackend(const EncoderSessionConfig&, const EncoderDevice&, const BackendFactories&);
BackendSelection SelectBackend(const EncoderSessionConfig&, const EncoderDevice&, ScalarFrontendFactory);

// Format-aware capability preflight for internal admission boundaries. It
// dispatches on the declared source format: native YUV422p10 planes are answered
// by CheckNativePlaneCapability, everything else by the interleaved BGRA entry.
// A boundary must not answer a planes request through the BGRA gate (or the
// reverse) merely because both queries share one signature; that mistake is a
// silent domain substitution, not a stricter refusal. Never allocates, never
// probes hardware and never selects or constructs a frontend.
EncoderCapabilityResult CheckSessionSourceCapability(const EncoderSessionConfig&,
                                                     const EncoderDevice&);

class BackendSelectionError final : public std::runtime_error {
public:
    explicit BackendSelectionError(const BackendSelection& result);
    BackendSelectionStatus status() const noexcept { return status_; }
    CapabilityReason reason() const noexcept { return reason_; }
    const EncoderCapabilityResult& capability() const noexcept { return capability_; }
private:
    BackendSelectionStatus status_;
    CapabilityReason reason_;
    EncoderCapabilityResult capability_;
};

// Internal entry point that actually consumes permission before constructing a
// frontend. Owns a config snapshot and the existing FilmScan3Encoder, not another
// writer. The immutable source format selects the BGRA or native-planes gate;
// bound storage and diagnostics are applied for every matching Encode call.
class EncoderSession final {
public:
    EncoderSession(const EncoderSessionConfig&, const EncoderDevice&);
    EncoderSession(const EncoderSession&) = delete;
    EncoderSession& operator=(const EncoderSession&) = delete;
    EncoderSession(EncoderSession&&) noexcept;
    EncoderSession& operator=(EncoderSession&&) noexcept;
    // Same single-owner/concurrency contract as FilmScan3Encoder. After a move,
    // the source is inactive with a default config and empty selection; its
    // geometry/ISA remain queryable, but Encode refuses and Reset cannot
    // reactivate it. Only move assignment can install another session.
    bool active() const noexcept { return encoder_.active(); }
    FilmScan3Frame Encode(const uint8_t*, std::size_t bytes, std::size_t stride);
    // Native Y, Cr, Cb storage only, admitted through CheckNativePlaneCapability.
    // The source domain cannot change during a session. Actual strides are
    // checked against both the optional binding and the memory ceiling; vectors
    // must contain exactly stride*height samples, with equal chroma strides.
    // These checks precede sample consumption and any encoder state change.
    FilmScan3Frame Encode(const Planes&);
    void Reset() noexcept { encoder_.Reset(); }
    const BackendSelection& selection() const noexcept { return selection_; }
    const EncoderSessionConfig& config() const noexcept { return config_; }
    FilmScan3Geometry geometry() const noexcept { return encoder_.geometry(); }
    WaveletIsa wavelet_isa() const noexcept { return encoder_.wavelet_isa(); }
private:
    // Externally immutable snapshots. They change only when ownership moves;
    // const members would copy selection_.frontend and leave the source claiming
    // a selected backend after its actual encoder has moved elsewhere.
    EncoderSessionConfig config_;
    BackendSelection selection_;
    FilmScan3Encoder encoder_;
};

}}}
