# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Test-only child for P6 comparisons. It never needs a live corpus path."""
from functools import partial
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import p6_sdk_gap_gate as gap


FIELDS = ('fs_overbitrate', 'fs_rate_limiter', 'previous_sample_bytes')
SCHEMA = tuple(field + '_' + kind for field in FIELDS
               for kind in ('bool', 'float', 'missing')) + ('overbitrate_true',)


def prepare(work, root, index, frames, *, state=False):
    """Snapshot reference packets once. Only the gap gate stages its own inputs."""
    key = 'sdk_packet' if state else 'packet'
    for frame in frames:
        if (index.get(frame[key]) != (frame['sdk_byte_length'], frame['sdk_sha256']) or
                index.get(frame['input']) != (frame['input_byte_length'], frame['input_sha256'])):
            raise ValueError('comparison fixture disagrees with transfer index')
    sizes = [index[f['input']][0] for f in frames] if state else []
    directory = gap.staging_directory(work / 'reference', sizes,
                                      packets=[index[f[key]][0] for f in frames])
    inputs = []
    records = []
    for i, frame in enumerate(frames):
        trace = dict(frame_index=i)
        if state:
            trace.update(fs_overbitrate=frame['sdk_overbitrate_after_encode'],
                         fs_rate_limiter=frame['sdk_rate_limiter_after_encode'],
                         previous_sample_bytes=frame['previous_sdk_sample_bytes'] or 0)
            source = gap.verified_bytes(root, frame['input'], index)
            inputs.append(gap.stage_file(directory, i, 'input.bgra', source))
        with (directory / ('%04d.cfhd' % i)).open('xb') as stream:
            stream.write(gap.verified_bytes(root, frame[key], index))
        records.append(dict(trace=trace, packet=index[frame[key]], source=index[frame['input']]))
    with (directory / 'frames.json').open('x') as stream:
        json.dump(records, stream)
    return inputs


def emit():
    work = Path(os.environ['P6_TEST_WORK'])
    mode = os.environ['P6_TEST_MODE']
    ref = work / 'reference'
    records = json.loads(gap.output_bytes(ref / 'frames.json', gap.MAX_METADATA_BYTES))
    out = Path(sys.argv[5])
    if (sys.argv[1:5] != ['--coefficient-hash', 'off', '--quality', 'low'] or
            len(sys.argv[6:]) != len(records) or work not in out.resolve().parents):
        raise ValueError('unexpected comparison child arguments')
    out.mkdir()
    trace = []
    for i, (filename, record) in enumerate(zip(sys.argv[6:], records)):
        path = Path(filename)
        if work not in path.resolve().parents:
            raise ValueError('input outside comparison work directory')
        gap.read_owned(path, *record['source'])
        data = gap.read_owned(ref / ('%04d.cfhd' % i), *record['packet'])
        if mode == 'tamper' and i == 0:
            data = bytearray(data)
            data[87] ^= 1
        if mode != 'missing' or i != 2:
            (out / ('frame_%04d.cfhd' % i)).write_bytes(data)
        trace.append(record['trace'])
    if mode == 'truncate':
        trace.pop()
    elif mode == 'reorder':
        trace[1], trace[2] = trace[2], trace[1]
    elif mode == 'state':
        trace[3]['fs_overbitrate'] = 0
    elif mode == 'limiter':
        trace[4]['fs_rate_limiter'] += 1
    elif mode == 'previous':
        trace[0]['previous_sample_bytes'] = 1
    elif mode == 'overbitrate_true':
        trace[4]['fs_overbitrate'] = True
    elif mode in SCHEMA:
        field, kind = mode.rsplit('_', 1)
        if kind == 'missing':
            del trace[0][field]
        else:
            trace[0][field] = False if kind == 'bool' else float(trace[0][field])
    (out / 'trace.json').write_text(json.dumps(dict(frames=trace)))


def check_result(result, count, mode, *, state):
    """A rejected mutation must change exactly the intended row and column."""
    gap.trace_contract(result['frames'], count)
    state_faults = {'state': 3, 'limiter': 4, 'previous': 0} if state else {}
    if ((mode not in ('baseline', 'tamper') and mode not in state_faults) or
            result['status'] != ('PASS' if mode == 'baseline' else 'FAIL') or
            result['requested'] != count or result['matched'] != count - int(mode == 'tamper')):
        raise AssertionError('unexpected comparison outcome for ' + mode)
    for i, row in enumerate(result['frames']):
        expect_equal = mode != 'tamper' or i != 0
        expect_state = i != state_faults.get(mode)
        if (row['tables_equal' if state else 'packet_tables_equal'] is not True or
                row['sdk_bytes'] != row['writer_bytes'] or
                row['equal'] is not expect_equal or row['first_diff'] != (None if expect_equal else 87) or
                (state and row['state_equal'] is not expect_state)):
            raise AssertionError('wrong comparison failure at frame %d for %s' % (i, mode))


def controls(work, compare, count, *, state=False):
    modes = ('baseline', 'truncate', 'reorder')
    modes += ('state', 'limiter', 'previous', 'tamper', 'missing') + SCHEMA if state else ('tamper',)
    for mode in modes:
        output = work / mode
        # Restoring all of os.environ can drop unrelated empty values from
        # subsequent Windows children. Pass these settings only at launch.
        env = dict(os.environ, P6_TEST_WORK=str(work), P6_TEST_MODE=mode)
        with mock.patch.object(subprocess, 'run', partial(subprocess.run, env=env)):
            try:
                result = compare(Path(__file__).resolve(), output)
            except ValueError as error:
                if mode in ('truncate', 'reorder'):
                    if str(error) != 'trace count/order mismatch':
                        raise
                elif mode in SCHEMA:
                    if str(error) != 'expected nonnegative integer state fields':
                        raise
                elif mode == 'missing':
                    expected = {'frame_%04d.cfhd' % i for i in range(count) if i != 2}
                    if (str(error) != 'missing or unsafe corpus artifact' or
                            {p.name for p in output.iterdir()} != expected | {'trace.json'}):
                        raise
                else:
                    raise
            else:
                check_result(result, count, mode, state=state)
        print('comparison-site control', mode, 'PASS')


if __name__ == '__main__':
    emit()
