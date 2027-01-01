<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Compatibility qualification matrix

Machine-readable answer to "what interoperability has actually been measured,
on which exact bytes and which exact decoder builds". It implements the first
finite deliverable of [#381](https://github.com/louis-0hrs/HyperCine/issues/381):
an artifact-role inventory plus one small reproducible runner.

`matrix.json` is the record. `tools/compat_qualification.py` rebuilds and
verifies it.

**What this is not:** a global compatibility claim, a codec test, a quality
oracle, or a replacement for the gates in `docs/COMPATIBILITY.md`. These are
compatibility and smoke checks: they bind manifests, digests, decoder builds
and sample counts, not encoding or visual quality. A row bounds one packet,
one geometry and one decoder build. Nothing here is merged or released.

## Admitted domain

The only domain this matrix can currently call qualified:

- `yuv422p10le` (10-bit codec precision), `128x128`
- `GOP 1` (single intra packet), progressive scan
- studio range, volatile metadata tags masked at capture
- chroma siting: **not asserted**, because no independent capture exists

Every other family — RGB(A)/4:4:4, RGB48/B64A, Bayer, interlaced, temporal
GOP > 1, stereo layouts, active metadata — is enumerated in `backlog` with a
reason and an owner issue. Backlog entries cannot carry a verdict: the schema
check rejects a backlog item that grows a `status` field.

## Verdict vocabulary

| Verdict | Meaning |
| :-- | :-- |
| `QUALIFIED_IDENTITY` | Every comparison on this row has zero mismatching samples. Bounded to the admitted scope and the named artifacts. |
| `MEASURED_DIFFERENCE` | At least one comparison differs. The exact count, maximum error and PSNR are recorded; a difference is never silently a pass. |
| `NOT_OBSERVABLE` | The artifact exists but no decoded-pixel capture or independent expectation exists in Git. Reported instead of guessed. |

`QUALIFIED_IDENTITY` additionally requires: a non-empty comparison list, no
comparison of an artifact with itself, and — for measurements made on a host —
the SHA-256 of the decoder executable that produced them. A capture recorded in
the repository carries its version string and **no** binary digest, because the
build that produced it is not available here.

Status is derived, never typed in: the loader recomputes it from the comparisons
and rejects the file when the stored status disagrees.

## Evidence basis

| Basis | Both sides | Decoder binding |
| :-- | :-- | :-- |
| `committed_artifacts` | Files in this repository | Version string only |
| `local_decoder` | Repository artifact vs a local decode | Exact executable SHA-256 required |

Errors are counted per **sample** in code values (peak 1023), never per byte: a
p10 buffer is 16-bit little-endian, so a byte diff would overstate both the
count and the magnitude.

## Current verdicts

Measured 2026-12-16 on Windows x86-64 (Windows 11 10.0.26100), FFmpeg
`9.0.2-essentials_build-www.gyan.dev` (local, binary digest `3256173f…`),
against the committed captures produced by FFmpeg `n8.0 140fd653` and the
pristine GoPro SDK (`TAG_CPU_MAX=1`). These local measurements reproduced the
earlier Linux FFmpeg `7.1.5-0+deb13u1` record to six decimal places (Draft
#546); the matrix records the host and executable that generated this file.

| Row | Decoder | Against | Verdict | Max err | Mismatches | PSNR dB |
| :-- | :-- | :-- | :-- | --: | --: | --: |
| `hypercine-packet-flat` | FFmpeg n8.0 | `flat.input-p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-flat` | GoPro SDK | `flat.input-p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-flat` | FFmpeg 9.0.2 | `flat.p10` (n8.0) | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-flat` | FFmpeg 9.0.2 | `flat.sdk-p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-canonical` | FFmpeg n8.0 | `canonical.input-p10` | DIFFERENT | 4 | 18701/32768 | 61.2666 |
| `hypercine-packet-canonical` | GoPro SDK | `canonical.input-p10` | DIFFERENT | 3 | 13040/32768 | 63.7153 |
| `hypercine-packet-canonical` | FFmpeg 9.0.2 | `canonical.p10` (n8.0) | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-canonical` | FFmpeg 9.0.2 | `canonical.sdk-p10` | DIFFERENT | 3 | 16380/32768 | 62.8427 |
| `hypercine-packet-gradient` | FFmpeg n8.0 | `gradient.input-p10` | DIFFERENT | 5 | 19298/32768 | 60.7313 |
| `hypercine-packet-gradient` | GoPro SDK | `gradient.input-p10` | DIFFERENT | 4 | 15350/32768 | 62.5922 |
| `hypercine-packet-gradient` | FFmpeg 9.0.2 | `gradient.p10` (n8.0) | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-gradient` | FFmpeg 9.0.2 | `gradient.sdk-p10` | DIFFERENT | 3 | 16633/32768 | 62.7055 |
| `legacy-gopro-packet-control` | GoPro SDK | `canonical.input-p10` | DIFFERENT | 280 | 23143/32768 | 38.8927 |
| `legacy-gopro-packet-control` | FFmpeg 9.0.2 | `control.sdk-p10` | DIFFERENT | 3 | 16821/32768 | 62.7518 |
| `legacy-gopro-packet-ffmpeg-control` | FFmpeg 9.0.2 | `canonical.input-p10` | DIFFERENT | 279 | 24515/32768 | 38.8811 |
| `hypercine-metal-filmscan3-packets` | — | — | NOT_OBSERVABLE | — | — | — |

What these numbers do and do not say:

- **Decoder-version stability.** FFmpeg 9.0.2 (like FFmpeg 7.1.5 before it)
  reproduces all three committed n8.0 decodes byte-exactly (0/32768) at this
  geometry. That is a statement about FFmpeg builds on this format, not about
  any third decoder.
- **Flat is the only bit-exact roundtrip** in both directions. It is a
  synthetic flat pattern, so it proves the pipeline can be transparent on a
  trivial input — not that the codec is lossless.
- **Canonical/gradient differ from the uncompressed input** by up to 5 code
  values. No independent pixel expectation exists for those patterns, so this
  is recorded as a measured difference, not a failure and not a pass.
- **The legacy control packet** reproduces the numbers already published for
  the frozen control (`38.8927 dB` / max 280 to source, `62.7518 dB` / max 3
  SDK-vs-FFmpeg) on a different host and a different FFmpeg major version.
  The separate `legacy-gopro-packet-ffmpeg-control` row compares the local
  FFmpeg decode with the packet's committed source instead: `38.8811 dB` /
  max 279 / 24515 differing samples, close but not identical to the SDK
  comparison. Reproducing a claim is not new evidence about GoPro encoding
  quality.

- **Metal packets** still have no committed decoded-pixel capture and no
  committed encoder input in Git, so the 1920x1080 row stays `NOT_OBSERVABLE`.
  What *has* been measured since: the committed packet decodes on Linux FFmpeg
  `7.1.5` to the exact digest recorded for the macOS decode
  (`ab5fd41c…`, 4 decodes, one distinct digest), with the plane layout, range
  and unasserted chroma siting spelled out in
  `docs/validation/METAL_PACKET_CAPTURE_381.md`. Decoder agreement on those
  bytes is distinct from a comparison with the source. The optional
  [Metal picture check](../../docs/validation/METAL_RETAINED_INPUT_381.md)
  replays both public packets on CpuHost at four resolutions. With access
  to the retained BGRA8 frames it also verifies the source conversion and
  component errors. Those private bytes remain outside this matrix.

## Second host record: FFmpeg 9.0.2 on Windows

`matrix-windows-ffmpeg-9.0.2.json` is a separate host-scoped record carrying the
same Windows 9.0.2 measurement. It was measured on
`Windows-11-10.0.26100-SP0` from the same committed fixtures with the local
FFmpeg `9.0.2-essentials_build-www.gyan.dev`, whose executable SHA-256
(`3256173f…`) is bound in every `local_decoder` comparison. `matrix.json` was
later re-measured on this same host and extended with the
`legacy-gopro-packet-ffmpeg-control` row (#605); that row is mirrored here so
the two records stay cross-checkable comparison by comparison.

| Row | Against | Verdict | Max err | Mismatches | PSNR dB |
| :-- | :-- | :-- | --: | --: | --: |
| `hypercine-packet-flat` | `flat.p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-flat` | `flat.input-p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-flat` | `flat.sdk-p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-canonical` | `canonical.p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-canonical` | `canonical.input-p10` | DIFFERENT | 4 | 18701/32768 | 61.2666 |
| `hypercine-packet-canonical` | `canonical.sdk-p10` | DIFFERENT | 3 | 16380/32768 | 62.8427 |
| `hypercine-packet-gradient` | `gradient.p10` | IDENTICAL | 0 | 0/32768 | exact |
| `hypercine-packet-gradient` | `gradient.input-p10` | DIFFERENT | 5 | 19298/32768 | 60.7313 |
| `hypercine-packet-gradient` | `gradient.sdk-p10` | DIFFERENT | 3 | 16633/32768 | 62.7055 |
| `legacy-gopro-packet-control` | `control.sdk-p10` | DIFFERENT | 3 | 16821/32768 | 62.7518 |
| `legacy-gopro-packet-ffmpeg-control` | `canonical.input-p10` | DIFFERENT | 279 | 24515/32768 | 38.8811 |

- **Every one of the ten local comparisons shared with the original 7.1.5
  record reproduces its numbers**: the same verdict, maximum error, mismatch
  count and the same PSNR to six decimals. Two different FFmpeg major versions
  on two operating systems agree on these packets, so the canonical/gradient
  differences are not one decoder build drifting away from the other. The
  eleventh row (`legacy-gopro-packet-ffmpeg-control`) matches `matrix.json`
  exactly.
- This is a decoder-build and host bound, **not** a correctness proof. It does
  not re-decode the Metal packets, does not cover another geometry, format,
  scan or GOP, and says nothing about SDK or FFmpeg builds it never ran.
- Both records are cross-checked by `tests/test_compat_windows_matrix.py`,
  which re-derives each row's status from its own comparison list and refuses a
  record whose local measurements diverge from `matrix.json`.

## Reproduce

Hash-only verification, no decoder required (also registered as the
`compat_qualification_committed_matrix` CTest):

```sh
python3 tools/compat_qualification.py --verify tests/compatibility/matrix.json
python3 tools/compat_qualification.py --verify tests/compatibility/matrix-windows-ffmpeg-9.0.2.json
```

Regenerate with live cross-decoder measurements on a host with FFmpeg. The
recorded `measurement_context.command` names the `--out` path of the file it
produced; an absolute `--out` is recorded as its file name so no host path
enters committed evidence:

```sh
python3 tools/compat_qualification.py \
  --ffmpeg /usr/bin/ffmpeg --ffprobe /usr/bin/ffprobe \
  --out tests/compatibility/matrix.json --markdown
```

Guard suite (corpus-free, synthetic fixtures only; the Windows record guards
are also the `compat_qualification_windows_record` CTest):

```sh
python3 tests/test_compat_qualification.py
python3 tests/test_compat_windows_matrix.py
python3 tests/test_metal_packet_capture.py
```

The Metal packet capture recorder and its committed evidence are separate from
this matrix; see `docs/validation/METAL_PACKET_CAPTURE_381.md`.
The current `/2` capture binds decoder thread options before the FFmpeg input.
The immutable `/1` capture retains digest-agreement evidence only because its
thread options selected the output encoder. Neither record changes this
matrix's `NOT_OBSERVABLE` verdict.

The live path wraps each committed packet with the already-reviewed `avi()`
helper from `tests/validate_standalone.py`, decodes one frame to `yuv422p10le`
and records the decoder executable's SHA-256 plus its format-checked ffmpeg
version banner. The digest is recorded, not externally pinned: `--verify`
checks the artifact's internal consistency, not the presence of that binary. It
never writes into the fixture directories.

## Fixed-function ASIC boundary

`asic-boundary.json` is the machine-readable form of the negative boundary in
`docs/architecture/MEDIA_ASIC_BOUNDARY.md` (issue #34 slice S6). It is not a
row in `matrix.json`: NVENC, VCN/AMF, oneVPL/Quick Sync and VideoToolbox
produce their own H.264/HEVC/AV1 bitstreams, cannot emit a CFHD packet and are
not a compatibility direction of this matrix. The record declares the product
and sample roots (`src/`, `include/`, `tools/`, `benchmarks/`) and the
fixed-function encoder identifiers those roots must not reference. The
`media_asic_boundary_contract` CTests (`tests/test_media_asic_boundary.py`)
require the doc block and this record to agree, pin a mandatory identifier
inventory per family independently in test code (additive identifiers are
allowed when both sides agree), scan exactly the Git-tracked files under those
roots as raw bytes, refuse absent, non-directory or symlink roots and symlinks
beneath them, and fail if a declared family or mandatory identifier is removed.
Frozen `upstream/` is never scanned. The scan is not narrowed by file type or
directory: production and compiled inputs, executable benchmark and tool
sources, Python files and build wiring under the four roots remain protected.
The only allowance is the exact-text list in the record's
`documentation_mentions` (the `asic-prose` block of the architecture page):
the scanner independently pins all six rows. Each allows one exact case-sensitive
occurrence in one named tracked file and
masks only the declared identifier it contains; the string must still be
present in that file (a stale mention fails), may not contain another declared
identifier, and any other occurrence of the identifier — including an
additional mention in an allowlisted file or a planted ASIC API use in a
benchmark or tool source — remains a finding. The existing public benchmark
wording is unchanged from `main`; it was not reworded to satisfy the scan.

## Rules for editing

- Originals are never moved, renamed or rewritten. The runner opens each file
  once, bounded, and binds length and SHA-256 from the committed manifest.
- A new row needs a real artifact plus a real comparison. Rows without evidence
  are `NOT_OBSERVABLE`, and features without a case go to `backlog`.
- Row ID, direction and comparison set are bound together: each legacy row
  keeps its own direction and comparison set, so the same legacy control
  packet cannot present an SDK-direction comparison set as the
  external-decoder row or the reverse. A `QUALIFIED_IDENTITY` status over
  differing metrics is refused.
- Do not widen `admitted_scope` to make a row qualify. The loader rejects an
  identity claim outside the admitted geometry, format, scan or GOP.
