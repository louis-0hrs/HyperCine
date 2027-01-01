<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# RCA-160 tree status bound to the frozen upstream verifier — Issue #363

## Gap

`python-compat` runs `tests/test_rca160_all_channel_contract.py` whenever
`upstream/**` changes, and that suite pins `report["upstream_tree"] == "clean"`.
The report answered the question with `git status --porcelain upstream/`, which
is empty for a change that was committed. A rewritten SDK therefore still
printed `upstream/: clean`, and the job that exists to notice reference drift
accepted it. `ci/check_upstream_immutable.py` already compares the committed
tree against the pin, the staged index and the materialised bytes, but this
report never called it.

## Change

`tools/rca160_all_channel_contract.py` now asks that verifier:
`upstream_status(repo=REPO)` calls `verify_upstream()` instead of reading
`git status`. `clean` therefore means the committed tree, the index and the
worktree bytes were accepted. Any verifier refusal is reported as `dirty`,
including a host where Git cannot run; the verifier hides Git output because it
can carry local paths, so the coarse status stays in the report rather than that
message. Only a failure to load the verifier itself is `unknown`. The pin and
its 222-file inventory keep one definition in the repository; this report adds
no second copy, and it writes no bytecode next to the verifier.

The status is recomputed on every `validate()` call. No result is cached, so a
mutation applied to the tree in the same process cannot be masked by an earlier
`clean`. The cost is the verifier's own tree/index/worktree pass: on this host
the focused suite moved from 63 s (15 tests) to 179 s (18 tests) in normal
Python and 181 s under `-O`.

`FrozenTreeBindingTests` records the pristine tree of each temporary Git
fixture and supplies that pin only to the real verifier in the test. The report's
status function returns `clean` before any change. A committed modification and
addition still answer `clean` in the removed porcelain probe, while the same
pinned fixture answers `dirty` in the report. Staged drift and worktree-only
drift each return `dirty` and return to `clean` after restoration in the same
process. Unavailable Git or an unavailable verifier keeps the status non-clean
without printing the underlying diagnostic. The separate real-tree control uses
the production pin.

## Evidence at the original PR head

Host: Windows 11 Pro `10.0.26100`, x86_64, Python 3.12.10, CMake/CTest 3.31.12,
MSVC 19.44, FFmpeg 9.0.2; CUDA, Vulkan and Metal off. Base `main`
`06faeb084c2600839c7c0929a9c3a3897c03805c`.

| Check | Result |
| --- | --- |
| `tests/test_rca160_all_channel_contract.py` | 18 tests, 0 failures, 179.17 s |
| same under `python -O` | 18 tests, 0 failures, 181.31 s |
| committed-drift clone, `git status --porcelain upstream/` empty | `ScopeTests` fails: `'dirty' != 'clean'` (5 tests, 1 failure, 26.48 s) |
| same clone with `upstream_status` reverted to the porcelain probe | `ScopeTests` passes (2 tests, 5.94 s) |
| first clone restored to this change | `ScopeTests` fails again (2 tests, 6.89 s) |
| full serial strict CTest (`-j1`, Release, 181 registered) | **181 passed, 0 failed, 0 test-level skips**, exit 0, 2087.68 s; `test_rca160_all_channel_contract` 18/18 in 166.86 s |

The serial summary reports no skipped CTest test; `compat_qualification_matrix`
keeps its 18 host-gated unittest skips inside a passing test, which are not
CTest skips.

The drift clone is a shared clone of the tested worktree; the only change
committed there is a synthetic comment appended to `upstream/Codec/image.h`
(tree `dc13466d…`), so its `upstream/` worktree is clean while the committed
tree is not the pin. That clone exists only to run the control; no repository
`upstream/` file was modified.

## Boundaries

This is the `S1` slice of the issue's plan and nothing else: no workflow
trigger change (`S3`), no Standalone preflight (`S2`), no pin cross-test
(`S4`), no token or scope change. No codec, decoder, pixel, GPU, macOS,
GoPro/SMPTE VC-5 or performance result is claimed; no private corpus is read.
The verifier's own 222-file check and its CRLF exception are unchanged. Hosted
CI for the head is reported separately after the push; the Python 3.9 matrix
runs only on hosted runners.
