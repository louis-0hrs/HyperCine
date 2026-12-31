# Issue 383: native 12-bit RGB/RGBA pixel format on the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt records the slice-A extension of the FFmpeg-only generation
control to the native `gbrp12le` and `gbrap12le` layouts. It adds no gate, no
tolerance and no quality threshold.

## Exact identities

| Item | Value |
| --- | --- |
| Branch | `feat/issue383-rgb12-format-20261216` |
| Stack base | [#563](https://github.com/louis-0hrs/HyperCine/pull/563) head `fc37b5f04dbb3799ed430a54a6efd1e9e67ae3f0`, tree `ee61237e44f78784d8fd605db06ec92b2f3a2fa3` |
| PR base branch | `codex/issue383-repeat-evidence` |
| `tools/measure_cfhd_generations.py` | `c44f572808d7828ffa62e413d0377eafd2fb5fd8f4ba4d72cf0ad5a44da60944`, 32,577 bytes |
| `tests/test_generation_control.py` | `51209543e6afd53faccdc5f0b38ecb67d4a669bfb6efc62cd712d13faefd4402`, 92,632 bytes |
| `docs/VALIDATION_CONTRACT.md` | `a796b8bfe77b4667a19b726c2a1a417fb738903c90a03086c0fc93d96678b0e7`, 19,910 bytes |
| FFmpeg executable | `/usr/bin/ffmpeg` `7.1.5-0+deb13u1`, SHA-256 `e8a8d46f5225f3062cec7c07fb145d58ae73c603cb740dcd5bad34bfb54e455a` |
| Frozen `upstream/` | `git status --porcelain upstream/` empty; no `upstream/` change |

Host: Linux `6.12.107+deb13-amd64` x86_64, 48 logical CPUs, Python 3.13.5.
CPU only; no GPU path involved. Pinned Debian FFmpeg build with GCC 14.2.0.

## Capability measured in this lane

`ffmpeg -h encoder=cfhd` lists exactly `yuv422p10le gbrp12le gbrap12le`. No
Bayer format is listed by the encoder and none is admitted. A 128x64 encode/
decode round-trip returned rc 0 with decoded sizes **49,152 bytes** for
`gbrp12le` and **65,536 bytes** for `gbrap12le`.

`ffprobe` of both CFHD AVIs reports the actual metadata state:
`color_range=unknown`, `color_space=unknown`, `color_primaries=unknown`,
`color_transfer=unknown`, `chroma_location=unspecified`. No color flags are
passed for a GBR(A) frame; the report records this state instead of requested
flags.

## Change under test

- `tools/measure_cfhd_generations.py` has an explicit `PIXEL_FORMATS` table.
  `yuv422p10le` remains the unchanged default; `gbrp12le` and `gbrap12le` are
  admitted only by exact name. `gbrp`, `gbrap`, 8-bit or other spellings are
  refused before any encoder/decoder process starts.
- Plane names are the stored order `G`, `B`, `R` (and `A` for `gbrap12le`);
  they are never emitted as `Y`, `U`, `V`. `component_extrema` for RGB carries
  `min`, `max`, `at_zero`, `at_4095` and no TV-range counters. PSNR uses a
  peak of 4095 and the sample domain is `0..4095`; 4096 and 0xFFFF are refused.
- `scratch_generation_bytes`, `scratch_budget_bytes`, `-fs` bounds, frame byte
  sizes, `FFmpegControl.decode`, `decode_pair` and `__call__` use the
  format-specific plane counts. `yuv422p10le` stays at 32,768 frame bytes and
  the 50-generation budget of 55,902,314 bytes; `gbrp12le` is 49,152 bytes and
  budget 57,639,018; `gbrap12le` is 65,536 bytes and budget 59,375,722.
- `--pixel-format` was added to the CLI; the default remains `yuv422p10le`.
  Generation-1 repeat totals remain four fresh-process decodes and two
  same-process decoder instances; no other generation does repeat work.
- `docs/VALIDATION_CONTRACT.md` documents the RGB(A) fields, alpha separation,
  the actual metadata state and the limits.

## What actually ran

Single case per report, 128x64, generations 1..50 feeding the immediately
previous decoded frame into the next encoder, with the generation-1 repeat
checks and a fresh per-run private scratch tree. Each report has **105
ffmpeg children** (50 encodes, 50 primary decodes, four fresh repeat decodes
and one same-process pair child) and failed closed on any unexpected scratch
entry or overshoot.

Matrix, all 15 reports completed with exit 0 and a valid published JSON:

- `gbrp12le` and `gbrap12le` ramp, six quality options each
  (`film3`, `film2`, `film1`, `high`, `medium`, `low`);
- `gbrp12le` seeded noise and flat at `film3` only;
- `gbrap12le` alpha-ramp at `film3` only (G/B/R flat 2048, A=(17x+31y) mod 4096).

Reports were retained locally outside Git; each was produced by:

```sh
python3 -B tools/measure_cfhd_generations.py \
  --ffmpeg /usr/bin/ffmpeg --ffmpeg-sha256 "$SHA" \
  --case <case> --quality <quality> --pixel-format <format> \
  --output <report.json>
```

| Report (local) | Bytes | SHA-256 |
| --- | --- | --- |
| `gbrp-ramp-film3.json` | 168,465 | `3fadcde8481127916fa6a2fb0b2669ecebfb1f45be98f8c72d8a13b714a3a09d` |
| `gbrp-ramp-film2.json` | 168,465 | `00046e2c41f1b899411a544eafed7d75bafc9108f243c077212d8fd5d7241446` |
| `gbrp-ramp-film1.json` | 168,465 | `27ff7ac0295df04be9e3077457e8b0dd1985717b1634b850a79ebcfecbfbb043` |
| `gbrp-ramp-high.json` | 168,159 | `15bbc67df5af74ca56972b500ff21024a815734b4bf9406e9b3c1d328e86f955` |
| `gbrp-ramp-medium.json` | 168,363 | `fab3c5dd13f4659fa1cf84cd88def32b08aa5bf97bf45e1dfacfd0f15033ae63` |
| `gbrp-ramp-low.json` | 168,057 | `522200909491124fc195e263d6f9dae8236f40a85797a0fafb52b04a7080c555` |
| `gbrap-ramp-film3.json` | 211,251 | `0abea910f8dd6a0865ddb16173d207ffd36a03f03c2f4de9d2b91c8813a9a31a` |
| `gbrap-ramp-film2.json` | 211,259 | `84daf10b7ae764b4daabcadd2b1ca9cd5e23942d807677c5423a7b1fd151ea60` |
| `gbrap-ramp-film1.json` | 211,237 | `ae89e7e0092900805ed8e258cc43ac5e6749db6b999bf6e0f463848ef3f352a6` |
| `gbrap-ramp-high.json` | 210,933 | `edae52c91debb373222a0ea5b74142696bfe4773c3f7f5303c891e8207f5378e` |
| `gbrap-ramp-medium.json` | 211,094 | `b55b773411207ea432c82c140e23f4035e251f681d67a6c00337b60e9bf4337a` |
| `gbrap-ramp-low.json` | 210,856 | `48ce5279ae668cf120c1453f3916465fa13c1b79b8a2f8dc21e04efbeea04ef7` |
| `gbrp-noise.json` | 185,241 | `09200cac8965aa13c8a94534b012656259ee632ff65d1e7af629dfac697bcc8f` |
| `gbrp-flat.json` | 168,815 | `938ccf46530029bf824ffaedb029fc02ab4fa52f8ab6e68572bb3b78035378db` |
| `gbrap-alpha-ramp.json` | 211,677 | `d366e6fa593eb5d1256ea2cede81681a0f9e65fce5c923cab5fc6ed2155d544c` |

Every report passed the consistency checks: component names are exactly the
format's planes in stored order; `PSNR == Infinity` iff MSE is zero;
`changed_samples == 0` iff `max_abs_error == 0`; `equals_previous`,
`equals_first` and `earlier_equal_generation` match the recomputed digests;
no RGB report contains `below_tv_min`/`above_tv_max`; RGB extrema stay inside
0..4095.

## YUV regression guard

The unchanged default path was rerun on this tree for `ramp`/`film3` and
compared with a report produced by the pre-change runner in the same lane.
After ignoring `runner_sha256` (which necessarily changes with the file), the
two JSON documents are **equal**; the existing YUV fields and values are
unchanged, including `pixel_format=yuv422p10le`, `range=tv`, `matrix=bt709`,
`chroma_location=left`, Y/U/V plane names, TV counters and the 55,902,314-byte
budget.

| Value | Pre-change | This tree |
| --- | --- | --- |
| gen 1 vs source, Y PSNR | 59.3240 dB | 59.3240 dB |
| gen 2 vs gen 1, Y PSNR | 61.8963 dB | 61.8963 dB |
| gen 5 | 50.0635 dB | 50.0635 dB |
| gen 10 | 41.9643 dB | 41.9643 dB |
| gen 25 | 32.2037 dB | 32.2037 dB |
| gen 50 | 25.4843 dB | 25.4843 dB |
| gen-50 max Y error | 137 | 137 |
| gen-50 changed samples | Y 8,192 / U 4,096 / V 4,096 | Y 8,192 / U 4,096 / V 4,096 |

No fixed point or cycle was observed in the 50-generation YUV run. The quoted
values in the plan are reproduced exactly; no drift was measured on the YUV
default.

## Measured RGB(A) vectors

### `gbrp12le` ramp — all six quality levels

Input plane values `(13x+7y+29c) mod 4096`, 128x64, planes G/B/R. For every
one of the six quality levels and every generation 1..50, G/B/R are
byte-identical to the source and to generation 1: `changed_samples=0`,
`max_abs_error=0`, `psnr_db="Infinity"`, `initial_lossless=true`,
`no_extra_loss_in_measured_generations=true`,
`observed_final_stable_since_generation=0`. No nonzero sample error was
observed anywhere in the 300 measured rows; there is no drift to report for
this vector. The encoded AVI is 8,642 bytes at generation 1 and 8,642 bytes
at generation 50 for each level.

This is the exact-ramp vector; it does not expose whether the chain reused
the original frame. The seeded noise vector below is the one that does.

### `gbrp12le` seeded noise — `film3`

128x64x3, uniform 12-bit values from `0x1337BEEF`, all planes. Generation 1
vs source: G `52.1412 dB` / max 42 (7,875 of 8,192 changed); B `50.0226 dB`
/ max 51; R `49.9543 dB` / max 56. Generation 50 vs source: G `33.2965 dB`
/ max 195. Every generation 2..50 changed every one of G, B and R.

| Generation | G PSNR vs gen 1 | G max abs error |
| --- | --- | --- |
| 2 | 66.7327 | 5 |
| 5 | 55.0551 | 11 |
| 10 | 48.0545 | 39 |
| 25 | 39.5810 | 95 |
| 50 | 33.5295 | 175 |

These reproduce the lane probe's quoted order exactly: 52.1412/42,
66.7327/5, 55.0551/11, 48.0545/39, 39.581/95, 33.5295/175 and 33.2965/195.

### `gbrp12le` flat — `film3`

All planes 2048. Generation 1 vs source: `changed_samples=0`, max 0, PSNR
`Infinity`, `initial_lossless=true`; all 50 generations report the same
frame. No drift.

### `gbrap12le` ramp — all six quality levels

G, B and R stay byte-identical to the source at every generation. The fourth
plane is reported as its own component at every generation and at all six
quality levels, and it is **not** lossless:

| Quality | A gen 1 vs source | A gen 1 max | A gen 50 vs gen 1 | A gen 50 vs source |
| --- | --- | --- | --- | --- |
| `film3` | 62.3123 dB | 6 | 29.6009 dB | 29.4081 dB |
| `film2` | 62.3123 dB | 6 | 29.6032 dB | 29.4104 dB |
| `film1` | 62.3123 dB | 6 | 29.6138 dB | 29.4207 dB |
| `high` | 62.3123 dB | 6 | 29.6143 dB | 29.4212 dB |
| `medium` | 62.3123 dB | 6 | 29.6172 dB | 29.4240 dB |
| `low` | 62.3123 dB | 6 | 29.5764 dB | 29.3846 dB |

At `film3`: generation-1 A has `changed_samples=8192`, `max_abs_error=6`,
`signed_bias=-3.0383`; generation 50 vs generation 1 has max 197; generation
50 vs source has max 200. No claim that alpha is lossless is made.

### `gbrap12le` alpha-ramp — `film3`

128x64x4, G/B/R flat 2048, A=`(17x+31y) mod 4096`. G/B/R are exact at every
generation (`changed_samples=0`, PSNR `Infinity` at generation 1 vs source).
Alpha is measured separately at every generation:

| Comparison | A PSNR | A max abs error | A changed samples |
| --- | --- | --- | --- |
| gen 1 vs source | 65.3352 dB | 16 | 8,151 |
| gen 2 vs gen 1 | 65.1104 dB | 18 | 8,181 |
| gen 5 vs gen 1 | 52.5686 dB | 31 | 8,189 |
| gen 10 vs gen 1 | 44.6870 dB | 55 | 8,189 |
| gen 25 vs gen 1 | 35.2059 dB | 162 | 8,189 |
| gen 50 vs gen 1 | 28.6254 dB | 327 | 8,189 |
| gen 50 vs source | 28.5107 dB | 336 | 8,190 |

Generation-1 A `signed_bias` is `-1.9763`. These reproduce the lane probe
exactly: gen 1 `changed=8151`, max 16, PSNR 65.3352; gen 50 vs gen 1
`changed=8189`, max 327, PSNR 28.6254; gen 50 vs source max 336, PSNR
28.5107. Included in the report's `component_extrema` for A are `min`, `max`,
`at_zero` and `at_4095` only.

## Decoder repeat evidence

For all 15 reports the five fresh-process decoder repeat digests and the two
same-process decoder-instance digests are identical to the primary generation-1
decoded frame digest. The same-process pair is two decoder instances in one
child, not one session, not an adaptive sequence and not an independent pixel
oracle.

## Tests actually run

`tests/test_generation_control.py`: **82 tests, 81 PASS and one Windows-only
junction SKIP** in normal Python and in `python3 -O`, zero failures
(`python3 -B -m unittest tests.test_generation_control`, 9.6 s normal,
10.3 s `-O`). Fifteen tests are new: stored plane names, alpha separation,
4095 peak, 0..4095 domain, wrong format/plane/sample/alpha refusals, no
TV-range counters, chained-previous input, RGB scratch/budget sizes, seeded
patterns, format request in `FFmpegControl`, format-aware CLI report and CLI
refusals, and three mutation controls. The existing YUV tests are unchanged
and still pass.

Mutation controls in the same file, all green as written and each proving the
production check: removed domain check accepts a 4096 sample; aliased alpha
plane (`("G","B","R","R")`) loses the `A` component and misreports the alpha
difference on `R`; using the YUV 1023 peak for RGB changes the PSNR score.

An explicit manual mutation control was also run on the lane: the format
check in `_validated_pixel_format` was changed from
`type(pixel_format) is not str or pixel_format not in PIXEL_FORMATS` to
`type(pixel_format) is not str`, then the targeted RGB refusal test was run
(exit 1; unknown `gbrp` reached a `KeyError` instead of a refusal). The
original bytes were restored and the same targeted test passed (exit 0). The
restored file hashes to `c44f5728...a44da60944`, identical to the committed
tool.

## Not claimed

FFmpeg-only control: no HyperCine, GoPro or external decoder pixel
correctness; actual quant/prescale tables stay `NOT_MEASURED`; no quality
threshold or tolerance is derived from these values. No Bayer format exists in
`ffmpeg -h encoder=cfhd` and none is admitted. GPU/CUDA/Metal/Vulkan, Windows,
macOS, 1080p/4K, private corpus, HyperCine→HyperCine, GoPro→GoPro, alternating
chains, the HyperCine decoder, VC-5/normative conformance, `checker`/`edges`
real runs and the five non-`film3` quality levels for the RGB noise vector are
`NOT_RUN`. The 12-bit GBR(A) path is not a claim that alpha is lossless.
