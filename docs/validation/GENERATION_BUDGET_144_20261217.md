<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Two-stage generation budget — issue #144 slice 4

Date: 2026-12-17. Lane: Windows x86_64 CPU/Python (scheduled `wochentags` run).
Status: **slice 4 delivered — synthetic scheduler budget only**. No decoder,
original `HYPERCINE_GOLDEN_DIR` bytes, SDK, GPU, pixel, conformance,
performance or production qualification is claimed.

## Decision

Slice 4 of the 2026-12-13 slice plan on issue #144 asks what a generation
may retain once it holds the spatial output and feeds the temporal stage.
The previous `kPlaneGenerationBudget` was 26 MiB, sized for the spatial stage
alone: 3 channels × 4 wavelet5 bands × 2 MiB plus one 2 MiB lowpass.

The two-stage spatial→temporal chain can retain, per SDK channel (Y, V, U),
four wavelet5 bands, four wavelet4 bands (the spatial lowpass is temporal
input band 0) and one wavelet2 lowpass. At the 2 MiB plane cap that is
3 × (4 + 4) × 2 MiB + 3 × 2 MiB = **54 MiB**. A real admitted chain over all
three channels with padded 2 MiB spatial inputs retains **31,363,203 bytes**,
which the one-stage 26 MiB ceiling refuses. The decision is therefore to raise
`kPlaneGenerationBudget` to 54 MiB and document it as the synthetic ceiling
for the two-stage chain — not a frame cache and not a licence to overlap
generations. A tighter `GraphLimits::generation_budget_bytes` value remains
honored, a larger value is clamped down to 54 MiB, and zero admits no owned
publication.

## Files

- `src/core/decode_task_graph.h`: `kPlaneGenerationBudget` is 54 MiB with the
  two-stage derivation; the `GraphLimits::generation_budget_bytes` and
  `T4-BUDGET` comments name the two-stage ceiling.
- `tests/decode_task_graph/test_scheduler_generation_budget_144.cpp` (new):
  five rules — `GB-ceiling`, `GB-tighter-and-zero`, `GB-two-stage`,
  `GB-over-budget` and `GB-over-budget-clamped`.
- `tests/decode_task_graph/CMakeLists.txt`: registers
  `scheduler_generation_budget_144_workers_{1,2,4,16}` with a 180 s timeout,
  labels `scheduler;validation` and the `SCHEDULER-GENERATION-BUDGET PASS`
  pass regex.
- `ci/run_standalone.py`, `ci/test_standalone_gate.py`: the four new worker
  names are in `REQUIRED`; losing one fails the mandatory-registration test.
- `docs/SCHEDULER_T4_PLANE_144.md`: the T4-BUDGET rule states the two-stage
  ceiling and corrects the stale "untyped publish does not spend the budget"
  sentence.

## Rules exercised by the new test

- **GB-ceiling.** `kPlaneGenerationBudget` is 54 MiB; the padded two-stage
  chain's 31,363,203 bytes are above the old 26 MiB ceiling and below 54 MiB.
- **GB-two-stage.** One graph carries the real `MakeSpatialLowpassTask` feeding
  the real `MakeTemporalLowpassTask` for Y, V and U (30 nodes). Spatial
  inputs are 240×135 with 32-byte-aligned pitch 15520 and 2,095,200 bytes
  each; the spatial output is 480×270 with pitch 960 and 259,200 bytes; the
  three wavelet4 highpass inputs are 480×270 with pitch 960; the temporal
  output is 960×540 with pitch 1920 and 1,036,800 bytes. DC 4000 in wavelet5
  band 0 gives 1000 after the spatial inverse and stays 1000 at every sample
  of the temporal output. The graph completes at 1/2/4/16 workers and
  `owned_publication_bytes()` equals 31,363,203 exactly.
- **GB-over-budget / GB-over-budget-clamped.** 27 legal plane keys (3 channels
  × 4 wavelet5, 3 × 4 wavelet4, 3 × wavelet2 band 0), each 2 MiB, fill the
  54 MiB ceiling exactly. A 28th legal plane (wavelet5 frame 1) is refused
  before the copy: 27 accepted, 1 refused, `owned_publication_bytes()` stays
  at 54 MiB, the refused node has no published version, the graph fails with
  `OutputNotPublished`, its consumer is never readied or run, and
  `ready_transitions()` gains only the refused node's own admission. With a
  larger `generation_budget_bytes` value the same loss is observed because the
  value is clamped to 54 MiB.
- **GB-tighter-and-zero.** A tighter 2 MiB ceiling admits one 2 MiB plane and
  refuses the second; a zero ceiling admits none and retains zero bytes.

## Executed verification (Windows x86_64)

Host: Windows 11 Pro x86_64, MSVC 19.44.35207.0, CMake 3.31.12, Ninja 1.13.2,
CPython 3.12.10. Graph-only Release configure/build with
`-DHYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON -DHYPERCINE_BUILD_UPSTREAM=OFF
-DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_BUILD_TESTS=ON`, Ninja.

- Focused `ctest -R generation_budget --output-on-failure --no-tests=error`:
  **4/4 passed**, 0 failed, 0 skipped (workers 1/2/4/16).
- Full graph-only `ctest --output-on-failure --no-tests=error`: **50/50
  passed**, 0 failed, 0 skipped, 23.44 s.
- Direct `test_scheduler_generation_budget_144 1`: 5 rules hold, 0 failures.
- `python -B ci/test_standalone_gate.py`: **51 tests OK**; `-O`: **51 OK**.
- `python -B ci/test_upstream_immutable.py`: **40 tests OK**, 2 skipped.
- `git status --porcelain upstream/` empty; staged and commit privacy guards
  passed.

### Causal mutation control (scratch restore; documented decision)

- Restore `kPlaneGenerationBudget` to the one-stage 26 MiB expression in
  `src/core/decode_task_graph.h` and rebuild.
- All four `scheduler_generation_budget_144_workers_*` tests then **fail**
  (`ctest` exit 8). Direct workers=1 reports:
  `GB-ceiling BROKEN ceiling=27262976 chain=31363203`,
  `GB-two-stage BROKEN run=0 error=3 owned=27216000 expected=31363203`, and
  `GB-over-budget BROKEN accepted=13 refused=1 owned=27262976`.
- The header was restored; SHA-256 of the restored header is
  `800083f5b465d7196a4aa65a1614df173ce5913c9bfadfacceacc7e390d9e5e4`,
  the focused 4/4 tests pass again, and `git status --porcelain` is clean
  after the slice-4 commit.

## Stack and limits

Stacked on the unchanged slice-3 Draft #618 head
`89a0f2cac014e46e2388301098f21bc0510e5dab` (tree
`83b18e521668e38d2e1bf0c0b303a625ed1dc633`). The slice-4 code commit is
`74bbf647be249c3600ba5ffcd18f7fb4a3829ade` (tree
`f4042a224180c7cec5bc672231aedac08176e239`); this receipt is a separate
docs-only commit on the same branch. Slices 1 (#560), 2 (#577) and 3 (#618)
stay as delivered and are not edited. Slice 5 (two-stage cancellation) is not
taken.

Not executed here: full strict standalone gate, Linux/macOS/sanitizer lanes,
SDK, CUDA, Vulkan, Metal, original corpus replay, any decoder or pixel
oracle, and any fix for the #195 SDK races. The budget is graph-owned
publication storage only, not a total process-memory limit.
