// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include <immintrin.h>
#include "wavelet_simd_impl.h"

namespace hypercine { namespace detail {
namespace {
struct Avx512 {
    using Reg=__m512i;
    static constexpr int lanes=16;
    static Reg Set(int v) { return _mm512_set1_epi32(v); }
    static Reg Add(Reg a,Reg b) { return _mm512_add_epi32(a,b); }
    static Reg Sub(Reg a,Reg b) { return _mm512_sub_epi32(a,b); }
    static Reg Mul(Reg a,int b) { return _mm512_mullo_epi32(a,Set(b)); }
    static Reg Shift3(Reg a) { return _mm512_srai_epi32(a,3); }
    static Reg Shift2(Reg a) { return _mm512_srai_epi32(a,2); }
    static Reg Shift1(Reg a) { return _mm512_srai_epi32(a,1); }
    static void PrescaledEvenOdd(const int16_t* p, Reg& ev, Reg& od) {
        const auto raw = _mm512_loadu_si512(p);
        const auto even_i32 = _mm512_srai_epi32(_mm512_slli_epi32(raw, 16), 16);
        const auto odd_i32 = _mm512_srai_epi32(raw, 16);
        ev = _mm512_srai_epi32(_mm512_add_epi32(even_i32, Set(3)), 2);
        od = _mm512_srai_epi32(_mm512_add_epi32(odd_i32, Set(3)), 2);
    }
    static void Interleave(int16_t* p, Reg a, Reg b) {
        // packs_epi32 yields four even then four odd values per 128-bit lane.
        const auto pairs = _mm512_packs_epi32(a,b);
        const auto order = _mm512_set_epi16(
            31,27,30,26,29,25,28,24, 23,19,22,18,21,17,20,16,
            15,11,14,10,13,9,12,8,   7,3,6,2,5,1,4,0);
        _mm512_storeu_si512(p,_mm512_permutexvar_epi16(order,pairs));
    }
    static Reg Load(const int16_t* p) {
        return _mm512_cvtepi16_epi32(_mm256_loadu_si256(reinterpret_cast<const __m256i*>(p)));
    }
    static Reg Pairs(const int16_t* p) {
        return _mm512_madd_epi16(_mm512_loadu_si512(p),_mm512_set1_epi16(1));
    }
    static Reg Differences(const int16_t* p) {
        return _mm512_madd_epi16(_mm512_loadu_si512(p),Set(-65535));
    }
    static void Store(int16_t* p,Reg a) {
        _mm256_storeu_si256(reinterpret_cast<__m256i*>(p),_mm512_cvtsepi32_epi16(a));
    }
};
}
void Horizontal26_Avx512(const int16_t* p,int w,int h,int ss,int16_t* l,int ls,int16_t* q,int hs) {
    Horizontal<Avx512>(p,w,h,ss,l,ls,q,hs);
}
void Horizontal26Prescale2_Avx512(const int16_t* p,int w,int h,int ss,int16_t* l,int ls,int16_t* q,int hs) {
    HorizontalPrescale2<Avx512>(p,w,h,ss,l,ls,q,hs);
}
void Vertical26_Avx512(const int16_t* p,int w,int h,int ss,int16_t* l,int ls,int16_t* q,int hs) {
    Vertical<Avx512>(p,w,h,ss,l,ls,q,hs);
}
void RecordInverseAvx512() noexcept;
void Inverse26_Avx512(bool vertical, const int16_t* l, int ls, const int16_t* q, int hs,
                   int w, int h, int16_t* dst, int ds) {
    RecordInverseAvx512();
    Inverse<Avx512>(vertical,l,ls,q,hs,w,h,dst,ds);
}
}} // namespace hypercine::detail
