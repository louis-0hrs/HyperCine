#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Portable falsifiers for the independently pinned Windows state gate."""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import p6_windows_sdk_gate as gate


def witness():
    sessions = []
    for profile, limit in gate.LIMITS.items():
        sizes = [limit//120, limit//120, limit//240*9//10,
                 limit//240*9//10, limit//240*9//10, 100, 100]
        frames = []
        for i, size in enumerate(sizes):
            previous = sizes[i-1] if i else None
            frames.append(dict(frame_index=i, sdk_byte_length=size,
                               previous_sdk_sample_bytes=previous,
                               previous_bitrate_30fps=previous*240 if i else None,
                               sdk_lastgopbitcount_after_encode=size*8,
                               sdk_overbitrate_after_encode=gate.STATE[i],
                               sdk_rate_limiter_after_encode=0))
        sessions.append(dict(profile=profile, frames=frames,
                             limit_bits_per_second=limit, state_source=gate.STATE_SOURCE))
    return dict(schema=1, sdk_upstream_commit=gate.FROZEN, sessions=sessions)


class WindowsGateContract(unittest.TestCase):
    def test_positive_contract_only_not_packet_evidence(self):
        self.assertEqual(len(gate.validate_sessions(witness(), 'group-c-sdk-state')), 3)

    def test_missing_wrong_profile_order_and_state(self):
        for mode in ('profile', 'missing', 'reorder', 'truncated', 'state', 'rate', 'hold', 'source'):
            bad = witness(); frames = bad['sessions'][0]['frames']
            if mode == 'profile': bad['sessions'][0]['profile'] = 'high'
            if mode == 'missing': bad['sessions'].pop()
            if mode == 'reorder': frames[1], frames[2] = frames[2], frames[1]
            if mode == 'truncated': frames.pop()
            if mode == 'state': frames[3]['sdk_overbitrate_after_encode'] = 0
            if mode == 'rate': frames[3]['previous_bitrate_30fps'] += 1
            if mode == 'hold':
                frames[2]['sdk_byte_length'] = 100
                frames[2]['sdk_lastgopbitcount_after_encode'] = 800
                frames[3]['previous_sdk_sample_bytes'] = 100
                frames[3]['previous_bitrate_30fps'] = 24000
            if mode == 'source': bad['sessions'][0]['state_source'] = 'packet inferred'
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                gate.validate_sessions(bad, 'group-c-sdk-state')

    def test_sdk_state_requires_nonnegative_integer_fields(self):
        fields = ('sdk_byte_length', 'sdk_lastgopbitcount_after_encode',
                  'sdk_overbitrate_after_encode', 'sdk_rate_limiter_after_encode',
                  'previous_sdk_sample_bytes', 'previous_bitrate_30fps')
        for field in fields:
            for value in (False, True, 0.0, None, '0', -1):
                bad = witness()
                bad['sessions'][0]['frames'][1][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    gate.validate_sessions(bad, 'group-c-sdk-state')
        # Integral float aliases used to satisfy every numeric equality.
        for field in fields:
            bad = witness(); frame = bad['sessions'][0]['frames'][1]
            frame[field] = float(frame[field])
            with self.subTest(field=field), self.assertRaises(ValueError):
                gate.validate_sessions(bad, 'group-c-sdk-state')
        for value in (False, 0, 0.0):
            for field in ('previous_sdk_sample_bytes', 'previous_bitrate_30fps'):
                bad = witness(); bad['sessions'][0]['frames'][0][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    gate.validate_sessions(bad, 'group-c-sdk-state')
        bad = witness(); bad['sessions'][0]['limit_bits_per_second'] = float(gate.LIMITS['low'])
        with self.assertRaises(ValueError):
            gate.validate_sessions(bad, 'group-c-sdk-state')

    def test_zero_and_one_sdk_boolean_aliases_rejected(self):
        for field, index in (('sdk_overbitrate_after_encode', 0),
                             ('sdk_overbitrate_after_encode', 4),
                             ('sdk_rate_limiter_after_encode', 0)):
            bad = witness(); frame = bad['sessions'][0]['frames'][index]
            frame[field] = bool(frame[field])
            with self.subTest(field=field, index=index), self.assertRaises(ValueError):
                gate.validate_sessions(bad, 'group-c-sdk-state')

    def test_integer_state_field_shapes_and_values(self):
        fields = ('fs_overbitrate', 'fs_rate_limiter', 'previous_sample_bytes')
        gate.integer_state_fields(dict(zip(fields, (0, 1, 100))), fields)
        for bad in (None, [], False, 0, ''):
            with self.subTest(record=bad), self.assertRaises(ValueError):
                gate.integer_state_fields(bad, fields)
        for field in fields:
            for value in (False, True, 0.0, 1.0, float('nan'), float('inf'), None, '0', -1, [], {}):
                record = dict(zip(fields, (0, 1, 100))); record[field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    gate.integer_state_fields(record, fields)
            record = dict(zip(fields, (0, 1, 100))); del record[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                gate.integer_state_fields(record, fields)

    def test_index_pin_fails_before_artifact_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'TRANSFER_SHA256.tsv').write_text('rewritten')
            with self.assertRaisesRegex(ValueError, 'pin mismatch'):
                gate.inventory(root, gate.PINS['group-c-sdk-state'])


class StagedSourceInputs(unittest.TestCase):
    """The child gets owned copies; the corpus path is only ever verified."""

    def pin(self, data):
        return (len(data), hashlib.sha256(data).hexdigest())

    def test_source_inputs_stages_verified_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp); windows = base/'windows'; gap = base/'gap'
            rel = 'inputs/sequence-120f/frame_0000.bgra'; data = b'pinned windows input'
            for root in (windows, gap):
                (root/Path(rel).parent).mkdir(parents=True)
                (root/rel).write_bytes(data)
            pin = self.pin(data)
            frames = [dict(frame_index=0, input=rel, input_byte_length=pin[0],
                           input_sha256=pin[1])]
            staging = base/'work'/'staging'; staging.mkdir(parents=True)
            with gate.Directory.open(staging) as staged:
                paths = gate.source_inputs(windows, {rel: pin}, gap, {rel: pin}, frames, staged)
            self.assertEqual(len(paths), 1)
            self.assertEqual(Path(paths[0]).read_bytes(), data)
            with self.assertRaises(ValueError):
                Path(paths[0]).relative_to(windows)
            # A later corpus replacement cannot change the copy the child got.
            (windows/rel).write_bytes(bytes(b'X' + data[1:]))
            self.assertEqual(Path(paths[0]).read_bytes(), data)
            staging = base/'work'/'second'; staging.mkdir()
            with gate.Directory.open(staging) as staged:
                with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                    gate.source_inputs(windows, {rel: pin}, gap, {rel: pin}, frames, staged)

    def test_amplitude_inputs_are_derived_from_pinned_originals(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp); windows = base/'windows'; gap = base/'gap'
            source = bytes([10, 200, 30, 255, 40, 50, 60, 255])
            original = 'inputs/sequence-120f/frame_0006.bgra'
            (gap/'inputs/sequence-120f').mkdir(parents=True)
            (gap/original).write_bytes(source)
            lut = bytes((v*50+128*50)//100 for v in range(256))
            derived = bytearray(source)
            for channel in range(3):
                derived[channel::4] = derived[channel::4].translate(lut)
            rel = 'inputs/hold-ramp/amplitude_50.bgra'
            (windows/'inputs/hold-ramp').mkdir(parents=True)
            (windows/rel).write_bytes(bytes(derived))
            pin = self.pin(bytes(derived))
            frames = [dict(frame_index=3, input=rel, input_byte_length=pin[0],
                           input_sha256=pin[1])]
            staging = base/'work'/'staging'; staging.mkdir(parents=True)
            with gate.Directory.open(staging) as staged:
                paths = gate.source_inputs(windows, {rel: pin}, gap, {original: self.pin(source)},
                                           frames, staged)
            self.assertEqual(Path(paths[0]).read_bytes(), bytes(derived))
            # The derivation control: a correctly pinned but wrongly derived
            # input must be rejected, not staged as if it were the original.
            wrong = bytes(b'Z' + bytes(derived)[1:])
            (windows/rel).write_bytes(wrong)
            wrong_pin = self.pin(wrong)
            frames = [dict(frame_index=3, input=rel, input_byte_length=wrong_pin[0],
                           input_sha256=wrong_pin[1])]
            staging = base/'work'/'second'; staging.mkdir()
            with gate.Directory.open(staging) as staged:
                with self.assertRaisesRegex(ValueError, 'derivation'):
                    gate.source_inputs(windows, {rel: wrong_pin}, gap, {original: self.pin(source)},
                                       frames, staged)


if __name__ == '__main__':
    unittest.main()
