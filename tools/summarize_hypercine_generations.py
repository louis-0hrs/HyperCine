#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Summarize the 30 single-frame HyperCine / FFmpeg generation controls.

Read only reports produced by measure_hypercine_generations.py in a trusted
local directory. Retain the full reports separately. This summary records
every frame and packet identity and the three error comparisons at checkpoints.
"""
import argparse
import json
from pathlib import Path
import re

import measure_hypercine_generations as hc

cfhd = hc.cfhd
DIGEST = re.compile(r"[0-9a-f]{64}")
COMPARISONS = ("versus_original", "versus_first", "versus_previous")


def check_digest(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError("invalid SHA-256")
    return value


def check_header(report, quality, pattern, pins):
    expected = {
        "schema": "hypercine-cfhd-generation-control/v1", "status": "CONTROL_ONLY",
        "width": hc.WIDTH, "height": hc.HEIGHT, "pixel_format": hc.PIXEL_FORMAT,
        "range": hc.SPEC["range"], "matrix": hc.SPEC["matrix"],
        "chroma_location": hc.SPEC["chroma_location"], "seed": "0x1337BEEF",
        "checkpoints": list(cfhd.CHECKPOINTS), "encoder_quality_option": quality,
        "hypercine_quality_option": hc.HYPERCINE_QUALITY_OPTIONS[quality],
        "sdk_quality_level": cfhd.QUALITY_LEVELS[quality],
        "quant_prescale_state": "MEASURED_TRACE",
        "worker_configuration": hc.worker_configuration(repeat=True),
        "sdk_session_reuse": "NOT_RUN", "limits": hc.report_limits(), **pins,
    }
    if any(report.get(k) != v for k, v in expected.items()) or set(report["cases"]) != {pattern}:
        raise ValueError("mixed experiment or wrong case")
    return report["cases"][pattern]


def summarize_case(case, pattern, quality):
    source = hc.sha256(cfhd.pattern(pattern, hc.PIXEL_FORMAT))
    rows = case["rows"]
    if case["source_sha256"] != source or case["generations"] != 50 or len(rows) != 50:
        raise ValueError("wrong source or incomplete chain")
    first = rows[0]["output_sha256"]
    if (case["fresh_process_decoder_repeat_sha256"] != [first] * 5 or
            case["same_process_decoder_repeat_sha256"] != [first] * 2):
        raise ValueError("missing or unstable decoder repeat")

    previous = source
    seen = {source: 0}
    stable_since = None
    cycles = []
    frames = []
    checkpoints = {}
    trace = rows[0]["step_evidence"]
    tables = {key: trace[key] for key in ("quant", "scale", "encoder_state")}
    for n, row in enumerate(rows, 1):
        output = check_digest(row["output_sha256"])
        earlier = seen.get(output)
        if (row["generation"] != n or row["input_sha256"] != previous or
                row["equals_previous"] is not (output == previous) or
                row["equals_first"] is not (output == first) or
                row["earlier_equal_generation"] != earlier):
            raise ValueError("broken generation chain")
        if output != previous:
            stable_since = None
            if earlier is not None:
                cycles.append([earlier, n])
        elif stable_since is None:
            stable_since = n - 1
        seen.setdefault(output, n)
        evidence = row["step_evidence"]
        if (evidence["encoder_quality_option"] != quality or
                evidence["hypercine_quality_option"] != hc.HYPERCINE_QUALITY_OPTIONS[quality] or
                evidence["worker_configuration"] != hc.worker_configuration(repeat=n == 1) or
                any(evidence[key] != value for key, value in tables.items())):
            raise ValueError("mixed quality, repeat mode or encoder state")
        frames.append([output, check_digest(evidence["packet_sha256"]), evidence["packet_bytes"]])
        for key, reference in zip(COMPARISONS, (source, first, previous)):
            metrics = row[key]
            if set(metrics) != set(hc.SPEC["planes"]):
                raise ValueError("missing plane")
            if all(p["changed_samples"] == 0 for p in metrics.values()) != (output == reference):
                raise ValueError("metrics disagree with frame equality")
        if n in cfhd.CHECKPOINTS:
            checkpoints[str(n)] = {key: row[key] for key in (*COMPARISONS, "component_extrema")}
        previous = output

    unchanged = all(row["equals_first"] for row in rows)
    if (case["initial_lossless"] is not (source == first) or
            case["no_extra_loss_in_measured_generations"] is not unchanged or
            case["observed_final_stable_since_generation"] != stable_since):
        raise ValueError("inconsistent chain summary")
    return {
        "source_sha256": source, "initial_lossless": source == first,
        "no_extra_loss_after_first": unchanged, "stable_since": stable_since,
        "nonadjacent_repeats": cycles, "trace": tables, "frames": frames,
        "checkpoints": checkpoints,
        "scratch_peak_bytes": case["scratch_peak_bytes"],
    }


def summarize(directory):
    pins = None
    matrix = {}
    for quality in hc.HYPERCINE_QUALITY_OPTIONS:
        matrix[quality] = {}
        for pattern in hc.SPEC["patterns"]:
            raw = (directory / f"{quality}-{pattern}.json").read_bytes()
            report = json.loads(raw)
            if pins is None:
                pins = {k: check_digest(report[k]) for k in (
                    "runner_sha256", "hypercine_encoder_sha256", "ffmpeg_sha256")}
            case = check_header(report, quality, pattern, pins)
            result = summarize_case(case, pattern, quality)
            result["report_sha256"] = hc.sha256(raw)
            matrix[quality][pattern] = result
    return {
        "schema": "hypercine-cfhd-quality-matrix/v1", "status": "CONTROL_ONLY",
        **pins, "pixel_format": hc.PIXEL_FORMAT, "width": hc.WIDTH, "height": hc.HEIGHT,
        "range": hc.SPEC["range"], "matrix": hc.SPEC["matrix"],
        "chroma_location": hc.SPEC["chroma_location"], "seed": "0x1337BEEF",
        "worker_configuration": hc.worker_configuration(repeat=True),
        "limits": hc.report_limits(), "checkpoints": cfhd.CHECKPOINTS,
        "frame_fields": ["output_sha256", "packet_sha256", "packet_bytes"],
        "qualities": matrix,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        summary = summarize(args.reports)
        payload = (json.dumps(summary, indent=2, allow_nan=False) + "\n").encode("utf-8")
        cfhd.publish_report(args.output, payload)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        raise SystemExit("Incomplete or inconsistent matrix; no summary published.") from None


if __name__ == "__main__":
    main()
