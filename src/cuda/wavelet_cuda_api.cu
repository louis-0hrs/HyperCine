// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "hypercine/wavelet.h"
#include "wavelet_cuda_internal.h"
#include "wavelet_cuda_common.cuh"
#include "cuda_device_query.cuh"
#include "cuda_fault_injection.h"
#include <cuda_runtime.h>
#include <string.h>
#include <cstddef>
#include <limits>

namespace {

namespace cuda_test = hypercine::cuda_test;

// Match the scalar CPU plane-extent preflight so very large dimensions and
// strides are rejected before any int row offset, launch grid or allocation.
bool CudaPlaneExtentFits(int columns, int rows, int stride) noexcept {
    if (columns <= 0 || rows <= 0 || stride < columns) return false;
    constexpr auto int_limit =
        static_cast<std::size_t>((std::numeric_limits<int>::max)());
    constexpr auto pointer_limit = static_cast<std::size_t>(
        (std::numeric_limits<std::ptrdiff_t>::max)()) / sizeof(int16_t);
    constexpr auto limit = int_limit < pointer_limit ? int_limit : pointer_limit;
    return static_cast<std::size_t>(columns) <= limit &&
        static_cast<std::size_t>(rows - 1) <=
            (limit - static_cast<std::size_t>(columns)) /
                static_cast<std::size_t>(stride);
}

struct ScopedDeviceBuffer {
    int16_t* ptr = nullptr;
    cudaStream_t stream = nullptr;
    bool is_async = false;

    ScopedDeviceBuffer(size_t elements, cudaStream_t s) : stream(s) {
        size_t bytes = elements * sizeof(int16_t);
        cudaError_t err = cuda_test::MallocAsync(&ptr, bytes, s);
        if (err == cudaSuccess) {
            is_async = true;
        } else {
            (void)cudaGetLastError(); // clear error
            err = cuda_test::Malloc(&ptr, bytes);
            is_async = false;
            if (err != cudaSuccess) (void)cudaGetLastError();
        }
    }

    ~ScopedDeviceBuffer() {
        if (ptr) {
            if (is_async) {
                (void)cuda_test::FreeAsync(ptr, stream);
            } else {
                (void)cuda_test::Free(ptr);
            }
        }
    }

    ScopedDeviceBuffer(const ScopedDeviceBuffer&) = delete;
    ScopedDeviceBuffer& operator=(const ScopedDeviceBuffer&) = delete;
    ScopedDeviceBuffer(ScopedDeviceBuffer&&) = delete;
    ScopedDeviceBuffer& operator=(ScopedDeviceBuffer&&) = delete;

    int16_t* get() const { return ptr; }
    bool valid() const { return ptr != nullptr; }
};

} // anonymous namespace

bool HyperCine_IsCUDAAvailable(void) {
    int device_count = 0;
    cudaError_t err = cudaGetDeviceCount(&device_count);
    if (err != cudaSuccess) {
        cudaGetLastError();
        return false;
    }
    return device_count > 0;
}

namespace {

void FillCommonDeviceInfo(const cudaDeviceProp& prop, HyperCineCUDADeviceInfo* info) {
    strncpy(info->device_name, prop.name, sizeof(info->device_name) - 1);
    info->device_name[sizeof(info->device_name) - 1] = '\0';
    info->major = prop.major;
    info->minor = prop.minor;
    info->multiprocessor_count = prop.multiProcessorCount;
    info->total_global_mem = prop.totalGlobalMem;
    int driver_version = 0, runtime_version = 0;
    cudaDriverGetVersion(&driver_version);
    cudaRuntimeGetVersion(&runtime_version);
    info->cuda_driver_version = driver_version;
    info->cuda_runtime_version = runtime_version;
}

}  // namespace

HyperCineStatus HyperCine_GetCUDADeviceInfo(HyperCineCUDADeviceInfo* info) {
    if (!info) return HYPERCINE_STATUS_INVALID_ARGUMENT;

    int device = 0;
    if (!HyperCineCudaActiveDevice(&device)) return HYPERCINE_STATUS_CUDA_ERROR;
    cudaDeviceProp prop;
    CUDA_CHECK(cudaGetDeviceProperties(&prop, device));

    memset(info, 0, sizeof(*info));
    FillCommonDeviceInfo(prop, info);

    return HYPERCINE_STATUS_SUCCESS;
}

HyperCineStatus HyperCine_GetCUDADeviceInfoEx(HyperCineCUDADeviceInfoEx* info) {
    if (!info) return HYPERCINE_STATUS_INVALID_ARGUMENT;

    int device = 0;
    if (!HyperCineCudaActiveDevice(&device)) return HYPERCINE_STATUS_CUDA_ERROR;
    cudaDeviceProp prop;
    CUDA_CHECK(cudaGetDeviceProperties(&prop, device));

    memset(info, 0, sizeof(*info));
    FillCommonDeviceInfo(prop, &info->base);
    memcpy(info->uuid, prop.uuid.bytes, sizeof(info->uuid));
    if (cudaDeviceGetPCIBusId(info->pci_bus_id, static_cast<int>(sizeof(info->pci_bus_id)), device) != cudaSuccess) {
        (void)cudaGetLastError();
        return HYPERCINE_STATUS_CUDA_ERROR;
    }

    return HYPERCINE_STATUS_SUCCESS;
}

HyperCineStatus HyperCine_ForwardHorizontal26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_low, int low_stride,
    int16_t* d_high, int high_stride,
    void* cuda_stream
) {
    if (!d_src || !d_low || !d_high) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height <= 0) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CudaPlaneExtentFits(width, height, src_stride) ||
        !CudaPlaneExtentFits(width / 2, height, low_stride) ||
        !CudaPlaneExtentFits(width / 2, height, high_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);

    if (backend == HYPERCINE_BACKEND_CUDA_OPTIMIZED) {
        return ForwardHorizontal26_Optimized(d_src, width, height, src_stride, d_low, low_stride, d_high, high_stride, stream);
    } else {
        return ForwardHorizontal26_Reference(d_src, width, height, src_stride, d_low, low_stride, d_high, high_stride, stream);
    }
}

HyperCineStatus HyperCine_ForwardVertical26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_low, int low_stride,
    int16_t* d_high, int high_stride,
    void* cuda_stream
) {
    if (!d_src || !d_low || !d_high) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (height < 6 || (height % 2) != 0 || width <= 0) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CudaPlaneExtentFits(width, height, src_stride) ||
        !CudaPlaneExtentFits(width, height / 2, low_stride) ||
        !CudaPlaneExtentFits(width, height / 2, high_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);

    if (backend == HYPERCINE_BACKEND_CUDA_OPTIMIZED) {
        return ForwardVertical26_Optimized(d_src, width, height, src_stride, d_low, low_stride, d_high, high_stride, stream);
    } else {
        return ForwardVertical26_Reference(d_src, width, height, src_stride, d_low, low_stride, d_high, high_stride, stream);
    }
}

HyperCineStatus HyperCine_ForwardSpatial2D_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_ll, int ll_stride,
    int16_t* d_lh, int lh_stride,
    int16_t* d_hl, int hl_stride,
    int16_t* d_hh, int hh_stride,
    void* cuda_stream
) {
    if (!d_src || !d_ll || !d_lh || !d_hl || !d_hh) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height < 6 || (height % 2) != 0) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int half_w = width / 2;
    const int half_h = height / 2;
    if (!CudaPlaneExtentFits(width, height, src_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, ll_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, lh_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, hl_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, hh_stride) ||
        !CudaPlaneExtentFits(half_w, height, half_w)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);
    const size_t intermediate_elements = static_cast<size_t>(half_w) * height;

    ScopedDeviceBuffer d_horiz_low(intermediate_elements, stream);
    ScopedDeviceBuffer d_horiz_high(intermediate_elements, stream);
    if (!d_horiz_low.valid() || !d_horiz_high.valid()) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    }

    // Horizontal Forward
    HyperCineStatus status = HyperCine_ForwardHorizontal26_CUDA(
        backend, d_src, width, height, src_stride,
        d_horiz_low.get(), half_w,
        d_horiz_high.get(), half_w,
        stream
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Vertical Forward on horizontal lowpass: LL and HL
    status = HyperCine_ForwardVertical26_CUDA(
        backend, d_horiz_low.get(), half_w, height, half_w,
        d_ll, ll_stride,
        d_hl, hl_stride,
        stream
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Vertical Forward on horizontal highpass: LH and HH
    return HyperCine_ForwardVertical26_CUDA(
        backend, d_horiz_high.get(), half_w, height, half_w,
        d_lh, lh_stride,
        d_hh, hh_stride,
        stream
    );
}

HyperCineStatus HyperCine_ForwardHorizontal26Prescale2_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_low, int low_stride,
    int16_t* d_high, int high_stride,
    void* cuda_stream
) {
    if (!d_src || !d_low || !d_high) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height <= 0) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!CudaPlaneExtentFits(width, height, src_stride) ||
        !CudaPlaneExtentFits(width / 2, height, low_stride) ||
        !CudaPlaneExtentFits(width / 2, height, high_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);

    if (backend == HYPERCINE_BACKEND_CUDA_OPTIMIZED) {
        return ForwardHorizontal26Prescale2_Optimized(
            d_src, width, height, src_stride, d_low, low_stride, d_high, high_stride, stream);
    }
    return ForwardHorizontal26Prescale2_Reference(
        d_src, width, height, src_stride, d_low, low_stride, d_high, high_stride, stream);
}

HyperCineStatus HyperCine_ForwardSpatial2DPrescale2_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_ll, int ll_stride,
    int16_t* d_lh, int lh_stride,
    int16_t* d_hl, int hl_stride,
    int16_t* d_hh, int hh_stride,
    void* cuda_stream
) {
    if (!d_src || !d_ll || !d_lh || !d_hl || !d_hh) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height < 6 || (height % 2) != 0) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int half_w = width / 2;
    const int half_h = height / 2;
    if (!CudaPlaneExtentFits(width, height, src_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, ll_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, lh_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, hl_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, hh_stride) ||
        !CudaPlaneExtentFits(half_w, height, half_w)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);
    const size_t intermediate_elements = static_cast<size_t>(half_w) * height;

    ScopedDeviceBuffer d_horiz_low(intermediate_elements, stream);
    ScopedDeviceBuffer d_horiz_high(intermediate_elements, stream);
    if (!d_horiz_low.valid() || !d_horiz_high.valid()) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    }

    // Horizontal Forward with signed prescale-2 rounding
    HyperCineStatus status = HyperCine_ForwardHorizontal26Prescale2_CUDA(
        backend, d_src, width, height, src_stride,
        d_horiz_low.get(), half_w,
        d_horiz_high.get(), half_w,
        stream
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Vertical Forward (prescale=0) on horizontal lowpass: LL and HL
    status = HyperCine_ForwardVertical26_CUDA(
        backend, d_horiz_low.get(), half_w, height, half_w,
        d_ll, ll_stride,
        d_hl, hl_stride,
        stream
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Vertical Forward (prescale=0) on horizontal highpass: LH and HH
    return HyperCine_ForwardVertical26_CUDA(
        backend, d_horiz_high.get(), half_w, height, half_w,
        d_lh, lh_stride,
        d_hh, hh_stride,
        stream
    );
}


HyperCineStatus HyperCine_ForwardSpatialQuant2D_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_ll, int ll_stride,
    int16_t* d_lh, int lh_stride,
    int16_t* d_hl, int hl_stride,
    int16_t* d_hh, int hh_stride,
    int quant_ll, int quant_lh, int quant_hl, int quant_hh,
    int prequant_midpoint,
    void* cuda_stream
) {
    if (!d_src || !d_ll || !d_lh || !d_hl || !d_hh) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 6 || (width % 2) != 0 || height < 6 || (height % 2) != 0) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int half_w = width / 2;
    const int half_h = height / 2;
    if (!CudaPlaneExtentFits(width, height, src_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, ll_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, lh_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, hl_stride) ||
        !CudaPlaneExtentFits(half_w, half_h, hh_stride) ||
        !CudaPlaneExtentFits(half_w, height, half_w)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);
    const size_t intermediate_elements = static_cast<size_t>(half_w) * height;

    ScopedDeviceBuffer d_horiz_low(intermediate_elements, stream);
    ScopedDeviceBuffer d_horiz_high(intermediate_elements, stream);
    if (!d_horiz_low.valid() || !d_horiz_high.valid()) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    }

    HyperCineStatus status = HyperCine_ForwardHorizontal26_CUDA(
        backend, d_src, width, height, src_stride,
        d_horiz_low.get(), half_w,
        d_horiz_high.get(), half_w,
        stream
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    return ForwardVerticalQuant26_Reference(
        d_horiz_low.get(), half_w,
        d_horiz_high.get(), half_w,
        half_w, height,
        d_ll, ll_stride,
        d_lh, lh_stride,
        d_hl, hl_stride,
        d_hh, hh_stride,
        quant_ll, quant_lh, quant_hl, quant_hh, prequant_midpoint,
        stream
    );
}

HyperCineStatus HyperCine_ForwardPyramid_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int num_levels,
    const HyperCinePyramidLevel* levels,
    int prequant_midpoint,
    void* cuda_stream
) {
    if (!d_src || num_levels < 1 || num_levels > 3 || !levels) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    // Validate every level before launching level 0 so an invalid later level
    // cannot leave partial writes in earlier subbands.
    int check_width = width;
    int check_height = height;
    int check_stride = src_stride;
    for (int i = 0; i < num_levels; ++i) {
        const auto& lvl = levels[i];
        if (lvl.width != check_width || lvl.height != check_height) {
            return HYPERCINE_STATUS_INVALID_ARGUMENT;
        }
        if (check_width < 6 || (check_width % 2) != 0 ||
            check_height < 6 || (check_height % 2) != 0) {
            return HYPERCINE_STATUS_INVALID_ARGUMENT;
        }
        if (!lvl.d_ll || !lvl.d_lh || !lvl.d_hl || !lvl.d_hh) {
            return HYPERCINE_STATUS_INVALID_ARGUMENT;
        }
        const int half_w = check_width / 2;
        const int half_h = check_height / 2;
        if (!CudaPlaneExtentFits(check_width, check_height, check_stride) ||
            !CudaPlaneExtentFits(half_w, half_h, lvl.stride_ll) ||
            !CudaPlaneExtentFits(half_w, half_h, lvl.stride_lh) ||
            !CudaPlaneExtentFits(half_w, half_h, lvl.stride_hl) ||
            !CudaPlaneExtentFits(half_w, half_h, lvl.stride_hh) ||
            !CudaPlaneExtentFits(half_w, check_height, half_w)) {
            return HYPERCINE_STATUS_INVALID_ARGUMENT;
        }
        check_width /= 2;
        check_height /= 2;
        check_stride = lvl.stride_ll;
    }

    const int16_t* current_src = d_src;
    int current_width = width;
    int current_height = height;
    int current_stride = src_stride;

    for (int i = 0; i < num_levels; ++i) {
        const auto& lvl = levels[i];

        HyperCineStatus status = HyperCine_ForwardSpatialQuant2D_CUDA(
            backend,
            current_src, current_width, current_height, current_stride,
            lvl.d_ll, lvl.stride_ll,
            lvl.d_lh, lvl.stride_lh,
            lvl.d_hl, lvl.stride_hl,
            lvl.d_hh, lvl.stride_hh,
            lvl.quant_ll, lvl.quant_lh, lvl.quant_hl, lvl.quant_hh,
            prequant_midpoint,
            cuda_stream
        );
        if (status != HYPERCINE_STATUS_SUCCESS) return status;

        current_src = lvl.d_ll;
        current_width /= 2;
        current_height /= 2;
        current_stride = lvl.stride_ll;
    }
    return HYPERCINE_STATUS_SUCCESS;
}

HyperCineStatus HyperCine_InverseVertical26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_low, int low_stride,
    const int16_t* d_high, int high_stride,
    int width, int height,
    int16_t* d_dst, int dst_stride,
    void* cuda_stream
) {
    if (!d_low || !d_high || !d_dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width <= 0 || height < 3 ||
        height > (std::numeric_limits<int>::max)() / 2) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
    if (!CudaPlaneExtentFits(width, height, low_stride) ||
        !CudaPlaneExtentFits(width, height, high_stride) ||
        !CudaPlaneExtentFits(width, 2 * height, dst_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);

    if (backend == HYPERCINE_BACKEND_CUDA_OPTIMIZED) {
        return InverseVertical26_Optimized(d_low, low_stride, d_high, high_stride, width, height, d_dst, dst_stride, stream);
    } else {
        return InverseVertical26_Reference(d_low, low_stride, d_high, high_stride, width, height, d_dst, dst_stride, stream);
    }
}

HyperCineStatus HyperCine_InverseHorizontal26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_low, int low_stride,
    const int16_t* d_high, int high_stride,
    int width, int height,
    int16_t* d_dst, int dst_stride,
    void* cuda_stream
) {
    if (!d_low || !d_high || !d_dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (width < 3 || height <= 0 ||
        width > (std::numeric_limits<int>::max)() / 2) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }
    if (!CudaPlaneExtentFits(width, height, low_stride) ||
        !CudaPlaneExtentFits(width, height, high_stride) ||
        !CudaPlaneExtentFits(2 * width, height, dst_stride)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);

    if (backend == HYPERCINE_BACKEND_CUDA_OPTIMIZED) {
        return InverseHorizontal26_Optimized(d_low, low_stride, d_high, high_stride, width, height, d_dst, dst_stride, stream);
    } else {
        return InverseHorizontal26_Reference(d_low, low_stride, d_high, high_stride, width, height, d_dst, dst_stride, stream);
    }
}

HyperCineStatus HyperCine_InverseSpatial2D_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_ll, int ll_stride,
    const int16_t* d_lh, int lh_stride,
    const int16_t* d_hl, int hl_stride,
    const int16_t* d_hh, int hh_stride,
    int subband_width, int subband_height,
    int16_t* d_dst, int dst_stride,
    void* cuda_stream
) {
    if (!d_ll || !d_lh || !d_hl || !d_hh || !d_dst) return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (subband_width < 3 || subband_height < 3 ||
        subband_width > (std::numeric_limits<int>::max)() / 2 ||
        subband_height > (std::numeric_limits<int>::max)() / 2) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    const int recon_h = subband_height * 2;
    const int recon_w = subband_width * 2;
    if (!CudaPlaneExtentFits(subband_width, subband_height, ll_stride) ||
        !CudaPlaneExtentFits(subband_width, subband_height, lh_stride) ||
        !CudaPlaneExtentFits(subband_width, subband_height, hl_stride) ||
        !CudaPlaneExtentFits(subband_width, subband_height, hh_stride) ||
        !CudaPlaneExtentFits(recon_w, recon_h, dst_stride) ||
        !CudaPlaneExtentFits(subband_width, recon_h, subband_width)) {
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    }

    cudaStream_t stream = static_cast<cudaStream_t>(cuda_stream);
    const size_t intermediate_elements = static_cast<size_t>(subband_width) * recon_h;

    ScopedDeviceBuffer d_horiz_low(intermediate_elements, stream);
    ScopedDeviceBuffer d_horiz_high(intermediate_elements, stream);
    if (!d_horiz_low.valid() || !d_horiz_high.valid()) {
        return HYPERCINE_STATUS_OUT_OF_MEMORY;
    }

    // Inverse Vertical on LL and HL -> horiz_low
    HyperCineStatus status = HyperCine_InverseVertical26_CUDA(
        backend, d_ll, ll_stride, d_hl, hl_stride,
        subband_width, subband_height,
        d_horiz_low.get(), subband_width,
        stream
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Inverse Vertical on LH and HH -> horiz_high
    status = HyperCine_InverseVertical26_CUDA(
        backend, d_lh, lh_stride, d_hh, hh_stride,
        subband_width, subband_height,
        d_horiz_high.get(), subband_width,
        stream
    );
    if (status != HYPERCINE_STATUS_SUCCESS) return status;

    // Inverse Horizontal on horiz_low and horiz_high -> d_dst
    return HyperCine_InverseHorizontal26_CUDA(
        backend, d_horiz_low.get(), subband_width,
        d_horiz_high.get(), subband_width,
        subband_width, recon_h,
        d_dst, dst_stride,
        stream
    );
}
