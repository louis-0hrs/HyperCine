# Issue #34 S6 — fixed-function video-ASIC boundary review-fix receipt

Date: 2026-12-24 (UTC). Lane: Windows x86_64 CPU/Python (scheduled
`wochentags` run; continuing the IN_PROGRESS claim at
[#34 comment 8020352882](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-8020352882)).
Scope: only the two open HOLD findings of the independent S6 review on Draft
[#727](https://github.com/louis-0hrs/HyperCine/pull/727) at head
`d0bb6b56b4986a085c88a8ebcf1d852db709b3d2` ([review
6488754238](https://github.com/louis-0hrs/HyperCine/pull/727#pullrequestreview-6488754238)).
No new branch, no new PR, no production codec or backend change.

## Findings reproduced before the fix

On `d0bb6b5` with the unmodified contract:

- Removing `av1_nvenc` from **both** the architecture doc block and
  `tests/compatibility/asic-boundary.json` still passed `load_boundary`:
  `FINDING1_FAIL_OPEN: paired deletion accepted`. `validate_record` required
  only a non-empty identifier list, and `load_boundary` only compared the two
  editable representations.
- A fixture root missing `include/`, `tools/` and `benchmarks/` returned
  `[]` from `scan_tree` (`FINDING2_MISSING_ROOTS_RESULT: []`), and a symlink
  under `src/` was silently skipped while its target was scanned
  (`FINDING2_SYMLINK_RESULT: [('src/target.c', 'nvenc', 'NV_ENC_')]`).
  The repository scan walked arbitrary on-disk files rather than the
  documented tracked text.

## Exact identities

- Base `main` observed: `5179ac72da776a35b9171cc4d56ea5d062d1294b`; branch
  creation base from the first S6 receipt:
  `5492a247d15d934f90261c96dc967dff8ba46770`.
- Branch: `test/issue34-s6-asic-boundary-20261223`; parent / prior PR head
  `d0bb6b56b4986a085c88a8ebcf1d852db709b3d2`, tree
  `ac0f43cbb29ec8b5713f2437e263dd741ac95498`.
- Code fix commit (tested head):
  `da999a2fb8327c51d93ddb4d98d7bda93c2037a8`, tree
  `b87e83382c195ac1e9fdf2323347505698b132ea`; three files, +341/−29; author
  and committer `hypercine-agent`. This receipt is a docs-only commit on top.
- `git diff 5492a24..da999a2 -- upstream/` is empty and
  `git status --porcelain upstream/` is empty.
- Files (SHA-256 over the working file / Git blob):
  - `docs/architecture/MEDIA_ASIC_BOUNDARY.md`:
    `9d522bcb128954c6338c866034169d6eac43b7ec597a8a4ae81efc05af60558f` /
    `0eed0405da8bd62de2ccc787ced6c7128f0ec958`
  - `tests/compatibility/README.md`:
    `e5db2ee794293662c0f3edcec307ab90437d1d71a04a723bbfe1eec782ed56d0` /
    `bc20795dee96724d5b3d691092402995699c4c97`
  - `tests/test_media_asic_boundary.py`:
    `3bd6009723d7f6f37a1d475fb4ece85ed8ed863d506906ca5d67b028c5c0489f` /
    `8f9937ebcf1315fbd53bfeb714e4c685f4cdc62e`

## What changed

1. **Mandatory inventory pinned independently.** `REQUIRED_IDENTIFIERS` in
   `tests/test_media_asic_boundary.py` pins 26 mandatory tokens
   (`nvenc` 6, `amf` 7, `vpl` 8, `videotoolbox` 5). `validate_record`
   rejects any family missing a mandatory token (`ASIC family missing
   mandatory identifier: <family>:<token>`). Additive identifiers remain
   allowed when the doc and record agree, and are scanned. The doc and
   compatibility README state the pin and the additive policy.
2. **Paired-deletion and planted-token controls.** For every mandatory token
   the contract removes it from **both** the record and the doc block,
   requires `validate_record` and `load_boundary` to raise `mandatory
   identifier`, requires a doc-only removal to raise `disagree`, restores the
   shipped boundary and plants the token in a synthetic fixture, requiring
   exact detection `('src/probe.c', <family>, <token>)`.
3. **Fail-closed roots and symlinks.** `checked_scanned_root` raises for a
   symlink scanned root, an absent root and a non-directory root in both
   fixture and repository scans. Symlink files and directories under a
   scanned root raise instead of being skipped; symlink path components and
   non-regular tracked entries are refused.
4. **Explicit scan policy.** `scan_repository` verifies the scan root is the
   Git worktree top level, lists exactly the Git-tracked files under
   `src/`, `include/`, `tools/`, `benchmarks/` with `git ls-files -z --`,
   and scans them as raw bytes with no extension or text filter, so a tracked
   compiled/binary input is scanned. Untracked working-tree files are outside
   the documented policy. Synthetic fixtures scan every regular file under
   explicitly required fixture roots with the same raw-byte scanner.
5. Test count 8 → 14. New controls: `test_every_mandatory_identifier_is_pinned`,
   `test_additive_identifier_must_match_and_is_scanned`,
   `test_missing_or_substituted_roots_fail_closed`,
   `test_symlink_entries_are_refused_not_skipped`,
   `test_repository_scan_is_tracked_and_scans_compiled_inputs`,
   `test_repository_scan_refuses_non_git_root`. No CMake/CI registration
   change; both existing CTests and the 142-binding strict inventory are
   unchanged.

## Tests on exact head `da999a2` / tree `b87e833`

Windows 11 Pro x86_64, 16 logical CPUs, CPython 3.12.10, MSVC 19.44,
CMake/CTest 3.31.12, Ninja 1.13.2, FFmpeg 9.0.2, standalone ON, upstream OFF,
tests ON, benchmarks OFF, CUDA/Metal/Vulkan OFF, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`
with the locally configured FFmpeg/ffprobe named by `HYPERCINE_FFMPEG_EXECUTABLE` /
`HYPERCINE_FFPROBE_EXECUTABLE` (values not published), Release; build
directory outside the repository (short path).

- Configure exit 0; incremental build reported `ninja: no work to do`
  (only Python test and architecture documentation changed).
- Direct `python -B tests/test_media_asic_boundary.py`: **14/14 OK** (8.57 s);
  `python -B -O tests/test_media_asic_boundary.py`: **14/14 OK** (8.14 s).
- `python -B ci/test_standalone_gate.py`: **73 tests OK** (24.20 s).
- Focused `ctest -C Release -R "media_asic_boundary|compat_qualification|backend_capability"`:
  **8/8 passed**, 246.08 s; `media_asic_boundary_contract` 8.45 s,
  `..._optimized` 8.13 s; `compat_qualification_matrix` 106.53 s and
  `..._optimized` 120.16 s; `compat_qualification_committed_matrix` 1.44 s;
  the three `backend_capability_*` tests 0.34–0.47 s.
- Causal mutations (source mutated, suite run, restored to the original
  content, clean rerun exit 0 and hash identical):
  - A disable mandatory-inventory check → exit 1, failed
    `test_every_mandatory_identifier_is_pinned`.
  - B silently continue on non-directory/missing roots → exit 1, failed
    `test_missing_or_substituted_roots_fail_closed`.
  - C skip symlink entries instead of refusing → exit 1, failed
    `test_symlink_entries_are_refused_not_skipped`.
  - D skip tracked `.bin` file → exit 1, failed
    `test_repository_scan_is_tracked_and_scans_compiled_inputs`.
- Full serial strict standalone gate
  (`ci/run_standalone.py --build-dir <build> --system Windows --machine x86_64`,
  `HYPERCINE_STANDALONE_CTEST_JOBS` unset): **PASS, 209 registered / 209
  passed / 0 failed / 0 skipped**, `ctest_parallel_jobs: 1`, total real
  **2739.02 s**, exit 0; `scalar_original_stage_replay: NOT_RUN`;
  `windows_binaries: NOT REQUIRED: versioned manifests/fixtures; optional NAS
  corpus is separate`. Inside the gate `media_asic_boundary_contract` passed
  8.12 s and `media_asic_boundary_contract_optimized` 8.01 s;
  `compat_qualification_matrix` 105.37 s and `..._optimized` 105.93 s.
  `registered-tests.json` contains 209 tests, including both new contracts.
- Artifact digests (kept outside Git): `standalone-gate.json`
  `c90644d149e71b7038bf569577441e7344b53ddd543f89d6e8ef0e2f62b552af`,
  `registered-tests.json`
  `e6d359165126739dc1922076a3f76381afd560772dea6cc76d665cbb509bf90a`,
  `standalone-results.xml`
  `0df8ea582dd3f29562fb066a126e305cbc741fcd464f2b29f994dd7abd4f0ae7`,
  gate log
  `750e3b90c1a64960899360a1d25662c2affd1ddc512751be996fb7e4d6c81706`.
- Privacy guard passed for `--staged` and the commit hook at `da999a2`.

## Limits and next action

Still a negative static-text boundary, not an ASIC execution, product
qualification, quality result or SMPTE VC-5/GoPro conformance claim. The
repository scan requires a Git worktree and fails closed without one;
untracked files are outside its documented tracked-file policy; computed
runtime symbol names are not caught. Linux x86_64 local replay was
**NOT_RUN** on this Windows lane. Hosted checks must finish on the pushed
head (including this docs-only receipt) before merge consideration.

Next action (one). Independent exact-head review of the corrected Draft
[#727](https://github.com/louis-0hrs/HyperCine/pull/727) at fix head
`da999a2` / tree `b87e833` plus this docs-only receipt, then the hosted
conclusion on the pushed head; keep Draft, no merge or Ready transition
before that review.
