# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Synthetic positive and negative controls for the portable corpus verifier.

No private corpus root is required or touched; every fixture lives in a temporary
directory. The same cases run under normal Python and -O.
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
SPEC = importlib.util.spec_from_file_location('portable_verifier',
                                             TOOLS / 'verify_reference_corpus.py')
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)

INPUT = 'frames/sequence/frame_0000/input.bgra'
SDK = 'frames/sequence/frame_0000/sdk.cfhd'
INPUT_BYTES = b'abc'
SDK_BYTES = b'defg'


def entry(name, data):
    return {'path': name, 'sha256': v.verified.sha(data), 'byte_length': len(data)}


def manifest_for(items, schema_version=1):
    return {'schema_version': schema_version,
            'artifacts': [entry(name, data) for name, data in items]}


def sums_for(items, marker='  '):
    return ''.join('%s%s%s\n' % (v.verified.sha(data), marker, name)
                   for name, data in items).encode('utf-8')


class PortableVerify(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bad_temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.bad_temp.cleanup)
        self.root = Path(self.temp.name) / 'corpus'
        self.manifest_dir = Path(self.bad_temp.name) / 'manifests'
        self.manifest_dir.mkdir(parents=True)
        for name, data in ((INPUT, INPUT_BYTES), (SDK, SDK_BYTES)):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.items = ((INPUT, INPUT_BYTES), (SDK, SDK_BYTES))
        self.manifest = manifest_for(self.items)
        self.manifest_bytes = (json.dumps(self.manifest, sort_keys=True) + chr(10)).encode('utf-8')
        (self.root / 'manifest.json').write_bytes(self.manifest_bytes)
        (self.manifest_dir / 'manifest.json').write_bytes(self.manifest_bytes)
        self.pin = {'path': 'tests/reference_corpus/manifest.json',
                    'sha256': v.verified.sha(self.manifest_bytes)}
        self.write_pins([self.pin])

    def write_pins(self, pins):
        data = json.dumps({'files': pins}).encode('utf-8')
        (self.manifest_dir / v.PROVENANCE_NAME).write_bytes(data)

    def assert_cli_refused(self, *args, report=None):
        if report is None:
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            report = Path(folder.name) / 'refused.json'
        self.assertFalse(report.exists())
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--manifest', 'manifest.json', '--output', str(report), *args)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertTrue(err.startswith('FAIL portable corpus verification'))
        self.assertNotIn(str(self.root), err)
        self.assertNotIn(str(self.manifest_dir), err)
        self.assertFalse(report.exists())

    def write_manifest(self, value, raw=None):
        data = raw if raw is not None else (json.dumps(value) + chr(10)).encode('utf-8')
        (self.root / 'manifest.json').write_bytes(data)
        (self.manifest_dir / 'manifest.json').write_bytes(data)
        return data

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = v.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_selection_and_hashing_retain_the_same_root(self):
        reads = []
        hashed = []
        snapshot = v.verified._read_snapshot
        hash_file = v.verified._hash_artifact

        def observe(directory, name, *args, **kwargs):
            if name == v.ROOT_MANIFEST and directory.path == self.root.resolve():
                reads.append(directory)
            return snapshot(directory, name, *args, **kwargs)

        def observe_hash(directory, *args, **kwargs):
            hashed.append(directory)
            return hash_file(directory, *args, **kwargs)

        with mock.patch.object(v.verified, '_read_snapshot', observe), \
                mock.patch.object(v.verified, '_hash_artifact', observe_hash):
            report = v.run(self.manifest_dir, self.root, names=['manifest.json'])
        self.assertEqual(report['bytes_verified'], 7)
        self.assertEqual(len(reads), 2)
        self.assertEqual(len(hashed), 2)
        for directory in reads + hashed:
            self.assertIs(directory, reads[0])

    def test_root_changes_after_selection_never_publish(self):
        select = v.match_root_manifest
        original = self.root / v.ROOT_MANIFEST
        for data in (b'{}', self.manifest_bytes + b' '):
            with self.subTest(length=len(data)):
                original.write_bytes(self.manifest_bytes)

                def changed(*args):
                    name = select(*args)
                    original.write_bytes(data)
                    return name

                with mock.patch.object(v, 'match_root_manifest', side_effect=changed) as choose:
                    self.assert_cli_refused('--root', str(self.root))
                choose.assert_called_once_with(mock.ANY, mock.ANY)
                self.assertEqual(original.read_bytes(), data)

    def test_direct_manifest_check_compares_the_supplied_record(self):
        path = self.root / v.ROOT_MANIFEST
        # The same two artifact rows do not make a different profile equivalent.
        for data in (b'{}', json.dumps(dict(self.manifest, profile='other')).encode()):
            with self.subTest(data=data), self.assertRaises(ValueError):
                path.write_bytes(data)
                v.verify_artifacts(self.root, self.manifest, root_manifest=True)
        path.unlink()
        self.assertEqual(v.verify_artifacts(self.root, self.manifest)['files_verified'], 2)

    def test_read_only_inputs_cannot_receive_reports(self):
        for directory in (self.manifest_dir, (self.root / INPUT).parent, self.root):
            with self.subTest(name=directory.name):
                before = set(directory.iterdir())
                self.assert_cli_refused('--root', str(self.root), report=directory / 'results.json')
                self.assertEqual(set(directory.iterdir()), before)

    def test_provenance_is_required_in_both_modes(self):
        (self.manifest_dir / v.PROVENANCE_NAME).unlink()
        for args in ((), ('--root', str(self.root))):
            with self.subTest(args=bool(args)):
                self.assert_cli_refused(*args)

    def test_pin_must_be_unique_and_repository_relative(self):
        good = self.pin
        wrong = dict(good, path='other/manifest.json')
        conflict = dict(good, sha256='f' * 64)
        for pins in ([wrong], [good, wrong], [wrong, good], [good, good],
                     [conflict, good], [good, conflict]):
            with self.subTest(pins=pins):
                self.write_pins(pins)
                self.assert_cli_refused()

    def test_no_ambiguous_provenance_members_or_selection(self):
        with self.assertRaises(ValueError):
            v.committed_manifests(self.manifest_dir, ['manifest.json', 'manifest.json'])
        data = (b'{"files":[],"files":[' + json.dumps(self.pin).encode() + b']}')
        (self.manifest_dir / v.PROVENANCE_NAME).write_bytes(data)
        self.assert_cli_refused()

    def test_schema_version_is_an_integer(self):
        for version in (True, 1.0):
            with self.subTest(version=version), self.assertRaises(ValueError):
                v.manifest_rows(manifest_for(self.items, schema_version=version))

    def test_repeated_manifest_members_are_refused_even_when_pinned(self):
        raw = b'{"schema_version":2,' + self.manifest_bytes[1:]
        self.write_manifest(None, raw)
        self.write_pins([dict(self.pin, sha256=v.verified.sha(raw))])
        self.assert_cli_refused()

    def test_pre_702_sequence_bytes_do_not_match_current_metadata(self):
        # Reconstruct the public legacy spelling only in a temporary directory.
        name = 'phase3a_1080p_120_manifest.json'
        loaded = v.committed_manifests(TOOLS.parent / 'tests' / 'reference_corpus', [name])
        current = loaded[name]['bytes']
        old = current.replace(b'"quality":"filmscan3","quality_sdk_enum":6',
                              b'"quality":"FilmScan3"')
        self.assertNotEqual(current, old)
        self.assertEqual(v.verified.sha(old),
                         'ebe40fcf14bf35847d4be2990051d0675cb8f7dd38e91d83a584c60fdbf0b865')
        transport = old[:-1] + b'\r\n'
        self.assertEqual(v.verified.sha(transport),
                         'a784807bd47a99a729e91be49ff504561ec40e453124a9b485bfbd56a8768566')
        path = self.root / v.ROOT_MANIFEST
        for raw in (transport, old, current + b' '):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                path.write_bytes(raw)
                v.match_root_manifest(self.root, loaded)
        path.write_bytes(current)
        self.assertEqual(v.match_root_manifest(self.root, loaded), name)

    def test_explicit_bytes_are_compared_on_direct_calls(self):
        def read(snapshot, use_root=True):
            return v.verify_artifacts(self.root, self.manifest, root_manifest=use_root,
                                      expected_bytes=snapshot)

        self.assertEqual(read(self.manifest_bytes)['files_verified'], 2)
        with self.assertRaises(ValueError):
            read(self.manifest_bytes + b' ')
        (self.root / v.ROOT_MANIFEST).unlink()
        with self.assertRaises(ValueError):
            read(self.manifest_bytes, use_root=False)

    def test_current_metadata_without_a_root_has_no_verified_bytes(self):
        report = v.run(TOOLS.parent / 'tests' / 'reference_corpus')
        self.assertEqual(report['bytes_status'], 'PENDING')
        self.assertEqual((report['bytes_verified'], report['files_verified']), (0, 0))
        self.assertEqual([row['name'] for row in report['manifests']], list(v.MANIFEST_NAMES))
        self.assertEqual([row['artifacts'] for row in report['manifests']], [280, 480])

    def test_valid_root_verifies_exact_bytes_and_hashes(self):
        result = v.verify_artifacts(self.root, self.manifest, root_manifest=True)
        self.assertEqual(result['files_verified'], 2)
        self.assertEqual(result['bytes_verified'], len(INPUT_BYTES) + len(SDK_BYTES))
        self.assertEqual(result['sha256sums'], 'NOT_PRESENT')

    def test_flipped_byte_fails(self):
        (self.root / SDK).write_bytes(b'defh')
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_wrong_length_fails(self):
        (self.root / SDK).write_bytes(SDK_BYTES + b'x')
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_missing_file_fails(self):
        (self.root / SDK).unlink()
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_unindexed_file_fails(self):
        (self.root / 'extra.bin').write_bytes(b'x')
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_unindexed_directory_is_not_traversed(self):
        (self.root / 'extra').mkdir()
        original = v.verified.Directory.child

        def guarded(directory, name, create=False):
            if name == 'extra':
                raise AssertionError('unindexed traversal')
            return original(directory, name, create)

        with mock.patch.object(v.verified.Directory, 'child', guarded):
            with self.assertRaises(ValueError):
                v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_root_manifest_is_required_and_indexed(self):
        (self.root / 'manifest.json').unlink()
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=True)
        (self.root / 'manifest.json').write_bytes(self.manifest_bytes)
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=False)
        self.assertEqual(v.verify_artifacts(self.root, self.manifest, root_manifest=True)
                         ['files_verified'], 2)

    def test_symlink_artifact_fails(self):
        target = self.root / SDK
        copy = self.root / 'copy.cfhd'
        copy.write_bytes(SDK_BYTES)
        target.unlink()
        try:
            target.symlink_to(copy)
        except (OSError, NotImplementedError):
            self.skipTest('symlink creation unavailable')
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_symlink_sha256sums_fails(self):
        outside = Path(self.bad_temp.name) / 'outside-sums'
        outside.write_bytes(sums_for(self.items))
        target = self.root / v.SUMS_NAME
        try:
            target.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest('symlink creation unavailable')
        with self.assertRaises(ValueError):
            v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_sha256sums_limit_exact_and_plus_one(self):
        data = sums_for(self.items)
        (self.root / v.SUMS_NAME).write_bytes(data)
        with mock.patch.object(v.verified, 'MAX_INDEX_BYTES', len(data)):
            self.assertEqual(v.verify_artifacts(self.root, self.manifest, root_manifest=True)
                             ['sha256sums'], 'VERIFIED')
        with mock.patch.object(v.verified, 'MAX_INDEX_BYTES', len(data) - 1):
            with self.assertRaises(ValueError):
                v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_traversal_names_fail(self):
        for name in ('../outside', '/outside', 'a//b', 'a/./b', 'a' + chr(92) + 'b',
                     'C:outside', 'CON', 'NUL.txt', 'file.', 'file ', 'file?name',
                     'file<name', 'file>name', 'file"name', 'file|name', 'file*name',
                     'a' * 256, 'file' + chr(1), 'file' + chr(233)):
            bad = manifest_for(((name, b'x'),))
            with self.subTest(name=name), self.assertRaises(ValueError):
                v.manifest_rows(bad)

    def test_duplicate_and_reserved_paths_fail(self):
        for items in (((INPUT, b'x'), (INPUT, b'x')),
                      (('manifest.json', b'x'),), (('SHA256SUMS', b'x'),),
                      (('TRANSFER_SHA256.tsv', b'x'),)):
            with self.subTest(items=items), self.assertRaises(ValueError):
                v.manifest_rows(manifest_for(items))

    def test_conflicting_file_and_directory_paths_fail(self):
        for items in ((('frames', b'x'), ('frames/a', b'x')),
                      ((('frames/a', b'x'), ('frames', b'x')))):
            with self.subTest(items=items), self.assertRaises(ValueError):
                v.manifest_rows(manifest_for(items))

    def test_malformed_manifest_shape_fails(self):
        bad_values = [
            None, [], {}, {'schema_version': 2, 'artifacts': self.manifest['artifacts']},
            {'schema_version': 1, 'artifacts': []},
            {'schema_version': 1, 'artifacts': [{'path': INPUT, 'sha256': 'A' * 64,
                                                'byte_length': len(INPUT_BYTES)}]},
            {'schema_version': 1, 'artifacts': [{'path': INPUT, 'sha256': '0' * 63,
                                                'byte_length': len(INPUT_BYTES)}]},
            {'schema_version': 1, 'artifacts': [{'path': INPUT, 'sha256': '0' * 64,
                                                'byte_length': -1}]},
            {'schema_version': 1, 'artifacts': [{'path': INPUT, 'sha256': '0' * 64,
                                                'byte_length': True}]},
            {'schema_version': 1, 'artifacts': ['not an object']},
        ]
        for value in bad_values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                v.manifest_rows(value)

    def test_manifest_limit_exact_and_plus_one(self):
        raw = self.manifest_bytes
        with mock.patch.object(v.verified, 'MAX_METADATA_BYTES', len(raw)):
            loaded = v.committed_manifests(self.manifest_dir, ['manifest.json'])
            self.assertEqual(len(loaded), 1)
        with mock.patch.object(v.verified, 'MAX_METADATA_BYTES', len(raw) - 1):
            with self.assertRaises(ValueError):
                v.committed_manifests(self.manifest_dir, ['manifest.json'])

    def test_artifact_byte_budget_exact_and_plus_one(self):
        with mock.patch.object(v.verified, 'MAX_ARTIFACT_BYTES', len(SDK_BYTES)):
            self.assertEqual(v.verify_artifacts(self.root, self.manifest, root_manifest=True)
                             ['files_verified'], 2)
        with mock.patch.object(v.verified, 'MAX_ARTIFACT_BYTES', len(SDK_BYTES) - 1):
            with self.assertRaises(ValueError):
                v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_sha256sums_matches_exactly(self):
        for marker in ('  ', ' *'):
            (self.root / v.SUMS_NAME).write_bytes(sums_for(self.items, marker))
            result = v.verify_artifacts(self.root, self.manifest, root_manifest=True)
            self.assertEqual(result['sha256sums'], 'VERIFIED')

    def test_sha256sums_mutations_fail(self):
        valid = sums_for(self.items).decode('utf-8')
        bad_values = [
            valid.replace(v.verified.sha(SDK_BYTES), '0' * 64),
            valid.replace(SDK + '\n', ''),
            valid + '%s  frames/sequence/frame_0000/extra.cfhd\n' % ('1' * 64),
            valid + ('%s  %s\n' % (v.verified.sha(SDK_BYTES), SDK)),
            valid.replace(SDK, '../' + SDK),
            valid.replace('\n', '\r\n')[:-2] + 'bad row\n',
            valid.encode('utf-8') + b'\xff\n',
            b'',
        ]
        for data in bad_values:
            (self.root / v.SUMS_NAME).write_bytes(
                data if isinstance(data, bytes) else data.encode('utf-8'))
            with self.subTest(data=data[:60]), self.assertRaises(ValueError):
                v.verify_artifacts(self.root, self.manifest, root_manifest=True)

    def test_import_provenance_pins_are_enforced(self):
        provenance = {'files': [{'path': 'tests/reference_corpus/manifest.json',
                                 'sha256': v.verified.sha(self.manifest_bytes)}]}
        (self.manifest_dir / v.PROVENANCE_NAME).write_text(json.dumps(provenance))
        self.assertEqual(len(v.committed_manifests(self.manifest_dir, ['manifest.json'])), 1)
        (self.manifest_dir / 'manifest.json').write_bytes(self.manifest_bytes + b' ')
        with self.assertRaises(ValueError):
            v.committed_manifests(self.manifest_dir, ['manifest.json'])
        (self.manifest_dir / v.PROVENANCE_NAME).write_text(json.dumps({'files': []}))
        with self.assertRaises(ValueError):
            v.committed_manifests(self.manifest_dir, ['manifest.json'])

    def test_root_manifest_must_match_the_committed_bytes(self):
        loaded = v.committed_manifests(self.manifest_dir, ['manifest.json'])
        self.assertEqual(v.match_root_manifest(self.root, loaded), 'manifest.json')
        (self.root / 'manifest.json').write_bytes(self.manifest_bytes + b' ')
        with self.assertRaises(ValueError):
            v.match_root_manifest(self.root, loaded)

    def test_cli_bytes_pass_and_report(self):
        report = Path(self.bad_temp.name) / 'report.json'
        code, out, err = self.cli('--root', str(self.root), '--manifest-dir',
                                  str(self.manifest_dir), '--manifest', 'manifest.json',
                                  '--output', str(report))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS portable corpus verification', out)
        self.assertIn('2/2 files', out)
        data = json.loads(report.read_text())
        self.assertEqual(data['mode'], 'bytes')
        self.assertEqual(data['bytes_status'], 'VERIFIED')
        self.assertEqual(data['bytes_verified'], len(INPUT_BYTES) + len(SDK_BYTES))

    def test_cli_manifest_only_is_explicitly_pending(self):
        report = Path(self.bad_temp.name) / 'pending.json'
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--manifest', 'manifest.json', '--output', str(report))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS manifest consistency', out)
        self.assertIn('bytes PENDING', out)
        data = json.loads(report.read_text())
        self.assertEqual(data['mode'], 'manifest-only')
        self.assertEqual(data['bytes_status'], 'PENDING')
        self.assertEqual(data['bytes_verified'], 0)
        self.assertEqual(data['files_verified'], 0)

    def test_cli_manifest_only_sha256sums_consistency(self):
        sidecar = Path(self.bad_temp.name) / 'SHA256SUMS'
        sidecar.write_bytes(sums_for(self.items))
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--manifest', 'manifest.json', '--sha256sums', str(sidecar))
        self.assertEqual(code, 0, err)
        self.assertIn('SHA256SUMS VERIFIED', out)
        self.assertIn('bytes PENDING', out)
        sidecar.write_bytes(sums_for(((SDK, b'xxxx'),)))
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--manifest', 'manifest.json', '--sha256sums', str(sidecar))
        self.assertEqual(code, 1)
        self.assertNotIn('PASS', out)

    def test_cli_failure_is_generic_and_writes_no_report(self):
        (self.root / SDK).write_bytes(b'defh')
        report = Path(self.bad_temp.name) / 'never.json'
        code, out, err = self.cli('--root', str(self.root), '--manifest-dir',
                                  str(self.manifest_dir), '--manifest', 'manifest.json',
                                  '--output', str(report))
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertTrue(err.startswith('FAIL portable corpus verification'))
        self.assertNotIn(str(self.root), out + err)
        self.assertNotIn(str(self.manifest_dir), out + err)
        self.assertFalse(report.exists())

    def test_cli_refuses_to_overwrite_an_existing_report(self):
        report = Path(self.bad_temp.name) / 'exists.json'
        report.write_text('keep')
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--manifest', 'manifest.json', '--output', str(report))
        self.assertEqual(code, 1)
        self.assertEqual(report.read_text(), 'keep')


if __name__ == '__main__':
    unittest.main()
