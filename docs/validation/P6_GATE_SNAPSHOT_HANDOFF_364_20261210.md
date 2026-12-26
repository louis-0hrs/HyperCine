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
  selector, `SystemExit` for a length or digest mismatch) and is now implemented
  on that same snapshot.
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
allocation of that size. The tool's own ceiling (`MAX_ARTIFACT_BYTES`, 128 MiB)
now decides admissibility, and it is checked in `_declared_pin()` before the
artifact is opened. The inventory pass (`verified()`) no longer materializes each
artifact: it streams the pinned bytes through `_hash_artifact()` and keeps only
the digest. One new control builds an index whose declared size is one byte over
the ceiling and asserts that both `verified_bytes()` and `verified()` refuse with
`artifact byte budget` while no read happens.

**2. Retention.** Staging still needs one session's inputs on disk while the
child reads them, but it is now admitted and released:

- `staging_directory()` takes the declared sizes, and `staging_budget()` refuses
  a request above `MAX_STAGING_BYTES` (1 GiB) or above the free space of the
  filesystem that would hold the directory, before anything is created.
- `release_staging()` drops the directory in a `finally` in `measure()` and in
  the Windows session loop, so the copies live only for the child's use. The
  observed peak is one session's declared inputs, at most 1 GiB; 120 frames of
  1920x1080 BGRA are 949 MiB, which is why the budget is not smaller.
- `source_inputs()` no longer caches the whole original sequence in memory: it
  keeps only the one 1920x1080 hold-ramp base frame it derives from, and reads
  each other pinned artifact once.
- `compare()` no longer accumulates every SDK packet of a frame sequence: each
  packet is consumed and re-read per frame, and the run's own emitted packets and
  `trace.json` are read under `MAX_PACKET_BYTES` / `MAX_METADATA_BYTES` instead
  of an unbounded `read_bytes()`.

Controls: a request one byte over the scratch budget, a boolean passed as a
size, and a simulated full filesystem are refused before the child is launched;
the measure handoff control now also asserts that the staging directory is gone
after the child returns.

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
