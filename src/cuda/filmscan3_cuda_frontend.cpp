// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../core/encoder_backend_selection.h"
#include "filmscan3_cuda_stats.h"
#include "wavelet_cuda_internal.h"
#include "hypercine/wavelet.h"
#include <algorithm>
#include <atomic>
#include <cuda_runtime.h>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <utility>

namespace hypercine { namespace standalone { namespace detail {
// Accounting only: a monotonic total of successful spatial launches across every
// session in this process. It is never read to decide whether a launch should fail,
// so it cannot make one session observe another session's state.
std::atomic<std::uint64_t> g_cuda_spatial_dispatches_total{0};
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

// Round element count up to 128 int16_t elements (256-byte device alignment).
constexpr std::size_t Align128Elements(std::size_t elements) noexcept {
    return (elements + 127u) & ~std::size_t{127u};
}

// Session-owned RAII CUDA stream and contiguous device workspace (#259 C3).
//
// Lazily initialized on the first valid spatial launch (after active-device
// binding validation) so ProbeCudaEncoderDevice, SelectBackend, and session
// construction perform zero device allocations. Once initialized on `device_`,
// a single non-blocking stream and a single 256-byte-aligned device allocation
// (sub-allocated into source, horiz_low, horiz_high, and 4 contiguous output
// subbands) are reused across all 6 spatial dispatches per frame, across
// frames, across Reset(), and across mid-frame error retries.
class SessionWorkspace {
public:
    struct Views {
        cudaStream_t stream = nullptr;
        int16_t* d_source = nullptr;
        int16_t* d_horiz_low = nullptr;
        int16_t* d_horiz_high = nullptr;
        int16_t* d_bands_base = nullptr;
    };

    explicit SessionWorkspace(int device) noexcept : device_(device) {}

    ~SessionWorkspace() noexcept {
        if (!stream_ && !buffer_) return;
        int previous = -1;
        const bool have_prev = (cudaGetDevice(&previous) == cudaSuccess);
        if (!have_prev) (void)cudaGetLastError();
        const bool switched = have_prev && previous != device_ &&
                              (cudaSetDevice(device_) == cudaSuccess);
        if (!switched && have_prev && previous != device_) (void)cudaGetLastError();
        if (stream_) {
            (void)cudaStreamSynchronize(stream_);
            (void)cudaStreamDestroy(stream_);
            stream_ = nullptr;
        }
        if (buffer_) {
            (void)cudaFree(buffer_);
            buffer_ = nullptr;
        }
        if (switched) {
            (void)cudaSetDevice(previous);
        }
    }

    SessionWorkspace(const SessionWorkspace&) = delete;
    SessionWorkspace& operator=(const SessionWorkspace&) = delete;

    Views Acquire(int min_width, int min_height, std::size_t band_elems) {
        if (!stream_) {
            CheckCuda(cudaStreamCreateWithFlags(&stream_, cudaStreamNonBlocking),
                      "cudaStreamCreateWithFlags");
            stream_creations_.fetch_add(1, std::memory_order_relaxed);
        }

        const std::size_t req_source = Align128Elements(
            static_cast<std::size_t>(min_width) * static_cast<std::size_t>(min_height));
        const std::size_t req_horiz = Align128Elements(
            static_cast<std::size_t>(min_width / 2) * static_cast<std::size_t>(min_height));
        const std::size_t req_bands = Align128Elements(4u * band_elems);
        const std::size_t req_total = req_source + 2u * req_horiz + req_bands;

        if (!buffer_ || req_source > source_cap_ || req_horiz > horiz_cap_ || req_bands > bands_cap_) {
            if (buffer_) {
                CheckCuda(cudaStreamSynchronize(stream_), "cudaStreamSynchronize");
            }
            int16_t* replacement = nullptr;
            const std::size_t alloc_bytes = req_total * sizeof(int16_t);
            CheckCuda(cudaMalloc(reinterpret_cast<void**>(&replacement), alloc_bytes), "cudaMalloc");
            if (buffer_) {
                (void)cudaFree(buffer_);
            }
            buffer_ = replacement;
            source_cap_ = req_source;
            horiz_cap_ = req_horiz;
            bands_cap_ = req_bands;
            workspace_bytes_.store(alloc_bytes, std::memory_order_relaxed);
            buffer_allocations_.fetch_add(1, std::memory_order_relaxed);
        }

        Views out;
        out.stream = stream_;
        out.d_source = buffer_;
        out.d_horiz_low = out.d_source + source_cap_;
        out.d_horiz_high = out.d_horiz_low + horiz_cap_;
        out.d_bands_base = out.d_horiz_high + horiz_cap_;
        return out;
    }

    CudaWorkspaceStats Stats() const noexcept {
        CudaWorkspaceStats stats;
        stats.stream_creations = stream_creations_.load(std::memory_order_relaxed);
        stats.buffer_allocations = buffer_allocations_.load(std::memory_order_relaxed);
        stats.workspace_bytes = workspace_bytes_.load(std::memory_order_relaxed);
        return stats;
    }

private:
    int device_ = -1;
    cudaStream_t stream_ = nullptr;
    int16_t* buffer_ = nullptr;
    std::size_t source_cap_ = 0;
    std::size_t horiz_cap_ = 0;
    std::size_t bands_cap_ = 0;
    std::atomic<std::uint64_t> stream_creations_{0};
    std::atomic<std::uint64_t> buffer_allocations_{0};
    std::atomic<std::size_t> workspace_bytes_{0};
};

// Drains any queued async stream operations if Forward() exits via exception,
// ensuring caller-owned host buffers are never still referenced by in-flight
// DMA while the stack unwinds.
struct StreamDrainOnUnwind {
    cudaStream_t stream = nullptr;
    bool committed = false;
    ~StreamDrainOnUnwind() noexcept {
        if (!committed && stream) {
            (void)cudaStreamSynchronize(stream);
            (void)cudaGetLastError();
        }
    }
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
        workspace_.emplace(device_);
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
    CudaWorkspaceStats WorkspaceStats() const noexcept {
        return workspace_ ? workspace_->Stats() : CudaWorkspaceStats{};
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
private:
    Planes Convert(const uint8_t* data, std::size_t bytes, int width, int height,
                   std::size_t stride) override {
        // Color conversion remains the existing scalar FilmScan3 implementation.
        return ConvertFilmScan3Bgra(data, bytes, width, height, stride);
    }
    FrontendFrame TransformPlanes(const Planes& planes, bool audit) override {
        ValidateFilmScan3Planes(planes, geometry_);
        // Bound every plane by its validated stride and height, as the native
        // session input does.
        for (const auto& plane : planes) {
            const auto extent = static_cast<std::size_t>(plane.stride) * plane.height;
            if (plane.pixels.size() != extent)
                throw std::invalid_argument("CUDA FilmScan3 planes require exact storage extents");
        }
        if (audit) {
            return WaveletPyramid(*this, planes, true);
        }
        // Non-audit production path: read directly from `const Planes& planes`
        // without deep-copying all 3 input planes into `WaveletPyramid` by value
        // only to discard `out.color[c].pixels` immediately afterwards.
        FrontendFrame out;
        for (int c = 0; c < 3; ++c) {
            out.color[c].width = planes[c].width;
            out.color[c].height = planes[c].height;
            out.color[c].stride = planes[c].stride;
            out.color[c].pixels = AlignedVector<int16_t>{};
            auto& levels = out.levels[c];
            levels[0] = Forward(planes[c], 0);
            levels[1] = Forward(levels[0].bands[0], 2);
            levels[0].bands[0].pixels = AlignedVector<int16_t>{};
            levels[2] = Forward(levels[1].bands[0], 0);
            levels[1].bands[0].pixels = AlignedVector<int16_t>{};
        }
        return out;
    }
    WaveletLevel Forward(const Plane& input, int prescale) override {
        ValidateWaveletInput(input, prescale);
        // The middle level has FilmScan3's special prescale-2 rounding semantics
        // and intentionally remains on the existing CPU path.
        if (prescale == 2) return ForwardLevel(input, prescale);

        // A caller can move the session to another thread or change its
        // current device between frames. Refuse before creating a stream
        // or buffers and leave the caller's device selection untouched.
        int current = -1;
        CheckCuda(cudaGetDevice(&current), "cudaGetDevice");
        if (current != device_)
            throw std::runtime_error("CUDA FilmScan3 session device changed");

        WaveletLevel output{{Plane(input.width/2,input.height/2),
                             Plane(input.width/2,input.height/2),
                             Plane(input.width/2,input.height/2),
                             Plane(input.width/2,input.height/2)}};

        const int cap_w = (std::max)(geometry_.width, input.width);
        const int cap_h = (std::max)(geometry_.height, input.height);
        const int cap_out_stride = ((cap_w / 2) + 7) & ~7;
        const std::size_t cap_band_elems =
            static_cast<std::size_t>(cap_out_stride) * static_cast<std::size_t>(cap_h / 2);

        const int band_stride = output.bands[0].stride;
        const std::size_t band_elems =
            static_cast<std::size_t>(band_stride) * static_cast<std::size_t>(output.bands[0].height);

        const auto ws = workspace_->Acquire(cap_w, cap_h, cap_band_elems);
        StreamDrainOnUnwind drain{ws.stream, false};

        int16_t* d_ll = ws.d_bands_base;
        int16_t* d_lh = d_ll + band_elems;
        int16_t* d_hl = d_lh + band_elems;
        int16_t* d_hh = d_hl + band_elems;

        const auto input_width_bytes = static_cast<std::size_t>(input.width) * sizeof(int16_t);
        if (input.stride == input.width) {
            CheckCuda(cudaMemcpyAsync(ws.d_source, input.pixels.data(),
                                      input_width_bytes * static_cast<std::size_t>(input.height),
                                      cudaMemcpyHostToDevice, ws.stream),
                      "CUDA FilmScan3 upload");
        } else {
            CheckCuda(cudaMemcpy2DAsync(ws.d_source, input_width_bytes,
                                        input.pixels.data(),
                                        static_cast<std::size_t>(input.stride) * sizeof(int16_t),
                                        input_width_bytes, static_cast<std::size_t>(input.height),
                                        cudaMemcpyHostToDevice, ws.stream),
                      "CUDA FilmScan3 upload");
        }

        constexpr unsigned char poison = 0x5a;
        CheckCuda(cudaMemsetAsync(ws.d_bands_base, poison,
                                  4u * band_elems * sizeof(int16_t), ws.stream),
                  "CUDA FilmScan3 poison");

        if (mode_ != CudaTestMode::SkipKernel) {
            if (ShouldFailThisSession()) {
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
            CheckWavelet(HyperCine_ForwardSpatial2DWithScratch_CUDA(
                HYPERCINE_BACKEND_CUDA_REFERENCE,
                ws.d_source, input.width, input.height, input.width,
                ws.d_horiz_low, ws.d_horiz_high,
                d_ll, band_stride,
                d_lh, band_stride,
                d_hl, band_stride,
                d_hh, band_stride, ws.stream), "CUDA FilmScan3 spatial wavelet");
            NoteDispatch();
        }

        int16_t* device_bands[] = {d_ll, d_lh, d_hl, d_hh};
        for (int band = 0; band < 4; ++band) {
            auto& host = output.bands[band];
            const std::size_t row_bytes = static_cast<std::size_t>(host.width) * sizeof(int16_t);
            if (host.stride == host.width) {
                CheckCuda(cudaMemcpyAsync(host.pixels.data(), device_bands[band],
                                          row_bytes * static_cast<std::size_t>(host.height),
                                          cudaMemcpyDeviceToHost, ws.stream),
                          "CUDA FilmScan3 readback");
            } else {
                CheckCuda(cudaMemcpy2DAsync(host.pixels.data(),
                                            static_cast<std::size_t>(host.stride) * sizeof(int16_t),
                                            device_bands[band],
                                            static_cast<std::size_t>(band_stride) * sizeof(int16_t),
                                            row_bytes, static_cast<std::size_t>(host.height),
                                            cudaMemcpyDeviceToHost, ws.stream),
                          "CUDA FilmScan3 readback");
            }
        }
        CheckCuda(cudaStreamSynchronize(ws.stream), "CUDA FilmScan3 synchronize");
        drain.committed = true;
        if (mode_ == CudaTestMode::AlterOutput) output.bands[3].pixels[0] = static_cast<int16_t>(output.bands[3].pixels[0] ^ 0x4000);
        return output;
    }
    std::string DeviceName() const override {
        return std::string(properties_.name) + " CUDA spatial wavelet";
    }
    FilmScan3Geometry geometry_;
    CudaTestMode mode_;
    int device_ = -1;
    cudaDeviceProp properties_{};
    std::optional<SessionWorkspace> workspace_;
    // Fault injection is per session, not per process. A test that arms one session
    // must not be able to trip a concurrent unrelated session's launch, which is
    // exactly what a shared counter did.
    mutable std::atomic<std::uint64_t> dispatches_{0};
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
CudaWorkspaceStats ReadCudaWorkspaceStats(const Frontend& frontend) noexcept {
    const Cuda* cuda = AsCudaConst(frontend);
    return cuda ? cuda->WorkspaceStats() : CudaWorkspaceStats{};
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
