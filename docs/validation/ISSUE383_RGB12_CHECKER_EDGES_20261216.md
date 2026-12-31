# Issue 383: native 12-bit RGB/RGBA checker and edges on the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt records slice B of the FFmpeg-only generation control: the native
`gbrp12le` and `gbrap12le` layouts now admit the `checker` and `edges`
patterns. It adds no gate, no tolerance and no quality threshold.

## Exact identities

| Item | Value |
| --- | --- |
| Branch | `feat/issue383-rgb12-checker-edges-20261216` |
| Stack base | Draft [#596](https://github.com/louis-0hrs/HyperCine/pull/596) head `65d986d2a9f4f579860277edae32782e90cedada`, tree `43e0c478fa2f607039b8fdba29fe57922687d6a8` |
| PR base branch | `feat/issue383-rgb12-format-20261216` (base `codex/issue383-repeat-evidence` at `fc37b5f04dbb3799ed430a54a6efd1e9e67ae3f0`) |
| Tested code commit | `d222f09c84dd80f610cc2ba4ff684a86c15e139b`, tree `17c451d01c13e701d6fbba87bcba00ccaf0ba0b4` |
| `tools/measure_cfhd_generations.py` | blob `297bd0276c8867b3b92c91162b1d2637f0d7a18c`, SHA-256 `b287520b0f7c631bdc75047db946a44118fb759b267fc8a75832c0f55921668f`, 33,303 bytes |
| `tests/test_generation_control.py` | blob `35f93090ec31e1abcbafe21f93422328a740aa78`, SHA-256 `937a2e3cb99ac602b4c481504119171d76604153098e06b1c423df9b5d3f27d0`, 107,534 bytes |
| `docs/VALIDATION_CONTRACT.md` | blob `5b310c13dde5ee2c06d37deb2bf08aed3debe6d4`, SHA-256 `f3634ad3bbfbb79da992a9791cb145f215f3a784b478ffa30801f18eff1224de`, 21,182 bytes |
| FFmpeg executable | `ffmpeg.exe` `9.0.2-essentials_build-www.gyan.dev`, SHA-256 `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec`, 105,423,872 bytes |
| Frozen `upstream/` | `git diff <stack base>..HEAD -- upstream/` empty; no `upstream/` change |

Host: Windows 11 build 10.0.26100, x86_64 (AMD64), AMD EPYC 7601 with 16
logical CPUs, about 11.0 GiB visible memory, Python 3.12.10. CPU only; no GPU
path involved. FFmpeg 9.0.2 essentials build (MSYS2 GCC 16.2.0).

## Capability measured in this lane

`ffmpeg -hide_banner -h encoder=cfhd` lists exactly
`yuv422p10le gbrp12le gbrap12le`. No Bayer format is listed by the encoder
and none is admitted. The four real reports below all completed with exit 0.

The report metadata fields remain the observed state recorded by #596:
`color_range=unknown`, `color_space=unknown`, `color_primaries=unknown`,
`color_transfer=unknown`, `chroma_location=unspecified`. No new `ffprobe`
probe was run in this slice; these fields are not claimed as newly measured
here.

## Change under test

- `tools/measure_cfhd_generations.py`: only the `patterns` tuple of the two
  12-bit RGB rows changes. `gbrp12le` admits `("flat", "ramp", "edges",
  "checker", "noise")`; `gbrap12le` admits `("flat", "ramp", "edges",
  "checker", "alpha-ramp")`. The existing `pattern()` generator already
  applies the selected pattern to every plane, including the separate fourth
  `A` plane of `gbrap12le`. `yuv422p10le`, the other admitted patterns, the
  CLI, report fields, plane order, domain, peak, scratch/budget, decoder
  repeats and `upstream/` are unchanged — 2 added and 2 removed lines.
- `tests/test_generation_control.py`: the `edges`/`checker` refusals for
  `gbrp12le` become admission checks; the `alpha-ramp`/`gbrp12le`,
  `noise`/`gbrap12le` and 8-bit alias refusals remain. Seven new tests:
  three admission controls and four mutation controls. The new tests cover
  checker parity on every plane, the half-width edges step with isolated
  impulses on every plane, format-aware CLI reports for all four
  format/pattern combinations, and five new mutant behaviors (one mutation
  method kills two of them).
- `docs/VALIDATION_CONTRACT.md`: adds the GBR(A) `checker`/`edges`
  semantics, the full `0..4095` domain, the separate patterned `A` plane and
  the continued absence of TV-range counters. The platform wording is
  generalized from Linux-only to FFmpeg-only with the host recorded in each
  receipt.

## What actually ran

Single case per report, 128x64, generations 1..50 feeding the immediately
previous decoded frame into the next encoder, generation-1 repeats and a fresh
per-run private scratch tree. Each report has **105 ffmpeg children**
(50 encodes, 50 primary decodes, four fresh repeat decodes and one
same-process pair child) and failed closed on any unexpected scratch entry or
overshoot.

Matrix (film3 only), four reports completed with exit 0 and valid published
JSON — 200 generations, 400 encode/decode steps and 420 ffmpeg children:

| Local report | Bytes | SHA-256 | Scratch peak | Scratch budget |
| --- | --- | --- | --- | --- |
| `gbrp12le-checker-film3.json` | 170,614 | `fa720b7e5034a08b3b4bb7404ab068753465d3ba551ebabc39f2e333642300c8` | 6,535,812 | 57,639,018 |
| `gbrp12le-edges-film3.json` | 184,948 | `7deb416a774f462c3f02e64955aa5a7b0a5064b4c6becfd5b46ff1450b213a27` | 5,712,596 | 57,639,018 |
| `gbrap12le-checker-film3.json` | 207,915 | `b426ee972261bce7c95483f38351e25a46a29429b40771df0ab3ac1d8eaa684d` | 8,652,316 | 59,375,722 |
| `gbrap12le-edges-film3.json` | 222,249 | `efb6b54d15755486d5150b47c866f4ecce217886814a1bfd043b645f786fe109` | 7,521,900 | 59,375,722 |

Reports were retained locally outside Git and produced with the pinned
executable (path placeholders are local, not committed):

```sh
python -B tools/measure_cfhd_generations.py \
  --ffmpeg <ffmpeg.exe> --ffmpeg-sha256 <sha256> \
  --case <checker|edges> --quality film3 \
  --pixel-format <gbrp12le|gbrap12le> --output <local-report.json>
```

A fifth local run repeated `gbrp12le` `checker` `film3` (105 further ffmpeg
children) and was **byte-identical**: 170,614 bytes, SHA-256
`fa720b7e5034a08b3b4bb7404ab068753465d3ba551ebabc39f2e333642300c8`.

## Report consistency checks

All four reports passed an independent re-derivation from the report bytes:

- component names are exactly `G`, `B`, `R` (and separate `A` for
  `gbrap12le`) in stored order; no report contains `Y`, `U` or `V`;
- 50 rows, generations 1..50, 49/49 predecessor links per report and
  **196/196 total** (`input_sha256` of generation 1 equals `source_sha256`,
  each later input equals the previous output);
- `PSNR == Infinity` iff MSE is zero; otherwise the PSNR recomputes as
  `10*log10(4095**2 / MSE)`; `changed_samples == 0` iff
  `max_abs_error == 0`, and zero changed samples imply zero MSE and zero
  signed bias;
- `component_extrema` contains exactly `min`, `max`, `at_zero`, `at_4095` and
  stays within `0..4095`; `below_tv_min`/`above_tv_max` are absent;
- `equals_previous`, `equals_first`, `earlier_equal_generation`,
  `initial_lossless`, `no_extra_loss_in_measured_generations` and
  `observed_final_stable_since_generation` match the recomputed digests;
- all five fresh-process and both same-process generation-1 repeat digests
  equal the primary generation-1 decoded frame digest;
- alpha is present and compared separately in every comparison.

## Measured RGB(A) vectors

### `gbrp12le` checker — `film3`

Input is `0`/`4095` alternating on an even `(x + y)` grid in all planes.
Generation 1 vs source: G `59.1275 dB` / max 5 / 8,192 changed;
B `49.6324 dB` / max 14 / 8,192 changed; R `49.6324 dB` / max 14 /
8,192 changed. Generation-1 extrema: G min 4, max 4090, at_zero 0,
at_4095 0; B/R min 13, max 4081, at_zero 0, at_4095 0.

Generations 2..50 are byte-identical to generation 1 (`equals_first` true
for all 49 later rows, `equals_previous` true for 49 rows; generation 1
reports `earlier_equal_generation: null`, generations 2..50 report `1`).
`observed_final_stable_since_generation = 1`,
`initial_lossless = false`, `no_extra_loss_in_measured_generations = true`.
Generation 50 vs source equals generation 1 vs source. The encoded AVI is
26,514 bytes at generations 1..50.

### `gbrp12le` edges — `film3`

Input is the half-width step with one isolated `4095` sample at `(61, 5)` in
the low half and one isolated `0` sample at `(67, 11)` in the high half in
all planes. Generation 1 vs source: G `68.4822 dB` / max 21 / 614 changed;
B `66.4904 dB` / max 20 / 605 changed; R `66.4904 dB` / max 20 / 605
changed. Generation-1 extrema: G min 0, max 4095, at_zero 3,873,
at_4095 3,705; B/R min 0, max 4095, at_zero 3,879, at_4095 3,708.
`initial_lossless = false`, `no_extra_loss_in_measured_generations = false`,
`observed_final_stable_since_generation = null`; no generation repeats an
earlier output (`equals_previous` 0, `equals_first` false for rows 2..50,
`earlier_equal_generation` is `null` for every row).

| Generation | G PSNR vs source | G max | G PSNR vs previous | G max |
| --- | --- | --- | --- | --- |
| 1 | 68.4822 | 21 | 68.4822 | 21 |
| 2 | 67.1083 | 20 | 77.8456 | 4 |
| 5 | 64.1732 | 24 | 78.9585 | 4 |
| 10 | 59.0880 | 31 | 76.0553 | 3 |
| 25 | 48.3752 | 56 | 71.4411 | 5 |
| 50 | 40.0216 | 139 | 70.2239 | 13 |

At generation 50 vs generation 1: G `40.0786 dB` / max 139 / 4,296
changed; B/R `40.1852 dB` / max 112 / 4,331 changed. At generation 50 vs
source: G 4,336 changed, B/R 4,347 changed. Generation 50 vs previous:
B/R `70.2802 dB` / max 5 / 4,062 changed. The encoded AVI is 10,042 bytes
at generations 1..10, 10,050 at generation 25 and 10,070 at generation 50.
Drift is measured and reported, not converted into a pass/fail threshold.

### `gbrap12le` checker and edges — `film3`

G/B/R metrics and extrema are identical to the corresponding `gbrp12le`
report above. The fourth plane `A` carries the same checker or edges
pattern (`at_zero = 4,096`, `at_4095 = 4,096` at generation 1) and is reported
as a separate component in every comparison:

- `gbrap12le` checker: A is `Infinity` / max 0 / 0 changed in every
  comparison and every generation; `initial_lossless = false`,
  `no_extra_loss_in_measured_generations = true`,
  `observed_final_stable_since_generation = 1`; 49/49 `equals_first` for
  rows 2..50 and 49/49 `equals_previous`; the encoded AVI is 34,110 bytes.
- `gbrap12le` edges: A is `Infinity` / max 0 / 0 changed in every
  comparison and every generation; `initial_lossless = false`,
  `no_extra_loss_in_measured_generations = false`,
  `observed_final_stable_since_generation = null`; no generation repeats
  an earlier output; the encoded AVI is 11,494 bytes at generations 1..10,
  11,502 at generation 25 and 11,522 at generation 50.

No alpha error was measured on these two vectors; this is a measured result
for this FFmpeg build and these patterns, not a general claim that alpha is
lossless.

## Decoder repeat evidence

For all four reports the five fresh-process decoder repeat digests and the
two same-process decoder-instance digests are identical to the primary
generation-1 decoded frame digest. The same-process pair is two decoder
instances in one child, not one session, not an adaptive sequence and not an
independent pixel oracle.

## Tests actually run

Baseline on the #596 head before the change:
`python -B -m unittest tests.test_generation_control` — **82 tests, 81 PASS,
one Windows-only junction SKIP**, 32.851 s.

Red before the tool change: the updated refusal test and the new tests
failed — **89 tests, 15 errors, one skip**.

At the tested code commit `d222f09`, `tests/test_generation_control.py`:
**89 tests, 88 PASS and one Windows-only junction SKIP**, zero failures in
normal Python (63.883 s) and in `python -O` (63.037 s), run as
`python -B -m unittest tests.test_generation_control` and
`python -O -B -m unittest tests.test_generation_control`.

Seven tests are new: `test_rgb_checker_pattern_is_admitted_for_every_plane`,
`test_rgb_edges_pattern_is_admitted_for_every_plane`,
`test_rgb_checker_edges_cli_publish_format_aware_reports`,
`test_removed_rgb_checker_edges_admission_is_refused`,
`test_gbrap12le_checker_keeps_alpha_as_its_own_patterned_plane`,
`test_gb_plane_name_swap_in_checker_changes_the_report` and
`test_rgb_checker_chain_reuses_the_previous_result_not_the_source`.
The existing YUV tests are unchanged and still pass.

Mutation controls use disposable copies of the control module; production is
untouched. The four new mutation tests kill five mutant behaviors:

- removed `checker`/`edges` admission for both RGB formats: the mutant
  refuses both patterns while keeping `noise` and `alpha-ramp`;
- flattened only `A` in the `gbrap12le` checker: four planes remain, but
  `A` becomes flat 2,048 instead of carrying the pattern;
- `A -> R` plane alias (`("G", "B", "R", "R")`): `A` disappears and one
  alpha change is misreported on `R`;
- G/B plane-name swap (`("B", "G", "R")`): the report names and the
  changed-sample result swap planes;
- source reuse (`step(source, generation)` instead of
  `step(previous, generation)`): the mutant repeats generation 1 and
  reports `equals_first = true`, while the production chain feeds the
  previous decoded result.

The existing mutation controls (removed domain check, aliased alpha plane,
YUV 1023 peak for RGB) remain and pass.

## Not claimed

FFmpeg-only control: no HyperCine, GoPro or external decoder pixel
correctness; actual quant/prescale tables stay `NOT_MEASURED`; no quality
threshold or tolerance is derived from these values. The six-quality matrix
for `checker`/`edges` (only `film3`), the five non-`film3` qualities for
RGB noise (as in #596), more than 50 generations, 1080p/4K, private corpus,
GPU/CUDA/Metal/Vulkan, Bayer, HyperCine→HyperCine, GoPro→GoPro, alternating
chains, the HyperCine decoder, VC-5/normative conformance, a new Linux
report or a new YUV report are `NOT_RUN`. The YUV default is unchanged by
the two-line RGB table diff and its existing tests pass; no new YUV actual
report was run. The 12-bit GBR(A) path is not a claim that alpha is
lossless.
