<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Issue #47 inverse plane tail diagnostic — 2026-12-27

Diagnostic only. No production inverse change, no wire-contract change, no
Apple/SDK equality claim and no qualified picture. #13 and #16 remain
independent. The existing p10 plane diagnostic is retained.

## What was replayed

`tests/test_inverse_plane_tail.cpp` parses the actual wavelet bands from the
three `tests/fixtures/standalone/*.cfhd` packets (3 channels, 3 spatial levels,
10 subbands per channel) with the table-17 run/magnitude reader, multiply-only
dequantization (`quant = 2` on every highpass band), and the existing scalar
2-6 inverse. For the 128x128 Y plane the lowpass is 16x16 and its first sample
is `2302`; the highpass pyramid widths are 16, 32 and 64. The test reads tag 83
(prescale table) from every packet before replay and requires exactly one tag 83
with value `0x2000`, which decodes as shifts `{0, 2, 0}` for levels 1..3 under
the frozen SDK rule `(value >> (14 - 2 * level)) & 3`. Only the middle level
carries the inverse prescale; because the models still hard-code that level,
the fixture-binding assertion is what makes a change to the packet's prescale
tag fail before any band is replayed.

Two existing arithmetic choices were compared against the SDK p10 planes:

- **post-multiply**: normal scalar inverse, then `* 4` after the middle level.
- **middle shift**: middle-level horizontal inverse does `<< 1` instead of the
  normal `>> 1`; the other levels keep the normal divide and no `* 4` follows.

A third, explicitly diagnostic model changes only the middle-level vertical
final `/ 2`: it rounds half away from zero (`(v + 1) >> 1` for nonnegative
`v`, floor for negative `v`) instead of flooring. It is not proposed as a
production inverse change and is not a claimed SDK model.

## Commands and result

```sh
cmake --build build --target test_inverse_plane_tail -j 4
ctest --test-dir build -R 'cpu_inverse_(plane_tail|arithmetic)' --output-on-failure
```

Both registered tests pass (`cpu_inverse_arithmetic_discriminator` and
`cpu_inverse_plane_tail`; 2/2, 0.04 s total in this lane). The new test is
registered in the strict standalone inventory as `cpu_inverse_plane_tail`.

## Pinned plane results

All counts are clamped to the p10 range `0..1023` and compared with the pinned
Windows SDK p10 fixture for the same pattern. Every value in the table, the
histograms and the canonical-Cb transition below is enforced by `Require`
checks in `tests/test_inverse_plane_tail.cpp`.

| pattern/plane | model | mismatches | max | + / - |
| --- | --- | ---: | ---: | ---: |
| gradient Y | post-multiply | 8217 / 16384 | 3 | 409 / 7808 |
| gradient Y | middle shift | 5074 / 16384 | 2 | 520 / 4554 |
| gradient Y | middle shift + vertical round | 3081 / 16384 | 2 | 1581 / 1500 |
| canonical Y | post-multiply | 8250 / 16384 | 3 | 355 / 7895 |
| canonical Y | middle shift | 5104 / 16384 | 2 | 454 / 4650 |
| canonical Y | middle shift + vertical round | 1352 / 16384 | 2 | 679 / 673 |
| canonical Cb | middle shift + vertical round | 32 / 8192 | 1 | 15 / 17 |

Gradient Y error histograms: post-multiply `±1=7922, ±2=293, ±3=2`;
middle shift `±1=5043, ±2=31`; middle shift + vertical round
`±1=3075, ±2=6`. Canonical Cb moves from 2232/8192 max 2 (middle shift) to
32/8192 max 1 with the vertical-round diagnostic.

## Divergent tail and border pixels

Coordinates below are `(y, x)` = `(row, column)`. Unless explicitly marked as
an observation, every count, coordinate and absolute value in this section is
enforced by a `Require` check in `tests/test_inverse_plane_tail.cpp`, not merely
reported.

Under the middle-shift model the gradient Y plane has 5074 misses. The output
tail `x >= 96` holds 1229 / 4096 misses (post-multiply baseline: 1994 / 4096).
The border pairs hold 80 / 256 misses at `x = 0..1` and 96 / 256 at
`x = 126..127`.

There are 31 pixels at max error 2; exactly 14 are in the tail `x >= 96` (the
test asserts both the 31 total and the 14-in-tail count). All 14 are
`actual - sdk = -2`:

```
(y,x): (16,110) (48,115) (72,127) (73,127) (74,127) (86,127) (87,127)
       (98,98)  (98,99)  (104,127) (106,127) (113,127) (127,123) (127,127)
```

Six further max-2 pixels sit on the left border `x = 0`; the test pins these six
coordinates and that they are the complete max-2 set on `x = 0`:
`(y,x) = (28,0)`, `(61,0)`, `(62,0)`, `(71,0)`, `(95,0)`, `(102,0)`. Under the
middle vertical-round diagnostic, 11 of the 14 tail max-2 pixels become exact
and the remaining three drop to `-1`: `(16,110)`, `(127,123)`, `(127,127)`; the
test pins the 11/3 counts and those three residual coordinates and values.

Stage attribution for the middle-shift residual (gradient Y):

| base vs shift | count |
| --- | ---: |
| both match SDK | 7695 |
| both miss SDK | 4602 |
| base misses, shift matches | 3615 |
| base matches, shift misses | 472 |

Of the 5074 middle-shift misses, 4325 have the same clamped output value as the
post-multiply model; 749 differ. The experiment therefore observes that most of
the remaining residual keeps the same clamped output across the two horizontal
choices; it does not by itself identify the SDK's cause.

## Intermediate-value witness

For the right-border tail pixel `(y,x) = (72,127)` the final plane values are:
middle shift `622`, middle shift + vertical round `624`, SDK `624` (all three
absolute values are asserted). The 3x3 middle-stage neighborhood feeding this
output (rows 35..37, columns 61..63) is:

```
middle shift:                          vertical round:
2498 2490 2486                         2500 2490 2486
2486 2488 2488                         2486 2490 2492
2474 2486 2498                         2472 2486 2502
```

The coarsest-stage plane (32x32) is identical between the two models (0
differing samples). The diagnostic rounding change therefore acts at the
middle stage and changes the intermediate values before the finest stage; it
does not alter the coarsest stage. The same diagnostic rounding fixes 11 of
the 14 tail max-2 pixels and moves 21 of the 31 total max-2 pixels to exact;
of the 14 tail max-2 pixels, 11 become exact and 3 remain at `-1`.

The vertical-round diagnostic is not exact either (gradient Y still has 3081
mismatches and it introduces 2117 new mismatches while fixing 4110; the test
asserts both transition counts). Taken together, the experiments establish
only the observed equalities (4325 of the 5074 middle-shift misses keep the same
clamped output across the two horizontal choices) and the observed partial
reaction (a subset of tail pixels moves toward the SDK when the middle-level
vertical final rounding is changed while the encoded bands stay fixed). They do
not determine the SDK's cause, do not exclude other mechanisms, and do not
prove that the scalar/special conversion path or the actual encoded band values
are not involved. No inverse change is justified by these numbers alone.

## Explicit non-claims

- No Apple hardware or Apple decoder statement; comparison is against the
  pinned Windows SDK p10 fixture only.
- No wire-contract change and no claim that the packets are a qualified
  picture.
- No production inverse change; the test is a diagnostic witness only.
- #13, #16 and #383 remain independent.
