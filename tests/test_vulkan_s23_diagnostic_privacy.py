# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""CPU-only S23 failure diagnostics. Run with Python in normal and -O mode."""

import contextlib
import errno
import io
import os
import unittest
from unittest import mock

import test_vulkan_implicit_layer_enable_environment as s23

SENTINEL = "S23_PRIVATE_SENTINEL"


class DiagnosticPrivacy(unittest.TestCase):
    def run_failure(self, diagnostic, qualified=True):
        value = s23.QUALIFICATION_VALUE if qualified else SENTINEL
        with mock.patch.dict(os.environ, {s23.QUALIFICATION_ENV: value}, clear=True), \
             mock.patch.object(s23.os.path, "isfile", return_value=True), \
             mock.patch.object(s23.os, "access", return_value=True), \
             contextlib.redirect_stdout(io.StringIO()) as stdout, \
             contextlib.redirect_stderr(io.StringIO()) as stderr:
            rc = s23.main([SENTINEL + "-filmscan3", SENTINEL + "-vulkaninfo"])
        output = stdout.getvalue() + stderr.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn(f"S23 RESULT: FAIL ({diagnostic})", output)
        self.assertNotIn(SENTINEL, output)
        self.assertNotIn("Traceback", output)

    def setUp(self):
        popen = mock.patch.object(s23.subprocess, "Popen",
                                  side_effect=AssertionError("unexpected subprocess"))
        self.popen = popen.start()
        self.addCleanup(popen.stop)

    def test_invalid_args_do_not_echo_argument(self):
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as failure:
                s23.main(["filmscan3", "vulkaninfo", SENTINEL])
        self.assertEqual(failure.exception.code, 2)
        self.assertEqual(stderr.getvalue(), "S23 RESULT: FAIL (invalid command arguments)\n")
        self.popen.assert_not_called()

    def test_bad_qualification(self):
        self.run_failure("qualification: required environment value missing or incorrect",
                         qualified=False)
        self.popen.assert_not_called()

    def test_spawn_permission(self):
        self.popen.side_effect = PermissionError(errno.EACCES, SENTINEL, SENTINEL)
        self.run_failure("S0 vulkaninfo: spawn failed errno=13")
        self.popen.assert_called_once()

    def test_temporary_directory_failure(self):
        failure = OSError(errno.ENOSPC, SENTINEL, SENTINEL)
        with mock.patch.object(s23.tempfile, "TemporaryDirectory", side_effect=failure):
            self.run_failure("temporary directory creation failed errno=28")
        self.popen.assert_not_called()

    def test_matrix_directory_failure(self):
        directory = contextlib.nullcontext(SENTINEL)
        failure = OSError(errno.ENOSPC, SENTINEL, SENTINEL)
        with mock.patch.object(s23.tempfile, "TemporaryDirectory", return_value=directory), \
             mock.patch.object(s23.os, "mkdir", side_effect=failure):
            self.run_failure("matrix directory creation failed errno=28")
        self.popen.assert_not_called()

    def test_child_environment_mismatch(self):
        check = s23.check_child_environment

        def with_mismatch(env, expected, label):
            if label == "S0":
                env = dict(env, VK_IMPLICIT_LAYER_PATH=SENTINEL)
            check(env, expected, label)

        with mock.patch.object(s23, "check_child_environment", side_effect=with_mismatch):
            self.run_failure("S0: child environment mismatch")
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
