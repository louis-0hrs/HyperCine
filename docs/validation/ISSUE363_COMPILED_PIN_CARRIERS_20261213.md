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
- `test_a_rotated_verifier_baseline_reports_every_carrier` applies a rotated
  baseline and requires **every** carrier to be reported — the exact threat:
  the verifier moves and the compiled evidence keeps emitting the old commit;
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

## Actually run on this head

| Run | Result |
| --- | --- |
| `CompiledPinTests`, normal Python 3.12.10 | 4 tests, OK (0.743 s) |
| `CompiledPinTests`, `-B -O` | 4 tests, OK (0.673 s) |
| full `ci/test_upstream_immutable.py`, normal | **36 tests, 2 host-gated skips, OK** (88.98 s) |
| full module, `-B -O` | 36 tests, 2 skips, OK (88.22 s) |
| strict standalone gate `ci/run_standalone.py` on this head | pending — recorded in the follow-up commit |

The two skips are the pre-existing host-gated cases (POSIX mode bits and the
case-variant filesystem), unchanged by this control. The registered CTest
count does not change: the new methods run inside the existing
`upstream_immutable_guardrails` entry.

## Limits

- The control proves the compiled carriers state the same commit as the
  verifier. It does not prove that commit's root tree is the pinned tree;
  that still needs the original SDK repository and remains **NOT_RUN**.
- The eleven Python carriers are measured but not covered here.
- Residual findings 3 and 4 of the `S4` review are untouched.
- No hosted CI, native GPU, macOS, codec, pixel, GoPro/SMPTE VC-5 or
  conformance result is claimed by this receipt.

## Next action

Strict serial standalone gate on this head, then independent exact-head review
of this stacked Draft together with #517 and #513. No merge, Ready transition
or release from this lane.
