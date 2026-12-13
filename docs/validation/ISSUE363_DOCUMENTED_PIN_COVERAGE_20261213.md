# Documented reference pin: independent review and coverage correction (#363 S4)

Reviewed Draft: [#513](https://github.com/louis-0hrs/HyperCine/pull/513) at
`7cee7351fd5f9beddee905b543395893fbee4678`, tree
`6b535de7abe438f0671800fd08d03e418bf63c0a`, base `main`
`bbeb8eb5d7d2066cce5ef9c24e2b1f598da7770e`.
Correction: this branch, stacked on that head; one test file plus this
receipt.

## What the review found

The new `DocumentedPinTests` is a real control for the three documents it
lists: on the reviewed head one rotated pin in each of them is reported. Its
own purpose is wider than that, so three findings:

1. **Coverage defect.** The verifier's tree pin and the baseline commit are
   quoted by 74 tracked `.md`/`.json` files (33 with the tree, 59 with the
   commit, 18 with both), and the
   new map covers three. On the reviewed head, rotating the pin in
   `docs/UPSTREAM.md`, `AGENTS.md` or `docs/NEXT_INVERSE_STAGE_144.md`
   leaves the whole module green. `docs/UPSTREAM.md` is the document that
   *defines* the baseline commit, and `docs/NEXT_INVERSE_STAGE_144.md` is the
   sibling of the one dated proposal the change does include.
2. **Hosted attribution.** The pull-request jobs tested the test merge
   `1d95219` (tree `3a267549a84ff25ee61ba643adaeadc83be3453c`), which is the
   head merged into the newer `main` `bbeb8eb5`; that main had advanced by
   five files since the head's parent `d83b843`. The merge tree therefore is
   not the head tree, and the hosted counts are a test-merge result, not a
   head-tree result.
3. **Prose.** The summary says the tree pin is quoted in `README.md`; that
   file quotes only the baseline commit, which is also what the map requires.

## What this correction changes

One file, `ci/test_upstream_immutable.py` (+26/-12): `DOCUMENTED_PINS` adds
`AGENTS.md`, `THIRD_PARTY_NOTICES.md`, `docs/UPSTREAM.md` and
`docs/NEXT_INVERSE_STAGE_144.md`, and the mutation control iterates every
listed document and pin instead of one README token. A comment states the
rule: current provenance and design statements are listed; dated receipts,
dated host tables and generated JSON evidence record what was checked then and
are not rewritten when the pin moves. The module's two test names and the
CTest registration are unchanged.

## Evidence on this host

Windows 11 Pro `10.0.26100`, x86_64, CPython 3.12.10, no GPU path.

| Tree | Rotated pin | `DocumentedPinTests` |
| --- | --- | --- |
| reviewed head `7cee735` | `README.md` baseline | RED |
| reviewed head | `docs/validation/frozen_reference_gates_363.md` tree | RED |
| reviewed head | `docs/SCALAR_INVERSE_STAGE_144.md` tree | RED |
| reviewed head | `docs/UPSTREAM.md` baseline | **GREEN** |
| reviewed head | `AGENTS.md` baseline | **GREEN** |
| reviewed head | `docs/NEXT_INVERSE_STAGE_144.md` tree | **GREEN** |
| corrected | all seven listed documents, each pin (8 rotations) | RED |
| corrected | unmodified tree | GREEN |

Each mutation replaced one 40-hex token in a copied document, ran the focused
class, and restored the file; the worktree was clean again after every case.
The reviewed-head module ran 29 tests with 2 host-gated skips in 95.171 s; the
corrected tree the same 29/2 in 103.341 s normal and 93.926 s under `-B -O`.
The two skips are the existing POSIX-only executable-bit control.

## Strict gate

Serial SDK-free Windows MSVC Release gate on the corrected working tree:
`181/181` PASS, 0 failed, 0 skipped, 2055.88 s, through
`ci/run_standalone.py --system Windows --machine x86_64`, which also checks
the registered inventory against `REQUIRED` and the frozen `upstream/` tree;
`scalar_original_stage_replay` is `NOT_RUN` (no scalar-oracle root here).
`ci/check_upstream_immutable.py` PASS (`837528ef…`), `git status --porcelain
upstream/` empty, `ci/workflow_event_matrix.py` `7 workflows, 8 events, 66 job
instances, 15 rules`, and `ci/workflow_hardening.py` contract holds.
`ci.test_standalone_gate`, `ci.test_workflow_hardening`,
`ci.test_workflow_event_matrix` and `ci.test_runner_capability` together ran
156 tests, 0 failures.

## Limits

- The map is an explicit reviewed list, not a discovery rule. A new current
  document that quotes the pin is still a review step; only the seven listed
  documents are enforced.
- No `upstream/` byte, corpus, workflow, CMake/CTest registration or
  production source changes; no native GPU or macOS result is claimed.
- The hosted counts in #513 belong to the test merge, not to its head; this
  receipt does not restate them as head-tree results.

## Next action

The #513 author decides whether to fold this coverage into #513 or extend it
on its own branch; the review of the remaining slices stays with their
owners. No merge, Ready transition or release.
