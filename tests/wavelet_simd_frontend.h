// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "core/filmscan3_backend.h"
#include "cpu/wavelet_simd.h"
#include <chrono>

namespace hypercine_test {
// Test/benchmark injection only: reuses the existing encoder and frontend
// ownership seam. No global override or production ISA registration.
class SimdFrontend final : public hypercine::standalone::detail::Frontend {
    using Clock=std::chrono::steady_clock;
    hypercine::detail::CpuIsa isa_;
    bool profile_;
    static int Floor4(int v) { return v>=0?v/4:-((-v+3)/4); }
    Clock::time_point Start() const {
        return profile_ ? Clock::now() : Clock::time_point{};
    }
    double Elapsed(Clock::time_point start) const {
        return profile_ ? std::chrono::duration<double,std::milli>(Clock::now()-start).count() : 0.0;
    }
    hypercine::standalone::WaveletLevel ForwardUntimed(const hypercine::standalone::Plane& in,int prescale) {
        using namespace hypercine::standalone;
        detail::ValidateWaveletInput(in,prescale);
        WaveletLevel out{{Plane(in.width/2,in.height/2),Plane(in.width/2,in.height/2),
                         Plane(in.width/2,in.height/2),Plane(in.width/2,in.height/2)}};
        Plane low(in.width/2,in.height),high(in.width/2,in.height);
        const Plane* source=&in;
        Plane scaled(1,1);
        if (prescale) {
            scaled=Plane(in.width,in.height);
            for (int y=0;y<in.height;++y) for (int x=0;x<in.width;++x)
                scaled.pixels[y*scaled.stride+x]=static_cast<int16_t>(Floor4(in.pixels[y*in.stride+x]+3));
            source=&scaled;
        }
        auto require=[](HyperCineStatus status) { if(status) throw std::runtime_error("SIMD transform failed"); };
        require(hypercine::detail::ForwardHorizontal26(isa_,source->pixels.data(),in.width,in.height,source->stride,
            low.pixels.data(),low.stride,high.pixels.data(),high.stride));
        if (prescale) for (int y=0;y<in.height;++y) for (int x=0;x<in.width/2;++x)
            low.pixels[y*low.stride+x]=static_cast<int16_t>(Floor4(int(in.pixels[y*in.stride+2*x])+in.pixels[y*in.stride+2*x+1]+3));
        auto& b=out.bands;
        require(hypercine::detail::ForwardVertical26(isa_,low.pixels.data(),low.width,low.height,low.stride,
            b[0].pixels.data(),b[0].stride,b[2].pixels.data(),b[2].stride));
        require(hypercine::detail::ForwardVertical26(isa_,high.pixels.data(),high.width,high.height,high.stride,
            b[1].pixels.data(),b[1].stride,b[3].pixels.data(),b[3].stride));
        return out;
    }
public:
    // Opt-in stage attribution for the benchmark. The default stays off so the
    // existing packet-identity test keeps its original path and timing.
    // conversion_ms and wavelet_ms cover this frontend's own calls; host carries
    // the encoder's quant/coefficient-hash/entropy/framing stages, accumulated
    // across frames and read as per-frame deltas by the measuring caller.
    double conversion_ms=0.0;
    double wavelet_ms=0.0;
    hypercine::standalone::detail::HostTiming host;
    explicit SimdFrontend(hypercine::detail::CpuIsa isa,bool profile=false):isa_(isa),profile_(profile) {
        if (!hypercine::detail::WaveletSimdAvailable(isa)) throw std::runtime_error("ISA unavailable");
    }
    std::string DeviceName() const override { return "test-only CPU SIMD"; }
    bool ProfileHost() const override { return profile_; }
    void RecordHostTiming(const hypercine::standalone::detail::HostTiming& timing) override {
        if (!profile_) return;
        host.quant_ms+=timing.quant_ms;
        host.coefficient_hash_ms+=timing.coefficient_hash_ms;
        host.entropy_ms+=timing.entropy_ms;
        host.framing_ms+=timing.framing_ms;
    }
    // Declared, not inherited: the session geometry of this injection is the
    // 1920x1080 the packet test drives it with. A frontend that silently reported
    // some other shape would be exactly the unvalidated-default hazard this
    // declaration replaces.
    hypercine::standalone::FilmScan3Geometry Geometry() const noexcept override {
        return hypercine::standalone::FilmScan3Geometry{1920, 1080};
    }
    hypercine::standalone::Planes Convert(const uint8_t* p,std::size_t n,int w,int h,std::size_t s) override {
        const auto start=Start();
        auto out=hypercine::standalone::ConvertFilmScan3Bgra(p,n,w,h,s);
        conversion_ms+=Elapsed(start);
        return out;
    }
    hypercine::standalone::WaveletLevel Forward(const hypercine::standalone::Plane& in,int prescale) override {
        const auto start=Start();
        auto out=ForwardUntimed(in,prescale);
        wavelet_ms+=Elapsed(start);
        return out;
    }
};
}
