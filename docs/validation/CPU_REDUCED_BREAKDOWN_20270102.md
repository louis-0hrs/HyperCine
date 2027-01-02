<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Windows CPU reduced-decode breakdown and scalar inverse speedup (#782)

Date: 2027-01-02 · Base: `d2f862709b801d2ed5f91a22c9255a311669b900` ·
Platform: Windows 11 x64, AMD Ryzen 9 5950X (16 cores / 32 threads), MSVC 19.44.35230.0 Release,
CMake 4.4.4, Ninja, Python 3.12.10, CPU-only `CpuHost` (`1` slot, `1` worker).

## 1. Quiet-window baseline stage decomposition (`d2f86270`)

Six public 1920×1080 HD packets (`verify_macos_cpu_reduced.py`, balanced `[0,1,3,2]` order,
`2` turns × `6` profiles × `4` levels, `144` warm views/level, `1` cold + `3` warmup excluded).
All 6 packets match SHA-256 `1e2ae14d241516c2d918df03d123b1c9a4d348c5580b3668020213447bf425fb`
and all 24 active pictures match `a83eb28222b3cafe4e11e99b533bdd228f943f8cd9df122d27c7e64287e03eb4`.
Adjacent warm sums strictly decreased at every step (`[12, 12, 12]/12` for both sum and public view).

| Level | `parse` (ms) | `ll` (ms) | `ent` L2/L1/L0 (ms) | `inv` L2/L1/L0 (ms) | `fmt` (ms) | `sum` (ms) | `pub` med / p95 (ms) | FPS (`pub`) | Peak WS (MiB) | Scratch (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | 0.010 | 0.145 | 0.991 / 3.611 / 2.577 | **1.396 / 5.193 / 21.596** | 3.581 | 39.016 | 39.825 / 51.813 | 23.5 | 25.27 | 7.92 |
| Half | 0.006 | 0.161 | 0.980 / 3.337 / 0.000 | **1.434 / 5.168 / 0.000** | 0.897 | 11.984 | 12.190 / 15.287 | 78.9 | 10.93 | 1.98 |
| Quarter | 0.005 | 0.151 | 0.907 / 0.000 / 0.000 | **1.423 / 0.000 / 0.000** | 0.243 | 2.723 | 2.834 / 3.423 | 346.1 | 7.21 | 0.50 |
| Eighth | 0.005 | 0.153 | 0.000 | 0.000 | 0.063 | 0.218 | 0.235 / 0.247 | 4269.0 | 6.24 | 0.00 |

Full by quality profile (ms, percentage of `sum`):

| Quality | Packet (B) | `parse` | `ll` | `ent` (% sum) | `inv` (% sum) | `fmt` (% sum) | `sum` | `pub` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Low | 329,412 | 0.010 | 0.139 | 3.702 (10.5%) | **27.779 (78.7%)** | 3.639 (10.3%) | 35.303 | 35.877 |
| Medium | 400,152 | 0.010 | 0.147 | 4.695 (12.9%) | **27.896 (76.9%)** | 3.501 (9.7%) | 36.254 | 36.938 |
| High | 470,028 | 0.010 | 0.176 | 5.805 (15.3%) | **28.159 (74.4%)** | 3.619 (9.6%) | 37.827 | 38.600 |
| FilmScan 1 | 600,088 | 0.010 | 0.175 | 8.123 (20.2%) | **28.265 (70.3%)** | 3.538 (8.8%) | 40.184 | 40.966 |
| FilmScan 2 | 1,280,696 | 0.013 | 0.141 | 17.370 (34.9%) | **28.580 (57.4%)** | 3.662 (7.4%) | 49.814 | 50.472 |
| FilmScan 3 | 1,343,244 | 0.013 | 0.140 | 18.702 (36.7%) | **28.480 (55.9%)** | 3.635 (7.1%) | 50.957 | 51.716 |

`InverseCpuHostStage` dominates Full decode (**55.9%–78.7%**), not entropy decoding.

## 2. Bit-exact scalar optimization (`src/cpu/decode_cpu.cpp`)

- Replace signed `/`, `%`, and conditional subtract in `FloorDiv` with UB-free ISO C++17
  unsigned-math `FloorShift<Shift>` (single arithmetic right shift on x64).
- Hoist boundary stencils (`y == 0`, `y == h - 1`, `x == 0`, `x == w - 1`) and `descale`
  out of the hot interior `InverseCpuHostStage` loops, using direct row pointers.
- Use single-compare unsigned range check `static_cast<unsigned>(value + 32768) > 65535u`
  in `StoreSigned` and specialize `shift` (`0`, `2`, `4`) in output formatting.
- Zero changes to public APIs, `src/core/` headers, memory ceilings (`1920x1088` / `32 MiB`),
  or wire dialect behavior.

## 3. Quiet-window paired ABBA results (before vs after)

Two alternating `ABBA`/`BAAB` rounds per `(profile, level)` (`24` paired comparisons per level).
Every single packet and all 24 active picture digests matched 100% bit-for-bit (`1e2ae14d...` / `a83eb282...`).

| Level | `inv` base -> opt (ms) | `inv` Δ | `fmt` base -> opt (ms) | `pub` base -> opt (ms) | `pub` Δ | Paired wins | FPS base -> opt |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | 30.547 -> 15.353 | **-49.7%** | 3.881 -> 3.851 | 43.856 -> 26.714 | **-39.1%** | **24/24** | 21.5 -> **34.2** |
| Half | 7.192 -> 3.486 | **-51.5%** | 0.970 -> 0.972 | 13.479 -> 10.117 | **-24.9%** | **23/24** | 72.7 -> **96.8** |
| Quarter | 1.524 -> 0.750 | **-50.8%** | 0.260 -> 0.257 | 3.185 -> 2.381 | **-25.2%** | **24/24** | 311.6 -> **418.9** |
| Eighth | 0.000 -> 0.000 | 0.0% | 0.072 -> 0.074 | 0.246 -> 0.249 | +1.5% | 9/24 | 4038.1 -> 3923.0 |

Full by profile (ABBA medians, ms):

| Quality | Packet (B) | `inv` base -> opt | `ent` base -> opt | `fmt` base -> opt | `pub` base -> opt | `pub` Δ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Low | 329,412 | 30.331 -> 15.318 | 4.067 -> 4.005 | 3.908 -> 3.774 | 39.218 -> 22.157 | **-43.5%** |
| Medium | 400,152 | 30.142 -> 15.316 | 5.060 -> 5.066 | 3.747 -> 3.778 | 40.225 -> 23.343 | **-42.0%** |
| High | 470,028 | 30.220 -> 15.356 | 6.219 -> 6.238 | 3.877 -> 3.851 | 41.674 -> 24.761 | **-40.6%** |
| FilmScan 1 | 600,088 | 30.639 -> 15.421 | 8.779 -> 8.758 | 3.877 -> 3.791 | 44.359 -> 27.266 | **-38.5%** |
| FilmScan 2 | 1,280,696 | 31.145 -> 15.376 | 18.837 -> 18.821 | 4.037 -> 4.013 | 54.912 -> 37.242 | **-32.2%** |
| FilmScan 3 | 1,343,244 | 30.773 -> 15.251 | 20.295 -> 20.312 | 3.851 -> 3.972 | 55.862 -> 38.500 | **-31.1%** |

Note: `Half`, `Quarter`, and `Eighth` skip entropy decoding for omitted highpass subbands;
their VLC syntax, padding bits, and dequantized coefficients remain unverified by a successful
reduced decode. Framing and trailers of all 30 subbands remain strictly verified.

## 4. D1/D2 verification additions (`tests/test_cpu_host_picture.cpp`)

- `CPU-HOST-ASYM-RAMP-IMPULSE`: `80x72` (odd chroma LL width `5`) and `96x72` (even `6`),
  independent H-only Y / V-only Cr / diagonal Cb ramps plus isolated single-sample Cb/Cr
  impulses across all 4 stops (`32` pictures, `67,320` exact active samples vs independent
  `double` 2-6 reference, zero cross-plane leakage, trailing row padding strictly zero).
- `CPU-HOST-P10-CLAMP`: `80x72` active 10-bit extremes (`0` and `1023`), negative signed
  intermediates, over-1023 overflow, odd-width `0x8000` unsigned saturation vs even-width
  signed `-32768`, verified across all 4 stops (`15,300` exact active samples, non-vacuity
  asserting both `0` and `1023` appear in every plane at every stop).
- `CPU-HOST-CEILING-AND-SKIP`: `1920x1088` ceiling acceptance at all 4 stops with caller
  buffer overwrite (`0xAA`) and capacity return to base; `maximum_height=1080` refuses
  `1920x1088` even at `Eighth`; `32 MiB + 1` refused at all reduced stops; ALL `9/18/27`
  omitted bands simultaneously poisoned (`0xFF`) for public API and set unreachable
  (`payload_offset = SIZE_MAX`, `payload_bytes = 0`) for direct worker on both `1920x1088`
  and real `128x128` `gradient`, plus `108` omitted-band trailer corruption refusals.

## 5. Limits / not claimed

- CPU-only `CpuHost` (`1` worker, `1` slot); no GPU, SIMD, or multi-threaded decode claim.
- No product qualification, no standardized SMPTE VC-5 conformance claim, no change to
  legacy `CFHD` wire dialect admission or `1920x1088` / `32 MiB` bounds.
- Linux, macOS, sanitizers, and full `ci/run_standalone.py` on this commit are `NOT_RUN` locally.
