# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Synthetic positive and negative controls for the corpus claim binding.

Every fixture lives in a temporary directory; no private corpus is required or
touched. The same checks run under normal Python and -O.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
SPEC = importlib.util.spec_from_file_location(
    'verify_reference_corpus_claims', TOOLS / 'verify_reference_corpus_claims.py')
claims = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(claims)

ARCHIVE_PATH = 'build-corpus/reference-corpus-tier-a-20261014.zip'
ARCHIVE_SHA = 'fdc9cd0e881db417e23423c8cd3f9f1e27161f2c946e40edfa2bcb8b56d58dcf'
ARCHIVE_BYTES = 86987753
SEQUENCE_BYTES = 784605872
MANIFEST_REL = 'tests/reference_corpus/manifest.json'
SEQUENCE_REL = 'tests/reference_corpus/phase3a_1080p_120_manifest.json'
SCHEMA_REL = 'tests/reference_corpus/manifest.schema.json'
GENERATOR_REL = 'tests/reference_frame_generator.h'


def digest(data):
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def write_json(path, value):
    data = json.dumps(value, indent=2, sort_keys=True).encode('utf-8') + b'\n'
    path.write_bytes(data)
    return data


def band(index, equal):
    if equal:
        return {'sdk_coeff_fnv64': 'coeff%d' % index,
                'cuda_coeff_fnv64': 'coeff%d' % index,
                'sdk_payload_sha256': 'payload%d' % index,
                'cuda_payload_sha256': 'payload%d' % index}
    return {'sdk_coeff_fnv64': 'coeff%d' % index,
            'cuda_coeff_fnv64': 'other%d' % index,
            'sdk_payload_sha256': 'payload%d' % index,
            'cuda_payload_sha256': 'diff%d' % index}


def frame(index, width, height, equal_bands, normalized_equal, first_difference):
    return {
        'frame_index': index,
        'frame_order': index,
        'pattern': 'FlatBlack',
        'width': width,
        'height': height,
        'pitch': width * 4,
        'normalized_equal': normalized_equal,
        'first_unmasked_difference': first_difference,
        'quant': [1] * 36,
        'scale': [1] * 36,
        'bands': [band(i, i < equal_bands) for i in range(30)],
    }


def artifacts(count, total=None):
    rows = []
    base, extra = (divmod(total, count) if total is not None else (1, 0))
    for index in range(count):
        rows.append({
            'path': 'frames/frame_%04d/artifact_%04d.bin' % (index // 4, index),
            'sha256': '%064x' % (index + 1),
            'byte_length': base + (1 if index < extra else 0),
        })
    return rows


def tier_a_manifest():
    frames = []
    for index in range(40):
        equal = 30 if index < 34 else (20 if index == 34 else 0)
        frames.append(frame(index, 128, 128, equal, False, 15))
    for index in range(16):
        frames.append(frame(index, 1920, 1080, 30, True, None))
    return {
        'schema_version': 1,
        'runs': [
            {'width': 128, 'height': 128, 'requested_frames': 40,
             'matched_frames': 0, 'exported_frames': 40, 'status': 'mismatch',
             'error': 'synthetic mismatch'},
            {'width': 1920, 'height': 1080, 'requested_frames': 16,
             'matched_frames': 16, 'exported_frames': 16, 'status': 'complete',
             'error': ''},
        ],
        'frames': frames,
        'artifacts': artifacts(280),
        'artifact_bundle': {
            'archive_path': ARCHIVE_PATH,
            'archive_sha256': ARCHIVE_SHA,
            'byte_length': ARCHIVE_BYTES,
        },
    }


def sequence_manifest():
    return {
        'schema_version': 1,
        'runs': [
            {'width': 1920, 'height': 1080, 'requested_frames': 120,
             'matched_frames': 120, 'exported_frames': 120,
             'status': 'complete', 'error': ''},
        ],
        'frames': [frame(i, 1920, 1080, 30, True, None) for i in range(120)],
        'artifacts': artifacts(480, total=SEQUENCE_BYTES),
    }


def readme_text():
    return '\n'.join((
        '# Synthetic reference corpus',
        '',
        'Tier C was run at 1920x1080 for 120 frames: all 120 normalized samples '
        'and 3,600/3,600 subband coefficient/payload pairs matched. Its 480 '
        'raw/normalized CFHD files (784,605,872 bytes) and per-frame SHA-256 '
        'input index are in the ignored local `build-corpus/sequence-1080` '
        'folder; `tests/reference_corpus/phase3a_1080p_120_manifest.json` '
        'records the full run.',
        '',
        '## Claim binding (issue #10 scheibe 1, 2026-12-23)',
        '',
        '## Captured local bundle (2026-10-14)',
        '',
        'The real Tier A run is indexed by `tests/reference_corpus/manifest.json`. '
        'Its 280 raw/normalized/input files are in the local ignored archive '
        '`%s` (%s bytes; SHA-256 `%s`).'
        % (ARCHIVE_PATH, format(ARCHIVE_BYTES, ','), ARCHIVE_SHA),
        '',
        '## Verification performed',
        '',
        '- Tier A export: 40/40 frames wrote real files at 128x128 but normalized '
        'SDK/CUDA samples mismatch from byte 15 (1,040/1,200 bands match); that '
        'run is explicitly `mismatch`. At 1920x1080, all 16 frames and 480/480 '
        'bands match after metadata normalization.',
        '- Tier C 120-frame run: 120/120 samples and 3,600/3,600 bands match. '
        'The exporter verified 280 Tier A files from the restored ZIP and 480 '
        'Tier C files from the local sequence folder against SHA-256 and byte '
        'length.',
        '',
    ))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.corpus = self.root / 'tests/reference_corpus'
        self.corpus.mkdir(parents=True)
        generator = self.root / GENERATOR_REL
        generator.write_bytes(b'// synthetic generator\n')
        manifest = write_json(self.corpus / 'manifest.json', tier_a_manifest())
        sequence = write_json(self.corpus / 'phase3a_1080p_120_manifest.json',
                              sequence_manifest())
        schema = write_json(self.corpus / 'manifest.schema.json',
                            {'properties': {'schema_version': {'const': 1}}})
        (self.corpus / 'README.md').write_bytes(readme_text().encode('utf-8'))
        self.provenance = {
            'files': [
                {'path': MANIFEST_REL, 'sha256': digest(manifest)},
                {'path': SCHEMA_REL, 'sha256': digest(schema)},
                {'path': SEQUENCE_REL, 'sha256': digest(sequence)},
            ],
            'portable_generator': {
                'path': GENERATOR_REL,
                'sha256': digest(generator.read_bytes()),
                'adaptations': ['synthetic'],
            },
        }
        write_json(self.corpus / 'import_provenance.json', self.provenance)

    def write_provenance(self):
        write_json(self.corpus / 'import_provenance.json', self.provenance)

    def replace_readme(self, old, new):
        path = self.corpus / 'README.md'
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_bytes(text.replace(old, new).encode('utf-8'))

    def file_row(self, report, rel):
        return next(row for row in report['files'] if row['path'] == rel)

    def test_valid_fixture_reports_reproduced_and_pending(self):
        report = claims.verify_claims(self.root)
        self.assertEqual(self.file_row(report, MANIFEST_REL)['status'], 'REPRODUCED')
        self.assertEqual(self.file_row(report, SEQUENCE_REL)['status'], 'REPRODUCED')
        self.assertEqual(self.file_row(report, GENERATOR_REL)['status'], 'REPRODUCED')
        self.assertEqual(self.file_row(report, SCHEMA_REL)['status'], 'REPRODUCED')
        statuses = {row['claim']: row['status'] for row in report['claims']}
        self.assertEqual(statuses['tier-a-archive-bytes'], 'PENDING')
        self.assertEqual(statuses['raw-artifact-byte-verification'], 'PENDING')
        self.assertEqual(statuses['tier-a-export-counts'], 'REPRODUCED')
        self.assertEqual(statuses['tier-c-sequence-counts'], 'REPRODUCED')
        self.assertEqual(report['archive']['status'], 'PENDING')

    def test_flipped_manifest_copy_breaks_provenance_pin(self):
        path = self.corpus / 'manifest.json'
        data = path.read_bytes()
        changed = data.replace(b'"schema_version": 1', b'"schema_version": 2', 1)
        self.assertNotEqual(data, changed)
        path.write_bytes(changed)
        with self.assertRaisesRegex(claims.ClaimError,
                                    'imported manifest provenance mismatch'):
            claims.verify_claims(self.root)

    def test_extra_unindexed_corpus_file_rejected(self):
        (self.corpus / 'extra.txt').write_bytes(b'unindexed\n')
        with self.assertRaisesRegex(claims.ClaimError,
                                    'unexpected unindexed corpus file: extra.txt'):
            claims.verify_claims(self.root)

    def test_missing_corpus_file_rejected(self):
        (self.corpus / 'README.md').unlink()
        with self.assertRaisesRegex(claims.ClaimError,
                                    'missing corpus metadata file: README.md'):
            claims.verify_claims(self.root)

    def test_historical_schema_pin_is_reported_not_rejected(self):
        self.provenance['files'][1]['sha256'] = '0' * 64
        self.write_provenance()
        report = claims.verify_claims(self.root)
        row = self.file_row(report, SCHEMA_REL)
        self.assertEqual(row['status'], 'REPRODUCED_HISTORICAL_PIN')
        self.assertEqual(row['pin'], '0' * 64)
        self.assertNotEqual(row['sha256'], row['pin'])

    def test_readme_archive_size_must_match_manifest(self):
        self.replace_readme('86,987,753 bytes', '86,987,754 bytes')
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier A archive byte length claim mismatch'):
            claims.verify_claims(self.root)

    def test_readme_archive_sha_must_match_manifest(self):
        self.replace_readme(ARCHIVE_SHA, '1' * 64)
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier A archive SHA-256 claim mismatch'):
            claims.verify_claims(self.root)

    def test_readme_band_counts_must_match_manifest(self):
        self.replace_readme('1,040/1,200 bands match', '1,041/1,200 bands match')
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier A 128x128 band claim mismatch'):
            claims.verify_claims(self.root)

    def test_readme_sequence_byte_total_must_match_manifest(self):
        self.replace_readme('(784,605,872 bytes)', '(784,605,873 bytes)')
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier C sequence claim mismatch'):
            claims.verify_claims(self.root)

    def test_portable_generator_pin_mismatch_rejected(self):
        self.provenance['portable_generator']['sha256'] = '0' * 64
        self.write_provenance()
        with self.assertRaisesRegex(claims.ClaimError,
                                    'portable generator provenance mismatch'):
            claims.verify_claims(self.root)

    def test_schema_version_claim_is_checked(self):
        write_json(self.corpus / 'manifest.schema.json',
                   {'properties': {'schema_version': {'const': 2}}})
        with self.assertRaisesRegex(claims.ClaimError,
                                    'does not declare schema version 1'):
            claims.verify_claims(self.root)

    def test_supplied_archive_is_verified(self):
        archive = self.root / 'demo.zip'
        archive.write_bytes(b'abc')
        manifest = tier_a_manifest()
        manifest['artifact_bundle'] = {
            'archive_path': 'demo.zip',
            'archive_sha256': digest(b'abc'),
            'byte_length': 3,
        }
        self.provenance['files'][0]['sha256'] = digest(
            write_json(self.corpus / 'manifest.json', manifest))
        self.write_provenance()
        text = readme_text().replace(ARCHIVE_PATH, 'demo.zip')
        text = text.replace(format(ARCHIVE_BYTES, ','), '3').replace(ARCHIVE_SHA, digest(b'abc'))
        (self.corpus / 'README.md').write_bytes(text.encode('utf-8'))
        report = claims.verify_claims(self.root, archive)
        self.assertEqual(report['archive']['status'], 'REPRODUCED')
        self.assertEqual(report['archive']['actual_byte_length'], 3)

    def test_supplied_archive_mismatch_is_rejected(self):
        archive = self.root / 'demo.zip'
        archive.write_bytes(b'abc')
        manifest = tier_a_manifest()
        manifest['artifact_bundle'] = {
            'archive_path': 'demo.zip',
            'archive_sha256': digest(b'abc'),
            'byte_length': 3,
        }
        self.provenance['files'][0]['sha256'] = digest(
            write_json(self.corpus / 'manifest.json', manifest))
        self.write_provenance()
        text = readme_text().replace(ARCHIVE_PATH, 'demo.zip')
        text = text.replace(format(ARCHIVE_BYTES, ','), '3').replace(ARCHIVE_SHA, digest(b'abc'))
        (self.corpus / 'README.md').write_bytes(text.encode('utf-8'))
        archive.write_bytes(b'abd')
        with self.assertRaisesRegex(claims.ClaimError, 'archive SHA-256 mismatch'):
            claims.verify_claims(self.root, archive)

    def test_supplied_missing_archive_is_rejected(self):
        with self.assertRaisesRegex(claims.ClaimError, 'supplied archive not found'):
            claims.verify_claims(self.root, self.root / 'missing.zip')

    def test_cli_json_and_failure_exit_codes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = claims.main(['--root', str(self.root), '--json'])
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report['archive']['status'], 'PENDING')
        (self.corpus / 'extra.txt').write_bytes(b'x')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = claims.main(['--root', str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn('unexpected unindexed corpus file', err.getvalue())


if __name__ == '__main__':
    unittest.main()
