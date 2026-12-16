# Native qualification — S5 receipt (#364)

Status: **evidence and documentation only.** This is S5 of the 2026-12-16 follow-up plan for
[#364](https://github.com/louis-0hrs/HyperCine/issues/364)
([comment 7777436380](https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7777436380),
2026-12-16T16:11:03Z). It adds this one receipt and changes no code, workflow, pin, permission,
test, CMake, corpus or frozen `upstream/` file. No merge, Ready transition, release or admission
extension is claimed.

## Identities

- `origin/main` read back before and after: `5778a97dbb4bd18b1e35cde7242a2210a20b6bbd`, tree
  `d8be04fdbe7b318da1f1816975020c08b98be541`.
- Lane: `/home/louis/work/HyperCine-364-s5-receipt-20261216`, fresh full clone (non-shallow, no
  promisor), detached at that SHA; `git status --porcelain` empty before and after. Marker
  `/home/louis/work/.lane-HyperCine-364-s5-receipt-20261216`:
  `lane HyperCine-364-s5-receipt-20261216 pid=0 2026-12-16T18:22:13+01:00`.
- Host: `uname -srm` = `Linux 6.12.107+deb13-amd64 x86_64`; Debian 13; 48 cores.
- Compilers/tools: `gcc (Debian 14.2.0-19) 14.2.0`, `cmake version 3.31.6`, `ninja 1.13.0`,
  `ffmpeg 7.1.5-0+deb13u1`. CMake found Python 3.12.13 (`/home/louis/.local/bin/python3.12`); the
  gate launcher ran on `/usr/bin/python3` 3.13.5.
- Backend: `vulkaninfo --summary` reports Vulkan Instance 1.4.309 and GPU0 `NVIDIA A2`, vendor
  `0x10de`, device `0x25b6`, driverVersion `550.163.1.0`, driverInfo `550.163.01`, apiVersion
  1.3.277. The Vulkan test printed `compute family 0`.

Rows are labelled `native` (built and run on this host at the exact SHA), `Hosted-CI` (GitHub Actions, never counted as native), or `CPU-fallback` (the Vulkan-off scalar path on this host). Historical receipts keep their own SHA.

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

## Skips (CTest-level: 0 in both builds)

These are unittest subtest skips inside passing CTest tests; same in both builds:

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

A disposable linked worktree at the exact SHA in `/tmp/hc364-s5-negctl`, one newline appended to
`upstream/.github/workflows/cineform.yml`, then
`python3 ci/check_upstream_immutable.py --repo /tmp/hc364-s5-negctl` gave exit 1 and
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
was triggered by this slice. S4's hosted 190/190 at `a3f633f` and the S4 receipt at `c3ab59cb` remain
Hosted-CI and are not recounted here.

## References (not edited)

- S1: #453 open, head `8e6c7e2c`; `docs/SAFETY_ACCEPTANCE_364.md` is not on `main` and is not
  edited; an S5 index line stays blocked on #453.
- S4: `docs/validation/S4_LEAK_CI_QUALIFICATION_364_20261216.md`, merged as `c3ab59cb`, not edited.
- Linked only: #362 `CPU_WAVELET_EXTENTS_362_BASELINE_20261215.md`, #367
  `OUTPUT_OWNERSHIP_367_20261213.md` / `..._S4_20261216.md`, #371
  `ENCODER_OWNERSHIP_371_20261212.json`.

## NOT_RUN

- Windows x86_64 **native**: no Windows host; the hosted MSVC job is Hosted-CI.
- macOS arm64 / Metal **native**: no Apple-Silicon host.
- NEON/AArch64 direct API: host is x86_64; only the x86 refusal surface is tested.
- Vulkan backend lifecycle (create/run/destroy) as a separately logged event.
- `scalar_original_stage_replay`: `NOT_RUN` in both gate JSONs.
- `ffmpeg_oracle_qualification`: not registered in this standalone build.
- CUDA device execution: out of S5 scope (S2); CUDA is off in both builds.
- A fresh hosted dispatch/rerun on `5778a97d`: `NOT_RUN`.

## Limits

No native claim for Windows, macOS/Metal, Vulkan lifecycle or ARM64/NEON on this host; no product,
decoder/pixel, GoPro, SMPTE VC-5, conformance, release or branch-rule claim. No admission extension;
no shared-CI/owner budget or required check changed. No `src/`, `tests/`, `CMakeLists.txt`, workflow,
`upstream/`, `SAFETY_ACCEPTANCE_364.md`, S4 receipt or `spend.jsonl` edited in this lane. Historical
runs stay bound to their own SHAs and are not counted again.
