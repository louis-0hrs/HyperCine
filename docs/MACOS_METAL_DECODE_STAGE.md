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

Plane contract: each row has `stride` samples with `columns` active samples at
the start (`columns <= stride`). Inputs use `columns = width`; outputs use
`width` for vertical and `2 * width` for horizontal and spatial. Only active
columns are read from inputs and published to outputs after a successful
command. The unused suffix of every row, including the final row, is neither
read nor written, so a caller may allocate through the last active sample with
no trailing suffix. Transfers stage active columns row by row into tight Metal
buffers; the previous `rows * stride` byte count could read or write past that
minimal allocation, which `Buf::Alloc` masked by always reserving the full
suffix.

Missing Metal hardware returns `HYPERCINE_STATUS_NOT_SUPPORTED` and does not
write the destination. The CTest `metal_inverse26_scalar_parity` is built only
with `HYPERCINE_ENABLE_METAL`, labeled `metal;gpu-required`, has timeout 600
and uses skip code 77 when no device is present. A skip is not a pass. The
standalone gate requires it on Metal-enabled lanes and binds its target,
labels, timeout and skip code only in that branch. Invalid geometry matches the
scalar refusals and leaves the destination unchanged.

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

The current revision adds minimal-tail guarded fixtures for all three entry
points: the final row allocates only its active columns and a `PROT_NONE` page
follows the last active sample, so any transfer using `rows * stride` bytes --
the old byte-count mutant -- faults instead of passing. Padding sentinels in
earlier rows must stay unchanged. The native parity counts above were recorded
at head `7d058af`; the minimal-tail fixtures have not been re-measured on Apple
hardware yet.

## Limits

- One wavelet level. No entropy decode, no GOP, no image output, no #47 pipeline.
- Not a speed claim and not a qualification on any other GPU or OS build.
- Indexing is rejected when a plane does not fit a 32-bit Metal index or the
  device buffer limit, even if the scalar entry would accept it.
- Calls are synchronous and are not a multi-session encoder contract.
