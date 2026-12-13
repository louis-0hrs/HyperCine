#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Exercise actual source replay and reject corrupt evidence/absent output."""
import contextlib
import copy
import hashlib
import inspect
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

import validate_rgb444_rg48
from validate_rgb444_rg48 import (ARTIFACT_LIMIT, checked_artifact, read_extent,
                                  replay)

PROBE = None


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='hypercine-rg48-test-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        source = struct.pack('<3H', 0, 15, 65535) + bytes([0xee])*10
        source += struct.pack('<3H', 16, 31, 32768) + bytes([0xee])*10
        self.case = {'case_id': 'SYNTHETIC_SOURCE_ONLY', 'width': 1, 'height': 2,
                     'source_pitch': 16, 'artifacts': {}, 'canonical_p12_le_planes': []}
        for name, raw in [('source.bin', source), ('sdk.cfhd', b'synthetic packet'),
                          ('sdk.normalized.cfhd', b'synthetic normalized'),
                          ('decoded.bin', b'synthetic decoded')]:
            (self.root/name).write_bytes(raw)
            self.case['artifacts'][name] = {'path': name, 'byte_length': len(raw),
                                            'sha256': hashlib.sha256(raw).hexdigest()}
        for channel, values in [('red', (0, 1)), ('green', (0, 1)), ('blue', (4095, 2048))]:
            self.case['canonical_p12_le_planes'].append({
                'channel': channel, 'byte_length': 4,
                'sha256': hashlib.sha256(struct.pack('<2H', *values)).hexdigest()})
        self.pins = {'manifests': [], 'cases': [self.case]}

    def run_replay(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return replay(self.root, PROBE, self.pins)

    def test_actual_probe_known_source_and_padding(self):
        result = self.run_replay()
        self.assertEqual(result['samples_compared'], 6)
        self.assertEqual(result['artifacts_verified'], 4)
        self.assertEqual(result['status'], 'SOURCE_IMPORT_PASS')

    def test_every_corrupt_artifact_rejected_before_probe(self):
        for name in self.case['artifacts']:
            path = self.root/name
            original = path.read_bytes()
            for corrupted in (original[:-1], bytes([original[0] ^ 1]) + original[1:]):
                with self.subTest(name=name, length=len(corrupted)):
                    path.write_bytes(corrupted)
                    with mock.patch('validate_rgb444_rg48.subprocess.run') as run:
                        with self.assertRaises(ValueError):
                            self.run_replay()
                        run.assert_not_called()
            path.write_bytes(original)

    def test_success_without_new_output_rejected(self):
        # Both repeat invocations have to create a fresh file.
        self.run_replay()
        with mock.patch('validate_rgb444_rg48.subprocess.run'):
            with self.assertRaises(FileNotFoundError):
                self.run_replay()

    def test_wrong_output_extent_or_hash_rejected(self):
        for raw in (b'', bytes(12)):
            def fake_run(command, **kwargs):
                Path(command[-1]).write_bytes(raw)
            with self.subTest(length=len(raw)), mock.patch(
                    'validate_rgb444_rg48.subprocess.run', side_effect=fake_run):
                with self.assertRaises(ValueError):
                    self.run_replay()

    def test_artifact_shorter_or_longer_than_its_record_is_refused(self):
        # The pinned record is external evidence: the extent actually present
        # must match it in both directions, not be reported after the read.
        path = self.root/'source.bin'
        original = path.read_bytes()
        for raw in (original[:-1], original + b'\xee'):
            with self.subTest(length=len(raw)):
                path.write_bytes(raw)
                with mock.patch('validate_rgb444_rg48.subprocess.run') as run:
                    with self.assertRaises(ValueError):
                        self.run_replay()
                    run.assert_not_called()
            path.write_bytes(original)

    def test_regrown_artifact_is_refused_on_the_next_call(self):
        # A verified read is not cached: a later replacement is re-admitted.
        checked_artifact(self.root, self.case['artifacts']['source.bin'])
        path = self.root/'source.bin'
        path.write_bytes(path.read_bytes() + b'\xee')
        with self.assertRaises(ValueError):
            checked_artifact(self.root, self.case['artifacts']['source.bin'])

    def test_record_outside_admitted_extent_is_refused_before_open(self):
        # The missing name proves admission precedes the filesystem access.
        for length in (0, -1, True, ARTIFACT_LIMIT + 1):
            record = dict(self.case['artifacts']['source.bin'],
                          path='missing.bin', byte_length=length)
            with self.subTest(length=length), self.assertRaises(ValueError):
                checked_artifact(self.root, record)

    def test_admitted_extent_boundary_is_inclusive(self):
        # Exactly the admitted extent is still evidence, so a record that
        # declares ARTIFACT_LIMIT has to be read in full; one byte more is
        # refused before any open. The sparse file keeps the fixture small.
        path = self.root/'limit.bin'
        with path.open('wb') as stream:
            stream.truncate(ARTIFACT_LIMIT)
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1 << 20), b''):
                digest.update(block)
        record = {'path': 'limit.bin', 'byte_length': ARTIFACT_LIMIT,
                  'sha256': digest.hexdigest()}
        granted, data = checked_artifact(self.root, record)
        self.assertEqual(granted, path)
        self.assertEqual(len(data), ARTIFACT_LIMIT)
        self.assertEqual(hashlib.sha256(data).hexdigest(), record['sha256'])
        with mock.patch.object(Path, 'open') as opened:
            with self.assertRaises(ValueError):
                checked_artifact(self.root, dict(record,
                                                 byte_length=ARTIFACT_LIMIT + 1))
            opened.assert_not_called()

    def test_digest_binds_the_returned_extent(self):
        record = self.case['artifacts']['source.bin']
        path, data = checked_artifact(self.root, record)
        self.assertEqual(path, self.root/'source.bin')
        self.assertEqual(data, (self.root/'source.bin').read_bytes())
        self.assertEqual(len(data), record['byte_length'])
        self.assertEqual(hashlib.sha256(data).hexdigest(), record['sha256'])
        self.assertEqual(checked_artifact(self.root, record)[1], data)

    def test_read_extent_accumulates_short_reads(self):
        class OneByteReads(io.BytesIO):
            def read(self, size=-1):
                return super().read(1 if size is None or size < 0 else min(1, size))
        self.assertEqual(read_extent(OneByteReads(b'abcdef'), 6, 'fixture'), b'abcdef')

    def test_reader_never_loads_a_file_without_a_bound(self):
        # The bounded extents are the only reads, so a later edit that
        # re-introduces read_bytes() cannot keep this suite green.
        source = inspect.getsource(validate_rgb444_rg48)
        self.assertNotIn('read_bytes()', source)
        self.assertIn("data = read_extent(source, declared, record['path'])", source)
        self.assertIn("raw = read_extent(stream, w*h*6, 'imported plane')", source)

    def test_read_extent_refuses_truncation_and_trailing_bytes(self):
        self.assertEqual(read_extent(io.BytesIO(b'abcd'), 4, 'fixture'), b'abcd')
        for raw in (b'', b'abc', b'abcde'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                read_extent(io.BytesIO(raw), 4, 'fixture')

    def test_relative_artifact_domain(self):
        for path in ('../outside', '/outside', 'C:/outside', 'folder\\outside'):
            record = dict(self.case['artifacts']['source.bin'], path=path)
            with self.subTest(path=path), self.assertRaises(ValueError):
                checked_artifact(self.root, record)

    def test_invalid_geometry_and_empty_replay(self):
        for key, value in [('width', True), ('height', 0), ('source_pitch', 15),
                           ('width', 4097), ('source_pitch', 16*1024*1024)]:
            pins = copy.deepcopy(self.pins)
            pins['cases'][0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                replay(self.root, PROBE, pins)
        with self.assertRaises(ValueError):
            replay(self.root, PROBE, {'manifests': [], 'cases': []})


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--probe':
        raise SystemExit('expected --probe executable')
    PROBE = Path(sys.argv[2]).resolve()
    unittest.main(argv=[sys.argv[0]])
