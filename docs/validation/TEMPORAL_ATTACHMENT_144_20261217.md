<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Temporal attachment — issue #144 slice 3

Date: 2026-12-17. Lane: Windows x86_64 CPU/Python (scheduled `wochentags` run).
Status: **slice 3 delivered — synthetic attachment only**. No decoder, original
`HYPERCINE_GOLDEN_DIR` bytes, SDK, GPU, pixel, conformance, performance or
production qualification is claimed.

## Scope

Slice 3 of the 2026-12-13 slice plan on issue #144: chain
`MakeTemporalLowpassTask` (wavelet4 bands 0..3 -> wavelet2 band 0) onto the
graph the spatial attachment already uses, and prove the four edges are real
edges. It reuses, not re-implements, the slice-2 `InverseWavelet4To2Descale`
unit. It is stacked on the unchanged slice-2 Draft #577 head
`be97956c36ae416ef4d67f96d7b72f4dc9181d41` (branch
`feat/issue144-descale-unit-20261215`); this branch
`feat/issue144-temporal-attachment-20261217` adds one commit on top. Slices 1
(#560) and 2 (#577) stay as delivered. Slices 4 (two-stage generation
budget) and 5 (two-stage cancellation) are not taken; the #337 review is
already merged.

Files:

- `src/core/decode_s3_attachment.h`, `src/core/decode_s3_attachment.cpp`
- `src/core/decode_s3_plane.h`
- `src/core/decode_task_graph.h`, `src/core/decode_task_graph.cpp`
- `tests/decode_task_graph/test_temporal_attachment_144.cpp`
- `tests/decode_task_graph/test_scheduler_t4_plane_144.cpp`
- `tests/decode_task_graph/CMakeLists.txt`
- `ci/run_standalone.py`, `ci/test_standalone_gate.py`,
  `ci/test_upstream_immutable.py`
- `docs/SCHEDULER_T4_PLANE_144.md`

## Contract

- `MakeTemporalLowpassTask(generation, channel, width, height, input_pitch)`:
  four inputs `TaskKey{channel, 0, 4, 0, band}` (wavelet4 bands 0..3, level 4)
  feed one `TaskKey{channel, 0, 2, 0, 0}` (wavelet2 band 0, level 2). Same
  tile bounds as the spatial attachment: width 16..480 and a multiple of 8,
  height 4..270, 32-byte-aligned pitch covering each row and within the
  2 MiB plane cap. Output is twice the input extent, owned by
  `OwnedDescalePlane` (up to 960x540 here) and published with
  `publish_plane()`.
- The callback admits each input with `input_plane()` using the exact
  `PlaneIdentity` (generation, channel, wavelet 4, band, transform 0, frame 0,
  extent and pitch), copies compact rows into `OwnedSignedPlane`, and calls
  `InverseWavelet4To2Descale` with level 3, prescale 2 inputs and the
  level 2, prescale 0 output. A canceled result publishes nothing; an
  invalid input or refused publication throws and the graph fails the task.
- T4-KEY admission is widened: Y/V/U, wavelet5 or wavelet4 bands 0..3, or the
  wavelet2 lowpass (level 2, band 0). The wavelet2 highpass (level 2, band 1)
  is still refused. The T4-key rule in `test_scheduler_t4_plane_144.cpp` moves
  its refused highpass case from wavelet4 band 1 (now a temporal input) to
  wavelet2 band 1. `match_plane_edge()` and `publish_plane()` admit the
  wavelet4 and wavelet2 edges with the doubled upper bounds; exact doubling
  stays in the descale unit.

## Executed verification (Windows x86_64)

Host: Windows 11 Pro x86_64, MSVC 19.44.35229.0, CMake 3.31.12, Ninja 1.13.2,
CPython 3.12.10.

Strict standalone gate at commit `8996c1cf8fc58fe837221b2d21643ec3a34aa0ec`
(tree `6dcd65777d590eb4462a537058a44b1a77cbe4b6`), configured and built with
Ninja, standalone ON, upstream OFF, external decode required ON, tests ON,
CUDA/Metal/Vulkan OFF:

```sh
python ci/run_standalone.py --build-dir <dir> --system Windows --machine x86_64
```

- **199 registered, 199 passed, 0 failed, 0 skipped**, `ctest_parallel_jobs: 1`,
  **2484.11 s**, exit 0, `status: PASS`.
- `scalar_original_stage_replay: NOT_RUN` (no scalar-oracle root on this host).
- `temporal_attachment_144_workers_{1,2,4,16}`: passed (0.36 / 0.28 / 0.35 /
  0.64 s). `scheduler_t4_plane_144_workers_{1,2,4,8}`: passed. Existing
  `s3_original_replay_protocol` passed unchanged (7.51 s).

Graph-only build of the same sources:

- `ctest --test-dir <dir> -R temporal_attachment --output-on-failure`:
  **4/4 PASS**, 0 failed, 0 skipped.
- Full graph-only CTest: **46/46 PASS**, 0 failed, 0 skipped, 21.97 s
  (42 tests at the slice-2 head plus the four new worker widths).

Python contracts (in the lane worktree):

- `python -B ci/test_standalone_gate.py`: 50 tests OK.
- `python -B -O ci/test_standalone_gate.py`: 50 tests OK.
- `python -B ci/test_upstream_immutable.py`: 40 tests OK, 2 skipped.
- `git status --porcelain upstream/`: empty.

### Causal mutation controls (scratch copy; restored file identical)

| Mutant | Caught by |
| --- | --- |
| publish_plane T4-KEY wavelet2 band rule removed | `scheduler_t4_plane` T4-key |
| publish_plane wavelet2 doubled bounds removed | `temporal_attachment` (480x270 output 960x540) |
| publish_plane level 2 admission removed | `temporal_attachment` |
| match_plane_edge wavelet2 acceptance removed | `temporal_attachment` (wavelet2 band-0 edge) |
| match_plane_edge wavelet2 band rule removed | `temporal_attachment` (wavelet2 highpass) |
| match_plane_edge band mismatch check removed | `temporal_attachment` (crossed wavelet4 band) |
| MakeTemporalLowpassTask expected band hardcoded 0 | `temporal_attachment` (positive DC arm) |

Every mutant turned its named control red; the lane worktree and the scratch
sources were restored before the next run.

### Not executed / not claimed

- Original `HYPERCINE_GOLDEN_DIR` corpus replay: NOT_RUN.
- Linux, macOS, sanitizer, SDK, CUDA, Vulkan and Metal runs: NOT_RUN on this
  Windows host.
- Slices 4 and 5 (two-stage budget and two-stage cancellation): not taken.
- No decoder, pixel oracle, conformance, performance or release claim.
