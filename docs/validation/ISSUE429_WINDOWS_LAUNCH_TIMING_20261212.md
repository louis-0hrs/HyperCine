# Issue 429: bounded Windows launch timing for the scalar control and the descendant witnesses

**MEASUREMENT / CONTROL EVIDENCE** — production deadlines, output caps,
cleanup semantics, failure classifications and `tools/compat_process.py` are
unchanged. This receipt quantifies the margin of the existing five-second
positive budgets on one Windows host and records one controlled local
reproduction of the `tool timeout` error class. It is not a production
containment defect, not a hosted CI result and not a scheduling fix.

## Exact identities

| Item | Value |
| --- | --- |
| Source base | `6a3924844fa2455bc271f6e6ddffca64faf7b366` (`main`) |
| `tests/test_compat_qualification.py` | blob `b27b48dc4f3bf44ffd9bad77b0d085b49b42682e`, SHA-256 `28ada70b7fd9fdb6bcd1f4de0089746ee8616194d7ad6a9877b491c6d040fec9` |
| `tools/compat_process.py` | blob `49a2412108f035b17e31ca0106eda6859f752f50`, SHA-256 `df31b269a9a869346ae8a3c46f939497ab691f84104302a15e3111245990279c` |

Both files are byte-identical to `main`; frozen `upstream/` is
`837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`. The probe that drove the runs is
**not part of this repository**: it only imports the two files above and
starts independent CPU-load processes.

Host: Windows 11 Pro `10.0.26100`, x86_64, AMD EPYC 7601 machine with 16
logical CPUs, Python 3.12.10 in normal and `-O` mode, CMake/CTest 3.31.12,
Visual Studio Build Tools `17.14.37710.0`. No GPU path, no CUDA, Vulkan or
Metal involvement.

## Protocol

- Each **scalar** attempt is the real `ProcessControls` launch, unchanged:
  `run_bounded(sys.executable, timeout=5)` once with the `str` and once with the
  `Path` form, asserting the empty result. One attempt is two launches.
- Each **descendant** attempt is the real test in a fresh interpreter:
  `python -B tests/test_compat_qualification.py <Class>.<test>`, either
  `IndependentReviewControls.test_closed_pipe_descendant_cleanup` or
  `ProcessControls.test_inherited_pipe_descendant`. Its own five-second
  `RUN_TIMEOUT`/`run_bounded` budgets are exactly the maintained ones.
- Each **witness** attempt runs the maintained `DescendantWitness.command()`
  through `run_bounded` with a 30-second probe budget instead of five, so the
  measured wall time shows how much of the five-second budget the pair of cold
  interpreters actually needs.
- Controlled load is **N independent busy Python processes** on the same 16
  logical CPUs: `N = 0` (nominal), `48` (3x oversubscription) and `128` (8x
  oversubscription). Each batch starts after the load is running and measures
  only the controls above; production code is never imported by a load process.

## Results — scalar launch, `run_bounded(sys.executable, timeout=5)`

One attempt is two launches. Times are the measured wall time of one launch.

| Python | Load workers | Launches | PASS | min | median | p95 | max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| normal | 0 | 80 | 80 | 222.2 ms | 270.5 ms | 312.9 ms | 323.4 ms |
| normal | 48 | 80 | 80 | 485.6 ms | 788.9 ms | 1046.7 ms | 1189.4 ms |
| normal | 128 | 60 | 60 | 1280.4 ms | 1886.3 ms | 2397.7 ms | 2652.0 ms |
| `-O` | 0 | 80 | 80 | 225.2 ms | 284.6 ms | 335.0 ms | 352.5 ms |
| `-O` | 128 | 60 | 60 | 1338.3 ms | 1820.5 ms | 2105.9 ms | 2211.3 ms |

No attempt reached the five-second deadline. At nominal load the deadline is
**18.5x** the median and **15.5x** the slowest observed launch; even at 8x CPU
oversubscription the slowest launch used **53%** of it.

## Results — the two positive descendant tests

Load workers apply to the whole test process. Times are the wall time of one
fresh test process, including its interpreter start and teardown.

| Test | Python | Load workers | Attempts | PASS | `tool timeout` | median | max |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `test_closed_pipe_descendant_cleanup` | normal | 0 | 12 | 12 | 0 | 2064.2 ms | 2164.7 ms |
| `test_closed_pipe_descendant_cleanup` | normal | 48 | 12 | 12 | 0 | 5654.4 ms | 7142.1 ms |
| `test_closed_pipe_descendant_cleanup` | normal | 128 | 8 | 6 | **2** | 17698.8 ms | 23842.1 ms |
| `test_closed_pipe_descendant_cleanup` | `-O` | 128 | 8 | 8 | 0 | 17357.5 ms | 22567.5 ms |
| `test_inherited_pipe_descendant` | normal | 0 | 12 | 12 | 0 | 5877.0 ms | 6051.8 ms |
| `test_inherited_pipe_descendant` | normal | 48 | 12 | 12 | 0 | 6652.9 ms | 7530.9 ms |

`test_inherited_pipe_descendant` legitimately runs into its own five-second
deadline: that negative path costs 5.80 s at nominal load. It is included only
as a positive containment control, and its 12 attempts at 48 workers stayed
green.

The one `-O` closed-pipe batch at the same 128-worker load stayed green
(8/8), so the failure signature follows the load and the observed interpreter
start times, not the Python mode.

## The preserved first-failure records

Two of the eight closed-pipe attempts at 128 load workers failed, attempts
**3** and **6** of that batch, both with the maintained classification and
message:

```
compat_process.ToolFailure: tool timeout   (tools/compat_process.py, _run_windows)
Ran 1 test in 12.539s — FAILED (errors=1)   (attempt 6)
Ran 1 test in 15.815s — FAILED (errors=1)   (attempt 3)
```

They are recorded as observed, not retried away. The failing stage is the
**bounded run itself**: no `descendant readiness missing` and no cleanup or
socket assertion failed, and no production deadline, output cap or
classification was altered to obtain this result.

## Controlled budget measurement — how the five seconds are spent

The maintained witness command starts **two** cold Python interpreters (the
parent wrapper and the descendant) plus one loopback handshake. Measured
through the maintained `run_bounded` with a 30-second probe budget:

| Load workers | Attempts | Returned `ready` | min | median | max |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | 6 | 6 | 549.5 ms | 591.5 ms | 663.2 ms |
| 128 | 6 | 6 | 3165.0 ms | 3810.0 ms | **5128.0 ms** |

At nominal load the witness needs **0.59 s**, i.e. 8.4x margin under the
maintained five-second budget. At 8x oversubscription one of six otherwise
successful runs needed **5.13 s** — the same pair of cold interpreter starts
alone exceeds the five-second budget, which is exactly the stage that the two
preserved failures report. This is a measurement of the positive harness
budget, not a production containment result.

## Classification against the two open observations

- The original #425 failure — `ProcessControls.test_scalar_executable_and_pathlike`,
  `str` form, `timeout=5` — is **NOT_REPRODUCED** here: **360 launches**
  (80/80, 80/80, 60/60, 80/80, 60/60) all returned the empty result, with the
  slowest at 2.65 s under 8x oversubscription. No retry-to-green was used;
  every launch counted.
- The positive descendant-cleanup failure class seen in #426
  (`IndependentReviewControls.test_closed_pipe_descendant_cleanup`,
  `ToolFailure: tool timeout`) is **REPRODUCED locally under controlled CPU
  starvation**: 2 of 8 attempts at 8x oversubscription, with the failing stage
  and message recorded above. At nominal load and at 3x oversubscription all
  24 attempts stayed green.

## Build and suite evidence on this tree

- Fresh SDK-free strict configure of this tree: exit 0 (69.0 s + 2.0 s
  generation), `Visual Studio 17 2022`, `x64`, `HYPERCINE_BUILD_UPSTREAM=OFF`,
  `HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_TESTS=ON`,
  `HYPERCINE_BUILD_BENCHMARKS=OFF`, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`,
  CUDA/Vulkan/Metal off.
- Release build: exit 0.
- Full **serial** `ctest -C Release --output-on-failure -j1`: **181/181 PASS,
  0 failed, 0 CTest skips**, 2052.97 s. Serial is used deliberately: the
  documented `compat_qualification_matrix` parallel flake makes a parallel run
  unsuitable as a gate record, and a serial run is also the closest local
  analogue of an unloaded runner.

## What this does and does not establish

- Established here: on this host, at nominal load the five-second positive
  budgets hold with a measured 8.4x to 18.5x margin; under synthetic CPU
  starvation the same budgets are consumed by cold interpreter startup, and the
  maintained `tool timeout` classification fires without any production code
  change.
- The **original #425 first failure remains preserved**; this is a local
  controlled reproduction of the same error class, not that failure and not a
  claim about which runner condition produced it.
- One Windows host, one VM, synthetic pure-Python load. Not a hosted runner
  profile, no claim about Linux/macOS behaviour in this run, no claim that
  `-j48` scheduling is the same mechanism as 128 busy processes.
- No hosted workflow was dispatched or re-run; no CI, billing or status-check
  evidence is claimed. The ordinary PR checks for this receipt are reported on
  the pull request, nowhere else.
- The 128-worker point is a stress condition (8x oversubscription), not a
  normal operating point; no new budget, deadline or exclusion is proposed by
  this measurement.
- No cleanup-omission mutation, sanitizer, native GPU, codec, VC-5, GoPro,
  pixel or conformance result is claimed here.

## Next action

The owner decides whether the positive descendant-test budgets should be made
robust against scheduler starvation; Draft [#449](https://github.com/louis-0hrs/HyperCine/pull/449)
already proposes anchoring the witness windows at the launch, and this receipt
supplies the load margins that decision needs. Production `run_bounded`
deadlines, output caps, cleanup semantics and negative controls stay untouched
by this receipt, which is a measurement document only.
