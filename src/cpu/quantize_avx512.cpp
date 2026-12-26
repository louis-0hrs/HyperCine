// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "quantize.h"
#include <immintrin.h>

namespace hypercine { namespace standalone { namespace detail {
extern thread_local std::uint64_t quantAvx512Calls;
void QuantizeAvx512(int16_t* data, std::size_t count, unsigned q) {
    ++quantAvx512Calls;
    // q in [2,32768]. abs(INT16_MIN) is 0x8000, interpreted as unsigned.
    // The biased magnitude is at most 32768+16383 and the reciprocal at
    // most 32768. Unsigned high-half multiply implements the final /65536.
    const auto bias=_mm512_set1_epi16(static_cast<short>(q/2-1));
    const auto scale=_mm512_set1_epi16(q==2 ? -32768 : static_cast<short>(65536u/q));
    constexpr std::size_t lanes=32;
    std::size_t i=0;
    for (; count-i>=lanes; i+=lanes) {
        const auto v=_mm512_loadu_si512(data+i);
        const auto biased=_mm512_add_epi16(_mm512_abs_epi16(v),bias);
        const auto mag=_mm512_mulhi_epu16(biased,scale);
        const auto result=_mm512_mask_sub_epi16(mag,_mm512_movepi16_mask(v),
                                                  _mm512_setzero_si512(),mag);
        _mm512_storeu_si512(data+i,result);
    }
    for (; i<count; ++i) data[i]=QuantizeFilmScan3(data[i],q);
}
}}}
