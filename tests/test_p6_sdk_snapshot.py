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
import subprocess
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


def measure_fixture(tmp, count=2, packet_size=0):
    """A synthetic low/sequence-120f corpus with its transfer index."""
    root = Path(tmp) / 'corpus'
    kind = 'low/sequence-120f'
    frames = []
    for frame in range(count):
        source = b'input bytes %d' % frame
        packet = (b'packet bytes %d' % frame).ljust(packet_size, b'\0')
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
    return root, index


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

    def test_same_size_replacement_before_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / 'packet.cfhd'
            artifact.write_bytes(b'packet')
            index = {artifact.name: pin(artifact)}
            real = gate._read_snapshot

            def replace(*args, **kwargs):
                artifact.write_bytes(b'packeT')
                return real(*args, **kwargs)

            with mock.patch.object(gate, '_read_snapshot', side_effect=replace):
                with self.assertRaisesRegex(SystemExit, 'hash mismatch'):
                    gate.verified_bytes(root, artifact.name, index)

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

    def test_declared_pin_above_the_tool_budget_is_refused_before_opening(self):
        """A transient index may claim twenty digits; the tool decides the cap."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'packet.cfhd').write_bytes(b'x' * 8)
            index = {'packet.cfhd': (gate.MAX_ARTIFACT_BYTES + 1, sha(b'x'))}
            with mock.patch.object(gate, '_read_snapshot',
                                   side_effect=AssertionError('artifact was opened')):
                for verify in (gate.verified_bytes, gate.verified):
                    with self.subTest(verify=verify.__name__), \
                            self.assertRaisesRegex(SystemExit, 'artifact byte budget'):
                        verify(root, 'packet.cfhd', index)

    def test_artifact_classes_limit_both_readers_before_io(self):
        for rel in ('manifest.json', 'low/sequence-120f/manifest.json',
                    'low/sequence-120f/packets/trace.tsv'):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                maximum = 4 * 1024 * 1024
                data = b'x' * maximum
                path.write_bytes(data)
                index = {rel: (len(data), sha(data))}
                with mock.patch.object(gate, '_read_snapshot', wraps=gate._read_snapshot) as read, \
                        mock.patch.object(gate, '_hash_artifact', wraps=gate._hash_artifact) as stream:
                    self.assertEqual(gate.verified_bytes(root, rel, index), data)
                    self.assertEqual(gate.verified(root, rel, index), path)
                    read.assert_called_once_with(root, rel, maximum, exact=maximum)
                    stream.assert_called_once_with(root, rel, maximum, exact=maximum)
                    read.reset_mock()
                    stream.reset_mock()
                    path.write_bytes(data + b'!')
                    index[rel] = pin(path)
                    for verify in (gate.verified_bytes, gate.verified):
                        with self.assertRaisesRegex(SystemExit, 'artifact byte budget'):
                            verify(root, rel, index)
                    read.assert_not_called()
                    stream.assert_not_called()

    def test_non_metadata_can_exceed_the_metadata_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = bytes(gate.MAX_METADATA_BYTES + 1)
            name = 'frame_0000.cfhd'
            (root / name).write_bytes(data)
            index = {name: (len(data), sha(data))}
            self.assertEqual(gate.verified_bytes(root, name, index), data)
            self.assertEqual(gate.verified(root, name, index), root / name)
            with mock.patch.object(gate, 'MAX_ARTIFACT_BYTES', len(data) - 1):
                for verify in (gate.verified_bytes, gate.verified):
                    with self.assertRaisesRegex(SystemExit, 'artifact byte budget'):
                        verify(root, name, index)

    def test_inventory_pass_streams_instead_of_allocating(self):
        """The inventory hash must not materialize every artifact in memory."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = b'inventory artifact' * 32
            (root / 'packet.cfhd').write_bytes(data)
            index = {'packet.cfhd': (len(data), sha(data))}
            with mock.patch.object(gate, '_read_snapshot',
                                   side_effect=AssertionError('artifact was allocated')):
                self.assertEqual(gate.verified(root, 'packet.cfhd', index),
                                 root / 'packet.cfhd')

            (root / 'packet.cfhd').write_bytes(b'inventory artifacT' * 32)
            with self.assertRaisesRegex(SystemExit, 'hash mismatch'):
                gate.verified(root, 'packet.cfhd', index)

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

    def test_staging_refuses_a_request_beyond_the_scratch_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / 'staged'
            with self.assertRaisesRegex(ValueError, 'scratch byte budget'):
                gate.staging_directory(destination, [gate.MAX_STAGING_BYTES + 1])
            # A boolean is an int subclass but is not a byte count.
            with self.assertRaisesRegex(ValueError, 'invalid staged input size'):
                gate.staging_directory(destination, [True])
            self.assertFalse(destination.exists(), 'a refused request still created staging')

    def test_staging_refuses_insufficient_free_space(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / 'staged'
            with mock.patch.object(gate, 'available_bytes', return_value=1023):
                with self.assertRaisesRegex(ValueError, 'insufficient free space'):
                    gate.staging_directory(destination, [1024])
            self.assertFalse(destination.exists(), 'a refused request still created staging')

    def test_admission_refusal_never_launches_the_child(self):
        """A session that cannot be staged must fail before the encoder runs."""
        with tempfile.TemporaryDirectory() as tmp:
            root, index = measure_fixture(tmp)
            with mock.patch.object(gate, 'available_bytes', return_value=0):
                with mock.patch.object(gate.subprocess, 'run',
                                       side_effect=AssertionError('child was launched')):
                    with self.assertRaisesRegex(ValueError, 'insufficient free space'):
                        gate.measure(root, index, root / 'encoder', Path(tmp) / 'work', 'low',
                                     'sequence-120f', 2)
            self.assertFalse((Path(tmp) / 'work' / 'staged').exists(),
                             'a refused run created staging')

    def test_manifest_digest_disagreement_before_staging(self):
        for field in ('input_sha256', 'sdk_sha256'):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                root, index = measure_fixture(tmp)
                name = 'low/sequence-120f/manifest.json'
                manifest = json.loads((root / name).read_bytes())
                manifest['frames'][1][field] = '0' * 64
                (root / name).write_bytes(json.dumps(manifest).encode())
                index[name] = pin(root / name)
                with mock.patch.object(gate, 'staging_directory') as stage, \
                        mock.patch.object(gate.subprocess, 'run') as child:
                    with self.assertRaisesRegex(ValueError, 'frame/transfer provenance'):
                        gate.measure(root, index, root / 'encoder', Path(tmp) / 'work',
                                     'low', 'sequence-120f', 2)
                    stage.assert_not_called()
                    child.assert_not_called()

    def test_gap_budget_counts_staged_packets_with_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, index = measure_fixture(tmp)
            total = sum(size for name, (size, _) in index.items() if name.endswith(('.bgra', '.cfhd')))
            with mock.patch.object(gate, 'MAX_STAGING_BYTES', total - 1), \
                    mock.patch.object(gate.subprocess, 'run') as child:
                with self.assertRaisesRegex(ValueError, 'scratch byte budget'):
                    gate.measure(root, index, root / 'encoder', Path(tmp) / 'work',
                                 'low', 'sequence-120f', 2)
                child.assert_not_called()
            self.assertFalse((Path(tmp) / 'work').exists())

    def test_gap_admits_recorded_sequences_with_exact_free_space(self):
        # Exercise measure() through admission, stopping before any frame read.
        # Only the public packet sizes are needed. No GB-sized temporary files.
        report = Path(__file__).resolve().parents[1] / 'docs/SDK_GAP_PARITY_46.json'
        profiles = json.loads(report.read_bytes())['profiles']
        totals = {'low': 1091194084, 'medium': 1101988972,
                  'high': 1133130148, 'filmscan1': 1177183216}
        self.assertEqual(set(profiles), set(totals))
        kind = 'sequence-120f'
        bgra = 1920 * 1080 * 4

        class Admitted(Exception):
            pass

        for profile, total in totals.items():
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                work = root / 'work'
                staged = work / 'staged' / profile / kind
                frames, index, trace = [], {}, []
                for i, row in enumerate(profiles[profile]['frames']):
                    self.assertEqual(row['frame_index'], i)
                    packet = row['sdk_bytes']
                    source_name = 'inputs/frame_%04d.bgra' % i
                    packet_name = 'packets/frame_%04d.cfhd' % i
                    index[source_name] = (bgra, '0' * 64)
                    index[packet_name] = (packet, '1' * 64)
                    frames.append(dict(frame_index=i, input=source_name, packet=packet_name,
                                       input_byte_length=bgra, input_sha256='0' * 64,
                                       sdk_byte_length=packet, sdk_sha256='1' * 64))
                    trace.append('%d\t%d\tframe_%d.cfhd' % (i, packet, i))
                self.assertEqual(len(frames), 120)
                self.assertEqual(sum(size for size, _ in index.values()), total)
                manifest = dict(schema_version=1, profile=profile, kind=kind, geometry=[1920, 1080],
                                timebase='SDK default 30 fps', frames=frames,
                                sdk=dict(implementation='original CFHD_EncodeSample', frozen_ref=gate.FROZEN))
                folder = root / profile / kind
                (folder / 'packets').mkdir(parents=True)
                (folder / 'manifest.json').write_bytes(json.dumps(manifest).encode())
                (folder / 'packets/trace.tsv').write_bytes(('\n'.join(trace) + '\n').encode())
                for path in (folder / 'manifest.json', folder / 'packets/trace.tsv'):
                    index[path.relative_to(root).as_posix()] = pin(path)
                verify = gate.verified_bytes

                def observe(root, rel, index):
                    if rel == frames[0]['input']:
                        self.assertTrue(staged.is_dir())
                        raise Admitted
                    return verify(root, rel, index)

                with mock.patch.object(gate, 'verified_bytes', side_effect=observe), \
                        mock.patch.object(gate, 'available_bytes', return_value=total - 1) as free, \
                        mock.patch.object(gate.subprocess, 'run') as child:
                    args = root, index, root / 'encoder', work, profile, kind, len(frames)
                    with self.assertRaisesRegex(ValueError, 'insufficient free space'):
                        gate.measure(*args)
                    self.assertFalse(work.exists())
                    free.return_value = total
                    with self.assertRaises(Admitted):
                        gate.measure(*args)
                    self.assertFalse(staged.exists())
                    child.assert_not_called()

    def test_staging_limits_are_separate_and_finite(self):
        inputs, packets = 1024 ** 3, 256 * 1024 ** 2
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'new' / 'inputs'
            with mock.patch.object(gate, 'available_bytes', return_value=inputs + packets):
                for sizes, refs in (([inputs, 1], []), ([], [packets, 1]),
                                    ([inputs, 1], [packets]), ([inputs], [packets, 1])):
                    with self.subTest(sizes=sizes, refs=refs), \
                            self.assertRaisesRegex(ValueError, 'scratch byte budget'):
                        gate.staging_directory(target, sizes, packets=refs)
                    self.assertFalse(target.parent.exists())
                for bad in (True, -1, 2.5):
                    with self.assertRaisesRegex(ValueError, 'invalid staged input size'):
                        gate.staging_directory(target, [1], packets=[bad])
                    self.assertFalse(target.parent.exists())
                self.assertEqual(gate.staging_budget([inputs], packets=[packets]), inputs + packets)
                self.assertEqual(gate.staging_directory(target, [inputs], packets=[packets]), target)
                self.assertTrue(target.is_dir())

    def test_measure_passes_staged_inputs_to_the_encoder(self):
        """The real comparison entry hands the child copies, not corpus paths."""
        with tempfile.TemporaryDirectory() as tmp:
            root, index = measure_fixture(tmp)
            kind = 'low/sequence-120f'
            recorded = {}

            def child(argv, **kwargs):
                recorded['argv'] = argv
                recorded['staged'] = {Path(path).name: Path(path).read_bytes()
                                      for path in argv[-2:]}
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
            for path in inputs:
                self.assertNotIn(str(root), path, 'the child received a corpus path')
            self.assertEqual(recorded['staged']['frame_0000.bgra'], b'input bytes 0')
            self.assertEqual(recorded['staged']['frame_0001.bgra'], b'input bytes 1')

            # Retention is bounded to the child's use: the run drops the copies.
            self.assertFalse((Path(tmp) / 'work' / 'staged' / 'low' / 'sequence-120f').exists(),
                             'staged inputs outlived the child')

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

    def test_hold_ramp_base_is_not_held_or_re_read_per_amplitude(self):
        """Only the one base frame the derivation needs remains in memory."""
        with tempfile.TemporaryDirectory() as tmp:
            root, gap = Path(tmp) / 'windows', Path(tmp) / 'gap'
            base_rel = 'inputs/sequence-120f/frame_0006.bgra'
            base = b'\x10\x20\x30\x40' * 4
            for tree in (root, gap):
                path = tree / base_rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(base)
            frames = [{'input': base_rel, 'input_sha256': sha(base),
                       'input_byte_length': len(base)}]
            for percent in (50, 60):
                rel = 'inputs/hold-ramp/amplitude_%d.bgra' % percent
                lut = bytes((v*percent+128*(100-percent))//100 for v in range(256))
                derived = bytearray(base)
                for channel in range(3):
                    derived[channel::4] = derived[channel::4].translate(lut)
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bytes(derived))
                frames.append({'input': rel, 'input_sha256': sha(bytes(derived)),
                               'input_byte_length': len(derived)})
            index = {frame['input']: (frame['input_byte_length'], frame['input_sha256'])
                     for frame in frames}
            reads = {}
            real = windows.verified_bytes

            def counting(tree, rel, rows):
                reads[(Path(tree), rel)] = reads.get((Path(tree), rel), 0) + 1
                return real(tree, rel, rows)

            with mock.patch.object(windows, 'verified_bytes', side_effect=counting):
                staged = windows.source_inputs(root, index, gap, dict(index), frames,
                                               Path(tmp) / 'staged')
            self.assertEqual(len(staged), 3)
            self.assertEqual(Path(staged[1]).read_bytes(), bytes([72, 80, 88, 64]) * 4)
            # The independent Linux original is hashed once, not once per amplitude.
            self.assertEqual(reads.get((gap, base_rel)), 1)
            self.assertEqual(reads.get((root, base_rel)), 1)

    def test_emitted_output_is_read_under_a_bound(self):
        """The writer's own packets are read under a budget, not as whole files."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'frame_0000.cfhd'
            path.write_bytes(b'x' * 16)
            self.assertEqual(windows.output_bytes(path, 16), b'x' * 16)
            with self.assertRaises(ValueError):
                windows.output_bytes(path, 8)
            with self.assertRaises(ValueError):
                windows.output_bytes(path, 0)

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


class SessionCleanup(unittest.TestCase):
    """Use two synthetic inputs. Exercise the real staging and session cleanup."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / 'work'
        self.report = self.root / 'report.json'
        self.encoder = self.root / 'declining_encoder.py'
        self.encoder.write_text(
            'import sys\nfrom pathlib import Path\n'
            'raise SystemExit(17 if all(Path(p).is_file() for p in sys.argv[-2:]) else 19)\n',
            encoding='ascii')
        self.group = 'group-a-sequences'
        self.source = self.root / self.group
        self.original = self.root / 'original'
        self.destination = self.work / 'run' / 'inputs' / 'low' / 'sequence-120f'
        self.frames = []
        self.index = {}
        for i in range(2):
            name = 'inputs/sequence-120f/frame_%04d.bgra' % i
            data = bytes([16 + i, 32, 48, 64])
            for tree in (self.source, self.original):
                path = tree / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            self.index[name] = (len(data), sha(data))
            self.frames.append(dict(input=name, input_byte_length=len(data), input_sha256=sha(data),
                                    sdk_packet=name, sdk_byte_length=len(data), sdk_sha256=sha(data),
                                    previous_sdk_sample_bytes=4 if i else None))
        self.gap_index = dict(self.index)
        (self.source / 'manifest.json').write_bytes(b'{}')
        self.index['manifest.json'] = pin(self.source / 'manifest.json')

    def run_windows(self):
        run = self.work / 'run'
        run.mkdir(parents=True, exist_ok=True)
        session = dict(profile='low', sequence='sequence-120f', frames=self.frames)
        argv = ['test', '--corpus', str(self.root), '--gap-corpus', str(self.original),
                '--group', self.group, '--encoder', str(self.encoder),
                '--work', str(self.work), '--report', str(self.report)]
        # Keep the real file reads and staging. Only substitute the input
        # inventory, session shape, synthetic packet interpretation and run name.
        with mock.patch.object(sys, 'argv', argv), \
                mock.patch.object(windows, 'inventory', side_effect=[self.index, self.gap_index]), \
                mock.patch.object(windows, 'validate_sessions', return_value=[session]), \
                mock.patch.object(windows, 'packet_contract'), \
                mock.patch.object(tempfile, 'mkdtemp', return_value=str(run)):
            windows.main()

    def test_correctly_pinned_wrong_amplitude_releases_first_copy(self):
        base = 'inputs/sequence-120f/frame_0006.bgra'
        original = bytes([16, 32, 48, 64])
        (self.original / base).write_bytes(original)
        self.gap_index[base] = (len(original), sha(original))
        # At 50 percent the correct BGRA bytes are 72, 80, 88, 64.
        name = 'inputs/hold-ramp/amplitude_50.bgra'
        wrong = bytes([72, 80, 89, 64])
        (self.source / name).parent.mkdir()
        (self.source / name).write_bytes(wrong)
        self.index[name] = (len(wrong), sha(wrong))
        self.frames[1].update(input=name, input_sha256=sha(wrong))
        with mock.patch.object(windows.subprocess, 'run') as child, \
                mock.patch.object(windows, 'stage_file', wraps=windows.stage_file) as staged:
            with self.assertRaisesRegex(ValueError, 'derivation'):
                self.run_windows()
            staged.assert_called_once()
            child.assert_not_called()
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.report.exists())

    def test_changed_second_input_cleans_staging_on_system_exit(self):
        (self.source / self.frames[1]['input']).write_bytes(b'xxxx')
        with mock.patch.object(windows.subprocess, 'run') as child:
            with self.assertRaisesRegex(SystemExit, 'hash mismatch'):
                self.run_windows()
            child.assert_not_called()
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.report.exists())

    def test_cleanup_error_preserves_the_original_preparation_failure(self):
        (self.source / self.frames[1]['input']).write_bytes(b'xxxx')
        # A partial directory can remain on disk if deletion itself fails.
        with mock.patch.object(windows, 'release_staging', side_effect=PermissionError) as release, \
                mock.patch.object(windows.subprocess, 'run') as child, \
                mock.patch.object(sys, 'stderr') as errors:
            with self.assertRaisesRegex(SystemExit, 'hash mismatch'):
                self.run_windows()
            release.assert_called_once_with(self.destination)
            child.assert_not_called()
            errors.write.assert_any_call('Warning: failed to remove partially staged inputs')
        self.assertEqual(len(list(self.destination.rglob('*.bgra'))), 1)
        self.assertFalse(self.report.exists())

    def test_staging_write_failure_removes_only_owned_inputs(self):
        stage = windows.stage_file

        def write(destination, number, name, data):
            if number == 1:
                self.assertEqual(len(list(destination.rglob('*.bgra'))), 1)
                raise OSError('synthetic write failure')
            return stage(destination, number, name, data)

        with mock.patch.object(windows, 'stage_file', side_effect=write), \
                mock.patch.object(windows.subprocess, 'run') as child:
            with self.assertRaisesRegex(OSError, 'synthetic write failure'):
                self.run_windows()
            child.assert_not_called()
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.report.exists())

    def test_preexisting_destination_survives_refusal(self):
        self.destination.mkdir(parents=True)
        prior = self.destination / 'prior.bgra'
        prior.write_bytes(b'previous evidence')
        with mock.patch.object(windows.subprocess, 'run') as child:
            with self.assertRaisesRegex(ValueError, 'already exists'):
                self.run_windows()
            child.assert_not_called()
        self.assertEqual(list(self.destination.iterdir()), [prior])
        self.assertEqual(prior.read_bytes(), b'previous evidence')
        self.assertFalse(self.report.exists())

    def test_nonzero_child_releases_inputs_in_both_gates(self):
        # Windows stages two four-byte inputs. It does not stage SDK packets.
        with mock.patch.object(gate, 'MAX_STAGING_BYTES', 8), \
                self.assertRaises(subprocess.CalledProcessError) as caught:
            self.run_windows()
        self.assertEqual(caught.exception.returncode, 17)
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.report.exists())
        root, index = measure_fixture(self.root)
        with mock.patch.object(gate, 'packet_tables', return_value=([1], [2], [], [])):
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                gate.measure(root, index, self.encoder, self.work, 'low', 'sequence-120f', 2)
        self.assertEqual(caught.exception.returncode, 17)
        self.assertFalse((self.work / 'staged' / 'low' / 'sequence-120f').exists())
        self.assertFalse(self.report.exists())


class ComparisonCallers(unittest.TestCase):
    """Run the optional callers with synthetic inputs and real gate interfaces."""

    def exercise(self, caller, root, modes):
        import contextlib
        import io

        # The real gates may reverify the corpus after the child returns. For
        # this synthetic fixture only, make it unavailable during every launch.
        launch = subprocess.run
        hidden = root.with_name('offline')

        def offline(*args, **kwargs):
            root.rename(hidden)
            try:
                return launch(*args, **kwargs)
            finally:
                hidden.rename(root)

        text = io.StringIO()
        with mock.patch.object(sys, 'argv', [caller.__file__, '--corpus', str(root)]), \
                mock.patch.object(subprocess, 'run', side_effect=offline) as child, \
                mock.patch.object(gate.sample, 'parse_sample', return_value={}), \
                mock.patch.object(gate.sample, 'normalized_sample', side_effect=lambda data, *_: data), \
                contextlib.redirect_stdout(text):
            caller.main()
        self.assertEqual(child.call_count, len(modes))
        self.assertEqual(text.getvalue().splitlines(),
                         ['comparison-site control %s PASS' % mode for mode in modes])

    @staticmethod
    def inventory(root):
        data = ''.join('%s\t%d\t%s\n' % (path.relative_to(root).as_posix(), *pin(path))
                       for path in sorted(root.rglob('*')) if path.is_file()).encode('ascii')
        (root / 'TRANSFER_SHA256.tsv').write_bytes(data)
        return sha(data)

    def test_gap_caller_checks_pin_and_runs_all_controls(self):
        import test_p6_sdk_gap_integration as gap_caller

        with tempfile.TemporaryDirectory() as tmp:
            root, _ = measure_fixture(tmp, count=120, packet_size=96)
            with mock.patch.object(windows, 'GAP_PIN', self.inventory(root)), \
                    mock.patch.object(gate, 'packet_tables', return_value=([1], [2], [], [])):
                self.exercise(gap_caller, root, ['baseline', 'truncate', 'reorder', 'tamper'])
                with mock.patch.object(sys, 'argv', ['test', '--corpus', str(root),
                                                     '--index-sha256', '0' * 64]), \
                        self.assertRaisesRegex(ValueError, 'pin mismatch'):
                    gap_caller.main()

    def test_windows_caller_stages_inputs_and_runs_all_controls(self):
        import test_p6_windows_sdk_integration as windows_caller
        from test_p6_windows_sdk_gate import witness

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'windows'
            group = root / 'group-c-sdk-state'
            (group / 'low').mkdir(parents=True)
            manifest = witness()
            trace = []
            for i, frame in enumerate(manifest['sessions'][0]['frames']):
                source = b'input %d' % i
                packet = bytes([i]) * frame['sdk_byte_length']
                frame.update(input='input_%d.bgra' % i, input_sha256=sha(source),
                             input_byte_length=len(source), sdk_packet='low/frame_%d.cfhd' % i,
                             sdk_sha256=sha(packet), metadata_mask_ranges=[])
                (group / frame['input']).write_bytes(source)
                (group / frame['sdk_packet']).write_bytes(packet)
                trace.append('%d\t0\t%d\t%d\t%d\tframe_%d.cfhd\n' % (
                    frame['sdk_overbitrate_after_encode'], len(packet) * 8, i, len(packet), i))
            (group / 'low' / 'trace.tsv').write_text(''.join(trace))
            (group / 'manifest.json').write_text(json.dumps(manifest))
            modes = ['baseline', 'truncate', 'reorder', 'state', 'limiter', 'previous', 'tamper', 'missing']
            modes += [field + '_' + kind for field in ('fs_overbitrate', 'fs_rate_limiter',
                                                       'previous_sample_bytes')
                      for kind in ('bool', 'float', 'missing')]
            with mock.patch.dict(windows.PINS, {group.name: self.inventory(group)}), \
                    mock.patch.object(windows, 'packet_contract'), \
                    mock.patch.object(windows, 'packet_tables', return_value=([1], [2], [], [])):
                self.exercise(windows_caller, root, modes + ['overbitrate_true'])

    def test_empty_variable_reaches_the_next_child(self):
        # Create the empty value at process launch. On Windows the Python
        # mapping alone cannot tell us what the next process will inherit.
        probe = ("import os\n"
                 "raise SystemExit(os.environ.get('P6_UNRELATED_EMPTY') != '')")
        code = ("import subprocess, sys\n"
                "from test_p6_sdk_snapshot import ComparisonCallers\n"
                f"probe = [sys.executable, '-B', '-c', {probe!r}]\n"
                "subprocess.run(probe, check=True)\n"
                "ComparisonCallers().test_gap_caller_checks_pin_and_runs_all_controls()\n"
                "subprocess.run(probe, check=True)\n")
        env = dict(os.environ, P6_UNRELATED_EMPTY='')
        flags = ['-O'] if sys.flags.optimize else []
        subprocess.run([sys.executable, '-B', *flags, '-c', code],
                       cwd=Path(__file__).resolve().parent, env=env, check=True)

    def test_comparison_variables_are_child_only(self):
        import p6_comparison_fixture as fixture

        class Observed(Exception):
            pass

        def caller_values():
            return os.environ.get('P6_TEST_WORK'), os.environ.get('P6_TEST_MODE')

        previous = caller_values()

        def compare(runner, output):
            self.assertTrue(caller_values() == previous, 'caller environment changed')
            probe = ("import os, sys\n"
                     "actual = [os.environ.get(k) for k in ('P6_TEST_WORK', 'P6_TEST_MODE')]\n"
                     "raise SystemExit(actual != sys.argv[1:])")
            subprocess.run([sys.executable, '-B', '-c', probe, str(output.parent), output.name],
                           check=True)
            raise Observed

        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(Observed):
            fixture.controls(Path(tmp), compare, 1)
        self.assertTrue(caller_values() == previous, 'caller environment changed after exception')

    def test_control_cannot_pass_on_an_unrelated_mismatch(self):
        import p6_comparison_fixture as fixture

        row = dict(frame_index=0, sdk_bytes=120, writer_bytes=120, equal=False,
                   tables_equal=True, state_equal=True, first_diff=87)
        result = dict(status='FAIL', requested=1, matched=0, frames=[row])
        fixture.check_result(result, 1, 'tamper', state=True)
        for field, value in (('writer_bytes', 119), ('first_diff', 88), ('tables_equal', False),
                             ('state_equal', False), ('equal', True)):
            with self.subTest(field=field), mock.patch.dict(row, {field: value}), \
                    self.assertRaises(AssertionError):
                fixture.check_result(result, 1, 'tamper', state=True)
        with self.assertRaises(AssertionError):
            fixture.check_result(result, 1, 'missing', state=True)


class EmittedOutputs(unittest.TestCase):
    """Both comparison loops must enforce the budget before parsing output."""

    def check_output(self, module, extra_trace=b'', extra_packet=b''):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / 'encoded'
            packet = b'packet'
            sdk = root / 'sdk.cfhd'
            sdk.write_bytes(packet)
            frame = dict(frame_index=0, sdk_packet=sdk.name, sdk_byte_length=len(packet),
                         sdk_sha256=sha(packet), previous_sdk_sample_bytes=None,
                         packet_quant=[1], packet_scale=[2], packet_tags=[], metadata_mask_ranges=[])
            trace = json.dumps({'frames': [dict(frame_index=0, fs_overbitrate=0,
                                                previous_sample_bytes=0)]}).encode()

            def emit(*args, **kwargs):
                directory.mkdir()
                (directory / 'trace.json').write_bytes(trace + extra_trace)
                (directory / 'frame_0000.cfhd').write_bytes(packet + extra_packet)

            def compare():
                if module is gate:
                    emit()
                    return gate._compare_frames(directory, [frame], [sdk], 'low', 1)
                with mock.patch.object(windows, 'packet_contract'), \
                        mock.patch.object(windows.subprocess, 'run', side_effect=emit):
                    return windows.compare(root, {sdk.name: pin(sdk)}, dict(profile='low', frames=[frame]),
                                           root / 'encoder', directory, False, [])

            with mock.patch.object(module, 'MAX_METADATA_BYTES', len(trace), create=True), \
                    mock.patch.object(module, 'MAX_PACKET_BYTES', len(packet), create=True), \
                    mock.patch.object(module, 'packet_tables', return_value=([1], [2], [], [])) as tables, \
                    mock.patch.object(module.sample, 'parse_sample', return_value={}) as parse, \
                    mock.patch.object(module.sample, 'normalized_sample', side_effect=lambda data, *_: data), \
                    mock.patch.object(json, 'loads', wraps=json.loads) as loads:
                if extra_trace or extra_packet:
                    with self.assertRaises(ValueError):
                        compare()
                    if extra_trace:
                        loads.assert_not_called()
                    else:
                        loads.assert_called_once()
                    parse.assert_not_called()
                    tables.assert_not_called()
                else:
                    result = compare()
                    self.assertEqual((result['status'], result['matched']), ('PASS', 1))
                    loads.assert_called_once()
                    self.assertEqual(parse.call_count, 2)

    def test_trace_and_packet_exact_limits(self):
        for module in (gate, windows):
            with self.subTest(gate=module.__name__):
                self.assertEqual(module.MAX_METADATA_BYTES, 4 * 1024 * 1024)
                self.assertEqual(module.MAX_PACKET_BYTES, 128 * 1024 * 1024)
                self.check_output(module)

    def test_one_extra_trace_byte_before_json(self):
        for module in (gate, windows):
            with self.subTest(gate=module.__name__):
                self.check_output(module, extra_trace=b' ')

    def test_one_extra_packet_byte_before_parsing(self):
        for module in (gate, windows):
            with self.subTest(gate=module.__name__):
                self.check_output(module, extra_packet=b'x')

    def test_output_must_be_a_nonempty_regular_file_in_the_encoder_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / 'encoded'
            directory.mkdir()
            path = directory / 'frame_0000.cfhd'
            path.write_bytes(b'')
            for invalid in (path, directory):
                with self.assertRaises(ValueError):
                    windows.output_bytes(invalid)
            path.write_bytes(b'packet')
            self.assertEqual(windows.output_bytes(path), b'packet')
            # A caller may use a relative parent for --work. Preserve that
            # choice without resolving the encoder directory or its contents.
            base = root / 'work area'
            base.mkdir()
            indirect = base / '..' / directory.name / path.name
            self.assertEqual(gate.output_bytes(indirect), b'packet')
            if os.name != 'nt':
                alias = root / 'other'
                alias.symlink_to(directory, target_is_directory=True)
                linked = directory / 'linked.cfhd'
                linked.symlink_to(path)
                for invalid in (alias / path.name, linked):
                    with self.subTest(name=invalid.name), self.assertRaises(ValueError):
                        windows.output_bytes(invalid)


if __name__ == '__main__':
    unittest.main()
