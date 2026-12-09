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
   matching `# vX.Y.Z` comment in every workflow.
4. Update `docs/CI_WORKFLOW_HARDENING.md` and run the verifier plus its controls.

A pin bump is therefore two files in one commit, and a workflow edit that moves
only one of them is refused.

## Verification

```bash
python3 ci/workflow_hardening.py                          # exit 0 only when the contract holds
python3 -m unittest ci.test_workflow_hardening            # 27 mutation controls
python3 -O -m unittest ci.test_workflow_hardening         # same, without assert
```

`ci-workflow-routing.yml` runs all three after installing PyYAML; the job's path
filters now include the verifier, its controls and the manifest.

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

Missing PyYAML or an unusable manifest stops the verifier with a non-zero status;
neither is a pass.

## Frozen workflow-step gate

`ci/compute_policy/tests/test_routing_scope.py` freezes the whole step list of
six non-Mac jobs and only inverts changes registered in
`reviewed_step_changes.json`. This work registers **14 whole-step inverses**
(one per changed step; `before` is the `main` step, `after` is this head), so the
frozen digests still reproduce the reviewed baseline rather than being replaced.

Seven unnamed `uses:` steps in those jobs gained an explicit `name` (and the same
for the unnamed siblings in `ci-workflow-routing.yml` and `python-compat.yml`).
A name is a log label only; no `with:`, `run:`, `if:` or `env:` value changed,
and the gate can only address a step by a unique name.

## Limits

- Only the three actions in the manifest are audited. A new remote action is
  refused until it is added deliberately.
- The verifier models the workflow syntax this repository uses. Unsupported input
  fails closed (H9) rather than being judged safe.
- Hosted execution of the pinned workflows is pending on this head. The local
  evidence here is the verifier run and the 27 mutation controls, not a green
  hosted run.
- Branch rules, required status checks, runner or service settings and frozen
  `upstream/` are untouched.
