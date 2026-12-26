# HyperCine

[![CPU reference CI](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-cpu.yml/badge.svg)](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-cpu.yml)  
[![SDK-free standalone CI](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-standalone.yml/badge.svg)](https://github.com/louis-0hrs/HyperCine/actions/workflows/ci-standalone.yml)  
[![Privacy guard](https://github.com/louis-0hrs/HyperCine/actions/workflows/privacy-guard.yml/badge.svg)](https://github.com/louis-0hrs/HyperCine/actions/workflows/privacy-guard.yml)

**GPU-accelerated CineForm encoding; standards-correct VC-5 encode/decode and bidirectional GoPro compatibility are the development goals.**

HyperCine is an independent C++17 engineering and research project built alongside the open-source [GoPro CineForm SDK](https://github.com/gopro/cineform-sdk). The established accelerated path emits legacy CineForm `CFHD`; that wire format must not be conflated with standardized SMPTE VC-5. GoPro remains an important engineering and interoperability reference, not the sole correctness oracle.

**Stage:** `v0.1.0-alpha` · **CUDA target:** Windows x64 / NVIDIA · **Primary accelerated format:** BGRA8 → CFHD YUV 4:2:2 (10-bit codec precision), FilmScan 3

> [!IMPORTANT]
> HyperCine is **not an official GoPro product** and is not affiliated with or endorsed by GoPro, Inc. The reference SDK in [`upstream/`](upstream/) is frozen at commit `11574d0295771edccadd17af14af74a539f924c7` and remains unmodified. HyperCine's compiler integration, wrappers, and implementation live outside that directory.

[Performance](#performance) · [Technical scope](#technical-scope) · [Architecture](#architecture) · [Build and test](#build-and-test) · [Limitations](#limitations) · [Documentation](#documentation) · [License](#license-and-attribution)

## Project direction and current limits

The [owner-approved direction #382](https://github.com/louis-0hrs/HyperCine/issues/382)
sets three complementary goals: **VC-5 conformance**, **bidirectional GoPro/CFHD
interoperability**, and **measured multigeneration quality**. Universal identity
with the GoPro encoder's packet bytes is not the product definition. Existing
byte-parity tests and benchmark evidence remain intact until a reviewed test
migration provides replacement coverage.

**These are goals, not newly implemented features.** Full VC-5 coverage, a complete
independent decoder and universal editing-application compatibility are not
claimed. Distinct CFHD/VC-5 output modes are planned where their wire syntax
cannot be shared; a GoPro decoder's limitations do not define the VC-5 standard.
The first standards milestone covers parts -1/-3/-4, with -5/-6/-7 explicitly
remaining in the full-essence roadmap. MXF wrapping is a separate milestone.

See the [validation contract](docs/VALIDATION_CONTRACT.md),
[conformance work #303](https://github.com/louis-0hrs/HyperCine/issues/303),
[interoperability work #381](https://github.com/louis-0hrs/HyperCine/issues/381)
and [generation-quality experiment #383](https://github.com/louis-0hrs/HyperCine/issues/383).
No general guarantee of zero additional loss after re-encoding has been
established. Historical SDK samples are retained, not discarded or silently
promoted to independently correct pixel expectations.

## Performance

[**Benchmark database**](benchmarks/public/README.md) · Historical Windows CPU/CUDA and Apple M2 Pro results, with CSV exports, timing boundaries and reproducible checks.

### Phase 3A.2c canonical results

**Median frames per second**, across five `ProductionEndToEnd_v2` trials. Parentheses show speedup relative to the original **single-threaded** GoPro SDK encoder.

| Resolution | Upstream CPU | Host pageable (GPU) | Host pinned (GPU) | Device input (GPU) |
| :--- | ---: | ---: | ---: | ---: |
| **1080p** (`1920x1080`) | **63.27** | **450.65** (**7.12×**) | **551.37** (**8.71×**) | **792.82** (**12.53×**) |
| **4K UHD** (`3840x2160`) | **17.52** | **222.56** (**12.71×**) | **290.27** (**16.57×**) | **393.60** (**22.47×**) |
| **8K UHD** (`7680x4320`) | **3.61** | **36.82** (**10.20×**) | **45.74** (**12.67×**) | **93.22** (**25.82×**) |

**The input paths are not interchangeable.** `HostPageableEndToEnd` is the primary host-to-host benchmark: its timing includes pageable-to-pinned staging, GPU transfers, CUDA processing, compressed D2H transfer, CFHD sample assembly, and synchronization. `HostPinnedApi` omits pageable staging. `DeviceInput` begins with frames already in GPU memory and **must not be presented as file-transcoding throughput**.

**Test platform:** AMD Ryzen 9 7940HS and GeForce RTX 4090 Laptop GPU (`sm_89`, 16,375 MiB VRAM), Windows x64, CUDA 12.8.61, MSVC Release. The measurement excludes encoder/context creation, input generation, one-time CUDA Graph capture, and filesystem output. A warmup-aligned stateful equivalence gate checks source-frame sequence, quantizer state, sample sizes, and masked CFHD hashes before canonical results are accepted.

**Explore the evidence:** [Canonical JSON](benchmarks/phase3a2c_release_candidate.json) · [Complete figures, latency and GPU telemetry](docs/BENCHMARK_DETAILS.md) · [Benchmark methodology and history](docs/PHASE3A1_BENCHMARK_HARDENING.md)

## Technical scope

**NVIDIA CUDA encoding.** The accelerated `Phase3AEncoderContext` processes progressive 8-bit `BGRA` (`CFHD_PIXEL_FORMAT_BGRA`) to CFHD `YUV 4:2:2` (`CFHD_ENCODED_FORMAT_YUV_422`) at **10-bit codec precision**, `FilmScan 3`, `GOP = 1`. Intermediate processing uses wider integer buffers; internal storage width is not the encoded bit depth. It uses a three-level wavelet and stateful dynamic quantization (`Phase3AQuantMode::DynamicUpstreamState`) to match upstream `QuantizationSetQuality` / `FSratelimiter` transitions.

**CPU-only reference.** `-DHYPERCINE_ENABLE_CUDA=OFF` compiles the frozen SDK and HyperCine's C++17 reference wrappers without the CUDA Toolkit. The documented reference configuration was verified on Windows x64 (MSVC 19.44) and configured for [CPU-only CI](.github/workflows/ci-cpu.yml). See the [format compatibility matrix](docs/COMPATIBILITY.md).

**Experimental Apple Silicon work.** A separate SDK-free CPU encoder supports fixed FS3-Q2 and an experimental stateful FilmScan 3 profile. It is **not** part of the CUDA performance comparison. See the [standalone encoder report](docs/MACOS_STANDALONE_ENCODER.md) and [FilmScan 3 validation](docs/MACOS_FILMSCAN3_CPU.md).

## Current SDK-free encoder qualification (October 2026)

The **SDK-free standalone encoder** is a separate, evolving implementation from the
Phase 3A.2c CUDA benchmark path above. Its internal YUV422 p10 GOP1 writer now
supports the six quality settings **Low, Medium, High, FilmScan1, FilmScan2 and
FilmScan3**. This does **not** imply that all six are qualified for every
geometry, frame sequence, CPU/GPU backend or production application. Do not
extrapolate the legacy CUDA benchmark numbers to this standalone writer.

The original GoPro SDK remains a scoped compatibility and regression reference,
not an infallible pixel or standards oracle. The six-quality writer's
rate-control counter was corrected to match the original SDK's overbitrate
enter/hold/leave transitions; an original-SDK 7-frame hysteresis regression is
checked in. Independently indexed private Windows/Linux golden corpora have
been hash-verified, with 480 normalized original-SDK packet comparisons reported
equal across hosts. These checks are **not** a full SMPTE VC-5 conformance
certification. Source-build provenance limitations, additional geometry and
timebase qualification, and independent GPU-required evidence remain open.
Private golden packets are deliberately **not** included in this repository or
the public hosted CI.

- [#46 — SDK oracle and quality qualification](https://github.com/louis-0hrs/HyperCine/issues/46)
  and [#321 — Windows reference corpus](https://github.com/louis-0hrs/HyperCine/issues/321)
  track scoped quality evidence and retained provenance limitations; historical
  compiler recovery is not a prerequisite for independent conformance work.
- [#259 — internal encoder sessions and backends](https://github.com/louis-0hrs/HyperCine/issues/259)
  tracks per-profile CPU/CUDA/Metal admission. A CPU packet match is not
  proof of GPU execution, and GPU/CPU self-consistency is not an SDK oracle.
- [#37 — RGB444 p12](https://github.com/louis-0hrs/HyperCine/issues/37)
  tracks the separate signed pre-quant intermediate reference still needed
  before RGB444 packet bit-identity can be claimed.
- [Internal CUDA session scope and native test instructions](docs/ENCODER_CUDA_SESSIONS.md)
  document experimental backend limits; the existing Phase 3A.2c
  performance figures above remain a **different** pipeline.

For SDK-free tests, use the standalone CMake configuration below. A hosted
GPU-free green workflow does not certify native CUDA/Metal kernels or replay
the private original-SDK golden corpus.

## Architecture

### Frozen upstream, separate implementation

The [GoPro SDK baseline](docs/UPSTREAM.md) is retained as an immutable reference with explicitly qualified uses. Compiler settings, warnings, and workarounds are applied in HyperCine's build and wrapper layers rather than by patching `upstream/`. The overall design is outlined in [Architecture](docs/ARCHITECTURE.md).

### Three input memory contracts

**`HostPageableEndToEnd` — regular host buffers.** Includes pageable-to-pinned staging, H2D DMA, GPU encode, compressed D2H transfer, and host CFHD assembly. This is the primary public performance comparison.

**`HostPinnedApi` — caller-pinned host buffers.** Uses `cudaMallocHost` input and skips the staging copy, but still measures transfers and assembly.

**`DeviceInput` — GPU-resident integration.** Uses `cudaMalloc`-resident BGRA8 input for workflows such as in-VRAM grading or compositing. It measures GPU encode, compressed D2H, and host assembly—not storage read or file transcoding.

### Encoding pipeline

**Frontend and overlap.** Asynchronous H2D transfer and `BgraToYuv` prepare frame `k+1` while frame `k` completes wavelet and entropy work in another slot.

**Wavelet and rate control.** `HyperCine_GpuSlotKickWaveletWithQuant` performs the three-level 2-6 biorthogonal wavelet transform and applies the frame-specific 36-entry `quant[]` table within its kernels. This stage stays outside the entropy CUDA Graph, so per-frame `FSratelimiter` updates require no graph recapture.

**Entropy and CUDA Graphs.** `FusedScanOptimized` processes 27 highpass subbands across four streams with fused run-length, VLC and radix-1024 prefix-scan operations. Its cached `cudaGraphExec_t` replays the graph per frame.

**Error behavior.** Analytical entropy-word capacity bounds and sticky `GpuStageStatus` failure propagation prevent out-of-bounds write assumptions and indefinite waits. See the [entropy design and capacity proof](docs/ENTROPY.md).

## Build and test

**Prerequisites:** Windows 10/11 x64, CMake 3.25+, and Visual Studio 2022 / MSVC 19.30+ with C++17 support. GPU builds also need CUDA Toolkit 12.x+ and a compatible NVIDIA driver. The Apple Silicon standalone target uses a separate configuration.

### CPU-only reference build

Builds the upstream SDK (`CFHDCodecStatic`) and HyperCine reference wrappers without CUDA.

```powershell
cmake -B build-cpu -S . -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON
cmake --build build-cpu --config Release
ctest --test-dir build-cpu -C Release --output-on-failure
```

### Reduced configuration without the original SDK

`-DHYPERCINE_BUILD_UPSTREAM=OFF` is a legitimate configuration, but it is **not** a
way to get the full reference suite: the targets that link the frozen
`CFHDCodecStatic` archive cannot exist. Configure now reports the omission by
name instead of leaving it to a link error, and the remaining SDK-free tests
still run ([#253](https://github.com/louis-0hrs/HyperCine/issues/253)):

```sh
cmake -S . -B build-noupstream -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=OFF \
  -DHYPERCINE_BUILD_TESTS=ON
cmake --build build-noupstream --parallel
ctest --test-dir build-noupstream --output-on-failure
```

A test count from this configuration is a **subset**, never a full-suite figure.
For the complete reference suite use the CPU-only build above.

`-DHYPERCINE_ENABLE_CUDA=ON` together with `-DHYPERCINE_BUILD_UPSTREAM=OFF` is
not a supported pairing outside standalone mode: the CUDA `hypercine_wavelet`
sources still call frozen `CFHD_*` encoder entry points. Configure rejects this
combination explicitly instead of allowing `hypercine_m4_resolution_probe` to
reach unresolved SDK symbols at link time.

### NVIDIA CUDA release build

Choose `CMAKE_CUDA_ARCHITECTURES` for the installed GPU (`89` for Ada Lovelace, `86` for Ampere).

```powershell
cmake -B build-release-sm89 -S . -DHYPERCINE_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89 -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON
cmake --build build-release-sm89 --config Release
ctest --test-dir build-release-sm89 -C Release --output-on-failure
```

### Experimental SDK-free Apple Silicon build

This target does not compile or link the GoPro SDK or CUDA. The fixed FS3-Q2 mode has independent FFmpeg decoder validation at 128×128, 256×256 and 1920×1080. The separate stateful FilmScan 3 profile targets 1920×1080 BGRA8 → YUV422 p10, GOP 1. Consult the [standalone report](docs/MACOS_STANDALONE_ENCODER.md) and [FilmScan 3 report](docs/MACOS_FILMSCAN3_CPU.md) for geometry, validation and decoder limitations.

```sh
cmake -S . -B build-standalone -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF
cmake --build build-standalone --config Release --parallel
ctest --test-dir build-standalone -C Release --output-on-failure
./build-standalone/hypercine_encode_smoke gradient gradient.cfhd
```

### CUDA sanitizer checks

```powershell
compute-sanitizer --tool memcheck .\build-release-sm89\tests\Release\test_entropy_capacity.exe
compute-sanitizer --tool memcheck .\build-release-sm89\tests\Release\test_phase3a.exe --quick-sanitize
```

On Windows, Compute Sanitizer may request permission for local `127.0.0.1` IPC through Windows Firewall. No external network access is used.

### Reproduce the canonical benchmark

`benchmark_phase3a1.exe` requires a clean git worktree (including `upstream/`) for canonical publication. Generate the JSON outside the repository first. `--allow-dirty` is only for exploratory results marked `"publication": "DIRTY"`.

```powershell
# Canonical 5-trial benchmark suite (equivalence + headline + slots + graph) on a clean working tree:
.\build-release-sm89\benchmarks\Release\benchmark_phase3a1.exe --suite=all --trials=5 --out="$env:TEMP\phase3a2c_release_candidate.json"
Copy-Item "$env:TEMP\phase3a2c_release_candidate.json" "benchmarks\phase3a2c_release_candidate.json"

# Exploratory run on a modified working tree (marked "publication": "DIRTY"):
.\build-release-sm89\benchmarks\Release\benchmark_phase3a1.exe --allow-dirty --suite=headline --trials=1 --out="$env:TEMP\phase3a1_tmp.json"
```

## Limitations

The following are the **Phase 3A.2c release-candidate boundaries**, not a claim of compatibility with every codec mode or production editing host.

**CUDA release-candidate platform.** The Phase 3A.2c GPU path targets **Windows x64 + NVIDIA CUDA**. Vulkan is not part of this release. A **separate experimental Apple Metal frontend** exists for the SDK-free standalone encoder, but it is not the Phase 3A.2c CUDA pipeline. The original-SDK CPU reference build is verified on Windows x64 (MSVC 19.44) and in [CPU-only CI](.github/workflows/ci-cpu.yml); the cross-platform [standalone CI](.github/workflows/ci-standalone.yml) tests a different, SDK-free build. Do not conflate those validation scopes.

**Pixel Format & Compression Profile Scope.** The full GPU pipeline (`Phase3AEncoderContext`) currently accelerates 8-bit `BGRA` (`CFHD_PIXEL_FORMAT_BGRA`) $\to$ `YUV 4:2:2` at 10-bit codec precision with wider internal intermediates (`CFHD_ENCODED_FORMAT_YUV_422`) at `FilmScan 3` (`CFHD_ENCODING_QUALITY_FILMSCAN3`), progressive, `GOP = 1`. Other CineForm pixel formats (`v210`, `RG48`, `b64a`, `BYR4` Bayer RAW, `YUV 4:4:4`, alpha channels) fall back to the upstream CPU SDK.

**Encoder-Only GPU Acceleration.** Phase 3A.2c GPU acceleration is implemented for **encoding**, not decoding. Reference verification uses the original GoPro CPU decoder; some test paths limit its worker count via `TAG_CPU_MAX = 1`. Reference-decoder nondeterminism remains under investigation ([#120](https://github.com/louis-0hrs/HyperCine/issues/120)); successful API status alone does not establish identical decoded pixels.

**Research/Engineering API Packaging.** The multi-frame GPU encoder is exposed via internal C++ headers (`include/hypercine/phase3a.h`, `RunPhase3A`) rather than a drop-in DirectShow/QuickTime/VFW system installer or commercial NLE plugin bundle.

**External NLE & FFmpeg Interoperability.** The CUDA release-candidate equivalence gate compares masked bytes (`masked_diff_bytes == 0`) with pristine upstream `CFHD_EncodeSample` and performs upstream decoder checks. Separately, the **SDK-free standalone** workflow runs automated FFmpeg decode validation. Neither constitutes automated Adobe Premiere Pro / DaVinci Resolve import certification or a mandatory FFmpeg compatibility gate for the Phase 3A.2c CUDA output.

**Volatile Clip Metadata in Cross-Handle Comparisons.** In production mode (`deterministic_test_metadata = false`, the default), every encode writes live `TAG_CLIP_GUID`, `TAG_ENCODE_DATE`, `TAG_ENCODE_TIME`, and `TAG_TIMECODE` tags into the `CFHD` header. Cross-handle byte-identity tests mask only those 4 volatile metadata fields (`MaskCfhdVolatileMetadata`).

**Laptop GPU Clock & Thermal Variance.** On mobile GPUs (such as the tested RTX 4090 Laptop GPU), dynamic boost clocks and power/thermal caps (`SwPowerCap`, `SwThermalSlowdown`, or `GpuIdle` clock transitions between trials) introduce run-to-run variance (`~5–11%` stdev at 1080p/4K). All benchmark outputs therefore record 5-trial medians alongside full NVML clock, power, temperature, and throttle telemetry.

The decoder reproducibility and release-gating investigations are tracked separately in [#120](https://github.com/louis-0hrs/HyperCine/issues/120) and [#116](https://github.com/louis-0hrs/HyperCine/issues/116).

## Documentation

**Orientation:** [Validation contract](docs/VALIDATION_CONTRACT.md) · [Architecture](docs/ARCHITECTURE.md) · [Compatibility matrix](docs/COMPATIBILITY.md) · [Upstream provenance and rules](docs/UPSTREAM.md)

**Performance:** [Canonical results in detail](docs/BENCHMARK_DETAILS.md) · [Benchmark methodology and historical comparison](docs/PHASE3A1_BENCHMARK_HARDENING.md) · [Benchmark results guide](benchmarks/results/README.md) · [Optimization opportunities](docs/PHASE3B_PERFORMANCE_OPPORTUNITIES.md)

**Implementation and correctness:** [Sequence correctness](docs/PHASE3A_SEQUENCE_CORRECTNESS.md) · [Entropy](docs/ENTROPY.md) · [CUDA Phase 2D](docs/CUDA_PHASE2D.md) · [Internal CUDA sessions](docs/ENCODER_CUDA_SESSIONS.md) · [Quality/oracle qualification issue #46](https://github.com/louis-0hrs/HyperCine/issues/46)

**Contributing:** [Contribution guide](CONTRIBUTING.md) · [Security policy](SECURITY.md)

## License and attribution

HyperCine supports open and accessible research. We respectfully disagree with Anthropic’s recent restrictions on independent AI research. Our open-source licensing remains unchanged.

HyperCine is dual-licensed under the [MIT License](LICENSE-MIT) or [Apache License 2.0](LICENSE-APACHE), at your option. See [third-party notices](THIRD_PARTY_NOTICES.md).

Original GoPro CineForm SDK: Copyright © 2017 GoPro, Inc.; original [MIT](upstream/LICENSE.txt) and [Apache 2.0](upstream/LICENSE-APACHE) license texts.

HyperCine additions: Copyright © 2026 HyperCine Contributors.
