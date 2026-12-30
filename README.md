# HyperCine

[![CPU reference CI](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-cpu.yml/badge.svg)](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-cpu.yml) [![SDK-free standalone CI](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-standalone.yml/badge.svg)](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-standalone.yml) [![Privacy guard](https://github.com/louis-0hrs/HyperCine/actions/workflows/privacy-guard.yml/badge.svg)](https://github.com/louis-0hrs/HyperCine/actions/workflows/privacy-guard.yml)

**Alpha · 30 December 2026** · [Build and test](#build-and-test) · [Compatibility](docs/COMPATIBILITY.md) · [Benchmark database](benchmarks/public/README.md)

HyperCine is a C++17 wavelet video codec project for editing workflows. The goal is to encode and decode standardized SMPTE VC-5, exchange legacy CineForm packets with GoPro tools in both directions, and measure how much picture detail survives repeated edits.

**Today you can encode legacy `CFHD` and decode a limited subset on the CPU.** The SDK-free implementation includes a stateful encoder and an opt-in native decoder. A separate Windows CUDA encoder uses the frozen GoPro SDK. The two wire formats, legacy CFHD and standardized VC-5, have distinct [acceptance criteria](docs/VALIDATION_CONTRACT.md).

## Technical scope

The CFHD paths below target progressive YUV 4:2:2 at 10-bit codec precision, one picture per GOP. The **six quality settings** are Low, Medium, High, FilmScan 1, FilmScan 2 and FilmScan 3. Qualification applies only to the inputs, hardware and checks in each linked report.

| Wire format | Backend | Implemented scope | Evidence and limits |
| --- | --- | --- | --- |
| CFHD | SDK-free CPU encoder | Six stateful qualities in [scalar sessions](docs/ENCODER_PROFILE_SESSIONS.md). Fixed FS3-Q2 remains separate. | [Packet and rate-control tests](docs/P6_SIX_PROFILES_46.md) and [Arm NEON comparisons](docs/validation/NEON_SESSIONS_20261229.md) cover selected sequences. |
| CFHD | SDK-free CPU decoder | Explicit `CpuHost` output at Full, Half, Quarter or Eighth | [Full picture tests](docs/validation/CPU_HOST_PICTURE.md) and [reduced picture tests](docs/validation/CPU_HOST_REDUCED.md) cover a bounded spatial profile. |
| CFHD | Windows CUDA with SDK | BGRA8 input, [six qualities](docs/CUDA_QUALITY_PROFILES.md) in the typed API | The [historical throughput benchmark](#phase-3a2c-canonical-results) covers FilmScan 3 only. |
| CFHD | SDK-free CUDA and Metal | Experimental [CUDA](docs/ENCODER_CUDA_SESSIONS.md) and [Metal](docs/ENCODER_METAL_SESSIONS.md) sessions admit BGRA8 at FilmScan 3 on selected geometries. | [Metal native-plane tests](docs/validation/metal-logs/2026-12-30-native-planes.md) exercise six qualities through 4K UHD. Sessions still reject native planes. |
| CFHD | SDK-free OpenCL | Experimental [color and wavelet stages](docs/OPENCL_FRONTEND.md) | [96 of 96 packets matched on M2 Pro](docs/validation/OPENCL_APPLE_20261229.md) using a shared host writer. |
| CFHD | SDK-free Vulkan | Experimental [packet parity tests](tests/test_vulkan_packet_parity.cpp) | [S23 diagnostic checks](tests/test_vulkan_s23_diagnostic_privacy.py) run separately from opt-in physical NVIDIA A2 qualification. |
| VC-5 | Inspection tools | [Report verification](docs/validation/VC5_INSPECTOR_303.md) checks recorded evidence against packet bytes. | VC-5 encoding and decoding are planned. Conformance still requires qualified reference vectors. |

The [roadmap](https://github.com/louis-0hrs/HyperCine/issues/382) starts with ST 2073 parts 1, 3 and 4. Parts 5, 6 and 7 follow separately, as does MXF wrapping. A complete GPU decoder, general 4:4:4:4 support and certified editor integration remain outside this Alpha's qualified scope.

## Native decoding and generation quality

Select `DecodeBackend::CpuHost` explicitly in the [decoder API](include/hypercine/decoder.h) and request `HostYUV422P10` with `TopDown`, `BT709`, `VideoSystems` and `Automatic`. The default device backend has no automatic CPU fallback. The CPU path accepts a subset of progressive spatial CFHD with codebook 17 and raw lowpass data. Its limits of 1920×1088 coded pixels and 32 MiB per packet also apply to reduced output. Reduced decoding stops at a wavelet level and leaves skipped entropy data unverified.

[What happens after 50 encodes?](docs/validation/ISSUE383_CPU_HOST_GENERATIONS_20261229.md) The Windows study tested five 128×64 patterns at six qualities. Each generation fed the previous Full CPU decode into a fresh HyperCine scalar encoder. Six flat fields stayed exact. Six checkerboards lost detail on the first pass and then stabilized. Eleven cases entered longer cycles and seven produced 50 distinct pictures. These results rule out a general lossless re-encoding claim.

Packet parity, independent pixel checks on the same packet and generation drift answer different questions. The pinned GoPro SDK checks legacy interoperability. FFmpeg serves only as a smoke test and compatibility candidate. [Decoder reproducibility](https://github.com/louis-0hrs/HyperCine/issues/120) and [application interoperability](https://github.com/louis-0hrs/HyperCine/issues/381) have separate gates.

## Build and test

### SDK-free CPU build

Start with CMake 3.25+, a C++17 compiler and Python 3. The [standalone CI guide](ci/STANDALONE.md) lists the extra tools for strict external decode checks. The final command writes one synthetic CFHD sample with a single-configuration Unix build.

```sh
cmake -S . -B build-standalone -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF
cmake --build build-standalone --config Release --parallel 2
ctest --test-dir build-standalone -C Release --output-on-failure
./build-standalone/hypercine_encode_smoke gradient gradient.cfhd
```

### Windows builds with the frozen SDK

Use Visual Studio 2022 on Windows x64. CUDA also needs the CUDA 12.x toolkit and a compatible NVIDIA driver. Disabling both `HYPERCINE_BUILD_UPSTREAM` and `HYPERCINE_BUILD_STANDALONE` leaves a reduced test suite. Outside standalone mode, CUDA requires the SDK.

<details>
<summary>CPU reference, CUDA and sanitizer commands</summary>

### CPU-only reference build

Builds the upstream SDK (`CFHDCodecStatic`) and HyperCine reference wrappers without CUDA.

```powershell
cmake -B build-cpu -S . -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON
cmake --build build-cpu --config Release
ctest --test-dir build-cpu -C Release --output-on-failure
```

### NVIDIA CUDA build

Choose `CMAKE_CUDA_ARCHITECTURES` for the installed GPU (`89` for Ada Lovelace, `86` for an RTX 3080).

```powershell
cmake -B build-release-sm89 -S . -DHYPERCINE_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89 -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON
cmake --build build-release-sm89 --config Release
ctest --test-dir build-release-sm89 -C Release --output-on-failure
```

### CUDA sanitizer checks

```powershell
compute-sanitizer --tool memcheck .\build-release-sm89\tests\Release\test_entropy_capacity.exe
compute-sanitizer --tool memcheck .\build-release-sm89\tests\Release\test_phase3a.exe --quick-sanitize
```

On Windows, Compute Sanitizer may request permission for local `127.0.0.1` IPC through Windows Firewall. No external network access is used.

</details>

## Performance

The [benchmark database](benchmarks/public/README.md) provides the workloads, CSV exports and reproduction checks. Compare results within a workload. The studies below differ in processing stages, timing boundaries and hardware.

### Apple M2 Pro · research encode

On 28 December 2026 the [4K study](benchmarks/public/metal-4k.md) measured **39.216 fps on CPU NEON** and **43.255 fps on Metal** for the same 11-pattern cycle at 3840×2160. The study timed each FilmScan 3 encode from BGRA8 to YUV 4:2:2 to completion before starting the next. Timing included full coefficient hashing and excluded warmup. See the [control runs](benchmarks/public/metal-4k-controls.md). The separate [Tesla M4 kernel study](benchmarks/public/wavelet-kernel.md) measures the forward wavelet alone.

### Phase 3A.2c canonical results

This historical Windows benchmark covers the SDK-backed CUDA encoder at FilmScan 3 with progressive BGRA8 input. It measures a different pipeline from the SDK-free encoder.

**Median frames per second**, across five `ProductionEndToEnd_v2` trials. Parentheses show speedup relative to the original **single-threaded** GoPro SDK encoder.

| Resolution | Upstream CPU | Host pageable (GPU) | Host pinned (GPU) | Device input (GPU) |
| :--- | ---: | ---: | ---: | ---: |
| **1080p** (`1920x1080`) | **63.27** | **450.65** (**7.12×**) | **551.37** (**8.71×**) | **792.82** (**12.53×**) |
| **4K UHD** (`3840x2160`) | **17.52** | **222.56** (**12.71×**) | **290.27** (**16.57×**) | **393.60** (**22.47×**) |
| **8K UHD** (`7680x4320`) | **3.61** | **36.82** (**10.20×**) | **45.74** (**12.67×**) | **93.22** (**25.82×**) |

- **Host pageable** (`HostPageableEndToEnd`) is the host-to-host comparison. It includes staging to pinned memory, upload, GPU processing, compressed download, host CFHD assembly and synchronization.
- **Host pinned** (`HostPinnedApi`) starts with caller-pinned buffers and skips the staging copy.
- **Device input** (`DeviceInput`) starts with GPU-resident frames. File transcoding falls outside this timing window.

The test system used an AMD Ryzen 9 7940HS and a GeForce RTX 4090 Laptop GPU (`sm_89`, 16,375 MiB VRAM) on Windows x64 with CUDA 12.8.61 and MSVC Release. The measurement excludes encoder/context creation, input generation, one-time CUDA Graph capture, and filesystem output. A warmup-aligned stateful equivalence gate checks source-frame sequence, quantizer state, sample sizes, and masked CFHD hashes before canonical results are accepted.

After four warmup frames, the trials timed 1,000 / 300 / 120 frames at 1080p / 4K / 8K respectively. The separate equivalence check compared 24 / 24 / 12 frames, masking only clip GUID, encode date, encode time and timecode. Laptop power and thermal limits affect run-to-run variance.

[Canonical JSON](benchmarks/phase3a2c_release_candidate.json) · [Latency and GPU telemetry](docs/BENCHMARK_DETAILS.md) · [Methodology](docs/PHASE3A1_BENCHMARK_HARDENING.md)

### Reproduce the canonical benchmark

Run from a clean checkout, including `upstream/`. Write fresh results outside the repository. The `--allow-dirty` flag marks exploratory results as `DIRTY`.

```powershell
.\build-release-sm89\benchmarks\Release\benchmark_phase3a1.exe --suite=all --trials=5 --out="$env:TEMP\phase3a2c_release_candidate.json"
```

## Architecture

The [SDK-free writer](docs/ENCODER_PROFILE_SESSIONS.md) keeps rate control, quantization and packet assembly on the host. Metal can run the forward wavelet directly on native planes in its resident buffers. The [six-quality comparison](docs/P6_SIX_PROFILES_46.md#native-metal-profile-comparison-2026-12-28) checked 240 ordered frames each at 1080p and 4K. A separate [state test](docs/validation/metal-logs/2026-12-29-profile-sequences.md) interleaved FilmScan 2 and 3.

HyperCine keeps the [GoPro CineForm SDK](https://github.com/gopro/cineform-sdk) frozen at `11574d0295771edccadd17af14af74a539f924c7` in [`upstream/`](upstream/). All integration and codec changes live outside that directory. HyperCine is independent of GoPro, Inc. and has no GoPro affiliation or endorsement.

[Architecture](docs/ARCHITECTURE.md) · [Upstream policy](docs/UPSTREAM.md) · [Sequence correctness](docs/PHASE3A_SEQUENCE_CORRECTNESS.md) · [Entropy design](docs/ENTROPY.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License and attribution

HyperCine supports open and accessible research. We respectfully disagree with Anthropic’s recent restrictions on independent AI research. Our open-source licensing remains unchanged.

HyperCine is dual-licensed under the [MIT License](LICENSE-MIT) or [Apache License 2.0](LICENSE-APACHE), at your option. See [third-party notices](THIRD_PARTY_NOTICES.md).

Original GoPro CineForm SDK: Copyright © 2017 GoPro, Inc.; original [MIT](upstream/LICENSE.txt) and [Apache 2.0](upstream/LICENSE-APACHE) license texts.

HyperCine additions: Copyright © 2026 HyperCine Contributors.
