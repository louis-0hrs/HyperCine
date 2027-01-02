#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Run Wave 2 Q1/Q2/Q3 (#383) 50-generation CUDA-vs-CPU verification."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

PATTERNS = ('flat', 'ramp', 'edges', 'checker', 'noise')
QUALITIES = ('low', 'medium', 'high', 'filmscan1', 'filmscan2', 'filmscan3')
CHECKPOINTS = (1, 2, 5, 10, 25, 50)


def validate_row(row, series, width, height, quality, gens):
    if row['series'] != series or row['width'] != width or row['height'] != height:
        raise ValueError('geometry/series mismatch')
    if row['quality'] != quality or row['gens'] != gens:
        raise ValueError('quality/gens mismatch')
    frames_per_gen = 2 if series == 'adaptive' else 1
    expected_frames = gens * frames_per_gen
    if row['total_frames'] != expected_frames:
        raise ValueError('unexpected total_frames')
    if row['cuda_dispatches'] != expected_frames * 6:
        raise ValueError('unexpected CUDA dispatch count')
    if any(row[k] != 0 for k in ('cpu_gpu_mismatches', 'packet_mismatches',
                                 'coeff_mismatches', 'state_mismatches')):
        raise ValueError(f'CPU-vs-GPU divergence: {row["first_mismatch"]}')
    if row['first_mismatch']:
        raise ValueError('non-empty first_mismatch on clean row')
    cps = [c['g'] for c in row['checkpoints']]
    expected_cps = [g for g in CHECKPOINTS if g <= gens]
    if cps != expected_cps:
        raise ValueError(f'unexpected checkpoints: {cps}')
    if quality == 6 and 0.0 <= row['min_fs3_psnr'] <= 35.0:
        raise ValueError(f'FilmScan3 PSNR below 35 dB: {row["min_fs3_psnr"]}')
    if row['first_repeat_at'] >= 0:
        if not (0 <= row['first_repeat_from'] < row['first_repeat_at'] <= gens):
            raise ValueError('invalid recurrence indices')
        if row['period'] != row['first_repeat_at'] - row['first_repeat_from']:
            raise ValueError('inconsistent recurrence period')
    elif row['period'] != 0 or row['first_repeat_from'] != -1:
        raise ValueError('inconsistent non-recurrence record')
    return row


def check_controls(exe):
    # 1. Mid-chain 1-ULP GPU drift at g=25 must fail with exit 3 and pinpoint g=25.
    r1 = subprocess.run([str(exe), '--series', 'fixed', '--pattern', 'edges',
                         '--quality', '1', '--gens', '30', '--fault-drift-at', '25'],
                        capture_output=True, text=True, timeout=60)
    if r1.returncode != 3:
        raise RuntimeError(f'1-ULP drift control expected rc=3, got {r1.returncode}')
    d1 = json.loads(r1.stdout)
    if d1['cpu_gpu_mismatches'] != 1 or 'g=25 f=0 p=1 x=4 y=4' not in d1['first_mismatch']:
        raise RuntimeError(f'1-ULP drift localization wrong: {d1["first_mismatch"]}')

    # 2. Chroma swap (Cb<->Cr) must fail immediately at g=1 with exit 3.
    r2 = subprocess.run([str(exe), '--series', 'fixed', '--pattern', 'edges',
                         '--quality', '6', '--gens', '2', '--fault-swap-chroma'],
                        capture_output=True, text=True, timeout=60)
    if r2.returncode != 3:
        raise RuntimeError(f'chroma swap control expected rc=3, got {r2.returncode}')
    d2 = json.loads(r2.stdout)
    if d2['cpu_gpu_mismatches'] == 0 or not d2['first_mismatch'].startswith('g=1 '):
        raise RuntimeError(f'chroma swap not localized at g=1: {d2["first_mismatch"]}')

    # 3. Accidental x[0] reuse must alter recurrence vs clean edges/low (period 4 at g=7).
    r_clean = subprocess.run([str(exe), '--series', 'fixed', '--pattern', 'edges',
                              '--quality', '1', '--gens', '10'],
                             capture_output=True, text=True, timeout=60, check=True)
    r_reuse = subprocess.run([str(exe), '--series', 'fixed', '--pattern', 'edges',
                              '--quality', '1', '--gens', '10', '--fault-reuse-x0'],
                             capture_output=True, text=True, timeout=60, check=True)
    dc = json.loads(r_clean.stdout)
    dr = json.loads(r_reuse.stdout)
    if dc['chain_fnv64'] == dr['chain_fnv64'] or dr['first_repeat_at'] != 2 or dr['period'] != 1:
        raise RuntimeError('reuse-x0 control was not distinguished from true feedback loop')

    return {'drift_1ulp': d1['first_mismatch'],
            'swap_chroma': d2['first_mismatch'],
            'reuse_x0_repeat': f'{dr["first_repeat_from"]}={dr["first_repeat_at"]} (period {dr["period"]})'}


def run_suite(exe, gens):
    fixed_rows = []
    for pat in PATTERNS:
        for qi in range(1, 7):
            res = subprocess.run([str(exe), '--series', 'fixed', '--width', '128', '--height', '64',
                                  '--pattern', pat, '--quality', str(qi), '--gens', str(gens)],
                                 capture_output=True, text=True, timeout=120, check=True)
            fixed_rows.append(validate_row(json.loads(res.stdout), 'fixed', 128, 64, qi, gens))

    adaptive_rows = []
    for qi in range(1, 7):
        res = subprocess.run([str(exe), '--series', 'adaptive', '--width', '384', '--height', '216',
                              '--quality', str(qi), '--gens', str(gens)],
                             capture_output=True, text=True, timeout=180, check=True)
        adaptive_rows.append(validate_row(json.loads(res.stdout), 'adaptive', 384, 216, qi, gens))

    controls = check_controls(exe)
    return {'gpu': fixed_rows[0]['gpu'], 'gens': gens, 'fixed': fixed_rows,
            'adaptive': adaptive_rows, 'controls': controls}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('probe', type=Path)
    ap.add_argument('--gens', type=int, default=50)
    ap.add_argument('--output', type=Path)
    args = ap.parse_args()
    data = run_suite(args.probe.resolve(strict=True), args.gens)
    text = json.dumps(data, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(text + '\n', encoding='utf-8')
    print(f'PASS gpu={data["gpu"]} fixed={len(data["fixed"])} adaptive={len(data["adaptive"])} '
          f'gens={args.gens} cpu_gpu_mismatches=0 controls=3/3')
    for k, v in data['controls'].items():
        print(f'  control {k}: {v}')


if __name__ == '__main__':
    main()
