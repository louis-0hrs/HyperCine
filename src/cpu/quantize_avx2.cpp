// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "quantize.h"
#include <immintrin.h>

namespace hypercine { namespace standalone { namespace detail {
extern thread_local std::uint64_t quantAvx2Calls;
void QuantizeAvx2(int16_t* data, std::size_t count, unsigned q) {
    ++quantAvx2Calls;
    // q in [2,32768]. abs(INT16_MIN) is 0x8000, interpreted as unsigned.
    // The biased magnitude is at most 32768+16383 and the reciprocal at
    // most 32768. Unsigned high-half multiply implements the final /65536.
    const auto bias=_mm256_set1_epi16(static_cast<short>(q/2-1));
    const auto scale=_mm256_set1_epi16(q==2 ? -32768 : static_cast<short>(65536u/q));
    constexpr std::size_t lanes=16;
    std::size_t i=0;
    for (; count-i>=lanes; i+=lanes) {
        const auto v=_mm256_loadu_si256(reinterpret_cast<const __m256i*>(data+i));
        const auto biased=_mm256_add_epi16(_mm256_abs_epi16(v),bias);
        const auto mag=_mm256_mulhi_epu16(biased,scale);
        const auto result=_mm256_sign_epi16(mag,v);
        _mm256_storeu_si256(reinterpret_cast<__m256i*>(data+i),result);
    }
    for (; i<count; ++i) data[i]=QuantizeFilmScan3(data[i],q);
}
}}}
