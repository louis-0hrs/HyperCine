# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Synthetic and live controls for the reference bundle/boundary verifier.

No private corpus root is required or touched; every fixture lives in a
temporary directory. The same cases run under normal Python and -O.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
SPEC = importlib.util.spec_from_file_location('bundle_verifier',
                                             TOOLS / 'verify_reference_bundle.py')
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)

INPUT = 'frames/sequence/frame_0000/input.bgra'
SDK = 'frames/sequence/frame_0000/sdk.cfhd'
INPUT_BYTES = b'abc'
SDK_BYTES = b'defg'
ITEMS = ((INPUT, INPUT_BYTES), (SDK, SDK_BYTES))
SHA_A = 'a' * 64
SHA_B = 'b' * 64


def entry(name, data, size=None):
    return {'path': name, 'sha256': v.verified.sha(data),
            'byte_length': len(data) if size is None else size}


def manifest_for(items, schema_version=1):
    return {'schema_version': schema_version,
            'artifacts': [entry(name, data) for name, data in items]}


def with_bundle(manifest, path='build-corpus/reference.zip', digest=SHA_A, size=123):
    value = dict(manifest)
    value['artifact_bundle'] = {'archive_path': path, 'archive_sha256': digest,
                                'byte_length': size}
    return value


def sums_for(items, marker='  '):
    return ''.join('%s%s%s\n' % (v.verified.sha(data), marker, name)
                   for name, data in items).encode('utf-8')


def write_zip(path, entries, compression=zipfile.ZIP_DEFLATED):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with zipfile.ZipFile(path, 'w', compression=compression) as archive:
            for name, data in entries:
                archive.writestr(name, data)


def git(repo, *arguments):
    result = subprocess.run(['git', '-C', str(repo), *arguments],
                            check=False, capture_output=True)
    if result.returncode != 0:
        raise AssertionError('git failed: ' + ' '.join(arguments))
    return result.stdout


def make_dir_link(link, target):
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        if os.name == 'nt':
            result = subprocess.run(
                ['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                check=False, capture_output=True)
            return result.returncode == 0
        return False


class BundleCases(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bad_temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.bad_temp.cleanup)
        self.root = Path(self.temp.name) / 'root'
        self.manifest_dir = Path(self.bad_temp.name) / 'manifests'
        self.manifest_dir.mkdir(parents=True)
        for name, data in ITEMS:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.manifest = manifest_for(ITEMS)
        self.write_manifest('manifest.json', self.manifest)
        self.write_manifest('phase3a_1080p_120_manifest.json',
                            manifest_for(((INPUT, INPUT_BYTES),)))

    def write_manifest(self, name, value):
        data = (json.dumps(value, sort_keys=True) + chr(10)).encode('utf-8')
        (self.manifest_dir / name).write_bytes(data)
        return data

    def cli(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = v.main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def built(self, manifest, prefix='bundle'):
        archive = Path(self.bad_temp.name) / (prefix + '.zip')
        built = v.build_bundle(self.root, manifest, archive)
        declared = with_bundle(manifest, path='bundles/' + archive.name,
                               digest=built['archive_sha256'],
                               size=built['byte_length'])
        self.write_manifest('manifest.json', declared)
        return archive, declared, built

    def test_metadata_only_reports_pending_and_bundle_status(self):
        report = v.run(self.manifest_dir)
        self.assertEqual(report['mode'], 'metadata-only')
        self.assertEqual(report['bytes_status'], 'PENDING')
        self.assertEqual(report['manifests_total_artifacts'], 3)
        self.assertEqual(report['manifests_total_bytes'],
                         len(INPUT_BYTES) + len(SDK_BYTES) + len(INPUT_BYTES))
        rows = {item['name']: item for item in report['manifests']}
        self.assertEqual(rows['manifest.json']['artifact_bundle'], 'NOT_DECLARED')
        self.assertEqual(rows['phase3a_1080p_120_manifest.json']['artifact_bundle'],
                         'NOT_DECLARED')

    def test_valid_bundle_metadata_parses(self):
        info = v.bundle_info(with_bundle(self.manifest))
        self.assertEqual(info['status'], 'DECLARED')
        self.assertEqual(info['archive_path'], 'build-corpus/reference.zip')
        self.assertEqual(info['archive_sha256'], SHA_A)
        self.assertEqual(info['byte_length'], 123)
        self.assertEqual(v.bundle_info(self.manifest), {'status': 'NOT_DECLARED'})

    def test_bundle_metadata_rejects_bad_shapes(self):
        cases = (
            {'archive_path': 'x', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': '/abs/x.zip', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': 'C:/x.zip', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': 'a' + chr(92) + 'x.zip', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': '../x.zip', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': 'user@host/x.zip', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': 'build-corpus/x.zst', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': 'SHA256SUMS', 'archive_sha256': SHA_A, 'byte_length': 1},
            {'archive_path': 'x.zip', 'archive_sha256': 'A' * 64, 'byte_length': 1},
            {'archive_path': 'x.zip', 'archive_sha256': SHA_A, 'byte_length': 0},
            {'archive_path': 'x.zip', 'archive_sha256': SHA_A, 'byte_length': -1},
            {'archive_path': 'x.zip', 'archive_sha256': SHA_A,
             'byte_length': v.MAX_ARCHIVE_BYTES + 1},
            {'archive_path': 'x.zip', 'archive_sha256': SHA_A},
            {'archive_path': 'x.zip', 'archive_sha256': SHA_A, 'byte_length': True},
        )
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                v.bundle_info({'artifact_bundle': value})
        with self.assertRaises(ValueError):
            v.bundle_info({'artifact_bundle': 'x'})

    def test_manifest_rows_rejects_bad_shapes(self):
        self.assertEqual(v.manifest_rows(self.manifest),
                         {INPUT: (len(INPUT_BYTES), v.verified.sha(INPUT_BYTES)),
                          SDK: (len(SDK_BYTES), v.verified.sha(SDK_BYTES))})
        bad = (
            manifest_for(ITEMS, schema_version=2),
            manifest_for(ITEMS, schema_version=True),
            manifest_for(ITEMS, schema_version=1.0),
            {'schema_version': 1, 'artifacts': []},
            {'schema_version': 1},
            manifest_for(((INPUT, b'x'), (INPUT, b'x'))),
            manifest_for((('manifest.json', b'x'),)),
            manifest_for((('SHA256SUMS', b'x'),)),
            manifest_for((('bundle.sha256', b'x'),)),
            manifest_for((('../x', b'x'),)),
            manifest_for((('a' + chr(92) + 'b', b'x'),)),
            manifest_for(((INPUT, b'x'), (INPUT.rsplit('/', 1)[0], b'y'))),
            {'schema_version': 1, 'artifacts': [
                {'path': INPUT, 'sha256': 'A' * 64, 'byte_length': 1}]},
            {'schema_version': 1, 'artifacts': [
                {'path': INPUT, 'sha256': SHA_A, 'byte_length': -1}]},
            {'schema_version': 1, 'artifacts': [
                {'path': INPUT, 'sha256': SHA_A,
                 'byte_length': v.verified.MAX_ARTIFACT_BYTES + 1}]},
            {'schema_version': 1, 'artifacts': [dict(path=INPUT, sha256=SHA_A)]},
            {'schema_version': 1, 'artifacts': ['x']},
        )
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                v.manifest_rows(value)

    def test_sha256sums_roundtrip_sorted_and_marker(self):
        rows = v.manifest_rows(self.manifest)
        emitted = v.emit_sha256sums(rows)
        self.assertTrue(emitted.endswith(b'\n'))
        names = [line.split('  ', 1)[1] for line in emitted.decode().splitlines()]
        self.assertEqual(names, sorted(names))
        self.assertEqual(v.check_sha256sums(emitted, rows), {
            name: rows[name][1] for name in rows})
        starred = sums_for(ITEMS, marker=' *')
        self.assertEqual(set(v.parse_sha256sums(starred)), set(rows))

    def test_sha256sums_mutations_fail(self):
        data = sums_for(ITEMS)
        rows = v.manifest_rows(self.manifest)
        cases = (
            sums_for(((INPUT, b'abd'), (SDK, SDK_BYTES))),
            sums_for(((INPUT, INPUT_BYTES),)),
            sums_for(((INPUT, INPUT_BYTES), (SDK, SDK_BYTES), ('frames/x.cfhd', b'x'))),
            data + data.splitlines(True)[0],
            data.replace(b'  ', b' ', 1),
            ('%s  %s\n' % ('g' * 64, INPUT)).encode('utf-8'),
            ('%s  %s\n' % (v.verified.sha(INPUT_BYTES), '../x')).encode('utf-8'),
            ('%s  %s\n' % (v.verified.sha(INPUT_BYTES), 'manifest.json')).encode('utf-8'),
            b'',
            b'\xff\xfe',
        )
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                v.check_sha256sums(value, rows)

    def test_build_bundle_is_deterministic_and_verifies(self):
        archive_a, declared, built = self.built(self.manifest, 'one')
        archive_b = Path(self.bad_temp.name) / 'two.zip'
        built_b = v.build_bundle(self.root, self.manifest, archive_b)
        self.assertEqual(built['archive_sha256'], built_b['archive_sha256'])
        self.assertEqual(built['byte_length'], built_b['byte_length'])
        self.assertEqual(archive_a.read_bytes(), archive_b.read_bytes())
        self.assertEqual(built['files_built'], 2)
        self.assertEqual(built['bytes_built'], len(INPUT_BYTES) + len(SDK_BYTES))
        with zipfile.ZipFile(archive_a) as archive:
            self.assertEqual(sorted(archive.namelist()), sorted((INPUT, SDK)))
            self.assertEqual([info.date_time for info in archive.infolist()],
                             [(1980, 1, 1, 0, 0, 0)] * 2)
            self.assertEqual(archive.read(INPUT), INPUT_BYTES)
        result = v.verify_archive(archive_a, declared)
        self.assertEqual(result['files_verified'], 2)
        self.assertEqual(result['bytes_verified'], len(INPUT_BYTES) + len(SDK_BYTES))
        self.assertEqual(result['artifact_bundle'], 'DECLARED')
        self.assertEqual(result['archive_sha256'], built['archive_sha256'])
        self.assertEqual(result['byte_length'], built['byte_length'])
        plain = v.verify_archive(archive_a, self.manifest)
        self.assertEqual(plain['artifact_bundle'], 'NOT_DECLARED')

    def test_build_bundle_writes_sidecar_and_sums(self):
        archive = Path(self.bad_temp.name) / 'three.zip'
        sidecar = Path(self.bad_temp.name) / 'bundle.sha256'
        sums = Path(self.bad_temp.name) / 'SHA256SUMS'
        built = v.build_bundle(self.root, self.manifest, archive, sidecar, sums)
        self.assertEqual(built['sidecar'], 'WRITTEN')
        self.assertEqual(built['sha256sums'], 'WRITTEN')
        self.assertEqual(sidecar.read_text(),
                         '%s  three.zip\n' % built['archive_sha256'])
        self.assertEqual(sums.read_bytes(), v.emit_sha256sums(v.manifest_rows(self.manifest)))
        declared = with_bundle(self.manifest, path='bundles/three.zip',
                               digest=built['archive_sha256'],
                               size=built['byte_length'])
        self.assertEqual(v.check_sidecar(sidecar.read_bytes(), v.bundle_info(declared)),
                         {'sidecar': 'VERIFIED'})
        self.assertEqual(len(v.check_sha256sums(sums.read_bytes(),
                                               v.manifest_rows(self.manifest))), 2)

    def test_build_bundle_refuses_existing_output_and_bad_arguments(self):
        archive = Path(self.bad_temp.name) / 'exists.zip'
        archive.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            v.build_bundle(self.root, self.manifest, archive)
        self.assertEqual(archive.read_bytes(), b'keep')
        with self.assertRaises(ValueError):
            v.run(self.manifest_dir, build_root=self.root)
        with self.assertRaises(ValueError):
            v.run(self.manifest_dir, archive=str(archive), sums=str(archive))
        with self.assertRaises(ValueError):
            v.run(self.manifest_dir, manifest_name='unknown.json')

    def test_build_bundle_refuses_existing_sidecar_before_archive(self):
        archive = Path(self.bad_temp.name) / 'fresh.zip'
        side = Path(self.bad_temp.name) / 'exists.sha'
        side.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            v.build_bundle(self.root, self.manifest, archive, side)
        self.assertFalse(archive.exists())
        self.assertEqual(side.read_bytes(), b'keep')
        with self.assertRaises(ValueError):
            v.build_bundle(self.root, self.manifest, archive, archive)
        self.assertFalse(archive.exists())

    def test_build_bundle_refuses_unverified_root(self):
        (self.root / SDK).write_bytes(b'defh')
        with self.assertRaises(ValueError):
            v.build_bundle(self.root, self.manifest,
                           Path(self.bad_temp.name) / 'flipped.zip')
        (self.root / SDK).unlink()
        with self.assertRaises(ValueError):
            v.build_bundle(self.root, self.manifest,
                           Path(self.bad_temp.name) / 'missing.zip')
        (self.root / SDK).write_bytes(SDK_BYTES)
        extra = self.root / 'frames/sequence/frame_0000/extra.cfhd'
        extra.write_bytes(b'x')
        with self.assertRaises(ValueError):
            v.build_bundle(self.root, self.manifest,
                           Path(self.bad_temp.name) / 'extra.zip')
        extra.unlink()
        outside = Path(self.bad_temp.name) / 'outside'
        outside.mkdir()
        shutil.move(str(self.root / 'frames'), str(outside / 'frames'))
        link = self.root / 'frames'
        self.assertTrue(make_dir_link(link, outside / 'frames'))
        with self.assertRaises(ValueError):
            v.build_bundle(self.root, self.manifest,
                           Path(self.bad_temp.name) / 'linked.zip')

    def test_archive_member_set_and_byte_mutations_fail(self):
        archive = Path(self.bad_temp.name) / 'mutable.zip'
        cases = (
            ((INPUT, INPUT_BYTES),),
            ((INPUT, INPUT_BYTES), (SDK, SDK_BYTES), ('frames/extra.cfhd', b'x')),
            ((INPUT, b'abd'), (SDK, SDK_BYTES)),
            ((INPUT, INPUT_BYTES + b'x'), (SDK, SDK_BYTES)),
            ((INPUT, INPUT_BYTES[:-1]), (SDK, SDK_BYTES)),
            ((INPUT, INPUT_BYTES), (SDK, SDK_BYTES), (INPUT, INPUT_BYTES)),
        )
        for index, items in enumerate(cases):
            write_zip(archive, items)
            with self.subTest(index=index), self.assertRaises(ValueError):
                v.verify_archive(archive, self.manifest)

    def test_archive_declared_metadata_mutations_fail(self):
        archive, declared, built = self.built(self.manifest)
        for field, value in (('archive_sha256', SHA_B),
                             ('byte_length', built['byte_length'] + 1),
                             ('byte_length', built['byte_length'] - 1)):
            broken = dict(declared)
            broken['artifact_bundle'] = dict(declared['artifact_bundle'])
            broken['artifact_bundle'][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                v.verify_archive(archive, broken)
        data = bytearray(archive.read_bytes())
        data[-1] ^= 1
        archive.write_bytes(bytes(data))
        with self.assertRaises(ValueError):
            v.verify_archive(archive, declared)

    def test_archive_rejects_traversal_compression_and_special_members(self):
        rows = {name: (len(data), v.verified.sha(data)) for name, data in ITEMS}
        archive = Path(self.bad_temp.name) / 'unsafe.zip'
        write_zip(archive, (('../escape', b'x'),))
        with self.assertRaises(ValueError):
            v.verify_archive(archive, self.manifest)
        write_zip(archive, ITEMS, compression=zipfile.ZIP_BZIP2)
        with self.assertRaises(ValueError):
            v.verify_archive(archive, self.manifest)
        info = zipfile.ZipInfo(INPUT)
        info.file_size = rows[INPUT][0]
        info.external_attr = 0o120777 << 16
        with self.assertRaises(ValueError):
            v._validate_member(info, rows)
        info = zipfile.ZipInfo(INPUT)
        info.file_size = rows[INPUT][0]
        info.flag_bits = 1
        with self.assertRaises(ValueError):
            v._validate_member(info, rows)
        info = zipfile.ZipInfo(INPUT)
        info.file_size = rows[INPUT][0]
        info.compress_type = zipfile.ZIP_BZIP2
        with self.assertRaises(ValueError):
            v._validate_member(info, rows)
        with self.assertRaises(ValueError):
            v._validate_member(zipfile.ZipInfo('frames/'), rows)
        with self.assertRaises(ValueError):
            v._validate_member(zipfile.ZipInfo('manifest.json'), rows)
        with self.assertRaises(ValueError):
            v._validate_member(zipfile.ZipInfo('frames/other.cfhd'), rows)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            write_zip(archive, ITEMS + ((INPUT, INPUT_BYTES),))
        with self.assertRaises(ValueError):
            v.verify_archive(archive, self.manifest)
        case_items = {INPUT: (len(INPUT_BYTES), v.verified.sha(INPUT_BYTES)),
                      INPUT.upper(): (len(INPUT_BYTES), v.verified.sha(INPUT_BYTES))}
        case_manifest = {'schema_version': 1, 'artifacts': [
            {'path': name, 'sha256': digest, 'byte_length': size}
            for name, (size, digest) in case_items.items()]}
        write_zip(archive, ((INPUT, INPUT_BYTES), (INPUT.upper(), INPUT_BYTES)))
        with self.assertRaises(ValueError):
            v.verify_archive(archive, case_manifest)

    def test_sidecar_mutations(self):
        declared = v.bundle_info(with_bundle(self.manifest, path='bundles/ref.zip',
                                             digest=SHA_A, size=123))
        good = ('%s  ref.zip\n' % SHA_A).encode('utf-8')
        self.assertEqual(v.check_sidecar(good, declared), {'sidecar': 'VERIFIED'})
        self.assertEqual(v.check_sidecar(('%s *ref.zip\n' % SHA_A).encode(), declared),
                         {'sidecar': 'VERIFIED'})
        for value in (('%s  ref.zip\n' % SHA_B).encode('utf-8'),
                      ('%s  other.zip\n' % SHA_A).encode('utf-8'),
                      ('%s  bundles/ref.zip\n%s  ref.zip\n' % (SHA_A, SHA_A)).encode('utf-8'),
                      ('%s  ref.zip' % 'g' * 64).encode('utf-8'),
                      b'', b'\xff', b'not a sidecar\n'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                v.check_sidecar(value, declared)
        with self.assertRaises(ValueError):
            v.check_sidecar(good, v.bundle_info(self.manifest))

    def test_cli_metadata_only_and_repo_root(self):
        repo = self.make_repo()
        report = Path(self.bad_temp.name) / 'report.json'
        code, out, err = self.cli('--manifest-dir',
                                  str(repo / 'tests' / 'reference_corpus'),
                                  '--repo-root', str(repo),
                                  '--output', str(report))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS reference bundle metadata', out)
        self.assertIn('archive bytes PENDING', out)
        self.assertIn('PASS repository boundary', out)
        data = json.loads(report.read_text())
        self.assertEqual(data['mode'], 'metadata-only')
        self.assertEqual(data['bytes_status'], 'PENDING')
        self.assertEqual(data['repo']['import_provenance'], 'VERIFIED')
        text = out + err + report.read_text()
        self.assertNotIn(str(repo), text)
        self.assertNotIn(str(self.bad_temp.name), text)

    def test_repo_binds_each_selected_manifest_before_writing(self):
        repo = self.make_repo()
        corpus = repo / v.CORPUS_DIR
        args = ('--manifest-dir', str(self.manifest_dir), '--repo-root', str(repo))
        for name in v.MANIFEST_NAMES:
            shutil.copyfile(corpus / name, self.manifest_dir / name)
        self.assertEqual(self.cli(*args)[0], 0)
        for name in v.MANIFEST_NAMES:
            with self.subTest(name=name):
                path = self.manifest_dir / name
                original = path.read_bytes()
                # Identical JSON and artifact rows, different imported bytes.
                path.write_bytes(original + b' ')
                self.assertEqual(v.run(self.manifest_dir)['bytes_status'], 'PENDING')
                self.assertEqual(v.check_repo(repo)['import_provenance'], 'VERIFIED')
                self.assertEqual(self.cli(*args)[0], 1)
                report = self.manifest_dir.parent / (name + '.report')
                sums = self.manifest_dir.parent / (name + '.sums')
                cmd = (*args, '--manifest', name, '--emit-sums', str(sums),
                       '--output', str(report))
                code, out, err = self.cli(*cmd)
                self.assertEqual(code, 1)
                self.assertNotIn('PASS', out)
                self.assertNotIn(str(self.manifest_dir), out + err)
                self.assertFalse(report.exists())
                self.assertFalse(sums.exists())
                path.write_bytes(original)
                self.assertEqual(self.cli(*cmd)[0], 0)
                self.assertTrue(sums.exists())
                self.assertEqual(json.loads(report.read_bytes())['manifests'][0]['sha256'],
                                 v.verified.sha(original))

    def test_matching_archive_and_foreign_manifest_do_not_prove_repo_identity(self):
        repo = self.make_repo()
        archive, _, _ = self.built(self.manifest)
        self.assertEqual(v.run(self.manifest_dir, archive=archive)['bytes_status'], 'VERIFIED')
        with self.assertRaisesRegex(ValueError, 'selected manifest differs'):
            v.run(self.manifest_dir, repo_root=repo, archive=archive)

    def test_repo_parses_the_snapshots_used_for_the_inventory(self):
        repo = self.make_repo()
        with mock.patch.object(v.verified, '_read_snapshot',
                               wraps=v.verified._read_snapshot) as read:
            v.check_repo(repo)
        paths = [call.args[1] for call in read.call_args_list]
        for name in (*v.MANIFEST_NAMES, v.PROVENANCE_NAME):
            self.assertEqual(paths.count(v.CORPUS_DIR + '/' + name), 1)

    def test_ambiguous_metadata_is_refused(self):
        repo = self.make_repo()
        provenance = repo / v.CORPUS_DIR / v.PROVENANCE_NAME
        provenance.write_bytes(b'{"files": [], ' + provenance.read_bytes()[1:])
        with self.assertRaisesRegex(ValueError, 'duplicate metadata field'):
            v.check_repo(repo)
        manifest = self.manifest_dir / v.DEFAULT_MANIFEST
        manifest.write_bytes(b'{"schema_version": 1, ' + manifest.read_bytes()[1:])
        with self.assertRaisesRegex(ValueError, 'duplicate metadata field'):
            v.load_committed(self.manifest_dir)

    def test_cli_archive_sums_emit_and_sidecar(self):
        archive, declared, built = self.built(self.manifest)
        report = Path(self.bad_temp.name) / 'archive.json'
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--archive', str(archive), '--output', str(report))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS reference bundle archive: 2/2 files', out)
        data = json.loads(report.read_text())
        self.assertEqual(data['mode'], 'archive')
        self.assertEqual(data['bytes_status'], 'VERIFIED')
        self.assertEqual(data['archive']['archive_sha256'], built['archive_sha256'])
        sums = Path(self.bad_temp.name) / 'emitted.sums'
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--emit-sums', str(sums))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS SHA256SUMS written: 2 rows', out)
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--sums', str(sums))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS SHA256SUMS verification: 2 rows', out)
        sidecar = Path(self.bad_temp.name) / 'bundle.sha256'
        sidecar.write_text('%s  bundle.zip\n' % built['archive_sha256'])
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--sidecar', str(sidecar))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS bundle sidecar: VERIFIED', out)
        text = out + err + report.read_text()
        self.assertNotIn(str(self.manifest_dir), text)
        self.assertNotIn(str(archive), text)
        self.assertNotIn(str(self.bad_temp.name), text)

    def test_cli_build_mode(self):
        archive = Path(self.bad_temp.name) / 'built.zip'
        sidecar = Path(self.bad_temp.name) / 'built.sha256'
        sums = Path(self.bad_temp.name) / 'built.sums'
        report = Path(self.bad_temp.name) / 'build.json'
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--build-root', str(self.root),
                                  '--archive-out', str(archive),
                                  '--sidecar-out', str(sidecar),
                                  '--sums-out', str(sums),
                                  '--output', str(report))
        self.assertEqual(code, 0, err)
        self.assertIn('PASS reference bundle built: 2 files', out)
        data = json.loads(report.read_text())
        self.assertEqual(data['mode'], 'build')
        self.assertEqual(data['bytes_status'], 'VERIFIED')
        self.assertEqual(data['bundle_build']['files_built'], 2)
        self.assertTrue(archive.exists() and sidecar.exists() and sums.exists())
        text = out + err + report.read_text()
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(str(self.bad_temp.name), text)

    def test_cli_failure_is_generic_and_writes_no_report(self):
        archive = Path(self.bad_temp.name) / 'bad.zip'
        write_zip(archive, ((INPUT, INPUT_BYTES + b'x'), (SDK, SDK_BYTES)))
        report = Path(self.bad_temp.name) / 'never.json'
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--archive', str(archive), '--output', str(report))
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertTrue(err.startswith('FAIL reference bundle check'))
        self.assertNotIn(str(archive), out + err)
        self.assertNotIn(str(self.manifest_dir), out + err)
        self.assertFalse(report.exists())

    def test_cli_refuses_to_overwrite_existing_report(self):
        report = Path(self.bad_temp.name) / 'exists.json'
        report.write_text('keep')
        code, out, err = self.cli('--manifest-dir', str(self.manifest_dir),
                                  '--output', str(report))
        self.assertEqual(code, 1)
        self.assertEqual(report.read_text(), 'keep')

    def make_repo(self, artifact_size=100_000,
                  archive_path='build-corpus/reference.zip', provenance_path=None,
                  generator_sha=None, ignore_sums=True, tracked=('README.md',
                    'import_provenance.json', 'manifest.json', 'manifest.schema.json',
                    'phase3a_1080p_120_manifest.json')):
        repo = Path(self.bad_temp.name) / ('repo-' + str(len(list(
            Path(self.bad_temp.name).iterdir()))))
        corpus = repo / 'tests' / 'reference_corpus'
        corpus.mkdir(parents=True)
        ignore = ['build*/', 'tests/reference_corpus/bundle.sha256',
                  'tests/reference_corpus/frames/', 'tests/reference_corpus/*.zip',
                  'tests/reference_corpus/*.zst']
        if ignore_sums:
            ignore.append('tests/reference_corpus/SHA256SUMS')
        (repo / '.gitignore').write_text('\n'.join(ignore) + '\n')
        (corpus / 'README.md').write_text('small readme\n')
        schema = b'{}\n'
        (corpus / 'manifest.schema.json').write_bytes(schema)
        main_manifest = {'schema_version': 1, 'artifacts': [
            {'path': INPUT, 'sha256': v.verified.sha(INPUT_BYTES),
             'byte_length': artifact_size},
            {'path': SDK, 'sha256': v.verified.sha(SDK_BYTES),
             'byte_length': artifact_size}],
            'artifact_bundle': {'archive_path': archive_path,
                                'archive_sha256': SHA_A, 'byte_length': 123}}
        sequence = {'schema_version': 1, 'artifacts': [
            {'path': INPUT, 'sha256': v.verified.sha(INPUT_BYTES),
             'byte_length': artifact_size}]}
        main_bytes = (json.dumps(main_manifest, sort_keys=True) + chr(10)).encode('utf-8')
        seq_bytes = (json.dumps(sequence, sort_keys=True) + chr(10)).encode('utf-8')
        (corpus / 'manifest.json').write_bytes(main_bytes)
        (corpus / 'phase3a_1080p_120_manifest.json').write_bytes(seq_bytes)
        generator = repo / 'tests' / 'reference_frame_generator.h'
        generator.write_bytes(b'header\n')
        provenance = {'import_commit': '0' * 40,
                      'repository': 'https://github.com/louis-0hrs/HyperCine',
                      'files': [
                          {'path': 'tests/reference_corpus/manifest.json',
                           'sha256': v.verified.sha(main_bytes)},
                          {'path': 'tests/reference_corpus/manifest.schema.json',
                           'sha256': v.verified.sha(schema)},
                          {'path': 'tests/reference_corpus/phase3a_1080p_120_manifest.json',
                           'sha256': v.verified.sha(seq_bytes)}],
                      'portable_generator': {
                          'path': 'tests/reference_frame_generator.h',
                          'sha256': generator_sha or v.verified.sha(b'header\n')}}
        if provenance_path is not None:
            provenance['files'][0]['path'] = provenance_path
        (corpus / 'import_provenance.json').write_bytes(
            (json.dumps(provenance, sort_keys=True) + chr(10)).encode('utf-8'))
        git(repo, 'init', '-q')
        git(repo, 'add', *('.gitignore',
                           *(('tests/reference_corpus/' + name) for name in tracked)))
        return repo

    def test_repo_boundary_accepts_valid_synthetic_repository(self):
        repo = self.make_repo()
        result = v.check_repo(repo)
        self.assertEqual(result['tracked_files'], list(v.ALLOWED_TRACKED))
        self.assertEqual(result['import_provenance'], 'VERIFIED')
        self.assertEqual(result['manifested_artifacts'], 3)
        self.assertEqual(result['manifested_bytes'], 300_000)
        corpus = repo / 'tests' / 'reference_corpus'
        expected = sum((corpus / name).stat().st_size for name in v.ALLOWED_TRACKED)
        self.assertEqual(result['tracked_bytes'], expected)
        self.assertLess(result['tracked_parts_per_million'], 10_000)

    def test_repo_boundary_rejects_extra_or_missing_tracked_file(self):
        repo = self.make_repo()
        extra = repo / 'tests' / 'reference_corpus' / 'notes.txt'
        extra.write_text('x')
        git(repo, 'add', 'tests/reference_corpus/notes.txt')
        with self.assertRaises(ValueError):
            v.check_repo(repo)
        repo2 = self.make_repo(tracked=('README.md', 'import_provenance.json',
                                        'manifest.json', 'manifest.schema.json'))
        with self.assertRaises(ValueError):
            v.check_repo(repo2)

    def test_repo_boundary_rejects_provenance_and_generator_pin_changes(self):
        repo = self.make_repo(generator_sha=SHA_B)
        with self.assertRaises(ValueError):
            v.check_repo(repo)
        repo2 = self.make_repo(provenance_path='../outside')
        with self.assertRaises(ValueError):
            v.check_repo(repo2)
        repo3 = self.make_repo(provenance_path='tests/reference_corpus/user@host')
        with self.assertRaises(ValueError):
            v.check_repo(repo3)
        repo4 = self.make_repo()
        provenance = repo4 / 'tests' / 'reference_corpus' / 'import_provenance.json'
        data = json.loads(provenance.read_text())
        data['files'][0]['sha256'] = SHA_B
        provenance.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            v.check_repo(repo4)

    def test_repo_boundary_requires_ignore_rules(self):
        repo = self.make_repo(ignore_sums=False)
        with self.assertRaises(ValueError):
            v.check_repo(repo)
        repo2 = self.make_repo(archive_path='not-ignored/reference.zip')
        with self.assertRaises(ValueError):
            v.check_repo(repo2)

    def test_repo_boundary_rejects_tracked_metadata_over_one_percent(self):
        repo = self.make_repo(artifact_size=1)
        with self.assertRaises(ValueError):
            v.check_repo(repo)

    def test_repo_boundary_rejects_oversized_tracked_file(self):
        repo = self.make_repo()
        readme = repo / 'tests' / 'reference_corpus' / 'README.md'
        readme.write_bytes(b'x' * (v.MAX_TRACKED_FILE_BYTES + 1))
        with self.assertRaises(ValueError):
            v.check_repo(repo)


class LiveRepository(unittest.TestCase):
    def test_committed_manifests_metadata_only(self):
        state = v.load_committed(TOOLS.parent / 'tests' / 'reference_corpus')
        self.assertEqual(sorted(state), sorted(v.MANIFEST_NAMES))
        self.assertEqual(len(state['manifest.json']['rows']), 280)
        self.assertEqual(len(state['phase3a_1080p_120_manifest.json']['rows']), 480)
        self.assertEqual(state['manifest.json']['bundle']['status'], 'DECLARED')
        self.assertEqual(state['manifest.json']['bundle']['archive_path'],
                         'build-corpus/reference-corpus-tier-a-20261014.zip')
        self.assertEqual(state['manifest.json']['bundle']['byte_length'], 86_987_753)
        self.assertEqual(state['manifest.json']['bundle']['archive_sha256'],
                         'fdc9cd0e881db417e23423c8cd3f9f1e27161f2c946e40edfa2bcb8b56d58dcf')
        self.assertEqual(state['phase3a_1080p_120_manifest.json']['bundle']['status'],
                         'NOT_DECLARED')
        self.assertEqual(sum(size for size, _ in state['manifest.json']['rows'].values()),
                         276_444_160)
        self.assertEqual(sum(size for size, _ in
                             state['phase3a_1080p_120_manifest.json']['rows'].values()),
                         784_605_872)

    def test_live_repository_boundary(self):
        root = TOOLS.parent
        result = v.check_repo(root)
        self.assertEqual(result['tracked_files'], list(v.ALLOWED_TRACKED))
        self.assertEqual(result['manifested_artifacts'], 760)
        self.assertEqual(result['manifested_bytes'], 1_061_050_032)
        self.assertEqual(result['import_provenance'], 'VERIFIED')
        self.assertLess(result['tracked_parts_per_million'], 10_000)
        corpus = root / 'tests' / 'reference_corpus'
        expected = sum((corpus / name).stat().st_size for name in v.ALLOWED_TRACKED)
        self.assertEqual(result['tracked_bytes'], expected)


if __name__ == '__main__':
    unittest.main()
