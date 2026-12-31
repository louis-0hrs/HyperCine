# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Reviewed projection of the aggregate #827 CPU session CSV."""
from fractions import Fraction
import hashlib
from pathlib import Path
import re

from phase3a2c import require
from studies import class_id
from validate import REPO_ROOT, snapshot

PATH = "benchmarks/results/macos_neon_sessions_20261229.csv"
DIGEST = "3eac0fce162464f5b121d2216a171ec21b9964f0b4479d06ce791d0866bbbeda"
CODEC = "6bf75e2ba50d20efe3f81acffce8ffce4e281085"
HARNESS = "b727cf1834efeb49d6c6830b5e34fe65d2137fb326891962817fca261485a28b"
HEADER = ("runs,frames,width,height,quality,frontend,coefficient_hash,fps,mpix_s,"
          "min_ms,median_ms,avg_ms,p95_ms,max_ms,process_peak_rss_bytes,packet_trace_sha256")
QUALITIES = ("low", "medium", "high", "filmscan1", "filmscan2", "filmscan3")


def _rates(fields, width, height):
    # The producer rounded each value independently to six decimal places.
    # Require a common possible throughput for all three rounded quantities.
    require(all(re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}", v) for v in fields),
            "invalid session metric")
    fps, mp, low, median, mean, p95, high = map(Fraction, fields)
    require(0 < low <= median <= p95 <= high and low <= mean <= high,
            "session latency order")
    half = Fraction(1, 2_000_000)
    factor = Fraction(1_000_000, width * height)
    lower = max(fps - half, (mp - half) * factor, 1000 / (mean + half))
    upper = min(fps + half, (mp + half) * factor, 1000 / (mean - half))
    require(lower <= upper, "session rate disagrees with duration or geometry")


def _class(width, height, quality, policy):
    return class_id("session", dict(
        codec_source=CODEC, harness_sha256=HARNESS,
        operation="legacy CFHD encode, BGRA8 CG709 to YUV422p10",
        width=width, height=height, pitch=4 * width + 32, quality=quality,
        generator="GeneratePhase3AFrame gray/gradient/photo/noise", seed=0x1337BEEF,
        timing="one synchronous Encode, retained state, default workers",
        coefficient_hash=policy, processes=3, warmup_per_process=4, timed_per_process=32))


def rows(raw):
    # This producer writes a fixed order of unquoted ASCII fields. Retain the
    # published decimal strings in the CSV, including the original precision.
    lines = raw.decode("ascii").split("\n")
    require(len(lines) == 50 and lines[0] == HEADER and lines[-1] == "",
            "session header or row count")
    result = []
    traces = {}
    peak = None
    for width, height in ((1920, 1080), (3840, 2160)):
        for quality in QUALITIES:
            for policy in ("full", "diagnostic_off"):
                label = _class(width, height, quality, policy)
                for isa in ("scalar", "neon"):
                    fields = lines[len(result) + 1].split(",")
                    require(len(fields) == 16 and fields[:7] == [
                        "3", "96", str(width), str(height), quality, isa, policy],
                        "session window, order or mode")
                    _rates(fields[7:14], width, height)
                    rss, trace = fields[-2:]
                    require(re.fullmatch(r"[1-9][0-9]{0,18}", rss) and peak in (None, rss),
                            "inconsistent pooled peak RSS")
                    peak = rss
                    group = (width, height, quality)
                    require(re.fullmatch(r"[0-9a-f]{64}", trace) and traces.setdefault(group, trace) == trace,
                            "session trace mismatch")
                    result.append((label, *fields))
    require(len(set(traces.values())) == 12, "repeated session profile trace")
    return result


def table(repo_root=REPO_ROOT):
    root = Path(repo_root).resolve(strict=True)
    path = root / PATH
    raw = snapshot(path, 32768, [path.parent.parent, path.parent]).replace(b"\r\n", b"\n")
    require(hashlib.sha256(raw).hexdigest() == DIGEST, "unreviewed session evidence")
    return rows(raw)
