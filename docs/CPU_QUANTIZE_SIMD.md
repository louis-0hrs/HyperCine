# Experimental FilmScan3 block quantization

Copyright (c) 2026 HyperCine Contributors. Dual-licensed under MIT OR Apache-2.0.

The internal CPU session binding accepts a separate quantization request. It
keeps the existing native plane and BGRA writer, profile state and wavelet
policy. The default uses QuantizeFilmScan3Block, including its NEON path on
ARM. An explicit AVX request requires compiled kernels, matching hardware,
OS register state and a CPU frontend. The public encoder layout is unchanged.

~~~cpp
using namespace hypercine::standalone;
FilmScan3Encoder encoder;
detail::FrontendAccess::Use(encoder, detail::CpuFrontend({1920,1080}, WaveletIsa::Scalar),
                            hypercine::detail::CpuIsa::Avx2);
~~~

The divisor range is 1 through 32768. Identity and empty blocks return before
target dispatch. On all other valid blocks the largest biased magnitude is
49151 and the reciprocal is at most 32768. Treating the two operands as
unsigned 16-bit integers preserves the magnitude of the minimum signed sample.
The high half of their product gives the exact scalar quotient. The kernel
reapplies the sign and uses the existing scalar formula for remaining elements.

~~~sh
cmake -S . -B build -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --config Release --target test_quantize_simd
ctest --test-dir build -C Release -V -R '^filmscan3_quantize_simd$'
~~~

The test sweeps all 65536 signed inputs at 25 divisors and all 32768
divisors on short blocks of varying lengths. These are complementary sweeps.
It also checks kernel entry, invalid requests, six profile sessions, reset
and rollback. Repeat with HYPERCINE_BUILD_X86_QUANTIZE=OFF in another build
to verify refusal. An unavailable ISA has no execution or throughput result.
