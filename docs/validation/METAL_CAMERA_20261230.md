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
This repository contains no footage. The project code license applies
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
