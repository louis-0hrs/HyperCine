// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Portable public interface for the optional OpenCL compute frontend (#421).
//
// This header deliberately does NOT include <CL/cl.h> or any other OpenCL
// header, and the implementation does not link libOpenCL: the ICD loader is
// resolved at runtime. A host without the OpenCL SDK therefore still configures
// and builds with HYPERCINE_ENABLE_OPENCL=ON, and a host without an OpenCL
// implementation still links; discovery then reports the reason instead of
// aborting at load time.
//
// Scope is the P1 stage frontend only: device/queue discovery, the frozen
// BGRA8 -> CG709 Y/Cr/Cb p10 color conversion, and the 2-6 forward
// horizontal/vertical wavelet stages. Three-level sessions, quantization,
// entropy, packet writing, the six quality profiles and external decoder
// qualification are NOT part of this interface.

#ifndef HYPERCINE_OPENCL_FRONTEND_H
#define HYPERCINE_OPENCL_FRONTEND_H

#include <cstddef>
#include <cstdint>
#include <string>

namespace hypercine {
namespace opencl {

// Which device class a caller requires. PreferGpu falls back to a CPU device
// only when no GPU device exists; GpuOnly and CpuOnly never fall back, so an
// unavailable requested class is an explicit refusal.
enum class DevicePolicy { PreferGpu, GpuOnly, CpuOnly };

// Human-readable identity of the discovered device and its ICD platform. No
// OpenCL handle is exposed.
struct DeviceInfo {
    bool available = false;
    std::uint32_t platform_index = 0;
    std::uint32_t device_index = 0;
    std::string platform_name;
    std::string platform_version;
    std::string platform_vendor;
    std::string device_name;
    std::string device_version;
    std::string driver_version;
    std::string device_vendor;
    std::string opencl_c_version;
    std::string device_type;       // "gpu", "cpu", "accelerator", "custom" or a combination
    std::uint32_t vendor_id = 0;
    std::uint32_t max_compute_units = 0;
    std::uint64_t global_mem_bytes = 0;
    std::uint64_t max_alloc_bytes = 0;
    std::uint64_t local_mem_bytes = 0;
    std::size_t max_work_group_size = 0;
    std::string notes;             // why discovery failed, or the selection policy
};

// Queries without creating a context. Never throws.
DeviceInfo DiscoverDevice(DevicePolicy policy = DevicePolicy::PreferGpu);

// True only when a context and command queue could actually be created.
bool IsAvailable();

// Live resource accounting for one frontend. `buffers_live` and `bytes_live`
// return to zero after each stage call; `peak_bytes` records the high-water
// mark of one call. These are measured counters, not estimates.
struct ResourceCounters {
    unsigned buffers_live = 0;
    unsigned buffers_created = 0;
    std::size_t bytes_live = 0;
    std::size_t peak_bytes = 0;
    unsigned dispatches = 0;
    unsigned reads = 0;
};

// Thin RAII owner of the discovered device, its in-order command queue, one
// program built at construction and its three kernels.
//
// Bit-exactness contract: every stage reproduces the SDK-free CPU reference
// (src/cpu/filmscan3_frontend.cpp, src/cpu/wavelet_cpu.cpp) exactly -- integer
// arithmetic only, no tolerance. Only active width/height elements are read
// from inputs and written to outputs; padding and guard zones are untouched.
// Every failure throws; this class never falls back to the CPU.
class OpenClFrontend {
public:
    // Throws std::runtime_error when the loader, a device, the context, the
    // queue, the program build or a kernel is unavailable.
    OpenClFrontend();
    explicit OpenClFrontend(DevicePolicy policy);
    ~OpenClFrontend();
    OpenClFrontend(const OpenClFrontend&) = delete;
    OpenClFrontend& operator=(const OpenClFrontend&) = delete;

    const DeviceInfo& info() const noexcept { return info_; }

    // Frozen BGRA8 -> CG709 Y/Cr/Cb p10 conversion.
    //   data   : top-down BGRA8 bytes, row stride `stride` bytes (>= width*4)
    //   bytes  : total size of `data`
    //   y      : width x height, stride y_stride int16 elements
    //   cr/cb  : (width/2) x height, stride c_stride int16 elements
    // Output row `y` is produced from source row `height-1-y`, as in the CPU
    // reference. Throws std::invalid_argument for unusable arguments and
    // std::length_error when an extent exceeds the bounded plane budget or the
    // device's maximum allocation.
    void ConvertBgra(const std::uint8_t* data, std::size_t bytes,
                     int width, int height, std::size_t stride,
                     std::int16_t* y, int y_stride,
                     std::int16_t* cr, std::int16_t* cb, int c_stride);

    // 2-6 forward horizontal wavelet, prescale 0 branch of ForwardLevel.
    void ForwardHorizontal26(const std::int16_t* src, int width, int height, int src_stride,
                             std::int16_t* low, int low_stride,
                             std::int16_t* high, int high_stride);

    // 2-6 forward vertical wavelet. Together with the horizontal pass this
    // reproduces the four L1 subbands LL/LH/HL/HH of ForwardLevel(..., 0).
    void ForwardVertical26(const std::int16_t* src, int width, int height, int src_stride,
                           std::int16_t* low, int low_stride,
                           std::int16_t* high, int high_stride);

    // Build fingerprint of the compiled kernels: FNV-1a 64 over the exact
    // program source plus device/driver/options identity, for the report.
    std::string KernelFingerprint() const;

    // Build log of the most recent program build, trimmed; may be empty.
    std::string BuildLog() const;

    ResourceCounters resources() const noexcept;

private:
    struct Impl;
    Impl* impl_ = nullptr;
    DeviceInfo info_;
};

} // namespace opencl
} // namespace hypercine

#endif // HYPERCINE_OPENCL_FRONTEND_H
