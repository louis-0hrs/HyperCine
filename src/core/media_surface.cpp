// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slice S4: surface/ownership seam implementation. Pure planning
// and ownership bookkeeping; no device probe, allocation or copy execution.
#include "media_surface.h"

#include <stdexcept>
#include <utility>

namespace hypercine { namespace standalone { namespace detail {

bool ConfirmedDeviceIdentity(const DeviceIdentity& identity) noexcept {
    if (!identity.confirmed) return false;
    switch (identity.backend) {
    case SurfaceBackend::Metal:
    case SurfaceBackend::Cuda:
    case SurfaceBackend::Vulkan:
        return true;
    default:
        return false;
    }
}

bool ValidSurfaceAccessDomain(const SurfaceAccessDomain& domain) noexcept {
    return domain.instance_token != 0 && domain.context_token != 0;
}

bool CompatibleSurfaceAccessDomains(const SurfaceAccessDomain& a,
                                    const SurfaceAccessDomain& b) noexcept {
    return ValidSurfaceAccessDomain(a) && ValidSurfaceAccessDomain(b) &&
           a.instance_token == b.instance_token && a.context_token == b.context_token;
}

namespace {
bool SameConfirmedDeviceAttributes(const DeviceIdentity& a,
                                   const DeviceIdentity& b) noexcept {
    return ConfirmedDeviceIdentity(a) && ConfirmedDeviceIdentity(b) &&
           a.backend == b.backend && a.vendor_id == b.vendor_id &&
           a.device_id == b.device_id && a.driver_version == b.driver_version;
}
} // namespace

bool SameConfirmedDevice(const DeviceIdentity& a, const DeviceIdentity& b) noexcept {
    return SameConfirmedDeviceAttributes(a, b) &&
           CompatibleSurfaceAccessDomains(a.access_domain, b.access_domain);
}

const char* ValidateSurfaceDescriptor(const FrameSurfaceDescriptor& descriptor) noexcept {
    if (descriptor.width <= 0 || descriptor.height <= 0)
        return "surface geometry must be positive";
    if (descriptor.byte_extent == 0)
        return "surface byte extent must be nonzero";
    switch (descriptor.format) {
    case SourcePixelFormat::Bgra8:
    case SourcePixelFormat::Yuy2:
    case SourcePixelFormat::Rgb48:
    case SourcePixelFormat::Yuv422p10Native:
        break;
    default:
        return "unknown surface pixel format";
    }
    switch (descriptor.storage) {
    case SurfaceStorage::HostLinear:
        if (descriptor.device.backend != SurfaceBackend::Cpu || descriptor.device.confirmed ||
            descriptor.device.vendor_id != 0 || descriptor.device.device_id != 0 ||
            descriptor.device.driver_version != 0 ||
            descriptor.device.access_domain.instance_token != 0 ||
            descriptor.device.access_domain.context_token != 0)
            return "host-linear surface must not carry a device identity";
        return nullptr;
    case SurfaceStorage::DeviceBuffer:
        switch (descriptor.device.backend) {
        case SurfaceBackend::Metal:
        case SurfaceBackend::Cuda:
        case SurfaceBackend::Vulkan:
            return nullptr;
        case SurfaceBackend::Cpu:
            return "device buffer requires a non-CPU backend";
        default:
            return "unknown surface device backend";
        }
    }
    return "unknown surface storage";
}

SurfaceHandle::SurfaceHandle(SurfaceHandle&& other) noexcept
    : descriptor_(other.descriptor_), owner_(other.owner_), release_(other.release_) {
    other.descriptor_ = FrameSurfaceDescriptor{};
    other.owner_ = nullptr;
    other.release_ = nullptr;
}

SurfaceHandle& SurfaceHandle::operator=(SurfaceHandle&& other) noexcept {
    if (this != &other) {
        Reset();
        descriptor_ = other.descriptor_;
        owner_ = other.owner_;
        release_ = other.release_;
        other.descriptor_ = FrameSurfaceDescriptor{};
        other.owner_ = nullptr;
        other.release_ = nullptr;
    }
    return *this;
}

SurfaceHandle::~SurfaceHandle() { Reset(); }

SurfaceHandle SurfaceHandle::Adopt(FrameSurfaceDescriptor descriptor, void* owner,
                                   Release release) {
    const char* invalid = ValidateSurfaceDescriptor(descriptor);
    if (invalid) throw std::invalid_argument(invalid);
    if (!owner) throw std::invalid_argument("surface handle requires an owner");
    if (!release) throw std::invalid_argument("surface handle requires a release function");
    SurfaceHandle handle;
    handle.descriptor_ = descriptor;
    handle.owner_ = owner;
    handle.release_ = release;
    return handle;
}

void SurfaceHandle::Reset() noexcept {
    if (owner_ && release_) release_(owner_);
    owner_ = nullptr;
    release_ = nullptr;
    descriptor_ = FrameSurfaceDescriptor{};
}

namespace {
SurfaceHandoffPlan Refuse(SurfaceHandoffReason reason, const char* detail) {
    SurfaceHandoffPlan plan;
    plan.kind = SurfaceHandoffKind::Refused;
    plan.reason = reason;
    plan.detail = detail;
    return plan;
}

SurfaceHandoffPlan Staging(SurfaceHandoffReason reason, const char* name,
                           std::uint64_t staged_bytes, const char* detail) {
    SurfaceHandoffPlan plan;
    plan.kind = SurfaceHandoffKind::ExplicitStagingCopy;
    plan.reason = reason;
    plan.staging_name = name;
    plan.staged_bytes = staged_bytes;
    plan.detail = detail;
    return plan;
}

bool KnownHandoffKind(SurfaceHandoffKind kind) noexcept {
    switch (kind) {
    case SurfaceHandoffKind::ZeroCopySameDevice:
    case SurfaceHandoffKind::DirectHostAccess:
    case SurfaceHandoffKind::ExplicitStagingCopy:
    case SurfaceHandoffKind::Refused:
        return true;
    default:
        return false;
    }
}

SurfaceHandoffKind KindForReason(SurfaceHandoffReason reason) {
    switch (reason) {
    case SurfaceHandoffReason::ConfirmedSameDevice:
        return SurfaceHandoffKind::ZeroCopySameDevice;
    case SurfaceHandoffReason::CpuReadsHostLinear:
        return SurfaceHandoffKind::DirectHostAccess;
    case SurfaceHandoffReason::DeviceToHostStaging:
    case SurfaceHandoffReason::HostToDeviceStaging:
    case SurfaceHandoffReason::CrossDeviceStaging:
    case SurfaceHandoffReason::UnconfirmedDeviceStaging:
    case SurfaceHandoffReason::AccessDomainStaging:
        return SurfaceHandoffKind::ExplicitStagingCopy;
    case SurfaceHandoffReason::InvalidSurface:
    case SurfaceHandoffReason::FormatMismatch:
    case SurfaceHandoffReason::GeometryMismatch:
    case SurfaceHandoffReason::InsufficientDestinationExtent:
        return SurfaceHandoffKind::Refused;
    default:
        throw std::logic_error("unknown surface handoff reason");
    }
}
} // namespace

SurfaceHandoffPlan PlanSurfaceHandoff(const FrameSurfaceDescriptor& source,
                                      const FrameSurfaceDescriptor& destination) {
    if (ValidateSurfaceDescriptor(source) || ValidateSurfaceDescriptor(destination))
        return Refuse(SurfaceHandoffReason::InvalidSurface,
                      "source or destination surface descriptor is invalid");
    if (source.format != destination.format)
        return Refuse(SurfaceHandoffReason::FormatMismatch,
                      "surface transfer refuses to convert between source formats");
    if (source.width != destination.width || source.height != destination.height)
        return Refuse(SurfaceHandoffReason::GeometryMismatch,
                      "surface transfer refuses to crop or rescale geometry");
    if (destination.byte_extent < source.byte_extent)
        return Refuse(SurfaceHandoffReason::InsufficientDestinationExtent,
                      "destination surface is smaller than the source");

    if (destination.storage == SurfaceStorage::HostLinear) {
        if (source.storage == SurfaceStorage::HostLinear) {
            SurfaceHandoffPlan plan;
            plan.kind = SurfaceHandoffKind::DirectHostAccess;
            plan.reason = SurfaceHandoffReason::CpuReadsHostLinear;
            plan.detail = "CPU reads host-linear storage where it lives";
            return plan;
        }
        return Staging(SurfaceHandoffReason::DeviceToHostStaging, "device-to-host-staging",
                       source.byte_extent, "device buffer copied into host-linear staging");
    }

    if (source.storage == SurfaceStorage::HostLinear)
        return Staging(SurfaceHandoffReason::HostToDeviceStaging, "host-to-device-staging",
                       source.byte_extent, "host-linear source copied into device staging");
    if (!ConfirmedDeviceIdentity(destination.device) || !ConfirmedDeviceIdentity(source.device))
        return Staging(SurfaceHandoffReason::UnconfirmedDeviceStaging,
                       "unconfirmed-device-staging", source.byte_extent,
                       "unconfirmed device identity cannot enable zero-copy");
    if (!SameConfirmedDeviceAttributes(source.device, destination.device))
        return Staging(SurfaceHandoffReason::CrossDeviceStaging, "device-to-device-staging",
                       source.byte_extent,
                       "cross-device copy through an explicit staging buffer");
    if (CompatibleSurfaceAccessDomains(source.device.access_domain,
                                       destination.device.access_domain)) {
        SurfaceHandoffPlan plan;
        plan.kind = SurfaceHandoffKind::ZeroCopySameDevice;
        plan.reason = SurfaceHandoffReason::ConfirmedSameDevice;
        plan.detail = "confirmed same device and access domain; consumer reads the source buffer";
        return plan;
    }
    return Staging(SurfaceHandoffReason::AccessDomainStaging, "access-domain-staging",
                   source.byte_extent,
                   "missing, partial, stale or incompatible access domain stages a copy");
}

void SurfaceHandoffLog::Record(const SurfaceHandoffPlan& plan) {
    if (!KnownHandoffKind(plan.kind))
        throw std::logic_error("unknown surface handoff kind");
    if (KindForReason(plan.reason) != plan.kind)
        throw std::logic_error("surface handoff reason does not match kind");
    const bool copy = plan.kind == SurfaceHandoffKind::ExplicitStagingCopy;
    if (copy && plan.staging_name.empty())
        throw std::logic_error("explicit staging copy requires a non-empty staging name");
    if (!copy && !plan.staging_name.empty())
        throw std::logic_error("non-copy handoff must not name a staging buffer");
    if (copy && plan.staged_bytes == 0)
        throw std::logic_error("explicit staging copy requires a nonzero byte count");
    if (!copy && plan.staged_bytes != 0)
        throw std::logic_error("non-copy handoff must not report staged bytes");
    SurfaceHandoffRecord record;
    record.kind = plan.kind;
    record.reason = plan.reason;
    record.staging_name = plan.staging_name;
    record.staged_bytes = plan.staged_bytes;
    records_.push_back(std::move(record));
}

std::size_t SurfaceHandoffLog::StagingCopyCount() const noexcept {
    std::size_t count = 0;
    for (const auto& record : records_)
        if (record.kind == SurfaceHandoffKind::ExplicitStagingCopy) ++count;
    return count;
}

const SurfaceHandoffRecord* SurfaceHandoffLog::Last() const noexcept {
    return records_.empty() ? nullptr : &records_.back();
}

SurfaceHandoffPlan PlanAndRecordSurfaceHandoff(const FrameSurfaceDescriptor& source,
                                               const FrameSurfaceDescriptor& destination,
                                               SurfaceHandoffLog& log) {
    const auto plan = PlanSurfaceHandoff(source, destination);
    log.Record(plan);
    return plan;
}

}}} // namespace hypercine::standalone::detail
