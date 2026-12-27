// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "metal_inverse.h"
#include "inverse26_contract.h"
#include "inverse26_msl.h"

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>

namespace hypercine::detail {
namespace {

std::atomic<int> g_force_unavailable{0};
thread_local std::string g_last_error;

void SetError(const char* message) { g_last_error = message ? message : ""; }

struct Args {
    uint32_t width;
    uint32_t height;
    uint32_t low_stride;
    uint32_t high_stride;
    uint32_t dst_stride;
};

struct Pipelines {
    id<MTLDevice> device = nil;
    id<MTLCommandQueue> queue = nil;
    id<MTLComputePipelineState> vertical = nil;
    id<MTLComputePipelineState> horizontal = nil;
    std::string name;
    std::string error;
};

Pipelines Compile() {
    Pipelines out;
    @autoreleasepool {
        out.device = MTLCreateSystemDefaultDevice();
        if (!out.device) {
            out.error = "No Metal device";
            return out;
        }
        out.name = [out.device.name UTF8String];
        out.queue = [out.device newCommandQueue];
        if (!out.queue) {
            out.error = "No Metal command queue";
            out.device = nil;
            return out;
        }
        NSError* error = nil;
        MTLCompileOptions* options = [MTLCompileOptions new];
        if (@available(macOS 15.0, *)) options.mathMode = MTLMathModeSafe;
        id<MTLLibrary> library = [out.device newLibraryWithSource:[NSString stringWithUTF8String:kInverse26Msl]
                                                          options:options
                                                            error:&error];
        if (!library) {
            out.error = std::string("Inverse MSL compilation failed") +
                        (error ? std::string(": ") + [[error localizedDescription] UTF8String] : "");
            out.device = nil;
            return out;
        }
        auto make = [&](NSString* name) -> id<MTLComputePipelineState> {
            id<MTLFunction> function = [library newFunctionWithName:name];
            if (!function) {
                out.error = "Missing Metal inverse function";
                return nil;
            }
            id<MTLComputePipelineState> state =
                [out.device newComputePipelineStateWithFunction:function error:&error];
            if (!state) {
                out.error = std::string("Metal inverse pipeline failed") +
                            (error ? std::string(": ") + [[error localizedDescription] UTF8String] : "");
            }
            return state;
        };
        out.vertical = make(@"inverse_vertical26");
        out.horizontal = make(@"inverse_horizontal26");
        if (!out.vertical || !out.horizontal) out.device = nil;
    }
    return out;
}

const Pipelines& Library() {
    static const Pipelines pipelines = Compile();
    return pipelines;
}

id<MTLBuffer> StagedBuffer(id<MTLDevice> device, const int16_t* source, int rows, int columns,
                           int stride, std::size_t bytes) {
    id<MTLBuffer> buffer = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    if (buffer) {
        StageActiveRows(static_cast<int16_t*>(buffer.contents), source, rows, columns, stride);
    }
    return buffer;
}

HyperCineStatus Dispatch1D(InverseKind kind, const int16_t* low, int low_stride, const int16_t* high,
                           int high_stride, int width, int height, int16_t* dst, int dst_stride) {
    SetError("");
    if (Reject1D(kind, low, low_stride, high, high_stride, width, height, dst, dst_stride)) {
        SetError("invalid argument");
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
    if (g_force_unavailable.load(std::memory_order_relaxed)) {
        SetError("Metal inverse forced unavailable");
        return HYPERCINE_STATUS_NOT_SUPPORTED;
    }
    const Pipelines& gpu = Library();
    if (!gpu.device || !gpu.queue || !gpu.vertical || !gpu.horizontal) {
        SetError(gpu.error.empty() ? "No Metal device" : gpu.error.c_str());
        return HYPERCINE_STATUS_NOT_SUPPORTED;
    }
    const int out_width = kind == InverseKind::Vertical ? width : width * 2;
    const int out_rows = kind == InverseKind::Vertical ? height * 2 : height;
    const std::size_t low_bytes = ActiveBytes(height, width);
    const std::size_t high_bytes = ActiveBytes(height, width);
    const std::size_t dst_bytes = ActiveBytes(out_rows, out_width);
    if (low_bytes > gpu.device.maxBufferLength || high_bytes > gpu.device.maxBufferLength ||
        dst_bytes > gpu.device.maxBufferLength) {
        SetError("Metal buffer capacity exceeded");
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    }
    @autoreleasepool {
        id<MTLBuffer> low_buf = StagedBuffer(gpu.device, low, height, width, low_stride, low_bytes);
        id<MTLBuffer> high_buf = StagedBuffer(gpu.device, high, height, width, high_stride, high_bytes);
        id<MTLBuffer> dst_buf = [gpu.device newBufferWithLength:dst_bytes
                                                        options:MTLResourceStorageModeShared];
        if (!low_buf || !high_buf || !dst_buf) {
            SetError("Metal buffer allocation failed");
            return HYPERCINE_STATUS_OUT_OF_MEMORY;
        }
        id<MTLCommandBuffer> command = [gpu.queue commandBuffer];
        id<MTLComputeCommandEncoder> encoder = command ? [command computeCommandEncoder] : nil;
        if (!command || !encoder) {
            SetError("Metal command allocation failed");
            return HYPERCINE_STATUS_NOT_SUPPORTED;
        }
        id<MTLComputePipelineState> pipeline = kind == InverseKind::Vertical ? gpu.vertical : gpu.horizontal;
        Args args{static_cast<uint32_t>(width), static_cast<uint32_t>(height),
                  static_cast<uint32_t>(width), static_cast<uint32_t>(width),
                  static_cast<uint32_t>(out_width)};
        [encoder setComputePipelineState:pipeline];
        [encoder setBuffer:low_buf offset:0 atIndex:0];
        [encoder setBuffer:high_buf offset:0 atIndex:1];
        [encoder setBuffer:dst_buf offset:0 atIndex:2];
        [encoder setBytes:&args length:sizeof(args) atIndex:3];
        const NSUInteger tx = std::min<NSUInteger>(pipeline.threadExecutionWidth, 32);
        const NSUInteger ty = std::min<NSUInteger>(8, pipeline.maxTotalThreadsPerThreadgroup / tx);
        const int grid_x = width;
        const int grid_y = height;
        [encoder dispatchThreads:MTLSizeMake(grid_x, grid_y, 1)
           threadsPerThreadgroup:MTLSizeMake(tx, ty ? ty : 1, 1)];
        [encoder endEncoding];
        [command commit];
        [command waitUntilCompleted];
        if (command.status != MTLCommandBufferStatusCompleted) {
            SetError("Metal inverse command failed");
            return HYPERCINE_STATUS_NOT_SUPPORTED;
        }
        PublishActiveRows(dst, static_cast<const int16_t*>(dst_buf.contents), out_rows, out_width, dst_stride);
    }
    return HYPERCINE_STATUS_SUCCESS;
}

}  // namespace

bool MetalInverseDevicePresent() {
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        return device != nil;
    }
}

const char* MetalInverseDeviceName() {
    const Pipelines& gpu = Library();
    return gpu.name.c_str();
}

const char* MetalInverseLastError() { return g_last_error.c_str(); }

void MetalInverseTestForceUnavailable(bool force) {
    g_force_unavailable.store(force ? 1 : 0, std::memory_order_relaxed);
}

HyperCineStatus MetalInverseVertical26(const int16_t* lowpass, int low_stride, const int16_t* highpass,
                                       int high_stride, int width, int height, int16_t* dst, int dst_stride) {
    return Dispatch1D(InverseKind::Vertical, lowpass, low_stride, highpass, high_stride, width, height, dst, dst_stride);
}

HyperCineStatus MetalInverseHorizontal26(const int16_t* lowpass, int low_stride, const int16_t* highpass,
                                         int high_stride, int width, int height, int16_t* dst, int dst_stride) {
    return Dispatch1D(InverseKind::Horizontal, lowpass, low_stride, highpass, high_stride, width, height, dst, dst_stride);
}

HyperCineStatus MetalInverseSpatial2D(const int16_t* ll, int ll_stride, const int16_t* lh, int lh_stride,
                                      const int16_t* hl, int hl_stride, const int16_t* hh, int hh_stride,
                                      int subband_width, int subband_height, int16_t* dst, int dst_stride) {
    SetError("");
    if (!ll || !lh || !hl || !hh || !dst || subband_width < 3 || subband_height < 3 ||
        subband_width > (std::numeric_limits<int>::max)() / 2 ||
        subband_height > (std::numeric_limits<int>::max)() / 2) {
        SetError("invalid argument");
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
    const int recon_h = subband_height * 2;
    const int recon_w = subband_width * 2;
    if (!ExtentFits(subband_width, subband_height, ll_stride) ||
        !ExtentFits(subband_width, subband_height, lh_stride) ||
        !ExtentFits(subband_width, subband_height, hl_stride) ||
        !ExtentFits(subband_width, subband_height, hh_stride) ||
        !ExtentFits(recon_w, recon_h, dst_stride) ||
        !IndexFits(subband_height, ll_stride, subband_width) ||
        !IndexFits(subband_height, lh_stride, subband_width) ||
        !IndexFits(subband_height, hl_stride, subband_width) ||
        !IndexFits(subband_height, hh_stride, subband_width) ||
        !IndexFits(recon_h, dst_stride, recon_w)) {
        SetError("invalid argument");
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
    if (g_force_unavailable.load(std::memory_order_relaxed)) {
        SetError("Metal inverse forced unavailable");
        return HYPERCINE_STATUS_NOT_SUPPORTED;
    }
    const Pipelines& gpu = Library();
    if (!gpu.device || !gpu.queue || !gpu.vertical || !gpu.horizontal) {
        SetError(gpu.error.empty() ? "No Metal device" : gpu.error.c_str());
        return HYPERCINE_STATUS_NOT_SUPPORTED;
    }
    const int mid_stride = subband_width;
    const std::size_t band_bytes = ActiveBytes(subband_height, subband_width);
    const std::size_t lh_bytes = ActiveBytes(subband_height, subband_width);
    const std::size_t hl_bytes = ActiveBytes(subband_height, subband_width);
    const std::size_t hh_bytes = ActiveBytes(subband_height, subband_width);
    const std::size_t mid_bytes = ActiveBytes(recon_h, mid_stride);
    const std::size_t dst_bytes = ActiveBytes(recon_h, recon_w);
    const std::size_t limit = gpu.device.maxBufferLength;
    if (band_bytes > limit || lh_bytes > limit || hl_bytes > limit || hh_bytes > limit || mid_bytes > limit ||
        dst_bytes > limit) {
        SetError("Metal buffer capacity exceeded");
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    }
    // Tight intermediate planes match the scalar temps: saturated S16, stride = width.
    @autoreleasepool {
        id<MTLBuffer> ll_buf = StagedBuffer(gpu.device, ll, subband_height, subband_width, ll_stride, band_bytes);
        id<MTLBuffer> hl_buf =
            StagedBuffer(gpu.device, hl, subband_height, subband_width, hl_stride, hl_bytes);
        id<MTLBuffer> lh_buf =
            StagedBuffer(gpu.device, lh, subband_height, subband_width, lh_stride, lh_bytes);
        id<MTLBuffer> hh_buf =
            StagedBuffer(gpu.device, hh, subband_height, subband_width, hh_stride, hh_bytes);
        id<MTLBuffer> mid_low = [gpu.device newBufferWithLength:mid_bytes options:MTLResourceStorageModeShared];
        id<MTLBuffer> mid_high = [gpu.device newBufferWithLength:mid_bytes options:MTLResourceStorageModeShared];
        id<MTLBuffer> dst_buf = [gpu.device newBufferWithLength:dst_bytes
                                                         options:MTLResourceStorageModeShared];
        if (!ll_buf || !hl_buf || !lh_buf || !hh_buf || !mid_low || !mid_high || !dst_buf) {
            SetError("Metal buffer allocation failed");
            return HYPERCINE_STATUS_OUT_OF_MEMORY;
        }
        id<MTLCommandBuffer> command = [gpu.queue commandBuffer];
        if (!command) {
            SetError("Metal command allocation failed");
            return HYPERCINE_STATUS_NOT_SUPPORTED;
        }
        auto dispatch_vertical = [&](id<MTLBuffer> low, id<MTLBuffer> high, id<MTLBuffer> out) -> bool {
            id<MTLComputeCommandEncoder> encoder = [command computeCommandEncoder];
            if (!encoder) return false;
            Args args{static_cast<uint32_t>(subband_width), static_cast<uint32_t>(subband_height),
                      static_cast<uint32_t>(subband_width), static_cast<uint32_t>(subband_width),
                      static_cast<uint32_t>(mid_stride)};
            [encoder setComputePipelineState:gpu.vertical];
            [encoder setBuffer:low offset:0 atIndex:0];
            [encoder setBuffer:high offset:0 atIndex:1];
            [encoder setBuffer:out offset:0 atIndex:2];
            [encoder setBytes:&args length:sizeof(args) atIndex:3];
            const NSUInteger tx = std::min<NSUInteger>(gpu.vertical.threadExecutionWidth, 32);
            const NSUInteger ty = std::min<NSUInteger>(8, gpu.vertical.maxTotalThreadsPerThreadgroup / tx);
            [encoder dispatchThreads:MTLSizeMake(subband_width, subband_height, 1)
               threadsPerThreadgroup:MTLSizeMake(tx, ty ? ty : 1, 1)];
            [encoder endEncoding];
            return true;
        };
        if (!dispatch_vertical(ll_buf, hl_buf, mid_low) ||
            !dispatch_vertical(lh_buf, hh_buf, mid_high)) {
            SetError("Metal vertical encoder allocation failed");
            return HYPERCINE_STATUS_NOT_SUPPORTED;
        }
        id<MTLComputeCommandEncoder> encoder = [command computeCommandEncoder];
        if (!encoder) {
            SetError("Metal horizontal encoder allocation failed");
            return HYPERCINE_STATUS_NOT_SUPPORTED;
        }
        Args args{static_cast<uint32_t>(subband_width), static_cast<uint32_t>(recon_h),
                  static_cast<uint32_t>(mid_stride), static_cast<uint32_t>(mid_stride),
                  static_cast<uint32_t>(recon_w)};
        [encoder setComputePipelineState:gpu.horizontal];
        [encoder setBuffer:mid_low offset:0 atIndex:0];
        [encoder setBuffer:mid_high offset:0 atIndex:1];
        [encoder setBuffer:dst_buf offset:0 atIndex:2];
        [encoder setBytes:&args length:sizeof(args) atIndex:3];
        const NSUInteger tx = std::min<NSUInteger>(gpu.horizontal.threadExecutionWidth, 32);
        const NSUInteger ty = std::min<NSUInteger>(8, gpu.horizontal.maxTotalThreadsPerThreadgroup / tx);
        [encoder dispatchThreads:MTLSizeMake(subband_width, recon_h, 1)
           threadsPerThreadgroup:MTLSizeMake(tx, ty ? ty : 1, 1)];
        [encoder endEncoding];
        [command commit];
        [command waitUntilCompleted];
        if (command.status != MTLCommandBufferStatusCompleted) {
            SetError("Metal inverse command failed");
            return HYPERCINE_STATUS_NOT_SUPPORTED;
        }
        PublishActiveRows(dst, static_cast<const int16_t*>(dst_buf.contents), recon_h, recon_w, dst_stride);
    }
    return HYPERCINE_STATUS_SUCCESS;
}

}  // namespace hypercine::detail
