<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Claim/approval boundary contract — #111

Status: **docs plus one Python contract module.** No product source,
CMake/CTest registration, workflow, corpus or frozen `upstream/` change. The
only added file is `ci/test_claim_approval_contract.py`. Nothing here
qualifies a codec, a pixel result, GoPro interoperability or SMPTE VC-5.

## 1. What this record answers

#111 was opened because agents stopped at "waiting for your approval to claim
the issue and open a Draft PR" even though `AGENTS.md` §13 already says that a
claim is coordination, not a permission request. The wording landed through
#113; the §13 text on this baseline already carries it. A sentence that was
misread once can be rewritten or reflowed back without any test noticing, so
the landed clauses are now checked instead of trusted.

`ci/test_claim_approval_contract.py` reads `AGENTS.md` and reports a finding
when

- §13 is gone,
- one of the six load-bearing clauses is removed,
- the retained approval boundary bullet disappears or stops naming an action
  that still requires owner approval, or
- a sentence turns a claim back into an approval request, including the
  "ask or wait for the maintainer before claiming" phrasing that was reported.

The last rule follows the negation rather than the keywords: a §13 sentence
that mentions approval and a claim is accepted only when it negates the
request, which is how the boundary is phrased today. That keeps
"Do not request maintainer approval to claim" green and
"only after the maintainer has approved the claim" red.

## 2. Baseline and measured state

| Item | Value |
| --- | --- |
| `origin/main` | `63004f4d5d1639350bb2104f5afc08ae381cd06d` |
| `AGENTS.md` | 260 lines; SHA-256 `a1247cec05cfc01c22ab720b8f4493f72c998c05d43bbdade379b47c6849a94e` (Windows CRLF checkout bytes) |
| §13 | heading at line 183, 13 bullets, last section of the file |
| `**Claim before editing:**` | 1 occurrence |
| `**Claim is not a permission request:**` | 1 occurrence |
| `re-check other comments for races` | 1 occurrence |
| `**Retained approval boundary:**` | 1 occurrence |
| `a claim grants no tool permissions` | 1 occurrence (wrapped across two lines) |

The wrap is why every check normalises the text first: a hyphen at a line end
is joined to the next word and the remaining whitespace is collapsed. A clause
therefore stays checkable when the Markdown is reflowed, and the mutation
helper deletes it through the same wrapping.

## 3. Documentation audit (measured, no edit needed)

The slice plan also asked whether any human-facing document still tells an
agent to obtain approval before claiming. Grepped on this baseline:

| File | Claim/approval instruction | Result |
| --- | --- | --- |
| `CONTRIBUTING.md` | none; line 10 points to `AGENTS.md` for agent claims and branch ownership | no hit |
| `docs/README.md` | none | no hit |
| `docs/PRIVACY.md` | none | no hit |
| `.github/pull_request_template.md` | none | no hit |

The search was `approv{a-z}*` within 80 characters of `claim`, in both
orders, case-insensitive. It returned no match, so wording was **not** edited:
there was nothing to correct. The plan's S2 slice is a verification result
here, not an unrecorded change.

## 4. Contract rules and their clauses

| Rule | Clause that must stay in §13 |
| --- | --- |
| `claim-before-editing` | `**Claim before editing:**` |
| `claim-is-not-a-permission-request` | `**Claim is not a permission request:**` |
| `claim-approval-not-requested` | `Do not request maintainer approval to claim` |
| `recheck-after-claiming` | `After claiming, re-check other comments for races` |
| `claim-grants-no-permissions` | `claim grants no tool permissions` |
| `blocked-tool-permission` | `report `BLOCKED_TOOL_PERMISSION` if rights are missing` |
| `retained-approval-boundary` | the `**Retained approval boundary:**` bullet exists |
| `retained-approval-actions` | that bullet still names `releases/tags/deployments`, `force-push/shared-history rewrites`, `product qualification` and `merges into another owned branch` |
| `positive-claim-approval` | no sentence pairs an approval word with a claim unless it negates the request |
| `section-missing` | the `## 13.` heading exists |

## 5. Measured controls

`python3 -B -m unittest ci.test_claim_approval_contract -v` — **5 tests, 0
failures**, also under `python3 -B ci/test_claim_approval_contract.py` and
`python3 -O -B -m unittest ci.test_claim_approval_contract`.

One mutation per rule is applied in memory; the unmodified text must stay
clean, so a rule that fires on everything is caught too.

| Mutation | Rules reported |
| --- | --- |
| rename the `## 13.` heading | `section-missing` |
| delete the `**Retained approval boundary:**` bullet | `retained-approval-boundary`, `blocked-tool-permission` |
| delete `product qualification` (and each of the other three actions) | `retained-approval-actions` |
| delete `**Claim before editing:**` | `claim-before-editing` |
| delete `**Claim is not a permission request:**` | `claim-is-not-a-permission-request` |
| delete `Do not request maintainer approval to claim` | `claim-approval-not-requested` |
| delete `After claiming, re-check other comments for races` | `recheck-after-claiming` |
| delete `claim grants no tool permissions` | `claim-grants-no-permissions` |
| delete `report `BLOCKED_TOOL_PERMISSION` if rights are missing` | `blocked-tool-permission` |
| append "Post `IN_PROGRESS` only after the maintainer has approved the claim." | `positive-claim-approval` |
| append "Wait for the maintainer before claiming the issue." | `positive-claim-approval` |
| append "Do not request maintainer approval to claim; coordinate." | none (negation accepted) |
| append "Do not wait for the maintainer before claiming; coordinate." | none (negation accepted) |
| insert "Approval is required to claim an issue." before §13 | none (scoped to §13) |

**14 mutations cover 10 rules**; the bullet deletion fires the tool-permission
clause as well because that clause is inside the bullet, which is why the
per-rule mutation for it deletes the sentence instead. The sentence rule
matches the claim word family (`claim`, `claims`, `claiming`), because the
reported instruction was phrased as "waiting for approval before claiming".

**Real-file control.** Deleting the `**Claim is not a permission request:**`
clause from `AGENTS.md` on disk made the module report **2 failures** (the
rule and the mutation-matrix test) and the restored file reproduced SHA-256
`a1247cec…` exactly, with the module green again. The committed text is
byte-identical to the baseline.

## 6. Full gate on this head

Windows 11 Pro `10.0.26100`, x86_64, 16 logical CPUs, CPython 3.12.10,
MSVC 19.44.35229 (Build Tools), CMake 3.31.12, Ninja 1.13.2, FFmpeg 9.0.2.
Configure: `Release`, upstream OFF, standalone ON, tests ON,
CUDA/Metal/Vulkan OFF, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`,
`CMAKE_EXPORT_COMPILE_COMMANDS=ON`. Configure and build exited 0.

- `ci/run_standalone.py --system Windows --machine x86_64` with
  `HYPERCINE_STANDALONE_CTEST_JOBS=1`: **PASS**, 184 registered / 184
  passed / 0 failed / 0 skipped, 2518.76 s, `scalar_original_stage_replay`
  `NOT_RUN` (no original scalar oracle root configured here).
- `ci/test_claim_approval_contract.py`: 5 tests, 0 failures, normal,
  standalone and `-O`.
- `ci/test_workflow_hardening.py`: 47 tests, 0 failures, normal and `-O`.
- `python3 -B -m unittest discover -s ci -p 'test_privacy*.py' -v`: **158
  tests, OK**, 17 skipped, 0 failures, 2204.80 s. The skips are the
  host-gated POSIX shell-hook arms, which do not run on Windows; they are
  skipped, not passed.

The new module is not registered in CTest, so the inventory above is the
unchanged 184 tests: this slice adds no native or Python CTest entry.

## 7. What this record does not establish

- **Routing.** The routing workflow pins its exact step list, and the plan's S4
  slice belongs to that workflow's owner. The new module is therefore not yet
  started by a workflow: it was executed locally on this head, and a green
  hosted routing job would not prove it ran.
- **Hosted CI, native GPU, macOS and sanitizer lanes.** Not run here.
- **Product or protocol authority.** This checks repository prose. It does not
  grant merge rights, relax the retained approval boundary or replace section
  12, and it changes no workflow, permission or branch rule.

## 8. Next action

The routing-workflow owner adds `ci/test_claim_approval_contract.py` to
`.github/workflows/ci-workflow-routing.yml` (paths filter plus one run step)
under the existing frozen workflow-step gate — S4 of the plan; that edit is not
made here.


## 9. S7 evidence receipt and handoff

> Historical receipt (2026-12-19). The measured identities and results below
> are unchanged; the recommendation in §9.5 is the one recorded at the time.
> For the current handoff and its authority limits, see §10.

This section is slice **S7** of the 2026-12-13 slice plan on #111: one evidence
receipt for slices S1–S6. It appends to this document only; sections 1–8 and
every file in the S1–S6 branches stay unchanged. Nothing here turns a matrix
row into a measured agent run, a merge or an approval.

### 9.1 Identities and changed files

| Item | Value |
| --- | --- |
| Slice-plan base `main` | `1b2d4f63c34bb66bf32145598465923db7da08ab` |
| Stack base `main` | `63004f4d5d1639350bb2104f5afc08ae381cd06d`, tree `6e6fa552e1d71ba9a6f32de283f520c3062ed761` |
| S1/S3 head (Draft #548) | `049338fbac755031b4577c210cf4085d7cc65036`, tree `e1c4fe6fd31b46d82ca6da7bf3e5996e7ae721a7` |
| S4 head (Draft #662) | `6ee4ca0f9f1184e991c59a164b02b2cd3958607f`, tree `bc603bdd3af257f09429cf4ab81e0131d8f2ea4a`, parent `049338fbac755031b4577c210cf4085d7cc65036` |
| S6 head (Draft #665, S7 base branch) | `08218cfa84fa4a1e0c83e144972f4e2193e0870e`, tree `8343693cc68f2dad53fe89b699afaf1bced32a96`, parent `6ee4ca0f9f1184e991c59a164b02b2cd3958607f` |
| Current `origin/main` at S7 (composition only) | `1075c814ae757b5dcb649c7653f285573218ed48`, tree `c2a1df6895813951c711c3ba93006c96d9ef14ae` |

The S1–S6 stack against `63004f4` changes **5 files, +808/−0**:
`.github/workflows/ci-workflow-routing.yml` (+8),
`ci/test_claim_approval_contract.py` (+370),
`docs/validation/CLAIM_APPROVAL_BOUNDARY_111.md` (+162),
`docs/validation/CLAIM_APPROVAL_MATRIX_111.json` (+190) and
`docs/validation/CLAIM_APPROVAL_MATRIX_111.md` (+78). S7 itself adds one
docs-only commit on the S6 head that appends this section; that commit's tree
equals the S6 tree except for this document. S7 adds no CMake/CTest entry,
product source, workflow, `AGENTS.md`, template, corpus or frozen `upstream/`
file.

Composition with current `origin/main` `1075c814` was computed cleanly
(`git merge-tree --write-tree` -> tree
`f9c41355b88eaf12adfd711071870527f2ace822`) and is **composition only, not
run**; the stack still targets its base branch and must be rebased or retargeted
if #662 or #665 moves or lands.

### 9.2 Slice results carried by this receipt

| Slice | Delivery | Measured result |
| --- | --- | --- |
| S1 | Draft #548 commit `049338fb` | New `docs/validation/CLAIM_APPROVAL_BOUNDARY_111.md` and `ci/test_claim_approval_contract.py`: 5 tests, 14 mutations covering 10 rules; a real-file `AGENTS.md` mutation failed 2 tests and the restored file reproduced SHA-256 `a1247cec…`; full serial strict standalone 184/184, 2518.76 s; `test_privacy*.py` 158 tests OK (17 host-gated skips), 2204.80 s; `test_workflow_hardening` 47 tests normal and `-O`. |
| S2 | verification result, no edit | The documentation audit of `CONTRIBUTING.md`, `docs/README.md`, `docs/PRIVACY.md` and `.github/pull_request_template.md` found no claim-approval instruction to correct; no document was edited. |
| S3 | Draft #548 commit `049338fb` | The contract module checks the six load-bearing §13 clauses, the retained approval boundary and the negation-aware sentence rule; 14 in-memory mutations, a real-file mutation and the full gate above. |
| S4 | Draft #662 commit `6ee4ca0f` | `ci-workflow-routing.yml` (+8) and `test_claim_approval_contract.py` (+113): 7 tests OK (5 existing + 2 routing-wiring tests) with 6 new in-memory mutations; routing job SUCCESS on push run `50388924317` and pull_request run `50389183356`; hosted 11 SUCCESS, 1 SKIPPED (push-event installed-hooks sibling skipped by its own guard); CPU Reference 106 tests, 2 host-gated skips, 323.92 s; standalone Windows/Linux/ASan each 184/184; reverting the workflow to the #548 base failed 2 tests. |
| S5 | comment only, #62 comment `7855575664` | One dispatch-index note; re-read #62 showed one note, no duplicate or conflicting claim instruction; the PR template keeps exactly one approval line (`This draft PR does not imply approval to merge.`); no file edited. |
| S6 | Draft #665 commit `08218cfa` | Two new docs files (`CLAIM_APPROVAL_MATRIX_111.json` 190 lines, `CLAIM_APPROVAL_MATRIX_111.md` 78 lines): 12 rows, answers `claim=2, continue=1, coordinate=2, blocked=2, owner_approval=5`; `evidence=text_review` and `native_execution=NOT_RUN` on all 12 rows; `approval_required=true` exactly on the 5 `owner_approval` rows; 7 contract tests OK on the #665 head (Linux lane). |

The plan's baseline numbers (`93/93` CTest, 158 privacy tests, 100 workflow
tests) were measured at `1b2d4f6`; on this stack the current counts were
re-measured at the S7 tested head below.

### 9.3 Fresh rerun on the S7 tested head

Host: Windows 11 Pro `10.0.26100`, x86_64, 16 logical CPUs, CPython
3.12.10, MSVC 19.44.35229 (Build Tools), CMake 3.31.12, Ninja 1.13.2,
FFmpeg 9.0.2. A fresh local build directory was configured from the S6 tree
(`08218cfa`, tree `8343693c`), which equals the S7 commit's source except for
this appended document. Configure: `Release`, upstream OFF, standalone ON, tests
ON, CUDA/Metal/Vulkan OFF, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`,
`CMAKE_EXPORT_COMPILE_COMMANDS=ON`. Configure exited 0 (61.7 s) and the build
exited 0 (141/141 Ninja targets, 49 executable links).

| Command (on the S7 tested head) | Exit | Result |
| --- | ---: | --- |
| `python -B ci/run_standalone.py --system Windows --machine x86_64` (`HYPERCINE_STANDALONE_CTEST_JOBS` unset = 1) | 0 | **PASS**, 184 registered / 184 passed / 0 failed / 0 skipped, JUnit 184 testcases with 0 failures/errors/skips, CTest real 2550.18 s, wall 2566 s, `scalar_original_stage_replay` `NOT_RUN`, `windows_binaries` `NOT REQUIRED` |
| `python -B ci/test_claim_approval_contract.py` | 0 | 7 tests OK (0.029 s); also `-m unittest` normal 7 OK (0.029 s), `-O` 7 OK (0.037 s), standalone 7 OK (0.034 s) |
| `python -B -m unittest discover -s ci -p 'test_privacy*.py' -v` | 0 | 158 tests OK, 17 host-gated POSIX skips, 2242.638 s |
| `python -B -m unittest discover -s ci -p 'test_workflow*.py' -v` | 0 | 103 tests OK, 6.258 s |
| `python -B -m unittest ci.test_workflow_hardening` and `-O` | 0 | 47 tests OK each (4.498 s / 4.508 s) |
| `python -B ci/workflow_event_matrix.py` | 0 | `OK: 7 workflows, 8 events, 66 job instances, 16 rules` |
| `python -B -m unittest ci.test_workflow_event_matrix ci.test_runner_capability` | 0 | 66 tests OK (2.925 s) |
| `python -B -m unittest ci.compute_policy.tests.test_routing_scope` and `-O` | 0 | 18 tests OK each (1.582 s / 1.347 s) |
| `python -B ci/leak_scope.py` | 0 | PASS |
| `python -B -m unittest ci.test_ci_performance ci.test_check_leak_runtime` | 0 | 52 tests OK, 4 host-gated skips (1.968 s) |
| `python -B ci/test_standalone_gate.py` | 0 | 47 tests OK (6.662 s) |
| `python -B ci/check_upstream_immutable.py`; `git status --porcelain upstream/` | 0 | PASS (frozen tree `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`); empty |

Local evidence SHA-256 (not committed): gate log
`5f0e90264c9e7a9ab98ddb93eae70ed86add6338fd130590aa839185575c32f1`;
`standalone-gate.json`
`c8f276441d4af05b8f0de1765f4a430baf319ddf908f854cfab78e32f38afb95`;
`standalone-results.xml`
`30e105b31357b24fa30c8838333b698f80c509ccf4a1b910b5c42fd9436d70dc`;
`registered-tests.json`
`c4134b5fa19875dcaad83dafa01419a9d075907aa8e3bdd10e1a732dec9290ae`;
privacy log
`6737b320082b5656922dabb198211d1e4a75dccfd781c3f9dffb37d063ba9137`;
workflow log
`bff5d7610fd8171cac611cf7b78e390e2edd5d9b816986fdb76cf7b6b35d9c79`;
build log
`815285a5587b26af9228a04732dd4ca7987a1ec5fcd3031933af8107357258f5`.

### 9.4 What this receipt does not establish

- **Hosted CI at the S7 head.** Not run or not yet complete when this receipt
  was written; earlier hosted results at S4/S6 heads are not substituted.
- **Other platforms and lanes.** Linux and macOS native runs on this S7 head,
  ASan/UBSan builds, native GPU (CUDA/Vulkan/Metal), and the external SDK or
  GoPro corpus lanes were not run here; `scalar_original_stage_replay` is
  `NOT_RUN`. The Windows gate ran CPU-only with no GPU.
- **Composition with `origin/main`.** The clean merge-tree result is a composition
  check only; no build, CTest or hosted run was executed on that composed tree.
- **Authority.** This checks repository prose and its Python contract. It does
  not grant merge rights, relax the retained approval boundary or replace
  section 12; no codec, pixel, VC-5, GoPro interoperability or conformance
  claim is made.

### 9.5 Next action

Ordinary maintainer approval for the protected-main merge of the S1–S6 stack
(or its rebased/retargeted successor after #662/#665 move) — not an approval to
claim. No merge is performed here.

## 10. Current S7 handoff under `AGENTS.md` §13

Workers without standing integration approval still need owner approval to
merge into protected `main`; that requirement is not approval to claim work.
Under [current §13](../../AGENTS.md#13-issue-first-agent-coordination--handoff-mandatory),
only the owner-designated independent integration maintainer has standing
approval to merge fully reviewed and qualified PRs into protected `main`
without separate per-PR owner approval. All §13 integration and publication
gates apply, and a narrower task-level no-merge instruction still controls.
This receipt grants no authority.

See the [refreshed stack handoff on #111](https://github.com/louis-0hrs/HyperCine/issues/111#issuecomment-8089919134)
and the [corrected R8 qualification on #665](https://github.com/louis-0hrs/HyperCine/pull/665#issuecomment-8106454015).
Before taking up S7 for integration, the maintainer should verify the
prerequisites in order (#548, #662, #665), then recheck #673 at its exact head,
base and tree with the applicable checks and review gates. The Windows run
in §9 is historical evidence only; it does not qualify the refreshed tree.
