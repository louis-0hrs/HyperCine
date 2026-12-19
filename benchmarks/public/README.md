# HyperCine public benchmark database — schema v1

This directory holds one schema and one validated record format for benchmark results. It is new: no
`fixtures/`, no legacy importer and no leaderboard generator exist yet, and none is claimed here.

What exists after this change:

| Path | Purpose |
| --- | --- |
| `schema-v1.json` | JSON Schema (draft 2020-12) for one benchmark record. |
| `validate.py` | Pure-stdlib validator: structure comes from the schema, cross-field rules are named `SEM_*`. |
| `submissions/` | One file per record, named `<record_id>.json`. |
| `submissions/windows-ryzen9-7940hs-rtx4090-cpu-baseline.json` | One record derived from the committed 3A.2c artifact. |
| `test_validate.py` | Acceptance, refusal, mutation and portability controls for the validator. |

```
python benchmarks/public/validate.py benchmarks/public/submissions/<record_id>.json
```

Exit `0` means valid, `1` means refused (every refusal names its rule and JSON pointer), `2` means
usage or unreadable input. A skipped check, a missing field and an unmeasured value are never exit `0`.

The controls for the validator itself are plain stdlib tests and are not CTest registrations:

```
python -B benchmarks/public/test_validate.py
```

## What a record is

One record is one measured result for one declared comparison class: the declared wire dialect, one
operation, one codec quality, one dataset, one environment, and the numbers that run reported. A record
is not a leaderboard row and not a claim about another platform.

## Comparison classes, not a ranking

Records are grouped by `environment.comparison_class` and are only comparable inside it. The same
codec on two hosts is not one ranking:

- `UpstreamCpuEncodeSample` at 1080p measured 40.45 fps on the EPYC 7601 Linux host and 63.27 fps on
  the Ryzen 9 7940HS Windows host. Both are real; they are not one list.
- The A2 GPU figures (155 / 184 / 325 fps at 1080p) belong to a class of their own
  (`Linux/A2 PCIe Gen1 x8`) and must not be ranked against the RTX 4090 Laptop numbers recorded in
  `docs/BENCHMARK_DETAILS.md`.
- Timings scatter between runs by a fraction of a percent on a quiet host (155.45 vs 154.96 fps on one
  run pair). Digests do not. A record with no verification is a timing sample, not a qualified result.

`schema-v1.json` therefore refuses a `comparison_class` of `all`, `any`, `global`, `mixed` or
`combined`, and `validate.py` (rule `SEM_COMPARISON_CLASS`) refuses the same names. A grouped table
across classes is a cross-class ranking, which no record format can make correct.

## Dataset identity: a file, or a generator

Two kinds are defined because the repository has both situations and must not confuse them:

- `kind: "file"` — the frames exist as bytes, so `dataset.content_sha256` and `dataset.bytes` are
  required. `validate.py` refuses a file dataset without its digest (`SEM_DATASET_IDENTITY`,
  `/dataset/content_sha256`) or without its length (`/dataset/bytes`).
- `kind: "synthetic-in-ram"` — the frames are generated in the process and no fixture file exists.
  The identity is `dataset.generator` plus `dataset.definition`, and `content_sha256` and `bytes` must
  be `null`. Filling them would require hashing something that is not the dataset: the artifact's
  `compression.sample_bytes_fnv64` and `correctness.sequence_fnv` hash encoded output and a submitted
  sequence, not the source frames.

No fixture export exists yet (`submissions/README.md` records the gap): `GeneratePhase3AFrame` and
`SelectSequencePattern` in `src/core/phase3a_encoder.cpp` produce the frames inside the process, so
`benchmarks/public/fixtures/` and its per-frame hashes are not part of this change. A record may
therefore name the generator and definition of a synthetic dataset, and may not invent a content hash
for it.

## An unobserved environment field is not zero

The Linux measurement recorded `hardware.cpu = "unknown"`, `ram_bytes = 0`, `os = ""` and
`ac_online = -1`, because `CpuBrand()` and `ReadHardware()` in `benchmarks/benchmark_phase3a1.cpp`
are compiled only for Windows. A record must declare that honestly instead of publishing `0` as a
measurement:

- every field the run could not observe is listed in `environment.unknown_fields` and holds `null`
  (or `-1` for `ac_online`);
- `environment.environment_complete` is `true` only when that list is empty;
- an unlisted field holds a real value: `cpu`, `gpu_model` and `os` are non-empty strings that are not
  the placeholder names `unknown`, `n/a`, `none` or `unavailable`; `logical_processors` and `ram_bytes`
  are at least 1; and `ac_online` is `0` or `1`.

`validate.py` (`SEM_ENVIRONMENT_COMPLETENESS`) refuses both a `0`/`""` placeholder in an unlisted
field and a declared-unknown field that carries a value. A complete environment is a claim about what
was read, not a default.

## Verification gating

`measurement.verification_performed` must be `true`; a record whose verification did not run is a
measurement, not a qualified result (`SEM_VERIFICATION_GATING`). `verified_quality` uses the vocabulary
`PASS`, `FAIL`, `BLOCKED`, `NOT_RUN`, `UNQUALIFIED`. `SKIP` is deliberately absent: a skipped check
is not a verdict, and none of the other values may be read as `PASS`.

`validate.py` re-reads the artifact instead of trusting the record: `PASS` requires
`provenance.benchmark_equivalence_verified`, which must equal the artifact's
`benchmark_equivalence.verified`, and every `benchmark_equivalence.resolutions[]` row must be `ok`.

## Declared wire dialect

Legacy GoPro CineForm `CFHD` is not a synonym for standardized SMPTE VC-5. Schema v1 accepts exactly
one dialect value, `CFHD`, for the GoPro-compatible mode this repository currently produces and
decodes. A VC-5 claim needs edition/part-specific normative evidence that no record in this repository
has yet; advertising a record as both formats at once is refused by the schema, not merged into one
field.

## Legacy benchmark archive

Older artifacts under `benchmarks/` stay where they are and are not rewritten by this directory:

- `phase3a1_*.json`, `phase3a2a_*`, `phase3a2b_*`, `phase3a2c_release_candidate.json` file format
  (`benchmark_artifact_schema: "3.0"`) is an archive, not a record format;
- an artifact with `publication: "DIRTY"` (for example `phase3a1_fresh_1080.json`) cannot be the source
  of a record, because it was not produced from a clean tree;
- a record derived from a legacy artifact sets `provenance.derivation: "committed-artifact"`: its
  timings are the artifact's own host measurements and were not re-executed by the record's author.
  `remeasured` means the author executed the run.

The artifact is bound by path, by a SHA-256 over its LF-normalized bytes, by its declared schema and
by its `benchmarked_source_commit`. The LF-normalized digest equals the committed Git blob digest, so a
CRLF and an LF checkout of the same commit produce the same verdict; a raw working-tree digest would
not. `validate.py` (`SEM_ARTIFACT_IDENTITY`) recomputes the digest, refuses a path outside the
repository, and refuses a record whose schema version, source commit or equivalence flag disagrees with
the artifact it cites.

## Mapping: schema v1 field → artifact `3.0` field

Every mandatory schema field names where its value comes from. A field with no source is either absent
from the schema or explicitly `null` with a reason — never a placeholder number.

| Schema v1 | Artifact `3.0` source |
| --- | --- |
| `record_schema` | new constant `hypercine-benchmark-record/1` |
| `record_id`, `submitted_at` | new; file name must equal `record_id` |
| `codec.wire_dialect` | new declared field; `CFHD` is the only accepted value |
| `codec.operation` | `benchmark_contract`/`suite` (`encode` for the CPU baseline) |
| `codec.quality` | `software.quality` |
| `codec.quality_setting` | `software.quality_setting` |
| `codec.encoded_format` | `software.encoded_format` |
| `codec.source_format` | `software.source` |
| `dataset.kind` | derived: `software.sequence_cycle_definition` plus the absence of fixture files |
| `dataset.id` | derived from `software.sequence_cycle_definition` (`unique_cycle`, resolution) |
| `dataset.resolution`, `width`, `height` | `headline_summary[].resolution`, `.width`, `.height` |
| `dataset.warmup_frames` | `software.common_warmup_frames` / `headline_summary[].warmup_frames` |
| `dataset.measured_frames` | `headline_summary[].measured_frames` |
| `dataset.definition` | `software.sequence_cycle_definition` and `runs[].pool` |
| `dataset.generator` | `GeneratePhase3AFrame` / `SelectSequencePattern` in `src/core/phase3a_encoder.cpp` |
| `dataset.content_sha256`, `dataset.bytes` | no source: the artifact has no source-frame digest, so `null` |
| `environment.cpu`, `.logical_processors`, `.ram_bytes`, `.gpu_model`, `.os`, `.ac_online` | `hardware.*` (verbatim, including unknown markers) |
| `environment.comparison_class` | new: host class from `hardware.cpu`, `hardware.gpu_model`, `hardware.os` |
| `environment.unknown_fields` | derived from the unknown markers in `hardware.*` |
| `build.*` | `build.compiler`, `build.compiler_version`, `build.config`, `build.cmake_options` |
| `measurement.trials` | `headline_summary[].trials` |
| `measurement.measured_frames` | `headline_summary[].measured_frames` |
| `measurement.median_fps`, `mean_fps`, `min_fps`, `max_fps` | `headline_summary[].{median,mean,min,max}_fps` |
| `measurement.mean_latency_ms`, `p95_latency_ms`, `p99_latency_ms` | `headline_summary[].mean_latency_ms`, `.p95_latency_ms`, `.p99_latency_ms` |
| `measurement.mean_sample_bytes`, `min_sample_bytes`, `max_sample_bytes` | `headline_summary[].{mean,min,max}_sample_bytes` (encoded bitstream bytes, not source frames) |
| `measurement.verification_performed` | `benchmark_equivalence.verified` |
| `measurement.verified_quality` | `benchmark_equivalence.resolutions[].ok` and `matched_validation_frames` |
| `measurement.measurement_boundary` | `runs[].baseline`, `runs[].pool`, `software.trial_count` |
| `provenance.artifact_path`, `artifact_sha256`, `artifact_sha256_scope` | the artifact file itself, in LF-normalized bytes (digest recomputed by `validate.py`) |
| `provenance.artifact_schema` | `benchmark_artifact_schema` |
| `provenance.benchmarked_source_commit` | `benchmarked_source_commit` |
| `provenance.benchmark_tree_clean`, `upstream_tree_clean` | same-named artifact fields |
| `provenance.benchmark_equivalence_verified` | `benchmark_equivalence.verified` |
| `provenance.derivation` | new: `committed-artifact` when the numbers were not re-executed |
| `limits` | new; required, so no record can omit what it does not establish |

## Not established by this directory

- No VC-5 conformance, GoPro interoperability, standards-edition or pixel-correctness claim: a record
  carries a benchmark result, not a conformance verdict.
- No GPU, Metal, CUDA, OpenCL or Vulkan execution claim; the schema records whichever mode the source
  artifact measured and nothing more.
- No fixture export, no legacy importer and no leaderboard: slices 2–4 of the plan are unclaimed.
- No repaired Linux environment and no NVML telemetry: an unobserved field stays declared unknown.
- No new timing measurement: the one record in `submissions/` is derived from a committed artifact.
