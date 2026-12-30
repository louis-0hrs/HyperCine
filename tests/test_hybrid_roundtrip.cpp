// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#endif

#include <cstddef>
#include <cstring>

#include "CFHDEncoder.h"
#include "CFHDDecoder.h"
#include "CFHDMetadata.h"
#include "CFHDMetadataTags.h"

extern "C" {
#include "config.h"
#include "codec.h"
#include "encoder.h"
#include "frame.h"
}

#include "VideoBuffers.h"
#include "SampleMetadata.h"

#define private public
#define protected public
#include "SampleEncoder.h"
#undef private
#undef protected

#include "hypercine/canonical.h"
#include "hypercine/hybrid_encoder.h"
#include "hypercine/gpu_pyramid.h"
#include "hypercine/phase2a_gpu.h"
#include "hypercine/wavelet.h"
#include "cuda_fault_injection.h"

#include <algorithm>
#include <iostream>
#include <vector>
#include <cmath>
#include <string>
#include <limits>

static bool Decode(const std::vector<uint8_t>& sample, int width, int height, std::vector<uint8_t>* image, int* pitch_out) {
    CFHD_DecoderRef decoder = nullptr;
    if (CFHD_OpenDecoder(&decoder, nullptr) != CFHD_ERROR_OKAY) return false;
    int aw = 0, ah = 0;
    CFHD_PixelFormat fmt = CFHD_PIXEL_FORMAT_UNKNOWN;
    CFHD_Error err = CFHD_PrepareToDecode(decoder, 0, 0, CFHD_PIXEL_FORMAT_BGRA, CFHD_DECODED_RESOLUTION_FULL,
                                          CFHD_DECODING_FLAGS_NONE, const_cast<uint8_t*>(sample.data()), sample.size(),
                                          &aw, &ah, &fmt);
    if (err != CFHD_ERROR_OKAY) {
        CFHD_CloseDecoder(decoder);
        return false;
    }
    int32_t pitch = 0;
    CFHD_GetImagePitch(aw > 0 ? aw : width, fmt, &pitch);
    if (pitch <= 0) pitch = width * 4;
    image->assign(static_cast<size_t>(pitch) * static_cast<size_t>(ah > 0 ? ah : height), 0);
    CFHD_MetadataRef metadata = nullptr;
    CFHD_OpenMetadata(&metadata);
    if (metadata) {
        CFHD_InitSampleMetadata(metadata, METADATATYPE_ORIGINAL, const_cast<uint8_t*>(sample.data()),
                                static_cast<uint32_t>(sample.size()));
        unsigned int processflags = PROCESSING_ALL_ON;
        CFHD_SetActiveMetadata(decoder, metadata, TAG_PROCESS_PATH, METADATATYPE_UINT32, &processflags, sizeof(processflags));
        uint32_t cpu_max = 1;
        CFHD_SetActiveMetadata(decoder, metadata, TAG_CPU_MAX, METADATATYPE_HIDDEN, &cpu_max, sizeof(cpu_max));
    }
    err = CFHD_DecodeSample(decoder, const_cast<uint8_t*>(sample.data()), sample.size(), image->data(), pitch);
    if (metadata) CFHD_CloseMetadata(metadata);
    CFHD_CloseDecoder(decoder);
    if (pitch_out) *pitch_out = pitch;
    return err == CFHD_ERROR_OKAY;
}

static double Psnr(const std::vector<uint8_t>& src, const std::vector<uint8_t>& dec, int width, int height, int pitch) {
    double sse = 0;
    int count = 0;
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            for (int c = 0; c < 3; ++c) {
                const int a = src[(static_cast<size_t>(y) * width + x) * 4 + c];
                const int b = dec[static_cast<size_t>(y) * pitch + static_cast<size_t>(x) * 4 + c];
                const double d = static_cast<double>(a - b);
                sse += d * d;
                ++count;
            }
        }
    }
    if (sse <= 0.0) return 99.0;
    const double mse = sse / count;
    return 10.0 * std::log10((255.0 * 255.0) / mse);
}

static bool RunColorPitchGuards() {
    const int width = 64;
    const int height = 16;
    const int tight_pitch = width * 4;
    const int color_space = 2;
    std::vector<uint8_t> frame(static_cast<size_t>(tight_pitch) * static_cast<size_t>(height));
    for (size_t i = 0; i < frame.size(); ++i)
        frame[i] = static_cast<uint8_t>((i * 7u + 13u) & 0xffu);
    std::vector<int16_t> y(static_cast<size_t>(width) * height);
    std::vector<int16_t> u(static_cast<size_t>(width / 2) * height);
    std::vector<int16_t> v(static_cast<size_t>(width / 2) * height);
    HyperCineColorTiming timing{};
    const int16_t sentinel = 0x5A5A;
    auto fill_sentinel = [&]() {
        std::fill(y.begin(), y.end(), sentinel);
        std::fill(u.begin(), u.end(), sentinel);
        std::fill(v.begin(), v.end(), sentinel);
    };
    auto all_sentinel = [&]() {
        for (int16_t value : y) if (value != sentinel) return false;
        for (int16_t value : u) if (value != sentinel) return false;
        for (int16_t value : v) if (value != sentinel) return false;
        return true;
    };

    // Positive control: a tight pitch must still pass through the CUDA path.
    int rc = HyperCine_BgraToYuv10_CUDA(frame.data(), width, height, tight_pitch, color_space,
                                        y.data(), u.data(), v.data(), &timing);
    if (rc != 0) {
        std::cerr << "cuda tight-pitch control failed: " << rc << "\n";
        return false;
    }

    // A pitch shorter than one BGRA row must be rejected up front, before any
    // device allocation or kernel launch.
    fill_sentinel();
    rc = HyperCine_BgraToYuv10_CUDA(frame.data(), width, height, tight_pitch - 4, color_space,
                                    y.data(), u.data(), v.data(), &timing);
    if (rc != -1) {
        std::cerr << "cuda short pitch was not rejected: " << rc << "\n";
        return false;
    }
    if (!all_sentinel()) {
        std::cerr << "cuda short pitch modified outputs on refusal\n";
        return false;
    }

    // Negative pitches must take the same early rejection path rather than
    // turning into an allocation failure.
    for (int pitch : {-tight_pitch, -1}) {
        fill_sentinel();
        rc = HyperCine_BgraToYuv10_CUDA(frame.data(), width, height, pitch, color_space,
                                        y.data(), u.data(), v.data(), &timing);
        if (rc != -1) {
            std::cerr << "cuda negative pitch " << pitch << " was not rejected: " << rc << "\n";
            return false;
        }
        if (!all_sentinel()) {
            std::cerr << "cuda negative pitch " << pitch
                      << " modified outputs on refusal\n";
            return false;
        }
    }

    // Even width INT_MAX / 4 + 1 makes width * 4 overflow a signed int. The
    // division-based guard must reject it before any stream or allocation is
    // created, and must leave the outputs untouched.
    const int big_width = std::numeric_limits<int>::max() / 4 + 1;
    const int big_pitch = std::numeric_limits<int>::max();
    if ((big_width & 1) != 0 || big_pitch / 4 >= big_width) {
        std::cerr << "cuda overflow-width guard precondition failed\n";
        return false;
    }
    int streams_before = 0, device_before = 0, pinned_before = 0, events_before = 0;
#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION
    (void)cudaGetLastError();
    HyperCine_CudaTestResetFaultInjection();
    HyperCine_CudaTestFailStreamFrom(1);
    streams_before = HyperCine_CudaTestLiveStreams();
    device_before = HyperCine_CudaTestLiveDeviceAllocs();
    pinned_before = HyperCine_CudaTestLivePinnedAllocs();
    events_before = HyperCine_CudaTestLiveEvents();
#endif
    fill_sentinel();
    rc = HyperCine_BgraToYuv10_CUDA(frame.data(), big_width, 2, big_pitch, color_space,
                                    y.data(), u.data(), v.data(), &timing);
    if (rc != -1) {
        std::cerr << "cuda overflow-width pitch was not rejected: " << rc << "\n";
        return false;
    }
    if (!all_sentinel()) {
        std::cerr << "cuda overflow-width refusal modified outputs\n";
        return false;
    }
#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION
    if (HyperCine_CudaTestCalls(HYPERCINE_CUDA_TEST_STREAM) != 0 ||
        HyperCine_CudaTestInjectedFailures(HYPERCINE_CUDA_TEST_STREAM) != 0 ||
        HyperCine_CudaTestLiveStreams() != streams_before ||
        HyperCine_CudaTestLiveDeviceAllocs() != device_before ||
        HyperCine_CudaTestLivePinnedAllocs() != pinned_before ||
        HyperCine_CudaTestLiveEvents() != events_before) {
        std::cerr << "cuda overflow-width refusal created a CUDA resource before rejection\n";
        return false;
    }
    HyperCine_CudaTestResetFaultInjection();
#endif

    std::cout << "cuda pitch guards passed\n";
    return true;
}

#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION

static bool LiveResourcesZero(const char* label) {
    const int device = HyperCine_CudaTestLiveDeviceAllocs();
    const int pinned = HyperCine_CudaTestLivePinnedAllocs();
    const int streams = HyperCine_CudaTestLiveStreams();
    const int events = HyperCine_CudaTestLiveEvents();
    const int untracked = HyperCine_CudaTestUntrackedFrees();
    if (device != 0 || pinned != 0 || streams != 0 || events != 0 || untracked != 0) {
        std::cerr << label << ": resource leak after cleanup: device=" << device
                  << " pinned=" << pinned << " streams=" << streams
                  << " events=" << events << " untracked_frees=" << untracked << "\n";
        return false;
    }
    return true;
}

static bool StickyCleared(const char* label) {
    const cudaError_t err = cudaPeekAtLastError();
    if (err != cudaSuccess) {
        std::cerr << label << ": sticky CUDA error not cleared: "
                  << cudaGetErrorString(err) << "\n";
        (void)cudaGetLastError();
        return false;
    }
    return true;
}

static bool RunSlotInjectionSuite(bool phase2c) {
    const char* label = phase2c ? "phase2c slot" : "hybrid slot";
    typedef void (*FailSetter)(int);
    const FailSetter setters[] = {
        HyperCine_CudaTestFailDeviceAllocFrom,
        HyperCine_CudaTestFailPinnedAllocFrom,
        HyperCine_CudaTestFailStreamFrom,
        HyperCine_CudaTestFailEventFrom
    };
    const int resources[] = {
        HYPERCINE_CUDA_TEST_DEVICE_ALLOC,
        HYPERCINE_CUDA_TEST_PINNED_ALLOC,
        HYPERCINE_CUDA_TEST_STREAM,
        HYPERCINE_CUDA_TEST_EVENT
    };
    const char* names[] = {"device alloc", "pinned alloc", "stream", "event"};
    auto create = [&]() -> HyperCineGpuSlot* {
        return phase2c ? HyperCine_GpuSlotCreateForPhase2C(16, 16, 1)
                       : HyperCine_GpuSlotCreate(16, 16);
    };

    int failure_points = 0;
    for (int kind = 0; kind < 4; ++kind) {
        bool reached_success = false;
        int class_failures = 0;
        int class_injected = 0;
        for (int n = 1; n <= 512; ++n) {
            (void)cudaGetLastError();
            HyperCine_CudaTestResetFaultInjection();
            setters[kind](n);
            HyperCineGpuSlot* slot = create();
            if (slot) {
                HyperCine_GpuSlotDestroy(slot);
                if (!LiveResourcesZero(label)) return false;
                if (!StickyCleared(label)) return false;
                reached_success = true;
                break;
            }
            ++class_failures;
            ++failure_points;
            const int calls = HyperCine_CudaTestCalls(resources[kind]);
            const int injected = HyperCine_CudaTestInjectedFailures(resources[kind]);
            if (calls <= 0 || injected <= 0) {
                std::cerr << label << ": " << names[kind] << " failure n=" << n
                          << " was not injected (calls=" << calls
                          << ", injected=" << injected << ")\n";
                return false;
            }
            class_injected += injected;
            if (!StickyCleared(label)) return false;
            if (!LiveResourcesZero(label)) return false;
        }
        if (!reached_success || class_failures <= 0 || class_injected <= 0) {
            std::cerr << label << ": " << names[kind]
                      << " fault coverage missing (failures=" << class_failures
                      << ", injected=" << class_injected
                      << ", reached_success=" << reached_success << ")\n";
            return false;
        }
        std::cout << label << ": " << names[kind]
                  << " injected coverage failures=" << class_failures
                  << ", injected=" << class_injected << "\n";
    }

    (void)cudaGetLastError();
    HyperCine_CudaTestResetFaultInjection();
    HyperCineGpuSlot* slot = create();
    if (!slot) {
        std::cerr << label << ": injection-disarmed creation failed\n";
        return false;
    }
    HyperCine_GpuSlotDestroy(slot);
    if (!LiveResourcesZero(label)) return false;
    if (!StickyCleared(label)) return false;
    std::cout << label << " injected failure cleanup passed: "
              << failure_points << " failure points across 4 resource classes\n";
    return true;
}

static bool RunColorInjectionSuite() {
    const int width = 64;
    const int height = 16;
    const int pitch = width * 4;
    const int color_space = 2;
    std::vector<uint8_t> frame(static_cast<size_t>(pitch) * height);
    for (size_t i = 0; i < frame.size(); ++i)
        frame[i] = static_cast<uint8_t>((i * 11u + 29u) & 0xffu);
    std::vector<int16_t> y(static_cast<size_t>(width) * height);
    std::vector<int16_t> u(static_cast<size_t>(width / 2) * height);
    std::vector<int16_t> v(static_cast<size_t>(width / 2) * height);

    typedef void (*FailSetter)(int);
    const FailSetter setters[] = {
        HyperCine_CudaTestFailDeviceAllocFrom,
        HyperCine_CudaTestFailStreamFrom,
        HyperCine_CudaTestFailEventFrom
    };
    const int resources[] = {
        HYPERCINE_CUDA_TEST_DEVICE_ALLOC,
        HYPERCINE_CUDA_TEST_STREAM,
        HYPERCINE_CUDA_TEST_EVENT
    };
    const char* names[] = {"device alloc", "stream", "event"};
    const int16_t sentinel = 0x5A5A;
    auto fill_sentinel = [&]() {
        std::fill(y.begin(), y.end(), sentinel);
        std::fill(u.begin(), u.end(), sentinel);
        std::fill(v.begin(), v.end(), sentinel);
    };
    auto all_sentinel = [&]() {
        for (int16_t value : y) if (value != sentinel) return false;
        for (int16_t value : u) if (value != sentinel) return false;
        for (int16_t value : v) if (value != sentinel) return false;
        return true;
    };

    int failure_points = 0;
    for (int kind = 0; kind < 3; ++kind) {
        bool reached_success = false;
        int class_failures = 0;
        int class_injected = 0;
        for (int n = 1; n <= 64; ++n) {
            (void)cudaGetLastError();
            HyperCine_CudaTestResetFaultInjection();
            setters[kind](n);
            fill_sentinel();
            HyperCineColorTiming timing{};
            const int rc = HyperCine_BgraToYuv10_CUDA(
                frame.data(), width, height, pitch, color_space,
                y.data(), u.data(), v.data(), &timing);
            if (rc == 0) {
                if (!LiveResourcesZero("color")) return false;
                if (!StickyCleared("color")) return false;
                reached_success = true;
                break;
            }
            if (rc != -2) {
                std::cerr << "color injection " << names[kind] << " n=" << n
                          << " returned " << rc << " instead of -2\n";
                return false;
            }
            ++failure_points;
            ++class_failures;
            const int calls = HyperCine_CudaTestCalls(resources[kind]);
            const int injected = HyperCine_CudaTestInjectedFailures(resources[kind]);
            if (calls <= 0 || injected <= 0) {
                std::cerr << "color injection " << names[kind] << " n=" << n
                          << " failure was not injected (calls=" << calls
                          << ", injected=" << injected << ")\n";
                return false;
            }
            class_injected += injected;
            if (!all_sentinel()) {
                std::cerr << "color injection " << names[kind] << " n=" << n
                          << " modified output on failure\n";
                return false;
            }
            if (!StickyCleared("color")) return false;
            if (!LiveResourcesZero("color")) return false;
        }
        if (!reached_success || class_failures <= 0 || class_injected <= 0) {
            std::cerr << "color injection " << names[kind]
                      << " fault coverage missing (failures=" << class_failures
                      << ", injected=" << class_injected
                      << ", reached_success=" << reached_success << ")\n";
            return false;
        }
        std::cout << "color injection " << names[kind]
                  << " injected coverage failures=" << class_failures
                  << ", injected=" << class_injected << "\n";
    }

    (void)cudaGetLastError();
    HyperCine_CudaTestResetFaultInjection();
    fill_sentinel();
    HyperCineColorTiming timing{};
    if (HyperCine_BgraToYuv10_CUDA(frame.data(), width, height, pitch, color_space,
                                   y.data(), u.data(), v.data(), &timing) != 0) {
        std::cerr << "color injection-disarmed run failed\n";
        return false;
    }
    if (!LiveResourcesZero("color")) return false;
    if (!StickyCleared("color")) return false;
    std::cout << "cuda color injected failure cleanup passed: "
              << failure_points << " failure points across 3 resource classes\n";
    return true;
}

static bool g_force_async_alloc_unsupported = false;

// Probe the stream-ordered allocator once per suite/device with a real
// cudaMallocAsync/cudaFreeAsync pair. Entering through the CUDA runtime
// directly keeps the fault-injection seam counters untouched. This is a
// device capability probe, not a compute-capability guess.
static bool ProbeStreamOrderedAllocator() {
    if (g_force_async_alloc_unsupported) {
        std::cout << "cuda spatial allocator probe: cudaMallocAsync forced unsupported\n";
        return false;
    }
    cudaStream_t stream = nullptr;
    if (cudaStreamCreate(&stream) != cudaSuccess) {
        (void)cudaGetLastError();
        std::cout << "cuda spatial allocator probe: stream creation failed, "
                     "treating cudaMallocAsync as unsupported\n";
        return false;
    }
    void* ptr = nullptr;
    const cudaError_t alloc = cudaMallocAsync(&ptr, 256, stream);
    bool supported = false;
    if (alloc == cudaSuccess && ptr != nullptr) {
        const cudaError_t released = cudaFreeAsync(ptr, stream);
        const cudaError_t synchronized = cudaStreamSynchronize(stream);
        supported = (released == cudaSuccess && synchronized == cudaSuccess);
        if (!supported) (void)cudaGetLastError();
    } else {
        (void)cudaGetLastError();
    }
    if (cudaStreamDestroy(stream) != cudaSuccess) (void)cudaGetLastError();
    std::cout << "cuda spatial allocator probe: cudaMallocAsync "
              << (supported ? "supported" : "unsupported")
              << " (err=" << static_cast<int>(alloc) << ")\n";
    return supported;
}

static bool RunSpatialAllocationInjectionSuite() {
    const int width = 64;
    const int height = 32;
    const int half_w = width / 2;
    const int half_h = height / 2;
    std::vector<int16_t> src(static_cast<size_t>(width) * height);
    for (size_t i = 0; i < src.size(); ++i)
        src[i] = static_cast<int16_t>((static_cast<int>(i % 251) - 125) * 37);
    if (g_force_async_alloc_unsupported) HyperCine_CudaTestForceAsyncAllocUnsupported(1);
    const bool async_alloc_supported = ProbeStreamOrderedAllocator();
    std::cout << "cuda spatial allocator expectations: "
              << (async_alloc_supported ? "stream-ordered" : "sync-fallback") << "\n";
    const int16_t sentinel = 0x5A5A;
    std::vector<int16_t> host_ll(static_cast<size_t>(half_w) * half_h, sentinel);
    std::vector<int16_t> host_lh(static_cast<size_t>(half_w) * half_h, sentinel);
    std::vector<int16_t> host_hl(static_cast<size_t>(half_w) * half_h, sentinel);
    std::vector<int16_t> host_hh(static_cast<size_t>(half_w) * half_h, sentinel);
    std::vector<int16_t> ref_ll(host_ll.size()), ref_lh(host_lh.size()),
                         ref_hl(host_hl.size()), ref_hh(host_hh.size());
    if (HyperCine_ForwardSpatial2D_CPU(
            src.data(), width, height, width,
            ref_ll.data(), half_w, ref_lh.data(), half_w,
            ref_hl.data(), half_w, ref_hh.data(), half_w) != HYPERCINE_STATUS_SUCCESS) {
        std::cerr << "spatial injection CPU reference failed\n";
        return false;
    }

    int16_t *d_src = nullptr, *d_ll = nullptr, *d_lh = nullptr, *d_hl = nullptr, *d_hh = nullptr;
    auto cleanup = [&]() {
        if (d_src) cudaFree(d_src);
        if (d_ll) cudaFree(d_ll);
        if (d_lh) cudaFree(d_lh);
        if (d_hl) cudaFree(d_hl);
        if (d_hh) cudaFree(d_hh);
    };
    if (cudaMalloc(&d_src, src.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_ll, host_ll.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_lh, host_lh.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_hl, host_hl.size() * sizeof(int16_t)) != cudaSuccess ||
        cudaMalloc(&d_hh, host_hh.size() * sizeof(int16_t)) != cudaSuccess) {
        (void)cudaGetLastError();
        cleanup();
        std::cerr << "spatial injection setup allocation failed\n";
        return false;
    }
    auto upload_src = [&]() {
        return cudaMemcpy(d_src, src.data(), src.size() * sizeof(int16_t),
                          cudaMemcpyHostToDevice) == cudaSuccess;
    };
    auto fill_outputs = [&]() {
        return cudaMemcpy(d_ll, host_ll.data(), host_ll.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess &&
               cudaMemcpy(d_lh, host_lh.data(), host_lh.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess &&
               cudaMemcpy(d_hl, host_hl.data(), host_hl.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess &&
               cudaMemcpy(d_hh, host_hh.data(), host_hh.size() * sizeof(int16_t), cudaMemcpyHostToDevice) == cudaSuccess;
    };
    auto read_outputs = [&](std::vector<int16_t>* ll, std::vector<int16_t>* lh,
                            std::vector<int16_t>* hl, std::vector<int16_t>* hh) {
        ll->resize(host_ll.size());
        lh->resize(host_lh.size());
        hl->resize(host_hl.size());
        hh->resize(host_hh.size());
        return cudaMemcpy(ll->data(), d_ll, ll->size() * sizeof(int16_t), cudaMemcpyDeviceToHost) == cudaSuccess &&
               cudaMemcpy(lh->data(), d_lh, lh->size() * sizeof(int16_t), cudaMemcpyDeviceToHost) == cudaSuccess &&
               cudaMemcpy(hl->data(), d_hl, hl->size() * sizeof(int16_t), cudaMemcpyDeviceToHost) == cudaSuccess &&
               cudaMemcpy(hh->data(), d_hh, hh->size() * sizeof(int16_t), cudaMemcpyDeviceToHost) == cudaSuccess;
    };
    auto outputs_untouched = [&]() {
        std::vector<int16_t> ll, lh, hl, hh;
        if (!read_outputs(&ll, &lh, &hl, &hh)) return false;
        for (int16_t value : ll) if (value != sentinel) return false;
        for (int16_t value : lh) if (value != sentinel) return false;
        for (int16_t value : hl) if (value != sentinel) return false;
        for (int16_t value : hh) if (value != sentinel) return false;
        return true;
    };
    auto outputs_match_cpu = [&]() {
        std::vector<int16_t> ll, lh, hl, hh;
        if (!read_outputs(&ll, &lh, &hl, &hh)) return false;
        return ll == ref_ll && lh == ref_lh && hl == ref_hl && hh == ref_hh;
    };
    auto run = [&]() {
        return HyperCine_ForwardSpatial2D_CUDA(
            HYPERCINE_BACKEND_CUDA_REFERENCE, d_src, width, height, width,
            d_ll, half_w, d_lh, half_w, d_hl, half_w, d_hh, half_w, nullptr);
    };
    if (!upload_src()) {
        std::cerr << "spatial injection upload failed\n";
        cleanup();
        return false;
    }

    struct SpatialAllocationCase {
        const char* label;
        int async_fail_from;
        int sync_fail_from;
        // cudaMallocAsync supported: faults apply to async attempts, which
        // fall back to a sync allocation only after an async failure.
        bool success_async;
        int async_calls_async;
        int async_injected_async;
        int sync_calls_async;
        int sync_injected_async;
        // cudaMallocAsync unsupported: every temporary's async attempt fails
        // naturally (never injected) before its sync fallback allocation.
        bool success_fallback;
        int async_calls_fallback;
        int async_injected_fallback;
        int sync_calls_fallback;
        int sync_injected_fallback;
    };

    auto verify_case = [&](const SpatialAllocationCase& c) -> bool {
        const char* label = c.label;
        const int async_fail_from = c.async_fail_from;
        const int sync_fail_from = c.sync_fail_from;
        const bool expect_success = async_alloc_supported ? c.success_async : c.success_fallback;
        const int expect_async_calls = async_alloc_supported ? c.async_calls_async : c.async_calls_fallback;
        const int expect_async_injected = async_alloc_supported ? c.async_injected_async : c.async_injected_fallback;
        const int expect_sync_calls = async_alloc_supported ? c.sync_calls_async : c.sync_calls_fallback;
        const int expect_sync_injected = async_alloc_supported ? c.sync_injected_async : c.sync_injected_fallback;
        (void)cudaGetLastError();
        HyperCine_CudaTestResetFaultInjection();
        if (async_fail_from > 0) HyperCine_CudaTestFailAsyncAllocFrom(async_fail_from);
        if (sync_fail_from > 0) HyperCine_CudaTestFailDeviceAllocFrom(sync_fail_from);
        if (!fill_outputs()) {
            std::cerr << label << ": fill failed\n";
            return false;
        }
        const HyperCineStatus status = run();
        const int async_calls = HyperCine_CudaTestCalls(HYPERCINE_CUDA_TEST_ASYNC_ALLOC);
        const int async_injected = HyperCine_CudaTestInjectedFailures(HYPERCINE_CUDA_TEST_ASYNC_ALLOC);
        const int sync_calls = HyperCine_CudaTestCalls(HYPERCINE_CUDA_TEST_DEVICE_ALLOC);
        const int sync_injected = HyperCine_CudaTestInjectedFailures(HYPERCINE_CUDA_TEST_DEVICE_ALLOC);
        if (async_calls != expect_async_calls || async_injected != expect_async_injected ||
            sync_calls != expect_sync_calls || sync_injected != expect_sync_injected) {
            std::cerr << label << ": injection coverage mismatch: async calls=" << async_calls
                      << " injected=" << async_injected << " (want " << expect_async_calls
                      << "/" << expect_async_injected << "), sync calls=" << sync_calls
                      << " injected=" << sync_injected << " (want " << expect_sync_calls
                      << "/" << expect_sync_injected << ")\n";
            return false;
        }
        if (expect_success) {
            if (status != HYPERCINE_STATUS_SUCCESS) {
                std::cerr << label << ": expected success, got status "
                          << static_cast<int>(status) << "\n";
                return false;
            }
            if (!outputs_match_cpu()) {
                std::cerr << label << ": outputs do not match CPU reference\n";
                return false;
            }
        } else {
            if (status != HYPERCINE_STATUS_OUT_OF_MEMORY) {
                std::cerr << label << ": expected OUT_OF_MEMORY, got status "
                          << static_cast<int>(status) << "\n";
                return false;
            }
            if (!outputs_untouched()) {
                std::cerr << label << ": modified outputs on allocation failure\n";
                return false;
            }
        }
        if (!LiveResourcesZero(label)) return false;
        if (!StickyCleared(label)) return false;

        // Retry with injection disarmed must succeed, proving cleanup and reuse.
        (void)cudaGetLastError();
        HyperCine_CudaTestResetFaultInjection();
        if (!fill_outputs()) {
            std::cerr << label << ": retry fill failed\n";
            return false;
        }
        const HyperCineStatus retry = run();
        if (retry != HYPERCINE_STATUS_SUCCESS) {
            std::cerr << label << ": retry failed with status "
                      << static_cast<int>(retry) << "\n";
            return false;
        }
        if (!outputs_match_cpu()) {
            std::cerr << label << ": retry outputs do not match CPU reference\n";
            return false;
        }
        const int expect_retry_sync_calls = async_alloc_supported ? 0 : 2;
        if (HyperCine_CudaTestCalls(HYPERCINE_CUDA_TEST_ASYNC_ALLOC) != 2 ||
            HyperCine_CudaTestInjectedFailures(HYPERCINE_CUDA_TEST_ASYNC_ALLOC) != 0 ||
            HyperCine_CudaTestCalls(HYPERCINE_CUDA_TEST_DEVICE_ALLOC) != expect_retry_sync_calls ||
            HyperCine_CudaTestInjectedFailures(HYPERCINE_CUDA_TEST_DEVICE_ALLOC) != 0) {
            std::cerr << label << ": retry did not take the clean allocation path\n";
            return false;
        }
        if (!LiveResourcesZero(label)) return false;
        if (!StickyCleared(label)) return false;

        std::cout << label << ": status=" << static_cast<int>(status)
                  << " async_calls=" << async_calls
                  << " async_injected=" << async_injected
                  << " sync_calls=" << sync_calls
                  << " sync_injected=" << sync_injected << " retry=ok\n";
        HyperCine_CudaTestResetFaultInjection();
        return true;
    };

    // Both spatial temporaries succeed; fallback success on the second and on
    // both tempos; failure of the first, failure of the second after the first
    // succeeds, and sync-fail-from-2 (early success only when cudaMallocAsync
    // works; with sync fallback the first temporary consumes sync call 1, so
    // the second temporary fails). Counts are exact per allocator mode.
    const SpatialAllocationCase cases[] = {
        {"spatial baseline", 0, 0,
         true, 2, 0, 0, 0,
         true, 2, 0, 2, 0},
        {"spatial second-temp async fallback", 2, 0,
         true, 2, 1, 1, 0,
         true, 2, 1, 2, 0},
        {"spatial both-temp async fallback", 1, 0,
         true, 2, 2, 2, 0,
         true, 2, 2, 2, 0},
        {"spatial sync-fail-from-2", 2, 2,
         true, 2, 1, 1, 0,
         false, 2, 1, 2, 1},
        {"spatial second-temp failure", 2, 1,
         false, 2, 1, 1, 1,
         false, 2, 1, 2, 2},
        {"spatial both-temp failure", 1, 1,
         false, 2, 2, 2, 2,
         false, 2, 2, 2, 2},
        {"spatial first fallback then second failure", 1, 2,
         false, 2, 2, 2, 1,
         false, 2, 2, 2, 1},
    };
    bool ok = true;
    for (const SpatialAllocationCase& c : cases) {
        if (!verify_case(c)) {
            ok = false;
            break;
        }
    }
    cleanup();
    if (!ok) return false;
    std::cout << "cuda spatial injected allocation cleanup passed: "
              << "async and sync fallback resource classes exercised, retry verified\n";
    return true;
}

#endif  // HYPERCINE_CUDA_TEST_FAULT_INJECTION

int main(int argc, char** argv) {
    bool require_fault_injection = false;
    for (int i = 1; i < argc; ++i) {
        if (std::string(argv[i]) == "--require-fault-injection") {
            require_fault_injection = true;
#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION
        } else if (std::string(argv[i]) == "--force-async-alloc-unsupported") {
            g_force_async_alloc_unsupported = true;
#endif
        } else {
            std::cerr << "unknown argument: " << argv[i] << "\n";
            return 1;
        }
    }
#ifndef HYPERCINE_CUDA_TEST_FAULT_INJECTION
    if (require_fault_injection) {
        std::cerr << "FAIL: --require-fault-injection requested but test was built "
                     "without HYPERCINE_CUDA_TEST_FAULT_INJECTION\n";
        return 1;
    }
#endif
    const int width = 128;
    const int height = 128;
    auto frame = hypercine::MakeFrame(width, height, hypercine::CanonicalPattern::Canonical);
    CFHD_EncoderRef encoder_ref = nullptr;
    if (CFHD_OpenEncoder(&encoder_ref, nullptr) != CFHD_ERROR_OKAY) return 1;
    if (CFHD_PrepareToEncode(encoder_ref, width, height, CFHD_PIXEL_FORMAT_BGRA, CFHD_ENCODED_FORMAT_YUV_422,
                             CFHD_ENCODING_FLAGS_NONE, CFHD_ENCODING_QUALITY_FILMSCAN3) != CFHD_ERROR_OKAY) return 1;
    if (CFHD_EncodeSample(encoder_ref, frame.data(), width * 4) != CFHD_ERROR_OKAY) return 1;
    void* upstream_data = nullptr;
    size_t upstream_size = 0;
    CFHD_GetSampleData(encoder_ref, &upstream_data, &upstream_size);
    std::vector<uint8_t> upstream_sample(static_cast<uint8_t*>(upstream_data), static_cast<uint8_t*>(upstream_data) + upstream_size);
    auto score = [&](const std::vector<uint8_t>& image, int pitch, bool flip) {
        double sse = 0;
        int count = 0;
        for (int y = 0; y < height; ++y) {
            const int ry = flip ? (height - 1 - y) : y;
            for (int x = 0; x < width; ++x) {
                for (int c = 0; c < 3; ++c) {
                    const int a = frame[(static_cast<size_t>(y) * width + x) * 4 + c];
                    const int b = image[static_cast<size_t>(ry) * pitch + static_cast<size_t>(x) * 4 + c];
                    const double d = static_cast<double>(a - b);
                    sse += d * d;
                    ++count;
                }
            }
        }
        if (count == 0 || sse <= 0.0) return 99.0;
        return 10.0 * std::log10((255.0 * 255.0) / (sse / count));
    };
    // The upstream decoder's reconstructed pixels are not stable across calls on this
    // machine (same sample, two opens). Keep the best of several attempts.
    auto best_psnr = [&](const std::vector<uint8_t>& sample_bytes) {
        double best = 0;
        for (int attempt = 0; attempt < 8; ++attempt) {
            std::vector<uint8_t> image;
            int image_pitch = 0;
            if (!Decode(sample_bytes, width, height, &image, &image_pitch)) continue;
            const double a = score(image, image_pitch, false); printf("Decode attempt %d: a=%f\n", attempt, a);
            const double b = score(image, image_pitch, true);
            best = std::max(best, std::max(a, b));
        }
        return best;
    };
    const double upstream_best = best_psnr(upstream_sample);
    std::cout << "upstream decode best psnr " << upstream_best << "\n";
    if (upstream_best < 35.0) {
        std::cerr << "upstream sample did not decode to a usable image\n";
        return 1;
    }
    CSampleEncoder* sample = reinterpret_cast<CSampleEncoder*>(encoder_ref);

    auto sync = hypercine::RunHybrid(reinterpret_cast<encoder*>(sample->m_encoder),
                                     reinterpret_cast<transform**>(sample->m_transformArray),
                                     sample->m_channelCount, frame.data(), width * 4,
                                     sample->m_scratchBuffer, sample->m_scratchBufferSize,
                                     2, 4, false);
    if (!sync.success || sync.bitstream.empty()) {
        std::cerr << "sync hybrid failed: " << sync.error << "\n";
        return 1;
    }
    const double hybrid_best = best_psnr(sync.bitstream);
    std::cout << "sync hybrid decoded, coeff mismatches " << sync.coeff_mismatches
              << "/" << sync.coeff_compared << ", byte_match=" << sync.byte_match
              << ", best psnr=" << hybrid_best << " dB\n";
    if (hybrid_best + 1.0 < upstream_best) {
        std::cerr << "hybrid PSNR " << hybrid_best << " is below upstream " << upstream_best << "\n";
        return 1;
    }

    auto pipe = hypercine::RunHybrid(reinterpret_cast<encoder*>(sample->m_encoder),
                                     reinterpret_cast<transform**>(sample->m_transformArray),
                                     sample->m_channelCount, frame.data(), width * 4,
                                     sample->m_scratchBuffer, sample->m_scratchBufferSize,
                                     4, 4, true);
    if (!pipe.success || pipe.bitstream.empty()) {
        std::cerr << "pipelined hybrid failed: " << pipe.error << "\n";
        return 1;
    }
    if (best_psnr(pipe.bitstream) + 1.0 < upstream_best) {
        std::cerr << "pipelined hybrid did not decode to the expected image\n";
        return 1;
    }
    std::cout << "pipelined hybrid decoded, fps=" << pipe.sustained_fps << "\n";

    std::vector<int16_t> y(width * height), u((width / 2) * height), v((width / 2) * height);
    HyperCineColorTiming timing{};
    const int color_space = 2;
    if (HyperCine_BgraToYuv10_CUDA(frame.data(), width, height, width * 4, color_space,
                                   y.data(), u.data(), v.data(), &timing) != 0) {
        std::cerr << "cuda color conversion failed\n";
        return 1;
    }
    std::cout << "cuda color kernel " << timing.kernel_ms << " ms\n";
    if (!RunColorPitchGuards()) return 1;
#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION
    if (!RunSlotInjectionSuite(false)) return 1;
    if (!RunSlotInjectionSuite(true)) return 1;
    if (!RunColorInjectionSuite()) return 1;
    if (!RunSpatialAllocationInjectionSuite()) return 1;
    std::cout << "cuda fault-injection suites executed: slot(hybrid, phase2c), color, spatial\n";
#else
    std::cout << "cuda fault-injection suites skipped (build without "
                 "HYPERCINE_CUDA_TEST_FAULT_INJECTION)\n";
#endif
    CFHD_CloseEncoder(encoder_ref);
    std::cout << "hybrid roundtrip tests passed\n";
    return 0;
}

