#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Read-only Apple arm64 estimates. No device discovery or frame allocation."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs/validation/macos-contracts/metal-budget.json"
METAL = "src/metal/filmscan3_metal.mm"
SOURCES = (METAL, "src/core/filmscan3_memory.cpp", "src/core/filmscan3_memory.h",
           "src/core/filmscan3_backend.cpp", "src/core/filmscan3_writer.h",
           "include/hypercine/standalone.h", "include/hypercine/filmscan3.h")
GEOMETRIES = ((1920, 1080), (3840, 2160), (7680, 4320), (12288, 8040), (17520, 8040))
PIXELS = 3840 * 2160
WRITER = 4 * 0xffffff


def checked_sum(*values):
    if any(type(n) is not int or n < 0 for n in values):
        raise ValueError("Metal workspace sizes must be nonnegative integers")
    total = sum(values)
    if total >= 1 << 64:
        raise ValueError("Metal workspace size outside uint64")
    return total


def _workspace(width, height, padding, native):
    checked_sum(width, height, padding)
    if not width or not height or (native and padding):
        raise ValueError("invalid workspace extent")
    row = 0 if native else 4 * width
    stride = checked_sum(row, padding)
    if stride % 16:
        raise ValueError("unaligned BGRA stride")
    # The input stops at the last active pixel. The shader's address
    # guard still uses the entire stride times height.
    buffers = [] if native else [stride * (height - 1) + row]
    for channel in range(3):
        w, h = (width // 2 if channel else width), height
        buffers.append(((w + 7) // 8 * 8) * h * 2)
        for _ in range(3):
            w, h = w // 2, h // 2
            buffers.extend([((w + 7) // 8 * 8) * h * 2] * 4)
    scratch = ((width // 2 + 7) // 8 * 8) * height * 2
    buffers.extend([scratch, scratch])
    if len(buffers) != (41 if native else 42):
        raise ValueError("resident Metal buffer inventory mismatch")
    index = max(buffers) // 2 if native else checked_sum(stride * height)
    capacity = checked_sum(8 * width * height, 16384)
    # Independent arithmetic axes only. On a form error the real
    # admission check returns immediately, before calculating the rest.
    form = 128 <= width <= 65535 and 24 <= height <= 65535 and width % 128 == height % 8 == 0
    return dict(width=width, height=height, stride_bytes=stride, buffer_count=len(buffers),
                resident_bytes=checked_sum(*buffers), largest_buffer_bytes=max(buffers),
                input_index_product=index, input_index_fits_uint32=index <= 0xffffffff,
                form_ok=form, pixel_budget_ok=width * height <= PIXELS,
                sample_capacity_bytes=capacity, sample_capacity_fits_writer=capacity <= WRITER,
                status="ESTIMATE_ONLY")


def budget(width, height, padding=0):
    return _workspace(width, height, padding, False)


def native_budget(width, height):
    # The host plane pitches do not contribute a separate GPU input buffer.
    return _workspace(width, height, 0, True)


def document():
    rows = [budget(w, h) for w, h in GEOMETRIES]
    native = [native_budget(w, h) for w, h in GEOMETRIES]
    changes = []
    for row, planes in zip(rows, native):
        w, h = row["width"], row["height"]
        old = row["resident_bytes"]
        padded = budget(w, h, 16)["resident_bytes"]
        if padded - old != 16 * (h - 1):
            raise ValueError("resident Metal input padding accounting mismatch")
        if (row["buffer_count"], planes["buffer_count"]) != (42, 41) or (
                old - planes["resident_bytes"] != row["stride_bytes"] * h):
            raise ValueError("native Metal inventory mismatch")
        if (w, h) in GEOMETRIES[:2]:
            # Both slots are tight. Replace one with its padded variant.
            changes.append(dict(width=w, height=h, padding_bytes=16,
                                two_tight_bytes=checked_sum(old, old), padded_bytes=padded,
                                same_slot_overlap_bytes=checked_sum(old, padded),
                                aggregate_bytes=checked_sum(old, old, padded)))
    transitions = [dict(old=a["width"], new=b["width"],
                        minimum_overlap_bytes=checked_sum(a["resident_bytes"], b["resident_bytes"]))
                   for a, b in zip(rows, rows[1:])]
    sources = {path: hashlib.sha256((ROOT / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
               for path in SOURCES}
    return dict(schema=2, license="MIT OR Apache-2.0; Copyright (c) 2026 HyperCine Contributors",
                source_sha256=sources[METAL], sources=sources,
                pixel_limit=PIXELS, writer_payload_limit_bytes=WRITER,
                rows=rows, native_rows=native, transitions=transitions, stride_replacement=changes,
                caveats=["Calculated payloads only. Host copies, packets and driver overhead excluded.",
                         "BGRA index products count bytes. Native products count int16 elements.",
                         "Transitions include only the replaced slot and its successor.",
                         "A geometric writer bound does not predict actual compressed length.",
                         "The 4K geometry has native tests. 8K, 12K and 17K remain blocked."])


def render():
    return (json.dumps(document(), indent=2) + "\n").encode("ascii")


def check_report(path):
    if path.read_bytes().replace(b"\r\n", b"\n") != render():
        raise ValueError("stale Metal budget or source digest")


def main():
    report = render()
    sys.stdout.buffer.write(report)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        check_report(REPORT)
    elif len(sys.argv) == 1:
        main()
    else:
        sys.exit("usage: metal_budget.py [--check]")
