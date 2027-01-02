// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include <cstddef>
#include <cstdint>

namespace hypercine { namespace detail { namespace {
int16_t Narrow(int v) {
    return static_cast<int16_t>(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
}
int Floor4(int v) { return v >= 0 ? v/4 : -((-v+3)/4); }
int Floor8(int v) { return v >= 0 ? v/8 : -((-v+7)/8); }
// Six defined taps, including the independent left/right boundary formulas.
int HighScalar(const int16_t* p, std::ptrdiff_t step, int pair, int pairs) {
    const int a=p[0], b=p[step];
    if (pair==0)
        return Floor8(5*a-11*b+4*p[2*step]+4*p[3*step]-p[4*step]-p[5*step]+4);
    if (pair==pairs-1)
        return Floor8(11*a-5*b-4*p[-step]-4*p[-2*step]+p[-3*step]+p[-4*step]+4);
    return a-b+Floor8(-p[-2*step]-p[-step]+p[2*step]+p[3*step]+4);
}
template<class V> void Horizontal(const int16_t* src, int w, int h, int ss,
    int16_t* low, int ls, int16_t* high, int hs) {
    const int pairs=w/2;
    for (int y=0;y<h;++y) {
        const auto* p=src+static_cast<std::ptrdiff_t>(y)*ss;
        auto* l=low+static_cast<std::ptrdiff_t>(y)*ls;
        auto* q=high+static_cast<std::ptrdiff_t>(y)*hs;
        l[0]=Narrow(int(p[0])+p[1]);
        q[0]=Narrow(HighScalar(p,1,0,pairs));
        int c=1;
        // The last vector's next pair must end inside the logical row.
        for (;c+V::lanes<=pairs-1;c+=V::lanes) {
            auto center=V::Pairs(p+2*c);
            auto before=V::Pairs(p+2*c-2);
            auto after=V::Pairs(p+2*c+2);
            V::Store(l+c,center);
            V::Store(q+c,V::Add(V::Differences(p+2*c),
                V::Shift3(V::Add(V::Sub(after,before),V::Set(4)))));
        }
        for (;c<pairs;++c) {
            l[c]=Narrow(int(p[2*c])+p[2*c+1]);
            q[c]=Narrow(HighScalar(p+2*c,1,c,pairs));
        }
    }
}
inline int PrescaledHighScalar(const int16_t* p, int pair, int pairs) {
    const int a = Floor4(int(p[0]) + 3), b = Floor4(int(p[1]) + 3);
    if (pair == 0)
        return Floor8(5*a - 11*b + 4*Floor4(int(p[2]) + 3) + 4*Floor4(int(p[3]) + 3)
                      - Floor4(int(p[4]) + 3) - Floor4(int(p[5]) + 3) + 4);
    if (pair == pairs - 1)
        return Floor8(11*a - 5*b - 4*Floor4(int(p[-1]) + 3) - 4*Floor4(int(p[-2]) + 3)
                      + Floor4(int(p[-3]) + 3) + Floor4(int(p[-4]) + 3) + 4);
    return a - b + Floor8(-Floor4(int(p[-2]) + 3) - Floor4(int(p[-1]) + 3)
                          + Floor4(int(p[2]) + 3) + Floor4(int(p[3]) + 3) + 4);
}
// Fused prescale=2 horizontal 2-6: lowpass rounds the pair sum once while
// highpass rounds each input tap individually. Avoids a temporary full plane
// and the discarded lowpass write + second pass.
template<class V> void HorizontalPrescale2(const int16_t* src, int w, int h, int ss,
    int16_t* low, int ls, int16_t* high, int hs) {
    const int pairs = w / 2;
    for (int y = 0; y < h; ++y) {
        const auto* p = src + static_cast<std::ptrdiff_t>(y) * ss;
        auto* l = low + static_cast<std::ptrdiff_t>(y) * ls;
        auto* q = high + static_cast<std::ptrdiff_t>(y) * hs;
        l[0] = Narrow(Floor4(int(p[0]) + p[1] + 3));
        q[0] = Narrow(PrescaledHighScalar(p, 0, pairs));
        int c = 1;
        // Same row-bound invariant as Horizontal<V>: next pair ends inside row.
        for (; c + V::lanes <= pairs - 1; c += V::lanes) {
            typename V::Reg ev, od, bev, bod, aev, aod;
            V::PrescaledEvenOdd(p + 2*c, ev, od);
            V::PrescaledEvenOdd(p + 2*c - 2, bev, bod);
            V::PrescaledEvenOdd(p + 2*c + 2, aev, aod);
            const auto center_raw = V::Pairs(p + 2*c);
            V::Store(l + c, V::Shift2(V::Add(center_raw, V::Set(3))));
            const auto before = V::Add(bev, bod);
            const auto after = V::Add(aev, aod);
            V::Store(q + c, V::Add(V::Sub(ev, od),
                V::Shift3(V::Add(V::Sub(after, before), V::Set(4)))));
        }
        for (; c < pairs; ++c) {
            l[c] = Narrow(Floor4(int(p[2*c]) + p[2*c+1] + 3));
            q[c] = Narrow(PrescaledHighScalar(p + 2*c, c, pairs));
        }
    }
}
template<class V> void Vertical(const int16_t* src, int w, int h, int ss,
    int16_t* low, int ls, int16_t* high, int hs) {
    const int pairs=h/2;
    for (int r=0;r<pairs;++r) {
        const auto* p=src+static_cast<std::ptrdiff_t>(2*r)*ss;
        auto* l=low+static_cast<std::ptrdiff_t>(r)*ls;
        auto* q=high+static_cast<std::ptrdiff_t>(r)*hs;
        int x=0;
        for (;x+V::lanes<=w;x+=V::lanes) {
            const auto* v=p+x;
            auto a=V::Load(v), b=V::Load(v+ss);
            V::Store(l+x,V::Add(a,b));
            auto sum=V::Set(4);
            if (r==0) {
                sum=V::Add(sum,V::Sub(V::Mul(a,5),V::Mul(b,11)));
                sum=V::Add(sum,V::Mul(V::Add(V::Load(v+2*ss),V::Load(v+3*ss)),4));
                sum=V::Sub(sum,V::Add(V::Load(v+4*ss),V::Load(v+5*ss)));
                sum=V::Shift3(sum);
            } else if (r==pairs-1) {
                sum=V::Add(sum,V::Sub(V::Mul(a,11),V::Mul(b,5)));
                sum=V::Sub(sum,V::Mul(V::Add(V::Load(v-ss),V::Load(v-2*ss)),4));
                sum=V::Add(sum,V::Add(V::Load(v-3*ss),V::Load(v-4*ss)));
                sum=V::Shift3(sum);
            } else {
                sum=V::Sub(sum,V::Add(V::Load(v-2*ss),V::Load(v-ss)));
                sum=V::Add(sum,V::Add(V::Load(v+2*ss),V::Load(v+3*ss)));
                sum=V::Add(V::Shift3(sum),V::Sub(a,b));
            }
            V::Store(q+x,sum);
        }
        for (;x<w;++x) {
            l[x]=Narrow(int(p[x])+p[ss+x]);
            q[x]=Narrow(HighScalar(p+x,ss,r,pairs));
        }
    }
}

// Share the exact rounding and boundary expressions with the scalar tails.
// All intermediate operations are signed 32-bit, including the final halving.
struct InverseTail {
    static int Load(const int16_t* p) { return *p; }
    static int Set(int v) { return v; }
    static int Add(int a, int b) { return a+b; }
    static int Sub(int a, int b) { return a-b; }
    static int Mul(int a, int b) { return a*b; }
    static int Shift3(int v) { return Floor8(v); }
    static int Shift1(int v) { return v >= 0 ? v/2 : -((-v+1)/2); }
    static void Store(int16_t* p, int v) { *p = Narrow(v); }
    static void Interleave(int16_t* p, int a, int b) { Store(p,a); Store(p+1,b); }
};

template<class V, bool Vertical>
inline void InversePair(const int16_t* low, const int16_t* high, std::ptrdiff_t step,
                        int index, int length, int16_t* dst, int ds) {
    const auto center = V::Load(low);
    const auto detail = V::Load(high);
    auto delta = V::Set(0);
    if (index == 0 || index == length-1) {
        // center +/- (3*center - 4*near + far)/8 gives the two one-sided
        // 11,-4,1 and 5,4,-1 filters. The last pair swaps their order.
        const auto inward = index == 0 ? step : -step;
        delta = V::Add(V::Sub(V::Mul(center,3),V::Mul(V::Load(low+inward),4)),
                       V::Load(low+2*inward));
        if (index != 0) delta = V::Sub(V::Set(0),delta);
    } else {
        delta = V::Sub(V::Load(low-step),V::Load(low+step));
    }
    // Round the opposite deltas independently. A tie need not round symmetrically.
    const auto even = V::Shift1(V::Add(V::Add(center,detail),V::Shift3(V::Add(V::Set(4),delta))));
    const auto odd = V::Shift1(V::Add(V::Sub(center,detail),V::Shift3(V::Sub(V::Set(4),delta))));
    if constexpr (Vertical) {
        V::Store(dst,even);
        V::Store(dst+ds,odd);
    } else {
        V::Interleave(dst,even,odd);
    }
}

template<class V>
void Inverse(bool vertical, const int16_t* low, int ls, const int16_t* high, int hs,
             int w, int h, int16_t* dst, int ds) {
    for (int y=0; y<h; ++y) {
        const auto* l = low + y*ls;
        const auto* q = high + y*hs;
        auto* out = dst + (vertical ? 2*y : y)*ds;
        int x = 0;
        if (vertical) {
            for (; x<=w-V::lanes; x+=V::lanes)
                InversePair<V,true>(l+x,q+x,ls,y,h,out+x,ds);
            for (; x<w; ++x)
                InversePair<InverseTail,true>(l+x,q+x,ls,y,h,out+x,ds);
        } else {
            InversePair<InverseTail,false>(l,q,1,0,w,out,ds);
            // The final lane needs a right neighbour inside this logical row.
            x = 1;
            for (; x<=w-1-V::lanes; x+=V::lanes)
                InversePair<V,false>(l+x,q+x,1,x,w,out+2*x,ds);
            for (; x<w; ++x)
                InversePair<InverseTail,false>(l+x,q+x,1,x,w,out+2*x,ds);
        }
    }
}
}}} // namespace hypercine::detail::anonymous
