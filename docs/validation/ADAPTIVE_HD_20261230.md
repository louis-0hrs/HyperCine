<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Adaptive CFHD generations on four consecutive HD pictures

[Issue #383](https://github.com/louis-0hrs/HyperCine/issues/383) asks
whether decoding and re-encoding changes a picture after the first pass.
This experiment tests a four-picture order with real adaptive state.
It extends the [small CPU controls](ISSUE383_CPU_HOST_GENERATIONS_20261229.md)
and [Apple experiments](https://github.com/louis-0hrs/HyperCine/pull/838).
It measures the legacy 4:2:2 CFHD path on one Mac. The production
capability table, presets, decoder profile and release gates are unchanged.

## Before the first encode

**Tears of Steel**, Blender Foundation / Blender Institute, 2012.
Use the [original camera plates](https://mango.blender.org/production/4-tb-original-4k-footage-available-as-cc-by/)
under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
See the [credits and usage conditions](https://mango.blender.org/about/).
The actors retain their portrait and privacy rights. This is a technical
test, with no advertising or endorsement. The footage retains its own
license. No images, packets or SDK binaries are distributed here.

Obtain the four consecutive files `02_3a_00640.exr` through
`02_3a_00643.exr` from the [Xiph archive](https://media.xiph.org/tearsofsteel/tearsofsteel-footage-exr/02_3a/linear/).
The [driver](../../tools/measure_macos_adaptive.py) pins each 53,119,147-byte
linear Rec.709 plate by SHA-256. It checks the fixed scanlines in these
files and reads only the central 1920×1080 at original sample spacing.
The crop begins at (1088, 540) of 4096×2160. It rejects nonfinite color
values in the crop, clips to [0,1], applies the
[BT.709 transfer](https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.709-6-201506-I%21%21PDF-E.pdf#page=5)
and rounds to 8 bits, ties up, using integer comparisons. The intermediate
is bottom-up BGRA with opaque alpha, 7,680 bytes per row.

The encoder's CG709 preparation uses even horizontal chroma positions.
The result, `x[0]`, is four ordered top-down planar Y, Cb, Cr images.
Each word holds one unsigned 10-bit code in little-endian 16-bit storage.
There are 1,920 luma and 960 samples per chroma plane per line, with
3,840 / 1,920 / 1,920 bytes of pitch. No padding enters the comparison.
The 30/1 clock is an encoder setting. The sensor rate is unknown.

| Four-picture input | Bytes | SHA-256 |
| --- | ---: | --- |
| BGRA crop | 33,177,600 | `2806a5150b3d9c9595257c078ef67dba03552e7c1f9dc79b5585f593e84d5dcd` |
| Prepared native order | 33,177,600 | `41ab06028744c9c215a4c415f946235bdc8b2d376d329fe9805f011695ce5c1f` |

No RGB conversion, dithering, resampling, display transform or external
decoding occurs inside the loop. There is no alpha plane. Clipping and
rounding in preparation are outside the measured loss.

## Feedback and repeatability

For each of Low, Medium, High and FilmScan 1–3, run all 50 generations.
Each begins with a fresh encoder and the **complete previous decoded
order**. The first call uses the initial state (frame 0, limiter 4, zero
prior bytes and zero overrate). Preserve the previous packet length and
the real rate adjustments across positions 0 through 3. Recreating the
encoder after a single picture would test a different experiment.

The [probe](../../tests/macos_adaptive.cpp) encodes progressive GOP 1
with full coefficient hashing. Its CPU wavelet is explicitly scalar.
The host quantizer can use NEON. Packing uses the existing adaptive
worker policy including up to eight dense jobs at a time. In the Apple
run, encode each input synchronously first on that CPU path, then with
the required native Metal frontend, then with the GPU-only OpenCL
frontend. Device resources persist across orders. All three use the
same host writer. No background sequence lookahead or CPU fallback in
the two device paths.

Every Apple packet must match the CPU packet **byte for byte**, including
the default GUID, date, time, timecode, frame number and fill. No bytes
are normalized. The probe also compares both state transitions, all
36 quantizers and scales, and 30 band hashes. The driver checks the
packet headers, channel spans, three wavelet levels, prescale word
`0x2000`, band table entries and frame-specific metadata. It independently
predicts each rate adjustment from the prior state and sample size.

One persistent CpuHost decoder with one slot and one host worker decodes
the immutable packet twice at Full resolution, VideoSystems range,
BT.709 matrix, top-down HostYUV422P10. A newly started process decodes
it again. Release each ticket after copying the active samples. Require
all three decoded arrays to match exactly **before** accepting feedback.
The next input comes from the persistent decoder. A repeat discrepancy
invalidates the measurement. Neither a majority vote nor a successful
parse can substitute for a matching picture.

Keep all 51 complete orders for exact cycle detection. Report a first
repeat only if subsequent measured orders agree with the implied period.
Also record each equal image at the same position as
`[position, earlier generation, later generation]`. Earlier pictures
can affect a later picture's rate state. A match at one position alone
cannot establish a cycle for the whole order.

## Outputs and limits

The two JSON traces retain per-call packet length and SHA-256, native
input and output SHA-256, rates before, during and after each encode,
tables, 30 coefficient hashes, timing and memory readings, and errors
per plane. The rate arrays are in the order frame index, limiter, prior
sample bytes, overrate. After encoding, the index advances and the byte
count describes the new packet. `ns` holds CPU encode, first decode,
Metal encode and OpenCL encode times. CPU-only runs use zero for the last
two fields. These are elapsed times around the individual synchronous
calls, including the decoder's host copy and ticket release. Total trial
time also includes subprocess startup, two more decodes per frame,
transport, hashing, comparisons and history. Peak RSS is in bytes on
macOS. Device counter peaks represent tracked buffers only.

The CSV pools the four positions per component at generations 1, 2, 5,
10, 25 and 50. For each of `source`, `first` and `previous` the reference
is respectively `x[0]`, `x[1]` and `x[n-1]`. The error is current minus
reference. Sum the changed counts, signed errors and squared errors
over the active samples. Take the largest absolute error. Bias and MSE
divide the respective sums by the total component count. PSNR uses
`10 log10(1023² / MSE)`, with `inf` at zero MSE. The endpoint columns
count changed samples reaching 0 or 1023. They do not identify
pre-clamp values. Packet bytes and limiter/overrate sequences describe
the same four pictures on each of the three rows.

The existing FilmScan 3 source PSNR requirement is strictly above
35 dB for each component of each picture. No other tolerance is fitted.
The exact-stability hypothesis for each profile requires equality to
generation 1 at **every** later step. The comparison binds these
particular traces to the [earlier CPU pilot](https://github.com/louis-0hrs/HyperCine/issues/383#issuecomment-8215728727).
For each profile it hashes the 200 CPU rows as compact sorted-key ASCII
JSON with one LF per row, excluding only `ns`, `rss` and `capacity`.
The two raw runs can still be inspected separately on a mismatch. The
pins describe this experiment only. They are outside CTest.

## Reproduce on Apple Silicon

Use a fresh checkout, stock AppleClang with the macOS SDK, CMake, Ninja,
Python 3.9 or later and the normal external smoke tools. Set
`HYPERCINE_CAMERA_DIR` to the input directory privately. Use one job
at a time for the measurements. Each trial retains roughly 1.7 GB of
history and uses a 900-second child deadline. The build is SDK-free
with respect to GoPro.

```sh
set -eu
out=$(mktemp -d)
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_OPENCL=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64
clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror \
  -DHYPERCINE_METAL_AVAILABLE=1 -DHYPERCINE_OPENCL_AVAILABLE=1 \
  -Iinclude tests/macos_adaptive.cpp \
  build/libhypercine_decoder.a build/libhypercine_standalone.a \
  build/libhypercine_decode_core.a build/libhypercine_cpu_isa.a \
  build/libhypercine_quality_state.a -framework Metal -framework Foundation \
  -o "$out/macos_adaptive"
shasum -a 256 "$out/macos_adaptive"
export HYPERCINE_ADAPTIVE_PROBE="$out/macos_adaptive"
for opt in -B -BO; do
  python3 "$opt" tests/test_macos_adaptive.py
done
python3 -B tools/measure_macos_adaptive.py cpu "$HYPERCINE_ADAPTIVE_PROBE" \
  "$HYPERCINE_CAMERA_DIR" > "$out/cpu.json"
python3 -B tools/measure_macos_adaptive.py apple "$HYPERCINE_ADAPTIVE_PROBE" \
  "$HYPERCINE_CAMERA_DIR" > "$out/apple.json"
python3 -BO tools/measure_macos_adaptive.py compare "$out/cpu.json" \
  "$out/apple.json" > "$out/checkpoints.csv"
shasum -a 256 "$out/cpu.json" "$out/apple.json" "$out/checkpoints.csv"
```

[The tests](../../tests/test_macos_adaptive.py) include a wrong fresh
decode, altered packet fields and tables, rate transitions, missing or
changed inputs, impossible error totals, an individual-position repeat
without an order cycle and two reports with matching changes. Supply
the executable for full coverage. The GPU run needs both physical device
paths. No missing device or skipped optional test counts as a pass.

This bounded result cannot establish stability on other inputs, a
fixed-quantizer experiment, SDK equivalence, application compatibility,
standards conformance or general decoder qualification.
