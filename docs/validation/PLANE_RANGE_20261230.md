<!-- Copyright (c) 2026 HyperCine Contributors. MIT OR Apache-2.0. -->
# Native plane validation on Apple Silicon · 2026-12-30

The [six-profile comparison](https://github.com/louis-0hrs/HyperCine/issues/46#issuecomment-8208782148)
exposed a cost before the wavelet transform. `FilmScan3Encoder::Encode(planes)`
checks every active sample. The internal Metal frontend repeats the check so
it can also reject invalid direct requests. **Both checks remain in place.**
For [#65](https://github.com/louis-0hrs/HyperCine/issues/65), the change is
limited to the [CPU range check](../../src/cpu/filmscan3_frontend.cpp).
It leaves selection, quality state, the writer and GPU code unchanged.

## Why the reduction works

An input word is a signed 16-bit value. Converting a negative word to
`uint16_t` produces a value from 32768 through 65535. Nonnegative words keep
their value. A row is therefore valid exactly when its unsigned maximum is
at most **1024**, including the upper endpoint of the existing conversion
contract. An OR reduction would reject valid neighbours such as 1023 and
1024. The geometry and backing storage checks run first. The loop starts
each row at its own pitch and reads only its active width. On rejection it
can finish scanning the first bad row before throwing the same exception.

On this arm64 Release build, AppleClang reported a vectorization width of
eight with four interleaved accumulators. The CMake object contains NEON
`umax` and `umaxv` in the validator. The C++17 source uses ordinary integer
operations. No extra ISA, compiler switches or alignment promises are required.

## Measurements

Apple M2 Pro, 6 performance and 4 efficiency cores, 16 GiB, macOS 26.5.2
arm64, AppleClang 21.0.0.21000101, CMake 3.31.5, Ninja 1.13.2, Release.
Legacy GoPro CFHD, progressive 4:2:2, GOP1. One caller with the existing host block quantizer and writer, up to eight
dense pack workers. macOS managed scheduling, clocks and power. Frequency
and package power were unavailable. Results apply to these builds and inputs.

The parent is `77a5c97ef2b53bf36c428ec861a9d431ec6ab7ad`, tree
`b50e6ffdb552dfdbf7b8ecf4b5314a5e9c52c592`. Only the CPU translation unit
differs in the measured codec. Its SHA-256 changed from
`4b1cccd898c40ac11e287993c8f4f59744a13db11e6663c7f9267127f4163d22`
to `2199a83e91181327eb41452a89b4de8577a15a8b33d687fc2ce9f4b05f7a2b88`.
The original clean build and a separate rebuild of the parent agreed on
all 19 library object files and the serial benchmark executable.

### One validation call

The caller prepares aligned 16-bit planes with code
`(31*x + 127*y + 71*channel) % 1025`, channel order Y/Cr/Cb. Padding holds
−32768. On each iteration the first sample in channel 2 is changed to
nine times the zero-based iteration number before timing. Each fresh
process times 96 calls after eight warmups. The four processes per build
give 384 observations per row. Padded rows add 8, 16 and 24 words to the
three pitches. UHD luma stays tight because it already fills the storage
budget. The table shows median and nearest-rank p95 in milliseconds.

| Input | Previous median | Revised median | Previous p95 | Revised p95 |
|---|---:|---:|---:|---:|
| 128×24 | 0.002166 | 0.000166 | 0.002208 | 0.000167 |
| 128×24 padded | 0.002167 | 0.000166 | 0.002209 | 0.000167 |
| 1920×1080 | 1.298500 | 0.094979 | 1.409666 | 0.109083 |
| 1920×1080 padded | 1.294708 | 0.096521 | 1.400666 | 0.108916 |
| 3840×2160 | 5.147458 | 0.513104 | 5.354334 | 0.611667 |
| 3840×2160 padded chroma | 5.163626 | 0.483750 | 5.404584 | 0.562542 |

### Complete synchronous encode

The [input schedule](NEON_SESSIONS_20261229.md) uses seed `0x1337beef`,
four patterns, four warmup frames and 32 measured frames per profile.
Here the caller converts the padded BGRA source once with scalar CG709
before timing. All four persistent encoders receive those same three
native planes. Each frame has a separate untimed scalar wavelet reference.
The steady clock surrounds only `Encode(planes)`, including validation,
transform, diagnostics, quantization, entropy, packet assembly and state
update. The standard Metal instrumentation remains enabled. No audit
readbacks, encoder overlap, resampling or decoder work enters the timing.

- Four paired rounds alternated launch order (revised first in rounds
  1 and 4). Within each frame, rotate positions 0, 1, 3, 2 by
  `(frame + frame/4) % 4`, with integer division. Every pattern sees
  each arm in each position twice per measured sequence.
- Each process completed 432 groups of four exact packet comparisons.
  All **13,824 calls** including warmups agreed on the sample bytes, both
  36-entry tables, current and next rate state and the expected diagnostic
  mode. Full checks compare all 30 coefficient hashes. Off checks verify
  the diagnostic stamps, slots and independent session identities.
- Every call required 27 NEON dispatches or 27 actual Metal wavelet
  dispatches. Metal required three uploads, one command and wait, no
  color dispatches and no readback copies. Each Metal frontend retained
  41 buffers in one generation, 23,328,000 bytes at HD or 93,312,000 at
  UHD. Peak RSS across the processes was 1,032,011,776 bytes before and
  981,352,448 after, including all sessions and the reference.
- Each table row pools 768 measured calls per build, 128 per quality.
  FPS is the reciprocal of pooled mean latency. Rates in MPix/s use the
  full picture area. All times are milliseconds, including outliers.

| Input | Wavelets | Hash | Build | FPS | MPix/s | Min | Median | Mean | p95 | Max |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| HD | NEON | full | previous | 124.026 | 257.181 | 5.812 | 7.826 | 8.063 | 10.421 | 25.452 |
| HD | NEON | full | revised | 145.485 | 301.679 | 4.646 | 6.642 | 6.874 | 9.297 | 23.263 |
| HD | Metal | full | previous | 110.688 | 229.522 | 6.642 | 8.817 | 9.034 | 11.267 | 14.298 |
| HD | Metal | full | revised | 150.220 | 311.497 | 4.013 | 6.476 | 6.657 | 8.877 | 11.909 |
| HD | NEON | off | previous | 204.449 | 423.946 | 3.612 | 4.963 | 4.891 | 5.998 | 20.425 |
| HD | NEON | off | revised | 270.451 | 560.806 | 2.472 | 3.802 | 3.698 | 4.823 | 5.429 |
| HD | Metal | off | previous | 169.769 | 352.033 | 4.372 | 5.886 | 5.890 | 7.164 | 13.144 |
| HD | Metal | off | revised | 283.129 | 587.096 | 1.661 | 3.479 | 3.532 | 4.871 | 12.861 |
| UHD | NEON | full | previous | 37.517 | 311.180 | 21.786 | 24.994 | 26.655 | 31.861 | 168.827 |
| UHD | NEON | full | revised | 44.822 | 371.771 | 17.225 | 20.749 | 22.311 | 27.472 | 130.155 |
| UHD | Metal | full | previous | 33.555 | 278.320 | 24.577 | 28.565 | 29.802 | 35.149 | 43.821 |
| UHD | Metal | full | revised | 47.565 | 394.520 | 15.482 | 19.589 | 21.024 | 26.270 | 77.255 |
| UHD | NEON | off | previous | 63.085 | 523.255 | 12.649 | 15.436 | 15.852 | 19.318 | 21.479 |
| UHD | NEON | off | revised | 86.675 | 718.914 | 8.103 | 10.734 | 11.537 | 15.279 | 81.372 |
| UHD | Metal | off | previous | 51.888 | 430.383 | 15.059 | 19.034 | 19.272 | 23.011 | 73.880 |
| UHD | Metal | off | revised | 97.927 | 812.243 | 5.885 | 9.835 | 10.212 | 13.913 | 29.373 |

All 48 geometry/profile/backend/hash groups had higher throughput and
lower p95 in this run. Pooled throughput changes ranged from +13.25%
(HD Low, NEON, full) to +96.24% (UHD FilmScan 2, Metal, off).
Each of the 192 paired group comparisons had higher throughput in its
individual round. These observations are not CI thresholds.

### Validation within the full call

A separate instrumented link timed the unmodified bodies of the two
validators, using one wrapper per call and thread-local counters. Two
fresh processes per build ran the same sequences and verified all
packet, table, diagnostic, state and dispatch checks. The wrapper counted
one validation for CPU and two for Metal on every frame. Each row has
384 measured frames per build. The medians below are durations in ms.
The last two columns use each frame's own elapsed time minus its validation
time before taking the median.

| Input | Wavelets | Hash | Previous checks | Revised checks | Previous remainder | Revised remainder |
|---|---|---|---:|---:|---:|---:|
| HD | NEON | full | 1.316 | 0.143 | 6.381 | 6.344 |
| HD | Metal | full | 2.623 | 0.249 | 6.162 | 6.122 |
| HD | NEON | off | 1.322 | 0.144 | 3.599 | 3.583 |
| HD | Metal | off | 2.626 | 0.249 | 3.205 | 3.221 |
| UHD | NEON | full | 5.090 | 0.608 | 19.815 | 19.686 |
| UHD | Metal | full | 10.245 | 1.157 | 18.291 | 18.431 |
| UHD | NEON | off | 5.092 | 0.604 | 10.277 | 10.176 |
| UHD | Metal | off | 10.227 | 1.154 | 8.616 | 8.716 |

Some maxima increased. In the main timing runs, the revised UHD Metal
FilmScan 3 frame 34 with full hashes took 77.255 ms once. The existing
Metal counters recorded 60.169 ms in host entropy and a 2.596 ms GPU
span. The same frame took 16.707, 16.982 and 15.953 ms in the other
rounds. The UHD NEON high-water marks were 168.827 ms on the previous
build and 130.1555 ms on the revision, on different frames. The revised
value is exactly 130,155,500 ns. The table formats the floating-point
conversion to three decimal places. Individual
wall-clock peaks are not a worst-case latency guarantee.

In the separate instrumented run, HD Low frame 27 reached 23.964 ms
on revised NEON with full hashing and 19.478 ms with hashing off.
Validation took 0.351 ms and 0.350 ms respectively. The process showed
more involuntary context switches and minor faults on those calls.
Their root cause is unresolved.

Twelve additional pairs isolated HD Low, alternating launch order equally.
With four warmups and 32 measured frames per arm and process, all 3,456
encodes agreed with the reference. On the revised build the largest
frame 27 observations were 7.564 ms (NEON full), 7.418 ms (Metal full),
5.150 ms (NEON off) and 4.986 ms (Metal off). Each build had five
measured calls over 14 ms, all on other frames. Four of those on the
revision occurred together on frame 32 of a single run, across all four
arms. Validation occupied 0.157–0.289 ms of those 28.241–39.007 ms calls.
No observations were discarded.

### BGRA control

The unmodified serial `benchmark_codec` runs FilmScan 3 with BGRA input.
Four balanced rounds of two builds and two hash modes gave **5,504**
exact CPU/Metal packet pairs. This is separate from the 4,128 pairs in
the preliminary controls. All runs preserved the 344 scenario/frame
identities, input and packet hashes, sizes and limiter values. The maximum
process RSS across the balanced runs was 501,858,304 bytes before and
515,670,016 after. The last five columns describe the revised build in
MPix/s and milliseconds.

| Input | Wavelets | Hash | Previous FPS | Revised FPS | Change | MPix/s | Min | Mean | p95 | Max |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| HD | NEON | full | 128.560 | 128.644 | +0.07% | 266.757 | 5.084 | 7.773 | 10.004 | 30.680 |
| HD | Metal | full | 137.515 | 138.159 | +0.47% | 286.486 | 4.204 | 7.238 | 9.406 | 17.747 |
| HD | NEON | off | 251.092 | 252.028 | +0.37% | 522.606 | 2.974 | 3.968 | 4.858 | 5.552 |
| HD | Metal | off | 289.930 | 290.067 | +0.05% | 601.483 | 1.916 | 3.447 | 4.698 | 8.100 |
| UHD | NEON | full | 40.626 | 40.749 | +0.30% | 337.992 | 18.639 | 24.540 | 29.617 | 32.221 |
| UHD | Metal | full | 45.842 | 46.203 | +0.79% | 383.223 | 14.141 | 21.644 | 27.226 | 36.594 |
| UHD | NEON | off | 78.367 | 77.407 | -1.23% | 642.043 | 10.359 | 12.919 | 15.387 | 82.180 |
| UHD | Metal | off | 103.640 | 102.784 | -0.83% | 852.534 | 5.918 | 9.729 | 13.454 | 27.034 |

The UHD CPU control with hashing off includes an 82.180 ms observation
for scenario 5 frame 14. The same frame took 12.263, 11.977 and 12.050 ms
in the other rounds. A separate instrumented link of the same benchmark
object recorded zero calls to the modified function for all 344 pairs
in each mode. A native-plane pilot using the same marker recorded all
56 expected calls across eight inputs. These variations occurred
outside the validation path. No BGRA speedup is claimed.

The [Windows reference](../../benchmarks/results/reference_windows_msvc.json)
records 77.6958 FPS at HD and 21.8373 FPS at UHD with BGRA, FilmScan 3,
MSVC 19.44 and a Ryzen 9 7940HS. Its upstream codec, workload, hardware
and timing boundaries differ. All comparisons above pair builds on the
same Mac.

## Correctness checks

- The [plane test](../../tests/test_filmscan3_planes.cpp) independently
  invalidates each of 6,144 positions, alternating −32768, 32767, −1
  and 1025 over three padded pitches. It checks the diagnostic, unchanged
  storage, recovery, adjacent 1023/1024 and out-of-range padding. The
  previous test rejected 3 of 17 isolated faulty implementations. The
  strengthened test rejected all 17 before the optimization and all 30
  after adding 13 deliberately incorrect variants of the reduction.
- The [manual probe](../../benchmarks/plane_range_probe.cpp) substitutes
  all 65,536 signed words into otherwise valid planes. The parent and
  revision accepted exactly 1,025 and rejected 64,511 with the original
  exception and diagnostic. This also passed on CPU-only arm64, translated
  x86_64 with loop and SLP vectorization disabled, and arm64 ASan/UBSan.
  The probe detected the same 30 substitutions and rejected all five
  malformed command lines on each build.
- A separate ASan control made 44,304 padding regions and 315 plane ends
  inaccessible. All 105 plane sets passed before and after the 630
  intentional first/last sample refusals. It covered widths 128 through
  4096 in steps of 128 at height 24, 128×4096, HD and UHD.
- With ASan/UBSan for C++ and Objective-C++, 7/7 focused CTests passed
  including the native sessions, the Metal matrix, OpenCL and NEON. Leak
  detection was disabled there. The separate Release `leaks --atExit`
  checks on the plane and Metal session tests each reported zero leaks.
  Debug with both Metal API and GPU validation active passed 4/4.
- A fresh capture produced 432 packets, 1,336,516,336 bytes, concatenated
  SHA-256 `569b3f45e9814c208e709c6397d9ace3e40fd628e49fca92c99177e3135982f3`.
  FFprobe 7.0 checked each CFHD packet and the 10-bit 4:2:2 format.
  FFmpeg 7.0 with one and four requested threads reproduced every
  [previous decoded frame](https://github.com/louis-0hrs/HyperCine/issues/46#issuecomment-8208782148).
  Minimum FilmScan 3 source PSNR over individual components at peak
  1023 was 54.348493 dB at HD and 54.308987 dB at UHD. This is a separate
  interoperability check. FFmpeg has no normative pixel role here.
- The [authenticated comparison](https://github.com/louis-0hrs/HyperCine/pull/832)
  covered 342 original Windows SDK packets with 45 synchronized metadata
  bytes per frame. CPU BGRA and both BGRA and native p10 on real Metal
  and OpenCL each matched every packet and all 10,260 band hashes. The
  GPU paths also passed the one-bit GUID control. The OpenCL comparison
  used the private [#826](https://github.com/louis-0hrs/HyperCine/pull/826)
  adapter linked against the revised Release library. The set covers
  one UHD frame and 16 HD frames per quality, plus 120 HD frames each
  for FilmScan 2 and 3. This evidence does not extend production
  admission, decoder coverage or VC-5 conformance.

## Reproduce the checks

On Apple Silicon with CMake, Ninja, AppleClang, Python 3 and FFmpeg
(including ffprobe), set `OUT` to an empty writable directory outside
the checkout. Run from the repository root. The standalone probe has
no CTest registration or performance threshold. To compare the parent,
use the same probe source from this revision with the parent's headers
and libraries in a separate clean checkout. Use separate output directories.

```sh
set -e
cmake -S . -B build-recipe -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_OPENCL=ON \
  -DCMAKE_DISABLE_FIND_PACKAGE_OpenCL=TRUE -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build-recipe --parallel 3 --target test_filmscan3_planes \
  test_encoder_native_planes_normal test_encoder_native_planes_optimized \
  benchmark_codec
ctest --test-dir build-recipe -C Release --output-on-failure --no-tests=error \
  -R '^(filmscan3_planes_domain|encoder_native_planes_normal|encoder_native_planes_optimized)$'
clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror \
  -pedantic-errors -Iinclude benchmarks/plane_range_probe.cpp \
  build-recipe/libhypercine_standalone.a build-recipe/libhypercine_cpu_isa.a \
  build-recipe/libhypercine_quality_state.a -framework Metal -framework Foundation \
  -o build-recipe/plane_range_probe
build-recipe/plane_range_probe exhaustive
build-recipe/plane_range_probe time > "$OUT/stage.csv"
for mode in full off
do
  build-recipe/benchmark_codec --coefficient-hash "$mode" > "$OUT/bgra-$mode.json"
done
```

Expect `domain,65536,1025,64511` and 576 timing rows per invocation of
`time`. Fields are `time,width,height,padding_step_words,frame,nanoseconds`.
The padding step is multiplied by the one-based channel index, with the
UHD luma exception above. The final `rss` line on macOS reports bytes.
The initial isolated series used a private driver with the same pattern
and iteration counts. In four additional paired rounds, the public probe
returned tight HD medians of 1.311667 and 0.093125 ms before and after,
and 5.165000 and 0.506916 ms at UHD.

For the full native session regression, set `HC_TIMING` to the verified
`timing` directory of the private Mac test kit. The driver requires an
Apple M2 Pro. It checks each result in the process. The
Python comparison checks the saved input and output fingerprints and
dispatch records across processes.

```sh
clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror \
  -pedantic-errors -Isrc -Iinclude -Itests -I. "$HC_TIMING/np-bench.cpp" \
  build-recipe/libhypercine_standalone.a build-recipe/libhypercine_cpu_isa.a \
  build-recipe/libhypercine_quality_state.a -framework Metal -framework Foundation \
  -o build-recipe/range-session
build-recipe/range-session measure > "$OUT/timing.json"
python3 -BO "$HC_TIMING/np_check.py" "$HC_TIMING/np-measure-a.json" "$OUT/timing.json"
```

| Private artifact | SHA-256 |
|---|---|
| Public probe measurements | `c701b0be42f00dd1280302709feabee60802338d1d5f98317f7c07af307f1b85` |
| Initial validation driver | `3a1ebd603c5ed7563199e68cf85a500f3befa604b107d923e894cb3c1aad4c0c` |
| Session driver | `6387193fd3aa7abe8279b53f5b02bc532652a35298d6395a51746c8290aaec9f` |
| Previous session executable | `88710eb78697c3938e0f6b7e239fa325b90174d2b82546046c49fd08d055194c` |
| Revised session executable | `9b327aebbab2b92ec99654c1fd846292745c3bce2edab453a449ad7696276a3b` |
| Four paired rounds | `6eeec835cb52dad1f83815e4e98c58fa022324c852673bff2ecc267c423ea5b4` |
| Instrumented rounds | `a92152ec023a5797e0b98734b47158e64ee37923bb0cc5471db2add07a27150c` |
| HD Low follow-up | `2ad71eb710d8583ecc55e58d5dd7e8ecd805f32cf5efcd9272abb004cf74d81e` |
| Balanced BGRA control | `076e1ae59c9a59e61e40735e0ba3f8e26ea8509a6652ae7d06937d17f04a265d` |
| Revised compatibility capture | `3d229da62286aa4426e44069e6a3dc0a11ad9e180c55f74d817e51d8a2a490f5` |
| CPU and Metal SDK comparison | `fdfba80108728d35acaaf6e5ace5138f8d3525c86e8553d05941daf74650c8cd` |
| CPU and OpenCL SDK comparison | `1e163384cdd38f054d64622121f06f9f6baa7f07e1a1eb0e47d3172736886de9` |
