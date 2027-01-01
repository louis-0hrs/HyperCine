# macOS Metal 4K — P5 acceptance report (issue #45)

The [December 30 memory analysis](validation/macos-contracts/README.md#metal-memory-model-for-45-2026-12-30)
covers 42 BGRA and 41 native p10 buffers per workspace. It separates
the largest single workspace, the replacement overlap within one slot
and the aggregate checked while both old slots are live. The
[camera trial](validation/METAL_CAMERA_20261230.md) covers a separate
4K input. The older evidence below retains its original scope.

## Repeated 4K measurements on 2026-12-28

The Apple M2 Pro encoded **38.72 to 51.73 4K frames/s** across four
synthetic inputs with full coefficient hashing. The low end was flat
mid-gray. CPU and Metal produced identical packets for all **1,704 pairs**,
including **1,008 at 3840×2160**. Each 4K input used BGRA rows of 15,360 bytes.
These are local regression measurements for #7 and #45.

[Results and SHA-256 receipts](../benchmarks/results/macos_metal_20261228.json)
cover clean commit `c40761c08c0f94d2ee0a9fa33b27e655fef0cec6`, tree
`8ba3c8668e9ed4bdd2122a2f53067ac06395cec6`. The standalone benchmark build
passed 270/270 Release tests with no skips. The host ran macOS 26.5.2 arm64,
AppleClang 21.0.0.21000101, CMake 3.31.5 and Ninja with 16 GiB of shared
memory. Low Power Mode was off. The OS reported no recorded thermal or
performance warnings in 18 observations before and after the nine runs.
No temperature or wattage data was collected.

### Complete serial encode

All times in these tables are milliseconds. First is the mean of frame zero
across three trials per scenario, after constructing the encoders. Warm
statistics pool the other observations after excluding frames 0 through 3
of each trial. The median uses the middle pair for even counts. The p95 is
nearest rank. FPS is 1,000 divided by warm mean latency. Multiply by 8.2944
for megapixels per second. Input generation and the separate SHA-256
receipts are outside each timed encode.

| Input | Warm n | First | Mean | Min | p50 | p95 | Max | FPS | MP/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 · flat mid-gray | 84 | 37.48 | 25.82 | 23.91 | 26.04 | 26.88 | 27.99 | 38.72 | 321.20 |
| 6 · horizontal gradient | 84 | 30.34 | 19.33 | 16.48 | 19.09 | 21.49 | 25.99 | 51.73 | 429.07 |
| 7 · deterministic noise | 84 | 30.87 | 19.59 | 16.63 | 19.23 | 21.44 | 47.20 | 51.06 | 423.49 |
| 8 · 11-pattern cycle | 36 | 36.09 | 23.12 | 15.94 | 22.85 | 27.09 | 48.48 | 43.26 | 358.78 |

### Host and GPU time

The first nine time columns sum to the warm mean apart from rounding.
Each serial frame used one active upload, one command buffer and one wait.
The writer borrowed the bands, so no download copies were counted.
Readback measures the host setup for those views. Each scenario allocated
42 workspace buffers at first use and zero after that. Warm allocation
time was zero. **GPU batch** uses device timestamps and overlaps the wait.
It is excluded from the sum.

| Input | Upload | Submit | Wait | Readback | Quant | Hash | Pack | Framing | Other | GPU batch |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.683 | 0.052 | 4.183 | 0.006 | 0.162 | 2.779 | 17.895 | 0.054 | 0.011 | 3.660 |
| 6 | 0.691 | 0.052 | 4.190 | 0.005 | 0.000 | 0.702 | 13.609 | 0.070 | 0.012 | 3.662 |
| 7 | 0.832 | 0.056 | 4.511 | 0.005 | 0.000 | 0.725 | 12.821 | 0.620 | 0.015 | 3.871 |
| 8 | 0.697 | 0.053 | 4.383 | 0.006 | 0.074 | 1.648 | 16.019 | 0.223 | 0.016 | 3.835 |

Pack is the writer's `entropy_ms` wall clock. It was the largest measured
host interval on each input. The [writer](../src/core/filmscan3_encoder.cpp)
also quantizes and hashes highpass bands inside parallel packing jobs.
Quant and Hash in the table cover only work timed separately. A zero in
Quant therefore does not imply skipped quantization. These timings cannot
isolate the cost of VLC alone.

Two warm serial UHD calls exceeded 35 ms. In trial 2, noise frame 23 took
47.20 ms including 10.80 ms of upload and 13.02 ms waiting. Its GPU batch
lasted 4.07 ms. In trial 3, cycle frame 9 took 48.48 ms including 43.18 ms
of host packing. Both measurements remain in the reported distribution.
The counters do not identify a root cause for those outliers.

### CPU, diagnostics and overlap controls

The default CPU comparison uses NEON CG709. Serial execution alternates
which encoder runs first. Hash-off is a separate serial Metal diagnostic
control. It retained every packet byte. It omits the 30 diagnostic hashes
and is outside the headline numbers.

| Input | CPU mean | CPU p50 | CPU p95 | CPU FPS | Hash-off mean | Slot mean | Fill | Tail |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 29.26 | 29.19 | 29.82 | 34.17 | 8.41 | 21.03 | 16.24 | 20.96 |
| 6 | 22.64 | 22.67 | 24.83 | 44.16 | 8.19 | 14.38 | 16.14 | 13.24 |
| 7 | 22.55 | 22.31 | 24.31 | 44.35 | 11.77 | 14.19 | 17.61 | 13.43 |
| 8 | 25.50 | 25.87 | 29.92 | 39.22 | 9.60 | 16.94 | 16.12 | 21.03 |

Overlap reports the time for a slot that can pack one frame while the GPU
processes another. Fill is recorded once per trial and scenario. The slot
means exclude the first four slots and the final drain, leaving 81 samples
per input for scenarios 5–7 and 33 for scenario 8. The tail column gives the
mean final drain. Neither slot time nor its reciprocal is an end-to-end
single-frame latency measurement. The scheduler pulls inputs outside the
timed slots.

| Peak bytes across each mode | Process RSS | Device allocation | Largest single workspace |
| --- | ---: | ---: | ---: |
| Serial, default full run | 498,647,040 | 127,172,608 | 126,489,600 |
| Serial, 4K hash-off | 496,713,728 | 127,172,608 | 126,489,600 |
| Overlap, 4K | 1,625,276,416 | 253,952,000 | 126,489,600 |

The overlap benchmark retains both packet sequences and uses two GPU
slots. RSS covers the whole process. Device allocation is sampled from
Metal. The largest workspace is a per-slot counter. These numbers share
physical memory and cannot be summed.

For context, the [Windows MSVC reference](../benchmarks/results/reference_windows_msvc.json)
records 21.8373 FPS, 181.127 MP/s, 44.7897 ms mean (42.0681–49.1660 ms)
and 240,435,200 bytes peak memory across 25 UHD frames. Its encoder, host,
inputs and timing method differ. No cross-platform speedup or product
performance guarantee follows from this comparison.

### Reproduce this measurement

Use the pinned revision in a fresh checkout. Run one process at a time
with the GPU free of other validation work. The three trial orders were
serial, overlap, off / overlap, off, serial / off, serial, overlap.

```sh
set -eu
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
out=$(mktemp -d)
for run in serial-1 overlap-1 off-1 overlap-2 off-2 serial-2 off-3 serial-3 overlap-3; do
  case "$run" in
    serial-*) set -- ;;
    overlap-*) set -- --4k-only --pipeline ;;
    off-*) set -- --4k-only --coefficient-hash off ;;
  esac
  build/benchmark_codec "$@" > "$out/$run.json"
done
```

Each JSON must report `packet_equality: PASS`. Verify matching frame indices,
input and packet SHA-256, byte counts and limiter values by scenario across
all trials. The ordered digests in the receipt hash the concatenated
**binary** SHA-256 values of each scenario in frame order, including warmup.
The nine full report hashes identify these runs and include variable timings.
The test generator uses seed `0x1337BEEF`. The first three 4K scenarios each
use 32 frames. Scenario 8 cycles through the 11 patterns over 16 frames.
No 8K measurement or throughput projection is included.

## Historical P5 report

The sections below preserve the earlier P5 results and their original
limits. The [newer SDK comparison](https://github.com/louis-0hrs/HyperCine/issues/45#issuecomment-8163822366)
covers the archived first 4K frame of each profile separately. It supplies
no multi-frame 4K SDK qualification.

### Test configuration

| item | value |
|---|---|
| Hardware | Apple M2 Pro, arm64 |
| OS | macOS 26.5.2 (build 25F84) |
| Source / provenance | `ab47a47` is the tested 4K encoder parent; the genuine 4K benchmark source is in PR #251 (initial correction head `4a684084`). The exact local measurement commit must be recorded separately before production performance qualification |
| Compiler | Apple clang 21.0.0 (clang-2100.1.1.101) |
| CMake | 3.31.5 |
| Build | Release, `-DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_BUILD_UPSTREAM=OFF` |
| FFmpeg | pinned local binary (not from PATH); version recorded by the gate at run time |
| Frame source | synthetic BGRA, deterministic generator inside `benchmark_codec` |

Reproduce:

```
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DCMAKE_OSX_ARCHITECTURES=arm64
cmake --build build --parallel 6
ctest --test-dir build
./build/benchmark_codec > bench.json
```

### Test suite

```
ctest --test-dir build
100% tests passed, 0 tests failed out of 64
```

Zero skips. The two 4K gates individually:

| test | time | result |
|---|---|---|
| `filmscan3_metal_4k_encoder` | 8.44 s | PASS |
| `filmscan3_metal_4k_ffmpeg_gate` | 2.77 s | PASS |

`packet_equality` is reported by the benchmark itself: **PASS** — CPU and Metal
produce byte-identical packets for every frame in the run.

### Correction to the first version of this report

The first version of this document called scenario 2 the 4K case. It was not.
`benchmarks/benchmark_metal_p2.cpp` allocated `1920*1080*4` and passed `7680` as
the stride for every scenario, so **all** earlier timings were 1080p. The label
was wrong, not the measurement.

Fixed by adding real 4K scenarios and recording the geometry in every JSON
record, so a number can no longer be read as 4K without its width and height
next to it. The stale 1080p figures quoted earlier in this file are withdrawn.

Scenario 2 had also been labelled "4K" because its sample was large; it is a
1080p frame with a high-detail pattern, which is why it is the slowest 1080p
case.

### Timing (steady state: first 4 frames of each scenario discarded)

Real M2 Pro, arm64, Release. Geometry is read from the JSON, not assumed.

| scenario | geometry | frames | CPU median | CPU p95 | CPU worst | Metal median | Metal p95 | Metal worst |
|---|---|---|---|---|---|---|---|---|
| 0 | 1920x1080 | 28 | 27.21 ms | 27.28 | 28.73 | 19.76 ms | 20.00 | 21.17 |
| 1 | 1920x1080 | 28 | 29.04 ms | 29.07 | 29.12 | 21.60 ms | 21.80 | 21.87 |
| 2 | 1920x1080 | 28 | 45.91 ms | 45.95 | 45.97 | 38.68 ms | 38.70 | 38.73 |
| **5** | **3840x2160** | 28 | **108.70 ms** | 108.82 | 109.25 | **76.13 ms** | 76.28 | 76.40 |
| **6** | **3840x2160** | 28 | **113.16 ms** | 113.27 | 113.35 | **79.48 ms** | 80.02 | 80.04 |
| **7** | **3840x2160** | 28 | **184.43 ms** | 184.57 | 184.65 | **151.86 ms** | 152.01 | 152.39 |

`packet_equality: PASS` for every frame, at both geometries.

At real 4K, Metal is **32.6 ms faster per frame** than the CPU path (scenario 5,
median) — about 30 % of CPU time, against roughly 27 % at 1080p. The advantage
does not grow with resolution the way a GPU-bound pipeline would.

Scenario 8 (16 frames, mixed patterns) is not shown as a row: it mixes patterns
within one geometry, so its p95 reflects pattern changes, not a slowdown.

### Stage timings — real 4K scenario, **two different encoders**

The benchmark executes **two independent encodes** on the same input. `CpuMeter` instruments the standalone scalar CPU reference; `MetalTiming` records the Metal frontend plus shared host quantization/entropy work. **Do not add CPU reference conversion/wavelet to the Metal encode time.** GPU batch execution is included within the command-buffer wait rather than being an extra serial stage.

Measured on this machine, scenario 5 (3840x2160), 28 steady-state frames with the
first 4 discarded. Read from the JSON, not transcribed:

| Reported measurement | Median | Actually belongs to |
| --- | ---: | --- |
| Input upload | 0.71 ms | Metal transfer |
| Submit | 0.04 ms | Metal submit |
| GPU wait | 4.66 ms | Metal command-buffer wait (includes device GPU execution) |
| GPU batch execution | 3.97 ms | Subset of the wait, **not additive** |
| Band readback | 0.91 ms | Metal transfer |
| Quantization | 19.48 ms | Shared CPU writer processing Metal frontend output |
| Coefficient hashing | 42.70 ms | Shared CPU writer processing Metal frontend output |
| Entropy | 6.99 ms | Shared CPU writer processing Metal frontend output |
| Framing | 0.67 ms | Shared CPU writer, derived timing |
| CPU reference conversion | 19.70 ms | **Separate scalar CPU encoder, not Metal** |
| CPU reference wavelet | 19.07 ms | **Separate scalar CPU encoder, not Metal** |

Additivity check, because a stage table that does not add up is worse than no
table: the Metal-side terms plus the shared writer sum to **76.16 ms** against a
measured full Metal median of **76.19 ms** (difference 0.03 ms). `batch_gpu_ms`
(3.97) sits inside `wait_ms` (4.66), leaving 0.69 ms — so it must not be added a
second time.

`color_gpu_ms` and `wavelet_gpu_ms` remain zero in this reporting mode while
`batch_gpu_ms` measures device time. Zero per-stage GPU counters do not mean the
GPU was idle. Entropy varies strongly by content and must not be generalised from
one synthetic sample.

For this particular 4K pattern, hashing and quantization together are far more expensive than the GPU batch. Entropy runtime varies strongly by content and must not be generalized from one synthetic sample.

### Memory

| item | 1080p | real 4K |
|---|---|---|
| process peak RSS | 100.6 MiB | 345.2 MiB |
| Metal peak buffer | 30.2 MiB | 120.6 MiB |
| device allocated | 30.7 MiB | 121.3 MiB |
| buffer allocations, cold frame | 42 | 42 |
| buffer allocations, steady state | 0 | 0 |
| readbacks per frame | 30 | 30 |

Peak RSS is a **process-wide maximum across sequential benchmark scenarios**, not a directly measured per-session allocation and not evidence that both geometry workspaces were simultaneously resident. The per-geometry Metal buffer counters are more useful for comparing session footprint. The reported warm-path allocation counter is zero at both geometries.

#### Workspace replacement and admission — recorded from an M2 Pro receipt, 2026-12-23

The rows above stay as published. This subsection only adds the later workspace-admission receipt. It does not replace those benchmark figures, and it was not re-measured for this documentation change.

Source: native receipt on [PR #719, comment 7988637393](https://github.com/louis-0hrs/HyperCine/pull/719#issuecomment-7988637393), transcribed below. That receipt names head `a0b260910caf956e8ed45798c8dadbe12766482b`, tree `e9d48b024ce3b1e5d70c794cf85e5575ed295270`, base S2 `715a63c128f1a9d270ddcb5e576eb2f5ab2e0baa`, host Apple M2 Pro, macOS 26.5.2, Apple clang 21.0.0, CMake 3.31.5. Test in the receipt: `filmscan3_metal_workspace` 1/1 PASS, 1.21 s, `checks=150 failures=0`. The same comment is the only source of the numbers; this checkout did not run Metal.

Quoted from that comment:

- Device facts: `maxBufferLength=9534832640 recommendedMaxWorkingSetSize=12713115648 physicalMemory=17179869184 currentAllocatedSize=393216 os_proc_available_memory=0`. `os_proc_available_memory` is not available on this OS (0); the `physicalMemory` fallback is the shared-memory guard.
- COLD 1080p: 42 buffers, resident 31,622,400, largest 8,294,400; COLD 4K: 42 buffers, resident 126,489,600, largest 33,177,600.
- WARM 1080p: 0 buffer allocations over 4 frames.
- OVERLAP 1080p→4K = 158,112,000 (peak 158,112,000), device_allocated 158,973,952, delta 126,779,392, generation 2; 4K→1080p = 158,112,000.
- REFUSED aggregated-budget: 1080p warm, budget 140,000,000, 4K refused before any allocation; REFUSED maxBufferLength: injected largest−1 = 33,177,599, 4K refused before the first allocation; REFUSED shared-memory: injected available−1 = 126,489,599, 4K refused before the first allocation.
- REFUSED 8K/12K/17K before any Metal buffer: buffers 42, device_current_allocated 32,194,560 unchanged. SELECTION: Metal session budget 140,000,000 bound before `FrontendAccess::Use`; 1080p admitted, 4K switch refused.
- REFUSED budget on the switch: 1080p pyramid and packet stay identical, generation 1, buffers 42. REFUSED mid-Prepare allocation failure after 5 buffers: old 1080p workspace kept, generation 1.
- PASS 4K replacement after the cleared seam: 42 new buffers, overlap 158,112,000. PASS encode state after a refused replacement: `frame_index=1 limiter=9 previous_sample_bytes=4899768`, packet equal.
- Process peak RSS at end: 364,150,784 bytes.

`os_proc_available_memory=0` is the receipt's statement that the call is unavailable on that OS, so the shared-memory guard falls back to `physicalMemory`. `currentAllocatedSize=393216` is the device fact at the start of the run. `device_current_allocated 32,194,560` is a later reading, after 8K/12K/17K were refused, and is not the same counter. `device_allocated 158,973,952` and `delta 126,779,392` are the receipt's replacement counters for the 1080p→4K overlap (peak equal to that overlap, generation 2). They are recorded as reported; this note does not treat them as an exact session-sum proof. Process peak RSS `364,150,784` is the end of `filmscan3_metal_workspace` in that receipt, not the benchmark peak-RSS row above.

8K, 12K and 17K were refused before any Metal buffer (existing buffer count 42 unchanged). That refusal is not support for 8K, 12K or 17K. No CUDA, Vulkan, x86 or Windows result is claimed from this receipt, and it is not a product qualification or original-SDK parity claim. Machine-readable copy: [`docs/validation/metal-4k-workspace-20261223.json`](validation/metal-4k-workspace-20261223.json).

### External decoder

The **historical** `filmscan3_metal_4k_ffmpeg_gate` invoked the **CPU** `hypercine_encode_filmscan3` tool and verified a 3840×2160 `yuv422p10le` FFmpeg decode. Those historical results are *not* GPU-required Metal decode evidence. Independent native M2 Pro CPU/Metal full-packet equality and FFmpeg decodes were reported separately for merged #248. Preserve that distinction.

The [mandatory Metal decode-gate correction](validation/metal-4k-decode-gate.md) replaces that CPU-only registration with audited Metal output, independent CPU full-packet/state comparison, and 16 actual 4K FFmpeg decodes per backend. Historical timings and test counts above are not retroactively attributed to the corrected gate.

### Limits of the original report

- The original run had no 4K SDK packet available. It established CPU/Metal
  equality and compatibility smoke coverage for those inputs.
- The 4K sample is synthetic. Real sensor footage with different noise
  characteristics could produce larger packets and different entropy timings.
- Per-stage GPU timing is unavailable in this build (see above).
- Only one Metal device and one encoder instance were used for these numbers.
  Two-session behaviour is M4 scope.
- 8K and above are out of scope and refused by geometry validation; see
  `docs/CAPABILITY_8K_17K_AUDIT.md`.

### Original verdict

The 4K Metal path was reported CPU-packet-identical and independently decodable on a real M2 Pro. For the measured 4K benchmark patterns, the host-side **coefficient hashing and quantization** account for much of the runtime; these are separate from GPU batch timing and from the scalar reference encoder. These numbers do not establish a production performance guarantee or original GoPro 4K packet parity.
