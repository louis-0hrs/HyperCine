# #377 — negative containment witness for an ended oracle parent

Windows x86_64 CPU/Python lane, 2026-12-11. Base: protected `main`
`f441f53e36258c65202ab694b98de02bda2bc1db`. One test file changed; no
production runner, interface, CMake registration, workflow or frozen
`upstream/` change.

## The defect in the arm itself

`tests/test_compare_sdk_oracle.py::test_ended_parent_with_descendant_pipe_never_yields_partial_json`
proves that a real grandchild started and inherited the captured stdout pipe of
a parent that then printed a valid-prefix JSON document. Its only evidence
that the grandchild was killed after the refused run was the absence of one
file the grandchild wrote at 1.8 s, observed 2.0 s after a 1.0 s deadline.
Absence of a single late marker is not a termination witness: the same absence
is what a loaded host produces when the grandchild is simply not scheduled
inside that window. The arm could therefore pass without deciding
containment at all.

Demonstrated on the unmodified merged code with a disposable script: the
production runner kills the grandchild (`production, survived: False`), but
with descendant containment omitted in a copy of the runner and the marker
write delayed to 4.0 s, the merged assertion sequence reported
`omitted, late writer: PASS` and the survivor then wrote its marker
(`omitted, survived: True`). The arm was red only for writers that happened
to be scheduled inside its window.

## What is now true

`descendant_pipe_case()` builds the parent/grandchild pair once for both arms.
The grandchild writes its first heartbeat, then the readiness marker, then —
after an optional delay — a legacy one-shot marker, and then advances an
atomically replaced heartbeat counter every 50 ms until a stop file appears or
20 s have passed.

- `test_ended_parent_with_descendant_pipe_never_yields_partial_json` keeps the
  readiness proof and now requires the heartbeat to stop advancing after the
  refused run (`assert_stopped`).
- `test_unscheduled_grandchild_is_still_witnessed_after_cleanup` omits
  descendant containment in a disposable copy of the actual runner, exactly as
  the merged positive control does, with a grandchild that is not scheduled
  inside the legacy window. It asserts that the legacy one-shot marker is
  still absent 2 s after the refused run — the state in which the merged
  shape reported PASS — and that `assert_stopped` rejects this survivor,
  while the survivor is stopped through its own stop file in a `finally`
  block so no live process is left behind.

No production deadline, output cap, cleanup semantic or failure
classification changed, and no budget was inflated, disabled or excluded.

## Executed on this host

Windows 11 Pro x86_64, Python 3.12.10, MSVC 19.44 (VS 17 2022 Build Tools),
CMake/CTest 3.31.12, Ninja, FFmpeg/ffprobe 9.0.2, CUDA/Vulkan/Metal off.

- `python -B tests/test_compare_sdk_oracle.py`: **36/36 OK**, 11.4 s.
- `python -B -O tests/test_compare_sdk_oracle.py`: **36/36 OK**, 11.5 s.
- Mutation M1 — the same repaired arm run through a disposable copy of the
  runner whose descendant containment is omitted: **RED**,
  `AssertionError: 47 != 12 : owned grandchild survived cleanup`.
- Mutation M2 — the survivor scheduled inside the legacy window
  (`delay=0.0`): **RED**,
  `AssertionError: True is not false : the legacy shape would pass this
  survivor`.
- Fresh strict standalone configure (`HYPERCINE_BUILD_STANDALONE=ON`,
  `HYPERCINE_BUILD_UPSTREAM=OFF`, CUDA off, tests on, external decode
  required, benchmarks off) registers **179** tests, and the complete serial
  gate `ci/run_standalone.py --system Windows --machine x86_64` reports
  **179 registered / 179 passed / 0 failed / 0 skipped**, 1918.29 s, exit 0.
  `scalar_original_stage_replay` is `NOT_RUN`, which is the separate original
  scalar corpus.

## Boundaries

This is test-integrity evidence for one negative control. It is not a
codec, pixel, conformance, GoPro, VC-5, GPU, macOS or performance result, and
it does not re-open the positive-harness work merged through #446/#449.
A grandchild that the host does not schedule for the entire observation
window is still not distinguished by the heartbeat; that bound is stated here
rather than claimed away. The private corpus, native GPU paths, CI policy and
frozen `upstream/` are unchanged.
