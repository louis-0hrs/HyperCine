# HyperCine benchmark database

These tables preserve historical measurements. The Windows records can be checked against the committed benchmark artifact. The M2 Pro research tables use public extracts, pinned reports and a published session CSV. There is no qualified cross-device ranking yet.

| Study | Device and scope | Results |
| --- | --- | --- |
| Phase 3A.2c | Windows, Ryzen 9 7940HS and RTX 4090 Laptop GPU. Upstream CPU and three CUDA input paths, 1080p through 8K | [Encode](windows.md) · [CSV](windows.csv) |
| 2 Jan 2027 | Windows 11 x64, Ryzen 9 5950X and RTX 4060 Ti. Paired ABBA research across CPU AVX2 (#917), CUDA (#920, scratch #919+#920), OpenCL (#923), CPU reduced decode (#921), and separate SDK-backed CUDA ref | [Research](windows-sessions.md) · [CSV](windows-sessions.csv) |
| 29 Dec 2026 | Apple M2 Pro, 1080p and UHD BGRA8 encode. Six profiles, scalar and NEON frontends, full and disabled coefficient hashing | [CPU sessions](neon-sessions.md) · [CSV](neon-sessions.csv) |
| 28 Dec 2026 | Apple M2 Pro, 4K FilmScan 3 BGRA8 to YUV 4:2:2. Repeated serial CPU/Metal encode, controls separate | [4K encode](metal-4k.md) · [CSV](metal-4k.csv) · [Controls](metal-4k-controls.md) · [CSV](metal-4k-controls.csv) |
| 25 Dec 2026 | AMD EPYC 7601 host and NVIDIA Tesla M4, kernel-only 3-level 2-6 forward wavelet pyramid. Host vs device and pinned vs pageable are separate lanes | [Kernel](wavelet-kernel.md) · [CSV](wavelet-kernel.csv) |
| 22 Dec 2026 | Apple M2 Pro, native 4K 10-bit 4:2:2. CPU CFHD encode, VideoToolbox ProRes encode and decode, separate CLI roundtrips | [Throughput](m2-speed.md) · [CSV](m2-speed.csv) |
| 22 Dec 2026 | Apple M2 Pro, 1080p30, four synthetic scenes and ten profiles | [Bitrate and quality](m2-quality.md) · [CSV](m2-quality.csv) |
| Experimental | M2 Pro, 4K BGRA8 FilmScan 1, CPU and Metal, local benchmark changes | [Research notes](RESEARCH.md) |

On the M2 Pro, FilmScan 1 CPU encode measured 14.240 fps and ProRes 422 hardware encode measured 428.342 fps. The profiles, implementations and trial sizes differ. See the [separate quality study](m2-quality.md) for rate and distortion on its own inputs.

## Verify or regenerate

From the repository root with Python 3.12 and the standard library:

```sh
python -B benchmarks/public/validate.py benchmarks/public/submissions/windows-ryzen9-7940hs-rtx4090-cpu-baseline.json
python -B benchmarks/public/import_phase3a2c.py --check
python -B benchmarks/public/generate_leaderboard.py --check
python -B benchmarks/public/test_validate.py
python -B -O benchmarks/public/test_validate.py
```

Use `--write` in place of `--check` to refresh the twelve source records and then the generated Markdown and CSV tables. The generator validates the entire submission set and every pinned research evidence copy before writing. CSV retains the numeric precision of the calculation. Markdown rounds for display. The historical script name `generate_leaderboard.py` refers to the planned index in [#39](https://github.com/louis-0hrs/HyperCine/issues/39). It sorts by workload, never by speed.

The validator returns 0 for a valid record, 1 for a refused record with rule and JSON pointer, and 2 for usage or a missing record. The [database workflow](../../.github/workflows/benchmark-database.yml) runs both Python modes and checks the generated files on relevant PRs and main pushes. The repository Privacy workflow checks publication separately.

## Record contract

The [v1 schema](schema-v1.json) describes a single observed encode path. This adapter accepts only the reviewed Phase 3A.2c artifact. A different producer needs a reviewed adapter, source pin, field mapping and negative controls. The research projections have separate formats in `research.py`, `studies.py` and `neon_sessions.py`. See [RESEARCH.md](RESEARCH.md) for their pins and exclusions.

- `record_schema` identifies the format. `record_id` matches the filename. `submitted_at` is the editorial submission date. `limits` documents the scope. These fields are editorial.
- `codec` binds `wire_dialect`, `operation`, `quality`, `quality_setting`, `encoded_format` and `source_format` to the source profile. CFHD is the legacy dialect.
- `dataset` binds `id`, `kind`, `resolution`, `width`, `height`, `warmup_frames`, `measured_frames`, `unique_cycle`, `generator` and `definition`. The synthetic pool has no file, so `content_sha256` and `bytes` are null. The pinned source identifies the generator. No frame digest is claimed.
- `environment` binds `cpu`, `logical_processors`, `ram_bytes`, `gpu_model`, `vram_bytes`, `pcie_configuration`, `os` and `ac_online`. `environment_complete` and `unknown_fields` cover the declared observations only. Device identifiers and raw hardware queries are excluded.
- `build` binds `compiler`, `compiler_version`, `config`, `cmake_options`, `optimization`, `threaded_encoder`, `cuda_toolkit`, `cuda_runtime`, `cuda_driver_api`, `nvidia_driver`, `cuda_architecture`, `cmake_cuda_architectures`, `target_cuda_architectures`, `native_architecture_match` and `generated_cuda_code`.
- `measurement` binds `input_mode`, `graph_mode`, `slot_count`, `slot_policy`, `benchmark_contract`, `measurement_boundary`, `trials`, `measured_frames` and `first_measured_logical_frame_index`. The headline row supplies `median_fps`, `mean_fps`, `min_fps`, `max_fps`, `mean_latency_ms`, `median_latency_ms`, `p95_latency_ms`, `p99_latency_ms`, `mean_sample_bytes`, `min_sample_bytes` and `max_sample_bytes`. The adapter checks five distinct trials, frame counts, sequence wall time, sample sizes and aggregates. The tolerance for rounded source summaries never applies to record values.
- `verification_performed`, `verified_quality` and `verification_frames` describe the separate equivalence window only. PASS covers matched sequence, masked sample hashes, decode and stamps on 24 frames at 1080p and 4K, 12 at 8K. It does not qualify every timed frame, visual quality or interoperability.
- `provenance` binds `artifact_path`, `artifact_schema`, `artifact_sha256`, `artifact_sha256_scope`, `benchmarked_source_commit`, `benchmark_tree_clean`, `upstream_tree_clean`, `benchmark_equivalence_verified` and `derivation`. The digest covers the same LF-normalized bytes parsed as strict UTF-8 JSON. The reader limits the file to 8 MiB, checks regular-file identity and rejects links, reparse points, traversal, duplicate keys and non-finite numbers. A matching digest alone cannot validate a result.

The adapter requires exactly one headline row per resolution and input mode. The generator rejects repeated source rows and duplicate IDs. `comparison_class` hashes the codec, dataset, source and timing contract, including the memory path, graph, slots and trial window. It excludes device names, build observations and measured values. The one-thread CPU baseline and the three CUDA paths have separate classes. The pageable path includes staging and transfers. Pinned input omits pageable staging. Device input starts with GPU-resident frames. See the [original method](../../docs/PHASE3A1_BENCHMARK_HARDENING.md).

## Comparison classes

The pages never rank one class against another. A class is the measurement contract, not a hardware name:

- **CPU sessions** pair scalar and NEON frontends only at the same geometry, quality and coefficient hashing setting. The shared block quantizer uses NEON in both paths. The original 48-row aggregate is pinned directly in `benchmarks/results/`.
- **Qualified encode records** use schema-v1 and a verified equivalence window. Only the Phase 3A.2c Windows records are qualified here.
- **Historical and research encode studies** keep their own provenance. The M2 Pro tables are research. The 28 Dec 2026 Metal 4K table is a research artifact from PR #808, open at import time; its measured source commit and tree are in `main`. CPU and Metal rows for one 4K pattern share a class because their pattern, geometry, input and serial timing contract match. The hash-off control and the overlap pipeline slot have separate classes.
- **Kernel-only studies** measure one stage, not a complete encode. The Tesla M4 table covers the forward wavelet pyramid only: no entropy, framing, decode or end-to-end path. Host CPU and device CUDA are separate lanes, and pinned and pageable input are separate memory contracts. A harness selection is recorded as context, not as a cross-device ranking.
- **Decode-only, quality and memory evidence** stay separate. Phase 3B-0 and Phase 3B-2R are capability/correctness receipts with no timing table; the quality matrix and memory receipts have their own scopes. They are not mixed into encode throughput tables. See [RESEARCH.md](RESEARCH.md) for the audit of what was imported and what was left out.

`comparison_class` for the new research tables is derived the same way as for qualified records: a SHA-256 over canonical contract fields, with no device names or measured values. The Markdown view abbreviates the class; the CSV keeps the full value.

## Device coverage

| Device lane | Recorded | Pending |
| --- | --- | --- |
| Windows CPU / NVIDIA CUDA | Phase 3A.2c historical encode | Shared current fixture and verified decode |
| Apple M2 Pro CPU / VideoToolbox | Native-plane research, quality and throughput | Common cross-device workload |
| Apple NEON / Metal | Six-profile CPU sessions and separate 4K Metal studies | Common cross-device workload and reviewed Metal build |
| NVIDIA Tesla M4 / CUDA 12.8 | Kernel-only forward wavelet pyramid research | End-to-end encode/decode and shared fixture |
| AMD OpenCL / Vulkan | Pending | Supported path and device evidence |
| Linux CPU / CUDA | Pending | Same fixture, quality and timing contract |

Pending means no eligible record here. See the [measurement protocol](fixtures/README.md) before adding hardware.
