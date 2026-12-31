// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#ifndef HYPERCINE_WAVELET_H
#define HYPERCINE_WAVELET_H

#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Status and error codes returned by HyperCine wavelet transforms.
 */
typedef enum {
    HYPERCINE_STATUS_SUCCESS = 0,
    HYPERCINE_STATUS_INVALID_ARGUMENT = -1,
    HYPERCINE_STATUS_OUT_OF_MEMORY = -2,
    HYPERCINE_STATUS_CUDA_ERROR = -3,
    HYPERCINE_STATUS_NOT_SUPPORTED = -4
} HyperCineStatus;

/**
 * @brief Execution backend selection for wavelet transforms.
 */
typedef enum {
    HYPERCINE_BACKEND_CPU = 0,
    HYPERCINE_BACKEND_CUDA_REFERENCE = 1,
    HYPERCINE_BACKEND_CUDA_OPTIMIZED = 2
} HyperCineTransformBackend;

/**
 * @brief Query whether CUDA runtime support is compiled and available at runtime.
 */
bool HyperCine_IsCUDAAvailable(void);

/**
 * @brief Device query information.
 */
typedef struct {
    char device_name[256];
    int major;
    int minor;
    int multiprocessor_count;
    size_t total_global_mem;
    int cuda_driver_version;
    int cuda_runtime_version;
} HyperCineCUDADeviceInfo;

/**
 * @brief Get CUDA device information for the device bound to the calling thread.
 */
HyperCineStatus HyperCine_GetCUDADeviceInfo(HyperCineCUDADeviceInfo* info);

/**
 * @brief Extended device query information with stable device identity.
 *
 * Appending fields to HyperCineCUDADeviceInfo would grow that public struct and
 * break callers compiled against the original size. @c base therefore keeps
 * the exact size, field order and ABI of the original record, and the new
 * identity fields live only in this separate API. Existing callers of
 * HyperCine_GetCUDADeviceInfo() keep their buffer contract; PCI bus ID and UUID
 * are only written through HyperCine_GetCUDADeviceInfoEx().
 */
typedef struct {
    HyperCineCUDADeviceInfo base;
    char pci_bus_id[32];
    unsigned char uuid[16];
} HyperCineCUDADeviceInfoEx;

/**
 * @brief Get extended CUDA device information for the device bound to the calling thread.
 */
HyperCineStatus HyperCine_GetCUDADeviceInfoEx(HyperCineCUDADeviceInfoEx* info);

/* ========================================================================= */
/* CPU Reference Wavelet Transform Functions                                 */
/* ========================================================================= */

/* The six CPU reference entry points below reject dimensions/strides whose
 * active plane extent exceeds signed-int indexing, before touching buffers.
 * Buffers remain caller-owned and must cover the declared active extent.
 * Invalid arguments return HYPERCINE_STATUS_INVALID_ARGUMENT. The 2D CPU
 * wrappers contain scratch allocation failures and return
 * HYPERCINE_STATUS_OUT_OF_MEMORY without modifying caller output buffers.
 * These guarantees do not describe the separate upstream or GPU entry points.
 */

/**
 * @brief Production 1D Horizontal 2-6 Forward Wavelet Transform (CPU Reference).
 *
 * Decomposes each row of length @p width into lowpass and highpass rows of length @p width / 2.
 * Conforms bit-for-bit with upstream GoPro CineForm `FilterHorizontalRow16s`.
 *
 * @param src         Pointer to input pixel row(s) (16-bit signed).
 * @param width       Input width (must be even and >= 6).
 * @param height      Number of rows to transform.
 * @param src_stride  Input stride in elements (int16_t).
 * @param lowpass     Output lowpass buffer.
 * @param low_stride  Output lowpass stride in elements.
 * @param highpass    Output highpass buffer.
 * @param high_stride Output highpass stride in elements.
 */
HyperCineStatus HyperCine_ForwardHorizontal26_CPU(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
);

/**
 * @brief Production 1D Vertical 2-6 Forward Wavelet Transform (CPU Reference).
 *
 * Decomposes each column of height @p height into lowpass and highpass columns of height @p height / 2.
 *
 * @param src         Pointer to input column(s) (16-bit signed).
 * @param width       Width of the buffer in elements.
 * @param height      Input height (must be even and >= 6).
 * @param src_stride  Input stride in elements.
 * @param lowpass     Output lowpass buffer.
 * @param low_stride  Output lowpass stride in elements.
 * @param highpass    Output highpass buffer.
 * @param high_stride Output highpass stride in elements.
 */
HyperCineStatus HyperCine_ForwardVertical26_CPU(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
);

/**
 * @brief Production 2D 1-Level 2-6 Spatial Forward Wavelet Transform (CPU Reference).
 *
 * Applies horizontal transform followed by vertical transform to produce 4 subbands:
 * LL (lowlow), LH (lowhigh), HL (highlow), HH (highhigh).
 */
HyperCineStatus HyperCine_ForwardSpatial2D_CPU(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* ll, int ll_stride,
    int16_t* lh, int lh_stride,
    int16_t* hl, int hl_stride,
    int16_t* hh, int hh_stride
);

/**
 * @brief Production 2D 1-Level 2-6 Spatial Forward Wavelet Transform (Upstream Production CPU).
 *
 * Calls the upstream SIMD implementation when the SDK is built. In the
 * regular hypercine_wavelet library built with HYPERCINE_BUILD_UPSTREAM=OFF,
 * returns HYPERCINE_STATUS_NOT_SUPPORTED without accessing the buffers.
 */
HyperCineStatus HyperCine_ForwardSpatial2D_Upstream(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* ll, int ll_stride,
    int16_t* lh, int lh_stride,
    int16_t* hl, int hl_stride,
    int16_t* hh, int hh_stride,
    int quant_ll, int quant_lh, int quant_hl, int quant_hh
);

/**
 * @brief Production 1D Vertical 2-6 Inverse Wavelet Transform (CPU Reference).
 *
 * Synthesizes two subbands of height @p height into an output of height 2 * @p height.
 * Conforms bit-for-bit with upstream `InvertVertical16s`.
 */
HyperCineStatus HyperCine_InverseVertical26_CPU(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
);

/**
 * @brief Production 1D Horizontal 2-6 Inverse Wavelet Transform (CPU Reference).
 *
 * Synthesizes two subbands of width @p width into an output of width 2 * @p width.
 * Conforms bit-for-bit with upstream `InvertHorizontalRow16s`.
 */
HyperCineStatus HyperCine_InverseHorizontal26_CPU(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
);

/**
 * @brief Production 2D 1-Level 2-6 Spatial Inverse Wavelet Transform (CPU Reference).
 *
 * Synthesizes 4 subbands (LL, LH, HL, HH) of dimensions (subband_width x subband_height)
 * into a reconstructed frame of dimensions (2*subband_width x 2*subband_height).
 */
HyperCineStatus HyperCine_InverseSpatial2D_CPU(
    const int16_t* ll, int ll_stride,
    const int16_t* lh, int lh_stride,
    const int16_t* hl, int hl_stride,
    const int16_t* hh, int hh_stride,
    int subband_width, int subband_height,
    int16_t* dst, int dst_stride
);

/* ========================================================================= */
/* CUDA Wavelet Transform Functions (Device Memory Pointers)                 */
/* ========================================================================= */

/**
 * @brief CUDA 1D Horizontal 2-6 Forward Wavelet Transform.
 * Operates on GPU device pointers asynchronously on the specified CUDA stream.
 */
HyperCineStatus HyperCine_ForwardHorizontal26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_low, int low_stride,
    int16_t* d_high, int high_stride,
    void* cuda_stream
);

/**
 * @brief CUDA 1D Vertical 2-6 Forward Wavelet Transform.
 */
HyperCineStatus HyperCine_ForwardVertical26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_low, int low_stride,
    int16_t* d_high, int high_stride,
    void* cuda_stream
);

/**
 * @brief CUDA 2D 1-Level 2-6 Spatial Forward Wavelet Transform.
 */
HyperCineStatus HyperCine_ForwardSpatial2D_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int16_t* d_ll, int ll_stride,
    int16_t* d_lh, int lh_stride,
    int16_t* d_hl, int hl_stride,
    int16_t* d_hh, int hh_stride,
    void* cuda_stream
);

/**
 * @brief CUDA 1D Vertical 2-6 Inverse Wavelet Transform.
 */

/**
 * @brief CUDA 2D Spatial Forward Wavelet Transform with Quantization.
 */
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
);

/**
 * @brief Represents a single level in the wavelet pyramid.
 */
typedef struct {
    int16_t* d_ll;
    int16_t* d_lh;
    int16_t* d_hl;
    int16_t* d_hh;
    int width;
    int height;
    int stride_ll;
    int stride_lh;
    int stride_hl;
    int stride_hh;
    int quant_ll;
    int quant_lh;
    int quant_hl;
    int quant_hh;
} HyperCinePyramidLevel;

/**
 * @brief CUDA Multi-Level Wavelet Pyramid with Quantization.
 */
HyperCineStatus HyperCine_ForwardPyramid_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_src, int width, int height, int src_stride,
    int num_levels,
    const HyperCinePyramidLevel* levels,
    int prequant_midpoint,
    void* cuda_stream
);

HyperCineStatus HyperCine_InverseVertical26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_low, int low_stride,
    const int16_t* d_high, int high_stride,
    int width, int height,
    int16_t* d_dst, int dst_stride,
    void* cuda_stream
);

/**
 * @brief CUDA 1D Horizontal 2-6 Inverse Wavelet Transform.
 */
HyperCineStatus HyperCine_InverseHorizontal26_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_low, int low_stride,
    const int16_t* d_high, int high_stride,
    int width, int height,
    int16_t* d_dst, int dst_stride,
    void* cuda_stream
);

/**
 * @brief Whether an ARM64 NEON wavelet path is compiled into this build.
 *
 * NEON is baseline on arm64, so this is true there and false elsewhere. A false
 * result means the NEON entry points return HYPERCINE_STATUS_NOT_SUPPORTED; it
 * never means "silently use the scalar path instead".
 */
bool HyperCine_IsNEONWaveletAvailable(void);

/**
 * @brief Enable or disable the NEON dispatch. Defaults to enabled.
 *
 * Exists so a test can prove both paths produce identical output, and so a
 * caller can force the scalar path on a machine where NEON misbehaves.
 */
void HyperCine_SetNEONWaveletEnabled(bool enabled);

/** @brief Current NEON dispatch state. */
bool HyperCine_IsNEONWaveletEnabled(void);

/**
 * @brief ARM64 NEON 1-level 2-6 forward horizontal wavelet.
 *
 * Contract is identical to HyperCine_ForwardHorizontal26_CPU, including every
 * border tap, the rounding rule and the full plane-extent/stride preflight:
 * the same overflowing source, lowpass and highpass geometry is rejected with
 * HYPERCINE_STATUS_INVALID_ARGUMENT before arithmetic, allocation or any output
 * store. The scratch allocation is contained: failure returns
 * HYPERCINE_STATUS_OUT_OF_MEMORY with caller outputs untouched. Verified
 * bit-exact against the scalar kernel; returns HYPERCINE_STATUS_NOT_SUPPORTED
 * when NEON is not compiled in.
 */
HyperCineStatus HyperCine_ForwardHorizontal26_NEON(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
);

/**
 * @brief ARM64 NEON 1-level 2-6 forward vertical wavelet.
 *
 * Same contract as HyperCine_ForwardVertical26_CPU, including the full
 * plane-extent/stride preflight: the same overflowing source, lowpass and
 * highpass geometry is rejected with HYPERCINE_STATUS_INVALID_ARGUMENT before
 * the loop or any output store. This pass allocates no scratch, so it makes no
 * allocation-failure claim. Verified bit-exact against the scalar kernel.
 */
HyperCineStatus HyperCine_ForwardVertical26_NEON(
    const int16_t* src, int width, int height, int src_stride,
    int16_t* lowpass, int low_stride,
    int16_t* highpass, int high_stride
);

/**
 * @brief ARM64 NEON 1-level 2-6 inverse vertical wavelet.
 *
 * Explicit opt-in. Not selected by WaveletIsa::Auto, by the process-global
 * forward switch, or by HyperCine_InverseVertical26_CPU, which stays scalar.
 * Argument checks match the scalar inverse, including on builds without NEON.
 * A valid request returns HYPERCINE_STATUS_NOT_SUPPORTED when NEON is not
 * compiled in, and does not write the destination.
 */
HyperCineStatus HyperCine_InverseVertical26_NEON(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
);

/**
 * @brief ARM64 NEON 1-level 2-6 inverse horizontal wavelet.
 *
 * Same opt-in contract as HyperCine_InverseVertical26_NEON.
 */
HyperCineStatus HyperCine_InverseHorizontal26_NEON(
    const int16_t* lowpass, int low_stride,
    const int16_t* highpass, int high_stride,
    int width, int height,
    int16_t* dst, int dst_stride
);

/**
 * @brief ARM64 NEON 1-level 2-6 inverse spatial wavelet.
 *
 * Vertical then horizontal, same order as HyperCine_InverseSpatial2D_CPU.
 * Same opt-in contract: the scalar spatial entry stays scalar.
 */
HyperCineStatus HyperCine_InverseSpatial2D_NEON(
    const int16_t* ll, int ll_stride,
    const int16_t* lh, int lh_stride,
    const int16_t* hl, int hl_stride,
    const int16_t* hh, int hh_stride,
    int subband_width, int subband_height,
    int16_t* dst, int dst_stride
);

/**
 * @brief CUDA 2D 1-Level 2-6 Spatial Inverse Wavelet Transform.
 */
HyperCineStatus HyperCine_InverseSpatial2D_CUDA(
    HyperCineTransformBackend backend,
    const int16_t* d_ll, int ll_stride,
    const int16_t* d_lh, int lh_stride,
    const int16_t* d_hl, int hl_stride,
    const int16_t* d_hh, int hh_stride,
    int subband_width, int subband_height,
    int16_t* d_dst, int dst_stride,
    void* cuda_stream
);

#ifdef __cplusplus
}
#endif

#endif /* HYPERCINE_WAVELET_H */
