# Required-aggregate receipt — S7 (#364)

Status: **evidence and documentation only.** This is S7 of the follow-up plan
for [#364](https://github.com/louis-0hrs/HyperCine/issues/364) (plan comment
[7802730740](https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7802730740),
2026-12-17T10:19:11Z). It adds this one receipt and changes no workflow,
ruleset, branch rule, required check, code, test, CMake or frozen `upstream/`
file. The aggregate check below is a **proposal only**: no aggregate job, no
required rule and no ruleset change is made or claimed here. A11 in
`docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md:231-246` stays open under #349.

## Identities

- Plan pin: `main` `a27399c162774348c4df112108ef302018b1c179`, tree
  `31a66650aa8990728c24e53cf800b5ff417decb0`.
- Live source at execution: `main`
  `676c76d579770611afee841c0690d54d8472e83a`, tree
  `a2aa2e90be828289e99c21121bd37a56d98f5630`, read back from the API
  (committer date 2026-12-17T16:18:55Z, merge of PR #617). The plan pinned
  `a27399c`; main advanced, so every live rule, workflow and check-run read
  below was taken at `676c76d`, not copied from the plan.
- Branch: `docs/issue364-s7-required-aggregate-20261217`, created from that
  commit in an isolated worktree. The branch adds only this receipt.
- Host and tools: Windows 11 Pro x86_64, CPython 3.12.10, git 2.56.0.windows.2,
  gh 2.102.0. Local checks ran with `TMPDIR` on a directory outside the
  repository.

## Live branch rule (read at `676c76d`, 2026-12-17)

`gh api repos/louis-0hrs/HyperCine/rules/branches/main` returns 4 rules, all
from ruleset `25220927`, source type `Repository`, source
`louis-0hrs/HyperCine`:

- `deletion` and `non_fast_forward`.
- `pull_request`: `required_approving_review_count: 0`,
  `dismiss_stale_reviews_on_push: false`, `required_reviewers: []`,
  `require_code_owner_review: false`, `require_last_push_approval: false`,
  `required_review_thread_resolution: false`,
  `require_extra_approval_for_unattributed_changes: true`,
  `allowed_merge_methods: ["merge", "squash", "rebase"]`.
- `required_status_checks`: `strict_required_status_checks_policy: false`,
  `do_not_enforce_on_create: false`, and exactly one required context,
  `Publication privacy (all new commits)`, `integration_id: 15368`.

`gh api repos/louis-0hrs/HyperCine/rulesets/25220927` returns name
`Protect main`, target `branch`, `enforcement: active`, source type
`Repository`, `conditions.ref_name.include: ["~DEFAULT_BRANCH"]`, exclude `[]`.
The legacy `branches/main/protection` endpoint returns HTTP 404
(`Branch not protected`). No CPU, Standalone, CUDA, Python, quality or
aggregate context is required; strict status checks are disabled.

## Workflow and job inventory at the pinned tree

`git ls-tree origin/main .github/workflows/` lists 7 files declaring 9 job IDs:
`ci-cpu.yml` (`cpu-only-windows-msvc` / Windows MSVC (CPU-Only Build & Tests)),
`ci-cuda-build.yml` (`cuda-build` / Linux GCC (CUDA-ON full build, no GPU);
`inventory-gate-selftest` / CUDA-ON inventory gate (negative controls)),
`ci-standalone.yml` (`standalone` / Standalone full decode), `ci-workflow-routing.yml`
(`routing-contract` / Workflow routing contract (static)), `privacy-guard.yml`
(`windows-installed-hooks` / Installed privacy hooks (Windows);
`publication-privacy` / Publication privacy (all new commits)),
`python-compat.yml` (`rca160-python` / RCA160 Python), `quality-state.yml`
(`quality-state` / Quality state).

`grep -ri aggregate .github/workflows/` returns 0 hits; no job summarizes the
other lanes. The Actions workflows API returns 8 entries, one more than the
tree: `CPU ISA probe` (id `386448983`, path `.github/workflows/cpu-isa-probe.yml`,
state `active`, created 2026-10-16). That file is absent at `main` (contents
API: 404; `git ls-tree` lists 7 files), and its only run, `38870680657`, is a
`pull_request` run on branch `feature/cpu-isa-probe-p0`. It is a stale workflow
definition, not part of main's gates; it is recorded so the API count is not
mistaken for the pinned tree inventory.

## Check-runs at the pinned main

`gh api repos/louis-0hrs/HyperCine/commits/main/check-runs` at `676c76d`
returns `total_count: 8`, all `completed`/`success`, app `github-actions`:
`Standalone full decode (Linux x64 ASan UBSan)` 16:30:43Z, `Installed privacy
hooks (Windows)` 16:21:45Z, `Standalone full decode (Linux x64 Release)`
16:25:06Z, `Publication privacy (all new commits)` 16:19:31Z, `Standalone full
decode (Windows MSVC x64 Release)` 16:27:56Z, `Windows MSVC (CPU-Only Build &
Tests)` 16:28:37Z, `CUDA-ON inventory gate (negative controls)` 16:19:08Z,
`Linux GCC (CUDA-ON full build, no GPU)` 16:24:38Z. The plan expected 4 checks
at its pin; this point-in-time read has 8 because more workflows ran on the
merge push of #617. Neither count is evidence about another commit. No
aggregate name is present, and only `Publication privacy (all new commits)` is
required by the rule.

## Local checks (run in the worktree at `676c76d`)

| Command | Measured result | Exit |
| --- | --- | --- |
| `python -B ci/workflow_event_matrix.py` | `OK: 7 workflows, 8 events, 66 job instances, 17 rules` | 0 |
| `python -B ci/workflow_hardening.py` | `workflow hardening contract holds` | 0 |
| `python -B -m unittest ci.test_workflow_event_matrix` | `Ran 61 tests`, `OK` (plan expected 58) | 0 |
| `python -B -m unittest ci.test_workflow_hardening` and with `-O` | `Ran 47 tests`, `OK`, each mode | 0 |
| `python -B -m unittest ci.test_runner_capability` | `Ran 10 tests`, `OK`; expected negative-control lines then `runner capability check OK` | 0 |
| `python -B -m unittest ci.compute_policy.tests.test_routing_scope` and with `-O` | `Ran 18 tests`, `OK`, each mode | 0 |
| `python -B -m unittest ci.test_ci_performance ci.test_check_leak_runtime` and with `-O` | `Ran 52 tests`, `OK (skipped=4)`, each mode | 0 |
| `python -B -m unittest ci.test_upstream_immutable` | `Ran 40 tests`, `OK (skipped=2)`, 103.97 s | 0 |
| `python -B ci/check_upstream_immutable.py` | committed tree, index and worktree `PASS` (frozen pin value not quoted) | 0 |

Negative control for the upstream guard: a synthetic temporary Git repository
with a committed `upstream/` directory and one tracked Markdown document that
quotes the frozen upstream tree pin made `unregistered_carriers` report that
document; the same document without the pin reported none. The scratch copy was
removed, and this receipt does not quote the pin, so the real scan stays clean.

## Boundary: local, hosted, rule

- **Local:** the Python contract tests pass on the pinned tree; they check the
  tracked workflow files, event/routing matrix, runner capability labels,
  CI-performance and leak helpers, and upstream immutability. They do not
  execute GitHub workflow YAML, build codec code or change a ruleset.
- **Hosted:** the 8 check-runs above were read through the API at `676c76d`
  only. They are evidence about that push, not a new run for this Draft; no
  hosted result at this branch head is claimed.
- **Rule:** only `Publication privacy (all new commits)` is required, and
  `strict_required_status_checks_policy` is false, so a merge is permitted
  without a successful build or test. No aggregate status exists.

## Proposed minimal aggregate check (design only, not implemented)

One always-present status, proposed name `Acceptance aggregate (required)`,
triggered on every `pull_request` and `main` push with no path filter, bound to
the evaluated candidate SHA and reported by the GitHub Actions app. For each
lane it records `pass` or an explicit `unaffected` with the reviewed reason;
missing, skipped, cancelled, stale-SHA or invalid lane results fail the
aggregate closed rather than reading as `pass`. It does not replace
`Publication privacy (all new commits)` and does not weaken any existing lane;
making it required is a separate, reviewed ruleset change. This avoids the
failure mode A11 names: marking each path-filtered job name required directly
can leave unrelated PRs permanently pending, so the aggregate must resolve to a
definite pass for explicitly unaffected lanes.

## Open owner questions

- Owner and review: #349 owns hosted CI/concurrency policy and excludes branch
  protection from its own scope, so a ruleset change needs its owner and a
  reviewed ruleset process separate from this receipt.
- The A11 index row lives in `docs/SAFETY_ACCEPTANCE_364.md`, which is only in
  S1 Draft [#453](https://github.com/louis-0hrs/HyperCine/pulls/453); it is
  **BLOCKED** on #453 and is not edited here.
- Which lanes are `unaffected` for a given change, who reviews that list, how
  fork pull requests report trusted results, and who owns a missing or skipped
  required lane.

## NOT_RUN and links

NOT_RUN: hosted runs for this branch; any aggregate job or ruleset change;
build/CTest at this head; CUDA, GPU, sanitizer or leak runtime; codec,
conformance, interoperability or quality results.

Links: #364, #349, S1 Draft #453, S4 receipt
`docs/validation/S4_LEAK_CI_QUALIFICATION_364_20261216.md`, S5 receipts
#610/#611, S6 plan
[7801659123](https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7801659123),
S7 plan
[7802730740](https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7802730740).
