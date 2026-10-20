# Independent review — fail-closed CUDA submission (PR #187)

- **Date:** 2026-10-19
- **Target:** PR #187, code SHA `7ed4a82ed97598454c2680bd264dedf259e6e7dc`; branch head `f6c04f2dea65ed412994a8a873b459291baae57e` is docs-only and was not re-tested
- **Issues:** #187, #38
- **Verdict:** no blocking defect found in the changed fail-closed code
- **Platform of this review:** Windows x86_64 (supplementary CUDA sm_52). This is **not** a Linux A2 qualification and does not close the open #38 gate.

## Scope and cleanliness

A detached worktree was created at exactly `7ed4a82`. `git status --porcelain` was empty and
`git diff HEAD -- upstream/` was empty. Nothing was pushed, merged or edited on the owner's branch.

The review covers `66dc0b9..7ed4a82`:

- `src/cuda/decode_phase2e_pipeline.cu` — submission wrappers, first-error storage, slot acquisition
- `src/cuda/decode_color_cuda.cu` and `include/hypercine/decode_color_cuda.h` — optional launch result
- `include/hypercine/research/decode_phase2e.h` — failpoint and accessor declarations
- `src/cuda/decode_inverse_stub.cpp`, `src/cuda/decode_phase2e_stub.cpp` — non-CUDA stubs
- `tests/CMakeLists.txt`, `tests/test_decode_phase3b2a_failclosed.cpp` — test registration and cases

## Verified properties

1. **Exact attribution.** Every checked submission on the inverse DAG, both blocking modes and
   progressive FIELDPLUS goes through `SubmitStreamWait` / `SubmitEventRecord` /
   `SubmitMemcpyAsync` / `SubmitLaunchResult`. With no hook installed these are exact
   pass-throughs. `LaunchYuv422ToBgra8()` now returns its own `cudaGetLastError()` result through
   an optional out-parameter instead of consuming it before the caller reads it.
2. **First error wins.** `NoteCudaFailure()` stores the first non-success value with a CAS and
   only mirrors it to the test accessor when it wins the CAS. Slot acquisition resets both the
   error and the hook, so a recovered slot cannot inherit previous-frame state.
3. **Fail-closed publication.** Every failure path either calls `AbandonSlot()`, which
   synchronizes all slot streams, clears the ticket and marks the slot `Failed`, or is caught by
   the pre-publication `CudaFailurePending()` check. No reviewed failure path returns a published
   ticket.
4. **No stale completion.** `PollDecode` and `WaitForDecode` check `CudaFailurePending()` before
   trusting `ev_ready`, so a reused event object cannot report completion for a ticket carrying a
   submission error.
5. **Success path unchanged.** Event and copy ordering is identical with a null hook, and the
   inert-hook case asserts an identical BGRA hash.

## Non-blocking observations

1. **Untested wired failpoint.** `TestCudaSubmitSite::DagFrameErrorCopy` has no negative case.
   The copy is gated by `GpuIndex()`, which is true only in `Phase2FAGpuIndexBatch`; the new test
   uses `Phase2EFullOverlap` and `Phase2DFrameBarrier` only. The PR's case list does not claim
   this site, but it is the one changed DAG site without coverage.
2. **Injected failure on a published ticket does not model abandonment.** It leaves queued GPU
   work in flight. `PollDecode` marks the ticket `Failed` without synchronizing, and
   `ReleaseOutput()` synchronizes only while the status is `Pending`. Reuse then relies on stream
   ordering and on not rewriting pinned host staging buffers before the previous async copies
   execute. The current sequential cases are deterministic; a future test that injects and
   immediately reuses the same slot should either synchronize on release of a `Failed` slot or
   document the constraint.
3. **The error accessor is implementation-global.** `last_submit_error` is reset at the start of
   each `QueueDecodeParsed` / `QueueDecodeFieldPlusParsed`. Concurrent queue calls on different
   slots would clobber what `GetTestLastCudaSubmitError()` reports, and the early invalid-input
   return leaves the previous value in place. The 18 cases are single-threaded, so their
   assertions are valid; the accessor is not per-slot evidence under concurrency.
4. **Diagnostic reason is empty for pure submission failures.** `NoteCudaFailure()` also sets
   `has_error`, so a DAG submission failure prints `Phase 2E Indexing Failure: ` with no reason.
   The exact error is persisted but not surfaced. Pre-existing behavior; now that the exact error
   is available it could be printed.
5. **Poll/Wait fast-path difference.** `PollDecode` returns `Complete` from the status fast-path
   without re-checking `CudaFailurePending()`, while `WaitForDecode` re-checks it. Production
   submission errors are recorded before publication and abandon the slot, so this is not
   reachable production behavior; under the injection seam, injecting into an already-completed
   ticket would make Poll report `Complete` and Wait report failure.

## Supplementary execution — Windows CUDA sm_52

This execution is additional Windows evidence. It is distinct from the RTX 4090 Windows matrix
recorded by the implementation owner and is not a substitute for the Linux A2 gate.

| Item | Value |
| --- | --- |
| OS | Windows 11 Pro x86_64 |
| GPU | NVIDIA Tesla M4, 3,840 MiB, sm_52 |
| Driver | 582.78 |
| CUDA | 12.8.93 |
| Compiler | MSVC 19.44.35207 |
| Build | Ninja, Release, `HYPERCINE_ENABLE_CUDA=ON`, `HYPERCINE_BUILD_BENCHMARKS=OFF`, `CMAKE_CUDA_ARCHITECTURES=52` |
| GPU precondition | 10 MiB used, 0 % utilization, no compute processes before and after |
| CTest selection | `test_decode_phase3b2a_failclosed`, `_temporal`, `_reconstruction` |
| CTest result | **3/3 passed**, 0 failed, 0 skipped, 13.23 s, exit 0 |
| `failclosed` binary | exit 0; 18 negative cases plus inert-hook parity and slot recovery all PASS; no SKIP |
| Determinism | three consecutive runs produced byte-identical output (SHA-256 `e386af5323628fb06319411d34f77dc87154c1a21ff89b3915946681eee58395`) |
| Executable SHA-256 prefix | `5ebc4d523cab476f` |

Sanitized machine-readable evidence:
`benchmarks/results/issue187_failclosed_independent_review_windows_sm52_20261019.json`.

## Limits and open gates

- The failpoints are synthetic host-side injections. They do not reproduce a real failed CUDA
  driver or API callback, and this run was not sanitizer-instrumented.
- Not performed here: Linux A2 native CTest and the 12 tool × target Compute Sanitizer matrix,
  host-ASan (reported by the Windows owner at this SHA), external real GOP-2 1080p/4K golden
  parity (#189), and any benchmark or throughput measurement.
- **Open gate:** the Linux A2 owner must run exactly one uncontended full CUDA CTest at
  `7ed4a82`, including the newly registered `test_decode_phase3b2a_failclosed` (report real
  skipped counts; none are expected), then the 12 tool × target sanitizer matrix at the same SHA.
- PR #187 remains Draft/HOLD. No merge, release or protected-`main` integration is implied by
  this review.

## Reproduction

```sh
cmake -S . -B <build-dir> -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_ENABLE_CUDA=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DCMAKE_CUDA_ARCHITECTURES=52
cmake --build <build-dir> --target \
  test_decode_phase3b2a_failclosed \
  test_decode_phase3b2a_temporal \
  test_decode_phase3b2a_reconstruction
ctest --test-dir <build-dir> --output-on-failure \
  -R "test_decode_phase3b2a_(failclosed|temporal|reconstruction)"
```

The `failclosed` test takes the repository root as its only argument and returns 77 when no CUDA
device is present.
