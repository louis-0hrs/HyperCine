#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Research-only native loop for the #383 synthetic 128x64 packets.

Uses HyperCine's standalone encoder and a bounded scalar packet reader.
The optional residual is a separate laboratory control, not a CFHD feature.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
import zlib

import measure_hypercine_generations as hc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from reference_sample import parse_sample  # noqa: E402

cf = hc.cfhd
SAMPLES = sum(hc.COUNTS)
FRAME = struct.Struct(f"<{SAMPLES}H")
RESIDUAL = struct.Struct(f"<{SAMPLES}h")
HEADER = struct.Struct("<4s32s32s")


def codebook():
    """Read the repository's existing table 17, including sign bits."""
    text = (ROOT / "src/core/standalone_codebook.h").read_text(encoding="utf-8")
    table = {(1, 0): (1, 0)}
    mag = text.split("magnitude17[] = {")[1].split("};")[0]
    entries = re.findall(r"\{(\d+), 0x([0-9A-Fa-f]+)u\}", mag)
    runs = re.findall(r"\{(\d+), \{(\d+), (?:0x)?([0-9A-Fa-f]+)\}\}", text)
    if len(entries) != 256 or len(runs) != 8:
        raise ValueError("unexpected codebook")
    for i, (size, code) in enumerate(entries[1:], 1):
        value = i + 768 * i**3 // 256**3
        bits = 2 * int(code, 16)
        table[int(size) + 1, bits] = (1, value)
        table[int(size) + 1, bits + 1] = (1, -value)
    for count, size, bits in runs:
        table[int(size), int(bits, 16)] = (int(count), 0)
    return table


CODES = codebook()


def coefficients(band):
    count = band["width"] * band["height"]
    if band["lowpass"]:
        return list(struct.unpack(f">{count}H", band["payload"]))
    at = band["chunk_offset"] - band["frame_start"]
    tag, q = struct.unpack_from(">HH", band["framed"], at - 8)
    if tag != 53 or not 1 <= q <= 32768 or len(band["payload"]) > 4 * (count + 1):
        raise ValueError("invalid highpass")
    bits = "".join(f"{v:08b}" for v in band["payload"])
    i = 0
    data = []
    while len(data) < count:
        for n in range(1, 28):
            key = (n, int(bits[i:i+n], 2))
            if key in CODES:
                run, value = CODES[key]
                i += n
                data.extend([value * q] * run)
                break
        else:
            raise ValueError("bad entropy code")
    if len(data) != count or not bits[i:].startswith(f"{0x3114ba3:026b}") or "1" in bits[i+26:]:
        raise ValueError("invalid band end")
    return data


def inverse_axis(low, high, width, scale=1):
    """Use one rounded split, deriving the other value from the pair sum."""
    result = []
    for start in range(0, len(low), width):
        a, b = low[start:start+width], high[start:start+width]
        for x, (l, h) in enumerate(zip(a, b)):
            if x == 0:
                predicted = (3*l - 4*a[1] + a[2] + 4) // 8
            elif x == width - 1:
                predicted = -((3*l - 4*a[-2] + a[-3] + 4) // 8)
            else:
                predicted = (a[x-1] - a[x+1] + 4) // 8
            even = scale * (l + h + predicted) // 2
            result.extend((even, scale*l - even))
    return result


def transpose(samples, width):
    return [v for i in range(width) for v in samples[i::width]]


def decode_packet(packet):
    if not 0 < len(packet) <= hc.MAX_PACKET_BYTES:
        raise ValueError("invalid packet length")
    bands = parse_sample(packet)["bands"]
    results = []
    for channel in (0, 2, 1):  # wire Y,V,U to planar Y,U,V
        chunk = bands[channel*10:(channel+1)*10]
        width = 16 if channel == 0 else 8
        for index, band in enumerate(chunk):
            scale = 1 if index == 0 else 1 << ((index - 1) // 3)
            if (band["width"], band["height"]) != (width*scale, 8*scale):
                raise ValueError("unexpected band dimensions")
            if band["lowpass"] != (index == 0):
                raise ValueError("unexpected lowpass order")
        if struct.unpack_from(">HH", packet, chunk[0]["chunk_offset"] - 8) != (34, 1):
            raise ValueError("unexpected lowpass quantizer")
        ll = coefficients(chunk[0])
        for i in range(3):
            h, v, d = map(coefficients, chunk[1+3*i:4+3*i])
            height = len(ll) // width
            col = inverse_axis(transpose(ll, width), transpose(v, width), height)
            detail = inverse_axis(transpose(h, width), transpose(d, width), height)
            ll = inverse_axis(transpose(col, 2*height), transpose(detail, 2*height),
                              width, 4 if i == 1 else 1)
            width *= 2
        results.extend(max(0, min(1023, x)) for x in ll)
    return FRAME.pack(*results)


def encode_residual(packet, target):
    """Encode the difference from a fresh packet reconstruction."""
    cf.unpack_frame(target)
    base = decode_packet(packet)
    if base == target:
        return b""
    delta = RESIDUAL.pack(*(a - b for a, b in zip(FRAME.unpack(target), FRAME.unpack(base))))
    return (HEADER.pack(b"HCR1", hashlib.sha256(packet).digest(), hashlib.sha256(target).digest())
            + zlib.compress(delta))


def decode_residual(packet, sidecar):
    if not HEADER.size < len(sidecar) <= HEADER.size + RESIDUAL.size + 128:
        raise ValueError("invalid residual size")
    magic, packet_digest, target_digest = HEADER.unpack_from(sidecar)
    if magic != b"HCR1" or hashlib.sha256(packet).digest() != packet_digest:
        raise ValueError("residual packet mismatch")
    stream = zlib.decompressobj()
    raw = stream.decompress(sidecar[HEADER.size:], RESIDUAL.size + 1)
    if len(raw) != RESIDUAL.size or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError("invalid residual payload")
    base = FRAME.unpack(decode_packet(packet))
    samples = [v + d for v, d in zip(base, RESIDUAL.unpack(raw))]
    if min(samples) < 0 or max(samples) > 1023:
        raise ValueError("invalid residual samples")
    result = FRAME.pack(*samples)
    if hashlib.sha256(result).digest() != target_digest:
        raise ValueError("residual output mismatch")
    return result


def encode(encoder, quality, directory, source, n):
    path = directory / "inputs" / f"{n}.raw"
    path.write_bytes(source)
    dest = directory / f"encode{n}"
    profile = hc.HYPERCINE_QUALITY_OPTIONS[quality]
    hc._run_command([str(encoder), "--geometry", "128x64", "--quality", profile,
                     "--coefficient-hash", "off", "--input-yuv422p10le",
                     str(dest), str(path)], 30, "HyperCine encoder")
    packet = (dest / "frame_0000.cfhd").read_bytes()
    hc._parse_trace((dest / "trace.json").read_bytes(), profile, len(packet))
    return packet


def measure(encoder, quality, pattern, residual):
    source = previous = cf.pattern(pattern)
    rows = []
    with tempfile.TemporaryDirectory(prefix="hypercine-own-") as td:
        directory = Path(td)
        cf.require_scratch_space(directory, hc.scratch_budget_bytes(50))
        (directory / "inputs").mkdir()
        for n in range(1, 51):
            packet = encode(encoder, quality, directory, previous, n)
            sidecar = b""
            if n == 1:
                first = output = decode_packet(packet)
            elif residual:
                sidecar = encode_residual(packet, previous)
                output = decode_residual(packet, sidecar) if sidecar else decode_packet(packet)
                if output != previous:
                    raise ValueError("residual failed exact reconstruction")
            else:
                output = decode_packet(packet)
            rows.append({
                "n": n, "source": hc.sha256(previous), "output": hc.sha256(output),
                "packet": hc.sha256(packet), "size": len(packet), "sidecar": len(sidecar),
                "original": cf.compare_frames(source, output),
                "first": cf.compare_frames(first, output),
                "prev": cf.compare_frames(previous, output),
            })
            previous = output
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", required=True)
    parser.add_argument("--encoder-sha256", required=True)
    parser.add_argument("--quality", choices=tuple(hc.HYPERCINE_QUALITY_OPTIONS), required=True)
    parser.add_argument("--case", choices=hc.SPEC["patterns"], required=True)
    parser.add_argument("--residual", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    encoder = hc.HyperCineFFmpegControl._pinned_executable(args.encoder, args.encoder_sha256)
    rows = measure(encoder, args.quality, args.case, args.residual)
    if hc._executable_sha256(encoder) != args.encoder_sha256:
        raise ValueError("encoder changed")
    result = {"quality": args.quality, "pattern": args.case, "residual": args.residual,
              "encoder_sha256": args.encoder_sha256, "rows": rows}
    cf.publish_report(args.output, (json.dumps(result, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, zlib.error):
        raise SystemExit("Native experiment refused; no report published.") from None
