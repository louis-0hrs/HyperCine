<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Bounded FilmScan3 corpus read (#364)

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364), the
`validate_filmscan3.py::compare_run` entry of the **Related unbounded readers**
row in [the safety continuation](../SAFETY_CONTINUATION_20261112.md).
Baseline main: `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea` (10 December 2026).
Scope: `tests/validate_filmscan3.py`, one new test module, two new CTest
registrations, two `REQUIRED` entries and this document.

## What was wrong

`compare_run()` read the corpus sample with `read_bytes()` in two places and
only then compared it against the manifest:

- the metadata-injection source (`SDK original before metadata injection`);
- the per-frame original (`original SDK sample`).

Both bytes sequences were allocated in full before
`gate.verify_bytes(..., frame['sdk_sha256'], frame['sdk_byte_length'], ...)`
ran. A file that grew after the manifest was verified was loaded before it was
refused, and a truncated file was refused by the digest only after its short
content had been read. The pins were fixed; the read was not bounded by them.

## What is now true

`read_extent()` reads a pinned corpus sample within the extent its manifest
declared:

- the path is opened once, so the length that is checked belongs to the open
  descriptor;
- legitimate short reads are accumulated in chunks of at most 1 MiB;
- a file shorter or longer than its pin is refused before any byte is returned;
- after the admitted extent exactly one probe byte is read, and its result is
  never returned, so a file that grew after the length check is refused;
- the digest is compared over exactly the bytes that were accepted, through the
  existing `gate.verify_bytes`, so the mismatch message is unchanged;
- an invalid extent is refused before the path is opened.

Both `compare_run()` corpus reads use the helper. No SHA pin, CLI flag, trace
field, report field, control outcome or exit code changed. Inputs the probe or
the encoder produced in this run, and the FFmpeg decode output, are still read
whole: they are data produced by the test itself, not the pinned corpus samples
this row names. `tests/validate_filmscan3_geometry.py` and
`test_upstream_off_contract.py::_archive_references` remain untouched here.

## Controls

All controls are corpus-free and deterministic; none needs the private corpus,
an original SDK build or a decoder.

- an exact extent is accepted and the digest covers the bytes returned;
- short reads are accumulated, both with a 5-byte chunk budget and through a
  stream that returns at most 3 bytes per read;
- a file shorter than its pin is refused;
- a file longer than its pin is refused, for one trailing byte and for a whole
  extra sample;
- a file truncated after the length check is refused as a short read;
- a file that grew after the length check is refused, and the extra byte is
  never returned;
- a same-size tamper is still refused by the digest;
- an invalid extent (0, -1, 2^64) is refused before the path is opened;
- mutation controls on a disposable copy: dropping the growth probe makes the
  grown sample accepted unchanged, and dropping the short-read check changes
  the refusal to a digest mismatch. Both mutants are caught.

## Executed here

Windows 11 `10.0.26100` AMD64, Visual Studio 17 2022 x64, CMake 3.31.12,
Python 3.12.10, CPU-only; CUDA, Metal and Vulkan off; external decode required.
Fresh configure at a short build path: `HYPERCINE_BUILD_STANDALONE=ON`,
`HYPERCINE_BUILD_UPSTREAM=OFF`, `HYPERCINE_BUILD_TESTS=ON`,
`HYPERCINE_BUILD_BENCHMARKS=OFF`, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`.

- `tests/test_validate_filmscan3_bounded.py`: 10 passed in normal and 10 in
  optimized Python.
- `tests/test_filmscan3_report_provenance.py`: 12 passed after the change, so
  the module the validator is imported from still loads and runs.
- `ci/test_standalone_gate.py`: 46 passed in normal and 46 in optimized mode,
  so the added `REQUIRED` entries do not disturb the gate's inventory checks.
- This configure registers 175 tests. A detached checkout of protected `main`
  `a627ca3` with the same options registered 173; the only name-list
  difference is `filmscan3_bounded_corpus_read` and
  `filmscan3_bounded_corpus_read_optimized`.

- Complete serial CTest at that configure: **175 registered, 175 passed,
  0 failed, 0 not run**, 1836.34 s. Both new tests executed and are in
  `REQUIRED`, so a dropped registration now fails the gate instead of
  disappearing silently.

## Limits

The private corpus is not reachable from this host (`HYPERCINE_GOLDEN_DIR` is
defined but its directory is absent), so `compare_run()` itself was not
executed here and no real corpus replay, decoded pixel, PSNR or oracle result
is claimed. This is a reader-integrity correction, not evidence about decoded
pixels, GoPro compatibility or SMPTE VC-5 conformance. Frozen `upstream/` is
unchanged.
