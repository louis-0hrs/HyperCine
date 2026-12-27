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

VALID_DEVICE_LINE = s23.EXPECTED_DEVICE_LINE
VALID_SESSION_LINE = (
    "Vulkan session: NVIDIA A2 (vendor 0x10de, device 0x25b6, "
    "type discrete-gpu, software=0, api 1.3.277, compute family 0)"
)
VALID_BINARY_OUTPUT = "\n".join(
    (VALID_DEVICE_LINE, VALID_SESSION_LINE, s23.EXPECTED_BINARY_RESULT)
)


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

    def check_binary_failure(self, out, err="", code=0):
        with mock.patch.object(
            s23, "run_child", return_value=(code, out, err)
        ) as run_child:
            with self.assertRaises(s23.RowFailure) as failure:
                s23.check_binary(SENTINEL + "-filmscan3", {}, SENTINEL, "S0")
        self.assertEqual(
            run_child.call_args[0][0],
            [SENTINEL + "-filmscan3", "--gpu-required", "--require-a2"],
        )
        message = str(failure.exception)
        self.assertTrue(message.startswith("S0: "))
        self.assertNotIn(SENTINEL, message)
        self.assertNotIn("Traceback", message)
        return message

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

    def test_valid_binary_record_accepted(self):
        with mock.patch.object(
            s23, "run_child", return_value=(0, VALID_BINARY_OUTPUT, "")
        ) as run_child:
            device_line = s23.check_binary(
                SENTINEL + "-filmscan3", {}, SENTINEL, "S0"
            )
        self.assertEqual(device_line, VALID_DEVICE_LINE)
        self.assertEqual(
            run_child.call_args[0][0],
            [SENTINEL + "-filmscan3", "--gpu-required", "--require-a2"],
        )

    def test_missing_session_line(self):
        out = "\n".join((VALID_DEVICE_LINE, s23.EXPECTED_BINARY_RESULT))
        self.assertEqual(
            self.check_binary_failure(out),
            "S0: expected one Vulkan session line, got 0",
        )

    def test_malformed_session_line(self):
        out = "\n".join((
            VALID_DEVICE_LINE,
            "Vulkan session: NVIDIA A2",
            s23.EXPECTED_BINARY_RESULT,
        ))
        self.assertEqual(
            self.check_binary_failure(out),
            "S0: malformed session identity record",
        )

    def test_reopened_session_identity_mismatch(self):
        for session in (
            VALID_SESSION_LINE.replace("NVIDIA A2", "NVIDIA A20"),
            VALID_SESSION_LINE.replace("0x10de", "0x1002"),
            VALID_SESSION_LINE.replace("0x25b6", "0x25b7"),
            VALID_SESSION_LINE.replace("discrete-gpu", "integrated-gpu"),
            VALID_SESSION_LINE.replace("software=0", "software=1"),
        ):
            out = "\n".join((VALID_DEVICE_LINE, session, s23.EXPECTED_BINARY_RESULT))
            self.assertEqual(
                self.check_binary_failure(out),
                "S0: reopened session identity mismatch",
            )

    def test_session_must_match_discovery(self):
        discovery = VALID_DEVICE_LINE.replace("0x25b6", "0x25b7")
        with self.assertRaises(s23.RowFailure) as failure:
            s23.check_session_identity(discovery, VALID_SESSION_LINE, "S0")
        self.assertEqual(
            str(failure.exception),
            "S0: reopened session differs from discovery",
        )

    def test_contradictory_or_extra_verdicts(self):
        cases = {
            "stdout FAIL": (VALID_BINARY_OUTPUT + "\nRESULT: FAIL (extra)", ""),
            "stderr FAIL": (VALID_BINARY_OUTPUT, "RESULT: FAIL (extra)\n"),
            "duplicate PASS": (VALID_BINARY_OUTPUT + "\n" + s23.EXPECTED_BINARY_RESULT, ""),
            "differently worded second PASS": (
                VALID_BINARY_OUTPUT + "\nRESULT: PASS (second wording)", ""
            ),
            "stderr-only PASS": (
                "\n".join((VALID_DEVICE_LINE, VALID_SESSION_LINE)),
                s23.EXPECTED_BINARY_RESULT + "\n",
            ),
            "stderr duplicate PASS": (
                VALID_BINARY_OUTPUT,
                s23.EXPECTED_BINARY_RESULT + "\n",
            ),
            "single different PASS": (
                "\n".join((VALID_DEVICE_LINE, VALID_SESSION_LINE, "RESULT: PASS")),
                "",
            ),
        }
        for name, (out, err) in cases.items():
            with self.subTest(name=name):
                message = self.check_binary_failure(out, err)
                self.assertTrue(message.startswith("S0: "), message)

    def test_binary_session_failure_diagnostic_has_no_paths(self):
        vulkaninfo_out = "\n".join(
            ("deviceName = NVIDIA A2",
             "deviceName = llvmpipe (LLVM 19.1.7, 256 bits)")
        )
        vulkaninfo_err = 'Insert instance layer "VK_LAYER_MESA_device_select"\n'
        bad_binary = "\n".join((
            VALID_DEVICE_LINE,
            VALID_SESSION_LINE.replace("NVIDIA A2", "llvmpipe"),
            s23.EXPECTED_BINARY_RESULT,
        ))
        outputs = [
            (0, vulkaninfo_out, vulkaninfo_err),
            (0, bad_binary, ""),
        ]
        with mock.patch.dict(
            os.environ,
            {s23.QUALIFICATION_ENV: s23.QUALIFICATION_VALUE},
            clear=True,
        ), mock.patch.object(s23.os.path, "isfile", return_value=True), \
             mock.patch.object(s23.os, "access", return_value=True), \
             mock.patch.object(s23, "run_child", side_effect=outputs), \
             contextlib.redirect_stdout(io.StringIO()) as stdout, \
             contextlib.redirect_stderr(io.StringIO()) as stderr:
            rc = s23.main([SENTINEL + "-filmscan3", SENTINEL + "-vulkaninfo"])
        output = stdout.getvalue() + stderr.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("S23 RESULT: FAIL (", output)
        self.assertIn("reopened session identity mismatch", output)
        self.assertNotIn(SENTINEL, output)
        self.assertNotIn("Traceback", output)


if __name__ == "__main__":
    unittest.main()
