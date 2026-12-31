#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Independent Windows #321 original-packet replay; no SDK state inference."""
import argparse
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from p6_sdk_gap_gate import (verified, verified_bytes, pinned_index, staging_directory,
                            stage_file, release_staging, trace_contract, packet_tables, output_bytes,
                            FROZEN, sample)
from p6_writer_parity import first_diff
from verify_windows_sdk_corpus import MAX_METADATA_BYTES, MAX_PACKET_BYTES

PINS = {
    'group-a-sequences': '62c6f4c9297d760f1f14bde73ad15f62ca254371fa8b05f55c7ddf68e1d2e0bc',
    'group-b-hysteresis': '72e7c314e0e28a9831d1e9270045642b28ade24aec9363f550c825a6a6fa5857',
    'group-c-sdk-state': 'a718243eb1f0d9efdd1c8fb030720eff7d2321d20d24fad5860b26bb8f91a4e5',
}
GAP_PIN = 'dfb7cace17a73b7bfd1871be545d07acf14692adaafda25907370edec5b6dffb'
PROFILES = ['low', 'medium', 'high', 'filmscan1']
LIMITS = dict(zip(PROFILES[:3], [110000000, 130000000, 150000000]))
STATE = [0, 2, 3, 2, 1, 1, 0]
STATE_SOURCE = 'original SDK CSampleEncoder::m_encoder->q read immediately after CFHD_EncodeSample; no state injection'


def inventory(root, pin):
    index = pinned_index(root, pin)
    for rel in index:
        verified(root, rel, index)
    return index


def integer_state_fields(record, fields):
    # Python numeric equality aliases JSON booleans/floats with integers.
    # Validate before state equality so a copied packet cannot hide bad state.
    if (not isinstance(record, dict) or any(
            type(record.get(field)) is not int or record[field] < 0
            for field in fields)):
        raise ValueError('expected nonnegative integer state fields')


def validate_sessions(manifest, group):
    state = group == 'group-c-sdk-state'
    upstream = 'sdk_upstream_commit' if state else 'upstream_commit'
    if manifest.get('schema') != 1 or manifest.get(upstream) != FROZEN:
        raise ValueError('incompatible Windows SDK provenance')
    profiles = PROFILES if group == 'group-a-sequences' else PROFILES[:3]+(['low'] if group == 'group-b-hysteresis' else [])
    sessions = manifest['sessions']
    if [s['profile'] for s in sessions] != profiles:
        raise ValueError('session profile count/order mismatch')
    count = 120 if group == 'group-a-sequences' else 7 if state else None
    for number, session in enumerate(sessions):
        frames = session['frames']
        if count is None:
            # Three 43-frame sweeps and the separate 16-frame Low calibration.
            expected = 16 if number == 3 else 43
            if session.get('sequence') != ('hold-calibration' if number == 3 else 'hold-ramp'):
                raise ValueError('group B sequence mismatch')
        else:
            expected = count
        trace_contract(frames, expected)
        if state:
            integer_state_fields(session, ('limit_bits_per_second',))
            for i, frame in enumerate(frames):
                integer_state_fields(frame, ('sdk_byte_length', 'sdk_lastgopbitcount_after_encode',
                                             'sdk_overbitrate_after_encode', 'sdk_rate_limiter_after_encode'))
                previous_fields = ('previous_sdk_sample_bytes', 'previous_bitrate_30fps')
                if i:
                    integer_state_fields(frame, previous_fields)
                elif any(field not in frame or frame[field] is not None for field in previous_fields):
                    raise ValueError('frame zero has no previous SDK state')
            if session.get('state_source') != STATE_SOURCE or session.get('limit_bits_per_second') != LIMITS[session['profile']]:
                raise ValueError('missing directly observed SDK state provenance')
            if [f['sdk_overbitrate_after_encode'] for f in frames] != STATE:
                raise ValueError('direct SDK state trajectory mismatch')
            for i, f in enumerate(frames):
                previous = frames[i-1]['sdk_byte_length'] if i else None
                if (f['previous_sdk_sample_bytes'] != previous or
                    f['previous_bitrate_30fps'] != (previous*240 if i else None) or
                    f['sdk_lastgopbitcount_after_encode'] != f['sdk_byte_length']*8):
                    raise ValueError('direct SDK rate/size trajectory mismatch')
            limit = LIMITS[session['profile']]
            if not (frames[1]['previous_bitrate_30fps'] > limit and
                    frames[6]['previous_bitrate_30fps'] < limit*8//10):
                raise ValueError('missing actual SDK enter/leave rates')
            if not all(limit*8//10 <= frames[i]['previous_bitrate_30fps'] <= limit for i in (3, 4)):
                raise ValueError('missing consecutive actual 80-100 percent hold frames')
    return sessions


def source_inputs(root, index, gap_root, gap_index, frames, destination):
    """Bind reused bytes to the independent Linux index; replay derived RGB bytes.

    Every artifact is consumed from the snapshot that was verified, and the
    encoder child receives staged copies of those bytes instead of the corpus
    paths, so a replacement after verification cannot change what it encodes.
    Only the one hold-ramp base frame this derivation needs is kept; holding
    the whole original sequence would double the corpus in memory.
    """
    base_rel = 'inputs/sequence-120f/frame_0006.bgra'
    base = []
    def original(rel):
        if rel == base_rel:
            if not base:
                base.append(verified_bytes(gap_root, rel, gap_index))
            return base[0]
        return verified_bytes(gap_root, rel, gap_index)
    for f in frames:
        if index.get(f['input']) != (f['input_byte_length'], f['input_sha256']):
            raise ValueError('Windows input provenance disagrees with the transfer index')
    staging = staging_directory(destination, [index[f['input']][0] for f in frames])
    try:
        staged = []
        for number, f in enumerate(frames):
            rel = f['input']
            data = verified_bytes(root, rel, index)
            if rel.startswith('inputs/sequence-120f/'):
                expected = original(rel)
            elif rel.startswith('inputs/hold-ramp/amplitude_'):
                percent = int(Path(rel).stem.split('_')[1])
                if not 0 <= percent <= 100:
                    raise ValueError('invalid amplitude')
                derived = bytearray(original(base_rel))
                lut = bytes((v*percent+128*(100-percent))//100 for v in range(256))
                for channel in range(3):
                    derived[channel::4] = derived[channel::4].translate(lut)
                expected = derived
            else:
                raise ValueError('unqualified input provenance')
            if data != expected:
                raise ValueError('Windows input derivation differs from pinned original')
            staged.append(stage_file(staging, number, Path(rel).name, data))
        return staged
    except BaseException:
        # A pin mismatch raises SystemExit. Hand ownership to the session
        # loop only after the entire set of staged copies is ready.
        try:
            release_staging(staging)
        except OSError:
            # Report a residual directory without replacing the pin or I/O error.
            print('Warning: failed to remove partially staged inputs', file=sys.stderr)
        raise


def packet_contract(data, frame, code):
    q, s, tags, masks = packet_tables(data)
    bands = []
    for band in sample.parse_sample(data)['bands']:
        values = {}
        for offset in range(band['frame_start'], band['chunk_offset'], 4):
            tag, value = struct.unpack_from('>hH', data, offset)
            values[tag] = value
        bands.append(dict(channel=band['channel'], subband=band['subband'],
                          quant_53=values.get(53), scale_54=values.get(54)))
    if (bands != frame['packet_band_quant_scale'] or masks != frame['metadata_mask_ranges'] or
        struct.unpack_from('>hH', data, 84) != (-80, code) or frame['sdk_profile_tag_minus_80'] != code):
        raise ValueError('SDK packet tags/profile/masks differ from manifest')
    return q, s


def compare(root, index, session, encoder, directory, state, inputs):
    profile = session['profile']; frames = session['frames']; code = PROFILES.index(profile)+1
    for i, f in enumerate(frames):
        if index.get(f['sdk_packet']) != (f['sdk_byte_length'], f['sdk_sha256']):
            raise ValueError('SDK packet provenance disagrees with the transfer index')
        packet_contract(verified_bytes(root, f['sdk_packet'], index), f, code)
        if f['previous_sdk_sample_bytes'] != (frames[i-1]['sdk_byte_length'] if i else None):
            raise ValueError('SDK previous sample order mismatch')
    if state:
        trace = verified_bytes(root, profile+'/trace.tsv', index).decode('utf-8').splitlines()
        expected = ['%d	%d	%d	%d	%d	frame_%d.cfhd' % (
            f['sdk_overbitrate_after_encode'], f['sdk_rate_limiter_after_encode'],
            f['sdk_lastgopbitcount_after_encode'], i, f['sdk_byte_length'], i) for i, f in enumerate(frames)]
        if trace != expected:
            raise ValueError('direct SDK trace differs from manifest')
    if directory.exists():
        raise ValueError('writer output already exists')
    # The CLI requires an existing parent and creates its output exclusively.
    directory.parent.mkdir(parents=True, exist_ok=True)
    prefix = [sys.executable, str(encoder)] if encoder.suffix == '.py' else [str(encoder)]
    subprocess.run(prefix+['--coefficient-hash', 'off', '--quality', profile, str(directory)]+
                   inputs, check=True, capture_output=True, text=True)
    trace = json.loads(output_bytes(directory/'trace.json', MAX_METADATA_BYTES))['frames']
    trace_contract(trace, len(frames))
    if state:
        for actual in trace:
            integer_state_fields(actual, ('fs_overbitrate', 'fs_rate_limiter', 'previous_sample_bytes'))
    rows = []
    for i, (f, actual) in enumerate(zip(frames, trace)):
        sdk = verified_bytes(root, f['sdk_packet'], index)
        ours = output_bytes(directory/('frame_%04d.cfhd' % i), MAX_PACKET_BYTES)
        q, s = packet_tables(ours)[:2]; sdk_q, sdk_s = packet_tables(sdk)[:2]
        a = sample.normalized_sample(sdk, sample.parse_sample(sdk), f['metadata_mask_ranges'])
        b = sample.normalized_sample(ours, sample.parse_sample(ours), f['metadata_mask_ranges'])
        state_equal = (not state or
                       (actual['fs_overbitrate'] == f['sdk_overbitrate_after_encode'] and
                        actual['fs_rate_limiter'] == f['sdk_rate_limiter_after_encode'] and
                        actual['previous_sample_bytes'] == (f['previous_sdk_sample_bytes'] or 0)))
        rows.append(dict(frame_index=i, equal=a == b, tables_equal=q == sdk_q and s == sdk_s,
                         state_equal=state_equal, first_diff=first_diff(a, b),
                         sdk_bytes=len(sdk), writer_bytes=len(ours),
                         sdk_overbitrate=f.get('sdk_overbitrate_after_encode'),
                         writer_overbitrate=actual['fs_overbitrate'],
                         sdk_previous_sample_bytes=f['previous_sdk_sample_bytes'],
                         writer_previous_sample_bytes=actual['previous_sample_bytes']))
    return dict(status='PASS' if all(r['equal'] and r['tables_equal'] and r['state_equal'] for r in rows) else 'FAIL',
                matched=sum(r['equal'] for r in rows), requested=len(rows), frames=rows,
                hold_witness_frames=[3, 4] if state else None)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--corpus', type=Path, required=True)
    p.add_argument('--gap-corpus', type=Path, required=True)
    p.add_argument('--group', choices=list(PINS), required=True)
    p.add_argument('--encoder', type=Path, required=True)
    p.add_argument('--work', type=Path, required=True)
    p.add_argument('--report', type=Path, required=True)
    a = p.parse_args(); root = (a.corpus/a.group).resolve(); gap = a.gap_corpus.resolve()
    index = inventory(root, PINS[a.group]); gap_index = inventory(gap, GAP_PIN)
    manifest = json.loads(verified_bytes(root, 'manifest.json', index))
    sessions = validate_sessions(manifest, a.group)
    a.work.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=str(a.work)))
    out = {}
    for session in sessions:
        profile = session['profile']
        key = profile+'/'+session.get('sequence', 'direct-state')
        inputs = source_inputs(root, index, gap, gap_index, session['frames'], run/'inputs'/key)
        try:
            out[key] = compare(root, index, session, a.encoder.resolve(), run/key,
                               a.group == 'group-c-sdk-state', inputs)
        finally:
            release_staging(run/'inputs'/key)
        print(key, out[key]['status'], str(out[key]['matched'])+'/'+str(out[key]['requested']), flush=True)
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(json.dumps(out, indent=1)+chr(10))
    return int(any(r['status'] != 'PASS' for r in out.values()))

if __name__ == '__main__':
    raise SystemExit(main())
