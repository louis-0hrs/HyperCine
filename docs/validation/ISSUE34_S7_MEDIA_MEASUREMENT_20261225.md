# Issue #34 S7 — measured per-device timing and backend choice, fail-closed

Date: 2026-12-25. Lane: Windows x86_64 CPU/MSVC+Python and native NVIDIA Tesla
M4 / CUDA 12.8 (scheduled `wochentags` run). Scope: slice **S7** ("Messung und
Backend-Wahl zuletzt") of the 2026-12-13 slice plan on issue #34. This slice
adds measured accounting to the GPU slot timing record, a pure SDK-free
measured-performance selection seam, a per-device measurement benchmark with
fail-closed contracts, and their CPU/GPU tests. It changes no production
codec, admission rule, default dispatch, public behavioural contract, CPU
baseline, workflow or frozen `upstream/`. S4–S6 and all other lanes are
untouched.

## Exact identities

- Slice-plan anchor: issue #34 comment
  [7679452842](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-7679452842).
  Claim: [#34 comment 8053701913](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-8053701913).
- Base `main`: `dd2f9ddc228239050ef39e8495741867cb1f77eb`, tree
  `9d1a95b6bba7f5bb2382f11b0ca66b1ac2fc5aa1`.
- Code commit: `2eb642b5b3181f2a78bab681e08b8b7683fa9c8f`, tree
  `f85484f3f442a7842730ad46ba4f58285c68afb2`; author and committer
  `hypercine-agent <248477380+louis-0hrs@users.noreply.github.com>`.
  Fifteen files, `+2648/-9` (includes the committed measured example artifact):

| File | Blob | LF SHA-256 |
| --- | --- | --- |
| `.gitignore` | `31b0cae2b6837e4783a5591d77fc1df66d0cefb5` | `84dc065ad4975b13eb15cad40b058c71694110dec28d088d7c8dbf8428da4d7c` |
| `CMakeLists.txt` | `2ca3b82b39ddc0751158f5b1b644f69ac53ba2a9` | `7233c359498c2b37e7af225dd9a231553a6f22c23aa01a7fd981737c085e6fe1` |
| `benchmarks/CMakeLists.txt` | `9fa5d0e92b4580dfcb7dbed6261b7fd1a3be5913` | `aa034041f06fa58fbb5d2a778db6db789dc51f5258cd09832eee4a791428c1c9` |
| `benchmarks/benchmark_media_measurement.cpp` | `b940f783ff76915f64f3d139fe1e53403a70d35f` | `f9bbdd8a1838a2e52c339ec9d341f96368a95f495cbd9db3aa18963e7665356d` |
| `ci/run_standalone.py` | `9cf5d00b93be8ed29701fae6727f8962395337f8` | `d0b47b6928afaf097efc8ee5b2a33b24f081f0dc5e1e1d508332f0a76db4a1f6` |
| `ci/test_standalone_gate.py` | `3ae142db8cba752d28815b7c2b37aec27e105cf3` | `4f6bddeb5ef792fb063ebf3f8d8cdaa2afc2cd13f1df32cb176657cc64f4c1c6` |
| `docs/architecture/MEDIA_MEASUREMENT_BACKEND_SELECTION.md` | `c7d69de61bcc1888afc63390382a7d69e61c1d6d` | `c74bdc3456d10f674e0178ab8d21a6011c224cea1c8b91130037a50d527586b0` |
| `docs/validation/ISSUE34_S7_MEDIA_MEASUREMENT_20261225.json` | `904bff9d7ce4101ad8cf3a1ce24508dee6a68a5e` | `b6da900896977d7b629485e7a589ba387277348b70ab9cdd9424eee2183fa861` |
| `include/hypercine/gpu_pyramid.h` | `ec1e8842715d5e4376f359bb8be95fa945b850bb` | `f1a1b70b1e7a65cb0b3c7fb0ad4919189ad16aa08b60d07c5c7c3e13da656ecd` |
| `src/core/measured_backend_selection.cpp` | `f81a391011ae19db3ec43f47edce409f5a1e0c9e` | `0c48c7b539bd80770ad1b160432b1b56505b969a17b35b73e22425ffe10c308b` |
| `src/core/measured_backend_selection.h` | `d59cb5dc0b333c1402a26490082b7d2ab7642c40` | `f6e6e7505de9aa6985985745f7b53312b4dd23cf5cc7ae2885916b2072a3fbd8` |
| `src/cuda/hybrid_kernels.cu` | `21774de36c9ba9c6d0aca2a965143653126d9559` | `ba7d72e29f3e3e1285d3fef934afa700b239bc539bd72fa2c672ac04b35da2c5` |
| `tests/encoder_capability/test_measured_backend_selection.cpp` | `1377f6b0cb8bc57604a162e6370b99286adff4fc` | `f499378729270b637fb3e72fbae68998fbfadd56e25e245a125f76240b9183d7` |
| `tests/test_measurement_artifact_contract.py` | `5c6794ff30faac25480368227f3b98b79abac684` | `e0ef02729e50699be8554db4a14d055ef7ec0c68b0c5a22f1632771739ba1295` |
| `tests/verify_measurement_artifact_contract.cmake` | `6f3ea0f37dd6cd93d9d044688228716a1c715009` | `b7b40d5d68076016b2159d890d9319f8b244e7f405991bb080a4f12226e2b2a2` |

`git diff dd2f9ddc..2eb642b5 -- upstream/` is empty and
`git status --porcelain upstream/` is empty; `ci/check_upstream_immutable.py`
passes on the clean code commit. No build output, private path or external
corpus value is committed.

## What changed

- `HyperCineGpuTiming` gains `wait_ms`, `vram_bytes`, `h2d_staging_bytes`,
  `d2h_staging_bytes`, `implicit_sync_count` and `host_sync_count`, appended
  after the original six fields. `src/cuda/hybrid_kernels.cu` fills them from
  real observations: steady-clock wait around `cudaEventSynchronize`, tracked
  `cudaMalloc` sizes per slot, `cudaPointerGetAttributes`/`cudaHostGetFlags`
  per caller-supplied H2D plane, and the allocation-time registration fact of
  slot-owned band hosts. `HyperCine_GpuSlotLaunch` resets the record at every
  launch.
- `src/core/measured_backend_selection.{h,cpp}` implements
  `SelectFastestMeasuredBackend`: exact operation/precision/geometry key,
  exact admitted candidate identity, `measured == true`, finite positive
  milliseconds, order-independent, ties refused, typed fail-closed reasons.
  No device name or vendor is an input.
- `benchmarks/benchmark_media_measurement.cpp` measures the production
  `HyperCine_GpuSlotCreate/Launch(async)/Sync` path in pinned and pageable
  input modes and the CPU scalar 2–6 pyramid, writes the JSON artifact through
  the fail-closed writer, and fails nonzero when byte/VRAM/band/sync accounting
  disagrees with the geometry.
- Contracts: `measured_backend_selection_contract`,
  `media_measurement_schema_contract` and
  `media_measurement_schema_contract_optimized` are registered as mandatory
  standalone tests; `media_measurement_artifact_contract` and
  `media_measurement_real_artifact_contract` are CUDA-ON, GPU-required,
  serialized and have no skip exit.

## Host, build and device identity

Native Windows 11 Pro x86_64; MSVC 19.44.35229.0; CMake 3.31.12; CPython
3.12.10; CUDA 12.8.93 (`nvcc` 12.8, `sm_52`). CPU: AMD EPYC 7601 32-Core
Processor, 16 hardware threads, AVX2. Device 0: NVIDIA Tesla M4, compute
capability 5.2, 8 multiprocessors, 3953131520 bytes total global memory,
driver 13000, runtime 12080.

## Native Tesla M4 measurement

Build: CUDA-ON regular configuration (`HYPERCINE_BUILD_UPSTREAM=ON`,
`HYPERCINE_ENABLE_CUDA=ON`, `CMAKE_CUDA_ARCHITECTURES=52`, Release). Operation:
3-level 3-channel 2–6 forward pyramid, prescale `[0,0,0]`, identity quant,
deterministic input; CUDA `total_ms` is host wall time around
`HyperCine_GpuSlotLaunch(async=1)` + `HyperCine_GpuSlotSync`; CPU is the
scalar CPU pyramid. Records are separate per device; the committed artifact is
`docs/validation/ISSUE34_S7_MEDIA_MEASUREMENT_20261225.json`.

| Geometry | CUDA pinned total | h2d / compute / d2h / wait (ms) | CUDA pageable total | pageable staging / implicit syncs | CPU total | Selection |
| --- | --- | --- | --- | --- | --- | --- |
| 128x24 | 0.351 ms | 0.040 / 0.097 / 0.073 / 0.042 | 0.360 ms | 12288 B / 3 | 0.117 ms | `cpu_scalar` device 0 |
| 1280x720 | 1.993 ms | 0.581 / 0.665 / 0.617 / 1.715 | 2.107 ms | 3686400 B / 3 | 18.176 ms | `cuda` device 0 |
| 1920x1080 | 4.104 ms | 1.284 / 1.380 / 1.305 / 3.841 | 4.268 ms | 8294400 B / 3 | 38.564 ms | `cuda` device 0 |
| 3840x2160 | 15.042 ms | 5.058 / 4.815 / 5.044 / 14.724 | 15.312 ms | 33177600 B / 3 | 178.703 ms | `cuda` device 0 |

Slot-owned `vram_bytes` matches the exact allocation sum per geometry (53424 /
15898032 / 35770032 / 143078832 B); `h2d_bytes` and `d2h_bytes` match the
geometry formula (for example 33177600 B each at 3840x2160); every record
reports `band_count = 30` and `host_sync_count = 1`; pinned input reports 0
staging bytes and 0 implicit syncs, pageable input reports the full H2D byte
count as staging and 3 implicit syncs. On this device and harness the measured
selection chooses the CPU at 128x24 and the CUDA device from 1280x720 upward,
purely from the measured numbers.

These are single-host harness measurements. They are not a product
performance claim, not original-SDK parity, not SMPTE/VC-5 conformance and not
Linux-GPU or Metal evidence. `wait_ms` is a host measurement and can be smaller
than the sum of the three event spans when queued work finished while the host
was still enqueueing.

## Tests actually run

Native Windows x86_64, on the code commit above:

| Run | Result |
| --- | --- |
| `ctest --test-dir build-cuda -R "^media_measurement_(artifact|real_artifact)_contract$" --output-on-failure` | 2/2 passed; fail-closed contract: writable run wrote artifact bytes, directory run exited 1, device (`NUL`) run exited 1; real artifact verifier PASS (12 measurements, 4 selections) |
| `ctest --test-dir build-cuda -R "^test_hybrid_roundtrip$"` | passed (existing slot consumer) |
| `ctest --test-dir build-cuda -R "^test_phase2a$"` | skipped by existing `SKIP_RETURN_CODE 77` (blocked original-SDK oracle; unchanged, not a PASS) |
| `ctest --test-dir build-cpu -R "^(measured_backend_selection_contract|media_measurement_schema_contract|media_measurement_schema_contract_optimized)$"` | 3/3 passed; standalone inventory 211 registered tests (208 + 3) |
| `python -B tests/test_measurement_artifact_contract.py` and `-B -O` | 19 tests OK each |
| `python -B ci/test_standalone_gate.py` and `-B -O` | 74 tests OK each |
| `python -B ci/test_upstream_immutable.py` | passed |
| `python ci/privacy_guard.py --staged`, pre-commit, pre-push hooks | passed |
| Strict serial standalone gate `python ci/run_standalone.py --build-dir build-cpu --system Windows --machine x86_64` | **211/211 passed, 0 failed**, exit 0, 2702.99 s (1 CTest job); the three new tests passed in 0.47 / 0.44 / 0.26 s; `standalone_gate_guardrails` 19.92 s |

## Mutation controls (restored)

Seam (`src/core/measured_backend_selection.cpp`), one mutation at a time,
rebuilt and run through the standalone contract:

- tie broken instead of refused → RED: `cross-backend tie refuses: expected the typed refusal`;
- admission ignored → RED: `unadmitted faster device cannot win: expected the exact measured winner`;
- device ordinal ignored → RED: `device ordinal is part of identity: expected the typed refusal`;
- non-measured sample accepted → RED: `non-measured sample is refused: expected the typed refusal`;
- operation/precision ignored → RED: `1080p int16 pyramid picks the faster measured CUDA: expected the exact measured winner`.

CUDA accounting (`src/cuda/hybrid_kernels.cu`), rebuilt and run through the
benchmark:

- staging bytes not counted → RED exit 1: `pageable GPU measurement failed at 128x24: slot timing accounting disagreed with the geometry`;
- slot VRAM not reported → RED exit 1: `pinned GPU measurement failed at 128x24: slot timing accounting disagreed with the geometry`.

Python verifier: one-property mutations of a valid synthetic record (staging
bytes, implicit sync count, wait/VRAM fields, pinned/pageable invariants,
classification, device mixing, CPU-only CUDA claim, wrong byte counts, wrong
selection, tie without refusal, duplicate record, undeclared device, missing
selection, malformed document) are each rejected by the 19-test suite; the CLI
rejects tampered, malformed and NaN artifacts.

After every control the source was restored byte-identical to the committed
blob and the baseline test passed again.

## Reproduction

```sh
# CPU-only strict tree (no GPU)
cmake -S . -B build-cpu -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build-cpu --parallel
ctest --test-dir build-cpu -R "measured_backend_selection_contract|media_measurement_schema_contract"
python ci/run_standalone.py --build-dir build-cpu --system Windows --machine x86_64

# CUDA-ON regular tree (needs a real CUDA device for the two GPU tests)
cmake -S . -B build-cuda -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_ENABLE_CUDA=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DCMAKE_CUDA_ARCHITECTURES=52
cmake --build build-cuda --parallel
ctest --test-dir build-cuda -R "media_measurement_.*_contract" --output-on-failure
build-cuda/benchmarks/benchmark_media_measurement media_measurement.json
python -B tests/test_measurement_artifact_contract.py --verify media_measurement.json
```

## Scope boundaries

PASS covers the CPU contracts listed above and the native Tesla M4
measurement/accounting/selection record on this host. The two CUDA-ON
contracts are GPU-required and fail (never skip) without a usable device.
GPU-less hosted CI compiles the CUDA-ON configuration only; that is not GPU
evidence. No change to `src/core/filmscan3_encoder.cpp`, CFHD/wavelet
mathematics, default production dispatch, public headers' behavioural
contracts, other lanes or frozen `upstream/`. No merge, Ready transition,
release or workflow dispatch follows from this receipt.
