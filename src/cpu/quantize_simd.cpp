// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "quantize.h"
#include <stdexcept>

namespace hypercine { namespace standalone { namespace detail {
using hypercine::detail::CpuIsa;

#ifdef HYPERCINE_QUANTIZE_X86
using Kernel = void(int16_t*,std::size_t,unsigned);
Kernel QuantizeAvx2;
Kernel QuantizeAvx512;
thread_local std::uint64_t quantAvx2Calls=0, quantAvx512Calls=0;

template<Kernel* Run>
static void CheckedBlock(int16_t* data, std::size_t count, unsigned q) {
    // Match QuantizeFilmScan3Block, including its empty-block semantics.
    if (!data || !count) return;
    if (q<1 || q>32768) throw std::invalid_argument("invalid FilmScan3 divisor");
    if (q!=1) Run(data,count,q);
}
#endif

bool QuantizeSimdBuilt() noexcept {
#ifdef HYPERCINE_QUANTIZE_X86
    return true;
#else
    return false;
#endif
}
std::uint64_t QuantizeCalls(CpuIsa isa) noexcept {
#ifdef HYPERCINE_QUANTIZE_X86
    if (isa==CpuIsa::Avx2) return quantAvx2Calls;
    if (isa==CpuIsa::Avx512) return quantAvx512Calls;
#else
    (void)isa;
#endif
    return 0;
}
BlockQuantizer SelectQuantizer(CpuIsa isa) {
    if (isa==CpuIsa::Auto || isa==CpuIsa::Scalar) return QuantizeFilmScan3Block;
#ifdef HYPERCINE_QUANTIZE_X86
    static const auto caps=hypercine::detail::DetectCpuIsa();
    if (CpuIsaUsable(isa,caps,{true,true,false})) {
        if (isa==CpuIsa::Avx2) return CheckedBlock<QuantizeAvx2>;
        if (isa==CpuIsa::Avx512) return CheckedBlock<QuantizeAvx512>;
    }
#endif
    throw std::invalid_argument("requested quantizer ISA unavailable");
}
}}}
