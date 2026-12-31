<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Bounded 1080p observation read (#364)

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364), the
`observe_ffmpeg_1080.py::bound` entry of the **Related unbounded readers** row
in [the safety continuation](../SAFETY_CONTINUATION_20261112.md).
Baseline main: `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea` (10 December 2026).
Scope: `tests/observe_ffmpeg_1080.py`, its existing test module, one new CTest
registration, two `REQUIRED` entries and this document.

## What was wrong

`bound()` checked `path.stat().st_size` and then called `path.read_bytes()`:

- the check and the read were separate path lookups, so a file that grew after
  the check was allocated in full before its digest was compared;
- a truncated file was refused only by the later length/digest comparison, after
  the remainder had been read;
- the end-of-experiment check that the original inputs did not change repeated
  the same unbounded `read_bytes()` on both pinned inputs.

The #120 harness pins one 900396-byte packet and one 8294400-byte source. The
pins were fixed; the read was not bounded by them.

## What is now true

- `artifact_bytes()` opens the path once and reads through that descriptor, so
  the size it checks belongs to the file it reads.
- `read_bounded()` accumulates legitimate short reads in chunks of at most
  1 MiB, stops at the admitted extent and then reads exactly one probe byte. A
  file that grew after the size check is refused, and the probe byte is never
  returned.
- `bound()` digests the bytes `artifact_bytes()` returned, so the SHA that is
  compared describes the bytes that were accepted.
- The end-of-experiment recheck uses the same bounded read.

No SHA pin, CLI flag, report field, control outcome or exit code changed.
`tool_identity()` (the decoder executables) and the decoder's own output are
still read whole: they are not the pinned corpus inputs this row names.

## Controls

All controls are corpus-free and deterministic; none needs the private corpus or
an original SDK.

- short reads are accumulated and accepted, and the digest still covers them;
- one byte beyond the admitted extent is refused;
- a file larger than its pin is refused before it is read;
- a file shorter than its pin is refused;
- a file that grew after the size check is refused (descriptor reports the
  pinned length, the producer supplies one extra byte);
- an invalid read budget is refused;
- the existing same-size tamper control still reports the digest mismatch.

## Executed here

Windows 11 `10.0.26100` AMD64, Visual Studio 17 2022 x64, CMake 3.31.12,
Python 3.12.10, CPU-only; CUDA, Metal and Vulkan off; external decode required.

- `tests/test_observe_ffmpeg_1080.py`: 21 passed in normal and 21 in
  optimized Python.
- Three mutants of the new reader were applied to a disposable copy and run
  through that module: dropping the one-byte growth probe, reading only one
  chunk, and restoring the original stat-then-`read_bytes()` shape. Each was
  caught, and the working module was restored byte-identically.
- `ci/test_standalone_gate.py`: 46 passed in normal and 46 in optimized mode,
  so the added `REQUIRED` entries do not disturb the gate's own inventory
  checks.
- Fresh configure with these options registers 174 tests. A detached checkout
  of protected `main` `a627ca3` with the same options registers 173; the only
  name-list difference is `independent_ffmpeg_1080_optimized`.

- Complete strict standalone serial CTest at a short build path:
  **174 registered, 174 passed, 0 skipped, 0 failed**, 1905.06 s.
  `independent_ffmpeg_1080_contract` and
  `independent_ffmpeg_1080_optimized` both executed and are in `REQUIRED`, so
  a dropped registration now fails the gate instead of disappearing silently.

The first configure used a build directory under the deep worktree path. There
`test_scheduler_t5_publish_after_stop_144` could not be built at all
(MSB3491, the target's object path exceeds the Windows 260-character limit),
so four unrelated scheduler tests reported `Not Run` in that run. The same
configure placed at a short build path builds that target and runs it; the
complete serial suite below is from that configure. This is a host path-length
boundary, not a source or gate change, and it is reported rather than hidden.

## Limits

The private corpus is not reachable from this host (`HYPERCINE_GOLDEN_DIR` is
defined but its directory is absent), so no real FFmpeg observation, pixel,
PSNR or oracle result is claimed. The `observe_ffmpeg_1080` experiment itself
was not executed here; its report state remains `BLOCKED` by design. This is a
reader-integrity correction, not evidence about decoded pixels, GoPro
compatibility or SMPTE VC-5 conformance. Frozen `upstream/` is unchanged.
