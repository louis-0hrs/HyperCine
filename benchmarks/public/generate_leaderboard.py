# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Validate the entire database before rendering the historical tables."""
import argparse
import csv
import io

import neon_sessions
import research
import studies
import validate
import windows_sessions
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


def render(title, intro, headings, data, precision, links=False, short_first=False):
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
        if short_first:
            cells[0] = cells[0][:15]
        if links:
            cells[0] = cells[0][:15]
            cells[1] = "[record](submissions/" + cells[1] + ".json)"
            cells[2:5] = []
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n", stream.getvalue()


def sessions():
    data = neon_sessions.table()
    # Pair scalar and NEON only inside the validated geometry, quality and
    # diagnostic contract. The CSV keeps all original cells for each mode.
    pairs = []
    for scalar, neon in zip(data[::2], data[1::2]):
        require(scalar[0] == neon[0] and (scalar[6], neon[6]) == ("scalar", "neon"),
                "unpaired CPU session")
        pairs.append((scalar[0], scalar[3] + "×" + scalar[4], scalar[5],
                      "full" if scalar[7] == "full" else "off",
                      *(float(row[i]) for i in (8, 11, 13) for row in (scalar, neon))))
    page, _ = render("M2 Pro · CPU encode sessions",
        "29 December 2026 · Research on one Apple M2 Pro. Each row pairs the scalar and NEON "
        "CG709 and wavelet paths. Both use the same NEON block quantizer and host writer. "
        "Full and disabled coefficient hashing have separate classes.\n\n"
        "Each mode pooled 96 timed BGRA8 encodes across three processes after four warmups per process. "
        "FPS uses total encode time. P50 and P95 are measured call latencies in milliseconds. "
        "[All 48 rows and full class IDs](neon-sessions.csv) · "
        "[Method and limits](../../docs/validation/NEON_SESSIONS_20261229.md)",
        ("Class", "Size", "Quality", "Hash", "Scalar FPS", "NEON FPS",
         "Scalar P50", "NEON P50", "Scalar P95", "NEON P95"),
        pairs, {i: 3 for i in range(6, 10)}, short_first=True)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["Class", *neon_sessions.HEADER.split(",")])
    writer.writerows(data)
    return page, stream.getvalue()


def win_sessions():
    data = windows_sessions.table()
    md_rows = [
        (r[0], r[1], r[2], r[3], f"{r[6]}×{r[7]}", r[8], r[9],
         float(r[11]), float(r[12]), float(r[13]), float(r[14]), f"{r[15]}/{r[10]}")
        for r in data
    ]
    page, _ = render("Windows 11 x64 · Ryzen 9 5950X & RTX 4060 Ti research",
        "2 January 2027 · Research extract from paired ABBA runs across Draft PRs "
        "#917 (CPU AVX2 prescale-2), #920 (CUDA workspace reuse), #921 (CPU reduced decode), "
        "#923 (OpenCL staging fix), scratch #919+#920 (C2+C3 combined vs origin/main hybrid), "
        "and a separately scoped SDK-backed Phase 3A CUDA latency reference "
        "(pipelined steady-state FPS: 330.14 @ 1080p, 66.43 @ 4K). "
        "Comparison classes exclude hardware names, PR numbers, and measured values. "
        "Reduced-resolution decode skips omitted detail entropy (unverified). "
        "[All 30 rows and full class IDs](windows-sessions.csv)",
        ("Class", "Study", "Scope", "PR", "Size", "Mode", "Hash",
         "Base ms", "Opt ms", "Δ med ms", "% Δ", "Wins"),
        md_rows, {7: 3, 8: 3, 9: 3, 10: 2}, short_first=True)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["Class", *windows_sessions.HEADER.split(",")])
    writer.writerows(data)
    return page, stream.getvalue()


def outputs(directory=SUBMISSIONS):
    records = submissions(directory)
    speed, quality = research.tables()
    metal, metal_controls, kernel = studies.tables()
    tables = {
        "neon-sessions": sessions(),
        "windows-sessions": win_sessions(),
        "windows": render("Windows · historical CFHD encode",
            "Ryzen 9 7940HS and RTX 4090 Laptop GPU. Phase 3A.2c, FilmScan 3, BGRA8 → YUV 4:2:2. Class prefixes abbreviate the full IDs in CSV. "
            "One row per timing contract. The CPU baseline uses the upstream encoder.",
            ("Class", "Record", "CPU", "GPU", "Quality", "Width", "Height", "Input",
             "Frames", "Trials", "Median fps", "Min fps", "Max fps", "Median ms",
             "P95 ms", "Mean bytes", "Checked frames"), windows(records),
            {i: 4 for i in range(10, 15)}, links=True),
        "m2-speed": render("M2 Pro · historical 4K throughput",
            "Native 10-bit 4:2:2, four timed trials. Frames per trial include all sub-batches. "
            "VT denotes VideoToolbox hardware. CLI includes file I/O and verification. "
            "Each operation and profile has its own scope.",
            ("Operation", "Codec", "Profile", "Frames", "Median fps", "Min fps", "Max fps"),
            speed, {4: 3, 5: 3, 6: 3}),
        "m2-quality": render("M2 Pro · historical 1080p30 quality",
            "Single generation, 10-bit 4:2:2. Payload excludes containers. PSNR in dB. "
            "Zero SSE indicates exact equality in that plane. Smoke is a technical control.",
            ("Scene", "Frames", "Codec", "Profile", "Mbit/s", "PSNR Y", "PSNR Cb", "PSNR Cr",
             "SSIM Y", "SSIM Cb", "SSIM Cr"), quality, {4: 3, 8: 6, 9: 6, 10: 6}),
        "metal-4k": render("M2 Pro · research Metal 4K encode",
            "Apple M2 Pro, 28 December 2026. FilmScan 3, BGRA8 to YUV 4:2:2, synthetic inputs. "
            "Serial completed encode with full coefficient hashing; warmup frames excluded. "
            "CPU and Metal rows in one class share the same pattern, geometry and timing contract. "
            "This is a research artifact from an open PR, not a qualified cross-device ranking.",
            ("Class", "Path", "Pattern", "Width", "Height", "Frames", "Warm n",
             "Mean ms", "P50 ms", "P95 ms", "Min ms", "Max ms", "FPS", "MP/s"),
            metal, {7: 3, 8: 3, 9: 3, 10: 3, 11: 3, 12: 3, 13: 2}, short_first=True),
        "metal-4k-controls": render("M2 Pro · research Metal 4K controls",
            "Separate timing contracts for the Metal 4K study: serial encode with the diagnostic "
            "coefficient hash disabled, and the overlap pipeline slot. The slot is not a "
            "single-frame end-to-end latency.",
            ("Class", "Scope", "Path", "Pattern", "Width", "Height", "Warm n",
             "Mean ms", "P50 ms", "P95 ms", "Min ms", "Max ms", "FPS", "MP/s"),
            metal_controls, {7: 3, 8: 3, 9: 3, 10: 3, 11: 3, 12: 3, 13: 2}, short_first=True),
        "wavelet-kernel": render("Tesla M4 · kernel-only forward wavelet pyramid",
            "Windows x86_64 host and NVIDIA Tesla M4, 25 December 2026. Three-level, three-channel "
            "2-6 forward wavelet pyramid, int16, identity quantization. Kernel-only: no entropy, "
            "packet framing, decode or end-to-end encode. Host CPU and device CUDA rows are "
            "separate lanes; pinned and pageable input are separate memory contracts.",
            ("Class", "Lane", "Path", "Width", "Height", "Input", "Runs", "Total ms",
             "Compute ms", "H2D ms", "D2H ms", "Wait ms", "Staging B", "Implicit syncs",
             "VRAM B", "Bands", "Selected"),
            kernel, {7: 4, 8: 4, 9: 4, 10: 4, 11: 4}, short_first=True)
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
                path.write_bytes(body.encode("utf-8"))
            if path.read_text(encoding="utf-8") != body:
                raise ValueError("stale table " + name)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError) as error:
        parser.exit(1, "Database refused: %s\n" % error)


if __name__ == "__main__":
    main()
