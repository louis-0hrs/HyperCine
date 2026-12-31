# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Exercise the manual refusal checks with fixed, small child fixtures."""

import sys
import unittest

import avi_p10_controls as controls


class NativeRefusalTests(unittest.TestCase):
    CHILD = """
import sys
sys.stdout.buffer.write(bytes.fromhex(sys.argv[2]))
sys.stderr.buffer.write(bytes.fromhex(sys.argv[1]))
sys.exit(int(sys.argv[3]))
"""

    def run_child(self, error, output=b"", status=1, expected=b"short picture"):
        command = [sys.executable, "-I", "-B", "-S", "-c", self.CHILD, error.hex(),
                   output.hex(), str(status)]
        controls.expect_refusal(command, expected)

    def test_exact_refusal(self):
        self.run_child(b"short picture" + controls.EOL)

    def test_status_is_part_of_the_result(self):
        for status in (0, 2, 77):
            with self.subTest(status=status), self.assertRaisesRegex(
                    controls.audit.compat_process.ToolFailure, "tool nonzero exit"):
                self.run_child(b"short picture" + controls.EOL, status=status)

    def test_missing_extra_or_altered_bytes(self):
        good = b"short picture" + controls.EOL
        for error in (b"", b"short picture", good + controls.EOL, b"other" + controls.EOL,
                      b"extra" + controls.EOL + good, good + b"x", b"x" * 128):
            with self.subTest(size=len(error)), self.assertRaisesRegex(
                    controls.audit.Mismatch, "unexpected native result"):
                self.run_child(error)

    def test_first_and_last_lines_alone_do_not_suffice(self):
        location = b"frame=0 plane=Y x=0 y=0 expected=12 actual=13"
        expected = location + controls.EOL + b"p10 mismatch"
        self.run_child(expected + controls.EOL, expected=expected)
        extra = location + controls.EOL + b"extra" + controls.EOL + b"p10 mismatch" + controls.EOL
        with self.assertRaisesRegex(controls.audit.Mismatch, "unexpected native result"):
            self.run_child(extra, expected=expected)

    def test_stdout_is_forbidden(self):
        with self.assertRaisesRegex(controls.audit.compat_process.ToolFailure, "tool stderr not permitted"):
            self.run_child(b"short picture" + controls.EOL, b"x")

    def test_capture_is_bounded(self):
        last = b"x" * (128 - len(controls.EOL))
        self.run_child(last + controls.EOL, expected=last)
        for size in (129, 4096):
            with self.subTest(size=size), self.assertRaisesRegex(
                    controls.audit.compat_process.ToolFailure, "tool output limit exceeded"):
                self.run_child(b"x" * size)


if __name__ == "__main__":
    unittest.main()
