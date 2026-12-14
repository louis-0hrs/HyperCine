// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "hypercine/filmscan3.h"

namespace hypercine { namespace standalone { namespace detail { namespace {
// mulhi implements floor((component << 7) * coefficient / 65536), including
// negative products. Keep the two saturating adds, 16-bit wrap and unsigned
// subtraction in the same order as ReferenceChannel.
template<class V>
typename V::Reg Channel(typename V::Reg r, typename V::Reg g, typename V::Reg b,
                        int cr, int cg, int cb, int offset) {
    auto v=V::Add(V::Product(r,cr),V::Product(g,cg));
    v=V::Add(v,V::Product(b,cb));
    v=V::Add(V::Shift2(v),V::Set(offset));
    const auto bias=V::Set(16383);
    v=V::SubtractUnsigned(V::Add(v,bias),bias);
    return V::ShiftRight6(V::Shift2(v));
}

template<class V>
void ConvertRows(const uint8_t* input, std::size_t stride, Planes& out) {
    const int w=out[0].width, h=out[0].height;
    // FilmScan3 admission guarantees multiples of 128, hence no partial load
    // for either vector width. The source is bottom-up and chroma is co-sited.
    static_assert(128%(2*V::lanes)==0);
    for (int y=0; y<h; ++y) {
        const auto* row=input+std::size_t(h-1-y)*stride;
        auto* luma=out[0].pixels.data()+y*out[0].stride;
        auto* cr=out[1].pixels.data()+y*out[1].stride;
        auto* cb=out[2].pixels.data()+y*out[2].stride;
        for (int x=0; x<w; x+=2*V::lanes) {
            const auto* p=row+4*x;
            const auto a=V::Load(p), b=V::Load(p+2*V::lanes);
            const auto c=V::Load(p+4*V::lanes), d=V::Load(p+6*V::lanes);
            const auto r0=V::template Component<16>(a,b), r1=V::template Component<16>(c,d);
            const auto g0=V::template Component<8>(a,b), g1=V::template Component<8>(c,d);
            const auto b0=V::template Component<0>(a,b), b1=V::template Component<0>(c,d);
            V::Store(luma+x,Channel<V>(r0,g0,b0,1499,5029,507,1024));
            V::Store(luma+x+V::lanes,Channel<V>(r1,g1,b1,1499,5029,507,1024));
            const auto r=V::Even(r0,r1), g=V::Even(g0,g1), blue=V::Even(b0,b1);
            V::Store(cr+x/2,Channel<V>(r,g,blue,3596,-3268,-327,8192));
            V::Store(cb+x/2,Channel<V>(r,g,blue,-827,-2768,3596,8192));
        }
    }
}
}}}}
