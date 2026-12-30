# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Check the signed 1080p Windows replay, or check an actual #848 trace on a Mac."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from validate_windows_reference import CORPUS, PATTERNS, ROOT, load_manifest, validate_frame

PLAN = "0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777"
WINDOWS = "19a36a9a128d450e7380371aebbab3fce4d8c5386b1a31ac4ca444b0f8741d67"
APPLE = "c49fb09e862ccd3146129dc591b46d1bae1bbc687f8217806346795b72fb3a94"
DUMPS = {
    3: "c1750a7dc2fb7f9d0857e97048caaa6269cf5462fff56daa9738dd409b6b190b",
    6: "eebf4d15ee669a6043ab0d775fc325976dae235ba93570c5e9412e03b1bd6186",
}
ORDERS = (
    (16, "manifest", "tier_a", "29fd7d4c1c5e45f37898164aebfd36f87b7c2a5a4930c3e5923bfd7928eaf603"),
    (120, "phase3a_1080p_120_manifest", "sequence",
     "8204fb2fecaeec71d34e9da9fb118cc2cdfc6e73426ccb65e3bf00e29a0b4e13"),
)


class Mismatch(ValueError):
    """Public stage labels only, without local paths or external diagnostics."""


def require(ok, label):
    if not ok:
        raise Mismatch(label)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs():
    """Only pattern IDs and BGRA digests reach the native test."""
    plan = bytearray()
    headers = []
    for count, name, mac, pin in ORDERS:
        corpus = load_manifest(CORPUS / (name + ".json"))
        frames = [r for r in corpus["frames"] if (r["width"], r["height"]) == (1920, 1080)]
        # Use the exact historical blob, independent of checkout line endings.
        old = subprocess.run(
            ["git", "--no-optional-locks", "cat-file", "blob",
             f"HEAD:docs/validation/macos_filmscan3_{mac}.json"],
            cwd=ROOT, timeout=15, capture_output=True, check=True).stdout
        require(digest(old) == pin, "historical Mac receipt")
        prior = json.loads(old)["frames"]
        require(len(frames) == len(prior) == count, "order length")
        for i, (frame, archived) in enumerate(zip(frames, prior)):
            validate_frame(frame)
            require(frame["frame_index"] == archived["frame_index"] == i and
                    archived["normalized_sha256"] == frame["sdk_normalized_sha256"] and
                    archived["sample_bytes"] == frame["sdk_byte_length"] and
                    all(archived[k] == frame[k] for k in ("input_sha256", "previous_sample_bytes",
                                                         "fs_rate_limiter", "quant", "scale")),
                    "prior frame binding")
            plan.append(PATTERNS.index(frame["pattern"]))
            plan.extend(bytes.fromhex(frame["input_sha256"]))
            # Columns 1..110 of the Apple diagnostic, not new encoder measurements.
            fields = [count, i, frame["input_sha256"], frame["fs_rate_limiter"],
                      frame["previous_sample_bytes"], 0, archived["sample_bytes"], archived["raw_sha256"],
                      *frame["quant"], *frame["scale"], *(b["sdk_coeff_fnv64"] for b in frame["bands"])]
            headers.append(list(map(str, fields)))
    require(digest(plan) == PLAN, "input plan")
    return bytes(plan), headers


def verify(data, headers, *, apple=False):
    """Both projections must match, even for an original 170-column Mac input."""
    require(digest(data) == (APPLE if apple else WINDOWS), "whole trace")
    lines = data.decode("ascii").split("\n")
    require(len(lines) == len(headers) + 1 and not lines[-1], "row count or terminator")
    other = hashlib.sha256()
    stages = {}
    for header, line in zip(headers, lines):
        fields = line.split(",")
        require(fields[:-60] == (header if apple else header[:3]), "frame binding")
        planes = fields[-60:]
        require(all(re.fullmatch("[0-9a-f]{64}", s) for s in planes), "plane digest")
        counterpart = (header[:3] if apple else header) + planes
        other.update((",".join(counterpart) + "\n").encode("ascii"))
        stages[int(header[0]), int(header[1])] = planes
    require(len(stages) == 136 and other.hexdigest() == (WINDOWS if apple else APPLE),
            "cross-platform fingerprint")
    return stages


def layout():
    for channel, width in (("Y", 1920), ("Cr", 960), ("Cb", 960)):
        height = 1080
        yield channel, "color", width, height, "conversion"
        for level in (1, 2, 3):
            if level == 2:
                yield channel, "L2-taps", width, height, "derived"
            width //= 2
            yield channel, f"L{level}-low", width, height, "derived" if level == 2 else "row"
            yield channel, f"L{level}-high", width, height, "row-on-derived-taps" if level == 2 else "row"
            height //= 2
            for band in ("LL", "LH", "HL", "HH"):
                yield channel, f"L{level}-{band}", width, height, "spatial"


def split_dump(raw, expected):
    planes = []
    offset = 0
    for channel, name, width, height, role in layout():
        end = offset + 2 * width * height
        section = memoryview(raw)[offset:end]
        meta = dict(channel=channel, stage=name, width=width, height=height, reference=role,
                    offset=offset, bytes=end-offset, sha256=digest(section))
        planes.append(meta)
        offset = end
    require(len(raw) == offset and len(planes) == len(expected), "signed dump size")
    for p, sha in zip(planes, expected):
        require(p["sha256"] == sha, f"signed dump {p['channel']} {p['stage']}")
    return planes


def check_dumps(directory, stages):
    for frame, pin in DUMPS.items():
        path = directory / f"tier-a-{frame:04d}.i16le"
        require(path.is_file() and path.stat().st_size == 32140800, "signed dump size")
        with path.open("rb") as stream:
            raw = stream.read(32140801)
        split_dump(raw, stages[16, frame])
        require(digest(raw) == pin, f"Tier A {frame} signed dump")


def run(probe, plan, *options):
    # The native probe only writes a complete trace or one fixed-size HD dump.
    return subprocess.run([str(probe), *options], input=plan, stdout=subprocess.PIPE,
                          timeout=180, check=True).stdout


def export(probe, directory, plan, headers, stages, data):
    directory = directory.resolve()
    require(ROOT != directory and ROOT not in directory.parents, "choose private storage outside the checkout")
    directory.mkdir()
    with (directory / "windows.csv").open("xb") as stream:
        stream.write(data)
    require(digest((directory / "windows.csv").read_bytes()) == WINDOWS, "trace readback")
    records = []
    for frame in DUMPS:
        raw = run(probe, plan, "--dump", "16", str(frame))
        planes = split_dump(raw, stages[16, frame])
        target = directory / f"tier-a-{frame:04d}.i16le"
        with target.open("xb") as stream:
            stream.write(raw)
        records.append(dict(order=16, index=frame, input_sha256=headers[frame][2],
                            file=target.name, bytes=len(raw), sha256=digest(raw), planes=planes))
    check_dumps(directory, stages)
    manifest = dict(schema="windows-fs3-stages-v1", probe_sha256=digest(probe.read_bytes()),
                    input_plan_sha256=PLAN, trace_sha256=WINDOWS, frames=records,
                    layout="top-down, tight rows, signed little-endian 16-bit",
                    prescale=[0, 2, 0], spatial_divisors=[1, 1, 1, 1])
    with (directory / "manifest.json").open("x", encoding="ascii") as stream:
        json.dump(manifest, stream, indent=2)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--probe", type=Path, help="locally built Windows executable")
    source.add_argument("--mac", type=Path, help="original #848 CSV")
    source.add_argument("--windows", type=Path, help="saved Windows CSV")
    dumps = parser.add_mutually_exclusive_group()
    dumps.add_argument("--export", type=Path, help="new private directory for two Tier A dumps")
    dumps.add_argument("--check-dumps", type=Path, help="read back both signed files from a directory")
    args = parser.parse_args()
    require(not args.export or args.probe, "exports require --probe")
    plan, headers = inputs()
    if args.probe:
        probe = args.probe.resolve(strict=True)
        data = run(probe, plan)
    else:
        with (args.mac or args.windows).open("rb") as stream:
            data = stream.read(1048577)
    stages = verify(data, headers, apple=bool(args.mac))
    if args.export:
        export(probe, args.export, plan, headers, stages, data)
    if args.check_dumps:
        check_dumps(args.check_dumps, stages)
    if args.export or args.check_dumps:
        print("PASS both signed dumps and their 120 plane digests")
    print("PASS signed cross-check for 136 frames and 8160 planes, Windows SHA-256", WINDOWS)
    print("Each channel has 17 direct outputs, one row on derived taps and two derived planes.")
    print("Historical encoder internals and CUDA intermediates remain unobserved.")


if __name__ == "__main__":
    try:
        main()
    except Mismatch as exc:
        sys.exit(f"Windows stage mismatch in {exc}")
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit("Windows stage check failed: " + type(exc).__name__)
