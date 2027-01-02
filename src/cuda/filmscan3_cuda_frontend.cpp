// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../core/encoder_backend_selection.h"
#include "filmscan3_cuda_stats.h"
#include "hypercine/wavelet.h"
#include "wavelet_cuda_internal.h"
#include <atomic>
#include <cuda_runtime.h>
#include <cstdint>
#include <sstream>
#include <stdexcept>
#include <utility>

namespace hypercine { namespace standalone { namespace detail {
// Accounting only: monotonic totals of successful spatial wavelet and CG709
// color-conversion launches across every session in this process. Neither is
// read to decide whether a launch should fail, so they cannot leak session state.
std::atomic<std::uint64_t> g_cuda_spatial_dispatches_total{0};
std::atomic<std::uint64_t> g_cuda_color_dispatches_total{0};
namespace {

[[noreturn]] void ThrowCuda(cudaError_t error, const char* operation) {
    std::ostringstream message;
    message << operation << ": " << cudaGetErrorString(error);
    throw std::runtime_error(message.str());
}
void CheckCuda(cudaError_t error, const char* operation) {
    if (error != cudaSuccess) ThrowCuda(error, operation);
}
void CheckWavelet(HyperCineStatus status, const char* operation) {
    if (status != HYPERCINE_STATUS_SUCCESS) {
        std::ostringstream message;
        message << operation << " returned status " << static_cast<int>(status);
        throw std::runtime_error(message.str());
    }
}

class DeviceBuffer {
public:
    explicit DeviceBuffer(std::size_t elements) {
        CheckCuda(cudaMalloc(reinterpret_cast<void**>(&pointer_), elements * sizeof(int16_t)), "cudaMalloc");
    }
    ~DeviceBuffer() { if (pointer_) cudaFree(pointer_); }
    DeviceBuffer(const DeviceBuffer&) = delete;
    DeviceBuffer& operator=(const DeviceBuffer&) = delete;
    int16_t* get() const noexcept { return pointer_; }
private:
    int16_t* pointer_ = nullptr;
};

class DeviceByteBuffer {
public:
    explicit DeviceByteBuffer(std::size_t bytes) {
        CheckCuda(cudaMalloc(reinterpret_cast<void**>(&pointer_), bytes), "cudaMalloc");
    }
    ~DeviceByteBuffer() { if (pointer_) cudaFree(pointer_); }
    DeviceByteBuffer(const DeviceByteBuffer&) = delete;
    DeviceByteBuffer& operator=(const DeviceByteBuffer&) = delete;
    uint8_t* get() const noexcept { return pointer_; }
private:
    uint8_t* pointer_ = nullptr;
};

class Stream {
public:
    Stream() { CheckCuda(cudaStreamCreate(&stream_), "cudaStreamCreate"); }
    ~Stream() { if (stream_) cudaStreamDestroy(stream_); }
    Stream(const Stream&) = delete;
    Stream& operator=(const Stream&) = delete;
    operator cudaStream_t() const noexcept { return stream_; }
private:
    cudaStream_t stream_ = nullptr;
};

// Declared after device buffers so stack unwinding drains queued stream work
// before buffer destructors release device memory.
class StreamDrainOnUnwind {
public:
    explicit StreamDrainOnUnwind(cudaStream_t stream) noexcept : stream_(stream) {}
    ~StreamDrainOnUnwind() {
        if (armed_ && stream_) {
            if (cudaStreamSynchronize(stream_) != cudaSuccess) {
                (void)cudaGetLastError();
            }
        }
    }
    void Disarm() noexcept { armed_ = false; }
    StreamDrainOnUnwind(const StreamDrainOnUnwind&) = delete;
    StreamDrainOnUnwind& operator=(const StreamDrainOnUnwind&) = delete;
private:
    cudaStream_t stream_ = nullptr;
    bool armed_ = true;
};

class Cuda final : public Frontend {
public:
    Cuda(FilmScan3Geometry geometry, CudaTestMode mode)
        : geometry_(geometry), mode_(mode) {
        ValidateFilmScan3Geometry(geometry_);
        if (!HyperCine_IsCUDAAvailable()) throw std::runtime_error("CUDA device unavailable");
        // Allocations, streams and spatial kernels use the calling thread's
        // current CUDA device. Record the same ordinal for this frontend.
        CheckCuda(cudaGetDevice(&device_), "cudaGetDevice");
        CheckCuda(cudaGetDeviceProperties(&properties_, device_), "cudaGetDeviceProperties");
    }
    FilmScan3Geometry Geometry() const noexcept override { return geometry_; }
    bool Matches(const EncoderDevice& facts) const noexcept {
        return facts.cuda_hardware_observed && facts.cuda_available &&
               facts.cuda_device_ordinal == device_ &&
               facts.cuda_total_global_memory_bytes == properties_.totalGlobalMem;
    }
    // Identity is the class, not a caller-supplied field: a CPU frontend cannot
    // masquerade as CUDA and a CUDA frontend cannot pass for the scalar reference.
    FrontendBackend Backend() const noexcept override { return FrontendBackend::Cuda; }
    // Test seam accessors; see filmscan3_cuda_stats.h. Instance-scoped by design.
    // Public only because the free seam functions reach them; this class is an
    // internal implementation detail of the CUDA frontend, not a public API.
    std::uint64_t DispatchCount() const noexcept {
        return dispatches_.load(std::memory_order_relaxed);
    }
    std::uint64_t ColorDispatchCount() const noexcept {
        return color_dispatches_.load(std::memory_order_relaxed);
    }
    void ArmFailureAfter(std::uint64_t value) noexcept {
        fail_after_.store(value, std::memory_order_relaxed);
    }
    // `fail_after_ == 0` means disarmed. Reads only this session's counters.
    bool ShouldFailThisSession() const noexcept {
        const std::uint64_t fail_after = fail_after_.load(std::memory_order_relaxed);
        if (!fail_after) return false;
        return dispatches_.load(std::memory_order_relaxed) >= fail_after;
    }
    void NoteDispatch() noexcept {
        dispatches_.fetch_add(1, std::memory_order_relaxed);
        g_cuda_spatial_dispatches_total.fetch_add(1, std::memory_order_relaxed);
    }
    void NoteColorDispatch() noexcept {
        color_dispatches_.fetch_add(1, std::memory_order_relaxed);
        g_cuda_color_dispatches_total.fetch_add(1, std::memory_order_relaxed);
    }
private:
    void RequireBoundCudaDevice() const {
        // A caller can move the session to another thread or change its
        // current device between frames. Refuse before creating a stream
        // or buffers and leave the caller's device selection untouched.
        int current = -1;
        CheckCuda(cudaGetDevice(&current), "cudaGetDevice");
        if (current != device_)
            throw std::runtime_error("CUDA FilmScan3 session device changed");
    }

    [[noreturn]] void InjectMidframeFailure() const {
        // Real, deterministic CUDA failure (allocation of size_t max).
        // Measured on this driver: the next cudaMalloc still succeeds,
        // but cudaPeekAtLastError stays at out-of-memory until cleared.
        // Clear it here so the failed frame cannot leak that status.
        void* sink = nullptr;
        const cudaError_t err = cudaMalloc(&sink, static_cast<std::size_t>(-1));
        if (err == cudaSuccess) {
            if (sink) cudaFree(sink);
            throw std::runtime_error("CUDA FilmScan3 mid-frame failure: injection did not fail");
        }
        cudaGetLastError();
        std::ostringstream message;
        message << "CUDA FilmScan3 mid-frame failure: " << cudaGetErrorString(err)
                << " code=" << static_cast<int>(err);
        throw std::runtime_error(message.str());
    }

    WaveletLevel ForwardDevicePlane(const int16_t* d_source, int width, int height,
                                    int src_stride, cudaStream_t stream) {
        WaveletLevel output{{Plane(width / 2, height / 2),
                             Plane(width / 2, height / 2),
                             Plane(width / 2, height / 2),
                             Plane(width / 2, height / 2)}};
        DeviceBuffer ll(static_cast<std::size_t>(output.bands[0].stride) * output.bands[0].height);
        DeviceBuffer lh(static_cast<std::size_t>(output.bands[1].stride) * output.bands[1].height);
        DeviceBuffer hl(static_cast<std::size_t>(output.bands[2].stride) * output.bands[2].height);
        DeviceBuffer hh(static_cast<std::size_t>(output.bands[3].stride) * output.bands[3].height);
        StreamDrainOnUnwind drain(stream);

        constexpr unsigned char poison = 0x5a;
        for (auto* pointer : {ll.get(), lh.get(), hl.get(), hh.get()})
            CheckCuda(cudaMemsetAsync(pointer, poison,
                      static_cast<std::size_t>(output.bands[0].stride) * output.bands[0].height * sizeof(int16_t),
                      stream), "CUDA FilmScan3 poison");

        if (mode_ != CudaTestMode::SkipKernel) {
            if (ShouldFailThisSession()) {
                InjectMidframeFailure();
            }
            CheckWavelet(HyperCine_ForwardSpatial2D_CUDA(
                HYPERCINE_BACKEND_CUDA_REFERENCE,
                d_source, width, height, src_stride,
                ll.get(), output.bands[0].stride,
                lh.get(), output.bands[1].stride,
                hl.get(), output.bands[2].stride,
                hh.get(), output.bands[3].stride, stream), "CUDA FilmScan3 spatial wavelet");
            NoteDispatch();
        }

        int16_t* device_bands[] = {ll.get(), lh.get(), hl.get(), hh.get()};
        for (int band = 0; band < 4; ++band) {
            auto& host = output.bands[band];
            CheckCuda(cudaMemcpy2DAsync(host.pixels.data(),
                        static_cast<std::size_t>(host.stride) * sizeof(int16_t),
                        device_bands[band],
                        static_cast<std::size_t>(host.stride) * sizeof(int16_t),
                        static_cast<std::size_t>(host.width) * sizeof(int16_t), host.height,
                        cudaMemcpyDeviceToHost, stream), "CUDA FilmScan3 readback");
        }
        CheckCuda(cudaStreamSynchronize(stream), "CUDA FilmScan3 synchronize");
        drain.Disarm();
        if (mode_ == CudaTestMode::AlterOutput)
            output.bands[3].pixels[0] = static_cast<int16_t>(output.bands[3].pixels[0] ^ 0x4000);
        return output;
    }

    Planes Convert(const uint8_t* data, std::size_t bytes, int width, int height,
                   std::size_t stride) override {
        ValidateFilmScan3Input(data, bytes, width, height, stride);
        RequireBoundCudaDevice();

        Planes out{Plane(width, height), Plane(width / 2, height), Plane(width / 2, height)};
        const std::size_t row_bytes = static_cast<std::size_t>(width) * 4u;
        Stream stream;
        DeviceByteBuffer d_bgra(row_bytes * static_cast<std::size_t>(height));
        DeviceBuffer d_y(static_cast<std::size_t>(out[0].stride) * out[0].height);
        DeviceBuffer d_cr(static_cast<std::size_t>(out[1].stride) * out[1].height);
        DeviceBuffer d_cb(static_cast<std::size_t>(out[2].stride) * out[2].height);
        StreamDrainOnUnwind drain(stream);

        CheckCuda(cudaMemcpy2DAsync(d_bgra.get(), row_bytes,
                                    data, stride,
                                    row_bytes, static_cast<std::size_t>(height),
                                    cudaMemcpyHostToDevice, stream),
                  "CUDA FilmScan3 BGRA upload");
        CheckWavelet(ConvertCg709Bgra_Reference(
                         d_bgra.get(), width, height, row_bytes,
                         d_y.get(), out[0].stride,
                         d_cr.get(), out[1].stride,
                         d_cb.get(), out[2].stride,
                         stream),
                     "CUDA FilmScan3 CG709 color convert");
        NoteColorDispatch();

        const int16_t* device_planes[] = {d_y.get(), d_cr.get(), d_cb.get()};
        for (int c = 0; c < 3; ++c) {
            CheckCuda(cudaMemcpy2DAsync(
                          out[c].pixels.data(),
                          static_cast<std::size_t>(out[c].stride) * sizeof(int16_t),
                          device_planes[c],
                          static_cast<std::size_t>(out[c].stride) * sizeof(int16_t),
                          static_cast<std::size_t>(out[c].width) * sizeof(int16_t),
                          static_cast<std::size_t>(out[c].height),
                          cudaMemcpyDeviceToHost, stream),
                      "CUDA FilmScan3 CG709 readback");
        }
        CheckCuda(cudaStreamSynchronize(stream), "CUDA FilmScan3 CG709 synchronize");
        drain.Disarm();
        return out;
    }

    FrontendFrame Transform(const uint8_t* data, std::size_t bytes, int width, int height,
                            std::size_t stride, bool audit) override {
        ValidateFilmScan3Input(data, bytes, width, height, stride);
        RequireBoundCudaDevice();

        const int chroma_width = width / 2;
        const int y_stride = (width + 7) & ~7;
        const int c_stride = (chroma_width + 7) & ~7;
        const std::size_t row_bytes = static_cast<std::size_t>(width) * 4u;

        Stream stream;
        DeviceByteBuffer d_bgra(row_bytes * static_cast<std::size_t>(height));
        DeviceBuffer d_y(static_cast<std::size_t>(y_stride) * static_cast<std::size_t>(height));
        DeviceBuffer d_cr(static_cast<std::size_t>(c_stride) * static_cast<std::size_t>(height));
        DeviceBuffer d_cb(static_cast<std::size_t>(c_stride) * static_cast<std::size_t>(height));
        StreamDrainOnUnwind drain(stream);

        CheckCuda(cudaMemcpy2DAsync(d_bgra.get(), row_bytes,
                                    data, stride,
                                    row_bytes, static_cast<std::size_t>(height),
                                    cudaMemcpyHostToDevice, stream),
                  "CUDA FilmScan3 BGRA upload");
        CheckWavelet(ConvertCg709Bgra_Reference(
                         d_bgra.get(), width, height, row_bytes,
                         d_y.get(), y_stride,
                         d_cr.get(), c_stride,
                         d_cb.get(), c_stride,
                         stream),
                     "CUDA FilmScan3 CG709 color convert");
        NoteColorDispatch();

        FrontendFrame out;
        const int16_t* d_planes[] = {d_y.get(), d_cr.get(), d_cb.get()};
        const int plane_widths[] = {width, chroma_width, chroma_width};
        const int plane_strides[] = {y_stride, c_stride, c_stride};

        if (audit) {
            out.color = Planes{Plane(width, height),
                               Plane(chroma_width, height),
                               Plane(chroma_width, height)};
            for (int c = 0; c < 3; ++c) {
                CheckCuda(cudaMemcpy2DAsync(
                              out.color[c].pixels.data(),
                              static_cast<std::size_t>(out.color[c].stride) * sizeof(int16_t),
                              d_planes[c],
                              static_cast<std::size_t>(plane_strides[c]) * sizeof(int16_t),
                              static_cast<std::size_t>(plane_widths[c]) * sizeof(int16_t),
                              static_cast<std::size_t>(height),
                              cudaMemcpyDeviceToHost, stream),
                          "CUDA FilmScan3 CG709 audit readback");
            }
        }

        for (int c = 0; c < 3; ++c) {
            auto& levels = out.levels[c];
            // Level 1 consumes device {Y, Cr, Cb} directly without host round-trip.
            levels[0] = ForwardDevicePlane(d_planes[c], plane_widths[c], height, plane_strides[c], stream);
            // Level 2 retains FilmScan3's prescale-2 CPU path.
            levels[1] = ForwardLevel(levels[0].bands[0], 2);
            // Level 3 executes on CUDA.
            levels[2] = Forward(levels[1].bands[0], 0);
            if (!audit) {
                out.color[c].pixels = AlignedVector<int16_t>{};
                levels[0].bands[0].pixels = AlignedVector<int16_t>{};
                levels[1].bands[0].pixels = AlignedVector<int16_t>{};
            }
        }
        drain.Disarm();
        return out;
    }

    FrontendFrame TransformPlanes(const Planes& planes, bool audit) override {
        ValidateFilmScan3Planes(planes, geometry_);
        // The shared pyramid copies the source planes. Bound that copy by the
        // validated stride and height, as the native session input does.
        for (const auto& plane : planes) {
            const auto extent = static_cast<std::size_t>(plane.stride) * plane.height;
            if (plane.pixels.size() != extent)
                throw std::invalid_argument("CUDA FilmScan3 planes require exact storage extents");
        }
        return WaveletPyramid(*this, planes, audit);
    }

    WaveletLevel Forward(const Plane& input, int prescale) override {
        ValidateWaveletInput(input, prescale);
        // The middle level has FilmScan3's special prescale-2 rounding semantics
        // and intentionally remains on the existing CPU path.
        if (prescale == 2) return ForwardLevel(input, prescale);

        RequireBoundCudaDevice();

        Stream stream;
        DeviceBuffer source(static_cast<std::size_t>(input.stride) * input.height);
        StreamDrainOnUnwind drain(stream);

        const auto input_width_bytes = static_cast<std::size_t>(input.width) * sizeof(int16_t);
        CheckCuda(cudaMemcpy2DAsync(source.get(),
                    static_cast<std::size_t>(input.stride) * sizeof(int16_t),
                    input.pixels.data(),
                    static_cast<std::size_t>(input.stride) * sizeof(int16_t),
                    input_width_bytes, input.height, cudaMemcpyHostToDevice, stream),
                  "CUDA FilmScan3 upload");

        auto output = ForwardDevicePlane(source.get(), input.width, input.height, input.stride, stream);
        drain.Disarm();
        return output;
    }

    std::string DeviceName() const override {
        return std::string(properties_.name) + " CUDA spatial wavelet";
    }
    FilmScan3Geometry geometry_;
    CudaTestMode mode_;
    int device_ = -1;
    cudaDeviceProp properties_{};
    // Fault injection is per session, not per process. A test that arms one session
    // must not be able to trip a concurrent unrelated session's launch, which is
    // exactly what a shared counter did.
    mutable std::atomic<std::uint64_t> dispatches_{0};
    mutable std::atomic<std::uint64_t> color_dispatches_{0};
    mutable std::atomic<std::uint64_t> fail_after_{0};
};
} // namespace

namespace {
// The test-facing functions below are documented in filmscan3_cuda_stats.h. They
// reach the per-session state through the concrete type, so the public Frontend
// interface stays free of test seams.
Cuda* AsCuda(const Frontend& frontend) {
    return dynamic_cast<Cuda*>(const_cast<Frontend*>(&frontend));
}
const Cuda* AsCudaConst(const Frontend& frontend) {
    return dynamic_cast<const Cuda*>(&frontend);
}
}  // namespace

bool CudaSessionMatchesProbe(const Frontend& frontend, const EncoderDevice& facts) noexcept {
    const auto* cuda = AsCudaConst(frontend);
    // Only injected test doubles can pair with synthetic, unbound facts.
    return cuda ? cuda->Matches(facts) : facts.cuda_device_ordinal == -1;
}

std::uint64_t CudaSpatialDispatchCount(const Frontend& frontend) noexcept {
    const Cuda* cuda = AsCudaConst(frontend);
    return cuda ? cuda->DispatchCount() : 0;
}
std::uint64_t ProcessCudaSpatialDispatchTotal() noexcept {
    return g_cuda_spatial_dispatches_total.load(std::memory_order_relaxed);
}
std::uint64_t CudaColorDispatchCount(const Frontend& frontend) noexcept {
    const Cuda* cuda = AsCudaConst(frontend);
    return cuda ? cuda->ColorDispatchCount() : 0;
}
std::uint64_t ProcessCudaColorDispatchTotal() noexcept {
    return g_cuda_color_dispatches_total.load(std::memory_order_relaxed);
}
void ArmCudaMidframeFailureAfter(Frontend& frontend, std::uint64_t successful_dispatches) {
    Cuda* cuda = AsCuda(frontend);
    if (!cuda) throw std::invalid_argument("mid-frame injection requires a CUDA frontend");
    cuda->ArmFailureAfter(successful_dispatches);
}
bool CudaSpatialLaunchShouldFail(const Frontend& frontend) noexcept {
    const Cuda* cuda = AsCudaConst(frontend);
    return cuda ? cuda->ShouldFailThisSession() : false;
}

std::shared_ptr<Frontend> CudaFrontend(FilmScan3Geometry geometry, CudaTestMode mode) {
    return std::make_shared<Cuda>(geometry,mode);
}

std::shared_ptr<Frontend> CudaSessionFrontend(FilmScan3Geometry geometry) {
    return std::make_shared<Cuda>(geometry,CudaTestMode::Normal);
}

EncoderDevice ProbeCudaEncoderDevice() {
    // Presence and size only. No queue, stream, buffer, frame or kernel is created
    // here, so probing cannot allocate a session-sized workspace or move a byte.
    EncoderDevice facts;
    int device_count = 0;
    if (cudaGetDeviceCount(&device_count) != cudaSuccess || device_count <= 0) {
        cudaGetLastError();
        return facts;
    }
    int device = -1;
    cudaDeviceProp properties{};
    if (cudaGetDevice(&device) != cudaSuccess ||
        cudaGetDeviceProperties(&properties, device) != cudaSuccess) {
        cudaGetLastError();
        return facts;
    }
    facts.cuda_hardware_observed = true;
    facts.cuda_available = HyperCine_IsCUDAAvailable();
    if (facts.cuda_available) facts.cuda_device_ordinal = device;
    facts.cuda_total_global_memory_bytes = facts.cuda_available
        ? static_cast<std::uint64_t>(properties.totalGlobalMem) : 0;
    return facts;
}

}}} // namespace hypercine::standalone::detail
