<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Consolidated S3 snapshot and symlink controls (#364)

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364).
Baseline main: `7ea34f1bb2528199acc58abaa2c2494edcc24575` (31 December 2026).
Scope: `tests/validate_quality_state_corpus.py`,
`tests/test_quality_state_corpus.py`,
`tests/test_sdk_gap_corpus_snapshot.py` and this document.

## Relation to the earlier S3 drafts

The stack #463 -> #464 -> #469 -> #472 was written against December main.
Current main already carries the reviewed Group A and SDK gap snapshot
consumption through #481/#484 (`5a8bded`, `0e4b05e`, `0c3e6a5`, `3d35b04`)
and renamed the SDK gap control module to `test_sdk_gap_corpus_snapshot.py`.
This candidate therefore does not duplicate those tool changes. It carries
only what is still missing from main:

- the quality-state probe identity from #463: the reported `probe_sha256` is
  captured before the first frame and re-derived after the last, so a probe
  replaced during the replay is refused;
- the symlink controls from #464, #469 and #472, ported to the current
  `read_verified` API and the current SDK gap test module: an artifact that
  resolves through a final-component link or a linked parent directory is
  refused even when its bytes and length match the index entries;
- the Windows link-privilege skip and its fail-closed guard.

No tool, product, CTest registration, workflow, budget, corpus or frozen
`upstream/` file changes.

## Refusal-reason controls

`Directory`/`read_verified` open only retained directory handles; POSIX
uses `O_NOFOLLOW` for every component and Windows refuses reparse points. The
new controls build a tree whose bytes and pinned SHA-256 are identical to the
index entries, and assert that a plain path read still returns those exact
bytes. Only path resolution differs:

- a final-component symlink is refused with `SystemExit` that does not echo
  the corpus root;
- a linked parent directory is refused the same way;
- an unrelated symlink in the corpus root does not refuse a regular artifact,
  so refusal follows the opened components rather than the mere presence of a
  link.

Disposable mutant checks confirm the discrimination: removing `O_NOFOLLOW`
from the final-component open or from the intermediate-directory open makes
exactly its own control fail (1 of 12 each), with the other controls still
green.

## Windows symlink-privilege skip

Which skip: the fixture helper that creates the control link catches
`OSError` and skips only when `os.name == "nt"` and
`getattr(error, "winerror", None) == 1314`
(`ERROR_PRIVILEGE_NOT_HELD`).

Why: `os.symlink` requires `SeCreateSymbolicLinkPrivilege`, granted to
elevated processes and to hosts with Developer Mode enabled. A hosted runner
grants it; an unprivileged Windows developer host does not. The environment
cannot create the fixture at all, so an error would misreport a platform
limit as a test defect. Every other `OSError` propagates.

When the skip is wanted:

- Windows only, raised by `os.symlink` itself, with `winerror` 1314;
- the skip reason says that the Windows symlink privilege is unavailable;
- on POSIX hosts the skip never fires.

When a skip is suspicious:

- any skip on a host or error other than Windows `winerror` 1314;
- a blanket skip that also turns the generic-error arm into a pass. The
  Windows-semantics arm is executed on every host by patching `os.name` and
  `os.symlink`; it catches `unittest.SkipTest` in the generic-error arm and
  fails with "only a missing symlink privilege may be skipped". A blanket-skip
  mutant fails 1 of 12 tests. A POSIX `winerror` 1314-like error must
  propagate.
- CTest has no `SKIP_RETURN_CODE` for these entries, so a skipped test still
  exits 0. The log shows `OK (skipped=1)` and must be read, not only the
  green summary.

On the Linux host used for this receipt the link privilege is present; the
denied-privilege arm was exercised through `mock`, not on a native Windows
host. No native Windows execution is claimed for this head.

## Executed evidence

Linux x86_64 CPU/Python lane, Python 3.13.5, CMake 3.31.6, Ninja 1.13,
31 December 2026. Direct module runs and the registered CTest commands:

- `tests/test_sdk_gap_corpus_snapshot.py`: 12 passed, normal and `-O`;
- `tests/test_quality_state_corpus.py`: 15 passed, normal and `-O`;
- `tests/test_issue46_group_a_verifier.py`: 28 passed, normal and `-O`;
- CTest `quality_state_corpus_contract` (+ `_optimized`) and
  `sdk_gap_corpus_snapshot_contract` (+ `_optimized`): 4/4 passed.

Baseline on the same host: the SDK gap module had 8 tests and the quality
state module had 11; the candidate adds 4 and 4 respectively. No full CTest
suite, native Windows run, corpus-backed oracle, codec, pixel, GPU or
performance result is claimed. The real quality-state oracle and SDK gap
capture remain `NOT_RUN` without their private corpus.

## Limits

Draft only: no merge, Ready transition, force-push or release. The old stack
branches and their PRs keep their own owners; #463/#464/#469/#472 are
superseded by this consolidated candidate where main already covers them.
