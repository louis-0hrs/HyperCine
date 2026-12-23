# Hosted workflow hardening: audited pins, permissions and job budgets (issue #460)

Static, repository-local record of what `.github/workflows/` now guarantees and how
it is checked. It covers the A11/A13/A14 follow-up in
[`FUNDAMENTAL_SAFETY_AUDIT_20261111.md`](FUNDAMENTAL_SAFETY_AUDIT_20261111.md).

This is a reproducibility and containment improvement. It is **not** evidence that
any action is compromised today, and it does not change routing, branch rules,
required status checks or runner settings.

## What was unsafe

- All 18 `uses:` references named a mutable major tag (`actions/checkout@v4`,
  `actions/setup-python@v5`, `actions/upload-artifact@v4`). A retagged or
  re-pointed tag runs different code with this repository's token.
- `ci-cpu.yml` declared no `permissions:`, so it inherited the repository default.
- `privacy-guard.yml::publication-privacy` and `quality-state.yml::quality-state`
  had no `timeout-minutes`, so a wedged step ran until the runner's own limit.
- Nothing in the repository read any of those three properties, so a later edit
  could drop them with every check still green.
- The gate that was added read only `.github/workflows/`, so a `uses:` inside a
  local composite action (`.github/actions/<name>/action.yml`) was never judged.
  A workflow reaches such a definition as `./...`, which the scan correctly skips
  as this repository's own code — the third-party action that definition runs
  executes with the same token and was unpinned without a finding. No composite
  action exists here today; the coverage was missing, not the property.

## Audited pins

[`ci/action_pins.json`](../ci/action_pins.json) is the manifest. Each entry is the
release the previous major tag resolved to on 2026-12-09, with its full commit.

| Action | Version | Pinned commit |
| --- | --- | --- |
| `actions/checkout` | `v4.4.0` | `11d5960a326750d5838078e36cf38b85af677262` |
| `actions/setup-python` | `v5.6.0` | `a26af69be951a213d495a4c3e4e4022e16d87065` |
| `actions/upload-artifact` | `v4.6.2` | `ea165f8d65b6e75b540449e92b4886f43607fa02` |

Because each pin is the commit the tag resolved to at review time, the executed
action version is unchanged by this work. Only the resolution stops being mutable.

## Permissions and budgets

`ci-cpu.yml` now declares `permissions: contents: read`. A job-level
`permissions:` block replaces the top-level one and can re-grant write, so both
levels are checked. The two unbounded jobs
get a budget derived from their own measured hosted durations, not a guess:

| Job | Measured worst case | Bound | Margin |
| --- | --- | --- | --- |
| `quality-state.yml::quality-state` | 99 s over the last 20 jobs | 20 min | ~12× |
| `privacy-guard.yml::publication-privacy` | 49 s over the last 10 runs | 10 min | ~12× |

Both bounds are far above observed hosted times, so they contain a wedged step
without turning an ordinary slow runner into a failure. Jobs that already had a
budget keep it.

## Update process

1. Pick the intended release tag and resolve it:
   `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`.
2. Confirm that commit is the release: `gh api repos/<owner>/<repo>/tags` and match
   the tag name to that commit.
3. Add or update the `ci/action_pins.json` entry (version **and** commit) with the
   matching `# vX.Y.Z` comment in every workflow and in every local composite
   action that uses it.
4. Update `docs/CI_WORKFLOW_HARDENING.md` and run the verifier plus its controls.

A pin bump is therefore two files in one commit, and a workflow edit that moves
only one of them is refused.

## Verification

```bash
python3 ci/workflow_hardening.py                          # exit 0 only when the contract holds
python3 -m unittest ci.test_workflow_hardening            # 40 mutation controls
python3 -O -m unittest ci.test_workflow_hardening         # same, without assert
```

`ci-workflow-routing.yml` runs all three after installing PyYAML; the job's path
filters now include the verifier, its controls, the manifest and
`.github/actions/**` (a composite action change has to be judged too).

The verifier reports one fixed reason code per violation and never echoes an
untrusted value:

| Rule | Refused |
| --- | --- |
| H1 | a `uses:` that is not `owner/repo@<40 lowercase hex>` |
| H2 | a pin that differs from the manifest |
| H3 | a missing or mismatched `# vX.Y.Z` comment |
| H4 | a remote action that is not in the manifest |
| H5 | no top-level `permissions:` mapping that keeps `contents: read` |
| H6 | a permission scope, top-level or job-level, that is not `read` |
| H7 | a job without `timeout-minutes` |
| H8 | a `timeout-minutes` that is not a plain integer inside `1..120` |
| H9 | a file that could not be modelled, including raw/parsed `uses:` drift |

H1–H4 apply to every `uses:` inside `.github/actions/<name>/action.yml` as well,
at any depth; H5–H8 are workflow properties and are not looked for there.

Missing PyYAML or an unusable manifest stops the verifier with status 2 and never
0; neither is a pass.

## Frozen workflow-step gate

`ci/compute_policy/tests/test_routing_scope.py` freezes the whole step list of
six non-Mac jobs and only inverts changes registered in
`reviewed_step_changes.json`. This work registers **15 whole-step inverses**
(one per changed step; `before` is the `main` step, `after` is this head), so the
frozen digests still reproduce the reviewed baseline rather than being replaced.
The CPU reference-interpreter pin added `Set up Python` at index 1 of
`ci-cpu.yml`/`cpu-only-windows-msvc`; registering it as a `before: null`
inverse keeps the frozen 18-test gate green without touching any baseline hash,
and an unregistered step, deletion or command drift is still red.

Seven unnamed `uses:` steps in those jobs gained an explicit `name` (and the same
for the unnamed siblings in `ci-workflow-routing.yml` and `python-compat.yml`).
A name is a log label only; no `with:`, `run:`, `if:` or `env:` value changed,
and the gate can only address a step by a unique name.

## Measured evidence

Code head `d256fb8f90e3786669e36a0c94059c2bb2ced3f7`; the commit that adds this
section changes documentation only. Native Windows x86_64, Python 3.12.10,
MSVC 19.44, CMake 3.31.12, FFmpeg 9.0.2.

- **Hosted: 15 of 15 jobs pass, one intentional skip.** `windows-installed-hooks`
  is skipped on a feature push by design; `publication-privacy` still audited every
  new commit (38 s push, 32 s PR — inside the new 10-min bound). `quality-state`
  48 s Linux and 101 s Windows, inside the new 20-min bound. `Windows MSVC
  (CPU-Only Build & Tests)` 450 s with the new read-only permissions, so the
  artifact upload still works. Standalone 575 s Linux ASan/UBSan, 462 s Windows,
  274 s Linux Release; CUDA compile-only 490 s; routing 26 s.
- **Hosted routing job log on that head:** `workflow hardening contract holds`,
  `Ran 27 tests` twice (normal and `-O`), frozen step gate `Ran 18 tests` twice.
- **Local full serial CTest** (`ctest --test-dir build-hardening -C Release
  --output-on-failure --no-tests=error`): **172/173 passed, 0 CTest skips,
  1808.33 s**. The single failure is `test_vc5_synthetic_ledger`, whose source is
  byte-identical to `main` here (`git diff e76f888 -- tools/ tests/` is empty): a
  `git status` call inside `tools/vc5_synthetic_packet.py` hit its 3 s bound under
  load. Re-running only that test in the same build tree passes (83.18 s). That is
  the known #303/#456 identity-probe budget on a slow host, not a regression from
  this work.
- **Local verifier and controls:** contract holds; `ci.test_workflow_hardening`
  27/27 normal and 27/27 under `-O`; routing model, runner capability and the
  frozen step gate plus the new suite together 108/108 (45/45 under `-O`).

## Composite action coverage (stacked change)

`.github/actions/**/action.yml` and `action.yaml` are now read as well, and their
`uses:` are judged by H1–H4. Nothing in `.github/workflows/` needed to change:
the definition of a local action is code this repository owns, so the *reference*
to it stays local and skips, while the third-party action inside it no longer
does.

Discriminating controls, all synthetic and run normal and under `-O`:

| Mutation | Before | After |
| --- | --- | --- |
| composite action with `actions/checkout@v4` | no finding | **H1** |
| composite action with a short or uppercase SHA | no finding | **H1** |
| composite action with another commit | no finding | **H2** |
| composite action without the version comment | no finding | **H3** |
| composite action with an unaudited action | no finding | **H4** |
| composite action with no `runs.steps` | no finding | **H9** |
| manifest missing or malformed | exit 1 | **exit 2** |

A clean composite action, a nested `./` reference at any depth and the unchanged
workflows all stay accepted, so the new rules do not fire on everything. The
controls count is 40 (was 27); the old verifier fails 19 of them.

Evidence for this stacked change, on top of the head above and without any
native hardware need — the verifier is static and its inputs are synthetic:

- Native Windows x86_64, Python 3.12.10, MSVC 19.44, CMake 3.31.12. Strict
  SDK-free standalone Release configure and build exit 0; full serial CTest
  **173/173 PASS, 0 failures, 0 CTest skips, 1967.77 s**. The `git status`
  budget in this run did not trip.
- `python ci/workflow_hardening.py` holds; `ci.test_workflow_hardening`
  **40/40** normal and **40/40** under `-O`. Unchanged and re-run here:
  `ci/workflow_event_matrix.py` (7 workflows / 8 events / 66 job instances /
  15 rules), `ci.test_workflow_event_matrix`, `ci.test_runner_capability`, and
  `ci.compute_policy.tests.test_routing_scope` 18/18 normal and under `-O`.
- Against the unchanged parent verifier the same 40 controls give **19
  failures/errors**, so the new controls discriminate the fix rather than
  describing a behaviour that was already there.
- Live mutations of this repository's own workflow tree, not of a fixture: the
  eight cases behind H1–H8 are each refused with the rule that covers them; a
  composite action with an unpinned action moves from exit 0 to `H1`; a
  malformed or missing manifest moves from exit 1 to exit 2.
- Two mutations are accepted deliberately and are not weakening: an empty
  job-level `permissions: {}` grants no scope at all, and a workflow with no
  jobs executes nothing.

Hosted execution of this change was verified on the code tree above: every
trigger passed, and the routing job log reads `workflow hardening contract
holds`, `Ran 40 tests` twice (normal and `-O`) and the frozen step gate
`Ran 18 tests` twice, so the changed gate itself ran in the cloud rather than
only its fixture. The commit that adds these lines changes documentation only,
so those receipts stay bound to the same code tree.

For the parent's own claim, each pinned commit was resolved again from the
upstream tag: `actions/checkout` `v4` and `v4.4.0` are `11d5960`,
`actions/setup-python` `v5` and `v5.6.0` are `a26af69`,
`actions/upload-artifact` `v4` and `v4.6.2` are `ea165f8`. The pin therefore
selected the release it names and moved no executed version.

## Integration correction after #468 review

The original #468 scan covered only `.github/actions/` while accepting any
`./` reference. GitHub permits local actions elsewhere in the checkout, so that
combination left reachable definitions outside the scanned and routed tree.
The integration now adopts a canonical-path policy: each local reference must
be under `./.github/actions/`, contain no empty, dot, traversal or backslash
segments, and name exactly one discovered `action.yml` or `action.yaml`.
Missing or ambiguous definitions and out-of-tree references fail with H10.
Nested local references follow the same policy. Linked action directories and
definition files are refused, and only composite definitions are modelled.

The regression suite covers both direct and nested references, a real on-disk
definition outside the canonical tree, missing and ambiguous definitions, and
an admitted audited in-tree action. The existing remote pin, permission and
timeout controls remain intact. Historical #461/#468 evidence above describes
the original heads; current integration results belong in the PR handoff.

The integration also retains #465's separate Linux leak-scope correction. Its
matrix and duplicate-key tests and its actual hosted runtime smoke control are
described in `docs/validation/LINUX_LEAK_SCOPE_20261209.md`.

## Limits

- Only the three actions in the manifest are audited. A new remote action is
  refused until it is added deliberately, in a workflow or inside a local
  composite action.
- Composite definitions are read only from `.github/actions/`; references
  outside that tree are refused. Unreferenced definitions in the tree are judged
  too. Script and Dockerfile contents are outside this action-pin verifier.
- `.github/workflows/` is read one directory deep and `.github/actions/` is walked
  recursively; a workflow definition placed outside both is not read at all.
- The verifier models the workflow syntax this repository uses. Unsupported input
  fails closed (H9) rather than being judged safe.
- Hosted execution was verified on the code head named above. That run proves the
  pinned workflows still execute; it is not evidence about any future pin bump.
- Branch rules, required status checks, runner or service settings and frozen
  `upstream/` are untouched.
