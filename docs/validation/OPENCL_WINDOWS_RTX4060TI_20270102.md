<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->
# Windows RTX 4060 Ti OpenCL `O2/O3` Validation Receipt (#421, 2027-01-02)

This receipt documents the Wave 2 `O2/O3` staging optimization and six-profile
test-matrix closure for the SDK-free OpenCL frontend (`HYPERCINE_ENABLE_OPENCL=ON`)
on physical Windows 11 x64 `NVIDIA GeForce RTX 4060 Ti` hardware.

- **Base `origin/main`:** `d2f862709b801d2ed5f91a22c9255a311669b900` (tree `dd53fec34d6f054e35f1ce3939bdbdc3e3d45c70`)
- **Branch / worktree:** `ag/win-421-opencl-rtx-o2` (`ag-win-ocl-o2`)
- **Host / toolchain:** Windows 11 x64, MSVC `19.44.35230.0`, CMake `4.4.4`, Visual Studio 17 2022 generator, Python `3.12.10`
- **OpenCL environment (SDK-free):** runtime `OpenCL.dll` ICD only (no Khronos `<CL/*.h>` headers or OpenCL import library installed)
- **Device:** `platform=NVIDIA CUDA`, `device=NVIDIA GeForce RTX 4060 Ti`, `type=gpu`, `driver=582.16`, `version=OpenCL 3.0 CUDA`, `compiler=OpenCL C 1.2`, `compute_units=34`, `global_bytes=17175150592`, `max_alloc_bytes=4293787648`
- **Kernel fingerprint:** `opencl kernels fnv1a64 3665d09fc088bc99 source_bytes=2218 device="NVIDIA GeForce RTX 4060 Ti" type=gpu driver="582.16" options="-cl-std=CL1.2"`

## 1. `O3` Root Cause & Minimal Fix (`src/opencl/opencl_frontend.cpp`)

Previously, `direct_uploads` and `private_reads` were guarded by `#if defined(__APPLE__)`,
forcing every non-Apple platform (Windows and Linux) to perform:

1. A per-stage `new Staging` / `delete` (`27` native / `28` BGRA8 heap churn cycles per frame).
2. Row-by-row `std::copy_n` host staging copies on input uploads even when the source was
   tight-packed and 16-byte aligned.
3. Row-by-row `std::copy_n` host staging copies on output readback even for freshly allocated
   `Destination::PendingSession` planes (`~60.1 MB/frame` @ 1080p, `~240.5 MB/frame` @ 4K).

The minimal fix (`+11/-16` lines) enables the existing tight/aligned `CL_MEM_COPY_HOST_PTR`
upload and `PendingSession` direct readback paths on all platforms, keeps `Destination::Caller`
staged so failed reads never partially publish caller buffers, retains `impl_->staging` across
successful calls instead of freeing/reallocating every stage, and preserves Apple's exact
`ResourceCounters` fields and ABI untouched.

## 2. Quiet 5-Run Paired ABBA Benchmark (`RTX 4060 Ti`, FilmScan 3)

Unmodified `origin/main` (`d2f86270`) vs `O3` across 5 alternating paired rounds (`AB, BA, AB, BA, AB`).
Every pair verified `buffers_live == 0` and 100% byte-identical FNV-1a-64 CFHD packet digests.

| Case | Base med (ms) | Opt med (ms) | Paired Δ med (ms) | Change | Opt wins | Digest exact |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `1080p_bgra_tight_hash_on` | `55.745` | `38.267` | `-15.152` | `-31.35%` | `5/5` | YES |
| `1080p_bgra_tight_hash_off` | `52.171` | `37.153` | `-14.027` | `-28.79%` | `5/5` | YES |
| `1080p_bgra_padded_hash_off` | `54.770` | `38.499` | `-13.547` | `-29.71%` | `5/5` | YES |
| `1080p_native_tight_hash_on` | `49.460` | `36.219` | `-10.695` | `-26.77%` | `5/5` | YES |
| `1080p_native_tight_hash_off` | `47.062` | `34.194` | `-8.703` | `-27.34%` | `5/5` | YES |
| `4k_bgra_tight_hash_on` | `180.984` | `106.418` | `-66.153` | `-41.20%` | `5/5` | YES |
| `4k_bgra_tight_hash_off` | `178.036` | `109.680` | `-68.356` | `-38.39%` | `5/5` | YES |
| `4k_native_tight_hash_on` | `152.965` | `106.300` | `-43.450` | `-30.51%` | `5/5` | YES |
| `4k_native_tight_hash_off` | `145.326` | `95.270` | `-43.884` | `-34.44%` | `5/5` | YES |

Note: `bgra_padded` still stages its padded input row-by-row, yet still improved `-29.71%`
because `PendingSession` output readbacks and `Staging` heap churn were eliminated.

No zero-copy or production-admission claim is made; steady-state calls remain synchronous
per-stage OpenCL buffer allocations/dispatches/reads (`85` buffers, `57` reads, `28` dispatches
per BGRA8 frame; `81` / `54` / `27` per native frame).

## 3. `O2` Test Matrix Additions (`tests/test_opencl_filmscan3.cpp`)

- **Unequal padded native planes (`Cr.stride != Cb.stride`):** `128x24` (`144/72/88`),
  `256x256` (`272/136/152`), and `1920x1080` (`1936/968/984`) with distinct poisoned sentinels
  (`-11111`, `-22222`, `22222`). Verifies input/padding immutability, all 36 pyramid bands,
  complete CFHD packet/table/hash/state parity, and `buffers_live == 0`.
- **Temporal 6-frame varied sequences across all 6 quality profiles:** `256x256` and
  `1920x1080` (`36` packets per geometry, `72` total new packets), alternating gradients,
  deterministic noise, and moving bars across `Low`..`FilmScan3`.
- **Diagnostics on/off parity:** `SetCoefficientHashing(false)` produces byte-identical sample
  bytes, tables, and state with `FilmScan3CoefficientHash::DiagnosticOff`.
- **Post-error fresh-session recovery:** verifies poisoned frontend refuses retry without
  dispatching, preserves encoder state and `buffers_live == 0`, and rebinding a fresh
  `FilmScanFrontend` matches scalar CPU on the next frame.

## 4. Verification Summary

- **`opencl_filmscan3_gpu_parity` (`--gpu-required`):** PASS (`14.72s`, `live=0`).
- **`opencl_sdk_free_contract`:** PASS (`0.29s`, 10 imported DLLs, zero OpenCL link-time dependency, zero `<CL/*.h>` includes).
- **4K UHD (`test_opencl_filmscan3.exe --gpu-required --uhd`):** PASS (`24s`, `128x24` / `256x256` / `1920x1080` / `3840x2160` 6-profile pyramids, `live=0`).
- **`HYPERCINE_ENABLE_OPENCL=OFF` control build:** PASS (`0` OpenCL CTests registered, `hypercine_standalone.lib` built cleanly).
- **1-ULP OpenCL kernel rounding mutation negative control (scratch copy, `fd(value + 3, 4)` -> `fd(value + 2, 4)`):** caught on `RTX 4060 Ti` (`exit=1`, `FAIL: OpenCL plane=0 level=2 band=0 x=0 y=0 scalar=-16385 device=-16386`). Scratch copy removed.

## 5. Known Gaps / Not Run

- `DiscoverDevice`/`OpenCLFrontend` exposes `DevicePolicy` only (no explicit device-index selector); on dual-GPU hosts, `NVIDIA CUDA` OpenCL enumerates `RTX 4060 Ti` at index 0, so `Quadro P2200` pinning is `NOT_RUN` via the OpenCL API.
- Linux/macOS native OpenCL re-runs after `O3`, 8K, external decoder qualification, and full strict standalone gate: `NOT_RUN`.
