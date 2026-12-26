# Output ownership — S4 pre-creation validation receipt (#367)

Status: **test and documentation only.** This is S4 of the 2026-12-14 slice
plan. No production tool, CMake/CTest registration, workflow, corpus or frozen
`upstream/` file is changed. No merge, Ready transition or release.

## 1. Identities and scope

- Base `origin/main` at branch creation: `3802f181b3ea2415c3de6468609371ebc33c5830`.
- Current `origin/main` read after the gate:
  `a19abc13109c6510ba04b8e5f1ff92849104c64c` (docs-only #590).
  The clean merge-tree of current `main` and this branch is
  `b6fa563ad127efe1f62734cc8f2903ba71d6e1d0`; the three-dot delta is still
  only `tests/test_p6_writer_parity.py`. No combined-tree run is claimed here.
- Tested commit: `f557b07530bf06dff80c151111b0b692437d23e5`.
- Tested tree: `247223bd808669371492297760c71a8a449db745`.
- Changed blob: `tests/test_p6_writer_parity.py`
  `06daa7ee14ae2cee72fdace9774bfedaac8b795a`, SHA-256
  `50daf78e3774036399a581b614b348beae8c06ff827240a3019be4fccdc68408`.
- Unchanged tool blobs: `tools/p6_writer_parity.py`
  `601fce4f40176f487bbf94636758039a29adfe1b` (SHA-256
  `206c0264be25b4656ae1ac7f5283adea17d271e7191b9e6d7aa1a50b375b414c`) and
  `tools/p6_output_paths.py` `b26ae989f1c9cf17fd6dfa8792cb4634c0286457`
  (SHA-256 `23abc01a85c819827723da043032d6009e2d86e1000f558ecfcfe15a2ce57292`).

S4 proves that invalid selectors, a tampered or grown transfer index, a
mismatched manifest entry and an escaping transfer path are refused before any
work, report or staging entry exists. It also proves that an accepted replay
still publishes a complete report for the requested profile set.

## 2. What was missing on the base

Two controls were not discriminating before this change:

1. **Geometry selector regex.** Every invalid geometry value in
   `test_invalid_selectors_fail_before_any_output_creation` was already refused
   by `component()` before `_run` reached the geometry regex. Moving
   `re.fullmatch(...)` below `parent.child(..., create=True)` therefore left the
   focused test green. The new `_hidden`, `-hidden` and `.hidden` values pass
   `component()` but fail the selector regex.
2. **Manifest frame pin versus transfer index.** No test made a manifest frame
   pin disagree with the transfer index while keeping the manifest file itself
   consistent with its transfer record. Removing the cross-check in `_pin`
   therefore left the full parity module green. The new
   `test_manifest_frame_pins_disagreeing_with_transfer_index_are_refused` changes
   `input_byte_length` and `sdk_sha256` in turn, updates only the transfer
   index record for `manifest.json`, and requires the named
   `"disagrees with the transfer index"` refusal before work creation.

The whole-tree snapshot used by pre-creation refusals records directories,
files and links under the temporary root, not only corpus file hashes. The
growth controls restore the intentionally grown index/manifest bytes before
that snapshot comparison, so an output directory or report left behind is still
visible. The accepted replay now also pins the report profile set and requested
frame count.

## 3. Focused results

Baseline at `3802f181`:

- `OutputOwnership` **33 tests, 0 failures, 1 skip** in normal and `-B -O`
  Python. The skip is the documented Windows host arm
  `test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`.
- Full parity module **54 tests, 0 failures, 1 skip** in normal Python.

Tested commit `f557b075` (CPython 3.12.10, Windows x86_64):

- Full parity module **56 tests, 0 failures, 1 skip** in both normal and
  `-B -O` Python. The sole skip is the same Windows-only symlink substitution
  arm, not a PASS.
- Registered CTests
  `p6_output_ownership_contract`, `p6_output_ownership_optimized`,
  `filmscan3_output_safety`, `filmscan3_output_transaction` and
  `p6_output_cli_integration`: **5/5 PASS**, 0 failed, 0 skipped, 44.76 s.

## 4. Mutation controls

Each mutant was applied one at a time in a disposable detached copy outside the
lane; the lane itself remained unchanged. The base results are before the new
controls; the updated results use the committed test blob above.

| Single-rule mutant | Base tests | Updated tests |
| --- | --- | --- |
| Move the geometry `re.fullmatch` below `parent.child(..., create=True)` | exit 0, **green** (non-discriminating) | exit 1, **3 failures**: geometry `_hidden`, `-hidden`, `.hidden`, each leaving a `refused-work-*` directory and changing the tree snapshot |
| Move transfer-index read/parse below `parent.child(..., create=True)` | exit 1, work directory left (`assertFalse(self.work.exists())`) | exit 1, same work-directory assertion in the growth control |
| Remove the manifest-frame-pin check `index.get(relative) != (size, digest)` in `_pin` | full module 54 tests OK, 1 skip, **green** (non-discriminating) | exit 1, new pin test **1 failure + 1 error** (`sdk frame 0 hash mismatch` for `sdk_sha256`; `ValueError: file byte length mismatch` for `input_byte_length`, not the named transfer-index refusal) |

After restoring `tools/p6_writer_parity.py`, the disposable copy has the same
tool SHA-256 `206c0264...` and test SHA-256 `50daf78e...` as the lane, and the
focused class reran **35 tests, 0 failures, 1 skip**, exit 0.

## 5. Strict standalone gate

Environment: Windows x86_64, MSVC 19.44.35229.0, CMake/Ninja `Release`,
CPython 3.12.10; standalone ON, upstream OFF, benchmarks OFF, CUDA/Metal/Vulkan
OFF, required external FFmpeg decode ON, explicit FFmpeg/FFprobe executables.
Configure exited 0; build exited 0 with `[140/140]` Ninja steps.

Command: `HYPERCINE_STANDALONE_CTEST_JOBS=1 python -B ci/run_standalone.py
--build-dir <short build path> --system Windows --machine x86_64`.

Result on the tested commit `f557b075`:

- **189 registered, 189 passed, 0 failed, 0 skipped**, exit 0,
  `Total Test time (real) = 2514.96 sec`.
- Runner receipt: `"status": "PASS"`, `"ctest_parallel_jobs": 1`,
  `"system": "Windows"`, `"architecture": "x86_64"`,
  `"scalar_original_stage_replay": "NOT_RUN"`.
- Gate log SHA-256:
  `a703ecfec63ce13b766a5150ed38500b23508118bbe88fdb4010c3d1101c2a49`.
- The registered output ownership and CLI integration tests passed inside the
  serial gate; the direct focused run of those five CTests was **5/5 PASS**,
  44.76 s.

The gate ran on `f557b075` before current `main` advanced by docs-only #590;
its hosted runs and any combined-tree gate are separate and not claimed here.


## 6. Limits

- Windows x86_64 CPython only. No native Linux, macOS, ARM, GPU, original SDK,
  private corpus, codec, pixel, GoPro or SMPTE VC-5 claim.
- The POSIX-only parent-rename arm is a host-gated skip on this host and is not
  counted as PASS.
- This receipt records pre-creation validation and report-shape controls. It does
  not change or extend production output ownership, and it does not merge or
  promote the issue.
