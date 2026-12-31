# Output ownership — S5 replay and concurrency acceptance receipt (#367)

Status: **tests and documentation only.** This is S5 of the 2026-12-14 slice
plan. No production tool, CMake/CTest registration, workflow, corpus or frozen
`upstream/` file is changed. No merge, Ready transition or release.

## 1. Identities and scope

- Base `origin/main` at branch creation:
  `c3ab59cb50878fcacbcfc2ea6bdbd9797ef37078`, tree
  `7d959d4f9a69b194bac766325d7363e4e9f030c6`; still current `main` after
  the gate.
- Tested commit: `aeea423e08514eab6f7ac622c78b2cf31b1483c7`.
- Tested tree: `dd65e3c5a5d99e03cc01c7a9863d0e41e31f708a`.
- Changed blob `tests/validate_p6_output_integration.py`
  `f76332d6419d182fb40a8b76e0ebafaeced1b640`, SHA-256
  `19c9c85dfedbd85498c7085da68e93d1b6748b2c73c48a9346f20b4eb8f96640`.
- Unchanged blobs at the tested tree: `tools/p6_writer_parity.py`
  `601fce4f40176f487bbf94636758039a29adfe1b` (SHA-256
  `b3a506dc2770510ae4f960932d24eee80d95d96654cf4f9e1cc6c0c2016ae629`),
  `tools/p6_output_paths.py` `b26ae989f1c9cf17fd6dfa8792cb4634c0286457`
  (SHA-256 `cc3529f4e4fbfa60e86607b0cf7cd014fd90dc8c71072e579d8c588c565d2ba5`),
  `tests/run_p6_writer_parity.py` `e293e7a605e8cf31f03c7e8dfc912c95eba69e51`
  (SHA-256 `8607991f0dd32c526834c480ee4600820eab7f8e7b2c60550302570884a6e8e0`),
  `tests/test_p6_writer_parity.py` `06daa7ee14ae2cee72fdace9774bfedaac8b795a`
  (SHA-256 `66906fae50ba1ebe615369be60b2492dd3fad9a7080403d31a08989433fc7192`),
  `tests/test_filmscan3_output_safety.py`
  `b5c65da94697bed56585287884a455b5990c7f89` (SHA-256
  `58ca56522b63fb99ef1f60745aa837960fe8fb84306b978949b4fdcc6f51f53c`),
  `CMakeLists.txt` `0d7165e441c994cfa17c1f67f196ec39b8585a7e` (SHA-256
  `251f6f6c2f4918f1f3628611f346cce0a120f6295b7a5e5e755b6a1d3dc023a2`).
- Unchanged frozen `upstream/` tree:
  `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`.
- Three-dot changed paths against the base: only
  `tests/validate_p6_output_integration.py` (+114/−3 over the two test commits
  of this branch). The documentation commit that follows differs from the tested
  tree by this Markdown record alone; no test, executable, registration or
  workflow reads it.

S5 binds the replay and concurrency acceptance bullets to the asserting test,
the gate that ran it and the measured result on one head.

## 2. Acceptance map on the tested head

"Focused" is the Windows x86_64 CPython 3.12.10 host with the real
`hypercine_encode_filmscan3` standalone executable, upstream OFF, standalone
ON, CUDA/Metal/Vulkan OFF, required external FFmpeg decode ON. "Gate" names
the registered CTest entries `p6_output_ownership_contract`,
`p6_output_ownership_optimized`, `filmscan3_output_safety`,
`filmscan3_output_transaction` and `p6_output_cli_integration`.

| S5 acceptance bullet | Asserting test / step | Gate | Result |
| --- | --- | --- | --- |
| equal / nested roots refused, inventories unchanged | parity `test_work_equal_nested_and_alias_to_corpus_are_rejected`, `test_physical_corpus_ancestor_guard_does_not_depend_on_spelling`; integration steps `fresh destination inside corpus` and `fresh destination equal to corpus` | `p6_output_ownership_contract`, `p6_output_ownership_optimized`, `p6_output_cli_integration` | PASS |
| symlinked output refused or pinned, never followed | parity `test_linked_and_dangling_work_destinations_are_not_followed`, `test_linked_encoder_output_directory_is_rejected`, `test_linked_encoder_packet_is_rejected`, `test_existing_report_and_report_symlink_are_preserved`; safety `test_existing_output_symlink_is_preserved`, `test_dangling_output_symlink_is_preserved`, `test_parent_alias_into_input_root_is_refused`, `test_valid_parent_alias_is_pinned_and_works`; parity `test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus` is a host-gated skip on Windows | `p6_output_ownership_contract`, `p6_output_ownership_optimized`, `filmscan3_output_safety` | PASS (one host-gated skip, not PASS) |
| invalid first input creates and destroys nothing | safety `test_existing_trace_survives_invalid_first_input`, `test_invalid_later_input_creates_no_output`, `test_directory_input_is_refused_without_output`, `test_truncated_or_excess_metadata_creates_no_output`, `test_missing_output_parent_is_refused`, `test_invalid_options_create_no_output`; parity `test_invalid_selectors_fail_before_any_output_creation`, `test_invalid_manifest_indices_rejected_before_work_creation`, `test_transfer_path_escape_is_rejected_before_creation` | `filmscan3_output_safety`, `p6_output_ownership_contract`, `p6_output_ownership_optimized` | PASS |
| mid-sequence encoder / write failure never publishes | safety `test_killed_encoder_retains_staged_frames_without_publication`, `test_symlink_created_during_encoding_is_not_replaced`; parity `test_encoder_failure_does_not_publish_or_echo_untrusted_child_text`, `test_input_copy_write_failure_preserves_prior_evidence`, `test_partial_report_write_never_publishes_partial_json`; C++ `filmscan3_output_transaction` | `filmscan3_output_safety`, `p6_output_ownership_contract`, `filmscan3_output_transaction` | PASS |
| concurrent creation leaves one intact run | parity `test_concurrent_runs_cannot_share_a_work_directory`; safety `test_two_processes_cannot_replace_each_others_output`; **new** integration `concurrent shared-work runs` (two synchronized real CLI processes, one `--work`) and `concurrent adapter runs` (two real adapter processes, one `--work-root`) | `p6_output_ownership_contract`, `filmscan3_output_safety`, `p6_output_cli_integration` | PASS |
| valid replay still works and keeps inventories | parity `test_valid_replay_preserves_corpus_and_uses_separate_inputs`, `test_report_inside_new_work_is_supported`; safety `test_valid_sequence_publishes_complete_trace_and_samples`; integration steps `reference CLI encode`, `real P6 replay`, `occupied P6 replay`, `first CTest adapter replay`, `second CTest adapter replay`, `concurrent adapter runs`, with final corpus, reference, seed-input and direct-run snapshots identical | all five registered entries | PASS |

## 3. What the new controls add

`tests/validate_p6_output_integration.py` already covered a single occupied
replay and two sequential adapter runs. It did not exercise two real processes
at the same time.

- **Concurrent adapter runs.** Two `tests/run_p6_writer_parity.py` processes
  start together against one `--work-root`. Both must exit 0, produce exactly
  two retained directories whose names are `p6-parity-<32 lowercase hex>`,
  and each publish a complete PASS report. This pins the per-invocation fresh
  destination the adapter promises (`uuid.uuid4().hex`) rather than a name
  chosen once.
- **Synchronized shared `--work`.** Two real `p6_writer_parity.py` CLI
  processes are started through a small temporary launcher that waits on a
  file barrier inside `_plan`, so both pass preflight together and then race
  at the exclusive destination creation. Exactly one must exit 0; the other
  must exit non-zero with a message naming the occupied destination
  (`output destination already exists` or `existing outputs were not
  replaced`), must publish no report, and the `filmscan3/` profile tree after
  both exit must be byte-identical to the single retained run. The launcher
  lives only in the disposable temporary root, not in the repository.

### Portability finding from the hosted Linux runs

The first test commit on this branch, `bc82bd213b6c32a79f664baeee9901cc533934a0`
(tree `53621eb4e394734396f7501aee3697b97fc69f4e`), passed every local
Windows check but both hosted Linux standalone jobs failed the new concurrent
control with `concurrent shared-work run bytes differ from the single retained
run` (run 49840078311, jobs 153571040222 and 153571040380).

Cause: the direct run passes `--report work/report.json` inside its work
directory. On POSIX, `Directory.publish` hard-links the report from the
retained `.p6-report-<uuid>/report.json` staging directory, so the work
snapshot contains a second file under a random staging directory name. On
Windows the report is renamed out of staging, leaving no file behind. Comparing
the whole work snapshot therefore was Windows-only.

`aeea423` restricts the expected shared-work snapshot to the complete
`filmscan3/` profile tree, which both publish paths create identically; it also
requires that tree to be non-empty. This is a test assertion correction only;
the production tools and the frozen `upstream/` tree are unchanged. After the
fix, the local integration passed normally and under `-B -O`, and the focused
registered CTests passed 5/5 in 46.43 s.

## 4. Focused results on the tested head

- `tests/test_p6_writer_parity.py`: **56 tests, 0 failures, 1 skip** in normal
  and `-B -O` Python. The skip is the documented Windows host arm
  `test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`.
- `tests/test_filmscan3_output_safety.py --encoder ...`: **25 tests, 0
  failures, 2 skips**. The skips are the host-gated POSIX arms
  (`test_partial_write_failure_never_publishes_output`,
  `test_mid_sequence_input_failure_never_publishes_partial_run`); the native
  `filmscan3_output_transaction` gate covers the write-failure arm here.
- `tests/validate_p6_output_integration.py --encoder ...`: **PASS** on repeated
  normal runs and on `-B -O` (exit 0 each time), including the new
  concurrent controls.
- Focused registered CTests: **5/5 PASS, 0 failed, 0 skipped**, 46.43 s.

## 5. Mutation controls

Each mutant was applied one at a time in a disposable copy outside the lane;
the lane tree stayed unchanged at `aeea423`. The disposable copy was refreshed
from the fixed lane test before each run.

| Single-rule mutant (disposable copy) | Observed result |
| --- | --- |
| Fixed adapter name: `tests/run_p6_writer_parity.py` uses `p6-parity-fixed` instead of `p6-parity-<uuid4>` | Baseline copy PASS (exit 0); mutant **RED** at `second CTest adapter replay failed (exit 1)`; child stderr `invalid input or output contract: output destination already exists`. Restored copy SHA-256 equals the lane `9432b36b...` and reran PASS (exit 0). |
| Removed `parent.require_absent(requested_work.name)` only in `tools/p6_writer_parity.py` | **RED** at the existing `occupied P6 replay failed for an unrelated reason`: the loser is refused by the exclusive `os.mkdir` instead, so the sequential check's named `already exists` message is absent. Restored tool SHA-256 equals the lane `b3a506dc...`. |
| Tolerant creation plus overwrite: removed `parent.require_absent`, Windows `Directory.child(create=True)` `os.mkdir` → `os.makedirs(..., exist_ok=True)`, `_win_open` create disposition `CREATE_NEW` → `CREATE_ALWAYS` | **RED** at the **new** concurrent control: `concurrent shared-work refusal did not name the occupied destination`; the loser stderr was `encoder failed for filmscan3 (exit 1)`. In the same run the pre-existing sequential occupied-replay control stayed green, because the `samples` `require_absent` still refused with the occupied message. The new concurrent control therefore discriminates a mutant the sequential control does not. |

## 6. Strict standalone gate

Environment: Windows 11 Pro `10.0.26100.9711` x86_64, 16 logical CPUs,
CPython 3.12.10, MSVC 19.44.35229.0, CMake 3.31.12, Ninja 1.13.2, Git
2.56.0.windows.2. Fresh standalone Ninja `Release` configure (upstream OFF,
standalone ON, tests ON, CUDA/Metal/Vulkan OFF, required external FFmpeg
decode ON, explicit FFmpeg/FFprobe executables) exited 0; build exited 0.

Command: `HYPERCINE_STANDALONE_CTEST_JOBS=1 python -B ci/run_standalone.py
--build-dir <short build path> --system Windows --machine x86_64`.

Result on tested commit `aeea423` (tree `dd65e3c`):

- **190 registered, 190 passed, 0 failed, 0 skipped**, exit 0,
  `Total Test time (real) = 2459.00 sec`.
- Runner receipt: `"status": "PASS"`, `"registered_tests": 190`,
  `"passed_tests": 190`, `"ctest_parallel_jobs": 1`, `"system": "Windows"`,
  `"architecture": "x86_64"`, `"scalar_original_stage_replay": "NOT_RUN"`,
  `"windows_binaries": "NOT REQUIRED: versioned manifests/fixtures;
  optional NAS corpus is separate"`.
- Gate log SHA-256:
  `586a8609355ea2a1ed71fcb645adaa56548ac3e6e4bdafb4e8d86276819b4401`.
- The five focused output-ownership and CLI integration CTests passed inside
  this serial gate.

Superseded head `bc82bd2`: its first local gate run measured 189/190 with one
failure, the known 3-second `git status` probe timeout in
`test_vc5_synthetic_ledger.test_untracked_files_mark_checkout_dirty_despite_status_config`
(exception `subprocess.TimeoutExpired` in `repository_identity`). That test
method then passed standalone in 13.385 s (open fix #456). A second gate run
on `bc82bd2` was stopped after the hosted Linux jobs exposed the portability
finding in section 3; no full-gate PASS is claimed for `bc82bd2`.

## 7. Hosted results

Hosted runs for head `aeea423`, all completed `success` and read back after
the gate:

- Pull-request run 49853655630 "Standalone CFHD CI": Linux x64 ASan UBSan
  pass (9m34s), Linux x64 Release pass (5m57s), Windows MSVC x64 Release
  pass (9m43s).
- Pull-request run 49853655518 "CPU Reference CI": Windows MSVC CPU-Only
  Build & Tests pass (10m2s).
- Pull-request run 49853655780 "CUDA build (Linux, compile-only)": Linux GCC
  CUDA-ON full build no GPU pass (6m19s); CUDA-ON inventory gate negative
  controls pass (6s).
- Pull-request run 49853666484 "Privacy guard": Publication privacy pass
  (37s); Installed privacy hooks (Windows) pass (2m13s).
- Push run 49853640667 "Privacy guard": Publication privacy pass (35s);
  Installed privacy hooks (Windows) skipped by the workflow's own guard.

The hosted jobs' logged `checkout_sha` is
`2642bdc6c54a432844936ec19d6a802e0b4a5a72`, the pull-request merge of base
`c3ab59c` and head `aeea423`. That commit's tree is
`dd65e3c5a5d99e03cc01c7a9863d0e41e31f708a`, identical to the tested head
tree and to the local gate tree.

The earlier head `bc82bd2` failed both hosted Linux standalone jobs
(49840078311, jobs 153571040222 and 153571040380) at the new concurrent
control, with the portability cause corrected in `aeea423` before the tested
head. No other hosted failure was observed at `aeea423`.

## 8. Limits and not-claimed

- Windows x86_64 CPython 3.12.10 and the hosted Linux x64 jobs only. No native
  macOS, ARM, GPU, original SDK, private corpus, codec, pixel,
  GoPro-interoperability or SMPTE VC-5 claim follows from these results.
- No private corpus was read or modified; every fixture here is synthetic and
  self-generated by the encoder under test.
- One host-gated Windows arm in the parity module and two POSIX-only arms in
  the safety module are skips, not PASS.
- This is an acceptance record for S5. It does not merge, promote or close
  #367, and it does not qualify a release.
