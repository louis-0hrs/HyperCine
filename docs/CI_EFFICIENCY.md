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

The **Installed privacy hooks (Windows)** job uses job-level `concurrency`
keyed on the PR number or ref with cancellation. It inspects no commit
history, so superseded main-push or PR runs of that Windows unit test may
be cancelled. **Publication privacy (all new commits)** has no
workflow-level or job-level `concurrency`: cancellation of a superseded
push run would leave the commits in its range scanned by no run at all.
`R16` in `ci/workflow_event_matrix.py` rejects a workflow-level
`concurrency:` in `privacy-guard.yml` and any nonempty job-level
`concurrency` on `publication-privacy`, independently of each other; the
exact Windows-only hook block is the only allowed job-level concurrency.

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
the public Actions API on 2026-12-12 between 21:05 and 21:20 UTC, with
`main` at `6a39248`, over the 100 most recent runs (20 distinct head
commits, oldest sampled run `73517d2e`, created 08:49:42 UTC):

- 16 of the 20 sampled commits scheduled **Privacy guard** for both the
  branch push and the pull request. That is a property of this 100-run
  window, not of the commits: the per-commit API
  (`/actions/runs?head_sha=...`) lists both event runs for 17 of the 20.
  The window drops the feature push of `73517d2e` (run `48954321116`,
  created 08:49:29, 13 s before the window edge that still holds its
  pull request). The three real exceptions are `6a39248`, `06faeb08`
  and `c5d465a4`: merge commits on `main` whose only runs for that SHA
  are push runs, because a `main` push has no pull-request run.
  Re-measuring later the same evening gives 21 heads in the window;
  quote the window, its timestamp and its oldest run with any count.
  Both events run `Publication privacy`, but their coverage differs. An
  ordinary push audits `github.event.before..HEAD`; a first push uses the
  verified merge base with `main`. A pull request audits `base.sha..merge`.
  These ranges can overlap, but they are not generally identical.
  The push run is that scan plus nothing else (35 s job, 38 s run in
  run `49014025081`; the skipped Windows job is 0 s). The pull-request
  run is longer, 2.2-3.3 min over the 17 sampled pull-request runs
  (median 2.6 min, 2.45 min in run `49014134106`) because it also runs
  `Installed privacy hooks (Windows)` (2.4 min in the same run), which
  the job-level `if:` at `privacy-guard.yml:16`
  restricts to pull requests and `main` pushes. That Windows unit test
  is not duplicated work.
- `strict_required_status_checks_policy` is false, and the required
  check does not separate the two event types. On `main` the rule lives
  in the repository ruleset `Protect main` (id `25220927`); the legacy
  branch-protection endpoint returns 404. The ruleset requires one
  context, `Publication privacy (all new commits)`, which both the
  push-event and the pull-request run report on the same head commit.
  That shared context name does not establish interchangeable coverage.
  All-branch push scans also cover branches without a pull request and
  intermediate push ranges, as well as `main` pushes. Removing them would
  require a separately reviewed replacement for those obligations; this
  snapshot proposes no such change.
- The 16 feature-push scans in the sampled window account for the following
  measured cost: median 41 s, mean 40 s over all 17 feature-branch
  push runs (min 33 s, max 46 s); the 16 in-window paired runs sum to 659 s,
  about 11 min. That is roughly 1.2% of the 888 wall-clock minutes of
  the sampled runs, or about 2.2% of their 492 run-minutes. The 888
  figure is queue-inclusive wall clock, not a sum of run durations: 396
  of those minutes are runs waiting for a runner (`48957315686` waits
  225 min, `48963457023` 157 min), so quote 888 as wall clock or use
  492 as runtime. Counting the whole
  **Privacy guard** workflow twice per commit (mean 1.0 min push plus
  2.7 min pull request) overstates that feature-push cost by about five to six
  times: 3.7 min / 0.68 min is 5.4, or 3.7 / 0.6 is 6.2 against the
  rounded per-scan figure. The means include the three long `main`
  pushes (129-177 s). These are
  wall-clock durations, not billable job minutes. They quantify work in the
  sample, not proven redundant coverage or an established saving.
- One further duplicate exists: a commit that touches `ci/**` also
  schedules the advisory **Workflow routing contract** on the branch push
  and on its pull request, because the two path lists match by design
  (41 s in total on `3a60da1`: 24 s push run `49014025063` plus 17 s
  pull-request run `49014134122`). It is not a required check.
- The **CPU Reference CI** row above is the one place where a docs-only
  pull request still starts the Windows CPU build: its `pull_request`
  trigger has no `paths` filter (`ci-cpu.yml:13`). Adding one would be a
  new path filter, which is a separate maintainer decision.

Reproduce the counts from the public API:

```sh
gh api 'repos/louis-0hrs/HyperCine/actions/runs?per_page=100' > runs.json
python3 - <<'PY'
import json
from collections import defaultdict
runs = json.load(open('runs.json'))['workflow_runs']
heads = defaultdict(lambda: defaultdict(set))
for r in runs:
    heads[r['head_sha']][r['name']].add(r['event'])
dups = [(s, w) for s, per in heads.items() for w, ev in per.items()
        if w == 'Privacy guard' and {'push', 'pull_request'} <= ev]
print(len(heads), 'commits,', len(dups), 'Privacy guard duplicates;',
      'oldest', runs[-1]['created_at'], runs[-1]['head_sha'][:8])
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
