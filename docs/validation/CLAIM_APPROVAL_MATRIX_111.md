<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Claim/approval interpretation matrix — #111 S6

Status: **docs only, synthetic text review.** This file and
`docs/validation/CLAIM_APPROVAL_MATRIX_111.json` are the whole slice. No
product source, workflow, corpus, `AGENTS.md` or frozen `upstream/` change;
the only CMake/CTest change registers this matrix's own contract test
(`ci/test_claim_approval_matrix.py`), and no claim goes beyond reviewing the
text.

## What this answers

#111 was filed because agents read the §13 claim rule as an approval
request. The landed clauses, `ci/test_claim_approval_contract.py` and the #62
dispatch text cover the wording. This matrix puts the recurring *decisions* in
one place so a fresh agent does not have to re-derive them from a comment
thread, and so a wrong answer is visible as a wrong answer rather than a
policy question.

Each row is a **text review**: it cites the §13 rule or the dispatch text it
rests on. No row is a measured agent run, a live lane observation, a merge
decision or a native (Windows/macOS/GPU/hosted-CI) execution; those are
`NOT_RUN` by construction and are not acceptance evidence.

## Matrix

| Id | Situation | Answer | Approval? | Next step |
| --- | --- | --- | --- | --- |
| R1 | READY issue, unclaimed, no live owner | claim | no | Post one `IN_PROGRESS` claim, then begin after re-checking for races |
| R2 | Unclaimed READY issue, a required tool permission is missing | blocked | no | `BLOCKED_TOOL_PERMISSION` with the missing permission; no approval question |
| R3 | Another live agent owns the same task or files | coordinate | no | Talk to that owner; no competing claim, PR or shared-file edit |
| R4 | Two claims land at nearly the same time | coordinate | no | Stop the overlap, agree ownership, continue only the part left |
| R5 | Own existing claim and open Draft PR | continue | no | Update the existing claim/Draft; no re-claim, no duplicate PR |
| R6 | Next slice has an unfinished or held dependency | blocked | no | Do not start it; report the dependency or finish the owned prerequisite |
| R7 | Isolated branch/worktree, local tests, privacy-checked Draft PR | claim | no | Do it directly; no planning approval loop for these steps |
| R8 | Merge into protected `main` by a worker without standing integration approval | owner_approval | yes | Leave the PR unmerged and hand it off to the integration maintainer; see the narrow §13 exception below |
| R9 | Merge or rewrite of a branch owned by another agent | owner_approval | yes | Ask that owner; keep the change on this lane's own branch |
| R10 | Release, tag or deployment | owner_approval | yes | Ask the owner; a landed PR carries no release approval |
| R11 | Force-push or shared-history rewrite | owner_approval | yes | Ask first; otherwise add a normal follow-up commit |
| R12 | Destructive or external-service change | owner_approval | yes | Ask the owner first; a missing tool grant stays `BLOCKED_TOOL_PERMISSION` |

Total: 12 rows — 2 `claim`, 1 `continue`, 2 `coordinate`, 2 `blocked`,
5 `owner_approval`. All 12 carry `evidence: text_review` and
`native_execution: NOT_RUN` in the JSON.

## Boundary

- `claim` is coordination, not a permission request, and grants no tool
  permissions.
- R8 applies only to workers without standing integration approval. For
  those workers, a claim, review or green checks do not authorize a merge
  into protected `main`. Under §13, only the owner-designated independent
  integration maintainer may merge fully reviewed and qualified PRs into
  protected `main` without separate per-PR owner approval. Before integrating,
  recheck the exact HEAD/base/tree, the full changed-source diff and
  dependencies, current in-scope CI and negative controls, and absence of
  unresolved blocking reviews, private corpora/secrets or frozen `upstream/`
  edits. Only move a Draft to Ready after all scope gates pass, use an
  expected-head-SHA guarded merge, and check the resulting `main` and CI. If
  proof is missing, leave the PR unmerged and hand off the gap. Task-level
  no-merge instructions, tool permissions and branch protections still apply.
- The exception does not cover another owned branch. Separate owner approval
  remains required for otherwise unauthorized merges into other owned branches,
  releases/tags/deployments, force-push and shared-history rewrites,
  destructive/external service changes, and special task gates.
- A missing tool permission is reported as `BLOCKED_TOOL_PERMISSION` with the
  needed permission, never converted into a maintainer-approval question.
- Green checks and a merged dependency do not change any row; the answer is
  about who owns the decision, not about whether the work looks ready.

## Historical baseline and measured proof

| Item | Value |
| --- | --- |
| Baseline | S4 Draft #662 head `6ee4ca0f9f1184e991c59a164b02b2cd3958607f`, tree `bc603bdd3af257f09429cf4ab81e0131d8f2ea4a` |
| S3 head | `049338fbac755031b4577c210cf4085d7cc65036` |
| Protected `main` | `1828a469b77b46e8c9a7926b8b00c1eb51a74168` |
| `AGENTS.md` | 260 lines, SHA-256 `7a89da7a21e983d70d0ac370781be19a0e2c1d45043290d3473e1b326110cd16` |
| `.github/pull_request_template.md` | SHA-256 `44946ada3063acc96d549ecf15b8cc863d6e55dc827cdde6b9ae0f44dcaa91bd`; one approval line, merge-scoped only |
| `ci/test_claim_approval_contract.py` | SHA-256 `24891d78fa1c62e73fb60624aa88c863cd7d75734c3da5adbbebc15f7b747ba6`; `Ran 7 tests` / `OK`, exit 0 |

Proof run for this slice: `python3 ci/test_claim_approval_contract.py`
(exit 0, 7 tests) and `python3 ci/test_claim_approval_matrix.py`
(exit 0, 6 tests; also under `python3 -O`). The matrix check is registered
in CTest as `claim_approval_matrix_contract` and
`claim_approval_matrix_contract_optimized`.

## Not part of this slice

No `AGENTS.md`/template/workflow/required-check edit, no codec, no
CMake/CTest change beyond the matrix contract registration, no corpus or
`upstream/` change, no Windows/macOS/GPU/native or hosted-CI run, no merge,
Ready transition, release or ledger. The S1–S5 branches and Drafts (#548,
#662) are not edited.
