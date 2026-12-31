// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "hypercine/filmscan3.h"
#include "filmscan3_memory.h"
#include "../cpu/quantize.h"
#include <cstdint>
#include <memory>
#include <string>
#include <stdexcept>
#include <utility>
namespace hypercine { namespace standalone { namespace detail {
struct FrontendFrame {
    // Tiny valid placeholders avoid changing the portable Plane allocation API.
    Planes color{Plane(1,1),Plane(1,1),Plane(1,1)};
    using Channel = std::array<WaveletLevel,3>;
    static WaveletLevel EmptyLevel() { return {{Plane(1,1),Plane(1,1),Plane(1,1),Plane(1,1)}}; }
    static Channel EmptyChannel() { return {EmptyLevel(),EmptyLevel(),EmptyLevel()}; }
    std::array<Channel,3> levels{EmptyChannel(),EmptyChannel(),EmptyChannel()};
};
struct HostTiming {
    double quant_ms=0, coefficient_hash_ms=0, entropy_ms=0, framing_ms=0;
};
// Internal stage boundary. Implementations throw before returning incomplete data.
enum class FrontendBackend { Unknown, Cpu, Metal, Cuda };
struct Frontend {
    virtual ~Frontend() = default;
    // Internal identity is checked by session selection, independently of ISA.
    virtual FrontendBackend Backend() const noexcept { return FrontendBackend::Unknown; }
    // The geometry a session actually encodes. Deliberately without a default: a
    // bare `FilmScan3Geometry{}` would report a plausible 1920x1080 that was never
    // validated for this frontend, so a caller passing 3840x2160 storage through an
    // injected frontend would get a silently cropped 1080p packet instead of a
    // refusal. Every implementation must therefore declare the geometry it binds.
    virtual FilmScan3Geometry Geometry() const noexcept = 0;
    virtual Planes Convert(const uint8_t*, std::size_t, int, int, std::size_t) = 0;
    virtual WaveletLevel Forward(const Plane&, int) = 0;
    virtual std::string DeviceName() const = 0;
    // Wavelet ISA this session actually dispatches to, resolved once at
    // construction. A caller can read it instead of inferring the kernel from a
    // timing measurement, which cannot work because both kernels are bit-exact.
    virtual WaveletIsa Isa() const noexcept { return WaveletIsa::Auto; }
    // Full audit retains color and intermediate LL storage. Production consumers
    // require only L3 LL + nine highpass bands per channel; other LL layouts remain.
    virtual FrontendFrame Transform(const uint8_t*, std::size_t, int, int, std::size_t, bool audit=false);
    // Planes-domain input: skips Convert and builds the same wavelet pyramid.
    // The base implementation refuses, so a backend without a native planes
    // path cannot silently treat BGRA storage as 10-bit planes.
    virtual FrontendFrame TransformPlanes(const Planes&, bool audit=false);
    // True only when a second frame's wavelet can run while the first is packed.
    // Submit/Complete throw unless an implementation overrides both.
    virtual bool OverlapsNextFrame() const noexcept { return false; }
    virtual void SubmitTransform(const uint8_t*, std::size_t, int, int, std::size_t, bool audit=false) {
        (void)audit;
        throw std::logic_error("frontend cannot overlap a following frame");
    }
    virtual FrontendFrame CompleteTransform() {
        throw std::logic_error("frontend cannot overlap a following frame");
    }
    // Waits out a submit and discards any staged input and borrowed frame.
    // Safe after FinishInputStage, even when no command is in flight.
    virtual void AbandonTransform() noexcept {}
    // A new encode call may drop a completed borrow before its first submission.
    // Do not release between overlapping submissions while the host packs it.
    virtual void ReleaseBorrowedFrame() noexcept {}
    // Copy the next input into the idle Metal buffer without committing it.
    // The source must stay unchanged until FinishInputStage. A frontend that
    // does not overlap throws. Finish is a no-op when nothing is staged.
    virtual void BeginInputStage(const uint8_t*, std::size_t, int, int, std::size_t) {
        throw std::logic_error("frontend cannot stage an input");
    }
    virtual void FinishInputStage() {}
    // A session binds its host quantizer before any packet is prepared.
    // The writer retrieves it once per frame, outside the band loop.
    virtual BlockQuantizer Quantizer() const noexcept { return QuantizeFilmScan3Block; }
    virtual bool ProfileHost() const { return false; }
    virtual void RecordHostTiming(const HostTiming&) {}
};
struct MetalTiming {
    double color_gpu_ms=0, wavelet_gpu_ms=0, upload_ms=0, readback_ms=0;
    double submit_ms=0, wait_ms=0;
    std::size_t peak_buffer_bytes=0, peak_device_allocated_bytes=0;
    unsigned color_dispatches=0, wavelet_dispatches=0;
    // One upload copy per BGRA frame or per native plane (active rows only).
    unsigned command_buffers=0, waits=0, buffer_allocations=0, upload_copies=0, readback_copies=0;
    unsigned overlapped_upload_copies=0; // staged while the next command is in flight
    std::size_t uploaded_bytes=0, readback_bytes=0;
    double allocation_ms=0, batch_gpu_ms=0;
    // Internal workspace-replacement observation. Zero until the first
    // successful geometry/stride change; a refused replacement leaves the last
    // successful values untouched. Device sizes are device-wide, not a session sum.
    std::size_t replacement_overlap_bytes=0, peak_replacement_overlap_bytes=0;
    std::size_t replacement_device_allocated_bytes=0, replacement_device_delta_bytes=0;
    std::size_t post_switch_device_allocated_bytes=0;
    unsigned workspace_generation=0;
    HostTiming host;
};
std::shared_ptr<Frontend> CpuFrontend();
std::shared_ptr<Frontend> CpuFrontend(FilmScan3Geometry);
// Explicit wavelet choices are session-bound; Auto follows the global preference.
std::shared_ptr<Frontend> CpuFrontend(FilmScan3Geometry, WaveletIsa);
// Color conversion is independent of the wavelet policy. On an Apple CPU the
// ordinary session uses the NEON kernel. Every other build stays scalar, and
// an explicit Cg709Isa::Scalar still selects the scalar kernel.
enum class Cg709Isa { Scalar, Neon };
inline Cg709Isa DefaultCpuCg709() noexcept {
#if defined(__APPLE__) && defined(__ARM_NEON)
    return Cg709Isa::Neon;
#else
    return Cg709Isa::Scalar;
#endif
}
std::shared_ptr<Frontend> CpuFrontend(FilmScan3Geometry, WaveletIsa, Cg709Isa);
#if defined(__ARM_NEON)
Planes ConvertFilmScan3BgraNeon(const uint8_t*, std::size_t, int, int, std::size_t);
// Internal row kernel; callers supply one complete BGRA row of even width
// and destination space for width Y and width/2 samples per chroma plane.
void ConvertCg709NeonRow(const uint8_t*, int width, int16_t* y, int16_t* cr, int16_t* cb);
#endif
// Internal test modes exercise the parity gate itself; neither is a production
// selection API and both must make the complete-sample comparison fail.
enum class CudaTestMode { Normal, SkipKernel, AlterOutput };
std::shared_ptr<Frontend> CudaFrontend(FilmScan3Geometry, CudaTestMode = CudaTestMode::Normal);
// Geometry-only production entry to the same CUDA frontend. Keeps fault-injection
// modes out of the session factory table; throws when CUDA is not built.
std::shared_ptr<Frontend> CudaSessionFrontend(FilmScan3Geometry);
std::shared_ptr<Frontend> MetalFrontend(); // throws if disabled/device/pipeline unavailable
// Geometry-carrying Metal frontend. Same failure contract: it throws rather than
// degrading, so an explicitly requested Metal backend cannot silently become CPU.
std::shared_ptr<Frontend> MetalFrontend(FilmScan3Geometry);
// Internal native-plane verification only. No public backend or session selection.
std::shared_ptr<Frontend> MetalNativePlaneFrontend(FilmScan3Geometry);
MetalTiming ReadMetalTiming(const Frontend&);
// S3: per-frontend Metal workspace admission facts. Zero fails closed, except
// process_available_bytes == 0, which means the OS reports no per-process limit
// (os_proc_available_memory is unavailable on macOS); the precheck then falls
// back to physical_memory_bytes. current_allocated_bytes is device-wide, so it
// is only a conservative guard, not an exact session total. Internal only.
struct MetalWorkspaceFacts {
    std::uint64_t max_buffer_length_bytes = 0;
    std::uint64_t recommended_working_set_bytes = 0;
    std::uint64_t physical_memory_bytes = 0;
    std::uint64_t current_allocated_bytes = 0;
    std::uint64_t process_available_bytes = 0;
};
// Installs the already-admitted caller ceiling for the next workspace
// replacement. ~0 means no tighter caller ceiling than the device recommendation.
// Per-frontend only: no process-global switch, no public API/ABI change.
void SetMetalWorkspaceBudget(Frontend&, std::uint64_t);
MetalWorkspaceFacts ReadMetalWorkspaceFacts(const Frontend&);
// Test seams: replace the effective facts (complete snapshot), return to live
// device facts, or let the next n Prepare buffer allocations succeed before
// allocation n+1 throws std::bad_alloc without allocating. Zero disables.
void SetMetalWorkspaceLimitsForTests(Frontend&, const MetalWorkspaceFacts&);
void ClearMetalWorkspaceLimitsForTests(Frontend&);
void FailMetalWorkspaceAllocationAfter(Frontend&, unsigned);
// Shared pyramid construction for the BGRA and native-planes entries. Keeps a
// single wavelet chain: a second copy would let the two entries drift.
FrontendFrame WaveletPyramid(Frontend&, Planes, bool audit=false);
// One-shot deterministic failure *after real GPU completion*, before readback.
// This tests state rollback/reuse without submitting unsafe commands to the GPU.
void FailNextMetalCompletion(Frontend&);
// Failure injection for deterministic fallback tests; no process-global switch.
using MetalFactory = std::shared_ptr<Frontend>(*)();
std::shared_ptr<Frontend> SelectFrontend(FilmScan3Backend, MetalFactory = MetalFrontend);
// Geometry-aware selection. MetalOrCpu keeps the requested geometry in its CPU
// fallback instead of reverting to the 1080p default.
std::shared_ptr<Frontend> SelectFrontend(FilmScan3Backend, FilmScan3Geometry);
// S2: checked S1 workspace admission, evaluated before any allocation and
// before any backend factory. It reports the separate refusal axes without a
// new capability enum; `workspace_budget_bytes` is the declared resident
// ceiling and SIZE_MAX means no tighter caller ceiling. Never allocates.
struct FilmScan3MemoryAdmission {
    bool form = false;
    bool arithmetic = false;
    bool workspace_budget = false;
    bool sample_cap = false;
    bool pixel_budget = false;
    std::size_t resident_bytes = 0;
    std::size_t sample_capacity_bytes = 0;
    bool admitted() const noexcept {
        return !form && !arithmetic && !workspace_budget && !sample_cap && !pixel_budget;
    }
};
FilmScan3MemoryAdmission CheckFilmScan3MemoryAdmission(
    FilmScan3Geometry geometry,
    std::size_t workspace_budget_bytes = ~std::size_t{0},
    std::size_t input_padding_bytes = 0,
    FilmScan3WorkspaceInput input = FilmScan3WorkspaceInput::Bgra) noexcept;
const char* FilmScan3MemoryRefusalName(const FilmScan3MemoryAdmission&) noexcept;
// Encoder-owned geometry snapshot. Factories and BackendSelection keep their
// original frontend identity for native timing and fault-injection helpers.
// Only the encoder's private shared_ptr holds this internal adapter; the adapter
// needs no additional public fields. A later declaration change fails before Transform.
std::shared_ptr<Frontend> BindFrontend(std::shared_ptr<Frontend>,
    hypercine::detail::CpuIsa quantization = hypercine::detail::CpuIsa::Auto);
struct FrontendAccess {
    static void Use(FilmScan3Encoder& encoder, std::shared_ptr<Frontend> frontend,
                    hypercine::detail::CpuIsa quantization = hypercine::detail::CpuIsa::Auto) {
        if (!encoder.active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
        // Injecting is a session-binding operation, not a way to change the
        // session geometry. The declaration is validated on its own first, so a
        // frontend that answers with an impossible shape cannot be installed even
        // into a fresh encoder; then a width/height change against an already
        // bound session is refused while the original frontend stays in place.
        auto candidate=BindFrontend(std::move(frontend),quantization);
        const FilmScan3Geometry declared=candidate->Geometry();
        if (encoder.frontend_) {
            const FilmScan3Geometry bound=encoder.frontend_->Geometry();
            if (bound.width!=declared.width || bound.height!=declared.height)
                throw std::invalid_argument("injected frontend changes the session geometry");
        }
        encoder.frontend_=std::move(candidate);
    }
    // Test seam for tombstone identity. Not a production control: the public
    // gate still rejects anything that is not Full on both sides. The setters
    // refuse a moved-from owner like every other session operation, so an
    // inactive encoder cannot be handed a fresh diagnostic identity.
    static uint32_t DiagnosticSerial(const FilmScan3Encoder& encoder) noexcept { return encoder.diagnostic_serial_; }
    static uint32_t HashSession(const FilmScan3Encoder& encoder) noexcept { return encoder.hash_session_; }
    static void SetDiagnosticSerial(FilmScan3Encoder& encoder, uint32_t serial) {
        if (!encoder.active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
        encoder.diagnostic_serial_ = serial;
    }
    static void SetHashSession(FilmScan3Encoder& encoder, uint32_t session) {
        if (!encoder.active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
        encoder.hash_session_ = session;
    }
};
void ValidateFilmScan3Input(const uint8_t*, std::size_t, int, int, std::size_t);
void ValidateWaveletInput(const Plane&, int);
}}}
