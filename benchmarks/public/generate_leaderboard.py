# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Validate the entire database before rendering the historical tables."""
import argparse
import csv
import io

import research
import validate
from import_phase3a2c import HERE, SUBMISSIONS
from phase3a2c import require


def submissions(directory=SUBMISSIONS):
    validate._inspect(directory, directory=True)
    records = {}
    seen = set()
    for path in sorted(directory.iterdir()):
        if path.name == "README.md":
            continue
        require(path.suffix == ".json", "unexpected submission file")
        report = validate.validate(path)
        require(not report.errors, "%s: %s" % (path.name, report.sorted_errors()))
        record = report.record
        name = record["record_id"]
        key = (record["provenance"]["artifact_sha256"], record["dataset"]["resolution"],
               record["measurement"]["input_mode"])
        require(name not in records and key not in seen, "duplicate record or source row")
        records[name] = record
        seen.add(key)
    require(records, "empty database")
    return records


def windows(records):
    for name in sorted(records, key=lambda n: (records[n]["dataset"]["width"],
                                              records[n]["measurement"]["input_mode"], n)):
        record = records[name]
        m, d, e = record["measurement"], record["dataset"], record["environment"]
        yield (e["comparison_class"], name, e["cpu"], e["gpu_model"], record["codec"]["quality"],
               d["width"], d["height"], m["input_mode"], m["measured_frames"], m["trials"],
               m["median_fps"], m["min_fps"], m["max_fps"], m["median_latency_ms"],
               m["p95_latency_ms"], m["mean_sample_bytes"], m["verification_frames"])


def render(title, intro, headings, data, precision, links=False):
    """Keep numeric precision in CSV. Round only the reading view."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(headings)
    columns = headings[:2] + headings[5:] if links else headings
    lines = ["# " + title, "", intro, "", "| " + " | ".join(columns) + " |",
             "| " + " | ".join(["---"] * len(columns)) + " |"]
    for row in data:
        writer.writerow(row)
        cells = [f"{v:.{precision.get(i, 2)}f}" if isinstance(v, float) else str(v)
                 for i, v in enumerate(row)]
        if links:
            cells[0] = cells[0][:15]
            cells[1] = "[record](submissions/" + cells[1] + ".json)"
            cells[2:5] = []
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n", stream.getvalue()


def outputs(directory=SUBMISSIONS):
    records = submissions(directory)
    speed, quality = research.tables()
    tables = {
        "windows": render("Windows · historical CFHD encode",
            "Ryzen 9 7940HS and RTX 4090 Laptop GPU. Phase 3A.2c, FilmScan 3, BGRA8 → YUV 4:2:2. Class prefixes abbreviate the full IDs in CSV. "
            "One row per timing contract. The CPU baseline uses the upstream encoder.",
            ("Class", "Record", "CPU", "GPU", "Quality", "Width", "Height", "Input",
             "Frames", "Trials", "Median fps", "Min fps", "Max fps", "Median ms",
             "P95 ms", "Mean bytes", "Checked frames"), windows(records),
            {i: 4 for i in range(10, 15)}, links=True),
        "m2-speed": render("M2 Pro · historical 4K throughput",
            "Native 10-bit 4:2:2, four timed trials. Frames per trial include all sub-batches. "
            "VT denotes Apple hardware video encode or decode. CLI includes file I/O and verification. "
            "Each operation and profile has its own scope.",
            ("Operation", "Codec", "Profile", "Frames", "Median fps", "Min fps", "Max fps"),
            speed, {4: 3, 5: 3, 6: 3}),
        "m2-quality": render("M2 Pro · historical 1080p30 quality",
            "Single generation, 10-bit 4:2:2. Payload excludes containers. PSNR in dB. "
            "Zero SSE indicates exact equality in that plane. Smoke is a technical control.",
            ("Scene", "Frames", "Codec", "Profile", "Mbit/s", "PSNR Y", "PSNR Cb", "PSNR Cr",
             "SSIM Y", "SSIM Cb", "SSIM Cr"), quality, {4: 3, 8: 6, 9: 6, 10: 6})
    }
    return {name + ext: body for name, pair in tables.items()
            for ext, body in zip((".md", ".csv"), pair)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--write", action="store_true")
    args = parser.parse_args()
    try:
        for name, body in outputs().items():
            path = HERE / name
            if args.write:
                path.write_text(body, encoding="utf-8", newline="\n")
            if path.read_text(encoding="utf-8") != body:
                raise ValueError("stale table " + name)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError) as error:
        parser.exit(1, "Database refused: %s\n" % error)


if __name__ == "__main__":
    main()
