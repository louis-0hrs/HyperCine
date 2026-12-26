#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Negative integrity/path tests; synthetic bytes never qualify an SDK oracle."""
import contextlib
import hashlib
import importlib.util
import io
import inspect
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
spec = importlib.util.spec_from_file_location(
    'gop2_inventory', ROOT / 'tools' / 'gop2_reference_inventory.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ReadProbe:
    """Real file descriptor with deterministic producer changes."""
    def __init__(self, source, before_first=None, after_eof=None):
        self.source = source
        self.before_first = before_first
        self.after_eof = after_eof
        self.requests = []
        self.returned = 0

    def fileno(self):
        return self.source.fileno()

    def read(self, size=-1):
        if not isinstance(size, int) or size < 0:
            raise AssertionError('unbounded payload read')
        self.requests.append(size)
        if self.before_first is not None:
            callback, self.before_first = self.before_first, None
            callback()
        result = self.source.read(size)
        self.returned += len(result)
        if not result and self.after_eof is not None:
            callback, self.after_eof = self.after_eof, None
            callback()
        return result


@contextlib.contextmanager
def probe_reads(name, **options):
    original = module.Directory.file
    probes = []

    @contextlib.contextmanager
    def controlled(directory, filename, create=False):
        with original(directory, filename, create=create) as source:
            if filename == name and not create:
                probe = ReadProbe(source, **options)
                probes.append(probe)
                yield probe
            else:
                yield source
    with mock.patch.object(module.Directory, 'file', controlled):
        yield probes


class ManifestSnapshotTests(unittest.TestCase):
    """Synthetic manifests exercise discovery reads, never SDK qualification."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gop2-manifest-read-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.path = self.root / 'manifest.json'

    def test_oversized_manifest_refused_before_parsing(self):
        self.path.write_bytes(b'{"claim":"FIELDPLUS","artifacts":[]}')
        limit = self.path.stat().st_size - 1
        with mock.patch.object(module, 'MAX_MANIFEST_BYTES', limit), \
                mock.patch.object(module.json, 'loads') as parse:
            with self.assertRaisesRegex(ValueError, 'read budget'):
                module.inventory(self.root)
        parse.assert_not_called()

    def test_manifest_within_the_budget_is_still_inventoried(self):
        payload = json.dumps({'claim': 'FIELDPLUS', 'artifacts': []}).encode()
        self.path.write_bytes(payload)
        with mock.patch.object(module, 'MAX_MANIFEST_BYTES', len(payload)):
            result = module.inventory(self.root)
        self.assertEqual(result['gop2_manifest_candidates'], ['manifest.json'])
        self.assertEqual(result['manifests'][0]['sha256'], hashlib.sha256(payload).hexdigest())

    def test_actual_four_mib_boundary_is_inclusive(self):
        budget = 4 * 1024 * 1024
        self.assertEqual(module.MAX_MANIFEST_BYTES, budget)
        body = b'{"claim":"FIELDPLUS","artifacts":[]}'
        payload = body + b' ' * (budget - len(body))
        self.path.write_bytes(payload)
        result = module.inventory(self.root)
        self.assertEqual(result['file_count'], 1)
        self.assertEqual(result['total_byte_length'], budget)
        self.assertEqual(result['manifests'][0]['byte_length'], budget)
        self.assertEqual(result['manifests'][0]['sha256'], hashlib.sha256(payload).hexdigest())
        self.assertEqual(result['gop2_manifest_candidates'], ['manifest.json'])

    def test_growth_after_the_size_check_refused_before_parsing(self):
        payload = json.dumps({'claim': 'FIELDPLUS'}).encode()
        self.path.write_bytes(payload)

        def grow():
            with self.path.open('ab') as writer:
                writer.write(b' ' * 100)
        with probe_reads(self.path.name, before_first=grow) as probes, \
                mock.patch.object(module.json, 'loads') as parse:
            with self.assertRaisesRegex(ValueError, 'grew beyond'):
                module.inventory(self.root)
        parse.assert_not_called()
        self.assertEqual(probes[0].returned, len(payload) + 1)
        self.assertEqual(probes[0].requests, [len(payload), 1])

    def test_truncation_after_the_size_check_refused_before_parsing(self):
        payload = b'{"claim":"FIELDPLUS"}'
        shortened = b'{"cl'
        self.path.write_bytes(payload)
        with probe_reads(self.path.name,
                         before_first=lambda: self.path.write_bytes(shortened)) as probes, \
                mock.patch.object(module.json, 'loads') as parse:
            with self.assertRaisesRegex(ValueError, '^file ended before declared byte length$'):
                module.inventory(self.root)
        parse.assert_not_called()
        self.assertEqual(len(probes), 1)
        self.assertEqual(probes[0].returned, len(shortened))

    def test_digest_and_parse_share_one_recorded_snapshot(self):
        payload = b'{"claim":"FIELDPLUS","artifacts":[]}'
        replacement = b'{"claim":"2FRAME","artifacts":[]}'
        self.path.write_bytes(payload)
        with probe_reads(self.path.name,
                         after_eof=lambda: self.path.write_bytes(replacement)):
            result = module.inventory(self.root)
        row = result['manifests'][0]
        self.assertEqual(row['sha256'], hashlib.sha256(payload).hexdigest())
        self.assertEqual(row['byte_length'], len(payload))
        self.assertEqual(row['gop2_candidate'], True)
        self.assertEqual(self.path.read_bytes(), replacement)

    def test_renamed_root_keeps_its_pin_until_inventory_returns(self):
        corpus, moved = self.root / 'corpus', self.root / 'moved'
        corpus.mkdir()
        payload = b'{"claim":"FIELDPLUS"}'
        replacement = b'{"claim":"ORDINARY0"}'
        manifest = corpus / 'manifest.json'
        manifest.write_bytes(payload)
        attempted = []

        def rename_root():
            attempted.append(True)
            if os.name == 'nt':
                # Windows retains handles without FILE_SHARE_DELETE.
                with self.assertRaises(PermissionError):
                    corpus.rename(moved)
            else:
                # One deterministic callback operates only on this fixture.
                corpus.rename(moved)
                corpus.mkdir()
                (corpus / 'manifest.json').write_bytes(replacement)

        with probe_reads(manifest.name, before_first=rename_root):
            result = module.inventory(corpus)
        self.assertEqual(attempted, [True])
        row = result['manifests'][0]
        self.assertEqual(row['sha256'], hashlib.sha256(payload).hexdigest())
        self.assertEqual(row['byte_length'], len(payload))
        self.assertEqual(result['gop2_manifest_candidates'], ['manifest.json'])
        if os.name == 'nt':
            # The identical rename is allowed after inventory closes its pins.
            corpus.rename(moved)
        self.assertTrue(moved.is_dir())

    def test_same_size_classification_does_not_identify_consumed_bytes(self):
        # Discovery binds the returned snapshot, not an earlier leaf identity.
        # Model different same-size classification metadata without a path race.
        corpus = self.root / 'corpus'
        corpus.mkdir()
        classified = b'{"claim":"FIELDPLUS"}'
        consumed = b'{"claim":"ORDINARY0"}'
        self.assertEqual(len(classified), len(consumed))
        self.path.write_bytes(classified)
        (corpus / 'manifest.json').write_bytes(consumed)
        info = self.path.stat()
        with mock.patch.object(module.Directory, 'info', return_value=info):
            result = module.inventory(corpus)
        row = result['manifests'][0]
        self.assertEqual(row['sha256'], hashlib.sha256(consumed).hexdigest())
        self.assertEqual(row['byte_length'], len(consumed))
        self.assertFalse(row['gop2_candidate'])
        self.assertEqual(result['gop2_manifest_candidates'], [])

    def test_empty_manifest_remains_unparsed(self):
        self.path.write_bytes(b'')
        result = module.inventory(self.root)
        self.assertEqual(result['file_count'], 1)
        self.assertEqual(result['total_byte_length'], 0)
        self.assertEqual(result['unparsed_manifests'], ['manifest.json'])
        self.assertEqual(result['manifests'], [{
            'id': 'manifest.json', 'byte_length': 0,
            'sha256': hashlib.sha256(b'').hexdigest(),
            'parse_status': 'INVALID_JSON'}])
        self.assertEqual(result['gop2_manifest_candidates'], [])

    def test_unparseable_manifest_keeps_a_per_file_status(self):
        (self.root / 'manifest.json').write_bytes(b'{"claim":"FIELDPLUS"}')
        (self.root / 'second.json').write_bytes(b'{"claim":"2FRAME"}')
        with mock.patch.object(module.json, 'loads', side_effect=RecursionError()):
            result = module.inventory(self.root)
        self.assertEqual(sorted(result['unparsed_manifests']),
                         ['manifest.json', 'second.json'])
        self.assertEqual(result['gop2_manifest_candidates'], [])

    def test_inventory_never_reopens_a_classified_name_by_path(self):
        source = inspect.getsource(module.inventory)
        self.assertIn('Directory.open', source)
        self.assertIn('directory.read', source)
        self.assertNotIn('read_bytes', source)
        self.assertNotIn('read_text', source)


if os.name == 'nt':
    import ctypes

    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    _kernel32.GetProcessHandleCount.argtypes = [ctypes.c_void_p,
                                                ctypes.POINTER(ctypes.c_ulong)]
    _kernel32.GetProcessHandleCount.restype = ctypes.c_bool

    def process_handles():
        """Live Windows handles of this process, including our pinned ones."""
        count = ctypes.c_ulong()
        if not _kernel32.GetProcessHandleCount(_kernel32.GetCurrentProcess(),
                                               ctypes.byref(count)):
            raise OSError('cannot read the process handle count')
        return count.value
else:
    def process_handles():
        return 0


class DirectoryLifetimeProbe:
    """Wrap the reviewed pinned directories and count them while live."""
    original = module.Directory
    live = 0
    peak = 0
    handle_growth = 0
    baseline_handles = 0

    def __init__(self, directory):
        self.directory = directory
        self.closed = False
        type(self).live += 1
        type(self).peak = max(type(self).peak, type(self).live)
        grown = process_handles() - type(self).baseline_handles
        type(self).handle_growth = max(type(self).handle_growth, grown)

    @classmethod
    def open(cls, value):
        return cls(cls.original.open(value))

    @classmethod
    def reset(cls):
        cls.live = 0
        cls.peak = 0
        cls.handle_growth = 0
        cls.baseline_handles = process_handles()

    def child(self, name, create=False):
        return type(self)(self.directory.child(name, create=create))

    def close(self):
        if not self.closed:
            self.closed = True
            type(self).live -= 1
            self.directory.close()

    def __getattr__(self, attribute):
        return getattr(self.directory, attribute)


class InventoryLifetimeTests(unittest.TestCase):
    """Synthetic corpora exercise the walk's pinned-directory lifetime only."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gop2-inventory-walk-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def inventory(self):
        DirectoryLifetimeProbe.reset()
        with mock.patch.object(module, 'Directory', DirectoryLifetimeProbe):
            return module.inventory(self.root)

    def test_flat_corpus_holds_only_the_current_path(self):
        for index in range(256):
            child = self.root / f'd{index:03d}'
            child.mkdir()
            (child / 'manifest.json').write_bytes(b'{}')
        result = self.inventory()
        self.assertEqual(result['file_count'], 256)
        self.assertEqual(len(result['manifests']), 256)
        expected = hashlib.sha256(b'{}').hexdigest()
        self.assertTrue(all(row['byte_length'] == 2 and row['sha256'] == expected
                            for row in result['manifests']))
        # One live directory per level of the current path, never per sibling.
        self.assertEqual(DirectoryLifetimeProbe.peak, 2)
        self.assertEqual(DirectoryLifetimeProbe.live, 0)

    def test_nested_chain_pins_each_ancestor(self):
        current = self.root
        for depth in range(5):
            current = current / f'level{depth}'
            current.mkdir()
            (current / 'manifest.json').write_bytes(b'{}')
        result = self.inventory()
        self.assertEqual(len(result['manifests']), 5)
        self.assertEqual(DirectoryLifetimeProbe.peak, 6)
        self.assertEqual(DirectoryLifetimeProbe.live, 0)

    def test_record_order_matches_the_previous_traversal(self):
        (self.root / 'm.json').write_bytes(b'{}')
        (self.root / 'a.json').write_bytes(b'{}')
        for name in ('b', 'c'):
            (self.root / name).mkdir()
            (self.root / name / 'x.json').write_bytes(b'{}')
        result = self.inventory()
        self.assertEqual([row['id'] for row in result['manifests']],
                         ['a.json', 'm.json', 'c/x.json', 'b/x.json'])

    def test_rejected_leaf_closes_every_pinned_directory(self):
        current = self.root
        for depth in range(4):
            current = current / f'level{depth}'
            current.mkdir()
            (current / 'manifest.json').write_bytes(b'{}')
        (current / 'too-large.json').write_bytes(b'{}')
        with mock.patch.object(module, 'MAX_MANIFEST_BYTES', 1):
            with self.assertRaisesRegex(ValueError, 'read budget'):
                self.inventory()
        self.assertEqual(DirectoryLifetimeProbe.live, 0)

    def test_depth_budget_refuses_a_deeper_corpus(self):
        (self.root / 'a').mkdir()
        (self.root / 'a' / 'b').mkdir()
        with mock.patch.object(module, 'MAX_INVENTORY_DEPTH', 1):
            with self.assertRaisesRegex(ValueError, 'depth budget'):
                self.inventory()
        self.assertEqual(DirectoryLifetimeProbe.live, 0)

    def test_root_enumeration_failure_closes_the_opened_directory(self):
        def fail_names(probe):
            raise OSError('synthetic enumeration failure')

        with mock.patch.object(DirectoryLifetimeProbe, 'names', fail_names,
                               create=True):
            with self.assertRaisesRegex(ValueError, 'missing or unsafe corpus entry'):
                self.inventory()
        self.assertEqual(DirectoryLifetimeProbe.peak, 1)
        self.assertEqual(DirectoryLifetimeProbe.live, 0)

    def test_child_enumeration_failure_closes_child_and_ancestors(self):
        child = self.root / 'child'
        child.mkdir()

        def fail_child_names(probe):
            if probe.directory.path == child:
                raise OSError('synthetic enumeration failure')
            return probe.directory.names()

        with mock.patch.object(DirectoryLifetimeProbe, 'names', fail_child_names,
                               create=True):
            with self.assertRaisesRegex(ValueError, 'missing or unsafe corpus entry'):
                self.inventory()
        self.assertEqual(DirectoryLifetimeProbe.peak, 2)
        self.assertEqual(DirectoryLifetimeProbe.live, 0)

    @unittest.skipIf(os.name != 'nt',
                     'the process handle count is a Windows API')
    def test_wide_corpus_holds_a_bounded_handle_count(self):
        for index in range(256):
            child = self.root / f'd{index:03d}'
            child.mkdir()
            (child / 'manifest.json').write_bytes(b'{}')
        result = self.inventory()
        self.assertEqual(len(result['manifests']), 256)
        self.assertGreater(DirectoryLifetimeProbe.handle_growth, 0)
        self.assertLessEqual(DirectoryLifetimeProbe.handle_growth, 32)

    @unittest.skipIf(os.name == 'nt',
                     'the descriptor limit is a POSIX resource')
    def test_wide_corpus_completes_under_a_small_descriptor_limit(self):
        for index in range(256):
            child = self.root / f'd{index:03d}'
            child.mkdir()
            (child / 'manifest.json').write_bytes(b'{}')
        script = textwrap.dedent('''
            import hashlib
            import importlib.util
            import resource
            import sys
            tools, root = sys.argv[1], sys.argv[2]
            sys.path.insert(0, tools)
            spec = importlib.util.spec_from_file_location(
                'gop2_inventory_limit', tools + '/gop2_reference_inventory.py')
            inventory_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(inventory_module)
            resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
            rows = inventory_module.inventory(root)['manifests']
            expected = hashlib.sha256(b'{}').hexdigest()
            if len(rows) != 256 or any(row['byte_length'] != 2 or
                                      row['sha256'] != expected for row in rows):
                raise SystemExit('manifest snapshot count or digest mismatch')
            print(len(rows))
        ''')
        completed = subprocess.run([sys.executable, '-I', '-c', script,
                                    str(ROOT / 'tools'), str(self.root)],
                                   capture_output=True, text=True, timeout=300)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), '256')


class InventoryTests(unittest.TestCase):
    def test_reject_external_or_parent_ids(self):
        synthetic_share = '/'.join(('', '', 'example', 'share'))
        for value in ('../secret', '/secret', 'C:/secret', synthetic_share, 'a/../b',
                      'a\\b', 'a//b', 'a/./b', '', 'a\nprivate'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                module.safe_id(value)

    def test_inventory_does_not_promote_claimed_reference(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'manifest.json').write_text(json.dumps({
                'claim': 'FIELDPLUS', 'private_path': 'C:/private/host',
                'status': 'PASS', 'artifacts': []}), encoding='utf-8')
            result = module.inventory(root)
            self.assertEqual(result['gop2_manifest_candidates'], ['manifest.json'])
            self.assertEqual({r['status'] for r in result['required']}, {'MISSING'})
            self.assertNotIn('C:/private', json.dumps(result))
            self.assertEqual(result['release_gate'], 'BLOCKED')

    def test_read_only_inventory_does_not_extract_archives(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'private.zip'
            archive.write_bytes(b'not an archive')
            result = module.inventory(root)
            self.assertEqual(result['file_count'], 1)
            self.assertEqual(list(root.iterdir()), [archive])

    def test_verify_detects_bytes_length_sidecar_and_manifest_tampering(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / 'original_sdk.cfhd'
            original.write_bytes(b'synthetic test bytes')
            item = {'id': original.name, **module.digest(original)}
            module.write_new(root / (original.name + '.json'), item)
            (root / (original.name + '.sha256')).write_text(
                item['sha256'] + '  ' + original.name + '\n', encoding='ascii')
            module.write_new(root / 'manifest.json', {
                'schema': 'hypercine.gop2.manifest/1', 'artifacts': [item],
                'reference_status': 'MISSING'})
            (root / 'manifest.json.sha256').write_text(
                module.digest(root / 'manifest.json')['sha256'] + '  manifest.json\n', encoding='ascii')
            self.assertEqual(module.verify(root)['release_gate'], 'BLOCKED')
            for invalid in (b'synthetic test byteX', b'truncated'):
                original.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    module.verify(root)
            original.write_bytes(b'synthetic test bytes')
            (root / (original.name + '.json')).write_text('{}', encoding='utf-8')
            with self.assertRaises(ValueError):
                module.verify(root)

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'manifest.json'
            module.write_new(output, {'original': True})
            with self.assertRaises(FileExistsError):
                module.write_new(output, {'original': False})
            self.assertEqual(json.loads(output.read_text()), {'original': True})

    def test_reject_incomplete_or_duplicated_comparison_matrix(self):
        with self.assertRaises(ValueError):
            module.validate_comparison_shape({'compared': 112, 'comparisons': []})
        with self.assertRaises(ValueError):
            module.validate_comparison_shape({'compared': 112, 'comparisons': [
                {'frame_index': 0, 'id': 'BGRA'}] * 112})


class ManifestReadTests(unittest.TestCase):
    """Synthetic provenance documents; a reader may not load an unbounded path."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gop2-document-read-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.artifact = self.root / 'original_sdk.cfhd'
        self.artifact.write_bytes(b'synthetic provenance bytes')
        self.item = {'id': self.artifact.name, **module.digest(self.artifact)}
        module.write_new(self.root / (self.artifact.name + '.json'), self.item)
        (self.root / (self.artifact.name + '.sha256')).write_text(
            self.item['sha256'] + '  ' + self.artifact.name + '\n', encoding='ascii')
        module.write_new(self.root / 'manifest.json', {
            'schema': 'hypercine.gop2.manifest/1', 'artifacts': [self.item],
            'reference_status': 'MISSING'})
        (self.root / 'manifest.json.sha256').write_text(
            module.digest(self.root / 'manifest.json')['sha256'] + '  manifest.json\n',
            encoding='ascii')

    def document(self, name):
        return self.root / name

    def oversized(self, name, body=b'{}'):
        self.document(name).write_bytes(body + b' ' * (module.MAX_DOCUMENT_BYTES + 1 - len(body)))

    def test_oversized_manifest_refused_before_parsing(self):
        # Valid JSON: only the read budget can refuse it, not the parser.
        self.oversized('manifest.json',
                       b'{"schema":"hypercine.gop2.manifest/1","artifacts":[]}')
        with mock.patch.object(module.json, 'loads') as parse:
            with self.assertRaisesRegex(ValueError, 'read budget'):
                module.verify(self.root)
        parse.assert_not_called()

    def test_actual_document_boundary_is_inclusive(self):
        budget = module.MAX_DOCUMENT_BYTES
        self.assertEqual(budget, 4 * 1024 * 1024)
        body = json.dumps({'schema': 'hypercine.gop2.manifest/1', 'artifacts': [self.item],
                           'reference_status': 'MISSING'}).encode()
        self.assertLess(len(body), budget)
        self.document('manifest.json').write_bytes(body + b' ' * (budget - len(body)))
        self.document('manifest.json.sha256').write_text(
            module.digest(self.document('manifest.json'))['sha256'] + '  manifest.json\n',
            encoding='ascii')
        data, record = module.read_snapshot(self.root, 'manifest.json')
        self.assertEqual(record['byte_length'], budget)
        self.assertEqual(record['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(module.verify(self.root)['verified_artifacts'], 1)

    def test_oversized_artifact_sidecar_refused_before_parsing(self):
        self.oversized(self.artifact.name + '.json')
        with mock.patch.object(module.json, 'loads', wraps=json.loads) as parse:
            with self.assertRaisesRegex(ValueError, 'read budget'):
                module.verify(self.root)
        # Only the manifest was parsed; the sidecar never reached the parser.
        self.assertEqual(parse.call_count, 1)

    def test_oversized_artifact_sha256_refused_before_comparison(self):
        self.document(self.artifact.name + '.sha256').write_bytes(
            b'0' * module.MAX_SHA256_BYTES + b'\n')
        with self.assertRaisesRegex(ValueError, 'read budget'):
            module.verify(self.root)

    def test_growth_after_the_admission_check_refused_before_parsing(self):
        payload = self.document('manifest.json').read_bytes()

        def grow():
            with self.document('manifest.json').open('ab') as writer:
                writer.write(b' ' * 100)
        with probe_reads('manifest.json', before_first=grow) as probes, \
                mock.patch.object(module.json, 'loads') as parse:
            with self.assertRaisesRegex(ValueError, 'grew beyond'):
                module.verify(self.root)
        parse.assert_not_called()
        self.assertEqual(probes[0].returned, len(payload) + 1)

    def test_provenance_document_is_read_once_through_the_pinned_chain(self):
        unbounded = []
        original_open = io.open
        original_file = module.Directory.file

        def counted_open(file, mode='r', *args, **kwargs):
            # os.fdopen also routes through io.open, but by descriptor.
            if isinstance(file, (str, bytes, os.PathLike)):
                if Path(os.fsdecode(file)).name == 'manifest.json' and 'r' in mode:
                    unbounded.append(mode)
            return original_open(file, mode, *args, **kwargs)

        read_once = []

        @contextlib.contextmanager
        def counted_file(directory, filename, create=False):
            if filename == 'manifest.json' and not create:
                read_once.append(filename)
            with original_file(directory, filename, create=create) as stream:
                yield stream

        with mock.patch('io.open', counted_open), \
                mock.patch.object(module.Directory, 'file', counted_file):
            module.verify(self.root)
        self.assertEqual(unbounded, [])
        self.assertEqual(read_once, ['manifest.json'])

    def test_symlinked_provenance_document_is_rejected(self):
        target = self.root / 'unowned-manifest.json'
        target.write_bytes(self.document('manifest.json').read_bytes())
        linked = self.document('manifest.json')
        linked.unlink()
        try:
            linked.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('host cannot create a symlink')
        with self.assertRaises(ValueError):
            module.verify(self.root)

    def test_nonregular_provenance_document_is_rejected(self):
        self.document('manifest.json').unlink()
        self.document('manifest.json').mkdir()
        with self.assertRaises(ValueError):
            module.verify(self.root)

    def test_nested_artifact_sidecars_are_read_through_their_chain(self):
        stages = self.root / 'stages'
        stages.mkdir()
        nested = stages / 'wavelet4_ll.i16le'
        nested.write_bytes(b'synthetic nested band')
        item = {'id': 'stages/wavelet4_ll.i16le', **module.digest(nested)}
        module.write_new(stages / 'wavelet4_ll.i16le.json', item)
        (stages / 'wavelet4_ll.i16le.sha256').write_text(
            item['sha256'] + '  ' + nested.name + '\n', encoding='ascii')
        self.document('manifest.json').unlink()
        module.write_new(self.root / 'manifest.json', {
            'schema': 'hypercine.gop2.manifest/1', 'artifacts': [self.item, item],
            'reference_status': 'MISSING'})
        (self.root / 'manifest.json.sha256').write_text(
            module.digest(self.root / 'manifest.json')['sha256'] + '  manifest.json\n',
            encoding='ascii')
        self.assertEqual(module.verify(self.root)['verified_artifacts'], 2)
        (stages / 'wavelet4_ll.i16le.sha256').write_bytes(
            b'0' * module.MAX_SHA256_BYTES + b'\n')
        with self.assertRaisesRegex(ValueError, 'read budget'):
            module.verify(self.root)

    def test_oversized_observations_refused_before_parsing(self):
        self.oversized('observations.json', b'{"schema":"hypercine.gop2.observations/1"}')
        with mock.patch.object(module.json, 'loads') as parse:
            with self.assertRaisesRegex(ValueError, 'read budget'):
                module.seal(self.root, self.artifact, self.artifact)
        parse.assert_not_called()


class ComparisonFixture(unittest.TestCase):
    """A valid synthetic comparison tree, shared by the shape and read controls."""
    template_builds = 0

    @classmethod
    def setUpClass(cls):
        template = tempfile.TemporaryDirectory(prefix='gop2-comparison-template-')
        cls.addClassCleanup(template.cleanup)
        base = Path(template.name)
        cls._pristine_root = base / 'candidate'
        cls._pristine_refs = base / 'references'
        cls._pristine_root.mkdir()
        cls._pristine_refs.mkdir()
        cls._build_pristine(cls._pristine_root, cls._pristine_refs)

    @classmethod
    def _build_pristine(cls, root, refs):
        cls.template_builds += 1
        (refs / 'original_sdk.cfhd').write_bytes(b'synthetic packet')
        manifest = {'schema': 'hypercine.gop2.manifest/1', 'artifacts': [],
                    'reference_status': 'AVAILABLE', 'geometry': [1920, 1080]}
        cls.write_hashed(refs / 'manifest.json', manifest)
        comparisons = []
        for frame in (0, 1):
            labels = ['BGRA', 'YU64_clipped']
            for channel in range(3):
                labels += [f'ch{channel}_resident_band{b}' for b in range(17)
                           if not ((frame == 0 and 11 <= b <= 13) or
                                   (frame == 1 and 14 <= b <= 16))]
                labels += [f'ch{channel}_{stage}' for stage in
                           ('wavelet4_ll', 'temporal_low', 'temporal_high', f'frame{frame}_base_ll')]
            for label in labels:
                ref = (f'{"YU64" if label == "YU64_clipped" else label}_call0_frame{frame}.raw'
                       if label in ('BGRA', 'YU64_clipped') else f'stages/{label}.i16le')
                reference_path = module.under(refs, ref)
                reference_path.parent.mkdir(exist_ok=True)
                reference_path.write_bytes(ref.encode('ascii'))
                artifact = f'frame{frame}_{label}.bin'
                candidate_path = root / artifact
                candidate_path.write_bytes(reference_path.read_bytes())
                measured = module.digest(candidate_path)
                comparisons.append({'id': label, 'frame_index': frame, 'artifact': artifact,
                                    'reference_id': ref, 'actual': measured, 'expected': measured,
                                    'actual_bytes': measured['byte_length'], 'equal': True,
                                    'input_sha256': module.digest(refs / 'original_sdk.cfhd')['sha256']})
        # Include every synthetic original so the generic reference verifier
        # exercises bytes and both sidecars rather than a vacuous empty index.
        for path in sorted(p for p in refs.rglob('*') if p.is_file()
                           and p.suffix not in ('.json', '.sha256')):
            item = {'id': path.relative_to(refs).as_posix(), **module.digest(path)}
            manifest['artifacts'].append(item)
            cls.write_hashed(path.with_name(path.name + '.json'), item)
            path.with_name(path.name + '.sha256').write_text(
                item['sha256'] + '  ' + path.name + '\n', encoding='ascii')
        cls.write_hashed(refs / 'manifest.json', manifest)
        index = {'schema': 'hypercine.gop2.comparison_index/1', 'compared': 112,
                 'mismatched': 0, 'comparisons': comparisons,
                 'candidate_sha': '7ed4a82ed97598454c2680bd264dedf259e6e7dc',
                 'geometry': [1920, 1080], 'reference_status': 'AVAILABLE',
                 'reference_manifest': module.digest(refs / 'manifest.json'),
                 'input_packet': module.digest(refs / 'original_sdk.cfhd')}
        report = {'schema': 'hypercine.gop2.comparison/1', 'width': 1920, 'height': 1080,
                  'candidate_sha': index['candidate_sha'], 'compared': 112,
                  'mismatched': 0, 'comparisons': [dict(c) for c in comparisons]}
        cls.write_hashed(root / 'comparison.json', report)
        index['comparison_report'] = module.digest(root / 'comparison.json')
        cls.write_hashed(root / 'comparison_index.json', index)
        for item in index['comparisons']:
            cls.write_hashed(root / (item['artifact'] + '.json'), item)
            (root / (item['artifact'] + '.sha256')).write_text(
                item['actual']['sha256'] + '  ' + item['artifact'] + '\n', encoding='ascii')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base / 'candidate'
        self.refs = base / 'references'
        shutil.copytree(type(self)._pristine_root, self.root,
                        copy_function=shutil.copyfile)
        shutil.copytree(type(self)._pristine_refs, self.refs,
                        copy_function=shutil.copyfile)
        self.index = json.loads((self.root / 'comparison_index.json').read_text(encoding='utf-8'))
        self.report = json.loads((self.root / 'comparison.json').read_text(encoding='utf-8'))

    @staticmethod
    def write_hashed(path, value):
        path.write_text(json.dumps(value), encoding='utf-8')
        path.with_name(path.name + '.sha256').write_text(
            module.digest(path)['sha256'] + '  ' + path.name + '\n', encoding='ascii')

    def save(self):
        self.write_hashed(self.root / 'comparison.json', self.report)
        self.index['comparison_report'] = module.digest(self.root / 'comparison.json')
        self.write_hashed(self.root / 'comparison_index.json', self.index)
        # Re-seal every current row, including type-only changes, restored
        # values and newly introduced artifacts. This preserves the original
        # helper semantics while the expensive pristine template is reused.
        for item in self.index['comparisons']:
            self.write_hashed(self.root / (item['artifact'] + '.json'), item)
            (self.root / (item['artifact'] + '.sha256')).write_text(
                item['actual']['sha256'] + '  ' + item['artifact'] + '\n', encoding='ascii')

    def assert_item_sidecars(self, item):
        artifact = self.root / item['artifact']
        sidecar = artifact.with_name(artifact.name + '.json')
        self.assertTrue(sidecar.is_file(), 'missing per-artifact JSON sidecar')
        self.assertEqual(sidecar.read_text(encoding='utf-8'), json.dumps(item))
        self.assertEqual(sidecar.with_name(sidecar.name + '.sha256').read_text(encoding='ascii'),
                         module.digest(sidecar)['sha256'] + '  ' + sidecar.name + '\n')
        self.assertEqual(artifact.with_name(artifact.name + '.sha256').read_text(encoding='ascii'),
                         item['actual']['sha256'] + '  ' + artifact.name + '\n')


class ComparisonVerificationTests(ComparisonFixture):
    """Tiny synthetic files exercise integrity, never real codec qualification."""
    def test_save_reseals_restored_item(self):
        item = self.index['comparisons'][0]
        original = item['input_sha256']
        item['input_sha256'] = '0' * 64
        self.save()
        self.assert_item_sidecars(item)
        item['input_sha256'] = original
        self.save()
        self.assert_item_sidecars(item)
        self.assertEqual(module.verify_comparison(self.root, self.refs)['mismatched'], 0)

    def test_save_reseals_new_and_reintroduced_artifact(self):
        original = self.index['comparisons'][0]
        item = dict(original, artifact='new_synthetic.bin')
        artifact = self.root / item['artifact']
        artifact.write_bytes((self.root / original['artifact']).read_bytes())
        self.index['comparisons'].append(item)
        self.save()
        self.assert_item_sidecars(item)
        self.index['comparisons'].pop()
        self.save()
        # The old helper did not remove files when a row was removed. On
        # reintroduction it must re-seal even an unchanged comparison row.
        artifact.with_name(artifact.name + '.json').write_text('{}', encoding='utf-8')
        self.index['comparisons'].append(item)
        self.save()
        self.assert_item_sidecars(item)

    def test_template_builds_once_per_class_and_copies_are_private(self):
        cls = type(self)
        builds = cls.template_builds
        second = cls('test_valid_synthetic_integrity_control')
        second.setUp()
        try:
            item = self.index['comparisons'][0]
            pristine = cls._pristine_root / item['artifact']
            original = pristine.read_bytes()
            self.assertEqual((second.root / item['artifact']).read_bytes(), original)
            (self.root / item['artifact']).write_bytes(b'different synthetic bytes')
            self.assertEqual((second.root / item['artifact']).read_bytes(), original)
            self.assertEqual(pristine.read_bytes(), original)
            self.assertEqual(cls.template_builds, builds,
                             'synthetic template was rebuilt for a test')
            self.assertNotEqual(module.digest(self.root / item['artifact']), item['actual'])
            self.assertEqual(module.digest(second.root / item['artifact']), item['actual'])
        finally:
            second.doCleanups()

    def test_valid_synthetic_integrity_control(self):
        self.assertEqual(module.verify_comparison(self.root, self.refs)['mismatched'], 0)

    def test_reject_forged_equal_and_total_with_resealed_hashes(self):
        item = self.index['comparisons'][0]
        (self.root / item['artifact']).write_bytes(b'different synthetic bytes')
        item['actual'] = module.digest(self.root / item['artifact'])
        item['actual_bytes'] = item['actual']['byte_length']
        self.report['comparisons'][0].update(item)
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_honest_mismatch_remains_a_mismatch(self):
        item = self.index['comparisons'][0]
        (self.root / item['artifact']).write_bytes(b'different synthetic bytes')
        item['actual'] = module.digest(self.root / item['artifact'])
        item['actual_bytes'] = item['actual']['byte_length']
        item['equal'] = False
        self.index['mismatched'] = self.report['mismatched'] = 1
        self.report['comparisons'][0].update(item)
        self.save()
        self.assertEqual(module.verify_comparison(self.root, self.refs)['mismatched'], 1)

    def test_reject_false_mismatch_total(self):
        self.index['mismatched'] = 1
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_nonboolean_equal(self):
        item = self.index['comparisons'][0]
        item['equal'] = 1
        self.save()
        self.assert_item_sidecars(item)
        with self.assertRaisesRegex(ValueError, 'comparison result inconsistent'):
            module.verify_comparison(self.root, self.refs)
        item['equal'] = True
        self.save()
        self.assert_item_sidecars(item)
        self.assertEqual(module.verify_comparison(self.root, self.refs)['mismatched'], 0)

    def test_reject_changed_available_manifest(self):
        manifest = json.loads((self.refs / 'manifest.json').read_text())
        manifest['note'] = 'new synthetic provenance'
        self.write_hashed(self.refs / 'manifest.json', manifest)
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_wrong_stage_reference_mapping(self):
        item = self.index['comparisons'][2]
        replacement = 'stages/synthetic_other.i16le'
        (self.refs / replacement).write_bytes((self.refs / item['reference_id']).read_bytes())
        item['reference_id'] = replacement
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_wrong_candidate_identity(self):
        self.index['candidate_sha'] = '0' * 40
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_changed_reference_manifest(self):
        manifest = json.loads((self.refs / 'manifest.json').read_text())
        manifest['reference_status'] = 'UNSTABLE_REFERENCE'
        self.write_hashed(self.refs / 'manifest.json', manifest)
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_stale_per_artifact_packet_identity(self):
        self.index['comparisons'][0]['input_sha256'] = '0' * 64
        self.report['comparisons'][0]['input_sha256'] = '0' * 64
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_float_geometry(self):
        self.index['geometry'] = [1920.0, 1080.0]
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_wrong_geometry(self):
        self.index['geometry'] = [3840, 2160]
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_report_index_disagreement(self):
        self.report['comparisons'][0]['equal'] = False
        self.report['mismatched'] = 1
        self.save()
        with self.assertRaises(ValueError):
            module.verify_comparison(self.root, self.refs)

    def test_reject_boolean_frame_identity(self):
        item = self.index['comparisons'][0]
        item['frame_index'] = False
        self.save()
        self.assert_item_sidecars(item)
        with self.assertRaisesRegex(ValueError, 'invalid comparison identity types'):
            module.verify_comparison(self.root, self.refs)
        item['frame_index'] = 0
        self.save()
        self.assert_item_sidecars(item)
        self.assertEqual(module.verify_comparison(self.root, self.refs)['mismatched'], 0)


class ComparisonReadTests(ComparisonFixture):
    """The comparison readers are bounded too; synthetic data is not a codec."""
    def test_oversized_comparison_report_refused_before_parsing(self):
        marker = b'unparsed-comparison-report'
        (self.root / 'comparison.json').write_bytes(
            b'{"marker":"' + marker + b'"}' + b' ' * module.MAX_DOCUMENT_BYTES)
        with mock.patch.object(module.json, 'loads', wraps=json.loads) as parse:
            with self.assertRaisesRegex(ValueError, 'read budget'):
                module.verify_comparison(self.root, self.refs)
        parsed = b''.join(argument if isinstance(argument, bytes) else str(argument).encode()
                          for call in parse.call_args_list
                          for argument in call.args[:1])
        self.assertNotIn(marker, parsed)

    def test_oversized_comparison_index_refused_before_parsing(self):
        (self.root / 'comparison_index.json').write_bytes(
            b'{}' + b' ' * module.MAX_DOCUMENT_BYTES)
        with self.assertRaisesRegex(ValueError, 'read budget'):
            module.verify_comparison(self.root, self.refs)

    def test_oversized_comparison_index_sha256_refused_before_comparison(self):
        (self.root / 'comparison_index.json.sha256').write_bytes(
            b'0' * module.MAX_SHA256_BYTES + b'\n')
        with self.assertRaisesRegex(ValueError, 'read budget'):
            module.verify_comparison(self.root, self.refs)

    def test_oversized_comparison_sidecar_refused_before_parsing(self):
        item = self.index['comparisons'][0]
        path = self.root / (item['artifact'] + '.json')
        path.write_bytes(b'{}' + b' ' * module.MAX_DOCUMENT_BYTES)
        with self.assertRaisesRegex(ValueError, 'read budget'):
            module.verify_comparison(self.root, self.refs)


if __name__ == '__main__':
    unittest.main()
