<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Native qualification — S5 receipt (#364)

Status: **evidence and documentation only.** This is S5 of the 2026-12-16
follow-up plan for [#364](https://github.com/louis-0hrs/HyperCine/issues/364)
([comment 7777436380](https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7777436380),
2026-12-16T16:11:03Z). It records native runs from two hosts at the same source
and changes no code, workflow, pin, permission, test, CMake, corpus or frozen
`upstream/` file. No merge, Ready transition, release or admission extension
is claimed.

This single file combines the two platform receipts that were opened at this
same path: the native Windows receipt (#611) and the native Linux receipt
(#610, merged to `main` as #628). Both were measured at the same source SHA
and tree; neither replaces the other's evidence. The tested source is
historical and the receipt is not re-counted at later `main` commits.

## Integration refresh — 2026-12-27

The #611 branch incorporated `main` at
`501704cfe2953b648f330ad751b3da2ca8eb5025` (tree
`0203eadb567b6fa303a0375d151f78eb3eaad1ec`). At that revision, the
receipt on `main` is still the Linux-only #628 version (blob
`2de1a2af136c1df56366348de5b281b5a9b92138`). The merged receipt adds
back the Windows evidence and keeps the Linux results. The accompanying
upstream guard test classifies this document as a historical receipt, so
its frozen-tree quote is not treated as a live policy literal.

The integration tree is not the measured source. `CMakeLists.txt`,
`ci/run_standalone.py`, and `ci/test_standalone_gate.py` have changed
since the native runs. The native Windows 190, Linux CPU 190 and Linux
Vulkan 191 counts below apply only to `5778a97` and are not current-head
qualification. Fresh local checks for the refresh are reported on #611
separately from the original runs. The S1 index is still absent at the
`main` revision above (see #453).

## Identities

- Tested source: `origin/main` read back before and after
  `5778a97dbb4bd18b1e35cde7242a2210a20b6bbd`, tree
  `d8be04fdbe7b318da1f1816975020c08b98be541`.
- Plan basis: the S5 plan names `c3ab59cb50878fcacbcfc2ea6bdbd9797ef37078`.
  Main advanced by the docs-only #592 merge (`5778a97`), which adds only
  `docs/validation/CPU_WAVELET_EXTENTS_362_BASELINE_20261215.md`. The measured
  source and test files are otherwise identical to that plan basis.
- Windows receipt lane: branch `docs/issue364-s5-native-qualification-20261216`,
  created from that commit in an isolated clone.
- Linux receipt lane: `<lane>/HyperCine-364-s5-receipt-20261216`, fresh full
  clone (non-shallow, no promisor), detached at that SHA;
  `git status --porcelain` empty before and after. Marker
  `<lane>/.lane-HyperCine-364-s5-receipt-20261216`:
  `lane HyperCine-364-s5-receipt-20261216 pid=0 2026-12-16T18:22:13+01:00`.
- Windows native host: Windows 11 x86_64 (build 10.0.26100) with MSVC
  19.44.35207, CMake 3.31.12, Ninja 1.13.2, CPython 3.12.10 and
  FFmpeg/ffprobe 9.0.2. This is a native local host, not a hosted runner.
- Linux native host: `uname -srm` = `Linux 6.12.107+deb13-amd64 x86_64`;
  Debian 13; 48 cores.
  Compilers/tools: `gcc (Debian 14.2.0-19) 14.2.0`, `cmake version 3.31.6`,
  `ninja 1.13.0`, `ffmpeg 7.1.5-0+deb13u1`. CMake found Python 3.12.13
  (`<python>`); the gate launcher ran on `/usr/bin/python3` 3.13.5.
  Backend: `vulkaninfo --summary` reports Vulkan Instance 1.4.309 and GPU0
  `NVIDIA A2`, vendor `0x10de`, device `0x25b6`, driverVersion
  `550.163.1.0`, driverInfo `550.163.01`, apiVersion 1.3.277. The Vulkan
  test printed `compute family 0`.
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

Rows are labelled `native` (built and run on this host at the exact SHA), `Hosted-CI`
(GitHub Actions, never counted as native), or `CPU-fallback` (the Vulkan-off scalar path
on this host). Historical receipts keep their own SHA.

## Native Windows x86_64 — strict standalone gate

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

### Windows native scope and local checks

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
- **CPU-only build:** CUDA, Metal and Vulkan were configured `OFF`
  (`HYPERCINE_ENABLE_CUDA=OFF`, `HYPERCINE_ENABLE_METAL=OFF`,
  `HYPERCINE_ENABLE_VULKAN=OFF`) and upstream was `OFF`
  (`HYPERCINE_BUILD_UPSTREAM=OFF`). All executed tests are CPU-path tests;
  no GPU device execution is claimed for the Windows host. There is no
  CUDA/Metal/Vulkan kernel run and no native GPU qualification in the
  Windows build.
- **Skip inventory (Windows):** CTest gate 0 skipped; the JUnit results have
  `skipped="0"` and all 190 registered cases passed. The four
  `ci.test_check_leak_runtime.BoundedCapture` cases are skipped with reason
  `Linux pipe capture gate`, on Windows and under `-O`:
  `test_captures_exit_code_and_both_streams`,
  `test_launch_error_does_not_expose_the_path`,
  `test_refuses_output_beyond_the_capture_bound` and
  `test_timeout_is_a_fixed_refusal`. They are skips, not passes.

Local Python and frozen-tree checks on the Windows host:

| Command | Measured result |
| --- | --- |
| `python -B -m unittest ci.test_ci_performance ci.test_check_leak_runtime` | `Ran 52 tests`, `OK (skipped=4)`, exit 0 |
| the same command with `-O` | `Ran 52 tests`, `OK (skipped=4)`, exit 0 |
| `python -B -m unittest ci.test_standalone_gate` | `Ran 49 tests`, `OK`, exit 0 |
| `python -B ci/check_upstream_immutable.py` | frozen committed tree, index and worktree `PASS (837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8)`, exit 0 |
| `git status --porcelain` and `git status --porcelain upstream/` | empty before and after the measured run |

## Native Linux x86_64 — CPU fallback (Vulkan off)

| Step | Command | Measured result |
| --- | --- | --- |
| Configure | `cmake -S . -B build-cpu -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` | exit 0 |
| Build | `cmake --build build-cpu -j 8` | exit 0 |
| CTest | `TMPDIR=/tmp ctest --test-dir build-cpu -C Release --output-on-failure --no-tests=error -j 2` | exit 0; `100% tests passed, 0 tests failed out of 190` |
| Gate | `TMPDIR=/tmp EXPECTED_SYSTEM=Linux EXPECTED_MACHINE=x86_64 HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 ci/run_standalone.py --build-dir build-cpu --system Linux --machine x86_64` | exit 0; `{"status": "PASS", "registered_tests": 190, "passed_tests": 190, "ctest_parallel_jobs": 2, "system": "Linux", "architecture": "x86_64", "scalar_original_stage_replay": "NOT_RUN"}` |

Numbers: registered 190, passed 190, failed 0, skipped 0 (JUnit `skipped="0"`, `disabled="0"`).

## Native Linux x86_64 — Vulkan on the A2

| Step | Command | Measured result |
| --- | --- | --- |
| Configure | same as above, in `build-vulkan`, with `-DHYPERCINE_ENABLE_VULKAN=ON` | exit 0; CMake found Vulkan 1.4.309, missing `glslc`/`glslangValidator` |
| Build | `cmake --build build-vulkan -j 8` | exit 0 |
| Inventory | `ctest --test-dir build-vulkan -N` | exit 0; `Total Tests: 191` |
| CTest | `TMPDIR=/tmp ctest --test-dir build-vulkan -C Release --output-on-failure --no-tests=error -j 2` | exit 0; `100% tests passed, 0 tests failed out of 191` |
| Gate | same gate command with `--build-dir build-vulkan` | exit 0; `{"status": "PASS", "registered_tests": 191, "passed_tests": 191, "ctest_parallel_jobs": 2, "system": "Linux", "architecture": "x86_64", "scalar_original_stage_replay": "NOT_RUN"}` |
| Vulkan suite | CTest label `vulkan` | 1 test, `vulkan_filmscan3_cpu_parity`, 13.39 s, passed |
| Vulkan binary | `./build-vulkan/test_vulkan_filmscan3` | exit 0; `Vulkan device: NVIDIA A2 (vendor 0x10de, device 0x25b6, api 1.3.277, compute family 0)`; `RESULT: PASS (all samples bit-exact)` |

Numbers: registered 191, passed 191, failed 0, skipped 0. The 191 is the 190 CPU-fallback tests plus
`vulkan_filmscan3_cpu_parity`; the extra test is not counted as CPU-fallback. The CPU-fallback share
is the Vulkan-off row above.

Lifecycle note: the parity test prints device init, fingerprints and per-case bit-exact `PASS`
lines, but no distinct create/run/destroy backend log. Backend lifecycle as a separately logged
event is therefore `NOT_RUN`; device init and compute did run natively on the A2.

CTest environment note: the first `ctest` without `TMPDIR=/tmp` reported `99% tests passed, 1 tests failed out of 190` —
`upstream_immutable_guardrails` — because this session's `TMPDIR` is inside another Git repository, so the test's
non-repository temp dir resolved to a parent toplevel. With `TMPDIR=/tmp` that test passed and all 190 passed. No
code or test changed; the gate JSON is from the `TMPDIR=/tmp` run.

### Linux unittest subtest skips

CTest-level: 0 in both builds. These are unittest subtest skips inside passing CTest tests; same in both builds:

| Test entry | Skipped unittest method(s) | Reason |
| --- | --- | --- |
| `compat_qualification_matrix` / `_optimized` | 6 `WindowsNativeCleanupControls` tests: `test_integrated_protected_writer_reports_cleanup_failure`, `test_protected_writer_is_retained_and_recovered_without_fd_retry`, `test_real_overlapped_pipe_pending_read_and_cancel`, `test_retained_pipe_after_failed_job_close_has_outer_timeout`, `test_setup_failure_after_crt_adoption_retains_protected_writer`, `test_successful_writer_close_consumes_both_owners_once` | `native Windows pipe-cancellation gate` |
| `test_generation_control` / `_optimized` | `test_windows_junction_is_refused_without_traversal` | `Windows junction control` |
| `gop2_reference_inventory_integrity` | `test_wide_corpus_holds_a_bounded_handle_count` | `the process handle count is a Windows API` |
| `rgb444_band_contract` | `test_original_corpus_contract_when_available` | `no HYPERCINE_RGB444_F1_ROOT configured` |
| `rgb444_p12_quality_pin` | `test_corpus_reproduces_the_pinned_table` | `no HYPERCINE_RGB444_F1_ROOT configured` |
| `filmscan3_output_safety` | `test_existing_case_alias_is_preserved` | `Windows case-insensitive destination semantics` |

`ffmpeg_oracle_qualification` is not registered in this standalone build (`tests/CMakeLists.txt` is
not included by the standalone branch), so it is `NOT_RUN`, not a counted pass or skip; this host has
FFmpeg 7.1.5-0+deb13u1.

## Negative control

In a disposable linked worktree at the exact SHA, one newline was appended to
`upstream/.github/workflows/cineform.yml`; then
`python3 ci/check_upstream_immutable.py --repo <disposable-worktree>` gave exit 1 and
`FAIL: upstream worktree bytes differ from the frozen SDK`; the worktree was removed and the lane is
clean. Suite mutation/negative tests also passed: `p6_sdk_gap_negative_controls`,
`cuda_filmscan3_output_dir_negative`, `filmscan3_geometry_negative_gate`,
`spatial_descale_contract_mutations` (and `_optimized`), `test_vc5_inspect_mutations` (and
`_optimized`).

## Hosted-CI (not native)

Existing push run
[49854585105](https://github.com/louis-0hrs/HyperCine/actions/runs/49854585105) `Standalone CFHD CI`,
head `5778a97d`, created 2026-12-16T17:05:52Z, conclusion `success`; its three jobs (Linux x64 ASan
UBSan, Linux x64 Release, Windows MSVC x64 Release) succeeded. Job 153622741994 logs
`100% tests passed, 0 tests failed out of 190` with `registered_tests: 190, passed_tests: 190,
scalar_original_stage_replay: "NOT_RUN"`. These are Hosted-CI, not native, and no dispatch or rerun
was triggered by either receipt slice. S4's hosted 190/190 at `a3f633f` and the S4 receipt at
`c3ab59cb` remain Hosted-CI and are not recounted here.

## References (not edited)

- S1: #453 open draft, head `8e6c7e2c03576191a22358bd6eaed5bed0cad174`;
  `docs/SAFETY_ACCEPTANCE_364.md` is not on `main` and is not edited; an S5 index
  line stays blocked on #453.
- S4: `docs/validation/S4_LEAK_CI_QUALIFICATION_364_20261216.md`, merged as `c3ab59cb`, not edited.
- Linked only: #362 `CPU_WAVELET_EXTENTS_362_BASELINE_20261215.md`, #367
  `OUTPUT_OWNERSHIP_367_20261213.md` / `..._S4_20261216.md`, #371
  `ENCODER_OWNERSHIP_371_20261212.json`.
- The Linux receipt was merged to `main` as #628; the Windows receipt remains the Draft #611
  slice. Neither run is re-counted in the other's evidence.

## NOT_RUN

- macOS arm64 / Metal **native**: no Apple-Silicon host.
- NEON/AArch64 direct API: both hosts are x86_64; only the x86 refusal surface is tested.
- Vulkan backend lifecycle (create/run/destroy) as a separately logged event.
- `scalar_original_stage_replay`: `NOT_RUN` in all three gate JSONs.
- `ffmpeg_oracle_qualification`: not registered in this standalone build.
- Windows SDK/GoPro oracle, SMPTE VC-5 conformance, private corpus replay and product
  qualification.
- CUDA device execution: out of S5 scope (S2); CUDA is off in all builds.
- A fresh hosted dispatch/rerun on `5778a97d`: `NOT_RUN`.

## Limits

No native claim beyond the measured hosts: no macOS/Metal, Vulkan lifecycle or ARM64/NEON claim;
no product, decoder/pixel, GoPro, SMPTE VC-5, conformance, release or branch-rule claim. No
admission extension; no shared-CI/owner budget or required check changed. No `src/`, `tests/`,
`CMakeLists.txt`, workflow, `upstream/`, `SAFETY_ACCEPTANCE_364.md`, S4 receipt or `spend.jsonl`
edited by either receipt slice. Historical runs stay bound to their own SHAs and are not counted
again.
