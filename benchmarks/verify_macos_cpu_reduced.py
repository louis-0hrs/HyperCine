#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Corpus-free smoke for the macOS CPU timing probe. See CPU_REDUCED_MAC_20261230.md."""
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


PROFILES = ('low', 'medium', 'high', 'filmscan1', 'filmscan2', 'filmscan3')
MODES = (('full', 1920, 1080, 1023, 7), ('half', 960, 540, 127, 6),
         ('quarter', 480, 270, 15, 4), ('eighth', 240, 135, 1, 0))

# SHA-256 over the binary packet digests in profile order and over the
# 24 active plane-set digests in profile-major, full-to-eighth order.
PACKETS = '1e2ae14d241516c2d918df03d123b1c9a4d348c5580b3668020213447bf425fb'
PICTURES = 'a83eb28222b3cafe4e11e99b533bdd228f943f8cd9df122d27c7e64287e03eb4'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def bgra():
    # Smooth ramps with different edges in each channel. The encoder reads tight BGRA.
    frame = bytearray()
    for y in range(1080):
        for x in range(1920):
            b = 24 + x * 123 // 1920 + y * 61 // 1080 + (x + 2 * y) % 13
            g = 51 + y * 139 // 1080 + 21 * ((x // 77 + y // 53) % 2)
            r = 211 - x * 71 // 1920 - y * 99 // 1080 + (5 * x + y) % 11
            frame.extend((b, g, r, 255))
    return frame


def unique(pairs):
    record = dict(pairs)
    require(len(record) == len(pairs), 'duplicate output field')
    return record


def check_row(raw, packet, mode):
    row = json.loads(raw, object_pairs_hook=unique)
    name, width, height, entropy, inverse = mode
    expected = dict(level=name, width=width, height=height, y_pitch=2 * width, c_pitch=width,
                    entropy_mask=entropy, inverse_mask=inverse, retained_bytes=4 * width * height,
                    packet_bytes=len(packet), packet_sha256=hashlib.sha256(packet).hexdigest())
    scalars = ('base_bytes', 'rss_input', 'rss_cold', 'rss_warm', 'init_ns')
    samples = ('view_ns', 'release_ns')
    require(type(row) is dict and set(row) == set(expected) | set(scalars + samples) | {'active_sha256'},
            'unexpected report fields')
    for key, value in expected.items():
        require(type(row[key]) is type(value) and row[key] == value, 'wrong ' + key)
    for key in scalars:
        require(type(row[key]) is int and row[key] > 0, 'invalid ' + key)
    require(row['rss_input'] <= row['rss_cold'] <= row['rss_warm'], 'peak RSS order')
    for key in samples:
        values = row[key]
        require(type(values) is list and len(values) == 16 and
                all(type(v) is int and v > 0 for v in values), 'invalid ' + key)
    fingerprint = row['active_sha256']
    require(type(fingerprint) is str and len(fingerprint) == 64 and
            not fingerprint.strip('0123456789abcdef'), 'invalid picture digest')
    return bytes.fromhex(fingerprint)


def run(args):
    result = subprocess.run(args, capture_output=True, timeout=60)
    require(result.returncode == 0 and not result.stderr, 'child failed')
    return result.stdout


def verify(build):
    packets = hashlib.sha256()
    pictures = hashlib.sha256()
    with tempfile.TemporaryDirectory() as tmp:
        frame = Path(tmp) / 'source' / 'ramp.bgra'
        frame.parent.mkdir()
        frame.write_bytes(bgra())
        for code, profile in enumerate(PROFILES, 1):
            folder = Path(tmp) / profile
            run([build / 'hypercine_encode_filmscan3', '--geometry', '1920x1080',
                 '--quality', profile, folder, frame])
            path = folder / 'frame_0000.cfhd'
            packet = path.read_bytes()
            require(struct.unpack_from('>hH', packet, 84) == (-80, code), 'quality stamp')
            packets.update(hashlib.sha256(packet).digest())
            for mode in MODES:
                raw = run([build / 'macos_cpu_reduced', mode[0], path])
                pictures.update(check_row(raw, packet, mode))
    require(packets.hexdigest() == PACKETS, 'packet identity')
    require(pictures.hexdigest() == PICTURES, 'picture identity')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Expected one build directory')
    try:
        verify(Path(sys.argv[1]).resolve(strict=True))
    except (OSError, RuntimeError, ValueError, struct.error, subprocess.SubprocessError) as error:
        sys.exit(str(error) if type(error) is ValueError else 'CPU probe check failed')
    print('PASS 6 packets and 24 pictures at Full, Half, Quarter and Eighth')
