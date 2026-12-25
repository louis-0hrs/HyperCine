# Issue #34 S6 — fixed-function video-ASIC boundary receipt

Date: 2026-12-23 (UTC). Lane: Windows x86_64 CPU/Python (scheduled
`wochentags` run). Scope: only **S6** from the 2026-12-13 slice plan on
[issue #34](https://github.com/louis-0hrs/HyperCine/issues/34): make the
fixed-function video-ASIC boundary executable. This document records the
measured receipt; it adds no codec or backend rule.

## Exact identities

- Base `main`: `5492a247d15d934f90261c96dc967dff8ba46770`, tree
  `e6f882e6ce6a40dd63f7ad4b8bde8187ffecbb9b` (branch creation point).
- Branch: `test/issue34-s6-asic-boundary-20261223`.
- Code commit (tested head): `e19f559a6bb3a25cfe6dfd19fb5c32ee736412a7`, tree
  `c9fd5279f1433cb5177fcd7895e8aec299d47808`; one commit, seven files,
  +577/−1; author and committer `hypercine-agent`.
- Draft PR: [#727](https://github.com/louis-0hrs/HyperCine/pull/727), PR base
  `main` observed at `5179ac72da776a35b9171cc4d56ea5d062d1294b`; PR
  `merge_commit_sha` `881cb538af00ecd94ee1902dfbb66e15c0d737ba` has parents
  `5179ac72` and `e19f559`, tree `ebcdad47aef4631f4c055c08fb4edb8c2ea6a0f8`.
  `git diff 5492a24..e19f559 -- upstream/` is empty and
  `git status --porcelain upstream/` is empty.
- Files (SHA-256 over the working file / Git blob):
  - `CMakeLists.txt`: `88e0d43af93e29a191a422ff692194bf9a82100a647e976925799a99b2fe7283`
    / `27d3a6cded807a9da92f088ca490794c768f434e`
  - `ci/run_standalone.py`: `5aa4f0a5e87c96b3d119a759df8f958d7807b613326a99d7e465c4545d5d8553`
    / `d98c7dcf0d959daffb3594e74d4ede6842ab17bd`
  - `ci/test_standalone_gate.py`: `46a66749509406040d575f9703c9c49723c49cb7637c49de52bfa7d010a11af5`
    / `a2e11966d363f4c221da6fbb523185304f42c1fb`
  - `docs/architecture/MEDIA_ASIC_BOUNDARY.md` (new): `42251c21621e7062278815dc039b4efe78ebd07e0a4fd7f90d1019594c677ff1`
    / `a1bac1c638423619f25f4186ce622ce9a57ae234`
  - `tests/compatibility/asic-boundary.json` (new): `53a126d650f0ba142e0829fceaeb5ca507ab68ed86580ff783d6799a115c5a59`
    / `3a0f45fd66fa42a15690e70590750c33e933ee44`
  - `tests/compatibility/README.md`: `efaff7e78ce11d27a222f8192339fc015339b4f355f7d3665f6e5d97ce81fc23`
    / `e0fe7968804718fa3d0ea4aaa57889e78f8e7b91`
  - `tests/test_media_asic_boundary.py` (new): `1170e142ec550d688c4f1d797317d3c41c562e3fa52365db5327ece53c3773d3`
    / `f5ec0bb34f3b94f08cf4b73423997846040af99d`

## What was delivered

1. `docs/architecture/MEDIA_ASIC_BOUNDARY.md` states the two planes
   (programmable compute vs fixed-function video ASICs), current-tree anchors
   (`SessionBackend` in `src/core/encoder_session_config.h` has no ASIC value;
   the HyperCine CFHD sample path is the standalone FilmScan3 encoder), five
   boundary rules (no ASIC factory on the CFHD sample path, no CFHD routing,
   separate optional adapter surface, no cross-vendor bitstream identity claim,
   and the limits of a static scan), and the machine-readable `asic-boundary`
   and `asic-scope` blocks.
2. `tests/compatibility/asic-boundary.json` records the same boundary
   (schema `hypercine.media-asic-boundary/1`, families `nvenc`, `amf`, `vpl`,
   `videotoolbox` with their identifiers, scanned roots `src/`, `include/`,
   `tools/`, `benchmarks/`, frozen exemption root `upstream/`, and three
   verdicts). It is intentionally not a row in `matrix.json`: fixed-function
   ASICs are not a CFHD compatibility direction. `tests/compatibility/README.md`
   documents this.
3. `tests/test_media_asic_boundary.py` (8 tests) binds the doc block and the
   record in both directions, rejects missing/duplicate families, identifiers
   or roots, scans the four roots for the declared identifiers, and proves a
   planted identifier in every family is detected (including one straddling a
   1 MiB chunk boundary) while a planted identifier under frozen `upstream/`
   is exempt. No corpus, decoder or hardware is used.
4. `media_asic_boundary_contract` and
   `media_asic_boundary_contract_optimized` are registered in normal and
   optimized Python modes, added to the standalone `REQUIRED` inventory and
   `REQUIRED_COMMAND_SPECS` (142 bindings), and mirrored in
   `ci/test_standalone_gate.py` (required-registration, CMake registration and
   the generic command/label/timeout mutation controls).
5. No production source, `src/cuda/`, `src/metal/`, `src/vulkan/`, kernel,
   benchmark, workflow or frozen `upstream/` change.

## Tests on exact head `e19f559` / tree `c9fd527`

Windows 11 Pro x86_64, 16 logical CPUs, CPython 3.12.10, MSVC 19.44,
CMake/CTest 3.31.12, Ninja 1.13.2, FFmpeg 9.0.2, standalone ON, upstream OFF,
tests ON, benchmarks OFF, CUDA/Metal/Vulkan OFF,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` with the locally configured FFmpeg and
ffprobe named by `HYPERCINE_FFMPEG_EXECUTABLE` / `HYPERCINE_FFPROBE_EXECUTABLE`
(values not published), `CMAKE_EXPORT_COMPILE_COMMANDS=ON`, Release; build
directory outside the repository (short path).

- Fresh configure/build at the same source content: configure exit 0, build
  exit 0, **156/156** steps; `ctest -N`: **209** registered tests. After the
  commit, configure was re-run at `e19f559` (exit 0) and the incremental build
  completed **34/34** steps before the strict gate.
- Direct `python -B tests/test_media_asic_boundary.py`: **8/8 OK** (0.91 s);
  `python -B -O tests/test_media_asic_boundary.py`: **8/8 OK** (0.72 s).
- `python -B ci/test_standalone_gate.py`: **73 tests OK** (23.99 s).
- Focused `ctest -C Release -R "media_asic_boundary|compat_qualification|backend_capability"`:
  **8/8 passed**, 214.73 s; `media_asic_boundary_contract` 1.18 s,
  `media_asic_boundary_contract_optimized` 1.13 s; the three
  `backend_capability_*` tests 0.30–0.39 s; the three
  `compat_qualification_*` tests pass on the unchanged matrix.
- Real-document/source mutations (each restored SHA-256-identical, then the
  clean run green):
  - planted `NV_ENC_` comment in tracked
    `src/core/encoder_capability.cpp` → exit 1, finding
    `('src/core/encoder_capability.cpp', 'nvenc', 'NV_ENC_')`; restored to
    `eaf38cfc676e4a52fa0e9a13623ab526e04e04a2af009271f6b64c9b35298878`.
  - removed the `videotoolbox` family row from the doc → exit 1; restored
    `42251c21621e7062278815dc039b4efe78ebd07e0a4fd7f90d1019594c677ff1`.
  - removed `av1_amf` from the record only → exit 1 (`doc and compatibility
    record disagree`); restored
    `53a126d650f0ba142e0829fceaeb5ca507ab68ed86580ff783d6799a115c5a59`.
  - reduced record `scanned_roots` to `src`, `include`, `tools` → exit 1;
    restored the same record digest.
- Full serial strict standalone gate
  (`ci/run_standalone.py --build-dir <build> --system Windows --machine x86_64`,
  `HYPERCINE_STANDALONE_CTEST_JOBS` unset): **PASS, 209 registered / 209
  passed / 0 failed / 0 skipped**, `ctest_parallel_jobs: 1`, total real
  **2718.60 s**, exit 0; `scalar_original_stage_replay: NOT_RUN`;
  `windows_binaries: NOT REQUIRED: versioned manifests/fixtures; optional NAS
  corpus is separate`. Inside the gate `media_asic_boundary_contract` passed
  0.94 s and `media_asic_boundary_contract_optimized` 1.04 s;
  `compat_qualification_matrix` 104.03 s and its optimized sibling 103.83 s.
  The 209 registered tests include both new contracts and the three
  `backend_capability_*` tests (inventory `missing []`).
- Artifact digests (kept outside Git): `standalone-gate.json`
  `c90644d149e71b7038bf569577441e7344b53ddd543f89d6e8ef0e2f62b552af`,
  `registered-tests.json`
  `e6d359165126739dc1922076a3f76381afd560772dea6cc76d665cbb509bf90a`,
  `standalone-results.xml`
  `96ecf08a6c1157a0f51d533b755187518c0e7b89501bf1c994d1656bf18d03a0`,
  sanitized gate log
  `040533aab0c72b251009f31b9da6c4f01fa017e250985c5525d6a454363d14db`.
- Privacy guard passed for `--staged`, `--commits 5492a24..HEAD` and the
  pre-push hook; `git status --short` clean at the tested head.

## Hosted checks on PR #727 at head `e19f559`

Read once after the push and after completion; PR test merge
`881cb538af00ecd94ee1902dfbb66e15c0d737ba` (parents `5179ac72` base and
`e19f559` head, tree `ebcdad47aef4631f4c055c08fb4edb8c2ea6a0f8`).
**14 success, 0 failed, 0 pending, 1 expected skip** (`Installed privacy hooks (Windows)` on the push
event, skipped by its workflow guard): both Publication privacy jobs, both
Quality state jobs, `Windows MSVC (CPU-Only Build & Tests)`, all three
Standalone full decode jobs (Windows MSVC x64 Release, Linux x64 Release,
Linux x64 ASan UBSan), both Linux GCC jobs, the CUDA-ON inventory gate and
RCA160 Python 3.9/3.12 succeeded. This receipt commit is docs-only on top of
`e19f559`.

## Limits and next action

This is a negative static-text boundary, not an ASIC execution, product
qualification, quality result or SMPTE VC-5/GoPro conformance claim. It cannot
catch a symbol name computed at runtime and does not touch the real-backend
slice S5 or the S2 capability contract already merged. Linux x86_64 local
replay was **NOT_RUN** here (Windows lane), although the hosted Linux jobs
above succeeded on the PR test merge.

Next action (one). Independent exact-head review of Draft
[#727](https://github.com/louis-0hrs/HyperCine/pull/727) at code head
`e19f559` / tree `c9fd527` (plus this docs-only receipt); keep Draft, no merge
or Ready transition before that review.
