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
struct DeviceInfo {
    bool available = false;
    bool is_gpu = false;
    std::string device_name, platform_name, driver_version, device_version, opencl_c_version, notes;
};
DeviceInfo DiscoverDevice(bool gpu_required = true);
class OpenCLFrontend {
public:
    explicit OpenCLFrontend(bool gpu_required = true);
    ~OpenCLFrontend();
    OpenCLFrontend(const OpenCLFrontend&) = delete;
    OpenCLFrontend& operator=(const OpenCLFrontend&) = delete;
    const DeviceInfo& info() const noexcept;
    uint64_t dispatch_count() const noexcept;
    // All output strides are in int16 elements. Caller owns sufficient storage;
    // only active samples are written, and padding remains unchanged.
    void ConvertBgra(const uint8_t* data, std::size_t bytes, int width, int height,
                     std::size_t stride, int16_t* y, int y_stride,
                     int16_t* cr, int16_t* cb, int c_stride);
    void ForwardHorizontal26(const int16_t* src, int width, int height, int src_stride,
                             int16_t* low, int low_stride, int16_t* high, int high_stride);
    void ForwardVertical26(const int16_t* src, int width, int height, int src_stride,
                           int16_t* low, int low_stride, int16_t* high, int high_stride);
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
}}
#endif
