# Issue #321: frozen child-input/replay and intermediate-directory scope

Copyright (c) 2026 HyperCine Contributors. Dual-licensed MIT OR Apache-2.0.

Status: **REVIEW**, Linux x86_64 CPU/Python lane, 2026-12-31. Base protected
main `78800abc60046c57ae32f591c5059d5fecbf9778`. This is the S1 slice of
[the 2026-12-14 slice plan](https://github.com/louis-0hrs/HyperCine/issues/321#issuecomment-7694919860);
S2/S3 (classification ledger, population and handoff) are already merged
separately and are not reimplemented here.

## The gap this slice closes

`tools/verify_issue321_provenance.py` refused an output report or a replay
destination inside the private corpus root and the retained historical build
tree. The retained SDK **source** tree was not part of that scope, so a replay
destination under `upstream/` passed the destination check and
`replay_dir.mkdir(parents=True, exist_ok=False)` would then create directories
and write fresh `frame_*.cfhd`/`trace.tsv` files inside the frozen tree. The
same applied to a fresh JSON receipt.

The prototype also made the only SDK-source guard optional: `run(...,
sdk_source=None)` dropped it, and CLI `--sdk-source-root` replaced the
repository's `upstream/` root instead of adding to it. A caller could therefore
pass an unrelated existing directory and still write into the actual frozen
checkout. This revision makes the repository `upstream/` root mandatory.

The child trace read is already byte-budgeted on this base
(`read_artifact(out / 'trace.tsv', MAX_TRACE_BYTES, 'utf-8')`, 4 MiB); this
slice neither changes that budget nor claims it as new work.

## Change

| File | Change |
| --- | --- |
| `tools/verify_issue321_provenance.py` | `repository_sdk_source()` is the repository's frozen `upstream/` tree and is **always** included in the evidence roots, in `main()` and in direct `run()`. `protected_sdk_sources(additional)` adds an optional supplied `--sdk-source-root` as an **additional** root and requires every intended root to exist (`is_dir()`, fail closed). Both output and replay destinations are checked with the existing `outside_evidence()` before `verify_index()` and before any private read. |
| `tests/test_issue321_provenance.py` | Synthetic controls for the supplied additional root (report, replay, direct call) and the mandatory repository root: CLI override to a disjoint existing root (report and replay), default direct call with `sdk_source` omitted, explicit direct-call override, missing canonical/supplied root fail-closed, and a valid disjoint destination positive control. Negative controls assert `run()`/`verify_index()` is not called and no destination or report is created; no test writes to the actual `upstream/` tree. |
| `docs/validation/ISSUE321_CHILD_INPUT_SCOPE_20261214.md` | This receipt. |

Public helper names, `ValueError` behavior, the refusal message text and the CLI
exit codes are unchanged. No `upstream/`, codec, CMake or workflow file changes;
no test registration is added or removed.

The default source tree is the repository's own `upstream/` directory, so the
guard is active for the documented command without a new required argument. If
that tree or an explicitly supplied additional tree is absent the tool refuses
(`missing SDK source tree`) instead of running with the scope check narrowed.

The pre-existing corpus/historical scope guard is unchanged and is deliberately
not counted as this slice's evidence: a control for it is already green on the
base tree. No control is published for the trace budget for the same reason.

## Control-to-guard mapping

| Control (synthetic scratch trees) | Guard exercised |
| --- | --- |
| CLI report or replay destination inside a supplied `--sdk-source-root` (`test_provenance_cli_refuses_sdk_source_replay_before_private_reads`, `..._sdk_source_output_before_audit`) | Supplied root is protected (additional root) |
| Direct `run(..., sdk_source=<supplied>)` with replay inside that supplied root (`..._run_refuses_sdk_source_replay_before_private_reads`) | Supplied root protected in direct call |
| CLI `--sdk-source-root <disjoint existing dir>` with report or replay inside repository `upstream/` (`..._cli_additional_root_cannot_override_repository_sdk_source`) | Mandatory canonical root in `main()`; supplied root is not an override |
| Direct `run()` with `sdk_source` omitted and replay inside repository `upstream/` (`..._run_default_protects_repository_sdk_source`) | Mandatory canonical root in default direct call |
| Direct `run(..., sdk_source=<disjoint>)` with replay inside repository `upstream/` (`..._run_additional_root_cannot_override_repository_sdk_source`) | Mandatory canonical root in explicit direct call |
| Missing supplied root / missing canonical root in CLI and direct call (`..._missing_sdk_source_roots_fail_closed`) | Intended roots must exist, fail closed |
| Disjoint report/replay destination outside all roots (`..._cli_accepts_destination_outside_protected_roots`) | Positive control: guard does not over-refuse valid destinations |

Each negative control asserts the refusal happens before `run()` (CLI) or
`verify_index()` (direct call), and that the destination/report was not
created. Tests do not create files under `upstream/`.

## Measured on this host

Linux x86_64, CPython 3.13.5, TMPDIR inside the task worktree, no private
corpus (`HYPERCINE_GOLDEN_DIR` unset). The merge of current `main` into the
prototype branch was conflict-free; the ledger files from the already-merged
ledger PR were not edited.

| Run | Result |
| --- | --- |
| `python3 -B tests/test_issue321_provenance.py`, this change | **54/54 PASS**, 0.22 s |
| `python3 -B -O tests/test_issue321_provenance.py`, this change | **54/54 PASS**, 0.27 s |
| Mutation A: canonical root removed from `main()` evidence only (existence validation kept) | **2 failures** (report and replay subcases of `..._cli_additional_root_cannot_override_repository_sdk_source`); all other 52 controls stay green |
| Mutation B: canonical root removed from `run()` evidence only (existence validation kept) | **2 failures** (default direct-call omission and explicit direct-call override controls); all other 52 controls stay green |
| Restored tool, SHA-256 verified byte-identical | **54/54 PASS** in normal and `-O` modes |

Each isolated removal is mapped to its own mandatory-root control, so a
registered canonical-root guard and its test are coupled in both directions.
Neither mutation changes the tool's public names or messages.

## Limits

A refused destination proves that the destination scope is enforced before
`verify_index()` and before any private read; it does not prove that replay
output is correct, that retained records attest a historical build, or that
private corpus bytes were observed. This revision ran the Python contract
tests only; no C++ reconfigure/build or full configured CTest suite was run
here (the previous head's Windows full-suite numbers are not re-claimed for
this revision), and hosted CI for the new head is not yet reported. No SDK
decode, pixel, GoPro interoperability, VC-5 conformance, GPU or product
qualification result is claimed here. `HYPERCINE_GOLDEN_DIR` and its value are
never published.
