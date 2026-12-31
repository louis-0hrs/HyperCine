<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->

# Apple OpenCL host copies in the CFHD encoder

On an M2 Pro, removing redundant host copies improved complete-encode
throughput by **7.76–9.94% at HD** and **10.80–14.89% at UHD** in the
four paired trials below. Every per-quality group improved in throughput,
median latency and p95. **15 of 48 groups had a higher maximum.** Those
calls remain in the measurements. The separate repeat series below checks
the same images. No worst-case latency guarantee follows from these runs.

This [#421](https://github.com/louis-0hrs/HyperCine/issues/421) experiment
uses the private [OpenCL frontend](OPENCL_APPLE_20261229.md). The reference
is `77a5c97ef2b53bf36c428ec861a9d431ec6ab7ad`. The candidate adds the
changes next to this note. No selector, policy, API in `include/`, kernel,
writer, queue or device discovery change. GPU-resident input, 8K, other
devices, NLE interoperability and product admission remain unqualified.

## What changes

- On Apple, a 16-byte aligned, tightly packed input with the exact GPU
  pitch can be snapshotted directly by `CL_MEM_COPY_HOST_PTR`. Other
  layouts keep the active-row copy into aligned, zero-padded storage.
  The original size and allocation limits apply in both cases.
- A session can copy a blocking read map into its own unpublished, tight
  local plane. A failure discards that local result. Externally supplied
  stage outputs always use scratch storage until the last read succeeds.
  Neither path borrows a mapped pointer past unmap. Each successful
  transfer still incurs a copy, unmap and finish. A failed transfer
  poisons the frontend. The common path on other platforms keeps input
  and output staging and its original blocking read.
- [Selection trials](https://github.com/louis-0hrs/HyperCine/issues/421#issuecomment-8210918488)
  covered 6,144 exact calls. Delaying finishes gave inconsistent results.
  No wait was removed. These trials do not contribute to any figure below.

## Reproduce

Apple M2 Pro, 16 GiB, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101,
Ninja 1.13.2, CMake 3.31.5, Python 3.9.6, FFmpeg and ffprobe 7.0.
System-managed clocks. OpenCL 1.2 GPU, Apple driver `1.2 1.0`, 16 compute
units, global 12,713,115,648 bytes, maximum allocation 2,383,708,160
bytes. Kernel source 2,218 bytes, FNV-1a 64 `3665d09fc088bc99`, OpenCL C
1.2 with `-cl-std=CL1.2`. No OpenCL headers or library link required.

Use separate clean checkouts and build directories. Run the following in
each, without optional private reference directories. To repeat CPU-only,
use a separate directory and switch Metal, OpenCL and benchmarks off.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_OPENCL=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 3
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64
ctest --test-dir build -C Release -j1 -L '^gpu-required$' --no-tests=error --output-on-failure
build/test_opencl_filmscan3 --gpu-required --uhd
```

Set `DRIVER` to the **same** candidate
[driver](../../benchmarks/macos_opencl_sessions.cpp) for both builds.
Set `PROBE` to a different local output file per checkout. Compile against
that checkout's own headers and libraries. New private counter fields make
mixing old headers and new libraries invalid.

```sh
clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror -pedantic-errors -Iinclude -Isrc -Itests \
  "$DRIVER" build/libhypercine_standalone.a build/libhypercine_cpu_isa.a build/libhypercine_quality_state.a \
  -framework Metal -framework Foundation -o "$PROBE"
python3 -B tests/test_opencl_sdk_free.py --binary "$PROBE" --source-root .
```

For each trial set `TRIAL` to a fresh output prefix outside the checkout.
Preserve stderr locally for the device and process counters. Compare
the stable projection with the first reference after each successful run.
The fixed input order gives the same projection in every process.

```sh
/usr/bin/time -l "$PROBE" > "$TRIAL.csv" 2> "$TRIAL.log" || exit 1
test "$(wc -l < "$TRIAL.csv")" -eq 961 || exit 1
cut -d, -f1-7,9-17 "$TRIAL.csv" | shasum -a 256
```

## Complete calls

Each fresh process runs 1920×1080 then 3840×2160, Low through FilmScan 3.
Two GPU frontends per geometry serve four encoder sessions per quality.
Session IDs 0–3 denote BGRA full, p10 full, BGRA off and p10 off.
BGRA pitch is active bytes plus 32. The native input uses tightly packed
host 4:2:2 planes from scalar CG709. Frame `i` cycles through flat gray,
horizontal gradient, synthetic detail and deterministic noise (seed
`0x1337beef`). Visit sessions in order `(offset + i + floor(i/4)) % 4`
for offsets 0, 1, 3, 2. Check frames 0–19. Use 4–19 for statistics.

Each call must match the scalar packet, quantizers, scales, state used
and next state. Check all 30 fingerprints in full mode or the explicit
disabled mode with nonzero markers. Require GPU work and zero live
allocation counters at each return. Both paths share the host quantizer
and writer. Only `Encode` is timed with the monotonic host clock, including
the device transfers and waits. Input generation, scalar preparation,
session setup and comparisons are outside the interval.

A is base and B is new. Run serially in order AB, BA, BA, AB. This gives
7,680 checks and 6,144 timed calls, 384 timed per side per row. Rate is
frames divided by total encoded seconds. Gain uses unrounded rates.
“Faster” counts paired calls with lower latency. “Rounds” counts paired
processes with higher throughput after pooling qualities in that row.

| Width | Input | Hash | A FPS | B FPS | Gain % | Faster / 384 | Rounds / 4 |
|---:|---|---|---:|---:|---:|---:|---:|
| 1920 | bgra | full | 38.737 | 42.587 | 9.94 | 372 | 4 |
| 1920 | bgra | off | 44.513 | 48.768 | 9.56 | 375 | 4 |
| 1920 | p10 | full | 39.936 | 43.034 | 7.76 | 362 | 4 |
| 1920 | p10 | off | 45.871 | 49.441 | 7.78 | 366 | 4 |
| 3840 | bgra | full | 13.725 | 15.355 | 11.88 | 381 | 4 |
| 3840 | bgra | off | 15.914 | 18.284 | 14.89 | 379 | 4 |
| 3840 | p10 | full | 14.100 | 15.624 | 10.80 | 380 | 4 |
| 3840 | p10 | off | 16.519 | 18.775 | 13.65 | 380 | 4 |

Across all 48 quality-specific groups, 186 of 192 paired rates improved
and 2,995 of 3,072 calls were faster. The median FPS column uses individual
reciprocal durations. Latencies are milliseconds, p95 uses nearest rank.
Peak process RSS was 442,384,384 bytes on A and 403,914,752 on B across both
geometries, all profiles, scalar references, drivers and comparison buffers.

| Width | Input | Hash | Build | FPS | Median FPS | MP/s | Min | Median | Mean | p95 | Max |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1920 | bgra | full | base | 38.737 | 39.312 | 80.326 | 21.571 | 25.437 | 25.815 | 28.531 | 75.720 |
| 1920 | bgra | full | new | 42.587 | 42.566 | 88.308 | 19.238 | 23.493 | 23.482 | 26.403 | 31.509 |
| 1920 | bgra | off | base | 44.513 | 44.607 | 92.302 | 19.184 | 22.418 | 22.465 | 24.428 | 26.666 |
| 1920 | bgra | off | new | 48.768 | 49.440 | 101.126 | 16.781 | 20.226 | 20.505 | 22.288 | 47.820 |
| 1920 | p10 | full | base | 39.936 | 40.512 | 82.812 | 20.712 | 24.684 | 25.040 | 27.842 | 68.769 |
| 1920 | p10 | full | new | 43.034 | 43.769 | 89.234 | 19.180 | 22.847 | 23.238 | 26.052 | 69.111 |
| 1920 | p10 | off | base | 45.871 | 46.044 | 95.118 | 18.891 | 21.718 | 21.800 | 23.600 | 37.358 |
| 1920 | p10 | off | new | 49.441 | 50.182 | 102.520 | 16.059 | 19.927 | 20.226 | 21.822 | 76.114 |
| 3840 | bgra | full | base | 13.725 | 13.887 | 113.843 | 65.384 | 72.011 | 72.859 | 79.088 | 83.283 |
| 3840 | bgra | full | new | 15.355 | 15.686 | 127.363 | 56.512 | 63.749 | 65.124 | 70.692 | 243.094 |
| 3840 | bgra | off | base | 15.914 | 16.120 | 131.999 | 55.638 | 62.035 | 62.837 | 67.541 | 231.260 |
| 3840 | bgra | off | new | 18.284 | 18.514 | 151.656 | 46.079 | 54.014 | 54.692 | 59.105 | 233.251 |
| 3840 | p10 | full | base | 14.100 | 14.315 | 116.955 | 64.131 | 69.859 | 70.920 | 76.945 | 95.849 |
| 3840 | p10 | full | new | 15.624 | 15.961 | 129.591 | 55.504 | 62.653 | 64.004 | 69.867 | 176.897 |
| 3840 | p10 | off | base | 16.519 | 16.656 | 137.019 | 54.322 | 60.040 | 60.535 | 65.052 | 126.755 |
| 3840 | p10 | off | new | 18.775 | 18.924 | 155.726 | 46.779 | 52.844 | 53.263 | 57.864 | 74.514 |

## Latency checks

These are all 15 groups with a higher maximum. A max and B max cover
64 warm calls each. Last column is the highest time for that exact B frame
in the other three rounds. Frame numbering starts at zero.

| Width | Input | Hash | Quality | Frame | Round | A max ms | B max ms | Other B max ms |
|---:|---|---|---|---:|---:|---:|---:|---:|
| 1920 | bgra | full | low | 7 | 1 | 29.547 | 31.509 | 25.184 |
| 1920 | bgra | off | low | 7 | 1 | 26.283 | 45.505 | 21.319 |
| 1920 | bgra | off | filmscan2 | 13 | 4 | 26.666 | 45.196 | 20.269 |
| 1920 | bgra | off | filmscan3 | 15 | 2 | 24.540 | 47.820 | 22.268 |
| 1920 | p10 | full | low | 7 | 1 | 28.120 | 69.111 | 23.693 |
| 1920 | p10 | full | filmscan2 | 14 | 4 | 27.988 | 41.755 | 22.336 |
| 1920 | p10 | off | low | 7 | 1 | 26.234 | 76.114 | 21.749 |
| 1920 | p10 | off | filmscan2 | 13 | 4 | 24.666 | 56.000 | 19.287 |
| 1920 | p10 | off | filmscan3 | 14 | 2 | 23.603 | 55.100 | 20.966 |
| 3840 | bgra | full | filmscan1 | 14 | 1 | 81.154 | 243.094 | 69.326 |
| 3840 | bgra | full | filmscan3 | 10 | 2 | 78.950 | 129.264 | 62.877 |
| 3840 | bgra | off | high | 8 | 1 | 155.536 | 233.251 | 52.885 |
| 3840 | bgra | off | filmscan2 | 17 | 3 | 66.546 | 77.131 | 52.699 |
| 3840 | p10 | full | filmscan2 | 17 | 3 | 77.057 | 176.897 | 60.799 |
| 3840 | p10 | off | filmscan2 | 14 | 2 | 65.504 | 74.514 | 53.645 |

A **separate** eight-pair follow-up kept both executables, every quality,
all frames and the same order within each process. Pair order was AB, BA,
BA, AB, BA, AB, AB, BA. It yielded 15,360 exact calls including 12,288
timed, 768 per side per row. All 48 quality-specific rates, medians and
p95s improved, as did 45 p99s, 39 maxima and 379 of 384 paired rates.
Peak RSS was 430,538,752 bytes on A and 415,301,632 on B.

| Width | Input | Hash | A FPS | B FPS | Gain % | Rounds / 8 | A p95 | B p95 | A p99 | B p99 | A max | B max |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1920 | bgra | full | 38.715 | 42.719 | 10.34 | 8 | 28.478 | 26.087 | 29.887 | 26.621 | 67.964 | 68.505 |
| 1920 | bgra | off | 44.030 | 49.244 | 11.84 | 8 | 24.579 | 22.130 | 25.818 | 23.060 | 62.324 | 23.405 |
| 1920 | p10 | full | 39.995 | 43.370 | 8.44 | 8 | 27.745 | 25.751 | 28.482 | 26.503 | 60.965 | 67.799 |
| 1920 | p10 | off | 45.156 | 50.203 | 11.18 | 8 | 23.741 | 21.779 | 24.941 | 22.650 | 147.506 | 40.281 |
| 3840 | bgra | full | 13.670 | 15.485 | 13.28 | 8 | 79.208 | 70.728 | 81.840 | 72.226 | 186.789 | 128.818 |
| 3840 | bgra | off | 15.942 | 18.348 | 15.09 | 8 | 67.308 | 59.257 | 69.384 | 61.131 | 247.458 | 214.493 |
| 3840 | p10 | full | 13.983 | 15.654 | 11.95 | 8 | 77.083 | 69.737 | 79.096 | 71.059 | 247.443 | 132.777 |
| 3840 | p10 | off | 16.391 | 18.705 | 14.11 | 8 | 65.448 | 58.409 | 66.990 | 60.418 | 232.470 | 207.477 |

At each of the 15 positions above the median over eight repeats was lower
on B. No B repeat at those positions reached 90% of the earlier B maximum.
The 243.094 ms FilmScan 1 case took at most 63.293 ms in those repeats.
Across all positions, 16 A and 9 B calls exceeded twice their own
width/input/hash/quality median. There were still long calls on both
revisions. The tests found no repeatable slowdown at the original images.
These wall-clock observations cannot assign a cause to individual stalls.

## Transfer attribution

Two additional pairs, AB and BA, used temporary host timers on the same
two implementations. These 3,840 checks include 3,072 warm calls. The
instrumented runs are excluded from the throughput tables. Wall times are
medians in ms over 192 warm calls per row. Measurements are disjoint in
each call. Medians need not add to a total.

- Resize is host staging vector resize time. In and Out are active-row
  copies. Upload is buffer creation with host snapshot. Alloc is creation
  of other buffers. Submit is kernel enqueue.
- Map is blocking map time and includes any pending device execution.
  Copy is the required copy from the mapped address. Unmap and Finish
  are distinct calls. Wait is the median percentage of the encode spent
  in Map and Finish together. No GPU-only kernel duration is inferred.
- UHD full p10 removed a median 4.428 ms in resize, 1.871 ms in input
  packing and 2.539 ms in publication. Upload time increased from 1.358
  to 1.491 ms. Both builds still map and wait on all outputs. Peak traced
  RSS was 407,306,240 bytes on A and 427,868,160 on B.

| Width | Input | Hash | Build | Resize | In | Upload | Alloc | Submit | Map | Copy | Unmap | Finish | Out | Wait % |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1920 | bgra | full | base | 1.271 | 0.669 | 1.285 | 0.043 | 0.053 | 13.155 | 2.131 | 0.112 | 0.342 | 0.903 | 52.92 |
| 1920 | bgra | full | new | 0.344 | 0.163 | 1.440 | 0.045 | 0.052 | 13.144 | 2.138 | 0.109 | 0.341 | 0.000 | 57.61 |
| 1920 | bgra | off | base | 1.269 | 0.666 | 1.289 | 0.042 | 0.052 | 13.069 | 2.140 | 0.116 | 0.342 | 0.902 | 60.05 |
| 1920 | bgra | off | new | 0.346 | 0.163 | 1.438 | 0.045 | 0.051 | 12.888 | 2.126 | 0.111 | 0.338 | 0.000 | 66.08 |
| 1920 | p10 | full | base | 0.854 | 0.511 | 1.257 | 0.040 | 0.051 | 11.342 | 1.567 | 0.105 | 0.323 | 0.689 | 46.76 |
| 1920 | p10 | full | new | 0.000 | 0.000 | 1.430 | 0.042 | 0.049 | 11.301 | 1.555 | 0.104 | 0.322 | 0.000 | 50.47 |
| 1920 | p10 | off | base | 0.853 | 0.509 | 1.265 | 0.040 | 0.051 | 11.284 | 1.567 | 0.106 | 0.322 | 0.685 | 53.30 |
| 1920 | p10 | off | new | 0.000 | 0.000 | 1.423 | 0.042 | 0.049 | 11.219 | 1.557 | 0.102 | 0.323 | 0.000 | 57.66 |
| 3840 | bgra | full | base | 6.221 | 2.536 | 1.440 | 0.046 | 0.064 | 32.040 | 8.620 | 0.137 | 0.375 | 3.198 | 44.81 |
| 3840 | bgra | full | new | 1.304 | 0.662 | 1.558 | 0.046 | 0.070 | 32.150 | 8.548 | 0.161 | 0.411 | 0.000 | 51.11 |
| 3840 | bgra | off | base | 6.158 | 2.536 | 1.439 | 0.046 | 0.066 | 31.903 | 8.602 | 0.134 | 0.375 | 3.192 | 52.09 |
| 3840 | bgra | off | new | 1.302 | 0.666 | 1.551 | 0.047 | 0.070 | 32.285 | 8.509 | 0.162 | 0.409 | 0.000 | 60.45 |
| 3840 | p10 | full | base | 4.428 | 1.871 | 1.358 | 0.044 | 0.063 | 25.272 | 6.017 | 0.121 | 0.353 | 2.539 | 36.27 |
| 3840 | p10 | full | new | 0.000 | 0.000 | 1.491 | 0.044 | 0.069 | 25.407 | 5.929 | 0.146 | 0.386 | 0.000 | 40.87 |
| 3840 | p10 | off | base | 4.440 | 1.876 | 1.366 | 0.044 | 0.065 | 25.276 | 6.033 | 0.122 | 0.356 | 2.528 | 42.57 |
| 3840 | p10 | off | new | 0.000 | 0.000 | 1.487 | 0.044 | 0.071 | 25.276 | 5.935 | 0.141 | 0.386 | 0.000 | 48.83 |

Per call, the converter and wavelet stages use the following counts. The
byte column applies separately to uploads and readbacks. All successful
reads reach unpublished planes on B. In both formats, 27 tight wavelet
uploads skip host repacking. This driver still repacks its padded BGRA
input once. The tight BGRA corpus check below skips that copy too.

| Width | Input | Dispatches | Buffers | Reads / finishes each | Bytes per direction | Peak live CL bytes |
|---:|---|---:|---:|---:|---:|---:|
| 1920 | bgra | 28 | 85 | 57 | 30067200 | 16588800 |
| 1920 | p10 | 27 | 81 | 54 | 21772800 | 8294400 |
| 3840 | bgra | 28 | 85 | 57 | 120268800 | 66355200 |
| 3840 | p10 | 27 | 81 | 54 | 87091200 | 33177600 |

## Independent BGRA control

Run `build/benchmark_codec --coefficient-hash full` and repeat with
`off`, one process at a time. This FilmScan 3 benchmark uses NEON and
Metal. It does not select OpenCL. The binary was byte-identical to the
parent. All 688 packet pairs matched and retained the earlier control
digest `7007f99688655f2fdfb3b39be7354194ea52b4ddd55f3d3975e510dfebbdac44`.
The Mac rows include all reported calls. Peak RSS covers the whole
process for both geometries and both backends in that mode.

The [Windows reference](../../benchmarks/results/reference_windows_msvc.json)
uses the upstream SDK on Ryzen 9 7940HS, MSVC 19.44 Release, BGRA Film3.
Its published peak memory and encoder rates are shown for context.
Processor, workloads, encoder, sample counts and memory accounting differ.
Only same-machine OpenCL pairs above measure this patch.

| Width | Encoder | Mode | Frames | FPS | MP/s | Min ms | Mean ms | Max ms | Peak bytes |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1920 | cpu | full | 232 | 125.163 | 259.538 | 5.167 | 7.990 | 25.692 | 486866944 |
| 1920 | metal | full | 232 | 133.554 | 276.937 | 4.332 | 7.488 | 21.979 | 486866944 |
| 3840 | cpu | full | 112 | 39.847 | 330.510 | 20.124 | 25.096 | 40.163 | 486866944 |
| 3840 | metal | full | 112 | 45.433 | 376.843 | 13.974 | 22.010 | 36.867 | 486866944 |
| 1920 | cpu | off | 232 | 249.742 | 517.865 | 2.954 | 4.004 | 5.710 | 497795072 |
| 1920 | metal | off | 232 | 283.257 | 587.362 | 2.245 | 3.530 | 7.440 | 497795072 |
| 3840 | cpu | off | 112 | 78.193 | 648.560 | 10.337 | 12.789 | 16.661 | 497795072 |
| 3840 | metal | off | 112 | 102.388 | 849.250 | 6.156 | 9.767 | 24.034 | 497795072 |
| 1920 | Windows | SDK | 50 | 77.6958 | 161.11 | 11.9338 | 12.5634 | 14.7025 | 96985088 |
| 3840 | Windows | SDK | 25 | 21.8373 | 181.127 | 42.0681 | 44.7897 | 49.166 | 240435200 |

## Correctness and recovery

- The required GPU test and UHD extension passed at 128×24, 256×256,
  HD and UHD. **96 packets and 288 audited bands** matched. 8K exceeds
  the 8,294,400-element limit and is rejected before use. Release and
  ASan + UBSan each passed both OpenCL tests (3.00 s and 9.50 s) and the
  UHD extension, with byte-identical output to the parent. LeakSanitizer
  was off. Separate Release `leaks --atExit` with UHD found zero leaks.
- The Apple tests cover tight and padded rows, an exact last BGRA byte,
  widths 24, 128 and 130 for the wavelet stages, signed samples and
  poisoned padding. All 12 combinations of caller stage, stride layout
  and final read or unmap failure kept sentinel outputs unchanged. Both
  session input types rejected failed final unmaps after copying, held
  state and refused reuse. All 28 private fault substitutions failed at
  the expected checks. The unmodified controls before and after passed.
- Two separate local controls used protected pages at either end of
  aligned buffers, read-only inputs and no space past the last active
  row in the end placements. Five geometries (128×24, 384×64, 256×256,
  HD and UHD), three strides and two placements. Per run, 270 bounded
  allocations of which 60 were read-only inputs, 90 dispatches, 210
  successful reads, 251,068,416 exact active words and 1,374,016 untouched
  padding words. The first run used the actual candidate. A temporary
  second build selected the common blocking-read and staging branches
  with the Apple framework loader. It also reproduced 96 packets and
  288 audited bands. This isolates copy logic on the same Mac. Native
  Linux and Windows GPU rechecks remain separate.
- A local validation adapter with counters checked 1,760 manifest entries
  (5,970,674,259 bytes) before replaying 14 retained Windows SDK groups.
  CPU BGRA, Apple OpenCL BGRA and Apple OpenCL host planes each matched
  **342/342** complete packets and **10,260** coefficient fingerprints.
  Six one-frame UHD groups, six 16-frame HD groups and two 120-frame HD
  groups. The comparison synchronizes exactly 45 variable bytes (16 GUID,
  10 date, 8 time, 11 timecode). A single changed GUID bit changed that
  bit. The existing normalized hashes also matched. These inputs remain
  separate and require the approved private archive.
- As a separate diagnostic, the #838 test drivers at
  `482c1d5ab349fc3e1523d03f75c4071908dad5de` were linked against this
  build. All 30 cases across 50 generations reproduced the CPU, Metal
  and OpenCL comparison, 1,500 complete packets and 24,576,000 active
  samples per backend per pass. The compact reports differ from the
  earlier combined run only in the OpenCL executable digest. The
  packet-and-picture SHA-256 remained
  `cfb2e3c500fa38cc6e345cd50e1bfef78ce17021cad9eade515cfc7320bcf793`.
- Strict standalone Release with both GPU options passed **284/284** in
  450.59 s. A separate serial pass of all **17/17** GPU-required tests
  took 126.00 s. CPU-only strict Release passed **266/266** in 351.62 s.
  All three inventories match the registered cases with zero skips.
  The registered suites used no private archive. The SDK replay above
  was a separate run.

## Artifact digests

Stable control columns, device reports and phase counters were checked on
every row. Two independent computations checked the complete timing and
repeat statistics. Python 3.9.6 and optimized 3.12.16 gave identical
aggregates. 52 corruptions of the source records and process markers were
rejected. Private traces and full JUnit files remain outside Git.

| Artifact | SHA-256 |
|---|---|
| OpenCL implementation | `b69ac86ac8bd46d03159149020d6040f5b72ed9bbc928e7c5e81e8465355410a` |
| Session driver | `a90c357992d0deea0ddac56ff7ba9d3af0fd296f09e5a7e6ed18643674605740` |
| Base executable | `2ecd43ca406cffe67806c20532679da41852f949e51735fd307c74b827c648f6` |
| Candidate executable | `6bd94f91a8319710a76b3b04b2e8f2f0b08f1ccdaaf624c8f2bc9adbb4a3f6fa` |
| Stable CSV projection | `cf04145c55b53a1f126032f384306ae932bf75dd66f3e276722bdd557325b676` |
| Main and instrumented comparison | `4729bb247b412cdc35c0c769668317883c327472152c0e4514009adb4184a354` |
| Repeat comparison | `2d3ad26449875cd159ef252bd0fd53181974fc95b192762ff8f9af50a32820d1` |
| BGRA controls | `34acab2f9379e42d4609bbd8e14d1444495eca3462e517130191e0142f2d9eaf` |
| Fault controls | `7d4c4304346aec8ced4372d1b59df979b3213855b4535e123109e1c46eb1fdec` |
| Authenticated corpus index | `2343a5efae40590de81cc87b275fce382cc59565f3ae4689f21cc83f48218205` |
| Ordered SDK comparisons | `68d5a4c10a0d448f04bd35b84affa9911c5f8410692a30a1b55125b0c2553a8a` |
| Strict mixed Release JUnit | `e3d73fbabfbec8e04ab46014ad0338dc481b0681fb12a2e6684e89067319bb97` |
| Serial GPU JUnit | `eca47ccc3e1d4bca426898437255d5f44f01bd76b491e20608081a2517859389` |
| Strict CPU-only Release JUnit | `7d08f6aae9f7b437b26d08f27543141ed51764113b50e794db21e82ee98b9128` |
| ASan and UBSan OpenCL JUnit | `e7ae0084758a47a91882dcbe15304b2506acd3bcde2f13fac195d5166f3a25fd` |
