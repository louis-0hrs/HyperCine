# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Audited adapter for the committed Phase 3A.2c headline measurements."""
import hashlib
import json
import statistics

ARTIFACT = "benchmarks/phase3a2c_release_candidate.json"
DIGEST = "36bfe359f9f48631886bf186744e2e3cfa73c999765380ac49d58fc193f1d88f"
SOURCE = "57ca3f37be4f017af8a72592e042b2fe285416a3"
MODES = ("UpstreamCpuEncodeSample", "HostPageableEndToEnd", "HostPinnedApi", "DeviceInput")
SHAPES = {"1080p": (1920, 1080, 96), "4K_UHD": (3840, 2160, 36),
          "8K_UHD": (7680, 4320, 12)}
METRICS = ("median_fps", "mean_fps", "min_fps", "max_fps", "mean_latency_ms",
           "median_latency_ms", "p95_latency_ms", "p99_latency_ms",
           "mean_sample_bytes", "min_sample_bytes", "max_sample_bytes")
CONTRACT = ("input_mode", "slot_policy", "slot_count", "graph_mode", "trials",
            "measured_frames", "first_measured_logical_frame_index",
            "benchmark_contract", "measurement_boundary")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def rows(data, name):
    require(isinstance(data, list) and data and all(isinstance(x, dict) for x in data),
            name + " must be a nonempty array of objects")
    return data


def one(data, **key):
    matches = [r for r in data if all(r.get(k) == v for k, v in key.items())]
    require(len(matches) == 1, "expected exactly one matching source row")
    return matches[0]


def comparison_class(record):
    # Hardware, host labels, measured values and record IDs are deliberately
    # excluded. Source pins the generator and the implementation under test.
    contract = {"codec": record["codec"], "dataset": record["dataset"],
                "source": record["provenance"]["benchmarked_source_commit"],
                "timing": {k: record["measurement"][k] for k in CONTRACT}}
    encoded = json.dumps(contract, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "encode-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def verify_trials(artifact, row, cycle):
    key = {k: row[k] for k in ("resolution", "input_mode")}
    runs = [r for r in rows(artifact["runs"], "runs")
            if r.get("suite") == "headline" and all(r.get(k) == v for k, v in key.items())]
    count = row["trials"]
    require(type(count) is int and count == artifact["software"]["trial_count"] == 5,
            "trial count mismatch")
    require(len(runs) == count and all(type(r["trial"]) is int for r in runs)
            and sorted(r["trial"] for r in runs) == list(range(count)), "missing or repeated trials")
    fps = []
    for run in runs:
        seq = run["sequence"]
        require(run["ok"] is True and run["error"] == "" and
                run["benchmark_contract"] == artifact["benchmark_contract"] and
                run["throughput_kind"] == "completed_frame_sequence" and
                (run["width"], run["height"]) == (row["width"], row["height"]) and
                (seq["frames"], seq["warmup_frames_excluded"], seq["first_measured_logical_frame_index"])
                == (row["measured_frames"], row["warmup_frames"], row["first_measured_logical_frame_index"])
                and run["pool"] == ("unique_cycle=%d; logical sequence frame s uses pool[s %% unique_cycle]; "
                                    "warmup=0..3, timed=4..W+N-1" % cycle), "trial contract mismatch")
        if row["input_mode"] == MODES[0]:
            require(run["baseline"] == "pristine CFHD_EncodeSample, _THREADED_ENCODER=0, one encode thread"
                    and row["slot_count"] == 1 and row["graph_mode"] is False, "CPU baseline mismatch")
        else:
            require(all(run[k] == row[k] for k in ("slot_policy", "slot_count", "graph_mode"))
                    and seq["submitted_frames"] == seq["completed_frames"] == row["measured_frames"]
                    and seq["device_drained"] is True and seq["watchdog_tripped"] is False,
                    "incomplete GPU run")
        for field in ("quality", "encoded_format", "source_format"):
            name = {"quality": "quality_setting", "source_format": "source"}.get(field, field)
            require(run["compression"][field] == artifact["software"][name], "profile mismatch")
        for kind in ("mean", "min", "max"):
            require(run["compression"][kind + "_bytes"] == row[kind + "_sample_bytes"],
                    "sample byte mismatch")
        rate = run["throughput"]["sequence_fps"]
        wall = run["throughput"]["wall_ms"] if "wall_ms" in run["throughput"] else seq["wall_ms"]
        require(rate > 0 and wall > 0 and abs(rate - 1000 * seq["frames"] / wall) <= 0.0001,
                "frame count and wall time disagree")
        fps.append(rate)
    # The source records individual results and their aggregates to four decimals.
    for field, measured in (("median_fps", statistics.median(fps)), ("mean_fps", statistics.mean(fps)),
                            ("min_fps", min(fps)), ("max_fps", max(fps))):
        require(abs(row[field] - measured) <= 0.0001, "throughput summary mismatch")
    for kind in ("mean", "median", "p95", "p99"):
        mean = statistics.mean(r["latency"][kind + "_ms"] for r in runs)
        require(abs(row[kind + "_latency_ms"] - mean) <= 0.0001, "latency summary mismatch")


def derive(artifact, resolution, mode, digest):
    require(artifact["publication"] == "CLEAN" and artifact["canonical"] is True and
            artifact["benchmark_artifact_schema"] == "3.0" and
            artifact["benchmarked_source_commit"] == SOURCE and
            artifact["benchmark_tree_clean"] is True and artifact["upstream_tree_clean"] is True and
            artifact["benchmark_contract"] == "ProductionEndToEnd_v2", "unsupported source contract")
    require(isinstance(resolution, str) and resolution in SHAPES and mode in MODES, "unknown resolution or input mode")
    row = one(rows(artifact["headline_summary"], "headline_summary"),
              resolution=resolution, input_mode=mode)
    w, h, cycle = SHAPES[resolution]
    sw = artifact["software"]
    require((row["width"], row["height"]) == (w, h) and
            row["warmup_frames"] == sw["common_warmup_frames"] == 4 and
            row["first_measured_logical_frame_index"] == sw["first_measured_logical_frame_index"] == 4
            and row["sample_bytes_match_upstream_exact"] is True, "window or shape mismatch")
    verify_trials(artifact, row, cycle)
    gate = artifact["benchmark_equivalence"]
    eq = rows(gate["resolutions"], "equivalence resolutions")
    evidence = one(eq, resolution=resolution)
    require(gate["verified"] is True and artifact["benchmark_equivalence_verified"] is True
            and all(r["ok"] is True for r in eq)
            and evidence["matched_validation_frames"] == evidence["validation_frames"] == (12 if resolution == "8K_UHD" else 24)
            and evidence["headline_frames"] == row["measured_frames"]
            and all(evidence[k] is True for k in ("logical_indices_match", "patterns_match",
                    "masked_sample_sha256_match_upstream", "decode_and_stamp_verified",
                    "headline_output_size_stats_match")), "equivalence check missing or failed")
    hardware = artifact["hardware"]
    environment = {k: hardware[k] for k in ("cpu", "logical_processors", "ram_bytes",
                                             "gpu_model", "os", "ac_online", "vram_bytes",
                                             "pcie_configuration")}
    environment["cpu"] = environment["cpu"].strip()
    environment.update(environment_complete=True, unknown_fields=[])
    codec = dict(wire_dialect="CFHD", operation="encode", quality=sw["quality"],
                 quality_setting=sw["quality_setting"], encoded_format=sw["encoded_format"],
                 source_format=sw["source"])
    dataset = dict(id="synthetic-pool%d-%s" % (cycle, resolution.lower().replace("_", "-")),
                   kind="synthetic-in-ram", resolution=resolution, width=w, height=h,
                   warmup_frames=row["warmup_frames"], measured_frames=row["measured_frames"],
                   unique_cycle=cycle, content_sha256=None, bytes=None,
                   generator="GeneratePhase3AFrame with SelectSequencePattern (src/core/phase3a_encoder.cpp)",
                   definition="%s; %s; sequence frame s reads pool[s %% %d]" %
                              (sw["input_format"], sw["rate_control_mode"], cycle))
    build = {k: artifact["build"][k] for k in (
        "compiler_version", "config", "cmake_options", "cuda_toolkit", "cuda_runtime",
        "cuda_driver_api", "nvidia_driver", "cuda_architecture", "cmake_cuda_architectures",
        "target_cuda_architectures", "native_architecture_match", "generated_cuda_code",
        "optimization", "threaded_encoder")}
    build["compiler"] = artifact["build"]["compiler_id"]
    measurement = {k: row[k] for k in METRICS + CONTRACT[:-2]}
    boundary = ("pristine CFHD_EncodeSample, _THREADED_ENCODER=0, one encode thread"
                if mode == MODES[0] else
                "GPU sequence through sample assembly and device drain; " + mode)
    measurement.update(verification_frames=evidence["validation_frames"],
                       benchmark_contract=artifact["benchmark_contract"],
                       verification_performed=True, verified_quality="PASS",
                       measurement_boundary="Warmup excluded; logical frames %d..%d; %s" %
                           (row["first_measured_logical_frame_index"],
                            row["first_measured_logical_frame_index"] + row["measured_frames"] - 1, boundary))
    provenance = dict(artifact_path=ARTIFACT, artifact_schema=artifact["benchmark_artifact_schema"],
                      artifact_sha256=digest, artifact_sha256_scope="lf-normalized",
                      benchmarked_source_commit=artifact["benchmarked_source_commit"],
                      benchmark_tree_clean=artifact["benchmark_tree_clean"],
                      upstream_tree_clean=artifact["upstream_tree_clean"],
                      benchmark_equivalence_verified=gate["verified"], derivation="committed-artifact")
    record = dict(codec=codec, dataset=dataset, environment=environment, build=build,
                  measurement=measurement, provenance=provenance)
    environment["comparison_class"] = comparison_class(record)
    return record
