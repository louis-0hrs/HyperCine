# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Synthetic only: bounded deterministic artifact-walk controls, no reference materials."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools' / 'vc5_artifact_scan.py'
INSPECTOR_TOOL = ROOT / 'tools' / 'vc5_inspect.py'
PACKET_TOOL = ROOT / 'tools' / 'vc5_synthetic_packet.py'
spec = importlib.util.spec_from_file_location('vc5_artifact_scan', TOOL)
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)
spec = importlib.util.spec_from_file_location('vc5_synthetic_packet', PACKET_TOOL)
packets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packets)
LEGACY = bytes.fromhex('00010009') + bytes(12)
SYNTHETIC = packets.packet()
UNKNOWN = b'NOPE' + bytes(12)


def context():
    return {'claim': 'vc5', 'acceptance_claim': 'encoder', 'parts': [1, 3],
            'build_parts': [1, 3], 'runtime_parts': [1, 3],
            'source': {'commit': 'a'*40, 'tree': 'b'*40, 'dirty': True,
                       'build_sha256': 'c'*64, 'executable_sha256': 'd'*64},
            'decoder': {'state': 'completed', 'qualified': True,
                        'executable_sha256': 'e'*64, 'version_id': 'synthetic-1',
                        'configuration_sha256': 'f'*64, 'warnings': 0,
                        'errors': 0, 'exit_code': 0, 'pixel_format': 'rg48',
                        'output_sha256': '1'*64, 'materials_available': True,
                        'inventory_complete': True, 'pixels_equal': True}}


def symlinks_available():
    try:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'target'
            target.write_bytes(b'x')
            os.symlink(target, Path(directory) / 'link')
        return True
    except (OSError, NotImplementedError):
        return False


def newline_paths_available():
    try:
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'line1\nline2').write_bytes(b'x')
        return True
    except OSError:
        return False


class ArtifactScanTests(unittest.TestCase):
    def scan(self, root):
        return s.scan_artifacts(str(root), context())

    def row_for(self, data, claim='vc5'):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'artifact.cfhd').write_bytes(data)
            c = context()
            c['claim'] = claim
            return s.scan_artifacts(str(root), c)['artifacts'][0]

    def test_legacy_bytes_under_vc5_claim_fail(self):
        row = self.row_for(LEGACY, 'vc5')
        self.assertEqual(row['dialect'], 'legacy-cfhd')
        self.assertEqual(row['claim'], 'vc5')
        self.assertEqual(row['acceptance_claim'], 'encoder')
        self.assertEqual(row['syntax'], {'status': 'FAIL',
                                         'reason': 'DIALECT_CLAIM_MISMATCH'})
        self.assertEqual((row['verdict'], row['reason']),
                         ('FAIL', 'DIALECT_CLAIM_MISMATCH'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'artifact.cfhd').write_bytes(LEGACY)
            c = context()
            c['dialect'] = 'legacy-cfhd'
            with self.assertRaisesRegex(s.Refusal, '^CONTEXT_FIELDS$'):
                s.scan_artifacts(str(root), c)

    def test_legacy_claim_not_applicable(self):
        for claim in ('legacy-cfhd', 'identify'):
            with self.subTest(claim=claim):
                row = self.row_for(LEGACY, claim)
                self.assertEqual(row['dialect'], 'legacy-cfhd')
                self.assertEqual(row['claim'], claim)
                self.assertEqual(row['syntax'], {'status': 'NOT_APPLICABLE',
                                                 'reason': 'LEGACY_FRAMING_ONLY'})
                self.assertEqual(row['verdict'], 'NOT_APPLICABLE')
                self.assertEqual(row['reason'], 'LEGACY_DIALECT_NO_VC5_CLAIM')

    def test_synthetic_vc5_stays_unqualified(self):
        row = self.row_for(SYNTHETIC, 'vc5')
        self.assertEqual(row['dialect'], 'vc5')
        self.assertEqual(row['claim'], 'vc5')
        self.assertEqual(row['syntax'], {'status': 'PASS',
                                         'reason': 'PARTIAL_STRUCTURE_ONLY'})
        self.assertEqual((row['verdict'], row['reason']),
                         ('UNQUALIFIED', 'RECORDED_EXTERNAL_ASSERTION_NOT_REPLAYED'))
        self.assertNotEqual(row['verdict'], 'PASS')

    def test_unknown_framing_fails(self):
        row = self.row_for(UNKNOWN, 'vc5')
        self.assertEqual(row['dialect'], 'unknown')
        self.assertEqual(row['syntax'], {'status': 'FAIL',
                                         'reason': 'UNKNOWN_FRAMING'})
        self.assertEqual((row['verdict'], row['reason']),
                         ('FAIL', 'UNKNOWN_FRAMING'))

    def fdopen_spy(self):
        calls = []
        real = os.fdopen

        def spy(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)

        return calls, mock.patch.object(os, 'fdopen', side_effect=spy)

    def test_two_regular_files_produce_two_rows(self):
        sentinel = 'DO_NOT_ECHO_PRIVATE_SENTINEL'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ('z_' + sentinel)).write_bytes(b'SECOND')
            (root / 'a_first').write_bytes(b'FIRST')
            report = self.scan(root)
            rows = report['artifacts']
            self.assertEqual([row['ordinal'] for row in rows], [1, 2])
            self.assertEqual([row['bytes'] for row in rows], [5, 6])
            self.assertEqual([row['sha256'] for row in rows],
                             [hashlib.sha256(b'FIRST').hexdigest(),
                              hashlib.sha256(b'SECOND').hexdigest()])
            encoded = json.dumps(report, sort_keys=True, separators=(',', ':'))
            self.assertNotIn(sentinel, encoded)
            self.assertNotIn(str(root), encoded)
            with mock.patch.object(s, 'MAX_ARTIFACTS', 2):
                self.assertEqual(len(self.scan(root)['artifacts']), 2)

    def test_empty_tree_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(s.Refusal, '^EMPTY_TREE$'):
                self.scan(directory)

    def test_nonregular_and_symlink_entries_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'sub').mkdir()
            with self.assertRaisesRegex(s.Refusal, '^NONREGULAR_ENTRY$'):
                self.scan(root)
        if symlinks_available():
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                target = root / 'target'
                target.write_bytes(b'x')
                os.symlink(target, root / 'link')
                with self.assertRaisesRegex(s.Refusal, '^SYMLINK_ENTRY$'):
                    self.scan(root)

    def test_root_unavailable_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(s.Refusal, '^ROOT_UNAVAILABLE$'):
                self.scan(root / 'missing')
            file_root = root / 'file-root'
            file_root.write_bytes(b'x')
            with self.assertRaisesRegex(s.Refusal, '^ROOT_UNAVAILABLE$'):
                self.scan(file_root)
            if symlinks_available():
                target = root / 'target'
                target.mkdir()
                (target / 'a').write_bytes(b'x')
                link = root / 'link-root'
                os.symlink(target, link, target_is_directory=True)
                with self.assertRaisesRegex(s.Refusal, '^ROOT_UNAVAILABLE$'):
                    self.scan(link)

    def test_entry_unavailable_for_lstat_open_and_read_failures(self):
        sentinel = 'DO_NOT_ECHO_PRIVATE_SENTINEL'
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            root = temp / 'root'
            root.mkdir()
            entry = root / sentinel
            entry.write_bytes(b'DATA')
            real_lstat = os.lstat
            calls = []

            def lstat_fail(path):
                calls.append(path)
                if len(calls) == 1:
                    return real_lstat(path)
                raise PermissionError(13, 'denied')

            with mock.patch.object(s.os, 'lstat', side_effect=lstat_fail):
                with self.assertRaisesRegex(s.Refusal,
                                            '^ENTRY_UNAVAILABLE$') as caught:
                    self.scan(root)
            self.assertNotIn(sentinel, str(caught.exception))
            self.assertNotIn(str(temp), str(caught.exception))
            with mock.patch.object(s.os, 'open',
                                   side_effect=PermissionError(13, 'locked')):
                with self.assertRaisesRegex(s.Refusal,
                                            '^ENTRY_UNAVAILABLE$') as caught:
                    self.scan(root)
            self.assertNotIn(sentinel, str(caught.exception))
            descriptors = []
            real_open = os.open

            def open_spy(path, flags, *args, **kwargs):
                descriptor = real_open(path, flags, *args, **kwargs)
                descriptors.append(descriptor)
                return descriptor

            class ReadFails:
                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def read(self, limit):
                    raise PermissionError(13, 'read denied')

            with mock.patch.object(s.os, 'open', side_effect=open_spy), \
                    mock.patch.object(os, 'fdopen',
                                      side_effect=lambda *a, **k: ReadFails()):
                with self.assertRaisesRegex(s.Refusal,
                                            '^ENTRY_UNAVAILABLE$'):
                    self.scan(root)
            self.assertEqual(len(descriptors), 1)
            with self.assertRaises(OSError):
                os.fstat(descriptors[0])
            context_file = temp / 'context'
            context_file.write_text(json.dumps(context()))
            output = io.StringIO()

            def fail_entry(path, flags, *args, **kwargs):
                if os.path.abspath(os.fspath(path)) == os.path.abspath(str(entry)):
                    raise PermissionError(13, 'locked')
                return real_open(path, flags, *args, **kwargs)

            with contextlib.redirect_stdout(output), \
                    mock.patch.object(s.os, 'open', side_effect=fail_entry):
                code = s.main(['--root', str(root), '--context', str(context_file)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()),
                             {'error': 'SCAN_REFUSED'})
            self.assertNotIn(sentinel, output.getvalue())
            self.assertNotIn(str(temp), output.getvalue())

    def test_device_root_and_directory_context_refused_portably(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            (root / 'a').write_bytes(b'x')
            context_file = temp / 'context'
            context_file.write_text(json.dumps(context()))
            sub = temp / 'sub'
            sub.mkdir()
            with self.assertRaisesRegex(s.Refusal, '^ROOT_UNAVAILABLE$'):
                self.scan(os.devnull)
            if os.name == 'nt':
                for device in ('NUL', 'CON'):
                    with self.subTest(device=device):
                        with self.assertRaisesRegex(s.Refusal, '^ROOT_UNAVAILABLE$'):
                            self.scan(device)
            for argv in (['--root', os.devnull, '--context', str(context_file)],
                         ['--root', str(root), '--context', str(sub)]):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = s.main(argv)
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(output.getvalue()),
                                 {'error': 'SCAN_REFUSED'})
                self.assertNotIn(str(temp), output.getvalue())

    def test_windows_junction_admission_is_explicit(self):
        if os.name != 'nt':
            return
        try:
            import _winapi
            create_junction = _winapi.CreateJunction
        except (ImportError, AttributeError):
            return
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            target = temp / 'target'
            target.mkdir()
            (target / 'a').write_bytes(LEGACY)
            junction = temp / 'junction'
            try:
                create_junction(str(target), str(junction))
            except OSError:
                return
            info = os.lstat(junction)
            self.assertTrue(stat.S_ISDIR(info.st_mode))
            self.assertFalse(stat.S_ISLNK(info.st_mode))
            self.assertEqual(self.scan(junction), self.scan(target))
            entry_root = temp / 'entry-root'
            entry_root.mkdir()
            create_junction(str(target), str(entry_root / 'j'))
            with self.assertRaisesRegex(s.Refusal, '^NONREGULAR_ENTRY$'):
                self.scan(entry_root)

    def test_scan_budgets_refuse_before_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a').write_bytes(b'1')
            (root / 'b').write_bytes(b'2')
            calls, patch = self.fdopen_spy()
            with patch, mock.patch.object(s, 'MAX_ARTIFACTS', 1):
                with self.assertRaisesRegex(s.Refusal, '^ARTIFACT_BUDGET$'):
                    self.scan(root)
            self.assertEqual(calls, [])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a').write_bytes(b'1')
            calls, patch = self.fdopen_spy()
            with patch, mock.patch.object(s, 'MAX_PATH_BYTES', 1):
                with self.assertRaisesRegex(s.Refusal, '^PATH_BUDGET$'):
                    self.scan(root)
            self.assertEqual(calls, [])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a').write_bytes(b'12345')
            calls, patch = self.fdopen_spy()
            with patch, mock.patch.object(s, 'MAX_FILE_BYTES', 4):
                with self.assertRaisesRegex(s.Refusal, '^INPUT_BUDGET$'):
                    self.scan(root)
            self.assertEqual(calls, [])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a').write_bytes(b'123')
            (root / 'b').write_bytes(b'456')
            calls, patch = self.fdopen_spy()
            with patch, mock.patch.object(s, 'MAX_TOTAL_BYTES', 5):
                with self.assertRaisesRegex(s.Refusal, '^TOTAL_BUDGET$'):
                    self.scan(root)
            self.assertEqual(len(calls), 1)

    def test_bounded_enumeration_stops_at_sentinel(self):
        class InstrumentedIterator:
            def __init__(self, names, limit):
                self._pending = list(names)
                self._limit = limit
                self.requests = 0
                self.consumed = 0
                self.closed = False

            def __iter__(self):
                return self

            def __next__(self):
                self.requests += 1
                if self.requests > self._limit:
                    raise AssertionError('iterator requested past the sentinel')
                if not self._pending:
                    raise StopIteration
                self.consumed += 1
                return types.SimpleNamespace(name=self._pending.pop(0))

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('d', 'b', 'a', 'c'):
                (root / name).write_bytes(b'x')
            iterator = InstrumentedIterator(['d', 'b', 'a', 'c'], 3)
            opens = []
            real_open = os.open

            def open_spy(path, flags, *args, **kwargs):
                opens.append(path)
                return real_open(path, flags, *args, **kwargs)

            with mock.patch.object(s.os, 'scandir', return_value=iterator), \
                    mock.patch.object(s.os, 'open', side_effect=open_spy), \
                    mock.patch.object(s, 'MAX_ARTIFACTS', 2):
                with self.assertRaisesRegex(s.Refusal, '^ARTIFACT_BUDGET$'):
                    self.scan(root)
            self.assertEqual(iterator.requests, 3)
            self.assertEqual(iterator.consumed, 3)
            self.assertTrue(iterator.closed)
            self.assertEqual(opens, [])

    def test_bounded_enumeration_admitted_order_and_close(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('z', 'a', 'm'):
                (root / name).write_bytes(name.encode())
            seen = []
            spies = []
            real_scandir = os.scandir

            def scandir_spy(path):
                real = real_scandir(path)

                class Spy:
                    def __init__(self):
                        self.closed = False

                    def __iter__(self):
                        return self

                    def __next__(self):
                        entry = next(real)
                        seen.append(entry.name)
                        return entry

                    def close(self):
                        self.closed = True
                        real.close()

                spy = Spy()
                spies.append(spy)
                return spy

            with mock.patch.object(s.os, 'scandir', side_effect=scandir_spy), \
                    mock.patch.object(s, 'MAX_ARTIFACTS', 3):
                report = self.scan(root)
            self.assertEqual(len(seen), 3)
            self.assertEqual(sorted(seen), ['a', 'm', 'z'])
            self.assertEqual([row['ordinal'] for row in report['artifacts']],
                             [1, 2, 3])
            self.assertEqual([row['sha256'] for row in report['artifacts']],
                             [hashlib.sha256(data).hexdigest()
                              for data in (b'a', b'm', b'z')])
            self.assertEqual(len(spies), 1)
            self.assertTrue(spies[0].closed)

    def test_bounded_enumeration_iterator_error_closes(self):
        class FailingIterator:
            def __init__(self):
                self.requests = 0
                self.closed = False

            def __iter__(self):
                return self

            def __next__(self):
                self.requests += 1
                if self.requests == 1:
                    return types.SimpleNamespace(name='a')
                raise OSError('simulated enumeration failure')

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a').write_bytes(b'x')
            iterator = FailingIterator()
            with mock.patch.object(s.os, 'scandir', return_value=iterator), \
                    mock.patch.object(s.os, 'open',
                                      side_effect=AssertionError('opened')):
                with self.assertRaisesRegex(s.Refusal, '^ROOT_UNAVAILABLE$'):
                    self.scan(root)
            self.assertEqual(iterator.requests, 2)
            self.assertTrue(iterator.closed)
            with mock.patch.object(s.os, 'scandir',
                                   side_effect=OSError('denied')):
                with self.assertRaisesRegex(s.Refusal, '^ROOT_UNAVAILABLE$'):
                    self.scan(root)

    def test_input_changed_refused(self):
        class Stream:
            def __init__(self, data):
                self.data = data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, limit):
                return self.data

        for data in (b'123', b'123456'):
            with self.subTest(bytes=len(data)):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    (root / 'a').write_bytes(b'12345')
                    with mock.patch.object(os, 'fdopen',
                                           side_effect=lambda *a, **k: Stream(data)):
                        with self.assertRaisesRegex(s.Refusal, '^INPUT_CHANGED$'):
                            self.scan(root)

    def test_cli_refusal_is_fixed_and_exit_two(self):
        sentinel = 'DO_NOT_ECHO_PRIVATE_SENTINEL'
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            (root / sentinel).write_bytes(b'x')
            context_file = temp / 'context'
            context_file.write_text(json.dumps(context()))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(context_file)])
            self.assertEqual(code, 1)
            text = output.getvalue()
            self.assertNotIn(sentinel, text)
            self.assertNotIn(str(temp), text)
            self.assertEqual(json.loads(text)['artifacts'][0]['bytes'], 1)
            empty = temp / 'empty'
            empty.mkdir()
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(empty), '--context', str(context_file)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()), {'error': 'SCAN_REFUSED'})
            bad_context = temp / 'bad-context'
            bad_context.write_text(json.dumps(dict(context(), claim=sentinel)))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(bad_context)])
            self.assertEqual(code, 2)
            self.assertNotIn(sentinel, output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--unknown', sentinel])
            self.assertEqual(code, 2)
            self.assertNotIn(sentinel, output.getvalue())

    def test_verdict_priority_and_exit_code(self):
        def rows(*verdicts):
            return [{'ordinal': index, 'dialect': 'vc5', 'verdict': verdict,
                     'reason': 'REASON_' + verdict}
                    for index, verdict in enumerate(verdicts, 1)]

        for verdicts, expected in (
                (('UNQUALIFIED', 'FAIL'), 'FAIL'),
                (('UNQUALIFIED', 'BLOCKED'), 'BLOCKED'),
                (('NOT_APPLICABLE', 'UNQUALIFIED'), 'UNQUALIFIED'),
                (('NOT_APPLICABLE',), 'NOT_APPLICABLE')):
            with self.subTest(verdicts=verdicts):
                given = rows(*verdicts)
                report = s.build_report(given)
                self.assertEqual(report['schema'], 'hypercine.vc5-artifact-scan/1')
                self.assertEqual(report['artifacts'], given)
                self.assertEqual(report['verdict'], expected)
                self.assertEqual(report['reason'], 'REASON_' + expected)
                self.assertEqual(report['counts']['artifacts'], len(given))
                for field in ('dialect', 'verdict', 'reason'):
                    observed = [row[field] for row in given]
                    self.assertEqual(report['counts'][field],
                                     {key: observed.count(key) for key in set(observed)})
        report = s.build_report(rows('PASS'))
        self.assertEqual((report['verdict'], report['reason']),
                         ('BLOCKED', 'NO_QUALIFIED_EVIDENCE'))
        self.assertNotEqual(report['verdict'], 'PASS')
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            context_file = temp / 'ctx'

            def run(payload, claim):
                c = context()
                c['claim'] = claim
                c['decoder'].update(payload)
                context_file.write_text(json.dumps(c))
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = s.main(['--root', str(root), '--context', str(context_file)])
                return code, json.loads(output.getvalue())

            (root / 'a').write_bytes(LEGACY)
            code, report = run({}, 'vc5')
            self.assertEqual(code, 1)
            self.assertEqual((report['verdict'], report['reason']),
                             ('FAIL', 'DIALECT_CLAIM_MISMATCH'))
            (root / 'a').write_bytes(SYNTHETIC)
            code, report = run({'state': 'not_run', 'exit_code': None}, 'vc5')
            self.assertEqual(code, 2)
            self.assertEqual(report['verdict'], 'BLOCKED')
            code, report = run({}, 'vc5')
            self.assertEqual(code, 3)
            self.assertEqual(report['verdict'], 'UNQUALIFIED')
            (root / 'a').write_bytes(LEGACY)
            code, report = run({}, 'legacy-cfhd')
            self.assertEqual(code, 3)
            self.assertEqual((report['verdict'], report['reason']),
                             ('NOT_APPLICABLE', 'LEGACY_DIALECT_NO_VC5_CLAIM'))
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    s.main(['--help'])
            self.assertEqual(caught.exception.code, 0)
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            (root / 'a_synthetic').write_bytes(SYNTHETIC)
            (root / 'b_legacy').write_bytes(LEGACY)
            context_file = temp / 'ctx'
            context_file.write_text(json.dumps(context()))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(context_file)])
            report = json.loads(output.getvalue())
            self.assertEqual([row['verdict'] for row in report['artifacts']],
                             ['UNQUALIFIED', 'FAIL'])
            self.assertEqual(code, 1)
            self.assertEqual((report['verdict'], report['reason']),
                             ('FAIL', 'DIALECT_CLAIM_MISMATCH'))

    def test_empty_scan_is_blocked_not_pass(self):
        report = s.build_report([])
        self.assertEqual(report['schema'], 'hypercine.vc5-artifact-scan/1')
        self.assertEqual(report['artifacts'], [])
        self.assertEqual(report['counts'],
                         {'artifacts': 0, 'dialect': {}, 'verdict': {}, 'reason': {}})
        self.assertEqual((report['verdict'], report['reason']),
                         ('BLOCKED', 'EMPTY_SCAN'))
        self.assertNotEqual(report['verdict'], 'PASS')
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            context_file = temp / 'ctx'
            context_file.write_text(json.dumps(context()))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(context_file)])
            self.assertEqual(code, 2)
            self.assertEqual(output.getvalue(), '{"error":"SCAN_REFUSED"}\n')
            self.assertEqual(json.loads(output.getvalue()),
                             {'error': 'SCAN_REFUSED'})

    def test_report_is_private_and_bounded(self):
        sentinel_name = 'DO_NOT_ECHO_FILENAME_SENTINEL'
        sentinel_content = 'DO_NOT_ECHO_CONTENT_SENTINEL'
        sentinel_version = 'DO_NOT_ECHO_DECODER_SENTINEL'
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            (root / sentinel_name).write_bytes(sentinel_content.encode())
            c = context()
            c['decoder']['version_id'] = sentinel_version
            context_file = temp / 'ctx'
            context_file.write_text(json.dumps(c))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(context_file)])
            text = output.getvalue()
            report = json.loads(text)
            compact = json.dumps(report, sort_keys=True, separators=(',', ':'))
            self.assertEqual(code, 1)
            self.assertEqual(set(report),
                             {'schema', 'artifacts', 'counts', 'verdict', 'reason'})
            self.assertEqual(text.strip(), compact)
            self.assertLessEqual(len(compact), s.MAX_REPORT)
            for marker in (sentinel_name, sentinel_content, sentinel_version,
                           str(root), str(context_file), str(temp)):
                self.assertNotIn(marker, text)
            with mock.patch.object(s, 'MAX_REPORT', 1):
                with self.assertRaisesRegex(s.Refusal, '^OUTPUT_BUDGET$'):
                    s.scan_artifacts(str(root), c)
            with mock.patch.object(s, 'MAX_REPORT', 1):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = s.main(['--root', str(root), '--context', str(context_file)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()),
                             {'error': 'SCAN_REFUSED'})
            self.assertNotIn(sentinel_name, output.getvalue())
            self.assertNotIn(str(root), output.getvalue())
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            for index in range(s.MAX_ARTIFACTS + 1):
                (root / ('f%03d' % index)).write_bytes(b'x')
            with self.assertRaisesRegex(s.Refusal, '^ARTIFACT_BUDGET$'):
                s.scan_artifacts(str(root), context())
            context_file = temp / 'ctx'
            context_file.write_text(json.dumps(context()))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(context_file)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()),
                             {'error': 'SCAN_REFUSED'})
            self.assertNotIn('artifacts', json.loads(output.getvalue()))
        if newline_paths_available():
            with tempfile.TemporaryDirectory() as directory:
                temp = Path(directory)
                root = temp / 'root\nDO_NOT_ECHO_ROOT_NEWLINE'
                root.mkdir()
                (root / 'line1\nline2').write_bytes(LEGACY)
                context_file = temp / 'ctx'
                context_file.write_text(json.dumps(context()))
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = s.main(['--root', str(root), '--context', str(context_file)])
                text = output.getvalue()
                report = json.loads(text)
                self.assertEqual(code, 1)
                self.assertEqual(report['artifacts'][0]['bytes'], len(LEGACY))
                self.assertEqual(text.strip(),
                                 json.dumps(report, sort_keys=True, separators=(',', ':')))
                self.assertEqual(text.count('\n'), 1)
                self.assertNotIn('line1', text)
                self.assertNotIn('DO_NOT_ECHO_ROOT_NEWLINE', text)
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            (root / 'a').write_bytes(LEGACY)
            deep = temp / 'deep'
            deep.write_text('[' * 2000 + ']' * 2000)
            self.assertLessEqual(deep.stat().st_size, s.MAX_CONTEXT_BYTES)
            try:
                json.loads(s.vc5_inspect.read_bounded(str(deep), s.MAX_CONTEXT_BYTES),
                           object_pairs_hook=s.vc5_inspect.unique_object)
            except RecursionError:
                pass
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(deep)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()),
                             {'error': 'SCAN_REFUSED'})
            self.assertNotIn('Traceback', output.getvalue())
            with mock.patch.object(s.json, 'loads', side_effect=RecursionError):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = s.main(['--root', str(root), '--context', str(deep)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()),
                             {'error': 'SCAN_REFUSED'})
            self.assertNotIn('Traceback', output.getvalue())

    def test_duplicate_scan_context_keys_are_refused(self):
        sentinel = 'DO_NOT_ECHO_DUPLICATE_SENTINEL'
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            root = temp / 'root'
            root.mkdir()
            (root / 'a').write_bytes(LEGACY)
            context_file = temp / 'ctx'
            context_file.write_text('{"claim":"vc5","claim":"' + sentinel + '",' +
                                    json.dumps(context())[1:])
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = s.main(['--root', str(root), '--context', str(context_file)])
            self.assertEqual(code, 2)
            self.assertEqual(output.getvalue(), '{"error":"SCAN_REFUSED"}\n')
            self.assertEqual(json.loads(output.getvalue()),
                             {'error': 'SCAN_REFUSED'})
            self.assertNotIn(sentinel, output.getvalue())
            self.assertNotIn(str(context_file), output.getvalue())
            self.assertNotIn(str(root), output.getvalue())


MUTATIONS = [
    ('root_directory',
     "require(stat.S_ISDIR(root_info.st_mode), 'ROOT_UNAVAILABLE')",
     'pass', 'test_root_unavailable_refused'),
    ('empty_tree', "require(names, 'EMPTY_TREE')",
     'pass', 'test_empty_tree_is_blocked'),
    ('artifact_budget',
     "require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('eager_enumeration',
     "        with contextlib.closing(os.scandir(root)) as iterator:\n"
     "            names = []\n"
     "            for entry in iterator:\n"
     "                names.append(entry.name)\n"
     "                require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')",
     "        names = os.listdir(root)\n"
     "        require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')",
     'test_bounded_enumeration_stops_at_sentinel'),
    ('path_budget',
     "require(len(os.fsencode(path)) <= MAX_PATH_BYTES, 'PATH_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('symlink', "require(not stat.S_ISLNK(entry_info.st_mode), 'SYMLINK_ENTRY')",
     'pass', 'test_nonregular_and_symlink_entries_refused'),
    ('regular_file', "require(stat.S_ISREG(info.st_mode), 'NONREGULAR_ENTRY')",
     'pass', 'test_nonregular_and_symlink_entries_refused'),
    ('input_budget', "require(info.st_size <= MAX_FILE_BYTES, 'INPUT_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('total_budget', "require(total + info.st_size <= MAX_TOTAL_BYTES, 'TOTAL_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('input_changed', "require(len(data) == info.st_size, 'INPUT_CHANGED')",
     'pass', 'test_input_changed_refused'),
]

INSPECTOR_MUTATIONS = [
    ('mismatch_dialect',
     "mismatch = claim != 'identify' and syntax['dialect'] != 'unknown' and claim != syntax['dialect']",
     "mismatch = claim != 'identify' and syntax['dialect'] != 'unknown' and claim != 'vc5'",
     'test_legacy_bytes_under_vc5_claim_fail'),
    ('mismatch_guard',
     "if mismatch and syntax['status'] != 'FAIL':",
     'if False:',
     'test_legacy_bytes_under_vc5_claim_fail'),
    ('syntax_pass_promotion',
     "'verdict': verdict, 'reason': next(c['reason'] for c in checks if c['status'] == verdict)",
     "'verdict': 'PASS' if syntax['status'] == 'PASS' else verdict, 'reason': 'PARTIAL_STRUCTURE_ONLY' if syntax['status'] == 'PASS' else next(c['reason'] for c in checks if c['status'] == verdict)",
     'test_synthetic_vc5_stays_unqualified'),
]


def mutation_span(source, before):
    if not before:
        raise ValueError('empty mutation target')
    matches = [match.start() for match in re.finditer(re.escape(before), source)]
    if len(matches) != 1:
        raise ValueError('mutation target must identify exactly one source site')
    return matches[0], matches[0] + len(before)


def mutate(source, before, after):
    start, end = mutation_span(source, before)
    return source[:start] + after + source[end:]


class ControlResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.unexpected_assertions = 0

    def record_assertion(self, err):
        trace = err[2]
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        allowed = {Path(__file__).resolve(), Path(unittest.case.__file__).resolve()}
        if trace is None or Path(trace.tb_frame.f_code.co_filename).resolve() not in allowed:
            self.unexpected_assertions += 1

    def addFailure(self, test, err):
        self.record_assertion(err)
        super().addFailure(test, err)

    def addSubTest(self, test, subtest, err):
        if err is not None and issubclass(err[0], test.failureException):
            self.record_assertion(err)
        super().addSubTest(test, subtest, err)


def run_control(module, name, inspector=None):
    original = globals()['s']
    target = module if module is not None else original
    prior = None
    if inspector is not None:
        prior = target.vc5_inspect
        target.vc5_inspect = inspector
    try:
        globals()['s'] = target
        result = ControlResult()
        ArtifactScanTests(name).run(result)
        return result
    finally:
        if inspector is not None:
            target.vc5_inspect = prior
        globals()['s'] = original


def require_caught(result, name):
    counts = (f'tests={result.testsRun} assertions={len(result.failures)} '
              f'errors={len(result.errors)} skips={len(result.skipped)} '
              f'unexpected_assertions={result.unexpected_assertions}')
    if (result.testsRun != 1 or result.errors or result.skipped or result.expectedFailures
            or result.unexpectedSuccesses or result.unexpected_assertions):
        raise AssertionError(name + ': invalid mutation evidence; ' + counts)
    if not result.failures:
        raise AssertionError(name + ' survived; ' + counts)


class MutationTests(unittest.TestCase):
    @staticmethod
    def module(source):
        module = types.ModuleType('mutant')
        module.__file__ = str(TOOL)
        exec(compile(source, '<in-memory-mutant>', 'exec'), module.__dict__)
        return module

    @staticmethod
    def inspector_module(source):
        module = types.ModuleType('vc5_inspect')
        module.__file__ = str(INSPECTOR_TOOL)
        exec(compile(source, '<in-memory-inspector-mutant>', 'exec'), module.__dict__)
        return module

    def test_inspector_bindings(self):
        source = INSPECTOR_TOOL.read_text()
        self.assertEqual(len({name for name, _, _, _ in INSPECTOR_MUTATIONS}),
                         len(INSPECTOR_MUTATIONS))
        for _, before, _, _ in INSPECTOR_MUTATIONS:
            mutation_span(source, before)
        for name, before, after, test in INSPECTOR_MUTATIONS:
            with self.subTest(mutation=name):
                result = run_control(s, test)
                self.assertEqual(result.testsRun, 1, name)
                self.assertFalse(result.failures or result.errors or result.skipped
                                 or result.expectedFailures or result.unexpectedSuccesses,
                                 name)
                require_caught(run_control(
                    s, test, self.inspector_module(mutate(source, before, after))), name)

    def test_backward_mutations(self):
        source = TOOL.read_text()
        self.assertEqual(len({name for name, _, _, _ in MUTATIONS}), len(MUTATIONS))
        for _, before, _, _ in MUTATIONS:
            mutation_span(source, before)
        available = symlinks_available()
        for name, before, after, test in MUTATIONS:
            with self.subTest(mutation=name):
                if name in ('symlink', 'root_directory') and not available:
                    self.skipTest('this host does not create symlinks without elevation')
                result = run_control(s, test)
                self.assertEqual(result.testsRun, 1, name)
                self.assertFalse(result.failures or result.errors or result.skipped
                                 or result.expectedFailures or result.unexpectedSuccesses,
                                 name)
                require_caught(run_control(self.module(mutate(source, before, after)), test), name)


if __name__ == '__main__':
    unittest.main()
