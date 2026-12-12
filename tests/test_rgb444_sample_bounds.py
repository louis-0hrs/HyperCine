#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""The frozen RGB444 sample is read at an admitted extent (issue #364).

Both RGB444 tools read the `--avi` container through one bounded read from an
opened parent directory, and every failed admission takes one fixed refusal.
These controls are synthetic; the frozen sample is used once, as the positive
control that it still reads at its pinned digest.
"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))
import rgb444_p12_prescale_audit as audit  # noqa: E402
import rgb444_prescale_probe as probe  # noqa: E402

# One fixed refusal for an inadmissible sample. The audit entry point prefixes
# its own `SystemExit` marker; the probe writes the message alone.
REFUSAL = "the sample could not be read within its admitted extent"

# (module name, read_sample) for each wrapper independently.
WRAPPERS = (
    ("rgb444_p12_prescale_audit", audit.read_sample),
    ("rgb444_prescale_probe", probe.read_sample),
)

# (entry point, the exact stderr it must print) for each command line.
ENTRYPOINTS = (
    ("rgb444_p12_prescale_audit.py", "FAIL: " + REFUSAL),
    ("rgb444_prescale_probe.py", REFUSAL),
)

INADMISSIBLE_CASES = ("missing", "empty", "over budget", "directory")

# Each command line below starts one child process: one per inadmissible case,
# one symlink child and one writer-less FIFO child per entry point. CTest gives
# the whole module one deadline, so the children's worst case must stay below
# it; a child that hangs is a RED control, not a slow pass.
CHILD_TIMEOUT = 12
CHILD_CALLS = len(ENTRYPOINTS) * (len(INADMISSIBLE_CASES) + 2)


def module_timeout():
    """Read the CTest deadline that governs this module's two registrations."""
    source = (REPO / "CMakeLists.txt").read_text(encoding="utf-8")
    match = re.search(
        r"set_tests_properties\(rgb444_sample_read_bounds\b[^)]*TIMEOUT\s+(\d+)\)",
        source, re.DOTALL)
    if match is None:
        raise AssertionError("this module's CTest TIMEOUT is not declared in CMakeLists.txt")
    return int(match.group(1))


class SampleBoundsControls(unittest.TestCase):
    def test_within_budget_returns_the_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.avi"
            payload = bytes(range(256)) * 16
            sample.write_bytes(payload)
            for name, read_sample in WRAPPERS:
                with self.subTest(tool=name):
                    self.assertEqual(read_sample(sample), payload)

    def test_over_budget_is_refused_before_it_is_buffered(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.avi"
            with open(sample, "wb") as stream:
                stream.truncate(audit.MAX_SAMPLE_BYTES + 1)
            for name, read_sample in WRAPPERS:
                with self.subTest(tool=name):
                    tracemalloc.start()
                    try:
                        with self.assertRaises((OSError, ValueError)):
                            read_sample(sample)
                        peak = tracemalloc.get_traced_memory()[1]
                    finally:
                        tracemalloc.stop()
                    # A whole-file read of the sparse sample would allocate its extent.
                    self.assertLess(peak, 1024 * 1024)

    def test_empty_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.avi"
            sample.write_bytes(b"")
            for name, read_sample in WRAPPERS:
                with self.subTest(tool=name):
                    with self.assertRaises((OSError, ValueError)):
                        read_sample(sample)

    def test_directory_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, read_sample in WRAPPERS:
                with self.subTest(tool=name):
                    with self.assertRaises((OSError, ValueError)):
                        read_sample(Path(tmp))

    def test_missing_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.avi"
            for name, read_sample in WRAPPERS:
                with self.subTest(tool=name):
                    with self.assertRaises((OSError, ValueError)):
                        read_sample(missing)

    def test_symlink_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.avi"
            target.write_bytes(b"RIFF")
            link = Path(tmp) / "sample.avi"
            try:
                os.symlink(target, link)
            except (OSError, NotImplementedError):
                self.skipTest("this host does not create symlinks without elevation")
            for name, read_sample in WRAPPERS:
                with self.subTest(tool=name):
                    with self.assertRaises((OSError, ValueError)):
                        read_sample(link)

    def run_tool(self, tool, sample):
        return subprocess.run(
            [sys.executable, "-B", str(TOOLS / tool), "--avi", str(sample)],
            capture_output=True, timeout=CHILD_TIMEOUT)

    def assert_fixed_refusal(self, tool, expected, sample):
        result = self.run_tool(tool, sample)
        self.assertNotEqual(result.returncode, 0, tool)
        output = (result.stdout + result.stderr).decode("utf-8", "replace")
        self.assertNotIn(str(sample), output, tool)
        self.assertNotIn("Traceback", output, tool)
        self.assertEqual(result.stderr.decode("utf-8", "replace").strip(), expected,
                         f"{tool} did not print the fixed refusal")

    def test_each_entrypoint_refuses_inadmissible_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "missing.avi"
            empty = root / "empty.avi"
            empty.write_bytes(b"")
            big = root / "big.avi"
            with open(big, "wb") as stream:
                stream.truncate(probe.MAX_SAMPLE_BYTES + 1)
            directory = root / "a-directory"
            directory.mkdir()
            cases = {"missing": missing, "empty": empty,
                     "over budget": big, "directory": directory}
            self.assertEqual(tuple(cases), INADMISSIBLE_CASES)
            for case, sample in cases.items():
                for tool, expected in ENTRYPOINTS:
                    with self.subTest(case=case, tool=tool):
                        self.assert_fixed_refusal(tool, expected, sample)

    def test_each_entrypoint_refuses_a_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.avi"
            target.write_bytes(b"RIFF")
            link = Path(tmp) / "sample.avi"
            try:
                os.symlink(target, link)
            except (OSError, NotImplementedError):
                self.skipTest("this host does not create symlinks without elevation")
            for tool, expected in ENTRYPOINTS:
                with self.subTest(tool=tool):
                    self.assert_fixed_refusal(tool, expected, link)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO control")
    def test_fifo_is_refused_without_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "sample.avi"
            os.mkfifo(fifo)
            for tool, expected in ENTRYPOINTS:
                with self.subTest(tool=tool):
                    self.assert_fixed_refusal(tool, expected, fifo)

    def test_every_child_deadline_fits_the_module_timeout(self):
        self.assertLess(CHILD_CALLS * CHILD_TIMEOUT, module_timeout())

    def test_real_sample_reads_at_the_pinned_digest(self):
        digest = hashlib.sha256(audit.read_sample(audit.CODEC_AVI)).hexdigest()
        self.assertEqual(digest, audit.CODEC_AVI_SHA256)

    def test_tools_name_the_sample_in_one_place_only(self):
        for module in (audit, probe):
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertIn("read_sample(args.avi)", source, module.__name__)
            # The one guarded read must be the only use of the caller's
            # pathname: a read_bytes() beside it would buffer the whole file,
            # and a stat would echo the path before the fixed refusal.
            self.assertEqual(source.count("args.avi"), 1, module.__name__)

    def test_the_budget_admits_the_frozen_sample(self):
        size = audit.CODEC_AVI.stat().st_size
        for name, module in (("rgb444_p12_prescale_audit", audit),
                             ("rgb444_prescale_probe", probe)):
            with self.subTest(tool=name):
                self.assertLess(size, module.MAX_SAMPLE_BYTES)


if __name__ == "__main__":
    unittest.main()
