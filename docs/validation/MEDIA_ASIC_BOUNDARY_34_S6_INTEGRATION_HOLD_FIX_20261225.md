# Issue #34 S6 — fixed-function video-ASIC boundary integration-HOLD fix receipt

Date: 2026-12-25 (UTC). Lane: Windows x86_64 CPU/Python (scheduled
`wochentags` run; continuing the IN_PROGRESS claim at
[#34 comment 8060607443](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-8060607443)).
Scope: only the integration HOLD on Draft
[#727](https://github.com/louis-0hrs/HyperCine/pull/727) at head
`df8566e8b498c57a336023955c99093e8bc166cc` (independent integration review of
2026-12-24T15:02:41Z). No new branch, no new PR, no production codec, backend or
`upstream/` change.

## Finding reproduced before the fix

After restoring the four benchmark files to `main`'s wording on `df8566e8`, the
unchanged guard reported four file findings
(`benchmarks/public/README.md`, `RESEARCH.md`, `generate_leaderboard.py`,
`m2-speed.md` under `videotoolbox:VideoToolbox`) and the contract failed 1 of
14 tests. The forward merge had reworded harmless mentions of the product name
to "Apple VT" only to pass the raw-byte scan.

## What changed

1. **Benchmark wording restored.** `benchmarks/public/README.md`,
   `benchmarks/public/RESEARCH.md`, `benchmarks/public/generate_leaderboard.py`
   and `benchmarks/public/m2-speed.md` are byte-identical to the merge base
   (`3ed13a23`) and to `origin/main`; they no longer appear in the PR delta.
   No existing evidence was rewritten to satisfy the scan.
2. **Exact-text documentation/renderer allowance.** The boundary record adds a
   `documentation_mentions` list and the architecture page adds a matching
   `asic-prose` block (six rows across the four benchmark files). Each row
   names one repository-relative path under a scanned root, one declared family
   and identifier, and one exact case-sensitive string. The guard masks that
   exact string in that exact file only, and only for the identifier it
   contains; every other occurrence in the same or another tracked file
   remains a finding. Validation refuses an undeclared family or identifier,
   a snippet lacking its identifier or containing another declared identifier,
   a malformed or out-of-root path, duplicates, and doc/record disagreement.
   A listed string that is no longer present in its file raises a stale-mention
   failure, and the repository scan fails closed when a listed path is not a
   scanned tracked file.
3. **Scan scope made explicit.** No file type or directory is excluded:
   production and compiled inputs, executable benchmark and tool sources,
   Python files and build wiring beneath `src/`, `include/`, `tools/` and
   `benchmarks/` remain scanned as raw bytes. The mandatory identifier
   inventory, paired-deletion, missing/substituted root, symlink, chunk
   boundary and compiled-input controls are unchanged.
4. **Controls.** Test count 14 → 19. New tests: benign benchmark prose and
   renderer label mentions pass; planted ASIC API/code use in a benchmark
   source, in the allowlisted generator file (an extra `import VideoToolbox`),
   in a benchmark build file and in a tool source still fails; a stale mention
   and an unlisted relocated mention fail; the repository scan binds every
   mention to a tracked file; doc/record agreement and all mention validation
   errors are refused. The existing compiled-input repository fixture runs
   with a mention-free record copy so it stays focused on tracking and compiled
   inputs.

## Exact identities

- Branch: `test/issue34-s6-asic-boundary-20261223`; prior PR head / parent
  `df8566e8b498c57a336023955c99093e8bc166cc`, tree
  `c75dfb614c0d46458bc21bcc961f0c9e795f97ba`.
- Merge base / current `origin/main` at read-back:
  `26c6d376307a63694289fa2a381783b7d1d6bef8`; branch merge base
  `3ed13a2316d742259fdac11d161f25d972f02c13`.
- Code commit (tested head):
  `2eeb550cf6cbc462552a2141d0cc877a00a4dcc5`, tree
  `35285811ac378f990945b37021d4e8db2c5fffcd`; eight files, +382/−18; author
  and committer `hypercine-agent`. This receipt is a docs-only commit on top.
- `git diff 3ed13a2..2eeb550 -- upstream/` is empty and
  `git status --porcelain upstream/` is empty.
- Changed files (SHA-256 over the working file / Git blob):
  - `tests/test_media_asic_boundary.py`:
    `e6d4b2fef027a78ecd1892558f257fb247b2f7b985ceac87ec3b31a6c5516727` /
    `319028c10bd9e8bd5686f05dcd9f53684b86d78c`
  - `tests/compatibility/asic-boundary.json`:
    `95b5f1b9a947e34b2e17f4f3a543e0f4b72dc4d81c6fecef0c5f563b230ec72c` /
    `de7fa3c3e1aad266290e516f318aa0461a5f3953`
  - `docs/architecture/MEDIA_ASIC_BOUNDARY.md`:
    `ea42342c02d5a871f2a388bf9c9112d399411c809d4fb037a174a20df9372c88` /
    `1922b72e3227a7a0f5bab0e3252e33c651f4b005`
  - `tests/compatibility/README.md`:
    `add259fdd802af6ebd694412e81feb7d078c4a86a68113902de544fd601ad004` /
    `8460fd359f8791f3bfe3192d4e94fc4639a6ebd5`
  - Restored to merge-base wording (blobs): `benchmarks/public/README.md`
    `204c9978e0ec7166e65f1d508ab7e90ea15c8e0f`, `RESEARCH.md`
    `f489b408a325e42a8f3b13ffd814f3cc7710bf40`, `generate_leaderboard.py`
    `67a2f47b50a7dca18559009a1976cd7664f1ce50`, `m2-speed.md`
    `05c8895b0e7fa6aaf661b40c7fba82ddc41cafb2`.

## Tests on exact head `2eeb550` / tree `3528581`

Windows 11 Pro x86_64, 16 logical CPUs, CPython 3.12.10, CMake/CTest 3.31.12,
Ninja, FFmpeg with external decode required, standalone ON, upstream OFF,
tests ON, benchmarks OFF, CUDA/Metal/Vulkan OFF, Release; build directory
outside the repository (short path).

- `python -B tests/test_media_asic_boundary.py`: **19/19 OK**, 13.68 s;
  `python -B -O tests/test_media_asic_boundary.py`: **19/19 OK**, 13.57 s.
- `python -B ci/test_standalone_gate.py`: **73 tests OK**, 22.96 s.
- `python -B generate_leaderboard.py --check` from `benchmarks/public/`:
  exit 0 on the restored benchmark files.
- Revert control: restoring `m2-speed.md` to the `df8566e8` "Apple VT"
  wording made 2 tests error with
  `stale ASIC documentation mention: benchmarks/public/m2-speed.md:videotoolbox:VideoToolbox`;
  the file was restored to merge-base wording before the final runs.
- Causal mutations of the new rules (source mutated, suite run, restored,
  SHA-256 identical before and after, clean rerun exit 0):
  - M1 disable mention masking → exit 1: benign-prose, planted-use,
    repository-clean, tracked-binding and stale/unlisted tests red.
  - M2 blanket-exclude the `VideoToolbox` token → exit 1: mandatory inventory,
    planted-use, tracked-binding and stale/unlisted tests red.
  - M3 disable the stale-mention check → exit 1: stale/unlisted test red.
  - M4 skip `benchmarks/` in the scan → exit 1: planted-use, planted-identifier,
    tracked-binding and stale/unlisted tests red.
  - M5 disable the repository tracked-path check → exit 1: tracked-binding test
    red.
- Prior controls re-proved effective on the changed guard: disabling the
  mandatory inventory (M6), missing-root fail-closed (M7), skipping compiled
  inputs (M8), skipping symlinks (M9) and removing chunk overlap (M10) each
  turned its intended test red; restored file SHA-256 identical.
- Full serial strict standalone gate (`ci/run_standalone.py --build-dir <build>
  --system Windows --machine x86_64`, `HYPERCINE_STANDALONE_CTEST_JOBS` unset):
  **PASS, 210 registered / 210 passed / 0 failed / 0 skipped**,
  `ctest_parallel_jobs: 1`, total real **2755.76 s**, exit 0;
  `scalar_original_stage_replay: NOT_RUN`; `windows_binaries: NOT REQUIRED:
  versioned manifests/fixtures; optional NAS corpus is separate`. Inside the
  gate `media_asic_boundary_contract` passed 14.12 s and
  `media_asic_boundary_contract_optimized` 13.72 s.
- Artifact digests (kept outside Git): `standalone-gate.json`
  `64f9c1e83dda1dc9ab8faf2a9c9b960ad02ea1696dd2c12d9dfc4809ea80bc9c`,
  `registered-tests.json`
  `7c750853a917971a2e27873b5807b6f2704b04e32e0cff2a497f85ea2f4f6ff4`,
  `standalone-results.xml`
  `b5d0278b46a85b89ebc25b02f43d54e443e4408885e48cf796453b4dce94b9ca`,
  gate log
  `0706ff2dedef8238bf82cf52c6ceed980fc46a11850e58a930a8b7e7bcafc2b0`.
- Privacy guard passed for `--staged`; pre-commit and pre-push hooks passed on
  `2eeb550`.

## Limits and next action

Still a negative static-text boundary, not an ASIC execution, product
qualification, quality result or SMPTE VC-5/GoPro conformance claim. The
exact-text list is deliberately narrowed to the existing harmless wording of
the public benchmark tables and the leaderboard renderer; any new or changed
mention needs a record/doc edit and review. Linux x86_64 local replay was
**NOT_RUN** on this Windows lane. Hosted checks must finish on the pushed head
(including this docs-only receipt) before merge consideration.

Next action (one). Independent exact-head review of the corrected Draft
[#727](https://github.com/louis-0hrs/HyperCine/pull/727) at code head `2eeb550`
/ tree `3528581` plus this docs-only receipt, and the hosted conclusion on the
pushed head; keep Draft, no merge or Ready transition before that review.
