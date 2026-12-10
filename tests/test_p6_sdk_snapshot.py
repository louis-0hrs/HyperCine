#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Corpus-free controls for the P6 gate snapshot and child-handoff contract.

The P6 replay gates verify a corpus artifact and then use it. Reading the path
again after that check is a different object: a producer that replaces the file
between verification and consumption reaches the packet parser, the trace
comparison or the encoder child while the report claims the pinned bytes. These
controls require that the consumed bytes are the verified snapshot, that the
transfer index is parsed from the same bytes whose SHA was checked, and that the
encoder child receives a copy this run owns instead of a corpus path.

Each control names the single weakening it defends against, so a green suite
means the contract is enforced and not merely that the fixture works.
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import p6_sdk_gap_gate as gate
import p6_windows_sdk_gate as windows


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pin(path):
    data = Path(path).read_bytes()
    return len(data), sha(data)


class SnapshotBinding(unittest.TestCase):
    """A verified artifact is consumed as bytes, not as a re-opened path."""

    def test_verified_bytes_survive_a_replacement_during_the_call(self):
        """The replacement lands after the verified read, before consumption."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pinned = b'original packet bytes' * 64
            artifact = root / 'packet.cfhd'
            artifact.write_bytes(pinned)
            index = {'packet.cfhd': pin(artifact)}
            real = gate._read_snapshot

            def racing(root_path, name, maximum, exact=None):
                data = real(root_path, name, maximum, exact=exact)
                artifact.write_bytes(b'replaced packet bytes' * 64)
                return data

            with mock.patch.object(gate, '_read_snapshot', side_effect=racing):
                self.assertEqual(gate.verified_bytes(root, 'packet.cfhd', index), pinned)
            self.assertEqual(artifact.read_bytes(), b'replaced packet bytes' * 64)

    def test_declared_pin_length_bounds_the_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / 'packet.cfhd'
            artifact.write_bytes(b'x' * 8)
            with self.assertRaisesRegex(SystemExit, 'byte length'):
                gate.verified_bytes(root, 'packet.cfhd', {'packet.cfhd': (16, sha(b'x' * 16))})

    def test_verified_still_rejects_unsafe_selectors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'packet.cfhd').write_bytes(b'x')
            index = {'packet.cfhd': pin(root / 'packet.cfhd')}
            for rel in ['../packet.cfhd', '/packet.cfhd', 'drive:packet.cfhd', 'folder' + chr(92) + 'packet.cfhd']:
                with self.subTest(rel=rel), self.assertRaisesRegex(ValueError, 'unsafe'):
                    gate.verified_bytes(root, rel, index)
            with self.assertRaisesRegex(ValueError, 'absent'):
                gate.verified_bytes(root, 'other.cfhd', index)


class TransferIndexBinding(unittest.TestCase):
    """The parsed index is the snapshot whose pin was checked, once."""

    def test_index_is_parsed_from_the_hashed_snapshot(self):
        record = b'packet.cfhd\t4\t' + b'0' * 64 + b'\n'
        replaced = b'packet.cfhd\t4\t' + b'1' * 64 + b'\n'
        self.assertEqual(len(record), len(replaced))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'TRANSFER_SHA256.tsv').write_bytes(record)
            self.assertEqual(gate.pinned_index(root, sha(record)), {'packet.cfhd': (4, '0' * 64)})

            (root / 'TRANSFER_SHA256.tsv').write_bytes(replaced)
            with self.assertRaisesRegex(ValueError, 'pin mismatch'):
                gate.pinned_index(root, sha(record))

    def test_index_parse_cannot_read_a_second_object(self):
        """The parsed records are the hashed bytes, not a later read of the path."""
        record = b'packet.cfhd\t4\t' + b'0' * 64 + b'\n'
        replaced = b'packet.cfhd\t4\t' + b'1' * 64 + b'\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = root / 'TRANSFER_SHA256.tsv'
            index.write_bytes(record)

            def replaced_after_the_pin(root_path, name, maximum, exact=None):
                index.write_bytes(replaced)
                return record

            with mock.patch.object(gate, '_read_snapshot', side_effect=replaced_after_the_pin):
                self.assertEqual(gate.pinned_index(root, sha(record)), {'packet.cfhd': (4, '0' * 64)})

    def test_index_pin_must_be_a_full_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'TRANSFER_SHA256.tsv').write_bytes(b'packet.cfhd\t4\t' + b'0' * 64 + b'\n')
            for pin_value in ['', '0' * 63, '0' * 64 + '\n', 'G' * 64, None]:
                with self.subTest(pin=pin_value), self.assertRaisesRegex(ValueError, 'invalid transfer index pin'):
                    gate.pinned_index(root, pin_value)

    def test_windows_inventory_reads_the_index_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = b'packet'
            (root / 'packet.cfhd').write_bytes(data)
            record = 'packet.cfhd\t%d\t%s\n' % (len(data), sha(data))
            (root / 'TRANSFER_SHA256.tsv').write_bytes(record.encode('ascii'))
            index = windows.inventory(root, sha(record.encode('ascii')))
            self.assertEqual(sorted(index), ['packet.cfhd'])


class ChildHandoff(unittest.TestCase):
    """The encoder child receives a copy this run owns, never a corpus path."""

    def test_staged_bytes_are_copies_outside_the_source_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'corpus'
            root.mkdir()
            snapshot = b'verified input bytes' * 8
            (root / 'frame_0000.bgra').write_bytes(snapshot)
            staged = gate.stage_bytes(Path(tmp) / 'staged' / 'low',
                                      [('frame_0000.bgra', snapshot)])
            self.assertEqual(len(staged), 1)
            self.assertNotIn(str(root), staged[0])
            self.assertEqual(Path(staged[0]).read_bytes(), snapshot)

            # A replacement in the corpus cannot reach the staged copy.
            (root / 'frame_0000.bgra').write_bytes(b'replaced input bytes' * 8)
            self.assertEqual(Path(staged[0]).read_bytes(), snapshot)

    def test_staging_refuses_an_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / 'staged'
            destination.mkdir()
            with self.assertRaisesRegex(ValueError, 'already exists'):
                gate.stage_bytes(destination, [('input.bgra', b'x')])

    def test_staging_rejects_a_path_instead_of_a_name(self):
        # A backslash is a separator only on Windows; on POSIX it is an
        # ordinary filename character, so that arm is host-specific.
        names = ['', '.', '..', '../input.bgra', 'folder/input.bgra']
        if os.name == 'nt':
            names.append('folder' + chr(92) + 'input.bgra')
        with tempfile.TemporaryDirectory() as tmp:
            for name in names:
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'invalid staged input name'):
                    gate.stage_bytes(Path(tmp) / 'staged', [(name, b'x')])

    def test_measure_passes_staged_inputs_to_the_encoder(self):
        """The real comparison entry hands the child copies, not corpus paths."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'corpus'
            kind = 'low/sequence-120f'
            frames = []
            for frame in (0, 1):
                source = b'input bytes %d' % frame
                packet = b'packet bytes %d' % frame
                for name, data in (('inputs/frame_%04d.bgra' % frame, source),
                                   ('packets/frame_%04d.cfhd' % frame, packet)):
                    path = root / kind / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                frames.append({'frame_index': frame,
                               'input': kind + '/inputs/frame_%04d.bgra' % frame,
                               'packet': kind + '/packets/frame_%04d.cfhd' % frame,
                               'input_sha256': sha(source), 'input_byte_length': len(source),
                               'sdk_sha256': sha(packet), 'sdk_byte_length': len(packet),
                               'packet_quant': [1], 'packet_scale': [2],
                               'packet_tags': [], 'metadata_mask_ranges': []})
            manifest = {'schema_version': 1, 'profile': 'low', 'kind': 'sequence-120f',
                        'geometry': [1920, 1080], 'timebase': 'SDK default 30 fps',
                        'sdk': {'implementation': 'original CFHD_EncodeSample', 'frozen_ref': gate.FROZEN},
                        'frames': frames}
            trace = ['%d\t%d\tframe_%d.cfhd' % (frame['frame_index'], frame['sdk_byte_length'],
                                               frame['frame_index']) for frame in frames]
            for rel, data in ((kind + '/manifest.json', json.dumps(manifest).encode()),
                              (kind + '/packets/trace.tsv', ('\n'.join(trace) + '\n').encode())):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            index = {}
            for path in root.rglob('*'):
                if path.is_file():
                    data = path.read_bytes()
                    index[path.relative_to(root).as_posix()] = (len(data), sha(data))

            recorded = {}

            def child(argv, **kwargs):
                recorded['argv'] = argv
                # The replacement happens when the child would open its inputs.
                for frame in (0, 1):
                    (root / kind / ('inputs/frame_%04d.bgra' % frame)).write_bytes(b'replaced input bytes')
                raise RuntimeError('staged handoff recorded')

            with mock.patch.object(gate, 'packet_tables', return_value=([1], [2], [], [])):
                with mock.patch.object(gate.subprocess, 'run', side_effect=child):
                    with self.assertRaisesRegex(RuntimeError, 'staged handoff recorded'):
                        gate.measure(root, index, root / 'encoder', Path(tmp) / 'work', 'low',
                                     'sequence-120f', 2)
            inputs = recorded['argv'][-2:]
            self.assertEqual(len(inputs), 2)
            for frame, staged in enumerate(inputs):
                self.assertNotIn(str(root), staged, 'the child received a corpus path')
                self.assertEqual(Path(staged).read_bytes(), b'input bytes %d' % frame)

    def test_windows_source_inputs_stage_the_verified_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, gap = Path(tmp) / 'windows', Path(tmp) / 'gap'
            rel = 'inputs/sequence-120f/frame_0000.bgra'
            original = b'original sequence input'
            for tree in (root, gap):
                path = tree / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(original)
            index = {rel: (len(original), sha(original))}
            staged = windows.source_inputs(root, index, gap, dict(index),
                                           [{'input': rel,
                                             'input_byte_length': len(original),
                                             'input_sha256': sha(original)}],
                                           Path(tmp) / 'staged')
            self.assertEqual(len(staged), 1)
            self.assertNotIn(str(root), staged[0], 'the child received a corpus path')
            self.assertEqual(Path(staged[0]).read_bytes(), original)

            (root / rel).write_bytes(b'replaced sequence input')
            self.assertEqual(Path(staged[0]).read_bytes(), original)

    def test_staged_snapshot_is_rehashed_before_it_is_compared(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = b'packet' * 32
            staged = gate.stage_bytes(Path(tmp) / 'staged', [('packet.cfhd', data)])[0]
            self.assertEqual(gate.read_owned(Path(staged), len(data), sha(data)), data)

            Path(staged).write_bytes(b'packeT' * 32)
            with self.assertRaisesRegex(ValueError, 'differs from its pin'):
                gate.read_owned(Path(staged), len(data), sha(data))
            with self.assertRaises(ValueError):
                gate.read_owned(Path(staged), len(data) - 1, sha(data))


if __name__ == '__main__':
    unittest.main()
