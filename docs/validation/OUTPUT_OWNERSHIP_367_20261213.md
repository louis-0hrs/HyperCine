# Output ownership acceptance mapping — #367

Status: **docs plus two test controls.** No production tool, CMake/CTest
registration, workflow, corpus or frozen `upstream/` change. The only source
edit is `tests/test_filmscan3_output_safety.py`. Nothing here qualifies a
codec, a pixel result, GoPro interoperability or SMPTE VC-5 conformance.

## 1. What this record answers

Issue #367 reproduced two data-loss cases at baseline `dca0c07` and defined an
output-ownership contract. Both cases are repaired on current `main` (#378
production, #502 test); what was missing was a single record saying **which
test actually asserts each acceptance bullet**, so that a green gate cannot be
mistaken for coverage of a bullet nobody wrote a control for.

One bullet was genuinely uncovered: **an unowned staging directory left by an
earlier interrupted run.** The tool never removes it, but no test planted one,
so a "clean stale evidence" repair that deletes `.hypercine-incomplete-*`
before or during a run would have stayed green. That repair is exactly the
destructive behaviour this issue forbids, so two controls were added.

## 2. Host and modes

- Base: `main` `bbeb8eb` at the time this lane started; the branch carries the
  two commits of this change and nothing else.
- Windows 11 Pro `10.0.26100`, x86_64, 16 logical CPUs, CPython 3.12.10.
- MSVC 19.44.35229.0 (VS2022 Build Tools), Ninja generator, `Release`.
- Configure: upstream OFF, standalone ON, benchmarks ON, x86 wavelet SIMD ON,
  CUDA/Metal/Vulkan OFF, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, explicit
  FFmpeg/FFprobe executables.
- Python tests were run both normally and with `-B -O`.

## 3. Acceptance map

Each row names the test that asserts the bullet on this head. "Executed" means
the test ran here in this run, not that it exists somewhere.

| #367 acceptance bullet | Asserting test | Executed here |
| --- | --- | --- |
| previous **file** sentinel preserved | `test_existing_trace_survives_invalid_first_input`, `test_existing_run_survives_valid_input`, `test_existing_output_file_is_preserved`, `test_existing_case_alias_is_preserved`; parity `test_existing_report_and_report_symlink_are_preserved`, `test_existing_work_file_is_not_replaced` | PASS |
| previous **directory** sentinel preserved | `test_existing_empty_directory_is_refused`, `test_output_nested_in_input_root_is_refused`; parity `test_existing_work_directory_and_prior_samples_remain_intact`; **new** `test_foreign_staging_evidence_survives_a_published_run`, `test_foreign_staging_evidence_survives_a_refused_run` | PASS (new controls) |
| equal / nested corpus and work roots refused | parity `test_work_equal_nested_and_alias_to_corpus_are_rejected`, `test_physical_corpus_ancestor_guard_does_not_depend_on_spelling`; CLI/P6 integration steps `fresh destination inside corpus` and `fresh destination equal to corpus` | PASS |
| symlinked output refused or pinned, never followed | `test_existing_output_symlink_is_preserved`, `test_dangling_output_symlink_is_preserved`, `test_parent_alias_into_input_root_is_refused`, `test_valid_parent_alias_is_pinned_and_works`; parity `test_linked_and_dangling_work_destinations_are_not_followed`, `test_linked_encoder_output_directory_is_rejected`, `test_linked_encoder_packet_is_rejected` | PASS |
| invalid first input creates and destroys nothing | `test_existing_trace_survives_invalid_first_input`, `test_invalid_later_input_creates_no_output`, `test_directory_input_is_refused_without_output`, `test_truncated_or_excess_metadata_creates_no_output`, `test_missing_output_parent_is_refused`, `test_invalid_options_create_no_output`; parity `test_invalid_selectors_fail_before_any_output_creation`, `test_invalid_manifest_indices_rejected_before_work_creation`, `test_transfer_path_escape_is_rejected_before_creation` | PASS |
| mid-sequence encoder / write failure never publishes | `test_killed_encoder_retains_staged_frames_without_publication`, `test_symlink_created_during_encoding_is_not_replaced`; parity `test_encoder_failure_does_not_publish_or_echo_untrusted_child_text`, `test_input_copy_write_failure_preserves_prior_evidence`, `test_partial_report_write_never_publishes_partial_json` | PASS |
| partial write / occupied destination refused | `test_filmscan3_output_transaction` (native C++ gate, 9 scenarios), parity `test_report_occupied_after_preflight_is_not_replaced`, `test_work_occupied_after_preflight_is_not_reused` | PASS |
| concurrent run creation leaves one intact run | `test_two_processes_cannot_replace_each_others_output`; parity `test_concurrent_runs_cannot_share_a_work_directory` | PASS |
| valid encode / differential replay still works | `test_valid_sequence_publishes_complete_trace_and_samples`, `test_valid_parent_alias_is_pinned_and_works`, `test_long_output_name_publishes_complete_run`; CLI/P6 integration steps `reference CLI encode`, `real P6 replay`, `occupied P6 replay`, two `CTest adapter replay` steps; parity `test_valid_replay_preserves_corpus_and_uses_separate_inputs` | PASS |
| existing tests that reuse directories reconciled | no maintained positive test expects a second run into an occupied destination to succeed; the occupied, equal-root and nested-root controls above are the reconciliation, and they now cover the staging directory too | PASS |

## 4. The added controls

`tests/test_filmscan3_output_safety.py`:

- `foreign_staging_evidence()` plants `.hypercine-incomplete-999-0/` in the
  output parent with `frame_0000.cfhd` and a nested `trace.json`, i.e. the shape
  an interrupted run leaves behind.
- `test_foreign_staging_evidence_survives_a_published_run` requires a real
  one-frame encode to publish exactly `frame_0000.cfhd` and `trace.json`, to
  leave the planted directory present and byte-identical, and to leave the
  input hash unchanged.
- `test_foreign_staging_evidence_survives_a_refused_run` requires a refusal on
  a missing first input to leave that directory present and byte-identical and
  to publish nothing.

Measured on this head: focused module **25 tests, 0 failures, 2 skipped** in
normal and in `-B -O` mode. The two skips are host-gated POSIX arms
(`RLIMIT_FSIZE` short-write, and a POSIX-only mid-sequence truncation); the
native C++ `test_filmscan3_output_transaction` gate covers the write-failure
arm here (9 scenarios PASS).

### Mutation controls

Two plausible "avoid stale evidence" repairs were applied one at a time in
disposable edits, rebuilt, and measured against the whole focused module. Each
time only the named tests failed, and only these two mutants were run.

**Mutation 1 — destructive cleanup while a real run starts.** A
`directory_iterator` over the output parent removing every
`.hypercine-incomplete-*` entry inside `OutputTransaction`'s constructor:

- `test_foreign_staging_evidence_survives_a_published_run`: **FAIL**
  `unowned staging directory was removed` — the only failure in the module.
- `test_foreign_staging_evidence_survives_a_refused_run`: **PASS**, because the
  constructor is never reached on a refused preflight.

**Mutation 2 — destructive cleanup at tool start, before input validation.**
The same removal performed in `main()` immediately after the output directory
argument is read:

- `test_foreign_staging_evidence_survives_a_published_run`: **FAIL**
  `unowned staging directory was removed`.
- `test_foreign_staging_evidence_survives_a_refused_run`: **FAIL**
  `unowned staging directory was removed`.
- Exactly those two failed (`FAILED (failures=2, skipped=2)`); every other
  control still passed.

So the two controls are not redundant: the refused-run arm catches a cleanup
performed before validation, where no transaction exists, and the
published-run arm catches one performed during a real run. Neither alone is
claimed to cover the other. Both files were restored from `origin/main`; the
module is green again in both Python modes, and `git status` shows only the
test file (named RED, then restored GREEN).

## 5. Strict standalone gate

`python -B ci/run_standalone.py --build-dir <short path> --system Windows
--machine x86_64`, single-job serial, Ninja `Release` configure as in §2:

- **181 registered, 181 passed, 0 failed, 0 skipped** at CTest level,
  `Total Test time (real) = 2104.66 sec`. Runner receipt printed
  `"status": "PASS"`, `"scalar_original_stage_replay": "NOT_RUN"` (no original
  scalar oracle root is configured on this host). The two host-gated arms named
  in §4 are skips *inside* a passing `filmscan3_output_safety`, not a skipped
  CTest entry.
- Log SHA-256 `aed701975a58d1d005563628792a60c2541465a645902a42586a3dbe711e4ed2`.

That gate ran on the tree of the test commit in this change,
`b5ea783` (tree `3c30a15`), whose only source delta against base
`bbeb8eb` is `tests/test_filmscan3_output_safety.py`. The documentation
commit that follows differs from that gated tree by this Markdown record
alone; no test, executable, registration or workflow reads it.

## 6. Limits

- POSIX-only arms are **SKIP** on this host, not PASS: in the focused module
  `test_partial_write_failure_never_publishes_output` and
  `test_mid_sequence_input_failure_never_publishes_partial_run`, and in the
  parity module `test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`
  (`Windows open parent handles prevent rename substitution`). Parity ran
  **54 tests, 1 skipped, 0 failures**.
- No private corpus was read or modified; every fixture here is synthetic.
- GPU/native backends were not built or executed; no codec, pixel, parity,
  GoPro-interoperability or SMPTE VC-5 claim follows from these results.
- This record maps controls to bullets. It does not close #367 on the owner's
  behalf and does not qualify a release.
