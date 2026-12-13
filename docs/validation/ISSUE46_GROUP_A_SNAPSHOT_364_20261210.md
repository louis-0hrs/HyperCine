<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Bounded Group A verifier snapshots (#364)

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364), the
`verify_issue46_group_a.py` entry of the **Related validator snapshot gaps** row
in [the safety continuation](../SAFETY_CONTINUATION_20261112.md).
Baseline main: `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea` (10 December 2026).
Integration base after independent review:
`3d35b04baf4cb2988f02d68b78f852e4a9ed4e89`, including #484.
Scope: `tools/verify_issue46_group_a.py`, its existing corpus-free test module
and this document.

## What was wrong

`main()` verified one open of a retained artifact and then interpreted a second
one:

- `digest(TRANSFER_SHA256.tsv)` opened and hashed the transfer index and
  `transfer.read_text()` opened it again to parse it. Records that were not in
  the hashed bytes could still be interpreted, and `digest()` had no byte
  budget, so an oversized index was hashed in full before the mismatch was
  reported.
- For each of the 606 inventory entries, `path.stat().st_size` was compared
  with the pinned length and `digest(path)` then opened the path again. The
  stat is not a read bound: a file that grew after the observation was hashed
  in full, and the length that was checked did not belong to the file that was
  read.
- `manifest_path.read_text()` read the manifest without a budget, and the
  report hashed a second read (`digest(manifest_path)`), so the reported
  SHA-256 did not necessarily belong to the bytes that were parsed.

A missing or non-regular index also echoed its absolute corpus path in the
`FAIL:` message, which is a private location in an otherwise public verdict.

## What is now true

`read_snapshot()`, `load_transfer()`, `load_manifest()` and `verify_artifact()`
reuse the reviewed snapshot helpers of `tools/verify_windows_sdk_corpus.py`
instead of duplicating a reader:

- each inventory verification uses a single bounded open without following a
  link, relative to retained directory handles;
- that one open admits the extent: the descriptor must be a regular file, its
  size must be within the budget (8 MiB index, 4 MiB metadata, 128 MiB
  artifact) and, where the index pins a length, exactly that length;
- the bytes are read in 64 KiB chunks with a remaining budget per read and one
  probe byte past the extent that is never returned, so growth after the
  `fstat` is refused rather than read;
- legitimate short reads are accumulated and only an empty read ends the file;
- the transfer index is parsed from the bytes whose pinned provenance SHA-256
  was checked. The manifest consumer separately rechecks its own snapshot
  against the index's pinned length and SHA-256, then parses and reports those
  exact verified bytes; the earlier inventory pass cannot authorize a different
  manifest snapshot;
- a retained-file refusal is a `FAIL:` verdict with exit code 1, not a traceback
  or a partial pass, and the verdict names no host path.

The probe binary is produced by this run rather than pinned by the index, and
it stays named as a boundary. Everything else is unchanged: the pinned
provenance SHA-256, the 606-record inventory, the four profiles, 120 frames per
sequence, the 480-frame replay, the `carry_state` chain, the 36-entry
`quant`/`scale` tables, the report fields, the CLI flags and the exit codes.

## What the old reader cost

A 512 MiB `TRANSFER_SHA256.tsv` in an otherwise well-formed corpus, three runs
each:

| Reader | Verdict | Elapsed (best of three) |
| --- | --- | --- |
| base `a627ca3` | `transfer index provenance SHA-256 mismatch` | **1.09 s** (1.11 / 1.09 / 1.11) |
| current | `transfer index is missing, changed or exceeds its read budget` | **0.40 s** (0.41 / 0.40 / 0.43) |
| interpreter floor, empty corpus | `transfer index is missing, changed or exceeds its read budget` | **0.38 s** (0.38 / 0.42 / 0.43) |

The base reader spends about 0.7 s beyond the interpreter floor, i.e. it reads
and hashes the whole file before refusing it. The current reader is at the
floor: it refuses the file at the open and reads no payload byte.

## Controls

`tests/test_issue46_group_a_verifier.py` is corpus-free, deterministic and
configure-free; no CMake target, private corpus, SDK build or GPU is needed.

- an index over the read budget is refused before it is read, and the verdict
  names no host path;
- a directory in place of the transfer index is refused as a verdict: the
  regular-file check belongs to the opened descriptor, while the base reader
  checked the path separately and echoed that absolute path in its message;
- the transfer index is parsed from the bytes that were verified: a fixture
  whose second read would return different records yields the first read's
  records, and exactly one read happens;
- the manifest is parsed and hashed from one read: the returned SHA-256 belongs
  to the returned object, and only one read happens;
- an artifact longer than its pinned length is refused, an artifact at its
  pinned length with its pinned SHA-256 is accepted, a SHA-256 mismatch is
  refused, and a directory in place of an artifact is refused;
- two source mutants, each losing exactly its own control:
  - parsing the transfer index from a second, unverified read returns the
    swapped records (`transfer index is parsed from the verified bytes` lost);
  - dropping `exact=size` from the artifact hash accepts the over-length file
    (`artifact must match its pinned length` lost).

## Original #481 verification

The following Windows results describe original head
`5a8bded3c0a342892104a5982953baf1a686eb84`, before the integration correction
below; they are not results for that correction.

Windows 11 `10.0.26100` AMD64, Visual Studio 17 2022 x64, CMake 3.31.12,
Python 3.12.10, real FFmpeg/ffprobe; CUDA, Metal and Vulkan off.

- `tests/test_issue46_group_a_verifier.py` executed directly: **26 passed** in
  normal Python and **26 passed** under `-O`, 18 of them pre-existing.
- The registered `issue46_group_a_verifier_contract` entry belongs to the
  quality-state-only configure. That tree registers **47** tests and this run
  was **47/47 passed, 0 failed**, 165.66 s, which includes
  `issue46_group_a_verifier_contract` itself (8.76 s for the three
  `quality;oracle-contract` entries run together).
- A fresh strict standalone configure at a short build path with
  `HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_UPSTREAM=OFF`,
  `HYPERCINE_BUILD_TESTS=ON`, `HYPERCINE_BUILD_BENCHMARKS=OFF` and
  `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` registers **173** tests and completes
  **173/173 passed, 0 failed**, 1882.66 s, exit 0. That configure does not
  register the quality-state-only entries, so its count is not claimed as a
  contract execution: the contract ran in the tree above.
- `ci/test_standalone_gate.py`: **46 passed** in normal Python and **46 passed**
  under `-O`. The registration inventory is unchanged because this change adds
  no `REQUIRED` entry.
- CLI verdicts on disposable synthetic corpora: a missing index, a directory
  index and a wrong provenance each exit **1** with a `FAIL:` line, no
  traceback and no host path.

## Integration correction

Independent review found that the original bounded `load_manifest(root)`
reported the digest of its parsed bytes without comparing those bytes to the
transfer-index entry. Its earlier inventory check was therefore insufficient
to establish the consumed manifest's identity.

`load_manifest(root, records)` now calls the existing
`verify_windows_sdk_corpus.read_verified` with the metadata budget. The helper
checks the manifest's index entry, exact length and SHA-256 before JSON parsing;
the returned object and the report digest both come from those verified bytes.
`main()` passes the same records parsed from the verified transfer index. The
bounded index and artifact inventory work from #481 remains intact.

The existing one-snapshot control now supplies a real index pin. Two additional
unit tests cover an accepted matching pin, refused digest/length/missing pins
before parsing, and the positive `main()` report path with one synthetic frame
per profile and a mocked probe. They require no private corpus or SDK binary.

Local integration verification: Linux x86_64, GCC 14.2.0, Python 3.12.16 and
CMake 3.31.6. The Group A module passes **28/28** in normal Python and **28/28**
under `-O`. A fresh quality-state-only Release build passes the full **47/47**
CTest suite, including `issue46_group_a_verifier_contract`, with zero failures
or skips in **3.22 s**. A separate fresh strict standalone Release build with
upstream and GPU backends disabled and external decode required passes the
full **175/175** gate, with zero failures or skips in **200.85 s**. Both builds
and CTest runs use at most two parallel jobs. The standalone inventory does not
include the Group A contract, so its execution is established by the separate
quality-state suite. The optional original scalar corpus remains `NOT_RUN`.

## Boundaries

The private Group A corpus is not reachable from this host, so
`issue46_group_a_packet_tables` was not executed and no packet-table replay,
SDK comparison, GoPro interoperability, decoded pixel, SMPTE VC-5 conformance,
native GPU or performance result is claimed. The controls use synthetic
fixtures, and the mutation controls are source mutants rather than a real
corpus replay. The source-input snapshot correction in `sdk_gap_corpus.py` is
integrated separately through #484. The remaining quality-state and
output-receipt changes from #463 are not declared superseded by this correction. No
macOS/Metal or #46 qualification is claimed, and #46's existing Drafts are not
touched. Frozen `upstream/` is unchanged.
