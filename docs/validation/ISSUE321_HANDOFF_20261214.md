# Issue #321 S3 handoff — ledger population, successor/handoff matrix and completion checklist

**Date:** 2026-12-16, review-fix 2026-12-26
**Lane:** Windows x86_64 CPU/Python, scheduled `wochentags` run
**Status:** REVIEW — Draft PR open; not merged, no Ready transition, no release.
**Scope:** S3 only on top of unchanged Draft #573. S1 (#552) and S2 (#573) are not reworked.

## Identities

| Item | Identity |
| --- | --- |
| Protected `main` merge-base | `78655aac22294a61b28abaf75c389a8b1d9bd0aa` |
| Base branch of this stack: `test/issue321-ledger-schema-20261215` (Draft #573) | head `72bc88322830efe6af1373abacf21e71e7c5fdc0`, tree `23288705265525556a117b10c5bf32f0e7f4c924` |
| Separate predecessor: Draft #552 (`test/issue321-child-input-scope-20261214`) | head `c95f6399d66940b96ef9f089514ac94126ab38f1`; not an ancestor of this branch |
| This change, branch `docs/issue321-ledger-handoff-20261216` | three new files, a one-line identifier correction and CRLF-to-LF normalization in `tools/issue321_ledger.py`, two CRLF controls in `tests/test_issue321_ledger.py` and the schema-document wording update; the resulting head and tree are read back from the remote after the push and recorded in the issue/PR handoff, not self-referenced here |

## Files changed

| File | Identity | Purpose |
| --- | --- | --- |
| `docs/evidence/issue321-ledger-20261214.json` | 39490 bytes, SHA-256 `06d4b946000d87f08b8ccbb2f772e7f344dcc83deddc7eeafd75bb4f1910c349` | Derived qualification ledger; exact output of `tools/issue321_ledger.py` over the eleven committed receipts |
| `docs/validation/ISSUE321_LEDGER_20261214.md` | 21774 bytes, 182 lines, SHA-256 `98ce91ba8b831d182ff562399a4ca6708a55f5c791010565d1ea983e97ceef8b` | Populated ledger tables, successor/handoff matrix and completion checklist |
| `docs/validation/ISSUE321_HANDOFF_20261214.md` | this file | Exact identities, executed checks, limits and next action |
| `tools/issue321_ledger.py` | row-id suffix rename `local-working-tree-correction` to `local_working_tree_correction`; receipt hashing and `--check` byte comparison normalize CRLF to LF | The dot-joined derived id had tripped `PRIVATE_DNS` as a false positive; the normalization makes the committed LF hashes verify identically in LF and CRLF checkouts. No status, claim class, separation, source, count, schema or scanner change |
| `tests/test_issue321_ledger.py` | `digest` normalizes CRLF; two new controls: LF and CRLF receipts derive the same ledger, and a CRLF-formatted ledger passes `--check` | Guards the checkout-independent hash invariant |
| `docs/validation/ISSUE321_LEDGER_SCHEMA_20261214.md` | hash and `--check` invariants state the CRLF-to-LF normalization | Keeps the schema document aligned with the tool |

No receipt, CMake file, workflow, corpus artifact or `upstream/` file is modified.

## Executed on this host

Host: Windows 11 Pro `10.0.26100.9711` x86_64, CPython 3.12.10, Git 2.56.0.windows.2, CMake 3.31.12, Ninja 1.13.2. No private corpus was available or read.

| Command | Result |
| --- | --- |
| `python -B tools/issue321_ledger.py --evidence docs/evidence --output docs/evidence/issue321-ledger-20261214.json` | exit 0; 64 rows from 11 receipts |
| same command with `--check` on this CRLF checkout (`core.autocrlf=true`) | exit 0; byte-identical after CRLF-to-LF normalization |
| same command with `--check` in an LF checkout (`core.autocrlf=false`) | exit 0; byte-identical |
| `python -B -O tools/issue321_ledger.py` to a temporary file, then `cmp` with the committed JSON | exit 0 and exit 0; byte-identical |
| `python -B tests/test_issue321_ledger.py` | 14/14 OK, 13.121 s (CRLF checkout), 13.109 s (LF checkout) |
| `python -B -O tests/test_issue321_ledger.py` | 14/14 OK, 12.978 s |
| `python -B tests/test_issue321_provenance.py` | 46/46 OK, 3.795 s |
| `python -B ci/test_standalone_gate.py` | 47/47 OK, 5.929 s normal, 5.910 s `-O` |
| `python -B ci/test_upstream_immutable.py` | 40 tests OK, 2 skipped, 97.522 s |
| `python -B ci/check_upstream_immutable.py` | PASS (frozen tree `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`) |
| CMake configure, Visual Studio 17 2022 x64, CPU-only, standalone/upstream/benchmarks OFF, tests ON | exit 0; 87 tests registered |
| `ctest --test-dir <build> -C Release -R "issue321_(ledger|provenance)_contract" --output-on-failure` | 2/2 PASS, 15.73 s (`issue321_provenance_contract` 4.09 s, `issue321_ledger_contract` 11.58 s) |
| mutation control: drop receipt CRLF-to-LF normalization | `tests/test_issue321_ledger.py` RED: 2 failures (`test_lf_and_crlf_receipts_derive_the_same_ledger`, `test_positive_ledger_preserves_statuses_and_identity`); restored byte-identically, 14/14 OK |
| mutation control: drop `--check` byte normalization | `tests/test_issue321_ledger.py` RED: 1 failure (`test_crlf_formatted_ledger_passes_check`); restored byte-identically, 14/14 OK |
| `python -B ci/privacy_guard.py --staged` before the row-id rename | FAILED: `PRIVATE_DNS` on the dot-joined derived row id (false positive; not a private hostname) |
| `python -B ci/privacy_guard.py --staged` after the row-id rename and review fix | PASS on the corrected staged set |
| doc-vs-JSON cross-check | PASS; 64 row ids, 10 status counts, 5 separations, 8 claim classes and 11 source SHA-256 values match the committed JSON |
| `git diff --check` | exit 0; no whitespace errors |
| outgoing privacy guard, installed worktree hooks and pseudonymous author/committer | PASS before push; exact author and committer verified |

## Limits / not claimed

No private corpus, packet, pixel capture, SDK executable or build directory was read. S3 is a docs and evidence slice: it does not claim Windows reference-corpus qualification, native SDK decode, macOS, GPU (CUDA/Metal/Vulkan), standards conformance, performance, hosted CI, merge, Ready transition or release. The ledger records what the committed receipts say and preserves their explicit limitations; hashes prove identity, not correctness. The row-id rename resolves a `PRIVATE_DNS` heuristic false positive without weakening any scanner rule or suppressing a finding, and changes no ledger semantics or counts. The review-fix normalizes CRLF to LF for receipt hashing and `--check` comparison, closing the LF/CRLF checkout split found by the 2026-12-18 Linux verification and the 2026-12-26 Windows CRLF verification; a CRLF-formatted ledger is compared on its LF-normalized bytes, not accepted with altered content. Hosted CI on a candidate head is recorded separately in the PR/issue handoff and is not a local claim.

## Remaining blocker and next action

The remaining substantive gap is the Windows/reference owner mapping, coordinated with #381: map existing reports to this ledger and identify any concrete still-uncovered interoperability test; any new small export or build must answer that named question with pinned inputs, current tools, bounded execution and separate staging. Historical compiler/source-build attestation remains expressly unresolved and may only be accepted as a documented limitation, not reconstructed or upgraded to PASS.

Next action (one): independent exact-head review of the stacked Draft on top of #573 at `72bc88322830efe6af1373abacf21e71e7c5fdc0`; #573 and #552 remain separate Drafts.
