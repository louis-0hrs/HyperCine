# Issue 383: native 12-bit RGB/RGBA paths on the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt records the native 12-bit `gbrp12le` and `gbrap12le` paths added
beside the unchanged `yuv422p10le` default. It adds no threshold or tolerance.

## Exact identities

| Item | Value |
| --- | --- |
| Branch | `feat/issue383-rgb12-pixel-formats-20261216` |
| Stacked on | #563 head `fc37b5f04dbb3799ed430a54a6efd1e9e67ae3f0`, tree `ee61237e44f78784d8fd605db06ec92b2f3a2fa3` |
| Current `origin/main` observed | `aaf8292250cdb62da7822db1c375884367999d02` |
| `tools/measure_cfhd_generations.py` | `6214bb6423ffe4535f2c1f0ce3c04fe13e4e32d6f1a03f0793c7bfc22d52f9a5`, 33,962 bytes |
| `tests/test_generation_control.py` | `ee0c721c2727d887ca166140b89517d1b0b9b2493c3c17b1a602607d0ff27a64`, 118,473 bytes |
| `docs/VALIDATION_CONTRACT.md` | `a1deffbe45651470fb2e3b498f3c0c3843e4d0e0007076f5f5e0d499572295e7`, 20,035 bytes |
| FFmpeg executable | `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec`, 105,423,872 bytes |
| Runner SHA-256 in every report | `2de4f1c21e7ba1511b6a4a8fa95c9422bfdbe110b2170a7bae89254e5183f06e` |
| Frozen `upstream/` | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`, `git status --porcelain upstream/` empty |

File digests and sizes in the identities table are over the staged LF blobs.
The reports' `runner_sha256` (`2de4f1c21e7ba1511b6a4a8fa95c9422bfdbe110b2170a7bae89254e5183f06e`,
34,667 worktree bytes) is over the executed CRLF worktree copy of the same
runner; both identify the same source lines.

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10, MSVC
19.44.35229.0 (Build Tools 17 2022), CMake/CTest 3.31.12, Ninja 1.13.2.
FFmpeg: `9.0.2-essentials_build-www.gyan.dev`, built with GCC 16.2.0 (MSYS2).
CUDA, Vulkan and Metal are off; no GPU path is involved.

## Change under test

- `PIXEL_FORMATS` admits only the exact names `yuv422p10le` (default),
  `gbrp12le` and `gbrap12le`. `gbrp`, `gbrap` and other aliases are refused
  before any process. Bayer is not admitted by this control.
- `gbrp12le` has three full-resolution planes `G`, `B`, `R`; `gbrap12le`
  has four `G`, `B`, `R`, `A`. Comparisons and extrema use those stored
  names, never `Y`/`U`/`V`. The sample domain is 0–4095; PSNR uses peak
  4095; out-of-domain samples and wrong plane counts are refused.
- RGB(A) `component_extrema` contains only `min`, `max`, `at_zero` and
  `at_4095`; it contains no TV-range excursion counters. Alpha is measured
  as its own component at every generation.
- Frame bytes, decoder `-fs` bounds, the retained-frame budget and the
  scratch plan use the selected format's plane count. RGB(A) command
  lines omit YUV color-range and chroma-siting flags; report
  `range`/`matrix`/`chroma_location` are `unknown`/`unknown`/`unspecified`.
- The `yuv422p10le` report fields, TV counters, sample domain and command
  line remain unchanged. Generation-1-only repeat totals stay four fresh
  repeats and two same-process instances; later rows report zero extra work.

## What actually ran

Fourteen real CLI runs on this host, each with generations 1 through 50
feeding the immediately previous decoded raw frame into the next encoder:
**700 complete encode/decode steps** in total. That is the `ramp` vector for
`gbrp12le` and `gbrap12le` at all six quality options (`film3`, `film2`,
`film1`, `high`, `medium`, `low`), plus `gbrp12le` `noise` and `flat` at
`film3`. Every run used 50 encodes, 50 primary decodes, four fresh-process
first-generation repeat decodes and one same-process pair child: **105
children per run, 1,470 child invocations total**. All runs exited 0 and
published one new report into a pre-existing directory without replacing it.
The complete report JSONs are retained locally outside Git; their SHA-256
values and sizes are listed below.

All 14 reports were scanned row by row: 50 rows per report, component names
in the stored order, every RGB(A) row containing only the four RGB(A)
extrema fields, every sample inside 0–4095, every `changed_samples == 0`
paired with zero maximum error and `Infinity` PSNR, every nonzero MSE paired
with finite PSNR, and generation-1-only worker totals of 4 fresh repeats and
2 same-process instances with zero extra work in rows 2–50. No inconsistency
was found.

## Measured results

### `gbrp12le` ramp at six quality levels

Every one of the 50 rows in each of the six quality runs returned exactly
the source bytes: `equals_previous` and `equals_first` true,
`earlier_equal_generation` 0, and `changed_samples`/`max_abs_error`/PSNR
`0/0/Infinity` for G, B and R against the source, generation 1 and the
predecessor. `initial_lossless` is true, no extra loss was measured, and
`observed_final_stable_since_generation` is 0. The G/B/R extrema were the
same in every row and level: G 0–2092 (at_zero 1), B 29–2121, R 58–2150.

| Level | Gen 1 vs source (G/B/R) | Gen 50 vs source (G/B/R) | Gen 50 vs gen 1 (G/B/R) | All 50 rows equal |
| --- | --- | --- | --- | --- |
| FILM3 | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | yes |
| FILM2 | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | yes |
| FILM1 | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | yes |
| HIGH | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | yes |
| MEDIUM | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | yes |
| LOW | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | yes |

The `gbrp12le` `flat` row was identical in the same way at `film3`: all 50
rows `0/0/Infinity` for G/B/R, initially lossless, stable since 0, with
G/B/R constant at 2048 in every row. This exactness is specific to this
FFmpeg 9.0.2 pipeline and these synthetic bytes; it is not a universal
RGB lossless promise.

### `gbrap12le` ramp at six quality levels

G, B and R stayed exactly 2048 in every one of the 300 rows (all six levels);
their `changed_samples`/`max_abs_error`/PSNR stayed `0/0/Infinity` against
the source, generation 1 and the predecessor. Only the separate A plane
drifted. All 50 rows of all six levels had `equals_previous` false,
`earlier_equal_generation` None, and `equals_first` true only at generation 1;
no cycle or fixed point was observed and `observed_final_stable_since_generation`
is None. Alpha was not lossless at any level.

| Level | A gen 1 vs source | A gen 50 vs source | A gen 50 vs gen 1 | A gen 50 vs gen 49 |
| --- | --- | --- | --- | --- |
| FILM3 | 8151/16/65.3352 | 8190/336/28.5107 | 8189/327/28.6254 | 8128/13/61.6975 |
| FILM2 | 8151/22/65.3090 | 8190/301/28.5486 | 8188/287/28.6638 | 8166/9/61.8947 |
| FILM1 | 8163/35/65.0183 | 8190/405/28.5967 | 8189/403/28.7125 | 8156/13/61.8298 |
| HIGH | 8160/47/64.0212 | 8190/256/28.6015 | 8188/224/28.7189 | 8147/7/61.8679 |
| MEDIUM | 8161/77/62.0800 | 8190/246/28.5892 | 8187/245/28.7048 | 8154/19/61.7627 |
| LOW | 8164/130/60.6642 | 8190/309/28.5663 | 8183/289/28.6801 | 8095/136/60.5543 |

Alpha extrema spanned 0–4095 at both endpoints, with storage-rail hits at
zero and 4095 recorded in every report; those counts are not clipping proof.

### `gbrp12le` seeded noise and flat at `film3`

| Vector | Component | Gen 1 vs source | Gen 50 vs source | Gen 50 vs gen 1 | Gen 50 vs gen 49 |
| --- | --- | --- | --- | --- | --- |
| noise | G | 7875/42/52.1412 | 8191/195/33.2965 | 8191/175/33.5295 | 7667/27/65.3427 |
| noise | B | 7913/51/50.0226 | 8189/208/33.4961 | 8187/194/33.7743 | 7587/25/66.3497 |
| noise | R | 7912/56/49.9543 | 8187/331/33.5300 | 8186/303/33.8056 | 7505/46/65.3143 |
| flat | G | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity |
| flat | B | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity |
| flat | R | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity | 0/0/Infinity |

The seeded noise chain is the vector that exposes reuse of the source: every
row differs from its predecessor (`equals_previous` false for all 50 rows),
`equals_first` is true only at generation 1, `earlier_equal_generation` is
None for all rows, and no fixed point is observed. The `flat` vector was
exact in all 50 rows. Noise extrema at generation 1 were G 0–4095 (at_zero 1,
at_4095 3), B 0–4095 (5, 3), R 0–4095 (6, 7); generation 50 maxima stayed
inside the 0–4095 domain and no TV-range field appeared.

### Per-run identities and scratch accounting

| Run | Report SHA-256 | Report bytes | Scratch budget | Scratch peak | Fresh/same repeats |
| --- | --- | ---: | ---: | ---: | --- |
| `gbrp12le-ramp-film3` | `afa833a5c020465923b585509e56f26508c6bfd81c73eab74ad1e325b7e95266` | 168,388 | 57,639,018 | 5,642,212 | 5 / 2 |
| `gbrp12le-ramp-film2` | `88eef4db072b344b3d4edd33f4813228e9ea6b754006f6eadb65f97e41de5157` | 168,388 | 57,639,018 | 5,642,212 | 5 / 2 |
| `gbrp12le-ramp-film1` | `1d0eddeed386b9ac1928883c18451c139208af4c8d58c01d8b40b90e483a0dc5` | 168,388 | 57,639,018 | 5,642,212 | 5 / 2 |
| `gbrp12le-ramp-high` | `3a3f8b56fe85cd249fdd562055915a5bb24fb1f9b58908e348f3bb8ac3ea1401` | 168,082 | 57,639,018 | 5,642,212 | 5 / 2 |
| `gbrp12le-ramp-medium` | `785d97d05d27bace0b14c379c3f4a88982ea5d0fb759d1b8180dfe422b471989` | 168,286 | 57,639,018 | 5,642,212 | 5 / 2 |
| `gbrp12le-ramp-low` | `4eccf0342e0a6ffc052d35d49e9f415e4a726df56ec8830d47e955730d511d1b` | 167,980 | 57,639,018 | 5,642,212 | 5 / 2 |
| `gbrap12le-ramp-film3` | `a6e9c8f0bff3f7190ec143acae286d2b64081270b05568381413ebb3e25313fd` | 211,640 | 59,375,722 | 7,430,820 | 5 / 2 |
| `gbrap12le-ramp-film2` | `9b9903d1a3b6db4e421116ecb04570bcf2355c8d4415684c4927d8391065212e` | 211,653 | 59,375,722 | 7,430,464 | 5 / 2 |
| `gbrap12le-ramp-film1` | `a84583237133dabab0c863575150fdd231e47c53bc4b11f8026abead2e77ed33` | 211,645 | 59,375,722 | 7,428,704 | 5 / 2 |
| `gbrap12le-ramp-high` | `dd871599699f6e7f3d8486ac4894913f13ccf5c762a4983823e4e3f33dc39b74` | 211,388 | 59,375,722 | 7,429,104 | 5 / 2 |
| `gbrap12le-ramp-medium` | `6dfe1bceb1499b8e1fffbe1c3c862f1e3666b821b9c844030bb31e8167b4d87b` | 211,582 | 59,375,722 | 7,427,716 | 5 / 2 |
| `gbrap12le-ramp-low` | `34184ce271334ffabadde77fc41c1111303682730041be11e9fe1754d71e0ed8` | 211,327 | 59,375,722 | 7,428,196 | 5 / 2 |
| `gbrp12le-noise-film3` | `8205f7ce5fdab3e5c20428c158d3fdca7cfc300355ef7633984b371b4172c9aa` | 185,162 | 57,639,018 | 7,905,800 | 5 / 2 |
| `gbrp12le-flat-film3` | `eb1fe629cb8897c4bae7ae7c174043287014e52bcb0fb354c219ea784d321c74` | 168,738 | 57,639,018 | 5,642,212 | 5 / 2 |

All peaks stayed below the admitted budget. Every report recorded the
selected format name, the same five/2 decoder repeat lists, the same
generation-1-only worker totals, and the actual `unknown`/`unknown`/
`unspecified` RGB(A) metadata fields.

## Tests and gate

`tests/test_generation_control.py`: **94 tests, 93 PASS and one Windows-only
junction SKIP**, in normal and in `-O` Python 3.12.10, zero failures.
The new coverage includes exact format admission and refusal before process,
RGB(A) plane counts and sample-domain limits, G/B/R and separate-alpha
metrics and extrema, format-aware frame/history/scratch budgets, RGB command
lines and 12-bit `-fs` bounds, generation-1 repeat totals, and the RGB(A)
CLI report shape. Mutation controls cover aliasing A to R, swapping G/B names,
peak 1023, TV-range limits on RGB, reuse of the source instead of the
predecessor, zeroed alpha drift, YUV frame bytes and scratch budget for a
four-plane frame, accepting 4096/negative samples, and accepting eight-bit
`gbrp`/`gbrap` names; a changed quantization/rounding step is also measured
on the RGB vector.

Strict standalone CTest gate on this tree (`ci/run_standalone.py`, fresh Ninja
configure with `CMAKE_EXPORT_COMPILE_COMMANDS=ON`, Release, standalone ON,
tests ON, benchmarks OFF, upstream OFF, CUDA/Metal/Vulkan OFF, external decode
required): **184 registered, 184 PASS, 0 failed, 0 skipped**, 2,482.43 s serial,
process exit 0. The runner's status object reports `PASS`,
`ctest_parallel_jobs: 1` and `scalar_original_stage_replay: NOT_RUN`; Windows
binaries are `NOT REQUIRED` for this configure. This is a CPU-only Windows gate,
not native GPU, macOS, Linux or private-corpus evidence.

## Not claimed

FFmpeg-only control: no HyperCine, GoPro, FFmpeg-as-VC-5-oracle or external
decoder pixel correctness; actual quant/prescale tables stay `NOT_MEASURED`;
no Bayer result; no 1080p/4K, private corpus, multi-frame adaptive sequence,
GPU/CUDA/Metal/Vulkan, macOS, Linux or Windows-native SDK execution is
claimed from this run. Nonzero RGB(A) drift is reported as measurement, not
rounded into a PASS; the exact `gbrp12le` ramp result is one host, one
FFmpeg build and one synthetic vector, not a universal lossless promise.
Hosted CI at this head is separate and is not claimed here.

## Complete per-generation rows

Each report row also contains `input_sha256`, `output_sha256`, step evidence
and `component_extrema`; the meter below is `changed_samples/max_abs_error/PSNR`.

### `gbrp12le-ramp-film3`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 2 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 3 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 4 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 5 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 6 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 7 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 8 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 9 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 10 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 11 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 12 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 13 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 14 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 15 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 16 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 17 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 18 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 19 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 20 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 21 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 22 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 23 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 24 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 25 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 26 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 27 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 28 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 29 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 30 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 31 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 32 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 33 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 34 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 35 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 36 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 37 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 38 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 39 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 40 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 41 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 42 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 43 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 44 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 45 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 46 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 47 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 48 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 49 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 50 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |

### `gbrp12le-ramp-film2`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 2 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 3 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 4 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 5 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 6 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 7 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 8 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 9 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 10 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 11 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 12 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 13 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 14 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 15 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 16 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 17 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 18 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 19 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 20 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 21 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 22 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 23 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 24 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 25 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 26 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 27 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 28 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 29 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 30 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 31 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 32 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 33 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 34 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 35 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 36 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 37 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 38 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 39 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 40 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 41 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 42 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 43 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 44 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 45 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 46 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 47 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 48 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 49 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 50 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |

### `gbrp12le-ramp-film1`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 2 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 3 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 4 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 5 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 6 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 7 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 8 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 9 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 10 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 11 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 12 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 13 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 14 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 15 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 16 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 17 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 18 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 19 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 20 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 21 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 22 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 23 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 24 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 25 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 26 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 27 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 28 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 29 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 30 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 31 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 32 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 33 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 34 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 35 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 36 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 37 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 38 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 39 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 40 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 41 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 42 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 43 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 44 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 45 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 46 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 47 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 48 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 49 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 50 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |

### `gbrp12le-ramp-high`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 2 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 3 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 4 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 5 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 6 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 7 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 8 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 9 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 10 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 11 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 12 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 13 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 14 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 15 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 16 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 17 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 18 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 19 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 20 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 21 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 22 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 23 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 24 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 25 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 26 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 27 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 28 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 29 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 30 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 31 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 32 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 33 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 34 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 35 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 36 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 37 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 38 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 39 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 40 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 41 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 42 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 43 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 44 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 45 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 46 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 47 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 48 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 49 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 50 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |

### `gbrp12le-ramp-medium`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 2 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 3 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 4 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 5 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 6 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 7 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 8 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 9 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 10 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 11 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 12 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 13 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 14 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 15 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 16 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 17 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 18 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 19 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 20 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 21 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 22 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 23 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 24 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 25 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 26 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 27 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 28 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 29 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 30 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 31 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 32 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 33 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 34 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 35 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 36 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 37 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 38 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 39 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 40 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 41 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 42 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 43 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 44 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 45 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 46 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 47 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 48 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 49 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 50 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |

### `gbrp12le-ramp-low`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 2 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 3 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 4 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 5 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 6 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 7 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 8 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 9 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 10 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 11 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 12 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 13 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 14 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 15 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 16 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 17 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 18 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 19 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 20 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 21 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 22 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 23 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 24 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 25 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 26 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 27 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 28 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 29 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 30 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 31 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 32 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 33 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 34 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 35 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 36 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 37 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 38 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 39 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 40 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 41 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 42 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 43 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 44 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 45 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 46 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 47 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 48 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 49 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 50 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |

### `gbrap12le-ramp-film3`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | false | true | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/16/65.3352 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/16/65.3352 |
| 2 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/29/59.5383 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8181/18/65.1104 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8181/18/65.1104 |
| 3 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/38/55.8334 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/25/59.0342 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8135/20/64.4534 |
| 4 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/40/53.1210 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/26/55.3372 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/7/64.0197 |
| 5 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/45/50.9048 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/31/52.5686 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/14/63.2799 |
| 6 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/48/49.0878 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/34/50.4066 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8174/7/63.1230 |
| 7 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/52/47.5584 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/38/48.6505 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/7/62.9611 |
| 8 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/60/46.2166 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/46/47.1432 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/9/62.6981 |
| 9 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/63/45.0348 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/49/45.8366 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/8/62.5168 |
| 10 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/69/43.9805 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/55/44.6870 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/8/62.4165 |
| 11 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/70/43.0252 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/61/43.6547 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8146/23/62.1885 |
| 12 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/78/42.1622 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/68/42.7301 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8173/8/62.2815 |
| 13 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/96/41.3657 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/82/41.8826 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8147/25/62.0548 |
| 14 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/99/40.6314 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/85/41.1051 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8171/9/62.1054 |
| 15 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/111/39.9537 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/97/40.3911 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/16/62.1108 |
| 16 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/116/39.3155 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/102/39.7212 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/7/61.9910 |
| 17 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/117/38.7197 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/103/39.0978 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/15/61.8959 |
| 18 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/120/38.1550 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/106/38.5088 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/8/61.8101 |
| 19 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/123/37.6187 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/109/37.9509 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/20/61.6980 |
| 20 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/131/37.1164 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/117/37.4296 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8176/8/61.7922 |
| 21 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/138/36.6361 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/124/36.9321 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/7/61.7493 |
| 22 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/146/36.1839 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/132/36.4646 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/8/61.7897 |
| 23 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/159/35.7570 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/145/36.0241 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8146/24/61.7328 |
| 24 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/167/35.3568 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/153/35.6117 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/8/61.9657 |
| 25 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/171/34.9626 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/162/35.2059 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/37/61.5770 |
| 26 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/173/34.5858 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/159/34.8186 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/10/61.6867 |
| 27 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/177/34.2263 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/163/34.4495 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/8/61.7420 |
| 28 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/184/33.8839 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/170/34.0983 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/9/61.8073 |
| 29 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/193/33.5535 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/179/33.7599 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8162/12/61.7830 |
| 30 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/200/33.2378 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/186/33.4366 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/9/61.8102 |
| 31 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/205/32.9277 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/191/33.1196 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/11/61.6362 |
| 32 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/212/32.6297 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/198/32.8150 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/8/61.7202 |
| 33 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/217/32.3413 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/205/32.5205 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8144/11/61.6710 |
| 34 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/224/32.0627 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/213/32.2362 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8159/8/61.7652 |
| 35 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/226/31.7910 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/212/31.9591 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8153/10/61.6802 |
| 36 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/231/31.5300 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/217/31.6930 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/11/61.7794 |
| 37 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/237/31.2750 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/223/31.4332 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/11/61.6968 |
| 38 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/246/31.0248 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/232/31.1785 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/9/61.5908 |
| 39 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/252/30.7849 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/238/30.9343 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8144/10/61.7398 |
| 40 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/267/30.5478 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/258/30.6932 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/32/61.5331 |
| 41 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/268/30.3202 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/256/30.4618 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/10/61.6969 |
| 42 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/298/30.0977 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/289/30.2357 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/33/61.7125 |
| 43 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/296/29.8823 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/287/30.0168 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/7/61.7858 |
| 44 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/300/29.6723 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/291/29.8036 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/8/61.7948 |
| 45 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/300/29.4671 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/291/29.5953 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/10/61.7562 |
| 46 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/297/29.2684 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/287/29.3937 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8146/7/61.8585 |
| 47 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/305/29.0742 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/291/29.1967 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/8/61.8495 |
| 48 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/337/28.8797 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/328/28.9995 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/39/61.6260 |
| 49 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/336/28.6942 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/327/28.8114 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/8/61.8542 |
| 50 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/336/28.5107 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/327/28.6254 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8128/13/61.6975 |

### `gbrap12le-ramp-film2`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | false | true | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/22/65.3090 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/22/65.3090 |
| 2 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8178/34/59.5128 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/12/65.0837 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/12/65.0837 |
| 3 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/34/55.7650 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8175/21/58.9274 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/17/64.2475 |
| 4 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/39/53.0388 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8180/28/55.2380 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8153/14/63.9138 |
| 5 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8185/44/50.8372 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8184/36/52.4879 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/15/63.3240 |
| 6 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/45/49.0473 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/37/50.3601 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8162/8/63.1447 |
| 7 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/48/47.5189 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/39/48.6070 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8141/7/62.8871 |
| 8 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/57/46.1835 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/48/47.1066 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/14/62.6444 |
| 9 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/62/45.0145 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/52/45.8156 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/8/62.5340 |
| 10 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/69/43.9736 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/56/44.6804 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/11/62.4627 |
| 11 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/70/43.0361 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/61/43.6674 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/7/62.4188 |
| 12 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/75/42.1710 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/61/42.7408 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/7/62.2671 |
| 13 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/84/41.3761 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/68/41.8943 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/10/62.1487 |
| 14 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/87/40.6406 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/71/41.1153 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/12/62.0258 |
| 15 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/88/39.9674 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/72/40.4059 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8147/9/62.1154 |
| 16 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/93/39.3207 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/77/39.7268 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8140/14/61.8291 |
| 17 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/103/38.7306 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/87/39.1095 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/13/62.0017 |
| 18 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/107/38.1693 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/91/38.5239 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8174/8/61.9112 |
| 19 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/117/37.6350 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/103/37.9680 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/14/61.7278 |
| 20 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/122/37.1249 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/108/37.4386 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/8/61.6487 |
| 21 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/124/36.6536 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/110/36.9504 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8153/20/61.7800 |
| 22 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/132/36.1959 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/117/36.4771 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/10/61.6288 |
| 23 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/138/35.7682 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/124/36.0357 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/8/61.7898 |
| 24 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/146/35.3625 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/132/35.6177 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8137/20/61.7544 |
| 25 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/164/34.9671 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/150/35.2106 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/18/61.6234 |
| 26 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/170/34.5898 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/156/34.8228 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/8/61.6926 |
| 27 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/172/34.2269 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/158/34.4503 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/17/61.6243 |
| 28 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/177/33.8819 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/163/34.0963 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/16/61.7117 |
| 29 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/185/33.5509 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/171/33.7572 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8145/11/61.7950 |
| 30 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/197/33.2281 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/183/33.4269 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/12/61.6691 |
| 31 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/201/32.9246 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/187/33.1163 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/7/61.8811 |
| 32 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/204/32.6324 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/190/32.8177 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/8/61.9085 |
| 33 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/209/32.3389 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/195/32.5180 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/11/61.5852 |
| 34 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/216/32.0651 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/202/32.2385 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/10/61.8915 |
| 35 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/224/31.7966 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/210/31.9647 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/10/61.7738 |
| 36 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/237/31.5355 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/223/31.6986 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/14/61.7747 |
| 37 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/242/31.2773 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/228/31.4355 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/9/61.6236 |
| 38 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/244/31.0339 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/230/31.1877 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/9/61.8469 |
| 39 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/249/30.7974 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/235/30.9471 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/10/61.8702 |
| 40 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/254/30.5661 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/240/30.7117 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/10/61.8428 |
| 41 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/256/30.3393 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/242/30.4812 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/8/61.7646 |
| 42 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/263/30.1218 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/249/30.2601 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/9/61.9256 |
| 43 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/266/29.9131 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/252/30.0481 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/17/62.0121 |
| 44 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/268/29.7057 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/254/29.8375 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8126/14/61.8655 |
| 45 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/271/29.5011 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/257/29.6298 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/16/61.8457 |
| 46 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/276/29.3042 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/262/29.4300 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/8/61.9614 |
| 47 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/278/29.1108 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/264/29.2337 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8137/9/61.8833 |
| 48 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/286/28.9178 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/272/29.0381 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/9/61.7467 |
| 49 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/295/28.7301 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/281/28.8478 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/9/61.7830 |
| 50 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/301/28.5486 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/287/28.6638 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/9/61.8947 |

### `gbrap12le-ramp-film1`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | false | true | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/35/65.0183 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/35/65.0183 |
| 2 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/34/59.4170 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8179/12/64.9970 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8179/12/64.9970 |
| 3 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/30/55.8149 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/13/59.0237 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8180/8/64.5620 |
| 4 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/28/53.0904 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/25/55.2978 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/12/63.9850 |
| 5 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/31/50.9156 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/28/52.5790 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/7/63.5166 |
| 6 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/36/49.1133 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/37/50.4338 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8174/14/63.2296 |
| 7 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/40/47.6113 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/41/48.7072 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/7/63.1388 |
| 8 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/50/46.2773 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/51/47.2072 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8170/12/62.7799 |
| 9 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/60/45.1010 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/61/45.9067 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8171/10/62.6229 |
| 10 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/69/44.0523 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/70/44.7622 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/11/62.5335 |
| 11 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/80/43.1015 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/81/43.7347 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8170/11/62.3922 |
| 12 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/91/42.2474 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/92/42.8195 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8141/11/62.4393 |
| 13 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/98/41.4703 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/99/41.9924 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/12/62.4619 |
| 14 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/110/40.7380 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/111/41.2164 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8159/12/62.2312 |
| 15 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/133/40.0606 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/131/40.5023 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/35/62.1553 |
| 16 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/134/39.4179 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/135/39.8272 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8170/8/61.9936 |
| 17 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/179/38.8156 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/177/39.1970 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/47/61.7002 |
| 18 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/177/38.2556 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/175/38.6121 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/30/61.7367 |
| 19 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/188/37.7178 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/186/38.0525 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/12/61.8295 |
| 20 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/197/37.2213 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/195/37.5370 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/9/61.9677 |
| 21 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/195/36.7442 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/193/37.0428 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/9/61.7905 |
| 22 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/191/36.2937 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/189/36.5769 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/7/61.8523 |
| 23 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/189/35.8701 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/187/36.1395 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/8/61.9728 |
| 24 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/188/35.4700 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/186/35.7272 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8168/7/62.0276 |
| 25 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/205/35.0762 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/203/35.3218 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8167/17/61.7781 |
| 26 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/206/34.7061 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/204/34.9413 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/7/61.9488 |
| 27 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/203/34.3461 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/201/34.5716 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/8/61.7977 |
| 28 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/230/34.0036 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/228/34.2203 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/27/61.8711 |
| 29 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/242/33.6696 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/240/33.8783 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/27/61.6463 |
| 30 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/251/33.3530 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/249/33.5541 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/12/61.9457 |
| 31 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/262/33.0483 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/260/33.2424 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/11/61.9281 |
| 32 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/270/32.7537 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/268/32.9412 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/13/61.9352 |
| 33 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/282/32.4656 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/280/32.6470 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/12/61.8707 |
| 34 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/305/32.1832 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/303/32.3586 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/23/61.6912 |
| 35 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/313/31.9028 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/311/32.0727 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/11/61.5369 |
| 36 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/322/31.6365 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/320/31.8012 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/12/61.7114 |
| 37 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/331/31.3814 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/329/31.5413 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8170/11/61.8290 |
| 38 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/362/31.1286 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/360/31.2838 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/31/61.6114 |
| 39 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/359/30.8850 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/357/31.0359 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/8/61.7139 |
| 40 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/356/30.6532 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/354/30.8001 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8141/8/61.9142 |
| 41 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/379/30.4279 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/377/30.5710 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/23/61.8794 |
| 42 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/370/30.2075 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/368/30.3470 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8172/9/61.8759 |
| 43 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/385/29.9868 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/383/30.1227 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8140/23/61.3802 |
| 44 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/384/29.7750 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/382/29.9076 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8140/31/61.6369 |
| 45 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/379/29.5674 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/377/29.6969 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/35/61.5117 |
| 46 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/376/29.3659 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/374/29.4925 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/26/61.7190 |
| 47 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/375/29.1659 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/373/29.2895 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/34/61.3647 |
| 48 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/394/28.9686 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/392/29.0894 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8146/19/61.5719 |
| 49 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/392/28.7803 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/390/28.8986 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8147/24/61.6704 |
| 50 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/405/28.5967 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/403/28.7125 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/13/61.8298 |

### `gbrap12le-ramp-high`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | false | true | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/47/64.0212 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/47/64.0212 |
| 2 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/49/59.0340 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8180/24/64.7352 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8180/24/64.7352 |
| 3 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/51/55.6260 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/26/58.9334 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8179/8/64.5893 |
| 4 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/51/52.9885 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/26/55.2540 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8145/7/63.9974 |
| 5 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/52/50.8532 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/26/52.5508 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/7/63.5367 |
| 6 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/52/49.0739 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/27/50.4161 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/7/63.2186 |
| 7 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/53/47.5771 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/29/48.6868 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/7/63.1182 |
| 8 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/64/46.2296 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/40/47.1824 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8170/45/62.4080 |
| 9 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/59/45.0752 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/43/45.8995 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/7/62.7488 |
| 10 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/59/44.0380 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/49/44.7625 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8167/8/62.5835 |
| 11 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/103/43.0871 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/57/43.7344 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/48/62.2270 |
| 12 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/101/42.2321 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/55/42.8156 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/7/62.3785 |
| 13 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/98/41.4467 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/59/41.9773 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8175/7/62.3664 |
| 14 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/105/40.7109 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/63/41.1976 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/23/62.0191 |
| 15 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/121/40.0343 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/75/40.4839 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/28/61.9476 |
| 16 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/117/39.3907 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/74/39.8065 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/18/61.8875 |
| 17 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/112/38.7960 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/76/39.1825 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/17/61.9583 |
| 18 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/110/38.2350 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/81/38.5963 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/17/61.9257 |
| 19 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/108/37.7012 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/86/38.0404 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8171/7/61.8210 |
| 20 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/105/37.2021 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/91/37.5218 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8174/7/61.9080 |
| 21 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/111/36.7285 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/96/37.0307 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/7/61.9003 |
| 22 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/114/36.2858 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/99/36.5726 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/7/62.0035 |
| 23 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/119/35.8613 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/104/36.1340 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8174/7/61.9624 |
| 24 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/123/35.4550 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/108/35.7148 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8147/7/61.8742 |
| 25 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/128/35.0665 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/113/35.3154 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/30/61.7468 |
| 26 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/131/34.6972 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/125/34.9353 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8139/31/61.5287 |
| 27 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/138/34.3412 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/126/34.5693 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/29/61.6023 |
| 28 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/143/33.9961 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/128/34.2155 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/30/61.5296 |
| 29 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/146/33.6645 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/130/33.8757 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/29/61.6730 |
| 30 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/151/33.3430 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/137/33.5466 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8132/31/61.4446 |
| 31 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/167/33.0311 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/141/33.2279 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8145/50/61.4698 |
| 32 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/168/32.7298 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/144/32.9198 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8141/51/61.5947 |
| 33 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/172/32.4382 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/149/32.6217 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8128/7/61.7040 |
| 34 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/174/32.1564 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/153/32.3340 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8135/7/61.7435 |
| 35 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/180/31.8856 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/158/32.0576 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8138/31/61.5718 |
| 36 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/204/31.6238 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/163/31.7908 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/26/61.6588 |
| 37 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/207/31.3716 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/167/31.5338 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8144/33/61.6845 |
| 38 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/201/31.1250 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/173/31.2825 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/7/61.8336 |
| 39 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/225/30.8806 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/179/31.0339 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8135/26/61.5608 |
| 40 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/262/30.6501 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/216/30.7992 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8128/43/61.5040 |
| 41 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/225/30.4221 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/190/30.5672 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8134/52/61.3165 |
| 42 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/230/30.1999 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/191/30.3413 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8140/26/61.7787 |
| 43 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/234/29.9829 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/196/30.1209 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8139/8/61.7805 |
| 44 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/238/29.7702 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/199/29.9047 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/17/61.7154 |
| 45 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/240/29.5622 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/204/29.6935 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/7/61.7172 |
| 46 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/243/29.3604 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/208/29.4886 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8138/8/61.7845 |
| 47 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/245/29.1622 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/214/29.2875 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8131/7/61.7386 |
| 48 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/248/28.9719 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/216/29.0944 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8133/7/61.8706 |
| 49 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/252/28.7844 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/222/28.9043 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8132/36/61.4485 |
| 50 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/256/28.6015 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/224/28.7189 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8147/7/61.8679 |

### `gbrap12le-ramp-medium`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | false | true | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/77/62.0800 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/77/62.0800 |
| 2 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8184/99/58.1090 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/46/64.2051 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8169/46/64.2051 |
| 3 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8185/105/55.0304 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8181/115/58.3126 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/97/63.1964 |
| 4 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/118/52.6192 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/111/54.8976 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/36/63.7135 |
| 5 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/100/50.6014 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8184/91/52.2397 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8144/67/62.3026 |
| 6 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/101/48.8903 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/93/50.2122 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8144/7/63.1749 |
| 7 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/102/47.4320 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/100/48.5330 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8124/8/63.0598 |
| 8 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/106/46.1172 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/104/47.0545 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/7/62.6446 |
| 9 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/107/44.9928 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/106/45.8044 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/20/62.6698 |
| 10 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/109/43.9698 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/108/44.6876 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/9/62.5778 |
| 11 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/113/43.0305 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/112/43.6714 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8166/7/62.3572 |
| 12 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/114/42.1876 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/113/42.7657 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8146/7/62.4122 |
| 13 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/117/41.4006 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/116/41.9264 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8165/7/62.2781 |
| 14 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/119/40.6774 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/118/41.1593 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/7/62.2665 |
| 15 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/123/40.0092 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/122/40.4541 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8162/8/62.2749 |
| 16 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/127/39.3817 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8185/126/39.7945 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8145/7/62.1477 |
| 17 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/129/38.7825 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/128/39.1666 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8170/8/61.9471 |
| 18 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/131/38.2321 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/130/38.5916 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/7/62.0783 |
| 19 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/135/37.7086 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/134/38.0466 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8158/7/62.0043 |
| 20 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/139/37.2228 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/138/37.5417 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/7/62.1537 |
| 21 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/141/36.7586 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/140/37.0607 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8144/7/62.0535 |
| 22 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/146/36.3084 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/145/36.5946 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/7/61.8814 |
| 23 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/147/35.8838 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/146/36.1561 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8147/9/61.9653 |
| 24 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/152/35.4821 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/151/35.7419 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8162/7/61.9853 |
| 25 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/153/35.0994 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/152/35.3478 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/7/62.0446 |
| 26 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/158/34.7285 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/157/34.9662 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/7/61.9425 |
| 27 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/160/34.3679 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/159/34.5956 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/7/61.8454 |
| 28 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/162/34.0245 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/161/34.2433 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/21/61.8226 |
| 29 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/164/33.6904 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/163/33.9007 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/7/61.8186 |
| 30 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/168/33.3621 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/167/33.5645 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/71/61.1875 |
| 31 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/172/33.0502 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/171/33.2452 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8137/67/60.8953 |
| 32 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/176/32.7462 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/175/32.9342 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/66/61.1211 |
| 33 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/178/32.4578 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/177/32.6396 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8125/22/61.6767 |
| 34 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/182/32.1769 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/181/32.3528 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/7/61.7673 |
| 35 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/183/31.9010 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/182/32.0712 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/7/61.6751 |
| 36 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/186/31.6385 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/185/31.8036 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8159/7/61.8360 |
| 37 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/190/31.3767 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/189/31.5369 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/7/61.5926 |
| 38 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/193/31.1249 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/192/31.2804 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/7/61.6985 |
| 39 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/195/30.8861 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/192/31.0373 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8140/7/61.8977 |
| 40 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/200/30.6522 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8186/198/30.7993 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8135/8/61.8156 |
| 41 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/205/30.4235 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/200/30.5668 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8139/8/61.7703 |
| 42 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/210/30.1977 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/203/30.3372 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8137/9/61.6936 |
| 43 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/213/29.9807 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/207/30.1167 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/6/61.8202 |
| 44 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/219/29.7670 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/212/29.8997 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/7/61.7616 |
| 45 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/223/29.5611 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/216/29.6906 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8147/8/61.8486 |
| 46 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/226/29.3583 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/221/29.4848 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8151/7/61.7757 |
| 47 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/230/29.1606 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/225/29.2842 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/7/61.8027 |
| 48 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/234/28.9657 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/230/29.0866 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/7/61.7602 |
| 49 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/242/28.7737 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/241/28.8919 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/22/61.6037 |
| 50 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/246/28.5892 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/245/28.7048 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8154/19/61.7627 |

### `gbrap12le-ramp-low`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | false | true | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/130/60.6642 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/130/60.6642 |
| 2 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8185/275/56.4565 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8171/191/60.1467 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8171/191/60.1467 |
| 3 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8187/317/53.4967 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/187/56.3102 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8168/115/61.6757 |
| 4 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/316/51.3760 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/186/53.4228 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8162/145/61.6363 |
| 5 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/304/49.7360 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/174/51.3666 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/41/62.7075 |
| 6 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/306/48.2565 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/176/49.6011 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8162/7/63.0799 |
| 7 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/307/46.9486 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/177/48.0820 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8130/7/62.9861 |
| 8 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/308/45.7476 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8179/178/46.7169 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8161/7/62.6611 |
| 9 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/309/44.6676 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/179/45.5099 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/7/62.5848 |
| 10 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/310/43.6903 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/180/44.4331 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8136/7/62.4560 |
| 11 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/310/42.7847 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/180/43.4454 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8150/7/62.2602 |
| 12 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8188/312/41.9698 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/182/42.5652 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8164/7/62.3694 |
| 13 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/313/41.2009 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/183/41.7407 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/8/62.1576 |
| 14 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/313/40.4902 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/183/40.9846 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/8/62.1041 |
| 15 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/315/39.8307 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/185/40.2858 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8135/8/62.0562 |
| 16 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/312/39.2157 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/182/39.6353 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8155/28/61.8781 |
| 17 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/314/38.6375 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/184/39.0272 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/38/61.5725 |
| 18 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/314/38.0931 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/184/38.4576 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8137/35/61.4574 |
| 19 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/315/37.5716 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/185/37.9144 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8140/47/61.2242 |
| 20 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/314/37.0806 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/184/37.4029 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8146/11/61.8513 |
| 21 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/317/36.6109 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/187/36.9152 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8160/7/61.8353 |
| 22 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/317/36.1643 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/187/36.4523 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8156/9/61.7643 |
| 23 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/317/35.7427 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/187/36.0161 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/8/61.8554 |
| 24 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/318/35.3378 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/188/35.5982 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8159/8/61.8125 |
| 25 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/321/34.9541 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/191/35.2026 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8163/7/61.8812 |
| 26 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/321/34.5818 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/191/34.8194 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8153/134/60.6498 |
| 27 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/322/34.2222 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/192/34.4492 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8148/68/61.1316 |
| 28 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/323/33.8811 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/193/34.0989 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8143/7/61.7964 |
| 29 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/324/33.5517 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/194/33.7611 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8138/56/61.3205 |
| 30 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/324/33.2348 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/194/33.4365 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8142/34/61.5207 |
| 31 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/324/32.9257 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/194/33.1200 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8140/47/61.1648 |
| 32 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/325/32.6306 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/195/32.8182 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8135/52/61.2994 |
| 33 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/325/32.3442 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/195/32.5254 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8136/7/61.7650 |
| 34 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/329/32.0678 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/199/32.2432 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8152/7/61.8113 |
| 35 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/329/31.7982 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/199/31.9681 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8157/8/61.7394 |
| 36 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/331/31.5349 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/201/31.6993 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8149/99/60.2697 |
| 37 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/330/31.2757 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/200/31.4355 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8117/98/60.2679 |
| 38 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/330/31.0313 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/208/31.1864 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8126/81/60.2586 |
| 39 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/331/30.7931 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/224/30.9435 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8112/92/60.3138 |
| 40 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/328/30.5633 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/223/30.7086 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8109/62/60.8142 |
| 41 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/302/30.3378 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8182/239/30.4784 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8136/71/59.6920 |
| 42 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/304/30.1202 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/258/30.2570 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8126/77/60.0569 |
| 43 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/304/29.9117 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/30.0452 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8100/106/60.3628 |
| 44 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/305/29.7046 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/29.8349 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8114/89/59.9331 |
| 45 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8189/306/29.5035 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/29.6307 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8115/81/60.7783 |
| 46 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/306/29.3085 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/29.4328 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8112/37/61.5410 |
| 47 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/307/29.1157 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/29.2371 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8116/56/61.4646 |
| 48 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/307/28.9289 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/29.0477 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8126/26/61.9459 |
| 49 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/308/28.7464 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/28.8626 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8105/23/61.8328 |
| 50 | false | false | None | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8190/309/28.5663 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8183/289/28.6801 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity; A 8095/136/60.5543 |

### `gbrp12le-noise-film3`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | false | true | None | G 7875/42/52.1412; B 7913/51/50.0226; R 7912/56/49.9543 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 7875/42/52.1412; B 7913/51/50.0226; R 7912/56/49.9543 |
| 2 | false | false | None | G 7878/43/51.7757; B 7940/53/49.7782; R 7935/54/49.7313 | G 7924/5/66.7327; B 7932/5/66.6408; R 7887/5/66.7769 | G 7924/5/66.7327; B 7932/5/66.6408; R 7887/5/66.7769 |
| 3 | false | false | None | G 7905/45/51.2004; B 7961/55/49.4040; R 7928/53/49.3692 | G 8179/7/61.0154; B 8172/7/60.9152; R 8175/7/61.0289 | G 7904/4/66.6218; B 7950/5/66.5992; R 7922/5/66.6777 |
| 4 | false | false | None | G 7930/46/50.5030; B 7962/57/48.9195; R 7971/56/48.8945 | G 8189/9/57.5438; B 8180/9/57.4341; R 8182/11/57.5036 | G 7919/5/66.6400; B 7953/5/66.5452; R 7945/7/66.5128 |
| 5 | false | false | None | G 7966/48/49.7333; B 8000/59/48.3575; R 7953/58/48.3394 | G 8190/11/55.0551; B 8186/12/54.9413; R 8179/21/55.0197 | G 7925/4/66.6476; B 8007/5/66.5548; R 7931/16/66.4305 |
| 6 | false | false | None | G 8024/50/48.9582; B 8027/61/47.7493; R 8021/60/47.7492 | G 8190/13/53.1391; B 8187/14/52.9924; R 8183/22/53.0781 | G 7964/5/66.6850; B 7976/5/66.4647; R 7957/5/66.5739 |
| 7 | false | false | None | G 8042/51/48.1738; B 8061/63/47.1269; R 8059/63/47.1484 | G 8191/15/51.5500; B 8187/19/51.3979; R 8185/26/51.5072 | G 8017/5/66.6697; B 7978/9/66.4359; R 7946/7/66.5689 |
| 8 | false | false | None | G 8080/51/47.4243; B 8073/65/46.5058; R 8063/65/46.5433 | G 8191/17/50.2211; B 8187/19/50.0624; R 8186/26/50.1811 | G 7912/6/66.6580; B 7999/4/66.5581; R 7884/6/66.5844 |
| 9 | false | false | None | G 8084/64/46.7063; B 8085/67/45.8744; R 8063/69/45.9493 | G 8192/37/49.0656; B 8188/52/48.8716; R 8186/41/49.0354 | G 7916/24/66.3687; B 7995/38/65.8244; R 7940/15/66.5353 |
| 10 | false | false | None | G 8135/66/46.0274; B 8106/68/45.2853; R 8102/72/45.3745 | G 8192/39/48.0545; B 8188/54/47.8625; R 8186/44/48.0370 | G 7939/5/66.7400; B 7936/17/66.5269; R 7882/24/66.4365 |
| 11 | false | false | None | G 8152/68/45.3719; B 8132/70/44.7390; R 8118/89/44.8107 | G 8190/45/47.1315; B 8188/56/46.9929; R 8186/61/47.1219 | G 7890/31/66.2419; B 7903/5/66.8759; R 7920/17/66.4328 |
| 12 | false | false | None | G 8156/70/44.7427; B 8134/72/44.1988; R 8136/92/44.2705 | G 8191/48/46.2877; B 8188/58/46.1853; R 8186/64/46.3064 | G 7959/20/66.2449; B 7922/9/66.7044; R 7918/10/66.6338 |
| 13 | false | false | None | G 8165/72/44.1584; B 8136/74/43.6854; R 8135/94/43.7520 | G 8191/50/45.5320; B 8188/60/45.4543; R 8187/66/45.5593 | G 7900/18/66.4613; B 7902/5/66.7931; R 7889/29/66.3409 |
| 14 | false | false | None | G 8177/74/43.6147; B 8149/76/43.2102; R 8148/106/43.2427 | G 8191/50/44.8504; B 8188/62/44.8048; R 8188/78/44.8567 | G 7950/8/66.7341; B 7830/19/66.7007; R 7916/24/65.9742 |
| 15 | false | false | None | G 8178/80/43.0873; B 8160/78/42.7424; R 8154/108/42.7703 | G 8190/65/44.2035; B 8188/64/44.1835; R 8187/80/44.2270 | G 7920/39/66.2184; B 7851/10/66.7155; R 7878/6/66.7188 |
| 16 | false | false | None | G 8182/82/42.5944; B 8163/80/42.2939; R 8153/123/42.3123 | G 8191/67/43.6147; B 8188/66/43.6051; R 8187/95/43.6373 | G 7912/20/66.4144; B 7895/12/66.8322; R 7861/34/66.2769 |
| 17 | false | false | None | G 8188/84/42.1271; B 8175/82/41.8547; R 8165/124/41.8762 | G 8191/69/43.0623; B 8189/67/43.0554; R 8186/96/43.0859 | G 7845/14/66.6306; B 7844/26/66.0857; R 7868/13/66.6228 |
| 18 | false | false | None | G 8186/86/41.6736; B 8175/83/41.4354; R 8165/125/41.4547 | G 8192/71/42.5371; B 8186/69/42.5381; R 8185/97/42.5641 | G 7885/20/65.8476; B 7857/25/66.3743; R 7864/17/66.4654 |
| 19 | false | false | None | G 8191/87/41.2508; B 8184/84/41.0281; R 8175/127/41.0484 | G 8191/72/42.0530; B 8187/71/42.0468; R 8185/99/42.0704 | G 7831/34/65.9961; B 7874/19/66.4966; R 7900/18/66.4385 |
| 20 | false | false | None | G 8190/89/40.8427; B 8180/87/40.6461; R 8177/139/40.6649 | G 8191/74/41.5891; B 8187/74/41.5907; R 8186/111/41.6113 | G 7873/24/66.1423; B 7852/7/66.7611; R 7796/25/65.9100 |
| 21 | false | false | None | G 8189/95/40.4560; B 8182/95/40.2735; R 8183/153/40.2905 | G 8191/84/41.1546; B 8187/75/41.1537; R 8186/125/41.1721 | G 7884/27/66.1527; B 7825/37/65.7150; R 7832/14/66.4809 |
| 22 | false | false | None | G 8191/95/40.0886; B 8190/97/39.9212; R 8188/155/39.9397 | G 8190/86/40.7448; B 8187/76/40.7452; R 8187/127/40.7635 | G 7881/14/66.7436; B 7829/27/66.5507; R 7812/25/66.0905 |
| 23 | false | false | None | G 8192/97/39.7242; B 8188/103/39.5814; R 8188/157/39.6041 | G 8191/88/40.3426; B 8187/92/40.3549; R 8187/129/40.3769 | G 7825/26/66.1237; B 7815/31/65.9413; R 7782/10/66.8354 |
| 24 | false | false | None | G 8192/103/39.3745; B 8184/106/39.2505; R 8183/172/39.2694 | G 8191/94/39.9569; B 8188/95/39.9792; R 8186/144/39.9971 | G 7898/32/66.3231; B 7830/34/66.1531; R 7745/37/64.6725 |
| 25 | false | false | None | G 8190/104/39.0309; B 8187/108/38.9298; R 8187/173/38.9565 | G 8189/95/39.5810; B 8187/97/39.6179; R 8187/145/39.6422 | G 7873/20/66.2098; B 7808/26/66.1288; R 7802/24/66.5780 |
| 26 | false | false | None | G 8191/108/38.7080; B 8189/109/38.6314; R 8186/188/38.6462 | G 8191/99/39.2297; B 8188/98/39.2828; R 8185/160/39.2947 | G 7805/24/66.3046; B 7763/13/66.7798; R 7818/37/65.9936 |
| 27 | false | false | None | G 8190/127/38.3871; B 8187/111/38.3278; R 8186/189/38.3393 | G 8190/100/38.8842; B 8188/100/38.9460; R 8186/161/38.9524 | G 7809/36/65.1243; B 7842/26/65.5714; R 7841/28/65.6691 |
| 28 | false | false | None | G 8192/130/38.0833; B 8187/129/38.0378; R 8187/192/38.0528 | G 8192/103/38.5570; B 8187/118/38.6252; R 8186/164/38.6351 | G 7812/32/65.6697; B 7724/26/65.6678; R 7823/26/66.3126 |
| 29 | false | false | None | G 8189/132/37.7908; B 8190/130/37.7597; R 8188/194/37.7728 | G 8191/105/38.2425; B 8187/119/38.3187; R 8188/166/38.3263 | G 7818/31/65.6455; B 7730/25/66.2839; R 7821/37/65.9362 |
| 30 | false | false | None | G 8191/136/37.5067; B 8189/132/37.4924; R 8187/195/37.4963 | G 8192/109/37.9384; B 8187/121/38.0259; R 8188/167/38.0239 | G 7837/30/65.3884; B 7733/31/66.3286; R 7767/26/65.7729 |
| 31 | false | false | None | G 8190/138/37.2260; B 8189/150/37.2293; R 8189/197/37.2329 | G 8192/111/37.6387; B 8186/139/37.7389; R 8189/169/37.7371 | G 7903/26/66.0394; B 7728/38/65.4949; R 7716/30/66.0182 |
| 32 | false | false | None | G 8192/140/36.9590; B 8190/151/36.9765; R 8186/211/36.9802 | G 8191/125/37.3550; B 8187/140/37.4648; R 8188/183/37.4631 | G 7870/20/66.2872; B 7706/26/65.9299; R 7719/25/66.1904 |
| 33 | false | false | None | G 8192/141/36.7029; B 8188/149/36.7363; R 8185/216/36.7392 | G 8191/127/37.0836; B 8188/138/37.2050; R 8187/188/37.2020 | G 7797/20/66.2789; B 7645/25/65.9769; R 7736/26/66.3650 |
| 34 | false | false | None | G 8192/144/36.4608; B 8189/151/36.5050; R 8187/230/36.4970 | G 8191/129/36.8278; B 8188/140/36.9557; R 8185/202/36.9416 | G 7800/26/66.0340; B 7651/36/65.8332; R 7725/25/65.7863 |
| 35 | false | false | None | G 8190/146/36.2291; B 8188/153/36.2815; R 8187/231/36.2697 | G 8191/129/36.5839; B 8188/141/36.7160; R 8187/203/36.6978 | G 7699/19/66.4707; B 7724/27/66.3604; R 7664/38/65.3891 |
| 36 | false | false | None | G 8190/148/36.0056; B 8190/155/36.0669; R 8188/244/36.0465 | G 8189/132/36.3481; B 8187/142/36.4859; R 8184/216/36.4591 | G 7749/24/66.3254; B 7637/24/66.3310; R 7618/35/65.0494 |
| 37 | false | false | None | G 8190/149/35.7831; B 8189/154/35.8587; R 8188/247/35.8325 | G 8190/134/36.1154; B 8187/143/36.2640; R 8187/219/36.2319 | G 7725/26/65.9669; B 7661/13/66.7421; R 7603/26/66.0339 |
| 38 | false | false | None | G 8192/151/35.5682; B 8189/156/35.6540; R 8187/262/35.6267 | G 8190/136/35.8896; B 8187/144/36.0458; R 8187/234/36.0119 | G 7751/25/66.7426; B 7611/27/66.3829; R 7562/25/66.3499 |
| 39 | false | false | None | G 8191/154/35.3502; B 8189/156/35.4569; R 8188/264/35.4282 | G 8191/138/35.6617; B 8188/145/35.8360; R 8186/236/35.8008 | G 7722/32/65.2378; B 7679/26/66.2789; R 7593/26/65.5803 |
| 40 | false | false | None | G 8192/155/35.1493; B 8190/158/35.2611; R 8189/266/35.2305 | G 8190/139/35.4517; B 8188/147/35.6285; R 8186/238/35.5906 | G 7647/32/65.9747; B 7608/37/65.6387; R 7620/38/64.6326 |
| 41 | false | false | None | G 8190/156/34.9462; B 8188/178/35.0710; R 8188/266/35.0450 | G 8191/143/35.2397; B 8188/158/35.4271; R 8187/238/35.3946 | G 7743/30/65.4261; B 7631/26/66.0004; R 7553/16/66.9367 |
| 42 | false | false | None | G 8191/182/34.7486; B 8187/180/34.8843; R 8186/281/34.8624 | G 8191/160/35.0337; B 8188/160/35.2297; R 8187/253/35.2020 | G 7695/32/65.6794; B 7571/37/66.1254; R 7598/26/66.4406 |
| 43 | false | false | None | G 8190/184/34.5510; B 8189/182/34.6956; R 8188/283/34.6906 | G 8191/160/34.8284; B 8187/162/35.0315; R 8186/255/35.0210 | G 7699/32/64.6016; B 7639/25/65.6266; R 7551/25/66.9114 |
| 44 | false | false | None | G 8192/186/34.3601; B 8190/185/34.5150; R 8186/286/34.5175 | G 8191/162/34.6298; B 8186/165/34.8411; R 8186/258/34.8390 | G 7733/30/65.5213; B 7645/26/65.5885; R 7505/26/65.8941 |
| 45 | false | false | None | G 8191/188/34.1754; B 8188/200/34.3286; R 8187/300/34.3423 | G 8191/164/34.4387; B 8186/189/34.6452; R 8184/272/34.6548 | G 7756/32/65.5588; B 7745/36/65.5314; R 7539/33/65.8450 |
| 46 | false | false | None | G 8190/189/33.9923; B 8190/202/34.1519; R 8187/314/34.1711 | G 8192/166/34.2486; B 8187/191/34.4599; R 8187/286/34.4752 | G 7752/26/66.2163; B 7628/26/66.2960; R 7496/49/65.3525 |
| 47 | false | false | None | G 8192/190/33.8119; B 8190/203/33.9759; R 8187/316/34.0096 | G 8192/168/34.0622; B 8186/192/34.2761; R 8186/288/34.3062 | G 7709/26/64.9262; B 7651/33/65.2774; R 7494/25/66.7122 |
| 48 | false | false | None | G 8191/192/33.6338; B 8187/202/33.8131; R 8188/318/33.8458 | G 8191/170/33.8781; B 8185/191/34.1054; R 8186/290/34.1354 | G 7722/38/65.5657; B 7529/25/66.4656; R 7498/26/65.3981 |
| 49 | false | false | None | G 8191/193/33.4623; B 8187/205/33.6527; R 8187/328/33.6862 | G 8191/172/33.7008; B 8187/193/33.9379; R 8186/300/33.9686 | G 7760/31/65.6710; B 7554/32/65.7049; R 7517/38/65.6744 |
| 50 | false | false | None | G 8191/195/33.2965; B 8189/208/33.4961; R 8187/331/33.5300 | G 8191/175/33.5295; B 8187/194/33.7743; R 8186/303/33.8056 | G 7667/27/65.3427; B 7587/25/66.3497; R 7505/46/65.3143 |

### `gbrp12le-flat-film3`

| Gen | eq_prev | eq_first | earlier | vs original | vs first | vs previous |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 2 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 3 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 4 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 5 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 6 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 7 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 8 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 9 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 10 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 11 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 12 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 13 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 14 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 15 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 16 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 17 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 18 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 19 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 20 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 21 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 22 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 23 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 24 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 25 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 26 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 27 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 28 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 29 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 30 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 31 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 32 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 33 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 34 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 35 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 36 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 37 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 38 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 39 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 40 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 41 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 42 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 43 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 44 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 45 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 46 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 47 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 48 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 49 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
| 50 | true | true | 0 | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity | G 0/0/Infinity; B 0/0/Infinity; R 0/0/Infinity |
