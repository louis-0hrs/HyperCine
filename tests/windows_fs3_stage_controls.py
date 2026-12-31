# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Run manual #23 controls on a built Windows probe, without writing any dumps."""

import argparse
from pathlib import Path
import subprocess
import sys

import check_windows_fs3_stages as stages


def rejects(check, *args, **kwargs):
    try:
        check(*args, **kwargs)
    except stages.Mismatch:
        return 1
    raise AssertionError(f"{check.__name__} accepted a changed input")


def trace_controls(data, headers, apple):
    rows = data.splitlines(keepends=True)
    total = 0
    for bad in (data[:-1], data + b"\n", data.replace(b"\n", b"\r\n"), data[len(rows[0]):],
                rows[1] + rows[0] + b"".join(rows[2:]), data + rows[-1], data[1:], b"",
                b"".join(rows[:-1] + [rows[-2]])):
        total += rejects(stages.verify, bad, headers, apple=apple)
    # Flip a valid hex character in every plane column, preserving form.
    for slot in range(60):
        changed = bytearray(data)
        offset = len(rows[0]) - 65 * (60 - slot)
        changed[offset] = ord("0") if changed[offset] != ord("0") else ord("1")
        total += rejects(stages.verify, changed, headers, apple=apple)
    # Keep the original file digest valid and alter its claimed binding instead.
    for column in (0, 1, 2, 3, 7, 9, 80, 109):
        changed = [r.copy() for r in headers]
        changed[1][column] += "x"
        total += rejects(stages.verify, data, changed, apple=apple)
    return total


def dump_controls(probe, plan, verified):
    total = 0
    for frame, other in ((3, 6), (6, 3)):
        raw = bytearray(stages.run(probe, plan, "--dump", "16", str(frame)))
        stages.require(stages.digest(raw) == stages.DUMPS[frame], "positive dump")
        expected = verified[16, frame]
        for plane in stages.split_dump(raw, expected):
            raw[plane["offset"]] ^= 1
            total += rejects(stages.split_dump, raw, expected)
            raw[plane["offset"]] ^= 1
        total += rejects(stages.split_dump, raw[:-2], expected)
        total += rejects(stages.split_dump, raw + b"\0\0", expected)
        total += rejects(stages.split_dump, raw, verified[16, other])
    return total


def native_controls(probe, plan):
    def refused(data, *args):
        result = subprocess.run([str(probe), *args], input=data, capture_output=True, timeout=15)
        stages.require(result.returncode == 1 and not result.stdout, "native refusal")
        return 1

    total = 0
    for bad in (b"", plan[:33], plan[:-1], plan + b"\0", bytes([plan[0] ^ 1]) + plan[1:],
                plan[33:66] + plan[:33] + plan[66:], plan[:42] + bytes([plan[42] ^ 1]) + plan[43:]):
        total += refused(bad)
    for args in (("-h",), ("--dump",), ("--dump", "15", "0"), ("--dump", "16", "16"),
                 ("--dump", "120", "-1"), ("--dump", "120", "120"),
                 ("--dump", "120", "0x5"), ("--dump", "120", "9999999999999999")):
        total += refused(plan, *args)
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--probe", type=Path, required=True)
    probe = parser.parse_args().probe.resolve(strict=True)
    plan, headers = stages.inputs()
    data = stages.run(probe, plan)
    verified = stages.verify(data, headers)
    # A format control using historical fields, not another native Apple run.
    projected = b"".join((",".join(h + verified[int(h[0]), int(h[1])]) + "\n").encode("ascii")
                         for h in headers)
    stages.require(stages.verify(projected, headers, apple=True) == verified, "projected trace")
    counts = (trace_controls(data, headers, False), trace_controls(projected, headers, True),
              dump_controls(probe, plan, verified), native_controls(probe, plan))
    stages.require(counts == (77, 77, 126, 15), "control inventory")
    print("PASS 295 negative controls across both trace layouts, signed dumps and native inputs")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit("Windows stage control failed in " + type(exc).__name__)
