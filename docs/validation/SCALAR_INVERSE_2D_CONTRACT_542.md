# Scalar inverse spatial contract and host admission — issue 542 (slices S1 and S2)

<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

This note freezes the contract of **one** generic 2-6 inverse spatial level and
records the host admission rules that surround it. It covers slices S1 and S2 of
the slice plan on issue #542 only. S3 (inverse shader), S4 (multistage
geometry), S5 (device refusal with a software ICD) and S6 (real dispatch plus
CTest) are **not** described and **not** implemented here.

## 1. The oracle is one level

- `HyperCine_InverseSpatial2D_CPU` (`src/cpu/wavelet_cpu.cpp`) synthesizes
  four `subband_width x subband_height` bands (LL, LH, HL, HH) into one
  `2*subband_width x 2*subband_height` frame. It is composed of a vertical pass
  (`HyperCine_InverseVertical26_CPU`) and a horizontal pass
  (`HyperCine_InverseHorizontal26_CPU`).
- Guards in `HyperCine_InverseSpatial2D_CPU`: null base; `subband_width < 3 ||
  subband_height < 3` plus the `int` overflow limit; extent/stride checks
  through `CpuPlaneExtentFits`.
- Arithmetic in both inverse passes: border taps `11/-4/1` with `(+4)>>3`,
  interior `(a-c+4)>>3`, saturation per sample (`Saturate16S`), then `>>1`.
- **No multistage driver exists in `src/`.** Upstream only declares
  `TransformInverseSpatial(..., int scale)` (`upstream/Codec/wavelet.h:580`).
  The level loop, level geometry and per-level pitch are therefore **host
  business**; nothing in this slice asserts a level chain.

The CFHD-specific 5→4 stage (`src/cpu/decode_spatial_scalar.cpp:134`) is a
**different** oracle: it shifts the LL endpoint (`:57-58`), wraps at
`:79`/`:92-103`, uses `wrap()` instead of saturation, and **zeroes** its output
padding (`:166-167`). It is not a reference for the generic 2-6 stage and is not
part of these slices.

## 2. Padding decision (explicit, and it is part of the contract)

The generic scalar path only requires every stride to cover its extent
(`CpuPlaneExtentFits` checks in `HyperCine_InverseSpatial2D_CPU`). It gives
**no** guarantee for the output padding bytes beyond the active
`2*width x 2*height` region.

Decision, recorded in the test as well:

1. **Padding is excluded from the comparison.** A GPU comparison is defined over
   the active region only, per plane and per row. No shader may be required to
   leave padding untouched, and no bit-exactness claim spans padding bytes.
2. The scalar oracle's **today observed** behaviour — it does not write into
   destination padding — is pinned by a separate canary assertion
   (`tests/test_inverse_spatial26_contract.cpp`, `PaddingUntouched`). If that
   observation ever changes, that assertion fails here instead of silently
   invalidating the comparison rule. It is a pinned observation, not a promise
   the S3 shader has to honour.
3. Consequence: "bit-exact" for the later stage means *active region*, byte for
   byte, with no tolerance window. Any comparison over the full buffer stays
   undefined and must not be claimed.

## 3. What S1 freezes

`tests/test_inverse_spatial26_contract.cpp` (`inverse_spatial26_contract`):

- Ten frozen geometries from the minimum `3x3` up to `960x540` (one level of
  1920x1080 output). Each case freezes six FNV-1a-64 reference hashes over
  `int16` little-endian sample bytes: total, top row, bottom row, left column,
  right column, interior. Borders and corners are therefore reported
  individually, not only as one total.
- A deterministic full-range pattern per band (`Sample`), so saturation and both
  phase parities are exercised without a random seed.
- Stride independence: every case is also run with a wider destination pitch
  (`pad + 8`) and must produce a bit-identical active region.
- Analytic border/corner case, independent of any hash: a constant LL plane with
  three zero highpass planes reconstructs to LL/4 at **every** position,
  including the first/last row, first/last column and all four corners, because
  each of the two passes halves once.
- The documented scalar refusals stay refusals: `2x4` is below the scalar
  minimum, null and short strides are refused, and an odd extent is **accepted
  by the oracle** — evenness is a host rule, not a scalar rule.
- Reproduce the hashes with `test_inverse_spatial26_contract --emit-golden`.
  They were captured at `origin/main`
  `4334d3aca9701347be7648d871ff2659557349c8`.

## 4. What S2 provides (no Vulkan header, no loader)

`src/core/inverse_spatial_admission.{h,cpp}` (`hypercine_inverse_spatial_admission`):

Pure functions over caller-supplied planes (`PlaneSpan`: base, accessible
bytes, pitch in samples) and one `SpatialLevelRequest`. No allocation, no I/O,
no global state, no device query, **no `vulkan/` include** and
no Vulkan type; the target builds and links with `HYPERCINE_ENABLE_VULKAN=OFF`.

`ValidateLevel` evaluates, in this documented order, and returns the first
failing rule (`Refusal`):

| # | Rule | Refusal |
| --- | --- | --- |
| 1 | any of the five bases null | `NullPointer` |
| 2 | `width < 3` or `height < 3` | `MinimumGeometry` |
| 3 | `2*extent` not representable in `int` | `GeometryOverflow` |
| 4/5 | odd width / odd height | `OddWidth` / `OddHeight` |
| 6 | negative pitch | `StrideNegative` |
| 7 | pitch shorter than the row extent | `StrideTooSmall` |
| 8 | pitch not a multiple of 16 samples (32 bytes) | `StrideAlignment` |
| 9 | declared bytes do not cover the padded extent | `ShortBuffer` |
| 10 | base not 32-byte aligned | `MisalignedPointer` |
| 11 | base + bytes not representable | `RangeOverflow` |
| 12 | two plane byte ranges overlap | `PlaneAlias` |

Notes on scope, so nothing is overclaimed:

- **Even extents** (`OddWidth`/`OddHeight`) are a host rule. The GPU stage
  keeps each level's output width at exactly `2*width`, which keeps the level
  pitch of the host loop defined. It is **not** a relaxation of the scalar
  guards, which still run unchanged.
- **32-byte alignment** and a **16-sample pitch** keep every row start aligned
  for the later stage's row-wise access. They are admission rules, not device
  limits.
- **No device limit is asserted here.** Maximum storage size, workgroup limits
  and device identity are device-time concerns (S6) and are deliberately absent;
  no device is queried.
- `RequiredSamples` cannot overflow `std::size_t` from `int` inputs on a 64-bit
  host; the overflow branch and `RangeOverflow` are defensive and reachable only
  from a fabricated base address. They are tested, not claimed as reachable from
  a real allocation.

`tests/test_inverse_spatial_admission.cpp` (`inverse_spatial26_admission`) covers
every rule above plus the documented precedence order and the helpers
(`DestinationExtent`, `RequiredSamples`, `RangesOverlap`), without a driver.
`DestinationExtent` is total for direct callers: nonpositive or unrepresentable
(`2*extent > int`) extents return `{0,0}` and never evaluate an overflowing
multiply.

### Mutation control (negative direction)

With the `MinimumGeometry` guard removed locally from `ValidateLevel`:

```
$ ./build/test_inverse_spatial_admission
FAIL: 2x4 below minimum: expected refusal 'minimum geometry', observed 'none'
exit=1
```

and `inverse_spatial26_contract` stayed green (158 checks, 0 failures), so the
removal is observed exactly by the rule that it disables. The guard was restored
afterwards; the working tree carries no mutated file.

## 5. Explicitly out of scope here

- No inverse shader, no `.comp`, no dispatch, no device, no GPU result.
- No multistage driver, no level chain, no pitch policy for levels > 1.
- No change to `upstream/`, to the scalar arithmetic, to
  `HyperCine_InverseSpatial2D_CPU`'s guards, or to any public decoder API.
- No dependency on the unreviewed #423 admission/rollback work, and no CPU
  fallback in any GPU path.
