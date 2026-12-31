# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""#383 manual synthetic p10 loop. See ADAPTIVE_SYNTHETIC_HD_20261230.md."""
from array import array
import csv
import io
import json
from pathlib import Path
import struct
import subprocess
import sys

import measure_macos_adaptive as hd

MODE = "synthetic-hd-cpu"
APPLE_MODE = "synthetic-hd-apple"
SOURCE = "09012a56beb771b6eb948f07814249e5fa4335f076ff77ac4082226da8158bfc"
INPUTS = (
    "448708ec75e8ccfbe319cfc98d9faddc033d6eab307d1975ac33d2d19b1e6596",
    "8ca146544e4734b117d7149e15663b9a3c2e657ae9c5eb347b3e70ec2ff4f818",
    "a1bbdc2a00444c9549a8aa32e050cbf434381721b64a3b8b906d02f99e3110c7",
    "b0f86c4499620b5bf3b2100ba7648ed1834ffb8f011c74be26d23ca0f7408e2c",
)
# First eight FilmScan 3 packets and reconstructions, then all 200 stable
# observation rows per quality in PROFILES order. Separate Windows pilots.
FS3_PREFIX = (
    "04fbf49913ba0c23fd060d0b45c43a47ac6644dadc73ac2c686e4aa9189229de",
    "190660601a86e6b27a3156ae09cdf614edf14cbf4be8d7429cad0042343af076",
)
PILOT = (
    "243c827a8d565a0395ea8eb1bfc06ec9bff953907365bd41659c008a92857932",
    "340871b327fb485049b1be76778cfb58f3740838c051afd2c8feac1c8280e50d",
    "8c583a63cfc8031626353824480db699ce1df459fa805b5160f3e1d878835f6d",
    "cfa91745874a191c8536043afbf7ffe001c50a7fcf7db8009c1d3883e3ae786a",
    "38ac78eaf966108e95354a17e57a9d07d73d8e1afb8624ea2c47eda62dc4adf4",
    "ce76ab9a0a64909cf8f4d0943f37f39877731a616b0aa8bc28f8872b64cb0f95",
)


def pictures():
    """Four top-down, tightly packed 10-bit Y, Cb, Cr images, little endian."""
    hd.require(sys.byteorder == "little" and array("H").itemsize == 2, "p10 storage")
    black = b"\x40\0" * hd.SAMPLES[0] + b"\0\x02" * hd.SAMPLES[0]

    # One unsigned 32-bit LCG stream, continued across the three planes.
    state = 0x1337BEEF
    noise = array("H")
    for _ in range(sum(hd.SAMPLES)):
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        noise.append(384 + (state >> 24))

    tiles, ramps = bytearray(), bytearray()
    for c, width in enumerate((1920, 960, 960)):
        # Different phases keep Cb/Cr swaps observable. Endpoints are inclusive.
        maximum = 940 if c == 0 else 960
        pair = [array("H", (maximum if (x // 17 + c + phase) % 2 else 64
                            for x in range(width))).tobytes() for phase in (0, 1)]
        tiles.extend(b"".join(pair[(y // 13) % 2] for y in range(1080)))
        ramp = array("H", (64 + x * (maximum - 64) // (width - 1) for x in range(width)))
        if c == 2:
            ramp.reverse()
        ramps.extend(ramp.tobytes() * 1080)
    return black, noise.tobytes(), bytes(tiles), bytes(ramps)



def order():
    frames = pictures()
    hd.require(tuple(map(len, frames)) == (hd.FRAME,) * 4 and
               tuple(map(hd.sha, frames)) == INPUTS, "input pictures")
    raw = b"".join(frames)
    hd.require(hd.sha(raw) == SOURCE, "input order")
    return raw


def check_pilot(rows, quality, apple):
    # observe_order (live) and validate_trials (offline) check both devices
    # on every row before we compare the common fields with the Windows run.
    if apple:
        rows = ({k: v for k, v in row.items() if k not in ("metal", "opencl")} for row in rows)
    hd.require(hd.row_digest(rows) == PILOT[quality - 1], "different from pilot")


def validate(obj, *, apple=False):
    hd.require(type(obj) is dict and set(obj) == {"version", "probe", "mode", "source", "trials"} and
               type(obj["version"]) is int and obj["version"] == 1 and
               obj["mode"] == (APPLE_MODE if apple else MODE) and obj["source"] == SOURCE and
               type(obj["trials"]) is dict and set(obj["trials"]) == set(hd.PROFILES), "report identity")
    hd.digest(obj["probe"])
    hd.validate_trials(obj["trials"], "apple" if apple else "cpu", INPUTS)
    for q, name in enumerate(hd.PROFILES, 1):
        check_pilot(obj["trials"][name]["rows"], q, apple)
    return obj


def run(exe, *, apple=False):
    identity = hd.sha(hd.read_file(exe, 64 * 1024 * 1024))
    raw = order()
    backend = "apple" if apple else "cpu"
    trials = {}
    for q in (6, 1, 2, 3, 4, 5):
        name = hd.PROFILES[q - 1]
        trial = hd.observe_order(exe, backend, q, raw, FS3_PREFIX, compact=True)
        check_pilot(trial["rows"], q, apple)
        trials[name] = trial
        print("Checked", backend, name, file=sys.stderr, flush=True)
    hd.require(hd.sha(hd.read_file(exe, 64 * 1024 * 1024)) == identity, "probe changed")
    return validate(dict(version=1, mode=APPLE_MODE if apple else MODE, probe=identity,
                         source=SOURCE, trials=trials), apple=apple)


def checkpoints(path, *, apple=False):
    data = hd.read_file(path, 4 * 1024 * 1024)
    result = validate(json.loads(data.decode("utf-8"), object_pairs_hook=hd.unique), apple=apple)
    text = io.StringIO(newline="")
    csv.writer(text, lineterminator="\n").writerows(hd.report(result))
    return text.getvalue().encode("ascii")


def main(args):
    hd.require(len(args) == 2 and args[0] in ("run", "csv", "run-apple", "csv-apple"),
               "use run[-apple] PROBE or csv[-apple] REPORT")
    path = Path(args[1]).absolute()
    apple = args[0] in ("run-apple", "csv-apple")
    if args[0] in ("run", "run-apple"):
        result = json.dumps(run(path, apple=apple), sort_keys=True, separators=(",", ":"), allow_nan=False)
        data = (result + "\n").encode("ascii")
    else:
        data = checkpoints(path, apple=apple)
    # Keep JSON and CSV byte-identical across shells and operating systems.
    sys.stdout.buffer.write(data)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError, RecursionError, struct.error, IndexError, KeyError,
            OverflowError, AttributeError, subprocess.SubprocessError):
        sys.exit("Synthetic HD measurement failed")
