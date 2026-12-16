<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Native qualification reconciliation — S5 receipt (#364)

Status: **evidence and documentation only.** This is S5 of the 2026-12-16
S5 follow-up plan for [#364](https://github.com/louis-0hrs/HyperCine/issues/364).
It adds this one receipt and changes no code, test, CMake, workflow, corpus,
frozen `upstream/` file or existing receipt. No merge, Ready transition or
release is claimed.

## Identities

- Tested source: `origin/main`
  `5778a97dbb4bd18b1e35cde7242a2210a20b6bbd`, tree
  `d8be04fdbe7b318da1f1816975020c08b98be541`.
- Plan basis: the S5 plan names `c3ab59cb50878fcacbcfc2ea6bdbd9797ef37078`.
  Main advanced by the docs-only #592 merge (`5778a97`), which adds only
  `docs/validation/CPU_WAVELET_EXTENTS_362_BASELINE_20261215.md`. The measured
  source and test files are otherwise identical to that plan basis.
- Branch: `docs/issue364-s5-native-qualification-20261216`, created from that
  commit in an isolated clone. The branch adds only this receipt.
- Measured native host: Windows 11 x86_64 (build 10.0.26100) with MSVC
  19.44.35207, CMake 3.31.12, Ninja 1.13.2, CPython 3.12.10 and
  FFmpeg/ffprobe 9.0.2. This is a native local host, not a hosted runner.
- Unchanged blobs at the tested head:
  - `CMakeLists.txt` `0d7165e441c994cfa17c1f67f196ec39b8585a7e`
  - `ci/run_standalone.py` `b9364af865efcf13841a5b96fc405e81a68c117d`
  - `ci/STANDALONE.md` `9d89cc133eed2dac52cdce941674ae9ea4424cdb`
  - `ci/check_upstream_immutable.py` `13e3f8ccf7224df3fdeb2c4a6ab3b20d1cff4d9c`
  - `ci/test_standalone_gate.py` `ce9982ef8aab4ab78341725da9756b15b1acfb02`
  - `.github/workflows/ci-standalone.yml`
    `fb584585c6fe04bb8ed0fd52d9df0359c74c1379`
  - `docs/validation/S4_LEAK_CI_QUALIFICATION_364_20261216.md`
    `f50b3139c11d2932ee7c3f481b01573bbe5a7675`

## Windows native strict gate (measured on exact head)

Configure, build and gate were run in an isolated clone at the tested head with
an out-of-tree build directory:

```sh
cmake -S . -B <build> -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build <build> --parallel 3
python -B ci/run_standalone.py --system Windows --machine x86_64 \
  --build-dir <build>
```

| Step | Measured result |
| --- | --- |
| Configure | exit 0; MSVC x64 Release, Ninja generator |
| Build | exit 0; `[144/144]` steps |
| Strict standalone gate | exit 0; 190 registered, 190 passed, 0 failed, 0 skipped, serial (`ctest_parallel_jobs: 1`), `Total Test time (real) = 2422.76 sec` |

The gate log ends with `100% tests passed, 0 tests failed out of 190` and the
status JSON at `<build>/standalone-gate.json` is:

```json
{"status": "PASS", "registered_tests": 190, "passed_tests": 190,
 "ctest_parallel_jobs": 1, "system": "Windows", "architecture": "x86_64",
 "scalar_original_stage_replay": "NOT_RUN",
 "windows_binaries": "NOT REQUIRED: versioned manifests/fixtures; optional NAS corpus is separate"}
```

The JUnit results report `tests="190"`, `failures="0"`, `skipped="0"`,
`time="2422"` and 190 test cases with no failure, error or skipped element.
The gate wrote `standalone-results.xml`, `registered-tests.json` and
`standalone-gate.json`; their SHA-256 values are:

- `standalone-gate.json`: `46e1933cd64a3db61a660e55801417a910b452cb806c46e71918105669b056cc`
- `standalone-results.xml`: `1eece932301bb13e9d774356737baa2c59343d5c12ee81b8a90547f3e2cd61a2`
- `registered-tests.json`: `ef2abd0444414ac2ba1aadcf4d029bc210831d774839fa897fbbaf471561f3cd`

## Local Python and frozen-tree checks

| Command | Measured result |
| --- | --- |
| `python -B -m unittest ci.test_ci_performance ci.test_check_leak_runtime` | `Ran 52 tests`, `OK (skipped=4)`, exit 0 |
| the same command with `-O` | `Ran 52 tests`, `OK (skipped=4)`, exit 0 |
| `python -B -m unittest ci.test_standalone_gate` | `Ran 49 tests`, `OK`, exit 0 |
| `python -B ci/check_upstream_immutable.py` | frozen committed tree, index and worktree `PASS (837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8)`, exit 0 |
| `git status --porcelain` and `git status --porcelain upstream/` | empty before and after the measured run |

## What ran natively, what was hosted, what remains out of scope

- **Native Windows execution:** the strict Release gate above ran locally on
  the Windows host, built with MSVC from this source tree, with external
  FFmpeg/ffprobe decoding required. The registered FFmpeg oracle tests
  `ffmpeg_oracle_process_contract` (51.98 s) and
  `ffmpeg_oracle_process_contract_optimized` (51.50 s) passed, as did
  `independent_ffmpeg_1080_contract` and its optimized variant. The
  `ffmpeg_oracle_qualification` CTest name mentioned in the plan is **not
  registered** in this 190-test SDK-free standalone inventory (the separate
  `tests/CMakeLists.txt` is not part of this standalone build); it is neither
  a skip nor a pass here, and no skip result is claimed for it.
- **Hosted CI:** no fresh hosted run was dispatched or observed at this head;
  a hosted result on exact `5778a97` is `NOT_RUN` here. The existing S4
  hosted receipt at `a3f633f` (190/190) remains bound to its own SHA and is
  not recounted as a run at this head.
- **CPU-only build:** CUDA, Metal and Vulkan were configured `OFF`
  (`HYPERCINE_ENABLE_CUDA=OFF`, `HYPERCINE_ENABLE_METAL=OFF`,
  `HYPERCINE_ENABLE_VULKAN=OFF`) and upstream was `OFF`
  (`HYPERCINE_BUILD_UPSTREAM=OFF`). All executed tests are CPU-path tests;
  no GPU device execution is claimed. There is no CUDA/Metal/Vulkan kernel
  run, no GPU fallback claim and no native GPU qualification in this receipt.

## Skip inventory

- CTest gate: 0 skipped. The JUnit results have `skipped="0"` and all 190
  registered cases passed.
- `scalar_original_stage_replay` is `NOT_RUN`: the SDK-free build does not
  register `scalar_inverse_original_six_pairs` (no original corpus root is
  configured), and the status JSON records `NOT_RUN`, not a pass.
- `ffmpeg_oracle_qualification` is not registered in this standalone build,
  so it is not counted as a skip or a pass; the registered FFmpeg oracle
  subprocess and independent decode contract tests listed above passed.
- The four `ci.test_check_leak_runtime.BoundedCapture` cases are skipped with
  reason `Linux pipe capture gate`, on Windows and under `-O`:
  `test_captures_exit_code_and_both_streams`,
  `test_launch_error_does_not_expose_the_path`,
  `test_refuses_output_beyond_the_capture_bound` and
  `test_timeout_is_a_fixed_refusal`. They are skips, not passes.

## NOT_RUN and limits

- **NOT_RUN:** native Linux x86_64 gates, native macOS arm64, native Metal,
  native Vulkan on an NVIDIA A2 or other device, ARM64/NEON direct API,
  CUDA-enabled builds and execution, Windows SDK/GoPro oracle, SMPTE VC-5
  conformance, private corpus replay and product qualification. None is
  inferred from the Windows CPU gate.
- `docs/SAFETY_ACCEPTANCE_364.md` is still absent from `main` and its owner
  branch [#453](https://github.com/louis-0hrs/HyperCine/pull/453) is open draft
  at `8e6c7e2c03576191a22358bd6eaed5bed0cad174`. This slice does not edit,
  create or claim that file; its later index row remains blocked on #453.
- The receipts for [#362](https://github.com/louis-0hrs/HyperCine/issues/362)
  (`docs/validation/CPU_WAVELET_EXTENTS_362_BASELINE_20261215.md`),
  [#367](https://github.com/louis-0hrs/HyperCine/issues/367)
  (`docs/validation/OUTPUT_OWNERSHIP_367_20261213.md` and
  `OUTPUT_OWNERSHIP_367_S4_20261216.md`) and
  [#371](https://github.com/louis-0hrs/HyperCine/issues/371)
  (`docs/validation/ENCODER_OWNERSHIP_371_20261212.json`) are only linked,
  not edited, and their historical runs are not re-counted here.
- The S4 receipt (`docs/validation/S4_LEAK_CI_QUALIFICATION_364_20261216.md`)
  stays as the separate hosted leak/CI record at its own SHA. No workflow,
  branch protection, required check, runner, permission, budget or pin was
  changed. No merge, Ready transition, release or workflow dispatch was
  performed.
