# Issue 383: six-quality `gbrp12le` checker/edges matrix on the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt records Slice C of the FFmpeg-only generation control: the native
`gbrp12le` `checker` and `edges` patterns measured at all six quality options.
It adds no gate, tolerance or quality threshold. Alpha (`gbrap12le`) is separate
and is not part of this slice.

## Exact identities

| Item | Value |
| --- | --- |
| Branch | `codex/383-slicec-gbrp12-matrix-20261217` |
| Stack base | Draft [#604](https://github.com/louis-0hrs/HyperCine/pull/604) head `67339246940e0b016cbdff678a82deb7a9b2cc55`, tree `706bb5f35335869038f45df27f078496014276a6` |
| PR base branch | `feat/issue383-rgb12-checker-edges-20261216` |
| Tested code commit | `bf728d9ae759c62ccff975657a49ddddb9320170`, tree `3cdc6ccce2096fb80f0b4372cf2de75c330fa0e2` |
| `tools/measure_cfhd_generations.py` | blob `297bd0276c8867b3b92c91162b1d2637f0d7a18c`, SHA-256 `8abd918f81a288e8d819ab8c8c4815627891cf2b28ddd98ada313d2107e93626`, 32,617 bytes (unchanged from #604) |
| `tests/test_generation_control.py` | blob `4197501bda036510b4b2613c195e554d2027dbb8`, SHA-256 `8bb7a1fc93057c9dc1924103513abc6e1f29121ed2d09b635b841ca1773d7c74`, 111,578 bytes |
| `docs/VALIDATION_CONTRACT.md` | blob `f985d3cb08a71439417ef589e2e7c44fa9f34b22`, SHA-256 `2c9274b078281dd0e31646cc3ba5e32b51fc1da1a5bf3565c927cbfb733cf333`, 21,111 bytes |
| FFmpeg executable | `/usr/bin/ffmpeg`, `7.1.5-0+deb13u1`, SHA-256 `e8a8d46f5225f3062cec7c07fb145d58ae73c603cb740dcd5bad34bfb54e455a` |
| Frozen `upstream/` | `git diff 6733924694..HEAD -- upstream/` empty; `git status --porcelain upstream/` empty |

Host: Linux `6.12.107+deb13-amd64` x86_64, 48 logical CPUs, Python 3.13.5.
CPU only; no GPU path involved. Pinned Debian FFmpeg build with GCC 14.2.0.
The exact first `ffmpeg -version` line was `ffmpeg version 7.1.5-0+deb13u1
Copyright (c) 2000-2026 the FFmpeg developers`; the binary hash above was
recorded before the measurements.

## Change under test

- `tests/test_generation_control.py`: one new test,
  `test_rgb_checker_edges_six_quality_matrix`, in `RGBPixelFormatControls`.
  It runs the CLI for the 2 patterns x 6 quality options = **12 CLI reports**
  with `--pixel-format gbrp12le`; checks `pixel_format`, the root and
  per-row `encoder_quality_option`/`sdk_quality_level`, the encoder command's
  quality and format arguments, plane names `G`, `B`, `R`, `at_zero`/`at_4095`
  extrema, the absence of `below_tv_min`/`above_tv_max`, the 4095 PSNR peak
  for finite scores, and `psnr_db="Infinity"` exactly when `mse=0`. The
  reports were retained locally outside Git.
- `docs/VALIDATION_CONTRACT.md`: a short paragraph records that the
  `gbrp12le` checker/edges six-quality matrix is measured and is not a
  quality threshold or pass/fail bound; `gbrap12le` and its separate alpha
  plane are not part of that matrix.
- `tools/measure_cfhd_generations.py`: **not changed**. The #604 admission
  of `checker`/`edges` for `gbrp12le` is already present; no codec, CMake,
  CI, golden, `upstream/`, CLI, report-field or new test-target change.

## What actually ran

Single case per report, 128x64, generations 1..50 feeding the immediately
previous decoded frame into the next encoder, with the generation-1 repeats
and a fresh per-run private scratch tree. Each report has **105 ffmpeg
children** (50 encodes, 50 primary decodes, four fresh repeat decodes and one
same-process pair child) and failed closed on any unexpected scratch entry
or overshoot.

The 12 reports are **600 generations**, **1,200 encode/decode steps** and
**1,260 ffmpeg children**. Commands (run sequentially, output in the private
scratch directory; scratch was under the session's own `TMPDIR`):

```sh
python3 -B tools/measure_cfhd_generations.py \
  --ffmpeg /usr/bin/ffmpeg \
  --ffmpeg-sha256 e8a8d46f5225f3062cec7c07fb145d58ae73c603cb740dcd5bad34bfb54e455a \
  --pixel-format gbrp12le --case <checker|edges> --quality <film3|film2|film1|high|medium|low> \
  --output <scratch>/<case>-<quality>.json
```

Before every run, `df -B1 --output=avail <scratch>` reported at least
**34,496,573,440 bytes** free (33 GiB by `df -h`), above the 20-GiB floor;
no run was aborted. The per-report scratch budget was 57,639,018 bytes; the
observed peaks below stayed well below it.

| Local report | Bytes | SHA-256 | Scratch peak (bytes) |
| --- | ---: | --- | ---: |
| `checker-film3.json` | 170,614 | `7260b42c1a6d34c936413b629a6375744f8c1de7b0aff9210816b90ad1991d5f` | 6,535,812 |
| `checker-film2.json` | 170,259 | `e9b5394af649bb95702288b692e2b0aeed4538b58a5e63801034aca01e0a4305` | 6,471,812 |
| `checker-film1.json` | 170,555 | `af1749077eefcf38bd8bef35c8ae8b67c213155a747367ae861711f7d391aa1d` | 6,190,212 |
| `checker-high.json` | 170,409 | `588e5d850571227130fbb57b196f3344b9ebe13bc98bfde34522d5cd24e0b1f1` | 6,139,012 |
| `checker-medium.json` | 171,121 | `df5bcb7b293019266ba4c8ae2bddb985f572a545bd17f993ce56a5936bababf3` | 6,023,812 |
| `checker-low.json` | 171,069 | `5850ed2705083230c164065993da62a9de2fe0f112f2c7eac8fac577ab6c960c` | 5,934,212 |
| `edges-film3.json` | 184,949 | `389c271c844761beeccde2e0fe43ebd140c55d25f93a389b2b8c19be88530eab` | 5,712,596 |
| `edges-film2.json` | 184,944 | `e17497be593f9cb989c6cd5b3d7b912f70ea4d51aa2c002fae715636330484f3` | 5,710,268 |
| `edges-film1.json` | 185,228 | `4d3fc6bd3fdd02c8b26dfae1b4f4feaf1c40e815ff6033b1bd07501b5ab69cb3` | 5,700,028 |
| `edges-high.json` | 184,840 | `59a809578fd72f0e69bbc2240693a524bfb70096d85991cb94b4de707c3061d3` | 5,694,212 |
| `edges-medium.json` | 185,212 | `4aa2314b6680fc0c94656245923a95af15c1bc98813478a7dc7f7846c0300c13` | 5,688,212 |
| `edges-low.json` | 184,993 | `e94cf03187ab7bfdd628d4062374b9f9da26a82a0cb709a0ba936a7f2a67e6f3` | 5,682,668 |

The reports stayed local, outside Git; no report file is in the diff.

## Report consistency checks

All 12 reports passed an independent re-derivation from the published bytes:

- component names are exactly `G`, `B`, `R` in stored order at every row;
  no report contains `Y`, `U` or `V`;
- **600 report rows** (50 per report), generations 1..50, **588/588
  predecessor links** (49/49 per report: `input_sha256` of each later
  generation equals the previous `output_sha256`), plus 12/12
  `source_sha256 == generation-1 input_sha256`;
- **60 fresh-process decoder digests** (five per report: the primary decode
  plus four fresh repeats) and **24 same-process pair digests** (two per
  report); every digest equals the primary generation-1 decoded frame digest;
- `PSNR == Infinity` iff `mse == 0`, and every finite PSNR recomputes as
  `10*log10(4095**2 / mse)` with the 12-bit peak of **4095**; all 5,400
  component comparisons (600 rows x 3 components x 3 comparisons) passed;
- `changed_samples == 0` iff `max_abs_error == 0`; zero changed samples
  imply zero MSE and zero signed bias;
- `component_extrema` contains exactly `min`, `max`, `at_zero`, `at_4095`
  and stays inside `0..4095`; **no** report contains `below_tv_min` or
  `above_tv_max`;
- `equals_previous`, `equals_first`, `earlier_equal_generation`,
  `initial_lossless`, `no_extra_loss_in_measured_generations` and
  `observed_final_stable_since_generation` match the recomputed digests;
- the step evidence names the requested quality and SDK level and keeps
  `quant_prescale_state=NOT_MEASURED`; the scratch peak is below the
  57,639,018-byte budget.

No quality threshold, drift threshold, PASS/FAIL score or tolerance is
derived from these measurements.

## Measured vectors

### PSNR

| Report | Gen 1 vs source G / B / R (dB) | Gen 50 vs source G / B / R (dB) | Gen 50 vs gen 1 G / B / R (dB) |
| --- | --- | --- | --- |
| `checker` film3 | 59.1275 / 49.6324 / 49.6324 | 59.1275 / 49.6324 / 49.6324 | Infinity / Infinity / Infinity |
| `checker` film2 | 54.7246 / 54.7246 / 54.7246 | 54.7246 / 54.7246 / 54.7246 | Infinity / Infinity / Infinity |
| `checker` film1 | Infinity / 31.9462 / 31.9462 | Infinity / 31.9462 / 31.9462 | Infinity / Infinity / Infinity |
| `checker` high | 42.2778 / 42.2778 / 42.2778 | 42.2778 / 42.2778 / 42.2778 | Infinity / Infinity / Infinity |
| `checker` medium | 42.2778 / 30.1348 / 30.1348 | 42.2778 / 30.1348 / 30.1348 | Infinity / Infinity / Infinity |
| `checker` low | 30.1348 / 30.1348 / 30.1348 | 30.1348 / 30.1348 / 30.1348 | Infinity / Infinity / Infinity |
| `edges` film3 | 68.4822 / 66.4904 / 66.4904 | 40.0216 / 40.1308 / 40.1308 | 40.0786 / 40.1852 / 40.1852 |
| `edges` film2 | 68.1083 / 67.9139 / 67.9139 | 39.8870 / 40.0974 / 40.0974 | 39.9460 / 40.1637 / 40.1637 |
| `edges` film1 | 63.8116 / 62.2039 / 62.2039 | 39.6711 / 39.0489 / 39.0489 | 39.7412 / 39.1706 / 39.1706 |
| `edges` high | 67.0253 / 64.9060 / 64.9060 | 39.4879 / 39.6904 / 39.6904 | 39.5442 / 39.7695 / 39.7695 |
| `edges` medium | 60.5893 / 58.3178 / 58.3178 | 39.3641 / 39.4417 / 39.4417 | 39.5126 / 39.6674 / 39.6674 |
| `edges` low | 58.9275 / 52.8051 / 52.8051 | 38.7876 / 38.1794 / 38.1794 | 38.9875 / 38.7756 / 38.7756 |

### Generation-1 extrema

| Report | G min / max / at_zero / at_4095 | B min / max / at_zero / at_4095 | R min / max / at_zero / at_4095 |
| --- | --- | --- | --- |
| `checker` film3 | 4 / 4090 / 0 / 0 | 13 / 4081 / 0 / 0 | 13 / 4081 / 0 / 0 |
| `checker` film2 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 |
| `checker` film1 | 0 / 4095 / 4096 / 4096 | 103 / 3991 / 0 / 0 | 103 / 3991 / 0 / 0 |
| `checker` high | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 |
| `checker` medium | 31 / 4063 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 |
| `checker` low | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 |
| `edges` film3 | 0 / 4095 / 3873 / 3705 | 0 / 4095 / 3879 / 3708 | 0 / 4095 / 3879 / 3708 |
| `edges` film2 | 0 / 4095 / 3875 / 3701 | 0 / 4095 / 3864 / 3701 | 0 / 4095 / 3864 / 3701 |
| `edges` film1 | 0 / 4095 / 3926 / 3842 | 0 / 4095 / 3927 / 3840 | 0 / 4095 / 3927 / 3840 |
| `edges` high | 0 / 4095 / 3983 / 3865 | 0 / 4095 / 3985 / 3867 | 0 / 4095 / 3985 / 3867 |
| `edges` medium | 0 / 4095 / 3757 / 3662 | 0 / 4095 / 3756 / 3660 | 0 / 4095 / 3756 / 3660 |
| `edges` low | 0 / 4095 / 3952 / 3819 | 0 / 4095 / 3952 / 3820 | 0 / 4095 / 3952 / 3820 |

### Generation-50 extrema

| Report | G min / max / at_zero / at_4095 | B min / max / at_zero / at_4095 | R min / max / at_zero / at_4095 |
| --- | --- | --- | --- |
| `checker` film3 | 4 / 4090 / 0 / 0 | 13 / 4081 / 0 / 0 | 13 / 4081 / 0 / 0 |
| `checker` film2 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 |
| `checker` film1 | 0 / 4095 / 4096 / 4096 | 103 / 3991 / 0 / 0 | 103 / 3991 / 0 / 0 |
| `checker` high | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 |
| `checker` medium | 31 / 4063 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 |
| `checker` low | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 |
| `edges` film3 | 0 / 4083 / 3856 / 0 | 0 / 4093 / 3845 / 0 | 0 / 4093 / 3845 / 0 |
| `edges` film2 | 0 / 4077 / 3895 / 0 | 0 / 4086 / 3899 / 0 | 0 / 4086 / 3899 / 0 |
| `edges` film1 | 0 / 4062 / 3703 / 0 | 0 / 4094 / 3633 / 0 | 0 / 4094 / 3633 / 0 |
| `edges` high | 0 / 4086 / 3624 / 0 | 0 / 4095 / 3626 / 4 | 0 / 4095 / 3626 / 4 |
| `edges` medium | 0 / 4095 / 3619 / 2 | 0 / 4073 / 3598 / 0 | 0 / 4073 / 3598 / 0 |
| `edges` low | 0 / 4064 / 3509 / 0 | 0 / 4095 / 3462 / 5 | 0 / 4095 / 3462 / 5 |

Every report has `initial_lossless = false`. All six **checker** levels are
fixed points after generation 1 (`equals_previous` 49/49 for rows 2..50,
`equals_first` 49/49, `earlier_equal_generation` 1 for rows 2..50,
`observed_final_stable_since_generation = 1`,
`no_extra_loss_in_measured_generations = true`). All six **edges** levels
have no repeated generation (`equals_previous` 0/49, `equals_first` 0/49,
`earlier_equal_generation` null for every row,
`observed_final_stable_since_generation = null`,
`no_extra_loss_in_measured_generations = false`). Exact fixed points are
reported as measured; no quality or drift threshold is derived. On `checker`
film1 only `G` is lossless (`PSNR = Infinity`, `at_zero = at_4095 = 4096`);
`B`/`R` remain lossy and the whole frame is not lossless. No alpha plane
exists in these reports.

## Decoder repeat evidence

For all 12 reports, the five fresh-process decoder digests (the primary
decode plus four fresh repeats) and the two same-process decoder-instance
digests are identical to the primary generation-1 decoded frame digest.
The same-process pair is two decoder instances in one child, not one session,
not an adaptive sequence and not an independent pixel oracle.

## Tests actually run

- Baseline on #604 head before the change:
  `python3 -B -m unittest tests.test_generation_control` — **89 tests,
  88 PASS, 1 Windows-only SKIP, 0 FAIL**, `OK (skipped=1)`, exit 0, 20.317 s.
- At the tested code commit `bf728d9`:
  - `python3 -B -m unittest tests.test_generation_control` — **90 tests,
    89 PASS, 1 SKIP, 0 FAIL**, `OK (skipped=1)`, exit 0, 47.450 s.
  - `python3 -O -B -m unittest tests.test_generation_control` — **90 tests,
    89 PASS, 1 SKIP, 0 FAIL**, `OK (skipped=1)`, exit 0, 47.898 s.

The new test is `test_rgb_checker_edges_six_quality_matrix`; the existing
YUV and RGB tests are unchanged and still pass.

Mutation control (local, not committed): changing only the `gbrp12le` plane
table in `tools/measure_cfhd_generations.py` from `("G", "B", "R")` to
`("Y", "U", "V")` made the focused run
`python3 -B -m unittest tests.test_generation_control.RGBPixelFormatControls.test_rgb_checker_edges_six_quality_matrix`
fail with **12 subtest failures, exit 1** in 27.941 s. The first expected
assertion was `AssertionError: Lists differ: ['Y', 'U', 'V'] != ['G', 'B', 'R']`
at the `versus_original` plane-name check; all 12 reports failed the same
way. After `git checkout -- tools/measure_cfhd_generations.py`, `git diff`
was empty and both files were byte-identical to before:

```text
8bb7a1fc93057c9dc1924103513abc6e1f29121ed2d09b635b841ca1773d7c74  tests/test_generation_control.py
8abd918f81a288e8d819ab8c8c4815627891cf2b28ddd98ada313d2107e93626  tools/measure_cfhd_generations.py
```

## Kernel and scope checks

- `tools/measure_cfhd_generations.py` is unchanged: `git diff 6733924694..HEAD
  -- tools/` is empty; its blob is still `297bd027...` and it is not in the
  diff against #604.
- `git diff 6733924694..HEAD -- upstream/` is empty and `git status --porcelain
  upstream/` is empty. No codec, CMake, CI, golden or new test-target file
  changed.
- The diff against #604 is exactly this receipt (new), the +5-line contract
  paragraph and the +91-line test.

## Not claimed / NOT_RUN

- `gbrap12le` six-quality checker/edges matrix (alpha is separate, Slice D).
- `noise` and `flat` outside `film3`; `alpha-ramp` outside `film3`; other
  patterns outside the measured lane.
- Linux YUV reports, new six-quality ramp reports and any existing #596/#604
  change.
- 1080p/4K, private corpus, GPU/CUDA/Metal/Vulkan, Bayer (not listed by the
  pinned FFmpeg build), Windows and macOS.
- HyperCine/GoPro/mixed chains, the HyperCine decoder, VC-5/normative
  conformance, actual quant/prescale tables, persistent sessions and more than
  50 generations.
- Any quality/PASS-FAIL threshold or alpha-losslessness claim.

FFmpeg-only control, not HyperCine/GoPro/VC-5 qualification. The quoted PSNR
and extrema values are measurements for this host, this FFmpeg build and these
patterns; they are not a general codec claim.
