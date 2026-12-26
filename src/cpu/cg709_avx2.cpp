// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include <immintrin.h>
#include "cg709_simd_impl.h"

namespace hypercine { namespace standalone { namespace detail {
namespace {
struct Avx2 {
    using Reg=__m256i;
    static constexpr int lanes=16;
    static Reg Set(int x) { return _mm256_set1_epi16(static_cast<short>(x)); }
    static Reg Add(Reg a,Reg b) { return _mm256_adds_epi16(a,b); }
    static Reg SubtractUnsigned(Reg a,Reg b) { return _mm256_subs_epu16(a,b); }
    static Reg Shift2(Reg a) { return _mm256_slli_epi16(a,2); }
    static Reg ShiftRight6(Reg a) { return _mm256_srli_epi16(a,6); }
    static Reg Product(Reg a,int c) { return _mm256_mulhi_epi16(a,Set(c)); }
    static Reg Load(const uint8_t* p) { return _mm256_loadu_si256(reinterpret_cast<const Reg*>(p)); }
    static void Store(int16_t* p,Reg a) { _mm256_storeu_si256(reinterpret_cast<Reg*>(p),a); }
    static Reg Pack(Reg a,Reg b) {
        // packs_epi32 is lane-local. Restore ascending pixel order.
        const auto packed=_mm256_packs_epi32(a,b);
        return _mm256_permute4x64_epi64(packed,0xd8);
    }
    template<int Shift> static Reg Component(Reg a,Reg b) {
        const auto mask=_mm256_set1_epi32(255);
        const auto lo=_mm256_and_si256(_mm256_srli_epi32(a,Shift),mask);
        const auto hi=_mm256_and_si256(_mm256_srli_epi32(b,Shift),mask);
        return _mm256_slli_epi16(Pack(lo,hi),7);
    }
    static Reg Even(Reg a,Reg b) {
        const auto mask=_mm256_set1_epi32(65535);
        return Pack(_mm256_and_si256(a,mask),_mm256_and_si256(b,mask));
    }
};
}
extern thread_local std::uint64_t cg709Avx2Calls;
void Cg709Avx2(const uint8_t* input,std::size_t stride,Planes& out) {
    ++cg709Avx2Calls;
    ConvertRows<Avx2>(input,stride,out);
}
}}}
