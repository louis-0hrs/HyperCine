# Issue #321 S3 handoff — ledger population, successor/handoff matrix and completion checklist

**Date:** 2026-12-16
**Lane:** Windows x86_64 CPU/Python, scheduled `wochentags` run
**Status:** REVIEW — Draft PR open; not merged, no Ready transition, no release.
**Scope:** S3 only on top of unchanged Draft #573. S1 (#552) and S2 (#573) are not reworked.

## Identities

| Item | Identity |
| --- | --- |
| Protected `main` merge-base | `78655aac22294a61b28abaf75c389a8b1d9bd0aa` |
| Base branch of this stack: `test/issue321-ledger-schema-20261215` (Draft #573) | head `72bc88322830efe6af1373abacf21e71e7c5fdc0`, tree `23288705265525556a117b10c5bf32f0e7f4c924` |
| Separate predecessor: Draft #552 (`test/issue321-child-input-scope-20261214`) | head `c95f6399d66940b96ef9f089514ac94126ab38f1`; not an ancestor of this branch |
| This change, branch `docs/issue321-ledger-handoff-20261216` | three new files and one one-line identifier correction in `tools/issue321_ledger.py`; the resulting head and tree are read back from the remote after the push and recorded in the issue/PR handoff, not self-referenced here |

## Files changed

| File | Identity | Purpose |
| --- | --- | --- |
| `docs/evidence/issue321-ledger-20261214.json` | 39490 bytes, SHA-256 `5a70052ba06f1d08507ff92171478da218fc79e18d240bf2acfe7a969e1a698c` | Derived qualification ledger; exact output of `tools/issue321_ledger.py` over the eleven committed receipts |
| `docs/validation/ISSUE321_LEDGER_20261214.md` | 21171 bytes, 182 lines, SHA-256 `9ad141cdbb2645902949ddf46f177a0a26d138e0df4c16a7fbcf8377dfbff7f8` | Populated ledger tables, successor/handoff matrix and completion checklist |
| `docs/validation/ISSUE321_HANDOFF_20261214.md` | this file | Exact identities, executed checks, limits and next action |
| `tools/issue321_ledger.py` | one identifier line changed (`local-working-tree-correction` to `local_working_tree_correction`) | Row-id suffix rename only: the dot-joined derived id had tripped `PRIVATE_DNS` as a false positive; no status, claim class, separation, source, count, schema or scanner change |

Only `tools/issue321_ledger.py` is modified among existing files; no test, schema document, receipt, CMake file, workflow, corpus artifact or `upstream/` file is modified.

## Executed on this host

Host: Windows 11 Pro `10.0.26100.9711` x86_64, CPython 3.12.10, Git 2.56.0.windows.2, CMake 3.31.12, Ninja 1.13.2. No private corpus was available or read.

| Command | Result |
| --- | --- |
| `python -B tools/issue321_ledger.py --evidence docs/evidence --output docs/evidence/issue321-ledger-20261214.json` | exit 0; 64 rows from 11 receipts |
| same command with `--check` | exit 0; byte-identical |
| `python -B -O tools/issue321_ledger.py` to a temporary file, then `cmp` with the committed JSON | exit 0 and exit 0; byte-identical |
| `python -B tests/test_issue321_ledger.py` | 12/12 OK, 11.945 s |
| `python -B -O tests/test_issue321_ledger.py` | 12/12 OK, 11.094 s |
| `python -B tests/test_issue321_provenance.py` | 46/46 OK, 5.288 s |
| `python -B ci/test_standalone_gate.py` | 47/47 OK, 6.703 s |
| `python -B ci/test_upstream_immutable.py` | 40 tests OK, 2 skipped, 103.657 s |
| `python -B ci/check_upstream_immutable.py` | PASS (frozen tree `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`) |
| CMake configure, Visual Studio 17 2022 x64, CPU-only, standalone/upstream/benchmarks OFF, tests ON | exit 0; 87 tests registered |
| `ctest --test-dir <build> -C Release -R "issue321_(ledger|provenance)_contract" --output-on-failure` | 2/2 PASS, 16.25 s (`issue321_provenance_contract` 6.19 s, `issue321_ledger_contract` 9.97 s) |
| `python -B ci/privacy_guard.py --staged` before the row-id rename | FAILED: `PRIVATE_DNS` on the dot-joined derived row id (false positive; not a private hostname) |
| `python -B ci/privacy_guard.py --staged` after the row-id rename | PASS on the corrected staged set |
| doc-vs-JSON cross-check | PASS; 64 row ids, 10 status counts, 5 separations, 8 claim classes and 11 source SHA-256 values match the committed JSON |
| `git diff --check` | exit 0; no whitespace errors |
| outgoing privacy guard, installed worktree hooks and pseudonymous author/committer | PASS before push; exact author and committer verified |

## Limits / not claimed

No private corpus, packet, pixel capture, SDK executable or build directory was read. S3 is a docs and evidence slice: it does not claim Windows reference-corpus qualification, native SDK decode, macOS, GPU (CUDA/Metal/Vulkan), standards conformance, performance, hosted CI, merge, Ready transition or release. The ledger records what the committed receipts say and preserves their explicit limitations; hashes prove identity, not correctness. The row-id rename resolves a `PRIVATE_DNS` heuristic false positive without weakening any scanner rule or suppressing a finding, and changes no ledger semantics or counts. Hosted CI at this candidate head is not observed at handoff and remains a separate gate.

## Remaining blocker and next action

The remaining substantive gap is the Windows/reference owner mapping, coordinated with #381: map existing reports to this ledger and identify any concrete still-uncovered interoperability test; any new small export or build must answer that named question with pinned inputs, current tools, bounded execution and separate staging. Historical compiler/source-build attestation remains expressly unresolved and may only be accepted as a documented limitation, not reconstructed or upgraded to PASS.

Next action (one): independent exact-head review of the stacked Draft on top of #573 at `72bc88322830efe6af1373abacf21e71e7c5fdc0`; #573 and #552 remain separate Drafts.
