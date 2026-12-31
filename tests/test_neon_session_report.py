#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Validate benchmark_neon_wavelet --sessions reports, then print pooled CSV."""

import csv
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import sys


QUALITIES = ("low", "medium", "high", "filmscan1", "filmscan2", "filmscan3")
GEOMETRIES = ((1920, 1080), (3840, 2160))
MODES = (("scalar", "full"), ("neon", "full"),
         ("scalar", "diagnostic_off"), ("neon", "diagnostic_off"))
WARMUP = 4
MEASURED = 32


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate JSON key")
    return result


def counters(row, name, expected):
    require(type(row[name]) is int and row[name] == expected, "wrong " + name)


def fields(row, *names):
    require(isinstance(row, dict) and row.keys() == set(names), "missing or unexpected fields")


def validate(report):
    fields(report, "schema", "warmup_frames", "measured_frames", "peak_rss_bytes", "runs")
    require(report["schema"] == "hypercine-neon-sessions-v1", "wrong experiment")
    counters(report, "warmup_frames", WARMUP)
    counters(report, "measured_frames", MEASURED)
    peak = report["peak_rss_bytes"]
    require(type(peak) is int and peak > 0, "missing peak RSS")
    runs = report["runs"]
    require(isinstance(runs, list) and len(runs) == len(GEOMETRIES) * len(QUALITIES),
            "incomplete session matrix")
    hashes = {}
    timings = {}
    for row in runs:
        fields(row, "width", "height", "quality", "packet_fnv64", "modes")
        key = (row["width"], row["height"], row["quality"])
        require(all(type(v) is int for v in key[:2]) and key[:2] in GEOMETRIES and
                key[2] in QUALITIES and key not in hashes, "unknown or duplicate session")
        trace = row["packet_fnv64"]
        require(isinstance(trace, list) and len(trace) == MEASURED + WARMUP and
                all(re.fullmatch("[0-9a-f]{16}", item) for item in trace) and
                len(set(trace)) == len(trace), "invalid packet trace")
        hashes[key] = trace
        require(isinstance(row["modes"], list) and len(row["modes"]) == len(MODES),
                "incomplete modes")
        for mode in row["modes"]:
            fields(mode, "frontend", "coefficient_hash", "scalar_calls", "neon_calls", "ns")
            signature = (mode["frontend"], mode["coefficient_hash"])
            arm = key + signature
            require(signature in MODES and arm not in timings, "unknown or duplicate mode")
            for name in ("scalar", "neon"):
                expected = 27 * (WARMUP + MEASURED) if name == signature[0] else 0
                counters(mode, name + "_calls", expected)
            ns = mode["ns"]
            require(isinstance(ns, list) and len(ns) == MEASURED and
                    all(type(t) is int and 0 < t < 2**63 for t in ns), "invalid durations")
            timings[arm] = ns
    require(len(set(map(tuple, hashes.values()))) == len(runs), "repeated profile trace")
    return hashes, timings, peak


def main(paths):
    require(paths, "usage: test_neon_session_report.py REPORT.json [REPORT.json ...]")
    reference = None
    pooled = {}
    max_rss = 0
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
        hashes, timings, peak = validate(data)
        if reference is None:
            reference = hashes
        require(hashes == reference, "packet traces changed across runs")
        max_rss = max(max_rss, peak)
        for arm, ns in timings.items():
            pooled.setdefault(arm, []).extend(ns)
    rows = []
    for arm, ns in pooled.items():
        fps = 1e9 * len(ns) / sum(ns)
        latency = (min(ns), statistics.median(ns), statistics.mean(ns),
                   sorted(ns)[math.ceil(.95 * len(ns)) - 1], max(ns))
        trace = hashlib.sha256("".join(reference[arm[:3]]).encode("ascii")).hexdigest()
        rows.append((len(paths), len(ns), *arm, round(fps, 6), round(fps * arm[0] * arm[1] / 1e6, 6),
                     *(round(t / 1e6, 6) for t in latency), max_rss, trace))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("runs", "frames", "width", "height", "quality", "frontend", "coefficient_hash",
                     "fps", "mpix_s", "min_ms", "median_ms", "avg_ms", "p95_ms", "max_ms",
                     "process_peak_rss_bytes", "packet_trace_sha256"))
    writer.writerows(rows)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(f"FAIL {error}")
