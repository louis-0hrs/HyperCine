// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "filmscan3_backend.h"
#include "encoder_session_config.h"
#include "../cpu/cg709.h"
#include "filmscan3_memory.h"
namespace hypercine { namespace standalone { namespace detail {
namespace {
bool FilmScan3AdmissionFormOk(std::size_t width, std::size_t height) noexcept {
    return width >= 128 && height >= 24 && width % 128 == 0 && height % 8 == 0 &&
           width <= static_cast<std::size_t>(kMaxWireDimension) &&
           height <= static_cast<std::size_t>(kMaxWireDimension);
}
}  // namespace
FilmScan3MemoryAdmission CheckFilmScan3MemoryAdmission(
    FilmScan3Geometry geometry, std::size_t workspace_budget_bytes,
    std::size_t input_padding_bytes, FilmScan3WorkspaceInput input) noexcept {
    FilmScan3MemoryAdmission admission;
    if (geometry.width <= 0 || geometry.height <= 0) {
        admission.form = true;
        return admission;
    }
    const auto width = static_cast<std::size_t>(geometry.width);
    const auto height = static_cast<std::size_t>(geometry.height);
    if (!FilmScan3AdmissionFormOk(width, height)) {
        admission.form = true;
        return admission;
    }
    const auto model = ModelFilmScan3Workspace(width, height, input_padding_bytes, input);
    if (!model.ok) {
        // A size_t overflow is a resource refusal, never a shape claim.
        admission.arithmetic = true;
        return admission;
    }
    admission.resident_bytes = model.resident_bytes;
    admission.sample_capacity_bytes = model.sample_capacity_bytes;
    // Independent axes. Callers choose precedence for the summary string.
    admission.workspace_budget = model.resident_bytes > workspace_budget_bytes;
    admission.sample_cap = !model.sample_capacity_fits_writer;
    admission.pixel_budget = width > kMaxPlaneElements / height;
    return admission;
}
const char* FilmScan3MemoryRefusalName(
    const FilmScan3MemoryAdmission& admission) noexcept {
    if (admission.form)
        return "FilmScan3 refusal reason: form (width%128, height%8, wire bound)";
    if (admission.arithmetic)
        return "FilmScan3 refusal reason: workspace-budget (size_t arithmetic overflow)";
    if (admission.workspace_budget)
        return "FilmScan3 refusal reason: workspace-budget (resident total exceeds declared memory budget)";
    if (admission.sample_cap)
        return "FilmScan3 refusal reason: sample-cap (geometric sample capacity exceeds writer chunk limit)";
    if (admission.pixel_budget)
        return "FilmScan3 refusal reason: pixel-budget (width*height exceeds kMaxPlaneElements)";
    return "";
}
FrontendFrame WaveletPyramid(Frontend& frontend, Planes color, bool audit) {
    FrontendFrame out;
    out.color=std::move(color);
    for(int c=0;c<3;++c) {
        auto& levels=out.levels[c];
        levels[0]=frontend.Forward(out.color[c],0);
        levels[1]=frontend.Forward(levels[0].bands[0],2);
        levels[2]=frontend.Forward(levels[1].bands[0],0);
        if(!audit) {
            out.color[c].pixels=AlignedVector<int16_t>{};
            levels[0].bands[0].pixels=AlignedVector<int16_t>{};
            levels[1].bands[0].pixels=AlignedVector<int16_t>{};
        }
    }
    return out;
}
FrontendFrame Frontend::Transform(const uint8_t* p,std::size_t n,int w,int h,std::size_t s,bool audit) {
    return WaveletPyramid(*this,Convert(p,n,w,h,s),audit);
}
FrontendFrame Frontend::TransformPlanes(const Planes&,bool) {
    throw std::logic_error("planes-domain input is not supported by this backend");
}
namespace {
class BoundFrontend final : public Frontend {
    const std::shared_ptr<Frontend> inner_;
    const FilmScan3Geometry geometry_;
    const BlockQuantizer quantize_;

    void RequireBoundGeometry() const {
        const auto current=inner_->Geometry();
        if(current.width!=geometry_.width || current.height!=geometry_.height ||
           current.sample_capacity_bytes!=geometry_.sample_capacity_bytes)
            throw std::invalid_argument("frontend declaration changed after session binding");
    }
    void RequirePlaneGeometry(const Planes& planes) const {
        if(planes[0].width!=geometry_.width || planes[0].height!=geometry_.height ||
           planes[1].width!=geometry_.width/2 || planes[1].height!=geometry_.height ||
           planes[2].width!=geometry_.width/2 || planes[2].height!=geometry_.height)
            throw std::invalid_argument("planes differ from the bound session geometry");
    }
public:
    BoundFrontend(std::shared_ptr<Frontend> inner, FilmScan3Geometry geometry, BlockQuantizer quantize)
        : inner_(std::move(inner)), geometry_(geometry), quantize_(quantize) {}
    BlockQuantizer Quantizer() const noexcept override { return quantize_; }
    FilmScan3Geometry Geometry() const noexcept override { return geometry_; }
    FrontendBackend Backend() const noexcept override { return inner_->Backend(); }
    WaveletIsa Isa() const noexcept override { return inner_->Isa(); }
    std::string DeviceName() const override { return inner_->DeviceName(); }
    bool ProfileHost() const override { return inner_->ProfileHost(); }
    void RecordHostTiming(const HostTiming& timing) override { inner_->RecordHostTiming(timing); }
    Planes Convert(const uint8_t* data,std::size_t bytes,int width,int height,std::size_t stride) override {
        RequireBoundGeometry();
        return inner_->Convert(data,bytes,width,height,stride);
    }
    WaveletLevel Forward(const Plane& plane,int prescale) override {
        RequireBoundGeometry();
        return inner_->Forward(plane,prescale);
    }
    FrontendFrame Transform(const uint8_t* data,std::size_t bytes,int width,int height,
                            std::size_t stride,bool audit) override {
        // Check the live declaration against the installation-time snapshot,
        // not against another live query. No backend dispatch, frame allocation
        // or packet assembly is allowed after a mismatch.
        RequireBoundGeometry();
        if(width!=geometry_.width || height!=geometry_.height)
            throw std::invalid_argument("transform dimensions differ from the bound session");
        return inner_->Transform(data,bytes,width,height,stride,audit);
    }
    FrontendFrame TransformPlanes(const Planes& planes,bool audit) override {
        // Same session-bound check as Transform: a changed declaration or a
        // foreign plane shape must fail before any backend dispatch.
        RequireBoundGeometry();
        RequirePlaneGeometry(planes);
        return inner_->TransformPlanes(planes,audit);
    }
    bool OverlapsNextFrame() const noexcept override { return inner_->OverlapsNextFrame(); }
    void SubmitTransform(const uint8_t* data,std::size_t bytes,int width,int height,
                         std::size_t stride,bool audit) override {
        RequireBoundGeometry();
        if(width!=geometry_.width || height!=geometry_.height)
            throw std::invalid_argument("transform dimensions differ from the bound session");
        inner_->SubmitTransform(data,bytes,width,height,stride,audit);
    }
    FrontendFrame CompleteTransform() override {
        RequireBoundGeometry();
        return inner_->CompleteTransform();
    }
    void AbandonTransform() noexcept override { inner_->AbandonTransform(); }
    void ReleaseBorrowedFrame() noexcept override { inner_->ReleaseBorrowedFrame(); }
    void BeginInputStage(const uint8_t* data, std::size_t bytes, int width, int height,
                         std::size_t stride) override {
        RequireBoundGeometry();
        if(width!=geometry_.width || height!=geometry_.height)
            throw std::invalid_argument("staged frame differs from the bound session");
        inner_->BeginInputStage(data, bytes, width, height, stride);
    }
    void FinishInputStage() override { inner_->FinishInputStage(); }
};
class Cpu final : public Frontend {
    FilmScan3Geometry geometry_;
    // `Auto` is stored as-is and stays live: it means "follow the process-global
    // default", which is exactly what the default-constructed encoder and the C API
    // always did. Freezing it here would make the shared CPU frontend cache whatever
    // the switch happened to be at first use, forever. Only an explicit ISA
    // request becomes session-owned, and that is resolved once at construction.
    WaveletIsa requested_;
    WaveletIsa resolved_;
    using Converter = decltype(&ConvertFilmScan3Bgra);
    const Converter convert_;

    static Converter SelectConverter(Cg709Isa isa) {
        switch (isa) {
            case Cg709Isa::Scalar: return ConvertFilmScan3Bgra;
            case Cg709Isa::Neon:
#if defined(__ARM_NEON)
                return ConvertFilmScan3BgraNeon;
#else
                throw std::runtime_error("NEON CG709 conversion is unavailable in this build");
#endif
        }
        throw std::invalid_argument("invalid FilmScan3 CG709 ISA");
    }
public:
    explicit Cpu(FilmScan3Geometry geometry = {}, WaveletIsa isa = WaveletIsa::Auto,
                 Cg709Isa color_isa = DefaultCpuCg709())
        : geometry_(geometry), requested_(isa),
          resolved_(isa == WaveletIsa::Auto ? WaveletIsa::Auto : ResolveWaveletIsa(isa)),
          convert_(SelectConverter(color_isa)) {}
    // Internal x86 selection binds an already-checked converter directly.
    Cpu(FilmScan3Geometry geometry, WaveletIsa isa, Converter convert)
        : geometry_(geometry), requested_(isa),
          resolved_(isa == WaveletIsa::Auto ? WaveletIsa::Auto : ResolveWaveletIsa(isa)),
          convert_(convert) {}
    FrontendBackend Backend() const noexcept override { return FrontendBackend::Cpu; }
    FilmScan3Geometry Geometry() const noexcept override { return geometry_; }
    WaveletIsa Isa() const noexcept override {
        return requested_ == WaveletIsa::Auto ? ResolveWaveletIsa(WaveletIsa::Auto) : resolved_;
    }
private:
    Planes Convert(const uint8_t* p,std::size_t n,int w,int h,std::size_t s) override {
        return convert_(p,n,w,h,s);
    }
    WaveletLevel Forward(const Plane& p,int s) override {
        return requested_ == WaveletIsa::Auto ? ForwardLevel(p,s) : ForwardLevel(p,s,resolved_);
    }
    FrontendFrame TransformPlanes(const Planes& planes,bool audit) override {
        return WaveletPyramid(*this,planes,audit);
    }
    std::string DeviceName() const override {
        switch (Isa()) {
        case WaveletIsa::Avx2: return "CPU AVX2";
        case WaveletIsa::Avx512: return "CPU AVX-512";
        case WaveletIsa::Neon: return "CPU neon";
        default: return "CPU scalar";
        }
    }
};
}
std::shared_ptr<Frontend> BindFrontend(std::shared_ptr<Frontend> frontend,
                                       hypercine::detail::CpuIsa quantization) {
    using hypercine::detail::CpuIsa;
    if(!frontend)throw std::invalid_argument("null FilmScan3 frontend");
    const auto geometry=frontend->Geometry();
    ValidateFilmScan3Geometry(geometry);
    if (quantization!=CpuIsa::Auto && frontend->Backend()!=FrontendBackend::Cpu)
        throw std::invalid_argument("explicit quantization requires a CPU frontend");
    const auto quantize=SelectQuantizer(quantization);
    return std::make_shared<BoundFrontend>(std::move(frontend),geometry,quantize);
}
std::shared_ptr<Frontend> CpuFrontend() { static auto cpu=std::make_shared<Cpu>();return cpu; }
std::shared_ptr<Frontend> CpuFrontend(FilmScan3Geometry geometry) {
    ValidateFilmScan3Geometry(geometry);
    return std::make_shared<Cpu>(geometry);
}
std::shared_ptr<Frontend> CpuFrontend(FilmScan3Geometry geometry, WaveletIsa isa) {
    ValidateFilmScan3Geometry(geometry);
    return std::make_shared<Cpu>(geometry, isa);
}
std::shared_ptr<Frontend> CpuFrontendWithCg709(FilmScan3Geometry geometry, WaveletIsa wavelet,
                                               hypercine::detail::CpuIsa color) {
    ValidateFilmScan3Geometry(geometry);
    return std::make_shared<Cpu>(geometry,wavelet,SelectCg709(color));
}
std::shared_ptr<Frontend> CpuFrontend(FilmScan3Geometry geometry, WaveletIsa isa, Cg709Isa color_isa) {
    ValidateFilmScan3Geometry(geometry);
    return std::make_shared<Cpu>(geometry, isa, color_isa);
}
std::shared_ptr<Frontend> SelectFrontend(FilmScan3Backend backend, FilmScan3Geometry geometry) {
    // S2: consult the S1 workspace model before any backend factory. This is
    // the same admission the capability/session path uses, so 8K/12K/17K (and
    // any future sample-cap/workspace refusal) cannot reach a factory here.
    const auto admission = CheckFilmScan3MemoryAdmission(geometry);
    if (!admission.admitted()) {
        const char* reason = FilmScan3MemoryRefusalName(admission);
        if (admission.form) throw std::invalid_argument(reason);
        throw std::length_error(reason);
    }
    ValidateFilmScan3Geometry(geometry);
    switch(backend) {
        case FilmScan3Backend::Cpu: return CpuFrontend(geometry);
        // Explicit Metal must not silently degrade: MetalFrontend throws.
        case FilmScan3Backend::Metal: return MetalFrontend(geometry);
        case FilmScan3Backend::MetalOrCpu:
            try { return MetalFrontend(geometry); }
            catch(const std::runtime_error&) { return CpuFrontend(geometry); }
    }
    throw std::invalid_argument("invalid FilmScan3 backend");
}
std::shared_ptr<Frontend> SelectFrontend(FilmScan3Backend backend, MetalFactory factory) {
    switch(backend) {
        case FilmScan3Backend::Cpu: return CpuFrontend();
        case FilmScan3Backend::Metal: return factory();
        case FilmScan3Backend::MetalOrCpu:
            try { return factory(); } catch(const std::runtime_error&) { return CpuFrontend(); }
    }
    throw std::invalid_argument("invalid FilmScan3 backend");
}
#ifndef HYPERCINE_METAL_AVAILABLE
EncoderDevice ProbeMetalEncoderDevice() { return {}; }
std::shared_ptr<Frontend> MetalFrontend() { throw std::runtime_error("Metal backend not built"); }
std::shared_ptr<Frontend> MetalFrontend(FilmScan3Geometry) { throw std::runtime_error("Metal backend not built"); }
std::shared_ptr<Frontend> MetalNativePlaneFrontend(FilmScan3Geometry) { throw std::runtime_error("Metal backend not built"); }
MetalTiming ReadMetalTiming(const Frontend&) { throw std::runtime_error("Metal backend not built"); }
void FailNextMetalCompletion(Frontend&) { throw std::runtime_error("Metal backend not built"); }
void SetMetalWorkspaceBudget(Frontend&, std::uint64_t) { throw std::runtime_error("Metal backend not built"); }
MetalWorkspaceFacts ReadMetalWorkspaceFacts(const Frontend&) { throw std::runtime_error("Metal backend not built"); }
void SetMetalWorkspaceLimitsForTests(Frontend&, const MetalWorkspaceFacts&) { throw std::runtime_error("Metal backend not built"); }
void ClearMetalWorkspaceLimitsForTests(Frontend&) { throw std::runtime_error("Metal backend not built"); }
void FailMetalWorkspaceAllocationAfter(Frontend&, unsigned) { throw std::runtime_error("Metal backend not built"); }
#endif
#ifndef HYPERCINE_CUDA_AVAILABLE
// The stub CUDA layer compiles, so the symbols exist, but no device is reachable.
// Report the backend absent instead of relying on a later launch failure, and let
// a session factory call fail loudly rather than return a fake frontend.
EncoderDevice ProbeCudaEncoderDevice() { return {}; }
std::shared_ptr<Frontend> CudaFrontend(FilmScan3Geometry, CudaTestMode) {
    throw std::runtime_error("CUDA backend not built");
}
std::shared_ptr<Frontend> CudaSessionFrontend(FilmScan3Geometry) {
    throw std::runtime_error("CUDA backend not built");
}
#endif
void ValidateFilmScan3Input(const uint8_t* input,std::size_t bytes,int width,int height,std::size_t stride) {
    ValidateFilmScan3Geometry({width,height});
    const auto row=static_cast<std::size_t>(width)*4;
    if(!input || reinterpret_cast<std::uintptr_t>(input)%16 || stride<row || stride%16 ||
       stride>(std::numeric_limits<std::size_t>::max()-row)/(height-1) || bytes<stride*(height-1)+row)
        throw std::invalid_argument("FilmScan3 BGRA requires aligned complete storage");
}
void ValidateWaveletInput(const Plane& p,int prescale) {
    if(p.width<6 || p.height<6 || p.width>kMaxDimension || p.height>kMaxDimension ||
       p.width%2 || p.height%2 || p.stride<p.width || p.stride%8 ||
       !PlaneStorageFits(p.stride,p.height) ||
       p.pixels.size()<static_cast<std::size_t>(p.stride)*p.height || (prescale!=0 && prescale!=2))
        throw std::invalid_argument("invalid spatial dimensions, storage or prescale");
}
}}}
