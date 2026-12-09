<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Frozen reference and CUDA trigger gates — native Windows acceptance (Issue #363)

## Result

**Native Windows control acceptance of the merged implementation: PASS.** The
frozen upstream verifier, its guardrail suite, the routing evaluator and the
routing/capability tests all run natively, not through model stand-ins. The full
strict SDK-free CTest lane on the same tree is **171/173: the two ledger entries
time out at their registered `TIMEOUT 120`, and no other test fails.**

| Control | Native Windows result |
| --- | --- |
| `ci/check_upstream_immutable.py` | **PASS** — pinned tree `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`, 222 files, 10.0 s |
| `ci.test_upstream_immutable` (normal) | **27 run / 25 pass / 2 platform-inherent skips**, 76.4 s |
| `ci.test_upstream_immutable` (`-O`) | **27 run / 25 pass / 2 platform-inherent skips**, 78.0 s |
| `ci/workflow_event_matrix.py` | **PASS** — 7 workflows, 8 events, 66 job instances, 15 rules, 1.2 s |
| `ci.test_workflow_event_matrix` + `ci.test_runner_capability` (normal) | **63/63 pass**, 2.2 s |
| same pair in `-O` | **63/63 pass** |
| CTest `upstream_immutable` (#27) | **PASS**, 6.96 s |
| CTest `upstream_immutable_guardrails` (#28) | **PASS**, 78.26 s |

The two skips are properties of the platform, not of the verifier:
`test_assume_unchanged_cannot_hide_executable_mode_drift` needs native POSIX
executable bits, and `test_ignorecase_cannot_hide_a_distinct_extra_file` needs a
filesystem that can store two case variants of one name. Both are reported as
`SKIP`, never as `PASS`; the executable-mode branch is additionally inert under
`core.filemode=false`, which is the native Windows default.

## The full gate is not green, and this receipt does not call it green

173 registered, **171 passed, 0 errors, 0 skipped, 1904.51 s**. The two failures
are `test_vc5_synthetic_ledger` (#16) and `test_vc5_synthetic_ledger_optimized`
(#17), both **`TIMEOUT` at exactly 120.06 s** — no assertion failure and no
`ERROR`. The same suite executed directly, outside the registered budget, is
**10/10 OK in 123.74 s**, which is above that budget on this host. The budget
is deliberately unchanged here: it is the measured decision owned by the #456
lane, and a test-only bump does not belong in this acceptance receipt. Both
entries time out on the unmodified `main` tree too, so they are this host's wall
clock and not a #363 or documentation effect.

## Where this came from

The merged receipt [frozen_reference_gates_363.json](frozen_reference_gates_363.json)
records `"native_windows": "NOT_RUN"`. [#368](https://github.com/louis-0hrs/HyperCine/pull/368)
listed native Windows/PowerShell acceptance as the remaining open item for this
issue. This receipt closes only that acceptance gap: it adds no verifier,
routing or CMake change, because the merged implementation needed none.

## Source binding

The tested tree is untouched `main` `b5c8f528dc3102dd486602e108dbfc0ea2a97070`.
The [machine-readable receipt](frozen_reference_gates_363_windows_20261209.json)
binds the ten implementation, test, workflow and build files by SHA-256; their
fingerprints were identical before and after every run. These two documentation
files were added afterward and bind no source change. The original SDK remains
unchanged: `HEAD:upstream` is the 222-file tree
`837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`, the root tree of original commit
`11574d0295771edccadd17af14af74a539f924c7`.

## Native RED/GREEN controls

Run from a disposable `--shared` clone of the tested tree, so the repository
itself was never modified. Every mutation is reverted before the next one, and
the last row re-verifies the restored tree.

| Mutation in the disposable clone | Result |
| --- | --- |
| committed byte change inside `upstream/` | **REJECTED** — `committed upstream tree differs from the frozen SDK` |
| staged-only change, nothing committed | **REJECTED** — `upstream index differs from the frozen SDK` |
| untracked file inside `upstream/` | **REJECTED** — `upstream worktree contains untracked files` |
| file hidden by an `info/exclude` pattern | **REJECTED** — `upstream worktree contains untracked files` |
| non-newline worktree byte change | **REJECTED** — `upstream worktree bytes differ from the frozen SDK` |
| restored tree | **PASS** — same pinned tree |

The committed-change row is the actual defect this issue described: a plain
working-tree/`HEAD` comparison accepts it because the checkout is clean. It is
rejected here natively, on Windows, by the merged verifier.

A cloning accident also produced a useful native observation: the first clone
materialized two `upstream/Example/*` files with CRLF line endings, so they
differed from their LF blobs, and the verifier still returned **PASS**. That
confirms the explicit newline-only allowance natively — it is not inferred from
POSIX runs. Any non-newline byte difference, as the last-but-one row shows,
still fails.

## Not claimed

- No conformance, pixel, GoPro, SMPTE VC-5, codec or performance result.
- No macOS or native GPU execution; CUDA remains compile-only and was not run
  here. Only the SDK-free standalone configuration was configured, built and
  tested.
- The hosted Actions checks for this documentation head are **NOT_RUN**, not
  green; no dispatch or rerun was requested.
- No PowerShell-specific defect was found or fixed: every control ran through the
  same `git` and `python` entry points the workflows use on Windows runners.
- No merge, Ready transition or release.
