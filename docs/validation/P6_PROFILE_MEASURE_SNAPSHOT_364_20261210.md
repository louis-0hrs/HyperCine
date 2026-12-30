<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# P6 profile-measurement snapshot binding (#364)

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364).
Baseline main: `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea` (10 December 2026).
Scope: `tools/p6_profile_measure.py`, its existing test module, two CTest
registrations, `REQUIRED` in `ci/run_standalone.py`, this document.

## What was wrong

The six-profile measurement compared the tables the SDK wrote against the
SDK-free calculator, but it read its own corpus evidence without the binding
[the Windows corpus snapshot contract](../SDK_EVIDENCE_SNAPSHOTS_374.md)
requires of every caller:

- `measure()` parsed `TRANSFER_SHA256.tsv` with `read_text()` and only
  afterwards computed `sha(index)` for the report. The digest that the report
  published therefore described a second read of the path, not the records that
  were compared, and nothing bounded either read.
- Each `manifest.json` was parsed from a `read_text()` that was never checked
  against the corpus inventory at all. The manifest's per-frame tables are
  compared with the calculator's, so an unindexed or replaced manifest could
  produce comparisons reported as measurements of the pinned corpus.
- Each `sdk.cfhd` packet was read with an unbounded `read_bytes()` and only then
  compared with its pinned length and SHA-256. A packet that grows after the
  index was accepted is allocated in full before it is refused.
- The packet's relative name was derived from
  `str((frames_dir / ...).relative_to(root))`. On Windows — the only platform
  this original-SDK tool targets — that name carries `\` separators while the
  transfer index uses `/`, so the inventory lookup raised `KeyError` and the
  tool died with a traceback instead of its promised fail-closed verdict.

`docs/SDK_EVIDENCE_SNAPSHOTS_374.md` requires reference manifests, traces,
packets and transfer indexes to be interpreted from hash-bound bounded
snapshots. The two P6 replay gates are corrected on
[Draft #470](https://github.com/louis-0hrs/HyperCine/pull/470); this tool is the
third P6 caller and had the same shape.

## What is now true

- `pinned_index()` returns the digest and the records of the one bounded read
  of the transfer index, so the digest in the report is the digest of the bytes
  that were parsed.
- `pinned_manifest()` parses a manifest from the bytes the corpus inventory
  pinned, bounded by `MAX_METADATA_BYTES`, and refuses an unindexed or
  replaced manifest before it is interpreted.
- `pinned_packet()` returns a packet only if it is exactly its pinned length and
  digest, bounded by `MAX_PACKET_BYTES`; the compared bytes are those read.
- Relative names are built as portable `/` paths, so an indexed artifact is
  found on Windows instead of raising `KeyError`, and a missing frame directory
  is a fail-closed verdict rather than a `StopIteration` traceback.

No CLI flag, report field or report schema changed. `inventory.index_sha256`
is the digest of the parsed index (the same value for an unchanged corpus), and
`entries`, `bytes`, the per-profile rows and the skip entries are unchanged. A
profile whose manifest is not in the transfer index is now reported as skipped
instead of being measured from an unindexed file; the transfer index is the
inventory that qualifies the corpus.

The tool still needs a private corpus to produce measurements. Absent that
corpus, this correction is a contract change with corpus-free controls and no
measurement result; it is not evidence about the six profiles, original-SDK
capture provenance, decoded pixels, GoPro compatibility or SMPTE VC-5
conformance.

## Controls

`tests/test_p6_profile_measure.py` builds its own small corpus in a temporary
directory: an index, one manifest and one packet. Its new
`P6ProfileSnapshotBinding` class is registered as
`p6_profile_measure_contract` and `p6_profile_measure_optimized`:

| Control | Weakening it defends against |
| --- | --- |
| index digest covers the parsed bytes | the report digesting a later read |
| index over its budget | the index read without its tool ceiling |
| manifest read only through its pin | a manifest parsed from an unindexed path |
| unindexed manifest refused | an absent pin treated as permission |
| packet read under its pinned length | the packet read with an unbounded `read_bytes()` |
| packet with a replaced digest refused | a same-length packet accepted without its SHA |
| measure reports the parsed index digest | the entry re-digesting the path for its report |

## Mutation controls

Each single-rule weakening was applied to `tools/p6_profile_measure.py`, run
through the suite, and restored byte-identically (SHA-256 `4b07f328…`). Every
one is caught:

| Mutant | Suite result |
| --- | --- |
| index parsed from a second read | 1 failed |
| index digest taken from a later read | 1 failed |
| manifest parsed without its pin | 2 failed |
| packet read without its pin | 2 failed |
| index budget widened to the packet budget | 1 failed |
| measure reports a later index digest | 1 failed |
| packet name derived from a host path | 1 error |

The host-path mutant is caught on Windows, where the native separator differs
from the index spelling; under POSIX the same source would produce an identical
name, so that arm describes Windows path semantics.

Existing controls were re-run unchanged and still pass:
`tests/test_p6_writer_parity.py` (54 tests, one skip),
`tests/test_p6_writer_trace.py` (9 tests) and `ci/test_standalone_gate.py`
(46 tests).

## Executed results

Environment: Windows 11 `10.0.26100` AMD64, Visual Studio 17 2022 x64,
CMake 3.31.12, Python 3.12, CPU-only.

| Run | Result |
| --- | --- |
| `tests/test_p6_profile_measure.py`, normal and `-O` | 15 passed each |
| Seven single-rule mutants above | 7 caught |
| Complete strict standalone CTest, serial `Release` | **175 registered, 175 passed, 0 skipped, 0 failed**, 1920.24 s |
| same tree, earlier serial run | 175 registered, 175 passed, 1907.65 s |

The two new entries are `p6_profile_measure_contract` (7.78 s) and
`p6_profile_measure_optimized` (5.72 s), and both are listed in `REQUIRED`, so
a dropped registration fails the gate. The configure is standalone on, upstream
off, external decode required, CUDA/Metal/Vulkan off, Visual Studio 17 2022 x64.
A detached checkout of protected `main` `a627ca3` in that same configure
registers **173** tests; comparing the two name lists, the only difference is
these two entries — none was removed or renamed.

The private corpus is not reachable from this host (`HYPERCINE_GOLDEN_DIR` is
defined but its directory is absent), so no profile measurement, no
`p6_six_profile_packets` replay and no `issue46_group_a_packet_tables` run was
executed here. Those gates remain **NOT_RUN**, not `PASS`.

## Limits

This is a reader-integrity correction for a measurement tool. It does not
qualify the corpus, the SDK as an oracle, the calculator, or any profile's
quality. The #46/#381 owners keep the corpus-bound measurement and the
interoperability verdicts; the transfer index remains the only inventory that
qualifies artifacts for this tool.

Frozen `upstream/` is unchanged, and no other lane's tool, workflow, budget or
registration was modified.
