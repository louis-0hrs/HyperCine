#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Measure the six public #782 packets in balanced order. See CPU_REDUCED_WINDOWS_20261230.md."""
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import struct
import sys
import tempfile
import time

import verify_macos_cpu_reduced as public

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from compat_process import run_bounded


def run(*args):
    return run_bounded([str(arg) for arg in args], timeout=60, stdout_limit=4096,
                       reject_any_stderr=True)


def packets(encoder, work):
    frame = work / 'source' / 'ramp.bgra'
    frame.parent.mkdir()
    frame.write_bytes(public.bgra())
    result = []
    digest = hashlib.sha256()
    for code, profile in enumerate(public.PROFILES, 1):
        folder = work / profile
        run(encoder, '--geometry', '1920x1080', '--quality', profile, folder, frame)
        path = folder / 'frame_0000.cfhd'
        with path.open('rb') as stream:
            packet = stream.read((32 << 20) + 1)
        public.require(88 <= len(packet) <= 32 << 20, 'packet extent')
        public.require(struct.unpack_from('>hH', packet, 84) == (-80, code), 'quality stamp')
        digest.update(hashlib.sha256(packet).digest())
        result.append((path, packet))
    public.require(digest.hexdigest() == public.PACKETS, 'packet identity')
    return result


def collect(build):
    suffix = '.exe' if os.name == 'nt' else ''
    encoder = build / ('hypercine_encode_filmscan3' + suffix)
    probe = build / ('macos_cpu_reduced' + suffix)
    rows = []
    with tempfile.TemporaryDirectory() as work:
        sources = packets(encoder, Path(work))
        for turn in range(4):
            pictures = {}
            for profile, (path, packet) in enumerate(sources):
                for position in (0, 1, 3, 2):
                    level = (position + profile + turn) % 4
                    mode = public.MODES[level]
                    start = time.perf_counter_ns()
                    raw = run(probe, mode[0], path)
                    elapsed = time.perf_counter_ns() - start
                    pictures[profile, level] = public.check_row(raw, packet, mode)
                    rows.append(dict(turn=turn, profile=public.PROFILES[profile],
                                     process_ns=elapsed, report=json.loads(raw)))
            ordered = b''.join(pictures[key] for key in sorted(pictures))
            public.require(hashlib.sha256(ordered).hexdigest() == public.PICTURES,
                           'picture identity')
    return rows


def metrics(values):
    ordered = sorted(values)
    count = len(ordered)
    return dict(n=count, min=ordered[0], median=median(ordered), mean=sum(ordered) / count,
                p95=ordered[(95 * count - 1) // 100], max=ordered[-1])


def summarize(rows):
    # Every timed row has already passed the public packet and picture check.
    # Check ordering separately to avoid pooling a missing or repeated run.
    by_level = {mode[0]: [] for mode in public.MODES}
    paired = [0, 0, 0]
    public.require(len(rows) == 96, 'run count')
    for start in range(0, len(rows), 4):
        turn, profile = divmod(start // 4, len(public.PROFILES))
        sums = [0] * 4
        for offset, position in enumerate((0, 1, 3, 2)):
            row = rows[start + offset]
            index = (position + profile + turn) % 4
            name = public.MODES[index][0]
            public.require(row['turn'] == turn and row['profile'] == public.PROFILES[profile]
                           and row['report']['level'] == name and row['process_ns'] > 0,
                           'measurement order or process clock')
            by_level[name].append(row)
            sums[index] = sum(row['report']['view_ns'][4:])
        for index in range(3):
            paired[index] += sums[index + 1] < sums[index]

    summary = {}
    for name, group in by_level.items():
        reports = [r['report'] for r in group]
        held = {r['retained_bytes'] for r in reports}
        base = {r['base_bytes'] for r in reports}
        public.require(len(group) == 24 and len(held) == len(base) == 1, 'capacity or level count')
        summary[name] = dict(
            init_ns=metrics([r['init_ns'] for r in reports]),
            cold_ns=metrics([r['view_ns'][0] for r in reports]),
            warm_ns=metrics([t for r in reports for t in r['view_ns'][4:]]),
            release_ns=metrics([t for r in reports for t in r['release_ns'][4:]]),
            process_ns=metrics([r['process_ns'] for r in group]),
            peak_bytes=metrics([r['rss_warm'] for r in reports]),
            base_bytes=base.pop(), held_bytes=held.pop())
    return dict(levels=summary, lower_adjacent_warm_sums=paired,
                packets=public.PACKETS, pictures=public.PICTURES)


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != '--rows'):
        sys.exit('Expected a trusted build directory and optional --rows')
    try:
        data = collect(Path(sys.argv[1]).resolve(strict=True))
        result = summarize(data)
        if len(sys.argv) == 3:
            result['rows'] = data
        print(json.dumps(result, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, RuntimeError, struct.error):
        sys.exit('CPU measurement or verification failed')
