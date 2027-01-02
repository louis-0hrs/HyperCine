#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Measure signed DC drift in synthetic #383 chains, with optional feedback.

For the bounded 128x64 single-frame control only. A packet copy is used for
the feedback experiment. The SDK cross-check uses those same packets, not
an SDK re-encode chain. No production encoder or decoder is changed.
"""
import argparse
import json
from pathlib import Path
import re
import struct
import sys
import tempfile

import measure_hypercine_generations as hc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from reference_sample import parse_sample  # noqa: E402

cf = hc.cfhd
CHANNELS = (0, 2, 1)  # Packet Y,V,U to planar Y,U,V.


def planes(raw):
    return cf.unpack_frame(raw, hc.COUNTS, hc.PIXEL_FORMAT)


def bias(source, decoded):
    return [(sum(y) - sum(x)) / len(x) for x, y in zip(planes(source), planes(decoded))]


def lowpasses(packet):
    bands = parse_sample(packet)["bands"]
    for channel, width in zip(CHANNELS, (16, 8, 8)):
        band = bands[10 * channel]
        if (not band["lowpass"] or (band["width"], band["height"]) != (width, 8)
                or struct.unpack_from(">HH", packet, band["chunk_offset"] - 8) != (34, 1)):
            raise ValueError("unexpected lowpass")
        yield band


def prescale_bias(packet, raw):
    """Check all LL coefficients against the actual 4x2 pair-sum prescale."""
    result = []
    for band, samples in zip(lowpasses(packet), planes(raw)):
        width = band["width"] * 8
        values = struct.unpack(f">{len(samples) // 64}H", band["payload"])
        predicted = []
        for y in range(0, 64, 8):
            for x in range(0, width, 8):
                total = 0
                for j in range(0, 8, 2):
                    for i in (0, 4):
                        k = (y + j) * width + x + i
                        pair = sum(samples[k:k+4]) + sum(samples[k+width:k+width+4])
                        total += (pair + 3) // 4
                predicted.append(total)
        if tuple(predicted) != values:
            raise ValueError("LL does not match the source")
        result.append((4 * sum(values) - sum(samples)) / len(samples))
    return result


def feedback_offsets(first, decoded):
    """Keep the per-plane mean within half a sample of generation one."""
    return [16 if x < -0.5 else -16 if x > 0.5 else 0 for x in bias(first, decoded)]


def adjust(packet, offsets):
    if len(offsets) != 3 or any(v not in (-16, 0, 16) for v in offsets):
        raise ValueError("invalid correction")
    result = bytearray(packet)
    for band, delta in zip(lowpasses(packet), offsets):
        fmt = f">{len(band['payload']) // 2}H"
        values = [x + delta for x in struct.unpack(fmt, band["payload"])]
        if min(values) < 0 or max(values) > 16368:
            raise ValueError("corrected LL outside the admitted domain")
        struct.pack_into(fmt, result, band["offset"], *values)
    return bytes(result)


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


def inverse_axis(low, high, width):
    """Split the signed mean residual into predictor rounding and odd halves."""
    result = []
    odd = prediction = 0
    for start in range(0, len(low), width):
        a, b = low[start:start+width], high[start:start+width]
        for x, (l, h) in enumerate(zip(a, b)):
            if x == 0 or x == width - 1:
                u, v = a[1:3] if x == 0 else (a[-2], a[-3])
                e = (11*l - 4*u + v + 4) // 8
                o = (5*l + 4*u - v + 4) // 8
                if x:
                    e, o = o, e
            else:
                e = l + (a[x-1] - a[x+1] + 4) // 8
                o = l + (a[x+1] - a[x-1] + 4) // 8
            prediction += e + o - 2*l
            odd += (e + h) % 2 + (o - h) % 2
            result.extend(((e + h) // 2, (o - h) // 2))
    return result, prediction, odd


def transpose(samples, width):
    return [v for i in range(width) for v in samples[i::width]]


def inverse(packet, expected, unclipped=None):
    """Attribute only a pixel-exact reconstruction, in final sample units."""
    bands = parse_sample(packet)["bands"]
    result = []
    for c, decoded in zip(CHANNELS, planes(expected)):
        chunk = bands[c*10:(c+1)*10]
        ll = coefficients(chunk[0])
        width = chunk[0]["width"]
        dc = sum(ll) / len(ll) / 16
        losses = []
        for i in range(3):
            h, v, d = map(coefficients, chunk[1+3*i:4+3*i])
            height = len(ll) // width
            col, pred, odd = inverse_axis(transpose(ll, width), transpose(v, width), height)
            detail, _, _ = inverse_axis(transpose(h, width), transpose(d, width), height)
            # Later halvings and the middle level's x4 determine the DC weights.
            scale = (0.125, 0.5, 0.5)[i] / (2 * len(col))
            losses.append((pred * scale, -odd * scale))
            ll, pred, odd = inverse_axis(transpose(col, 2*height),
                                         transpose(detail, 2*height), width)
            scale = (0.25, 1, 1)[i] / (2 * len(ll))
            losses.append((pred * scale, -odd * scale))
            width *= 2
            if i == 1:
                ll = [x * 4 for x in ll]
        clipped = [max(0, min(1023, x)) for x in ll]
        if clipped != list(decoded):
            raise ValueError("inverse differs from the actual FFmpeg output")
        if unclipped is not None:
            unclipped.append(ll)
        clip = (sum(clipped) - sum(ll)) / len(ll)
        if sum(decoded) / len(decoded) != dc + sum(a + b for a, b in losses) + clip:
            raise ValueError("DC accounting failed")
        result.append((losses, clip))
    return result


def decode(control, packet, tag):
    control.pinned.write(tag + ".avi", hc._avi(packet))
    return control.decode(tag + ".avi", tag + ".raw")


def encode(control, raw, n):
    folder, name = f"g{n:02}-encode", f"g{n:02}.raw"
    control.scratch.admit(hc.scratch_generation_bytes(n))
    control.inputs.write(name, raw)
    control.encoder_command(name, folder)
    control.scratch.settle()
    return control._read_encoder_output(folder)


def sdk_sequence(sdk, directory, packets, tag):
    folder = directory / tag
    folder.mkdir()
    listing = folder / "list.txt"
    listing.write_text("\n".join(str(p) for p in packets), encoding="ascii")
    hc._run_command([str(sdk), "--sequence", str(listing), str(folder), "128", "64",
                     "yuv422p10le"], 30, "SDK sequence")
    return [(folder / f"frame_{n:04}.p10").read_bytes() for n in range(len(packets))]


def check_sdk(sdk, directory, packets, inputs, rows):
    """Two entire sequences plus three fresh decodes at each checkpoint."""
    decoded = sdk_sequence(sdk, directory, packets, "sdk1")
    if decoded != sdk_sequence(sdk, directory, packets, "sdk2"):
        raise ValueError("unstable SDK sequence")
    for n in cf.CHECKPOINTS:
        for i in range(3):
            dst = directory / f"sdk-{n}-{i}.raw"
            hc._run_command([str(sdk), str(packets[n-1]), str(dst),
                             "128", "64", "yuv422p10le"], 20, "SDK single")
            if dst.read_bytes() != decoded[n-1]:
                raise ValueError("SDK single/sequence disagreement")
    for row, raw, pixels in zip(rows, inputs, decoded):
        row["sdk_hash"] = hc.sha256(pixels)
        row["sdk_bias"] = bias(raw, pixels)
        row["sdk_error"] = cf.compare_frames(raw, pixels)


def measure(control, sdk, pattern, feedback):
    source = previous = cf.pattern(pattern)
    packets, inputs, rows = [], [], []
    for n in range(1, 51):
        packet, trace = encode(control, previous, n)
        prescale = prescale_bias(packet, previous)
        decoded = decode(control, packet, f"base{n}")
        if n == 1:
            first = decoded
        offsets = feedback_offsets(first, decoded) if feedback else [0] * 3
        if any(offsets):
            # A clipped zero can hide a negative value. Verify the shift before
            # clipping, then compare the clipped prediction to the real decode.
            unclipped = []
            inverse(packet, decoded, unclipped)
            packet = adjust(packet, offsets)
            candidate = decode(control, packet, f"candidate{n}")
            for a, b, offset in zip(unclipped, planes(candidate), offsets):
                if any(max(0, min(1023, x + offset // 16)) != y for x, y in zip(a, b)):
                    raise ValueError("unexpected LL response")
            decoded = candidate
        path = control.directory / f"packet{n}.cfhd"
        control.pinned.write(path.name, packet)
        packets.append(path)
        inputs.append(previous)
        rows.append({
            "n": n, "packet": hc.sha256(packet), "bytes": len(packet),
            "source": hc.sha256(previous), "output": hc.sha256(decoded),
            "ll": prescale, "offsets": offsets, "bias": bias(previous, decoded),
            "stage": None if feedback else inverse(packet, decoded),
            "original": cf.compare_frames(source, decoded),
            "first": cf.compare_frames(first, decoded),
            "previous": cf.compare_frames(previous, decoded),
            "trace": trace,
        })
        previous = decoded
    check_sdk(sdk, control.directory, packets, inputs, rows)
    control.verify_unchanged()
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for tool in ("encoder", "ffmpeg", "sdk"):
        parser.add_argument("--" + tool, required=True)
        parser.add_argument("--" + tool + "-sha256", required=True)
    parser.add_argument("--quality", choices=tuple(hc.HYPERCINE_QUALITY_OPTIONS), required=True)
    parser.add_argument("--case", choices=hc.SPEC["patterns"], required=True)
    parser.add_argument("--feedback", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sdk = hc.HyperCineFFmpegControl._pinned_executable(args.sdk, args.sdk_sha256)
    with tempfile.TemporaryDirectory(prefix="hypercine-dc-") as directory:
        budget = hc.scratch_budget_bytes(50) * 2
        cf.require_scratch_space(directory, budget)
        control = hc.HyperCineFFmpegControl(
            args.encoder, args.encoder_sha256, args.ffmpeg, args.ffmpeg_sha256,
            directory, quality=args.quality, scratch_limit=budget)
        try:
            rows = measure(control, sdk, args.case, args.feedback)
        finally:
            control.close()
    if hc._executable_sha256(sdk) != args.sdk_sha256:
        raise ValueError("SDK executable changed")
    result = {
        "profile": args.quality, "case": args.case,
        "method": "feedback" if args.feedback else "baseline",
        "pins": [args.encoder_sha256, args.ffmpeg_sha256, args.sdk_sha256], "rows": rows,
    }
    cf.publish_report(args.output, (json.dumps(result, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError):
        raise SystemExit("DC experiment refused; no report published.") from None
