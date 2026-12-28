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

## Remaining work and limits

- **F1/F2 differential:** not performed in this run. The private
  `HYPERCINE_GOLDEN_DIR` binding was present but the path was unreachable from
  the automated worktree, so no private packet was read. This is reported as
  `BLOCKED_SHARED_CORPUS_STORAGE` for the differential step, not as a parser
  failure. No private location or filename is published here.
- **No entropy decode:** the highpass payloads remain opaque; only lengths and
  hashes are checked.
- **No pixel parity:** the G/R/B order is source-derived, not decoded.
- **No RGBA pixels, Bayer, stereo, interlaced or GOP-2:** the probe's
  RGBA4444 acceptance is the synthetic four-plane header above. The band
  contract measures that same header and leaves plane 3 and any tag-83
  declaration unqualified. It is not an alpha decode and not a production
  path. Bayer, stereo, interlaced and GOP-2 remain separate research paths.
- **No production promotion:** the production path must stay fail-closed for
  these packets until a separate, reviewed decoder milestone exists.
