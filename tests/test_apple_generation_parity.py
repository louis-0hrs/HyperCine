# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Portable negatives for the optional #383 hardware measurement."""
import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import measure_apple_generations as apple  # noqa: E402

native = apple.native


class AppleGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = Path(sys.argv[1]).resolve(strict=True)
        cls.source = native.cf.pattern("ramp")
        cls.cpu = native.capture(cls.exe, cls.source, "filmscan3", 3)
        native.analyze(cls.source, "filmscan3", 3, cls.cpu,
                       native.capture(cls.exe, cls.source, "filmscan3", 3))

    def fixture(self, backend):
        # Synthetic device counters only. The shared fields come from a real probe.
        return [dict(row, device=apple.counters(backend, n)) for n, row in enumerate(self.cpu, 1)]

    def test_device_evidence_required_on_every_picture(self):
        for backend in ("metal", "opencl"):
            rows = self.fixture(backend)
            self.assertEqual(apple.check_lane(backend, rows, self.cpu), rows[-1]["device"])
            for bad in (self.cpu, rows[:-1], rows + rows[-1:], rows[::-1], self.fixture(
                    "metal" if backend == "opencl" else "opencl")):
                with self.assertRaises(ValueError):
                    apple.check_lane(backend, bad, self.cpu)
            for key, value in rows[0]["device"].items():
                for change in (None, "cpu" if key == "backend" else value + 1,
                               False if key == "backend" else float(value)):
                    with self.subTest(backend=backend, key=key, change=change):
                        bad = copy.deepcopy(rows)
                        if change is None:
                            del bad[0]["device"][key]
                        else:
                            bad[0]["device"][key] = change
                        with self.assertRaises(ValueError):
                            apple.check_lane(backend, bad, self.cpu)

    def test_device_inventory_for_a_complete_process(self):
        self.assertEqual(apple.counters("metal", 50), dict(
            backend="metal", dispatches=1350, commands=50, waits=50, color=0, uploads=150,
            uploaded_bytes=1638400, overlap=0, readbacks=0, readback_bytes=0,
            buffers=41, workspace=1, peak_bytes=92160))
        self.assertEqual(apple.counters("opencl", 50), dict(
            backend="opencl", dispatches=1350, reads=2700, buffers=4050,
            buffers_live=0, bytes_live=0, peak_bytes=32768))
        with self.assertRaises(ValueError):
            apple.counters("unavailable", 50)

    def test_matching_last_counters_cannot_hide_a_bad_middle_frame(self):
        for backend in ("metal", "opencl"):
            for key in native.FIELDS | {"device", "unexpected"}:
                with self.subTest(backend=backend, key=key):
                    rows = copy.deepcopy(self.fixture(backend))
                    row = rows[1]
                    if key == "device":
                        row[key] = rows[0][key]
                    elif key == "input":
                        row[key] = self.source.hex()
                    elif key in ("packet", "output"):
                        row[key] = row[key][:-1] + ("0" if row[key][-1] != "0" else "1")
                    elif type(row.get(key)) is list:
                        row[key][-1] ^= 1
                    else:
                        row[key] = row.get(key, 0) + 1
                    with self.assertRaises(ValueError):
                        apple.check_lane(backend, rows, self.cpu)

    def test_numeric_type_and_duplicate_trace_keys(self):
        rows = copy.deepcopy(self.cpu)
        rows[0]["n"] = True
        with self.assertRaises(ValueError):
            apple.check_lane("cpu", rows, self.cpu)
        for payload in (b'{"device":{}, "device":{}}', b'{"device":{"reads":1,"reads":54}}'):
            with patch.object(native.compat_process, "run_bounded", return_value=payload):
                with self.assertRaises(ValueError):
                    native.capture(self.exe, self.source, "filmscan3", 1)

    def test_second_process_is_checked_independently(self):
        probes = {name: (self.exe, native.cf._executable_sha256(self.exe)) for name in apple.BACKENDS}
        for backend in apple.BACKENDS:
            replies = []
            for name in apple.BACKENDS:
                rows = self.cpu if name == "cpu" else self.fixture(name)
                replay = copy.deepcopy(rows)
                if name == backend:
                    replay[1]["state_after"][0] += 1
                replies.extend((rows, replay))
            with patch.object(native, "capture", side_effect=replies):
                with self.assertRaises(ValueError):
                    apple.measure_case(probes, "ramp", "filmscan3", 3)

    def test_probe_identity_before_and_after_capture(self):
        digest = native.cf._executable_sha256(self.exe)
        probes = {name: (self.exe, digest) for name in apple.BACKENDS}
        with patch.object(native, "capture") as capture:
            with self.assertRaisesRegex(ValueError, "distinct"):
                apple.measure(probes, 1)
            for name in ("metal", "opencl"):
                probes[name] = self.exe, "0" * 64 if name == "metal" else "1" * 64
            with self.assertRaisesRegex(ValueError, "identity"):
                apple.measure(probes, 1)
            capture.assert_not_called()
        with patch.object(native.cf, "_executable_sha256", side_effect=[digest, "0" * 64]), \
                patch.object(native, "capture", return_value=self.cpu) as capture:
            with self.assertRaisesRegex(ValueError, "identity"):
                apple.measure_case(probes, "ramp", "filmscan3", 3)
            self.assertEqual(capture.call_count, 2)

    def test_pinned_reference_and_no_partial_publication(self):
        data = apple.REFERENCE.read_bytes()
        with patch.object(Path, "read_bytes", return_value=data + b" "):
            with self.assertRaises(ValueError):
                apple.reference()
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "private-marker.json"
            args = [sys.executable, "-B"] + (["-O"] if sys.flags.optimize else []) + [
                apple.__file__, "--output", str(out)]
            for name in apple.BACKENDS:
                args.extend(["--" + name, str(self.exe), "--" + name + "-sha256",
                             native.cf._executable_sha256(self.exe)])
            for call in (args, args[:-1] + ["0" * 64], args + ["--private-marker"]):
                result = subprocess.run(call, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(result.stdout)
                self.assertEqual(result.stderr, b"Apple generation measurement refused.\n")
                self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
