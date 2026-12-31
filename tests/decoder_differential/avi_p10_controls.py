# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Manual negative controls for check_avi_p10.py. Use only private copies."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import check_avi_p10 as audit


# The C++ probe writes diagnostics on text-mode stderr. Route that stream
# directly to the bounded reader and forbid even one byte on native stdout.
# Only the probe's documented refusal (exit 1) succeeds in the relay.
EOL = os.linesep.encode("ascii")
_REFUSAL_RELAY = """
import subprocess
import sys
status = subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL,
                         stdout=sys.stderr, stderr=sys.stdout)
sys.exit(0 if status == 1 else 1)
"""


def expect_refusal(command, expected):
    result = audit.compat_process.run_bounded(
        [sys.executable, "-I", "-B", "-S", "-c", _REFUSAL_RELAY, *command],
        timeout=90, stdout_limit=128, reject_any_stderr=True)
    audit.require(result == expected + EOL, "unexpected native result")


def mismatch(frame, plane, x, y, expected, actual):
    location = (f"frame={frame} plane={plane} x={x} y={y} "
                f"expected={expected} actual={actual}").encode("ascii")
    return location + EOL + b"p10 mismatch"


def reject(label, operation, *args):
    try:
        operation(*args)
    except audit.Mismatch as exc:
        audit.require(str(exc) == label, "unexpected refusal")
        return 1
    raise audit.Mismatch("accepted altered input")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--pictures", type=Path, required=True)
    args = parser.parse_args()
    audit.check(args.directory, args.probe, args.sha256, args.pictures)
    exe = args.probe.resolve(strict=True)

    def verify(path, pin=args.sha256):
        audit.check(args.directory, exe, pin, path)

    with tempfile.TemporaryDirectory() as td:
        private = Path(td)
        audit.require(audit.ROOT not in private.resolve().parents, "private temporary directory")
        folder = private / "frames"
        folder.mkdir()
        count = reject("arithmetic executable", verify, args.pictures, "0" * 64)
        count += reject("picture inventory", audit.pictures, folder)
        for i in range(24):
            name = f"frame_{i:04d}.p10"
            (folder / name).write_bytes(audit.read(args.pictures / name, 8294400))
        audit.require(audit.pictures(folder) == (audit.ACTIVE, audit.FRAME_LIST), "copy")

        # A simulated successful process cannot override a changed frame digest.
        with patch.object(audit.compat_process, "run_bounded") as run:
            for summary in (b"", audit.SUMMARY[:-1], audit.SUMMARY + b"\n",
                            audit.SUMMARY.replace(b"99532800", b"99532799")):
                run.return_value = summary
                count += reject("arithmetic summary", verify, folder)
            run.return_value = audit.SUMMARY
            first = folder / "frame_0000.p10"
            original = first.read_bytes()
            first.write_bytes(original[:4147200] + original[6220800:] + original[4147200:6220800])
            count += reject("picture binding", verify, folder)
        records = args.directory / "records.bin"

        def native_failure(expected):
            audit.require(audit.sha(audit.read(exe, 16 << 20)) == args.sha256, "probe pin")
            expect_refusal([str(exe), str(records), str(folder)], expected)
            audit.require(audit.sha(audit.read(exe, 16 << 20)) == args.sha256, "probe pin")

        # For this pinned set both substitutions differ at their first affected word.
        cb = int.from_bytes(original[4147200:4147202], "little")
        cr = int.from_bytes(original[6220800:6220802], "little")
        native_failure(mismatch(0, "Cb", 0, 0, cb, cr))
        native = 1
        second = (folder / "frame_0001.p10").read_bytes()
        first.write_bytes(second)
        native_failure(mismatch(0, "Y", 0, 0, int.from_bytes(original[:2], "little"),
                                int.from_bytes(second[:2], "little")))
        native += 1
        for bad in (original[:-2], original + b"\0\0"):
            first.write_bytes(bad)
            count += reject("Full p10 frame length" if len(bad) < len(original) else "file size or type",
                            audit.pictures, folder)
            native_failure(b"short picture" if len(bad) < len(original) else b"trailing data")
            native += 1
        first.write_bytes(original)
        # Exercise the first and last active words, including the final frame.
        for frame in (0, 23):
            target = folder / f"frame_{frame:04d}.p10"
            data = bytearray(target.read_bytes())
            for plane, start, width in (("Y", 0, 1920), ("Cb", 4147200, 960), ("Cr", 6220800, 960)):
                for x, y in ((0, 0), (width - 1, 1079)):
                    at = start + 2 * (y * width + x)
                    value = int.from_bytes(data[at:at+2], "little")
                    data[at] ^= 1
                    target.write_bytes(data)
                    native_failure(mismatch(frame, plane, x, y, value, value ^ 1))
                    native += 1
                    data[at] ^= 1
            target.write_bytes(data)
        verify(folder)
        audit.require(count == 9 and native == 16, "control inventory")
        print("PASS 9 Python and 16 native negative controls.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit("AVI p10 control failed: " + type(exc).__name__)
