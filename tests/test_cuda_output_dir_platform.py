# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import validate_cuda_filmscan3_output_dir as gate


def stateful_sentinel_prepare():
    original = gate.v.prepare_output_dir

    def destructive(directory):
        original(directory)
        sentinel = directory / 'KEEP_PARENT'
        if sentinel.exists():
            sentinel.write_bytes(b'corrupted')

    return destructive


class PlatformPrerequisiteTests(unittest.TestCase):
    def test_windows_privilege_only(self):
        error = OSError('missing privilege')
        error.winerror = 1314
        path = Path()
        with patch.object(gate.os, 'name', 'nt'), patch.object(Path, 'symlink_to', side_effect=error):
            self.assertFalse(gate.create_directory_symlink(path, path))
        with patch.object(gate.os, 'name', 'posix'), patch.object(Path, 'symlink_to', side_effect=error):
            with self.assertRaises(OSError):
                gate.create_directory_symlink(path, path)

    def test_unrelated_errors_are_fatal(self):
        for error in (OSError('unrelated'), FileExistsError('collision'), PermissionError('denied')):
            with patch.object(Path, 'symlink_to', side_effect=error):
                with self.assertRaises(OSError):
                    gate.create_directory_symlink(Path(), Path())

    def test_unavailable_symlink_is_not_pass(self):
        with patch.object(gate, 'create_directory_symlink', return_value=False), \
             patch('sys.argv', ['output-dir-test']), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(), 77)
        self.assertIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())
        self.assertNotIn('CUDA-OUTPUT-DIR-NEGATIVE: PASS', out.getvalue())
        self.assertGreater(gate.checks, 10)

    def test_sentinel_failure_dominates_missing_privilege(self):
        with patch.object(gate, 'create_directory_symlink', return_value=False), \
             patch.object(gate.v, 'prepare_output_dir',
                          side_effect=stateful_sentinel_prepare()), \
             patch('sys.argv', ['output-dir-test']), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(), 1)
        self.assertIn('FAIL:', out.getvalue())
        self.assertNotIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())


class PortableArmTests(unittest.TestCase):
    def test_portable_arm_passes_without_creating_a_symlink(self):
        with patch.object(gate, 'create_directory_symlink',
                          side_effect=AssertionError('portable arm must not create a symlink')), \
             patch('sys.argv', ['output-dir-test', '--arm', 'portable']), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(), 0)
        self.assertIn('CUDA-OUTPUT-DIR-NEGATIVE: PASS', out.getvalue())
        self.assertNotIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())
        self.assertNotIn('symlink', out.getvalue().split('PASS', 1)[1])
        self.assertGreater(gate.checks, 15)

    def test_portable_arm_sentinel_failure_is_red(self):
        with patch.object(gate.v, 'prepare_output_dir',
                          side_effect=stateful_sentinel_prepare()), \
             patch('sys.argv', ['output-dir-test', '--arm', 'portable']), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(), 1)
        self.assertIn('FAIL: KEEP_PARENT content changed', out.getvalue())
        self.assertNotIn('CUDA-OUTPUT-DIR-NEGATIVE: PASS', out.getvalue())
        self.assertNotIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())


class SymlinkArmTests(unittest.TestCase):
    def test_symlink_arm_missing_privilege_is_explicit_blocked(self):
        with patch.object(gate, 'create_directory_symlink', return_value=False), \
             patch('sys.argv', ['output-dir-test', '--arm', 'symlink']), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(), 77)
        self.assertIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())
        self.assertNotIn('CUDA-OUTPUT-DIR-SYMLINK-NEGATIVE: PASS', out.getvalue())
        self.assertNotIn('CUDA-OUTPUT-DIR-NEGATIVE: PASS', out.getvalue())

    def test_symlink_arm_sentinel_failure_dominates_missing_privilege(self):
        with patch.object(gate, 'create_directory_symlink', return_value=False), \
             patch.object(gate.v, 'prepare_output_dir',
                          side_effect=stateful_sentinel_prepare()), \
             patch('sys.argv', ['output-dir-test', '--arm', 'symlink']), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(), 1)
        self.assertIn('FAIL: KEEP_PARENT content changed', out.getvalue())
        self.assertNotIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())

    def test_symlink_arm_requires_live_symlink_evidence(self):
        available = self._symlink_available()
        with patch('sys.argv', ['output-dir-test', '--arm', 'symlink']), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            result = gate.main()
        if available:
            self.assertEqual(result, 0)
            self.assertIn('CUDA-OUTPUT-DIR-SYMLINK-NEGATIVE: PASS', out.getvalue())
            self.assertNotIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())
        else:
            self.assertEqual(result, 77)
            self.assertIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())
            self.assertNotIn('CUDA-OUTPUT-DIR-SYMLINK-NEGATIVE: PASS', out.getvalue())

    def _symlink_available(self):
        with tempfile.TemporaryDirectory(prefix='symlink-probe-') as scratch:
            try:
                (Path(scratch) / 'probe').symlink_to(Path(scratch), target_is_directory=True)
            except OSError as error:
                if os.name == 'nt' and getattr(error, 'winerror', None) == 1314:
                    return False
                raise
        return True

    def test_symlink_arm_refusal_check_is_red_when_output_symlink_accepted(self):
        original = gate.v.prepare_output_dir

        def permissive(directory):
            if directory.is_symlink():
                return None
            original(directory)

        with patch.object(gate.v, 'prepare_output_dir', side_effect=permissive), \
             patch('sys.argv', ['output-dir-test', '--arm', 'symlink']), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            result = gate.main()
        if self._symlink_available():
            self.assertEqual(result, 1)
            self.assertIn('FAIL: prepare_output_dir accepted a symlink output directory',
                          out.getvalue())
            self.assertNotIn('CUDA-OUTPUT-DIR-SYMLINK-NEGATIVE: PASS', out.getvalue())
        else:
            self.assertEqual(result, 77)
            self.assertIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())

    def test_symlink_arm_is_red_when_output_symlink_is_replaced(self):
        original = gate.v.exclusive_work_dir

        def replaces_link(output_dir):
            work = original(output_dir)
            link = output_dir / 'outlink'
            if link.is_symlink():
                link.unlink()
                link.mkdir()
            return work

        with patch.object(gate.v, 'exclusive_work_dir', side_effect=replaces_link), \
             patch('sys.argv', ['output-dir-test', '--arm', 'symlink']), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            result = gate.main()
        if self._symlink_available():
            self.assertEqual(result, 1)
            self.assertIn('FAIL: output symlink was replaced by a real directory',
                          out.getvalue())
            self.assertNotIn('CUDA-OUTPUT-DIR-SYMLINK-NEGATIVE: PASS', out.getvalue())
        else:
            self.assertEqual(result, 77)
            self.assertIn('BLOCKED_SYMLINK_PRIVILEGE', out.getvalue())

    def test_unknown_arm_is_refused(self):
        with patch('sys.argv', ['output-dir-test', '--arm', 'bogus']), \
             contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                gate.main()
        self.assertEqual(raised.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
