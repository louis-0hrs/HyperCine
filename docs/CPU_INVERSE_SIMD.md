# Explicit inverse 2-6 wavelet measurements

Copyright (c) 2026 HyperCine Contributors. Dual-licensed under MIT OR Apache-2.0.

The internal InverseHorizontal26 and InverseVertical26 functions in
src/cpu/wavelet_simd.h accept separate low and high int16 planes, subband width
and height, strides in elements, and a disjoint destination. The filtered
axis needs at least three input samples and doubles on output. The same
conservative full-stride bound as the forward SIMD functions applies.
Auto and Scalar use the CPU reference. Explicit Avx2 and Avx512 requests
require a matching build and CPU/OS state. An unsupported request with valid
geometry returns NOT_SUPPORTED before writing output.

The interior correction uses the difference of adjacent low samples. At
the first and last pairs the correction reproduces the one-sided filters.
Both signs are rounded independently before the final signed halving and
saturation. Horizontal vectors stop before the last pair. Vertical vectors
stay inside the logical row. The wavelet_simd_exact test checks actual
target entry, all samples, protected boundaries, padding, signed extrema,
and a one-level reconstruction from four independent subbands through 4K.
Its oracle is the HyperCine scalar transform. Full CFHD packet decoding,
the GOP-2 research stages and interoperability remain separate gates.

## Reproduce

~~~sh
cmake -S . -B build -DHYPERCINE_BUILD_BENCHMARKS=ON
cmake --build build --config Release --target test_wavelet_simd benchmark_wavelet_stages
ctest --test-dir build -C Release -V -R '^wavelet_simd_exact$'
build/Release/benchmark_wavelet_stages 1
~~~

For single-configuration generators omit Release from the executable path.
The same targets work with standalone enabled and upstream disabled.
Repeat with HYPERCINE_BUILD_X86_WAVELET_SIMD=OFF to test explicit rejection.
The stage executable uses independent seeded input bands, reports throughput
in reconstructed pixels for inverse filters, and accepts a worker count from
1 to 64 and a strip count from 1 to 8. The persistent pool starts before
warmup. Timed samples include dispatch and waiting for the workers to finish.
Thread creation and joining occur outside the measurement. ISA 1 is
scalar, 2 is AVX2, 3 is AVX-512. HW_PENDING records unavailable kernels.
No encoder or decoder session timing is included.
