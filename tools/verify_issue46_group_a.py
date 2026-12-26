#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Replay the four 120-frame Windows SDK sequences against the quality lattice.

Issue #46. 4 profiles x 120 frames = 480 packets. Two independent questions:

1. Does the current shared calculator reproduce the band quant/scale tables the
   original SDK wrote into each packet? Those tables are *observable* — they are
   parsed out of the packet into `packet_band_quant_scale` — so this is a real
   comparison, not a re-derivation of our own state.
2. How many frames did the pre-#46 flat-gate logic get wrong, per profile and
   per field? That number is the whole justification for the ladder, so it is
   measured here rather than quoted.

What this cannot compare, and does not pretend to: `sdk_rate_limiter` and
`sdk_overbitrate` are recorded as `NOT_MEASURED` / `SDK_INTERNAL_STATE_NOT_OBSERVABLE`
for all 480 frames. The rate state is therefore carried forward from our own
model — the comparison is open loop in the state and closed loop only on the
tables the packet actually exposes. Any claim about the SDK's internal counters
must come from the separate state capture, not from this corpus.

Fail closed: missing file, wrong size, wrong SHA-256, wrong frame count, a probe
that exits non-zero, or a probe output that does not parse all abort the run.
There is no skip path and no partial pass. The index and the manifest are each
read once into one bounded snapshot, so the bytes that were digested are exactly
the bytes that are parsed and published: a replacement after verification cannot
be parsed, and a symlink component is refused.

Each retained artifact is interpreted from the one bounded read whose SHA-256 is
checked, so a file that was replaced, grew or exceeds its pinned length is
refused instead of being read or hashed in full. The probe binary is produced by
this run rather than pinned by the index, and it is named as a boundary.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_windows_sdk_corpus as verified  # noqa: E402

PROFILES = {"low": 1, "medium": 2, "high": 3, "filmscan1": 4}
FRAMES_PER_SEQUENCE = 120
TRANSFER_SHA256 = "62c6f4c9297d760f1f14bde73ad15f62ca254371fa8b05f55c7ddf68e1d2e0bc"
EXPECTED_RECORDS = 606  # 4x120 packets + 120 inputs + manifest + 5 provenance files


def fail(message):
    raise SystemExit("FAIL: " + message)


def read_snapshot(root, name, maximum, label):
    """Read one corpus artifact once, bounded to the extent of that open."""
    try:
        return verified._read_snapshot(root, name, maximum)
    except ValueError:
        fail(f"{label} is missing, changed or exceeds its read budget")


def load_transfer(root):
    """Parse the transfer index from the bytes whose pinned SHA-256 is checked."""
    data = read_snapshot(root, "TRANSFER_SHA256.tsv", verified.MAX_INDEX_BYTES, "transfer index")
    if verified.sha(data) != TRANSFER_SHA256:
        fail("transfer index provenance SHA-256 mismatch")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        fail("transfer index is not ASCII")
    records = {}
    for line_no, line in enumerate(text.splitlines(), 1):
        parts = line.split("\t")
        if len(parts) != 3:
            fail(f"invalid transfer record at line {line_no}")
        rel, size_text, expected = parts
        if rel in records or rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
            fail(f"unsafe or duplicate path at line {line_no}: {rel}")
        records[rel] = (int(size_text), expected)
    if len(records) != EXPECTED_RECORDS:
        fail(f"transfer inventory count mismatch: expected={EXPECTED_RECORDS} actual={len(records)}")
    return records


def load_manifest(root, records):
    """Parse and report the exact snapshot bound to the transfer-index pin."""
    try:
        data = verified.read_verified(root, "manifest.json", records,
                                      verified.MAX_METADATA_BYTES)
    except ValueError:
        fail("manifest is missing, changed or disagrees with its transfer-index pin")
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        fail("manifest is not valid UTF-8 JSON")
    return manifest, verified.sha(data)


def verify_artifact(root, rel, size, expected):
    """Hash one artifact through the single open that admits its pinned length."""
    try:
        actual = verified._hash_artifact(root, rel, verified.MAX_ARTIFACT_BYTES, exact=size)
    except ValueError:
        fail(f"artifact is missing, changed or exceeds its pinned length: {rel}")
    if actual != expected:
        fail(f"artifact SHA-256 mismatch: {rel}, expected={expected}, actual={actual}")


def probe_table_index(level, band):
    """Map a packet subband to the calculator's level-major index.

    The packet orders subbands coarse to fine: 1..3 belong to the coarsest level,
    7..9 to the finest. The calculator stores level-major with the finest level
    first, four entries per level (index 0 is the low-pass). Verified against the
    frame-0 tables of all four profiles, where quant[0] == 1 and the three
    channels are identical.
    """
    return level * 4 + band


def packet_subband(level, band):
    return 6 - 3 * level + band


def replay(probe, frames, enum_value, width, height, carry_state):
    """Drive one 120-frame sequence through a probe binary.

    Returns per-frame records with the calculator's tables and the carried state.
    """
    limiter = 0
    overbitrate = 0
    previous_bytes = 0
    out = []
    for frame in frames:
        index = frame["frame_index"]
        argv = [str(probe), str(enum_value), str(width), str(height), str(index),
                str(limiter), str(previous_bytes), str(overbitrate)]
        try:
            payload = json.loads(subprocess.check_output(argv, text=True))
        except subprocess.CalledProcessError as error:
            fail(f"probe failed on {enum_value}/{index}: {error}")
        if not isinstance(payload, dict) or any(
                not isinstance(payload.get(field), list) or len(payload[field]) != 36
                for field in ("quant", "scale")):
            fail(f"probe returned incomplete quant/scale tables on {enum_value}/{index}")
        record = {
            "frame_index": index,
            "limiter": payload["limiter"],
            "overbitrate": payload["overbitrate"],
            "quant": payload["quant"],
            "scale": payload["scale"],
            "previous_bytes": previous_bytes,
            "sdk_previous_bytes": frame["previous_sdk_sample_bytes"],
            "sdk_packet_bytes": frame["sdk_byte_length"],
        }
        out.append(record)
        if carry_state:
            limiter = payload["limiter"]
            overbitrate = payload["overbitrate"]
            previous_bytes = frame["sdk_byte_length"]
        else:
            previous_bytes = frame["sdk_byte_length"]
    return out


def validate_frames(frames, profile):
    """Reject malformed private oracle sequences before invoking the probe."""
    if len(frames) != FRAMES_PER_SEQUENCE:
        fail(f"{profile}: {len(frames)} frames, expected {FRAMES_PER_SEQUENCE}")
    previous_size = 0
    for expected_index, frame in enumerate(frames):
        if type(frame.get("frame_index")) is not int or frame["frame_index"] != expected_index:
            fail(f"{profile}: frame indices must be contiguous 0..119; "
                 f"at position {expected_index} got {frame.get('frame_index')!r}")
        size = frame.get("sdk_byte_length")
        if type(size) is not int or size <= 0:
            fail(f"{profile}/{expected_index}: invalid SDK packet byte length")
        # Original capture uses null only for frame zero (no prior packet).
        previous = frame.get("previous_sdk_sample_bytes")
        initial_null = expected_index == 0 and "previous_sdk_sample_bytes" in frame and previous is None
        if not initial_null and (type(previous) is not int or previous != previous_size):
            fail(f"{profile}/{expected_index}: previous SDK packet byte chain broken "
                 f"(expected {previous_size}, got "
                 f"{frame.get('previous_sdk_sample_bytes')!r})")
        previous_size = size
        validate_band_table(frame, profile)


def validate_band_table(frame, profile):
    """Require every observable high-pass quant/scale pair exactly once."""
    index = frame["frame_index"]
    entries = frame.get("packet_band_quant_scale")
    if not isinstance(entries, list) or not entries:
        fail(f"{profile}/{index}: missing packet band tables")
    required = {(ch, subband) for ch in range(3) for subband in range(1, 10)}
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            fail(f"{profile}/{index}: malformed packet band entry")
        channel, subband = entry.get("channel"), entry.get("subband")
        if type(channel) is not int or type(subband) is not int or not (
                0 <= channel < 3 and 0 <= subband < 10):
            fail(f"{profile}/{index}: unexpected packet subband")
        key = (channel, subband)
        if key in seen:
            fail(f"{profile}/{index}: duplicate packet subband {key}")
        seen.add(key)
        if key in required:
            for field in ("quant_53", "scale_54"):
                value = entry.get(field)
                if type(value) is not int:
                    fail(f"{profile}/{index}: missing or invalid {field} at {key}")
    missing = required - seen
    if missing:
        fail(f"{profile}/{index}: missing high-pass subbands {sorted(missing)}")


def compare(replayed, frames):
    """Compare all packet tables; no zip truncation or missing-table passes."""
    if len(replayed) != len(frames):
        fail(f"replay length mismatch: replay={len(replayed)} corpus={len(frames)}")
    divergence = {"frames": 0, "quant_entries": 0, "scale_entries": 0,
                  "frames_missing_tables": 0, "first": None}
    for record, frame in zip(replayed, frames):
        if record["frame_index"] != frame["frame_index"]:
            fail(f"replay index mismatch: {record['frame_index']} != {frame['frame_index']}")
        validate_band_table(frame, "compare")
        band = frame["packet_band_quant_scale"]
        by_subband = {(entry["channel"], entry["subband"]): entry for entry in band}
        frame_bad_quant = 0
        frame_bad_scale = 0
        first_detail = None
        for channel in range(3):
            for level in range(3):
                for band_index in range(1, 4):
                    key = (channel, packet_subband(level, band_index))
                    entry = by_subband.get(key)
                    if entry is None:
                        fail(f"packet frame {record['frame_index']} lacks subband {key}")
                    at = channel * 12 + probe_table_index(level, band_index)
                    if record["quant"][at] != entry["quant_53"]:
                        frame_bad_quant += 1
                        if first_detail is None:
                            first_detail = (f"quant ch{channel} level{level} band{band_index} "
                                            f"expected={entry['quant_53']} got={record['quant'][at]}")
                    if record["scale"][at] != entry["scale_54"]:
                        frame_bad_scale += 1
                        if first_detail is None:
                            first_detail = (f"scale ch{channel} level{level} band{band_index} "
                                            f"expected={entry['scale_54']} got={record['scale'][at]}")
        if frame_bad_quant or frame_bad_scale:
            divergence["frames"] += 1
            divergence["quant_entries"] += frame_bad_quant
            divergence["scale_entries"] += frame_bad_scale
            if divergence["first"] is None:
                divergence["first"] = {"frame_index": record["frame_index"], "detail": first_detail}
    return divergence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True, type=Path,
                        help="group-a-sequences directory (read only)")
    parser.add_argument("--probe", required=True, type=Path,
                        help="the current quality_state_probe binary")
    parser.add_argument("--baseline-probe", type=Path,
                        help="optional probe built from the pre-#46 quality_state.cpp")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = args.corpus.resolve()
    if not args.probe.is_file():
        fail(f"probe not found: {args.probe}")

    records = load_transfer(root)
    for index, (rel, (size, expected)) in enumerate(records.items(), 1):
        verify_artifact(root, rel, size, expected)
        if index % 120 == 0:
            print(f"verified corpus hashes {index}/{len(records)}", flush=True)

    manifest, manifest_sha256 = load_manifest(root, records)
    session_list = manifest["sessions"]
    sessions = {session["profile"]: session for session in session_list}
    if len(session_list) != len(PROFILES) or set(sessions) != set(PROFILES):
        fail(f"manifest sessions {sorted(sessions)} != expected {sorted(PROFILES)}")

    profile_geometry = manifest["profile"]
    width, height = profile_geometry["width"], profile_geometry["height"]
    if type(width) is not int or type(height) is not int or (width, height) != (1920, 1080):
        fail("unexpected Group A geometry")

    report = {"schema": 1, "corpus_files": len(records), "manifest_sha256": manifest_sha256,
              "geometry": f"{width}x{height}", "profiles": {}, "totals": {}}
    total_frames = 0
    total_bad = 0
    baseline_total_bad = 0

    for profile, enum_value in PROFILES.items():
        frames = sessions[profile]["frames"]
        validate_frames(frames, profile)
        if sessions[profile]["sequence"] != "sequence-120f":
            fail(f"{profile}: unexpected sequence {sessions[profile]['sequence']}")

        current = replay(args.probe, frames, enum_value, width, height, carry_state=True)
        divergence = compare(current, frames)

        entry = {
            "frames": len(frames),
            "packets_compared": len(frames),
            "divergent_frames": divergence["frames"],
            "divergent_quant_entries": divergence["quant_entries"],
            "divergent_scale_entries": divergence["scale_entries"],
            "frames_without_packet_tables": divergence["frames_missing_tables"],
            "first_divergence": divergence["first"],
            "overbitrate_trace": [record["overbitrate"] for record in current],
            "limiter_trace": [record["limiter"] for record in current],
            "sdk_state": "NOT_OBSERVABLE (all 120 frames)",
        }
        total_frames += len(frames)
        total_bad += divergence["frames"]

        if args.baseline_probe is not None:
            baseline = replay(args.baseline_probe, frames, enum_value, width, height, carry_state=True)
            baseline_divergence = compare(baseline, frames)
            entry["baseline_divergent_frames"] = baseline_divergence["frames"]
            entry["baseline_divergent_quant_entries"] = baseline_divergence["quant_entries"]
            entry["baseline_divergent_scale_entries"] = baseline_divergence["scale_entries"]
            entry["baseline_first_divergence"] = baseline_divergence["first"]
            baseline_total_bad += baseline_divergence["frames"]

        report["profiles"][profile] = entry

    report["totals"] = {
        "packets_compared": total_frames,
        "divergent_frames": total_bad,
        "baseline_divergent_frames": baseline_total_bad if args.baseline_probe else None,
        "rate_state_axis": "not comparable: the corpus records no SDK internal state",
        "conformance_claim": "none",
    }

    if args.json:
        print(json.dumps(report, indent=1))
    else:
        print(f"corpus        {len(records)} files, all sizes and SHA-256 verified")
        print(f"geometry      {width}x{height}, 4 profiles x {FRAMES_PER_SEQUENCE} frames")
        for profile, entry in report["profiles"].items():
            line = (f"{profile:10s} frames={entry['frames']:3d} "
                    f"divergent={entry['divergent_frames']:3d} "
                    f"quant_entries={entry['divergent_quant_entries']:3d} "
                    f"scale_entries={entry['divergent_scale_entries']:3d}")
            if "baseline_divergent_frames" in entry:
                line += f" | pre-#46 divergent={entry['baseline_divergent_frames']:3d}"
            print(line)
            if entry["first_divergence"]:
                print(f"           first: frame {entry['first_divergence']['frame_index']} "
                      f"{entry['first_divergence']['detail']}")
        print(f"TOTAL packets {total_frames}, divergent frames {total_bad}")
        if args.baseline_probe:
            print(f"pre-#46 total divergent frames {baseline_total_frames_display(report)}")
        print("SDK rate state: NOT OBSERVABLE in this corpus (not a pass)")

    # Closed loop on the axis the packet actually exposes: any divergence between
    # the current calculator and a packet-parsed table is a failure, not a number
    # to report. Otherwise this script would "pass" while the encoder drifts.
    if total_bad:
        fail(f"{total_bad} of {total_frames} frames diverge from the packet tables")
    print(f"PASS {total_frames}/{total_frames} packets match on every observable band table")
    return 0


def baseline_total_frames_display(report):
    return report["totals"]["baseline_divergent_frames"]


if __name__ == "__main__":
    sys.exit(main())
