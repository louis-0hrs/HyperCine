# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Compare the #383 CPU loop with internal Metal and OpenCL encoders."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import time

import measure_cpu_host_generations as native
from measure_cpu_host_generations import require

BACKENDS = ("cpu", "metal", "opencl")
REFERENCE = native.ROOT / "docs/validation/ISSUE383_CPU_HOST_GENERATIONS_20261229.json"
REFERENCE_SHA256 = "49353d24fb69a29335f8dbe2e08f81c10b65420af9616822f43fcdcde017bc48"


def reference():
    data = REFERENCE.read_bytes()
    require(native.cf.sha256(data) == REFERENCE_SHA256, "reference changed")
    return json.loads(data)


def packed(data):
    # Keep booleans and floating-point substitutions distinct from integers.
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def counters(backend, n):
    if backend == "metal":
        return dict(backend=backend, dispatches=27*n, commands=n, waits=n, color=0, uploads=3*n,
                    uploaded_bytes=n*native.FRAME, overlap=0, readbacks=0, readback_bytes=0,
                    buffers=41, workspace=1, peak_bytes=92160)
    require(backend == "opencl", "unexpected backend")
    return dict(backend=backend, dispatches=27*n, reads=54*n, buffers=81*n,
                buffers_live=0, bytes_live=0, peak_bytes=native.FRAME)


def check_lane(backend, rows, cpu):
    require(0 < len(rows) == len(cpu), "incomplete chain")
    device = None
    for n, (row, expected) in enumerate(zip(rows, cpu), 1):
        require(type(row) is dict, "malformed generation")
        common = row.copy()
        if backend != "cpu":
            device = common.pop("device", None)
            require(packed(device) == packed(counters(backend, n)), "device counters disagree")
        require(packed(common) == packed(expected), "generation differs from CPU")
    return device


def measure_case(probes, pattern, quality, count):
    source = native.cf.pattern(pattern)
    devices, seconds = {}, {}
    for backend in BACKENDS:
        exe, expected = probes[backend]
        native.check_probe(exe, expected)
        start = time.perf_counter()
        first = native.capture(exe, source, quality, count)
        replay = native.capture(exe, source, quality, count)
        seconds[backend] = time.perf_counter() - start
        native.check_probe(exe, expected)
        if backend == "cpu":
            check_lane(backend, replay, first)
            cpu = first
            result = native.analyze(source, quality, count, first, replay)
        else:
            # Compare the complete raw traces from BOTH GPU processes. Only
            # device counters are separate. Compute the shared metrics once.
            devices[backend] = check_lane(backend, first, cpu)
            check_lane(backend, replay, cpu)
    result.update(pattern=pattern, quality=quality, two_process_seconds=seconds)
    return result, devices, cpu


def measure(probes, count, details=False):
    require(count in (1, 50), "unsupported run length")
    pins = {name: probes[name][1] for name in BACKENDS}
    require(len(set(pins.values())) == 3, "three distinct probes required")
    for exe, expected in probes.values():
        native.check_probe(exe, expected)
    baseline = reference()
    records, peaks = [], []
    raw = hashlib.sha256()
    for pattern in native.PATTERNS:
        for quality in native.QUALITIES:
            result, devices, rows = measure_case(probes, pattern, quality, count)
            records.append(result)
            for row in rows:
                packet = bytes.fromhex(row["packet"])
                raw.update(struct.pack("<I", len(packet)) + packet + bytes.fromhex(row["output"]))
            if quality == "filmscan3":
                peaks.extend(float(p["psnr_db"]) for r in result["rows"]
                             for p in r["versus_original"].values())
    require(len(records) == 30 and min(peaks) > 35, "coverage or FilmScan 3 quality")
    summary = native.compact(dict(records=records))
    for key in ("plane_order", "sources", "profiles"):
        require(packed(summary[key]) == packed(baseline[key]), "source or profile changed")
    if count == 50:
        require(packed(summary["records"]) == packed(baseline["records"]), "CPU reference differs")
    for exe, expected in probes.values():
        native.check_probe(exe, expected)
    report = dict(schema="hypercine.apple-generations.v1", probe_sha256=pins,
                  cpu_reference_sha256=REFERENCE_SHA256, full_reference_match=(count == 50),
                  profile=baseline["profile"], decoder=baseline["decoder"], pattern_seed=baseline["pattern_seed"],
                  cases=len(records), generations_per_case=count, processes_per_backend_per_case=2,
                  active_values_per_backend_per_pass=len(records)*count*native.FRAME//2,
                  last_device_counters_per_process=devices, packet_and_picture_sha256=raw.hexdigest(),
                  minimum_filmscan3_plane_psnr_db=round(min(peaks), 6),
                  qualification="synthetic single-picture measurement only")
    if details:
        report["records"] = records
    return report


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid arguments")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    for name in BACKENDS:
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--preflight", action="store_true", help="generation one only")
    parser.add_argument("--details", action="store_true", help="include local metrics and process timings")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    probes = {name: (getattr(args, name).resolve(strict=True), getattr(args, name + "_sha256"))
              for name in BACKENDS}
    report = measure(probes, 1 if args.preflight else 50, args.details)
    data = json.dumps(report, sort_keys=True, allow_nan=False, indent=None if args.details else 2)
    native.cf.publish_report(args.output, (data + "\n").encode())
    print("All measured Apple generations matched.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, struct.error):
        raise SystemExit("Apple generation measurement refused.") from None
