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
  a bounded snapshot hash of the resolved probe path taken before the first
  frame and re-derived after the last, so a replacement still present at the
  post-run re-check is refused (limits below);
- the symlink controls from #464, #469 and #472, ported to the current
  `read_verified` API and the current SDK gap test module: an artifact that
  resolves through a final-component link or a linked parent directory is
  refused even when its bytes and length match the index entries;
- the Windows link-privilege skip and its fail-closed guard.

No tool, product, CTest registration, workflow, budget, corpus or frozen
`upstream/` file changes.

## Probe identity: what the check does and does not prove

`probe_identity` hashes the probe through the same snapshot reader used for
corpus artifacts (`verified._hash_artifact(path.parent, path.name,
MAX_ARTIFACT_BYTES)`): the probe's parent directory is opened as a snapshot
root, the final component is opened without following a link (POSIX
`O_NOFOLLOW`; Windows reparse-point refusal), and the digest covers the
bounded bytes read from that opened handle. A missing, linked or unsafe probe
becomes `ValueError("probe missing or unsafe")` without echoing the path.

`replay_corpus` takes that digest before the first frame launch, passes the
resolved probe path to each `run_probe` call, and re-derives the digest after
the last frame. If the two digests differ, the replay is refused with
`"probe binary changed during the replay"`. The reported `probe_sha256` is
the pre-run digest.

The check is deliberately not an atomic execution binding:

- no descriptor or inode is retained across the replay; `run_probe` resolves
  and launches the probe path anew for every frame;
- the pre- and post-run digests are two separate snapshot reads, so a probe
  swapped and restored between them (or replaced only for one frame) is not
  detected; only a replacement that persists until the post-run re-check is
  refused;
- the reported digest therefore does not by itself prove that every launched
  frame ran exactly those bytes; binding execution to one opened descriptor
  would require a different change;
- the CLI resolves `--probe` with `Path.resolve()` before `replay_corpus`, and
  `replay_manifest` resolves it again before launch. A symlinked probe
  argument is therefore followed to its target before the identity check; the
  no-follow refusal of a final-component link and a linked parent directory
  is the corpus-artifact property below, not a refusal of a probe symlink.

Corpus snapshot identity (`TRANSFER_SHA256.tsv`, manifests and archetypes) is
the separate path/symlink property in the next section: `read_verified` and
`_read_snapshot` open only retained directory handles and refuse a
final-component link or linked parent even when bytes and length match.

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

Native versus mock coverage at this head:

- Native POSIX (this Linux host): the three symlink controls run against
  real filesystem symlinks through the POSIX `Directory` path. This covers
  final-component refusal, linked-parent refusal and acceptance of an
  unrelated link; it does not execute the Windows `Directory` branch.
- Mock only: `test_only_a_missing_link_privilege_is_skipped` patches
  `os.name` and `os.symlink` and passes an `OSError` with `winerror` 1314. It
  checks the skip predicate and the fail-closed generic error arm, not a real
  `SeCreateSymbolicLinkPrivilege` denial, and it does not exercise
  `_win_open`, `CreateFileW` or NTFS reparse-point refusal.
- Native Windows: RUN on the paired Windows node AgentiVM (Windows x64,
  Python 3.12.10, git 2.56.0.windows.2, Developer Mode
  `AllowDevelopmentWithoutDevLicense=1`, medium integrity). `os.symlink`
  created a real symlink, and direct module runs passed with no skips: SDK
  gap 12, quality state 16, issue46 28, each normal and `-O`. The three symlink controls therefore ran against real
  NTFS symlinks and exercised the Windows `Directory`/`_win_open`
  reparse-point refusal and linked-parent refusal natively. No CTest entry
  was run on Windows.
- Still mock only: the denied-privilege arm (a real `winerror` 1314 from
  `os.symlink`) was not triggered natively because this host has Developer
  Mode; its skip predicate is covered by the patched test only.

## Executed evidence

Linux x86_64 CPU/Python lane, CMake 3.31.6, Ninja 1.13, 31 December 2026.
Direct module runs used Python 3.13.5; the minimal CTest tree resolved Python
3.12.13. Direct module runs and the registered CTest commands:

- `tests/test_sdk_gap_corpus_snapshot.py`: 12 passed, normal and `-O`;
- `tests/test_quality_state_corpus.py`: 16 passed, normal and `-O`;
- `tests/test_issue46_group_a_verifier.py`: 28 passed, normal and `-O`;
- CTest `quality_state_corpus_contract` (+ `_optimized`) and
  `sdk_gap_corpus_snapshot_contract` (+ `_optimized`): 4/4 passed.

Windows x64 direct-module lane on node AgentiVM, Python 3.12.10, 31 December
2026: `test_sdk_gap_corpus_snapshot.py` 12 passed, `test_quality_state_corpus.py`
16 passed, `test_issue46_group_a_verifier.py` 28 passed, each normal and `-O`,
no skips. CTest was not run on Windows.

Baseline on the same host: the SDK gap module had 8 tests and the quality
state module had 11; the candidate adds 4 and 5 respectively. No full CTest
suite, Windows CTest run, corpus-backed oracle, codec, pixel, GPU or
performance result is claimed. The real quality-state oracle and SDK gap
capture remain `NOT_RUN` without their private corpus. The probe identity
check is non-atomic as described above; no claim is made that it binds every
frame launch to a retained descriptor.

## Limits

Draft only: no merge, Ready transition, force-push or release. The old stack
branches and their PRs keep their own owners; #463/#464/#469/#472 are
superseded by this consolidated candidate where main already covers them.

Remaining blockers: a native Windows run of the real denied-privilege skip arm
(host without Developer Mode or elevation); the real quality-state oracle and
SDK gap capture (`NOT_RUN` without their corpus); CTest registration runs on
Windows; and a full strict CTest aggregate for this draft.
