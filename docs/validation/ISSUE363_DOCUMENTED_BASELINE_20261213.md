# Issue #363 — the documented baseline and the verifier docstring

Date: 2026-12-13
Lane: Windows x86_64 CPU/Python (scheduled lane run)
Scope: `S4` residual finding 2 of the #513 review — the two copies of the
baseline commit identity, `FROZEN_UPSTREAM_BASELINE` in
`ci/test_upstream_immutable.py` and the commit `ci/check_upstream_immutable.py`
names in its docstring.

## What was wrong

The verifier's docstring states the original SDK commit:

> The tree pin is the root tree of original SDK commit
> `11574d0295771edccadd17af14af74a539f924c7`.

The test restates that commit as a literal. Nothing compared the two copies, so
each one could be rotated alone:

- rotate the docstring (the verifier now names the new SDK commit) and the
  documents are still checked against the old commit, because the constant did
  not move;
- rotate the constant and the documents are checked against a commit the
  verifier no longer names.

Both states are silently green, which is exactly the class of stale claim #513
adds a control against. Measured on the reviewed head `ffa0eea`, not inferred:
with only the verifier docstring's commit token rotated, the whole
`DocumentedPinTests` class stayed **OK (3 tests)**.

## What is now true

`documented_baseline_mismatches(docstring, expected)` reports the 40-hex
tokens of the verifier docstring unless they are exactly the expected commit.
It requires exactly one token: a second commit stated in the docstring is a
disagreement too, not a preference for one of them. A missing docstring reports
`no documented commit` instead of passing.

`DocumentedPinTests` gains two methods:

- `test_documented_baseline_matches_the_verifier_commit` applies it to the real
  `checker.__doc__`, so the two copies must agree;
- `test_a_rotation_of_either_copy_is_reported` exercises the report itself on a
  rotated docstring, an unexpected expected value, a two-token docstring and a
  missing docstring, so the control cannot pass by ignoring its input.

Nothing else moves: `DOCUMENTED_PINS`, the carrier scan, the receipt
classification and `FROZEN_UPSTREAM_TREE` (imported from the verifier, never
copied) are unchanged, and the two registered CTest entries stay as they are.

## Controls

| Mutation (disposable working copy, restored afterwards) | Before the fix | After |
| --- | --- | --- |
| commit token rotated in the verifier docstring only | `DocumentedPinTests` 3 tests, **OK** | **FAILED (failures=2)** |
| `FROZEN_UPSTREAM_BASELINE` rotated only | carrier tests red, but no test read the docstring copy | **FAILED (failures=4)** |
| documents rotated (existing control, unchanged) | RED | RED |

## Actually run on this head

| Run | Result |
| --- | --- |
| `DocumentedPinTests`, normal Python 3.12.10 | 5 tests, OK (0.579 s) |
| `DocumentedPinTests`, `-B -O` | 5 tests, OK (0.658 s) |
| full `ci/test_upstream_immutable.py`, normal | **32 tests, 2 host-gated skips, OK** (88.45 s) |
| full module, `-B -O` | 32 tests, 2 skips, OK (103.27 s) |
| CTest `upstream_immutable` (strict standalone build dir, Release) | PASS, 8.03 s |
| CTest `upstream_immutable_guardrails` (same tree) | PASS, 92.52 s, 2 entries 2/2 |
| `git status --porcelain upstream/` | empty |

The two skips are the pre-existing host-gated cases (POSIX mode bits and the
case-variant filesystem), unchanged by this correction. The registered CTest
count stays as it was; the module's own test count grows from 30 to 32.

## Limits

- **`-OO` fails closed.** Stripping docstrings removes the identity this
  control reads, so `DocumentedPinTests` reports a disagreement instead of
  passing. That is deliberate: a control that cannot read the copy must not
  report agreement. `-O` is the optimized mode the lanes run, and it passes.
- The control proves the documents agree with the verifier, not that the commit's
  root tree is the pinned tree. That step still needs the original SDK
  repository (`upstream/` has no `.git` here) and remains **NOT_RUN**.
- The four code carriers of the pin (`tools/format_corpus_export.cpp`,
  `tools/format_corpus_probe.cpp`, `tools/reference_corpus_export.cpp`,
  `benchmarks/benchmark_codec.cpp`) and residual findings 1, 3 and 4 are not
  touched here.
- This is a test-only change: no codec, pixel, GoPro/VC-5, conformance, GPU,
  macOS, workflow, CMake, corpus or `upstream/` claim.

## Next action

Independent exact-head review of this stacked branch together with #513's hosted
receipts; the #513 author decides fold-or-follow-up. No merge, Ready transition
or release from this lane.
