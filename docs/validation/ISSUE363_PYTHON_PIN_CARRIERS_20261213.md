# Issue #363 — the Python carriers of the reference commit

Date: 2026-12-13
Lane: Windows x86_64 CPU/Python (scheduled lane run)
Scope: the follow-up #519 named — the tracked Python sources that assert or
emit the reference commit, which neither the documented-markdown nor the
compiled-carrier control can see.
Stacked on #519 (`18be926`), base #519's branch; #519, #517 and #513 are not
edited.

## What was wrong

`DOCUMENTED_PINS` reads tracked markdown and `COMPILED_PIN_CARRIERS` reads
tracked C/C++ sources. Measured with `git ls-files '*.py'` and a 40-hex scan
over the current tree, not inferred from #519's list, **eleven** tracked Python
sources state a reference pin: nine hold the identity in code, and the two
verifier copies are `ci/check_upstream_immutable.py` (pin in the docstring,
tree in `FROZEN_UPSTREAM_TREE`) and `ci/test_upstream_immutable.py` (the
constant). Rotating the verifier pin left the nine asserting or emitting the
old commit, and nothing went red.

#519 deferred this to its own review because classifying which sources assert
the pin and which emit it into evidence is a judgement call. The control does
not need that classification: an assertion that accepts a stale commit and a
generated record that states one are both wrong, so every one of them must
state the current pins.

## What is now true

`PYTHON_PIN_CARRIERS` names the nine code carriers with the pins each states.
`tools/prepare_gop2_stage_sdk.py` states both the commit and the tree; the
other eight state the commit. `PYTHON_PIN_SOURCES` names the two verifier
copies, which define and compare the pins rather than restating them: the
docstring copy is held to `FROZEN_UPSTREAM_BASELINE` by `DocumentedPinTests`
(#517) and the tree constant is what `verify_upstream` enforces.

`quoted_reference_pins(text)` returns the reference pins a source states, so
`PythonPinTests` requires each carrier to state **exactly** the pins it is
classified with — a carrier that starts quoting a pin nobody classified fails
as well as one that drops it.

`unregistered_python_carriers(root)` lists any tracked `.py` source that quotes
either reference pin without being registered or named as a source, so a tenth
cannot be added silently. The candidate commit `7ed4a82e` in
`tools/gop2_reference_inventory.py` is not a reference pin and is not reported.

`PythonPinTests` adds three methods: exact pin equality per carrier, a rotation
of each carrier's own literal is reported, and a newly tracked carrier must be
registered. `DOCUMENTED_PINS`, `COMPILED_PIN_CARRIERS`, the receipt
classification, `FROZEN_UPSTREAM_TREE`, `FROZEN_UPSTREAM_BASELINE`, the
`DocumentedPinTests` and `CompiledPinTests` methods and both registered CTest
entries are unchanged. This is test-only: no C/C++ behaviour change, no
generated evidence rewritten, no workflow, CMake registration, corpus or frozen
`upstream/` edit.

## Controls

Every mutation row ran in this disposable detached worktree; the main checkout
and the `build-363s5` gate run in it were not modified.

| Mutation | Result |
| --- | --- |
| none | **OK (3 tests)** |
| commit literal rotated in `tools/sdk_gap_corpus.py` | **FAILED (failures=1)** |
| tree literal rotated in `tools/prepare_gop2_stage_sdk.py` | **FAILED (failures=1)** |
| tree pin added unclassified to `tools/sdk_gap_corpus.py` | **FAILED (failures=1)** |
| tracked `tools/probe_unregistered_363.py` quoting the commit, staged | **FAILED (failures=1)**; removed → **OK** |
| same probe quoting only the candidate commit `7ed4a82e` | **OK** — no false positive |

## Actually run on this tree

| Run | Result |
| --- | --- |
| `PythonPinTests`, Python 3.12.10 | 3 tests, OK (0.725 s) |
| `PythonPinTests`, `-B -O` | 3 tests, OK (0.670 s) |
| full `ci/test_upstream_immutable.py`, normal | **39 tests, 2 host-gated skips, OK** (87.45 s) |
| full module, `-B -O` | 39 tests, 2 skips, OK (93.04 s) |
| CTest `upstream_immutable` + `upstream_immutable_guardrails`, Ninja Release | **2/2 PASSED** (95.04 s) |

The two skips are the pre-existing host-gated cases (POSIX mode bits and the
case-variant filesystem), unchanged by this control. The registered CTest count
does not change: the new methods run inside the existing
`upstream_immutable_guardrails` entry, which stayed at 92.5 s of its 120 s
deadline on the recorded head before this addition. `git status --porcelain
upstream/` is empty.

## Limits

- The control proves the Python carriers state the same commit as the verifier.
  It does not prove that commit's root tree is the pinned tree; that still needs
  the original SDK repository and remains **NOT_RUN**.
- `unregistered_python_carriers` classifies by the two reference pins only; a
  source that quotes a different commit is not a reference carrier.
- No hosted CI, native GPU, macOS, codec, pixel, GoPro/SMPTE VC-5 or
  conformance result is claimed by this receipt.

## Next action

Independent exact-head review of this stacked Draft together with #519 and #517.
No merge, Ready transition or release from this lane.
