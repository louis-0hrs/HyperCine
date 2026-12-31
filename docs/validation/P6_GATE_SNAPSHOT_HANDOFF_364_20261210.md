<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# P6 replay-gate snapshot and child-handoff correction (#364)

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364).
Baseline main: `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea` (10 December 2026).
Scope: `tools/p6_sdk_gap_gate.py`, `tools/p6_windows_sdk_gate.py`, one new
corpus-free control module, two CTest registrations, this document.

## What was wrong

Both P6 replay gates verified a corpus artifact and then used it as a path.
`p6_sdk_gap_gate.measure()` digested an input and a packet with `sha_file()`,
compared `stat()` lengths, and then re-opened both paths for the packet parser;
it also read `manifest.json` and `packets/trace.tsv` again after their hashes had
been checked. The transfer index was pinned with one read (`sha_file()`) and then
parsed from a second (`load_transfer_index()`). The encoder child received
`root/<input>` for every frame, so the process that produces the compared
packets opened the corpus paths after those paths were verified.
`p6_windows_sdk_gate` had the same shape: `inventory()` pinned the index and
re-read it, `source_inputs()` verified an input and then called
`path.read_bytes()`, `compare()` verified a packet and then called
`path.read_bytes()`, and the child received `root/<input>` again.

A producer that replaces an artifact after verification therefore reached the
packet parser, the trace comparison, the input-derivation check or the child
process, while the report claimed the pinned object. This is the same class that
[the Windows corpus snapshot contract](../SDK_EVIDENCE_SNAPSHOTS_374.md) closed
for its own callers; its "Remaining work" section names these two gates as the
open case, and it explicitly requires the child-process handoff to be staged
rather than merely bounding a later `read_bytes()`.

## What is now true

- `verified_bytes()` returns the one bounded read whose declared length and
  SHA-256 are pinned, and it is what the gates consume. `verified()` keeps its
  previous public behaviour (a path, `ValueError` for an unsafe or unindexed
  selector, `SystemExit` for a length or digest mismatch). It streams each
  indexed artifact through the same bounded file reader and retains only
  the digest. A consumer that needs bytes uses `verified_bytes()` separately.
- `pinned_index()` parses the transfer index from the bytes whose SHA-256 it
  checked, so the pinned index and the parsed records are one object.
- `stage_bytes()` writes verified byte strings into a directory the run creates
  exclusively, refusing an existing destination and any entry that is a path
  rather than a filename. The encoder child receives those copies.
- `read_owned()` re-reads a staged packet copy with its pinned length and digest
  before the comparison, so the compared bytes are still proven to be the pinned
  bytes without holding a whole profile's packets in memory.
- `p6_windows_sdk_gate.source_inputs()` returns the staged copies it used, and
  `compare()` passes them to the child. The derived hold-ramp input is built from
  the pinned original snapshot, not from a re-opened file.
- A declared pin can never become the read budget: the tool ceiling is checked
  before an artifact is opened, and the inventory pass streams instead of
  allocating. See the review follow-up below for the retention policy.

No CLI flag, report field or report schema changed. `main()` still reports
`status`, `matched`, `requested` and the per-frame rows as before.

## Controls

`tests/test_p6_sdk_snapshot.py` is corpus-free and registered as
`p6_sdk_snapshot_contract` and `p6_sdk_snapshot_optimized`. It builds its own
small trees and changes a file inside the read seam, so the replacement lands
after the verified read and before consumption:

| Control | Weakening it defends against |
| --- | --- |
| replacement during the call | the verifier re-opening the path |
| declared pin length | a snapshot that is not bounded to its pinned length |
| declared pin above the tool budget | a transient index authorizing its own allocation |
| unsafe selectors | path validation regressing to a raw join |
| index parsed from the hashed snapshot | a pin check followed by a second read |
| index pin spelling | a partial or malformed pin being accepted |
| inventory pass streams | the inventory hashing every artifact into memory |
| staged copies outside the source root | the child receiving a corpus path |
| exclusive staging | an existing staging directory being reused |
| scratch budget | a session staging more than the scratch budget |
| free-space admission | staging into a filesystem that cannot hold it |
| admission before launch | a refused session still launching the child |
| staged inputs released | staged copies outliving the child |
| staged names | a staged entry that is a path, or `.`/`..`, not a filename |
| staged digest re-check | a staged packet compared without its pin |
| emitted output bound | the run's own writer output read as a whole file |
| hold-ramp base reuse | the base frame re-hashed per amplitude |
| `measure()` handoff | the real comparison entry passing corpus paths |
| `source_inputs()` handoff | the Windows gate returning corpus paths |

Each mutation below was applied to a scratch copy of the tool and run through
this suite; every one is caught, and the restored file was byte-identical in
both tools (`p6_sdk_gap_gate.py` `33b71492…`, `p6_windows_sdk_gate.py`
`7172b3a4…`):

| Mutant | Suite result |
| --- | --- |
| child receives `root/<input>` (gap gate) | 1 failed |
| verifier re-reads the path | 1 failed |
| index parsed from a later read | 1 failed |
| staged digest not re-checked | 1 failed |
| pinned length not enforced | 1 failed |
| staging accepts `.`/`..` | 1 error |
| child receives `root/<input>` (Windows gate) | 1 failed |
| declared-pin budget not enforced | 2 failed |
| inventory allocates each artifact | 1 failed |
| scratch budget not enforced | 1 failed |
| free space not checked | 3 failed |
| staged inputs not released | 1 failed |
| emitted output read unbounded | 1 failed |
| hold-ramp base re-read per amplitude | 1 failed |

Existing controls were re-run unchanged and still pass:
`tests/test_p6_sdk_gap_gate.py`, `tests/test_p6_windows_sdk_gate.py`,
`tests/test_windows_sdk_snapshots.py`.

The staged-name control takes a backslash arm only on Windows: on POSIX a
backslash is an ordinary filename character, so that arm describes Windows
path semantics and is not asserted elsewhere.

## Review follow-up (10 December 2026)

The independent review of this Draft named three blockers. All three are
addressed here.

**1. The declared pin was the read budget.** `_pinned_snapshot()` passed
`max(1, size)` as the read budget, and `parse_transfer_index()` accepts up to
twenty decimal digits for a size field, so a transient index could authorize an
allocation of that size. The tool's `class_budget()` sets the ceiling at
4 MiB for `manifest.json` and `trace.tsv` and 128 MiB for other indexed
artifacts. Both `verified()` and `verified_bytes()` check it in `_declared_pin()`
before opening the artifact and pass the same ceiling to the reader.
The inventory pass (`verified()`) no longer materializes each
artifact: it streams the pinned bytes through `_hash_artifact()` and keeps only
the digest. One new control builds an index whose declared size is one byte over
the ceiling and asserts that both `verified_bytes()` and `verified()` refuse with
`artifact byte budget` while no read happens.

**2. Retention.** For one session both gates allow up to 1 GiB of declared
BGRA input. The gap gate also stages original packet copies and allows up
to 256 MiB for them. Unused capacity in one class never extends the other.

| Gate | Bytes counted by `staging_budget()` | Cleanup after successful staging |
| --- | --- | --- |
| Windows groups | BGRA inputs | Windows session loop after `compare()` |
| SDK gaps | BGRA inputs and original SDK packet copies | `measure()` after the comparison |

The [Linux review](https://github.com/louis-0hrs/HyperCine/pull/845#pullrequestreview-6558008393)
showed that the previous shared 1 GiB cap rejected every recorded HD session.
The 120 frames of 1920×1080 BGRA account for 995,328,000 bytes. The
[public report](../SDK_GAP_PARITY_46.json) supplies the 480 packet lengths.

| Profile | SDK packet bytes | Total staged bytes |
| --- | ---: | ---: |
| Low | 95,866,084 | 1,091,194,084 |
| Medium | 106,660,972 | 1,101,988,972 |
| High | 137,802,148 | 1,133,130,148 |
| FilmScan 1 | 181,855,216 | 1,177,183,216 |

The separate packet allowance covers the largest recorded total for packets
while keeping the combined ceiling at 1,342,177,280 bytes. This is a staging
limit for the existing gate. A different sequence can still exceed it.
`staging_directory()` checks both classes, their sum and the current free
space before creating the directory. This check reserves
no space. The ceiling excludes filesystem overhead, encoder outputs, reports
and memory. It gives no bound on total disk use or measured peak usage.
The Windows derivation caches one original hold-ramp base frame. The Windows
comparison reads and verifies the SDK packet again for each frame.

Controls build manifests and traces from those lengths, exercise `measure()`
with one byte too little free space and then exactly enough, and stop at
the first frame read. No private inputs, SDK or real encoder are needed.
Separate cases check each class at the limit, one byte over and with invalid
sizes. A failed admission leaves earlier evidence alone.

**3. Exact CTest totals.** The previous receipt said "105 registered, 104 passed,
1 skipped, 1 failed", which does not add up. At this head a **freshly
configured** SDK-free tree (standalone on, upstream off, external decode
required, CUDA/Metal/Vulkan off, Visual Studio 17 2022 x64) registers **175**
tests, and its strict serial Release run on 10 December 2026 was **175
registered, 175 passed, 0 skipped, 0 failed** in 1870.82 s.

The 105-test inventory is the shared `build` tree, configured with upstream on,
standalone off and external decode off; its 104/1/0 split is real for that
configure and is not this tree's. `standalone_sdk_decode_3_packets` and
`upstream_off_configure_contract` are registered **only** in that
non-standalone tree: neither exists in a standalone configure, so the 105
figure cannot describe one. `build-issue303` carries the standalone options but
reports only 173 registrations because it was configured before the two new
snapshot tests; reconfigure before taking an inventory. A stale configure
under-reports its own test count, so a receipt has to name the configure it
measured.

`upstream_off_configure_contract` is not a source failure either way: in a bare
shell its nested configure reports `No CMAKE_C_COMPILER could be found`, and
with the MSVC Build Tools on `PATH` it passes at this head in 143.18 s.

## Follow-up to the independent review (30 December 2026)

The [review of #470](https://github.com/louis-0hrs/HyperCine/pull/470#pullrequestreview-6278621832)
identified two remaining gaps. The Windows gate now releases its exclusively
created staging directory if preparation fails partway through, including
on a pin mismatch that raises `SystemExit`. After a successful handoff the
session loop owns cleanup. If removal itself fails during preparation, the
gate warns that partial inputs may remain and propagates the original error.
Both gates also release their staged copies when
an encoder exits with an error. Encoder output directories remain available
for diagnosis.

Both comparisons use `output_bytes()` for a nonempty regular file in the
encoder's output directory. The reader opens the child directory and file
relative to their parent and applies the 4 MiB trace limit and 128 MiB
per-packet limit before parsing. The Windows comparison already had these
limits. The gap comparison previously read the entire trace and each packet.
Synthetic controls reduce the limits to exact fixture sizes and then add one
byte to each artifact separately. A trailing space keeps the trace valid JSON.

The [overlapping #474 review](https://github.com/louis-0hrs/HyperCine/pull/474#pullrequestreview-6283457514)
requested one implementation. The existing controls cover replacements after
the verified read, tool budgets, detached copies and both handoffs. Additional
cases cover equal-length replacement before the read, manifest disagreement,
the exact BGRA values of a 50 percent ramp and a correctly pinned ramp with
one incorrectly derived component. A child process checks for both inputs
before deliberately returning a nonzero exit code.

The strict standalone runner now requires both P6 snapshot commands.
It checks the interpreter, script, `-B` and the optimized variant's `-O`,
labels, timeout and execution properties. Missing, disabled, redirected or
inverted tests fail before execution. The standalone runner's own controls
exercise both POSIX and Windows command layouts.

Run the six focused CTests in a freshly configured standalone build.

```sh
ctest --test-dir build -C Release -R '^(windows_sdk_snapshot_(contract|optimized)|p6_sdk_snapshot_(contract|optimized)|p6_sdk_gap_negative_controls|p6_windows_sdk_gate_contract)$' --output-on-failure
```

The two P6 snapshot commands alone match `^p6_sdk_snapshot_(contract|optimized)$`.
The 10 December totals above describe that earlier Windows build only.

## Limits

This is a validation-tool snapshot and handoff property. It does not establish
original-SDK capture provenance, decoded-pixel correctness, GoPro compatibility,
CUDA/Metal/Vulkan support, encoder packet parity, SMPTE VC-5 conformance or
release readiness, and it does not qualify the SDK as an oracle. The gates still
need a private corpus to produce parity evidence; without one they report
`SKIP`/not configured, which is never a `PASS`. `upstream/` is unchanged.
The safety acceptance index that lists this row as open is itself still an
unmerged Draft ([#453](https://github.com/louis-0hrs/HyperCine/pull/453)); its
owner has to re-derive that row against this change rather than have it edited
here.
