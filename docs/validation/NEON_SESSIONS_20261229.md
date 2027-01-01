<!-- Copyright (c) 2026 HyperCine Contributors. MIT OR Apache-2.0. -->
# Apple Silicon CPU session measurements · 2026-12-29

For [#65](https://github.com/louis-0hrs/HyperCine/issues/65), all six quality
profiles produced matching packets at 1920×1080 and 3840×2160. The comparison
selects scalar or NEON for **both** CG709 and forward wavelets. The shared
arm64 block quantizer uses NEON on both paths. Both use the same host writer.
No change to the default dispatch policy or production codec is involved.

## Scope and method

- Codec source `6bf75e2ba50d20efe3f81acffce8ffce4e281085` plus the two
  benchmark sources fingerprinted below. Measurements precede the documentation
  commit. macOS 26.5.2 arm64, Apple M2 Pro, 6 performance and 4 efficiency
  cores, 16 GiB, AppleClang 21.0.0.21000101, CMake 3.31.5, Ninja Release.
  macOS controlled clocks and power. Frequency and package power were unavailable.
- One caller, default internal workers including up to eight dense pack workers.
  No affinity, forced single-thread comparison, power measurement or throughput
  claim for other systems. Each session retains its state through four warmups
  and 32 measured pictures. Each process runs all 12 geometry/profile pairs.
- Input uses `GeneratePhase3AFrame`, seed `0x1337beef`, frame indices 0–35,
  stride `4 * width + 32`. Patterns cycle through mid-gray, horizontal gradient,
  high-detail synthetic photograph and deterministic noise. Each pattern sees
  each of the four modes in each timing position twice during measurement.
- Steady-clock nanoseconds bracket one synchronous BGRA `Encode`, including
  conversion, wavelets, quantization, selected diagnostics, entropy, framing
  and state update. Setup, generation, equality checks and serialization are
  outside the timer. The caller checks 27 wavelet dispatches to the requested
  ISA and zero to the other ISA on every call. CG709 is explicitly bound by
  `CpuFrontend`. Only wavelets have a per-call dispatch counter.
- Full hashing is the default. Both full sessions must report Full and agree
  in all 30 coefficient slots. Diagnostic-off sessions must report
  DiagnosticOff with nonzero markers. All four must agree on every packet
  byte, quant and scale tables, frame state and committed next state.
  A failed comparison suppresses the timing report.

## Observations

Three native processes each performed 1,728 encodes, of which 1,536 were
timed. The [pooled CSV](../../benchmarks/results/macos_neon_sessions_20261229.csv)
has 96 durations per combination. FPS is frames divided by summed encode
seconds. MPix/s uses active geometry. Latencies are in ms, with midpoint
median and nearest-rank p95. Maximum process RSS was 661,585,920 bytes across
all modes. Each `getrusage` peak matched the corresponding `time -l` result.
All samples are included. The longest CPU session call was a 121.872 ms
UHD FilmScan 2 scalar full encode. The experiment sets no latency threshold.

| Width | Profile | Scalar full FPS | NEON full FPS | Scalar off FPS | NEON off FPS |
|---:|:---|---:|---:|---:|---:|
| 1920 | low | 64.91 | 135.06 | 80.50 | 229.14 |
| 1920 | medium | 65.51 | 132.28 | 81.91 | 226.18 |
| 1920 | high | 65.97 | 134.13 | 83.01 | 231.06 |
| 1920 | filmscan1 | 66.59 | 137.88 | 84.12 | 241.21 |
| 1920 | filmscan2 | 67.07 | 138.82 | 84.59 | 245.08 |
| 1920 | filmscan3 | 66.62 | 138.79 | 84.13 | 244.22 |
| 3840 | low | 17.30 | 40.84 | 21.44 | 71.81 |
| 3840 | medium | 17.38 | 40.40 | 21.32 | 70.91 |
| 3840 | high | 17.40 | 41.83 | 21.66 | 74.24 |
| 3840 | filmscan1 | 17.63 | 42.14 | 21.69 | 75.57 |
| 3840 | filmscan2 | 17.34 | 42.12 | 21.77 | 75.88 |
| 3840 | filmscan3 | 17.70 | 42.31 | 21.80 | 76.29 |

All three processes emitted identical packet traces. Each CSV trace digest
is SHA-256 over 36 concatenated lowercase, zero-padded 16-digit ASCII packet
FNV-1a fingerprints, including warmup. The digest over all 432 fingerprints
in output order was `2bd01fd6e3b35fa393cc5bf14b2309c781e5e211d6df9665424563f3b5387d30`.
These fingerprints support replay. The actual equality check compares bytes
in memory before reporting. This comparison shares a codec and cannot establish
independent decoder, original SDK or application compatibility.

## Separate FilmScan 3 control

The unchanged Metal `benchmark_codec` ran in serial mode with its own nine
scenarios, CPU NEON CG709 and default wavelets. Invocations used full, off,
off, full, full, off in that order. All 2,064 CPU/Metal pairs matched, with
identical input and packet SHA-256 sequences, sizes and limiter values across
invocations. The table retains all frames including startup, 696 at 1080p and
336 at UHD per hash mode. Peak process RSS was 492,650,496 bytes for full
and 497,041,408 for off. Timing boundaries and picture mixes differ from
the CPU sessions above.

| Width | Hash | Path | FPS | MPix/s | Min ms | Median ms | Mean ms | p95 ms | Max ms |
|---:|:---|:---|---:|---:|---:|---:|---:|---:|---:|
| 1920 | full | cpu | 129.224 | 267.959 | 5.160 | 7.218 | 7.739 | 9.884 | 14.188 |
| 1920 | full | metal | 138.282 | 286.741 | 4.050 | 6.758 | 7.232 | 9.497 | 14.823 |
| 3840 | full | cpu | 39.798 | 330.102 | 18.424 | 22.947 | 25.127 | 29.530 | 95.664 |
| 3840 | full | metal | 45.814 | 379.997 | 13.909 | 20.378 | 21.828 | 27.122 | 35.601 |
| 1920 | off | cpu | 251.219 | 520.927 | 2.987 | 3.901 | 3.981 | 4.920 | 5.438 |
| 1920 | off | metal | 286.026 | 593.103 | 1.919 | 3.305 | 3.496 | 4.688 | 8.334 |
| 3840 | off | cpu | 78.004 | 646.996 | 10.224 | 12.150 | 12.820 | 15.734 | 24.517 |
| 3840 | off | metal | 103.359 | 857.298 | 5.575 | 8.927 | 9.675 | 13.708 | 22.274 |

Two full-hash CPU outliers occurred in UHD noise scenario 7. Frame 3 took
94.329, 21.721 and 21.692 ms in successive runs. Frame 15 took 21.466,
95.664 and 22.160 ms. Neither spike repeated at the same frame. The cause
is unresolved, and both are included above.

The [historical Windows SDK baseline](../../benchmarks/results/reference_windows_msvc.json)
records 77.6958 FPS at 1080p and 21.8373 FPS at UHD on a Ryzen 9 7940HS
with MSVC 19.44. The hardware, encoder, input set, frame counts and timing
boundaries differ, so a cross-platform speed ratio would be misleading.

## Reproduction on a Metal-capable arm64 Mac

```sh
set -e
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_ENABLE_OPENCL=OFF \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 4
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64
out=$(mktemp -d)
for i in 1 2 3
do
  build/benchmark_neon_wavelet --sessions > "$out/cpu-$i.json"
done
python3 -B tests/test_neon_session_report.py "$out"/cpu-*.json > "$out/pooled.csv"
i=0
for mode in full off off full full off
do
  i=$((i + 1))
  build/benchmark_codec --coefficient-hash "$mode" > "$out/control-$i.json"
done
```

The standalone gate requires FFmpeg (7.0 here). For the CPU-only experiment
Metal may be disabled and the separate control omitted. Calling
`benchmark_neon_wavelet` without arguments still returns the four legacy
rows. A misspelled option fails. The report reader rejects legacy input,
duplicate keys, incomplete matrices, wrong dispatch counts, invalid timings
and inconsistent traces. Local checks rejected seven C++ mutations and
26 malformed reports under both standard and optimized Python 3.9.6.

The strict Release run passed 275/275 with zero skips in 393.03 s.
A separate CPU-only RelWithDebInfo build with ASan and UBSan passed 13/13
ISA, NEON, SIMD and CG709 tests. Its 1,728 session encodes produced the same
432 packet fingerprints. Leak detection was disabled and sanitizer timings
are excluded. The benchmark translation unit also compiled for macOS
x86_64. Only the arm64 binary ran.

| SHA-256 | Input or output |
|:---|:---|
| `6a47a51bcfc886f7bfe5ee3983f2443f26148b6c3c017d65432f5d701e2b3500` | `benchmarks/benchmark_neon_wavelet.cpp` |
| `b727cf1834efeb49d6c6830b5e34fe65d2137fb326891962817fca261485a28b` | `benchmarks/benchmark_neon_sessions.h` |
| `38a3ed641fd671bf58e09c3b8a4fdff76971225e92db28e72bd4ac0ca49a9420` | Release session executable |
| `35b1a4b881c76b7faf247645189efa482230008c59f23f4448e65571605660ff` | Release control executable |
| `6dc48406f3fc12ecbe27f939d25430896976a7588d7261a0c5452b03003f03fe` | CPU report 1 |
| `eb1aae711ec97170a2d4e0b70cf7d58837c42a4236fc589a9241b331932c3ba0` | CPU report 2 |
| `dfebce22040293cd22f199959e761cb3fbb1bce2fbdac65fd1c03bcb2d45a6fc` | CPU report 3 |
| `3eac0fce162464f5b121d2216a171ec21b9964f0b4479d06ce791d0866bbbeda` | Pooled CSV |
| `009acde481e719dd9faf115f56054f3ead4e233ad03f1ec5ab4dd1e18b68a744` | Release JUnit |
| `66c68ba4bbac45105318b7fbeff96aa57a434d1d0780d58e561d5e72d154353e` | CPU sanitizer report |

Only aggregate observations are published. Raw timing logs stay outside
the repository. Timings and executable digests can vary between builds.
