<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. See LICENSE-MIT and LICENSE-APACHE for details. -->

# Format corpus qualified-use ledger (Issue #36, 2026-12-15)

Read-only ledger assembled from the committed documents and integrity reports on
`origin/main` `78655aac22294a61b28abaf75c389a8b1d9bd0aa`. It adds no new
SDK encode/decode, no corpus transfer or replay, and no re-verification. Raw
corpus bytes stay outside Git under the locally bound `HYPERCINE_GOLDEN_DIR`;
this page lists only relative corpus ids and repository-relative evidence paths.
The YUV transfer-list relative path is not published in issue #36 and stays open
until it is resolved locally without publishing the endpoint.

An integrity `PASS` or a matching hash proves that retained bytes match a record.
It is not decoded-pixel qualification, not fidelity, not production codec
support, and not a standards-conformance claim.

## 1. F0 capability (256×256 synthetic)

- Evidence: [format capability JSON](../../benchmarks/results/format_capability_f0_windows.json)
  and [capability matrix](../REFERENCE_CINEFORM_FORMAT_MATRIX.md).
- Host: Windows x64, MSVC 19.44 Release. Frozen SDK reference:
  `11574d0295771edccadd17af14af74a539f924c7`.
- 168 cases (28 format pairs × 6 qualities): **120 `BIDIRECTIONAL_PASS`,
  36 `SDK_UNSUPPORTED`, 12 `DECODE_FAILED`**, 0 `ENCODE_FAILED`, 0 `NOT_TESTED`.
- Qualified use: **original-SDK API capability only**. No pixel, PSNR, visual or
  HyperCine-codec claim follows. Raw packet hashes are not cross-run stable.

## 2. F1 corpora (128 px and 1920×1080)

- Documents: [F1 reference](../REFERENCE_CINEFORM_FORMAT_F1.md) and
  [F0 matrix](../REFERENCE_CINEFORM_FORMAT_MATRIX.md).
- Evidence: [shared F1 integrity JSON](windows-qualification-20261026/shared-f1-integrity.json),
  re-verified read-only against the retained exporter checkout
  `f17355f2f391410fc2cf27065e54dcffe1ae45e7`.

| Relative corpus id (below `HYPERCINE_GOLDEN_DIR`) | Cases | Verified artifacts | Verified transfer rows | Manifest SHA-256 |
| --- | ---: | ---: | ---: | --- |
| `format-f1/128` | 222 | 889 | 888 | `4785df1429748f339accebbda3f7781728adc0d86f3a4f57c5352bbb616e271b` |
| `format-f1/1080p-RGB_444` | 16 | 65 | 64 | `4db9351ca4ed98f95f2b3623a00fe1671e5da2bc85626160ed935ff1f0f66a88` |
| `format-f1/1080p-RGBA_4444` | 14 | 57 | 56 | `67989b7923cbda89527a57d8fcad0e6d33a064f172627874f7a1859898ceb193` |
| `format-f1/1080p-BAYER` | 14 | 57 | 56 | `0ed6e87f3b9a3605ed5531447aada5bb66d8abf27053025bcdb11bba702bac37` |
| **Total** | **266** | **1,068** | **1,064** | |

All four data artifacts per case (source, original SDK packet, normalized packet,
SDK-decoded output) total 1,145,792,576 bytes as recorded in the integrity JSON.
Qualified use:

- 128 px: all implemented sources and all six qualities; 1920×1080: `RG48`,
  `RG64`, `BYR4` for FilmScan 1 and FilmScan 3.
- **Known exclusions/limits.** BAYER packets are run-dependent (upstream
  `rand()` seeding/dithering) and must not be a cross-run byte gate. Every BAYER
  case uses the SDK default CFA; `TAG_BAYER_FORMAT` variants remain
  `PENDING_SDK_CFA_METADATA`. RGBA alpha uses an SDK curve; pre-quantization
  signed-stage oracles remain `PENDING_SDK_INTERNAL_STAGE`. The 1080p `RG24`
  high-entropy patterns crash the pristine encoder and are excluded, not hidden.
- The 1920×1080 measurements are recorded in the F1 document and this ledger.
  They do not make the F0 matrix a fidelity claim.

## 3. F2 corpus (bounded 3840×2160)

- Document: [F2 reference](../REFERENCE_CINEFORM_FORMAT_F2.md).
- Relative corpus ids: `format-f2/2160p/RGB_444`,
  `format-f2/2160p/RGBA_4444`, `format-f2/2160p/BAYER`.
- Documented measurement (10 cases, 43 manifest artifacts, 40 transfer rows:
  17/16, 17/16, 9/8). The 2026-10-26 alternate-endpoint recheck identified
  **no** F2 collection, so the current status is **`F2_CORPUS_NOT_LOCATED`**
  and the historical F2 numbers are not re-verified here.
- Qualified use: **historical single-frame 4K corpus record only**. No 8K,
  stereo, sequence, alternative CFA, `KEYING`, uncompressed or production-codec
  claim.

## 4. YUV quality corpus

- Evidence: [shared quality integrity JSON](windows-qualification-20261026/shared-quality-integrity.json)
  and [shared corpus recheck](SHARED_CORPUS_RECHECK_20261026.md).
- Read-only stream check: **1,760/1,760 files, 5,970,674,259 bytes, 20
  subcorpora**; transfer-list SHA-256
  `2343a5efae40590de81cc87b275fce382cc59565f3ae4689f21cc83f48218205`.
- Relative subcorpus ids (below the YUV quality corpus root):
  `{low,medium,high,filmscan1,filmscan2,filmscan3}/1080p-16f`,
  `{low,medium,high,filmscan1,filmscan2,filmscan3}/3840x2160-1f`,
  `{low,medium,high,filmscan1,filmscan2,filmscan3}/7680x4320-1f`,
  `filmscan2/sequence-120f`, `filmscan3/sequence-120f`.
- Profile: BGRA8 → progressive YUV422 p10, GOP1, default Rec.709 conversion;
  all six qualities plus 120-frame FS2/FS3 sequences.
- The exact transfer-list relative path is **OPEN** (not published in issue #36).
- Qualified use: **original-SDK/CUDA packet reference**. No missing native
  decoded-pixel artifact is inferred from file integrity.

## 5. FS3 archives

- Evidence: [shared FS3 integrity JSON](windows-qualification-20261026/shared-fs3-integrity.json)
  and [shared corpus recheck](SHARED_CORPUS_RECHECK_20261026.md).
- Streamed read-only: Tier A **280** members, 16 1080p packet pairs, **480**
  band pairs; Sequence **480** members, 120 packet pairs, **3,600** band pairs.
  All **136** 1080p normalized packets and all **4,080** framed band pairs agree.
- **40 known 128×128 Tier A mismatch frames** have valid storage hashes but stay
  excluded from encoder-oracle qualification. An archive hash never turns them
  into a codec `PASS`.

## 6. Bounded FFmpeg observations

- Evidence: [shared F1 FFmpeg JSON](windows-qualification-20261026/shared-f1-ffmpeg.json).
- Three fresh processes per family, nine calls, one stable hash per case;
  `oracle_qualified=false`. RGB and RGBA are **not bit-exact** with archived
  SDK pixels; Bayer has no qualified pixel comparison. High PSNR is not
  bit-exactness and does not qualify a decoder.

## 7. Exclusions and not-qualified uses

- **Unavailable through the SDK** (F0): `YUVA_4444` (`DECODE_FAILED`); `BYR5`,
  `b48r`, `WP13`, `W13A`, `BYR2`, `yuyv` (`SDK_UNSUPPORTED`). No F1/F2 corpus
  is planned for them.
- **Not measured**: stereo/Tier S channel and view switching; `YUV_INTERLACED`,
  `YUV_2FRAME_GOP` and sequence rate control; `CURVE_*`, `RGB_STUDIO`,
  `KEYING`, `*_UNCOMPRESSED`; CFA variants/phase.
- **Not qualified by this ledger**: HyperCine encoder/decoder production
  readiness, decoded-pixel correctness, SMPTE VC-5 conformance, cross-platform
  (Linux/macOS) format behaviour, 8K/12K/17K (separate issue #48) and any
  release claim. F0/F1/F2 evidence remains Windows x64 MSVC only.

## 8. Schema and documentation fixes in this snapshot

- `tests/reference_formats/manifest.schema.json` now admits
  `"stage": {"enum": ["F1", "F2"]}` so a `--tier f2` manifest can validate;
  the previous single `const "F1"` contradicted the exporter's `"stage":"F2"`.
- The F0 matrix no longer states that F1 still owes the 1920×1080 measurements;
  it points to the F1/F2 documents and this ledger instead.
- Guarded by the CPU-only `format_manifest_schema` test. It reads no corpus and
  makes no native decode claim.
