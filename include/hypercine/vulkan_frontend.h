// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Portable public interface for the experimental Vulkan compute frontend.
//
// This header deliberately does NOT include <vulkan/vulkan.h>: the Vulkan
// headers stay inside src/vulkan/*.cpp so that the portable core and the
// standalone CPU build remain free of the Vulkan SDK. Callers pass plain
// int16_t planes, exactly as the SDK-free CPU path does.
//
// These are individual compute stages. The internal level adapter also
// supports the signed L2 prescale. No encoder session is selected here.

#ifndef HYPERCINE_VULKAN_FRONTEND_H
#define HYPERCINE_VULKAN_FRONTEND_H

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace hypercine {
namespace standalone { struct Plane; struct WaveletLevel; }
namespace vulkan {
enum class InverseMode;

// Human-readable report of the selected physical device and the runtime ICD.
struct DeviceInfo {
    bool available = false;       // a usable compute-capable device was found
    std::string device_name;
    std::string driver_name;
    std::string driver_info;
    uint32_t vendor_id = 0;
    uint32_t device_id = 0;
    // VkPhysicalDeviceType as a plain integer, so this header stays free of
    // <vulkan/vulkan.h>: 1 integrated, 2 discrete, 3 virtual, 4 cpu, 0 other.
    uint32_t device_type = 0;
    // True when the selected device is a CPU implementation (Mesa llvmpipe and
    // friends) rather than real GPU hardware. A GPU-required run must fail on
    // this, instead of reporting software execution as GPU parity.
    bool software_device = false;
    // True when the selected physical device exposes at least one DEVICE_LOCAL
    // memory type. Reported from the same physical device as the session.
    bool device_local_memory = false;
    uint32_t api_version = 0;
    uint32_t driver_version = 0;
    uint32_t compute_queue_family = 0;
    uint64_t max_storage_buffer_range = 0;
    uint64_t max_compute_workgroup_invocations = 0;
    // VkPhysicalDeviceLimits::maxComputeWorkGroupCount[0..2] (X, Y, Z).
    uint64_t max_compute_work_group_count[3] = {0, 0, 0};
    // Session preflight choice for host-visible coherent memory across all
    // memory types (the selector the session constructor admits with).
    // Discovery fills these from its enumerated device; an opened session
    // fills them from the physical device it reopened, never leaving the
    // defaults. Individual buffers still intersect their own memoryTypeBits,
    // so a per-buffer choice may differ from this preflight type.
    // 0xFFFFFFFF means no such type was found.
    uint32_t host_memory_type_index = 0xFFFFFFFFu;
    // The preflight type advertises VK_MEMORY_PROPERTY_HOST_CACHED_BIT.
    bool host_memory_cached = false;
    std::string notes;            // e.g. why discovery failed
    // Enumeration ordinal of the physical device selected by this instance.
    // Re-enumerating after a hardware change may assign a different ordinal.
    uint32_t physical_device_index = UINT32_MAX;
};

// Host<->device accounting for the existing P1 frontend. Every value is
// incremented from real command recording or a real copy in
// src/vulkan/vulkan_frontend.cpp; nothing here is estimated.
struct HostDeviceCounters {
    uint64_t dispatches = 0;
    uint64_t submits = 0;
    uint64_t queue_waits = 0;
    uint64_t host_copy_calls = 0;
    uint64_t host_write_bytes = 0;   // host writes into host-visible memory
    uint64_t host_read_bytes = 0;    // host reads after the queue wait
};

// Input origin for a resident session (issue #420, milestone after #545).
//   HostUploaded   : each frame is copied from a host pointer into the
//                    device-local input plane inside the batch.
//   DeviceResident : the caller states that the frame is already produced in
//                    the resident input plane (e.g. a previous encoder stage).
//                    No upload happens and none is counted.
enum class InputDomain { HostUploaded, DeviceResident };

// Fixed geometry and diagnostic policy for one resident session. A session
// allocates its device-local storage once; the geometry is validated against
// the physical device limits before anything is allocated.
struct ResidentConfig {
    int width = 0;               // even, >= 128
    int height = 0;              // multiple of 8, >= 24
    int frames = 1;              // 1..64, compact frame offsets must meet device alignment
    InputDomain input = InputDomain::HostUploaded;
    bool download_color = false;  // diagnostic: copy Y/Cr/Cb back in the batch
    bool download_bands = false;  // diagnostic: copy LL/LH/HL/HH back
};

// Measured accounting for a resident session, cumulative since creation.
// `device_bytes` is the sum of the real allocations' VkMemoryRequirements,
// not a guess from the geometry.
struct ResidentStats {
    uint64_t dispatches = 0;
    uint64_t submits = 0;
    uint64_t queue_waits = 0;
    uint64_t host_copy_calls = 0;
    uint64_t host_write_bytes = 0;      // host writes into the staging buffer
    uint64_t host_transfer_bytes = 0;   // explicit host->device copies
    uint64_t host_read_bytes = 0;       // host reads after the batch
    uint64_t device_bytes = 0;
    uint64_t staging_bytes = 0;
    uint64_t diagnostic_bytes_staged = 0;  // recorded read-back copies
    bool device_local = false;   // every resident buffer uses non-host-visible DEVICE_LOCAL memory
    double gpu_batch_ns = -1.0;  // timestamp window of the last batch
};

// Query without creating a device. Never throws.
DeviceInfo DiscoverDevice();

// Human-readable name for DeviceInfo::device_type ("discrete-gpu" etc.).
const char* DeviceTypeName(uint32_t device_type);

// Returns true when a Vulkan compute device can actually be created.
bool IsAvailable();

// Throws std::runtime_error with a precise message when Vulkan is unavailable.
//
// Bit-exactness contract: every method reproduces the CPU reference in
// src/cpu/filmscan3_frontend.cpp / src/cpu/wavelet_cpu.cpp exactly - no
// floating-point tolerance, no nearest rounding. Planes are int16_t with an
// explicit stride in elements; padding elements are written deterministically
// (see the implementation) so that a full-buffer comparison is meaningful.
class VulkanFrontend {
public:
    VulkanFrontend();
    // Optional physical-device enumeration index for reproducible hardware runs.
    // UINT32_MAX uses the default preference. Other indices never fall back.
    explicit VulkanFrontend(uint32_t physical_device_index);
    bool is_hardware_gpu() const noexcept;
    uint64_t completed_dispatches() const noexcept;
    ~VulkanFrontend();
    VulkanFrontend(const VulkanFrontend&) = delete;
    VulkanFrontend& operator=(const VulkanFrontend&) = delete;

    const DeviceInfo& info() const noexcept { return info_; }

    // Frozen BGRA8 -> CG709 Y/Cr/Cb p10 conversion.
    //   data     : top-down BGRA8 bytes, row stride `stride` bytes (>= width*4)
    //   bytes    : total size of `data`
    //   y/cr/cb  : int16_t planes; Y is width x height, Cr/Cb are (width/2) x height
    // A read of source row `height-1-y` for output row `y` is part of the contract.
    void ConvertBgra(const uint8_t* data, std::size_t bytes,
                     int width, int height, std::size_t stride,
                     int16_t* y, int y_stride,
                     int16_t* cr, int16_t* cb, int c_stride);

    // Production 1D horizontal 2-6 forward wavelet (prescale=0 branch of
    // ForwardLevel), matching HyperCine_ForwardHorizontal26_CPU bit for bit.
    void ForwardHorizontal26(const int16_t* src, int width, int height, int src_stride,
                             int16_t* low, int low_stride,
                             int16_t* high, int high_stride);

    // Production 1D vertical 2-6 forward wavelet, matching
    // HyperCine_ForwardVertical26_CPU bit for bit. Together with the horizontal
    // pass this reproduces the four L1 subbands LL/LH/HL/HH of ForwardLevel
    // (prescale=0) exactly.
    void ForwardVertical26(const int16_t* src, int width, int height, int src_stride,
                           int16_t* low, int low_stride,
                           int16_t* high, int high_stride);

    // Build fingerprint of the compiled shaders ("shader <id> fnv1a64 <hex>"),
    // for the validation report.
    std::string ShaderFingerprint() const;

    // GPU time (nanoseconds) of the most recent dispatch from VkQueryPool
    // timestamps where supported; -1 when unavailable. Kernel window only:
    // excludes the host->device upload and device->host download.
    double last_dispatch_gpu_ns() const;

    // Counters of the P1 calls above (see HostDeviceCounters).
    const HostDeviceCounters& counters() const;
    void ResetCounters();

    // Resident, batched color -> L1 wavelet chaining (issue #420 milestone
    // "resident buffers and batching"). Allocates device-local storage for
    // `cfg.frames` frames once. Throws std::runtime_error with a precise
    // reason when the geometry, frame count or a per-buffer/total resource
    // limit is refused - never falls back to CPU and never silently resizes.
    class ResidentSession;
    std::unique_ptr<ResidentSession> CreateResidentSession(const ResidentConfig& cfg);

private:
    friend standalone::WaveletLevel ForwardLevel26(VulkanFrontend&, const standalone::Plane&, int);
    void forward_horizontal(const int16_t*, int, int, int, int16_t*, int, int16_t*, int, int prescale);

    friend standalone::Plane InverseSpatial26(VulkanFrontend&, const standalone::WaveletLevel&);
    struct Impl;
    std::shared_ptr<Impl> impl_;
    DeviceInfo info_;

    friend standalone::Plane InverseSpatial26(VulkanFrontend&, const standalone::WaveletLevel&,
                                               InverseMode);
};

// One resident session: color -> L1 horizontal -> L1 vertical for a fixed
// geometry, every frame in one command buffer, one queue submit and one wait.
// Buffers are device-local when the device exposes such a memory type; on a
// host-visible-only device (e.g. a CPU Vulkan device) they are host memory and
// stats().device_local reports false instead of claiming otherwise. All work
// and read-back require a live, usable owning frontend. A device loss on that
// frontend also disables every resident session it owns.
class VulkanFrontend::ResidentSession {
public:
    ~ResidentSession();
    ResidentSession(const ResidentSession&) = delete;
    ResidentSession& operator=(const ResidentSession&) = delete;

    const ResidentConfig& config() const noexcept;
    const ResidentStats& stats() const noexcept;

    // Packs one BGRA8 frame (row stride `stride` bytes, `bytes` total) into the
    // staging plane (also used to seed DeviceResident input). The active part
    // of the last row must fit. Refusal preserves prior uploads and counters.
    void UploadColorFrame(int frame, const uint8_t* data, std::size_t bytes,
                          std::size_t stride);

    // Copies the staged frames into the resident device-local input plane with
    // one submit and one wait. Required for InputDomain::DeviceResident, where
    // RunBatch() must not perform any host upload: this call is the one-time
    // seed and its counters are reported separately from the batch.
    void SeedResidentInput();

    // Records and submits the whole batch. Every configured frame must have
    // been uploaded (HostUploaded) or be declared resident. Diagnostic
    // downloads are recorded in the same submission.
    void RunBatch();

    // Diagnostic read-back of a frame, valid after RunBatch() and only when
    // the matching download_* flag is set. Bands are (width/2) x (height/2).
    // Pitches count int16_t elements and must cover an active row (width
    // for Y, width/2 otherwise). Padding is untouched. Check every pitch
    // before writing any destination or updating statistics.
    void DownloadColor(int frame, int16_t* y, int y_stride,
                       int16_t* cr, int16_t* cb, int c_stride);
    void DownloadBands(int frame, int16_t* ll, int16_t* lh,
                       int16_t* hl, int16_t* hh, int band_stride);

private:
    friend class VulkanFrontend;
    ResidentSession(const std::shared_ptr<Impl>& owner, const ResidentConfig& cfg);
    struct State;
    State* st_ = nullptr;
};

}} // namespace hypercine::vulkan

#endif // HYPERCINE_VULKAN_FRONTEND_H
