#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Invalid hashing-cost benchmark samples must fail closed with parseable JSON.

The benchmark is measurement-only, but its gate must not accept zero dedicated
full-hash time, non-zero off hash time, zero or negative wall time, empty
packets or non-finite timings. ``--fault`` injects each condition into the
measured sample so the same validation and JSON path is exercised end to end.
"""
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

BINARY = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("build/benchmark_hash_cost")
if len(sys.argv) > 1:
    del sys.argv[1]


def strict_json(text):
    def reject(value):
        raise ValueError("non-standard JSON constant: " + value)

    return json.loads(text, parse_constant=reject)


def run_benchmark(*extra):
    command = [
        str(BINARY),
        "--profiles", "filmscan3",
        "--geometries", "128x24",
        "--patterns", "flat",
        "--repeat", "1",
    ]
    command.extend(extra)
    return subprocess.run(command, capture_output=True, text=True, timeout=300)


def assert_valid_numbers(test, sample):
    for key in ("total_ms", "coefficient_hash_ms", "quant_ms", "entropy_ms",
                "framing_ms"):
        value = sample[key]
        test.assertIsInstance(value, (int, float), key)
        test.assertTrue(math.isfinite(value), (key, value))
        test.assertGreaterEqual(value, 0, (key, value))


class BenchmarkSampleValidationTests(unittest.TestCase):
    def test_valid_sample_passes_with_parseable_json(self):
        result = run_benchmark()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = strict_json(result.stdout)
        self.assertEqual(report["gate"], "PASS")
        self.assertTrue(report["default_coefficient_hashing"])
        self.assertEqual(len(report["cells"]), 1)
        cell = report["cells"][0]
        self.assertTrue(cell["packet_equal"])
        self.assertGreater(cell["sample_bytes"], 0)
        assert_valid_numbers(self, cell["full"])
        assert_valid_numbers(self, cell["off"])
        self.assertGreater(cell["full"]["coefficient_hash_ms"], 0)
        self.assertGreater(cell["full"]["total_ms"], 0)
        self.assertEqual(cell["off"]["coefficient_hash_ms"], 0)

    def test_six_invalid_sample_conditions_fail_closed(self):
        cases = (
            ("full-hash-zero",
             "full arm dedicated coefficient-hash instrumentation is not positive"),
            ("off-hash-one", "off arm dedicated coefficient-hash time is not zero"),
            ("timings-zero", "wall time is not positive"),
            ("negative-wall", "timing is negative"),
            ("empty-packets", "packet is empty"),
            ("nan-timing", "timing is not finite"),
        )
        for fault, expected in cases:
            with self.subTest(fault=fault):
                result = run_benchmark("--fault", fault)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                report = strict_json(result.stdout)
                self.assertEqual(report["gate"], "FAIL")
                self.assertTrue(report.get("failures"), report)
                self.assertTrue(any(expected in failure
                                    for failure in report["failures"]),
                                report["failures"])
                for cell in report["cells"]:
                    assert_valid_numbers(self, cell["full"])
                    assert_valid_numbers(self, cell["off"])

    def test_unknown_fault_is_refused(self):
        result = run_benchmark("--fault", "not-a-fault")
        self.assertEqual(result.returncode, 1)
        report = strict_json(result.stdout)
        self.assertEqual(report["gate"], "FAIL")
        self.assertIn("unknown fault", report["error"])


if __name__ == "__main__":
    unittest.main()
