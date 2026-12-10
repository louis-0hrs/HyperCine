# Issue #364 — bounded reads in the 4K p10 geometry gate

Date: 2026-12-10
Lane: Linux x86_64 CPU/Python
Scope: `tests/validate_filmscan3_geometry.py` (the last unclaimed entry of the
**Related unbounded readers** row in `docs/SAFETY_CONTINUATION_20261112.md`)

## What was wrong

For each of the 19 frames the gate did all of this without a read bound:

| Read | Shape before |
| --- | --- |
| sample packet | `stem.with_suffix('.cfhd').read_bytes()` |
| metadata row | `json.loads(stem.with_suffix('.json').read_text())` |
| decoded frame | `decoded.stat().st_size` … `decoded.read_bytes()` |
| reference frame | `stem.with_suffix('.reference.yuv').read_bytes()` |
| input frame digest | `sha()` streaming in 1 MiB blocks, no cap |
| decoded sequence | `path.open('rb')`, a second resolution of the path |

The `stat()` is not a read bound. A decoded file that grew or was replaced
between that observation and the `read_bytes()` was loaded in full, so the
length that had just been compared with `3840*2160*4` did not belong to the
bytes that were hashed and compared. `sha()` had no cap at all, and
`verify_sequence()` opened the path again, so the extent it consumed was not
the extent anything had admitted.

## What is now true

One no-follow open per input; the extent is the one that opened descriptor
reports:

- `open_regular(path, what)` — `os.open` with `O_RDONLY | O_NOFOLLOW |
  O_NONBLOCK`, `os.fstat` on that descriptor, `S_ISREG` required before any
  wrap. A directory is refused by the descriptor check, not by
  `fdopen()`'s `IsADirectoryError`; a FIFO cannot block the open.
- `read_admitted(stream, size, maximum, what)` — refuses `size > maximum`,
  reads at most `size` in 64 KiB chunks, accumulates legitimate short reads,
  ends only on an empty read, and probes exactly one byte past the admitted
  extent. A file beyond its extent is refused, not interpreted from a prefix.
- `read_extent(path, maximum, what)` — the composition used by every caller.
- `verify_sequence_stream(stream, size, expected, frame_bytes)` — the sequence
  comparison on the descriptor that was admitted; `verify_sequence(path, …)`
  keeps the previous signature for the existing contract tests.

Budgets are the extents the gate already requires, not looser guesses:
`MAX_DECODED_BYTES` and `MAX_INPUT_BYTES` are exactly one 4K frame
(3840·2160·4 = 33 177 600 B), `MAX_SAMPLE_BYTES` is 32 MiB for one encoded
packet, `MAX_METADATA_BYTES` is 1 MiB for one JSON row.

The decoded frame digest is now `hashlib.sha256(decoded_bytes)`, i.e. the bytes
that were compared against the reference, instead of a second open of the path.

Unchanged: the 3840×2160 p10 geometry, 19-frame count and survey, the `UFRM`
state check, the 16-frame sequence identity rule, the PSNR > 35 dB rule, the
report fields and the CLI. This is reader integrity only — no decoded-pixel
quality, ffmpeg-oracle, codec, native GPU or corpus claim.

## Controls

New `tests/test_filmscan3_geometry_bounds.py`, 25 tests, synthetic and
corpus-free, registered as `filmscan3_geometry_bounds` and
`filmscan3_geometry_bounds_optimized`:

- exact extent, empty extent, extent exactly at the budget;
- over-budget refused before reading; directory, missing path, FIFO (does not
  block) and symlink (where the host has `O_NOFOLLOW` and link privilege);
- short-read fragmentation and a partial final read accumulated;
- premature end refused; growth past the admitted extent refused;
- non-vacuity: a variant without the one-byte probe accepts the same grown
  stream, so the probe is what refuses it;
- `sha()` matches the replaced shape on an unchanged file and refuses an
  oversized input;
- sequence: exact accepted, stream and path agree, trailing data refused, short
  sequence refused, directory refused;
- source guards: the gate must not regain `.read_bytes()` / `.read_text()` or a
  `stat().st_size`-then-read extent.

Existing `tests/test_filmscan3_geometry_validation.py` (7 tests) is unchanged and
still passes; `tests/test_filmscan3_geometry.py` and
`tests/validate_filmscan3_geometry_negative.py` are untouched.

## Boundary

No other reader named in the same row, no CMake interface, no workflow, no
corpus and no frozen `upstream/` is edited. No merge, no Ready transition, no
dispatch. The native 4K encode gate itself needs an encoder, ffmpeg and ffprobe,
so it is not executed here; the reader contract is what this change evidences.
