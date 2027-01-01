# Stage contract: one registered removal per seal/verify refusal

Test-integrity record for `tools/gop2_stage_contract.py`, its existing module
`tests/test_gop2_stage_contract.py` and the new module
`tests/test_gop2_stage_seal.py`. Windows x86_64 CPU/Python lane, scheduled
`wochentags` run, 2026-12-13. This is not codec, decoder, pixel, GoPro, VC-5 or
conformance evidence, and it makes no release or merge claim.

## Measured gap, not inferred

The tool carries **45** literal `ValueError` refusal sites. The validation
registry in [#522](https://github.com/louis-0hrs/HyperCine/pull/522) covers the
**25** sites inside `validate_observations`, `validate_comparison` and
`validate_binding`. The remaining **20** live in `sha_sidecar`,
`check_sha_sidecar`, `seal`, `verify` and `main`, and the existing 17-test
module never calls `seal` or `verify`.

Measurement method: for one site at a time the single literal `raise` statement
was replaced with `pass` in memory and the **whole** existing
`tests.test_gop2_stage_contract` module was run against the mutated tool.
Result: **20 of 20 removals left that module green**, so a missing seal/verify
check could not be noticed by it at all. #522's receipt says the same family
stays an open gap; this record re-measures it instead of leaning on that
statement.

## Why these refusals are reachable without the private corpus

`gop2_reference_inventory.verify()` opens a *reference directory's own*
`manifest.json`, its artifact sidecars and their digests. It reads neither
`HYPERCINE_GOLDEN_DIR` nor any original SDK byte. A synthetic phase-B tree is
therefore sufficient:

- an empty qualified `reference/manifest.json` plus its `sha256` sidecar and an
  arbitrary `original_sdk.cfhd`;
- `stage_observations.json` from the committed, public 1920x1080 phase-B index,
  with **51** band and **6** plane artifacts written at exactly their declared
  `pitch * height`;
- **90** comparison artifacts, each byte-identical to its reference stage so the
  recorded `equal` claim is true, and a comparison report with the declared
  `84/6/51` totals;
- an observer JSON with version 2, the pinned SDK revision and one measured
  compiled-source digest, plus the toolchain paths `seal` hashes.

The round trip is measured: `seal` writes the **57** original-stage entries and
the **90** comparison entries, and `verify` returns `PASS` with
`OWNER_REVIEW_REQUIRED`. No corpus, SDK, GPU or external decoder is opened.

## What was added

- `tests/test_gop2_stage_seal.py`: one exact-message control per remaining
  refusal, a removal registry, and the synthetic fixture above.
- One additive `add_test` line in root `CMakeLists.txt`
  (`gop2_stage_seal_contract`) and one name in `ci/run_standalone.py::REQUIRED`,
  so the module cannot silently disappear from the gate.

The 20 controls, each asserting the **exact** message:

| Function | Refusal | Input that must fire it |
| --- | --- | --- |
| `seal` | original Phase-A reference unqualified | reference manifest status not `AVAILABLE` |
| `seal` | cross-geometry comparison | comparison geometry differs from observations |
| `seal` | private SDK provenance invalid | observer marks tracked upstream modified |
| `seal` | compiled private SDK source changed | one measured source byte appended |
| `seal` | original stage length invalid | one stage artifact extended by one byte |
| `seal` | comparison claims do not match file hashes/lengths | one recorded `equal` flipped |
| `seal` | comparison mismatch total invalid | recorded mismatch total 1 with equal bytes |
| `main` | sealing provenance required | `seal` invoked without sealing provenance |
| `check_sha_sidecar` | SHA sidecar differs | observations sidecar rewritten |
| `verify` | Phase-A reference untrustworthy | reference status not `AVAILABLE` |
| `verify` | unknown Phase-B index | index schema changed |
| `verify` | Phase-B input/observation identity differs | observations file reformatted, parse-equal |
| `verify` | Phase-B index matrix incomplete | one stage and one comparison entry dropped |
| `verify` | Phase-B original index matrix incomplete or duplicated | one identifier counted twice |
| `verify` | original stage bytes changed | one sealed stage artifact extended |
| `verify` | original stage sidecar changed | one sealed stage sidecar relabelled |
| `verify` | candidate/new-reference bytes changed | one sealed candidate artifact extended |
| `verify` | comparison sidecar changed | one sealed comparison sidecar relabelled |
| `verify` | verified mismatch total invalid | both totals changed to 1, bytes still equal |
| `verify` | stage gate claims inconsistent | recorded `reference_result` changed |

`test_every_registered_removal_is_caught` removes exactly one registered site
in memory, executes the mutated tool and requires its **named** control to stop
passing. `test_every_registered_control_passes` requires all 20 controls to
pass on the unmutated tool, `test_registry_matches_the_tool` requires the
discovered literal refusals in `sha_sidecar`/`check_sha_sidecar`/`seal`/
`verify`/`main` to equal the registry, `test_new_refusal_is_unregistered`
requires an added refusal to change the discovered set, and
`test_multiline_refusal_is_rejected` requires a refusal split over two lines to
be rejected instead of hidden.

## What each removal does to its named control

All 20 removals make their exact-message control stop passing; **none is
unobserved**. The effect splits into two measured kinds:

- **14 silent acceptances**: with the rule removed the tool accepts the input
  and raises no `ValueError` at all.
- **5 known follow-on refusals**: the input reaches another named rule, so its
  exact-message assertion fails. These are observations of a changed refusal,
  **not** of accepted input.
- **1 provenance sentinel**: removing `sealing provenance required` reaches the
  sentinel described below, not another `ValueError` refusal.

| Removed refusal | Observed follow-on refusal |
| --- | --- |
| `original stage length invalid` | `comparison claims do not match file hashes/lengths` |
| `Phase-A reference untrustworthy` | `Phase-B input/observation identity differs` |
| `Phase-B index matrix incomplete` | `Phase-B original index matrix incomplete or duplicated` |
| `original stage bytes changed` | `candidate/new-reference bytes changed` |
| `candidate/new-reference bytes changed` | `verified mismatch total invalid` |

The `main` gate is observed through a sentinel, because that refusal's message
never reaches the caller: `main` prints one generic line for every failure. The
control patches `seal` with a sentinel exception that `main`'s `except` clause
does not catch, so a run that continues past the provenance check fails the
control. Removing the provenance check therefore turns that control RED.

## Measured results on this host

Windows 11 Pro `10.0.26100`, x86_64, 16 logical CPUs, CPython 3.12.10,
CMake 3.31.12, Ninja 1.13.2, MSVC 19.44, FFmpeg 9.0.2.

- `python -B -m unittest tests.test_gop2_stage_seal`: **6 tests OK**, 227.1 s.
- `python -B -O -m unittest tests.test_gop2_stage_seal`: **6 tests OK**, 224.0 s.
- `ctest --test-dir build-364seal -R gop2_stage_seal_contract`: registered as
  test **107**, **1/1 Passed**, 221.72 s.
- Existing `tests.test_gop2_stage_contract` with each of the 20 removals:
  **20/20 green**, i.e. none was observed before this change.
- All 20 registered removals: **20/20 make their named control fail**, of which
  **14 raise no `ValueError` at all**.
- Full strict SDK-free standalone gate (`ci/run_standalone.py`, external decode
  required, one CTest job): **182 registered, 182 passed, 0 failed**, 2342.18 s,
  exit 0. `scalar_original_stage_replay` `NOT_RUN`; native GPU, private corpus
  and external decoder qualification are separate and not claimed.
- `git diff origin/main..HEAD -- upstream/` is empty.

## Limits, plainly

- A caught removal proves that one refusal is *observed*. It does not prove the
  accepted stage structure is correct, that any stage artifact is equal, or that
  the reference result is anything but a synthetic control `PASS`.
- The synthetic tree exercises the tool's own functions and file transaction.
  It says nothing about original SDK bytes, the private corpus, decoded pixels,
  packet identity or any GoPro/VC-5 conformance claim.
- The two shared edits are additive: one `add_test` line and one `REQUIRED`
  name. No other lane's branch, test module, workflow, corpus, native GPU path
  or frozen `upstream/` is touched.

## Independent integration correction

The original removal loop accepted any exception as a caught rule. Its success
alone therefore could not distinguish a named regression from an accidental
crash. The corrected harness accepts only a typed refusal observation bound to
the assigned rule and the specific outcome listed above, or the provenance
control's own sentinel. Runtime errors, unrelated `ValueError`/assertion
exceptions, skipped controls and different-rule observations are rejected.
An unmutated real control is rejected as an unobserved removal. AST discovery
also rejects duplicate refusal messages before dictionary insertion.

Permanent meta-controls cover those rejection paths. The original production
tool, synthetic geometry, file transaction and 20 removal sites are unchanged.
Measured on Linux x86_64, CPython 3.12.16: **10/10** tests pass in normal and
optimized Python (13.84 s and 10.55 s), including all 20 exact-site removals,
their unmutated controls and the harness controls. Full combined CTest and
hosted results remain bound to the integrating commit, not this local receipt.
