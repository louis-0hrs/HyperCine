# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Run or summarize the manual #45 experiment, separate from the public database."""
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import sys

from prepare_macos_camera import CLIP, FRAME_BYTES

QUALITIES = ("filmscan1", "low", "medium", "high", "filmscan2", "filmscan3")
MODES = (("full", "serial"), ("off", "overlap"), ("off", "serial"), ("full", "overlap"))
STAGES = "allocation upload submit wait readback gpu_batch quant hash entropy framing".split()
# Digests of the ordered CPU CLI observations and full coefficient fingerprints.
EXPECTED = {
    "filmscan1": (
        "71b958c0e1f4fbb4335aa019b3c1876f0f52c13f91b76924d9bba4038fbe9efd",
        "edc25511e6d0381b9a1e024e71f2e3a7dc6604dc5c8fcd893e2f4eebc27ccaf4"),
    "low": (
        "0d9deaeb539bfc76f80ea1eb17999b2f853dc7dae41762bd8a52b15770d178cc",
        "8b114d7d7389359e5505a2a0f38fd896d49ad455c48e5262fdc9a9f16f912124"),
    "medium": (
        "fa0f97bb8b5b95fce202bef5cac37128f52b4614e8d3f6f408322ef76ef8474c",
        "90fafbd704634e47e6558c7ceb5ae61c65c8d7ba5cba9ec2822da160b917402a"),
    "high": (
        "98137087796c1515f7a2d46ede07950f804c573ffb9421b751cbbabdcbba63ea",
        "eb831e78a7c07f2fc4e08c0a7940f91159668100980f18ac41dbe5812376bcb3"),
    "filmscan2": (
        "a8a8e1072e60c02ab53b81da4063f33b91929575e01b0ba58d2367ffcb4a4c8a",
        "f52312f021bcba76ab5ef3d02482ff2aa97b2fbc8baf745e186f47c907160205"),
    "filmscan3": (
        "615a83ecf5ca746eb8bc65b7d954940027f85412916d21c5672f6294c8390532",
        "d8d93ef4f632db670ab2449e147f119384e05201c34f275297f4011d92733d36"),
}


def jobs():
    # Keep both the first process mode and first encoder from being fixed.
    for quality in QUALITIES:
        for repeat in range(5):
            for i in range(4):
                mode, schedule = MODES[(repeat + i) % 4]
                yield quality, mode, schedule, ("cpu" if (repeat + i // 2) % 2 == 0 else "metal")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def distinct(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate key")
    return result


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value), "digest")
    return bytes.fromhex(value)


def integer(value, low=0, high=2 ** 48):
    require(type(value) is int and low <= value <= high, "integer")
    return value


def ms(value, zero=False):
    require(type(value) in (float, int) and math.isfinite(value) and
            0 <= value <= 300000 and (zero or value > 0), "milliseconds")
    return value


def check(run, job):
    quality, mode, schedule, first = job
    overlap = schedule == "overlap"
    keys = "clip quality hash schedule first cpu_wall metal_wall fill frames end " \
           "dispatch stage_ms workspace device_peak rss equal power"
    require(type(run) is dict and set(run) == set(keys.split()), "report")
    require((run["quality"], run["hash"], run["schedule"], run["first"]) == job and
            run["clip"] == CLIP and run["equal"] is True, "trial identity")
    slots = 2 if overlap else 1
    expected = dict(commands=32, waits=32, color=32, wavelets=864, uploads=32,
                    overlapped_uploads=30 if overlap else 0, upload_bytes=32 * FRAME_BYTES,
                    readbacks=0, readback_bytes=0, buffers=42 * slots, generation=slots)
    require(run["dispatch"] == expected and all(type(x) is int for x in run["dispatch"].values()),
            "dispatch counters")
    require(integer(run["workspace"]) == 126489600, "workspace")
    integer(run["device_peak"], 1)
    integer(run["rss"], 1)
    require(type(run["power"]) is list and len(run["power"]) == 3, "power samples")
    for pair in run["power"]:
        require(type(pair) is list and len(pair) == 2, "power sample")
        integer(pair[0], 0, 3)
        integer(pair[1], -1, 1)
    require(type(run["stage_ms"]) is dict and set(run["stage_ms"]) == set(STAGES), "stages")
    for value in run["stage_ms"].values():
        ms(value, zero=True)
    require((run["stage_ms"]["hash"] > 0) == (mode == "full") and
            run["stage_ms"]["entropy"] > 0 and run["stage_ms"]["gpu_batch"] > 0,
            "missing or unexpected stage")
    require((ms(run["fill"], zero=True) > 0) == overlap, "fill")
    frames = run["frames"]
    require(type(frames) is list and len(frames) == 32, "frame count")
    previous = 0
    trace, hashes = bytearray(), bytearray()
    for i, f in enumerate(frames):
        require(type(f) is dict and set(f) == set(
            "index cpu_ms metal_ms input packet bytes limiter previous over tables coefficients".split()),
            "frame shape")
        require(integer(f["index"]) == i and integer(f["previous"]) == previous, "state order")
        previous = integer(f["bytes"], 1, 8 * 3840 * 2160 + 16384)
        for key in ("index", "bytes", "limiter", "previous", "over"):
            trace.extend(integer(f[key], 0, 2 ** 32 - 1).to_bytes(4, "little"))
        for key in ("input", "packet", "tables"):
            trace.extend(digest(f[key]))
        if mode == "full":
            hashes.extend(digest(f["coefficients"]))
        else:
            require(f["coefficients"] == "-", "diagnostics off")
    final = [32, f["limiter"], previous, f["over"]]
    require(run["end"] == final and all(type(v) is int for v in run["end"]), "final state")
    reference, coefficients = EXPECTED[quality]
    require(sha(trace) == reference and (mode != "full" or sha(hashes) == coefficients), "CPU reference")
    for lane in ("cpu", "metal"):
        total = math.fsum(ms(f[lane + "_ms"]) for f in frames)
        if lane == "metal":
            total += run["fill"]
        require(ms(run[lane + "_wall"]) + 0.000001 >= total, "wall interval")


def stats(times):
    ordered = sorted(times)
    n = len(ordered)
    return dict(n=n, mean=statistics.fmean(times), minimum=ordered[0], maximum=ordered[-1],
                p50=ordered[math.ceil(0.50 * n) - 1], p95=ordered[math.ceil(0.95 * n) - 1])


def summarize(runs):
    require(type(runs) is list and len(runs) == 120, "trial count")
    groups = {}
    for trial, job in zip(runs, jobs()):
        check(trial, job)
        groups.setdefault(job[:3], []).append(trial)
    results = []
    for (quality, mode, schedule), group in groups.items():
        overlap = schedule == "overlap"
        require(len(group) == 5, "repeat count")
        frames = group[0]["frames"]
        row = dict(quality=quality, hash=mode, schedule=schedule,
                   packets=sha(b"".join(digest(f["packet"]) for f in frames)),
                   packet_bytes=sum(f["bytes"] for f in frames),
                   rss=max(t["rss"] for t in group), device_peak=max(t["device_peak"] for t in group),
                   workspace=group[0]["workspace"],
                   thermal_peak=max(p[0] for t in group for p in t["power"]),
                   low_power=sorted({p[1] for t in group for p in t["power"]}),
                   stage_mean_ms={k: math.fsum(t["stage_ms"][k] for t in group) / 160 for k in STAGES})
        for lane in ("cpu", "metal"):
            slots = lane == "metal" and overlap
            times = [[f[lane + "_ms"] for f in t["frames"]] for t in group]
            wall = [t[lane + "_wall"] for t in group]
            fps = 160000 / math.fsum(wall)
            result = dict(fps=fps, mps=fps * 8.2944, fps_by_run=[32000 / x for x in wall])
            if slots:
                result.update(fill=stats([t["fill"] for t in group]),
                              slots=stats([v for a in times for v in a[4:-1]]),
                              drain=stats([a[-1] for a in times]))
            else:
                result.update(cold=stats([a[0] for a in times]),
                              latency=stats([v for a in times for v in a[4:]]))
            row[lane] = result
        results.append(row)
    return results


def run(binary, clip):
    identity = sha(binary.read_bytes())
    reports = []
    for job in jobs():
        process = subprocess.run([binary, clip, *job], capture_output=True, timeout=300)
        require(not process.returncode and not process.stderr and len(process.stdout) < 32768, "process")
        record = json.loads(process.stdout, object_pairs_hook=distinct)
        check(record, job)
        reports.append(record)
        if len(reports) % 20 == 0:
            print("Checked", job[0], file=sys.stderr, flush=True)
    require(sha(binary.read_bytes()) == identity, "binary changed")
    return dict(binary=identity, runs=reports)


def main(args):
    if len(args) == 3 and args[0] == "--run":
        result = run(Path(args[1]).absolute(), Path(args[2]))
    elif args == ["--summarize"]:
        raw = sys.stdin.buffer.read(4194305)
        require(len(raw) <= 4194304, "report size")
        document = json.loads(raw, object_pairs_hook=distinct)
        require(type(document) is dict and set(document) == {"binary", "runs"}, "document")
        digest(document["binary"])
        result = dict(binary=document["binary"], raw=sha(raw), groups=summarize(document["runs"]))
    else:
        sys.exit("Use --run BINARY CLIP.bgra or --summarize with the raw report on stdin")
    print(json.dumps(result, allow_nan=False, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, subprocess.SubprocessError):
        sys.exit("Camera benchmark check failed")
