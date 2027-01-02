<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Windows 50-generation CUDA-vs-CPU exactness and drift receipt (#383)

Date: 2027-01-02 · Base: `d2f862709b801d2ed5f91a22c9255a311669b900` ·
Platform: Windows 11 x64, AMD Ryzen 9 5950X, `NVIDIA GeForce RTX 4060 Ti` (`SM 8.9`, driver `582.16`,
CUDA `12.8.93`, `CUDA_VISIBLE_DEVICES=0`), MSVC `19.44.35230.0` Release, Python `3.12.10`.

## Scope and domain

Wave 2 `Q1`/`Q2`/`Q3` on `#383` (separate from merged `#893` `1920x1080` adaptive receipt,
`ISSUE383_CPU_HOST_GENERATIONS_20261229.md`, and open Drafts `#768`/`#770`):

- Compares **`E_CUDA(x[n])` (`CudaSessionFrontend`, `6` CUDA spatial launches/frame strictly verified)**
  against **`E_CPU(x[n])` (`FilmScan3Encoder`, `WaveletIsa::Scalar`)**, decoding every packet with
  `CpuHost` `Full` (`1` slot, `1` worker, `HostYUV422P10`, `TopDown`, `BT709`, `VideoSystems`,
  zero device storage).
- Native 10-bit domain (`{Y, Cb, Cr}` public mapped to `{Y, Cr, Cb}` wire order; no RGB conversion,
  dither, active metadata, or residual sidecar). Deterministic seed `0x1337BEEF`.
- **Two series (all 6 qualities `Low`..`FilmScan 3`, 50 chained generations each):**
  1. `128x64` fixed-quantizer single-frame GOP-1 (`5` patterns × `6` profiles × `50` gen = `1,500` paired frames).
  2. `384x216` adaptive 2-frame persistent-session sequence (`6` profiles × `50` gen × `2` frames = `600` paired frames:
     `frame 0` = seeded noise, `frame 1` = asymmetric diagonal ramp + edges + impulse).

## Q3 exactness verdict: 0 CPU-vs-GPU divergences

Across **`4,200` total encodes/decodes (`12,600` physical `RTX 4060 Ti` CUDA spatial dispatches)**:

- `cpu_gpu_mismatches`: **`0`**
- `packet_mismatches`: **`0`**
- `coeff_mismatches` (all 30 FNV-1a-64 hashes): **`0`**
- `state_mismatches` (`frame_index`, `fs_rate_limiter`, `previous_sample_bytes`, `fs_overbitrate`): **`0`**

## Fixed-quantizer `128x64` (50 generations, 30 chains)

PSNR uses peak `1023`. `Inf` denotes exact zero squared error. Recurrence is `from=at (period)` across full active frame bytes (`—` means no exact repeat in generations `0..50`).

| Pattern | Quality | Recurrence | Bytes | Y1 vs Y0 (dB) | Y50 vs Y0 (dB) | Y50 vs Y1 (dB) | Max Y/Cb/Cr (50 vs 0) | Chain FNV-1a-64 |
| --- | --- | --- | --- | ---: | ---: | ---: | --- | --- |
| flat | Low | 0=1 (1) | 3484..3484 | Inf | Inf | Inf | 0 / 0 / 0 | `8c3a022ea528d59` |
| flat | Medium | 0=1 (1) | 3484..3484 | Inf | Inf | Inf | 0 / 0 / 0 | `bc98e909d3dea07d` |
| flat | High | 0=1 (1) | 3484..3484 | Inf | Inf | Inf | 0 / 0 / 0 | `5381abcbb5ec92e9` |
| flat | FilmScan 1 | 0=1 (1) | 3484..3484 | Inf | Inf | Inf | 0 / 0 / 0 | `37763e73e790bbf1` |
| flat | FilmScan 2 | 0=1 (1) | 3484..3484 | Inf | Inf | Inf | 0 / 0 / 0 | `8f53a7717d587351` |
| flat | FilmScan 3 | 0=1 (1) | 3484..3484 | Inf | Inf | Inf | 0 / 0 / 0 | `8c3a80fd3fdaf191` |
| ramp | Low..FilmScan 3 | — | 3484..3484 | 70.13 | 70.13 | Inf | 1 / 13 / 1 | `5aca9d9913767fd9`..`8ec161ee9ba0beb1` |
| edges | Low | — | 4104..4104 | 60.79 | 60.18 | 68.30 | 23 / 24 / 23 | `2cce584e43458a8f` |
| edges | Medium | — | 4204..4204 | 62.21 | 56.86 | 58.61 | 16 / 19 / 13 | `1c913bdd5bd25c0e` |
| edges | High | — | 4288..4288 | 63.51 | 61.92 | 67.98 | 12 / 16 / 11 | `d7e7f2f9641c35db` |
| edges | FilmScan 1 | — | 4344..4384 | 60.28 | 58.55 | 63.94 | 14 / 22 / 25 | `d82c6e686bca820b` |
| edges | FilmScan 2 | — | 4580..4644 | 65.99 | 65.29 | 72.94 | 4 / 15 / 7 | `a8b83626f1f4ff3e` |
| edges | FilmScan 3 | — | 4644..4684 | 64.76 | 63.85 | 77.13 | 5 / 14 / 4 | `5abfd86e7c0cd205` |
| checker | Low | 12=13 (1) | 11728..11728 | 35.09 | 35.09 | 68.77 | 51 / 51 / 51 | `93b32823102ca755` |
| checker | Medium | 4=6 (2) | 13208..13208 | 46.84 | 46.89 | 70.15 | 19 / 50 / 50 | `34af2914b5a0c059` |
| checker | High | 4=6 (2) | 15080..15080 | 46.02 | 46.01 | 70.30 | 58 / 50 / 50 | `18c7623721b36026` |
| checker | FilmScan 1 | — | 15376..16704 | 50.91 | 31.79 | 31.85 | 172 / 117 / 111 | `5a2bf5a150b2b1da` |
| checker | FilmScan 2 | — | 20420..20464 | 54.87 | 49.89 | 51.14 | 58 / 48 / 142 | `27df05720d62c718` |
| checker | FilmScan 3 | — | 21412..21476 | 53.31 | 47.65 | 48.71 | 79 / 61 / 28 | `2d8b602711977379` |
| noise | Low | 12=18 (6) | 9744..9744 | 34.44 | 34.44 | 66.60 | 55 / 59 / 58 | `e0838f4ebf697b79` |
| noise | Medium | 12=18 (6) | 11916..11916 | 40.28 | 40.28 | 67.34 | 30 / 37 / 35 | `718a28e6b2114cc7` |
| noise | High | 15=21 (6) | 14576..14576 | 46.06 | 45.99 | 63.22 | 18 / 21 / 21 | `b3fb32ccf737956` |
| noise | FilmScan 1 | — | 15368..16540 | 48.36 | 35.04 | 35.50 | 99 / 112 / 86 | `2d7627fa2d1c958e` |
| noise | FilmScan 2 | — | 22088..22356 | 56.09 | 45.60 | 46.29 | 36 / 41 / 32 | `bcb395dbb3f286c2` |
| noise | FilmScan 3 | — | 23404..23824 | 55.91 | 44.87 | 45.60 | 46 / 43 / 55 | `8900e8f58b07c0cc` |

Minimum finite FilmScan 3 per-plane PSNR across all 50 generations: **`38.3179 dB`** (`> 35 dB`).

## Adaptive `384x216` 2-frame sequence (50 generations, 6 chains)

All 6 chains ran `600` CUDA spatial dispatches (`6` per frame), showed zero exact sequence repeats through generation 50, and hit `0` newly clipped `0` or `1023` samples at generation 50.

| Quality | Bytes | Frame | Y PSNR `[1, 2, 5, 10, 25, 50]` (dB) | Y50 vs Y1 (dB) | Bias Y/Cb/Cr (50 vs 0) | Max Y/Cb/Cr (50 vs 0) | Changed Y/Cb/Cr (50 vs 1) | Chain FNV-1a-64 |
| --- | --- | --- | --- | ---: | --- | --- | --- | --- |
| Low | 15236..72852 | noise | 34.41, 34.41, 34.40, 34.40, 34.40, 34.40 | 67.58 | -0.058 / -0.080 / -0.053 | 76 / 67 / 72 | 14434 / 7921 / 7258 | `9ba47250ba521d44` |
| Low | 15236..72852 | diag | 49.97, 49.95, 49.84, 49.70, 49.40, 49.09 | 56.34 | -0.745 / -0.764 / -2.592 | 25 / 26 / 26 | 50538 / 17363 / 33445 | `9ba47250ba521d44` |
| Medium | 15828..94912 | noise | 40.29, 40.29, 40.29, 40.29, 40.29, 40.29 | 67.29 | -0.074 / -0.067 / -0.067 | 36 / 40 / 36 | 15170 / 6396 / 6557 | `9fc5c508328ce8a0` |
| Medium | 15828..94912 | diag | 52.34, 52.31, 52.16, 51.95, 51.66, 51.42 | 58.14 | -0.505 / -0.677 / -3.489 | 18 / 19 / 20 | 46399 / 17657 / 36493 | `9fc5c508328ce8a0` |
| High | 18792..121808 | noise | 46.11, 46.09, 46.07, 46.06, 46.05, 46.05 | 64.37 | -0.056 / -0.061 / -0.067 | 21 / 22 / 24 | 18908 / 7987 / 7019 | `dc5a39e6fefb2088` |
| High | 18792..121808 | diag | 56.66, 56.58, 56.17, 55.68, 54.93, 54.26 | 57.48 | -0.562 / -0.677 / -3.489 | 12 / 14 / 18 | 47962 / 17657 / 36493 | `dc5a39e6fefb2088` |
| FilmScan 1 | 20808..141268 | noise | 48.22, 47.86, 46.21, 43.38, 38.34, 35.28 | 35.77 | -0.455 / -0.387 / -0.428 | 105 / 99 / 135 | 80937 / 40493 / 40423 | `88e45a9083b3a53d` |
| FilmScan 1 | 20808..141268 | diag | 58.58, 58.23, 57.37, 56.51, 55.24, 54.49 | 56.54 | -0.612 / -0.723 / -3.642 | 17 / 22 / 23 | 50157 / 20099 / 38035 | `88e45a9083b3a53d` |
| FilmScan 2 | 24336..200744 | noise | 56.37, 52.25, 47.70, 47.16, 45.75, 44.17 | 44.75 | -0.279 / -0.300 / -0.248 | 43 / 42 / 45 | 76735 / 38526 / 38479 | `856d87b2eb1efe1` |
| FilmScan 2 | 24336..200744 | diag | 62.25, 61.42, 60.21, 59.17, 57.93, 57.26 | 58.31 | -0.402 / -0.944 / -3.778 | 17 / 16 / 14 | 46723 / 25370 / 39191 | `856d87b2eb1efe1` |
| FilmScan 3 | 25124..215512 | noise | 55.98, 55.38, 49.14, 45.25, 42.52, 41.52 | 42.12 | -0.322 / -0.310 / -0.293 | 48 / 56 / 66 | 78755 / 39955 / 40004 | `868b4f29e22d2094` |
| FilmScan 3 | 25124..215512 | diag | 63.00, 60.92, 60.00, 58.12, 57.07, 56.70 | 57.60 | -0.393 / -0.878 / -3.725 | 15 / 15 / 22 | 48854 / 26683 / 39076 | `868b4f29e22d2094` |

Minimum finite FilmScan 3 per-plane PSNR across all 50 generations: **`39.9026 dB`** (`> 35 dB`).

## Negative controls (all 3/3 caught)

- `--fault-drift-at 25` (1-ULP GPU drift in `Cb`): `rc=3`, localized `g=25 f=0 p=1 x=4 y=4 cpu=219 gpu=220`.
- `--fault-swap-chroma` (`Cb <-> Cr` swap): `rc=3`, localized `g=1 f=0 p=1 x=0 y=0 cpu=220 gpu=740`.
- `--fault-reuse-x0` (accidental `x[0]` reuse): distinct FNV-1a-64 chain, collapsed recurrence `1=2 (period 1)`.
- Corpus-free Python validator tests (`tests/test_gpu_generations_q1q3.py`): **4/4 OK** in both `python -B` and `python -B -O`.

## Reproduce

Configure a standalone CUDA build (`-DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89`), compile `tests/gpu_generation_q1q3.cpp` against `hypercine_decoder`, `hypercine_decode_core`, `hypercine_standalone`, `hypercine_quality_state`, `hypercine_cpu_isa`, and `cudart_static`, then run:

```powershell
python -B tests/test_gpu_generations_q1q3.py
python -B -O tests/test_gpu_generations_q1q3.py
python -B tools/measure_gpu_generations_q1q3.py <build>/gpu_generation_q1q3.exe --gens 50
```

## Limits

- SDK-free internal CUDA (`CudaSessionFrontend`) vs CPU Scalar with `CpuHost Full` decode only.
- No external decoder (`FFmpeg`/GoPro SDK) inside the 50-generation chain, no reduced-resolution
  feedback loop, no OpenCL/Vulkan/Metal generation run, no lossless-recompression promise, and
  no product or SMPTE VC-5 conformance claim.
