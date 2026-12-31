# Reduced-resolution wavelet reconstruction reference (Issue #782, first slice)

The synthetic driver remains test-only. Its geometry, band selection and level
arithmetic now use the same allocation-free plan as the native CPU worker. For
real CFHD packets and the public p10 conversion, see
[Native CPU reduced pictures](validation/CPU_HOST_REDUCED.md).

Status: **RESEARCH / TEST-ONLY**. This slice defines and tests a shared
geometry, subband-selection and accounting contract for reduced-resolution
output of one already-known profile: progressive spatial GOP-1 YUV 4:2:2 at
coded precision 10. It does not enable a production decoder path, parse
packets, run entropy decode, link the upstream SDK, exercise a GPU backend or
claim pixel/PSNR/quality parity. The native worker uses the shared geometry
but does not call this synthetic decoder.

## Scope

The reference lives under `tests/reduced_decode_reference/`:

- `reduced_decode_plan.{h,cpp}` — checked profile validation, resolution
  selection, per-channel/per-level band and output geometry, required/skipped
  subbands, inverse stage plan, and geometry-only work/allocation accounting.
- `reduced_decode_cpu.{h,cpp}` — test-only driver that executes only the
  bands and inverse stages named by a validated plan over deterministic
  synthetic signed-16 bands, reusing the existing scalar research inverse
  stage `InverseWavelet5To4`.
- `test_reduced_decode_reference.cpp` — independent positive, negative and
  tamper controls, registered as CTest `reduced_decode_reference`.

Accepted profile: `channels = 3`, `precision = 10`, `spatial_levels = 3`,
`progressive = true`, `spatial_gop1 = true`, width 64..7680 and a multiple of
16, height 64..4320 and a multiple of 8 (the existing progressive parser
geometry contract). Any other profile or resolution is refused by name; there
is no implicit Full fallback.

## Requested resolution

| Name | Level shift | Luma output | Chroma output | Required subbands per channel | Inverse stages per channel |
| --- | ---: | --- | --- | --- | ---: |
| `full` (default) | 0 | W x H | (W/2) x H | 0..9 | 3 (levels 2, 1, 0) |
| `half` | 1 | (W/2) x (H/2) | (W/4) x (H/2) | 0..6 | 2 (levels 2, 1) |
| `quarter` | 2 | (W/4) x (H/4) | (W/8) x (H/4) | 0..3 | 1 (level 2) |
| `eighth` | 3 | (W/8) x (H/8) | (W/16) x (H/8) | 0 (deepest LL only) | 0 |

Names are matched case-insensitively; unknown names and invalid enum values
throw `std::invalid_argument`. Chroma stays 4:2:2 at every reduced level
(`horizontal_shift = 1`, `vertical_shift = 0`) and band geometry follows the
decoder's 16-byte-aligned row pitch (`pitch_bytes = (width * 2 + 15) & ~15`).

Row orientation, color matrix/range and output packing are properties of the
qualified profile and are not changed by resolution selection. This slice pins
geometry and a signed-16 band model only; it makes no new orientation/range
claim and does not parse or validate packet framing/bounds for skipped
payloads.

For 3840 x 2160 the nominal luma outputs are 1920 x 1080, 960 x 540 and
480 x 270, as required by #782. Output geometry is exposed in wavelet channel
order (Y, V, U, matching `GpuEntropyBandDescriptor`) and in device plane order
(Y, U, V).

## Subband and stage contract

The per-channel 10-band mapping is the existing 3-level spatial layout:

| Subbands | Level | Bands | Band geometry (luma, chroma) |
| --- | ---: | --- | --- |
| 0 | 2 (deepest) | 0 (LL) | (W/8) x (H/8), (W/16) x (H/8) |
| 1..3 | 2 | 1, 2, 3 | (W/8) x (H/8), (W/16) x (H/8) |
| 4..6 | 1 | 1, 2, 3 | (W/4) x (H/4), (W/8) x (H/4) |
| 7..9 | 0 (finest) | 1, 2, 3 | (W/2) x (H/2), (W/4) x (H/2) |

Each inverse stage consumes the LL accumulator (subband 0 for the first
stage, the previous stage output afterwards) plus the three highpass bands of
its level, and produces a plane of double width and height. The stage chain
therefore lands exactly on the requested output:

- `quarter` output equals the level-2 inverse stage output;
- `half` output equals the level-1 inverse stage output;
- `full` output equals the level-0 inverse stage output;
- `eighth` output is the deepest LL band geometry with zero inverse stages.

Reduced output is the corresponding intermediate level of the same inverse
transform, not a generic resize. The test reconstructs a deterministic
asymmetric synthetic frame once through the Full chain and compares each
reduced output bit-exactly against the matching intermediate stage output
(and the LL band for `eighth`), and separately shows that `half` differs from
a nearest-neighbour decimation of `full`.

## Accounting model (geometry proxies only)

Allocation accounting uses row-aligned signed-16 storage: required band
buffers, requested output planes, the largest single stage output buffer and
the scalar stage's 4-row scratch. `peak_bytes` is their sum. Tight sample
counts (`required_band_samples`) are the sum of logical band areas of the
required bands only. For every accepted geometry these ratios are exact:
Full : Half : Quarter : Eighth = 1 : 1/4 : 1/16 : 1/64. These are
deterministic geometry counts, not runtime, latency or compressed-size
measurements.

`ValidateSubbandPlan` re-derives profile, geometry, required/skipped
subbands, bands, stages and accounting and compares them against the stored
plan, so a relabelled or tampered plan fails closed instead of running.

## Verification

CTest `reduced_decode_reference` (`LABELS "scheduler;validation"`, timeout
60 s) runs 2233 checks:

- resolution-name parsing, default Full, and invalid-name/enum refusals;
- explicit hard-coded geometry and accounting for 3840x2160, 1920x1080,
  64x64 and 80x72 (80x72 exercises legal non-multiple-of-8 band widths and
  aligned-row padding);
- a sweep over 64x64, 80x72, 128x128, 256x256, 1920x1080, 3840x2160,
  4096x2160 and 7680x4320 for all four resolutions;
- profile refusal cases across every resolution (channels, precision,
  spatial levels, progressive, spatial GOP-1, width and height bounds);
- 39 named plan-tamper controls plus one relabelled-resolution control
  covering resolution, subbands, output, device order, chroma sampling, bands,
  stages and both accounting blocks;
- synthetic CPU reduced reconstruction at 256x256, 384x216 and 256x72:
  visited bands, dispatched stages, bit-exact correspondence to the Full
  chain intermediates, skipped bands absent or poisoned with identical
  output, missing-band/geometry/span/level refusals, analytic DC
  (LL=4000 gives quarter 1000, half 250, constant smaller full output,
  eighth LL passthrough);
- a cross-check against the committed frozen Phase 3B-0 fixture
  `tests/fixtures/phase3b0/YUV422-p10-ch3-spatial-prog-f1-bands30-fmt-1.cfhd`
  (64 x 64, 30 bands): all declared channel/subband/width/height tags equal
  the Full plan geometry.

The strict standalone inventory requires both this reference and the
native `cpu_host_picture_reduced` test. The two target-only command
specifications bring the #821 inventory from 166 to 168 without adding
any Python or fixture paths.

### Historical #792 source controls (Windows x86_64, MSVC Release)

The following controls apply to the original isolated reference before
the plan was shared with the native worker. See [#792](https://github.com/louis-0hrs/HyperCine/pull/792)
for the original reference and [#796](https://github.com/louis-0hrs/HyperCine/pull/796)
for the adaptation. These results do not qualify a later integration tree.

| Control | Edit | Result |
| --- | --- | --- |
| M1 | band divisor `1 << (level + 1)` -> `1 << level` | RED (stage chain mismatch) |
| M2 | Half stage levels `{2,1}` -> `{2,1,0}` | RED (stage chain mismatch) |
| M3 | Eighth required subbands `{0}` -> `{0,1}` | RED (required subbands) |
| M4 | chroma output width `luma_width / 2` -> `luma_width` | RED (stage chain mismatch) |
| M5 | drop 16-byte row alignment in `MakePlaneGeometry` | RED (band pitch/bytes) |
| M6 | omit stage row scratch from `peak_bytes` | RED (UHD peak bytes) |
| M7 | CPU driver reads all ten subbands regardless of plan | RED (missing band descriptor) |
| M8 | remove `ValidateSubbandPlan` call from the driver | RED (tampered profile refusal) |
| M9 | Full stage order `{2,1,0}` -> `{2,0,1}` | RED (stage chain mismatch) |

## Not claimed / not run in this slice

- No production decoder output, capability flag or API change.
- No CFHD packet entropy decode, dequantization or pixel reconstruction from
  a real packet; the CPU reference consumes synthetic signed-16 bands.
- No quality-profile coverage claim: the 64 x 64 fixture declares geometry
  only; codebooks, quantization and prescale semantics are untouched.
- No pixel parity, PSNR, visual-quality or alpha claim.
- No runtime speedup measurement; the accounting numbers are geometry only.
- No GPU, SIMD or macOS backend evidence; no private corpus was read.
- Only the CPU synthetic-band path is covered by this reference. The native
  packet path is verified separately; other profiles remain NOT_RUN here.
