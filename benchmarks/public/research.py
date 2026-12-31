# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Recalculate the separate M2 Pro research tables from the reviewed projection."""
import math
from statistics import median

from phase3a2c import require, rows
from validate import REPO_ROOT, artifact_snapshot

PATH = "benchmarks/public/evidence/m2-pro-20261222.json"
DIGEST = "c908e3339b6c57a30d1ad5e9bad7f06a9382c7a9201c59139e6ffd43e6bd8642"
HC = ("low", "medium", "high", "filmscan1", "filmscan2", "filmscan3")
PR = ("proxy", "lt", "standard", "hq")
SCENES = ("Smoke control", "Fine texture", "Smooth gradient", "Mixed")
PROFILES = dict(zip(HC + PR, ("Low", "Medium", "High", "FilmScan 1", "FilmScan 2",
                            "FilmScan 3", "Proxy", "LT", "422", "HQ")))


def index(records, *fields):
    result = {}
    for record in rows(records, "research evidence"):
        key = tuple(record[k] for k in fields)
        require(key not in result, "duplicate research row")
        result[key] = record
    return result


def speed(data):
    batches = index(data["speed_batches"], "boundary", "q", "trial", "sub")
    require(len(data["speed_inputs"]) == 24, "expected 24 source frames")
    results = []
    for boundary in ("A", "C"):
        for profile in HC[:2] + HC[3:5] + PR:
            hardware = profile in PR
            count = 4 if boundary == "A" and hardware else 1
            rounds = []
            for trial in range(5):
                group = [batches.pop((boundary, profile, trial, sub))
                         for sub in range(count if trial else 1)]
                for batch in group:
                    require(batch["n"] == (24 if trial else 6) and batch["seconds"] > 0
                            and batch["payload"] > 0, "invalid batch")
                    if boundary == "A" and hardware:
                        require(batch["hw_enc"] == batch["hw_dec"] == 1 and batch["decode"] > 0,
                                "missing hardware selection")
                    if boundary == "C":
                        require(math.isclose(batch["seconds"], batch["to_container"] +
                                             batch["from_container"]), "CLI duration mismatch")
                if trial:
                    rounds.append(group)
            if boundary == "C":
                operations = [("CLI roundtrip", "seconds")]
            elif hardware:
                operations = [("VT encode", "seconds"), ("VT decode", "decode")]
            else:
                operations = [("CPU encode", "seconds")]
            for operation, field in operations:
                # Keep the archived last digits stable across Python's float sum implementations.
                fps = [24 * count / math.fsum(batch[field] for batch in group) for group in rounds]
                results.append((operation, "ProRes" if hardware else "CFHD", PROFILES[profile],
                                24 * count, median(fps), min(fps), max(fps)))
    require(not batches, "unexpected speed batch")
    return results


def quality(data):
    measurements = index(data["quality_rows"], "scene", "profile")
    results = []
    for i, scene in enumerate(SCENES):
        n = 30 if i == 0 else 12
        require(len(data["quality_inputs"][str(i)]) == n, "wrong input count")
        for profile in HC + PR:
            row = measurements.pop((str(i), profile))
            sizes, errors, ssim = row["packet_bytes"], row["sse"], row["ssim"]
            require(len(sizes) == n and all(type(b) is int and b > 0 for b in sizes)
                    and len(errors) == len(ssim) == 3 and all(-1 <= v <= 1 for v in ssim),
                    "invalid quality row")
            psnr = []
            for plane, sse in enumerate(errors):
                samples = n * 1920 * 1080 // (2 if plane else 1)
                require(type(sse) is int and 0 <= sse <= samples * 1023**2, "invalid SSE")
                psnr.append(10 * math.log10(samples * 1023**2 / sse) if sse else "zero SSE")
            results.append((scene, n, "CFHD" if profile in HC else "ProRes", PROFILES[profile],
                            sum(sizes) * 240 / n / 1e6, *psnr, *ssim))
    require(not measurements, "unexpected quality row")
    return results


def tables():
    data, digest = artifact_snapshot(REPO_ROOT, PATH)
    require(digest == DIGEST and data["version"] == "m2-pro-20261222/1",
            "unreviewed M2 Pro projection")
    return speed(data), quality(data)
