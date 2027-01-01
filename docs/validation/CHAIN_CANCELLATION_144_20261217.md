<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Two-stage chain cancellation — issue #144 slice 5

Date: 2026-12-17. Lane: Windows x86_64 CPU/Python (scheduled `wochentags`
run). Status: **slice 5 delivered — synthetic scheduler cancellation only**.
No decoder, original `HYPERCINE_GOLDEN_DIR` bytes, SDK, GPU, pixel,
conformance, performance or production qualification is claimed.

## Scope

Slice 5 of the 2026-12-13 slice plan on issue #144 asks how the stop and
error decisions behave across a *chain* of two stages. T5 proves publication
after cancel or after a recorded error is refused for one stage, and slices 3
and 4 prove a real spatial→temporal chain runs inside the budget. Neither
measures a decision arriving between the two stages.

The new test `tests/decode_task_graph/test_scheduler_t6_chain_144.cpp` uses
`TaskContext::cancellation_requested()`, `GraphError` / `PublicationTimeout`
and `BufferVersion`, and is registered beside
`test_scheduler_t5_publish_after_stop_144`. Synthetic only; no product code,
CMake or workflow change.

## Files

- `tests/decode_task_graph/test_scheduler_t6_chain_144.cpp` (new): five rules
  — `T6-A`, `T6-B`, `T6-C`, `T6-D` and the `T6-E` positive control.
- `tests/decode_task_graph/CMakeLists.txt`: registers
  `scheduler_t6_chain_144_workers_{1,2,4,16}` with a 120 s timeout, labels
  `scheduler;validation` and the `SCHEDULER-T6 PASS` pass regex.
- `ci/run_standalone.py`, `ci/test_standalone_gate.py`: the four new worker
  names are in `REQUIRED`; losing one fails the mandatory-registration test.
- `ci/test_upstream_immutable.py`: classifies this receipt in
  `RECEIPT_DOCUMENTS`.

## Rules exercised by the new test

Shared fixture: plane extent 16×4, 32-byte-aligned pitch 32, 128 bytes
(`kPlaneBytes`), `Generation{144, 5, 17}`. Stage 1 is wavelet4 band 0, stage 2
wavelet4 band 1 (both legal plane keys) and the sink is an untyped 1-byte
token.

- **T6-A cancel between stages publishes nothing.** Stage 1 completes and
  publishes a readable typed plane. Stage 2 admits both `input_plane(0)` and
  the untyped `input(0)` (version 1, generation match, bytes 128, first
  sample 1234), then blocks. `cancel()` is called while stage 2 is running:
  `cancellation_requested()` is true; `wait_for_input(0, 100 ms)` throws
  `PublicationTimeout` even though stage 1's version is already non-zero;
  `input_published(0)`, `input(0)` and `input_plane(0)` are all closed;
  `publish_plane()` on a legal stage-2 key and extent and the untyped
  `publish()` are both refused (accepted 0, refused 1 each); stage 2 has
  version 0 and `published_output()` false. Stage 1 stays Completed, stage 2
  and the sink are Canceled, the sink never runs, the graph error is
  `Canceled`, `run()` returns false, `ready_transitions() == 2`, and the only
  owned bytes left after `run()` are stage 1's 128 bytes (the refused stage 2
  retained nothing).
- **T6-B failed producer never readies downstream.** Stage 1 publishes a
  valid plane and then throws. Its consumer is never Ready and never
  executes; the sink never runs; all three nodes are Failed; the first error
  is `Callback`; `ready_transitions() == 1`. After `run()` returns the
  abandoned stage-1 copy is released: version 0, `published_output()` false,
  `owned_publication_bytes() == 0`.
- **T6-C first error stays sticky across stages.** Stage 1 completes; a
  side-branch root records `Allocation` while stage 2 is blocked in its
  callback; stage 2 then throws `Callback`; `cancel()` is attempted after
  the first error. The recorded error is `Allocation` before and after
  `run()`; `cancel()` returns false; stage 2's later `Callback` does not
  replace the code; the sink never runs; owned bytes stay stage 1's 128. At
  one worker the side-branch root times out before stage 2 starts
  (`s2_runs == 0`); at 2/4/16 workers stage 2 runs and throws
  (`s2_runs == 1`, `s2_threw == 1`).
- **T6-D run() joins every worker.** Three independent gated chains are
  canceled while stage-2 callbacks are live. Right after `run()` returns no
  callback is active, every started stage-2 callback returned, no sink ran,
  every node is terminal, and only the stage-1 copies that completed before
  the cancel remain owned (`owned == completed_stage1 × 128`). A 20 ms
  observation window after join sees no further callback entry or exit.
- **T6-E positive control.** The same keys, extents and plane shapes as
  T6-A/B complete without a cancel: stage 2 reads stage 1's typed plane and
  untyped version (and rejects a foreign generation), the sink reads stage
  2's typed plane, all three nodes are Completed, `owned_publication_bytes()
  == 257` (128 + 128 + 1) and `ready_transitions() == 3`.

## Executed verification (Windows x86_64)

Host: Windows 11 Pro x86_64, MSVC 19.44.35207.0, CMake 3.31.12, Ninja
1.13.2, CPython 3.12.10. Graph-only Release configure/build with
`-DHYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON -DHYPERCINE_BUILD_UPSTREAM=OFF
-DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_BUILD_TESTS=ON`, Ninja.

- Focused `ctest -R "t6_chain|t5_publish_after_stop" --output-on-failure
  --no-tests=error`: **8/8 passed**, 0 failed, 0 skipped (T5 and T6 at
  workers 1/2/4/16), 3.18 s.
- Full graph-only `ctest --output-on-failure --no-tests=error`: **54/54
  passed**, 0 failed, 0 skipped, 26.49 s.
- Direct `test_scheduler_t6_chain_144 {1,2,4,16}`: 5 rules hold, 0 broken
  at every width. T6-A owned after cancel 128; T6-B released 0; T6-C
  first_error 2 / final_error 2 (Allocation); T6-D active 0 with
  entered == returns (1 at one worker, 2 at two, 3 at four and sixteen);
  T6-E owned 257.
- `python -B ci/test_standalone_gate.py`: **52 tests OK**; `-O`: **52 OK**.
- `python -B ci/test_upstream_immutable.py`: **40 tests OK**, 2 skipped.
- `git status --porcelain upstream/` empty; staged and commit privacy
  guards passed.

### Causal mutation controls (scratch restore)

- Swap the check order in `DecodeTaskGraph::wait_for_input()` to read the
  source version before stop/error. Rebuild; direct workers=1 reports
  `T6-A BROKEN timeout=0`, `SUMMARY 4 rule(s) hold, 1 broken`,
  `SCHEDULER-T6 FAIL`, exit 1. T5/T6-B and T6-E stay green.
- Drop the `else if (stop_)` branch in `DecodeTaskGraph::complete()`.
  Rebuild; direct workers=1 reports `T6-A BROKEN p2_cancel=0`,
  `SUMMARY 4 rule(s) hold, 1 broken`, `SCHEDULER-T6 FAIL`, exit 1.
- Source restored; `git diff -- src/` empty and
  `src/core/decode_task_graph.cpp` SHA-256
  `25285aefe293424f1bfa27d2fe22eed36d42430f4afe7ed0834edf2f44570cd6`;
  focused 8/8 tests pass again.

## Stack and limits

Stacked on the unchanged slice-4 Draft #620 head
`681f361e1d96c8dac3a67e1dfcf365ab5686a80a` (tree
`1c95822be8c872db8a92df4f7f0eb22548f9a35d`). The slice-5 code commit is
`ff0fece12c347d877c29f694030a3df224c1bc82` (tree
`2ac5a8005f89d4df3cddb71f30d4ebb3188566e9`); this receipt is a separate
docs-only commit on the same branch. Slices 1 (#560), 2 (#577), 3 (#618) and
4 (#620) stay as delivered and are not edited.

Not executed here: full strict standalone gate, Linux/macOS/sanitizer lanes,
SDK, CUDA, Vulkan, Metal, original corpus replay, any decoder or pixel
oracle, and any fix for the #195 SDK races. This is synthetic chain
cancellation only.

## Current-main composition addendum — 2026-12-22

This addendum supersedes the stack and identity statements above for the
current-main composition. On 2026-12-22 slices 2–5 were rebased onto current
`main` `deb22fdb94641c625fd1c7434a2a3ef36a3719ee` (tree
`038b7f61a04af8140ea070568cf984eb4d50ab8a`): the old slice-1 base merge was
dropped and every slice keeps only its own delta. The
`tests/decode_task_graph/CMakeLists.txt` overlap with main's `#160 S3` block
was resolved by keeping both blocks; main-side files are unchanged.

The 19 names added to `REQUIRED` by slices 2–5 now have matching
`REQUIRED_COMMAND_SPECS` entries bound to their exact CMake commands, labels
and timeouts: `spatial_descale_*` 7 at slice 2, `temporal_attachment_144_*` 4
at slice 3, `scheduler_generation_budget_144_*` 4 at slice 4 and
`scheduler_t6_chain_144_*` 4 at slice 5. Slice 5's test and gate logic is
unchanged; no production codec, decoder, scheduler, corpus, workflow or
frozen `upstream/` file changed.

Rebased heads and trees:

- Slice 2 (#577, `feat/issue144-descale-unit-20261215`): head
  `374c3cc2720f28e286e01d0e21f283a0ea21c7f3`, tree
  `ea618dad9c347f234fd8d7c0ec3c6d1fb3817d09`; code commit `58d690f0`,
  binding commit `374c3cc`; 8 files vs main, +1321/−1.
- Slice 3 (#618, `feat/issue144-temporal-attachment-20261217`): head
  `f4fd89c6d8d36ee26bce8d29b88f4ebbdc8914ad`, tree
  `cebeb062aa7afcf6f4c178886b74a9338e4ad002`; code commit `4349999`, binding
  commit `f4fd89c`; 13 files vs slice 2, +521/−26.
- Slice 4 (#620, `feat/issue144-generation-budget-20261217`): head
  `f6b947066e141497612445b5e87f81f7371cba8a`, tree
  `2da2cfc1523e06c08af4514c7d924e1a1aa4ca56`; code commit `a653474`, binding
  commit `f6b9470`; 8 files vs slice 3, +628/−13.
- Slice 5 (#621, `feat/issue144-chain-cancellation-20261217`): rebased source
  head `5b9afd25c8558c9a3297aa2cf73d589e58b0f39c` (tree
  `d23d0323dfc7ba27eaa73a53d3e6a3bcf197a5a1`) before this addendum's
  docs-only commit; code commit `d1c4db2`, docs commit `ad4b2cc`, binding
  commit `5b9afd2`; 6 files vs slice 4, +846/−1.

Checks actually run on the rebased trees (Windows 11 x86_64, CPython 3.12.10,
MSVC 19.44.35229.0, CMake 3.31.12, Ninja 1.13.2; graph-only Release build,
upstream OFF, CUDA OFF; `git status --porcelain upstream/` empty and frozen
`upstream/` tree `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`):

- Slice 2: Ninja build exit 0; full graph-only CTest **45/45 passed** (21.80 s,
  exit 0); `python -B ci/test_standalone_gate.py` **66 tests OK**, `-O` **66 OK**;
  upstream immutable **40 tests OK**, 2 skipped; `check_upstream_immutable` PASS.
- Slice 3: Ninja build exit 0; full graph-only CTest **49/49 passed** (26.23 s,
  exit 0); gate **67 tests OK**, `-O` **67 OK**; upstream **40 OK**, 2 skipped;
  `check_upstream_immutable` PASS.
- Slice 4: Ninja build exit 0; full graph-only CTest **53/53 passed** (25.65 s,
  exit 0); gate **68 tests OK**, `-O` **68 OK**; upstream **40 OK**, 2 skipped;
  `check_upstream_immutable` PASS.
- Slice 5: Ninja build exit 0; full graph-only CTest **57/57 passed** (27.43 s,
  exit 0); gate **69 tests OK**, `-O` **69 OK**; upstream **40 OK**, 2 skipped;
  `check_upstream_immutable` PASS.

The slice 2–4 receipts above record their pre-rebase deliveries and remain in
history; the identities and check totals in this addendum describe the current
branches. Not executed on the rebased trees: full strict standalone gate,
Linux/macOS/sanitizer lanes, SDK, CUDA, Vulkan, Metal, corpus replay, decoder
or pixel oracle. Hosted checks on the rebased heads are recorded in the
issue/PR handoff after the push.
