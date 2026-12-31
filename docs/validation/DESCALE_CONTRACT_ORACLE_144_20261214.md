<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Descale contract oracle, #144 slice 1 — 2026-12-14

## Correction on 2026-12-30

The original receipt below describes the earlier test files. Two of its
conclusions about lane order and row selection are superseded. The design
contract's vertical formula is correct.

- In the [aligned horizontal measurement](https://github.com/louis-0hrs/HyperCine/pull/560#issuecomment-7742967089),
  a shift right by four bytes moves lane `k+2` into lane `k`. For the even
  sample at `i=k+1` the saturated difference is `S(L[i-1]-L[i+1])`.
  With width 16, `L[7]=-32768`, `L[9]=32767` and zeros elsewhere, output
  16 is **−8192**. The previously quoted 8190 belongs to output 17.
  Reversing the inputs gives 8190 at output 16 and still exercises the
  saturated +4. The wide scalar tail shares the even sign.
- In the [vertical measurement](https://github.com/louis-0hrs/HyperCine/pull/560#issuecomment-7741904865),
  only the highpass pointer advances after the top border
  (`spatial.c` lines 22606–22616). At logical pair `r`, lowpass offsets
  0, 1, 2 address rows `r-1, r, r+1` and the highpass uses row `r`.
  The first interior pair for the five-row ramp below is **(100, 200)**.
  The old (300, 600) result is now a negative control. The last interior
  pair also has a regression test with a nonzero highpass correction.
  A separate test reproduces the measured column-zero output **(574, 1224)**
  at rows 200 and 201 for constant input rows 99–101 of 100, 900 and 2700.

The Python checks retain the old reversed subtraction and shifted row as
mutations. They also move the odd highpass tap independently. Run both test
files named below with `python -B` and `python -B -O`. These checks cover
synthetic arithmetic only. The original measurements are linked above.

## Original receipt through the tail regression

Test-only receipt. This change adds an executable model of the documented
descale rules, a harness that changes selected source sites in that model,
and their registrations. It contains **no product code**, adds no
`src/cpu/decode_spatial_descale.*` unit, touches no scheduler, public API,
reference index, corpus or frozen `upstream/` file, and reads no private
bytes. Slice 2's C++ unit is **not implemented or claimed** here.

This document quotes the frozen upstream tree as the identity it was written
with, so it is classified in `RECEIPT_DOCUMENTS`
(`ci/test_upstream_immutable.py`) rather than as current policy. The
`upstream_immutable_guardrails` control rejected the document while it was
still unclassified; it is listed there instead of being exempted.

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
| Horizontal descale stage | `upstream/Codec/InvertHorizontalStrip16s.c:1700`, blob `bad9f9aa44fa4d42c7eff0356ca31c31b54b97db` (aligned Pentium-4 fast path and scalar tail) |
| Vertical lowpass pair | `upstream/Codec/spatial.c:22952`–`:22978` (scalar tail), blob `24c8af669f567df903047537514d25dea7173593` |
| Vertical bottom border | Same `spatial.c` blob, `:23051`–`:23130` |
| Arithmetic primitives | `upstream/Codec/filter.h:96` and `:173`, blob `f7bc9b41cfb9bfdf25fbf3e34d238973fe3deb81` (`ROUNDING(x,y)` is 4 and `DivideByShift(x,s)` is `x >> s`) |

## Rules the oracle encodes

`F(v,k) = v >> k`, `S(v) = clamp(v,-32768,32767)`, `W(v) = signed low 16
bits`, rounding is `+4` before a `>>3`, and the descale-2 selection restores
scale with a doubling rather than a divide by two.

| Region | Rule | Source |
| --- | --- | --- |
| Interior, fast even output | saturated int16 lanes: `v = S(S(F(S(S(L[i+1]-L[i-1])+4),3)+L[i])+H[i])`, then `S(2*v)` | `:1844`–`:1879`, `:1956`–`:1988`, `:2020`–`:2071` |
| Interior, scalar tail even output | wide ints: `S(2*(F(L[i-1]-L[i+1]+4,3)+L[i]+H[i]))` | `:2074`–`:2095` |
| Left border `x=0,1` | wide 11/-4/1 and 5/4/-1 taps, inserted as `W`, then saturated doubling: `S(2*W(v))` | `:1762`–`:1795`, `:1926`–`:1935` |
| Right border | wide 5/4/-1 and 11/-4/1 taps, `<<1`, then `S` | `:2118`–`:2155` |
| Fast-path extent and dispatch | At width `n` divisible by 8, `post = n-8`. The fast loop saves the pair for `i=post` and writes it before the tail loop. The tail runs from `i=post+1` through `n-2` | `:1710`–`:1730`, `:1816`, `:2024`–`:2075` |
| Vertical interior pair | for the even/odd sample, `S((F(±(L[i]-L[i+2])+4,3) + L[i+1] ± H[i]) >> 1)`, with matching signs | `:22952`–`:22978` |
| Vertical bottom border | 5/4/-1 and 11/-4/1 over the anchor row `h-1` with neighbours `h-2`, `h-3`, then `>>1` and `S` | `:23069`–`:23130` |

## Published counterexamples, reproduced

| Control | Input | Expected | Rule that produces it |
| --- | --- | --- | --- |
| Horizontal tail, large positive | `L[i-1]=0, L[i]=32767, L[i+1]=0, H[i]=32767` | `+32767` | wide tail, then saturated doubling |
| Same vector through the completed 5→4 unit's short-tail wrap | same | `-4` | `W(65534) = -2`, doubled |
| `x=0` insert | `L[0]=0, L[1]=-32768, L[2]=0, H[0]=32767` | `-32768` from `S(2*W(49151))`; a clamped insert would give `+32767` | left border insert as `W` before the doubling |
| Last fast even output | width 16, `i=8`, `L[7]=-32768, L[9]=32767`, other coefficients zero | `8190` | saved fast pair at `post=8` |
| First scalar tail even output | width 16, `i=9`, `L[8]=32767, L[10]=-32768`, other coefficients zero | `16384` | wide arithmetic at `post+1` |
| Bottom anchor | LL ramp `100,300,900,2700,8100` | `(3150, 4950)` at `h-1`; `h-2` gives `(1050, …)` and the interior pair gives `900` | anchor is `h-1`, not `h-2` |

The large-positive tail vector gives `32767` in both paths and therefore only
checks the output. The dispatch regression uses separate width-16 rows so the
source's opposite tap orders both see a positive difference of 65535.
`DocumentedContract.test_horizontal_dispatch_at_fast_tail_boundary` checks
the even outputs at coefficient columns 8 and 9 (output samples 16 and 18).
Routing only the tail to the fast formula changes the latter from `16384`
to `-8192` and fails the named test.

## Rule-removal evidence

`tests/test_spatial_descale_contract.py` also compares each rule with an
alternative `Rules` selection written by the same author. That shows a rule is
*distinguishable*, not that the shipped model executes it: an oracle whose
rounding term was silently dropped would still differ from a `Rules(rounding=0)`
copy that drops the same term.

`tests/test_spatial_descale_contract_mutations.py` therefore removes one rule
statement at a time from the oracle's **own source text**, in memory, and
requires the test that pins that rule to fail. The worktree file is never
written, and the unmodified module is checked before and after the run.

| Rule | Mutation on the shipped source | Mapped test | Result |
| --- | --- | --- | --- |
| rounding | `+ rules.rounding` → `+ 0` | `RuleFalsifiability.test_every_rule_breaks_its_own_vector` | CAUGHT |
| shift | `>> rules.shift` → `>> 2` | same | CAUGHT |
| interior (int16 lane) | the `+4` clamp removed | `DocumentedContract.test_positive_overflow_stays_in_the_int16_lane` | CAUGHT |
| scale restore | `sat(2*v)` → `sat(v)` | `RuleFalsifiability.test_every_rule_breaks_its_own_vector` | CAUGHT |
| border insert | `W` → `S` | `DocumentedContract.test_x0_inserts_low16_bits_before_saturated_doubling` | CAUGHT |
| fast-path extent | pinned `n-8` → `n` | `DocumentedContract.test_pinned_post_column` | CAUGHT |
| tail dispatch | route only the tail to the fast formula | `DocumentedContract.test_horizontal_dispatch_at_fast_tail_boundary` | CAUGHT |
| bottom anchor | `h-1` → `h-2` | `DocumentedContract.test_bottom_anchor_is_h1_not_h2` | CAUGHT |
| vertical interior | rows `i`,`i+1`,`i+2` → `i`,`i+1` | `DocumentedContract.test_documented_vertical_boundary_disagrees_with_source` | CAUGHT |
| right-border restore | `sat(even << 1)` → `sat(even)` | `DocumentedContract.test_right_border_restores_scale_once` | CAUGHT |

**Historical control before the prior clamp fix.** The eleven tests that
already existed left one of the nine mutations unpinned: running those
mutations against that earlier suite gave `interior … SURVIVED` with
`tests=11 failures=0`, and `CAUGHT` for the other eight. The interior mutation
removes the `+4` clamp of the saturated lane, which no vector crossed, because
the only limit vector has a *negative* difference (`-65535`) where the clamp
changes nothing. At that head the added positive-overflow control caught the clamp removal
by pinning the exact value `8190`.

**Measured, not assumed: the first clamp is redundant.** The fast path also
writes `S(L[i-1]-L[i+1])` before adding `+4`. Over every difference the
inputs can produce (`-65535…65535`) `S(S(d)+4)>>3 == S(d+4)>>3` holds with no
counterexample in 131071 candidates, so removing *that* clamp is
observationally equivalent and is deliberately **not** registered as a caught
mutation. The first clamp is kept in the model because the source has it;
`test_every_rule_has_a_mutation` and `test_every_target_is_exact_and_changes_the_source`
keep the registry honest about which rules carry a switch.

### Coverage limits

The mutation rows pin the named statements against their mapped vectors.
The left border control pins the low-16 insert and the right border control
pins scale restoration. The vertical controls pin one row-selection mutation
and the bottom anchor. Individual border tap weights, border rounding, and
the vertical rounding and remaining taps are outside this mutation evidence.
The dispatch probe covers the even output on the aligned P4 path; native SDK
execution, the odd lane, and alternate SIMD or unaligned routes are outside
its scope.

## Historical interpretation superseded by the 2026-12-30 correction

`docs/NEXT_INVERSE_STAGE_144.md:92-96` describes a before-minus-after
difference generically for the fast path. For the even output tested here,
the aligned P4 packed subtraction forms after-minus-before
(`:1844`–`:1857`, `:1956`–`:1969`), while the scalar even output uses
before-minus-after (`:2080`–`:2085`). Its saved-pair and first-tail-column
description agrees with the executable dispatch.

`docs/NEXT_INVERSE_STAGE_144.md:78-81` prints the vertical stage's interior
pair as `S(F(L[i]+F(L[i-1]-L[i+1]+4,3)+H[i],1))` and its odd counterpart.
The scalar vertical source at `spatial.c:22952`–`:22978` reads rows `i`, `i+1`, `i+2`, subtracts row `i+2` from row
`i`, adds `L[i+1]` and applies the signed highpass correction **before** the
final `>>1` (`:22957`–`:22961`, `:22971`–`:22975`). That final shift
adds no further rounding. The discrepancy pinned by the test is the row
selection.

The same paragraph's **border** rule — wide `(11,-4,1)`/`(5,4,-1)` taps, `+4`,
`F` by 3, highpass correction, `F` by 1, then `S` — does match
`spatial.c:23069`–`:23130`, as does its `h-1` anchor statement at `:84-87`.

This receipt does not edit that document. The oracle encodes the
source-verified rule and pins the difference in
`DocumentedContract.test_documented_vertical_boundary_disagrees_with_source`,
so a correction of the document is visible as a test update. A slice-2 C++
unit must not be implemented against the printed interior formula before that
correction is reviewed; the disagreement is the blocker, not a choice.

## Historical evidence at `3459f44`

The following Windows results belong to the previous Draft head and tree
`c77dca6f76d9f9c8257c54d79630a54f293fac0a`.

Host: Windows 11 Pro 10.0.26100, x86_64, MSVC 19.44 (`cl`), CMake 3.31.12,
Ninja, CPython 3.12.10.

| Gate | Command | Result |
| --- | --- | --- |
| Oracle alone | `python -B tests/test_spatial_descale_contract.py` | 12/12 PASS |
| Oracle alone, optimized | `python -O -B tests/test_spatial_descale_contract.py` | 12/12 PASS |
| Rule removals | `python -B tests/test_spatial_descale_contract_mutations.py` | 8/8 PASS, 9/9 `CAUGHT` |
| Rule removals, optimized | `python -O -B tests/test_spatial_descale_contract_mutations.py` | 8/8 PASS, 9/9 `CAUGHT` |
| Gate guardrails | `python -B ci/test_standalone_gate.py` | 48/48 PASS |
| Upstream carrier control | `python -B ci/test_upstream_immutable.py` | 40/40 PASS, 2 documented skips |
| Standalone, full | `ci/run_standalone.py --build-dir build-144 --system Windows --machine x86_64` | 188/188 PASS, 2598.47 s serial, `scalar_original_stage_replay: NOT_RUN`; the four `spatial_descale_*` tests ran as `#145`–`#148` |

Those historical results do not cover the follow-up dispatch regression.

## Tail regression evidence

| Tested file | Git blob |
| --- | --- |
| `tests/test_spatial_descale_contract.py` | `4880e484628e4b7916f9376fa41b7d3b55b62f15` |
| `tests/test_spatial_descale_contract_mutations.py` | `38afa8e100b327fe1c18311073932988c7061f53` |

The registered `spatial_descale_contract*` CTest entries run the two Python
suites in normal and optimized mode. The `tail_dispatch` mutation changes
only the tail return and is mapped to the boundary test above. These checks
provide no native SDK, GPU, interoperability, quality, performance or
decoder-completeness evidence.
