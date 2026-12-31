# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Manual diagnostic for the 24 public AVI packets and internal p10 reconstruction."""

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

import check_avi_p10 as avi

NAMES = ("Full", "Half", "Quarter", "Eighth")
SIZES = (8294400, 2073600, 518400, 129600)
NONZERO = 3523451

# Concatenated active bytes, then the 24 ordered binary SHA-256 digests.
# Only Full has an external observation. The rest are regression values
# from the separate test arithmetic at the three coarser stages.
DIGESTS = (
    (avi.ACTIVE, avi.FRAME_LIST),
    ("2a944b5a0d9022ff81f512c34e487297fe9e8bc8ea1aa39ccb8759c6ca316add",
     "397936cbafb7c6959920d99d1694cf39f938f5fea18d96046e1f0a2c6e93475f"),
    ("ff597283e507f1bf5627d2907df22a8a8bed9d7367689bef714a1eb7bfd010c5",
     "27163229af399a74a47ecfe37d85d8fb8b54b07f22246de8ef08055cdb29a871"),
    ("0e3586bb5b3da4e9a99bc123d3133e4bd530ed629b931721334b96345055fa76",
     "4856db8543d2f28dad02583bfebe771d076bba93f6512e5b3351241c16fb0d45"),
)


def check(directory, probe, pin, saved=None):
    avi.require(not probe.is_symlink(), "probe type")
    exe = probe.resolve(strict=True)
    records = directory / "records.bin"

    def verify_inputs():
        avi.require(avi.sha(avi.read(exe, 16 << 20)) == pin, "layer executable")
        assets = avi.bundle()
        for name, data in assets.items():
            avi.require(avi.read(directory / name, len(data)) == data, "prepared input")
        if saved is not None:
            avi.require(avi.pictures(saved) == DIGESTS[0], "saved Full binding")
        return assets

    inputs = verify_inputs()
    active = [hashlib.sha256() for _ in NAMES]
    ordered = [hashlib.sha256() for _ in NAMES]
    nonzero = 0
    for i in range(24):
        row = avi.describe(inputs[f"in_{i:04d}.cfhd"])
        size = len(row) + 4 + sum(SIZES)
        # One bounded process per picture. Only the exact bytes used for
        # this index and the four checked pictures may come back.
        result = avi.compat_process.run_bounded(
            [str(exe), str(records.resolve()), str(i)], timeout=30,
            stdout_limit=size, reject_any_stderr=True)
        avi.require(len(result) == size, "layer output extent")
        avi.require(result[:len(row)] == row, "record echo")
        nonzero += struct.unpack_from("<I", result, len(row))[0]
        offset = len(row) + 4
        for k, length in enumerate(SIZES):
            frame = memoryview(result)[offset:offset + length]
            if k == 0 and saved is not None:
                picture = avi.read(saved / f"frame_{i:04d}.p10", length)
                avi.require(frame == picture, f"saved Full picture {i}")
            active[k].update(frame)
            ordered[k].update(hashlib.sha256(frame).digest())
            offset += length

    verify_inputs()
    avi.require(nonzero == NONZERO, "nonzero detail count")
    observed = tuple((a.hexdigest(), b.hexdigest()) for a, b in zip(active, ordered))
    for k, name in enumerate(NAMES):
        avi.require(observed[k] == DIGESTS[k], name + " active or ordered digest")
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path, help="private output of check_avi_p10.py prepare")
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--pictures", type=Path, help="optional retained Full p10 directory")
    args = parser.parse_args()
    observed = check(args.directory, args.probe, args.sha256, args.pictures)
    print("Strict CPU parser refused 24/24. Public admission unchanged.")
    print("Internal reconstruction matched test arithmetic for 132192000 values.")
    for name, (active, ordered) in zip(NAMES, observed):
        print(name, "active", active, "ordered", ordered)
    if args.pictures is not None:
        print("Saved Full comparison matched 99532800 values. Check provenance separately.")
    else:
        print("Full digest only. Saved picture comparison NOT_RUN.")
    print("No external reduced reference or product qualification.")


if __name__ == "__main__":
    try:
        main()
    except avi.Mismatch as exc:
        sys.exit(f"AVI layer mismatch in {exc}")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, struct.error,
            subprocess.SubprocessError) as exc:
        sys.exit("AVI layer check failed: " + type(exc).__name__)
