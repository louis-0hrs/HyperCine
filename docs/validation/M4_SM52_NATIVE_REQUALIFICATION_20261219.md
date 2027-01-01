<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Tesla M4 / SM 5.2 native re-qualification on main 58e43ae9 (2026-12-19) and current-main focused recheck (2026-12-31)

Status: read-only native evidence, issue [#116](https://github.com/louis-0hrs/HyperCine/issues/116), slice S5.
The full native M4 measurements in §1–§10 are dated **2026-12-19** and bound
to base `main` `58e43ae97ac3f168e5597d3d94f6f7ad3200918a`; they are not
measurements of the later current `main`
`c6c468ed55a0c213429eb633471f0da8c05b3007` (2026-12-31). §0 records the
current-main CUDA delta, a native Linux A2 recheck on current `main`, and
the native M4 focused recheck run on current `main`.
Composition at the PR head (2027-01-01): the branch merges current `main`
`48c58e3b0c34b1e875a146f4a81f22f5c35b2466` (#906 and #559 on top of
`2c66dc11`). The measured M4 build stays
`c6c468ed55a0c213429eb633471f0da8c05b3007` (tree
`aa825e82e746d051c4ea2aea89e2877622a13943`); `c6c468ed..48c58e3b` changes no
`src/cuda/`, `include/hypercine/wavelet.h`, `cmake/` or CUDA-named path, but
does change root/tests `CMakeLists.txt` and CPU/tests. No new M4 or A2 run was
performed for this composition; the measured scope is exactly what is stated
in §0.1 and §0.2.
Base: protected `main` `58e43ae97ac3f168e5597d3d94f6f7ad3200918a`
(tree `684dedf5eccb201166c7ac7595fbfd9d3316f98d`).
Branch: `test/issue116-m4-native-requalification-20261219`.

The §1–§10 record re-measures the M4 / SM 5.2 native capability matrix,
embedded `sm_52` device code, driver acceptance and bounded 1080p
repeatability on the 2026-12-19 `main` rather than on the historical October
heads; §0.2 records the focused 2026-12-31 current-main recheck. It adds no
production-code change, no CMake/CTest change, no workflow change, no
driver/toolkit installation and no `upstream/` edit. The earlier record in
`docs/validation/M4_SM52_CAPABILITY_20261025.md` is historical and is not
overwritten or cited as current-main measurement.

Machine-identifying values (hostnames, share paths, GPU UUIDs, PCI IDs,
serial numbers) are deliberately omitted.

## 0. Current-main alignment (2026-12-31)

This PR opened on 2026-12-19 against `58e43ae9`. Current `main` at the
2026-12-31 15:50 close is `c6c468ed`
(tree `aa825e82e746d051c4ea2aea89e2877622a13943`), after merging #546
(`c6c468ed`, 2026-12-31 15:50) on top of `4a024281`
(tree `d8ab06b44f318af643023c86a5f9f6c700bf17a9`). The advance from
`4a024281` to `c6c468ed` changes no `src/cuda`, `include/hypercine/wavelet.h`,
CUDA test or CUDA build path; `CMakeLists.txt` only registers two
compatibility contract tests. The native Linux A2 build below was measured on
`da498ac7fe51473b9cee705e3e03bbc895c1fa5a` (tree
`4be86d5bdfd6ccd141c9b0ea8befa5c631a663bd`). The advance from
`da498ac7` to `4a024281` changes only `.github/`, `ci/` and `docs/`; no
`src/cuda`, `include/hypercine/wavelet.h`, CUDA test or CMake path changed,
and an incremental rebuild on `4a024281` was a no-op. Between `58e43ae9`
and `c6c468ed` the
CUDA composition changed in 14 files under `src/cuda/`,
`include/hypercine/wavelet.h` and the CUDA tests (`+2981/-224`):

- #785 (`db38dc62`, 2026-12-30) consolidated CUDA allocation, stride and
  device-error handling, added the opt-in test fault-injection seam and
  added `test_cuda_device_selection`.
- #890 (`05676b4c`, 2026-12-31) guarded wavelet API extents and optimized
  tile-halo arithmetic, expanded `test_cuda_wavelet` and added
  `test_cuda_wavelet_tile_bounds`.
- The build now enforces a consistent CUDA host compiler in
  `cmake/cuda_host_compiler.cmake`. On the Linux/A2 host used below nvcc
  12.4.131 links with GCC 13.3.0, so current `main` configures with
  GCC/G++ 13 and `CUDAHOSTCXX=g++-13`; the older GCC 14.2.0 configuration
  quoted in the #35 Linux/A2 report is rejected by this guard.

The full M4 numbers in §1–§10 therefore stay attributed to `58e43ae9`
(2026-12-19) and are not reused as current-main measurements. The separate
focused current-main M4 run on `c6c468ed` is recorded in §0.2.

### 0.1 Native Linux A2 recheck on current main (`4a024281`)

Hardware was reachable and idle before the run; this is Linux/A2 evidence,
not SM 5.2 hardware.

| Field | Value |
| --- | --- |
| Tested build head / tree | `da498ac7fe51473b9cee705e3e03bbc895c1fa5a` / `4be86d5bdfd6ccd141c9b0ea8befa5c631a663bd` |
| Current `main` at report time | `4a024281b4f8af0f72484d3d7065ff3dee46d444` / `d8ab06b44f318af643023c86a5f9f6c700bf17a9`; CUDA/CMake/test paths unchanged from tested head |
| Device | NVIDIA A2, compute capability `8.6` |
| `nvidia-smi` before | driver `550.163.01`, `15,356` MiB total, `14` MiB used, `14,865` MiB free, `0 %` utilization, no compute app |
| Host toolchain | Linux 6.12.107+deb13-amd64 x86_64, CUDA `12.4.131`, GCC/G++ `13.3.0`, CMake `3.31.6`, Ninja `1.13.0` |
| Configure | Release, `HYPERCINE_ENABLE_CUDA=ON`, `HYPERCINE_BUILD_UPSTREAM=ON`, `HYPERCINE_BUILD_TESTS=ON`, `CMAKE_CUDA_ARCHITECTURES=86`, `CUDAHOSTCXX=g++-13` |
| Build | **270/270** Ninja steps, exit `0` |
| Registered tests | **201** |
| Focused CUDA subset | 13 selected: **8 passed / 5 skipped / 0 failed** (`188.68` s on `da498ac7`; rerun `184.90` s on `4a024281`, same result) |

Focused subset details:

- Passed: `cuda_wavelet_tile_bounds_host`, `test_cuda_wavelet`,
  `test_cuda_pyramid`, `test_entropy_parallel`, `test_hybrid_roundtrip`,
  `cuda_production_library_no_test_symbols`, `test_entropy_capacity`,
  `test_phase3a`.
- Skipped by contract: `test_cuda_device_selection` (named single-device
  skip, exit `77`; 1/1 device selected) and `test_phase2a`, `test_phase2b`,
  `test_phase2c`, `test_phase2d` (`BLOCKED_ORACLE`, exit `77`).
- `test_cuda_wavelet` direct run: **2079 / 2079** transform checks
  bit-exact, 1/1 CUDA device selected. The default production build reports
  the allocation fault-injection checks as skipped (option OFF).
- Instrumented current-main build (`HYPERCINE_CUDA_TEST_FAULT_INJECTION=ON`):
  **270/270** Ninja steps, `test_cuda_wavelet`, `test_hybrid_roundtrip` and
  `cuda_fault_injection_qualification` **3/3 passed** (`6.98` s).
- `compute-sanitizer`: `memcheck` **0 errors** and `racecheck` **0 hazards**
  on `test_cuda_wavelet`; `initcheck` **0 errors** on `test_cuda_pyramid`
  and **73,100** uninitialized host-source reports on `test_cuda_wavelet`
  (`cudaMemcpy` source). The later Draft #35 A2 diagnosis narrowed these to
  padding-only readback beyond the active width (representative 18x16
  geometry, first padding byte at offset `0x12`) with the active comparison
  unchanged; copying only active columns gives **0** initcheck errors and
  **2079 / 2079** bit-exact active checks, without zero-fill or checker
  suppression:
  https://github.com/louis-0hrs/HyperCine/pull/35#issuecomment-8281355948
  The 73,100 figure stays this snapshot's current-main observation, not a
  claim of zero `initcheck` errors for the unmodified main tree.
- Full CTest: **194 passed / 6 skipped / 1 failed** of 201 (`969.17` s).
  The only failure was `issue321_ledger_contract`, which compares two
  temporary paths and fails when the worktree `TMPDIR` is used; the same
  test passed in isolation with `TMPDIR=/tmp`. No CUDA test failed.

### 0.2 Native M4 / SM 5.2 focused recheck on current main (`c6c468ed`)

Hardware was reachable and idle before the run; this is native SM 5.2
evidence, not Linux/A2 and not a reuse of the 2026-12-19 M4 numbers.

**Measured scope at `c6c468ed` (exact):** one Windows x64 guest with one Tesla
M4 (SM 5.2); one Release `sm_52` configure/build (266/266 Ninja steps); 207
registered tests; a focused 12-test subset (7 passed, 4 skipped by contract,
1 hard failure `test_phase2c` at 8K device-input); direct `test_cuda_wavelet`
2079/2079; instrumented fault-injection subset 3/3; one diagnostic 1080p probe
(`ok=0`). At this head no full CTest, no compute-sanitizer pass, no 20-run
identity repeat and no wider 8K/slot matrix was run. The #35 active-width
readback narrowing in §0.1 is Linux/A2 (SM 8.6) evidence only and was not
measured on this M4 or at this head; the 73,100 `initcheck` observation belongs
to the Linux/A2 snapshot, not to this M4 focused run. §1–§10 remain the
2026-12-19 `58e43ae9` record.

| Field | Value |
| --- | --- |
| Tested build head / tree | `c6c468ed55a0c213429eb633471f0da8c05b3007` / `aa825e82e746d051c4ea2aea89e2877622a13943` |
| Current `main` at report time | `c6c468ed55a0c213429eb633471f0da8c05b3007` / `aa825e82e746d051c4ea2aea89e2877622a13943`; advance `4a024281..c6c468ed` has no CUDA source, CUDA test or CUDA build-path change |
| Device | NVIDIA Tesla M4, compute capability `5.2`, `8` multiprocessors, `3,953,131,520` B total |
| `nvidia-smi` before | driver `582.78`, CUDA driver API version `13.0`, `3,840` MiB total, `10` MiB used, `0 %` utilization |
| Host | Windows 11 `10.0.26100` x64 guest |
| Host compiler | MSVC `19.44.35229.0`; `nvcc` 12.8.93 reports host compiler MSVC `19.44.35229.0`. The `cmake/cuda_host_compiler.cmake` guard only refuses a GNU C++ compiler newer than nvcc's GNU host compiler, so this MSVC path configures without a GNU toolchain. |
| Build system | CMake `3.31.12`, Ninja `1.13.2` |
| Configure | Release, `HYPERCINE_ENABLE_CUDA=ON`, `CMAKE_CUDA_ARCHITECTURES=52`, `HYPERCINE_BUILD_UPSTREAM=ON`, `HYPERCINE_BUILD_TESTS=ON`, `HYPERCINE_BUILD_BENCHMARKS=OFF`, CUDA 12.8 `nvcc` |
| Build | **266/266** Ninja steps, exit `0` |
| Embedded `sm_52` | `cuobjdump`: probe `3` ELF / `3` PTX, `test_cuda_wavelet` `3`/`3`, `test_cuda_pyramid` `3`/`3`, `hypercine_wavelet.lib` `6`/`6` |
| Registered tests | **207** |
| Focused CUDA subset | 12 selected: **7 passed / 4 skipped / 1 failed** (`268.94` s) |

Focused subset details:

- Passed: `cuda_wavelet_tile_bounds_host`, `test_cuda_wavelet`,
  `test_cuda_pyramid`, `test_entropy_parallel`, `test_hybrid_roundtrip`,
  `test_entropy_capacity`, `test_phase3a`.
- Skipped: `test_cuda_device_selection` (named single-device skip, exit `77`;
  direct run selected `1/1` device, `output_hash=0x6c45b75e726c30e1`) and
  `test_phase2a`, `test_phase2b`, `test_phase2d` (`BLOCKED_ORACLE`, exit `77`).
- `test_phase2c` **Failed** in `29.06` s. Its identity rows for 1080p, 4K and
  8K all reported `reference_decode=EQUAL`; its 8K device-input consolidated
  gate then failed hard with `UNSUPPORTED_RESOURCE_BOUND: GPU entropy stream 2
  entropy workspace allocation failed: requested 33178624 B; free 23789568 B
  of 3953131520 B; CUDA cudaErrorMemoryAllocation (out of memory)`. This is a
  failure, not a skip, and matches the known 3.8 GB-class capacity boundary.
- `test_cuda_wavelet` direct run: **2079 / 2079** transform checks bit-exact,
  `1/1` CUDA device selected; `TWO_GPU_SELECTION` is a named skip on this
  single-device host.
- Instrumented build (`HYPERCINE_CUDA_TEST_FAULT_INJECTION=ON`) for
  `test_cuda_wavelet` and `test_hybrid_roundtrip`: **93/93** Ninja steps,
  exit `0`; `test_cuda_wavelet`, `test_hybrid_roundtrip` and
  `cuda_fault_injection_qualification` **3/3 passed** (`10.34` s).
- One fresh-process `hypercine_m4_resolution_probe identity 1920 1080` run:
  `ok=0` (`decoder_pixels=0`, `max_diff=219`, `psnr=44.465986`). The encoded
  packet stages were all `1` (`coeff=len=payload=sample=streamed=multistream=
  gpulowpass=1`, `mismatch_at=-1`); `gpu_decoded` was the previously observed matching
  `c5e0e052be84a807a899d0501fa73f93bbe9d67e0f1c9e5cfdef97a3ffee54a0` while
  `cpu_decoded` was `d3c31a09448d2912ab769ca67092bb9030df961057f0635efd9b4f0509a115c4`.
  This is one diagnostic sample of the decoder-pixel instability, not a rate.

No full CTest suite, compute-sanitizer pass or fresh 20-run identity repeat was
rerun here; §1–§10 remain the dated 2026-12-19 full M4 record for `58e43ae9`.

## 1. Device, toolchain and host

| Field | Measured value |
| --- | --- |
| Device | NVIDIA Tesla M4, compute capability `5.2`, `8` multiprocessors |
| Device memory | `3,953,131,520` B total (`3,840` MiB class); idle `nvidia-smi` reports `10` MiB used / `3,761` MiB free |
| Driver | `582.78`; CUDA driver API `13000`, CUDA runtime `12080` |
| `nvidia-smi` / NVML | available |
| CUDA toolkit / `nvcc` | CUDA 12.8.93 (`V12.8.93`), explicit `-DCMAKE_CUDA_ARCHITECTURES=52` |
| `cuobjdump` | CUDA 12.8 build (`V12.8.90`) |
| Host compiler | MSVC 19.44.35229.0, Release |
| Build system | CMake 3.31.12, Ninja 1.13.2 |
| Host | Windows 11 `10.0.26100` x64 guest |

The build configured with `HYPERCINE_ENABLE_CUDA=ON`,
`CMAKE_CUDA_ARCHITECTURES=52`, `HYPERCINE_BUILD_UPSTREAM=ON`,
`HYPERCINE_BUILD_TESTS=ON`, `HYPERCINE_BUILD_BENCHMARKS=OFF` and completed
**213/213** Ninja steps with exit `0`. The `nvcc` deprecation warning for
targets below `sm_75` and the existing non-CUDA warnings are present; there
were no compiler errors.

## 2. Embedded code, not a successful link

`cuobjdump --list-elf` and `--list-ptx` on the current build:

| Artifact | `sm_52` cubins (SASS) | `sm_52` PTX |
| --- | ---: | ---: |
| `hypercine_m4_resolution_probe.exe` | 3 | 3 |
| `test_phase2c.exe` | 3 | 3 |
| `hypercine_wavelet.lib` | 6 | 6 |
| `test_cuda_wavelet.exe` | 3 | 3 |
| `test_entropy_capacity.exe` | 1 | 1 |
| `test_phase2a.exe` | 3 | 3 |
| `test_phase2b.exe` | 3 | 3 |
| `test_phase2d.exe` | 3 | 3 |

Driver acceptance is shown by execution, not by linking: the probe binary loads
and executes kernels on the device (§4–§6), and the focused CUDA tests execute
(§7).

## 3. Device feature detection

Queried on the device with a standalone `-arch=sm_52` CUDA program:

| Capability | Value | Consequence |
| --- | --- | --- |
| `cudaDevAttrMemoryPoolsSupported` | `0` | no memory pools |
| `cudaMallocAsync(4096)` | `801` (`operation not supported`) | the asynchronous allocator is unavailable; classical `cudaMalloc(4096)` succeeds |
| cooperative launch | `0` | no cooperative-launch dependency exists |
| compute preemption | `0` | preemption-dependent designs are not viable |
| stream priorities / async engines | `1` / `2` | the multi-stream design is supported |
| L2 cache | `1,048,576` B | small cache; consistent with the capacity ceiling |
| max shared memory per block / opt-in | `49,152` / `49,152` B | no larger opt-in on this part |
| `cudaDevAttrMaxThreadsPerBlock` | `1,024` | |
| `concurrentKernels` | `1` | |
| managed memory / unified addressing / `canMapHostMemory` | `1` / `1` / `1` | pinned and mapped host buffers are available |
| `canUseHostPointerForRegisteredMem` | `0` | arbitrary host-pointer registration is not allowed |
| pageable memory access / concurrent managed access | `0` / `0` | not available |

The CUDA driver API (`13000`) is newer than the 12.8 runtime (`12080`), as in
the historical record. The device works with the explicit `sm_52` build; no
claim is made about PTX JIT-only execution.

## 4. Bounded 1080p identity repeat

Probe: `hypercine_m4_resolution_probe identity 1920 1080`, fixed seed
`0x1337BEEF`, one fresh process per run, same binary and inputs. Ten runs
normal and ten runs with `CUDA_LAUNCH_BLOCKING=1` (diagnostic serialization
only; it changes timing).

| Arm | Runs | PASS (`exit 0`) | FAIL (`decoder_pixels=0`, `exit 1`) |
| --- | ---: | ---: | ---: |
| normal | 10 | 6 | 4 |
| `CUDA_LAUNCH_BLOCKING=1` | 10 | 8 | 2 |

Across all 20 runs:

- `coeff=1`, `len=1`, `payload=1`, `sample=1`, `streamed=1`,
  `multistream=1`, `gpulowpass=1`; `mismatch_at=-1`; `sample_bytes=900396`;
  `bands=30`.
- The CPU sample and all three GPU D2H paths report
  `2b9a28dec5b015bf76a1ba3bce5a458167bd07bd061dbb59a97c00eece4fec52` on
  every run.
- Device memory used is `53,542,912` B before and `57,737,216` B after
  (`free 3,899,588,608` B before, `3,895,394,304` B after). No CUDA error or
  allocation failure occurred in any run.
- Matching decoded pixel hash in repeatability controls (not an independent SDK oracle):
  `c5e0e052be84a807a899d0501fa73f93bbe9d67e0f1c9e5cfdef97a3ffee54a0`.

Every failing run still had byte-identical encoded packets (`sample=1`), and
its two in-process frozen-decoder calls produced different pixels:

| Arm / run | Differing field | `max_diff` | `psnr_vs_source_db` | Distinct decoded hash |
| --- | --- | ---: | ---: | --- |
| normal 2 | `gpu_decoded` | 236 | 15.775778 | `d4b1f8554455714f2d90a41bae5f5a9a7618d333b144192fa5a91f50bf595c46` |
| normal 5 | `cpu_decoded` | 238 | 44.465986 | `979ccf06cd0ca92a2043f44b1dd3b3da7c60a580b8ec552f149d797ef38ecbf8` |
| normal 9 | `cpu_decoded` | 238 | 44.465986 | `c83708d129340b81efc1f2f49dbef1c3a782743d442fe1f753210483f90e6d5f` |
| normal 10 | `gpu_decoded` | 209 | 15.722236 | `571469437f1e69aeea2232fda2f1b606f776d231c10eac184cab572071cbd6aa` |
| blocking 6 | `gpu_decoded` | 217 | 19.867197 | `200bf5eecb5f46d36a173081756a3143dedfe4fc1c00fcac7170dc113a759baf` |
| blocking 10 | `gpu_decoded` | 9 | 44.181729 | `0bda33038a0286095f532e626b9bdbefbe033b735dd7c997b20befc3a73babb2` |

In normal runs 5 and 9 the `gpu_decoded` call returned the correct hash while
the `cpu_decoded` call returned a corrupt one: the same process decoded two
byte-identical packets differently. In the other four failures the second call
was the corrupt one. `mismatch_at=-1` is the packet-mismatch field, not a pixel
offset.

The first divergent stage is therefore the frozen decoder's pixel output:
everything through quantized coefficients, entropy payload and the complete
normalized CFHD sample is equal in all 20 runs. PSNR alone cannot carry this
gate: blocking run 10 is corrupt (`decoder_pixels=0`, `max_diff=9`) yet still
reports `44.181729` dB, above the 35 dB threshold, and normal runs 5 and 9
keep `44.465986` dB while one decoder call is corrupt. Exact byte comparison
is required.

## 5. Bounded 1080p pipeline cross-check

Four fresh-process runs of `pipeline 1920 1080 1 2 2 host|device` (one warmup
frame, two frames, one slot, two streams):

| Configuration / run | `encoded` | `bitstream_match` | `decode_ok` | `ok` | `psnr` | Diagnostic `fps` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| host 1 | 2 | 1 | 1 | 0 (`PSNR too low: 23.583260`) | 23.583260 | 30.058419 |
| host 2 | 2 | 1 | 1 | 1 | 44.465986 | 30.798134 |
| device 1 | 2 | 1 | 1 | 1 | 44.465986 | 31.966448 |
| device 2 | 2 | 1 | 1 | 1 | 44.465986 | 31.731123 |

All four runs report `vram_used=119275520`, `slot_vram=46190592` and
`slot_pinned=17419392` B. Host run 1 reproduces the "1080p slot=1 pipeline
PSNR too low" class quoted in the issue, with a byte-identical encoded
bitstream (`bitstream_match=1`). The FPS values are diagnostics for this
bounded set, not a performance qualification.

## 6. 8K 3-slot x 4-stream confirmation

One bounded run of `pipeline 7680 4320 3 3 4 device`:

- `ok=0`, `encoded=0`, `exit 1`, elapsed `4605.499` ms.
- `error=UNSUPPORTED_RESOURCE_BOUND: GPU entropy stream 2 entropy workspace
  allocation failed: requested 33178624 B; free 24838144 B of 3953131520 B;
  CUDA cudaErrorMemoryAllocation (out of memory)`.
- `vram_used=3874750464`, `slot_vram=2004811776`, `slot_pinned=623794176` B.

This is a hard `FAIL`, never a `SKIP`, and matches the policy §3 observed
capacity boundary (`33,178,624` B requested versus `24,838,144` B free in this
run). No other 8K slot/stream combination was run or inferred here.

## 7. Focused registered CUDA test subset

`ctest -N` on the CUDA-ON build had **123** registered tests. The focused
bounded subset ran serially:

| Test | Result | Time |
| --- | --- | ---: |
| `test_cuda_wavelet` | Passed | 4.33 s |
| `test_cuda_pyramid` | Passed | 0.99 s |
| `test_entropy_parallel` | Passed | 0.70 s |
| `test_entropy_capacity` | Passed | 1.11 s |
| `test_phase2a` | Skipped (return code 77) | 6.60 s |
| `test_phase2b` | Skipped (return code 77) | 2.64 s |
| `test_phase2d` | Skipped (return code 77) | 41.64 s |

4 passed, 3 skipped, 0 failed; `58.11` s real. The three skips are the
existing reference-oracle `BLOCKED_ORACLE_NOT_QUALIFIED` lane. The complete
`test_phase2c` executable (which includes unconditional 8K configurations)
was not used as a gate source for this bounded receipt; the bounded probes in
§4–§6 supply the 1080p repeatability and 8K 3x4 result.

## 8. Gate status for this measured slice (base 58e43ae9, 2026-12-19)

These gate rows are the 2026-12-19 M4 measurements and are not a gate
result for the later main snapshots in §0; the focused 2026-12-31 result is separate.

| Gate | Status | Basis |
| --- | --- | --- |
| **G0 buildable** | **PASS** for pinned CUDA 12.8 and explicit `sm_52` | 213/213 Ninja steps, `sm_52` ELF and PTX present (§1–§2) |
| **G1 launches kernels** | **PASS** | Probe kernels and focused CUDA tests execute on the device (§4–§7) |
| **G2 strict encode equivalence** | **PASS** for the exercised 1080p synthetic configurations | `coeff`/`len`/`payload`/`sample`/`streamed`/`multistream`/`gpulowpass` all `1` in 20/20 identity runs; `bitstream_match=1` in 4/4 pipeline runs |
| **G2P original-SDK pixel equality** | **NOT QUALIFIED** | Frozen-decoder repeatability fails in 6/20 identity runs; 1/4 pipeline runs fails its PSNR gate despite packet equality. Neither is an independent original-SDK pixel oracle. |
| **G3 repeated stateful 1080p** | **NOT QUALIFIED** | Depends on the unstable pixel gate above |
| **G4 4K** | **NOT_RUN** in this bounded slice | No 4K configuration was measured here |
| **G5 8K 3 slots x 4 streams** | **FAIL (hard)** | `UNSUPPORTED_RESOURCE_BOUND`, requested `33178624` B vs free `24838144` B (§6) |
| **G6 useful FPS** | **NOT QUALIFIED** | Diagnostic values only (§5) |

Interpretation:

- The GPU wavelet, quantization, entropy and packet-assembly stages remain
  bit-exact on SM 5.2 across every exercised path and every repeat.
- The 1080p failure quoted in #116 reproduces on current main, but only in the
  frozen decoder's pixel output. This does not identify a kernel or SM 5.2
  arithmetic fault.
- The launch-blocking failure rate (`2/10` versus `4/10` normal) differs, but
  launch blocking changes timing and each arm is `n=10`; the difference does
  not prove or disprove a race.
- Recommendation: keep SM 5.2 as a legacy target on a pinned CUDA 12.x
  toolchain with classical allocation only (no `cudaMallocAsync`, cooperative
  launch or preemption dependence). Do not promote any configuration out of
  `LEGACY_NOT_CERTIFIED`; G2P and G3 remain blocked with #120, and the pixel
  instability belongs to the existing decoder investigations, not to a new M4
  kernel claim.
- This is one device-class sample on one Windows x64 guest, not an M4 fleet
  qualification, an 8K envelope, a release or a customer-support statement.

## 9. Reproduction

```
cmake -S . -B <build> -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=52 \
  -DCMAKE_CUDA_COMPILER=<cuda-12.8>/bin/nvcc \
  -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF
cmake --build <build>
<build>/hypercine_m4_resolution_probe identity 1920 1080
CUDA_LAUNCH_BLOCKING=1 <build>/hypercine_m4_resolution_probe identity 1920 1080
<build>/hypercine_m4_resolution_probe pipeline 1920 1080 1 2 2 host
<build>/hypercine_m4_resolution_probe pipeline 1920 1080 1 2 2 device
<build>/hypercine_m4_resolution_probe pipeline 7680 4320 3 3 4 device
cuobjdump --list-elf <build>/hypercine_m4_resolution_probe.exe
cuobjdump --list-ptx <build>/hypercine_m4_resolution_probe.exe
ctest --test-dir <build> -R '^(test_cuda_wavelet|test_cuda_pyramid|test_entropy_parallel|test_entropy_capacity|test_phase2a|test_phase2b|test_phase2d)$' --output-on-failure
```

On Windows the executables carry an `.exe` suffix and the build must run in a
MSVC environment; the plain-C++ translation units that include `cuda_runtime.h`
need the CUDA 12.8 include directory on the MSVC `INCLUDE` path for a Ninja
build. A host without an SM 5.2 device does not reproduce these results.

## 10. Non-claims

- Not an M4 production, release or customer-support qualification and not a
  configuration-envelope measurement beyond the single 8K 3x4 confirmation.
- Not a pixel-oracle result; the original GoPro decoder reference remains
  `BLOCKED_ORACLE_NOT_QUALIFIED` under #120.
- Not a proof of or against a data race: both repeat arms are `n=10` and the
  launch-blocking arm deliberately changes timing.
- Not a full-suite or hosted-CI claim; only the focused subset in §7 ran here.
- No codec, kernel, allocator, threshold, gate, CTest property, workflow or
  `upstream/` change accompanies this note.
