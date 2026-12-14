// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include <immintrin.h>
#include "cg709_simd_impl.h"

namespace hypercine { namespace standalone { namespace detail {
namespace {
struct Avx512 {
    using Reg=__m512i;
    static constexpr int lanes=32;
    static Reg Set(int x) { return _mm512_set1_epi16(static_cast<short>(x)); }
    static Reg Add(Reg a,Reg b) { return _mm512_adds_epi16(a,b); }
    static Reg SubtractUnsigned(Reg a,Reg b) { return _mm512_subs_epu16(a,b); }
    static Reg Shift2(Reg a) { return _mm512_slli_epi16(a,2); }
    static Reg ShiftRight6(Reg a) { return _mm512_srli_epi16(a,6); }
    static Reg Product(Reg a,int c) { return _mm512_mulhi_epi16(a,Set(c)); }
    static Reg Load(const uint8_t* p) { return _mm512_loadu_si512(p); }
    static void Store(int16_t* p,Reg a) { _mm512_storeu_si512(p,a); }
    static Reg Pack(Reg a,Reg b) {
        // packs_epi32 is lane-local. Restore ascending pixel order.
        const auto packed=_mm512_packs_epi32(a,b);
        return _mm512_permutexvar_epi64(_mm512_set_epi64(7,5,3,1,6,4,2,0),packed);
    }
    template<int Shift> static Reg Component(Reg a,Reg b) {
        const auto mask=_mm512_set1_epi32(255);
        const auto lo=_mm512_and_si512(_mm512_srli_epi32(a,Shift),mask);
        const auto hi=_mm512_and_si512(_mm512_srli_epi32(b,Shift),mask);
        return _mm512_slli_epi16(Pack(lo,hi),7);
    }
    static Reg Even(Reg a,Reg b) {
        const auto mask=_mm512_set1_epi32(65535);
        return Pack(_mm512_and_si512(a,mask),_mm512_and_si512(b,mask));
    }
};
}
extern thread_local std::uint64_t cg709Avx512Calls;
void Cg709Avx512(const uint8_t* input,std::size_t stride,Planes& out) {
    ++cg709Avx512Calls;
    ConvertRows<Avx512>(input,stride,out);
}
}}}
