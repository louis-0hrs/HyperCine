<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Compatibility record: FFmpeg 9.0.2 on Windows (#381)

Date 2026-12-14. Lane: Windows x86_64 CPU/Python, scheduled `wochentags` run.
Base: `origin/main` `63004f4d5d1639350bb2104f5afc08ae381cd06d`, isolated
worktree on branch `measure/issue381-ffmpeg902-windows-20261214`.

## Question

Does a second, independently built FFmpeg decode the already-committed
HyperCine packets to the same samples as the Linux `7.1.5` record in
`tests/compatibility/matrix.json`? The matrix vocabulary answers this per
comparison: sample-level counts, not a success return.

## Method (executed here)

- Decoder: FFmpeg `9.0.2-essentials_build-www.gyan.dev` and the `ffprobe` from
  the same install. The tool binds the executable's SHA-256
  (`3256173f…`) and the format-checked version token into every
  `local_decoder` comparison; the binary itself is not part of the repository.
- Inputs: the committed fixture manifests and their artifacts, each opened once,
  bounded and bound to its recorded length and SHA-256. No fixture was written,
  moved or regenerated.
- One frame per packet, `128x128`, `yuv422p10le`, GOP 1, progressive, studio
  range, chroma siting not asserted — the matrix's existing admitted scope.
- Generating command, as recorded in the file itself:

  ```sh
  python -B tools/compat_qualification.py \
    --ffmpeg FFMPEG --ffprobe FFPROBE \
    --out tests/compatibility/matrix-windows-ffmpeg-9.0.2.json
  ```

  The record's `measurement_context.command` now names its own `--out` path
  instead of a hard-coded one; an absolute `--out` is recorded as its file
  name so no host path enters committed evidence.

## Files

| File | Role | Blob | SHA-256 |
| :-- | :-- | :-- | :-- |
| `tests/compatibility/matrix-windows-ffmpeg-9.0.2.json` | new host record | `2f3daade` | `0482dfd0…` |
| `tests/compatibility/matrix.json` | unchanged Linux record | `5fde3bf9` | `96274967…` |
| `tests/test_compat_windows_matrix.py` | guard suite | `3339cb2f` | `f9305b90…` |
| `tools/compat_qualification.py` | `--out` recording rule | `a2e65ffa` | — |
| `tests/compatibility/README.md` | host-record section | `b1204c02` | — |

## Measured result

All ten `local_decoder` comparisons reproduce the `7.1.5` numbers exactly —
the same verdict, maximum error, mismatch count and the same PSNR to six
decimals.

| Row | Against | Verdict | Max err | Mismatches | PSNR dB |
| :-- | :-- | :-- | --: | --: | --: |
| `hypercine-packet-flat` | `standalone/flat.p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-flat` | `standalone/flat.input-p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-flat` | `windows-oracle/flat.sdk-p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-canonical` | `standalone/canonical.p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-canonical` | `standalone/canonical.input-p10` | DIFFERENT | 4 | 18701/32768 | 61.266560 |
| `hypercine-packet-canonical` | `windows-oracle/canonical.sdk-p10` | DIFFERENT | 3 | 16380/32768 | 62.842691 |
| `hypercine-packet-gradient` | `standalone/gradient.p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-gradient` | `standalone/gradient.input-p10` | DIFFERENT | 5 | 19298/32768 | 60.731328 |
| `hypercine-packet-gradient` | `windows-oracle/gradient.sdk-p10` | DIFFERENT | 3 | 16633/32768 | 62.705486 |
| `legacy-gopro-packet-control` | `windows-oracle/control.sdk-p10` | DIFFERENT | 3 | 16821/32768 | 62.751775 |

Derived row statuses are unchanged from the Linux record:
`hypercine-packet-flat` is `QUALIFIED_IDENTITY`, canonical/gradient/control are
`MEASURED_DIFFERENCE`, and the Metal row stays `NOT_OBSERVABLE`.

## What this does and does not establish

- It bounds the decoder-build and host sensitivity of these rows: two different
  FFmpeg major versions on two operating systems agree sample-for-sample, so the
  canonical/gradient differences are not one decoder build drifting.
- Reproducing a prior measurement is not new correctness evidence. No
  independent pixel expectation exists for the canonical/gradient patterns, and
  a match on the flat pattern does not make the codec lossless.
- It is not a GoPro, SDK, VC-5 or application-interoperability verdict, and the
  Metal row is untouched: it still has no committed input or capture bytes.

## Checks actually executed

| Check | Result |
| :-- | :-- |
| `python -B tests/test_compat_windows_matrix.py` | 15/15 in normal and `-O` |
| `python -B tests/test_compat_qualification.py` (existing module, tool change) | 132 tests, 0 failures, 18 skipped, 1m57s |
| `tools/compat_qualification.py --verify <record> --fixtures tests/fixtures` | exit 0, `PARTIAL` replay, `NOT_REPLAY_QUALIFIED` for the local rows |
| Six record mutants (edit one metric, remove one comparison, strip the binary digest, retype a row status, rewrite the recorded `--out`, inject a host path) | each caught by its named guard, then restored green |

Full strict standalone CTest is recorded in the handoff comment on
[#381](https://github.com/louis-0hrs/HyperCine/issues/381), not here.

## Not run

Hosted CI, native CUDA/Metal or macOS, the GoPro SDK, any private corpus,
other geometries/formats/scans/GOPs, and any codec or conformance
qualification. `matrix.json` was neither regenerated nor overwritten.
