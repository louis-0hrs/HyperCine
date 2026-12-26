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
