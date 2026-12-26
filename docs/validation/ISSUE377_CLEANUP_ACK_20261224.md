# #377 — fixture cleanup awaits an explicit child exit acknowledgement

Windows x86_64 CPU/Python lane, 2026-12-24. Follow-up on Draft
[#616](https://github.com/louis-0hrs/HyperCine/pull/616) at exact reviewed head
`24663b8c557e3a6c3e4501036a079cfc23d49db7`, from the independent integration
review at
https://github.com/louis-0hrs/HyperCine/pull/616#pullrequestreview-6439848656.
The two earlier receipts are preserved as written. Only
`tests/test_compare_sdk_oracle.py` and this receipt are added on the existing
branch; the production runner, workflow, CMake/CTest registration and frozen
`upstream/` are unchanged.

## The finding

`stop_descendant()` published STOP and returned after one 300 ms interval in
which `descendant-heartbeat` did not advance. The deliberately surviving child
writes its first beat, then sleeps through its optional initial delay before
writing the legacy marker and opening the heartbeat handle. On an early
assertion failure the cleanup helper therefore returned while the child was
still inside that delay, and the temporary directory could be removed under a
live child. The delayed survivor mutant also compared against the raw initial
heartbeat count rather than the settled-sampling and observation sequence of
the positive arm.

## The correction

- The grandchild polls STOP during its initial delay and writes an explicit
  completion acknowledgement (`descendant-done`) in a `finally` block. It
  still advances the append-only heartbeat every 50 ms while active.
- `stop_descendant(stop, done)` publishes STOP and waits (bounded, 10 s) for
  that acknowledgement through the instance-bound `wait_for_file` helper. No
  process is probed and no PID is terminated.
- `legacy_stop_descendant` keeps the reviewed-head 300 ms heartbeat rule only
  as the causal control inside the new initial-delay control test.
- The survivor control waits for the delayed writer to be active, then runs
  the same `settled_heartbeat` → 2 s observation → `assert_stopped` sequence
  as the positive arm.

## Causal controls

- `test_fixture_cleanup_awaits_exit_ack_during_initial_delay` publishes STOP
  during the initial delay (child `delay=10.0`, `stop_grace=3.0`), proves the
  reviewed helper returns in under 1 s while no acknowledgement exists and the
  child never escaped, then proves corrected cleanup returns only after the
  child's acknowledgement (at least 1 s after it began waiting).
- `test_unscheduled_grandchild_is_still_witnessed_after_cleanup` keeps the
  containment-omission mutant, shows the legacy one-shot marker is still
  absent 2 s after the refused run, then requires the settled-sampling and
  observation path used by the positive arm to reject the survivor once its
  writer is active.
- `test_ended_parent_with_descendant_pipe_never_yields_partial_json` also
  requires that the hard-terminated grandchild leaves no acknowledgement.

Disposable-copy mutations on the focused controls:

- M1, cleanup returns after 300 ms without awaiting the acknowledgement:
  **RED**, `AssertionError: 0.3120000000053551 not greater than or equal to
  1.0 : corrected cleanup did not await the child exit`.
- M2, child ignores STOP during its initial delay: **RED**,
  `AssertionError: surviving grandchild never acknowledged stop`.
- M3, `assert_stopped` accepts a survivor: **RED**,
  `AssertionError: AssertionError not raised` in the survivor control.

## Executed on this host

Windows 11 Pro 10.0.26100 x86_64, CPython 3.12.10.

- `python -B tests/test_compare_sdk_oracle.py -v`: **39/39 OK**, 32.422 s.
- `python -B -O tests/test_compare_sdk_oracle.py`: **39/39 OK**, 32.104 s.
- No descendant, parent or mutant child process remained after the runs.

### Strict standalone gate on the current-main merge tree

Merge head `ce64cfbdae8b686b3e66dbb8eea8741c6adc42a3`, tree
`03451db40cfcda8b284371546f512c1255999696` (main
`3ed13a2316d742259fdac11d161f25d972f02c13` merged after the follow-up commit
`98584e84828f1f34b8e8cca465d44e4bf5ee62f0`). Windows 11 Pro 10.0.26100
x86_64, MSVC 19.44.35229.0, CMake/CTest 3.31.12, Ninja 1.13.2, CPython
3.12.10, FFmpeg/ffprobe 9.0.2, fresh Release Ninja tree with
`compile_commands.json`, standalone ON, upstream OFF, tests ON, external
decode required ON, CUDA/Vulkan/Metal OFF, serial
(`ctest_parallel_jobs: 1`, `HYPERCINE_STANDALONE_CTEST_JOBS` unset):

- **PASS: 208 registered, 208 passed, 0 failed, 0 skipped**, 2830.46 s,
  `GATE_EXIT=0`; `test_compare_sdk_oracle` 32.35 s and
  `test_compare_sdk_oracle_optimized` 32.51 s;
  `upstream_immutable_guardrails` 96.80 s;
  `standalone_gate_guardrails` 20.64 s;
  `scalar_original_stage_replay: NOT_RUN`; `windows_binaries: NOT REQUIRED`.
- Receipt SHA-256: `standalone-gate.json`
  `18e2363d6d4731636b81a2445929065f256674ae73f0261b41e3dc5e015365a8`;
  `standalone-results.xml`
  `43c70dc694eb06f485498ffe4e191aedbbe818b018b56e61b1477b4f78ac633f`;
  `registered-tests.json`
  `cfb39a8c4c61e870f93270a0daf2c207745dc20a81f5448fdd0ba83ce251124d`;
  `gate.log`
  `2cea91c5b2ab05e1f973a7f0ddacf4df9cc7f2c31440fd66b38f36aaba476bfc`.
- Frozen `upstream/` committed tree, index and worktree check: PASS (the
  digest is not repeated here so this receipt is not a pin carrier).
- This receipt commit on top of that merge head changes only this validation
  document, which is not a CTest input.

## Boundaries

This is test-integrity evidence for one negative containment control. It is not
a codec, pixel, conformance, GoPro, VC-5, GPU, macOS or performance result, and
it does not re-open the positive-harness work merged through #446/#449. The
recorded bound still holds: a grandchild that the host does not schedule for
the entire observation window is not distinguished by the heartbeat, and the
heartbeat alone never proves that a process exited; fixture cleanup now waits
for the child's own acknowledgement instead. Frozen `upstream/`, the private
corpus, native GPU paths and CI policy remain unchanged.
