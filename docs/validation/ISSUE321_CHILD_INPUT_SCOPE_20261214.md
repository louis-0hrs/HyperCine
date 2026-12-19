# Issue #321: frozen child-input/replay and intermediate-directory scope

Copyright (c) 2026 HyperCine Contributors. Dual-licensed MIT OR Apache-2.0.

Status: **REVIEW**, Windows x86_64 CPU/Python lane, 2026-12-14. Base protected
main `4334d3aca9701347be7648d871ff2659557349c8`. This is the S1 slice of
[the 2026-12-14 slice plan](https://github.com/louis-0hrs/HyperCine/issues/321#issuecomment-7694919860);
S2 (classification ledger) and S3 (ledger population/handoff) are not started.

## The gap this slice closes

`tools/verify_issue321_provenance.py` refused an output report or a replay
destination inside the private corpus root and the retained historical build
tree. The retained SDK **source** tree was not part of that scope, so a replay
destination under `upstream/` passed the destination check and
`replay_dir.mkdir(parents=True, exist_ok=False)` would then create directories
and write fresh `frame_*.cfhd`/`trace.tsv` files inside the frozen tree. The
same applied to a fresh JSON receipt.

The child trace read is already byte-budgeted on this base
(`read_artifact(out / 'trace.tsv', MAX_TRACE_BYTES, 'utf-8')`, 4 MiB); this
slice neither changes that budget nor claims it as new work.

## Change

| File | Change |
| --- | --- |
| `tools/verify_issue321_provenance.py` | `--sdk-source-root` (default: the repository's frozen `upstream/` tree) is resolved and required to be a directory; output **and** replay destinations must lie outside corpus, historical tree **and** SDK source tree, using the same `outside_evidence()` check. `run()` takes the same tree so a direct call enforces the replay scope. |
| `tests/test_issue321_provenance.py` | Three synthetic negative controls: replay target in the SDK source tree, receipt target in the SDK source tree, and a direct `run()` replay target in the SDK source tree. Each covers the plain and `unused/../` alias spelling. |
| `docs/validation/ISSUE321_CHILD_INPUT_SCOPE_20261214.md` | This receipt. |

Public helper names, `ValueError` behavior, the refusal message text and the CLI
exit codes are unchanged. No `upstream/`, codec, CMake or workflow file changes;
no test registration is added or removed.

The default source tree is the repository's own `upstream/` directory, so the
guard is active for the documented command without a new required argument. If
that directory is absent the tool now refuses (`missing SDK source tree`)
instead of running with the scope check narrowed.

The pre-existing corpus/historical scope guard is unchanged and is deliberately
not counted as this slice's evidence: a control for it is already green on the
base tree. No control is published for the trace budget for the same reason.

## Measured on this host

Native Windows x86_64 CPU-only lane: CPython 3.12.10, CMake 3.31.12,
Ninja 1.13.2, MSVC 19.44 Build Tools, no GPU work and no private corpus
(`HYPERCINE_GOLDEN_DIR` was not set during these runs).

| Run | Result |
| --- | --- |
| `python -B tests/test_issue321_provenance.py`, base tool at `4334d3a` with the new controls | **5 errors**: the three new controls (two CLI controls with plain + alias subcases) |
| `python -B tests/test_issue321_provenance.py`, this change | **49/49 PASS**, 3.70 s |
| `python -B -O tests/test_issue321_provenance.py`, this change | **49/49 PASS**, 3.46 s |
| Mutation: `outside_evidence` roots for output/replay reduced to corpus + historical in `main()` | **4 failures** in the two CLI controls; the `run()` control stays green |
| Mutation: the same reduction applied only in `run()` | **1 failure** in the `run()` control; the CLI controls stay green |
| `ctest --test-dir build-s1 -R issue321_provenance_contract` (Release, Ninja) | **1/1 PASS**, 4.12 s; the same test took 4.00 s inside the full suite |
| `ctest --test-dir build-s1 --output-on-failure` (full configured suite, serial) | **184/184 PASS**, 0 failed, 0 skipped, 2477.73 s |

Each removal is mapped to exactly one control, so a registered guard and its
test are coupled in both directions. The two mutations separate the CLI path
from the direct-`run()` path; neither mutation changes the tool's public names
or messages.

## Limits

A refused destination proves that one destination scope is enforced before
`verify_index()` and before any private read; it does not prove that replay
output is correct, that retained records attest a historical build, or that
private corpus bytes were observed. No SDK decode, pixel, GoPro interoperability,
VC-5 conformance, GPU or product qualification result is claimed here.
`HYPERCINE_GOLDEN_DIR` and its value are never published.
