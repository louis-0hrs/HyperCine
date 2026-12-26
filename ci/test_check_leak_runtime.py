#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Acceptance/refusal controls for the bounded synthetic leak-runtime gate."""

import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_leak_runtime as gate

ENVIRONMENT = {'ASAN_OPTIONS': gate.ASAN_OPTIONS}
DIAGNOSTIC = (b'ERROR: LeakSanitizer: detected memory leaks\n'
              b'SUMMARY: AddressSanitizer: 37 byte(s) leaked in 1 allocation(s).\n')


class RuntimeVerdicts(unittest.TestCase):
    def setUp(self):
        self.platform = mock.patch.object(gate.sys, 'platform', 'linux')
        self.platform.start()
        self.addCleanup(self.platform.stop)

    def runner(self, outcomes):
        return mock.Mock(side_effect=outcomes)

    def test_requires_the_actual_enabled_environment_before_compiling(self):
        for value in (None, '', 'detect_leaks=0:halt_on_error=1',
                      'detect_leaks=1:halt_on_error=0'):
            run = self.runner([])
            with self.subTest(value=value), self.assertRaisesRegex(
                    gate.RuntimeCheckError, '^asan-options-differ$'):
                gate.verify(environment={'ASAN_OPTIONS': value}, runner=run)
            run.assert_not_called()

    def test_clean_and_leak_use_one_binary_and_identical_options(self):
        run = self.runner([(0, b''), (0, b''), (1, DIAGNOSTIC)])
        report = gate.verify(environment=ENVIRONMENT, runner=run)
        self.assertEqual(report['status'], 'PASS')
        compile_call, clean_call, leak_call = run.call_args_list
        self.assertIn('-fsanitize=address', compile_call.args[0])
        self.assertEqual(compile_call.args[2], gate.COMPILE_TIMEOUT)
        self.assertEqual(clean_call.args[0][0], leak_call.args[0][0])
        self.assertEqual(leak_call.args[0][1:], ['leak'])
        for call in run.call_args_list:
            self.assertEqual(call.args[1], ENVIRONMENT)
        self.assertEqual(clean_call.args[2], gate.RUN_TIMEOUT)
        self.assertEqual(leak_call.args[2], gate.RUN_TIMEOUT)

    def test_compile_failure_cannot_run_a_stale_control(self):
        run = self.runner([(1, b'PRIVATE_COMPILE_CANARY')])
        with self.assertRaisesRegex(gate.RuntimeCheckError, '^asan-compile-failed$'):
            gate.verify(environment=ENVIRONMENT, runner=run)
        self.assertEqual(run.call_count, 1)

    def test_clean_failure_stops_before_leak_control(self):
        for clean in ((1, b''), (0, DIAGNOSTIC), (-11, b'PRIVATE_CRASH_CANARY')):
            run = self.runner([(0, b''), clean])
            with self.subTest(code=clean[0]), self.assertRaisesRegex(
                    gate.RuntimeCheckError, '^clean-control-failed$'):
                gate.verify(environment=ENVIRONMENT, runner=run)
            self.assertEqual(run.call_count, 2)

    def test_leak_requires_failure_and_the_allocation_diagnostic(self):
        for leak in ((0, DIAGNOSTIC), (1, b''), (-11, DIAGNOSTIC),
                     (1, DIAGNOSTIC.replace(b'37 byte(s)', b'38 byte(s)'))):
            run = self.runner([(0, b''), (0, b''), leak])
            with self.subTest(code=leak[0]), self.assertRaisesRegex(
                    gate.RuntimeCheckError, '^leak-control-failed$'):
                gate.verify(environment=ENVIRONMENT, runner=run)

    def test_other_platform_is_refused(self):
        with mock.patch.object(gate.sys, 'platform', 'darwin'):
            with self.assertRaisesRegex(gate.RuntimeCheckError, '^linux-runtime-required$'):
                gate.verify(environment=ENVIRONMENT)

    def test_main_sanitizes_filesystem_diagnostics(self):
        output = io.StringIO()
        with mock.patch.object(gate, 'verify', side_effect=OSError('PRIVATE_PATH_CANARY')):
            with contextlib.redirect_stderr(output):
                self.assertEqual(gate.main([]), 1)
        self.assertEqual(output.getvalue(),
                         'LeakSanitizer runtime control: FAIL (fixture-unavailable)\n')


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux pipe capture gate')
class BoundedCapture(unittest.TestCase):
    def run_python(self, source, timeout=5):
        return gate.run_bounded([sys.executable, '-c', source], dict(os.environ), timeout)

    def test_captures_exit_code_and_both_streams(self):
        code, output = self.run_python(
            "import os; os.write(1,b'out'); os.write(2,b'err'); raise SystemExit(7)")
        self.assertEqual(code, 7)
        self.assertEqual(output, b'outerr')

    def test_refuses_output_beyond_the_capture_bound(self):
        with self.assertRaisesRegex(gate.RuntimeCheckError, '^tool-output-limit$'):
            self.run_python("import os; os.write(1, b'x' * 131072)")

    def test_timeout_is_a_fixed_refusal(self):
        with self.assertRaisesRegex(gate.RuntimeCheckError, '^tool-timeout$'):
            self.run_python('import time; time.sleep(10)', timeout=0.1)

    def test_launch_error_does_not_expose_the_path(self):
        with self.assertRaisesRegex(gate.RuntimeCheckError, '^tool-unavailable$'):
            gate.run_bounded(['MISSING_PRIVATE_TOOL_CANARY'], dict(os.environ), 1)


if __name__ == '__main__':
    unittest.main()
