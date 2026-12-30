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
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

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

    def rewrite_manifest(self, manifest):
        data = write_json(self.corpus / 'manifest.json', manifest)
        self.provenance['files'][0]['sha256'] = digest(data)
        self.write_provenance()

    def rewrite_sequence(self, manifest):
        data = write_json(self.corpus / 'phase3a_1080p_120_manifest.json',
                          manifest)
        for row in self.provenance['files']:
            if row['path'] == SEQUENCE_REL:
                row['sha256'] = digest(data)
        self.write_provenance()

    def rewrite_readme(self, text):
        (self.corpus / 'README.md').write_bytes(text.encode('utf-8'))

    def configure_external_archive(self, payload, route='build-corpus/external.zip'):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        archive = Path(outside.name) / 'external.zip'
        archive.write_bytes(payload)
        manifest = tier_a_manifest()
        manifest['artifact_bundle'] = {
            'archive_path': route,
            'archive_sha256': digest(payload),
            'byte_length': len(payload),
        }
        self.rewrite_manifest(manifest)
        text = (readme_text().replace(ARCHIVE_PATH, route)
                .replace(format(ARCHIVE_BYTES, ','), str(len(payload)))
                .replace(ARCHIVE_SHA, digest(payload)))
        self.rewrite_readme(text)
        return archive, outside

    def make_symlink(self, link, target, target_is_directory=False):
        try:
            link.symlink_to(target, target_is_directory=target_is_directory)
        except (OSError, NotImplementedError):
            self.skipTest('host has no symlink privilege')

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

    def _archive_refusal(self, archive, call, message):
        if call == 'direct':
            with self.assertRaises(claims.ClaimError) as ctx:
                claims.verify_claims(self.root, archive)
            self.assertTrue(ctx.exception.__suppress_context__)
            diagnostic = str(ctx.exception)
        else:
            args = ['--root', str(self.root)]
            if archive is not None:
                args.extend(['--archive', str(archive)])
            if call == 'json':
                args.append('--json')
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                result = claims.main(args)
            self.assertEqual(result, 1)
            self.assertEqual(out.getvalue(), '')
            self.assertTrue(err.getvalue().startswith('FAIL: '))
            diagnostic = err.getvalue()[6:].rstrip('\n')
        self.assertTrue(diagnostic.startswith(message), diagnostic)
        for marker in ('Traceback', 'probe-sentinel', str(self.root)):
            self.assertNotIn(marker, diagnostic)
        if archive is not None:
            self.assertNotIn(str(archive), diagnostic)

    def test_explicit_archive_disappears_after_probe(self):
        payload = b'temporary external archive'
        archive, _ = self.configure_external_archive(payload)
        original = Path.is_file

        def detach(path):
            present = original(path)
            if path == archive and present:
                path.rename(path.with_suffix('.offline'))
            return present

        for call in ('direct', 'text', 'json'):
            with self.subTest(call=call):
                try:
                    with mock.patch.object(Path, 'is_file', detach):
                        self._archive_refusal(archive, call, 'archive cannot be read (')
                finally:
                    archive.with_suffix('.offline').rename(archive)
        self.assertEqual(claims.verify_claims(self.root, archive)['archive']['status'],
                         'REPRODUCED')

    def test_archive_type_probe_errors_are_sanitized(self):
        original = Path.is_file
        for archive in (None, self.root / 'explicit.zip'):
            candidate = self.root / ARCHIVE_PATH if archive is None else archive

            def unavailable(path):
                if path == candidate:
                    raise OSError(5, 'probe-sentinel', str(candidate))
                return original(path)

            with mock.patch.object(Path, 'is_file', unavailable):
                for call in ('direct', 'text', 'json'):
                    with self.subTest(explicit=archive is not None, call=call):
                        self._archive_refusal(archive, call, 'archive cannot be inspected')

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

    def _report_strings(self, node):
        if isinstance(node, dict):
            for value in node.values():
                yield from self._report_strings(value)
        elif isinstance(node, list):
            for value in node:
                yield from self._report_strings(value)
        elif isinstance(node, str):
            yield node

    def test_json_report_does_not_emit_host_root(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = claims.main(['--root', str(self.root), '--json'])
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report['root'], '.')
        host = str(self.root)
        for value in self._report_strings(report):
            self.assertNotIn(host, value)

    def test_missing_supplied_archive_error_is_sanitized(self):
        missing = self.root / 'private-sentinel-dir' / 'missing.zip'
        with self.assertRaises(claims.ClaimError) as ctx:
            claims.verify_claims(self.root, missing)
        message = str(ctx.exception)
        self.assertIn('supplied archive not found', message)
        self.assertNotIn('private-sentinel-dir', message)
        self.assertNotIn(str(self.root), message)

    def test_supplied_archive_outside_root_stays_intentional_and_sanitized(self):
        payload = b'explicit external archive bytes'
        archive, outside = self.configure_external_archive(payload)
        report = claims.verify_claims(self.root, archive)
        self.assertEqual(report['archive']['status'], 'REPRODUCED')
        self.assertEqual(report['archive']['path'], 'build-corpus/external.zip')
        self.assertEqual(report['archive']['actual_byte_length'], len(payload))
        self.assertEqual(report['archive']['actual_sha256'], digest(payload))
        for value in self._report_strings(report):
            self.assertNotIn(outside.name, value)

    def test_archive_hash_is_streamed_not_read_whole(self):
        payload = b'abcdefghij' * 5
        archive, _ = self.configure_external_archive(payload)
        original_read_bytes = Path.read_bytes

        def guarded(path):
            if path == archive:
                raise AssertionError('archive was read with Path.read_bytes')
            return original_read_bytes(path)

        with mock.patch.object(claims, 'ARCHIVE_CHUNK_SIZE', 7), \
                mock.patch.object(Path, 'read_bytes', guarded):
            report = claims.verify_claims(self.root, archive)
        self.assertEqual(report['archive']['status'], 'REPRODUCED')
        self.assertEqual(report['archive']['actual_byte_length'], len(payload))
        self.assertEqual(report['archive']['actual_sha256'], digest(payload))

    def test_generator_route_must_be_confined_relative(self):
        routes = (
            '/private-sentinel-dir/gen.h', 'C:/private-sentinel-dir/gen.h',
            '../gen.h', './tests/reference_frame_generator.h',
            'tests/../reference_frame_generator.h',
            'tests\\reference_frame_generator.h',
            'tests//reference_frame_generator.h', '',
        )
        for route in routes:
            with self.subTest(route=route):
                self.provenance['portable_generator']['path'] = route
                self.write_provenance()
                with self.assertRaises(claims.ClaimError) as ctx:
                    claims.verify_claims(self.root)
                self.assertNotIn('private-sentinel-dir', str(ctx.exception))

    def test_archive_route_must_be_confined_relative(self):
        routes = (
            '/private-sentinel-dir/tier-a.zip', 'C:/private-sentinel-dir/tier-a.zip',
            '../tier-a.zip', 'build-corpus/../tier-a.zip',
            'build-corpus\\tier-a.zip', 'build-corpus//tier-a.zip',
        )
        for route in routes:
            with self.subTest(route=route):
                manifest = tier_a_manifest()
                manifest['artifact_bundle']['archive_path'] = route
                self.rewrite_manifest(manifest)
                self.rewrite_readme(readme_text().replace(ARCHIVE_PATH, route))
                with self.assertRaises(claims.ClaimError) as ctx:
                    claims.verify_claims(self.root)
                self.assertNotIn('private-sentinel-dir', str(ctx.exception))

    def test_provenance_pin_route_must_be_confined(self):
        base = [dict(row) for row in self.provenance['files']]
        for route in ('/private-sentinel-dir/pin.json',
                      'C:/private-sentinel-dir/pin.json',
                      '../pin.json', 'tests/../pin.json'):
            with self.subTest(route=route):
                self.provenance['files'] = [dict(row) for row in base] + [
                    {'path': route, 'sha256': '0' * 64}]
                self.write_provenance()
                with self.assertRaises(claims.ClaimError) as ctx:
                    claims.verify_claims(self.root)
                self.assertNotIn('private-sentinel-dir', str(ctx.exception))

    def test_generator_symlink_escape_rejected(self):
        outside = self.root / 'outside-generator.h'
        outside.write_bytes(b'// outside generator sentinel\n')
        link = self.root / 'generator-link.h'
        self.make_symlink(link, outside)
        self.provenance['portable_generator'] = {
            'path': 'generator-link.h',
            'sha256': digest(outside.read_bytes()),
            'adaptations': ['synthetic'],
        }
        self.write_provenance()
        with self.assertRaisesRegex(claims.ClaimError, 'symbolic link'):
            claims.verify_claims(self.root)

    def test_archive_symlink_escape_rejected(self):
        payload = b'outside archive bytes'
        outside = self.root / 'outside-archive.zip'
        outside.write_bytes(payload)
        self.make_symlink(self.root / 'bundle.zip', outside)
        manifest = tier_a_manifest()
        manifest['artifact_bundle'] = {
            'archive_path': 'bundle.zip',
            'archive_sha256': digest(payload),
            'byte_length': len(payload),
        }
        self.rewrite_manifest(manifest)
        text = (readme_text().replace(ARCHIVE_PATH, 'bundle.zip')
                .replace(format(ARCHIVE_BYTES, ','), str(len(payload)))
                .replace(ARCHIVE_SHA, digest(payload)))
        self.rewrite_readme(text)
        with self.assertRaisesRegex(claims.ClaimError, 'symbolic link'):
            claims.verify_claims(self.root)

    def test_provenance_pin_symlink_route_rejected(self):
        outside = self.root / 'outside-pin.json'
        outside.write_bytes(b'{}\n')
        self.make_symlink(self.root / 'tests' / 'linked-pin.json', outside)
        self.provenance['files'].append(
            {'path': 'tests/linked-pin.json', 'sha256': '0' * 64})
        self.write_provenance()
        with self.assertRaisesRegex(claims.ClaimError, 'symbolic link'):
            claims.verify_claims(self.root)

    def test_symlinked_corpus_metadata_rejected(self):
        outside = self.root / 'outside-readme.md'
        outside.write_bytes((self.corpus / 'README.md').read_bytes())
        readme = self.corpus / 'README.md'
        readme.unlink()
        self.make_symlink(readme, outside)
        with self.assertRaisesRegex(claims.ClaimError, 'symbolic link'):
            claims.verify_claims(self.root)

    def test_bool_schema_const_is_not_an_integer_version(self):
        write_json(self.corpus / 'manifest.schema.json',
                   {'properties': {'schema_version': {'const': True}}})
        with self.assertRaisesRegex(claims.ClaimError,
                                    'does not declare schema version 1'):
            claims.verify_claims(self.root)

    def test_bool_manifest_schema_version_rejected(self):
        manifest = tier_a_manifest()
        manifest['schema_version'] = True
        self.rewrite_manifest(manifest)
        with self.assertRaisesRegex(claims.ClaimError,
                                    'manifest schema_version is not 1'):
            claims.verify_claims(self.root)

    def test_bool_artifact_byte_length_rejected(self):
        manifest = tier_a_manifest()
        manifest['artifacts'][0]['byte_length'] = True
        self.rewrite_manifest(manifest)
        with self.assertRaisesRegex(
                claims.ClaimError,
                'manifest artifact byte_length must be a non-negative integer'):
            claims.verify_claims(self.root)

    def test_boolean_is_not_an_integer_run_count(self):
        self.assertTrue(claims.strict_int_matches(1, 1))
        self.assertFalse(claims.strict_int_matches(True, 1))
        manifest = tier_a_manifest()
        manifest['runs'][0]['requested_frames'] = True
        manifest['runs'][0]['exported_frames'] = True
        self.rewrite_manifest(manifest)
        self.rewrite_readme(
            readme_text().replace('Tier A export: 40/40 frames',
                                  'Tier A export: 1/1 frames'))
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier A 128x128 frame claim mismatch'):
            claims.verify_claims(self.root)

    def test_band_equal_requires_both_present_equal_hash_pairs(self):
        full = {'sdk_coeff_fnv64': 'coeff', 'cuda_coeff_fnv64': 'coeff',
                'sdk_payload_sha256': 'payload',
                'cuda_payload_sha256': 'payload'}
        self.assertTrue(claims.band_equal(full))
        self.assertFalse(claims.band_equal({}))
        for key in sorted(full):
            missing = dict(full)
            del missing[key]
            self.assertFalse(claims.band_equal(missing), key)
            empty = dict(full)
            empty[key] = ''
            self.assertFalse(claims.band_equal(empty), key)
        for keys in (('sdk_coeff_fnv64', 'cuda_coeff_fnv64'),
                     ('sdk_payload_sha256', 'cuda_payload_sha256')):
            both_absent = dict(full)
            del both_absent[keys[0]]
            del both_absent[keys[1]]
            self.assertFalse(claims.band_equal(both_absent), keys)

    def test_absent_band_hashes_reduce_reproduced_matches(self):
        manifest = tier_a_manifest()
        for frame in manifest['frames']:
            if (frame['width'], frame['height']) == (1920, 1080):
                for row in frame['bands']:
                    for key in ('sdk_coeff_fnv64', 'cuda_coeff_fnv64',
                                'sdk_payload_sha256', 'cuda_payload_sha256'):
                        row.pop(key, None)
        self.rewrite_manifest(manifest)
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier A 1920x1080 band claim mismatch'):
            claims.verify_claims(self.root)

    def test_malformed_provenance_variants_are_rejected(self):
        generator = self.provenance['portable_generator']
        files = self.provenance['files']
        valid_generator_sha = generator['sha256']
        cases = (
            (['not-an-object'], 'must be a JSON object'),
            ({'files': {}, 'portable_generator': generator},
             'files must be an array'),
            ({'files': ['row'], 'portable_generator': generator},
             'invalid import_provenance file row'),
            ({'files': [{'path': MANIFEST_REL}], 'portable_generator': generator},
             'invalid import_provenance file row'),
            ({'files': [{'path': MANIFEST_REL, 'sha256': True}],
              'portable_generator': generator}, 'invalid import_provenance sha256'),
            ({'files': files + [dict(files[0])], 'portable_generator': generator},
             'duplicate import_provenance file row'),
            ({'files': files, 'portable_generator': []},
             'missing portable_generator provenance'),
            ({'files': files, 'portable_generator': {'path': GENERATOR_REL}},
             'missing portable_generator provenance'),
            ({'files': files, 'portable_generator': {'path': GENERATOR_REL,
                                                     'sha256': 123}},
             'invalid portable_generator sha256'),
            ({'files': files, 'portable_generator': {'path': 123,
                                                     'sha256': valid_generator_sha}},
             'must be a non-empty relative route'),
            ({'files': files, 'portable_generator': {
                'path': GENERATOR_REL, 'sha256': valid_generator_sha,
                'adaptations': 'not-a-list'}},
             'invalid portable_generator adaptations'),
        )
        for value, pattern in cases:
            with self.subTest(pattern=pattern):
                write_json(self.corpus / 'import_provenance.json', value)
                with self.assertRaisesRegex(claims.ClaimError, pattern):
                    claims.verify_claims(self.root)

    def test_sequence_runs_malformed_shapes_raise_claim_error(self):
        shapes = (
            {'status': 'complete'},
            ['not-a-dict'],
            1,
            'complete',
            [1],
            [None],
            None,
        )
        for runs in shapes:
            with self.subTest(runs=runs):
                manifest = sequence_manifest()
                manifest['runs'] = runs
                self.rewrite_sequence(manifest)
                with self.assertRaisesRegex(
                        claims.ClaimError,
                        'manifest runs must be an array of objects'):
                    claims.verify_claims(self.root)
        manifest = sequence_manifest()
        del manifest['runs']
        self.rewrite_sequence(manifest)
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier C sequence run claim mismatch'):
            claims.verify_claims(self.root)

    def test_tier_a_runs_malformed_shapes_raise_claim_error(self):
        for runs in ({'status': 'complete'}, 1, ['not-a-dict'], None):
            with self.subTest(runs=runs):
                manifest = tier_a_manifest()
                manifest['runs'] = runs
                self.rewrite_manifest(manifest)
                with self.assertRaisesRegex(
                        claims.ClaimError,
                        'manifest runs must be an array of objects'):
                    claims.verify_claims(self.root)
        manifest = tier_a_manifest()
        del manifest['runs']
        self.rewrite_manifest(manifest)
        with self.assertRaisesRegex(claims.ClaimError,
                                    'Tier A runs count mismatch'):
            claims.verify_claims(self.root)

    def test_colon_route_rejected_without_a_drive(self):
        self.assertEqual(
            claims.safe_route('build-corpus/tier-a.zip', 'archive_path'),
            ['build-corpus', 'tier-a.zip'])
        with self.assertRaisesRegex(
                claims.ClaimError,
                'without a drive, colon or backslash'):
            claims.safe_route('build-corpus/tier:a.zip', 'archive_path')

    def test_non_bool_normalized_equal_rejected(self):
        for value in (1, 0, 'true', None):
            with self.subTest(value=value):
                manifest = tier_a_manifest()
                manifest['frames'][0]['normalized_equal'] = value
                self.rewrite_manifest(manifest)
                with self.assertRaisesRegex(
                        claims.ClaimError,
                        'manifest frame normalized_equal must be a boolean'):
                    claims.verify_claims(self.root)

    def test_overlong_digest_rejected(self):
        self.assertTrue(claims.is_digest('a' * 64))
        for value in ('a' * 65, 'a' * 63, 'A' * 64, 'g' * 64, '', None, 123):
            with self.subTest(value=value):
                self.assertFalse(claims.is_digest(value))
        self.provenance['portable_generator']['sha256'] = 'a' * 65
        self.write_provenance()
        with self.assertRaisesRegex(claims.ClaimError,
                                    'invalid portable_generator sha256'):
            claims.verify_claims(self.root)
        self.provenance['portable_generator']['sha256'] = digest(
            (self.root / GENERATOR_REL).read_bytes())
        self.provenance['files'][0]['sha256'] = 'b' * 65
        self.write_provenance()
        with self.assertRaisesRegex(claims.ClaimError,
                                    'invalid import_provenance sha256'):
            claims.verify_claims(self.root)

    def test_oserror_diagnostics_are_sanitized(self):
        original_read_bytes = Path.read_bytes
        manifest_path = self.corpus / 'manifest.json'

        def guarded_manifest(path):
            if path == manifest_path:
                raise OSError(13, 'Permission denied',
                              '/private-sentinel-dir/manifest.json')
            return original_read_bytes(path)

        with mock.patch.object(Path, 'read_bytes', guarded_manifest):
            with self.assertRaises(claims.ClaimError) as ctx:
                claims.verify_claims(self.root)
        message = str(ctx.exception)
        self.assertIn('metadata file cannot be read: manifest.json', message)
        self.assertIn('Permission denied', message)
        self.assertNotIn('private-sentinel-dir', message)
        self.assertNotIn(str(self.root), message)
        self.assertIsNone(ctx.exception.__cause__)

        provenance_path = self.corpus / 'import_provenance.json'

        def guarded_provenance(path):
            if path == provenance_path:
                raise OSError(13, 'Permission denied',
                              '/private-sentinel-dir/import_provenance.json')
            return original_read_bytes(path)

        with mock.patch.object(Path, 'read_bytes', guarded_provenance):
            with self.assertRaises(claims.ClaimError) as ctx:
                claims.verify_claims(self.root)
        message = str(ctx.exception)
        self.assertIn('invalid JSON metadata: import_provenance.json', message)
        self.assertIn('Permission denied', message)
        self.assertNotIn('private-sentinel-dir', message)
        self.assertIsNone(ctx.exception.__cause__)

        with mock.patch.object(
                Path, 'iterdir',
                side_effect=OSError(13, 'Permission denied',
                                    '/private-sentinel-dir/corpus')):
            with self.assertRaises(claims.ClaimError) as ctx:
                claims.verify_claims(self.root)
        message = str(ctx.exception)
        self.assertIn('corpus directory cannot be read (Permission denied)',
                      message)
        self.assertNotIn('private-sentinel-dir', message)
        self.assertNotIn(str(self.root), message)
        self.assertIsNone(ctx.exception.__cause__)

        archive, _ = self.configure_external_archive(b'external bytes')

        def broken_stream(path, chunk_size=None):
            raise OSError(5, 'Input/output error',
                          '/private-sentinel-dir/archive.zip')

        with mock.patch.object(claims, 'stream_sha256', broken_stream):
            with self.assertRaises(claims.ClaimError) as ctx:
                claims.verify_claims(self.root, archive)
        message = str(ctx.exception)
        self.assertIn('archive cannot be read (Input/output error)', message)
        self.assertNotIn('private-sentinel-dir', message)
        self.assertIsNone(ctx.exception.__cause__)

    def test_readme_read_error_is_sanitized(self):
        readme_path = self.corpus / 'README.md'
        original_read_text = Path.read_text

        def guarded_readme(path, *args, **kwargs):
            if path == readme_path:
                raise OSError(13, 'Permission denied',
                              '/private-sentinel-dir/README.md')
            return original_read_text(path, *args, **kwargs)

        with mock.patch.object(Path, 'read_text', guarded_readme):
            with self.assertRaises(claims.ClaimError) as ctx:
                claims.verify_claims(self.root)
        message = str(ctx.exception)
        self.assertIn('invalid corpus README (Permission denied)', message)
        self.assertNotIn('private-sentinel-dir', message)
        self.assertNotIn(str(self.root), message)
        self.assertIsNone(ctx.exception.__cause__)

        readme_path.write_bytes(b'\xff\xfe invalid utf-8\n')
        with self.assertRaises(claims.ClaimError) as ctx:
            claims.verify_claims(self.root)
        message = str(ctx.exception)
        self.assertIn('invalid corpus README (UnicodeDecodeError)', message)
        self.assertNotIn(str(self.root), message)
        self.assertIsNone(ctx.exception.__cause__)

    def test_confined_path_probe_errors_are_sanitized(self):
        message = 'corpus directory cannot be inspected'
        for method in ('is_symlink', 'exists'):
            probe = getattr(Path, method)
            hits = []

            def denied(path, *args, **kwargs):
                if path == self.corpus:
                    hits.append(method)
                    raise PermissionError(13, 'diagnostic-sentinel',
                                          '/private-sentinel-dir/corpus')
                return probe(path, *args, **kwargs)

            with mock.patch.object(Path, method, denied):
                with self.subTest(method=method, call='direct'):
                    with self.assertRaises(claims.ClaimError) as ctx:
                        claims.confined_path(self.root, claims.CORPUS_REL, 'corpus directory')
                    self.assertEqual(str(ctx.exception), message)
                    self.assertIsNone(ctx.exception.__cause__)
                    self.assertTrue(ctx.exception.__suppress_context__)
                for flags in ([], ['--json']):
                    with self.subTest(method=method, flags=flags):
                        out, err = io.StringIO(), io.StringIO()
                        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                            result = claims.main(['--root', str(self.root)] + flags)
                        self.assertEqual(result, 1)
                        self.assertEqual(out.getvalue(), '')
                        self.assertEqual(err.getvalue(), 'FAIL: ' + message + '\n')
                        for value in ('Traceback', 'diagnostic-sentinel',
                                      'private-sentinel-dir', str(self.root)):
                            self.assertNotIn(value, err.getvalue())
            self.assertEqual(hits, [method] * 3)

    def test_link_check_reads_junction_flag(self):
        class FakeLink:
            def __init__(self, symlink=False, junction=False):
                self._symlink = symlink
                self._junction = junction

            def is_symlink(self):
                return self._symlink

            def is_junction(self):
                return self._junction

        self.assertFalse(claims.is_link(FakeLink()))
        self.assertTrue(claims.is_link(FakeLink(symlink=True)))
        self.assertTrue(claims.is_link(FakeLink(junction=True)))

    @unittest.skipUnless(os.name == 'nt', 'Windows junction required')
    def test_directory_junction_escape_rejected(self):
        target = self.root / 'real-generator-dir'
        target.mkdir()
        (target / 'gen.h').write_bytes(b'// junction generator\n')
        junction = self.root / 'linked-generator-dir'
        result = subprocess.run(
            ['cmd', '/c', 'mklink', '/J', str(junction), str(target)],
            capture_output=True)
        if result.returncode != 0:
            self.skipTest('mklink /J unavailable')
        self.provenance['portable_generator'] = {
            'path': 'linked-generator-dir/gen.h',
            'sha256': digest((target / 'gen.h').read_bytes()),
            'adaptations': ['synthetic'],
        }
        self.write_provenance()
        with self.assertRaisesRegex(claims.ClaimError, 'symbolic link'):
            claims.verify_claims(self.root)

    def test_corpus_metadata_directory_rejected(self):
        readme = self.corpus / 'README.md'
        readme.unlink()
        readme.mkdir()
        with self.assertRaisesRegex(
                claims.ClaimError,
                'corpus metadata is not a regular file: README.md'):
            claims.verify_claims(self.root)


if __name__ == '__main__':
    unittest.main()
