# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Measure a pinned single-frame HyperCine CPU loop on the #383 p10 patterns."""
import argparse
import json
from pathlib import Path
import struct
import sys
import tempfile
import time

import compat_process
import measure_cfhd_generations as cf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from reference_sample import parse_sample  # noqa: E402

QUALITIES = ("low", "medium", "high", "filmscan1", "filmscan2", "filmscan3")
PATTERNS = cf.PIXEL_FORMATS["yuv422p10le"]["patterns"]
FRAME = 128 * 64 * 4
PACKET_LIMIT = 128 * 64 * 8 + 16384
STATE = ("frame_index", "fs_rate_limiter", "previous_sample_bytes", "fs_overbitrate")
FIELDS = {"n", "quality", "input", "packet", "output", "host_capacity", "state_used",
          "state_after", "quant", "scale", "coefficient_fnv64"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_probe(exe, expected):
    require(exe.is_file() and cf._executable_sha256(exe) == expected, "probe identity mismatch")


def unique_fields(pairs):
    row = dict(pairs)
    require(len(row) == len(pairs), "duplicate probe field")
    return row


def capture(exe, source, quality, count):
    require(quality in QUALITIES and type(count) is int and 1 <= count <= 50, "invalid experiment")
    cf.unpack_frame(source)
    with tempfile.TemporaryDirectory(prefix="hc383-") as directory:
        path = Path(directory) / "source.p10"
        path.write_bytes(source)
        data = compat_process.run_bounded(
            [str(exe), str(QUALITIES.index(quality) + 1), str(count), str(path)],
            timeout=60, stdout_limit=count * (4 * FRAME + 2 * PACKET_LIMIT + 4096),
            reject_any_stderr=True)
    lines = data.splitlines()
    require(len(lines) == count, "incomplete capture")
    return [json.loads(line, object_pairs_hook=unique_fields) for line in lines]


def validate_packet(packet, row):
    # This is the single-frame standalone writer layout only. Bind its declared
    # quality, native geometry, p10, prescale word and each coded quantizer.
    require(96 < len(packet) <= PACKET_LIMIT, "packet size")
    header = list(struct.iter_unpack(">hH", packet[20:96]))
    require(header[0:3] == [(10, 0), (11, 1), (12, 3)] and header[7] == (14, 10)
            and header[10:13] == [(20, 128), (21, 64), (-69, 1)]
            and header[16] == (-80, row["quality"]) and header[18] == (-83, 0x2000),
            "different packet contract")
    bands = parse_sample(packet)["bands"]
    require(len(bands) == 30, "band inventory")
    for i, band in enumerate(bands):
        c, sb = divmod(i, 10)
        require((band["channel"], band["subband"], band["lowpass"]) == (c, sb, sb == 0),
                "band order")
        offset = band["chunk_offset"]
        if sb == 0:
            require(struct.unpack_from(">HH", packet, offset - 8) == (34, 1)
                    and row["quant"][12*c:12*c+12:4] == [1, 1, 1], "lowpass quantization")
            continue
        level, orientation = divmod(sb - 1, 3)
        base = 12 * c + 4 * (2 - level)
        index = base + orientation + 1
        require(struct.unpack_from(">4H", packet, offset - 8) ==
                (53, row["quant"][index], 54, row["scale"][index]), "band tables disagree")
        if orientation == 0:
            require(struct.unpack_from(">HH", packet, band["frame_start"] - 12) ==
                    (45, row["scale"][base]), "lowpass scale")


def analyze(source, quality, count, rows, replay):
    require(type(count) is int and 1 <= count <= 50 and quality in QUALITIES, "invalid series")
    require(len(rows) == len(replay) == count and rows == replay, "fresh-process replay differs")

    def step(previous, generation):
        item = rows[generation - 1]
        require(isinstance(item, dict) and set(item) == FIELDS, "unexpected fields")
        require(type(item["n"]) is int and item["n"] == generation and
                type(item["quality"]) is int and item["quality"] == QUALITIES.index(quality) + 1,
                "generation or profile changed")
        require(item["input"] == previous.hex(), "broken generation chain")
        require(type(item["host_capacity"]) is int and item["host_capacity"] >= FRAME,
                "invalid host capacity")
        for key, length, low, high in (("quant", 36, 1, 65535), ("scale", 36, 1, 65535),
                                       ("coefficient_fnv64", 30, 0, 2**64 - 1),
                                       ("state_used", 4, 0, PACKET_LIMIT),
                                       ("state_after", 4, 0, PACKET_LIMIT)):
            values = item[key]
            require(type(values) is list and len(values) == length and
                    all(type(v) is int and low <= v <= high for v in values), "invalid encoder trace")
        require(isinstance(item["output"], str) and len(item["output"]) == 2 * FRAME and
                isinstance(item["packet"], str) and len(item["packet"]) <= 2 * PACKET_LIMIT,
                "invalid binary extent")
        packet = bytes.fromhex(item["packet"])
        validate_packet(packet, item)
        used, after = item["state_used"], item["state_after"]
        limiter = (0, 0, 0, 0, 8, 4)[QUALITIES.index(quality)]
        require(used == [0, limiter, 0, 0] and after == [1, limiter, len(packet), 0],
                "not a fresh one-frame sequence")
        require(all(item[key] == rows[0][key] for key in ("quant", "scale")),
                "settings drift within one-frame experiment")
        return bytes.fromhex(item["output"]), {
            "packet_sha256": cf.sha256(packet), "packet_bytes": len(packet),
            "state_used": dict(zip(STATE, used)), "state_after": dict(zip(STATE, after)),
            "quant": item["quant"], "scale": item["scale"],
            "coefficient_fnv64": ["%016x" % v for v in item["coefficient_fnv64"]],
            "host_pageable_capacity_bytes": item["host_capacity"],
        }

    report = cf.run_chain(source, step, count)
    # run_chain compares complete active byte strings. Verify the entire
    # remaining suffix, including packet repetition after input recurrence.
    hit = next((r for r in report["rows"] if r["earlier_equal_generation"] is not None), None)
    period = hit["generation"] - hit["earlier_equal_generation"] if hit else None
    if hit:
        for index in range(hit["generation"], count):
            require(rows[index]["input"] == rows[index-period]["input"]
                    and rows[index]["output"] == rows[index-period]["output"]
                    and rows[index]["packet"] == rows[index-period]["packet"]
                    and rows[index]["coefficient_fnv64"] == rows[index-period]["coefficient_fnv64"],
                    "non-repeating suffix after identical encoder input")
    report["first_recurrence_period"] = period
    return report


def measure(exe, expected, pattern, quality, count):
    check_probe(exe, expected)
    source = cf.pattern(pattern)
    start = time.perf_counter()
    first = capture(exe, source, quality, count)
    replay = capture(exe, source, quality, count)
    elapsed = time.perf_counter() - start
    check_probe(exe, expected)
    report = analyze(source, quality, count, first, replay)
    report.update(pattern=pattern, quality=quality, two_process_wall_seconds=elapsed)
    return report


def compact(report):
    """Portable evidence for sharing. Keep timing and all full rows in the local report."""
    result = {k: v for k, v in report.items() if k != "records"}
    result.update(schema="hypercine.cpu-host-generations.summary.v1",
                  plane_order=["Y", "U", "V"], profiles={}, sources={}, records=[])
    for record in report["records"]:
        pattern, quality, rows = record["pattern"], record["quality"], record["rows"]
        evidence = [r["step_evidence"] for r in rows]
        profile = {k: evidence[0][k] for k in ("quant", "scale", "state_used")}
        require(result["profiles"].setdefault(quality, profile) == profile, "profile differs across patterns")
        require(result["sources"].setdefault(pattern, record["source_sha256"]) == record["source_sha256"],
                "source differs across qualities")
        # A reproducible index for every generation. Exact equality and
        # recurrence have already been decided on raw bytes by analyze().
        trace = [[r["input_sha256"], e["packet_sha256"], r["output_sha256"],
                  e["coefficient_fnv64"]] for r, e in zip(rows, evidence)]
        sizes = [e["packet_bytes"] for e in evidence]
        initial, extra = rows[0]["versus_original"], rows[-1]["versus_first"]

        def planes(metrics, key):
            return [metrics[p][key] for p in result["plane_order"]]

        def psnr(value):
            return value if value == "Infinity" else round(value, 6)

        result["records"].append({
            "pattern": pattern, "quality": quality, "generations": len(rows),
            "initial_lossless": record["initial_lossless"],
            "no_extra_loss": record["no_extra_loss_in_measured_generations"],
            "stable_since": record["observed_final_stable_since_generation"],
            "first_repeat_at": next((r["generation"] for r in rows
                                     if r["earlier_equal_generation"] is not None), None),
            "period": record["first_recurrence_period"],
            "initial_changed": planes(initial, "changed_samples"),
            "final_vs_first_changed": planes(extra, "changed_samples"),
            "initial_max_abs": planes(initial, "max_abs_error"),
            "final_vs_first_max_abs": planes(extra, "max_abs_error"),
            "final_vs_first_psnr_db": [psnr(v) for v in planes(extra, "psnr_db")],
            "y_vs_source_psnr_db": [psnr(rows[n-1]["versus_original"]["Y"]["psnr_db"])
                                    for n in (1, 2, 5, 10, 25, 50) if n <= len(rows)],
            "packet_bytes_min_max": [min(sizes), max(sizes)],
            "changed_coefficient_hashes_after_first": sum(
                a != b for prev, cur in zip(evidence, evidence[1:])
                for a, b in zip(prev["coefficient_fnv64"], cur["coefficient_fnv64"])),
            "trace_sha256": cf.sha256(json.dumps(trace, separators=(",", ":")).encode()),
        })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--probe-sha256", required=True)
    parser.add_argument("--quality", choices=QUALITIES)
    parser.add_argument("--case", choices=PATTERNS)
    parser.add_argument("--preflight", action="store_true", help="measure generation one only")
    parser.add_argument("--compact", action="store_true", help="publish the summary only")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    exe = args.probe.resolve(strict=True)
    count = 1 if args.preflight else 50
    records = [measure(exe, args.probe_sha256, pattern, quality, count)
               for pattern in ([args.case] if args.case else PATTERNS)
               for quality in ([args.quality] if args.quality else QUALITIES)]
    report = {
        "schema": "hypercine.cpu-host-generations.v1",
        "probe_sha256": args.probe_sha256,
        "profile": "legacy CFHD, progressive GOP1, 128x64 yuv422p10le",
        "domain": "Y/Cb/Cr, top-down BT709 VideoSystems, 256/128/128 byte pitches",
        "conversion": "native 4:2:2 chroma grid, no resampling, color conversion, dither or active metadata",
        "pattern_seed": 0x1337BEEF,
        "encoder": "scalar, default metadata, one fresh single-frame session per generation",
        "prescale_tag_83": 0x2000,
        "decoder": "CpuHost Full, one slot, one host worker requested, synchronous",
        "repetitions": "twice per packet in one session, entire chain in two fresh processes",
        "qualification": "measurement only",
        "records": records,
    }
    data = compact(report) if args.compact else report
    cf.publish_report(args.output, (json.dumps(data, allow_nan=False, sort_keys=True, indent=2 if args.compact else None) + "\n").encode())
    print(f"Measured {len(records)} chain(s), {count} generation(s) each, with exact replay.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, struct.error):
        raise SystemExit("Native CPU measurement refused. No report published.") from None
