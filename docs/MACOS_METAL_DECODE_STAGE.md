<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Opt-in Metal inverse 2–6 stage

Internal kernels for one level of the CineForm inverse 2–6 wavelet on Metal.
This is a decoder-stage building block only. It is not a decoder, not wired
into `Auto` or `FilmScan3`, and it has no CLI. Product qualification is not
claimed. The only machine measured here is an Apple M2 Pro running macOS 26.5.2.

Issue anchors: portable Apple ARM64 decoder preparation (#47) and scalar
verification of the inverse 2–6 stage (#542). The Vulkan inverse stage is the
GPU contract this follows; it is not merged, and this slice does not depend on
it. The encoder MSL in `src/metal/filmscan3.metal` is unchanged.

## Contract

`src/metal/metal_inverse.h` (`hypercine::detail`) adds three explicit entries:

- `MetalInverseVertical26`
- `MetalInverseHorizontal26`
- `MetalInverseSpatial2D`

Spatial reconstruction is the scalar order: vertical inverse of LL/HL and of
LH/HH into saturated int16 intermediates, then horizontal inverse. Rounding is
the scalar `+ 4` arithmetic floor-shift (`>> 3`), highpass is applied after
that shift, and the only narrow is the saturating store after `>> 1`. Active
samples are compared with no tolerance. Output padding is preserved.

Missing Metal hardware returns `HYPERCINE_STATUS_NOT_SUPPORTED` and does not
write the destination. The CTest is built only with `HYPERCINE_ENABLE_METAL`,
labeled `metal;gpu-required`, and uses skip code 77 when no device is present.
A skip is not a pass. Invalid geometry matches the scalar refusals and leaves
the destination unchanged.

Configure (standalone, Metal on, CUDA and Vulkan off):

```
cmake -S . -B build-release -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_ENABLE_METAL=ON \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF
```

`src/metal/inverse26.metal` is embedded at configure time, the same way as the
FilmScan3 encoder library, and compiled with the runtime Metal compiler.

## What was measured

Release build, AppleClang 21.0.0, `test_metal_inverse26` directly: exit 0, 0.65 s real.
`ctest -L metal -j1` on the same build: 11/11 passed, exit 0, 87.63 s real
(existing FilmScan3 Metal gates plus this parity test at 0.13 s in that run).

Direct parity counts:

- vertical dispatches 406, horizontal 127, spatial 109
- active samples 138750 (negative 69969, positive 68542, zero 239)
- preserved padding samples 38565
- all nine spatial border/interior regions nonzero
- 6 invalid-argument refusals, destination unchanged
- forced-unavailable seam: `NOT_SUPPORTED`, destination unchanged

Shapes include the minimum 3-tap borders, widths and heights that are not
multiples of the threadgroup, tight and padded strides (including +1 and +7),
full-range int16 constants, a saturation checkerboard, and one 96×54 spatial
level. A one-sample HH change changed the reconstruction and still matched
the scalar result.

A source mutation of `kInverseRoundBias` from 4 to 5 rebuilt the embedded
library and failed the parity test (exit 1) at spatial 3×3, sample (0,1).
Restoring the kernel reproduced the pre-mutation SHA-256 and the same test
exited 0 again.

## Limits

- One wavelet level. No entropy decode, no GOP, no image output, no #47 pipeline.
- Not a speed claim and not a qualification on any other GPU or OS build.
- Indexing is rejected when a plane does not fit a 32-bit Metal index or the
  device buffer limit, even if the scalar entry would accept it.
- Calls are synchronous and are not a multi-session encoder contract.
