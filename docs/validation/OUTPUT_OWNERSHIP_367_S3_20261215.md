# Output ownership slice S3 — P6 failure-path sentinels, #367

Status: **test-only.** No production tool, CMake/CTest registration, workflow,
corpus or frozen `upstream/` change. The only source edit is
`tests/test_p6_writer_parity.py`. Nothing here qualifies a codec, a pixel
result, GoPro interoperability or SMPTE VC-5 conformance.

## 1. What this slice answers

The S3 slice of the 2026-12-14 #367 plan asks that no failure path removes or
overwrites an unowned directory, an earlier packet comparison or an earlier
report, and that a partially written run never becomes visible.

The five controls named in S3(b) already exist on base `main` `3802f18`:

- `OutputOwnership.test_existing_work_directory_and_prior_samples_remain_intact`
- `OutputOwnership.test_encoder_failure_does_not_publish_or_echo_untrusted_child_text`
- `OutputOwnership.test_input_copy_write_failure_preserves_prior_evidence`
- `OutputOwnership.test_partial_report_write_never_publishes_partial_json`
- `OutputOwnership.test_work_occupied_after_preflight_is_not_reused`

All five passed on that base (focused `OutputOwnership`: 33 tests, 0 failed,
1 skip). Mutation controls measured three arms that stayed green before the
edit: a cleanup of `.hypercine-incomplete-*` / `.p6-report-*` staging
directories, ignoring the encoder child's non-zero exit when it wrote a
complete-looking trace, and any cleanup placed in `main()`'s `OSError` handler
(the module called `_run` directly). The previous run directory and its
`report.json` were also not asserted after each refusal.

## 2. Host and modes

- Base `origin/main` `3802f181b3ea2415c3de6468609371ebc33c5830` (merge of #571)
  in an isolated worktree on branch `test/issue367-failure-sentinels-20261215`.
- Windows 11 Pro `10.0.26100.9711`, x86_64, 16 logical CPUs, CPython 3.12.10.
- MSVC toolset `14.44.35207`, Ninja generator, `Release`; configure with
  upstream OFF, standalone ON, tests ON, benchmarks OFF, CUDA/Metal/Vulkan OFF,
  `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, explicit FFmpeg/FFprobe 9.0.2.
  140 build targets.
- The P6 module needs no encoder binary; every fixture is a synthetic directory
  tree and the encoder child is mocked. The module was run normally and with
  `-B -O`.

## 3. Controls added or strengthened

`tests/test_p6_writer_parity.py`:

- Fixture `setUp` now plants `previous-run/` with a prior
  `filmscan3/samples/frame_0000.cfhd`, `trace.json` and `report.json`; the
  refusal helper's `preserved()` requires its SHA-256 inventory to stay
  identical on every refusal.
- `foreign_evidence()` plants two unowned staging shapes in the work parent:
  `.hypercine-incomplete-999-0/` with a frame and nested `trace.json`, and
  `.p6-report-<32 zeros>/report.json`.
- **New** `test_foreign_staging_evidence_survives_a_published_run` and
  `test_foreign_staging_evidence_survives_a_refused_run` require both planted
  directories to survive byte-identically, mirroring the CLI controls in
  `tests/test_filmscan3_output_safety.py`.
- **New** `test_main_failure_preserves_foreign_staging_previous_run_and_report`
  calls `gate.main()` with a mocked `argv` and an injected input-copy `OSError`;
  it requires `SystemExit`, no child call, no new report, and unchanged
  corpus, sentinel, `previous-run/` and foreign staging evidence.
- `test_encoder_failure_does_not_publish_or_echo_untrusted_child_text` now has
  the failed child write a complete trace and packets before returning exit 17,
  so the non-zero status alone must refuse and publish nothing.
- **New** `test_truncated_trace_never_publishes_a_report` writes half-written
  JSON into `trace.json`; the run must refuse, publish no report, and leave the
  truncated bytes unchanged. Well-formed short/reordered/duplicate traces remain
  covered by `tests/test_p6_writer_trace.py`.
- `test_existing_work_directory_and_prior_samples_remain_intact` now also
  plants `.hypercine-incomplete-999-0/` inside the existing work directory and
  snapshots the whole work tree.

Measured on this head: the module ran **58 tests, 0 failures, 1 skip** in normal
and in `-B -O` mode. The skip is the documented Windows-only arm
`test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`
(`Windows open parent handles prevent rename substitution`), not a PASS.

## 4. Acceptance map for S3

| S3 bullet | Asserting control | Executed here |
| --- | --- | --- |
| previous directory and prior samples survive | `test_existing_work_directory_and_prior_samples_remain_intact`, `test_existing_work_file_is_not_replaced`, `test_linked_and_dangling_work_destinations_are_not_followed` | PASS |
| unowned staging directory survives | **new** `test_foreign_staging_evidence_survives_a_published_run`, `test_foreign_staging_evidence_survives_a_refused_run` | PASS |
| earlier packet comparison and prior report survive | `preserved()` `previous-run/` inventory; `test_existing_report_and_report_symlink_are_preserved`; **new** `test_main_failure_preserves_foreign_staging_previous_run_and_report` | PASS |
| encoder failure publishes nothing, echoes no text | strengthened `test_encoder_failure_does_not_publish_or_echo_untrusted_child_text` | PASS |
| input-copy and report write failure preserve evidence | `test_input_copy_write_failure_preserves_prior_evidence`, `test_partial_report_write_never_publishes_partial_json`, `test_report_occupied_after_preflight_is_not_replaced` | PASS |
| occupied work after preflight is not reused | `test_work_occupied_after_preflight_is_not_reused`, `test_concurrent_runs_cannot_share_a_work_directory` | PASS |
| partially written run never becomes visible | `test_partial_report_write_never_publishes_partial_json`; **new** `test_truncated_trace_never_publishes_a_report` | PASS |

## 5. Mutation controls

Each arm was applied alone in a disposable copy outside the branch, never in the
worktree, and the nine focused controls above were re-run there. Every other
control stayed green unless listed. Baseline in the same copy: 0 RED, exit 0.

| Arm | Weakness introduced | RED controls |
| --- | --- | --- |
| M1 | `Directory.child(create=True)` uses tolerant `os.makedirs(exist_ok=True)` (both platform branches); nothing else changed | `test_work_occupied_after_preflight_is_not_reused` only |
| M2 | M1 + remove `.hypercine-incomplete-*` under the work parent before preflight | work-occupied, foreign published, foreign refused, main failure (4) |
| M3 | M1 + remove `.hypercine-incomplete-*` after work creation | work-occupied, foreign published, main failure (3); foreign refused stays green |
| M4 | M1 + remove `.p6-report-*` under the work parent before preflight | same 4 as M2 |
| M5 | M1 + drop `parent.require_absent(requested_work.name)` + drop `directory.require_absent("samples")` + clear existing `samples` | existing work/prior samples, work-occupied, foreign refused (3) |
| M6 | `Directory.publish` writes the report directly with `file(create=True)` (no staged rename) | `test_partial_report_write_never_publishes_partial_json` only |
| M7 | drop the encoder non-zero return-code refusal | `test_encoder_failure_does_not_publish_or_echo_untrusted_child_text` only |
| M8 | echo the failed child's stderr before refusing | same test only |
| M9 | `main()`'s `OSError` handler removes `.hypercine-incomplete-*` and `.p6-report-*` under the work parent | `test_main_failure_preserves_foreign_staging_previous_run_and_report` only |
| M10 | drop `directory.require_absent("samples")` alone | none (non-discriminating) |
| M11 | M1 + remove `.hypercine-incomplete-*` recursively inside an existing requested work directory before preflight | `test_existing_work_directory_and_prior_samples_remain_intact` only |

**Finding against the plan text.** S3(d) expects the single combined mutation
— tolerant `mkdir(parents=True, exist_ok=True)` plus a
`.hypercine-incomplete-*` cleanup — to turn both
`test_work_occupied_after_preflight_is_not_reused` and
`test_existing_work_directory_and_prior_samples_remain_intact` RED. On this
tree the second test stays green (M1): an existing work directory is refused
first by `parent.require_absent(requested_work.name)`, and without that by the
exclusive `Directory.child` and `directory.require_absent("samples")`; the
planted prior samples are not `.hypercine-incomplete-*`. After the two rules
are separated, tolerant creation alone is discriminated by the
occupied-after-preflight test (M1), stale-staging cleanup inside the existing
work directory by the existing-work test (M11), and reuse-plus-clean by both
(M5). Before this edit the cleanup and exit-code arms stayed green (measured
on `3802f18`); the added staging plants, strengthened child arm and `main()`
arm are the controls that now close them.

## 6. Strict standalone gate

`python ci/run_standalone.py --build-dir <short path outside the repository>
--system Windows --machine x86_64`, single-job serial, Ninja `Release`
configure as in §2, on tested commit
`3d39c12bb09bed6453d701d4f532579d3bf05f4c` (tree
`9ac0edc58d5f06cb207e7f43ad01d2f484d399e0`):

- **189 registered, 189 passed, 0 failed, 0 skipped**,
  `Total Test time (real) = 2515.39 sec`.
- `p6_output_ownership_contract` 17.09 s and
  `p6_output_ownership_optimized` 17.21 s passed.
- Runner receipt printed `"status": "PASS"`, `"passed_tests": 189`,
  `"scalar_original_stage_replay": "NOT_RUN"` (no original scalar oracle
  root is configured on this host).
- Log SHA-256 `b0b2d231e5b0d0b41896190a7c6e590318f79515af7e0110703550fa116db3c8`.

The tested commit's only source delta against base `3802f18` is
`tests/test_p6_writer_parity.py` (blob
`b81e098bce9178e13d2c7d4aa6ea963f805b0733`, +82/−3). This record is the
following commit.

## 7. Limits

- Windows x86_64 CPython evidence only. Linux, macOS, ARM, GPU and
  original-SDK lanes are `NOT_RUN` for this slice; existing receipts are not
  replaced.
- The mutation arms are disposable-copy measurements of test discrimination,
  not product-tool changes; no production file was edited.
- `test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`
  is SKIP on this host (POSIX rename-substitution arm), not PASS.
- The CLI-bound slices (S1, S5) are not claimed by this record; `#367` stays
  open. No merge, Ready transition or release.

## 8. Reproduction

From the repository root of this branch, with a prepared standalone build:

```
python -B tests/test_p6_writer_parity.py -v \
  OutputOwnership.test_existing_work_directory_and_prior_samples_remain_intact \
  OutputOwnership.test_encoder_failure_does_not_publish_or_echo_untrusted_child_text \
  OutputOwnership.test_input_copy_write_failure_preserves_prior_evidence \
  OutputOwnership.test_partial_report_write_never_publishes_partial_json \
  OutputOwnership.test_work_occupied_after_preflight_is_not_reused \
  OutputOwnership.test_truncated_trace_never_publishes_a_report \
  OutputOwnership.test_foreign_staging_evidence_survives_a_published_run \
  OutputOwnership.test_foreign_staging_evidence_survives_a_refused_run \
  OutputOwnership.test_main_failure_preserves_foreign_staging_previous_run_and_report
python -B tests/test_p6_writer_parity.py
python -B -O tests/test_p6_writer_parity.py
```

M1: in a disposable copy replace `os.mkdir(self.path / name, 0o700)` in
`Directory.child` with `os.makedirs(self.path / name, 0o700, exist_ok=True)`
(and tolerate `FileExistsError` in the POSIX branch). M5 additionally drops
`parent.require_absent(requested_work.name)` and
`directory.require_absent("samples")` and removes an existing
`directory.path / "samples"`. M11 instead removes
`.hypercine-incomplete-*` directories under an existing `requested_work`.
