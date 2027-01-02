// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "cpu/wavelet_simd.h"
#include <vector>
#include "test_vectors.h"
#include <algorithm>
#include <iostream>
#include <limits>
#include <stdexcept>
#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#else
#include <sys/mman.h>
#include <unistd.h>
#endif

using namespace hypercine::detail;
using Buffer=HyperCineTest::AlignedVector<int16_t>;
namespace {
std::size_t cases=0;
constexpr int16_t canary=12345;
void Check(bool ok,const char* message) { if (!ok) throw std::runtime_error(message); }
using Kernel=HyperCineStatus(*)(CpuIsa,const int16_t*,int,int,int,int16_t*,int,int16_t*,int);
int16_t Pattern(int x,int y,int w,int h,int pattern,uint32_t& seed) {
    seed=seed*1664525u+1013904223u;
    switch(pattern) {
    case 0:return 0;
    case 1:return 32767;
    case 2:return -32768;
    case 3:return (x+y)%2 ? -32768 : 32767;
    case 4:return x==w/2 && y==h/2 ? -32768 : 0;
    case 5:return static_cast<int16_t>((x*19+y*37)%33-16);
    case 6:return static_cast<int16_t>(int(seed>>16)-32768);
    default:return x<w/2 ? -32768 : 32767;
    }
}
void Compare(CpuIsa isa,bool vertical,int w,int h,int pad,int offset,int pattern) {
    const int ss=w+pad, ow=vertical?w:w/2, oh=vertical?h/2:h;
    const int ls=ow+pad, hs=ow+pad+3;
    const std::size_t prefix=32+offset, suffix=32;
    Buffer src(prefix+std::size_t(ss)*h+suffix,canary);
    Buffer l(prefix+std::size_t(ls)*oh+suffix,canary),q(prefix+std::size_t(hs)*oh+suffix,canary);
    auto rl=l,rq=q;
    uint32_t seed=0x1337beefu;
    for (int y=0;y<h;++y) for (int x=0;x<w;++x)
        src[prefix+std::size_t(y)*ss+x]=Pattern(x,y,w,h,pattern,seed);
    const auto original=src;
    const auto kernel=vertical?ForwardVertical26:ForwardHorizontal26;
    const auto scalar=vertical?HyperCine_ForwardVertical26_CPU:HyperCine_ForwardHorizontal26_CPU;
    Check(scalar(src.data()+prefix,w,h,ss,rl.data()+prefix,ls,rq.data()+prefix,hs)==0,"scalar status");
    for (int repeat=0;repeat<3;++repeat) {
        Check(kernel(isa,src.data()+prefix,w,h,ss,l.data()+prefix,ls,q.data()+prefix,hs)==0,"SIMD status");
        Check(l==rl && q==rq,"coefficient or output redzone/padding mismatch");
        Check(src==original,"source modified");
        // Change all source guards/padding: output must never depend on them.
        for (std::size_t i=0;i<src.size();++i) {
            bool active=i>=prefix && i<prefix+std::size_t(ss)*h && (i-prefix)%ss<std::size_t(w);
            if (!active) src[i]=static_cast<int16_t>(repeat*20000-30000);
        }
        // Restore before checking that the next invocation leaves source intact.
        if (repeat<2) {
            auto poisoned=src;
            Check(kernel(isa,src.data()+prefix,w,h,ss,l.data()+prefix,ls,q.data()+prefix,hs)==0,"poison status");
            Check(l==rl && q==rq && src==poisoned,"padding-dependent result or source write");
            src=original;
        }
    }
    ++cases;
}
// Put the final input sample against an inaccessible page. Unlike canaries,
// this detects a vector read that runs beyond the final logical row.
struct Guarded {
    void* allocation=nullptr;
    std::size_t bytes=0;
    int16_t* data=nullptr;
    explicit Guarded(std::size_t samples) {
#ifdef _WIN32
        SYSTEM_INFO info; GetSystemInfo(&info); const auto page=info.dwPageSize;
#else
        const auto page=static_cast<std::size_t>(sysconf(_SC_PAGESIZE));
#endif
        const auto payload=((samples*2+page-1)/page)*page;
        bytes=payload+page;
#ifdef _WIN32
        allocation=VirtualAlloc(nullptr,bytes,MEM_COMMIT|MEM_RESERVE,PAGE_READWRITE);
        if (!allocation) throw std::runtime_error("VirtualAlloc failed");
        DWORD previous=0;
        if (!VirtualProtect(static_cast<char*>(allocation)+payload,page,PAGE_NOACCESS,&previous)) {
            VirtualFree(allocation,0,MEM_RELEASE); throw std::runtime_error("VirtualProtect failed");
        }
#else
        allocation=mmap(nullptr,bytes,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
        if (allocation==MAP_FAILED) throw std::runtime_error("mmap failed");
        if (mprotect(static_cast<char*>(allocation)+payload,page,PROT_NONE)) {
            munmap(allocation,bytes); throw std::runtime_error("mprotect failed");
        }
#endif
        data=reinterpret_cast<int16_t*>(static_cast<char*>(allocation)+payload)-samples;
    }
    Guarded(const Guarded&)=delete;
    Guarded& operator=(const Guarded&)=delete;
    ~Guarded() {
#ifdef _WIN32
        VirtualFree(allocation,0,MEM_RELEASE);
#else
        munmap(allocation,bytes);
#endif
    }
};
void ComparePrescale2(CpuIsa isa,int w,int h,int pad,int offset,int pattern) {
    const int ss=w+pad, ow=w/2, oh=h;
    const int ls=ow+pad, hs=ow+pad+3;
    const std::size_t prefix=32+offset, suffix=32;
    Buffer src(prefix+std::size_t(ss)*h+suffix,canary);
    Buffer l(prefix+std::size_t(ls)*oh+suffix,canary),q(prefix+std::size_t(hs)*oh+suffix,canary);
    auto rl=l,rq=q;
    uint32_t seed=0x1337beefu;
    for (int y=0;y<h;++y) for (int x=0;x<w;++x)
        src[prefix+std::size_t(y)*ss+x]=Pattern(x,y,w,h,pattern,seed);
    const auto original=src;
    auto floor4=[](int v)->int16_t { return static_cast<int16_t>(v>=0?v/4:-((-v+3)/4)); };
    Buffer scaled(std::size_t(w)*h,0);
    for (int y=0;y<h;++y) for (int x=0;x<w;++x)
        scaled[std::size_t(y)*w+x]=floor4(int(src[prefix+std::size_t(y)*ss+x])+3);
    Check(HyperCine_ForwardHorizontal26_CPU(scaled.data(),w,h,w,rl.data()+prefix,ls,rq.data()+prefix,hs)==0,
          "prescale2 reference status");
    for (int y=0;y<h;++y) for (int x=0;x<ow;++x)
        rl[prefix+std::size_t(y)*ls+x]=floor4(
            int(src[prefix+std::size_t(y)*ss+2*x])+src[prefix+std::size_t(y)*ss+2*x+1]+3);
    for (int repeat=0;repeat<2;++repeat) {
        Check(ForwardHorizontal26Prescale2(isa,src.data()+prefix,w,h,ss,
            l.data()+prefix,ls,q.data()+prefix,hs)==0,"prescale2 SIMD status");
        Check(l==rl && q==rq,"prescale2 coefficient or output redzone/padding mismatch");
        Check(src==original,"prescale2 source modified");
        for (std::size_t i=0;i<src.size();++i) {
            bool active=i>=prefix && i<prefix+std::size_t(ss)*h && (i-prefix)%ss<std::size_t(w);
            if (!active) src[i]=static_cast<int16_t>(repeat?32767:-32768);
        }
        auto poisoned=src;
        Check(ForwardHorizontal26Prescale2(isa,src.data()+prefix,w,h,ss,
            l.data()+prefix,ls,q.data()+prefix,hs)==0,"prescale2 poison status");
        Check(l==rl && q==rq && src==poisoned,"prescale2 padding-dependent result or source write");
        src=original;
    }
    ++cases;
}
void PageBounds(CpuIsa isa) {
    for (int w=6;w<=98;w+=2) for (bool vertical:{false,true}) {
        const int h=6,ow=vertical?w:w/2,oh=vertical?h/2:h;
        Guarded src(w*h),low(ow*oh),high(ow*oh);
        std::fill_n(src.data,w*h,int16_t(-32768));
        Check((vertical?ForwardVertical26:ForwardHorizontal26)(isa,src.data,w,h,w,
            low.data,ow,high.data,ow)==0,"page-boundary status");
        ++cases;
    }
    for (int w=6;w<=98;w+=2) {
        const int h=6,ow=w/2;
        Guarded src(w*h),low(ow*h),high(ow*h);
        std::fill_n(src.data,w*h,int16_t(-32768));
        Check(ForwardHorizontal26Prescale2(isa,src.data,w,h,w,low.data,ow,high.data,ow)==0,
              "prescale2 page-boundary status");
        ++cases;
    }
    // Narrow odd widths are legal for vertical passes (e.g., odd chroma columns).
    for (int w : {1,3,5,7,9,15,17,31,33,63,65}) {
        const int h=6;
        Guarded src(w*h),low(w*(h/2)),high(w*(h/2));
        std::fill_n(src.data,w*h,int16_t(-32768));
        Check(ForwardVertical26(isa,src.data,w,h,w,low.data,w,high.data,w)==0,
              "narrow odd vertical page-boundary status");
        ++cases;
    }
}
void InverseCase(CpuIsa isa, bool vertical, int w, int h, int pattern, int pad) {
    const int ow = vertical ? w : 2*w, oh = vertical ? 2*h : h;
    const int ls = w+pad, hs = w+2*pad, ds = ow+pad;
    const int start = pad ? 33 : 32;
    Buffer low(start+ls*h+32, canary), high(start+hs*h+32, canary);
    Buffer dst(start+ds*oh+32, canary);
    auto expected = dst;
    uint32_t seed = 0x1337beefu;
    for (int y=0; y<h; ++y) for (int x=0; x<w; ++x) {
        low[start+y*ls+x] = Pattern(x,y,w,h,pattern,seed);
        high[start+y*hs+x] = Pattern(x,y,w,h,pattern == 6 ? 6 : (pattern+2)%8,seed);
    }
    const auto scalar = vertical ? HyperCine_InverseVertical26_CPU : HyperCine_InverseHorizontal26_CPU;
    const auto inverse = vertical ? InverseVertical26 : InverseHorizontal26;
    Check(scalar(low.data()+start,ls,high.data()+start,hs,w,h,expected.data()+start,ds)==0,
          "inverse reference failed");
    for (int repeat=0; repeat<2; ++repeat) {
        const auto saved_low = low, saved_high = high;
        const auto count2 = InverseAvxDispatchCount(CpuIsa::Avx2);
        const auto count512 = InverseAvxDispatchCount(CpuIsa::Avx512);
        Check(inverse(isa,low.data()+start,ls,high.data()+start,hs,w,h,dst.data()+start,ds)==0,
              "inverse status");
        Check(InverseAvxDispatchCount(CpuIsa::Avx2)-count2 == (isa==CpuIsa::Avx2) &&
              InverseAvxDispatchCount(CpuIsa::Avx512)-count512 == (isa==CpuIsa::Avx512),
              "wrong inverse kernel entered");
        Check(dst==expected && low==saved_low && high==saved_high, "inverse mismatch or guard write");
        for (int y=0; y<h; ++y) {
            std::fill_n(low.data()+start+y*ls+w,pad,int16_t(-32768));
            std::fill_n(high.data()+start+y*hs+w,2*pad,int16_t(32767));
        }
    }
    ++cases;
}

void InverseBounds(CpuIsa isa) {
    alignas(32) int16_t low[32]{}, high[32]{}, dst[64]{};
    constexpr int limit = (std::numeric_limits<int>::max)();
    for (bool vertical : {false,true}) {
        const auto inverse = vertical ? InverseVertical26 : InverseHorizontal26;
        std::fill_n(dst,64,canary);
        Check(inverse(isa,nullptr,4,high,4,4,4,dst,8)==HYPERCINE_STATUS_INVALID_ARGUMENT,"null low");
        Check(inverse(isa,low,4,nullptr,4,4,4,dst,8)==HYPERCINE_STATUS_INVALID_ARGUMENT,"null high");
        Check(inverse(isa,low,4,high,4,4,4,nullptr,8)==HYPERCINE_STATUS_INVALID_ARGUMENT,"null output");
        Check(inverse(isa,low,3,high,4,4,4,dst,8)==HYPERCINE_STATUS_INVALID_ARGUMENT,"short low stride");
        Check(inverse(isa,low,4,high,3,4,4,dst,8)==HYPERCINE_STATUS_INVALID_ARGUMENT,"short high stride");
        Check(inverse(isa,low,4,high,4,4,4,dst,vertical?3:7)==HYPERCINE_STATUS_INVALID_ARGUMENT,"short dst");
        Check(inverse(isa,low,4,high,4,2,2,dst,8)==HYPERCINE_STATUS_INVALID_ARGUMENT,"missing taps");
        Check(inverse(isa,low,4,high,4,4,4,dst,limit)==HYPERCINE_STATUS_INVALID_ARGUMENT,"dst overflow");
        Check(inverse(isa,low,limit,high,limit,vertical?1:limit,vertical?limit:1,dst,limit)
              ==HYPERCINE_STATUS_INVALID_ARGUMENT,"inverse double overflow");
        if (!WaveletSimdAvailable(isa))
            Check(inverse(isa,low,4,high,4,4,4,dst,8)==HYPERCINE_STATUS_NOT_SUPPORTED,"unsupported inverse");
        Check(std::all_of(dst,dst+64,[](int16_t v){return v==canary;}),"rejected inverse wrote output");
    }
}
void InversePages(CpuIsa isa) {
    for (bool vertical : {false,true}) {
        const auto inverse = vertical ? InverseVertical26 : InverseHorizontal26;
        for (int w=3; w<=67; ++w) {
            Guarded left(3*w), right(3*w), out(6*w);
            std::fill_n(left.data,3*w,int16_t(-32768));
            std::fill_n(right.data,3*w,int16_t(32767));
            Check(inverse(isa,left.data,w,right.data,w,w,3,out.data,vertical?w:2*w)==0,"inverse guard");
            ++cases;
        }
    }
    // Width 1 and 2 are legal for vertical inverse (axis check is height >= 3).
    for (int w : {1,2}) {
        Guarded left(3*w), right(3*w), out(6*w);
        std::fill_n(left.data,3*w,int16_t(-32768));
        std::fill_n(right.data,3*w,int16_t(32767));
        Check(InverseVertical26(isa,left.data,w,right.data,w,w,3,out.data,w)==0,
              "narrow vertical inverse guard");
        ++cases;
    }
}

void InversePyramid(CpuIsa isa, int w, int h) {
    Buffer bands[4];
    uint32_t seed = 0x1337beefu;
    for (auto& band : bands) {
        band.resize(w*h);
        for (auto& v : band) v = Pattern(0,0,w,h,6,seed);
    }
    Buffer a(2*w*h), b(2*w*h), dst(4*w*h), reference(4*w*h);
    Check(HyperCine_InverseSpatial2D_CPU(bands[0].data(),w,bands[1].data(),w,
        bands[2].data(),w,bands[3].data(),w,w,h,reference.data(),2*w)==0,"inverse 2D reference");
    Check(InverseVertical26(isa,bands[0].data(),w,bands[2].data(),w,w,h,a.data(),w)==0 &&
          InverseVertical26(isa,bands[1].data(),w,bands[3].data(),w,w,h,b.data(),w)==0 &&
          InverseHorizontal26(isa,a.data(),w,b.data(),w,w,2*h,dst.data(),2*w)==0 &&
          dst==reference,"inverse 2D reconstruction mismatch");
    ++cases;
}

void Invalid(CpuIsa isa) {
    InverseBounds(isa);
    int16_t src[64]={},low[64]={},high[64]={};
    for (auto kernel:{ForwardHorizontal26,ForwardHorizontal26Prescale2,ForwardVertical26}) {
        Check(kernel(isa,nullptr,6,6,6,low,6,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"null source accepted");
        Check(kernel(isa,src,6,6,6,nullptr,6,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"null low accepted");
        Check(kernel(isa,src,6,6,6,low,6,nullptr,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"null high accepted");
        Check(kernel(isa,src,6,6,5,low,6,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"bad source stride accepted");
        Check(kernel(isa,src,6,6,6,low,2,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"bad output stride accepted");
        Check(kernel(isa,src,6,6,(std::numeric_limits<int>::max)(),low,6,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"overflow extent accepted");
        Check(kernel(isa,src,6,6,6,low,6,high,6)==
            (WaveletSimdAvailable(isa)?HYPERCINE_STATUS_SUCCESS:HYPERCINE_STATUS_NOT_SUPPORTED),"unsupported ISA did not fail closed");
    }
    Check(ForwardHorizontal26(isa,src,5,6,6,low,6,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"odd/short width");
    Check(ForwardHorizontal26Prescale2(isa,src,5,6,6,low,6,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"prescale2 odd/short width");
    Check(ForwardVertical26(isa,src,6,5,6,low,6,high,6)==HYPERCINE_STATUS_INVALID_ARGUMENT,"odd/short height");
}
}
int main() { try {
    Check(ResolveCpuIsa(CpuIsa::Auto)==CpuIsa::Scalar,"production dispatch changed");
    for (auto isa:{CpuIsa::Scalar,CpuIsa::Auto,CpuIsa::Avx2,CpuIsa::Avx512,CpuIsa::Neon,static_cast<CpuIsa>(999)}) Invalid(isa);
    for (auto isa:{CpuIsa::Scalar,CpuIsa::Avx2,CpuIsa::Avx512}) {
        if (!WaveletSimdAvailable(isa)) { std::cout<<"HW_PENDING ISA="<<int(isa)<<'\n';continue; }
        const auto before=cases;
        for (int n=6;n<=130;n+=2) for (int pattern=0;pattern<8;++pattern) {
            Compare(isa,false,n,6,0,0,pattern);
            Compare(isa,false,n,8,7,1,pattern);
            ComparePrescale2(isa,n,6,0,0,pattern);
            ComparePrescale2(isa,n,8,7,1,pattern);
            Compare(isa,true,n-5,n,0,0,pattern);
            Compare(isa,true,n-5,n,9,3,pattern);
        }
        for (const auto size:{std::pair<int,int>{128,128},{256,256},{1920,1080},{3840,2160}})
            for (int pattern=0;pattern<8;++pattern) for (bool vertical:{false,true})
                Compare(isa,vertical,size.first,size.second,8,1,pattern);
        PageBounds(isa);
        const auto forward = cases-before;
        for (int n=3; n<=67; ++n) for (int pattern=0; pattern<8; ++pattern) {
            InverseCase(isa,false,n,1,pattern,0);
            InverseCase(isa,false,n,5,pattern,7);
            InverseCase(isa,true,n-2,n,pattern,0);
            InverseCase(isa,true,n-2,n,pattern,5);
        }
        InversePages(isa);
        InversePyramid(isa,64,64);
        InversePyramid(isa,960,540);
        InversePyramid(isa,1920,1080);
        std::cout << "Forward cases=" << forward << " inverse cases=" << cases-before-forward
                  << " including page guards\n";
        std::cout<<"PASS ISA="<<int(isa)<<" cases="<<cases-before<<'\n';
    }
    std::cout<<"PASS: "<<cases<<" deterministic cases; all coefficients, guards and repeated calls\n";
    return 0;
} catch(const std::exception& e) { std::cerr<<e.what()<<'\n';return 1; } }
