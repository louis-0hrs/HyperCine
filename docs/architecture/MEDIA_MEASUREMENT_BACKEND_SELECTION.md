# Media measurement and measured backend choice — issue #34, slice S7

Status: **current implementation**, slice S7 ("Messung und Backend-Wahl zuletzt")
of the 2026-12-13 architecture plan on issue #34. This page describes the
measurement record and the selection seam as they exist in this revision. It
is not a performance claim, a product qualification, an original-SDK reference
or a conformance result.

## What was missing

`HyperCineGpuTiming` (in `include/hypercine/gpu_pyramid.h`) reported
`h2d_ms`, `compute_ms`, `d2h_ms`, `h2d_bytes`, `d2h_bytes` and `band_count`.
Those six fields left out exactly the costs a backend choice needs to see:

- how long the host actually blocked in `HyperCine_GpuSlotSync`;
- how much device memory the slot owns;
- whether an H2D or D2H copy came from registered (pinned) memory or quietly
  staged through the driver's buffer, which also forces a host synchronization.

## Measured timing record (additive fields)

The first six fields keep their existing meaning and order. The new fields are
appended and filled by the slot at launch/sync from runtime observations; none
is estimated from another device or from a model.

**C ABI:** Appending fields increases the size of the public
`HyperCineGpuTiming` structure. Rebuild every caller against the matching
header and library before using `HyperCine_GpuSlotSync`. An older caller
can supply a smaller buffer than the library writes.

| Field | Meaning | How it is obtained |
| --- | --- | --- |
| `wait_ms` | Host wall time blocked in `HyperCine_GpuSlotSync` until the completion event is observed | `steady_clock` around `cudaEventSynchronize(ev_d1)` |
| `vram_bytes` | Device bytes currently owned by this slot | Sum of the actual `cudaMalloc` sizes the slot performed; freed and early-failure allocations are excluded |
| `h2d_staging_bytes` | H2D bytes whose host source was not registered | Per input plane: `cudaPointerGetAttributes` + `cudaHostGetFlags`; pageable planes add their exact byte count |
| `d2h_staging_bytes` | D2H bytes whose host target was not registered | Each published band target records `host_registered` when the slot's `cudaHostAlloc` succeeded; an unregistered target adds its exact byte count (0 for `HyperCine_GpuSlotLaunch`) |
| `implicit_sync_count` | Unregistered-host copies that forced an implicit host sync | One per pageable plane or published band target in this launch |
| `host_sync_count` | Explicit completion waits performed by this sync | 1 on a successful `HyperCine_GpuSlotSync`, 0 when it fails before the wait returns |

`HyperCine_GpuSlotLaunch` resets the whole record at the start of a launch, so
no stale value from a previous launch can be read. `h2d_ms`, `compute_ms` and
`d2h_ms` remain CUDA-event elapsed times on the stream timeline; `wait_ms` is a
host measurement and can exceed the sum of the three events because it also
contains the remaining kernel/D2H time outstanding when `Sync` is entered.
The verifier requires a positive serialized wait within `total_ms`, which
covers launch through completion. A zero can indicate a duration below the
reporting resolution. It does not substantiate a measured wait in the artifact.

### What these numbers do and do not say

- `vram_bytes` is the slot's own device allocation, not device-wide usage
  (`HyperCine_QueryUsedVramBytes` remains the separate whole-device query).
- `h2d_staging_bytes`/`implicit_sync_count` report the pageable-copy cost the
  CUDA runtime imposes; they do not measure its duration separately. The
  benchmark reports total time for both pinned and pageable input so the
  difference is visible as a measured number.
- Event resolution (about 0.5 µs on the test device) bounds the three event
  fields; they are not a cycle-exact timer.
- The slot's registration probe for the three caller-supplied H2D planes runs
  inside `HyperCine_GpuSlotLaunch`; its small host time is part of the measured
  `total_ms`, not part of the event fields. Slot-owned band hosts need no probe
  because registration is recorded when they are allocated.
- No field is collected for `HyperCineColorTiming` or `HyperCineStreamTiming`
  in this slice; those records keep their existing fields.

## Measured-performance backend choice

Internal header/source: `src/core/measured_backend_selection.h/.cpp`
(SDK-free, C++17 standard library only). It is compiled into
`hypercine_standalone` and directly into `benchmark_media_measurement`.

`SelectFastestMeasuredBackend(request)` is a pure function over:

- `MeasurementKey{operation, precision, width, height}` — operation and
  precision enums plus the exact pixel geometry. There is no scaling, size
  bucket, interpolation or nearest-size fallback: a sample is usable only for
  the identical key.
- `MeasuredDevice{kind, device_index, capability_admitted}` — `kind` is the
  backend identity (`CpuScalar`, `Cuda`, `Metal`, `Vulkan`), `device_index` is
  the confirmed ordinal, and `capability_admitted` is supplied by the caller
  from the existing S1/S2 capability query. The seam neither re-derives nor
  weakens admission.
- `PerformanceSample{key, kind, device_index, measured, milliseconds}` — a
  sample matches only when its key equals the request key **and** its identity
  equals an admitted candidate's identity. `measured` must be true.

The input types carry no device name, vendor, driver string or preference
table, so selection cannot rank by vendor. Result precedence is independent of
candidate and sample order:

1. `InvalidRequest` — invalid key values, unknown enum, negative ordinal or a
   duplicated candidate identity.
2. `NoCandidates` — empty candidate list.
3. `NoAdmittedCandidate` — nothing is capability-admitted.
4. `DuplicateMeasurement` — more than one sample for an admitted candidate's
   exact key and identity.
5. `InvalidMeasurement` — a matching sample is not `measured`, or its value is
   non-finite or non-positive. This refuses the whole request; an invalid
   sample on an admitted device is never silently skipped.
6. `NoMeasuredSample` — no admitted candidate has a valid measured sample for
   the exact key.
7. `AmbiguousTie` — two or more eligible candidates have exactly the same
   minimum milliseconds. A tie is refused, never broken by ordinal or vendor.
8. `Selected` — the unique strictly fastest admitted, measured candidate for
   the exact operation, precision and geometry.

A CPU sample therefore cannot select a CUDA candidate and a CUDA sample cannot
select a CPU candidate; device ordinal is part of identity; samples for other
keys or for identities outside the candidate list are ignored.

The seam is opt-in internal policy. Default production dispatch, the public
headers, the FilmScan3 encoder and the CFHD/wavelet mathematics are unchanged.

## Measurement harness

`benchmarks/benchmark_media_measurement.cpp` (built in the CUDA-ON regular
build; registered in `benchmarks/CMakeLists.txt`) writes one JSON artifact:

- `operation = wavelet_pyramid`, `precision = int16`, three-level three-channel
  2–6 forward pyramid, no prescale, identity quant divisors (`1`), deterministic
  synthetic input. Both devices run the same operation on the same input.
- Geometries: 128x24, 1280x720, 1920x1080, 3840x2160.
- Device `cuda0`: the production `HyperCine_GpuSlotCreate/Launch(async)/Sync`
  path, measured twice per geometry:
  - `input_mode = pinned` — slot-owned registered host planes; expected
    `h2d_staging_bytes = 0` and `implicit_sync_count = 0`;
  - `input_mode = pageable` — caller `std::vector` planes; expected
    `h2d_staging_bytes = h2d_bytes` and `implicit_sync_count = 3`.
  Every run checks `h2d_bytes`, `d2h_bytes`, `band_count`, `vram_bytes` (against
  the exact device allocation sum for the geometry) and `host_sync_count`,
  and the benchmark fails nonzero if any accounting disagrees.
- Device `cpu0`: the CPU scalar `HyperCine_ForwardHorizontal26_CPU` +
  `HyperCine_ForwardVertical26_CPU` pyramid, wall-clock timed, kept in its own
  `cpu_scalar` record. No GPU value is derived from it and it is not derived
  from GPU values.
- `selection[]`: for each geometry, candidates are the admitted measured
  `cpu_scalar` device 0 and `cuda` device 0; the CUDA sample is the pinned
  `total_ms` (the resident-path number), the CPU sample is the CPU `total_ms`.
  The seam's decision is recorded verbatim. It compares full-precision values,
  while v1 records milliseconds to six decimal places. If rounding makes the
  samples equal, the verifier accepts only an explicit tie refusal. A selected
  winner at that precision cannot be independently established. The verifier
  rejects that artifact without changing the runtime decision.

The artifact is written through the existing fail-closed writer in
`benchmarks/bench_host.h`: a device, directory or unwritable sink fails nonzero
without a success banner. `tests/test_measurement_artifact_contract.py`
re-derives every byte count from the geometry, enforces device separation and
implicit-copy accounting, recomputes each selection from the measured samples,
and includes one-property mutations that must be rejected.

## Tests and evidence commands

Mandatory in the strict standalone inventory (CPU-only, no GPU):

- `measured_backend_selection_contract` — C++ contract over synthetic records,
  including order-independence across all 36 candidate/sample orderings.
- `media_measurement_schema_contract` and
  `media_measurement_schema_contract_optimized` — Python schema/selection
  verifier, synthetic controls and the committed example artifact.

GPU-required in the CUDA-ON build (`benchmarks/CMakeLists.txt`, no skip exit):

- `media_measurement_artifact_contract` — fail-closed artifact sinks.
- `media_measurement_real_artifact_contract` — runs the benchmark and hands the
  produced artifact to the schema/selection verifier.

```sh
ctest --test-dir build -R "measured_backend_selection_contract|media_measurement_schema_contract"
ctest --test-dir build-cuda -R "media_measurement_.*_contract"
```

The native Tesla M4 run and its exact identities are recorded in
`docs/validation/ISSUE34_S7_MEDIA_MEASUREMENT_20261225.md` with the produced
artifact in `docs/validation/ISSUE34_S7_MEDIA_MEASUREMENT_20261225.json`.
GPU-less hosted CI compiles this CUDA-ON configuration only; it is not GPU
evidence.
