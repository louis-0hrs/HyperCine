<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Apple Silicon UHD camera benchmark

This manual [#45 experiment](https://github.com/louis-0hrs/HyperCine/issues/45#issuecomment-8105274650)
measures complete legacy CFHD encoding of one 32-picture camera take.
It uses host BGRA8, progressive 4:2:2 p10, GOP 1 and the existing shared
writer. It leaves `benchmark_codec`, the public database, CLI, product
eligibility and all encoder settings unchanged. The small sample from one
take cannot establish sustained speed for other clips or workstations.

## Source and deterministic preparation

**Tears of Steel**, Blender Foundation / Blender Institute, 2012.
The [original camera plate release](https://mango.blender.org/production/4-tb-original-4k-footage-available-as-cc-by/)
makes the footage available under Creative Commons Attribution for
technical uses. See the [project credits and licensing](https://mango.blender.org/about/)
and [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
The actors retain their portrait and privacy rights. Use this test only
for technical evaluation. No advertising or endorsement is implied.
This test adds no footage to the repository. The project code license applies
to the tools. The source plates retain their own license.

Obtain the 32 consecutive files `02_3a_00640.exr` through
`02_3a_00671.exr` from [the Xiph archive](https://media.xiph.org/tearsofsteel/tearsofsteel-footage-exr/02_3a/linear/).
Use a local directory outside the checkout and set
`HYPERCINE_CAMERA_EXR` to that directory. The scripts do no networking.
The camera was a Sony F65. The production converted the material via
ACES to scene-linear Rec.709. The original sensor rate is unknown.
The **benchmark file** has a declared playback rate of 30/1 matching
the default encoder timecode. No frame-rate field was present in the
plates. Every input appears once in increasing order.

| Property | Value |
| --- | --- |
| Original file | 4096×2160 square pixels, OpenEXR, uncompressed half-float B, G, R |
| Bytes per plate / total | 53,119,147 / 1,699,812,704 |
| SHA-256 over 32 concatenated binary EXR SHA-256 values | `fd6fd66f292676492145866d4cbda3194216c32eea9129262b1c0aafd77ce9b2` |
| Derived file | 3840×2160, bottom-up full-range BGRA8, opaque, no header or padding |
| Stride / frame / file bytes | 15,360 / 33,177,600 / 1,061,683,200 |
| Complete derived SHA-256 | `a26c9627c86f048d1c64d5b3e7572a9be9280f27568e218887a30590b57d4931` |

[The offline preparer](../../benchmarks/prepare_macos_camera.py) checks
each original by size and SHA-256 before accessing scanlines. Its fixed
offsets apply only to these 32 [OpenEXR files](https://openexr.com/en/latest/OpenEXRFileLayout.html).
It removes 128 columns from each side with no resampling. For each
retained channel it rejects nonfinite values, clips linear light to
[0,1], applies the [BT.709 opto-electronic transfer](https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.709-6-201506-I%21%21PDF-E.pdf#page=5)
and rounds to the nearest 8-bit integer, ties upward. The encoder
then applies its CG709 matrix. The 4:2:2 conversion takes chroma from
the even horizontal positions. Clipping and quantization belong to input
preparation and are outside the measured interval.

[The controls](../../tests/test_macos_camera.py) independently verify
the transfer for all 65,536 half codes with integer inequalities.
They also cover crop boundaries, channel order, invalid inputs, packet
and timing report mutations and the 120-process plan. Preparation
publishes the new file only after validating the complete digest and
requires a local filesystem supporting hard links. Existing output is
refused.

## What is timed

[The file benchmark](../../benchmarks/macos_camera.mm) reads an exact
regular file into aligned memory and verifies its SHA-256 before creating
the encoder sessions. Each process runs one serial CPU reference and one
Metal encode in separate intervals. The CPU uses NEON color and wavelet
kernels. The required Metal frontend must report hardware dispatch.
Each session starts at frame zero and keeps the selected profile, sample
history and rate control for the entire take. Both sessions use default
metadata. Both retain all returned packets. The benchmark rechecks the
clip after encoding.

* Wall throughput includes the complete 32-picture call sequence, first
  workspace allocation, fill and drain where applicable and output
  retention. It excludes disk I/O, session setup, independent input and
  output SHA-256 calculations and comparisons. A group's FPS is 160
  divided by total wall seconds across five processes. Multiply by 8.2944
  for MP/s. The benchmark does no real-time pacing.
* Serial latency times each synchronous `Encode` call. The first call
  per process is cold for the session. Warm statistics use indices 4–31,
  140 samples. The encoder executes its own coefficient hashing inside
  the timed call in full mode.
* Overlap uses `EncodeSequence` with the one-frame lookahead. Wall time
  includes input pulls. A slot can pack frame N while the next GPU
  transform executes. Its callback excludes pulls and the initial fill.
  Report fill and last-slot drain separately. Warm slot durations use
  indices 4–30, 135 samples. They cannot establish single-frame latency.
  All percentiles use nearest rank. No outliers are discarded.
* Peak RSS covers the process including the clip and both packet lists.
  Metal reports a single-workspace peak and sampled device allocation.
  These numbers share physical memory. Each process samples the OS
  thermal state and Low Power Mode before, between and after its two
  timed intervals. Short changes between samples can be missed.
* The stage counters are those of the production frontend. Upload and
  device batch can overlap host work. Readback time includes assembling
  views with zero explicit readback copies. The host entropy interval
  includes parallel packing, quantization and some hashing. A zero
  standalone quantization counter does not imply free quantization.
  The dedicated hash counter covers separately timed work.

[The runner](../../benchmarks/measure_macos_camera.py) uses FilmScan 1
first, followed by Low, Medium, High, FilmScan 2 and FilmScan 3. For each
quality it rotates the four hash/schedule combinations over five rounds
and varies which encoder runs first. It launches only one child at a time.
Full and DiagnosticOff use separate processes. Every process must match
all 32 CPU/Metal packets byte for byte, the two 36-entry tables, every
rate state and the final state. Full requires equal 30-entry coefficient
fingerprints. Off requires the explicit diagnostic marker and nonzero
tombstones. The harness never counts tombstones as fingerprints.

The CLI pins also check across processes. Per frame the trace hashes five
little-endian unsigned 32-bit words (index, packet size, limiter, previous
packet size, overrate token), then binary SHA-256 values of input, packet
and tables. The table digest covers 36 quantizers then 36 scales as
little-endian 32-bit words. The coefficient pin hashes 32 concatenated
binary digests of the 30 little-endian 64-bit fingerprints. Both pins
come from a separate run of the existing CPU CLI.

## CLI and external decode check

On `8f87ebc7a047b185d6c86bbc0e34ae637b6a909e`, Apple M2 Pro, macOS
26.5.2 arm64, AppleClang 21.0.0.21000101, I first reproduced the clip
using an independent integer transfer table. Both complete files were
byte-identical. I split the clip at fixed frame boundaries and ran one
ordered CLI invocation per profile and input route. The CPU produced
BGRA packets and the reference Y, Cb, Cr p10 files. Both required Metal
CLI routes matched the CPU on all **192 packets** and 5,760 coefficient
fingerprints per path, every rate state, quantizer and scale. The GPU
auditor compared the three colors and 36 wavelet bands before packing.
The p10 route reported three plane uploads and no BGRA conversion per
picture. The timed experiment below measures only BGRA input.

As a compatibility check I used four-picture windows in a 30/1 AVI
wrapper. ffprobe checked geometry, CFHD tag, packet hashes, sizes and
timing within each window. FFmpeg 7.0 decoded identical active
`yuv422p10le` bytes with one and four requested threads. A separate
integer implementation checked the p10 source against the BGRA file.
The PSNR columns below give minima in dB over 32 pictures, peak 1023.
Aggregate PSNR pools squared errors over all active components per
picture. The **FilmScan 3** test requires more than 35 dB.

| Quality | Total packet bytes | Distinct tables | Aggregate | Y | Cb | Cr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| filmscan1 | 138,888,228 | 1 | 49.434529 | 48.303406 | 50.913228 | 51.005701 |
| low | 52,983,596 | 1 | 41.180922 | 38.768969 | 46.830037 | 47.333912 |
| medium | 82,973,712 | 1 | 43.285771 | 41.081868 | 47.675062 | 48.269241 |
| high | 116,685,484 | 1 | 47.318727 | 46.084184 | 48.927674 | 49.152089 |
| filmscan2 | 199,465,524 | 5 | 53.713649 | 53.436725 | 53.967406 | 54.036565 |
| filmscan3 | 221,311,632 | 7 | 54.684965 | 54.665760 | 54.653284 | 54.748749 |

FFmpeg is an interoperability peer. These comparisons provide no
independent decoder qualification, original SDK parity for the camera
take, application certification or standardized VC-5 result.

| Local reference artifact | SHA-256 |
| --- | --- |
| CPU CLI | `31415397546cd7e90a6e4644065ae50586fad801f72f4d755ec2ddcb6c1ffeaa` |
| Metal audit CLI | `de515ca61fc84c581c0b2cd237bcf26ea9e803a4f08083a7ef778fd7a8e40996` |
| FFmpeg 7.0 | `326895b16940f238d76e902fc71150f10c388c281985756f9850ff800a2f1499` |
| ffprobe 7.0 | `307e09bc01bd72bde5f441a1a6df68769da3b2b6e431accfbfc9cf3893ad00c4` |
| Component checker | `6c50a397824f9ab068c1ce60225ec070bcc70dfa6393791c21b6f6f49ea74778` |
| CLI and decode results | `c84af976e069589e4e3fcf15830e33cb60d6bb16a938600f7c456254601cfbda` |

## Reproduce the file benchmark

Use Bash in a clean checkout on an Apple Silicon Mac with CMake 3.25+,
Ninja, Python 3.9+, FFmpeg and ffprobe. Use local scratch storage with
room for the original plates, a new derived file, the build and test
outputs. Use a single session for all three blocks. Keep other GPU and
encoding jobs idle.

```bash
set -euo pipefail
export LC_ALL=C
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_OPENCL=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64
out=$(mktemp -d)
clang++ -std=c++17 -fobjc-arc -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror \
  -DHYPERCINE_METAL_AVAILABLE=1 -Iinclude benchmarks/macos_camera.mm \
  build/libhypercine_standalone.a build/libhypercine_cpu_isa.a \
  build/libhypercine_quality_state.a -framework Foundation -framework Metal \
  -o "$out/macos_camera"
HYPERCINE_CAMERA_PROBE="$out/macos_camera" python3 -BO tests/test_macos_camera.py
git rev-parse HEAD HEAD^{tree}
shasum -a 256 "$out/macos_camera" build/benchmark_codec
```

Set `HYPERCINE_CAMERA_EXR` as described above before preparing the clip.
Check the full clip digest from the first table.

```bash
python3 -B benchmarks/prepare_macos_camera.py \
  "$HYPERCINE_CAMERA_EXR" "$out/take.bgra"
shasum -a 256 "$out/take.bgra"
```

The runner validates each trial and writes one report only after the
complete series succeeds. Keep the two outputs private. The summary
includes the binary and raw report digests and can be regenerated
without camera media. Retain the source revision, tree and executable
hashes with the receipt.

```bash
python3 -B benchmarks/measure_macos_camera.py --run \
  "$out/macos_camera" "$out/take.bgra" > "$out/camera.json"
python3 -B benchmarks/measure_macos_camera.py --summarize \
  < "$out/camera.json" > "$out/summary.json"
shasum -a 256 "$out/camera.json" "$out/summary.json"
```

Each of the 24 groups must have five complete trials. The packet
identifier for each profile is SHA-256 of the concatenation of the 32
binary packet digests in order, including all warmup frames.

| Profile | Ordered packet digest |
| --- | --- |
| filmscan1 | `20d70e0cf900c5eddab470139cab2f5751d5ee09a228ce16bfefc2527ca7b7c8` |
| low | `0456e83a4e84bf84d11800857b21546d39abbdc506636a0d1f3e7126475da04d` |
| medium | `bc20bba218c072ce92842b6610be127e0a33ceba3376ee6711739f42dfded8dc` |
| high | `f4a5b0f8517cae44793a16ff3c93ddb9ee68c07a47e06f1b83ef897be44a0638` |
| filmscan2 | `a3321d6a044b6cdc08206666a3d82038f4b8850bf834f0a40c2d0a19529ee05d` |
| filmscan3 | `394baba59bd638d887e90f1c2afceb0deea0b70fb7cd83786d90120d09ea7499` |

## Camera measurement on Apple M2 Pro

I ran the 120 processes in the specified order on the same macOS 26.5.2
arm64 machine with 16 GiB and AppleClang 21.0.0.21000101 in Release.
AC power was present at both boundaries. All 360 samples reported
nominal thermal state and Low Power Mode off. macOS managed clocks and
scheduling. Frequency and package power were unavailable. The declared 30/1
playback rate sets no throughput target.

All **3,840 CPU and Metal packet pairs** matched, including the 1,920
DiagnosticOff pairs. Full hashing compared 57,600 coefficient
fingerprints per encoder. All 3,840 returned states, table digests
and complete packet hashes agreed with the 192-picture CLI reference
repeated across trials. All 120 processes completed with 32 commands,
32 waits, 32 color dispatches and 864 wavelet dispatches apiece.
Each serial run allocated 42 buffers. The two-slot schedule allocated
84 and overlapped 30 of the 32 uploads. Both paths reported zero
explicit readback copies. Peak single workspace was 126,489,600 bytes.

| Item | SHA-256 |
| --- | --- |
| Benchmark executable | `fee1252cdcfffe0ae9fa6500d6a7292102719d38a820cb12dede1c0aa370f6e8` |
| Raw 120-process report | `b9c789e212486b0938707452cacc71641ab5d5600e9a327283860ae1dc630155` |
| Summary | `14a147391336c0dddaa0a3161df699b2682bfb1dc16033ac0ce6bf89bdb0f3ca` |
| Strict clean Release JUnit | `08ff37fc3475e20defbd7565a57d27ea58c8d7f449dd81a4b05971eb059118ff` |
| Synthetic benchmark executable | `0049601ac86449876ece93d54bda84ab0eff446102dfcdd0fa306c000de949b5` |
| Synthetic control summary | `664bb219eeb254087c776f922a8ce0fc81f2d92aae140b6089642d7c399d67e7` |

The revision was `0345585335717b5d0776953b4dd93344c01a31e5`, tree `315c674e0b48585b90b58bf00a3c61f50e4c2b7f`.
A clean Release rerun passed 284/284 tests with no skips in 450.58 s.
The local wrapper's first temporary directory check stopped after the
build, before measurement. I resumed at the compile step and verified
the exact same executable and prepared file. The primary results are
from one complete timing series. An independent reader recomputed all
48 rates, 240 individual rates, 108 distributions and 240 stage means.
Python 3.9.6 and 3.12.16 regenerated the same summary with and without
optimization.

All seven manual tests passed with both interpreters in both modes.
Three additional 32-picture trials each passed with ASan and UBSan,
Metal API and shader validation, and separate macOS leak checks.
These used FilmScan 1 full serial, FilmScan 1 off overlap and FilmScan 3
full overlap. No leaks were reported. With artificial clocks, a separate
harness rejected 38,640 changes to report fields per interpreter.


### Throughput over complete sequences

The CPU column is always serial, paired with the named Metal schedule
in the same process. Ranges give the lowest and highest FPS of the
five runs. RSS and the sampled device maximum are in MiB.

| Profile | Hash | Metal | CPU FPS | CPU range | CPU MP/s | Metal FPS | Metal range | Metal MP/s | RSS | Device |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| filmscan1 | full | serial | 37.165 | 35.02–38.20 | 308.263 | 43.021 | 38.63–46.20 | 356.833 | 1684.078 | 121.281 |
| filmscan1 | full | overlap | 37.538 | 36.99–38.84 | 311.358 | 54.545 | 52.00–57.57 | 452.415 | 1812.328 | 242.188 |
| filmscan1 | off | serial | 52.129 | 50.91–52.87 | 432.378 | 66.582 | 65.73–67.66 | 552.261 | 1696.047 | 121.281 |
| filmscan1 | off | overlap | 51.888 | 50.98–52.63 | 430.380 | 90.153 | 88.20–93.62 | 747.767 | 1810.984 | 242.188 |
| low | full | serial | 50.102 | 49.66–50.70 | 415.570 | 60.557 | 59.31–62.10 | 502.285 | 1416.000 | 121.281 |
| low | full | overlap | 49.692 | 48.65–50.46 | 412.163 | 80.838 | 79.01–82.51 | 670.502 | 1539.516 | 242.188 |
| low | off | serial | 77.766 | 76.29–79.09 | 645.026 | 114.415 | 106.98–122.29 | 949.000 | 1423.109 | 121.281 |
| low | off | overlap | 78.738 | 77.00–79.51 | 653.088 | 190.631 | 179.72–197.34 | 1581.167 | 1540.781 | 242.188 |
| medium | full | serial | 43.627 | 40.72–46.28 | 361.863 | 51.135 | 45.82–54.15 | 424.136 | 1537.938 | 121.281 |
| medium | full | overlap | 44.184 | 43.56–45.33 | 366.477 | 67.563 | 65.71–71.18 | 560.398 | 1654.766 | 242.188 |
| medium | off | serial | 63.641 | 62.28–65.23 | 527.862 | 88.718 | 85.64–92.47 | 735.867 | 1558.203 | 121.281 |
| medium | off | overlap | 56.025 | 38.86–65.64 | 464.697 | 107.240 | 59.74–142.79 | 889.489 | 1695.391 | 242.188 |
| high | full | serial | 37.895 | 36.87–38.63 | 314.316 | 42.152 | 32.49–46.78 | 349.625 | 1582.547 | 121.281 |
| high | full | overlap | 37.755 | 36.92–38.86 | 313.154 | 53.767 | 51.67–56.30 | 445.966 | 1698.906 | 242.188 |
| high | off | serial | 53.136 | 51.50–53.95 | 440.732 | 66.534 | 63.92–69.34 | 551.857 | 1592.891 | 121.281 |
| high | off | overlap | 52.976 | 50.76–55.03 | 439.400 | 94.973 | 92.18–97.84 | 787.744 | 1725.859 | 242.188 |
| filmscan2 | full | serial | 40.475 | 40.12–40.80 | 335.712 | 49.498 | 48.60–50.45 | 410.559 | 1752.688 | 121.281 |
| filmscan2 | full | overlap | 40.233 | 39.25–41.88 | 333.708 | 59.857 | 53.60–62.86 | 496.477 | 1876.109 | 242.188 |
| filmscan2 | off | serial | 56.097 | 54.85–57.38 | 465.288 | 74.079 | 72.34–78.03 | 614.443 | 1761.406 | 121.281 |
| filmscan2 | off | overlap | 56.595 | 55.31–59.41 | 469.421 | 106.652 | 103.48–110.59 | 884.618 | 1879.203 | 242.188 |
| filmscan3 | full | serial | 40.164 | 38.46–41.07 | 333.133 | 45.532 | 40.22–49.63 | 377.664 | 1772.031 | 121.281 |
| filmscan3 | full | overlap | 39.711 | 38.82–40.47 | 329.382 | 54.672 | 40.64–62.07 | 453.468 | 1893.922 | 242.188 |
| filmscan3 | off | serial | 56.674 | 55.01–58.58 | 470.078 | 75.707 | 71.73–77.56 | 627.943 | 1779.766 | 121.281 |
| filmscan3 | off | overlap | 56.761 | 54.65–57.74 | 470.801 | 107.408 | 101.05–112.54 | 890.886 | 1903.141 | 242.188 |

### Warm serial latency and overlap slots

All values in ms. CPU measurements come from the serial groups.
Cold is the mean of the five first calls. Fill and drain are each
five-call means. For the overlap rows the five middle statistics refer
to warm slots. Only the serial rows measure single-picture latency.

| Profile | Hash | API | Cold or fill | Min | Mean | p50 | p95 | Max | Drain |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| filmscan1 | full | CPU | 32.950 | 23.936 | 26.638 | 26.583 | 30.246 | 33.771 | — |
| filmscan1 | full | Metal | 42.643 | 18.466 | 22.672 | 22.613 | 27.219 | 33.864 | — |
| filmscan1 | full | Slots | 19.297 | 15.290 | 17.357 | 17.068 | 20.724 | 22.776 | 17.765 |
| filmscan1 | off | CPU | 24.722 | 17.124 | 18.946 | 18.826 | 21.034 | 22.652 | — |
| filmscan1 | off | Metal | 30.065 | 11.701 | 14.492 | 14.301 | 17.504 | 18.248 | — |
| filmscan1 | off | Slots | 18.639 | 8.834 | 10.164 | 10.179 | 11.623 | 12.874 | 9.779 |
| low | full | CPU | 25.919 | 18.358 | 19.697 | 19.534 | 20.874 | 23.059 | — |
| low | full | Metal | 32.318 | 13.205 | 15.942 | 15.882 | 18.396 | 19.287 | — |
| low | full | Slots | 21.062 | 10.286 | 11.388 | 11.231 | 12.554 | 15.480 | 10.990 |
| low | off | CPU | 18.586 | 11.632 | 12.585 | 12.461 | 13.635 | 14.876 | — |
| low | off | Metal | 24.712 | 6.267 | 8.090 | 7.590 | 11.007 | 13.020 | — |
| low | off | Slots | 20.584 | 3.633 | 4.209 | 4.238 | 4.697 | 5.173 | 3.921 |
| medium | full | CPU | 28.762 | 20.135 | 22.646 | 22.467 | 25.599 | 36.868 | — |
| medium | full | Metal | 34.457 | 15.326 | 19.024 | 18.662 | 22.669 | 26.300 | — |
| medium | full | Slots | 20.103 | 12.079 | 13.861 | 13.645 | 15.962 | 19.344 | 13.286 |
| medium | off | CPU | 20.354 | 13.702 | 15.429 | 15.492 | 17.147 | 20.577 | — |
| medium | off | Metal | 27.287 | 8.237 | 10.723 | 10.495 | 13.121 | 14.829 | — |
| medium | off | Slots | 21.079 | 5.529 | 8.605 | 6.372 | 20.824 | 76.565 | 6.103 |
| high | full | CPU | 30.516 | 23.481 | 26.151 | 26.061 | 29.435 | 32.315 | — |
| high | full | Metal | 34.740 | 18.648 | 23.563 | 21.561 | 25.738 | 141.809 | — |
| high | full | Slots | 15.335 | 15.391 | 17.689 | 17.518 | 20.095 | 23.030 | 19.723 |
| high | off | CPU | 24.108 | 16.928 | 18.456 | 18.381 | 19.894 | 21.162 | — |
| high | off | Metal | 25.937 | 11.735 | 14.617 | 14.340 | 17.189 | 18.293 | — |
| high | off | Slots | 16.637 | 8.881 | 9.718 | 9.495 | 11.150 | 11.511 | 9.097 |
| filmscan2 | full | CPU | 28.623 | 22.459 | 24.555 | 24.603 | 26.609 | 29.445 | — |
| filmscan2 | full | Metal | 30.875 | 16.933 | 19.891 | 19.875 | 22.998 | 25.785 | — |
| filmscan2 | full | Slots | 14.462 | 13.799 | 16.023 | 15.633 | 19.610 | 23.009 | 15.554 |
| filmscan2 | off | CPU | 21.196 | 15.636 | 17.707 | 17.536 | 19.774 | 23.190 | — |
| filmscan2 | off | Metal | 24.311 | 10.181 | 13.088 | 13.146 | 15.395 | 17.639 | — |
| filmscan2 | off | Slots | 15.378 | 7.330 | 8.617 | 8.472 | 10.275 | 12.291 | 7.647 |
| filmscan3 | full | CPU | 29.624 | 22.122 | 24.731 | 24.250 | 28.720 | 33.323 | — |
| filmscan3 | full | Metal | 50.728 | 17.166 | 20.786 | 20.315 | 24.738 | 29.274 | — |
| filmscan3 | full | Slots | 16.946 | 13.929 | 17.801 | 15.820 | 20.904 | 110.858 | 15.237 |
| filmscan3 | off | CPU | 22.954 | 15.047 | 17.399 | 17.178 | 19.192 | 29.970 | — |
| filmscan3 | off | Metal | 27.805 | 10.079 | 12.726 | 12.709 | 14.892 | 17.502 | — |
| filmscan3 | off | Slots | 16.803 | 6.983 | 8.519 | 8.507 | 9.911 | 11.081 | 7.206 |

### Metal counters per picture

Each column gives mean ms per picture over all 160 positions including
startup. The counters overlap, so adding them would double count work.
Views are the readback interval. The entropy interval includes pack
workers and their parallel quantization and hashing work.

| Profile | Hash | Metal | Alloc | Upload | Submit | Wait | Views | GPU batch | Quant | Hash time | Entropy | Framing |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| filmscan1 | full | serial | 0.357 | 0.906 | 0.066 | 3.911 | 0.004 | 3.156 | 0.000 | 0.715 | 17.013 | 0.242 |
| filmscan1 | full | overlap | 0.534 | 1.336 | 0.050 | 0.301 | 0.004 | 3.077 | 0.000 | 0.704 | 16.423 | 0.232 |
| filmscan1 | off | serial | 0.257 | 0.893 | 0.058 | 3.656 | 0.004 | 2.883 | 0.000 | 0.000 | 9.916 | 0.222 |
| filmscan1 | off | overlap | 0.550 | 1.344 | 0.051 | 0.270 | 0.004 | 2.972 | 0.000 | 0.000 | 9.892 | 0.239 |
| low | full | serial | 0.262 | 1.034 | 0.057 | 3.740 | 0.004 | 2.982 | 0.000 | 0.704 | 10.518 | 0.182 |
| low | full | overlap | 0.511 | 1.695 | 0.048 | 0.365 | 0.004 | 2.801 | 0.000 | 0.709 | 10.458 | 0.194 |
| low | off | serial | 0.256 | 1.112 | 0.056 | 3.027 | 0.004 | 2.247 | 0.000 | 0.000 | 4.091 | 0.182 |
| low | off | overlap | 0.505 | 1.715 | 0.049 | 0.426 | 0.004 | 2.761 | 0.000 | 0.000 | 3.988 | 0.184 |
| medium | full | serial | 0.255 | 1.000 | 0.058 | 3.855 | 0.004 | 3.095 | 0.000 | 0.706 | 13.517 | 0.148 |
| medium | full | overlap | 0.511 | 1.511 | 0.050 | 0.329 | 0.004 | 3.022 | 0.000 | 0.710 | 12.958 | 0.151 |
| medium | off | serial | 0.250 | 0.944 | 0.057 | 3.264 | 0.004 | 2.524 | 0.000 | 0.000 | 6.598 | 0.142 |
| medium | off | overlap | 0.507 | 2.214 | 0.049 | 0.361 | 0.004 | 3.133 | 0.000 | 0.000 | 8.154 | 0.164 |
| high | full | serial | 0.248 | 0.740 | 0.060 | 3.849 | 0.004 | 3.101 | 0.000 | 0.718 | 17.903 | 0.188 |
| high | full | overlap | 0.495 | 1.128 | 0.048 | 0.200 | 0.004 | 3.105 | 0.000 | 0.710 | 16.900 | 0.175 |
| high | off | serial | 0.246 | 0.755 | 0.055 | 3.695 | 0.004 | 3.055 | 0.000 | 0.000 | 10.077 | 0.185 |
| high | off | overlap | 0.494 | 1.281 | 0.049 | 0.234 | 0.004 | 3.143 | 0.000 | 0.000 | 9.498 | 0.179 |
| filmscan2 | full | serial | 0.245 | 0.713 | 0.058 | 3.693 | 0.004 | 3.043 | 0.000 | 0.709 | 14.513 | 0.255 |
| filmscan2 | full | overlap | 0.485 | 1.095 | 0.051 | 0.175 | 0.005 | 3.089 | 0.000 | 0.705 | 14.967 | 0.254 |
| filmscan2 | off | serial | 0.241 | 0.713 | 0.057 | 3.438 | 0.004 | 2.766 | 0.000 | 0.000 | 8.776 | 0.256 |
| filmscan2 | off | overlap | 0.496 | 1.169 | 0.051 | 0.203 | 0.004 | 3.468 | 0.000 | 0.000 | 8.301 | 0.260 |
| filmscan3 | full | serial | 0.317 | 0.865 | 0.059 | 3.942 | 0.004 | 3.137 | 0.000 | 0.747 | 15.660 | 0.352 |
| filmscan3 | full | overlap | 0.508 | 1.260 | 0.053 | 0.234 | 0.005 | 3.103 | 0.000 | 0.728 | 16.328 | 0.354 |
| filmscan3 | off | serial | 0.253 | 0.812 | 0.058 | 3.424 | 0.004 | 2.715 | 0.000 | 0.000 | 8.312 | 0.332 |
| filmscan3 | off | overlap | 0.506 | 1.371 | 0.051 | 0.231 | 0.004 | 3.384 | 0.000 | 0.000 | 8.107 | 0.328 |

### Slow calls in the camera series

The original five repeats include all observations. I singled out
groups containing a warm time greater than twice its own lane's p95.
Twelve warm times met this descriptive condition, clustered in four
processes. It is a follow-up rule and has no role in accepting packets.
The cold FilmScan 3 full serial group also had a call of 116.671 ms.
It is included separately in the follow-up.

I repeated these four groups twelve times each, rotating the order
and measuring CPU first in six processes per group. These **1,536
additional packet pairs** passed the same checks. All 144 power samples
were nominal with Low Power Mode off. The table covers only the extra
runs. Its warm counts are 336 for each serial lane and 324 for Metal
slots. Throughput includes the entire sequence. Maximum times in the
last three columns are in ms.

| Profile | Hash | Metal | CPU FPS | Metal FPS | CPU warm max | Metal warm max | Metal cold or fill max |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| filmscan3 | full | serial | 39.672 | 45.825 | 175.380 | 126.195 | 40.862 |
| high | full | serial | 38.843 | 43.368 | 31.513 | 111.615 | 42.839 |
| medium | off | overlap | 66.780 | 135.840 | 19.515 | 8.810 | 21.306 |
| filmscan3 | full | overlap | 40.673 | 59.321 | 30.077 | 22.746 | 22.065 |

The extreme warm slots of the two overlapped groups did not recur in
this sample. High serial again had a long Metal call. FilmScan 3
serial now had long warm calls on both paths. The original measurements
remain the headline results. Extra raw report SHA-256
`c32aefc69a11ab796239ef5fecb1ffe5dbaf214fb4fd6935d4858aae501736a0`.

### Separate per-call diagnostics

A private copy of the benchmark repeated the same 48-process order.
It recorded the CPU transform interval, deltas of the Metal timing
counters, host pack intervals and process `getrusage` changes at call
or slot boundaries. I used the same libraries and passed the same
packet checks for all 1,536 pairs. All 144 power samples were nominal
with Low Power Mode off. The extra instrumentation affects timings.
These runs contribute no observations to the throughput tables.

Three warm positions exceeded twice their lane's p95 in this run.
The CPU calls were serial references paired with the overlap schedule.
Frame indices start at zero. Times are in ms. The pack column uses the
host entropy interval described above.

| FilmScan 3 full | Process | Frame | Wall | CPU transform | GPU batch | Metal wait | Pack | Involuntary context switches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Metal serial | 11 | 31 | 90.022 | — | 1.929 | 2.528 | 85.484 | 482 |
| CPU | 42 | 12 | 95.791 | 11.340 | — | — | 82.915 | 1,233 |
| CPU | 42 | 13 | 133.130 | 78.180 | — | — | 51.707 | 1,009 |

In the Metal group the warm medians for GPU batch, wait and pack were
2.888, 3.467 and 15.362 ms, with 122.5 involuntary context switches.
In the CPU group the transform and pack medians were 8.638 and
15.295 ms, with 259 switches. No major page faults occurred in these
three observations. This locates the extra time in host intervals in
this diagnostic sample. The process counters cannot establish a cause
or explain a different run. The two timing series above still include
their full tails.

| Private diagnostic artifact | SHA-256 |
| --- | --- |
| Instrumented source | `47139ec0f7396368d0e53c3053bf7b8ea30ec71808d15135659e4f981f6cc759` |
| Executable | `be7a4b4693024acc52eb1d5fc9b848079fbe40e76e8dada29be061acc124a9d2` |
| Per-call receipt | `768b49240847bd0821632e66bc7fe9dfc62c1d43419e73258c4892348de015a5` |

### Separate synthetic controls

I ran the unchanged `benchmark_codec` once per profile, hash and
schedule using `--4k-only`. I passed the profile with `--quality`, full or
off with `--coefficient-hash` and added `--pipeline` for overlap.
The 24 processes verified 2,688 CPU/Metal pairs on the four Phase 3A
scenarios (32 flat, 32 gradient, 32 noise and 16 mixed frames).
Packet identities also matched across all four modes per profile.

The table reports full-hash serial Metal on these generated inputs,
excluding four warmup frames per scenario. FPS here is 1,000 divided
by mean call time. These 96 measurements per row have a different
denominator from the camera trial. RSS covers the complete process.

| Synthetic profile | FPS | MP/s | Min ms | Mean ms | p95 ms | Max ms | RSS bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| filmscan1 | 46.418 | 385.006 | 16.249 | 21.544 | 25.983 | 29.550 | 406,994,944 |
| low | 45.259 | 375.398 | 15.057 | 22.095 | 26.308 | 29.413 | 397,869,056 |
| medium | 45.645 | 378.601 | 15.486 | 21.908 | 26.531 | 26.777 | 418,889,728 |
| high | 46.283 | 383.888 | 16.323 | 21.606 | 26.243 | 26.707 | 416,825,344 |
| filmscan2 | 46.476 | 385.494 | 16.042 | 21.516 | 26.284 | 28.411 | 549,306,368 |
| filmscan3 | 46.744 | 387.712 | 16.614 | 21.393 | 26.200 | 26.654 | 478,953,472 |

The recorded [Windows reference](../../benchmarks/results/reference_windows_msvc.json)
has 25 UHD frames, 21.8373 FPS, 181.127 MP/s, 44.7897 ms mean latency
(42.0681 to 49.1660 ms) and 240,435,200 peak bytes. Its workload, runtime
and accounting differ. It provides context only. No platform speed
ratio or real-time guarantee follows from these runs.
