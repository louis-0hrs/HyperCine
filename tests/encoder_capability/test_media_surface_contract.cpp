// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slice S4. Executable contract for the internal SDK-free surface
// seam in src/core/media_surface.{h,cpp}: typed descriptor validation, move-only
// handle ownership, and the fail-closed handoff planner and log. No GPU, no
// corpus and no device probe: every device identity here is synthetic and only
// the planner's decision is asserted. This file contains no second admission
// rule; it calls the real implementation.
#include "../../src/core/media_surface.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <vector>

using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;

namespace {

void Require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

FrameSurfaceDescriptor Host(std::int64_t width = 1920, std::int64_t height = 1080,
                            SourcePixelFormat format = SourcePixelFormat::Bgra8,
                            std::uint64_t extent = 1920ull * 1080ull * 4ull) {
    FrameSurfaceDescriptor d;
    d.width = width;
    d.height = height;
    d.format = format;
    d.storage = SurfaceStorage::HostLinear;
    d.byte_extent = extent;
    return d;
}

FrameSurfaceDescriptor Device(SurfaceBackend backend = SurfaceBackend::Cuda,
                              bool confirmed = true, std::uint32_t vendor = 0x10de,
                              std::uint32_t device = 0x0b38, std::uint32_t driver = 0x125a,
                              std::int64_t width = 1920, std::int64_t height = 1080,
                              SourcePixelFormat format = SourcePixelFormat::Bgra8,
                              std::uint64_t extent = 1920ull * 1080ull * 4ull) {
    FrameSurfaceDescriptor d;
    d.width = width;
    d.height = height;
    d.format = format;
    d.storage = SurfaceStorage::DeviceBuffer;
    d.device.backend = backend;
    d.device.confirmed = confirmed;
    d.device.vendor_id = vendor;
    d.device.device_id = device;
    d.device.driver_version = driver;
    d.byte_extent = extent;
    return d;
}

void DescriptorValidation() {
    Require(ValidateSurfaceDescriptor(Host()) == nullptr, "valid host descriptor refused");
    Require(ValidateSurfaceDescriptor(Device()) == nullptr, "valid device descriptor refused");
    Require(ValidateSurfaceDescriptor(Device(SurfaceBackend::Cuda, false)) == nullptr,
            "unconfirmed device descriptor must be valid and staged, not invalid");

    auto zero_width = Host();
    zero_width.width = 0;
    Require(ValidateSurfaceDescriptor(zero_width) != nullptr, "zero width accepted");
    auto zero_height = Host();
    zero_height.height = 0;
    Require(ValidateSurfaceDescriptor(zero_height) != nullptr, "zero height accepted");
    auto zero_extent = Host();
    zero_extent.byte_extent = 0;
    Require(ValidateSurfaceDescriptor(zero_extent) != nullptr, "zero byte extent accepted");
    auto bad_format = Host();
    bad_format.format = static_cast<SourcePixelFormat>(99);
    Require(ValidateSurfaceDescriptor(bad_format) != nullptr, "unknown format accepted");

    auto host_with_device = Host();
    host_with_device.device = Device().device;
    Require(ValidateSurfaceDescriptor(host_with_device) != nullptr,
            "host-linear surface with device identity accepted");
    auto host_confirmed = Host();
    host_confirmed.device.confirmed = true;
    Require(ValidateSurfaceDescriptor(host_confirmed) != nullptr,
            "host-linear surface with confirmed CPU identity accepted");

    auto device_with_cpu = Device();
    device_with_cpu.device.backend = SurfaceBackend::Cpu;
    Require(ValidateSurfaceDescriptor(device_with_cpu) != nullptr,
            "device buffer with CPU backend accepted");
    Require(ValidateSurfaceDescriptor(Device(SurfaceBackend::Metal)) == nullptr,
            "valid Metal device descriptor refused");
    Require(ValidateSurfaceDescriptor(Device(SurfaceBackend::Vulkan)) == nullptr,
            "valid Vulkan device descriptor refused");

    // An unknown backend value is refused even when callers set confirmed=true.
    auto device_unknown_99 = Device(static_cast<SurfaceBackend>(99), true);
    Require(ValidateSurfaceDescriptor(device_unknown_99) != nullptr,
            "confirmed device buffer with unknown backend 99 accepted");
    auto device_unknown_0 = Device(static_cast<SurfaceBackend>(0), true);
    Require(ValidateSurfaceDescriptor(device_unknown_0) != nullptr,
            "confirmed device buffer with unknown backend 0 accepted");
    auto device_unknown_unconfirmed = Device(static_cast<SurfaceBackend>(99), false);
    Require(ValidateSurfaceDescriptor(device_unknown_unconfirmed) != nullptr,
            "unconfirmed device buffer with unknown backend 99 accepted");
    auto device_zero_extent = Device();
    device_zero_extent.byte_extent = 0;
    Require(ValidateSurfaceDescriptor(device_zero_extent) != nullptr,
            "device buffer with zero extent accepted");
}

void DeviceIdentityRules() {
    Require(!ConfirmedDeviceIdentity(DeviceIdentity{}), "default identity confirmed");
    Require(!ConfirmedDeviceIdentity(Device(SurfaceBackend::Cuda, false).device),
            "unconfirmed CUDA identity confirmed");
    Require(!ConfirmedDeviceIdentity(Device(SurfaceBackend::Cpu, true).device),
            "confirmed CPU identity accepted as device");
    const auto unknown_99 = Device(static_cast<SurfaceBackend>(99), true).device;
    const auto unknown_0 = Device(static_cast<SurfaceBackend>(0), true).device;
    Require(!ConfirmedDeviceIdentity(unknown_99),
            "unknown backend 99 with confirmed=true accepted as confirmed device");
    Require(!ConfirmedDeviceIdentity(unknown_0),
            "unknown backend 0 with confirmed=true accepted as confirmed device");
    Require(!SameConfirmedDevice(unknown_99, unknown_99),
            "two identical confirmed unknown-backend 99 identities matched");
    Require(!SameConfirmedDevice(unknown_0, unknown_0),
            "two identical confirmed unknown-backend 0 identities matched");
    const auto cuda = Device(SurfaceBackend::Cuda).device;
    const auto vulkan = Device(SurfaceBackend::Vulkan).device;
    const auto metal = Device(SurfaceBackend::Metal).device;
    Require(ConfirmedDeviceIdentity(cuda), "confirmed CUDA identity rejected");
    Require(ConfirmedDeviceIdentity(vulkan), "confirmed Vulkan identity rejected");
    Require(ConfirmedDeviceIdentity(metal), "confirmed Metal identity rejected");
    Require(SameConfirmedDevice(cuda, cuda), "identical confirmed identity did not match");
    Require(!SameConfirmedDevice(cuda, Device(SurfaceBackend::Cuda, false).device),
            "unconfirmed identity matched a confirmed device");
    Require(!SameConfirmedDevice(cuda, vulkan), "different backend matched");
    Require(!SameConfirmedDevice(cuda, Device(SurfaceBackend::Cuda, true, 0x1002).device),
            "different vendor matched");
    Require(!SameConfirmedDevice(cuda, Device(SurfaceBackend::Cuda, true, 0x10de, 0x1234).device),
            "different device id matched");
    Require(!SameConfirmedDevice(cuda, Device(SurfaceBackend::Cuda, true, 0x10de, 0x0b38, 0x9999).device),
            "different driver version matched");
    const auto unconfirmed_a = Device(SurfaceBackend::Cuda, false).device;
    const auto unconfirmed_b = Device(SurfaceBackend::Cuda, false).device;
    Require(!SameConfirmedDevice(unconfirmed_a, unconfirmed_b),
            "two identical unconfirmed identities matched");
}

int releases = 0;
void ReleaseHeap(void* owner) noexcept {
    if (owner) {
        ++releases;
        delete static_cast<int*>(owner);
    }
}

void HandleOwnership() {
    static_assert(!std::is_copy_constructible<SurfaceHandle>::value,
                  "SurfaceHandle must not be copy constructible (aliased ownership)");
    static_assert(!std::is_copy_assignable<SurfaceHandle>::value,
                  "SurfaceHandle must not be copy assignable (aliased ownership)");
    static_assert(std::is_move_constructible<SurfaceHandle>::value,
                  "SurfaceHandle must be move constructible");
    static_assert(std::is_move_assignable<SurfaceHandle>::value,
                  "SurfaceHandle must be move assignable");

    const auto descriptor = Host();
    {
        auto handle = SurfaceHandle::Adopt(descriptor, new int(7), ReleaseHeap);
        Require(!handle.empty() && static_cast<bool>(handle), "adopted handle is empty");
        Require(handle.descriptor().width == descriptor.width &&
                    handle.descriptor().height == descriptor.height &&
                    handle.byte_extent() == descriptor.byte_extent,
                "adopted handle lost its descriptor");

        SurfaceHandle moved(std::move(handle));
        Require(handle.empty() && !handle, "moved-from handle still owns a surface");
        Require(handle.descriptor().width == 0 && handle.descriptor().byte_extent == 0,
                "moved-from handle kept its descriptor");
        Require(!moved.empty() && moved.descriptor().byte_extent == descriptor.byte_extent,
                "move did not transfer ownership and descriptor");
        Require(releases == 0, "move released the owner early");

        SurfaceHandle target;
        auto second = SurfaceHandle::Adopt(descriptor, new int(9), ReleaseHeap);
        target = std::move(second);
        Require(second.empty() && !target.empty() && releases == 0,
                "move assignment did not transfer ownership");
        target.Reset();
        Require(target.empty() && releases == 1, "Reset did not release exactly once");
        target.Reset();
        Require(releases == 1, "second Reset released twice");
    }
    Require(releases == 2, "destructors did not release each remaining owner exactly once");

    // Move-assigning onto a live handle must release the overwritten owner
    // exactly once and keep the incoming owner; the moved-from source is empty.
    {
        SurfaceHandle target = SurfaceHandle::Adopt(descriptor, new int(11), ReleaseHeap);
        auto incoming = SurfaceHandle::Adopt(descriptor, new int(12), ReleaseHeap);
        Require(releases == 2 && !target.empty() && !incoming.empty(),
                "adopting live handles released early");
        target = std::move(incoming);
        Require(releases == 3,
                "move assignment over a live handle did not release the overwritten owner once");
        Require(incoming.empty() && !target.empty(),
                "move assignment over a live handle left source or target wrong");
        target.Reset();
        Require(releases == 4, "move-assigned target did not release the incoming owner once");
        target.Reset();
        Require(releases == 4, "second Reset after live-target assignment released twice");
    }
    Require(releases == 4, "destructor after live-target assignment released again");

    bool threw = false;
    int stack_owner = 0;
    try {
        auto invalid = Host();
        invalid.width = 0;
        (void)SurfaceHandle::Adopt(invalid, &stack_owner, ReleaseHeap);
    } catch (const std::invalid_argument&) {
        threw = true;
    }
    Require(threw, "Adopt accepted an invalid descriptor");
    threw = false;
    try {
        (void)SurfaceHandle::Adopt(Host(), nullptr, ReleaseHeap);
    } catch (const std::invalid_argument&) {
        threw = true;
    }
    Require(threw, "Adopt accepted a null owner");
    threw = false;
    try {
        (void)SurfaceHandle::Adopt(Host(), &stack_owner, nullptr);
    } catch (const std::invalid_argument&) {
        threw = true;
    }
    Require(threw, "Adopt accepted a null release function");
}

void ExpectPlan(const SurfaceHandoffPlan& plan, SurfaceHandoffKind kind,
                SurfaceHandoffReason reason, const std::string& staging_name,
                std::uint64_t staged_bytes, const std::string& at) {
    Require(plan.kind == kind, at + ": wrong kind");
    Require(plan.reason == reason, at + ": wrong reason");
    Require(plan.staging_name == staging_name, at + ": wrong staging name");
    Require(plan.staged_bytes == staged_bytes, at + ": wrong staged byte count");
    Require(plan.detail != nullptr && plan.detail[0] != '\0', at + ": empty detail");
    Require(static_cast<bool>(plan) == (kind != SurfaceHandoffKind::Refused),
            at + ": bool operator disagrees with Refused");
}

void HandoffMatrix() {
    const auto host = Host();
    const auto cuda = Device(SurfaceBackend::Cuda);
    const auto cuda_other_driver =
        Device(SurfaceBackend::Cuda, true, 0x10de, 0x0b38, 0x9999);
    const auto vulkan = Device(SurfaceBackend::Vulkan);
    const std::uint64_t bytes = host.byte_extent;

    ExpectPlan(PlanSurfaceHandoff(host, Host()), SurfaceHandoffKind::DirectHostAccess,
               SurfaceHandoffReason::CpuReadsHostLinear, "", 0, "host->host");
    ExpectPlan(PlanSurfaceHandoff(host, cuda), SurfaceHandoffKind::ExplicitStagingCopy,
               SurfaceHandoffReason::HostToDeviceStaging, "host-to-device-staging", bytes,
               "host->device");
    ExpectPlan(PlanSurfaceHandoff(cuda, Host()), SurfaceHandoffKind::ExplicitStagingCopy,
               SurfaceHandoffReason::DeviceToHostStaging, "device-to-host-staging", bytes,
               "device->host");
    ExpectPlan(PlanSurfaceHandoff(cuda, cuda), SurfaceHandoffKind::ZeroCopySameDevice,
               SurfaceHandoffReason::ConfirmedSameDevice, "", 0, "same device");
    ExpectPlan(PlanSurfaceHandoff(cuda, cuda_other_driver),
               SurfaceHandoffKind::ExplicitStagingCopy,
               SurfaceHandoffReason::CrossDeviceStaging, "device-to-device-staging", bytes,
               "same ids different driver");
    ExpectPlan(PlanSurfaceHandoff(cuda, vulkan), SurfaceHandoffKind::ExplicitStagingCopy,
               SurfaceHandoffReason::CrossDeviceStaging, "device-to-device-staging", bytes,
               "different backend");
    ExpectPlan(PlanSurfaceHandoff(Device(SurfaceBackend::Cuda, false), cuda),
               SurfaceHandoffKind::ExplicitStagingCopy,
               SurfaceHandoffReason::UnconfirmedDeviceStaging, "unconfirmed-device-staging",
               bytes, "unconfirmed source");
    ExpectPlan(PlanSurfaceHandoff(cuda, Device(SurfaceBackend::Cuda, false)),
               SurfaceHandoffKind::ExplicitStagingCopy,
               SurfaceHandoffReason::UnconfirmedDeviceStaging, "unconfirmed-device-staging",
               bytes, "unconfirmed destination");
    ExpectPlan(PlanSurfaceHandoff(Device(SurfaceBackend::Cuda, false),
                                  Device(SurfaceBackend::Cuda, false)),
               SurfaceHandoffKind::ExplicitStagingCopy,
               SurfaceHandoffReason::UnconfirmedDeviceStaging, "unconfirmed-device-staging",
               bytes, "both unconfirmed");

    ExpectPlan(PlanSurfaceHandoff(host, Host(1920, 1080, SourcePixelFormat::Yuv422p10Native)),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::FormatMismatch, "", 0,
               "format mismatch");
    ExpectPlan(PlanSurfaceHandoff(Host(1920, 1080), Host(1280, 720, SourcePixelFormat::Bgra8,
                                                         1280ull * 720ull * 4ull)),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::GeometryMismatch, "", 0,
               "geometry mismatch");
    // Width and height are pinned independently; the destination extent is
    // large enough that only the geometry comparison can refuse these.
    ExpectPlan(PlanSurfaceHandoff(Host(1920, 1080),
                                  Host(1280, 1080, SourcePixelFormat::Bgra8, bytes)),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::GeometryMismatch, "", 0,
               "width-only geometry mismatch");
    ExpectPlan(PlanSurfaceHandoff(Host(1920, 1080),
                                  Host(1920, 720, SourcePixelFormat::Bgra8, bytes)),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::GeometryMismatch, "", 0,
               "height-only geometry mismatch");
    ExpectPlan(PlanSurfaceHandoff(cuda,
                                  Device(SurfaceBackend::Cuda, true, 0x10de, 0x0b38, 0x125a,
                                         1920, 720, SourcePixelFormat::Bgra8, bytes)),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::GeometryMismatch, "", 0,
               "device height-only geometry mismatch");
    // Out-of-range backend values never validate and never enable zero-copy.
    const auto unknown_backend_99 = Device(static_cast<SurfaceBackend>(99), true);
    const auto unknown_backend_0 = Device(static_cast<SurfaceBackend>(0), true);
    ExpectPlan(PlanSurfaceHandoff(unknown_backend_99, unknown_backend_99),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::InvalidSurface, "", 0,
               "unknown backend 99 self-handoff");
    ExpectPlan(PlanSurfaceHandoff(unknown_backend_0, unknown_backend_0),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::InvalidSurface, "", 0,
               "unknown backend 0 self-handoff");
    ExpectPlan(PlanSurfaceHandoff(cuda, unknown_backend_99),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::InvalidSurface, "", 0,
               "confirmed device to unknown backend 99");
    ExpectPlan(PlanSurfaceHandoff(unknown_backend_0, cuda),
               SurfaceHandoffKind::Refused, SurfaceHandoffReason::InvalidSurface, "", 0,
               "unknown backend 0 to confirmed device");
    auto small = Host();
    small.byte_extent = bytes - 16;
    ExpectPlan(PlanSurfaceHandoff(host, small), SurfaceHandoffKind::Refused,
               SurfaceHandoffReason::InsufficientDestinationExtent, "", 0,
               "destination too small");
    auto invalid = Host();
    invalid.height = 0;
    ExpectPlan(PlanSurfaceHandoff(invalid, host), SurfaceHandoffKind::Refused,
               SurfaceHandoffReason::InvalidSurface, "", 0, "invalid source");
    ExpectPlan(PlanSurfaceHandoff(host, invalid), SurfaceHandoffKind::Refused,
               SurfaceHandoffReason::InvalidSurface, "", 0, "invalid destination");

    // Determinism: repeated calls return identical plans.
    const auto first = PlanSurfaceHandoff(cuda, Host());
    for (int i = 0; i < 8; ++i) {
        const auto again = PlanSurfaceHandoff(cuda, Host());
        Require(again.kind == first.kind && again.reason == first.reason &&
                    again.staging_name == first.staging_name &&
                    again.staged_bytes == first.staged_bytes,
                "planner is not deterministic");
    }
}

void LoggingContract() {
    SurfaceHandoffLog log;
    const auto host = Host();
    const auto cuda = Device(SurfaceBackend::Cuda);

    const auto direct = PlanAndRecordSurfaceHandoff(host, Host(), log);
    Require(direct.kind == SurfaceHandoffKind::DirectHostAccess, "host->host changed");
    Require(log.records().size() == 1 && log.StagingCopyCount() == 0,
            "direct access log state wrong");
    Require(log.Last() != nullptr && log.Last()->kind == direct.kind,
            "direct access was not recorded");

    const auto upload = PlanAndRecordSurfaceHandoff(host, cuda, log);
    Require(upload.kind == SurfaceHandoffKind::ExplicitStagingCopy, "upload not staging");
    Require(log.records().size() == 2 && log.StagingCopyCount() == 1,
            "staging copy was not counted");
    Require(log.Last() != nullptr && log.Last()->staging_name == "host-to-device-staging" &&
                log.Last()->staged_bytes == host.byte_extent,
            "staging copy log entry lost its name or byte count");

    const auto refused = PlanAndRecordSurfaceHandoff(host, Device(SurfaceBackend::Cuda,
                                                                  true, 0x10de, 0x0b38, 0x125a,
                                                                  1920, 1080,
                                                                  SourcePixelFormat::Yuy2,
                                                                  host.byte_extent),
                                                     log);
    Require(refused.kind == SurfaceHandoffKind::Refused, "mismatch was not refused");
    Require(log.records().size() == 3 && log.StagingCopyCount() == 1,
            "refusal was not recorded or was counted as a copy");

    SurfaceHandoffPlan unnamed;
    unnamed.kind = SurfaceHandoffKind::ExplicitStagingCopy;
    unnamed.reason = SurfaceHandoffReason::HostToDeviceStaging;
    unnamed.staged_bytes = host.byte_extent;
    bool threw = false;
    try {
        log.Record(unnamed);
    } catch (const std::logic_error&) {
        threw = true;
    }
    Require(threw, "unnamed staging copy was accepted");

    SurfaceHandoffPlan zero_copy_with_name;
    zero_copy_with_name.kind = SurfaceHandoffKind::ZeroCopySameDevice;
    zero_copy_with_name.reason = SurfaceHandoffReason::ConfirmedSameDevice;
    zero_copy_with_name.staging_name = "implicit-copy";
    threw = false;
    try {
        log.Record(zero_copy_with_name);
    } catch (const std::logic_error&) {
        threw = true;
    }
    Require(threw, "non-copy plan with a staging name was accepted");

    SurfaceHandoffPlan zero_bytes;
    zero_bytes.kind = SurfaceHandoffKind::ExplicitStagingCopy;
    zero_bytes.reason = SurfaceHandoffReason::HostToDeviceStaging;
    zero_bytes.staging_name = "host-to-device-staging";
    zero_bytes.staged_bytes = 0;
    threw = false;
    try {
        log.Record(zero_bytes);
    } catch (const std::logic_error&) {
        threw = true;
    }
    Require(threw, "zero-byte staging copy was accepted");

    SurfaceHandoffPlan unknown_kind;
    unknown_kind.kind = static_cast<SurfaceHandoffKind>(99);
    unknown_kind.reason = SurfaceHandoffReason::ConfirmedSameDevice;
    threw = false;
    try {
        log.Record(unknown_kind);
    } catch (const std::logic_error&) {
        threw = true;
    }
    Require(threw, "unknown handoff kind 99 was accepted");

    SurfaceHandoffPlan unknown_reason;
    unknown_reason.kind = SurfaceHandoffKind::DirectHostAccess;
    unknown_reason.reason = static_cast<SurfaceHandoffReason>(99);
    threw = false;
    try {
        log.Record(unknown_reason);
    } catch (const std::logic_error&) {
        threw = true;
    }
    Require(threw, "unknown handoff reason 99 was accepted");
    Require(log.records().size() == 3, "rejected records changed the log");
}

} // namespace

int main() {
    try {
        DescriptorValidation();
        DeviceIdentityRules();
        HandleOwnership();
        HandoffMatrix();
        LoggingContract();
        std::cout << "MEDIA-SURFACE PASS checks=5\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "MEDIA-SURFACE FAIL: " << error.what() << '\n';
        return 1;
    }
}
