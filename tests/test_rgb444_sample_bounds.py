#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""The frozen RGB444 sample is read at an admitted extent (issue #364).

Both RGB444 tools read the `--avi` container through one bounded read from an
opened parent directory. These controls are synthetic: the frozen sample is
used once, as the positive control that it still reads at its pinned digest.
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import rgb444_p12_prescale_audit as audit  # noqa: E402
import rgb444_prescale_probe as probe  # noqa: E402


class SampleBoundsControls(unittest.TestCase):
    def test_within_budget_returns_the_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.avi"
            payload = bytes(range(256)) * 16
            sample.write_bytes(payload)
            self.assertEqual(audit.read_sample(sample), payload)
            self.assertEqual(probe.read_sample(sample), payload)

    def test_over_budget_is_refused_before_it_is_buffered(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.avi"
            with open(sample, "wb") as stream:
                stream.truncate(audit.MAX_SAMPLE_BYTES + 1)
            tracemalloc.start()
            try:
                with self.assertRaises(ValueError):
                    audit.read_sample(sample)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            # A whole-file read of the sparse sample would allocate its extent.
            self.assertLess(peak, 1024 * 1024)

    def test_empty_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.avi"
            sample.write_bytes(b"")
            with self.assertRaises(ValueError):
                probe.read_sample(sample)

    def test_directory_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises((OSError, ValueError)):
                audit.read_sample(Path(tmp))

    def test_cli_refuses_an_over_budget_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.avi"
            with open(sample, "wb") as stream:
                stream.truncate(probe.MAX_SAMPLE_BYTES + 1)
            for name in ("rgb444_p12_prescale_audit.py", "rgb444_prescale_probe.py"):
                result = subprocess.run(
                    [sys.executable, "-B", str(TOOLS / name), "--avi", str(sample)],
                    capture_output=True, timeout=120)
                self.assertNotEqual(result.returncode, 0, name)
                output = (result.stdout + result.stderr).decode("utf-8", "replace")
                self.assertNotIn(str(sample), output, name)
                self.assertNotIn("Traceback", output, name)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO control")
    def test_fifo_is_refused_without_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "sample.avi"
            os.mkfifo(fifo)
            result = subprocess.run(
                [sys.executable, "-B", str(TOOLS / "rgb444_prescale_probe.py"),
                 "--avi", str(fifo)],
                capture_output=True, timeout=120)
            self.assertNotEqual(result.returncode, 0)
            output = (result.stdout + result.stderr).decode("utf-8", "replace")
            self.assertNotIn(str(fifo), output)

    def test_real_sample_reads_at_the_pinned_digest(self):
        digest = hashlib.sha256(audit.read_sample(audit.CODEC_AVI)).hexdigest()
        self.assertEqual(digest, audit.CODEC_AVI_SHA256)

    def test_tools_do_not_read_the_sample_unbounded(self):
        for module in (audit, probe):
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertNotIn("args.avi.read_bytes()", source, module.__name__)
            self.assertIn("read_sample(args.avi)", source, module.__name__)

    def test_the_budget_admits_the_frozen_sample(self):
        size = audit.CODEC_AVI.stat().st_size
        self.assertLess(size, audit.MAX_SAMPLE_BYTES)
        self.assertLess(size, probe.MAX_SAMPLE_BYTES)


if __name__ == "__main__":
    unittest.main()
