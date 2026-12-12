<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Hosted CI event budget and review contract

Tracked under [infrastructure issue #349](https://github.com/louis-0hrs/HyperCine/issues/349).

On 2026-10-27, GitHub Actions recorded 710 workflow runs (424 push and 286
pull_request). Feature-branch pushes and their PR events sometimes started the
same hosted suites twice, and obsolete Standalone matrices could keep running.
That historical count explains the routing change; it is not a measurement of
current usage or savings.

## Routing defined on `main`

[PR #357](https://github.com/louis-0hrs/HyperCine/pull/357) integrated the
routing work proposed in #350/#353. [PR #418](https://github.com/louis-0hrs/HyperCine/pull/418)
added the hosted static routing gate with its frozen workflow-step checks.
The table describes **eligibility in the checked-in YAML when workflows are
enabled**, not current activation, deployment, or a receipt that any job ran.
Read the [workflow definitions](../.github/workflows/) for exact filters.

| Workflow or job | Feature-branch push | Pull request | `main` push | Tag push | Manual |
| --- | --- | --- | --- | --- | --- |
| CPU Reference CI | No | Yes | Yes | Matching tags | No |
| Standalone CFHD CI | No | Matching paths | Matching paths | No | Yes |
| RCA160 Python compatibility | No | Matching paths | Matching paths | Matching tags | Yes |
| Portable quality state | No | Matching paths | Matching paths | Matching tags | Yes |
| CUDA build (Linux, compile-only) | No | Matching paths | Matching paths | No | Yes |
| Workflow routing contract (advisory) | Matching paths | Matching paths | Matching paths | Eligible; paths ignored | Yes |
| Publication privacy (all new commits) | Yes | Yes | Yes | No | No |
| Installed privacy hooks (Windows) | No (job skipped) | Yes | Yes | No | No |

GitHub does not apply `paths` or `paths-ignore` to tag pushes. The routing
workflow's `push` has a path list but no branch or tag restriction, so the
path list does not suppress tag events. An ordinary feature push is not a
substitute for PR qualification: the compile/test matrices do not run on
that push, though publication privacy and, for matching paths, the routing
gate can run. Local privacy hooks remain mandatory before publication.

Standalone, Quality State, and the routing gate group PR runs by PR number
and cancel superseded runs of the same PR. Their non-PR runs use distinct
run IDs. Do not generalize this to CPU Reference, RCA160 Python, or CUDA:
those workflows use event/ref-based groups (CUDA also keys on the checkout
input). An obsolete cancelled run is not a PASS.

## macOS and workflow activation are separate

For eligible automatic events, hosted Standalone has three rows (Windows
Release, Linux Release, Linux ASan/UBSan) and hosted Quality State has two
(Windows and Linux). The two macOS Standalone lanes and the macOS Quality
State lane require separately qualified native receipts; the public workflow
YAML does not establish that the private relay is deployed, active or
qualified. Missing or paused Mac evidence does not stop eligible non-Mac
jobs and is not a Mac PASS. It never authorizes automatic hosted fallback.

The hosted workflows add Mac rows only on an explicit owner-authorized manual
dispatch whose fallback flag is set and whose candidate SHA matches the ref
being run. An ordinary manual dispatch does not opt in. A disabled workflow
runs no jobs even when its YAML would otherwise match. Do not change
activation or dispatch paid fallback to make a review look green.

## What remains to deduplicate after PR #357

The 710-run count above is historical, not a current saving. Measured from
the public Actions API on 2026-12-12 at `main` `6a39248`, over the 100
most recent runs (20 distinct head commits):

- 16 of the 20 commits scheduled **Privacy guard** for both the branch
  push and the pull request. The repeated work there is the
  `Publication privacy` scan: the push run audits
  `github.event.before..HEAD`, and the pull-request run audits
  `base.sha..merge`, so the newer commits are audited by both ranges.
  The push run is that scan plus nothing else (35 s in run
  `49014025081`). The pull-request run is longer (2.4–3.3 min) because
  it also runs `Installed privacy hooks (Windows)` (2.4 min in run
  `49014134106`), which the job-level `if:` at `privacy-guard.yml:16`
  restricts to pull requests and `main` pushes. That Windows unit test
  is not duplicated work.
- `strict_required_status_checks_policy` is false (see above), so a
  pull-request scan never stands in for the push-event scan of the same
  head; the two are separate required runs, not one run reported twice.
- The ceiling is therefore the 16 repeated scans at about 0.6 min each:
  roughly 10 of 888 measured run-minutes, about 1%. Counting the whole
  **Privacy guard** workflow twice per commit (1.0 min push plus 2.7 min
  pull request) overstates that ceiling by about six times. These are
  wall-clock durations, not billable job minutes.
- One further duplicate exists: a commit that touches `ci/**` also
  schedules the advisory **Workflow routing contract** on the branch push
  and on its pull request, because the two path lists match by design
  (about 0.7 min in total on `3a60da1`). It is not a required check.
- The **CPU Reference CI** row above is the one place where a docs-only
  pull request still starts the Windows CPU build: its `pull_request`
  trigger has no `paths` filter (`ci-cpu.yml:13`). Adding one would be a
  new path filter, which is a separate maintainer decision.

Reproduce the counts from the public API:

```sh
gh api repos/louis-0hrs/HyperCine/actions/runs?per_page=100 > runs.json
python3 - <<'PY'
import json
from collections import defaultdict
runs = json.load(open('runs.json'))['workflow_runs']
heads = defaultdict(lambda: defaultdict(set))
for r in runs:
    heads[r['head_sha']][r['name']].add(r['event'])
dups = [(s, w) for s, per in heads.items() for w, ev in per.items()
        if {'push', 'pull_request'} <= ev]
print(len(heads), 'commits,', len(dups), 'duplicated workflow runs')
PY
```

This is a snapshot of the last 100 runs, not a property that stays true,
and it is not evidence that any run was dispatched or saved. Re-measure
before quoting a count or a saving; no workflow change follows from it.

## Verify an expected route and review actual results

For static checks (Python 3 with PyYAML), including the exact frozen-step
commands run by the hosted routing job:

```sh
python3 ci/workflow_event_matrix.py --list
python3 -m unittest ci.test_workflow_event_matrix ci.test_runner_capability
python3 -m unittest ci.compute_policy.tests.test_routing_scope
python3 -O -m unittest ci.compute_policy.tests.test_routing_scope
```

This models trigger and job eligibility; it does not prove that the event
was delivered, a workflow was enabled, or native tests completed. For
review, identify the event, changed paths and exact checkout SHA/tree from
the actual job log. A PR merge checkout and the subsequent `main` push are
separate evidence, even when their trees match. Report expected NOT_RUN
(path or event filtered) separately from SKIP, CANCELLED, or a missing
expected job. Publication privacy remains Actions-owned and separate from
CPU, CUDA, and native relay evidence. A CUDA compile-only result does not
establish GPU execution.

If an eligible check is missing, verify activation and the actual commit
message before retrying. Historical proposal commits used an intentional
GitHub CI-skip directive; that is not the default for new work. The
integration maintainer should supply and review an explicit squash message,
so a proposal's skip directive is not inherited. Keep unexpected absences
open until explained; do not weaken privacy or silently remove coverage.
