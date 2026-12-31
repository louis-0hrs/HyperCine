// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "../src/core/filmscan3_backend.h"
#include <iostream>
#include <algorithm>
#include <sstream>
#include <utility>
namespace metal_test {
using namespace hypercine::standalone;
inline void Equal(const Plane& cpu,const Plane& metal,int plane,int level,int band) {
    if(cpu.width!=metal.width || cpu.height!=metal.height || cpu.stride!=metal.stride || cpu.pixels.size()!=metal.pixels.size())
        throw std::runtime_error("Metal plane layout differs");
    // Include padding, not only visible samples or hashes.
    for(std::size_t i=0;i<cpu.pixels.size();++i)if(cpu.pixels[i]!=metal.pixels[i]) {
        std::ostringstream s;s<<"plane="<<plane<<" level="<<level<<" band="<<band<<" x="<<i%cpu.stride
            <<" y="<<i/cpu.stride<<" cpu="<<cpu.pixels[i]<<" metal="<<metal.pixels[i];throw std::runtime_error(s.str());
    }
}
inline void EqualPacket(const std::vector<uint8_t>& cpu,const std::vector<uint8_t>& metal) {
    const auto n=std::min(cpu.size(),metal.size());
    std::size_t at=0;while(at<n && cpu[at]==metal[at])++at;
    if(at!=n || cpu.size()!=metal.size()) {
        std::ostringstream s;s<<"CFHD byte="<<at<<" cpu_size="<<cpu.size()<<" metal_size="<<metal.size();
        if(at<n)s<<" cpu="<<unsigned(cpu[at])<<" metal="<<unsigned(metal[at]);
        throw std::runtime_error(s.str());
    }
}
class Audit final : public detail::Frontend {
    unsigned wave_=0;
    FilmScan3Geometry geometry_;
    bool native_planes_;
    void Compare(const detail::FrontendFrame& cpu,const detail::FrontendFrame& metal) {
        for(int c=0;c<3;++c) {
            Equal(cpu.color[c],metal.color[c],c,0,0);
            for(int l=0;l<3;++l)for(int b=0;b<4;++b)
                Equal(cpu.levels[c][l].bands[b],metal.levels[c][l].bands[b],c,l+1,b);
        }
        ++frames;levels+=9;
    }
public:
    // Carries the geometry like the real frontend: Encode() reads it from here,
    // so a 4K audit run must not silently report the 1080p default (#45).
    std::shared_ptr<detail::Frontend> gpu;
    explicit Audit(FilmScan3Geometry geometry = {},bool native_planes=false)
        : geometry_(geometry), native_planes_(native_planes),
          gpu(native_planes ? detail::MetalNativePlaneFrontend(geometry) : detail::MetalFrontend(geometry)) {}
    FilmScan3Geometry Geometry() const noexcept override { return geometry_; }
    unsigned frames=0,levels=0;
    detail::FrontendFrame Transform(const uint8_t* p,std::size_t n,int w,int h,std::size_t s,bool=false) override {
        auto cpu=detail::CpuFrontend()->Transform(p,n,w,h,s,true);
        auto metal=gpu->Transform(p,n,w,h,s,true);
        Compare(cpu,metal);
        return metal;
    }
    detail::FrontendFrame TransformPlanes(const Planes& planes,bool=false) override {
        auto metal=gpu->TransformPlanes(planes,true);
        const auto t=detail::ReadMetalTiming(*gpu);
        const auto n=frames+1;
        const auto pixels=static_cast<std::size_t>(geometry_.width)*geometry_.height;
        if(!native_planes_ || gpu->Backend()!=detail::FrontendBackend::Metal ||
           t.command_buffers!=n || t.waits!=n || t.wavelet_dispatches!=27*n || t.color_dispatches ||
           t.upload_copies!=3*n || t.uploaded_bytes!=4*pixels*n || t.readback_copies!=39*n ||
           t.buffer_allocations!=41 || t.workspace_generation!=1)
            throw std::runtime_error("incomplete native Metal plane audit");
        auto cpu=detail::CpuFrontend(geometry_,WaveletIsa::Scalar)->TransformPlanes(planes,true);
        // The CPU retains the validated caller storage, including pitch and
        // any spare tail. Metal uploads only active samples into tight color
        // surfaces. Pack just the CPU color copies and keep Equal strict on
        // the entire Metal layout and all 36 unmodified wavelet bands.
        for (auto& p:cpu.color) {
            if (p.stride==p.width && p.pixels.size()==static_cast<std::size_t>(p.width)*p.height)
                continue;
            Plane packed(p.width,p.height);
            for (int y=0;y<p.height;++y)
                std::copy_n(p.pixels.data()+static_cast<std::size_t>(y)*p.stride,p.width,
                            packed.pixels.data()+static_cast<std::size_t>(y)*packed.stride);
            p=std::move(packed);
        }
        Compare(cpu,metal);
        return metal;
    }
    Planes Convert(const uint8_t* p,std::size_t n,int w,int h,std::size_t s) override {
        auto cpu=ConvertFilmScan3Bgra(p,n,w,h,s);auto metal=gpu->Convert(p,n,w,h,s);
        for(int c=0;c<3;++c)Equal(cpu[c],metal[c],c,0,0);
        wave_=0;++frames;return metal;
    }
    WaveletLevel Forward(const Plane& p,int s) override {
        auto cpu=ForwardLevel(p,s);auto metal=gpu->Forward(p,s);
        for(int b=0;b<4;++b)Equal(cpu.bands[b],metal.bands[b],wave_/3,wave_%3+1,b);
        ++wave_;++levels;return metal;
    }
    std::string DeviceName() const override {return gpu->DeviceName();}
    void Report() const {
        const auto t=detail::ReadMetalTiming(*gpu);
        if(native_planes_)
            std::cout<<"Native Metal uploads="<<t.upload_copies<<" wavelets="<<t.wavelet_dispatches
                <<" readbacks="<<t.readback_copies<<" commands="<<t.command_buffers
                <<" buffers="<<t.buffer_allocations<<'\n';
        std::cout<<"Metal device: "<<DeviceName()<<"; audited frames="<<frames<<" levels="<<levels
            <<" color_gpu_ms="<<t.color_gpu_ms<<" wavelet_gpu_ms="<<t.wavelet_gpu_ms
            <<" upload_ms="<<t.upload_ms<<" readback_ms="<<t.readback_ms<<" submit_ms="<<t.submit_ms
            <<" wait_ms="<<t.wait_ms<<" peak_shared_buffer_bytes="<<t.peak_buffer_bytes<<" peak_device_allocated_bytes="<<t.peak_device_allocated_bytes<<'\n';
    }
};
}
