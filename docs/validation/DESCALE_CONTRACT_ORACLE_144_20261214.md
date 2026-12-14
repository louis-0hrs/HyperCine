<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Descale contract oracle, #144 slice 1 — 2026-12-14

Test-only receipt. This change adds an executable model of the documented
descale rules and its mutation controls; it contains **no product code**, adds
no `src/cpu/decode_spatial_descale.*` unit, touches no scheduler, public API,
reference index, corpus or frozen `upstream/` file, and reads no private
bytes. The later C++ unit of slice 2 is **not implemented or claimed** here.

This document quotes the frozen upstream tree as the identity it was written
with, so it is classified in `RECEIPT_DOCUMENTS`
(`ci/test_upstream_immutable.py`) rather than as current policy. The
`upstream_immutable_guardrails` control failed the first full gate run on the
unclassified document; that failure is recorded here instead of being skipped.

Issue: [#144](https://github.com/louis-0hrs/HyperCine/issues/144), slice 1 of
the [2026-12-13 slice plan](https://github.com/louis-0hrs/HyperCine/issues/144#issuecomment-7692787000).
Design contract: [`docs/NEXT_INVERSE_STAGE_144.md`](../NEXT_INVERSE_STAGE_144.md).

## Why this exists

Slice 2's unit is supposed to reproduce the descale arithmetic bit-exactly. If
the expected values were produced by that same unit, its tests would compare it
with itself and every rule could be wrong in the same way on both sides. This
oracle is therefore written from the **frozen reference source**, in a
different language, with no shared code, so a rule that is silently dropped or
reversed in the C++ unit fails a test it did not generate.

## Frozen source pins

| Item | Identity |
| --- | --- |
| Base `main` | `4334d3aca9701347be7648d871ff2659557349c8` (merge #537) |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` |
| Horizontal descale stage | `upstream/Codec/InvertHorizontalStrip16s.c:1700` (`InvertHorizontalStripDescale16s`, Pentium-4 branch) |
| Vertical lowpass pair | `upstream/Codec/spatial.c:22956` (generic tail) and `:22690`–`:22750` (XMMOPT interior) |
| Vertical bottom border | `upstream/Codec/spatial.c:23069` |
| Arithmetic primitives | `upstream/Codec/filter.h:96` (`ROUNDING(x,y)` is the constant 4 for either sign) and `:173` (`DivideByShift(x,s)` is `x >> s`) |

## Rules the oracle encodes

`F(v,k) = v >> k`, `S(v) = clamp(v,-32768,32767)`, `W(v) = signed low 16
bits`, rounding is `+4` before a `>>3`, and the descale-2 selection restores
scale with a doubling rather than a divide by two.

| Region | Rule | Source |
| --- | --- | --- |
| Interior, fast path | every intermediate stays in saturated int16 lanes: `S(S(S(S(L[i-1]-L[i+1])+4)>>3)+L[i])+H[i]`, then `S(2*v)` | `:1843`–`:1911`, `:1935` |
| Interior, scalar tail | wide ints, then `S((F(L[i-1]-L[i+1]+4,3)+L[i]+H[i]) << 1)` | `:2074`–`:2116` |
| Left border `x=0,1` | wide 11/-4/1 and 5/4/-1 taps, inserted as `W`, then saturated doubling: `S(2*W(v))` | `:1762`–`:1795`, `:1926`–`:1935` |
| Right border | wide 5/4/-1 and 11/-4/1 taps, `<<1`, then `S` | `:2118`–`:2155` |
| Fast-path extent | `post = (n-1) - ((n-1) mod 8)`, one block back when that equals `n-1`; at `n` a multiple of 8, `post = n-8` | `:1712`, `:1729`–`:1730` |
| Vertical interior pair | `S((F(L[i]-L[i+2]+4,3) + L[i+1] ± H[i]) >> 1)`, applied to (band0,band2) and (band1,band3) | `:22956`–`:22980`, `:22690`–`:22750` |
| Vertical bottom border | 5/4/-1 and 11/-4/1 over the anchor row `h-1` with neighbours `h-2`, `h-3`, then `>>1` and `S` | `:23069`–`:23130` |

## Published counterexamples, reproduced

| Control | Input | Expected | Rule that produces it |
| --- | --- | --- | --- |
| Horizontal tail, large positive | `L[i-1]=0, L[i]=32767, L[i+1]=0, H[i]=32767` | `+32767` | wide tail, then saturated doubling |
| Same vector through the completed 5→4 unit's short-tail wrap | same | `-4` | `W(65534) = -2`, doubled |
| `x=0` insert | `L[0]=0, L[1]=-32768, L[2]=0, H[0]=32767` | `-32768` from `S(2*W(49151))`; a clamped insert would give `+32767` | left border insert as `W` before the doubling |
| Bottom anchor | LL ramp `100,300,900,2700,8100` | `(3150, 4950)` at `h-1`; `h-2` gives `(1050, …)` and the interior pair gives `900` | anchor is `h-1`, not `h-2` |

The last two rows are the published distinctions: the completed scale0 unit's
short-tail wrap produces the **other sign**, and a `h-2` anchor is a different
sample, not a rounding difference.

## Mutation controls

One switch per rule, and each switch must break the vector of its own rule. A
test that survives its mutation is not testing that rule.

| Rule | Mutation | Vector it breaks |
| --- | --- | --- |
| rounding | `+4` removed | `L[i-1]-L[i+1]=100` |
| shift | `>>3` becomes `>>2` | same |
| interior arithmetic | saturated int16 lanes replaced by wide ints | `L[i-1]=-32768, L[i+1]=32767` |
| scale restore | doubling removed | same |
| border insert | `W` replaced by a clamp | `x=0` vector above |
| fast-path extent | pinned `n-8` replaced by `n` | width 16 |
| bottom anchor | `h-1` replaced by `h-2` | LL ramp above |
| vertical interior | source rule replaced by the documented formula | LL ramp, row 1 |

## Recorded disagreement in the design contract

`docs/NEXT_INVERSE_STAGE_144.md:78-81` prints the vertical stage's interior
pair as `S(F(L[i]+F(L[i-1]-L[i+1]+4,3)+H[i],1))` and its odd counterpart.
The frozen interior does not use that shape: `spatial.c:22956`–`:22980` (and
the XMMOPT path at `:22690`–`:22750`) reads rows `i`, `i+1`, `i+2`, subtracts
row `i+2` from row `i`, adds `L[i+1]`, applies `>>1` **without** a further
`+4` rounding, and only then applies `H[i]`. The documented formula is the
horizontal `(1,0,-1)` shape with the vertical axis substituted, plus an extra
unrounded divide.

The same paragraph's **border** rule — wide `(11,-4,1)`/`(5,4,-1)` taps, `+4`,
`F` by 3, highpass correction, `F` by 1, then `S` — does match
`spatial.c:23069`–`:23130`, as does its `h-1` anchor statement at `:84-87`.

This receipt does not edit that document. The oracle encodes the source-verified
rule and pins the difference in
`DocumentedContract.test_documented_vertical_boundary_disagrees_with_source`,
so a correction of the document is visible as a test update. A slice-2 C++ unit
must not be implemented against the printed interior formula before that
correction is reviewed; the disagreement is the blocker, not a choice.

## Evidence

Host: Windows 11 Pro 10.0.26100, x86_64, MSVC 19.44 (`cl`), CMake, Ninja,
CPython 3.12.10. Oracle source content
`sha256:3466700d265b3ad3409d730c0c6fca02caf4d4b868ba3c0e59bd0f0d58906f16`.

The full standalone run below measured the tree whose only later difference is
a prose row in this table, which no test reads; the carrier control was re-run
after that edit and is reported here for the final content. No other file
changed after the run.

| Gate | Command | Result |
| --- | --- | --- |
| Oracle alone | `python -B tests/test_spatial_descale_contract.py` | 11/11 PASS |
| Graph-only, narrowed | `ctest -R spatial_descale` | 1/1 PASS |
| Graph-only, full, serial | `ctest -j1` | 32/32 PASS, 18.27 s |
| Upstream carrier control | `python -B ci/test_upstream_immutable.py` | 40/40 PASS, 2 documented skips |
| Standalone, full, serial | `ci/run_standalone.py --system Windows --machine x86_64` | 185/185 PASS, `status: PASS`, `scalar_original_stage_replay: NOT_RUN`; the new test ran as `#145` |

Not run: CUDA, Vulkan, Metal, ASan/UBSan, TSan, macOS, Linux, the pin-process
CPU matrix, original corpus replay, encoder packets and pixel comparison. This
change makes no conformance, interoperability, quality, performance or
decoder-completeness claim.
