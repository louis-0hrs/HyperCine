# Issue #363 — the compiled carriers of the reference commit

Date: 2026-12-13
Lane: Windows x86_64 CPU/Python (scheduled lane run)
Scope: `S4` residual finding 1 of the #513 review — the C/C++ sources that
state the reference commit, which the tracked-markdown control cannot see.
Stacked on #517 (`0e8e580`), base #517's branch; #517 and #513 are not edited.

## What was wrong

The `S4` review named four sources that compile the commit pin:

- `tools/format_corpus_export.cpp`, `tools/format_corpus_probe.cpp`,
  `tools/reference_corpus_export.cpp`, `benchmarks/benchmark_codec.cpp`.

Measured here with `git grep` over the current tree, not inferred from the
review, the set is **eight** tracked C/C++ sources:

| Carrier | How it states the commit |
| --- | --- |
| `benchmarks/benchmark_codec.cpp:421` | emits `"upstream_commit"` into the benchmark JSON |
| `tests/windows_reference_process.cpp:120` | emits `"sdk_source_baseline"` |
| `tools/format_corpus_export.cpp:64` | `kFrozenUpstreamCommit` |
| `tools/format_corpus_probe.cpp:59` | `kFrozenUpstreamCommit` |
| `tools/gop2_reference_export.cpp:214` | emits `"sdk_revision"` |
| `tools/gop2_stage_extract.cpp:92` | emits `"sdk_revision"` |
| `tools/reference_corpus_export.cpp:172` | emits `"upstream_frozen_ref"` |
| `src/core/standalone_codebook.h:6` | states the commit in a header comment |

A further **eleven** tracked Python sources carry the same commit
(`ci/build_rca159_evidence.py`, `tests/decoder_differential/compare.py`,
`tests/test_windows_reference_process.py`,
`tests/validate_windows_reference_process.py`,
`tools/gop2_reference_inventory.py`, `tools/inspect_issue321_origin.py`,
`tools/prepare_gop2_stage_sdk.py`, `tools/sdk_gap_corpus.py`,
`tools/verify_windows_sdk_corpus.py`, and the verifier and this test module).
They are reported here rather than folded into this deliverable: several emit
the identity into evidence like the compiled carriers, but classifying which
of them assert it versus emit it is its own review, so it stays a follow-up.

`DOCUMENTED_PINS` and `unregistered_carriers()` read tracked markdown. A
compiled literal is invisible to both, so rotating the verifier pin leaves
the seven emitting sources writing the old identity into generated evidence
and nothing goes red.

Measured on a disposable shared clone of the reviewed `S4` shape, not
inferred: with the review's four-source list registered and
`tests/windows_reference_process.cpp` rotated, the explicit-literal tests were
**OK (2 tests)** — the threat was open for a carrier the list did not name.

## What is now true

`COMPILED_PIN_CARRIERS` names all eight carriers with the commit each states.
`unregistered_compiled_carriers(root)` lists any tracked C/C++ source that
quotes either reference pin without being registered, so a ninth carrier
cannot be added silently — the failure mode that made the review's four-item
list stale.

`CompiledPinTests` adds four methods:

- `test_every_compiled_carrier_states_the_verifier_baseline` requires each
  registered carrier to state the verifier's commit;
- `test_a_compiled_rotation_is_reported` rotates the pin in each carrier's
  **own** text and requires the report, so the registry is discriminating;
- `test_every_compiled_carrier_states_exactly_its_registered_pins` requires
  each registered carrier's whole quoted reference-pin tuple to equal its
  registration, so a dropped **and** an unregistered extra pin are rejected.
  Added 2026-12-13; it replaces the earlier
  `test_a_rotated_verifier_baseline_reports_every_carrier`, which could not
  fail for the threat it named (see the correction at the end);
- `test_a_new_compiled_carrier_must_be_registered` fails on an unregistered
  ninth source.

Nothing else moves: `DOCUMENTED_PINS`, the markdown carrier scan, the receipt
classification, `FROZEN_UPSTREAM_TREE`, `FROZEN_UPSTREAM_BASELINE`,
`DocumentedPinTests` and both registered CTest entries are unchanged. This is
test-only: no C/C++ behaviour change, no generated evidence rewritten, no
workflow, CMake registration, corpus or frozen `upstream/` edit.

## Controls

All mutation rows ran in a disposable `--shared` clone; the repository itself
was not modified.

| Mutation | Result |
| --- | --- |
| none (unmodified clone, full registry) | **OK (4 tests)** |
| `benchmarks/benchmark_codec.cpp` commit rotated only | **FAILED (failures=3)** |
| tracked `docs/probe_unregistered_363.cpp` quoting the pin added and staged | **FAILED (failures=1)**, removed again → **OK** |
| review's four-source list, `tests/windows_reference_process.cpp` rotated, explicit-literal tests only | **OK (2 tests)** — the gap this control closes |

## Actually run on the tested head `d4d3968`

This commit adds only this receipt, so the tested tree is the previous commit's.

| Run | Result |
| --- | --- |
| `CompiledPinTests`, normal Python 3.12.10 | 4 tests, OK (0.743 s) |
| `CompiledPinTests`, `-B -O` | 4 tests, OK (0.673 s) |
| full `ci/test_upstream_immutable.py`, normal | **36 tests, 2 host-gated skips, OK** (88.98 s) |
| full module, `-B -O` | 36 tests, 2 skips, OK (88.22 s) |
| strict standalone gate `ci/run_standalone.py`, Release, serial | **181 registered / 181 passed / 0 failed**, 1977.23 s; `upstream_immutable` 7.35 s, `upstream_immutable_guardrails` 89.53 s of its 120 s deadline |
| `git status --porcelain upstream/` | empty |

Hosted `pull_request` jobs on this head (`d4d3968`). The test merge `601c3dd`
has parents `0e8e580` (the base) and `d4d3968`, and its tree is `d702725`,
**identical** to the head tree, so these counts describe the head tree itself:

| Job | Measured in the job log |
| --- | --- |
| Standalone, Windows MSVC x64 Release | **181/181**, 0 failed, 374.91 s |
| Standalone, Linux x64 Release | **181/181**, 0 failed, 169.49 s |
| Standalone, Linux x64 ASan+UBSan | **181/181**, 0 failed, 445.02 s; LeakSanitizer not qualified |
| CPU-only, Windows MSVC | **105 passed**, 281.89 s |
| CUDA-ON full build (Linux, no GPU) | pass, 4m51s — compile only, no GPU execution |
| CUDA-ON inventory gate (negative controls) | pass, 12 s |
| Publication privacy (all new commits) | pass, 28 s and 29 s |
| Installed privacy hooks (Windows) | pass, 1m52s on `pull_request`; the push-triggered sibling skipped by its workflow's own path filter |

The two skips are the pre-existing host-gated cases (POSIX mode bits and the
case-variant filesystem), unchanged by this control. The registered CTest
count does not change: the new methods run inside the existing
`upstream_immutable_guardrails` entry.

Local host: Windows 11 Pro `10.0.26100`, x86_64, CPython 3.12.10,
CMake/CTest 3.31.12, Ninja 1.13.2, MSVC `14.44.35207`, FFmpeg 9.0.2; no GPU
path in any row above.

## Limits

- The control proves the compiled carriers state the same commit as the
  verifier. It does not prove that commit's root tree is the pinned tree;
  that still needs the original SDK repository and remains **NOT_RUN**.
- The eleven Python carriers are measured but not covered here.
- Residual findings 3 and 4 of the `S4` review are untouched.
- The hosted rows are CPU results from the `pull_request` test merge, not
  native GPU, macOS, codec, pixel, GoPro/SMPTE VC-5 or conformance evidence.
- `scalar_original_stage_replay` stays **NOT_RUN**: no original scalar
  corpus is configured on this host.

## Next action

Independent exact-head review of this stacked Draft at `d4d3968` together with
#517 and #513. No merge, Ready transition or release from this lane.

## Correction 2026-12-13 — the third control was non-discriminating

The exact-head review of `d4d3968` measured that
`test_a_rotated_verifier_baseline_reports_every_carrier` compared every
carrier against `'0' * 40`, a value no carrier contains, so "every carrier is
reported" held by construction and its only failing input was the rotation
constant that `test_a_compiled_rotation_is_reported` already applies. The
"exact threat" sentence in *What is now true* is therefore withdrawn: the
verifier-movement threat is carried by the missing-pin control together with
the documented-pin agreement, not by that third test.

Reproduced in a disposable detached worktree at `18be926` before the repair:
adding the frozen tree `837528ef…` to the registered carrier
`src/core/standalone_codebook.h` left all four controls **OK (4 tests)**.

The replacement, `test_every_compiled_carrier_states_exactly_its_registered_pins`,
compares each carrier's whole quoted reference-pin tuple with its
registration, so an unregistered extra pin fails as well as a dropped one,
without constructing a rotation constant. Rows measured in the same
disposable worktree:

| Mutation | Old control | Replacement |
| --- | --- | --- |
| none | **OK (4 tests)** | **OK (4 tests)** |
| registered carrier also quotes the frozen tree | **OK (4 tests)** | **FAILED (failures=1)** |
| unregistered ninth carrier staged | **FAILED (failures=1)** | **FAILED (failures=1)** |
| one carrier literal rotated in its own text | missing-pin control fails | **FAILED (failures=3)** |

The correction head and its gate/hosted receipts are recorded below.

## Actually run on the correction head `7057150`

This commit adds only this receipt, so the tested tree is `bce03e2` of the
previous commit.

| Run | Result |
| --- | --- |
| `CompiledPinTests`, normal Python 3.12.10 | 4 tests, OK (1.591 s) |
| `CompiledPinTests`, `-B -O` | 4 tests, OK (0.813 s) |
| full `ci/test_upstream_immutable.py`, normal | **36 tests, 2 host-gated skips, OK** (91.00 s) |
| full module, `-B -O` | 36 tests, 2 skips, OK (89.01 s) |
| strict standalone gate `ci/run_standalone.py`, Release, serial, `HYPERCINE_BUILD_UPSTREAM=OFF` | **181 registered / 181 passed / 0 failed**, exit 0, 1978.91 s; `upstream_immutable` 7.15 s, `upstream_immutable_guardrails` 90.97 s of its 120 s deadline |
| `git status --porcelain upstream/` | empty |

The replacement changes no registered CTest entry: the new method runs inside
the existing `upstream_immutable_guardrails` entry, so the count stays 181.

Hosted `pull_request` jobs on this head (`7057150`). The test merge `9fc869a`
has parents `0e8e580` (the base) and `7057150`, and its tree `bce03e2` is
**identical** to the head tree, so these counts describe the head tree itself:

| Job | Measured in the job log |
| --- | --- |
| Standalone, Windows MSVC x64 Release | **181/181**, 0 failed, 7m42s |
| Standalone, Linux x64 Release | **181/181**, 0 failed, 4m32s |
| Standalone, Linux x64 ASan+UBSan | **181/181**, 0 failed, 11m57s; LeakSanitizer not qualified |
| CPU-only, Windows MSVC | **105 passed**, 0 failed, 5m51s |
| CUDA-ON full build (Linux, no GPU) | pass, 5m04s — compile only, no GPU execution |
| CUDA-ON inventory gate (negative controls) | pass, 7 s |
| Publication privacy (all new commits) | pass, 40 s and 30 s |
| Installed privacy hooks (Windows) | pass, 2m47s on `pull_request`; the push-triggered sibling skipped by its workflow's own path filter |

The two skips are the same pre-existing host-gated cases as on the earlier
head. The local gate is a serial CPU run on this host; it is not a GPU, macOS
or codec result.

This remains test-only: no C/C++, workflow, CMake, corpus or frozen `upstream/`
change.

Next action: independent exact-head review of `7057150` together with #517 and
#513. No merge, Ready transition or release from this lane.
