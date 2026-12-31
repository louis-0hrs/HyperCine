# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Encoder artifact -> scanner binding (#303 S4); no decode and no pixel claim.

The encoder is started only inside the test as a subprocess, using the flat
default vector (128x128). The written file is then handed to the scanner,
which starts no subprocess itself. Measured baseline on this lane: 3444 bytes,
prefix ``00 01 00 09``. The byte count is bound through ``row['bytes']`` and
is intentionally not frozen as a literal assertion here.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCANNER = ROOT / 'tools' / 'vc5_artifact_scan.py'
spec = importlib.util.spec_from_file_location('vc5_artifact_scan', SCANNER)
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)

LEGACY_PREFIX = bytes.fromhex('00010009')
SCHEMA = 'hypercine.vc5-artifact-scan/1'


def context(claim):
    # Same shape as tests/test_vc5_artifact_scan.py:32-42. Deviation for S4:
    # the decoder is explicitly not run and its identities are None/False so
    # this test cannot be read as a decoder or pixel claim. The plan's
    # ``state=not_run``, ``materials_available=False`` and
    # ``inventory_complete=False`` are kept; the remaining decoder fields
    # follow that not-run state instead of the completed fixture.
    return {'claim': claim, 'acceptance_claim': 'encoder', 'parts': [1, 3],
            'build_parts': [1, 3], 'runtime_parts': [1, 3],
            'source': {'commit': 'a' * 40, 'tree': 'b' * 40, 'dirty': True,
                       'build_sha256': 'c' * 64, 'executable_sha256': 'd' * 64},
            'decoder': {'state': 'not_run', 'qualified': False,
                        'executable_sha256': None, 'version_id': None,
                        'configuration_sha256': None, 'warnings': 0,
                        'errors': 0, 'exit_code': None, 'pixel_format': 'unknown',
                        'output_sha256': None, 'materials_available': False,
                        'inventory_complete': False, 'pixels_equal': False}}


class EncoderArtifactScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if len(sys.argv) != 2 or not sys.argv[1]:
            raise AssertionError('missing encoder path argument')
        cls.encoder = sys.argv[1]

    def encode_flat(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / 'root'
        root.mkdir()
        output = root / 'encoder_flat.cfhd'
        result = subprocess.run([self.encoder, 'flat', str(output)],
                                capture_output=True, text=True, timeout=10)
        if not output.exists():
            return result, False, False, b''
        info = os.lstat(output)
        regular = stat.S_ISREG(info.st_mode)
        data = output.read_bytes() if regular else b''
        return result, True, regular, data

    def scan(self, data, claim):
        # The scan root contains only the encoder artifact; the context file
        # stays in its parent directory, outside the scanned tree.
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            (root / 'encoder_flat.cfhd').write_bytes(data)
            context_file = temp / 'context.json'
            context_file.write_text(json.dumps(context(claim)))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root),
                               '--context', str(context_file)])
            return code, json.loads(output.getvalue())

    def assert_no_pass(self, report):
        self.assertEqual(report['schema'], SCHEMA)
        self.assertEqual(report['counts']['artifacts'], 1)
        self.assertNotIn('PASS', report['counts']['verdict'])
        self.assertNotEqual(report['verdict'], 'PASS')
        for row in report['artifacts']:
            self.assertNotEqual(row['verdict'], 'PASS')

    def test_encoder_flat_output_is_legacy_not_vc5(self):
        result, exists, regular, data = self.encode_flat()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(exists)
        self.assertTrue(regular)
        self.assertGreater(len(data), 4)
        self.assertEqual(data[:4], LEGACY_PREFIX)
        self.assertNotEqual(data[:4], b'VC-5')
        digest = hashlib.sha256(data).hexdigest()

        code, report = self.scan(data, 'vc5')
        self.assertEqual(code, 1)
        self.assertEqual((report['verdict'], report['reason']),
                         ('FAIL', 'DIALECT_CLAIM_MISMATCH'))
        row = report['artifacts'][0]
        self.assertEqual(row['ordinal'], 1)
        self.assertEqual(row['bytes'], len(data))
        self.assertEqual(row['sha256'], digest)
        self.assertEqual(row['dialect'], 'legacy-cfhd')
        self.assertEqual(row['claim'], 'vc5')
        self.assertEqual(row['acceptance_claim'], 'encoder')
        self.assertEqual(row['syntax'], {'status': 'FAIL',
                                         'reason': 'DIALECT_CLAIM_MISMATCH'})
        self.assertEqual((row['verdict'], row['reason']),
                         ('FAIL', 'DIALECT_CLAIM_MISMATCH'))
        self.assertEqual(report['counts']['verdict'], {'FAIL': 1})
        self.assert_no_pass(report)

        code, report = self.scan(data, 'legacy-cfhd')
        self.assertEqual(code, 3)
        self.assertEqual((report['verdict'], report['reason']),
                         ('NOT_APPLICABLE', 'LEGACY_DIALECT_NO_VC5_CLAIM'))
        row = report['artifacts'][0]
        self.assertEqual(row['ordinal'], 1)
        self.assertEqual(row['bytes'], len(data))
        self.assertEqual(row['sha256'], digest)
        self.assertEqual(row['dialect'], 'legacy-cfhd')
        self.assertEqual(row['claim'], 'legacy-cfhd')
        self.assertEqual(row['acceptance_claim'], 'encoder')
        self.assertEqual(row['syntax'], {'status': 'NOT_APPLICABLE',
                                         'reason': 'LEGACY_FRAMING_ONLY'})
        self.assertEqual((row['verdict'], row['reason']),
                         ('NOT_APPLICABLE', 'LEGACY_DIALECT_NO_VC5_CLAIM'))
        self.assertEqual(report['counts']['verdict'], {'NOT_APPLICABLE': 1})
        self.assert_no_pass(report)

    def test_truncated_encoder_prefix_is_deterministic(self):
        result, exists, regular, data = self.encode_flat()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(exists)
        self.assertTrue(regular)
        prefix = data[:3]
        self.assertEqual(len(prefix), 3)
        self.assertNotEqual(prefix, LEGACY_PREFIX)
        digest = hashlib.sha256(prefix).hexdigest()
        # 3 bytes is the defined truncation control. Four or more legacy bytes
        # remain NOT_APPLICABLE and are not reported as a payload check.
        for claim in ('vc5', 'legacy-cfhd'):
            with self.subTest(claim=claim):
                code, report = self.scan(prefix, claim)
                self.assertEqual(code, 1)
                self.assertEqual((report['verdict'], report['reason']),
                                 ('FAIL', 'TRUNCATED_FRAMING'))
                row = report['artifacts'][0]
                self.assertEqual(row['ordinal'], 1)
                self.assertEqual(row['bytes'], 3)
                self.assertEqual(row['sha256'], digest)
                self.assertEqual(row['dialect'], 'unknown')
                self.assertEqual(row['claim'], claim)
                self.assertEqual(row['acceptance_claim'], 'encoder')
                self.assertEqual(row['syntax'], {'status': 'FAIL',
                                                 'reason': 'TRUNCATED_FRAMING'})
                self.assertEqual((row['verdict'], row['reason']),
                                 ('FAIL', 'TRUNCATED_FRAMING'))
                self.assertEqual(report['counts']['verdict'], {'FAIL': 1})
                self.assert_no_pass(report)

        first = self.scan(prefix, 'vc5')
        second = self.scan(prefix, 'vc5')
        self.assertEqual(first, second)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]])
