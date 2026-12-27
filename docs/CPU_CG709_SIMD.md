# Experimental FilmScan3 CG709 conversion

Copyright (c) 2026 HyperCine Contributors. Dual-licensed under MIT OR Apache-2.0.

The SDK-free CPU frontend supports an independent, internal color choice.
Supply an explicit ISA to CpuFrontendWithCg709 before the first frame.
The wavelet policy stays separate. This does not change public constructors,
Auto selection, the production ISA registry or any other backend.

~~~cpp
using namespace hypercine::standalone;
FilmScan3Encoder encoder;
detail::FrontendAccess::Use(encoder, detail::CpuFrontendWithCg709(
    {1920,1080}, WaveletIsa::Scalar, hypercine::detail::CpuIsa::Avx2));
~~~

SelectCg709 returns the existing converter for Scalar and Auto. Avx2 and
Avx512 require the matching compiled kernels and CPU/OS state. A missing
choice throws before any session is changed. The input passes the same
geometry, alignment, byte count and pitch checks before the target code runs.
The conversion reads BGRA bottom up, ignores alpha and selects chroma from
the even pixel. Each coefficient product is rounded down separately. Packing
restores pixel order across 128-bit lanes. Each loop processes 32 or 64 pixels,
which divides the required width multiple of 128. No row padding is read.

~~~sh
cmake -S . -B build -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --config Release --target test_cg709_simd
ctest --test-dir build -C Release -V -R '^filmscan3_cg709_simd$'
~~~

The test checks every RGB triple in the chroma-bearing position, exact planes
through 4K, invalid inputs, actual per-thread kernel entry and 18 six-profile
session packets against the existing scalar implementation. Repeat in a
separate build with HYPERCINE_BUILD_X86_CG709=OFF to verify refusal. An
unavailable ISA has no execution or throughput result.
