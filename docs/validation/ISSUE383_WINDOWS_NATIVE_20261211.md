# Issue 383: native Windows execution of the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt records one native Windows x86_64 run of the maintained runner
unchanged. It adds platform/build evidence; it does not replace the retained
Linux experiment in `ISSUE383_FFMPEG_GENERATION_CONTROL.md`.

## Exact identities

| Item | Value |
| --- | --- |
| Source base | `f441f53e36258c65202ab694b98de02bda2bc1db` (`main`) |
| `tools/measure_cfhd_generations.py` | `c5d2c3d555664296cc59ef3a7143a5c0a1e844861ea5bdfe07d8b9fb598817c1` |
| `tests/test_generation_control.py` | `f8df68a1ec15b1737af5d8d27b32084e395b444d92d3f252b41bacf2fcc3e1f8` |
| FFmpeg executable | `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec`, 105,423,872 bytes |

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10, MSVC
19.44.35229.0 (Build Tools 17 2022), CMake/CTest 3.31.12.
FFmpeg: `9.0.2-essentials_build-www.gyan.dev`, built with GCC 16.2.0 (MSYS2).
CUDA, Vulkan and Metal are off; no GPU path is involved.

The runner and test module are byte-identical to `main`; this receipt changes
no tool, test, CMake, workflow, corpus or frozen `upstream/` content. Frozen
`upstream/` is `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`.

## What actually ran

Four synthetic 128x64 planar YUV422p10le inputs (flat, boundary-crossing ramp,
checkerboard, seeded noise `0x1337BEEF`), TV range / BT.709 / left chroma
position, `+yuv422p10le`, no RGB conversion or chroma resampling requested.
`film3` with one requested thread, fresh single-frame encoder and decoder
processes at every step.

Every case ran generations 1..50 feeding the immediately previous decoded raw
frame into the next encoder: **200 complete encode/decode steps**. Each case
also decoded its identical first-generation AVI in five fresh processes: **20
decoded outputs**, all five agreeing per case. This is the same protocol as the
retained Linux run, not a shortened variant.

## Results

PSNR uses peak 1023, TV-range samples. Max error is in native 10-bit sample
units. Report files were published into one pre-existing directory through the
tool's Windows rename branch; none replaced an existing destination.

| Pattern | Y PSNR vs original, gen 1 | Y PSNR vs original, gen 50 | Max absolute difference gen 50 vs gen 1: Y / U / V | Stable after gen 1? |
| --- | ---: | ---: | --- | --- |
| Flat | Infinity | Infinity | 0 / 0 / 0 | Yes, all measured generations; initially lossless too |
| Ramp | 59.3240 dB | 25.4335 dB | 137 / 126 / 106 | No |
| Checkerboard | 48.6594 dB | 26.3241 dB | 49 / 0 / 0 | No |
| Noise | 51.9100 dB | 24.8851 dB | 109 / 163 / 99 | No |

Flat reports `initial_lossless = true`; ramp, checkerboard and noise report
`false`. Ramp, checkerboard and noise also report
`no_extra_loss_in_measured_generations = false` and
`observed_final_stable_since_generation = null`. Flat reports
`observed_final_stable_since_generation = 0`: every measured output equalled
the source frame, so the chain never moved.

Cycle and fixed-point search over the 50 recorded states: flat revisits
generation 0 in all 50 rows; ramp, checkerboard and noise revisit **no**
earlier state, so no cycle and no later fixed point were observed inside this
window for those three.

Sanitized full-receipt SHA-256 (per-generation JSON retained outside Git):

| Pattern | Receipt SHA-256 | Bytes | Source SHA-256 |
| --- | --- | ---: | --- |
| Flat | `9fd97c906156e016500ed0394094ebbcb7e35ceb10c74f121de3001b82cf620b` | 151,875 | `5e9b1921b6653f51d4654d7d67a20a3bd43444de31a7ee570b1684bcd573feff` |
| Ramp | `a57245b48dbb921bb7151311dc9c6d78e945db4bcbc60af1a08101a68b0f6016` | 167,483 | `8a489a79c02ce954bd8f8d60d3d1c9ad7854d4779fe78dd55b000dc8eb0f68b6` |
| Checkerboard | `41ba917f93e045ec29cf877888a1a5768e5f7d80bde73808c29ce9abf382d671` | 155,254 | `14257b325716af7355abc7b613172964d0eeb294e3154b871ebb4c869ce10998` |
| Noise | `651b261022c9bed0e6e2752ba94b08313f764bfb9fe0201e488d22c84b444624` | 167,581 | `5ba9c23f3c0e143ab61866e75deaf663a1521821be81299f363d3dc44296974a` |

First- and last-generation output SHA-256:

| Pattern | Generation 1 | Generation 50 |
| --- | --- | --- |
| Flat | `5e9b1921b6653f51d4654d7d67a20a3bd43444de31a7ee570b1684bcd573feff` | same as generation 1 |
| Ramp | `c280f1dcf54e219898f2eb15cf7919cff6714721290e99a0a1c45f13be11bb61` | `39748e6410777d545922a20309e3c23263365b3362cd77e1c3fecf5c27781b43` |
| Checkerboard | `e243516d1642892c9688c35d2ff20ff91e35713bf48cba3af4a7b2f373052183` | `53d76c2980d6df803ce72076c1c955500b1bfbb1236bd4c5527a2fe5574e230b` |
| Noise | `258a5049b4a0fd94bea3e3309da41d9dd87eac43b6e12b77db71e068265da544` | `745c1742409f8d15b7500e4421be61bb32782a6d45f0382a674ba57a0dfa2d37` |

## Comparison with the retained Linux result

The retained Linux experiment used Debian FFmpeg `7.1.5-0+deb13u1`. On Windows
FFmpeg `9.0.2` the quoted metrics agree with it:

| Pattern | Y PSNR gen 1 (Windows / Linux) | Y PSNR gen 50 (Windows / Linux) | Max absolute difference gen 50 vs gen 1 (Windows / Linux) |
| --- | --- | --- | --- |
| Flat | Infinity / Infinity | Infinity / Infinity | 0 / 0 / 0 both |
| Ramp | 59.3240 / 59.3240 dB | 25.4335 / 25.4335 dB | 137 / 126 / 106 both |
| Checkerboard | 48.6594 / 48.6594 dB | 26.3241 / 26.3241 dB | 49 / 0 / 0 both |
| Noise | 51.9100 / 51.9100 dB | 24.8851 / 24.8851 dB | 109 / 163 / 99 both |

This is agreement of the reported metrics to four decimals across a different
platform, FFmpeg build and major version. It is not packet or frame equality:
no per-generation frame hashes from the Linux run are retained in Git, so
bitwise cross-build equality remains **NOT_ESTABLISHED**, and digest values
above identify this Windows run only.

## Native controls exercised on this host

- `tests/test_generation_control.py` **37/37 OK** in normal Python (2.429 s)
  and **37/37 OK** under `-O` (2.363 s); zero skips.
- A wrong executable digest is refused before any process starts: exit 1, the
  generic message only, and no report file is created.
- All four reports were published into an existing directory; the Windows
  rename branch deliberately refuses an existing destination, and no prior file
  was replaced. Sanitized receipts contain no host path, user name or tool
  location.

## Repository gates on this head

- Fresh strict configure (`STANDALONE=ON`, `UPSTREAM=OFF`, CUDA/Metal/Vulkan
  OFF, tests ON, `REQUIRE_EXTERNAL_DECODE=ON`, benchmarks OFF) registers
  **179** tests.
- Complete serial `ctest -C Release --output-on-failure` (`-j1`): **179/179
  PASS, 0 failed, 0 skipped**, 1860.75 s; log SHA-256
  `ff7bc01d01297917904b2b2f9541017ab0db0475b1e9212364b1f4a711a1c4e2`.
- A discarded first attempt used a malformed MSBuild argument, so the test
  executables were absent and CTest reported `Not Run`; that log is not a
  result and none of its rows are reused here.

## Limits

- FFmpeg encode/decode only. No HyperCine, GoPro SDK, VC-5 conformance or
  external-decoder pixel correctness.
- `film3` is a preset name, not proof of fixed actual parameters:
  quant/prescale/adaptive state remains **NOT_MEASURED**.
- One requested thread, fresh single-frame sessions; no persistent-session or
  adaptive-sequence proof. No cross-host pixel correctness.
- No RGB/chroma conversion path was requested or measured; clipping is reported
  only as `at_zero`/`at_1023` counts in the retained receipts.
- The 8-second FFmpeg timeout is per invocation, not an end-to-end deadline;
  the runner is a control, not a sandbox for arbitrary binaries or process
  trees.
- No performance, throughput or memory claim; no GPU, macOS or Linux execution
  in this receipt. Nothing here is a golden/pixel oracle.

## Reproduce

Bind a trusted local executable through the existing variables; the hash above
identifies this run, not every installation. Use new output paths.

```sh
python -B tests/test_generation_control.py
python -B -O tests/test_generation_control.py
python -B tools/measure_cfhd_generations.py \
  --ffmpeg "$HYPERCINE_FFMPEG" \
  --ffmpeg-sha256 "$HYPERCINE_FFMPEG_SHA256" \
  --case ramp --output issue383-ramp-windows.json
```

Repeat the last invocation separately for `flat`, `checker` and `noise` with
new output filenames in an existing, trusted directory.
