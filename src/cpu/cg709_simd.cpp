// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "cg709.h"
#include "../core/filmscan3_backend.h"

namespace hypercine { namespace standalone { namespace detail {
using hypercine::detail::CpuIsa;

#ifdef HYPERCINE_CG709_X86
using Kernel = void(const uint8_t*, std::size_t, Planes&);
Kernel Cg709Avx2;
Kernel Cg709Avx512;
thread_local std::uint64_t cg709Avx2Calls = 0, cg709Avx512Calls = 0;

// The only public-facing buffer here is the original BGRA input. Allocate the
// three planes after the same validation used by the scalar converter.
template<Kernel* Convert>
static Planes ConvertChecked(const uint8_t* input, std::size_t bytes, int w, int h, std::size_t stride) {
    ValidateFilmScan3Input(input,bytes,w,h,stride);
    Planes out{Plane(w,h),Plane(w/2,h),Plane(w/2,h)};
    Convert(input,stride,out);
    return out;
}
#endif

bool Cg709Built() noexcept {
#ifdef HYPERCINE_CG709_X86
    return true;
#else
    return false;
#endif
}
std::uint64_t Cg709Calls(CpuIsa isa) noexcept {
#ifdef HYPERCINE_CG709_X86
    if (isa==CpuIsa::Avx2) return cg709Avx2Calls;
    if (isa==CpuIsa::Avx512) return cg709Avx512Calls;
#else
    (void)isa;
#endif
    return 0;
}
Cg709Converter SelectCg709(CpuIsa isa) {
    if (isa==CpuIsa::Auto || isa==CpuIsa::Scalar) return ConvertFilmScan3Bgra;
#ifdef HYPERCINE_CG709_X86
    static const auto caps=hypercine::detail::DetectCpuIsa();
    if (CpuIsaUsable(isa,caps,{true,true,false})) {
        if (isa==CpuIsa::Avx2) return ConvertChecked<Cg709Avx2>;
        if (isa==CpuIsa::Avx512) return ConvertChecked<Cg709Avx512>;
    }
#endif
    throw std::invalid_argument("requested CG709 ISA unavailable");
}
}}}
