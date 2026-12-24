// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slice S4. Internal surface/ownership seam, deliberately SDK-free:
// no CUDA, Metal or Vulkan header may be included here or from any public
// header. A surface is described by a typed descriptor, owned through a
// move-only handle, and handed to a consumer through a named transfer plan.
// Zero-copy is allowed only for a confirmed same-device identity; every other
// compatible handoff is an explicit, named staging copy recorded in a log.
// This header plans handoffs; it does not allocate device memory or execute a
// copy, and it is not a public ABI or a product qualification claim.
#pragma once

#include "encoder_session_config.h"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace hypercine { namespace standalone { namespace detail {

enum class SurfaceStorage : int {
    HostLinear = 1,
    DeviceBuffer = 2
};

// Deliberately separate from SessionBackend: a surface names where its bytes
// live, not which encoder session was selected.
enum class SurfaceBackend : int {
    Cpu = 1,
    Metal = 2,
    Cuda = 3,
    Vulkan = 4
};

// Facts observed for a compute device. `confirmed` is true only when an actual
// runtime probe returned this identity. A build flag, a default value or a
// user-supplied guess is not a confirmed identity and can never enable
// zero-copy.
struct DeviceIdentity {
    SurfaceBackend backend = SurfaceBackend::Cpu;
    bool confirmed = false;
    std::uint32_t vendor_id = 0;
    std::uint32_t device_id = 0;
    std::uint32_t driver_version = 0;
};

// True only for a probed identity whose backend is Metal, Cuda or Vulkan.
// The CPU backend and any unknown backend value are never confirmed.
bool ConfirmedDeviceIdentity(const DeviceIdentity& identity) noexcept;

// True only when both identities are confirmed and describe the same device:
// same backend, vendor, device and driver version. Unconfirmed identities never
// match, not even two copies of the same default value.
bool SameConfirmedDevice(const DeviceIdentity& a, const DeviceIdentity& b) noexcept;

// Typed description of one frame surface. It does not own memory.
struct FrameSurfaceDescriptor {
    std::int64_t width = 0;
    std::int64_t height = 0;
    SourcePixelFormat format = SourcePixelFormat::Bgra8;
    SurfaceStorage storage = SurfaceStorage::HostLinear;
    // Meaningful only for DeviceBuffer, where it must name a non-CPU backend.
    // `confirmed` is checked by the handoff planner, not here: an unconfirmed
    // device identity is a valid surface that cannot use zero-copy.
    // A HostLinear descriptor must carry the default CPU/unconfirmed identity.
    DeviceIdentity device{};
    std::uint64_t byte_extent = 0;
};

// Returns nullptr when the descriptor is valid, otherwise a stable reason.
// DeviceBuffer without one of the known non-CPU backends (Metal, Cuda or
// Vulkan) and HostLinear with a device identity are both refused: an ambiguous
// or unknown storage domain cannot be handed off safely.
const char* ValidateSurfaceDescriptor(const FrameSurfaceDescriptor& descriptor) noexcept;

// Move-only owning handle for one surface. Copying would alias ownership, so
// copy construction and copy assignment are deleted; moving transfers the
// owner and leaves the source empty. The owning token stays private and is
// only ever handed back to the release function captured at adoption, so no
// caller can reinterpret device-resident storage as a host pointer.
class SurfaceHandle final {
public:
    using Release = void (*)(void* owner) noexcept;

    SurfaceHandle() noexcept = default;
    SurfaceHandle(const SurfaceHandle&) = delete;
    SurfaceHandle& operator=(const SurfaceHandle&) = delete;
    SurfaceHandle(SurfaceHandle&& other) noexcept;
    SurfaceHandle& operator=(SurfaceHandle&& other) noexcept;
    ~SurfaceHandle();

    // Adopts `owner` for a valid descriptor. Throws std::invalid_argument for
    // an invalid descriptor, a null owner or a null release function.
    static SurfaceHandle Adopt(FrameSurfaceDescriptor descriptor, void* owner,
                               Release release);

    bool empty() const noexcept { return owner_ == nullptr; }
    explicit operator bool() const noexcept { return !empty(); }
    const FrameSurfaceDescriptor& descriptor() const noexcept { return descriptor_; }
    std::uint64_t byte_extent() const noexcept { return descriptor_.byte_extent; }
    void Reset() noexcept;

private:
    FrameSurfaceDescriptor descriptor_{};
    void* owner_ = nullptr;
    Release release_ = nullptr;
};

enum class SurfaceHandoffKind : int {
    // Consumer reads the existing buffer where it lives; no copy is needed.
    ZeroCopySameDevice = 1,
    // CPU consumer reads a host-linear source directly.
    DirectHostAccess = 2,
    // A named staging copy is required before the consumer can read the source.
    ExplicitStagingCopy = 3,
    // Incompatible surfaces; never silently converted or cropped.
    Refused = 4
};

enum class SurfaceHandoffReason : int {
    ConfirmedSameDevice = 1,
    CpuReadsHostLinear = 2,
    DeviceToHostStaging = 3,
    HostToDeviceStaging = 4,
    CrossDeviceStaging = 5,
    UnconfirmedDeviceStaging = 6,
    InvalidSurface = 7,
    FormatMismatch = 8,
    GeometryMismatch = 9,
    InsufficientDestinationExtent = 10
};

struct SurfaceHandoffPlan {
    SurfaceHandoffKind kind = SurfaceHandoffKind::Refused;
    SurfaceHandoffReason reason = SurfaceHandoffReason::InvalidSurface;
    // Non-empty exactly for ExplicitStagingCopy; names the copy in the log.
    std::string staging_name;
    // Source bytes copied for ExplicitStagingCopy; zero for every other kind.
    std::uint64_t staged_bytes = 0;
    const char* detail = "";
    explicit operator bool() const noexcept { return kind != SurfaceHandoffKind::Refused; }
};

// Plans a handoff from `source` to a consumer expecting `destination`.
// Format and geometry must match exactly: a transfer never silently converts
// formats, chroma domains or dimensions. A destination whose byte extent is
// smaller than the source's is refused. Zero-copy requires a confirmed
// same-device match; an unconfirmed device identity falls back to a named
// staging copy, never to zero-copy.
SurfaceHandoffPlan PlanSurfaceHandoff(const FrameSurfaceDescriptor& source,
                                      const FrameSurfaceDescriptor& destination);

struct SurfaceHandoffRecord {
    SurfaceHandoffKind kind = SurfaceHandoffKind::Refused;
    SurfaceHandoffReason reason = SurfaceHandoffReason::InvalidSurface;
    std::string staging_name;
    std::uint64_t staged_bytes = 0;
};

// Records handoff decisions. Refuses an ExplicitStagingCopy without a non-empty
// staging name: an unnamed implicit copy is what this seam exists to prevent.
class SurfaceHandoffLog final {
public:
    // Throws std::logic_error for a copy plan without a staging name, a
    // staging name on a non-copy plan, or an unknown handoff kind or reason.
    void Record(const SurfaceHandoffPlan& plan);
    const std::vector<SurfaceHandoffRecord>& records() const noexcept { return records_; }
    std::size_t StagingCopyCount() const noexcept;
    const SurfaceHandoffRecord* Last() const noexcept;

private:
    std::vector<SurfaceHandoffRecord> records_;
};

// Plans and records in one step so a copy decision cannot be returned without
// being logged. Refused plans are recorded too, keeping every decision visible.
SurfaceHandoffPlan PlanAndRecordSurfaceHandoff(const FrameSurfaceDescriptor& source,
                                               const FrameSurfaceDescriptor& destination,
                                               SurfaceHandoffLog& log);

}}} // namespace hypercine::standalone::detail
