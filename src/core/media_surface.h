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

// Opaque, non-default allocation/access-domain identity. Vendor, device and
// driver ids describe a model and are not unique: two physical adapters of the
// same model share them, and one adapter can host incompatible logical
// contexts. A runtime that creates device storage or a logical context issues
// these opaque tokens: nonzero, unique per live physical instance and per
// compatible logical context, never a pointer and never a machine-specific
// identifier, and never persisted or published. A token is valid only while
// its allocation/context lives; a re-created context receives fresh values, so
// stale and new tokens never match. The planner requires two identical valid
// tokens, not merely matching device metadata, before zero-copy.
struct SurfaceAccessDomain {
    std::uint64_t instance_token = 0;
    std::uint64_t context_token = 0;
};

// True only when both tokens are nonzero: the runtime issued a live
// allocation/access domain. Default and partially filled tokens are invalid
// and can never enable zero-copy.
bool ValidSurfaceAccessDomain(const SurfaceAccessDomain& domain) noexcept;

// True only when both domains are valid and name the same runtime-issued
// physical instance and the same compatible logical context. Descriptive
// backend/vendor/device/driver metadata is deliberately not consulted.
bool CompatibleSurfaceAccessDomains(const SurfaceAccessDomain& a,
                                    const SurfaceAccessDomain& b) noexcept;

// Facts observed for a compute device. `confirmed` is true only when an actual
// runtime probe returned this identity. A build flag, a default value or a
// user-supplied guess is not a confirmed identity and can never enable
// zero-copy. The vendor/device/driver fields are descriptive; `access_domain`
// carries the runtime-issued allocation/access-domain identity that decides
// whether two surfaces actually share one accessible allocation.
struct DeviceIdentity {
    SurfaceBackend backend = SurfaceBackend::Cpu;
    bool confirmed = false;
    std::uint32_t vendor_id = 0;
    std::uint32_t device_id = 0;
    std::uint32_t driver_version = 0;
    SurfaceAccessDomain access_domain{};
};

// True only for a probed identity whose backend is Metal, Cuda or Vulkan.
// The CPU backend and any unknown backend value are never confirmed.
bool ConfirmedDeviceIdentity(const DeviceIdentity& identity) noexcept;

// True only when both identities are confirmed, agree on the descriptive
// backend, vendor, device and driver version, and carry the same valid
// runtime-issued access domain. Descriptive metadata alone never matches:
// distinct instance tokens on identical metadata, the same instance with
// incompatible logical contexts, unconfirmed identities and missing/partial
// domains all return false.
bool SameConfirmedDevice(const DeviceIdentity& a, const DeviceIdentity& b) noexcept;

// Typed description of one frame surface. It does not own memory.
struct FrameSurfaceDescriptor {
    std::int64_t width = 0;
    std::int64_t height = 0;
    SourcePixelFormat format = SourcePixelFormat::Bgra8;
    SurfaceStorage storage = SurfaceStorage::HostLinear;
    // Meaningful only for DeviceBuffer, where it must name a non-CPU backend.
    // `confirmed` and the access domain are checked by the handoff planner,
    // not here: a device surface with an unconfirmed identity or a missing,
    // partial, stale or incompatible access domain is a valid surface that
    // cannot use zero-copy and stages instead.
    // A HostLinear descriptor must carry the default CPU/unconfirmed identity
    // with a default (all-zero) access domain.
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
    InsufficientDestinationExtent = 10,
    AccessDomainStaging = 11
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
// smaller than the source's is refused. Zero-copy requires confirmed matching
// device attributes and the same valid runtime-issued access domain; an
// unconfirmed identity, a different device, or a missing, partial, stale or
// incompatible access domain falls back to a named staging copy, never to
// zero-copy.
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
    // Throws std::logic_error before appending if the kind and reason disagree,
    // either is unknown, or the staging name and byte count violate the plan.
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
