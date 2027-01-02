<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Native Windows review receipt — PR #457 (issue #362)

## Result and source binding

Independent Windows x86_64 CPU/MSVC review of the Draft
[#457](https://github.com/louis-0hrs/HyperCine/pull/457) for
[#362](https://github.com/louis-0hrs/HyperCine/issues/362). This is a
read-only review receipt: it changes no source, test, CMake registration or
workflow, and it is not an acceptance, merge or readiness claim.

- Reviewed head `2600122c52d7828b4d1c7ebef69ef85da49db7d6`, tree
  `52698bfec9eb4b10f097b016c5f0e05862e59a58`, read back here by pull ref.
  Its single parent is the declared base
  `b5c8f528dc3102dd486602e108dbfc0ea2a97070`, which is an ancestor of
  current `main` `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea`.
- The branch delta against current `main` is exactly the three declared
  files. `git diff origin/main..HEAD -- upstream/` is empty; the frozen
  tree is `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`.
- The replacement lineage was re-derived here rather than trusted. All three
  reviewed blobs are byte-identical to the closed #455 head `80cfa4e7`:
  `src/cpu/wavelet_cpu.cpp` `0af9212a29f33c5bc14f5060ad65f2d10b1006f4`,
  `src/cpu/wavelet_cpu_bounds.h` `c55e737c9fe8152899564061d103376e22a59349`,
  `tests/test_wavelet_cpu_bounds.cpp` `a20a335fdd3571ae04477f9ffc8a5e04b45455ff`.
  The two commit trees are equal and `80cfa4e7` is not an ancestor of
  `2600122c`.
- The replacement commit's author and committer are the same established
  pseudonymous address that 11 of 60 sampled `main` commits use; the closed
  #455 commit uses a different address. No name or address value is
  reproduced here, and a full envelope audit of the earlier incident is not
  claimed.

## What was actually executed (native Windows)

Host: Windows 11 `10.0.26100` AMD64, 16 logical CPUs of a virtualized AMD
EPYC 7601 (`HypervisorPresent=True`), MSVC 19.44.35229.0, CMake/CTest
3.31.12, Python 3.12.10, Git 2.56.0.windows.2, real FFmpeg/ffprobe 9.0.2.
Generator
`Visual Studio 17 2022`, `Release`, CPU-only, upstream OFF, standalone ON,
tests ON, external decode required.

| Gate | Result |
| --- | --- |
| Configure and full Release build of the reviewed head | exit 0; two `C4477` warnings, both in the untouched `tests/test_scheduler_contract_195.cpp`; none in the reviewed files |
| `test_wavelet_cpu_bounds` executed directly | exit 0, both PASS lines, including the new exact-doubling and plane-extent line |
| Registered CTest `-R wavelet` | **7/7 PASS**, 29.79 s |
| Registered inventory at this head | **173 tests** |
| `ci/test_standalone_gate.py` | **46/46 OK** |
| `ci/check_upstream_immutable.py` | **PASS** at `837528ef…` |
| `ci/workflow_event_matrix.py` | **OK** — 7 workflows, 8 events, 66 job instances, 15 rules |
| Full strict serial Release CTest at this head | **173 registered, 171 passed, 2 CTest timeouts** (`test_vc5_synthetic_ledger`, `test_vc5_synthetic_ledger_optimized`, each at exactly 120.1 s), 1936.63 s |

The two timeouts are in modules this PR does not touch
(`git diff b5c8f528..2600122 -- tools/vc5_synthetic_ledger.py
tests/test_vc5_synthetic_ledger.py` is empty), and they are a property of the
PR's base, not of the change:

| Tree | `tests/test_vc5_synthetic_ledger.py` |
| --- | --- |
| Reviewed head (base `b5c8f528`) | timed out under the CTest 120 s property |
| PR base `b5c8f528`, run directly | **2 errors of 10 in 123.34 s** (its synthetic packet child exits 1) |
| Current `main` `a627ca3` (contains #451) | **10/10 OK in 89.99 s** |

So the ledger timeouts are the base's unbounded ledger cost that #451
repaired on `main`; a forward merge removes them. No test in this PR's scope
failed, and no failure was caused by the reviewed diff.

The six boundary comparisons in `src/cpu/wavelet_cpu.cpp` are textually
identical before and after the extraction (`height > int_max / 2`,
`width > int_max / 2` and the two 2D comparisons become
`CpuDimensionDoublingOverflows(...)` with the same `>`); `CpuPlaneExtentFits`
is moved verbatim from the anonymous namespace into the new header. Runtime
equality on MSVC follows from the identical expressions; the separate
Linux boundary-driver comparison recorded on the PR remains Linux-scoped.

## Mutation controls

Nine single-rule mutants, each applied to this disposable worktree, rebuilt,
executed and restored byte-identically (`git status --porcelain` empty
afterwards; the restored build re-ran green).

| Mutant | Result |
| --- | --- |
| `CpuDimensionDoublingOverflows`: `>` → `>=` | **caught** — `doubling cap must be accepted` |
| `CpuPlaneExtentFits`: `rows - 1 <=` → `<` | **caught** — `plane extent cap must be accepted` |
| `CpuPlaneExtentFits`: exclusive extent condition dropped | **caught** — `plane extent cap + 1 must overflow` |
| `CpuPlaneExtentFits`: always true | **caught** — `plane extent cap + 1 must overflow` |
| Forward 2D: LL preflight call removed | **caught** — `malformed call was not rejected` |
| Forward 2D: all five preflight calls removed | **caught** — `malformed call was not rejected` |
| Inverse vertical: doubling call removed | **SURVIVED** — suite green |
| Inverse horizontal: doubling call removed | **SURVIVED** — suite green |
| Inverse spatial 2D: both doubling calls removed | **SURVIVED** — suite green |

The surviving mutants are the coverage limit of this receipt. The three
inverse doubling guards are the call sites the original `#362` UBSan report
was reproduced at. In a non-sanitizer build their removal is not observable:
the wrapped `2 * dimension` is negative for every `int` above the cap, so
`CpuPlaneExtentFits` still refuses the geometry and `Rejected` still sees
`HYPERCINE_INVALID_ARGUMENT` with zero allocations. Discrimination for these
three call sites therefore rests on the repository's sanitizer lane
(`UBSAN_OPTIONS: halt_on_error=1` in `.github/workflows/ci-standalone.yml`)
and on the pre-existing cases the test file itself labels
"Original UBSan reproductions". That lane was **NOT_RUN** here: this host has
no clang or UBSan runtime and no POSIX environment. A native Windows Release
receipt like this one cannot confirm that the inverse guards are still wired.

## Hosted state at the reviewed head

The pull-ref head has 10 check runs: 9 `success` and one `skipped`. The
skipped job is the push-branch duplicate of the installed Windows privacy
hooks, skipped by the workflow's own guard. The successful jobs cover the
Standalone matrix (Windows MSVC x64 Release, Linux x64 Release, Linux x64
ASan/UBSan), the Windows MSVC CPU-only build and tests, the Linux CUDA-ON
compile-only build with its negative inventory controls, and both publication
privacy runs.

The Windows jobs' own logs, read here at the merge checkout `0e6a227` (the
reviewed head merged into `e76f8883`), report **173/173 PASS in 360.28 s**
(Standalone Windows) and **103/103 PASS in 325.12 s** (CPU-only). The Linux
ASan/UBSan log reports **173/173 PASS in 443.12 s**. These are the jobs' own
inventories on that merge tree, not a fresh run of the branch head, and not a
claim about current `main`, which is five commits ahead of `e76f8883`.
`scalar_original_stage_replay`, the macOS matrix and the Python compatibility
jobs do **not** appear among this head's check runs, so they are `NOT_RUN`
here, not green.

## Limits

This receipt is a review of a validation/CPU-boundary extraction. It is not
SDK, codec, pixel, GoPro, SMPTE VC-5, CUDA, Metal or Vulkan qualification,
and it establishes no performance or conformance result. The private Windows
SDK corpus, direct NEON entry points and the native sanitizer lane are
`NOT_RUN`. No merge, Ready transition, release or force-push was performed.
