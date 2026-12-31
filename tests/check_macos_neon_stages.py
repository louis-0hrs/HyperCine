# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Supply only pattern IDs and BGRA digests to the manual Apple CPU test."""
import hashlib
import json
from pathlib import Path
import re
import sys

from validate_windows_reference import PATTERNS, validate_frame

ROOT = Path(__file__).resolve().parents[1]
PLAN_SHA256 = "0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777"
TRACE_SHA256 = "c49fb09e862ccd3146129dc591b46d1bae1bbc687f8217806346795b72fb3a94"
SOURCES = (
    (16, "manifest", "aabd1ef9c1ebc02891c8b229f0adf85130c0218ad9d32280aadcf2df3c1ebb43",
     "tier_a", "29fd7d4c1c5e45f37898164aebfd36f87b7c2a5a4930c3e5923bfd7928eaf603"),
    (120, "phase3a_1080p_120_manifest", "67e4e8e062a561b6d2cb3ea06f563cf68e9be2a2f398f7ba7e1b745fe9b9954d",
     "sequence", "8204fb2fecaeec71d34e9da9fb118cc2cdfc6e73426ccb65e3bf00e29a0b4e13"),
)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def pinned(relative, digest):
    data = (ROOT / relative).read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, "changed reference")
    return json.loads(data)["frames"]


def corpus():
    rows = []
    for count, name, pin, mac, mac_pin in SOURCES:
        reference = pinned(f"tests/reference_corpus/{name}.json", pin)
        frames = [f for f in reference if (f["width"], f["height"]) == (1920, 1080)]
        prior = pinned(f"docs/validation/macos_filmscan3_{mac}.json", mac_pin)
        require(len(frames) == len(prior) == count, "sequence length")
        for i, (frame, old) in enumerate(zip(frames, prior)):
            validate_frame(frame)
            require(frame["frame_index"] == old["frame_index"] == i and frame["pitch"] == 7680
                    and old["normalized_sha256"] == frame["sdk_normalized_sha256"]
                    and old["sample_bytes"] == frame["sdk_byte_length"]
                    and all(old[key] == frame[key] for key in
                            ("input_sha256", "fs_rate_limiter", "previous_sample_bytes", "quant", "scale")),
                    "prior Mac record")
            # No metadata, rate state, tables or output bytes enter the probe.
            token = bytes([PATTERNS.index(frame["pattern"])]) + bytes.fromhex(frame["input_sha256"])
            prefix = [count, i, frame["input_sha256"], frame["fs_rate_limiter"],
                      frame["previous_sample_bytes"], 0, old["sample_bytes"], old["raw_sha256"],
                      *frame["quant"], *frame["scale"], *(b["sdk_coeff_fnv64"] for b in frame["bands"])]
            rows.append((token, list(map(str, prefix))))
    return rows


def plan(rows):
    data = b"".join(row[0] for row in rows)
    require(hashlib.sha256(data).hexdigest() == PLAN_SHA256, "input order")
    return data


def verify(rows, data):
    plan(rows)
    lines = data.split(b"\n")
    require(len(lines) == 137 and lines[-1] == b"", "trace length")
    for (_, prefix), line in zip(rows, lines):
        fields = line.decode("ascii").split(",")
        require(fields[:-60] == prefix and all(re.fullmatch("[0-9a-f]{64}", s) for s in fields[-60:]),
                f"sequence {prefix[0]} frame {prefix[1]} disagrees")
    require(hashlib.sha256(data).hexdigest() == TRACE_SHA256, "stage fingerprint")


def main():
    if sys.argv[1:] == ["--plan"]:
        sys.stdout.buffer.write(plan(corpus()))
    elif sys.argv[1:] == ["--check"]:
        data = sys.stdin.buffer.read(1048577)
        require(len(data) <= 1048576, "oversize trace")
        verify(corpus(), data)
        print("PASS 136 Mac scalar/NEON packets, 8160 intermediate planes")
        print("Independent Windows intermediate comparison PENDING")
    else:
        raise ValueError("use --plan or --check")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        sys.exit("Mac CPU stage check failed")
