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
| unsafe selectors | path validation regressing to a raw join |
| index parsed from the hashed snapshot | a pin check followed by a second read |
| index pin spelling | a partial or malformed pin being accepted |
| staged copies outside the source root | the child receiving a corpus path |
| exclusive staging | an existing staging directory being reused |
| staged names | a staged entry that is a path, or `.`/`..`, not a filename |
| staged digest re-check | a staged packet compared without its pin |
| `measure()` handoff | the real comparison entry passing corpus paths |
| `source_inputs()` handoff | the Windows gate returning corpus paths |

Each mutation below was applied to a scratch copy of the tool and run through
this suite; every one is caught, and the restored file was byte-identical:

| Mutant | Suite result |
| --- | --- |
| child receives `root/<input>` (gap gate) | 1 failed |
| verifier re-reads the path | 1 failed |
| index parsed from a later read | 1 failed |
| staged digest not re-checked | 1 failed |
| pinned length not enforced | 1 failed |
| staging accepts `.`/`..` | 1 error |
| child receives `root/<input>` (Windows gate) | 1 failed |

Existing controls were re-run unchanged and still pass:
`tests/test_p6_sdk_gap_gate.py`, `tests/test_p6_windows_sdk_gate.py`,
`tests/test_windows_sdk_snapshots.py`.

The staged-name control takes a backslash arm only on Windows: on POSIX a
backslash is an ordinary filename character, so that arm describes Windows
path semantics and is not asserted elsewhere.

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
