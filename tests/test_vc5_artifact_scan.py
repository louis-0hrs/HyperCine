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
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools' / 'vc5_artifact_scan.py'
spec = importlib.util.spec_from_file_location('vc5_artifact_scan', TOOL)
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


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


class ArtifactScanTests(unittest.TestCase):
    def scan(self, root):
        return s.scan_artifacts(str(root), context())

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
            self.assertEqual(code, 0)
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


MUTATIONS = [
    ('root_directory',
     "require(stat.S_ISDIR(root_info.st_mode), 'ROOT_UNAVAILABLE')",
     'pass', 'test_root_unavailable_refused'),
    ('empty_tree', "require(names, 'EMPTY_TREE')",
     'pass', 'test_empty_tree_is_blocked'),
    ('artifact_budget',
     "require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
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


def run_control(module, name):
    original = globals()['s']
    try:
        globals()['s'] = module
        result = ControlResult()
        ArtifactScanTests(name).run(result)
        return result
    finally:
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
