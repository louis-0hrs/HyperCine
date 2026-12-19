// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/cpu/cg709.h"
#include "../src/core/filmscan3_backend.h"
#include <algorithm>
#include <iostream>
#include <limits>
#include <stdexcept>

using namespace hypercine::standalone;
using hypercine::detail::CpuIsa;

namespace {
void Check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
template<class F> void Reject(F request) {
    try { request(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid CG709 request accepted");
}
void Compare(CpuIsa isa, int w, int h, int pad, unsigned start) {
    const std::size_t stride = w*4 + pad;
    const auto bytes = stride*(h-1) + w*4;
    AlignedVector<uint8_t> input(bytes+16, 0x5a);
    auto* data = input.data()+16; // legal alignment, no spare bytes on the last row
    for (int y=0; y<h; ++y) {
        auto* p = data+y*stride;
        for (int x=0; x<w; x+=2, ++start) {
            // Every RGB triple occurs at a chroma-bearing pixel. Vary alpha
            // and the adjacent pixel independently of the selected chroma.
            for (int b=0; b<3; ++b) {
                p[4*x+b] = static_cast<uint8_t>(start >> (8*b));
                p[4*x+4+b] = static_cast<uint8_t>(~p[4*x+b]);
            }
            p[4*x+3] = static_cast<uint8_t>(x+y);
            p[4*x+7] = static_cast<uint8_t>(start);
        }
    }
    const auto copy = input;
    const auto scalar = ConvertFilmScan3Bgra(data,bytes,w,h,stride);
    const auto convert = detail::SelectCg709(isa);
    const auto before = detail::Cg709Calls(isa);
    const auto actual = convert(data,bytes,w,h,stride);
    Check(detail::Cg709Calls(isa)==before+1, "wrong conversion kernel");
    Check(copy==input, "input or padding modified");
    for (int c=0; c<3; ++c) {
        const auto& a = actual[c];
        const auto& b = scalar[c];
        Check(a.width==b.width && a.height==b.height && a.stride==b.stride &&
              a.pixels==b.pixels, "CG709 plane mismatch");
    }
}
void Sessions(CpuIsa isa) {
    const FilmScan3Geometry g{256,128};
    AlignedVector<uint8_t> input(g.width*g.height*4);
    uint32_t seed=0x1337beefu;
    for (int quality=1; quality<=6; ++quality) {
        FilmScan3Encoder scalar(g,WaveletIsa::Scalar), simd;
        detail::FrontendAccess::Use(simd,detail::CpuFrontendWithCg709(g,WaveletIsa::Scalar,isa));
        scalar.SetSessionQuality(static_cast<hypercine::EncodingQuality>(quality));
        simd.SetSessionQuality(scalar.session_quality());
        for (int frame=0; frame<3; ++frame) {
            for (auto& v : input) { seed=1664525u*seed+1013904223u; v=uint8_t(seed>>24); }
            const auto before = detail::Cg709Calls(isa);
            if (frame==1) {
                Reject([&]{ simd.Encode(input.data(),input.size()-1,g.width*4); });
                Check(simd.state().frame_index==1, "rejection changed session");
            }
            if (frame==2) { scalar.Reset(); simd.Reset(); }
            const auto a=scalar.Encode(input.data(),input.size(),g.width*4);
            Check(detail::Cg709Calls(isa)==before, "scalar or rejected frame used AVX color");
            const auto b=simd.Encode(input.data(),input.size(),g.width*4);
            Check(detail::Cg709Calls(isa)==before+1, "missing session conversion");
            Check(a.sample==b.sample && a.tables.quant==b.tables.quant && a.tables.scale==b.tables.scale &&
                  FilmScan3FullCoefficientHashesEqual(a,b) &&
                  scalar.state().frame_index==simd.state().frame_index &&
                  scalar.state().fs_rate_limiter==simd.state().fs_rate_limiter &&
                  scalar.state().fs_overbitrate==simd.state().fs_overbitrate &&
                  scalar.state().previous_sample_bytes==simd.state().previous_sample_bytes, "session mismatch");
        }
    }
}
}

int main() try {
    Check(detail::SelectCg709(CpuIsa::Auto)==ConvertFilmScan3Bgra &&
          detail::SelectCg709(CpuIsa::Scalar)==ConvertFilmScan3Bgra, "default converter changed");
    const auto caps=hypercine::detail::DetectCpuIsa();
    for (auto isa : {CpuIsa::Avx2,CpuIsa::Avx512,CpuIsa::Neon,static_cast<CpuIsa>(99)}) {
        if (!hypercine::detail::CpuIsaUsable(isa,caps,{detail::Cg709Built(),detail::Cg709Built(),false})) {
            Reject([&]{ detail::SelectCg709(isa); });
            Reject([&]{ detail::CpuFrontendWithCg709({},WaveletIsa::Scalar,isa); });
            Check(detail::Cg709Calls(isa)==0,"unsupported ISA entered");
            std::cout << "Unavailable ISA=" << int(isa) << " refused\n";
            continue;
        }
        const auto convert=detail::SelectCg709(isa);
        AlignedVector<uint8_t> in(128*24*4);
        Reject([&]{ convert(nullptr,in.size(),128,24,512); });
        Reject([&]{ convert(in.data()+1,in.size(),128,24,512); });
        Reject([&]{ convert(in.data(),in.size()-1,128,24,512); });
        Reject([&]{ convert(in.data(),in.size(),128,24,496); });
        Reject([&]{ convert(in.data(),in.size(),126,24,512); });
        Reject([&]{ convert(in.data(),in.size(),128,24,(std::numeric_limits<std::size_t>::max)()-15); });
        Check(detail::Cg709Calls(isa)==0,"malformed input entered kernel");
        Compare(isa,128,24,0,0);
        Compare(isa,1920,1080,16,0x1337beefu);
        Compare(isa,3840,2160,48,0x53ac1u);
        for (unsigned i=0; i<16; ++i) Compare(isa,2048,1024,16,i<<20);
        Sessions(isa);
        std::cout << "PASS CG709 ISA=" << int(isa) << " 16777216 colors, 18 packets\n";
    }
    return 0;
} catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
