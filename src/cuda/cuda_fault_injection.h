// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#ifndef HYPERCINE_CUDA_FAULT_INJECTION_H
#define HYPERCINE_CUDA_FAULT_INJECTION_H

#include <cuda_runtime.h>
#include <stddef.h>

// Test-only, thread-scoped deterministic failure injection for the CUDA
// allocation / stream / event safety paths. 0 disables a category; n >= 1
// fails the nth and every later creation call of that category until reset.
//
// The whole seam is opt-in via HYPERCINE_CUDA_TEST_FAULT_INJECTION. Without
// that define every wrapper below is an inline pass-through to the CUDA
// runtime: no thread-local state, no counters and no exported test symbols.
#ifdef HYPERCINE_CUDA_TEST_FAULT_INJECTION

#ifdef __cplusplus
extern "C" {
#endif

void HyperCine_CudaTestResetFaultInjection(void);
void HyperCine_CudaTestFailDeviceAllocFrom(int n);
void HyperCine_CudaTestFailAsyncAllocFrom(int n);
void HyperCine_CudaTestFailPinnedAllocFrom(int n);
void HyperCine_CudaTestFailStreamFrom(int n);
void HyperCine_CudaTestFailEventFrom(int n);
// Test-only hook: make cudaMallocAsync return cudaErrorNotSupported without
// counting an injected fault, reproducing a CC < 6.0 allocator on any device.
void HyperCine_CudaTestForceAsyncAllocUnsupported(int enabled);

int HyperCine_CudaTestLiveDeviceAllocs(void);
int HyperCine_CudaTestLivePinnedAllocs(void);
int HyperCine_CudaTestLiveStreams(void);
int HyperCine_CudaTestLiveEvents(void);
int HyperCine_CudaTestUntrackedFrees(void);
int HyperCine_CudaTestCalls(int resource);
int HyperCine_CudaTestInjectedFailures(int resource);

enum HyperCineCudaTestResource {
    HYPERCINE_CUDA_TEST_DEVICE_ALLOC = 0,
    HYPERCINE_CUDA_TEST_ASYNC_ALLOC = 1,
    HYPERCINE_CUDA_TEST_PINNED_ALLOC = 2,
    HYPERCINE_CUDA_TEST_STREAM = 3,
    HYPERCINE_CUDA_TEST_EVENT = 4
};

#ifdef __cplusplus
}

namespace hypercine {
namespace cuda_test {

enum Op {
    kDeviceAlloc = HYPERCINE_CUDA_TEST_DEVICE_ALLOC,
    kAsyncAlloc = HYPERCINE_CUDA_TEST_ASYNC_ALLOC,
    kPinnedAlloc = HYPERCINE_CUDA_TEST_PINNED_ALLOC,
    kStream = HYPERCINE_CUDA_TEST_STREAM,
    kEvent = HYPERCINE_CUDA_TEST_EVENT,
    kOpCount = 5
};

struct State {
    int fail_from[kOpCount] = {};
    int calls[kOpCount] = {};
    int injected[kOpCount] = {};
    int live[kOpCount] = {};
    int untracked_frees = 0;
};

inline thread_local State state;
inline thread_local bool force_async_unsupported = false;

inline bool ShouldFail(int op) {
    ++state.calls[op];
    const int fail_from = state.fail_from[op];
    if (fail_from > 0 && state.calls[op] >= fail_from) {
        // A real runtime failure leaves a sticky last-error behind. Reproduce
        // that deterministically without depending on driver allocation state.
        (void)cudaGetDeviceProperties(nullptr, 0);
        ++state.injected[op];
        return true;
    }
    return false;
}

inline cudaError_t MallocRaw(void** ptr, size_t size) {
    if (ShouldFail(kDeviceAlloc)) {
        if (ptr) *ptr = nullptr;
        return cudaErrorMemoryAllocation;
    }
    const cudaError_t err = cudaMalloc(ptr, size);
    if (err == cudaSuccess) ++state.live[kDeviceAlloc];
    return err;
}

template <typename T>
inline cudaError_t Malloc(T** ptr, size_t size) {
    return MallocRaw(reinterpret_cast<void**>(ptr), size);
}

inline cudaError_t MallocAsyncRaw(void** ptr, size_t size, cudaStream_t stream) {
    if (ShouldFail(kAsyncAlloc)) {
        if (ptr) *ptr = nullptr;
        return cudaErrorMemoryAllocation;
    }
    if (force_async_unsupported) {
        if (ptr) *ptr = nullptr;
        return cudaErrorNotSupported;
    }
    const cudaError_t err = cudaMallocAsync(ptr, size, stream);
    if (err == cudaSuccess) ++state.live[kAsyncAlloc];
    return err;
}

template <typename T>
inline cudaError_t MallocAsync(T** ptr, size_t size, cudaStream_t stream) {
    return MallocAsyncRaw(reinterpret_cast<void**>(ptr), size, stream);
}

inline cudaError_t HostAllocRaw(void** ptr, size_t size, unsigned int flags) {
    if (ShouldFail(kPinnedAlloc)) {
        if (ptr) *ptr = nullptr;
        return cudaErrorMemoryAllocation;
    }
    const cudaError_t err = cudaHostAlloc(ptr, size, flags);
    if (err == cudaSuccess) ++state.live[kPinnedAlloc];
    return err;
}

template <typename T>
inline cudaError_t HostAlloc(T** ptr, size_t size, unsigned int flags) {
    return HostAllocRaw(reinterpret_cast<void**>(ptr), size, flags);
}

inline cudaError_t MallocHostRaw(void** ptr, size_t size) {
    if (ShouldFail(kPinnedAlloc)) {
        if (ptr) *ptr = nullptr;
        return cudaErrorMemoryAllocation;
    }
    const cudaError_t err = cudaMallocHost(ptr, size);
    if (err == cudaSuccess) ++state.live[kPinnedAlloc];
    return err;
}

template <typename T>
inline cudaError_t MallocHost(T** ptr, size_t size) {
    return MallocHostRaw(reinterpret_cast<void**>(ptr), size);
}

inline cudaError_t Free(void* ptr) {
    if (!ptr) return cudaSuccess;
    const cudaError_t err = cudaFree(ptr);
    if (err == cudaSuccess) {
        if (state.live[kDeviceAlloc] > 0) --state.live[kDeviceAlloc];
        else ++state.untracked_frees;
    }
    return err;
}

inline cudaError_t FreeAsync(void* ptr, cudaStream_t stream) {
    if (!ptr) return cudaSuccess;
    const cudaError_t err = cudaFreeAsync(ptr, stream);
    if (err == cudaSuccess) {
        if (state.live[kAsyncAlloc] > 0) --state.live[kAsyncAlloc];
        else ++state.untracked_frees;
    }
    return err;
}

inline cudaError_t HostFree(void* ptr) {
    if (!ptr) return cudaSuccess;
    const cudaError_t err = cudaFreeHost(ptr);
    if (err == cudaSuccess) {
        if (state.live[kPinnedAlloc] > 0) --state.live[kPinnedAlloc];
        else ++state.untracked_frees;
    }
    return err;
}

inline cudaError_t StreamCreate(cudaStream_t* stream) {
    if (ShouldFail(kStream)) {
        if (stream) *stream = nullptr;
        return cudaErrorMemoryAllocation;
    }
    const cudaError_t err = cudaStreamCreate(stream);
    if (err == cudaSuccess) ++state.live[kStream];
    return err;
}

inline cudaError_t StreamCreateWithPriority(cudaStream_t* stream, unsigned int flags, int priority) {
    if (ShouldFail(kStream)) {
        if (stream) *stream = nullptr;
        return cudaErrorMemoryAllocation;
    }
    const cudaError_t err = cudaStreamCreateWithPriority(stream, flags, priority);
    if (err == cudaSuccess) ++state.live[kStream];
    return err;
}

inline cudaError_t StreamDestroy(cudaStream_t stream) {
    if (!stream) return cudaSuccess;
    const cudaError_t err = cudaStreamDestroy(stream);
    if (err == cudaSuccess) {
        if (state.live[kStream] > 0) --state.live[kStream];
        else ++state.untracked_frees;
    }
    return err;
}

inline cudaError_t EventCreate(cudaEvent_t* event) {
    if (ShouldFail(kEvent)) {
        if (event) *event = nullptr;
        return cudaErrorMemoryAllocation;
    }
    const cudaError_t err = cudaEventCreate(event);
    if (err == cudaSuccess) ++state.live[kEvent];
    return err;
}

inline cudaError_t EventCreateWithFlags(cudaEvent_t* event, unsigned int flags) {
    if (ShouldFail(kEvent)) {
        if (event) *event = nullptr;
        return cudaErrorMemoryAllocation;
    }
    const cudaError_t err = cudaEventCreateWithFlags(event, flags);
    if (err == cudaSuccess) ++state.live[kEvent];
    return err;
}

inline cudaError_t EventDestroy(cudaEvent_t event) {
    if (!event) return cudaSuccess;
    const cudaError_t err = cudaEventDestroy(event);
    if (err == cudaSuccess) {
        if (state.live[kEvent] > 0) --state.live[kEvent];
        else ++state.untracked_frees;
    }
    return err;
}

}  // namespace cuda_test
}  // namespace hypercine
#endif  // __cplusplus

#else

#ifdef __cplusplus
// Production build: zero-overhead inline pass-through. Keeping the same names
// lets the call sites be compiled identically in both configurations.
namespace hypercine {
namespace cuda_test {

inline cudaError_t MallocRaw(void** ptr, size_t size) { return cudaMalloc(ptr, size); }

template <typename T>
inline cudaError_t Malloc(T** ptr, size_t size) {
    return cudaMalloc(reinterpret_cast<void**>(ptr), size);
}

inline cudaError_t MallocAsyncRaw(void** ptr, size_t size, cudaStream_t stream) {
    return cudaMallocAsync(ptr, size, stream);
}

template <typename T>
inline cudaError_t MallocAsync(T** ptr, size_t size, cudaStream_t stream) {
    return cudaMallocAsync(reinterpret_cast<void**>(ptr), size, stream);
}

inline cudaError_t HostAllocRaw(void** ptr, size_t size, unsigned int flags) {
    return cudaHostAlloc(ptr, size, flags);
}

template <typename T>
inline cudaError_t HostAlloc(T** ptr, size_t size, unsigned int flags) {
    return cudaHostAlloc(reinterpret_cast<void**>(ptr), size, flags);
}

inline cudaError_t MallocHostRaw(void** ptr, size_t size) { return cudaMallocHost(ptr, size); }

template <typename T>
inline cudaError_t MallocHost(T** ptr, size_t size) {
    return cudaMallocHost(reinterpret_cast<void**>(ptr), size);
}

inline cudaError_t Free(void* ptr) { return cudaFree(ptr); }
inline cudaError_t FreeAsync(void* ptr, cudaStream_t stream) { return cudaFreeAsync(ptr, stream); }
inline cudaError_t HostFree(void* ptr) { return cudaFreeHost(ptr); }
inline cudaError_t StreamCreate(cudaStream_t* stream) { return cudaStreamCreate(stream); }
inline cudaError_t StreamCreateWithPriority(cudaStream_t* stream, unsigned int flags, int priority) {
    return cudaStreamCreateWithPriority(stream, flags, priority);
}
inline cudaError_t StreamDestroy(cudaStream_t stream) { return cudaStreamDestroy(stream); }
inline cudaError_t EventCreate(cudaEvent_t* event) { return cudaEventCreate(event); }
inline cudaError_t EventCreateWithFlags(cudaEvent_t* event, unsigned int flags) {
    return cudaEventCreateWithFlags(event, flags);
}
inline cudaError_t EventDestroy(cudaEvent_t event) { return cudaEventDestroy(event); }

}  // namespace cuda_test
}  // namespace hypercine
#endif  // __cplusplus

#endif  // HYPERCINE_CUDA_TEST_FAULT_INJECTION

#endif  // HYPERCINE_CUDA_FAULT_INJECTION_H
