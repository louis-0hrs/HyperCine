# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Reviewed projections for the additional studies imported after #558.

Each study is a pinned evidence copy below benchmarks/public/evidence/. The
projection validates the receipt fields it relies on, recomputes the derived
rates where the receipt supplies both a duration and a rate, and keeps
comparison classes separate by measurement contract. Hardware names and
measured values never enter a class label.
"""
import hashlib
import json
import math
from pathlib import Path

from phase3a2c import require
from validate import REPO_ROOT, artifact_snapshot

METAL_PATH = "benchmarks/public/evidence/macos-metal-20261228.json"
METAL_DIGEST = "117664df91bd7c2582ac1ad19c9d389f5bac84188eeda603dcc8c5609461f1bc"
METAL_SOURCE_COMMIT = "c40761c08c0f94d2ee0a9fa33b27e655fef0cec6"
METAL_SOURCE_TREE = "8ba3c8668e9ed4bdd2122a2f53067ac06395cec6"
METAL_CPP_SHA256 = "59047654fd60e9810b7e3cfdfef2e3ae20a62f960a914736433762d96d13abf9"

KERNEL_PATH = "benchmarks/public/evidence/tesla-m4-20261225.json"
KERNEL_SOURCE_PATH = "docs/validation/ISSUE34_S7_MEDIA_MEASUREMENT_20261225.json"
KERNEL_DIGEST = "b6da900896977d7b629485e7a589ba387277348b70ab9cdd9424eee2183fa861"
KERNEL_CODE_COMMIT = "2eb642b5b3181f2a78bab681e08b8b7683fa9c8f"
KERNEL_CODE_TREE = "f85484f3f442a7842730ad46ba4f58285c68afb2"

# (scenario id, width, height, pattern, frames per trial) from the pinned
# benchmark_metal_p2.cpp at METAL_SOURCE_COMMIT.
METAL_SCENARIOS = (
    (0, 1920, 1080, "flat mid-gray", 32),
    (1, 1920, 1080, "horizontal gradient", 32),
    (2, 1920, 1080, "deterministic noise", 32),
    (3, 1920, 1080, "11-pattern cycle", 16),
    (4, 1920, 1080, "11-pattern cycle", 120),
    (5, 3840, 2160, "flat mid-gray", 32),
    (6, 3840, 2160, "horizontal gradient", 32),
    (7, 3840, 2160, "deterministic noise", 32),
    (8, 3840, 2160, "11-pattern cycle", 16),
)
UHD_SCENARIOS = tuple((sid, pattern) for sid, _, _, pattern, _ in METAL_SCENARIOS if sid >= 5)
UHD_IDS = frozenset(sid for sid, _ in UHD_SCENARIOS)
KERNEL_GEOMETRIES = ((128, 24), (1280, 720), (1920, 1080), (3840, 2160))
KERNEL_BANDS = 30


def class_id(prefix, contract):
    encoded = json.dumps(contract, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return prefix + "-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _number(value, name):
    require(isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value), name + " must be a finite number")
    return value


def _positive(value, name):
    value = _number(value, name)
    require(value > 0, name + " must be positive")
    return value


def _nonnegative(value, name):
    value = _number(value, name)
    require(value >= 0, name + " must be nonnegative")
    return value


def _digest(value, name):
    require(isinstance(value, str) and len(value) == 64 and
            all(c in "0123456789abcdef" for c in value),
            name + " must be a lowercase SHA-256")
    return value


def _check_rate(record, width, height, name):
    mean = _positive(record.get("mean_ms"), name + " mean_ms")
    fps = _positive(record.get("fps"), name + " fps")
    mp = _positive(record.get("mp_per_sec"), name + " mp_per_sec")
    low = _positive(record.get("min_ms"), name + " min_ms")
    p50 = _positive(record.get("p50_ms"), name + " p50_ms")
    p95 = _positive(record.get("p95_ms"), name + " p95_ms")
    high = _positive(record.get("max_ms"), name + " max_ms")
    require(low <= mean <= high and low <= p50 <= p95 <= high,
            name + " latency order does not hold")
    require(abs(fps - 1000.0 / mean) <= 0.0001 and
            abs(mp - fps * width * height / 1e6) <= 0.001,
            name + " rate disagrees with the measured duration")
    return low, p50, p95, high, mean, fps, mp


def metal_rows(data):
    require(data.get("date") == "2026-12-28" and data.get("quality") == "filmscan3" and
            data.get("format") == "BGRA to YUV 4:2:2 CFHD" and data.get("seed") == "0x1337beef" and
            data.get("device") == "Apple M2 Pro" and data.get("os") == "macOS 26.5.2 arm64" and
            data.get("cg709_cpu") == "neon" and data.get("trials_per_mode") == 3 and
            data.get("warmup_frames_per_scenario") == 4 and data.get("packet_equality") == "PASS" and
            data.get("input_and_packet_hashes_repeatable") is True and
            data.get("pipeline_tail_included") is False and
            data.get("commit") == METAL_SOURCE_COMMIT and data.get("tree") == METAL_SOURCE_TREE and
            data.get("benchmark_cpp_sha256") == METAL_CPP_SHA256, "unreviewed Metal receipt")
    runs = data.get("runs")
    require(isinstance(runs, list) and len(runs) == 9 and
            {r.get("run") for r in runs if isinstance(r, dict)} ==
            {"serial-1", "serial-2", "serial-3", "overlap-1", "overlap-2", "overlap-3",
             "off-1", "off-2", "off-3"}, "unexpected Metal run list")
    for run in runs:
        require(isinstance(run.get("rows"), int) and run["rows"] > 0 and
                isinstance(run.get("sha256"), str) and len(run["sha256"]) == 64,
                "invalid Metal run receipt")
    scenarios = data.get("scenarios")
    require(isinstance(scenarios, list) and len(scenarios) == len(METAL_SCENARIOS),
            "expected nine Metal scenarios")
    by_id = {}
    for scenario in scenarios:
        require(isinstance(scenario, dict) and isinstance(scenario.get("scenario"), int) and
                not isinstance(scenario.get("scenario"), bool) and
                scenario["scenario"] not in by_id, "duplicate or invalid Metal scenario")
        by_id[scenario["scenario"]] = scenario
    require(set(by_id) == set(range(len(METAL_SCENARIOS))), "unexpected Metal scenario ids")
    trials = data["trials_per_mode"]
    warmup = data["warmup_frames_per_scenario"]
    rows = []
    for scenario_id, width, height, pattern, frames in METAL_SCENARIOS:
        scenario = by_id[scenario_id]
        require((scenario.get("width"), scenario.get("height")) == (width, height) and
                scenario.get("pattern") == pattern,
                "unexpected Metal scenario %d shape or pattern" % scenario_id)
        frames_per_trial = scenario.get("frames_per_trial")
        warm_n = scenario.get("warm_n")
        require(isinstance(frames_per_trial, int) and not isinstance(frames_per_trial, bool) and
                frames_per_trial == frames and
                isinstance(warm_n, int) and not isinstance(warm_n, bool) and
                warm_n == trials * (frames - warmup),
                "unexpected Metal scenario %d window" % scenario_id)
        _digest(scenario.get("ordered_input_sha256"), "scenario %d input digest" % scenario_id)
        _digest(scenario.get("ordered_packet_sha256"), "scenario %d packet digest" % scenario_id)
        rates = {}
        for key in ("cpu", "metal"):
            record = scenario.get(key)
            require(isinstance(record, dict), "scenario %d %s record missing" % (scenario_id, key))
            rates[key] = _check_rate(record, width, height, "scenario %d %s" % (scenario_id, key))
            _positive(record.get("first_frame_mean_ms"),
                      "scenario %d %s first_frame_mean_ms" % (scenario_id, key))
        if scenario_id not in UHD_IDS:
            continue
        contract = {
            "scope": "e2e-encode",
            "operation": "encode",
            "quality": "FilmScan3",
            "encoded_format": "YUV_4:2:2",
            "source_format": "BGRA8",
            "pattern": pattern,
            "width": width,
            "height": height,
            "input_mode": "in-process-synthetic",
            "timing_boundary": "serial-completed-encode; warmup=4; full-coefficient-hash",
            "trials": 3,
        }
        label = class_id("encode", contract)
        for path, key in (("CPU NEON", "cpu"), ("Metal", "metal")):
            low, p50, p95, high, mean, fps, mp = rates[key]
            rows.append((label, path, pattern, width, height, frames,
                         scenario["warm_n"], mean, p50, p95, low, high, fps, mp))
    return rows


def metal_control_rows(data):
    # Re-run the header and scenario shape checks through metal_rows().
    metal_rows(data)
    by_id = {s["scenario"]: s for s in data["scenarios"]}
    rows = []
    for scenario_id, pattern in UHD_SCENARIOS:
        scenario = by_id[scenario_id]
        width, height = scenario["width"], scenario["height"]
        off = scenario.get("metal_hash_off")
        require(isinstance(off, dict), "missing hash-off control")
        low, p50, p95, high, mean, fps, mp = _check_rate(
            off, width, height, "scenario %d hash-off" % scenario_id)
        contract = {
            "scope": "e2e-encode-control",
            "operation": "encode",
            "quality": "FilmScan3",
            "encoded_format": "YUV_4:2:2",
            "source_format": "BGRA8",
            "pattern": pattern,
            "width": width,
            "height": height,
            "input_mode": "in-process-synthetic",
            "timing_boundary": "serial-completed-encode; warmup=4; coefficient-hash-off",
            "trials": 3,
        }
        rows.append((class_id("encode", contract), "E2E serial, hash-off diagnostic",
                     "Metal", pattern, width, height, "",
                     mean, p50, p95, low, high, fps, mp))
        slot = scenario.get("overlap_slots")
        require(isinstance(slot, dict), "missing overlap-slot control")
        warm_n = slot.get("warm_n")
        require(isinstance(warm_n, int) and warm_n > 0, "invalid overlap-slot window")
        low, p50, p95, high, mean, fps, mp = _check_rate(
            slot, width, height, "scenario %d overlap-slot" % scenario_id)
        contract = {
            "scope": "overlap-slot",
            "operation": "encode",
            "quality": "FilmScan3",
            "encoded_format": "YUV_4:2:2",
            "source_format": "BGRA8",
            "pattern": pattern,
            "width": width,
            "height": height,
            "input_mode": "in-process-synthetic",
            "timing_boundary": "overlap pipeline slot; warm slots excluded; not single-frame E2E",
            "trials": 3,
        }
        rows.append((class_id("slot", contract), "Overlap pipeline slot (not E2E)", "Metal",
                     pattern, width, height, warm_n, mean, p50, p95, low, high, fps, mp))
    return rows


def kernel_rows(data):
    require(data.get("schema") == "hypercine.media_measurement.v1" and
            data.get("tool") == "benchmark_media_measurement" and
            data.get("operation") == "wavelet_pyramid" and data.get("precision") == "int16",
            "unreviewed kernel receipt")
    config = data.get("configuration") or {}
    require(config.get("pyramid_levels") == 3 and config.get("channels") == 3 and
            config.get("prescale") == [0, 0, 0], "unexpected wavelet pyramid configuration")
    system = data.get("system") or {}
    require(system.get("cpu_model") == "AMD EPYC 7601 32-Core Processor" and
            system.get("gpu_model") == "Tesla M4" and system.get("compute_capability") == "5.2" and
            system.get("compiler") == "MSVC 19.44.35229.0" and
            system.get("build_type") == "Release", "unexpected kernel host or device")
    devices = data.get("devices")
    require(isinstance(devices, list) and len(devices) == 2, "expected host and device records")
    kinds = {d.get("device_id"): (d.get("kind"), d.get("classification")) for d in devices}
    require(kinds == {"cpu0": ("cpu_scalar", "measured"), "cuda0": ("cuda", "measured")},
            "unexpected kernel device classification")
    measurements = data.get("measurements")
    require(isinstance(measurements, list) and len(measurements) == 12,
            "expected twelve kernel measurements")
    table = {}
    for row in measurements:
        require(isinstance(row, dict) and row.get("operation") == "wavelet_pyramid" and
                row.get("precision") == "int16" and row.get("classification") == "measured",
                "invalid kernel row")
        key = (row.get("width"), row.get("height"), row.get("device_id"), row.get("input_mode"))
        require(key not in table, "duplicate kernel row")
        table[key] = row
        _positive(row.get("runs"), "kernel runs")
        _positive(row.get("total_ms"), "kernel total_ms")
        _positive(row.get("compute_ms"), "kernel compute_ms")
        if row.get("device_id") == "cuda0":
            require(row.get("kind") == "cuda" and row.get("input_mode") in ("pinned", "pageable"),
                    "unexpected CUDA kernel row")
            require(row.get("band_count") == KERNEL_BANDS, "unexpected CUDA band count")
            require(row.get("h2d_ms") is not None and row.get("d2h_ms") is not None and
                    row.get("wait_ms") is not None, "missing CUDA stage timing")
            _nonnegative(row["h2d_ms"], "kernel h2d_ms")
            _nonnegative(row["d2h_ms"], "kernel d2h_ms")
            _nonnegative(row["wait_ms"], "kernel wait_ms")
            pixels = row["width"] * row["height"]
            require(row.get("h2d_bytes") == pixels * 4 and row.get("d2h_bytes") == pixels * 4 and
                    row.get("host_sync_count") == 1 and
                    _positive(row.get("vram_bytes"), "kernel vram_bytes") > 0,
                    "invalid CUDA byte or sync accounting")
            if row["input_mode"] == "pinned":
                require(row.get("h2d_staging_bytes") == 0 and
                        row.get("implicit_sync_count") == 0, "pinned input has staging")
            else:
                require(row.get("h2d_staging_bytes") == pixels * 4 and
                        row.get("implicit_sync_count") == 3, "pageable input accounting mismatch")
        else:
            require(row.get("device_id") == "cpu0" and row.get("kind") == "cpu_scalar" and
                    row.get("input_mode") == "host" and row.get("compute_ms") == row["total_ms"],
                    "unexpected CPU kernel row")
    selection = data.get("selection")
    require(isinstance(selection, list) and len(selection) == 4, "expected four selections")
    selected = {}
    for choice in selection:
        require(isinstance(choice, dict) and choice.get("operation") == "wavelet_pyramid" and
                choice.get("precision") == "int16" and choice.get("status") == "selected" and
                choice.get("reason") == "none", "invalid kernel selection")
        key = (choice.get("width"), choice.get("height"))
        require(key not in selected, "duplicate kernel selection")
        selected[key] = choice
    require(set(selected) == set(KERNEL_GEOMETRIES), "unexpected kernel selection geometries")
    rows = []
    for width, height in KERNEL_GEOMETRIES:
        choice = selected[(width, height)]
        require(choice.get("kind") in ("cpu_scalar", "cuda"), "unknown selected lane")
        for device_id, kind, input_mode, path in (
                ("cuda0", "cuda", "pinned", "CUDA pinned"),
                ("cuda0", "cuda", "pageable", "CUDA pageable"),
                ("cpu0", "cpu_scalar", "host", "CPU scalar")):
            row = table.get((width, height, device_id, input_mode))
            require(row is not None, "missing kernel row")
            lane = "device" if kind == "cuda" else "host"
            contract = {
                "scope": "kernel-only",
                "operation": "wavelet_pyramid",
                "precision": "int16",
                "levels": 3,
                "channels": 3,
                "width": width,
                "height": height,
                "device_lane": lane,
                "input_mode": input_mode,
                "timing_boundary": "total_ms around launch+sync" if kind == "cuda"
                                   else "cpu scalar path total_ms",
            }
            label = class_id("kernel", contract)
            if kind == "cuda":
                fields = (row["total_ms"], row["compute_ms"], row["h2d_ms"], row["d2h_ms"],
                          row["wait_ms"], row["h2d_staging_bytes"], row["implicit_sync_count"],
                          row["vram_bytes"])
            else:
                fields = (row["total_ms"], row["compute_ms"], "", "", "", "", "", "")
            rows.append((label, lane, path, width, height, input_mode, row["runs"],
                         *fields, row.get("band_count", ""), choice["kind"]))
    # The harness selects the fastest admitted sample for the geometry.
    for width, height in KERNEL_GEOMETRIES:
        choice = selected[(width, height)]
        key = (width, height, "cpu0" if choice["kind"] == "cpu_scalar" else "cuda0",
               "host" if choice["kind"] == "cpu_scalar" else "pinned")
        require(abs(choice.get("milliseconds", -1) - table[key]["total_ms"]) <= 1e-9,
                "selection value disagrees with its measurement")
    return rows


def tables():
    metal, metal_digest = artifact_snapshot(REPO_ROOT, METAL_PATH)
    require(metal_digest == METAL_DIGEST, "unreviewed Metal evidence")
    kernel, kernel_digest = artifact_snapshot(REPO_ROOT, KERNEL_PATH)
    require(kernel_digest == KERNEL_DIGEST, "unreviewed kernel evidence")
    return metal_rows(metal), metal_control_rows(metal), kernel_rows(kernel)


def _lf(raw):
    return raw.replace(b"\r\n", b"\n")


def evidence_matches_merged_source(repo_root=REPO_ROOT):
    """The S7 receipt copy must match its merged source after LF normalisation."""
    root = Path(repo_root)
    return _lf((root / KERNEL_SOURCE_PATH).read_bytes()) == _lf((root / KERNEL_PATH).read_bytes())
