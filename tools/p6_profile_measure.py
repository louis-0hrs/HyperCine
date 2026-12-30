#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Measure the six SDK profiles' actual per-frame tables from pinned packets.

Read-only. Extracts the band quant/scale tags the SDK wrote and compares them
against the SDK-free calculator (`quality_state_probe`). Nothing here is an
encoder: this only states whether the shared calculator reproduces the bytes
the SDK actually emitted for every profile, and if not, at which slot. An
optional report must be a new file outside the corpus in an existing directory.
Publication leaves its private staging directory in place, including on error.

The inventory digest covers the one bounded index snapshot used to select
the sequence. Every measured manifest and packet is read once against the
size and digest in that snapshot. Unselected artifacts are not opened.
"""
import argparse
import contextlib
import json
import subprocess
import struct
import sys
from pathlib import Path

from p6_output_paths import Directory, absolute_path, component, within
import verify_windows_sdk_corpus as verified

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import reference_sample as sample  # noqa: E402

PROFILES = {"low": 1, "medium": 2, "high": 3, "filmscan1": 4, "filmscan2": 5, "filmscan3": 6}
INDEX_NAME = "TRANSFER_SHA256.tsv"


def pinned_index(root):
    """Parse the transfer index from the one bounded read its digest covers.

    Returns (index digest, {relative name: (byte length, SHA-256)}). The digest
    describes the parsed bytes: a second read of the path could be a different
    object, and the report would then name a file it did not interpret.
    """
    data = verified._read_snapshot(root, INDEX_NAME, verified.MAX_INDEX_BYTES)
    records, _ = verified.parse_index_rows(data)
    for name in records:
        if name.rsplit("/", 1)[-1] in ("manifest.json", "trace.tsv"):
            verified._pin(records, name, verified.MAX_METADATA_BYTES)
    return verified.sha(data), records


def pinned_manifest(root, name, records):
    """Parse one manifest from the bytes the corpus inventory pinned."""
    data = verified.read_verified(root, name, records, verified.MAX_METADATA_BYTES)
    try:
        return json.loads(data.decode("utf-8"))
    except RecursionError:
        raise ValueError("unsupported metadata nesting") from None


def pinned_packet(root, name, records):
    """Return a packet only if it is exactly its pinned length and digest."""
    return verified.read_verified(root, name, records, verified.MAX_PACKET_BYTES)


def indexed_packets(base_name, manifest, records):
    """Resolve the whole frame list against one indexed sequence before probing."""
    prefix = base_name + "/frames/"
    sequences = {name[len(prefix):].split("/", 1)[0] for name in records
                 if name.startswith(prefix) and "/" in name[len(prefix):]}
    if len(sequences) != 1:
        raise ValueError("expected one indexed sequence")
    sequence, = sequences
    frames = manifest.get("frames") if isinstance(manifest, dict) else None
    if not isinstance(frames, list) or not frames:
        raise ValueError("missing frame list")
    packets = {}
    for frame in frames:
        idx = frame.get("frame_index") if isinstance(frame, dict) else None
        if type(idx) is not int or idx < 0 or idx in packets:
            raise ValueError("invalid or duplicate frame index")
        name = "%s%s/frame_%04d/sdk.cfhd" % (prefix, sequence, idx)
        if name not in records:
            raise ValueError("missing indexed packet")
        # Some fixtures contain only frame metadata. If the manifest also
        # declares packet pins, both must agree with the transfer snapshot.
        if "sdk_byte_length" in frame or "sdk_sha256" in frame:
            size = frame.get("sdk_byte_length")
            if type(size) is not int or (size, frame.get("sdk_sha256")) != records[name]:
                raise ValueError("manifest and index disagree on packet")
        packets[idx] = name
    return packets


def walk_tags(data, start=0, end=None, depth=0):
    """Yield (tag, value, offset, chunk_end) in file order, descending into levels.

    Band chunks (0x2000) and metadata chunks (0x4000) carry opaque payload, so
    their bodies are skipped using the same size encoding reference_sample uses.
    Level/channel chunks (0x2100, 0x2200) are containers: the band quant/scale
    tags live inside them, so those must be descended into, never skipped.
    """
    if end is None:
        end = len(data)
    if depth > 5:
        raise ValueError("excessive chunk nesting")
    at = start
    while at + 4 <= end:
        tag, value = struct.unpack_from(">hH", data, at)
        if tag < 0:
            code = -tag
            group = code & 0xFF00
            if group == 0x2000 or group == 0x4000:
                limit = at + 4 + (((code & 255) << 16) | value) * 4 if group == 0x2000 else at + 4 + value * 4
                yield tag, value, at, min(limit, end)
                at = limit
                continue
            if group in (0x2100, 0x2200):
                limit = at + 4 + (((code & 255) << 16) | value) * 4
                limit = min(limit, end)
                yield tag, value, at, limit
                yield from walk_tags(data, at + 4, limit, depth + 1)
                at = limit
                continue
        yield tag, value, at, at + 4
        at += 4


def extract_band_tables(data):
    """Map the packet's own tags onto the calculator's 36-slot band layout.

    Observed writer order per level chunk (verified against the actual bytes):
    tag 38 (level = lv+1) and tag 45 (level scale) precede the `-0x2100` chunk;
    inside it, each high-pass band is `48 b, 72, 49, 50, 51, 52, 53 quant,
    54 scale`. Levels are written 2 -> 1 -> 0 and bands 1 -> 3, while the shared
    calculator indexes `channel*12 + level*4 + band` with level ascending and
    band 0 holding the low-pass. So the packet order must be inverted here; a
    positional comparison would be wrong.

    Returns (quant, scale, level_scale) with `None` where the packet carries no
    value: the low-pass band (band 0) declares its quantization implicitly and
    has no 53/54 tag.
    """
    quant = [None] * 36
    scale = [None] * 36
    level_scale = [None] * 9
    level_of_chunk = {}
    channel, level, band = 0, None, None
    for tag, value, offset, _ in walk_tags(data):
        if tag == 62 and value in (1, 2):
            channel = value
        elif tag == 38:
            level = value - 1
        elif tag == 45 and level is not None:
            level_scale[channel * 3 + level] = value
        elif tag == 48:
            band = value
        elif tag == 53 and level is not None and band is not None:
            quant[channel * 12 + level * 4 + band] = value
        elif tag == 54 and level is not None and band is not None:
            scale[channel * 12 + level * 4 + band] = value
    return quant, scale, level_scale


def probe(binary, profile_enum, width, height, frame_index, limiter, prev_bytes, prev_over):
    out = subprocess.run(
        [str(binary), str(profile_enum), str(width), str(height), str(frame_index),
         str(limiter), str(prev_bytes), str(prev_over)],
        check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--corpus", required=True, type=Path)
    p.add_argument("--probe", required=True, type=Path)
    p.add_argument("--geometry", default="1080p-16f")
    p.add_argument("--report", type=Path,
                   help="new report outside the corpus; parent directory must exist "
                        "(private staging directory is retained)")
    args = p.parse_args()

    try:
        with contextlib.ExitStack() as stack:
            root = args.corpus.resolve()
            destination = None
            if args.report is not None:
                output = absolute_path(args.report)
                component(output.name)
                corpus = stack.enter_context(Directory.open(args.corpus))
                parent = stack.enter_context(Directory.open(output.parent))
                root = corpus.path
                if within(parent.path / output.name, corpus.path) or corpus.identity in parent.ancestors:
                    raise ValueError("report destination must be outside the corpus")
                parent.require_absent(output.name)
                corpus.visible()
                destination = (corpus, parent, output.name)
            measure(args, root, destination)
        return 0
    except (OSError, ValueError):
        # Filesystem errors can contain private corpus or report paths.
        print("FAIL profile measurement (missing, changed, or unsafe evidence or report)",
              file=sys.stderr)
        return 1


def measure(args, root, destination):
    result = {"geometry": args.geometry, "profiles": {}, "inventory": {}}

    # Fail closed on the transfer index before any packet is read.
    index_sha, records = pinned_index(root)
    result["inventory"] = {
        "index_sha256": index_sha,
        "entries": len(records),
        "bytes": sum(size for size, _ in records.values()),
    }

    for profile, enum in PROFILES.items():
        base_name = "%s/%s" % (profile, args.geometry)
        manifest_name = base_name + "/manifest.json"
        if manifest_name not in records:
            result["profiles"][profile] = {"enum": enum, "skipped": "no %s corpus for this profile" % args.geometry}
            print("%-9s SKIPPED: no %s corpus" % (profile, args.geometry), flush=True)
            continue
        manifest = pinned_manifest(root, manifest_name, records)
        packets = indexed_packets(base_name, manifest, records)
        rows, prev_bytes, limiter, over = [], 0, (8 if enum == 5 else 4 if enum == 6 else 0), 0
        for frame in manifest["frames"]:
            idx = frame["frame_index"]
            raw = pinned_packet(root, packets[idx], records)
            quants, scales, level_scales = extract_band_tables(raw)
            state = probe(args.probe, enum, frame["width"], frame["height"], idx,
                          limiter, prev_bytes, over)
            # Band 0 (the low-pass) carries no 53/54 tag in the packet: it is
            # declared implicitly. Only the 27 high-pass slots are comparable
            # positionally, so compare exactly those and state band 0 separately.
            high = [c * 12 + lv * 4 + b
                    for c in range(3) for lv in range(3) for b in (1, 2, 3)]
            p_q = {i: quants[i] for i in high}
            p_s = {i: scales[i] for i in high}
            missing_q = [i for i in high if p_q[i] is None]
            missing_s = [i for i in high if p_s[i] is None]
            quant_mismatch = [i for i in high
                              if p_q[i] is not None and p_q[i] != state["quant"][i]]
            scale_mismatch = [i for i in high
                              if p_s[i] is not None and p_s[i] != state["scale"][i]]
            # The manifest states the same tables per frame; it is a third,
            # independent statement written by the exporter, not by this script.
            man_q = frame.get("quant")
            man_s = frame.get("scale")
            row = {
                "frame_index": idx,
                "pattern": frame["pattern"],
                "sdk_bytes": len(raw),
                "sdk_quant_highpass": [p_q[i] for i in high],
                "sdk_scale_highpass": [p_s[i] for i in high],
                "sdk_lowpass_scale": [level_scales[c * 3 + lv]
                                      for c in range(3) for lv in range(3)],
                "calc_quant": state["quant"],
                "calc_scale": state["scale"],
                "calc_limiter": state["limiter"],
                "calc_overbitrate": state["overbitrate"],
                "quant_equal": not quant_mismatch and not missing_q,
                "scale_equal": not scale_mismatch and not missing_s,
                "quant_mismatch_slots": quant_mismatch,
                "scale_mismatch_slots": scale_mismatch,
                "missing_quant_slots": missing_q,
                "missing_scale_slots": missing_s,
                "manifest_quant_equal": (man_q == state["quant"]) if man_q else None,
                "manifest_scale_equal": (man_s == state["scale"]) if man_s else None,
                "packet_equals_manifest": (
                    None if man_q is None else
                    all(p_q[i] == man_q[i] and p_s[i] == man_s[i] for i in high)),
                # The limiter is not stored in the packet; it is only reachable
                # through the tables it produces. Report the feedback chain so a
                # divergence is attributable rather than implied.
                "feedback_chain": {"input_limiter": limiter,
                                   "input_prev_bytes": prev_bytes,
                                   "input_overbitrate": over,
                                   "next_limiter": state["limiter"]},
                "level_scale_tags": list(level_scales),
            }
            rows.append(row)
            prev_bytes, limiter, over = len(raw), state["limiter"], state["overbitrate"]
        result["profiles"][profile] = {
            "enum": enum,
            "manifest_frames": len(manifest["frames"]),
            "quant_all_equal": all(r["quant_equal"] for r in rows),
            "scale_all_equal": all(r["scale_equal"] for r in rows),
            "manifest_quant_all_equal": all(r["manifest_quant_equal"] for r in rows),
            "manifest_scale_all_equal": all(r["manifest_scale_equal"] for r in rows),
            "packet_equals_manifest_all": all(r["packet_equals_manifest"] for r in rows),
            "distinct_quant_vectors": sorted({json.dumps(r["sdk_quant_highpass"])
                                              for r in rows}),
            "limiter_chain": [r["feedback_chain"]["next_limiter"] for r in rows],
            "frames": rows,
        }
        entry = result["profiles"][profile]
        print("%-9s packet==calc quant/scale %s/%s  packet==manifest %s  "
              "distinct quant vectors %d  limiters %s"
              % (profile, entry["quant_all_equal"], entry["scale_all_equal"],
                 entry["packet_equals_manifest_all"],
                 len(entry["distinct_quant_vectors"]), entry["limiter_chain"][:6]),
              flush=True)

    text = json.dumps(result, indent=1, sort_keys=False)
    if destination is not None:
        corpus, parent, name = destination
        corpus.visible()
        # A pinned parent could have moved into the corpus while measuring.
        # Reopen its requested path and verify both identity and ancestry.
        with Directory.open(parent.requested) as current_parent:
            if (current_parent.identity != parent.identity or
                    within(current_parent.path / name, corpus.path) or
                    corpus.identity in current_parent.ancestors):
                raise ValueError("report parent changed or entered corpus")
            current_parent.publish(name, (text + "\n").encode("utf-8"))
        print("wrote report")
    else:
        print(text)


if __name__ == "__main__":
    sys.exit(main())
