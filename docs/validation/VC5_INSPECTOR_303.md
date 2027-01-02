# Issue 303: partial dialect/structure evidence

Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.

This independently authored SDK-free Python 3 standard-library tool implements
only the first small slice of the [integrated Phase A audit](../research/vc5/PHASE_A_REFERENCE_AUDIT.md),
sections 4.1, 4.2 and 8.1. No external reference source, table or media was imported.
It is **not a conformance oracle**, decoder, entropy validator or CFHD validator.
A structurally accepted synthetic packet is deliberately not proof of real media.

## Portable invocation

From the repository root, provide regular files and externally enforce a finite
execution deadline:

```sh
timeout 10s python3 -B tools/vc5_inspect.py --input sample.bin --context context.json
```

The command above is POSIX; other callers must use their native process timeout
(e.g. Python subprocess.run(timeout=10)). The inspector starts no subprocess.
Network filesystems and OS-level stalled I/O still require the caller deadline.
Input is at most 4 MiB, context 16 KiB, parsed segments 65,536, JSON output
32 KiB. On POSIX, nonblocking open plus fstat rejects FIFOs/devices. Windows
regular-file and CLI behavior is assessed separately from the POSIX FIFO
check, which does not run on Windows; see
[Windows file admission assessment](#windows-file-admission-assessment).
The inspector contract tests bound their CLI invocations.

Exit **1** means demonstrated syntax/claim/reference failure; **2** means
blocked/refused input or missing prerequisite; **3** means unqualified or
not applicable. This first slice never emits top-level PASS, and its inspection
mode never exits zero; only a successful report re-derivation below exits **0**,
and that prints no verdict. Argument-parser usage errors produce fixed
INSPECTION_REFUSED JSON and exit 2,
without echoing argv or private values. --help remains usable; long-option
abbreviations are disabled. Parser diagnostics are independent of argument size.
Syntax.status PASS
means only the bounded implemented structure checks succeeded. Never promote
that field, exit 3, missing coverage or a mock decoder's exit zero to acceptance.

## Accepted structure domain

Four-byte network-order start marker VC-5 selects the VC-5 grammar. Legacy
SAMPLE=9 framing is identified separately and remains NOT_APPLICABLE to VC-5
when the claim is identify or legacy-cfhd; an explicit vc5 claim fails. Other
markers are unknown, not guessed CFHD. Legacy payload structure is not checked.

The supported header subset requires ChannelCount, ImageWidth and ImageHeight;
checks listed Part 1 / Part 3 header tags, duplicate parameters, positive
geometry/precision, channels 1..4, precision at most 16, ImageFormat 1..4 and
channel/subband indices against preceding counts. These are **subset safety
constraints**, not an exhaustive normative legality predicate. PatternWidth
0x006A is an ordinary full 16-bit header tag and requires requested Part 3.
Optional tags use two's-complement negation. Small chunk lengths and 24-bit
large codeblock lengths are bounded against remaining input; reserved large
chunk families are refused. Payloads are opaque and skipped, not decoded.
After the first chunk this slice accepts only chunks; otherwise legal later
body state changes may therefore be refused as BODY_TAG_UNSUPPORTED. Refusal
indicates the supported parser subset, not necessarily a normative violation.
The syntax.status field is a supported-subset execution outcome, not a complete
normative verdict. BODY_TAG_UNSUPPORTED, HEADER_TAG and supported-domain
channel/precision/image-format range refusals are UNQUALIFIED, never promoted
to normative FAIL. Input/segment/output budgets and nonregular-file refusal
are BLOCKED. Demonstrated truncation, duplicate parameters, chunk bounds,
reserved chunk families, invalid state and explicit dialect-claim mismatches
remain FAIL. A known VC-5 marker remains dialect vc5 even when parsing refuses
a later field or resource limit. Unknown framing is not invented as VC-5.

Prescale 0x2800 records both Table B.1 [0,0,8] and reference layout [0,2,2].
Neither is selected as correct; both are within their stated ranges. Any
prescale record remains UNQUALIFIED. Errata/revision status is NOT_VERIFIED.

## Evidence schema hypercine.vc5-evidence/1

The context is a strict object with no additional fields:

- claim: vc5, legacy-cfhd or identify; acceptance_claim: encoder or decoder.
- parts, build_parts, runtime_parts: unique integer arrays from 1,3,4,5,6,7,10;
  requested parts must contain 1. Boolean integers are refused.
- source: commit and tree (40 lowercase hex), dirty (actual boolean),
  build_sha256 and executable_sha256 (64 lowercase hex).
- decoder: state (completed/not_run/unavailable), qualified (boolean),
  executable_sha256, configuration_sha256, output_sha256 (64 hex or null),
  version_id (1..64 safe identifier characters or null), warnings/errors
  (integers 0..1000000), exit_code (integer -255..255 or null), pixel_format
  (unknown/rg48/b64a/byr4/nv12/yuv422p10le), materials_available,
  inventory_complete and pixels_equal (actual booleans). Completed state
  requires all identities, exit and known format.

The fixture factory in tests/test_vc5_inspect.py shows a full synthetic context;
its repeated hashes and mock completed decoder are not actual reference evidence.
Source and external decoder values are **caller assertions**, not attestations.
The inspector records its own file SHA-256 and the actual input bytes/hash.
It never runs that decoder, replays an inventory, verifies an output hash or
compares pixels; even a fully positive qualified mock stays UNQUALIFIED with
RECORDED_EXTERNAL_ASSERTION_NOT_REPLAYED. Reference warnings, errors, nonzero
exit and unequal asserted pixels yield FAIL. Missing enabled parts, reference
materials/inventory or completed execution yield BLOCKED. This is not a
qualified external-runner implementation.

Output includes one explicitly requested encoder/decoder acceptance class,
RP 2073-2:2022 section 9.2/9.3, source/build/executable identities, input identity,
decoder/output assertions, requested edition/part ledger, checks and reasons.
Ledger editions preserve Phase A's historical inventory: Part 1:2017,
3/4/5/6:2015, 7:2022, 10:2017. Every part is MISSING_COVERAGE, including unrequested
roadmap parts; Part 10 remains a separate wrapper milestone. Part 7 metadata
is separately MISSING_COVERAGE if requested. No fresh edition/errata audit is
implied. FAIL takes precedence over BLOCKED, then UNQUALIFIED and NOT_APPLICABLE.
Fixed reasons and constrained context fields prevent diagnostics echoing raw
input, paths or decoder messages; hashes do not prove semantic correctness.

## Re-derive a recorded report

An emitted report is a claim, so `--verify-report` re-derives it instead of
believing it. Supply the same immutable packet and context, and the recorded
report file:

```sh
python3 -B tools/vc5_inspect.py --input sample.bin --context context.json \
    --verify-report report.json
```

`verify_report(document, data, context)` is the pure form. It requires the
recorded document to be an object within the same 32 KiB serialized output
budget, recomputes `evidence(data, context)` and compares deterministic compact
JSON encodings of both documents. The encoding is type-strict: `true` is not
`1`, `1` is not `1.0`, and the same holds at every nested field, so a nested
integer-to-boolean or integer-to-float substitution cannot pass as Python
equality would. A non-finite constant or another unserializable document value
is refused as `REPORT_BUDGET`. Any difference is refused with
`REPORT_REDERIVATION_MISMATCH`; a non-object is `REPORT_OBJECT`. The report
file is parsed with duplicate-key and non-finite-constant rejection
(`DUPLICATE_JSON_KEY`, `REPORT_JSON`), and malformed JSON is `REPORT_JSON`.
Because the comparison covers every field, a flipped `verdict`, a rewritten
`checks`/`coverage`/`claim_classes` row, a mutated `procedure`, a swapped
`decoder` assertion, an altered `input` hash or size, an added or removed key,
and an `inspector_sha256` from a different inspector all fail the same way.
The report is never echoed: the CLI prints only
`{"error":"REPORT_REJECTED","reason":<code>}` and exits **1**. A successful
re-derivation prints `{"status":"VERIFIED","reason":"REPORT_REDERIVED"}` and
exits **0**. An unreadable report file, or a missing `--input`/`--context`,
stays a prerequisite refusal (INSPECTION_REFUSED, exit 2), and the report path
never appears in output. This proves reproducibility of the recorded structure
only; it does not turn any report into conformance, decoder or pixel evidence.
`evidence()` is unchanged, so an emitted report still re-derives byte-for-byte.

## Reproduce the synthetic packet and ledger

The [synthetic generator](../../tools/vc5_synthetic_packet.py) from
[#408](https://github.com/louis-0hrs/HyperCine/pull/408), integrated in
[#411](https://github.com/louis-0hrs/HyperCine/pull/411), writes binary data to
stdout with `--packet` and a JSON ledger without it. From the repository root,
run these POSIX shell commands, choosing new output files in a scratch directory
outside the checkout. The JSON mode requires Git checkout metadata:

```sh
python3 -B tools/vc5_synthetic_packet.py --packet > "$scratch/packet.bin"
python3 -B tools/vc5_synthetic_packet.py > "$scratch/ledger.json"
python3 -B tests/test_vc5_synthetic_ledger.py -v
python3 -B -O tests/test_vc5_synthetic_ledger.py -v
```

The 28-byte packet has a `VC-5` marker, three channels, a 48×48 header and an
opaque four-byte chunk. The JSON schema `hypercine.vc5-synthetic-ledger/1` records
its byte count, SHA-256, structural expectations and both prescale interpretations.
It distinguishes the commit and committed tree from the SHA-256 inventory of six
working files; the `dirty` flag is for the checkout, not just those six files.
It includes non-ignored untracked files even when normal `git status` output
hides them, and does not count ignored files. On another checkout, the
provenance fields can differ even when the packet is
byte-identical.

The ledger is **not** an inspector context file or an inspector verdict. The
[ledger tests](../../tests/test_vc5_synthetic_ledger.py) construct a separate
context with no reference decoder run and drive the real inspector CLI. For the
synthetic packet they check the parsed framing/header/chunk, both prescale
interpretations, and a top-level `BLOCKED` verdict (exit 2). The generator's
`BLOCKED_REFERENCE` label is not a conformance result. Its successful exit means
only that it emitted an artifact; it has not decoded any pixels.

### Git identity budget

`repository_identity()` gives both read-only Git probes (one `rev-parse` and one
`status --porcelain --untracked-files=normal` with
`--no-optional-locks` before the subcommand) one shared aggregate wall-clock
deadline of `IDENTITY_TIMEOUT_S` = 12 s. The two probes together measured at most
0.78 s + 1.89 s cold on an 8-vCPU guest, leaving headroom; a hung probe is
killed at the aggregate deadline instead of stalling the ledger. Probe output
goes to a temporary regular file rather than a pipe, so a child that inherits
the handle (for example an fsmonitor hook) cannot hold the timeout open past
the aggregate deadline. This is a
wall-clock bound, not a semantic gate: a valid emission can take more than the
former fixed 8 s test cap, so ledger CLI callers get an outer allowance of the
aggregate deadline plus startup, hashing and output, while packet-only and
inspector callers keep their smaller bounds. On timeout the ledger CLI prints
the fixed `{"error":"LEDGER_REFUSED","reason":"GIT_IDENTITY_TIMEOUT"}` and exits
1 without emitting a ledger; neither the command nor a path is echoed. The
registered CTest timeout for the ledger pair was `TIMEOUT 120` at this slice.
On 2026-12-30 the real-Git delay fixtures drove two standalone runs of the
29-test suite to 115.26 s and 119.04 s on a 16-vCPU Windows guest, and a
two-job strict gate hit `Timeout 120.04 sec` in normal mode while the
optimized pair passed in 115.79 s. The registered ceiling is now 360 s in
`CMakeLists.txt`, `ci/run_standalone.py` and `ci/test_standalone_gate.py`,
about 3x the slowest measured value; the suite, its assertions and its fixture
deadlines are unchanged.

### Verify a receipt instead of trusting it

The same generator re-derives a receipt instead of accepting it as written:

```sh
python3 -B tools/vc5_synthetic_packet.py --verify "$scratch/ledger.json"
```

Pass one nonempty path after `--verify`. Prefix a filename that begins with
`-` with `./`. Use `--help` or `--packet` alone. Mixed modes, missing arguments
and `--verify=...` return exit 1 and a fixed `VERIFY_ARGUMENTS` refusal on
stdout. They leave stderr empty and never print the supplied path.

It exits 0 only when the receipt's recomputable claims match this tree again:
the packet byte count/SHA-256/hex, the six-file working manifest and its
digest, the expectation rows, the blocked-reference label, the limits, the
standard and the schema/scope. Comparison is type-strict at every nested field
(`true` is not `1`, `1` is not `1.0`) and rejects non-finite constants. A
`conformance` value other than `BLOCKED_REFERENCE`, a forged packet digest, an
altered or dropped inventory entry, an added top-level claim, a missing key, a
mutated expectation/limit/edition/schema/scope or a malformed identity field is
refused with a fixed reason code and exit 1. A duplicate JSON key, a non-finite
constant and invalid JSON are `LEDGER_JSON`; an oversized receipt is
`LEDGER_BUDGET`; an unreadable, non-regular or directory path is
`LEDGER_UNREADABLE` and is read through a bounded nonblocking open with a
same-descriptor `fstat` regular-file check before the 1 MiB read cap, so a POSIX
FIFO with no writer cannot block it. None of these refusals echoes the receipt
path or a receipt value.

Each claim row is `VERIFIED`, `REFUSED` or `SHAPE_ONLY`. Derived claims are
re-derived from the current tree and are `VERIFIED` only on an exact typed
match. Repository `commit`/`committed_tree`/`dirty` and interpreter identity are
historical recorded metadata: only their shape is checked, so their rows are
`SHAPE_ONLY` (or `REFUSED` when malformed), never `VERIFIED`, and a well-formed
receipt that misstates its checkout or interpreter is not detected here. This
mode runs no Git probe and starts no second subprocess. A `VERIFIED` receipt is
still not a conformance, decoder, GoPro or pixel result; equality proves
identity only. The ledger from #459, the aggregate identity deadline from #456
and the report re-derivation from #462 are consolidated on one current-main
branch with these corrected controls.

The ledger suite adds controls for the same contracts: one shared aggregate
deadline across both probes, refusal when the budget is exhausted before the
second probe, a real subprocess delayed-Git fixture (a `core.fsmonitor` hook
sleeping 8.5 s inside the 12 s aggregate budget, whose emission exceeds the old
8 s outer cap), bounded termination of a hung probe, timeout refusal with no
emitted ledger, a type-strict receipt re-derivation with nested substitutions
and an in-memory mutant restoring Python equality, `SHAPE_ONLY` recorded
metadata versus `VERIFIED` derived claims, bounded regular-file receipt reads
(nonregular-before-read, POSIX FIFO and directory refusal), and no-path
stderr/stdout refusals.

## Windows file admission assessment

The POSIX FIFO branch of `test_nonregular_and_bounded_file` does not run on
Windows because `os.mkfifo` is absent there and Windows has no `O_NONBLOCK`.
The following Windows x86_64, CPython 3.12.10, CPU-only assessment closes that
open item for the inspector's bounded reader (`read_bounded`) and CLI:

- **Directory paths.** On Windows, `os.open` on an existing directory can
  raise `PermissionError` (errno 13) before `fstat` runs. Appending one or
  two backslashes to the same directory produced `FileNotFoundError`
  (errno 2) even though `os.stat` still identified the directory. In either
  case `read_bounded` checks `os.path.isdir` only after the open fails.
  A confirmed directory supplied to `--verify-report` produces
  `REPORT_REJECTED` with `REGULAR_FILE_REQUIRED` and exit 1. Directory
  inputs and contexts produce `INSPECTION_REFUSED` and exit 2.
  If the directory check fails, the original open error propagates.
  Missing paths and regular files held open with exclusive sharing
  still produce `INSPECTION_REFUSED` and exit 2. A matching regular report
  verified after the handle was released. The tests pass the literal
  separator to the CLI because constructing a `Path` would remove it.
- **Character devices.** `NUL` and `CON`, as well as their device-path form,
  open successfully, `fstat` reports a character device and `read_bounded`
  refuses `REGULAR_FILE_REQUIRED` without reading. `os.devnull` behaves the
  same on POSIX (`/dev/null`); the CLI control asserts `INSPECTION_REFUSED`
  exit 2 on both platforms.
- **Named pipes.** With a connected named pipe server instance, `os.open`
  returned immediately, `fstat` reported a non-regular descriptor and
  `read_bounded` refused `REGULAR_FILE_REQUIRED` before any read. A missing or
  unconnected pipe path raises `FileNotFoundError` or `PermissionError`, which
  maps to `INSPECTION_REFUSED` exit 2. This probe was manual (the automated
  suite covers directory, device and symlink admission); because Windows has
  no `O_NONBLOCK`, callers must still enforce their own deadline for stalled
  opens/reads and network filesystems as stated above.
- **Links.** A symlink to a regular file is followed and accepted when the
  platform permits creating one; a junction to a directory behaves like a
  directory and is refused `REGULAR_FILE_REQUIRED`.

On POSIX, opening a directory for reading can succeed, then `os.fdopen`
can raise `IsADirectoryError` before a stream is available. The reader
checks the opened descriptor with `fstat` first on every platform. Only
regular files reach `fdopen`. The stream borrows the descriptor with
`closefd=False` and a single `finally` closes it on refusal, success and
errors from `fstat`, `fdopen` or the bounded read.

The sibling ledger reader folds every open or read `OSError` into
`LEDGER_UNREADABLE`, and the artifact scan classifies each entry with `lstat`
before opening, so neither shows the directory divergence; they were inspected
but left unchanged here.

## Tests and CTest registration

Run the inspector suites normally and with `python3 -O`:

```sh
python3 -B tests/test_vc5_inspect.py -v
python3 -B tests/test_vc5_inspect_mutations.py -v
```

54 contract tests cover structure positives, malformed framing/header/chunks,
PatternWidth context, both prescale interpretations, dialect claims, parts,
reference false-PASS controls, strict context fields and identities, budgets,
privacy and finite CLI, plus report re-derivation: the positive re-derivation,
eleven doctored claims, three non-object documents, an over-budget document, the
CLI mismatch, nested boolean/integer and integer/float substitutions at six
locations including the nested CLI rejection, a serialization failure,
non-finite and malformed report JSON, a duplicate report key, an oversized
report, a missing report and missing prerequisites. Portable file-admission
controls assert that a directory is refused `REGULAR_FILE_REQUIRED` (including
forced `PermissionError` and `FileNotFoundError` on every platform), that
`os.devnull` is refused without reading, that a symlink to a
regular file is accepted when the platform can create one, and that directory
`--verify-report`, `--input` and `--context` paths return the fixed refusal JSON
without echoing the path. Argument errors are refused
even when the input and context files exist, because the other CLI cases pass
missing files and a parser that silently accepted an invalid argument would
still exit 2 through the later file error.
Review regressions include unsupported-body UNQUALIFIED, resource BLOCKED,
known-dialect retention, real CLI unknown/malformed/private/oversized arguments,
sanitized in-process parser behavior, working help, and a duplicated context key
that must be refused rather than resolved last-wins. A chunk is structurally
parsed only after the required header tags are present, so an incomplete header
is reported ahead of an unparseable chunk.
Evidence-identity regressions keep a resource-refused unknown dialect BLOCKED, do
not overwrite a demonstrated syntax-failure reason with a claim mismatch, name
legacy framing as its own dialect on the refusal path, and assert the per-part
ledger edition, the requested encoder/decoder acceptance class and the
partial-syntax coverage reason. The in-process CLI regressions assert the
verdict-to-exit mapping (FAIL 1, BLOCKED 2, UNQUALIFIED 3), the `BLOCKED` verdict
of a generic refusal report, and a deeply nested context refused within the
16 KiB bound instead of escaping as a traceback.
The two added regression tests pin the prefix-only legacy-CFHD classification
for non-aligned tails and embedded VC-5 streams, and negated required-tag
folding with the positive-tag DUPLICATE_HEADER collision. Partial syntax
remains UNQUALIFIED; these are observed inspector behaviors, not new normative rules.
The 83 mutations include delaying the descriptor check until after stream
creation, dropping the explicit close, transferring descriptor ownership
to the stream, dropping the trailing-separator correction,
blanket-FAIL promotion, restoring default argparse argument echo and
removing the report re-derivation, object, budget,
strict-parse and CLI-argument checks. Among them, **every** refusal check of the
inspector is removed at least once: 47 sites, 43 `require(...)` calls and 4
direct `raise Refusal(...)` refusals, including both `MISSING_HEADER`, both
`INPUT_BUDGET` and the report object, budget, re-derivation and strict-parse
sites. Every mutation resolves exactly one source span. The two `MISSING_HEADER`
removals select their independently indented complete lines and each leaves the
other site intact. Ten further removals target checks
that are not refusals: the unknown-dialect and already-FAIL guards of the
mismatch predicate, the legacy dialect name, the ledger edition, the acceptance
class, the coverage reason, both exit mappings, the refusal report's verdict and
the `RecursionError` exception. One further mutation replaces the canonical
JSON comparison with the old Python-equality comparison instead of removing a
check; it must fail the nested type-substitution controls, proving that
restoring equality turns them red. They need in-process tests, because a mutant
is never written to the tool file and every subprocess CLI test keeps loading
the real one.
The added legacy_prefix, legacy_verdict and optional_tag_fold mutation rows
explicitly bind these regression controls. The previous suite already caught
all three, so no additional mutation-detection coverage is claimed.
The `RecursionError` removal is only observable where deep JSON nesting
overflows the interpreter's recursion. CPython 3.15.2 parses the same input
without raising it, so the harness probes the parser once and reports that one
removal as `SKIP` there instead of counting it as caught; a skip is not a pass.
The CPU Reference CI Windows job pins CPython 3.12 like the other workflows, so
the counted set stays reachable on the hosted job too. It had been left on the
image default, which had moved to 3.15.2; there the removal is an equivalent
mutant, because 3.15.0b2 still parses 10 000 and 16 384 nesting (the whole
16384-byte context budget) and only recurses at 100 000, so no admissible
context reaches the clause. The probe stays for a local interpreter of that
kind; the pin is what keeps the hosted result from drifting again.
`test_every_inspector_check_is_registered` compares individual AST statement
spans, kinds and refusal codes with the registered removals. A duplicate
registration of one `MISSING_HEADER` site with the other omitted is rejected,
even though the code multiplicities agree. A new unregistered refusal is also
rejected; multiline statements remain visible to the AST inventory.
That registry does not cover the
non-refusal checks above; their coverage is the mutation table itself.
The mutation suite compiles individual mutants **in memory**, never changing
owner source. Each mapped regression must execute exactly one test and produce
an assertion failure from the control, with zero unexpected errors or skips.
An assertion raised inside mutant code is rejected as a crash. Every mapped
control must pass before and after the mutations. Seven harness controls cover
the registry, the two independent header removals, ambiguous targets, empty
execution, accidental crashes, skips and surviving mutants. Failure and error
counts are reported separately for every caught mutant.
The PatternWidth control asserts the accepted syntax report, the source-field
control adds an extra key while keeping the required fields valid, and the
recursion control explicitly asserts that `RecursionError` is handled. Their
mutants therefore reach named assertions instead of being counted through an
unrelated `Refusal`, `KeyError` or unhandled recursion error.
A removed check proves that one refusal is noticed, not that the accepted
structure is normatively correct.

### Historical PR evidence before the harness repair

The original Windows x86_64, CPython 3.12.10, MSVC 19.44, CPU-only receipt
reported the following results. On the
pre-registration tree, deleting the `CLI_ARGUMENTS` raise leaves the whole
29-test inspector suite green; on that PR tree the same mutant fails
`test_argument_error_refusal_code` and
`test_cli_arguments_refused_with_existing_files`, and with an existing sample
and context it returns a report with exit 3 and verdict `UNQUALIFIED` instead of
refusing with exit 2, echoing no argument text. Deleting the `UNKNOWN_FRAMING`
raise was already noticed by `test_framing`, but that site had no registered
removal either. The registry scan is red for a new unregistered `require` and
for a call spanning lines, and green on the unchanged source.
Before the ten non-refusal removals were registered, each mutant could be
applied with the whole suite green; after them, each fails exactly its mapped
test on CPython 3.12, where all ten checks are reachable. Two measured survivors are deliberately **not** registered or counted:
report `reason` equals `checks[0]['reason']` because the first check always
carries the verdict status, and removing `TypeError` from the exception tuple
has no reachable input, since context validation refuses the wrong types first.
Swapping the unknown-dialect comparison value is **not** equivalent: another
non-matching string makes a resource-refused unknown dialect FAIL, which
`test_unknown_dialect_is_not_a_claim_failure` catches.
The historical harness reported 40/40 contract tests and 68/68 mutations on
CPython 3.12.13; the same suites on CPython 3.15.0b2 are 40/40 and 67 caught
with the recursion removal skipped. That harness did not distinguish causal
assertion failures from unexpected errors, so its counts do not establish the
corrected harness's acceptance.
Strict serial SDK-free Release standalone gate with external decode required,
run in a separate worktree on tree `b3826c9` so that no other session could
edit the tree under it: 181 registered, 181 passed, 0 failed, 0 skipped,
2127.12 s, one parallel job; `scalar_original_stage_replay` is `NOT_RUN`
because no original scalar oracle root was configured. This is a historical
tree result; the combined integration requires its own current-tree gates.

The isolated exact-head run for [#523](https://github.com/louis-0hrs/HyperCine/pull/523#issuecomment-7676835126)
at `a54c1237bd888b7610953ae2e0511fcbc7021d34`, tree
`aa8cac3a08ec99a6e0599b0ca668ca946185f2d5`, remains **180/181, one failed**:
`test_vc5_synthetic_ledger_optimized` exceeded its 3 s `git status` budget.
The failure is retained under #429 with no exclusion, deadline increase or
retry-to-green claim.

### Integration harness repair

On Linux x86_64 with CPython 3.12.16, the corrected source passes **41 contract
tests**, **7 harness controls** and **68 assertion-backed mutations with zero
unexpected errors**, in both normal and optimized Python. Each header removal
independently fails its own assertion while the other header check remains.
The production inspector and its refusal rules are unchanged. The Python 3.12
workflow pin and its exact indexed frozen-step inverse remain paired; current
combined CTest and hosted results are recorded by the integration PR.

The SDK-free CTest registration includes all twelve entries: inspector contract,
inspector mutation, synthetic ledger, artifact scan, scanner mutation and
encoder artifact scan, each in normal and optimized Python. The strict
standalone inventory requires all twelve. Its nine-file source list comes from
`HYPERCINE_VC5_CONTRACT_FILES` in `cmake/vc5_contract_inventory.cmake` alone
and is bound to the six test files named by these twelve commands plus the
three tool modules. To select only the inspector and synthetic-ledger checks
from an already configured build (not a substitute for the full suite):

```sh
ctest --test-dir build -C Release --output-on-failure --no-tests=error -R '^test_vc5_(inspect|synthetic_ledger)'
```

A local run establishes only the tested host and configuration. Qualified
references, complete normative semantics/payloads and decoded-pixel equality
remain separate open gates. No existing gate is replaced.

## Artifact scan

`tools/vc5_artifact_scan.py` performs a bounded deterministic directory walk
over already-written artifacts and reuses the partial inspector evidence for
each regular file. `scan_artifacts(root, context)` validates the caller's
strict context, refuses a missing or non-directory root, and enumerates a
closed `os.scandir` iterator that collects at most `MAX_ARTIFACTS + 1` names:
on the 257th entry it refuses `ARTIFACT_BUDGET` before sorting or opening
anything. Admitted entry names are then sorted by `os.fsencode` for a
deterministic ordinal, and the scan stops before reading when a path exceeds
`MAX_PATH_BYTES` (4096 bytes), an entry is not a regular file or is a
symbolic link, or the tree is empty. An iterator error or a failure to start
enumeration maps to `ROOT_UNAVAILABLE`, and the iterator is closed on both
the admitted and refusal paths. The scanned root is a static, caller-owned
directory: concurrent replacement of the directory or same-length writes to
admitted files during the walk are outside this contract. It opens each entry
read-only with the platform's available no-follow, nonblocking and binary
flags, rechecks the descriptor with `fstat`, limits each file to
`MAX_FILE_BYTES` (4 MiB) and the whole tree to `MAX_TOTAL_BYTES` (64 MiB),
reads at most `size + 1` bytes and refuses a file whose bytes changed length
(`INPUT_CHANGED`). The CLI context is bounded to `MAX_CONTEXT_BYTES` (16 KiB)
and duplicate JSON keys are refused. Refusals never echo paths, content,
decoder version text, argument text or context.

The report schema is `hypercine.vc5-artifact-scan/1`. Each artifact row records
only `ordinal`, `bytes`, `sha256`, the inspector-derived `dialect`, `claim`,
`acceptance_claim`, `syntax` (`status` and `reason`), `verdict` and `reason`.
The observed-only `counts` object tallies `artifacts` plus the observed
`dialect`, `verdict` and `reason` values; it does not count unobserved rows.
Top-level verdict precedence is `FAIL > BLOCKED > UNQUALIFIED > NOT_APPLICABLE`,
and its `reason` comes from the first row in ordinal order carrying that
verdict. `PASS` is never a top-level verdict: a scan whose only rows are
`PASS` reports `BLOCKED`/`NO_QUALIFIED_EVIDENCE`, and zero rows report
`BLOCKED`/`EMPTY_SCAN`. The report is bounded by `MAX_REPORT` (32 KiB) and
emitted as compact sorted JSON. Exit codes are `1` for `FAIL`, `2` for
`BLOCKED` and `3` for `UNQUALIFIED`/`NOT_APPLICABLE`; `0` is used only for
`--help`. A CLI refusal prints the fixed JSON `{"error":"SCAN_REFUSED"}` and
exits `2`.

The scan is **partial and non-oracle**, never a conformance `PASS`: it does
not decode, does not check legacy CFHD payload structure, does not compare
pixels, and does not execute a decoder or qualified reference runner. The
existing standalone S4 encoder binding is the only encoder integration: the
`hypercine_encode_smoke flat` output (128x128, 3444 bytes, prefix
`00 01 00 09`) is scanned as legacy framing (`claim: vc5` gives
`FAIL`/`DIALECT_CLAIM_MISMATCH`; `claim: legacy-cfhd` gives
`NOT_APPLICABLE`), never as VC-5 `PASS`. `tests/test_vc5_artifact_scan_encoder.py`
is in the strict contract inventory, and its two CTests are bound by the same
standalone command/label/timeout validator as the other ten VC-5 names.

The SDK-free contract function registers four scanner CTests
(`test_vc5_artifact_scan`, `..._optimized`, `..._mutations`,
`..._mutations_optimized`) with the `validation;vc5-structure` label and a
30 s timeout (45 s for the mutation pair). The strict contract inventory
requires nine files: the five inspector/ledger files plus
`tools/vc5_artifact_scan.py`, `tests/test_vc5_artifact_scan.py`,
`tests/test_vc5_artifact_scan_mutations.py` and
`tests/test_vc5_artifact_scan_encoder.py`. Removing a required source file
fails a fresh configure. The synthetic-ledger fixture that exercises
`hypercine_require_vc5_contract_files` now seeds all nine required files and
normalizes CMake line wrapping in its refusal message; the ledger generator and
inspector behavior are unchanged.

The standalone mandatory list contains all twelve VC-5 names (the ten
inspector/ledger/scanner names plus the two S4 encoder names), and
`validate_vc5_commands` binds each name to exactly one CTest entry: the exact
command array, the `{validation, vc5-structure}` label set and the numeric
timeout (30 s, 360 s for the ledger pair, 45 s for the mutation pair). The
encoder target is derived from the resolved build directory and compared through
the path class, `.exe` included on Windows, so no host-specific absolute path
is hardcoded. A missing or duplicate entry or a wrong option, file, label,
timeout or encoder target raises a `ValueError` naming the test. The standalone
gate mirror file now covers all twelve names, and removing a mandatory name
fails both the runner inventory and the gate mirror.

The CMake module is the only file list: `HYPERCINE_VC5_CONTRACT_FILES` in
`cmake/vc5_contract_inventory.cmake` names the nine contract files, and the
synthetic-ledger fixture reads them through a `cmake -P` query instead of
keeping a second tuple. `validate_vc5_inventory` derives the six test files
from the exact commands of the twelve mandatory names, takes their transitive
`tests/`/`tools/` reference closure (six test files plus three tool modules)
and requires exact set equality with the CMake list in both directions. A
removed, added or unknown list entry, or a command pointing at an
uninventoried test, aborts the gate with a `ValueError` naming the file before
the CTest run. The standalone gate also requires the set of VC-5 CTest names to
be exactly the twelve expected names: a thirteenth `test_vc5*` registration is
refused with `unexpected VC-5 CTest registration: <name>`, while unrelated
CTests remain ignored. On current main the CTest totals are 199 overall,
12 `test_vc5*` and 6 `test_vc5_artifact_scan*`.

The mandatory gate binds its own registration: `standalone_gate_guardrails`
runs `ci/test_standalone_gate.py` with `-B`, labels `validation;gate-integrity`
and a 180 s timeout, and `validate_gate_guardrails` requires exactly that one
CTest entry, its exact command, the exact two-label set and a numeric timeout.
`CMakeLists.txt` fails configuration when `ci/run_standalone.py` or
`ci/test_standalone_gate.py` is missing or a directory (`Required standalone
gate source missing: <file>`), so a deleted gate source cannot wait until CTest
to disappear. The runner calls the validator after the VC-5 inventory check
and before `registered-tests.json` is written and before CTest. This binding
is separate from the nine-file VC-5 contract inventory, and the standalone
gate mirror now covers 65 checks.

The mandatory-gate binding extends to the remaining 136 standalone REQUIRED
names: `validate_required_commands` binds each to its exact CTest command,
label set and numeric timeout (60 s for single-stage targets and static
contracts, 120 s for subprocess/integration contracts, 300 s for
encoder/FFmpeg and multi-pattern codec harnesses, and 900 s for the four
Git-fixture contract tests `test_rca160_all_channel_contract`,
`original_descale_review_contract`, `gop2_reference_inventory_integrity` and
`gop2_stage_seal_contract`). The 900 s ceiling is measured: those four spawn
many git subprocesses and took 229 s, 103 s, 129 s and 295 s on the Windows
host, so the 60 s static tier timed out in the first strict gate; the
standalone block and `REQUIRED_COMMAND_SPECS` both carry the 900 s value.
It also checks the labels
and timeout of the three compatibility names whose commands stay in
`validate_compat_commands`. The 136 include `rgb444_p12_reference` from
#17 S2, whose own `tests/rgb444_reference/CMakeLists.txt` sets labels
`cpu;rgb444;reference` and a 300 s timeout; its command keeps the pinned
model JSON argument. Together with the twelve VC-5 names and
`standalone_gate_guardrails`, all 152 REQUIRED names are bound. The
standalone block adds the 77 missing LABELS and 77 missing TIMEOUT
properties (87 names lacked at least one; 67 lacked both), including the
directory-scoped registrations in `tests/geometry_extreme`,
`tests/macos_decode_portability`, `tests/rgb444_boundary` and
`tests/scalar_inverse_research`. The runner calls the validator after
`validate_gate_guardrails` and before `registered-tests.json` and CTest;
a new unbound REQUIRED name fails validation with a `ValueError` naming
it. CTest totals remain 199 overall, 12 `test_vc5*` and 6
`test_vc5_artifact_scan*`, and the standalone gate mirror now covers 65
checks. No conformance claim is made.

The self-binding guard also requires both upstream verifier sources at
configuration time: `CMakeLists.txt` fails when
`ci/check_upstream_immutable.py` or `ci/test_upstream_immutable.py` is
missing or a directory (`Required standalone upstream verifier source
missing: <file>`). These are the module `ci/run_standalone.py` imports
`verify_upstream` from at startup and the two tests `upstream_immutable` and
`upstream_immutable_guardrails` in `REQUIRED`, so deleting a verifier cannot
stay invisible until the gate run. This guard is separate from the nine-file
VC-5 contract inventory and from the 152/152 binding; the CTest totals stay
199 overall, 12 `test_vc5*` and 6 `test_vc5_artifact_scan*`, and the
standalone gate mirror now covers 65 checks. No conformance claim is made.

The configuration-time guard extends to the 65 `.py`/`.json` `{source}`
arguments of the 136 mandatory commands: `CMakeLists.txt` runs
`ci/check_required_command_sources.py` with the project source root after
the S11 verifier guard and fails configuration with `Required standalone
command source missing: <relative file>` when any of those files is missing
or replaced by a directory. The helper derives the paths from
`REQUIRED_COMMAND_SPECS`, collapses `..` segments and reports no absolute
paths; it reads no build directory, cache or Git state and writes nothing.
Six of the 65 files were already covered by the S11, FFmpeg and
compatibility guards, and 59 were not; the helper does not replace those
guards. It is separate from the nine-file VC-5 contract inventory and from
the 152/152 binding; the CTest totals stay 199 overall, 12 `test_vc5*` and
6 `test_vc5_artifact_scan*`, and the standalone gate mirror now covers 68
checks. No conformance claim is made.

The five remaining `{source}` arguments of the 136 mandatory commands that
do not end in `.py` or `.json` are pinned only in the test-side gate mirror:
three files (`tests/verify_filmscan3_fixtures.cmake`,
`tests/fixtures/macos-filmscan3/flat.cfhd` and
`tests/verify_oracle_fixtures.cmake`) and two directories
(`tests/fixtures/standalone` and `tests/fixtures/windows-oracle`). They
occur across five commands in six source arguments; together with the 64
`.py`/`.json` arguments they make 70 unique `{source}` paths. The mirror
derives the paths from `REQUIRED_COMMAND_SPECS`, checks only the existing
type of each path on its own checkout and the command bindings; it is not
a configuration-time guard and does not check fixture contents. The
152/136 binding and the CTest totals stay 199 overall, 12 `test_vc5*` and
6 `test_vc5_artifact_scan*`, and the standalone gate mirror now covers 70
checks. No conformance claim is made.

The configuration-time guard also extends to the five remaining `{source}`
fixture arguments of the 136 mandatory commands that do not end in `.py` or
`.json`: three files (`tests/verify_filmscan3_fixtures.cmake`,
`tests/fixtures/macos-filmscan3/flat.cfhd` and
`tests/verify_oracle_fixtures.cmake`) and two directories
(`tests/fixtures/standalone` and `tests/fixtures/windows-oracle`; five
commands in six source arguments). `CMakeLists.txt` runs
`ci/check_required_command_fixture_sources.py` after the S12 guard and
fails configuration with `Required standalone command fixture source
missing: <relative file>` or `… is not a directory: <relative directory>`
when a path is absent or has the wrong type. The helper imports the S12
helper, derives all 70 `{source}` paths from `REQUIRED_COMMAND_SPECS`,
subtracts the 65 `.py`/`.json` paths, takes the file/directory kind from
the fixture flag (`-DFIXTURES=` or a preceding `…-fixtures` token) and
reports no absolute paths; it reads no build directory, cache or Git state
and writes nothing. Fixture contents, LFS pointers and symlink targets are
not checked. It is separate from the gate mirror, the nine-file VC-5
contract inventory and the 152/152 binding; the CTest totals stay 199
overall, 12 `test_vc5*` and 6 `test_vc5_artifact_scan*`, and the
standalone gate mirror now covers 73 checks (71 without S13's mirror). No
conformance claim is made.

The read-only test-side mirror also pins the content of those five fixture
paths: the three files are non-empty, are not Git-LFS pointers, and match
their pinned byte sizes (185648 for `flat.cfhd`, 806 for
`tests/verify_filmscan3_fixtures.cmake` and 2066 for
`tests/verify_oracle_fixtures.cmake`) and SHA-256 digests, with `flat.cfhd`
also matching `samples[0]` (`byte_length` 185648 and its `sha256`) in
`tests/fixtures/macos-filmscan3/manifest.json`. The two fixture directories
each hold a regular `manifest.json` of 2035 and 1648 bytes that parses as a
JSON object with a `files` list of 12 and 8 uniquely named entries carrying
`file`, `bytes` and `sha256`; all 12 + 8 = 20 declared files exist, are not
empty and match their declared size and SHA-256. Sizes and digests of the
text files and manifests are taken after normalizing CRLF to LF, because a
Windows checkout with `core.autocrlf=true` rewrites their line endings while
the binary fixture files are pinned as-is. This walk is read-only, runs no
subprocess and no Git command, makes no temporary files and changes no
configuration-time, build or CTest path; the S12 65-path contract, the S13
mirror, the S14 guard, the 152/152 binding, the nine-file inventory, the 12
`test_vc5*` names and the CTest totals 199 overall and 6
`test_vc5_artifact_scan*` are unchanged, and the standalone gate mirror now
covers 75 checks (73 at S14, 70 at S13, 51 on main).
Fixture contents remain outside configuration-time and conformance claims.

The same read-only gate mirror also checks path hygiene for those five
fixture paths and the three fixture manifests. The 31 declared manifest
paths are 12 `files` in `tests/fixtures/standalone/manifest.json`, 8
`files` in `tests/fixtures/windows-oracle/manifest.json`, and 2 `samples`
plus 9 `sources` in `tests/fixtures/macos-filmscan3/manifest.json`
(`files`, `samples` and `sources` are the only declaration lists; any other
key besides the known metadata fields is refused). Together with the five
fixture paths there are 36 path declarations, sharing exactly one resolved
target (`tests/fixtures/macos-filmscan3/flat.cfhd`), so 35 unique targets.
Every declared path is relative without `.`, `..`, a leading `/`, a
backslash, a Windows drive or an absolute form; `files` and `samples`
entries must be a single path component, while `sources` are free to span
directories under the repository root. At the measured tree all 31 declared
paths exist, none is a symlink (including every intermediate component
below the resolved repository root), and all stay inside their root; the
five fixture paths are likewise symlink-free and have the expected file or
directory type. The three manifests are regular files of 2035, 1648 and 2438
committed bytes (measured, not newly pinned); `files` is absent from the
`macos-filmscan3` manifest, and `samples`/`sources` sizes and SHA-256 are
left to the S15 content mirror and the open `sources` drift (8/9 hashes
differ at the head; only `src/core/standalone_codebook.h` matches). The
rule echoes `tools/compat_qualification.py` (`_relative_parts`,
`bound_artifact`, `load_manifest`, `manifest_files`) without importing it.
The 14 local negative cases (11 unsafe names, 3 symlinks) are refused,
and symlink cases skip explicitly on hosts without symlink creation
privilege rather than passing. The S12 65-path contract, the S13/S14/S15
mirror, the 152/152 binding, the nine-file inventory, the 12 `test_vc5*`
names and the CTest totals 199 overall, 12 `test_vc5*` and 6
`test_vc5_artifact_scan*` are unchanged; the standalone gate mirror now
covers 78 checks (75 at S15, 73 at S14, 70 at S13, 49 on main). This
walk is read-only, runs no subprocess and makes no configuration-time,
build, conformance or reference claim.

The same read-only gate mirror also binds the content of the 2 `samples`
and the 9 `sources` declared in
`tests/fixtures/macos-filmscan3/manifest.json` (2438 committed bytes,
measured; the manifest and the text sources are normalized from CRLF to LF
before size and SHA-256 because a Windows checkout with `core.autocrlf=true`
rewrites their line endings). The two samples are read as binary bytes:
`flat.cfhd` (185648 bytes, `d75e6af7…`, frame 0, 1920×1080, input
`760ea8d6…`, expected SDK `229dd7c4…`) and `gradient.cfhd` (315720 bytes,
`5e8ea478…`, frame 3, 1920×1080, input `b1a98238…`, expected SDK
`92c69dfe…`); both entries carry exactly the eight fields `file`,
`frame_index`, `width`, `height`, `byte_length`, `sha256`, `input_sha256`
and `expected_sdk_normalized_sha256`, are non-empty and not Git-LFS
pointers, match the manifest and the pinned sizes and digests, and have
pairwise distinct `sha256`, `input_sha256` and
`expected_sdk_normalized_sha256` values; the `flat.cfhd` pin is the same
as the S15 fixture pin (consistency, not an import), and `gradient.cfhd`
closes the sample content binding left open by S16. The nine sources are
all present and non-empty, with a recorded drift of 1/9 manifest matches
and 8/9 mismatches: only `src/core/standalone_codebook.h` matches the
manifest hash, while `include/hypercine/filmscan3.h`,
`include/hypercine/standalone.h`, `src/cpu/filmscan3_frontend.cpp`,
`src/core/filmscan3_encoder.cpp`, `src/cpu/wavelet_cpu.cpp`,
`src/cpu/standalone_frontend.cpp`, `src/core/standalone_encoder.cpp` and
`tools/hypercine_encode_filmscan3.cpp` differ at the measured head. The
nine observed source hashes (and their observed sizes 10528, 8301, 7834,
18214, 30806, 13928, 8819, 6781 and 11492 bytes, 116703 in total) are a
receipt, not gate pins for source bytes; the match/mismatch sets are an
explicit baseline, so correcting a manifest hash or changing the matching
source turns the check red and needs a deliberate baseline update. With
the 2 samples and 9 sources this completes content mirroring of 11 of the
31 manifest declarations (20 `files` via S15, 2 `samples` and 9 `sources`
via S17; S16 remains path hygiene for all 31 declarations and the five
fixture paths), raising strictly content-bound fixture files from 23 to
24. The existing configured CTest `filmscan3_fixture_integrity`
(`tests/verify_filmscan3_fixtures.cmake:5-15`, `CMakeLists.txt:1036-1037`
and `tests/CMakeLists.txt:238-239` on WIN32) already checks the 2 samples
for SHA-256 and size, and `tests/validate_filmscan3.py:254-258` hashes
8 of the 9 manifest paths plus 3 own paths at runtime into a report
without manifest comparison; the gate imports none of them and does not
treat report presence as a manifest match. The 14 local negative cases
(8 sample mutations and 6 source mutations: missing, empty, traversal,
absolute, malformed digest and extra field) are refused with messages
that carry no absolute paths, and no case is skipped on Linux. The S12
65-path contract, the S13/S14/S15/S16 mirror, the 152/152 binding, the
nine-file inventory, the 12 `test_vc5*` names and the CTest totals 199
overall, 12 `test_vc5*` and 6 `test_vc5_artifact_scan*` are unchanged;
the standalone gate mirror now covers 81 checks (78 at S16, 75 at S15,
73 at S14, 70 at S13, 52 on main). This walk is read-only, runs no
subprocess and no Git command, makes no temporary files and makes no
configuration-time, build, Part-7 metadata, conformance or reference
claim; Part-7 metadata (`MISSING_COVERAGE`) and a qualified reference run
(`BLOCKED`) remain open.

The same read-only gate mirror also pins the provenance and top-level
metadata of the three fixture manifests. Each manifest is a regular,
non-empty file, not a Git-LFS pointer, and matches its pinned
LF-normalized byte size and SHA-256 digest:
`tests/fixtures/standalone/manifest.json` (2035 bytes,
`8aa35f8d…`), `tests/fixtures/windows-oracle/manifest.json` (1648 bytes,
`b725618d…`) and `tests/fixtures/macos-filmscan3/manifest.json`
(2438 bytes, `b0e4d8df…`), 6121 bytes in total; a Windows checkout
with `core.autocrlf=true` is normalized from CRLF to LF before size and
digest, as in S15. Their top-level keys are exactly 5, 7 and 6 (18
keys): 14 scalar metadata fields with 10 distinct names and 4 list fields
(`files` in `standalone` and `windows-oracle`, `samples` and `sources` in
`macos-filmscan3`). The 14 values are pinned exactly: `copyright`
(`Copyright (c) 2026 HyperCine Contributors.`) and `license`
(`MIT OR Apache-2.0`) are identical in 3/3 manifests; `encoder_commit`
(`a0518c0f…`) and `decoder` (`FFmpeg n8.0 140fd653…`) in `standalone`;
`run_url` (`https://github.com/louis-0hrs/HyperCine/actions/runs/38627689864`),
`commit` (`b905e503…`), `log_sha256` (`bf6fa81f…`) and `oracle`
(pristine frozen GoPro SDK on Windows MSVC, `TAG_CPU_MAX=1`) in
`windows-oracle`; `producer` (native Apple Silicon FilmScan3Encoder, no
reference tables or headers) and `base_commit` (`cf7a46dd…`) in
`macos-filmscan3`. The four hex fields are fully matched (3 × 40 hex,
1 × 64 hex) and `run_url` is an exact HTTPS Actions URL. S15 pins the
manifest sizes 2035/1648 and the 20 `files` entries, S16 the path hygiene
of the 31 declarations, S17 the 2 `samples` and 9 `sources`; S18 pins only
manifest bytes/hash and top-level metadata. The runtime checks in
`tests/qualify_ffmpeg_oracle.py:52,110-114`,
`tools/compat_qualification.py:174-175` and
`tests/compare_sdk_oracle.py:63,270` are precedence, not a gate
replacement; the gate imports none of them. The 19 local negative cases
(6 file/byte, 3 structure and 10 metadata mutations) are refused with
messages that carry no absolute paths, and no case is skipped on Linux.
The #638 main drift (`38454ff5` to `1828a46`) touched only
`tests/decoder_differential/*` and none of the manifests, the gate or
these docs. The S12 65-path contract, the S13/S14/S15/S16/S17 mirror,
the 152/152 binding, the nine-file inventory, the 12 `test_vc5*` names
and the CTest totals 199 overall, 12 `test_vc5*` and 6
`test_vc5_artifact_scan*` are unchanged; the standalone gate mirror now
covers 84 checks at this stack (81 at S17, 78 at S16, 75 at S15, 73 at
S14, 70 at S13, 52 with S18 alone on main and 76 on the S14 stack). This
walk is read-only, runs no subprocess and no Git command, writes no
repository file (negative cases use a temporary directory only), and makes
no configuration-time, build, Part-7 metadata, conformance or reference
claim; Part-7 metadata (`MISSING_COVERAGE`) and a qualified reference run
(`BLOCKED`) remain open.

The same read-only gate mirror also binds the five fixture-path literals of
S13–S16 to the derivation from `REQUIRED_COMMAND_SPECS`, so a change to the
five fixture paths or to the two root `{source}` tokens must update S13,
S14, S15 and S16 together with the new derivation check. The derivation
walks all 136 specifications and classifies each `{source}` token: 98 tokens
in total, 96 immediately followed by `/` and 2 bare root tokens, with 0
other forms; the 96 path tokens normalize to 70 unique paths = 65 `.py`/
`.json` (60 `.py`, 5 `.json`) + the 5 fixture paths, 3 files and 2
directories, used by 5 commands and 6 occurrences
(`metal_packet_capture_evidence` 1, `wavelet_simd_packets` 1,
`standalone_oracle_fixtures` 2, `standalone_windows_oracle_replay` 1,
`filmscan3_fixture_integrity` 1). The two root tokens are pinned to their
commands and argument positions: `-DROOT={source}` at argument index 1 of
`filmscan3_fixture_integrity` (`ci/run_standalone.py:480`) and `{source}`
at argument index 4 after `--repo` at index 3 of `upstream_immutable`
(`ci/run_standalone.py:573`); they are not among the 70 paths or the
fixture set. The four literal sets of S13 (`fixture_sources` /
`fixture_directories`), S14 (`fixture_files` / `fixture_directories`), S15
(`FIXTURE_FILES` / `FIXTURE_DIRECTORIES`) and S16 (`FIXTURE_PATHS`) contain
5 paths each = 20 path literals (12 file + 8 directory) in 6 pairwise set
comparisons, all equal to the derived five-path set; the S15
`FIXTURE_FILE_CONTENT` keys cover S15's `FIXTURE_FILES`, and S13's
`command_source_bindings` and the S14 helper both yield the same 70 and 5
entries. The 18 local negative cases (12 in-memory literal mutations and 6
root-token mutations: a third bare token, a removed root, `-DROOT=` to
`-ROOT=`, `--repo` to `--repository`, a `/tests` suffix and a duplicate
bare token) are refused with messages that carry no absolute paths, and no
case is skipped on Linux. The S12 65-path contract, the S13/S14/S15/S16/S17
mirror, the S15–S18 content, path hygiene and provenance pins, the 152/152
binding, the nine-file inventory, the 12 `test_vc5*` names and the CTest
totals 199 overall, 12 `test_vc5*` and 6 `test_vc5_artifact_scan*` are
unchanged; the standalone gate mirror now covers 87 checks at this stack
(84 at S18, 81 at S17, 78 at S16, 75 at S15, 73 at S14, 70 at S13 and 49
on `1828a46`). This walk is read-only, runs no subprocess and no Git
command, writes no repository file (all negative cases are in memory), and
makes no content, path-hygiene, configuration-time, build, Part-7 metadata,
reference or conformance claim; Part-7 metadata (`MISSING_COVERAGE`) and a
qualified reference run (`BLOCKED`) remain open.

The same read-only gate mirror also binds the three fixture
`.gitattributes` files to the 22 declared payload names, so a change to
one of the three attribute files or to a declared payload name must
update the attributes together with the new binding check. The three
files `tests/fixtures/standalone/.gitattributes` (182 B),
`tests/fixtures/windows-oracle/.gitattributes` (171 B) and
`tests/fixtures/macos-filmscan3/.gitattributes` (99 B) total 452 B and
are pinned by SHA-256 over their LF-normalized bytes
(`cc54db0db2ea7fa049fc761c1da605129da5decfa8618e1eab56585e8538041f`,
`db9d3401567330bcffa47df21c6f3be85a932eba8423553a924364023d9a1ed7`,
`539fda03ae33c52753506eec15457129b74c4c781d55cd8ed5ad9131a7e56b27`):
14 lines = 6 header comments (2 per file) + 8 pattern lines, 8 patterns =
7 `binary` + 1 `-text` over 6 distinct pattern tokens, with `*.cfhd`
present in 3/3 files and 4/3/1 patterns per file. The eight patterns
cover the 22 declared payload names (20 `files` + 2 `samples`; 12 + 8 + 2)
22/22 exactly once, 0 unmatched and 0 ambiguous, with all 8 patterns
used: `*.cfhd` 6, `*.p10` 3, `*.input-p10` 3, `*.bgra` 3,
`*.sdk-p10` 4, `*.sdk-bgra` 3 = 22 hits; the 22 occurrences are 20
distinct names plus 2 shared names (`flat.cfhd`, `gradient.cfhd`, each
in 2 of 3 directories). The three directories hold 28 files = 22 payload
files + 3 manifests + 3 attribute files, 0 overreach: the 6 manifests
and attribute files match no pattern, and the 9 `sources` match 0/9. The
22 local negative cases (7 rule/order, 5 syntax, 5 coverage and 5
file/byte mutations, the last in a temporary directory) are refused with
messages that carry no absolute paths, and no case is skipped on Linux.
`git check-attr text` on the `1828a46` tree reports `text: unset` for
22/22 payload files and `text: unspecified` for the 6 manifests and
attribute files; `tests/.gitattributes` (344 B) stays outside this
scope. The S12 65-path contract, the S13 mirror, the S14 guard, the S15
content pins, the S16 path hygiene, the S17 `samples`/`sources` mirror,
the S18 manifest provenance, the S19 derivation sync, the 152/152
binding, the nine-file inventory, the 12 `test_vc5*` names and the CTest
totals 199 overall, 12 `test_vc5*` and 6 `test_vc5_artifact_scan*` are
unchanged; the standalone gate mirror now covers 90 checks at this
stack (87 at S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15, 73 at
S14, 70 at S13 and 49 on `1828a46`). This walk is read-only, runs no
subprocess and no Git command, writes no repository file (all negative
cases are in memory or a temporary directory only), and makes no content,
path-hygiene, configuration-time, build, Part-7 metadata, reference or
conformance claim; Part-7 metadata (`MISSING_COVERAGE`) and a qualified
reference run (`BLOCKED`) remain open.

The same read-only gate mirror binds `tests/.gitattributes` to the three
pinned reference files: three rules, each `text eol=lf`, 344 B and
SHA-256 `e98dce6b5e4552193761f7532fd06b7de2386097dc5b86c7828be36e313d27f2`
over LF-normalized bytes, 6 lines = 3 header comments + 3 rules and 9
tokens, with 3/3 patterns carrying the leading `/`, so 3/6 reference
files are bound (`tests/reference_frame_generator.h`,
`tests/reference_corpus/manifest.json`,
`tests/reference_corpus/phase3a_1080p_120_manifest.json`;
12041/684566/1457069 B, 2153676 B total) and 3/6 stay outside
(`import_provenance.json`, `manifest.schema.json`, `README.md`). The
rules bind 3/4 `import_provenance.json` records (3 `files` + 1
`portable_generator`; `manifest.schema.json` is the one unbound record),
and the 3 actual SHA-256 digests over LF-normalized bytes match their
provenance pins. `git check-attr text eol` on the `1828a46` tree reports
`text: set` and `eol: lf` for 3/3 bound files and `unspecified` for the
3/3 outside files; the base test
`test_windows_autocrlf_preserves_pinned_reference_bytes` proves the byte
effect, S21 binds the attribute source. The 21 local negative cases
(7 rule/order, 5 syntax, 4 structure and 5 file/byte mutations in a
temporary directory) are refused with messages that carry no absolute
paths, and no case is skipped on Linux. S12–S20 stay unchanged; the
152/152 binding, the nine-file inventory, the 12 `test_vc5*` names and
the CTest totals 199 overall, 12 `test_vc5*` and 6
`test_vc5_artifact_scan*` remain unchanged. The standalone gate mirror
now covers 93 checks at this stack (90 at S20, 87 at S19, 84 at S18, 81
at S17, 78 at S16, 75 at S15, 73 at S14, 70 at S13 and 49 on
`1828a46`). This walk is read-only, runs no subprocess and no Git
command, writes no repository file (all negative cases are in memory or a
temporary directory only), and makes no content, path-hygiene,
configuration-time, reference or conformance claim.

The same read-only gate mirror binds the three reference-corpus files that
the three `tests/.gitattributes` rules leave outside: three regular,
non-symlink, non-empty UTF-8 files without Git LFS pointers, pinned over
LF-normalized bytes at 1137/2678/5201 B (9016 B total) and 28/137/33
lines (198 total) with SHA-256 `fab54828...`/`1526b6e8...`/`2ac4dacd...`
(`import_provenance.json`, `manifest.schema.json`, `README.md`), so 3/3
stay outside the three bound rule paths and `tests/reference_corpus`
holds exactly five files = two bound + three outside (six reference files
= three bound + three outside). The four `import_provenance.json` records
(three `files` + one `portable_generator`) match 3/4 actual digests
(`manifest.json` `aabd1ef9...`, `phase3a_1080p_120_manifest.json`
`67e4e8e0...`, `reference_frame_generator.h` `14328b64...`); the one
unbound record `tests/reference_corpus/manifest.schema.json` keeps its
as-imported pin `1a923ebc709651333987c0f3cb00af3e596391ad5a89b13c08f7bfb7447017a3`
and differs from the evolved schema's actual digest
`1526b6e80edfec45fb73fdd76dd1197f9b2d3805e69d14aff1a1c2e9849c1de0`
(evolved for the quality exporter in PR #27); two of the six reference
files have no provenance record (`import_provenance.json` itself and
`README.md`). `manifest.schema.json` is the draft 2020-12 schema with
ten required fields and eleven properties, and `README.md` has 33 lines
with five headings. The 24 local negative cases (4 path-safety, 6 file
mutations in a temporary directory, 5 JSON-parser cases and 9 provenance
cases, including the silent pin adjustment to the evolved digest) are
refused with messages that carry no absolute paths, and no case is
skipped on Linux; one accepted JSON object and the restored file are the
positive controls. S12-S21 stay unchanged; the 152/152 binding, the
nine-file inventory, the 12 `test_vc5*` names and the CTest totals 199
overall, 12 `test_vc5*` and 6 `test_vc5_artifact_scan*` remain
unchanged. The standalone gate mirror now covers 96 checks at this stack
(93 at S21, 90 at S20, 87 at S19, 84 at S18, 81 at S17, 78 at S16, 75
at S15, 73 at S14, 70 at S13 and 49 on `1828a46`). This walk is
read-only, runs no subprocess and no Git command, writes no repository
file (all negative cases are in memory or a temporary directory only),
and makes no path-hygiene, configuration-time, reference or conformance
claim; Part-7 metadata (`MISSING_COVERAGE`) and a qualified reference
run (`BLOCKED`) remain open.

The same read-only gate mirror binds the remaining five fixture text files:
the two `.cmake` verifiers and the three fixture `manifest.json` files are
regular, non-symlink, non-empty UTF-8 files without Git LFS pointers,
pinned over LF-normalized bytes at 806/2066/2035/1648/2438 B (8993 B total)
and 16/46/68/50/66 lines (246 total) with SHA-256
`2be073a8...`/`70b56b8f...`/`8aa35f8d...`/`b725618d...`/`b0e4d8df...`,
so a Windows working tree with `core.autocrlf=true` may hold the CRLF form
at 822/2112/2103/1698/2504 B (9239 B total) and an LF working tree the LF
form; any mixed line endings or lone carriage return are refused. The three
fixture `.gitattributes` files (8 rules = 7 `binary` + 1 `-text`, 6 pattern
tokens) and the three `tests/.gitattributes` rules (`text eol=lf`) reach 0
of the 5 text files (0/11 rules, `text: unspecified` 5/5), while the
three manifests parse as JSON objects and the two `.cmake` files start
with the HyperCine copyright line. The 23 local negative cases (4
path-safety, 5 attribute-state, 10 temporary-directory file mutations and
4 attribute-file syntax cases) are refused with messages that carry no
absolute paths, and no case is skipped on Linux; the LF form, the CRLF form
and the restored file are the positive controls. S12-S22 stay unchanged;
the 152/152 binding, the nine-file inventory, the 12 `test_vc5*` names and
the CTest totals 199 overall, 12 `test_vc5*` and 6
`test_vc5_artifact_scan*` remain unchanged. The standalone gate mirror now
covers 99 checks at this stack (96 at S22, 93 at S21, 90 at S20, 87 at
S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15, 73 at S14, 70 at S13
and 49 on `1828a46`). This walk is read-only, runs no subprocess and no
Git command, writes no repository file (all negative cases are in memory or
a temporary directory only), and makes no path-hygiene, configuration-time,
reference or conformance claim; Part-7 metadata (`MISSING_COVERAGE`) and a
qualified reference run (`BLOCKED`) remain open.

The same read-only gate mirror binds the last two `.gitattributes` layers
in the tracked tree, `docs/.gitattributes` (770 B, 12 lines = 10 header
comments + 2 rules, 6 tokens, SHA-256 `ec362a9a...`) and
`docs/evidence/.gitattributes` (337 B, 4 lines = 2 header comments + 2
rules, 6 tokens, SHA-256 `8bb1712f...`), so all six tracked attribute
files are bound (three fixture layers by S20, `tests/.gitattributes` by
S21 and these two). The four rules are `-text` with
`whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol` and
reach 13 held files (`text: unset` 13/13): the two `SDK_GAP_*` JSON files
(LF, 101654/46414 B, 501/136 lines, SHA-256 `24ae84d6...`/`1b792789...`)
and 11 evidence JSON files in `docs/evidence/sdk-rca-2026-10-28/` (6) and
`docs/evidence/sdk-rca-all-channels-2026-10-28/` (5), recorded with CRLF
(652779 B; 800847 B, 29575 lines, 29572 `\n` and 28935 `\r\n` in total,
3 files without final newline). The 11 evidence raw digests match
`docs/evidence/rca160-public-manifest.json` 11/11 (1491 B, 18 lines, four
keys = three metadata fields + `files`), and the two `SDK_GAP_*` digests
are the raw-byte pins read by `tests/test_p6_sdk_gap_gate.py`. The
remaining four top-level `docs/*.json` files, `docs/SDK_GAP_ORACLES_46.md`,
`docs/evidence/rca160-public-manifest.json` and the `tests/` attribute
layers were `unspecified` at S24. The 28 local negative cases (4 path-safety, 5
attribute-state, 8 attribute-file syntax/structure, 5 attribute-file
file/byte mutations and 6 held-file mutations) are refused with messages
that carry no absolute paths, and no case is skipped on Linux; the LF and
CRLF forms and the restored files are the positive controls. S12-S23 stay
unchanged; the 152/152 binding, the nine-file inventory, the 12 `test_vc5*`
names and the CTest totals 199 overall, 12 `test_vc5*` and 6
`test_vc5_artifact_scan*` remain unchanged. The standalone gate mirror now
covers 102 checks at this stack (99 at S23, 96 at S22, 93 at S21, 90 at
S20, 87 at S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15, 73 at S14,
70 at S13 and 49 on `1828a46`). This walk is read-only, runs no subprocess
and no Git command, writes no repository file (all negative cases are in
memory or a temporary directory only), and makes no path-hygiene,
configuration-time, reference or conformance claim; Part-7 metadata
(`MISSING_COVERAGE`) and a qualified reference run (`BLOCKED`) remain
open.

The same read-only gate mirror now also binds the five remaining top-level
docs evidence files that S24 left `unspecified`:
`docs/PROFILE_BACKEND_INTEGRATION_259.json` (6184 B, 127 lines, SHA-256
`42d46c03...`), `docs/PROFILE_INTEGRATION_320_322_331.json` (11920 B, 310
lines, `a46eb077...`), `docs/SDK_GOLDENS_CURRENT_46.json` (6582 B, 184
lines, `352bc123...`), `docs/SDK_GOLDENS_REFRESH_46.json` (14708 B, 567
lines, `05f5ca42...`) and `docs/SDK_GAP_ORACLES_46.md` (7473 B, 132 lines,
`c62f3767...`), plus the Markdown mirror
`docs/PROFILE_INTEGRATION_320_322_331.md` (9123 B, 131 lines,
`79ed8157...`). All six files are stored LF, end with a newline, are
accepted in LF and CRLF checkout form and are refused when empty, a Git
LFS pointer, a lone carriage return, mixed endings or any size, digest,
UTF-8, final-newline or line-count drift. The four JSON files reject
duplicate keys and pin their top-level keys, schema `1` (three of four),
and cross-references: the common base `04c348f8...` shared by
`PROFILE_INTEGRATION_320_322_331.json`, its Markdown mirror,
`PROFILE_BACKEND_INTEGRATION_259.json` and
`SDK_GOLDENS_CURRENT_46.json`; the 41-row integration inventory equal to
the 41-row Markdown table in order (19/17/5 by source PR #320/#322/#331;
35 unchanged, 3 explicit union and 3 branch-specific rows) and the three
source pins; the #259 evidence head `a1861102...` (130/130/0, 59/58/0
with the FFmpeg qualification skip and 114/114/0, 28/28 hosted, 6
profiles/240 frames) and its corpus heads `31b9c8f0...`/`d34eefd0...`;
the #46 current record `8fc92e02...` and `31b9c8f0...`, 129/129,
122/122 and 59/58/0 suites, `implementation_matches_main` and encoder
SHA-256 `5f04056e...`; and the refresh record
`9909bfcc...`/`68e4dd5d...`, corrected encoder `5f04056e...` versus
baseline `854b5d4c...`, GCC 14.2.0/CMake 3.31.6/Python 3.13.5, suites
55/56, 55/56, 118/118 and 125/125, the negative-ramp verdict
`NON_QUALIFYING_NO_HOLD`, 78/120 FAIL for Medium/High sequences, 120/120
PASS for Low/FilmScan1 and the five corrected groups. Both records and
the Markdown mirror bind the two `SDK_GAP_*` raw-byte digests already
pinned by S24, and the #46 Markdown file resolves its three links and
pins the transfer index `dfb7cace...`, capture `335c3eb3...` and
diagnostic `f25c4b55...` hashes. The 100 local negative cases (4
path-safety, 4 normalization, 40 file/byte mutations, 8 JSON
syntax/duplicate-key and 44 structure/table/Markdown mutations) are
refused with messages that carry no absolute paths, and no case is skipped
on Linux; the LF/CRLF forms and the restored files are the positive
controls. S12-S24 stay unchanged; the 152/152 binding, the nine-file
inventory, the 12 `test_vc5*` names and the CTest totals 199 overall, 12
`test_vc5*` and 6 `test_vc5_artifact_scan*` remain unchanged. The
standalone gate mirror now covers 105 checks at this stack (102 at S24, 99
at S23, 96 at S22, 93 at S21, 90 at S20, 87 at S19, 84 at S18, 81 at
S17, 78 at S16, 75 at S15, 73 at S14, 70 at S13 and 49 on `1828a46`).
This walk is read-only, runs no subprocess and no Git command, writes no
repository file (all negative cases are in memory or a temporary directory
only), and makes no path-hygiene, configuration-time, reference or
conformance claim; Part-7 metadata (`MISSING_COVERAGE`) and a qualified
reference run (`BLOCKED`) remain open.

The same read-only gate mirror now also binds the seven remaining docs
mirror and RCA content files: the Markdown mirrors
`docs/PROFILE_BACKEND_INTEGRATION_259.md` (5286 B, 66 lines, SHA-256
`65fe8dd9...`) and `docs/SDK_GOLDENS_REFRESH_46.md` (10230 B, 179 lines,
`f7122d8c...`), the three remaining `docs/evidence/` files
`README_RCA160.md` (5327 B, 95 lines, `40832c50...`),
`GOLDEN_RCA160_PRESERVATION.md` (5525 B, 95 lines, `49adddc8...`) and
`golden_rca160_preservation_receipt.json` (976 B, 21 lines,
`c6c35945...`), plus the two October RCA reports
`docs/SDK_RCA_2026-10-28.md` (15292 B, 230 lines, `8461728e...`) and
`docs/SDK_RCA_ALL_CHANNELS_2026-10-28.md` (9771 B, 180 lines,
`144c6ce0...`); together 51,431 B, 845 lines (6 Markdown + 1 JSON). All
seven are stored LF, end with a newline, are accepted in LF and CRLF
checkout form and are refused when empty, a Git LFS pointer, a lone
carriage return, mixed endings or any size, digest, UTF-8, final-newline
or line-count drift; all are outside the 11 attribute rules
(`text: unspecified`). The receipt JSON rejects duplicate keys and pins
its 15 top-level keys, status `COMPLETE_SHA256_VERIFIED`, directory
`rca160-2026-10-28-preservation-01`, 2,034 files, 1,713,257,925 bytes,
the three manifest hashes `4cda2e52...`/`4036b7ba...`/`c9a68688...`,
the historical checks 600/28/96, `MATCH`, `RECORDED_LEDGER_AUDIT_PASS`,
both false flags, copyright, license and scope. Cross-references bind: the
#259 Markdown's four pins `04c348f8...`/`a1861102...`/`31b9c8f0...`/
`d34eefd0...` to the adjacent JSON, its suite counters 130/130,
114/114, 58/59 (with `ffmpeg_oracle_qualification`), 129/129, 122/122,
480/480, 145/145, 21/21, 42/42, 606/606, 28/28, 240 frames/6,480
dispatches/240 color/command-buffer/wait operations, PR #320 link,
`HYPERCINE_GOLDEN_DIR` and `Keep #259/#46 open and #320 Draft.`; the
refresh Markdown's ten token pins (unchanged base, main, #325
dependency, transfer index twice, Windows A/B/C transfer indexes, the
frozen SDK commit extracted from the verifier docstring and the static
library hash `65ba13a8...`), toolchain GCC 14.2.0/CMake 3.31.6/Python
3.13.5, suites 55/56, 55/56, 118/118 and 125/125 with wall seconds
74.27/75.50/199.18/432.69, corpus rows 776/606/177/35, 120/78/78/120,
frame 17, 43/39/41, 16/16, 21/21, counters `0,1,1,1,1,1,0` versus
`0,2,3,2,1,1,0`, hold bitrates 105,835,200/124,896,000/126,132,480,
`NON_QUALIFYING_NO_HOLD`, `30 fps` and `Issues #46/#321 stay open.`; the
preservation document's receipt values 2,034, 1,713,257,925, 2,018 + 16,
three hashes, 600/28/96 and `HYPERCINE_GOLDEN_DIR`; the #160 README's
S24 raw-byte pins `786a4d46...`/`f68e73fc...`, 96-call/28-call, eleven
records, two `tests/rca160/` scripts and three links; and both RCA
reports' `fc046231...` input hash, 900396 bytes, `0x1337BEEF`, 4096-byte
guard, `BANDS_ALL_VALID` at `upstream/Codec/image.h:230`, 96/96 calls,
six arm rows, 6,195,775 bytes/238 delta, 47 tests/1883.24 s, 28 decodes,
28/28 calls, `ROOT_CAUSE_CONFIRMED`, first-difference values
2700/1063/709 and relative evidence links. Every relative Markdown link
is resolved inside the repository root; the
`docs/PROFILE_BACKEND_INTEGRATION_259.json` and
`docs/SDK_GOLDENS_REFRESH_46.json` adjacent records are cross-checked
for the shared pins, counters, toolchain and suite rows. The 141 local
negative cases (4 path-safety, 4 normalization, 56 file/byte mutations,
2 JSON syntax/duplicate-key and 75 structure/link/pin mutations) are
refused with messages that carry no absolute paths, and no case is skipped
on Linux; the LF/CRLF forms and the restored files are the positive
controls. S12-S25 stay unchanged; the 152/152 binding, the nine-file
inventory, the 12 `test_vc5*` names and the CTest totals 199 overall, 12
`test_vc5*` and 6 `test_vc5_artifact_scan*` remain unchanged. The
standalone gate mirror now covers 108 checks at this stack (105 at S25,
102 at S24, 99 at S23, 96 at S22, 93 at S21, 90 at S20, 87 at S19, 84 at
S18, 81 at S17, 78 at S16, 75 at S15, 73 at S14, 70 at S13 and 49 on
`1828a46`). This walk is read-only, runs no subprocess and no Git
command, writes no repository file (all negative cases are in memory or a
temporary directory only), and makes no path-hygiene, configuration-time,
reference or conformance claim; Part-7 metadata (`MISSING_COVERAGE`) and a
qualified reference run (`BLOCKED`) remain open.

The same read-only gate mirror now also binds the twelve 2026-11-12
safety-continuation evidence files: the six Markdown reports
`docs/SAFETY_CONTINUATION_20261112.md` (11318 B, 153 lines, SHA-256
`201c8276...`), `docs/FUNDAMENTAL_SAFETY_FOLLOWUP_20261112.md` (7917 B,
105 lines, `f977a9cf...`), `docs/OUTPUT_OWNERSHIP_367.md` (8560 B, 164
lines, `01826f1a...`), `docs/ENCODER_SESSION_OWNERSHIP.md` (9034 B, 152
lines, `d6002bfa...`), `docs/SDK_ENTROPY_BOUNDS_ISSUE372.md` (8170 B, 138
lines, `a3856338...`), `docs/SDK_EVIDENCE_SNAPSHOTS_374.md` (9452 B, 166
lines, `e2c565d7...`), and the six JSON receipts
`docs/validation/SAFETY_CONTINUATION_20261112.json` (13057 B, 210 lines,
`f2683b14...`), `docs/validation/P6_BOUNDED_READS_20261112.json` (5409 B,
103 lines, `7bf8311b...`), `docs/validation/OUTPUT_OWNERSHIP_367_20261112.json`
(11665 B, 272 lines, `799592bd...`),
`docs/validation/ENCODER_OWNERSHIP_371_20261112.json` (6000 B, 133 lines,
`c0437e56...`), `docs/validation/SDK_ENTROPY_BOUNDS_372_20261112.json`
(8227 B, 154 lines, `00d030c4...`) and
`docs/validation/SDK_EVIDENCE_SNAPSHOTS_374_20261112.json` (17872 B, 348
lines, `e5966ca6...`); together 116,681 B, 2,098 lines (6 Markdown + 6
JSON). All twelve are stored LF, end with a newline, are accepted in LF
and CRLF checkout form and are refused when empty, a Git LFS pointer, a
lone carriage return, mixed endings or any size, digest, UTF-8,
final-newline or line-count drift; all are outside the 11 attribute rules
(`text: unspecified`). The receipts reject duplicate keys and pin their
top-level keys, the shared main base `dca0c070...`, the integration base
`5b1724c3...`, the frozen upstream tree `837528ef...`, environment,
`focused_local_commits` and `focused_receipts`, source fingerprints (56
combined, 19 + 19, 9 and 15 in the focused receipts), and the recorded
counters: 137/137 in 387.97 s and 66/67 in 64.32 s with
`ffmpeg_oracle_qualification` skipped; 133/133 in 367.94 s with 43/43
ownership and 9/9 trace cases in each Python mode; 133/133 in 195.45 s
with 19/19 4K CLI and 4K samples; 128/128 in 355.83 s with 31 guardrail
cases and 3 separately compiled mutations; 61/62 in 60.27 s with 133
negative/69 positive controls; and 139/139 in 375.28 s plus 68/69 in
82.46 s with 9 old-source controls and one 20,001-byte `RecursionError`
fixture. Cross-file pins tie the safety continuation's 56 source
fingerprints and four focused receipt names to those records and the
shared pins agree across the receipts; every relative Markdown link
resolves inside the repository root. The 357 local negative cases (6
path-safety, 5 normalization, 96 file/byte mutations, 12 JSON
syntax/duplicate-key and 238 structure/link/pin mutations) are refused
with messages that carry no absolute paths, and no case is skipped on
Linux; the LF/CRLF forms and the restored files are the positive
controls. S12-S26 stay unchanged; the 152/152 binding, the nine-file
inventory, the 12 `test_vc5*` names and the CTest totals 199 overall, 12
`test_vc5*` and 6 `test_vc5_artifact_scan*` remain unchanged. The
standalone gate mirror now covers 111 checks at this stack (108 at S26,
105 at S25, 102 at S24, 99 at S23, 96 at S22, 93 at S21, 90 at S20, 87
at S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15, 73 at S14, 70 at
S13 and 49 on `1828a46`). This walk is read-only, runs no subprocess and
no Git command, writes no repository file (all negative cases are in
memory or a temporary directory only), and makes no path-hygiene,
configuration-time, reference or conformance claim; Part-7 metadata
(`MISSING_COVERAGE`) and a qualified reference run (`BLOCKED`) remain
open.

The same read-only gate mirror now also binds the two Markdown companions
and four JSON receipts of the 2026-11-11/12 fundamental-safety audit and
repair continuation: `docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md` (22891 B,
369 lines, SHA-256 `bd8283ec...`) and
`docs/validation/CPU_API_BOUNDARIES_20261111.md` (7684 B, 126 lines,
`e183a09c...`), plus `docs/validation/cpu-api-boundaries-20261111.json`
(19012 B, 731 lines, `4671ac43...`),
`docs/validation/fundamental-integration-20261111.json` (11365 B, 278
lines, `ddc11cf4...`), `docs/validation/INTEGRATION370_LINUX_20261112.json`
(3929 B, 110 lines, `c5301e3e...`) and
`docs/validation/ENCODER_OWNERSHIP_371_20261212.json` (3742 B, 58 lines,
`7ab3e4e9...`); together 68,623 B, 1,672 lines (2 Markdown + 4 JSON). All
six are stored LF, end with a newline, are accepted in LF and CRLF checkout
form and are refused when empty, a Git LFS pointer, a lone carriage return,
mixed endings or any size, digest, UTF-8, final-newline or line-count drift;
all are outside the 11 attribute rules (`text: unspecified`). The receipts
reject duplicate keys and pin their top-level keys, the shared main base
`dca0c070...`, the audit parent `5b1724c3...`, the frozen upstream tree
`837528ef...`, the environments and their source fingerprints (9, 21 and 9):
the CPU receipt records 128/128 in 222.67 s with 116 rejected calls, six
valid padded transforms, four scratch allocation failures and receipt SHA-256
`4671ac43...`; the combined receipt records 130/130 in 188.3 s with 26
contributed and 23 byte-identical files, three reconciled shared files, 88
required names and 34 guard methods/33 guard tests; the integration receipt
records the independent 130/130 in 220.18 s with 23/23 oracle, 26/26
upstream, 57 routing and 48 event-matrix cases, eight sanitized log pins
and the historical privacy finding; the second-host encoder record pins
181/181 in 2081.48 s with nine fingerprints and names the superseded
`ENCODER_OWNERSHIP_371_20261112.json` (6000 B, 133 lines, `c0437e56...`,
128/128 in 355.83 s). Cross-file pins bind the six non-build CPU source
fingerprints to the combined receipt while the three shared build/gate pins
differ between snapshots, all nine superseded encoder pins differ from the
second-host record, and every relative Markdown link resolves inside the
repository root. The 272 local negative cases (6 path-safety, 5
normalization, 48 file/byte mutations, 8 JSON syntax/duplicate-key, 1
superseded-record drift, 198 structure/pin mutations and 6 Markdown
needle/link mutations) are refused with messages that carry no absolute
paths, and no case is skipped on Linux; the LF/CRLF forms and the restored
files are the positive controls. S12-S27 stay unchanged; the 152/152 binding,
the nine-file inventory, the 12 `test_vc5*` names and the CTest totals 199
overall, 12 `test_vc5*` and 6 `test_vc5_artifact_scan*` remain unchanged.
The standalone gate mirror now covers 114 checks at this stack (111 at S27,
108 at S26, 105 at S25, 102 at S24, 99 at S23, 96 at S22, 93 at S21, 90 at
S20, 87 at S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15, 73 at S14, 70
at S13 and 49 on `1828a46`). This walk is read-only, runs no subprocess and
no Git command, writes no repository file (all negative cases are in memory
or a temporary directory only), and makes no path-hygiene,
configuration-time, reference or conformance claim; Part-7 metadata
(`MISSING_COVERAGE`) and a qualified reference run (`BLOCKED`) remain open.
The new mutation suite registers 17 in-memory scanner mutants: the 10 refusal
`require(...)` removals (every literal refusal site once, checked by AST span)
and 7 semantic changes to verdict precedence, empty/`PASS` fallback, reason
precedence, exit mapping, duplicate-key parsing and restoring eager
`os.listdir` enumeration before the budget check. Each mutant is compiled in
memory only and must fail exactly its mapped contract test at a control
assertion; crashes, empty runs, skips and assertions raised inside mutant code
are rejected as invalid evidence. The eager-enumeration mutant fails the
consumption-bound assertion because the instrumented iterator is never
requested; the control iterator with limit 2 consumes exactly 3 entries, opens
no artifact (`os.open` spy empty) and closes, and the admitted-order and
iterator-error controls check byte-order ordinals, close on success and
`ROOT_UNAVAILABLE` with close on an enumeration error. The harness also
rejects duplicate names, duplicate or missing refusal sites, a new
unregistered `require` site, ambiguous targets and duplicate semantic targets.
The existing inline scanner tests remain unchanged except for a host portability
guard: the newline-root privacy subcase runs only where the host filesystem
permits newline path components (POSIX), and the symbolic-link controls run
only where symlinks can be created. On Windows the newline subcase is not
executed rather than failing the whole suite, and symlink controls run when the
host allows them. The scanner contract now runs 23 tests in normal and
optimized Python; see [Windows file admission assessment for the artifact
scan](#windows-file-admission-assessment-for-the-artifact-scan) for the
device, directory-context, `ENTRY_UNAVAILABLE` and Windows junction controls.

Run the scanner contract, its mutation suite, the gate mirror and the focused
CTest selection:

```sh
python3 -B tests/test_vc5_artifact_scan.py -v
python3 -B tests/test_vc5_artifact_scan_mutations.py -v
python3 -B -O tests/test_vc5_artifact_scan.py -v
python3 -B -O tests/test_vc5_artifact_scan_mutations.py -v
python3 -B ci/test_standalone_gate.py -v
ctest --test-dir build -C Release --output-on-failure --no-tests=error -R '^test_vc5_artifact_scan'
ctest --test-dir build -C Release --output-on-failure --no-tests=error -R '^test_vc5_(inspect|synthetic_ledger)'
```

The scanner contract and mutation suite each run in normal and optimized
Python, and the focused scanner CTest selection covers both new scanner pairs
plus the two S4 encoder CTests. A local run establishes only the tested host,
filesystem and configuration; complete normative semantics, decoded pixels and
qualified reference evidence remain separate open gates.

The same read-only gate mirror now also binds the sixteen remaining top-level
JSON evidence files under `docs/evidence/`:
`issue120-ffmpeg-1080-20261030.json` (3211 B, 103 lines, SHA-256
`26dab876...`), `issue120-reference-lane-20261030.json` (4764 B, 171 lines,
`459f4aa9...`), `issue144-native-validation-20261030.json` (12922 B, 418
lines, `855d8208...`), `issue144-original-graph-asan-20261030.json` (10667 B,
425 lines, `e2a8cfc1...`),
`issue144-original-graph-release-20261030.json` (10667 B, 425 lines,
`f05a33bf...`), `issue321-independent-replay-20261031.json` (12416 B, 409
lines, `23c10501...`), `issue321-independent-validation-20261031.json` (4768
B, 188 lines, `50b88348...`),
`issue321-origin-inspection-20261031.json` (37356 B, 1023 lines,
`947f74d9...`), `issue321-path-normalization-20261031.json` (5667 B, 209
lines, `fc3007ba...`), `issue321-retained-archive-20261030.json` (491 B, 9
lines, `0be2affc...`), `issue321-retained-provenance-20261030.json` (11973 B,
403 lines, `f6d8fd56...`), `issue321-retained-replay-20261102.json` (12528 B,
412 lines, `691839c7...`), `issue321-toolchain-drift-20261102.json` (1222 B,
25 lines, `ceb707d1...`), `issue321-toolchain-validation-20261102.json` (4853
B, 189 lines, `430149c9...`), `issue321-windows-corpus.json` (326334 B, 836
lines, `951569cf...`) and `pr337-independent-windows-20261101.json` (43320 B,
1405 lines, `4fcbad67...`); together 503,159 B, 6,650 lines (16 JSON). All
sixteen are stored LF, end with a newline, are accepted in LF and CRLF
checkout form and are refused when empty, a Git LFS pointer, a lone carriage
return, mixed endings or any size, digest, UTF-8, final-newline, line-count,
top-level-key or duplicate-key drift; all are outside the 11 attribute rules
(`text: unspecified`). The receipts pin the Issue-120 FFmpeg-1080 arms, plan,
mutation control and stream; the reference-lane 8 PASS/6 BLOCKED counts and
14 test rows with `gate_exit: 77`; the Issue-144 native validation
configuration, 16/16 rejected ASan attempt, 32/32 ASan and Release tests,
flags, staged/working source pins and eight unchanged core blobs; the
Issue-144 original-graph pair with 24 observations each and only
`probe_sha256` different; the Issue-321 replay family with shared
`captures`/`sdk_build_record`/`sdk_library`/`replay` blocks, 818 indexed
files, 25 frames, four API and 21 state observations, the archive index and
manifest pins, 17+1 files, the `executed_from_head` chain and the 17-test
names; the Issue-321 validations with CRLF digests of the replay, origin and
drift records, 41-test lists and the 19.44.35229.0/19.44.35228.0 toolchain
drift; the origin inspection with archive and compile-record pins, the frozen
upstream baseline commit, 67 members (2,642,583 bytes) and 67 equal sources;
the Windows corpus with 120x4 comparisons, 21 state-trace rows mirrored in
the replay observations, 480 volatile rows and the frozen upstream tree pin;
and PR 337 with eight changed-file blob pins (Git blob SHA-1 and CRLF digest
of the three Issue-144 evidence files), 32/32 ASan and Release tests, the
embedded original-graph blocks and the crash control. The 644 local negative
cases (6 path-safety, 5 normalization, 128 file/byte mutations, 32 JSON
syntax/duplicate-key and 473 structure/pin mutations) are refused with
messages that carry no absolute paths, and no case is skipped; the LF/CRLF
forms and the unmutated tree are the positive controls. S12-S28 stay
unchanged; the 152/152 binding, the nine-file inventory, the 12 `test_vc5*`
names and the CTest totals 199 overall, 12 `test_vc5*` and 6
`test_vc5_artifact_scan*` remain unchanged. The standalone gate mirror now
covers 117 checks at this stack (114 at S28, 111 at S27, 108 at S26, 105 at
S25, 102 at S24, 99 at S23, 96 at S22, 93 at S21, 90 at S20, 87 at S19, 84
at S18, 81 at S17, 78 at S16, 75 at S15, 73 at S14, 70 at S13 and 49 on
`1828a46`). This walk is read-only, runs no subprocess and no Git command,
writes no repository file (all negative cases are in memory or a temporary
directory only), and makes no path-hygiene, configuration-time, reference or
conformance claim; Part-7 metadata (`MISSING_COVERAGE`) and a qualified
reference run (`BLOCKED`) remain open.

The same read-only gate mirror now also binds the ten JSON review and audit
receipts of 2026-11-04/05 under `docs/validation/`:
`premerge-controller-review-20261104.json` (9756 B, 323 lines, SHA-256
`6fff2607...`), `premerge-state-trust-review-20261104.json` (13010 B, 370
lines, `9fb5ca5d...`), `admission-race-review-20261105.json` (21136 B, 587
lines, `9555636a...`), `compute-policy-review-20261105.json` (19591 B, 541
lines, `5dd17944...`), `mac-only-event-matrix-20261105.json` (10715 B, 265
lines, `427a5c38...`), `mac-only-scope-review-20261105.json` (22054 B, 579
lines, `cb3ce351...`), `private-candidate-20261105.json` (6738 B, 184 lines,
`ffc4acd9...`), `private-candidate-review2-20261105.json` (10606 B, 286
lines, `0ba05f7d...`), `private-candidate-review3-20261105.json` (12396 B,
331 lines, `8ffb1bd6...`) and `relay-deployment-audit-20261105.json` (7118 B,
178 lines, `914c0014...`); together 133,120 B, 3644 lines (10 JSON). All ten
are stored LF, end with a newline, are accepted in LF and CRLF checkout form
and are refused when empty, a Git LFS pointer, a lone carriage return, mixed
endings or any size, digest, UTF-8, final-newline, line-count, top-level-key
or duplicate-key drift; all ten remain outside the two docs attribute rule
sets (`text: unspecified`). The receipts pin the premerge controller results
(79 unit tests, 37/37 mutations, 126 native tests with the rejected 124/2
fixture attempt, Draft PR 352 preview and candidate/merge/tree SHAs, six
boundaries), the state-trust correction (108 tests, 29 new state tests, 43/43
mutations, 11 coverage rows, 20 package pins and the historical pointer to
the original package report), the admission-race correction (178 tests, 43+28
mutations, two concurrency barrier cases, the ten-second queue contract, 35
source pins and the compute-policy cross-reference), the compute-policy
review (65 policy tests, 43+25 mutations, 12 negative-coverage rows, 34
source pins and the historical production block), the mac-only matrix (15
event cases, five predicted job counts, three representative paths and three
plan digests), the mac-only scope review (57 workflow tests, 44 routing
tests, 43+29 mutations, six guards, 44 source pins including the LF digest of
the matrix and the 28 reviewed source pins shared with the relay audit), the
three private-candidate receipts v1/v2/v3 (63/66/67 manifest files,
24/36/39 mutations, submission observations 8.0296/8.0231/8.0236 s, zero
negative side effects, seven remaining qualification rows, reservation and
cleanup evidence, and the v3 capacity limits), and the relay deployment audit
(three installed sources, 28 reviewed sources, six worker controls, nine
negative worker cases, six reporter outcomes, the isolated lifecycle, zero
external mutations and `HOLD`). Cross-file checks bind the identical
43-entry controller mutation triples across four files, the 25-of-28 compute
mutation subset, the state-trust/admission/compute 17-equal/3-changed package
overlap, the admission/compute 29-equal/5-changed/one-admission-only source
overlap, the scope/compute 21-equal/13-changed/10-scope-only overlap, the
scope/relay 28-equal/16-scope-only overlap, the shared private runtime head
with the relay `reviewed_head`, the shared matrix parent pin, and the
158/44 privacy/routing counters. The 424 local negative cases (6 path-safety,
5 normalization, 80 file/byte mutations, 20 JSON syntax/duplicate-key and
313 structure/pin mutations) are refused with messages that carry no
absolute paths, and no case is skipped; the LF/CRLF forms and the unmutated
tree are the positive controls. S12-S29 stay unchanged; the standalone gate
mirror now covers 120 checks at this stack (117 at S29, 114 at S28, 111 at
S27, 108 at S26, 105 at S25, 102 at S24, 99 at S23, 96 at S22, 93 at S21,
90 at S20, 87 at S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15, 73 at
S14, 70 at S13 and 49 on `1828a46`). This walk is read-only, runs no
subprocess and no Git command, writes no repository file (all negative cases
are in memory or a temporary directory only), and makes no path-hygiene,
configuration-time, reference or conformance claim; Part-7 metadata
(`MISSING_COVERAGE`) and a qualified reference run (`BLOCKED`) remain open.

The same read-only gate mirror now also binds the four remaining
November/December 2026 JSON receipts under `docs/validation/`:
`standalone_repeatability_20261116.json` (3291 B, 89 lines, SHA-256
`cce99187...`), `metal-packet-capture-381-20261117.json` (3161 B, 100
lines, `7bb27ecb...`), `frozen_reference_gates_363_windows_20261209.json`
(6977 B, 190 lines, `9c74b140...`) and
`issue303_ledger_cost_centre_20261209.json` (3013 B, 62 lines,
`c38b8e3b...`); together 16,442 B, 441 lines (4 JSON). All four are stored
LF, end with a newline, are accepted in LF and CRLF checkout form and are
refused when empty, a Git LFS pointer, a lone carriage return, mixed endings
or any size, digest, UTF-8, final-newline, line-count, top-level-key or
duplicate-key drift; all four remain outside the two docs attribute rule
sets (`text: unspecified`). The repeatability receipt pins base head
`d8b6adc4...`, the occupied-destination defect (158/158 PASS then 157/158
exit 8), the per-invocation exclusive `TemporaryDirectory` fix, previous
unsafe head `0c80a9f7...`, the Linux host (GCC 14.2.0, CMake 3.31.6,
Python 3.13.5, 48 logical CPUs, Ninja 1.13, FFmpeg 7.1.5), the four full
gate runs A-D (158 registered tests, zero failed or skipped, four distinct
JUnit digests, 0.8 s serial wall overhead and 1.5 s two-slot relation) and
three consecutive passes in one tree. The metal packet-capture receipt pins
issue #381, the 1920x1080 10-bit `yuv422p10le` capture (4,147,200 samples,
8,294,400 bytes, SHA-256 `ab5fd41c...`), the 185,648-byte
`macos-filmscan3/flat.cfhd` packet (`d75e6af7...`), FFmpeg 7.1.5
(`e8a8d46f...`), the y/u/v planes (4,147,200/2,073,600/2,073,600 bytes at
offsets 0/4,147,200/6,220,800, strides 3840/1920/1920), the identical
decode digest across four stability variants, the one-sample changed-capture
negative control and the rejected forged metrics. The frozen reference-gates
Windows receipt pins issue #363, the Windows/MSVC 19.44/VS 17 2022/CMake
3.31.12/Python 3.12.10/FFmpeg 9.0.2 host, main `e76f8883...`, merge
`1836a426...`, tree `357a77c8...`, documentation `8f11139b...`, ten source
SHA-256 pins, the frozen upstream baseline and tree (222 files, unmodified,
CRLF checkout accepted), the 173/173 serial standalone gate in 1822.94 s,
ledger entries #16/#17 at 81.96/84.50 s, guard entries #27/#28, the 25
passed and two inherent platform skips of 27 immutable controls, the 10.0 s
verifier, routing (7 workflows, 8 events, 66 job instances, 15 rules, 63
tests), six native controls (five REJECTED, one restored PASS), the
120.06/123.74 s pre-merge timeout history and the `not_claimed` list. The
ledger cost-centre receipt pins issue #303, base `fdd118df...`, the
`tests/test_vc5_synthetic_ledger.py` change (blob `eb2d7406...`, SHA-256
`f94ba781...`, 24,899 B), the once-per-run CLI ledger emission fix, the
173/173 serial gate in 1786.03 s (ledger entries 83.88/83.28 s), the
measured reductions (negative case 9.05 to 3.72 s, causal guard 55.60 to
22.23 s, suite 133.32/125.77 to 85.53/84.57 s), 6 and 42 avoided CLI
emissions and the Windows guest host. Cross-file checks bind the shared
173/173 gate counts, the two ledger test names, the forward merge and main
prefix pins, the merge-parent order and the shared capture, decoded and
stability digest. The 323 local negative cases (6 path-safety, 5
normalization, 32 file/byte mutations, 8 JSON syntax/duplicate-key and 272
structure/pin mutations) are refused with messages that carry no absolute
paths, and no case is skipped; the LF/CRLF forms and the unmutated tree are
the positive controls. S12-S30 stay unchanged; the standalone gate mirror
now covers 123 checks at this stack (120 at S30, 117 at S29, 114 at S28,
111 at S27, 108 at S26, 105 at S25, 102 at S24, 99 at S23, 96 at S22, 93
at S21, 90 at S20, 87 at S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15,
73 at S14, 70 at S13 and 49 on `1828a46`). This walk is read-only, runs no
subprocess and no Git command, writes no repository file (all negative
cases are in memory or a temporary directory only), and makes no
path-hygiene, configuration-time, reference or conformance claim; Part-7
metadata (`MISSING_COVERAGE`) and a qualified reference run (`BLOCKED`)
remain open.

The same read-only gate mirror now also binds the six GOP2 issue-189
receipts of 19-20 October 2026 under `docs/validation/`:
`gop2_issue189_verifier_revision_2026-10-19.json` (2328 B, 68 lines,
SHA-256 `c5673fab...`), `gop2_issue189_phaseb_tools_2026-10-19.json`
(2434 B, 80 lines, `f4a5813a...`, a top-level list of 13 tool entries),
`gop2_issue189_phaseb_handoff_2026-10-19.json` (2762 B, 75 lines,
`3ba89799...`), `gop2_issue189_handoff_2026-10-19.json` (4491 B, 139
lines, `6aace662...`), `gop2_issue189_windows_length_binding_review_2026-10-20.json`
(2923 B, 82 lines, `835b1b92...`) and
`gop2_issue189_windows_readonly_review_2026-10-19.json` (3501 B, 100
lines, `2432811b...`); together 18,439 B, 544 lines (6 JSON). All six
are stored LF, end with a newline, are accepted in LF and CRLF checkout
form and are refused when empty, a Git LFS pointer, a lone carriage
return, mixed endings or any size, digest, UTF-8, final-newline,
line-count, top-level-key, canonical-digest or duplicate-key drift; all
six remain outside the two docs attribute rule sets (`text:
unspecified`). Cross-file pins bind the shared issue 189, the frozen
upstream baseline revision and tree (derived by regex from the immutable
gate sources), the shared candidate `7ed4a82e...` across the handoff
references, phase-B geometries and read-only review, the shared
representation fix `4a9f3f11...` as the length-binding review's
`historical_verifier`, the read-only review's `length_binding_followup`
name, the shared snapshot rehash (2144 files, 1,377,743,781 bytes,
`9be8c2f1...`), the 82/112/57/90/90 per-geometry rehash and comparison
counts, the shared input packets, the 180 phase-B and 224 phase-A
comparisons, the 16/15/2/20/8/11 method and CTest counts including the
differing stage-contract counts, the shared prepare-SDK 5750-byte
`ed0ebb86...` pin and reference-inventory source digest, the
`OWNER_2_16_DECISION_REQUIRED` gate, the two `FFmpeg and ffprobe
unavailable` limitations, the `PASS`/`AVAILABLE` packet identities and
the two phase-B handoff index files whose LF-normalized SHA-256 digests
match their pinned `index_sha256` values. The 886 local negative cases
(6 path-safety, 5 normalization, 48 file/byte mutations, 12 JSON
syntax/duplicate-key and 815 structure/pin mutations) are refused with
messages that carry no absolute paths, and no case is skipped; the
LF/CRLF forms and the unmutated tree are the positive controls.
S12-S31 stay unchanged; the standalone gate mirror now covers 126 checks
at this stack (123 at S31, 120 at S30, 117 at S29, 114 at S28, 111 at
S27, 108 at S26, 105 at S25, 102 at S24, 99 at S23, 96 at S22, 93 at
S21, 90 at S20, 87 at S19, 84 at S18, 81 at S17, 78 at S16, 75 at S15,
73 at S14, 70 at S13 and 49 on `1828a46`). This walk is read-only, runs
no subprocess and no Git command, writes no repository file (all negative
cases are in memory or a temporary directory only), and makes no
path-hygiene, configuration-time, reference or conformance claim;
Part-7 metadata (`MISSING_COVERAGE`) and a qualified reference run
(`BLOCKED`) remain open.

### Consolidation of S11-S32 on current main

The S11-S32 paragraphs above record the slices as delivered on their stacked
heads, where the S10 stack head had 64 standalone gate mirror tests and the
CTest total was 194 (49 mirror checks on `1828a46`). Those per-slice "at this
stack" counts and the historical 49/64/194 figures are measurements of the
stacks, not of this tree. The bounded follow-up consolidates the same 22
receipt classes (62 added test methods) unchanged on current main
`4023f8f9661a0de52e9e09132ab7fe00a6038229` (squash of the S1-S10 harness
integration [#632](https://github.com/louis-0hrs/HyperCine/pull/632)); no
S33+ receipt work, no production codec code, no `upstream/` change.

On this tree the live counts are: 210 CTest registrations overall, 12
`test_vc5*` and 6 `test_vc5_artifact_scan*`; all 157 REQUIRED names bound;
141 mandatory commands (`REQUIRED_COMMAND_SPECS`) with 65 `.py`/`.json`
`{source}` paths (60 `.py`, 5 `.json`, adding the #17 S2
`benchmarks/results/issue17_rgb444_p12_reference_model.json`), six fixture
paths (four files, two directories), 71 unique `{source}` paths, 99 path
tokens and the two root tokens (101 source tokens), and 59 of the 65
`.py`/`.json` paths outside the six S11/FFmpeg/compatibility guards. The
S12/S13/S14/S19 assertions are updated to these values.

Deduplication on the consolidated branch: the 86 duplicated helper
definitions of the eight S25-S32 classes are hoisted once into
`_Vc5ContentBase` (17 shared helpers, including the markdown-aware
`load_text_documents`) and `_DocsContentBase` (the four S25/S26 docs-content
helpers, with the class label kept as `_LABEL`); the five `_frozen_source`
and four `_baseline_source` derivations and the eight `root` and
`LFS_PREFIX` assignments move to the base classes as well. The 11 shared
helper negative controls (six unsafe paths and five malformed byte inputs)
that each of the six receipt classes repeated (66 runs) now run once in
`SharedReceiptHelperControlTests`; every distinct per-file, per-JSON,
structure, markdown, link and needle negative control stays in its class with
its unchanged refusal message. `ci/test_standalone_gate.py` shrinks by 1,005
lines (19,748 to 18,743 split lines) and the standalone gate mirror now
covers 134 checks (`python -B ci/test_standalone_gate.py` and `python -B -O
ci/test_standalone_gate.py`: 134/134 each).

Consolidated strict gate evidence: fresh Ninja Release configure (the S11,
S12 and S14 configuration-time guards ran: 65 command sources and 6 fixture
sources) and build, `ctest -N` 199 total / 12 `test_vc5*` / 6
`test_vc5_artifact_scan*`; full serial `ci/run_standalone.py`: 199
registered, 199 passed, 0 failed, 0 skipped, 2698.66 s, log SHA-256
`f391c520f733d4800013befa8b2fde14193174941b7349b007f162f07c433776`.
That serial receipt predates the forward-integration of main
`1858d465adfa8b030f4ed5763f4883689408128d`; after that merge a fresh
configure on this tree reports `ctest -N` 210 total / 12 `test_vc5*` / 6
`test_vc5_artifact_scan*` and all 157 REQUIRED names bound.
All 19 real-document mutations (one per S12-S32 family plus the S12/S14
configure-time helpers) turned the mapped class or helper red and were
restored byte-identically green. Two source mutants of the deduplicated
shared helper: the digest-check mutant turned the S30 class red (10
failures), while the size-check mutant is masked by the digest check (a
size change also changes the pinned SHA-256). Two further source mutants
of the shared `path_parts` and `normalize_file_bytes` checks turned
`SharedReceiptHelperControlTests` red. Privacy guard at commit and push
exit 0; frozen upstream unchanged. The consolidation is a review artifact:
internal test infrastructure only, no decoded-pixel, SDK product or SMPTE
VC-5 conformance claim. Independent Linux replay of this consolidated head
remains required.

### Guardrails timeout correction (2026-12-22)

The 2026-12-20 review of Draft #690 recorded the registered 60 s ceiling
for `standalone_gate_guardrails` as already reached or exceeded by the
measured native Windows runtime (60.06 s normal / 57.48 s optimized), so a
slow-host run could be killed as a failure with no gate defect behind it.
The registered ceiling is now 180 s in `CMakeLists.txt`, `validate_gate_guardrails`
in `ci/run_standalone.py` and the S9 mirror tests in
`ci/test_standalone_gate.py`; no test, assertion or coverage was removed.

Native Windows repetitions on this branch (Windows 11 x86_64, 16 logical
CPUs, CPython 3.12.10, MSVC 19.44, CMake 3.31.12, Ninja Release,
standalone ON, upstream OFF, CUDA OFF, external decode required): the
registered `ctest -R '^standalone_gate_guardrails$'` command passed six
times, 47.25 / 45.36 / 45.87 s before and 46.26 / 45.39 / 45.40 s after
the timeout change; the direct module `python -B ci/test_standalone_gate.py`
passed in 51.66 / 47.86 / 49.61 s and `python -B -O
ci/test_standalone_gate.py` in 49.09 / 48.92 / 47.52 s before the change
and 47.59 / 47.02 s after it (128/128 OK in each run). The slowest measured
runtime including the earlier receipt is 60.06 s, so 180 s is a bounded
ceiling of about 3x that value, while the rejected 60 s ceiling left no
headroom for the 60.06 s observation. The fresh strict serial gate on the
exact final head is recorded on the pull request; the host-specific gate
log and build directory stay outside the repository.

## Windows file admission assessment for the artifact scan

The [#861](https://github.com/louis-0hrs/HyperCine/pull/861) Windows file
admission assessment covers the inspector's bounded reader. The sibling
`tools/vc5_artifact_scan.py` admits its root and entries differently: the root
and each entry are classified with `os.lstat`/`os.fstat`, and an entry is
opened only after the regular-file check. The existing POSIX-side contract
tests already cover a directory entry, a symlink entry, missing/file/symlink
roots and a context-directory refusal; they run no device root, and the three
`ENTRY_UNAVAILABLE` raise sites had no control. A Windows x86_64,
CPython 3.12.10, CPU-only assessment measured:

- **Device roots.** `os.devnull` (`nul`) and `CON` are refused
  `ROOT_UNAVAILABLE` without reading on Windows; `/dev/null` behaves the same
  on POSIX. The CLI returns the fixed `{"error":"SCAN_REFUSED"}` with exit 2
  for `--root` set to the device.
- **Context directory.** The scanner uses the inspector's `read_bounded` for
  `--context`. On POSIX, if `os.open` succeeds on a directory, `fstat` identifies
  it before `os.fdopen` runs. On Windows, if `os.open` raises `PermissionError`
  or `FileNotFoundError`, the reader checks `os.path.isdir`. In either case
  the reader rejects a confirmed directory with `REGULAR_FILE_REQUIRED`.
  The scanner returns `SCAN_REFUSED` and exit 2 without echoing the path.
- **Entry failures.** Injected `PermissionError` or `OSError` from `os.lstat`,
  `os.open` (the Windows sharing-violation shape), or the read is folded into
  `ENTRY_UNAVAILABLE`; the opened descriptor is closed on the read-failure
  path, and the CLI prints the fixed refusal without the entry name or path.
- **Links.** A symlink entry is refused `SYMLINK_ENTRY` where the host can
  create one. On Windows a junction is not an `S_IFLNK` in `lstat`: a junction
  entry is refused `NONREGULAR_ENTRY`, and a junction root is admitted (the
  scan of the junction equals the scan of its target), whereas a POSIX symlink
  root is refused `ROOT_UNAVAILABLE`. The junction root admission is measured
  and bound by a Windows-only control, not a production change; the root
  remains a static caller-owned directory as stated above.

No production code changed. Six disposable source mutants each turned one new
control red and were restored byte-identically: re-raise from the `os.open`
refusal site, re-raise from the read refusal site, drop the `finally` close,
drop `OSError` from the CLI refusal catch, refuse a junction root, and
reclassify a junction entry as `SYMLINK_ENTRY`. The scanner contract now runs
23 tests in normal and optimized Python; the 17 registered scanner mutations
and their counts are unchanged.
