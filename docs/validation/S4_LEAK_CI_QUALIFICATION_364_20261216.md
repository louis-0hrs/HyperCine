# Leak/CI control qualification — S4 receipt (#364)

Status: **evidence and documentation only.** This is S4 of the 2026-12-16
follow-up plan for [#364](https://github.com/louis-0hrs/HyperCine/issues/364).
It adds this one receipt and changes no code, workflow, pin, permission, test,
CMake, corpus or frozen `upstream/` file. No merge, Ready transition or
release is claimed. S1–S3, S5 and S6 remain outside this slice.

## Identities

- Plan base and tested source: `origin/main`
  `a3f633f6c9588fce88ac4e179a1285ce2b572334`, tree
  `ad460d294f4cb809acb056e7f7aaafd070fe1830`.
- Branch: `docs/issue364-leak-ci-qualification-20261216`, created from that
  commit in an isolated worktree. The branch adds only this receipt.
- Hosted run [49740746477](https://github.com/louis-0hrs/HyperCine/actions/runs/49740746477):
  `Standalone CFHD CI`, event `push`, head SHA
  `a3f633f6c9588fce88ac4e179a1285ce2b572334`, created
  `2026-12-16T07:06:47Z`, conclusion `success`.
- Hosted job [153228573001](https://github.com/louis-0hrs/HyperCine/actions/runs/49740746477/job/153228573001):
  `Standalone full decode (Linux x64 ASan UBSan)`, started
  `2026-12-16T07:06:50Z`, completed `2026-12-16T07:17:16Z`, conclusion
  `success`.
- Unchanged blobs at `a3f633f`: `.github/workflows/ci-standalone.yml`
  `fb584585c6fe04bb8ed0fd52d9df0359c74c1379`, `ci/action_pins.json`
  `059fce926f3b201a513dbebeae889f870fcaee30`, `ci/leak_scope.py`
  `2eb1cc1d2cec50cb9e6691279fda74a536c2b1a2`, `ci/check_leak_runtime.py`
  `0a7c01b9b2d0b53df306e8e8e613520e30d49c6d`, `ci/workflow_hardening.py`
  `4adaf23732f012c4c05247cf61ed12a8b08d7eca`.

## What is qualified

#485 integrated the leak-scope controls into the standalone workflow: pinned
`uses`, `permissions: contents: read`, job `timeout-minutes`, the platform-
scoped `ASAN_OPTIONS`, and the stdlib verifiers `ci/leak_scope.py`,
`ci/check_leak_runtime.py`, `ci/test_ci_performance.py`,
`ci/test_workflow_event_matrix.py`, `ci/test_workflow_hardening.py`,
`ci/test_runner_capability.py` and `ci/action_pins.json`. The earlier
`docs/validation/LINUX_LEAK_SCOPE_20261209.md` remained a historical receipt.
This slice binds that already-landed state to an exact hosted run and to local
Windows checks; it does not edit the workflow, pins, budgets, branch rules or
required checks.

## Hosted evidence (read from the job log)

All quotes below are from job `153228573001`'s own log, not from check names.
Every logged `checkout_sha` is the source SHA above.

- Step 4, `Test CI performance helpers`:
  `2026-12-16T07:07:02.7944989Z Ran 41 tests in 0.087s`, followed by `OK`.
- Step 12, `Full CTest, architecture and external decode gate`: runs
  `python ci/check_leak_runtime.py` under `EXPECTED_SYSTEM=Linux`,
  `ASAN_OPTIONS=detect_leaks=1:halt_on_error=1`, and logs
  `2026-12-16T07:09:01.0398776Z {"asan_options": "detect_leaks=1:halt_on_error=1",
  "clean_exit_code": 0, "leak_bytes": 37,
  "leak_diagnostic_observed": true, "leak_exit_code": 1, "status": "PASS"}`.
- Step 12 CTest summary:
  `2026-12-16T07:17:11.1140069Z 100% tests passed, 0 tests failed out of 190`.
- Step 12 status JSON:
  `{"status": "PASS", "registered_tests": 190, "passed_tests": 190,
  "ctest_parallel_jobs": 2, "system": "Linux", "architecture": "x86_64",
  "scalar_original_stage_replay": "NOT_RUN", ...}`.
- Step 12 timing measurement at the same SHA: `failed_count: 0`,
  `skipped_count: 0`, `test_count: 190`, `ctest_parallel_jobs: "2"`,
  `command_exit_code: 0`, `measurement_exit_code: 0`.

The hosted runner reported Linux x86_64 with CPython 3.12.16. These are hosted
results at the exact SHA above; they are not a claim about another compiler,
platform or native GPU.

## Local measurements

Windows 11 x86_64 (build 10.0.26100), CPython 3.12.10, clean worktree at
`a3f633f`:

| Command | Measured result |
| --- | --- |
| `python -B -m unittest ci.test_workflow_event_matrix` | `Ran 58 tests`, `OK`, exit 0 |
| `python -B -m unittest ci.test_runner_capability` | `Ran 10 tests`, `OK`, exit 0 |
| `python -B -m unittest ci.test_workflow_hardening` and `-O` | `Ran 47 tests`, `OK`, exit 0 in both |
| `python -B -m unittest ci.compute_policy.tests.test_routing_scope` and `-O` | `Ran 18 tests`, `OK`, exit 0 in both |
| `python -B -m unittest ci.test_ci_performance ci.test_check_leak_runtime` and `-O` | `Ran 52 tests`, `OK (skipped=4)`, exit 0 in both |
| `python -B ci/leak_scope.py` | `Hosted leak scope contract: PASS (...)`, exit 0 |
| `python -B ci/workflow_hardening.py` | `workflow hardening contract holds`, exit 0 |
| `python -B ci/workflow_event_matrix.py` | `OK: 7 workflows, 8 events, 66 job instances, 17 rules`, exit 0 |
| `ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 python -B ci/check_leak_runtime.py` | `FAIL (linux-runtime-required)`, exit 1 |

The four local skips are the `ci.test_check_leak_runtime.BoundedCapture`
cases (`test_captures_exit_code_and_both_streams`,
`test_launch_error_does_not_expose_the_path`,
`test_refuses_output_beyond_the_capture_bound`,
`test_timeout_is_a_fixed_refusal`), each skipped as `Linux pipe capture gate`.
They are skips, not passes. The local leak run correctly refuses on Windows;
the Linux runtime control is evidenced only by the hosted job above.

## NOT_RUN and limits

- A fresh hosted routing job on exact `a3f633f` is **NOT_RUN**: no dispatch or
  rerun. The existing run above is the hosted evidence.
- Local Linux `ci/check_leak_runtime.py` and the four Linux-only
  `BoundedCapture` arms are **NOT_RUN** on this Windows host.
- A full local C++ build/CTest is **NOT_RUN** here; no native source changed,
  and the hosted `190/190` belongs to exact `a3f633f`.
- `scalar_original_stage_replay` is **NOT_RUN** in the hosted status JSON.
- No macOS, native GPU, SDK, private corpus, pixel-correctness, GoPro, SMPTE
  VC-5 or conformance result is claimed.
- W1 (artifact upload for the leak-control receipt) and W2 (pins/permissions/
  routing changes) are separate proposals, not part of this slice. No branch
  rule, required check, runner, budget or workflow was modified.
