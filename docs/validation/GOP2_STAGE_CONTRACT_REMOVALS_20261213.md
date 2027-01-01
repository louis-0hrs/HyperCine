# Original-stage contract validator: one registered removal per validation refusal

Test-integrity record for `tools/gop2_stage_contract.py` and its module
`tests/test_gop2_stage_contract.py`. Windows x86_64 CPU/Python lane,
scheduled `wochentags` run, 2026-12-13. This is not codec, decoder, pixel,
GoPro, VC-5 or conformance evidence.

## Measured gap, not inferred from the test list

The validator carries **45** literal `raise ValueError(...)` refusal sites.
Measurement method: for one site at a time the whole `raise` statement was
replaced with `pass` in memory, the tool was re-executed, and the complete
17-test module was run against it (45 mutated runs; one unmutated run of that
module measured 0.40 s). **31 of the 45 deletions left the module green.**
The existing controls asserted only that *some* `ValueError` appeared, so a
check could be removed as long as a later check still refused the same input
for a different reason.

The 31 unobserved sites split into two families that must not be conflated:

| Family | Sites | Unobserved before this record |
| --- | --- | --- |
| `validate_observations`, `validate_comparison`, `validate_binding` | 25 | **11** |
| `seal`, `verify` and the SHA-sidecar helpers | 20 | **20** |

The 14 validation sites that were observed were already reached by the
existing tests; they are registered here too, because the registry must fail
when a *new* refusal is added and not only when a known list shrinks.

The 11 unobserved validation refusals:

1. `unknown original stage observer`
2. `unsupported geometry`
3. `stage numeric identity type invalid`
4. `signed-plane identity invalid`
5. `signed-plane geometry invalid`
6. `pre-inverse band identity invalid`
7. `unknown stage candidate`
8. `comparison identity types invalid`
9. `new-stage totals invalid`
10. `stage report/index totals differ`
11. `comparison references unknown stage`

## What was added

Only `tests/test_gop2_stage_contract.py` changed (17 → 30 tests, one
registered CTest, no CMake edit).

- `StageContractRefusalTests`: one control per unobserved refusal above, each
  asserting the **exact message**, so a different refusal no longer satisfies
  the control. Every control keeps its input otherwise valid, so the named
  rule is the rule that must fire; `signed-plane geometry` deliberately keeps
  `pitch == width * 2` so the dimensions rule does not fire first.
- `StageContractRemovalTests.REMOVALS`: one registered removal per refusal in
  the three validators, mapped to the control that must notice it.
- `test_every_validator_refusal_is_registered`: parses the three functions,
  requires the discovered literal refusals to equal the registry, and rejects a
  refusal whose `raise` statement is not a single literal line, so a new check
  cannot be added unobserved and a check cannot hide by spanning lines.
- `test_every_registered_removal_is_caught`: for each registered site, removes
  exactly that one statement in memory, executes the mutated tool, and runs
  **the named control only**, requiring exactly one test to run and at least
  one failure. The unmutated module and the restored module must both be
  green.

## Measured results on this host

Windows 11 Pro `10.0.26100`, x86_64, 16 logical CPUs, CPython 3.12.10,
MSVC 19.44, CMake 3.31.12, Ninja, Release, `HYPERCINE_BUILD_UPSTREAM=OFF`,
standalone ON, CUDA/Metal/Vulkan OFF, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`.

- `python -B -m unittest tests.test_gop2_stage_contract`: **30 tests OK**,
  2.9 s (normal) and 2.4 s (`-B -O`). The unmutated baseline before this
  change was 17 tests in 0.40 s.
- Registry negative controls, each run then restored from the original bytes:
  a new unlisted validation refusal turns the registry test RED; a refusal
  split across two lines turns it RED; restoring the tool returns the module
  green. Each of the 25 removals turns its **named** control RED.
- Frozen `upstream/` is unchanged; no private corpus, SDK, GPU, decoder or
  external tool was executed.

## Limits, plainly

- The `seal`/`verify`/sidecar family (**20** sites, **20** measured
  unobservable) is **not** covered by this record. It stays an explicit open
  gap; the registry is scoped to the three validators and does not claim that
  family.
- A removal that a control notices proves that one refusal is *observed*. It
  does not prove that the accepted structure is correct, that the gate's
  reference result is `PASS`, or that any stage artifact is equal.
- The controls use the same frozen index fixtures the module already relies
  on. They add no private corpus access and no original-SDK execution.
- The mutants are executed in process against the tool's own functions; they
  do not cover the CLI argument path or the on-disk sealing transaction.

## Independent integration correction

The submitted review on #522 identified two defects in the original harness:
dictionary insertion could hide a repeated refusal message, and the removal
runner added unexpected errors to assertion failures. The original green runs
above do not resolve those defects.

The corrected AST discovery rejects a duplicate message before insertion. A
mapped removal must run exactly one test and produce an assertion made by that
control, with zero errors, skips, expected failures or unexpected successes.
The control classes use a dedicated assertion type, so an arbitrary assertion
raised by the tool is an error rather than mutation evidence. Baseline and
restored controls must both remain green and nonempty.

One control needed a causal boundary observation: removing the unknown-stage
refusal immediately dereferences the missing stage. The test observes that
specific next statement in the validator, bound to its code object, the input
comparison and the missing stage, and raises the named control assertion.
An unrelated `TypeError`, even with the same exception text, remains an error.
This establishes a missing refusal at that boundary, not accepted input.

Permanent negative controls reject a repeated message, an unrelated runtime
error, a same-text unrelated `TypeError`, a tool-side assertion, an empty run
and a skipped mapped test. No production-validator code or deadline changes.

Measured on Linux x86_64, CPython 3.12.16: the corrected module passes **33/33**
in normal and optimized Python (1.58 s and 1.08 s). All **25** named removals
run exactly one mapped test and produce assertion evidence: 65 assertion
failures across their subcases, **0 errors and 0 skips**. Full combined CTest
and hosted evidence belong to the integrating commit and are separate gates.
