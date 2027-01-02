// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "wavelet_simd.h"
#include <cstddef>
#include <limits>

namespace hypercine { namespace detail {
#ifdef HYPERCINE_WAVELET_X86
#define DECLARE_KERNELS(suffix) \
void Horizontal26_##suffix(const int16_t*, int, int, int, int16_t*, int, int16_t*, int); \
void Horizontal26Prescale2_##suffix(const int16_t*, int, int, int, int16_t*, int, int16_t*, int); \
void Vertical26_##suffix(const int16_t*, int, int, int, int16_t*, int, int16_t*, int);
DECLARE_KERNELS(Avx2)
DECLARE_KERNELS(Avx512)
#undef DECLARE_KERNELS
using InverseKernel = void(bool, const int16_t*, int, const int16_t*, int, int, int, int16_t*, int);
InverseKernel Inverse26_Avx2;
InverseKernel Inverse26_Avx512;
#endif
bool WaveletSimdAvailable(CpuIsa isa) noexcept {
    if (isa == CpuIsa::Scalar || isa == CpuIsa::Auto) return true;
#ifdef HYPERCINE_WAVELET_X86
    static const auto caps = DetectCpuIsa();
    return CpuIsaUsable(isa, caps, {true, true, false});
#else
    return false;
#endif
}
namespace {
bool Fits(int rows, int stride, int columns) {
    if (rows <= 0 || columns <= 0 || stride < columns) return false;
    const auto limit = static_cast<std::size_t>(
        (std::numeric_limits<std::ptrdiff_t>::max)()) / sizeof(int16_t);
    // Scalar reference uses int row products; reject instead of overflowing.
    return static_cast<std::size_t>(rows) <= limit / static_cast<std::size_t>(stride) &&
        static_cast<std::size_t>(rows) <=
            static_cast<std::size_t>((std::numeric_limits<int>::max)()) / static_cast<std::size_t>(stride);
}
}
HyperCineStatus ForwardHorizontal26(CpuIsa isa, const int16_t* src,
    int w, int h, int ss, int16_t* low, int ls, int16_t* high, int hs) {
    if (!src || !low || !high || w < 6 || w % 2 ||
        !Fits(h,ss,w) || !Fits(h,ls,w/2) || !Fits(h,hs,w/2))
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!WaveletSimdAvailable(isa)) return HYPERCINE_STATUS_NOT_SUPPORTED;
#ifdef HYPERCINE_WAVELET_X86
    if (isa == CpuIsa::Avx2) Horizontal26_Avx2(src,w,h,ss,low,ls,high,hs);
    else if (isa == CpuIsa::Avx512) Horizontal26_Avx512(src,w,h,ss,low,ls,high,hs);
    else
#endif
        return HyperCine_ForwardHorizontal26_CPU(src,w,h,ss,low,ls,high,hs);
    return HYPERCINE_STATUS_SUCCESS;
}
namespace {
int16_t NarrowP2(int v) {
    return static_cast<int16_t>(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
}
int Floor4P2(int v) { return v >= 0 ? v/4 : -((-v+3)/4); }
int Floor8P2(int v) { return v >= 0 ? v/8 : -((-v+7)/8); }
void HorizontalPrescale2Scalar(const int16_t* src, int w, int h, int ss,
                                 int16_t* low, int ls, int16_t* high, int hs) {
    const int pairs = w / 2;
    for (int y = 0; y < h; ++y) {
        const auto* p = src + static_cast<std::ptrdiff_t>(y) * ss;
        auto* l = low + static_cast<std::ptrdiff_t>(y) * ls;
        auto* q = high + static_cast<std::ptrdiff_t>(y) * hs;
        for (int c = 0; c < pairs; ++c) {
            const int x = 2 * c;
            l[c] = NarrowP2(Floor4P2(int(p[x]) + p[x + 1] + 3));
            const int a = Floor4P2(int(p[x]) + 3), b = Floor4P2(int(p[x + 1]) + 3);
            if (c == 0) {
                q[0] = NarrowP2(Floor8P2(5*a - 11*b + 4*Floor4P2(int(p[2]) + 3) + 4*Floor4P2(int(p[3]) + 3)
                                         - Floor4P2(int(p[4]) + 3) - Floor4P2(int(p[5]) + 3) + 4));
            } else if (c == pairs - 1) {
                q[c] = NarrowP2(Floor8P2(11*a - 5*b - 4*Floor4P2(int(p[x - 1]) + 3) - 4*Floor4P2(int(p[x - 2]) + 3)
                                         + Floor4P2(int(p[x - 3]) + 3) + Floor4P2(int(p[x - 4]) + 3) + 4));
            } else {
                q[c] = NarrowP2(a - b + Floor8P2(-Floor4P2(int(p[x - 2]) + 3) - Floor4P2(int(p[x - 1]) + 3)
                                                 + Floor4P2(int(p[x + 2]) + 3) + Floor4P2(int(p[x + 3]) + 3) + 4));
            }
        }
    }
}
}
HyperCineStatus ForwardHorizontal26Prescale2(CpuIsa isa, const int16_t* src,
    int w, int h, int ss, int16_t* low, int ls, int16_t* high, int hs) {
    if (!src || !low || !high || w < 6 || w % 2 ||
        !Fits(h,ss,w) || !Fits(h,ls,w/2) || !Fits(h,hs,w/2))
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!WaveletSimdAvailable(isa)) return HYPERCINE_STATUS_NOT_SUPPORTED;
#ifdef HYPERCINE_WAVELET_X86
    if (isa == CpuIsa::Avx2) Horizontal26Prescale2_Avx2(src,w,h,ss,low,ls,high,hs);
    else if (isa == CpuIsa::Avx512) Horizontal26Prescale2_Avx512(src,w,h,ss,low,ls,high,hs);
    else
#endif
        HorizontalPrescale2Scalar(src,w,h,ss,low,ls,high,hs);
    return HYPERCINE_STATUS_SUCCESS;
}
HyperCineStatus ForwardVertical26(CpuIsa isa, const int16_t* src,
    int w, int h, int ss, int16_t* low, int ls, int16_t* high, int hs) {
    if (!src || !low || !high || h < 6 || h % 2 ||
        !Fits(h,ss,w) || !Fits(h/2,ls,w) || !Fits(h/2,hs,w))
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!WaveletSimdAvailable(isa)) return HYPERCINE_STATUS_NOT_SUPPORTED;
#ifdef HYPERCINE_WAVELET_X86
    if (isa == CpuIsa::Avx2) Vertical26_Avx2(src,w,h,ss,low,ls,high,hs);
    else if (isa == CpuIsa::Avx512) Vertical26_Avx512(src,w,h,ss,low,ls,high,hs);
    else
#endif
        return HyperCine_ForwardVertical26_CPU(src,w,h,ss,low,ls,high,hs);
    return HYPERCINE_STATUS_SUCCESS;
}
namespace {
thread_local std::uint64_t inverse_avx2 = 0, inverse_avx512 = 0;

HyperCineStatus Inverse26(bool vertical, CpuIsa isa, const int16_t* low, int ls,
    const int16_t* high, int hs, int w, int h, int16_t* dst, int ds) {
    // Check doubling before evaluating either destination extent.
    const int axis = vertical ? h : w;
    if (!low || !high || !dst || axis < 3 || axis > (std::numeric_limits<int>::max)()/2 ||
        !Fits(h,ls,w) || !Fits(h,hs,w) || !Fits(vertical ? 2*h : h, ds, vertical ? w : 2*w))
        return HYPERCINE_STATUS_INVALID_ARGUMENT;
    if (!WaveletSimdAvailable(isa)) return HYPERCINE_STATUS_NOT_SUPPORTED;
#ifdef HYPERCINE_WAVELET_X86
    if (isa == CpuIsa::Avx2 || isa == CpuIsa::Avx512) {
        const auto kernel = isa == CpuIsa::Avx2 ? Inverse26_Avx2 : Inverse26_Avx512;
        kernel(vertical,low,ls,high,hs,w,h,dst,ds);
        return HYPERCINE_STATUS_SUCCESS;
    }
#endif
    const auto scalar = vertical ? HyperCine_InverseVertical26_CPU : HyperCine_InverseHorizontal26_CPU;
    return scalar(low,ls,high,hs,w,h,dst,ds);
}
}

std::uint64_t InverseAvxDispatchCount(CpuIsa isa) noexcept {
    if (isa == CpuIsa::Avx2) return inverse_avx2;
    if (isa == CpuIsa::Avx512) return inverse_avx512;
    return 0;
}
#ifdef HYPERCINE_WAVELET_X86
void RecordInverseAvx2() noexcept { ++inverse_avx2; }
void RecordInverseAvx512() noexcept { ++inverse_avx512; }
#endif

HyperCineStatus InverseHorizontal26(CpuIsa isa, const int16_t* low, int ls,
    const int16_t* high, int hs, int w, int h, int16_t* dst, int ds) {
    return Inverse26(false,isa,low,ls,high,hs,w,h,dst,ds);
}
HyperCineStatus InverseVertical26(CpuIsa isa, const int16_t* low, int ls,
    const int16_t* high, int hs, int w, int h, int16_t* dst, int ds) {
    return Inverse26(true,isa,low,ls,high,hs,w,h,dst,ds);
}
}} // namespace hypercine::detail
