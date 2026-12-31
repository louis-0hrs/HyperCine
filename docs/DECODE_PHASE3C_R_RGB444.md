# Decode Phase 3C-R — RGB444 p12 packet research

Status: **RESEARCH / STRUCTURAL PROBE ONLY**. This document does not claim a
working RGB444 decoder, pixel parity or production readiness. The production
decoder remains YUV 4:2:2 and unchanged. Issue #2/#12/#13/#14/#16 gates remain
binding.

## Scope

The probe in `tests/reference_formats/rgb444_probe.py` answers one bounded
question: what does an original GoPro CineForm RGB444 p12 sample actually
declare, and can those declarations be validated without the SDK or a private
corpus?

It reads:

- RIFF/AVI `00dc`/`00db` chunks from the frozen
  `upstream/Example/videos/CFHDsample444.AVI` (read-only).
- CFHD sample/group/subband framing from those chunks.
- Tag values, per-channel band geometry and opaque payload hashes.

It does **not** entropy-decode, inverse-transform, reconstruct pixels, link
`upstream/`, invoke the GoPro SDK or touch the production decoder.

## Source-derived contract

All anchors are in the frozen upstream tree.

| Property | Value | Anchor |
| --- | --- | --- |
| Sample type for an intra frame | `9` | `upstream/Codec/decoder.c:2199-2240` |
| Internal encoded format for RGB 4:4:4 | `3` (`ENCODED_FORMAT_RGB_444`) | `upstream/Codec/codec.h:465-489` |
| Public input format observed | `120` (`COLOR_FORMAT_RGB48`) | `upstream/Codec/codec.h` / sample |
| Channels | exactly 3 | `upstream/Codec/codec.h:221` |
| Source precision in the frozen sample | `12` | `CODEC_TAG_PRECISION` (`codec.h:313`) |
| Spatial wavelet orientations | LH=1, HL=2, HH=3 | `upstream/Codec/wavelet.h:312-315` |
| Channel plane order | plane 0 = G, plane 1 = R, plane 2 = B | `upstream/Codec/frame.c:6334-6337`; inverse mapping `upstream/Codec/convert.c:6747-6753` |

The channel order is source-derived. This probe does not verify it by
comparing decoded pixels.

## Frozen sample measurement

`upstream/Example/videos/CFHDsample444.AVI`

- SHA-256: `ce018f56f9b1aa29d8844722be506315837d948eaa5da3d5c7e4cbd53818c5ea`
- Size: 9,558,660 bytes
- Compressed video chunks: 24, all parsed
- First two chunk sizes: 890,036 and 238,268 bytes

Every chunk in this sample reports:

- 1920 × 1080
- internal `encoded_format = 3` (RGB 4:4:4)
- `input_format = 120`
- `precision = 12`
- `num_channels = 3`
- `num_wavelets = 3`
- `num_subbands = 10`
- `num_spatial = 2`
- 30 subband chunks per sample = 3 channels × 10
- lowpass geometry 240 × 135 in every channel
- highpass geometry 960 × 540 (level 1), 480 × 270 (level 2),
  240 × 135 (level 3) in every channel

The three channels have identical geometry. Half-width chroma would violate
the RGB 4:4:4 contract and is rejected.

The first sample's compressed channel index sizes are
`[203628, 493076, 192532]`. The first G lowpass payload SHA-256 is
`c9a2c5b37499be763b8860eec5dc348fb9f557b9bba148fd0ee1cb7adf3a5cfb`; the first
G level-3 LH highpass payload SHA-256 is
`4d317463dbcbada627800f866d782a821c81884b61f8af3e8d7e77cd0985d746`.

## Band count is derived, not hardcoded

`tests/reference_sample.py` currently requires exactly 30 YUV 4:2:2 subbands.
That is correct for its own corpus but not a general RGB444 rule. The RGB444
probe instead requires:

- one lowpass subband (subband 0) per channel;
- highpass subbands `1 .. num_subbands-1`, each exactly once per channel;
- every highpass declares an orientation in `{LH, HL, HH}`;
- the `(wavelet_level, orientation) -> subband` mapping is identical across
  every declared channel;
- each channel declares LH/HL/HH for every wavelet level.

The frozen sample yields 3 × 10 = 30. A synthetic four-level layout with
13 subbands per channel (39 total) is accepted by the same code, so no
30-band assumption is embedded. A future original sample with a different
wavelet/subband count will be parsed structurally if it satisfies these
invariants.

## RGBA4444 structural extension (#18 S2)

The same probe accepts one additional declaration, and only that declaration:
internal `encoded_format = 4` (`ENCODED_FORMAT_RGBA_4444`) together with
`num_channels = 4`. Every plane must share one full-resolution lowpass and
the same per-level highpass geometry. A synthetic three-level sample therefore
has 4 × 10 = 40 bands.

This is not an alpha image path:

- planes 0..2 stay G/R/B. Plane 3 is reported as `plane: null` and
  `plane_name_status: unresolved`. `codec.h` and `frame.c` do not establish
  the stream name, so it is not labelled `A`.
- `RGB_444` with four channels stays refused.
- the decoder downgrade (RGBA tag + 3 channels → RGB_444) is owned by
  `identify_family()` and is **not** applied by this probe or by
  `measure_packet()`; that header is refused by name. A matching four-channel
  header is measured as 40 bands. The old RGB-only refusal of that fixture
  does not survive this slice.
- tag 83 on RGB_444 must be the measured p12 sequence `[0, 2, 2, 0, ...]`.
  The same tag on RGBA_4444 is reported as `prescale_status: unqualified`.
  It is not required to match the RGB table, and a matching table is still
  not an alpha prescale claim.
- no original RGBA packet is in the frozen tree. The 40-band result is
  synthetic structure, not a GoPro measurement, and it does not decode alpha
  pixels.

## Running the probe

```bash
python -I tests/reference_formats/test_rgb444_probe.py
```

or, in a standalone CTest configuration:

```bash
ctest --test-dir build -C Release -R rgb444_packet_probe --output-on-failure
```

A caller-provided packet can be inspected without the AVI:

```bash
python -I tests/reference_formats/rgb444_probe.py --packet path/to/rgb444.cfhd --json
```

The JSON contains only geometry, tag values, offsets, payload lengths and
SHA-256 digests. It never embeds payload bytes or machine paths.

The deterministic suite (`test_rgb444_probe.py`, 28 cases) covers the frozen
sample, a synthetic four-level layout, the synthetic four-plane RGBA4444
header and the rejection paths. The committed
output for the frozen sample is
`benchmarks/results/issue17_rgb444_p12_structural_probe.json`, generated by
the command above at probe blob
`8177930cb8aaef1d5c613f90c8bb82ef0ee876ef`. It records all 24 packets, their
framing tags, per-channel lowpass/highpass geometry and every opaque band
payload digest.

## Entropy frontend (S3, research reference only)

`tests/rgb444_reference/rgb444_p12_entropy.{h,cpp}` is a second research-only
model. It entropy-decodes the highpass payloads of the same frozen sample and
reads the lowpass payloads, still without an inverse wavelet, packet writer,
SDK link or pixel reconstruction.

- **Framing:** the model re-parses the RIFF/AVI chunks and the CFHD sample,
  level and subband tags, and requires the same RGB444 p12 contract: three
  channels (stream order G, R, B), one lowpass and subbands 1..9 per channel,
  identical `(level, orientation) -> subband` mapping and geometry across the
  channels, and 30 bands per packet.
- **Highpass codebook:** every highpass band declares encoding 3 (runlengths)
  and `coding_flags = 1`: codebook set 1 (frozen `table17m`/`table17z`, 256
  magnitude and 8 zero-run codes) with difference coding off. The band-end code
  is the frozen 26-bit `0x03114BA3` (`table17s`). The model walks the frozen
  prefix code itself (no upstream link, no generated FSM table).
- **Decoded values:** each magnitude is expanded by the cubic companding
  (`m + floor(768*m^3 / 256^3)` for `m < 264`), signed by the following sign
  bit, multiplied by the band quantization and stored as signed 16-bit; this is
  the value the frozen decoder places in the band. No decoder coefficient in
  this sample reaches the int16 storage wrap.
- **Complete consumption:** a highpass band must end on its band-end code with
  exactly `width * height` coefficients; the byte holding the band-end code
  must close the payload on its 4-byte trailer boundary (`band trailer` tag
  56/0), so no payload byte is skipped or left over. Lowpass payloads are
  `width * height` big-endian signed 16-bit samples.
- **Round trip:** every decoded highpass plane divided by its band quantization
  re-encodes byte-identically through the independent legacy writer oracle
  (`tests/entropy_legacy.h::PackHighpass`); every lowpass payload reserializes
  byte-identically. This is an encoder-oracle cross-check of the decoded
  entropy symbols, not a pixel or SDK result.
- **Refusals:** truncated or extended payloads, a zero quantization, difference
  coding, another codebook set, a non-runlengths encoding, a wrong band
  geometry, a wrong band header/trailer tag, duplicate subbands or channels,
  inconsistent level geometry, a wrong frame width and a truncated or non-RIFF
  container are all rejected with `std::invalid_argument`.

Measured on the frozen sample with `test_rgb444_p12_entropy` (Windows x86_64,
MSVC, Ninja Release, SDK-free standalone):

| Measure | Value |
| --- | --- |
| Packets | 24 (first two: 890,036 and 238,268 bytes) |
| Bands | 720 = 72 lowpass + 648 highpass (30 per packet) |
| Payload bytes | 9,488,112 total (highpass 172..94,736 bytes) |
| Coefficient count | 149,299,200 = 24 x 3 x 1920 x 1080 |
| Nonzero coefficients | 6,299,780 (4,206,534 highpass, 2,093,246 lowpass) |
| Band-end codes / fully consumed | 648 / 720 |
| Round-trip byte matches | 720 (648 legacy writer, 72 raw reserialization) |
| Highpass quantization values | 32, 48, 256, 384, 512, 768 |
| Determinism | two passes produce the identical report |

The committed output is
`benchmarks/results/issue17_rgb444_p12_entropy_model.json`; it contains only
geometry, tag values, lengths and SHA-256 digests, never payload bytes or
machine paths. The first band digests match the structural probe:
lowpass payload `c9a2c5b37499be763b8860eec5dc348fb9f557b9bba148fd0ee1cb7adf3a5cfb`,
first highpass payload `4d317463dbcbada627800f866d782a821c81884b61f8af3e8d7e77cd0985d746`.

## Negative and mutation controls (S4, research reference only)

`tests/rgb444_reference/test_rgb444_p12_negative.cpp` (CTest
`rgb444_p12_negative`) exercises six malformed inputs against the S2 reference
model and the S3 entropy frontend. The unmodified inputs are accepted first,
so each refusal is meaningful:

| Negative case | S2 reference model | S3 entropy frontend / scan |
| --- | --- | --- |
| Truncated payload | band coefficients cut by one (`coefficients are truncated`) | highpass cut by 4 bytes (`truncated entropy payload`), lowpass cut by 2 bytes (`lowpass payload length mismatch`), half packet (`exceeds parent`) |
| One extra byte | — | highpass +1 byte (`entropy payload length mismatch`), +4 zero bytes (`not consumed`), lowpass +1 byte (`lowpass payload length mismatch`), packet +1 byte (`truncated tag`) |
| `num_channels = 4` | `requires 3 channels` | NUM_CHANNELS tag 12 = 4 (`outside the RGB444 p12 contract`) |
| `precision = 10` on RGB444 | `accepts only p12 precision` | PRECISION tag 70 = 10 (`outside the RGB444 p12 contract`) |
| Wrong subband count | `num_subbands = 9` (`requires 3 channels, 3 levels and 10 subbands`) | NUM_SUBBANDS tag 14 = 9 (`band count differs from declared channels and subbands`) |
| Wrong band geometry | band 1 width +1 (`band geometry mismatch`) | first highpass BAND_WIDTH tag 49 doubled (`level orientation geometry differs`) |

Measured with `rgb444_p12_negative` on Windows x86_64 MSVC Ninja Release:
6/6 negative cases rejected, 23 checks passed, 0.64 s.

`tests/reference_formats/run_rgb444_p12_mutants.py` (CTest
`rgb444_p12_mutants`) compiles single-rule mutants of the S2 reference model
in throwaway copies under a temporary CMake project outside the source tree.
No repository file is written: the copied sources are checksummed before and
after, the unmodified copy must stay green before and after the mutants, and
a comment-only no-op edit must survive so that a non-mutated red result is
never counted as a kill. Each mutant must make `test_rgb444_p12_reference`
exit non-zero with the mapped witness message:

| Mutant | Rule removed | Mapped witness |
| --- | --- | --- |
| `gr_swap` | stream G/R source order -> R/G | `stream channel leaked into another source channel` |
| `level3_prescale_removed` | level-3 prescale restore skipped | `reference model report drifted from the committed hash pins` |
| `p10_quality_table_on_p12` | p12 band table replaced by the p10 YUV calculator table | `does not bind to the measured profile table` |
| `band_geometry_off_by_one` | expected band width reduced by one | `band geometry mismatch at band 0` |
| `three_channel_check_removed` | `num_channels == 3` check removed | `four channels must be rejected` |
| `precision_10_accepted` | precision 10 accepted on RGB444 p12 | `p10 precision must be rejected` |
| `truncation_accepted` | truncated band coefficients read as zero | `truncated band payload must be rejected` |
| `clamp_signed_boundary_removed` | signed int16 saturation replaced by narrowing cast | `reference model report drifted from the committed hash pins` |

Measured with `run_rgb444_p12_mutants.py` on Windows x86_64 MSVC/Ninja
Release (316 s): 8/8 mutants killed, 0 survivors; the no-op control
survived; 6/6 negative cases rejected. The committed output is
`benchmarks/results/issue17_rgb444_p12_mutation.json`; it records only
mutant names, files, rules, witnesses, the negative-case names, and the
SHA-256 of the mutated source and frozen sample, never payload bytes or
machine paths. The six negative cases and the eight mutants cover the S2
reference model and the S3 rejections only; they are not a decoder, pixel
or SDK conformance result.

## Production boundary and readiness (S5, research reference only)

`benchmarks/results/issue17_rgb444_p12_readiness.json` records the production
boundary of the S2-S4 research stack: `git diff --name-only origin/main..HEAD -- src include`
is empty, the `upstream/` tree is unchanged (`ci/check_upstream_immutable.py`:
PASS, exit 0, and `git status --porcelain upstream/` is empty), the eleven
`option(...)` names and the 28 `HYPERCINE_ENABLE_*` references are unchanged,
and no capability or feature flag is added.
`encoder_capability_contract` (1/1 Passed) still classifies RGB444 as
`ValidButNotImplemented` ("codec family is outside the FilmScan3 session
writer"), so the production path stays fail-closed for these packets. The
private F1 corpus tests `rgb444_band_contract` and `rgb444_p12_quality_pin`
each report one skip because `HYPERCINE_RGB444_F1_ROOT` is unset; S6 is
NOT RUN, so Outcome A (complete reference model, production-ready) is not
established. This readiness summary is not a decoder, pixel parity, VC-5
conformance or promotion result; no merge, release or production promotion
is claimed.

## Remaining work and limits

- **F1/F2 differential:** not performed in this run. The private
  `HYPERCINE_GOLDEN_DIR` binding was present but the path was unreachable from
  the automated worktree, so no private packet was read. This is reported as
  `BLOCKED_SHARED_CORPUS_STORAGE` for the differential step, not as a parser
  failure. No private location or filename is published here.
- **Entropy decode is research-only and highpass/lowpass only:** the model
  recovers band coefficients, not inverse-transformed planes. It covers one
  codebook set (17), no difference coding, one progressive GOP-1 layout and
  none of the other band encodings (16-bit, lossless) or formats.
- **No pixel parity:** the G/R/B order is source-derived; the S2 synthesis
  model and this frontend are not composed or compared with SDK pixels, and
  the encoder-oracle round trip proves symbol identity only.
- **No RGBA pixels, Bayer, stereo, interlaced or GOP-2:** the probe's
  RGBA4444 acceptance is the synthetic four-plane header above. The band
  contract measures that same header and leaves plane 3 and any tag-83
  declaration unqualified. It is not an alpha decode and not a production
  path. Bayer, stereo, interlaced and GOP-2 remain separate research paths.
- **No production promotion:** the production path must stay fail-closed for
  these packets until a separate, reviewed decoder milestone exists.
