<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Issue #115: telemetry checker corrections and native Tesla M4 qualification

2026-12-15. Branch `fix/issue115-telemetry-checker-native-20261215`, stacked on
the Draft #416 head `2dee856446a4bdf32d4cc676a17acd74984d19a4`
(tree `a497a2599b458d4b035c3729acd2cc5ffdbafa9f`). No merge, Ready transition,
release or edit to the existing #416 branch; frozen `upstream/` is untouched.

## Exact identities

| Object | Identity |
| --- | --- |
| Base (Draft #416 head) | `2dee856446a4bdf32d4cc676a17acd74984d19a4`, tree `a497a2599b458d4b035c3729acd2cc5ffdbafa9f` |
| Checker fixes commit | `044f0129fcaeca94dac223e0d7bbb1612529e283`, tree `04691efbf1761224daf90b83941f1ac62a5a88c3` |
| Windows CUDA API fix commit (tested clean source) | `c851fc9445460a6f589fd2f8bddce2c7f682b952`, tree `bc839c23e28cc704333b8e655555754c14126c7d` |
| Committed delta after the tested source | documentation only |

## Environment

Native Windows x64 virtual machine: AMD EPYC 7601, 16 logical processors,
11,804,553,216 B host RAM; MSVC 19.44.35229.0 Release; CMake 3.31.12;
Ninja 1.13.2; Python 3.12.10; CUDA toolkit 12.8.93, runtime 12.8 (12080),
driver API 13.0 (13000), driver 582.78; NVIDIA Tesla M4, compute capability
5.2, 3,770 MiB reported VRAM. The GPU UUID and host paths are not published.
No Linux A2, RTX 4090, macOS or Metal hardware was used.

## Changes

1. `tests/test_phase3a_telemetry_json.py`: the previous expression
   `require(actual == "no_successful_samples" if case is failed else "provider_unavailable", ...)`
   parsed as a conditional over the whole first argument, so the missing-provider
   iteration never compared its reason. The checker now selects
   `no_successful_samples` for `failed` and `provider_unavailable` for `missing`
   explicitly and compares equality. A ninth negative control submits the
   missing-provider record with the no-sample reason and must reject it.
2. `tests/test_phase3a_telemetry.cpp`: the throttle sequence used masks `0`
   then `4` and expected `4`, which bitwise OR and last-value assignment both
   satisfy. It now uses distinct nonzero masks `4` then `8`, expects the union
   `12` and two valid throttle samples, so a last-value implementation returns
   `8` and fails.
3. `src/core/phase3a_encoder.cpp`: `ActiveComputeDeviceIdentity()` called
   `cudaDeviceGetUuid`, which is not a CUDA runtime API symbol (only the driver
   API has `cuDeviceGetUuid`). The `_WIN32` branch was compiled out on Linux and
   the Windows hosted lanes are CUDA-off, so this was first exposed by the real
   Windows/CUDA translation unit below. It now reads `cudaDeviceProp::uuid`
   through `cudaGetDeviceProperties(&properties, device)`.

## Tests actually run on this host

CPU build (MSVC 19.44 Release, Ninja, `HYPERCINE_ENABLE_CUDA=OFF`,
standalone ON, upstream OFF, external decode ON, Python 3.12.10):

| Check | Result |
| --- | --- |
| `test_phase3a_telemetry.exe` | exit 0 |
| `python -B tests/test_phase3a_telemetry_json.py <binary>` | 4 real-writer cases PASS, 8 memory records PASS, **9 negative controls PASS** |
| the same checker with `python -B -O` | identical PASS output, exit 0 |
| `ctest --test-dir build-cpu -R '^phase3a_telemetry' --output-on-failure` | **3/3 PASS**, 1.04 s |

Causal mutation controls, each run on the restored source at this head:

| Mutation | Observed result |
| --- | --- |
| header `throttle_ |= *s.throttle;` changed to `throttle_ = *s.throttle;` | `test_phase3a_telemetry` exit 1, `zero readings and throttle union of distinct nonzero masks` |
| restored header (SHA-256 `4eca3a88ff127b8a17e0b6c6a1de98e72db2883bde4085faf04352ac934ac686`) | rebuild exit 0, test exit 0 |
| disposable copy of the checker with the old conditional-expression line | exit 1, `Failure: verifier accepted malformed output: absent provider reported with the no-sample reason` |
| current checker restored on the same binary | exit 0, 9 negative controls PASS |

## Native Windows/CUDA build and run

Configure: Ninja, Release, `HYPERCINE_ENABLE_CUDA=ON`,
`CMAKE_CUDA_ARCHITECTURES=52`, `CMAKE_CUDA_COMPILER` pointing at CUDA 12.8
`nvcc.exe`, upstream ON, standalone OFF, tests ON, benchmarks ON.

At the unchanged #416 head `2dee856`, compiling `benchmark_phase3a1` failed in
the Windows-only path: `phase3a_encoder.cpp(411): error C3861:
"cudaDeviceGetUuid": Bezeichner wurde nicht gefunden`. This is the concrete
Windows CUDA API defect, not a warning or an environment issue. With the
`cudaGetDeviceProperties` fix, the clean commit `c851fc9` configured and built
the `benchmark_phase3a1` target with exit 0 and generated `sm_52` cubin plus
`compute_52` PTX. Binary SHA-256:
`0176f01ec8c10dac9f7e97dcf8026afafc70c3197b72273317eef371bf943863`.

Run command (raw JSON kept local outside the repository; SHA-256
`5c38b2aded4c650894277d3ebc7db4568a61eedd43157c027b8a7ebe6bc7effa`,
25,774 bytes):

```
benchmark_phase3a1.exe --suite=equivalence --resolutions=1080 --out=<local-outside-repo>
```

Exit 0; recorded `publication = CLEAN`, `benchmark_tree_clean = true`,
`upstream_tree_clean = true`, `benchmarked_source_commit = c851fc9…`,
`canonical = true`, `benchmark_equivalence_verified = true`.

### 1080p equivalence gate

Warmup 4, first measured logical frame 4, validation frames 24. All modes
matched **24/24**; `first_divergent_frame = -1`, `divergence_reason = ""`;
logical indices, patterns, previous-encoded bytes, last-GOP bit count,
FS-rate-limiter trajectory, quant-table trajectory, sample-byte trajectory,
masked SHA-256 and unmasked GPU SHA-256 comparisons all matched; decode and
stamp verification passed with min PSNR 44.4961 dB and mean PSNR 48.952 dB.
Sample bytes: mean 1,843,334, min 180,848, max 5,493,672; 13 distinct
FilmScan3 rate limiters. `validation_sample_bytes_fnv64 = b243c4503e497d05`,
`validation_fs_rate_limiter_fnv64 = bb8cdaa460469b43`,
`validation_masked_sequence_fnv64 = 10aaf969053c4f41`.

| Input mode | ok | sequence FPS | mean latency ms | slots | decode + PSNR |
| --- | --- | --- | --- | --- | --- |
| `UpstreamCpuEncodeSample` | yes | 21.1479 | 26.0165 | — | CPU reference |
| `HostPageableEndToEnd` | yes | 26.0518 | 41.617 | 2 | 44.4961 min / 48.952 mean dB |
| `HostPinnedApi` | yes | 26.2174 | 38.7125 | 2 | 44.4961 min / 48.952 mean dB |
| `DeviceInput` | yes | 25.7054 | 40.9485 | 2 | 44.4961 min / 48.952 mean dB |

### Real NVML counters and device binding

Each of the three GPU runs recorded `sample_count = 5` at a 250 ms interval,
with `valid_sample_count = 5` and `unavailable_reason = null` for every one of
the six counters (utilization, graphics clock, memory clock, temperature, power,
throttle). The CPU baseline run has no GPU telemetry object. The production
sampler bound the active device through the runtime `uuid` against NVML's real
enumeration; without a match the sampler would have reported unavailable with
zero samples, so these readings are from the workload's Tesla M4, not a
different or fabricated device.

| Input mode | GPU util mean % | Graphics clock mean [min..max] MHz | Memory clock mean MHz | Max temp °C | Power mean / max W | Throttle |
| --- | --- | --- | --- | --- | --- | --- |
| `HostPageableEndToEnd` | 52 | 748.6 [518..987] | 2754 | 35 | 23.1942 / 27.855 | AppClocksSetting |
| `HostPinnedApi` | 52.8 | 1057.4 [987..1075] | 2754 | 36 | 24.635 / 32.425 | AppClocksSetting |
| `DeviceInput` | 60.6 | 1075 [1075..1075] | 2754 | 36 | 23.624 / 25.352 | None |

## Limits

This is one native Windows x64 Tesla M4 1080p equivalence-suite run, not the
headline 1000-frame throughput suite, 4K/8K, slot/graph/stability/variance
studies, a telemetry-overhead measurement, or a same-device performance
comparison. The full Windows CTest inventory, Linux/macOS native runs, GoPro SDK
decode, VC-5 conformance, private corpus and any product/release qualification
were not run. The numbers above are measurements on this host at 1080p and are
not a general speed or quality claim. Hosted CI on this branch head was not
observed at handoff. The UUID and raw JSON stay local.
