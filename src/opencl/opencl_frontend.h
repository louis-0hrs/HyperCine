// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#ifndef HYPERCINE_INTERNAL_OPENCL_FRONTEND_H
#define HYPERCINE_INTERNAL_OPENCL_FRONTEND_H
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

namespace hypercine { namespace opencl {

// Device class a caller requires. No policy falls back to the scalar CPU
// implementation; PreferGpu only falls back from a GPU to another OpenCL device.
enum class DevicePolicy { PreferGpu, GpuOnly, CpuOnly };

// Human-readable identity of the discovered device and its ICD platform. No
// OpenCL handle is exposed.
struct DeviceInfo {
    bool available = false;
    bool is_gpu = false;
    std::uint32_t platform_index = 0;
    std::uint32_t device_index = 0;
    std::string device_name, platform_name, platform_version, platform_vendor;
    std::string driver_version, device_version, device_vendor, opencl_c_version;
    std::string device_type;       // "gpu", "cpu", "accelerator", "default" or a combination
    std::uint32_t vendor_id = 0;
    std::uint32_t max_compute_units = 0;
    std::uint64_t global_mem_bytes = 0;
    std::uint64_t max_alloc_bytes = 0;
    std::uint64_t local_mem_bytes = 0;
    std::size_t max_work_group_size = 0;
    std::string notes;             // why discovery failed, or the selection policy
};

// Queries without creating a context. Never throws.
DeviceInfo DiscoverDevice(DevicePolicy policy = DevicePolicy::GpuOnly);

// Live resource accounting for one frontend. buffers_live and bytes_live return
// to zero after each stage call (including a call that throws); peak_bytes is the
// high-water mark of one call. These are measured counters, not estimates.
struct ResourceCounters {
    unsigned buffers_live = 0;
    unsigned buffers_created = 0;
    std::size_t bytes_live = 0;
    std::size_t peak_bytes = 0;
    std::uint64_t dispatches = 0;
    std::uint64_t reads = 0;
#if defined(__APPLE__)
    // Successful CL_MEM_COPY_HOST_PTR uploads without host repacking and
    // completed reads to unpublished session planes. Neither is zero-copy.
    std::uint64_t direct_uploads = 0, direct_upload_bytes = 0;
    std::uint64_t private_reads = 0, private_read_bytes = 0;
#endif
};

// Thin RAII owner of the discovered device, its in-order command queue, one
// program built at construction and its two kernels. The default policy is
// GpuOnly: a default-constructed frontend requires a real OpenCL GPU.
class OpenCLFrontend {
public:
    explicit OpenCLFrontend(DevicePolicy policy = DevicePolicy::GpuOnly);
    ~OpenCLFrontend();
    OpenCLFrontend(const OpenCLFrontend&) = delete;
    OpenCLFrontend& operator=(const OpenCLFrontend&) = delete;
    const DeviceInfo& info() const noexcept;
    std::string KernelFingerprint() const;
    std::string BuildLog() const;
    ResourceCounters resources() const noexcept;
    std::uint64_t dispatch_count() const noexcept;
    // Test seam: fail once immediately before the final blocking read of the
    // next otherwise valid stage. The previous reads must have succeeded.
    // Any read failure poisons this instance; create a new one to recover.
    void fail_next_final_read_for_testing();
#if defined(__APPLE__)
    // Fail after copying the final map into private staging. The scoped
    // mapping still has to unmap and no caller output may be published.
    void fail_next_final_unmap_for_testing();
#endif
    std::uint64_t successful_read_count() const noexcept;
    std::uint64_t injected_failure_count() const noexcept;
    bool poisoned() const noexcept;
    // All output strides are in int16 elements. Caller owns sufficient storage;
    // only active samples are written, and padding remains unchanged.
    // Throws std::invalid_argument for unusable geometry, pointers or strides,
    // std::length_error for extent/budget exhaustion, std::runtime_error for a
    // failed OpenCL call or reuse after a read failure.
    void ConvertBgra(const std::uint8_t* data, std::size_t bytes, int width, int height,
                     std::size_t stride, std::int16_t* y, int y_stride,
                     std::int16_t* cr, std::int16_t* cb, int c_stride);
    // Prescale 2 rounds each highpass tap and the lowpass pair sum separately.
    // The other horizontal stages and all vertical stages are unscaled.
    void ForwardHorizontal26(const std::int16_t* src, int width, int height, int src_stride,
                             std::int16_t* low, int low_stride,
                             std::int16_t* high, int high_stride, int prescale = 0);
    void ForwardVertical26(const std::int16_t* src, int width, int height, int src_stride,
                           std::int16_t* low, int low_stride,
                           std::int16_t* high, int high_stride);
private:
    // Only the adapter can mark its own local planes as unpublished.
    // The callable stage API always preserves caller buffers on failure.
    friend class FilmScanFrontend;
    enum class Destination { Caller, PendingSession };
    void convert(Destination, const std::uint8_t*, std::size_t, int, int, std::size_t,
                 std::int16_t*, int, std::int16_t*, std::int16_t*, int);
    void horizontal(Destination, const std::int16_t*, int, int, int, std::int16_t*, int,
                    std::int16_t*, int, int);
    void vertical(Destination, const std::int16_t*, int, int, int, std::int16_t*, int,
                  std::int16_t*, int);
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
}}
#endif
