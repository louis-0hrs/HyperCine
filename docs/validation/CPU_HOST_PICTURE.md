# Native CPU full picture: progressive legacy CFHD GOP1 p10 (#16, #47)

## Root cause and independent controls

The [historical tail diagnostic](INVERSE_PLANE_TAIL_47_20261227.md) intentionally
replays packet LL words without the output-path-specific DC correction. This
is not the same input that reaches the frozen SDK inverse for full YU64.
`DecodeSampleLowPassBand` in the frozen SDK (`11574d0295771edccadd17af14af74a539f924c7`)
adds **4** to each deepest raw signed LL word in all three channels of the
four historical GOP1 p10 YU64 pictures. Their LL widths are even. Odd widths
use the [single-word rule](#odd-width-lowpass-bands) below. This happens during LL
read, before the first inverse. It is not a correction to the packet or a lift
of the finished pixel by one. For example, gradient's first Y LL word is
2302 in the packet and 2306 entering inverse; the corresponding coarsest
reconstructed LL is 543 without the offset and 544 with it. All 27 expanded
highpass bands, including the GoPro control's nonuniform quantizers, already
match per packet. There is no evidence for a highpass remap, alternate
companding rule or new vertical rounding rule for these inputs.

The middle prescale-2 inverse also needs the existing #780 **horizontal
`*2` instead of floor `/2`**, not a `*4` after both divisions. The ordinary
vertical floor `/2` remains unchanged. The two operations are independent;
the `+4` fixes the residual in #780's middle-shift model. The earliest observed
divergence was the LL input, propagated through the standard predictor and
integer rounding, not a bug at the right image edge or a missing odd parent.
Flat stays pixel-exact even with the missing offset and cannot distinguish it.

| Packet | Without LL +4, with correct middle scale: mismatched Y / Cb / Cr | With LL +4 and correct scale |
| --- | ---: | ---: |
| flat | 0 / 0 / 0 | 0 / 0 / 0 |
| gradient | 5074 / 2323 / 2602 | 0 / 0 / 0 |
| canonical | 5104 / 2232 / 2461 | 0 / 0 / 0 |
| GoPro control | 5116 / 2319 / 2608 | 0 / 0 / 0 |

Each Y plane has 16,384 samples; each chroma plane has 8192. Without the LL
bias, all 2048 deepest LL samples across the four packets differ by 4 and
all 8192 coarsest reconstructed LL samples differ by 1. Adding only the
observed bias to the middle-shift replay yields exact comparison of **120
bands** (131,072 samples), **24 reconstructed LL buffers** (40,960 samples),
and **12 final p10 planes** (131,072 active samples). A separate comparison
at the finest boundary (after the vertical half, before horizontal) matches
**24 signed low/high strip planes** (131,072 samples). The old diagnostic and
its pinned discrepancy assertions have not been retuned.

## Reproduction

`tools/observe_cpu_host_picture_sdk.py` is an optional Linux x86_64 diagnostic.
Only the existing repository fixtures are supplied to the SDK. It verifies
the upstream tree and copies the two translation units to fresh scratch,
adding read-only hooks after successful band decode, after each internal LL
reconstruction and at the three finest vertical-to-horizontal strip sites.
It uses the same one-worker/metadata settings and YU64-to-planar normalization
as the Windows captures. With the original and observed Linux SDK both
matching the fixed Windows bytes, the stage data are reported as FNV-1a over
tight little-endian 16-bit words in CFHD order **Y/Cr/Cb**. The report also
prints SHA-256 identities for the matched packet and p10 capture. These are
bounded compatibility witnesses, not a normative CFHD or VC-5 oracle.

```sh
export TMPDIR=/tmp
cmake -S . -B build-sdk -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_BUILD_STANDALONE=OFF \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_BUILD_TESTS=ON
cmake --build build-sdk --target CFHDCodecStatic test_cpu_host_picture
python3 -B tools/observe_cpu_host_picture_sdk.py build-sdk
ctest --test-dir build-sdk -C Release -R '^(cpu_host_picture|cpu_inverse_plane_tail|test_decoder_cpu)$' --output-on-failure
```

The normal `cpu_host_picture` test is SDK-free. It pins 168 intermediate hashes
from the observer and compares every delivered active pixel directly against
`tests/fixtures/windows-oracle/*.sdk-p10`. It checks alignment, ownership,
Y/Cb/Cr order, immediate caller-input reuse, retained output across slot reuse,
deterministic replay, and explicit refusal of wrong requests, unsupported
profile settings and malformed framing/VLC/quantization. A failure in the
last band never publishes partial planes or damages another live output.

## Windows GOP1 highpass row gaps

The 320×192 control on #794 at `7ee7a126` parsed successfully but returned
`InvalidSample` during entropy decoding. In each of six coarsest chroma
highpasses, 20 active coefficients occupy a stride of 24 samples over
24 rows. The stream covers 576 positions. The decoder expected the end
marker after 480. The 352×192 packet also exercises gaps in luma and a
second chroma level.

For this profile, [highpass zero runs](../ENTROPY.md) include all positions
up to the 16-byte row pitch, even after the last row. Runs may cross rows.
The decoder checks the parser's pitch and count against its allocation,
rejects nonzero gap coefficients, and requires the exact end code and zero
bit padding. Raw LL still carries only active words. The SDK-free
`cpu_host_picture` test includes literal table-17 codes, both gap boundaries,
early and excessive runs, inconsistent descriptors and a tight LL control.

### Odd-width lowpass bands

The CPU decoder follows the pinned [YU64 read convention](../UPSTREAM.md#17-legacy-gop1-p10-yu64-lowpass-width).
Width selects the DC calculation. Word count selects the framing.

* At 720×480 the Y LL is 90×60 and each chroma LL is 45×60. The chroma
  bands use unsigned 16-bit reads with **+5** and signed upper saturation.
  Before this correction, using **+4** on all three channels produced
  28,645 Cb and 23,162 Cr differences, with zero Y differences. At 720×576
  the counts were 29,949 Cb and 6,236 Cr. Maximum error was two p10 codes.
* At 720×488 each chroma LL has 45×61 active words. The 5,490 bytes are
  followed by exactly two zero bytes before the trailer. The original
  parser rejected the packet. The CPU parser checks the exact chunk length,
  both fill bytes and the trailer. Only active bytes reach the LL decoder.
  At 704×488 the chroma width is 44 and no fill is present.

The SDK-free `cpu_host_picture` test constructs four independent flat
pictures at widths 80 and 96 and heights 64 and 72. Each uses zero detail
coefficients and DC words `16k - 5`. For this positive constant input
the first inverse divides by four, the middle stage drops the low bit,
and the final stage divides by four. The output is `k - 1` for the even
width rule and `k` for the odd rule. All 47,872 active samples are checked.
Six single-byte mutations of the fill and trailer fail while another ticket
retains its exact pixels. Literal LL vectors separately cover saturation,
signedness, offset, tight length and destination padding.

### Matched Windows packets

On Windows x64 MSVC 19.44 Release, `cpu_host_geometry` generates one
deterministic asymmetric YU64 source at each size and obtains a FilmScan3
packet from the frozen SDK. It masks volatile metadata only in the new
in-memory packet. Both decoders receive the same bytes. The SDK peer uses
the existing Phase 0 single-worker controls and ignores the external look
database. Two decodes on one handle and one on a fresh handle must agree.
A disagreement is UNQUALIFIED (CTest skip 77). The test checks the Full
CPU host output against every active top-down Y/Cb/Cr value after unpacking
YU64 and separately requires source PSNR above 35 dB on each plane.

| Geometry | Normalized packet FNV-1a 64 | Active samples | SDK mismatches | Source PSNR Y / Cb / Cr (dB) |
| --- | --- | ---: | ---: | --- |
| 320×192 | `181eed256386f13d` | 122880 | 0 | 57.73 / 64.74 / 64.48 |
| 352×192 | `7ed1e6c9eebe1473` | 135168 | 0 | 57.87 / 64.50 / 64.12 |
| 336×192 | `741e47bf15e0f0e9` | 129024 | 0 | 57.78 / 64.48 / 65.03 |
| 336×200 | `e8691231b96361bf` | 134400 | 0 | 57.78 / 64.75 / 64.93 |
| 720×480 | `9c3bab7bbfb0707d` | 691200 | 0 | 57.79 / 64.80 / 65.05 |
| 720×576 | `0c03b323327d8fb2` | 829440 | 0 | 57.80 / 64.96 / 65.11 |
| 720×488 | `9493aa8f6e8b3b39` | 702720 | 0 | 57.79 / 64.82 / 65.04 |
| 704×488 | `fa9666428074bc07` | 687104 | 0 | 57.78 / 64.90 / 65.11 |
| 1280×720 | `f02eae48a88b15b1` | 1843200 | 0 | 57.88 / 65.60 / 65.28 |
| 1920×1080 | `1cbecf19618fdadc` | 4147200 | 0 | 57.97 / 66.74 / 66.00 |
| 1920×1088 | `1aa62a29d625e015` | 4177920 | 0 | 57.97 / 66.71 / 66.01 |

The hashes identify this run. They do not determine the comparison result.
The eleven legacy compatibility checks cover 13,600,256 active samples. A separate
exploratory 64×64 source failed the per-plane quality threshold (30.83 /
41.25 / 33.11 dB) despite matching a single SDK decode of the same packet.
That size remains unqualified. See the [small-chroma reference limitations](../SMALL_CHROMA_ORACLE.md)
before drawing conclusions about the source of the loss.

```powershell
cmake -S . -B build -G "Visual Studio 17 2022" -A x64 -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_ENABLE_CUDA=OFF
cmake --build build --config Release --target test_cpu_host_picture test_cpu_host_geometry
ctest --test-dir build -C Release -R '^cpu_host_(picture|geometry)$' -V
```

## Fail-closed packet structure

The CPU parser requires the mandatory initial tag (`sample=1`, value `9`)
and the mandatory unsigned three-entry channel index at the next word. The
index stores big-endian byte lengths, not offsets or word counts. Each length
covers the lowpass header (including its start marker if present) through the
last level trailer, matching the upstream `channel_position + channel_size`
skip target. The inter-channel `(sample=1, channel-sample=3)` and
`(channel=62, n)` tags and final frame trailer are outside these extents. The
declared ends must match boundaries reached by parsing the actual bands and
level trailers; the last level extent must equal the channel extent.

Each channel declares three stages whose number and level are `3, 2, 1` in
order, with legacy wire types `3, 3, 5`, a band count of four, and highpass
width/height derived from the coded frame and chroma subsampling. The ten
mandatory stage fields must be present once at their stage; stage width/height
must independently agree with the frame, separate band dimensions are also
checked, and lowpass margins, stage borders and the LL divisor must be zero.
Mandatory tags are unsigned; optional tag signs do not satisfy mandatory
fields. The prescale table is required even in its legacy optional encoding,
and optional display height and interlaced flags, when present, are checked
rather than ignored.

The deliberately ignored advisory values are:

- legacy LL scale (45), required in each stage header but not the prescale;
- legacy band scale (54), optional only inside a highpass band and not the
  band quantization;
- optional-signed pre-channel frame metadata: copy protection (64), picture
  aspect (65/66), frame number (69), encoder version (79), requested
  quality (80/81) and encoded colorspace (91);
- input format (71): optional-signed, or positive when its value reaches the
  upstream threshold 100 (`COLOR_FORMAT_INPUT_FORMAT_TAG_REQUIRED` in
  `upstream/Codec/color.h`, which the frozen writer emits for source-format
  hints). Values below 100 are accepted only in the optional-signed form; the
  profile still requires encoded format (+84) to be 1;
- optional-signed pre-channel channel metadata: encoded channel count (92,
  value 1..2) and encoded channel number (93, value 0..1), each at most once.
  When both are present the index must be below the count; an index without
  a count is allowed. The values do not alter the coded samples and are not
  exposed by the API;
- optional-signed opaque metadata chunks `0x4002` (16-bit size field in
  4-byte word units) and `0x60xx` (24-bit size field in 4-byte word units);
  their contents are skipped after bounds checking, and multiple chunks are
  allowed before the channels.

Unrecognized, unsigned-advisory or in-channel occurrences are rejected rather
than treated as advisory. Positive channel metadata (92/93), duplicate or
out-of-range channel fields and a channel index at or above its count are
rejected. The positive input-format threshold and the signed channel metadata
follow the [#47 assessment and prototype](https://github.com/louis-0hrs/HyperCine/issues/47#issuecomment-8234733004);
the [public AVI audit](macos-decode-p7/public-native-boundary-20261230.md)
recorded the pre-admission refusal, and the [admission observation](macos-decode-p7/public-native-admission-20261231.md)
now reports 96/96 public CpuHost pictures with the published digest
comparison.

Decision record (2026-12-31): the positive input-format tag (71) is accepted
for every value at or above the upstream threshold 100, not only 100 or 120,
because the frozen upstream writer emits that required form for source-format
hints (`COLOR_FORMAT_INPUT_FORMAT_TAG_REQUIRED`). Values below 100 are
accepted only in the optional-signed form; positive values below 100 are
refused. The profile still requires encoded format (+84) to be 1, so admission
of the advisory hint does not change the coded format or sample processing.
Encoded channel count (92) is accepted only as optional-signed 1..2 and
channel number (93) only as optional-signed 0..1, each at most once before the
channels, with index below count when both are present. These channel values
are advisory admission metadata: they do not alter coded samples and are not
surfaced by the API, so callers cannot read channel identity from a decoded
picture. Positive 92/93, duplicates and out-of-range values remain refusals.

The facade regression mutates each of the eight fields from the independent
HOLD review separately. Each yields a Failed ticket with neither host nor
device output, releases successfully, and leaves a retained Ready ticket
and all of its active samples unchanged. Additional controls cover the last
channel, stage completeness, duplicates, sign and height disagreement, and
exact pixels when only the advisory scales are changed.

The same facade regression now also checks the input-format and channel
admission controls: 9 accepted metadata variants (positive input format 100
and 120, optional-signed channel metadata alone and combined) and 12 refusal
controls (+71 below 100, unsigned 92/93, duplicates, out-of-range counts or
indices and an index at or above the count). The printed admission marker uses
counters incremented after each completed accepted/refused check, so the
reported numbers are derived from executed controls rather than literals.
Each accepted metadata variant must reproduce the existing SDK p10 control
picture exactly. All 24 packets of the frozen public
`upstream/Example/videos/CFHDsample422.AVI` must parse in the CPU profile and
decode Ready at 96 output pictures (24 packets at Full, Half, Quarter and
Eighth) with the expected geometry and p10 sample range. Those 96 Ready
pictures are a structural/API admission check only: the test checks ticket
state, output descriptors, plane geometry and p10 range, not pixel equivalence
against the AVI reference or a product/conformance qualification. The
independent 24-picture reconstruction evidence remains the separate
[#381 manual diagnostics](WINDOWS_AVI_CPU_LAYERS_20261230.md).

## Deliberate limits

This full-picture evidence covers explicitly selected `CpuHost` output; see
[CPU_HOST_REDUCED.md](CPU_HOST_REDUCED.md) for the separate reduced contract. The parser
admits a 3-level, uncropped, wavelet-aligned progressive spatial GOP1 legacy
CFHD profile, with codebook 17, raw LL, tag 83 `0x2000`, no difference/peak
coding, width a multiple of 16 and height a multiple of 8. Input is bounded
by the configured geometry, 1920×1088, and the facade's 32 MiB packet cap;
these are resource ceilings. The Windows checks above cover only the named packets.
Storage is bounded by the validated geometry and 1–4 slots. Signed
coefficient or stage overflow is refused. No device view or event is
produced, and no SDK, GPU, external decoder or resize fallback participates
in reconstruction. The CPU implementation uses four aligned scratch rows
per stage, not a full-height temporary strip. Active metadata is not applied;
this is coded YUV, not a converted display color space.

No product qualification for #13, #16, #47, #120, #383 or #782 follows from
the four fixtures. Broader geometry and packet/overflow qualification,
macOS/Windows native evidence, SIMD, 1080p matched captures, interlaced/GOP2
and generation-quality evaluation remain separate.
