# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Prepare the manual Metal scratch comparison and check both reports."""
import hashlib
from pathlib import Path
import re
import sys

from validate_windows_reference import PATTERNS, load_manifest, validate_frame

ROOT = Path(__file__).resolve().parents[1]
PLAN = "0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777"
PLAIN = "73141c3a44fc1ddcb08c5a03d6a6182f0ce70997239377c1afbb3faaad42ae25"
OBSERVED = "630806ae6a9d85b06aefbe5fe8d5f38b9f55d28cea23a71add669f42506bf9ef"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def caller():
    metal = ROOT / "src/metal"
    source = (metal / "filmscan3_metal.mm").read_bytes()
    shader = (metal / "filmscan3.metal").read_bytes()
    template = (metal / "filmscan3_msl.h.in").read_bytes()
    require(sha(source) == "836c72115c1167bd6e336756fbdd4d89c6ee73c812b965fc7a2d589c7bdae650", "caller")
    require(sha(shader) == "87a4f4d5a20ca7fcd2a6e19c695fd082d2443823f047e6fc4565e3fcbadf06fe", "shader")
    generated = (ROOT / "build/generated/filmscan3_msl.h").read_bytes()
    require(sha(generated) == "323687aab6d87ec971d35cb1b0beca1282ebb15096b9f9fea3a20d97479b1b5f"
            and template.replace(b"@HYPERCINE_FILMSCAN3_MSL@", shader) == generated, "embedded shader")
    # Add a single call to a disposable copy after both vertical dispatches.
    # No production file is opened for writing. The shader is unmodified.
    site = b"[encoder endEncoding];timing_.wavelet_dispatches+=3;"
    observe = (b"\n            ::scratch::Record(command, c, l, src.width, src.height, src.stride, "
               b"src.buffer, dst[0].stride, pool.low.buffer, pool.high.buffer);")
    require(source.count(site) == 1, "insertion site")
    return source.replace(site, site + observe)


def inputs():
    frames = []
    for name, count in (("manifest", 16), ("phase3a_1080p_120_manifest", 120)):
        manifest = load_manifest(ROOT / "tests/reference_corpus" / (name + ".json"))
        order = [x for x in manifest["frames"] if (x["width"], x["height"]) == (1920, 1080)]
        require(len(order) == count, "sequence length")
        for i, f in enumerate(order):
            validate_frame(f)
            require(f["frame_index"] == i, "frame order")
            frames.append(f)
    plan = b"".join(bytes([PATTERNS.index(f["pattern"])]) + bytes.fromhex(f["input_sha256"]) for f in frames)
    require(len(plan) == 4488 and sha(plan) == PLAN, "input plan")
    return plan, frames


def compare(raw):
    _, frames = inputs()
    lines = raw.split(b"\n")
    require(len(lines) == 653 and not lines[-1], "reports")
    plain, observed = lines[:326], lines[326:-1]
    row = 0
    for native in (0, 1):
        for w, h, count in ((1920, 1080, 16), (1920, 1080, 120), (3840, 2160, 16), (128, 24, 11)):
            previous = 0
            for i in range(count):
                fields = observed[row].decode("ascii").split(",")
                require(len(fields) == 32 and plain[row] == ",".join(fields[:11]).encode("ascii"),
                        "unobserved control")
                require(fields[:5] == list(map(str, (w, h, count, native, i))) and
                        fields[9:11] == [str(previous), "0"], "timeline")
                require(all(re.fullmatch("[0-9a-f]{64}", s) for s in fields[11:]), "stage digest")
                if w == 1920:
                    f = frames[i + (16 if count == 120 else 0)]
                    require(fields[5] == f["input_sha256"] and fields[6] == str(f["sdk_byte_length"]) and
                            fields[8] == str(f["fs_rate_limiter"]), "HD input or state")
                if native:
                    other = observed[row - 163].decode("ascii").split(",")
                    require(fields[:3] == other[:3] and fields[4:] == other[4:], "native comparison")
                previous = int(fields[6])
                row += 1
    require(row == 326 and sha(b"\n".join(plain) + b"\n") == PLAIN and
            sha(b"\n".join(observed) + b"\n") == OBSERVED, "receipt")


def main():
    if sys.argv[1:] == ["--plan"]:
        sys.stdout.buffer.write(inputs()[0])
    elif sys.argv[1:] == ["--caller"]:
        sys.stdout.buffer.write(caller())
    elif sys.argv[1:] == ["--check"]:
        data = sys.stdin.buffer.read(1048577)
        require(len(data) <= 1048576, "oversize reports")
        compare(data)
        print("PASS 326 Metal packets, 5868 horizontal planes, 978 separate tap checks")
    else:
        raise ValueError("use --plan, --caller or --check")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration):
        sys.exit("Metal scratch check failed")
