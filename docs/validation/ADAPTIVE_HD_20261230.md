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

[Results](#results-at-the-measurement-revision) and
[component checkpoints](adaptive_hd_20261230.csv) show changes in all
six profiles after generation 1 and no complete repeat through 50.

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
cmp "$out/checkpoints.csv" docs/validation/adaptive_hd_20261230.csv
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

## Results at the measurement revision

**All six orders changed again at generation 2.** No profile repeated
a complete order, reached a fixed point or entered a whole-order cycle
in the observed window through generation 50. The four positions share
one adaptive encoder. Counting just the first picture would give a
different answer for High.

The [checkpoint CSV](adaptive_hd_20261230.csv) has 108 data rows.
It reports error relative to source, first decode and previous decode
separately. Each entry pools all four positions for one component.
The table below instead gives the **lowest individual component PSNR**
in dB among the indicated comparisons. The location column uses
generation, zero-based position and component.

| Profile | 1 vs 0 | 2 vs 1 | 2–50 vs 1 | 1–50 vs 0 (location) | 50 vs 49 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Low | 38.684866 | 70.385495 | 66.150020 | 38.683248 (13/3/Y) | 81.592284 |
| Medium | 39.277905 | 70.376887 | 66.369368 | 39.275891 (32/3/Y) | 81.307307 |
| High | 42.911529 | 68.026788 | 64.407085 | 42.885870 (47/1/Y) | 81.448576 |
| FilmScan 1 | 48.390120 | 61.951554 | 49.303365 | 45.460132 (50/3/Y) | 81.817480 |
| FilmScan 2 | 53.847010 | 65.840843 | 53.435468 | 50.512738 (50/3/Y) | 77.274157 |
| FilmScan 3 | 55.769930 | 65.208713 | 52.434158 | 50.502994 (50/3/Y) | 76.158209 |

Each order has 16,588,800 active values. The last two columns capture
change since the immediately preceding generation. The bias column
pools all components in code units. A small final step can coexist
with a large cumulative change.

| Profile | Changed 2 vs 1 | Changed 50 vs 1 | Max 50 vs 1 | Bias 50 vs 1 | Changed 50 vs 49 | Max 50 vs 49 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Low | 1,488,054 | 2,984,458 | 7 | -0.048246648 | 110,499 | 2 |
| Medium | 1,484,931 | 2,961,101 | 7 | -0.046647979 | 111,779 | 2 |
| High | 1,716,890 | 3,371,555 | 15 | -0.045625241 | 108,642 | 2 |
| FilmScan 1 | 7,241,736 | 11,780,964 | 92 | -0.093186427 | 100,573 | 5 |
| FilmScan 2 | 4,039,614 | 10,772,833 | 54 | -0.105486413 | 202,784 | 4 |
| FilmScan 3 | 4,286,327 | 11,300,904 | 38 | -0.106739969 | 249,952 | 4 |

No changed code reached 0 or 1023 in any of the three comparisons.
The source measurement begins after the crop and color conversion.
All 600 FilmScan 3 source comparisons exceeded 35 dB. The result
rejects exact stability despite passing that separate quality check.

### A repeated picture in High

At position 0, outputs 41–50 matched outputs 29–38, respectively.
The other positions had no repeats. The first pair used different
inputs and produced **different packets of the same size** (914,220
bytes). Their Full output SHA-256 was
`0f74e438c9fcab400e82a21158ff5ea32667270334a8b6a5661de9ac6c42a25c`.
The next nine packets at that position repeated exactly. All other
profiles had 200 distinct packets and 200 distinct Full output hashes.

To isolate the difference, repeat the 200 High calls and retain the
unchanged packets sent to `repeat` on zero-based calls 112 and 160.
Their SHA-256 values in order are
`2b77a8ba4ea9ad6a4d9e019c80ddf167671eb3237188e16cc0950148a0c8438e`
and `674ed737ac17165a389635d986302d01f94ce938e389c134fd24586486220475`.
Only three bytes differ, each in a different big-endian lowpass word.
All three are in band index 10 (Cr, 120×135, payload offset 662,048).
The largest word difference is two.

In a separate check, decode both complete packets at Eighth, Quarter,
Half and Full, first together and then in separate processes. The
native decoder and independent inverse agreed at every resolution.
Quarter, Half and Full each gave identical pictures across the pair.
At Eighth, exactly one active Cr value changed, from 523 to 524 at
zero-based (62, 35). The first differing byte at packet offset 670,573
belongs to that word. With the [lowpass bias](../../src/core/decode_cpu.h)
of four, the [Eighth output](../../src/cpu/decode_cpu.cpp) uses
`(8379 + 4) >> 4` and `(8381 + 4) >> 4`. Equal Full outputs therefore
cannot stand in for reduced-resolution checks. This side experiment
never fed back a reduced picture.

### Actual adaptive state

Each cell lists values for positions 0 to 3. Only High changed its
overrate sequence across generations. Its actual quantizer selection
remained the same. Prior bytes reset to zero at position 0. Positions
1–3 used the preceding packet length from the same generation.

| Profile | Generations | Limiter | Overrate | Quantizer IDs |
| --- | ---: | --- | --- | --- |
| Low | 1–50 | 0/0/0/0 | 0/0/0/0 | 1/1/1/1 |
| Medium | 1–50 | 0/0/0/0 | 0/2/1/1 | 2/3/3/3 |
| High | 1–6 | 0/0/0/0 | 0/2/3/4 | 4/5/5/5 |
| High | 7–50 | 0/0/0/0 | 0/2/2/3 | 4/5/5/5 |
| FilmScan 1 | 1–50 | 0/0/0/0 | 0/0/0/0 | 6/6/6/6 |
| FilmScan 2 | 1–50 | 8/11/13/15 | 0/0/0/0 | 7/8/9/10 |
| FilmScan 3 | 1–50 | 4/5/6/7 | 0/0/0/0 | 11/12/13/14 |

The 36 quantizers are stored in channel order Y, Cr, Cb. Both chroma
channels used the same twelve entries. These local IDs enumerate
the actual tables from the trace. Each channel used scales
`4 2 2 1 16 8 8 4 64 32 32 16` throughout.

| ID | Y | Cr and Cb each |
| ---: | --- | --- |
| 1 | `1 128 128 192 1 16 16 12 1 64 64 48` | `1 128 128 192 1 16 16 12 1 64 64 48` |
| 2 | `1 64 64 96 1 12 12 8 1 48 48 32` | `1 64 64 128 1 12 12 8 1 48 48 32` |
| 3 | `1 96 96 144 1 14 14 10 1 56 56 40` | `1 96 96 160 1 14 14 10 1 56 56 40` |
| 4 | `1 32 32 48 1 8 8 6 1 32 32 24` | `1 32 32 64 1 12 12 8 1 48 48 32` |
| 5 | `1 48 48 72 1 10 10 7 1 40 40 28` | `1 48 48 96 1 12 12 8 1 48 48 32` |
| 6 | `1 24 24 36 1 6 6 3 1 24 24 12` | `1 24 24 48 1 6 6 3 1 24 24 12` |
| 7 | `1 8 8 12 1 4 4 2 1 16 16 8` | `1 8 8 16 1 4 4 2 1 16 16 8` |
| 8 | `1 9 9 14 1 4 4 2 1 16 16 8` | `1 9 9 19 1 4 4 2 1 16 16 8` |
| 9 | `1 10 10 15 1 4 4 2 1 16 16 8` | `1 10 10 21 1 4 4 2 1 16 16 8` |
| 10 | `1 11 11 17 1 4 4 2 1 16 16 8` | `1 11 11 23 1 4 4 2 1 16 16 8` |
| 11 | `1 6 6 9 1 4 4 2 1 16 16 8` | `1 6 6 12 1 4 4 2 1 16 16 8` |
| 12 | `1 6 6 9 1 4 4 2 1 16 16 8` | `1 6 6 13 1 4 4 2 1 16 16 8` |
| 13 | `1 7 7 10 1 4 4 2 1 16 16 8` | `1 7 7 14 1 4 4 2 1 16 16 8` |
| 14 | `1 7 7 11 1 4 4 2 1 16 16 8` | `1 7 7 15 1 4 4 2 1 16 16 8` |

Sizes are full packet bytes. The first two columns sum the four pictures
in one generation. Minimum and maximum are individual packets.

| Profile | Generation 1 | Generation 50 | All 200 | Minimum | Maximum |
| --- | ---: | ---: | ---: | ---: | ---: |
| Low | 1,680,508 | 1,680,508 | 84,025,400 | 413,260 | 424,160 |
| Medium | 2,146,052 | 2,146,040 | 107,302,044 | 495,020 | 651,124 |
| High | 3,179,352 | 3,174,208 | 158,724,664 | 749,844 | 915,116 |
| FilmScan 1 | 4,392,552 | 3,976,716 | 200,891,104 | 984,940 | 1,104,004 |
| FilmScan 2 | 6,793,628 | 6,605,388 | 332,077,544 | 1,536,528 | 1,852,176 |
| FilmScan 3 | 7,712,660 | 7,394,248 | 373,322,432 | 1,777,788 | 1,985,700 |

### Execution and timing

Measured on Apple M2 Pro, 16 GiB, macOS 26.5.2 arm64,
AppleClang 21.0.0.21000101, CMake 3.31.5, Ninja 1.13.2, Python 3.9.6.
The fresh checkout at `697100bd951999ec1e57db8660b4cbb8d9b00b5f`,
tree `048f9d9947ee787302bfeb8b6a4d73c228af7373`, passed 286/286 Release tests
without skips. The manual controls passed 11/11 with the executable
in both Python modes. The precommit run was separate.
No random sampling or dither was used.

Each row contains 1,200 sequential call measurements, including the
first call of each profile. FPS and MP/s are reciprocals of the mean
call duration at 2.0736 MP per picture. The p95 is the nearest rank.
Setup, fresh-process work and reporting are outside those timers.
The encoders shared a host, a fixed order and a common writer. These
numbers describe this diagnostic and do not estimate sustained
application throughput or establish a backend speed ranking.

| Run and call | FPS | MP/s | Min ms | Median ms | Mean ms | p95 ms | Max ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| CPU only · CPU encode | 83.637 | 173.429 | 10.075 | 11.814 | 11.956 | 13.187 | 14.731 |
| CPU only · first decode | 21.177 | 43.913 | 26.638 | 44.971 | 47.220 | 73.571 | 76.400 |
| Apple · CPU encode | 83.555 | 173.260 | 9.960 | 11.861 | 11.968 | 13.226 | 23.450 |
| Apple · Metal encode | 103.820 | 215.281 | 8.018 | 9.445 | 9.632 | 11.067 | 12.917 |
| Apple · OpenCL encode | 40.774 | 84.548 | 22.223 | 24.364 | 24.526 | 26.129 | 38.241 |
| Apple · first decode | 21.100 | 43.754 | 26.656 | 46.174 | 47.393 | 72.111 | 75.503 |

The six trial durations summed to 450.074 s on CPU and 499.399 s
in the Apple run. Darwin reported peak driver RSS of 2,862,415,872 and
2,871,263,232 bytes, respectively. Peak child RSS was 237,846,528 and
279,445,504 bytes. The decoder reported constant capacity of 8,298,992
bytes. The Metal and OpenCL buffer counters peaked at 23,328,000 and
8,294,400 bytes, respectively. These counters exclude driver overhead.

All 1,200 CPU-only records agreed with the Apple run on packet and
pixel digests, tables, coefficients, errors, state and decoder capacity.
Within the Apple run all 1,200 Metal and 1,200 OpenCL packets also
matched the CPU bytes directly, with 36,000 band hashes per encoder.
Each device path executed 32,400 wavelet dispatches. Metal submitted
1,200 command buffers and uploaded 9,953,280,000 bytes. OpenCL completed
64,800 reads and released all counted buffers after each picture.

### Independent checks and retention

The [earlier CPU diagnostic](https://github.com/louis-0hrs/HyperCine/issues/383#issuecomment-8215728727)
used a separate test inverse with shared codebook literals. It matched
all 4,976,640,000 Full p10 values. A signed histogram reader checked
all 10,800 per-plane error records on a separate replay. The rate probe
checked 1,200 transitions and 789 boundary cases. Both the instrumented
FilmScan 3 runs (ASan with UBSan, and Debug with Metal API and shader
validation) matched all 200 steps. Local fault injection caught 33
changes to the input, feedback, packet, output and device evidence.

A 60-digit decimal recalculation found three halfway values that first
rounded through binary floating point in the original CSV
(`b91f26cd12e28c7339246c885720f70194016c93bace48f3f03853b60a159bc6`).
The current driver divides integer totals directly with decimal
arithmetic and rounds bias and MSE to nine places, ties to even.
Only the final digit of those three fields changed. Both raw traces
are the original measurements. Python 3.9.6 and 3.12.16, each in
normal and optimized mode, reproduced all 108 corrected rows exactly,
passed 12/12 manual tests and rejected 135/135 altered reports per run.

| Private or public evidence | SHA-256 |
| --- | --- |
| Clean JUnit | `4aa80bc4796c3811c2f28a5a5f5efaaf128dbab067218305b1cb6bcd8bf1b08d` |
| Probe | `a88eaadae8e5346adeb854257beb43994095ed4200a347ce870da3e3d0e63d50` |
| CPU trace | `c0faa218baeb67e6b528cce2159045fc05fbc03f62fca8fb1cbd32180ac3f3dd` |
| Apple trace | `9b19186c96a5d3e006f453ae65b85a97cdf3dfcec8c2d26a2435f9c58a4475c3` |
| Public checkpoint CSV | `d1c18ddc774ee4eb80da8fb623368bbf0cf915e71ced23c513f776606059fb4c` |
| Ordered packet and Full output digests | `c29641cb1a753f56cbb6c3cc0de9717e27c6aed661c9ee90088c45eef6fb1c26` |
| Independent error totals | `b4172df99f475877fa5a02f25226c07e86ffc80ca476ddae6e03ac1d1baf22e9` |

The ordered digest hashes the binary packet digest then the binary
Full output digest for each row in profile order Low to FilmScan 3,
generation 1 to 50, position 0 to 3. The [error totals](https://github.com/louis-0hrs/HyperCine/issues/383#issuecomment-8218000888)
use six signed little-endian 64-bit integers per component.
The camera plates and decoded pixels remain outside Git. Only the
bounded diagnostic ran. Production decoder qualification and preset
promotion remain blocked pending their own reviews.
