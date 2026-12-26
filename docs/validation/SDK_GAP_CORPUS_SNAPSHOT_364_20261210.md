<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Snapshot-bound SDK gap corpus inputs (#364)

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364), the
`sdk_gap_corpus.py` entry of the **Related validator snapshot gaps** row in
[the safety continuation](../SAFETY_CONTINUATION_20261112.md).
Baseline main: `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea` (10 December 2026).
Scope: `tools/sdk_gap_corpus.py`, its new corpus-free test module, two CTest
registrations and this document.

## What was wrong

`main()` verified each retained source artifact and then consumed a second
read of the same path:

- `require_pinned(base/'manifest.json', ...)` hashed the manifest through one
  open, and `(base/'manifest.json').read_text()` parsed it through a fresh
  path resolution. A file replaced between the two was parsed although its
  bytes had never been verified.
- For each of the 16 archetypes, `require_pinned(path, ...)` hashed the file
  through one open and `path.read_bytes()` loaded it through a second one. The
  same replacement race applied, and the load was not bounded by the pinned
  length: a file that grew after the check was read in full.

The row recorded this explicitly: the bounded implementation of
`require_pinned` alone does not bind a caller's later read.

## What is now true

`read_verified()`, `load_source_manifest()` and `load_archetype()` reuse the
reviewed snapshot helpers of `tools/verify_windows_sdk_corpus.py`:

- the manifest and every archetype are consumed from the one open whose
  SHA-256 is checked against the transfer index; there is no second read and
  no separate path resolution, so the parsed and hashed bytes are identical;
- the archetype is matched to exactly one path, and its manifest pin must
  agree with the transfer index before the file is opened;
- the consumed extent is the pinned length, read in bounded chunks with
  short-read accumulation and one probe byte past the extent, so growth after
  the descriptor stat is refused rather than read;
- a missing, non-regular, replaced, grown or over-budget artifact and an
  ambiguous archetype match are a `SystemExit` refusal with a label, not a
  traceback and not a partial result;
- the manifest is parsed only after that check, and invalid UTF-8 or JSON is
  refused.

Everything else is unchanged: the pinned provenance SHA-256, the 16
archetypes and their order, the four profiles, the two generated sequence
kinds, the packet tags, the report fields and the CLI flags. The generated
packet and input reads later in `main()` are this run's own output, not
retained evidence, and keep their existing handling.

## Controls

`tests/test_sdk_gap_corpus_snapshot.py` builds every fixture itself; no
private corpus, SDK binary or encoder is needed:

- the manifest is parsed from the only read whose index SHA-256 is checked,
  even when a second read would return different bytes;
- a same-size replacement between the index hash and the consumption read is
  refused before JSON parsing;
- archetype growth after the descriptor stat stops at one probe byte and is
  refused; an archetype already over its pinned length is refused without any
  read; a directory in place of an artifact is refused;
- a manifest pin that disagrees with the transfer index is refused without
  opening the file;
- mutation controls: restoring the verify-then-read shape parses the
  same-size replacement, and dropping the manifest/index agreement check
  accepts the disagreeing pin.

## Tests

Windows 11 `10.0.26100` AMD64, Visual Studio 17 2022 Build Tools,
MSVC through `vcvars64.bat`, Ninja, CMake 3.31.12, Python 3.12.10,
CPU-only; CUDA/Metal/Vulkan off; external decode required (`ffmpeg` and
`ffprobe` 9.0.2).

- `tests/test_sdk_gap_corpus_snapshot.py`: 8 passed normal, 8 passed `-O`.
- Neighbouring contract modules: `test_windows_sdk_snapshots.py` 25 passed
  (6 environment-dependent skips), `test_windows_sdk_corpus.py` 24 passed.
- `ci/test_standalone_gate.py`: 46 passed.
- Fresh strict standalone configure registers **175** tests; a detached
  `main` `a627ca3` configure with the same options registers 173, the only
  name-list difference being the two new registrations.
- Complete serial standalone gate `ci/run_standalone.py --system Windows
  --machine x86_64`: **175 registered / 175 passed / 0 failed / 0 skipped /
  0 not run**, 1924.92 s. `scalar_original_stage_replay=NOT_RUN`, which is
  the separate original scalar corpus, not a result here.
- Mutation controls: restoring the verify-then-read shape parses the
  same-size replacement, and dropping the manifest/index agreement check
  accepts the disagreeing pin; the unmutated module refuses both.

No result above is a decode, capture, GoPro or conformance measurement: the
private corpus is unreachable in this lane.

## Boundaries

The private corpus is not reachable in this lane, so these controls are
source/contract evidence only: no SDK capture, decoded-pixel, GoPro
interoperability, SMPTE VC-5 conformance, native GPU or performance result
is claimed. Frozen `upstream/` is unchanged
(`837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`). The test results are recorded
for the exact head that is handed off.
