# Issue 383: six-quality `gbrap12le` checker/edges matrix on the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt records Slice D of the FFmpeg-only generation control: the native
`gbrap12le` `checker` and `edges` patterns measured at all six quality options
with the separate fourth `A` plane reported as its own component in every row.
It adds no gate, tolerance or quality threshold and makes no claim that alpha
is lossless in general.

## Exact identities

| Item | Value |
| --- | --- |
| Branch | `codex/383-sliced-gbrap12-matrix-20261218` |
| Stack base | Draft [#637](https://github.com/louis-0hrs/HyperCine/pull/637) head `f9eef2f95a3dcd418b7b49ab9e1117836aef95fa`, tree `62506dd8fd420c0a97d72dda90c2146fafc98846` |
| PR base branch | `codex/383-slicec-gbrp12-matrix-20261217` |
| Tested code commit | `3fa67ac70745b34ce7d2b3843865146ab57c6921`, tree `eae246067a101aa61a586071b9fbaa78b05a5c0f` |
| `tools/measure_cfhd_generations.py` | blob `297bd0276c8867b3b92c91162b1d2637f0d7a18c`, SHA-256 `8abd918f81a288e8d819ab8c8c4815627891cf2b28ddd98ada313d2107e93626`, 32,617 bytes (unchanged from #637) |
| `tests/test_generation_control.py` | blob `4c0fc1e43ab9131da2f553965b2e899c3bcece47`, SHA-256 `aaadaa895467376d306121d6f4f2c336bad794c356ce4ba66105567b6a7a72fc`, 119,450 bytes |
| `docs/VALIDATION_CONTRACT.md` | blob `456deb4db2a1a6dc2c3b677167faee22d6ffba57`, SHA-256 `963ac65296e8db31e44bb6b94bbef3059bde6ad5cc1ad3244abefd3a5eb95ca0`, 21,288 bytes |
| FFmpeg executable | `ffmpeg`, `9.0.2-essentials_build-www.gyan.dev`, SHA-256 `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec` |
| Frozen `upstream/` | `git diff f9eef2f95..HEAD -- upstream/` empty; `git status --porcelain upstream/` empty |

Host: Windows 11 Pro 10.0.26100 x86_64, Python 3.12.10, CMake 3.31.12 (not used for this pure Python control).
CPU only; no GPU path involved. The FFmpeg executable is the local pinned
Windows build; the exact first `ffmpeg -version` line was `ffmpeg version 9.0.2-essentials_build-www.gyan.dev`.
Its SHA-256 was recorded before the measurements. File hashes above are over
the Git object bytes (LF-normalised), so they are identical on every checkout.

## Change under test

- `tests/test_generation_control.py`: two new tests in `RGBPixelFormatControls`
  and `RGBPixelFormatMutations`. `test_gbrap12le_checker_edges_six_quality_matrix`
  runs the CLI for the 2 patterns x 6 quality options = **12 CLI reports** with
  `--pixel-format gbrap12le`; it checks `pixel_format`, the root and per-row
  `encoder_quality_option`/`sdk_quality_level`, the encoder command's quality
  and format arguments, the 4-plane names `G`, `B`, `R`, `A`, `at_zero`/`at_4095`
  extrema, the absence of `below_tv_min`/`above_tv_max`, the 4095 PSNR peak
  for finite scores, and `psnr_db="Infinity"` exactly when `mse=0`. The reports
  were retained locally outside Git.
  `test_gbrap12le_edges_alpha_change_stays_on_its_own_plane` changes one alpha
  sample of the edges pattern and checks that the production report keeps `A` as
  its own component while a disposable mutant table `("G", "B", "R", "R")`
  drops `A` and misreports the change on `R`.
- `docs/VALIDATION_CONTRACT.md`: the `gbrap12le` checker/edges six-quality
  matrix is recorded as measured, with the fourth `A` plane as its own component
  in every row; it is not a quality threshold or a lossless-alpha claim.
- `tools/measure_cfhd_generations.py`: **not changed** (same blob). The #604
  admission of `checker`/`edges` for `gbrap12le` and its 4-plane counts are
  already present; no codec, CMake, CI, golden, `upstream/`, CLI, report-field
  or new test-target change.

## What actually ran

Single case per report, 128x64, generations 1..50 feeding the immediately
previous decoded frame into the next encoder, with the generation-1 repeats
and a fresh per-run private scratch tree. Each report has **105 ffmpeg
children** (50 encodes, 50 primary decodes, four fresh repeat decodes and one
same-process pair child) and failed closed on any unexpected scratch entry or
overshoot.

The 12 reports are **600 generations**, **1,200 encode/decode steps** and
**1,260 ffmpeg children**. Commands (run sequentially, output in the private
scratch directory):

```sh
python -B tools/measure_cfhd_generations.py \
  --ffmpeg ffmpeg --ffmpeg-sha256 3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec \
  --pixel-format gbrap12le --case <checker|edges> \
  --quality <film3|film2|film1|high|medium|low> \
  --output <scratch>/alpha-<case>-<quality>.json
```

Before every run, free space on the scratch volume was at least **64,252,063,744 bytes** (about 59.8 GiB), above the
20-GiB floor; no run was aborted. The per-report scratch budget was
59,375,722 bytes; the observed peaks below stayed well below it.
Measured wall time per report (the first report included setup): min 34.484 s, max 38.906 s, total 430.155 s.

| Local report | Bytes | SHA-256 | Scratch peak (bytes) |
| --- | ---: | --- | ---: |
| `alpha-checker-film3.json` | 207,915 | `b426ee972261bce7c95483f38351e25a46a29429b40771df0ab3ac1d8eaa684d` | 8,652,316 |
| `alpha-checker-film2.json` | 207,560 | `4143bd8584bfbdc3dce19667051291b92b65ebc64dfd62e100e96bda81823f84` | 8,575,516 |
| `alpha-checker-film1.json` | 207,856 | `789a7afbc65066f39fc0fb020de116b68e159b9c128bf51b5d4e78d1315a13ee` | 8,191,516 |
| `alpha-checker-high.json` | 207,710 | `41675c4837521cda15c654797de808c578a4d0353282011aafc64dd40c283507` | 8,114,716 |
| `alpha-checker-medium.json` | 208,422 | `5bd017eae5cb212252df87e6dc22e4c62d0e0b1e6f7fdff5b0ab6b99fa6fc5ba` | 7,961,116 |
| `alpha-checker-low.json` | 208,370 | `9cff6df09f27cbd8ef512f626ebdf3242d9a2d2e8f45f5f0073b398850905f3c` | 7,833,116 |
| `alpha-edges-film3.json` | 222,249 | `efb6b54d15755486d5150b47c866f4ecce217886814a1bfd043b645f786fe109` | 7,521,900 |
| `alpha-edges-film2.json` | 222,281 | `2c1a5714e53cab2a0c354a890f052f6d7fbfe07000fc49fcd6e9801ad5313fd0` | 7,518,772 |
| `alpha-edges-film1.json` | 222,579 | `34c599d8e10a411a0d62f8edf2fd841105ab1597859799ebd95f19051e87c8ea` | 7,504,532 |
| `alpha-edges-high.json` | 222,191 | `1750ac992651da6408a73a46d70a790446bec19b4c8da66206913d3757a77fc8` | 7,497,116 |
| `alpha-edges-medium.json` | 222,566 | `07e9d922ce902bf8b9a0ca9e741d5cf88a45402517bafbf276d18a4d5ca391c2` | 7,488,316 |
| `alpha-edges-low.json` | 222,345 | `15c95e0aab60bde16a09f313e67063b0ea626ff6ba53163dce0f6b8f3c878217` | 7,481,972 |

The reports stayed local, outside Git; no report file is in the diff.

## Report consistency checks

All 12 reports passed an independent re-derivation from the published bytes:

- component names are exactly `G`, `B`, `R`, `A` in stored order at every row;
  no report contains `Y`, `U` or `V`;
- **600 report rows** (50 per report), generations 1..50, **588/588**
  predecessor links (49/49 per report: `input_sha256` of each later
  generation equals the previous `output_sha256`), plus 12/12
  `source_sha256 == generation-1 input_sha256`;
- **60 fresh-process decoder digests** (five per report: the primary decode
  plus four fresh repeats) and **24 same-process pair digests** (two per
  report); every digest equals the primary generation-1 decoded frame digest;
- `PSNR == Infinity` iff `mse == 0`, and every finite PSNR recomputes as
  `10*log10(4095**2 / mse)` with the 12-bit peak of **4095**; all 7,200
  component comparisons (600 rows x 4 components x 3 comparisons) passed
  (3,651 infinite and 3,549 finite scores);
- `changed_samples == 0` iff `max_abs_error == 0`; zero changed samples
  imply zero MSE and zero signed bias;
- `component_extrema` contains exactly `min`, `max`, `at_zero`, `at_4095`
  and stays inside `0..4095`; **no** report contains `below_tv_min` or
  `above_tv_max` (2,400 plane extrema checked);
- `equals_previous`, `equals_first`, `earlier_equal_generation`,
  `initial_lossless`, `no_extra_loss_in_measured_generations` and
  `observed_final_stable_since_generation` match the recomputed digests;
- the step evidence names the requested quality and SDK level and keeps
  `quant_prescale_state=NOT_MEASURED`; the scratch peak is below the
  59,375,722-byte budget.

No quality threshold, drift threshold, PASS/FAIL score or tolerance is
derived from these measurements.

## Measured vectors

### PSNR

| Report | Gen 1 vs source G / B / R / A (dB) | Gen 50 vs source G / B / R / A (dB) | Gen 50 vs gen 1 G / B / R / A (dB) |
| --- | --- | --- | --- |
| `checker` film3 | 59.1275 / 49.6324 / 49.6324 / Infinity | 59.1275 / 49.6324 / 49.6324 / Infinity | Infinity / Infinity / Infinity / Infinity |
| `checker` film2 | 54.7246 / 54.7246 / 54.7246 / Infinity | 54.7246 / 54.7246 / 54.7246 / Infinity | Infinity / Infinity / Infinity / Infinity |
| `checker` film1 | Infinity / 31.9462 / 31.9462 / Infinity | Infinity / 31.9462 / 31.9462 / Infinity | Infinity / Infinity / Infinity / Infinity |
| `checker` high | 42.2778 / 42.2778 / 42.2778 / Infinity | 42.2778 / 42.2778 / 42.2778 / Infinity | Infinity / Infinity / Infinity / Infinity |
| `checker` medium | 42.2778 / 30.1348 / 30.1348 / Infinity | 42.2778 / 30.1348 / 30.1348 / Infinity | Infinity / Infinity / Infinity / Infinity |
| `checker` low | 30.1348 / 30.1348 / 30.1348 / Infinity | 30.1348 / 30.1348 / 30.1348 / Infinity | Infinity / Infinity / Infinity / Infinity |
| `edges` film3 | 68.4822 / 66.4904 / 66.4904 / Infinity | 40.0216 / 40.1308 / 40.1308 / Infinity | 40.0786 / 40.1852 / 40.1852 / Infinity |
| `edges` film2 | 68.1083 / 67.9139 / 67.9139 / Infinity | 39.8870 / 40.0974 / 40.0974 / Infinity | 39.9460 / 40.1637 / 40.1637 / Infinity |
| `edges` film1 | 63.8116 / 62.2039 / 62.2039 / Infinity | 39.6711 / 39.0489 / 39.0489 / Infinity | 39.7412 / 39.1706 / 39.1706 / Infinity |
| `edges` high | 67.0253 / 64.9060 / 64.9060 / Infinity | 39.4879 / 39.6904 / 39.6904 / Infinity | 39.5442 / 39.7695 / 39.7695 / Infinity |
| `edges` medium | 60.5893 / 58.3178 / 58.3178 / Infinity | 39.3641 / 39.4417 / 39.4417 / Infinity | 39.5126 / 39.6674 / 39.6674 / Infinity |
| `edges` low | 58.9275 / 52.8051 / 52.8051 / Infinity | 38.7876 / 38.1794 / 38.1794 / Infinity | 38.9875 / 38.7756 / 38.7756 / Infinity |

### Generation-1 extrema

| Report | G min / max / at_zero / at_4095 | B min / max / at_zero / at_4095 | R min / max / at_zero / at_4095 | A min / max / at_zero / at_4095 |
| --- | --- | --- | --- | --- |
| `checker` film3 | 4 / 4090 / 0 / 0 | 13 / 4081 / 0 / 0 | 13 / 4081 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` film2 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` film1 | 0 / 4095 / 4096 / 4096 | 103 / 3991 / 0 / 0 | 103 / 3991 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` high | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` medium | 31 / 4063 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` low | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `edges` film3 | 0 / 4095 / 3873 / 3705 | 0 / 4095 / 3879 / 3708 | 0 / 4095 / 3879 / 3708 | 0 / 4095 / 4096 / 4096 |
| `edges` film2 | 0 / 4095 / 3875 / 3701 | 0 / 4095 / 3864 / 3701 | 0 / 4095 / 3864 / 3701 | 0 / 4095 / 4096 / 4096 |
| `edges` film1 | 0 / 4095 / 3926 / 3842 | 0 / 4095 / 3927 / 3840 | 0 / 4095 / 3927 / 3840 | 0 / 4095 / 4096 / 4096 |
| `edges` high | 0 / 4095 / 3983 / 3865 | 0 / 4095 / 3985 / 3867 | 0 / 4095 / 3985 / 3867 | 0 / 4095 / 4096 / 4096 |
| `edges` medium | 0 / 4095 / 3757 / 3662 | 0 / 4095 / 3756 / 3660 | 0 / 4095 / 3756 / 3660 | 0 / 4095 / 4096 / 4096 |
| `edges` low | 0 / 4095 / 3952 / 3819 | 0 / 4095 / 3952 / 3820 | 0 / 4095 / 3952 / 3820 | 0 / 4095 / 4096 / 4096 |

### Generation-50 extrema

| Report | G min / max / at_zero / at_4095 | B min / max / at_zero / at_4095 | R min / max / at_zero / at_4095 | A min / max / at_zero / at_4095 |
| --- | --- | --- | --- | --- |
| `checker` film3 | 4 / 4090 / 0 / 0 | 13 / 4081 / 0 / 0 | 13 / 4081 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` film2 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 | 7 / 4087 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` film1 | 0 / 4095 / 4096 / 4096 | 103 / 3991 / 0 / 0 | 103 / 3991 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` high | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 | 31 / 4063 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` medium | 31 / 4063 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `checker` low | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 127 / 3967 / 0 / 0 | 0 / 4095 / 4096 / 4096 |
| `edges` film3 | 0 / 4083 / 3856 / 0 | 0 / 4093 / 3845 / 0 | 0 / 4093 / 3845 / 0 | 0 / 4095 / 4096 / 4096 |
| `edges` film2 | 0 / 4077 / 3895 / 0 | 0 / 4086 / 3899 / 0 | 0 / 4086 / 3899 / 0 | 0 / 4095 / 4096 / 4096 |
| `edges` film1 | 0 / 4062 / 3703 / 0 | 0 / 4094 / 3633 / 0 | 0 / 4094 / 3633 / 0 | 0 / 4095 / 4096 / 4096 |
| `edges` high | 0 / 4086 / 3624 / 0 | 0 / 4095 / 3626 / 4 | 0 / 4095 / 3626 / 4 | 0 / 4095 / 4096 / 4096 |
| `edges` medium | 0 / 4095 / 3619 / 2 | 0 / 4073 / 3598 / 0 | 0 / 4073 / 3598 / 0 | 0 / 4095 / 4096 / 4096 |
| `edges` low | 0 / 4064 / 3509 / 0 | 0 / 4095 / 3462 / 5 | 0 / 4095 / 3462 / 5 | 0 / 4095 / 4096 / 4096 |

Every report has `initial_lossless = false`. All six **checker** levels are
fixed points after generation 1 (`equals_previous` 49/49 for rows 2..50,
`equals_first` 49/49, `earlier_equal_generation` 1 for rows 2..50,
`observed_final_stable_since_generation = 1`,
`no_extra_loss_in_measured_generations = true`). All six **edges** levels
have no repeated generation (`equals_previous` 0/49, `equals_first` 0/49,
`earlier_equal_generation` null for every row,
`observed_final_stable_since_generation = null`,
`no_extra_loss_in_measured_generations = false`). On every measured report
the separate `A` plane has `PSNR = Infinity` (`mse = 0`, `at_zero = at_4095 = 4096`)
while `G`/`B`/`R` remain lossy and the whole frame is not lossless. On
`checker` `film1` only `G` is lossless; `B`/`R` are lossy. That is a
measurement for this host, this FFmpeg build and these two patterns, not a
general lossless-alpha or lossless-codec claim.

## Decoder repeat evidence

For all 12 reports, the five fresh-process decoder digests (the primary
decode plus four fresh repeats) and the two same-process decoder-instance
digests are identical to the primary generation-1 decoded frame digest.
The same-process pair is two decoder instances in one child, not one session,
not an adaptive sequence and not an independent pixel oracle.

## Tests actually run

- Baseline on #637 head before the change: `python -B -m unittest tests.test_generation_control` — **90 tests, 89 PASS, 1 SKIP, 0 FAIL**, `OK (skipped=1)`, exit 0, 141.153 s.
- At the tested code commit `3fa67ac`:
  - `python -B -m unittest tests.test_generation_control` — **92 tests, 91 PASS, 1 SKIP, 0 FAIL**, `OK (skipped=1)`, exit 0, 238.733 s.
  - `python -O -B -m unittest tests.test_generation_control` — **92 tests, 91 PASS, 1 SKIP, 0 FAIL**, `OK (skipped=1)`, exit 0, 259.535 s.

The new tests are `test_gbrap12le_checker_edges_six_quality_matrix` and
`test_gbrap12le_edges_alpha_change_stays_on_its_own_plane`; the existing
YUV and RGB tests are unchanged and still pass.

## Mutation control (local, not committed)

Temporarily changing only the `gbrap12le` plane table in
`tools/measure_cfhd_generations.py` from `("G", "B", "R", "A")` to
`("G", "B", "R", "R")` changed the focused run below.

```sh
python -B -m unittest tests.test_generation_control.RGBPixelFormatControls.test_gbrap12le_checker_edges_six_quality_matrix
```

The focused run failed with **12 subtest failures, exit 1** (`Ran 1 test in 105.303s`, `FAILED (failures=12)`). Every subtest failed at the `versus_original` plane-name check with `AssertionError: Lists differ: ['G', 'B', 'R'] != ['G', 'B', 'R', 'A']`; the mutated working-tree SHA-256 was `2ab13cd3022153d22af9673d83ff1b4c35bf5765539a04336e9b64bb7515dde1`.
After restoring the file, `git diff -- tools/measure_cfhd_generations.py` was
empty and its blob was byte-identical to before:

```text
297bd0276c8867b3b92c91162b1d2637f0d7a18c  tools/measure_cfhd_generations.py
```

## Kernel and scope checks

- `tools/measure_cfhd_generations.py` is unchanged: its blob is still
  `297bd0276c88...` and it is not in the diff against #637.
- `git diff f9eef2f95..HEAD -- upstream/` is empty and `git status --porcelain
  upstream/` is empty. No codec, CMake, CI, golden or new test-target file
  changed.
- The diff against #637 is exactly this receipt (new), the +6/-3 contract
  paragraph and the +121-line test.

## Not claimed / NOT_RUN

- `gbrp12le` six-quality checker/edges matrix (measured in Slice C).
- `noise` and `flat` outside `film3`; `alpha-ramp` outside `film3`; other
  patterns outside the measured lane.
- Linux YUV reports, new six-quality ramp reports and any existing #596/#604/#637
  change.
- 1080p/4K, private corpus, GPU/CUDA/Metal/Vulkan, Bayer (not listed by the
  pinned FFmpeg build), Linux and macOS.
- HyperCine/GoPro/mixed chains, the HyperCine decoder, VC-5/normative
  conformance, actual quant/prescale tables, persistent sessions and more than
  50 generations.
- Any quality/PASS-FAIL threshold or general alpha-losslessness claim.

FFmpeg-only control, not HyperCine/GoPro/VC-5 qualification. The quoted PSNR
and extrema values are measurements for this host, this FFmpeg build and these
patterns; they are not a general codec claim.

## Follow-up: timeout-only commit and consolidation onto current main

The "Change under test" and "Kernel and scope checks" sections above describe
the tested code commit `3fa67ac70745b34ce7d2b3843865146ab57c6921` and the
receipt commit `8a5c10436c0cce4b9b63b7028dbd1666505ffb63`, not a later
head. A separate follow-up commit
`6bd428a9f4698301bb76a55e9c21df2a575eea72` (tree
`a63cfca380b97cc767e918b4f14585a801475e14`, single parent `8a5c104`) changes
only `CMakeLists.txt`: `TIMEOUT 120` becomes `TIMEOUT 300` for both
`test_generation_control` and `test_generation_control_optimized` (blob
`1f546d2933367a6087bc6a9482d08eae336e6323` to
`d622749026ad6400452f0d2f21b7f56905544d2c`, +1/-1). The statement that no
CMake file changed holds for `3fa67ac` and `8a5c104`; no test, tool or
contract byte changed between `3fa67ac` and `6bd428a`, so the measured
matrix above stays bound to the code commit `3fa67ac`.

The consolidation head merges `6bd428a` onto current `main`
`1828a469b77b46e8c9a7926b8b00c1eb51a74168` (merge-base
`4334d3aca9701347be7648d871ff2659557349c8`) without conflicts at merge
commit `3140e28bb422887cc90b375e06eeb0e375f4a0ff`, tree
`969185bf66670f0f5f1e0c9e717813495e0d3eb8`, which keeps the 300-second
timeout and all measured receipts; the only changes against `main` are the ten
stack files (tests, tool, contract, receipts, CMake timeout, upstream-immutable
allowlist) and `upstream/` is unchanged. This addendum is the reconciliation
commit on top of that merge; the exact branch-tip SHA and tree, per-file blob
bindings and hosted results are recorded in the Draft PR against `main` and
the #383 handoff.
