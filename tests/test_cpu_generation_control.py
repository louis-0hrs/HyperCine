# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Real encoder -> CpuHost contract for the small #383 generation experiment."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import measure_cpu_host_generations as native  # noqa: E402


class CpuGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = Path(sys.argv[1]).resolve(strict=True)
        cls.source = native.cf.pattern("ramp")
        cls.rows = native.capture(cls.exe, cls.source, "filmscan3", 3)
        cls.replay = native.capture(cls.exe, cls.source, "filmscan3", 3)

    def verify(self, rows, replay):
        return native.analyze(self.source, "filmscan3", 3, rows, replay)

    @staticmethod
    def trace_digest(rows):
        # Documented summary index: ordered compact JSON arrays of the input,
        # packet and output SHA-256 digests plus the 30 per-generation band
        # fingerprints. Recomputed from the rows, not from compact().
        trace = []
        for row in rows:
            evidence = row["step_evidence"]
            if len(evidence["coefficient_fnv64"]) != 30:
                raise ValueError("expected 30 band fingerprints per generation")
            trace.append([row["input_sha256"], evidence["packet_sha256"],
                          row["output_sha256"], evidence["coefficient_fnv64"]])
        return hashlib.sha256(
            json.dumps(trace, separators=(",", ":")).encode()).hexdigest()

    def test_native_chain_and_fresh_process(self):
        report = self.verify(self.rows, self.replay)
        first, second, third = report["rows"]
        self.assertNotEqual(first["input_sha256"], first["output_sha256"])
        self.assertEqual(second["input_sha256"], first["output_sha256"])
        self.assertEqual(third["input_sha256"], second["output_sha256"])
        for plane in first["versus_original"].values():
            self.assertTrue(plane["psnr_db"] == "Infinity" or plane["psnr_db"] > 35)
        for plane in first["versus_first"].values():
            self.assertEqual(plane["changed_samples"], 0)
            self.assertEqual(plane["psnr_db"], "Infinity")
        self.assertEqual(len(first["step_evidence"]["coefficient_fnv64"]), 30)
        self.assertEqual(first["step_evidence"]["state_used"]["frame_index"], 0)
        self.assertEqual(first["step_evidence"]["state_after"]["frame_index"], 1)

    def test_all_profiles_and_fifty_flat_generations(self):
        raw = native.cf.pattern("flat")
        for quality in native.QUALITIES:
            with self.subTest(quality=quality):
                n = 50 if quality == "low" else 2
                first = native.capture(self.exe, raw, quality, n)
                replay = native.capture(self.exe, raw, quality, n)
                report = native.analyze(raw, quality, n, first, replay)
                self.assertEqual(len(report["rows"]), n)
                self.assertTrue(report["initial_lossless"])
                self.assertTrue(report["no_extra_loss_in_measured_generations"])

    def test_missing_replay_or_nondeterminism_is_not_drift(self):
        with self.assertRaises(ValueError):
            self.verify(self.rows, self.replay[:-1])
        for field in ("packet", "output", "input"):
            replay = copy.deepcopy(self.replay)
            replay[-1][field] = "00" + replay[-1][field][2:]
            if replay == self.replay:
                replay[-1][field] = "ff" + replay[-1][field][2:]
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verify(self.rows, replay)

    def test_consistent_but_invalid_receipts(self):
        for field, value in (("input", self.source.hex()), ("n", 1), ("quality", 1),
                             ("packet", "00010009"), ("output", "ffff" * 16384),
                             ("state_after", [0, 4, 0, 0]), ("quant", [1] * 36),
                             ("scale", [1] * 36), ("coefficient_fnv64", [])):
            rows = copy.deepcopy(self.rows)
            rows[1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verify(rows, copy.deepcopy(rows))

    def test_exact_cycle_and_complete_suffix(self):
        source = native.cf.pattern("edges")
        rows = native.capture(self.exe, source, "low", 11)
        replay = native.capture(self.exe, source, "low", 11)
        report = native.analyze(source, "low", 11, rows, replay)
        self.assertFalse(report["initial_lossless"])
        self.assertFalse(report["no_extra_loss_in_measured_generations"])
        self.assertIsNone(report["observed_final_stable_since_generation"])
        self.assertEqual(report["first_recurrence_period"], 4)
        self.assertEqual(report["rows"][6]["earlier_equal_generation"], 3)
        for i in range(6, 11):
            self.assertEqual(rows[i]["output"], rows[i-4]["output"])
        summary = native.compact({"records": [dict(report, pattern="edges", quality="low")]})
        entry = summary["records"][0]
        self.assertEqual(entry["first_repeat_at"], 7)
        self.assertEqual(entry["period"], 4)
        self.assertEqual(len(entry["trace_sha256"]), 64)
        self.assertEqual(len(entry["y_vs_source_psnr_db"]), 4)
        self.assertEqual(entry["trace_sha256"], self.trace_digest(report["rows"]))
        # Both transcripts agree on this false outcome after a valid first cycle.
        bad = copy.deepcopy(rows)
        bad[-1]["output"] = self.source.hex()
        with self.assertRaises(ValueError):
            native.analyze(source, "low", 11, bad, copy.deepcopy(bad))

    def test_actual_packet_tags_and_initial_state(self):
        for offset in (50, 62, 66, 86, 94):
            rows = copy.deepcopy(self.rows)
            data = bytearray.fromhex(rows[0]["packet"])
            data[offset + 1] ^= 1
            rows[0]["packet"] = data.hex()
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.verify(rows, copy.deepcopy(rows))
        rows = copy.deepcopy(self.rows)
        for key in ("state_used", "state_after"):
            rows[1][key][1] += 1
        with self.assertRaises(ValueError):
            self.verify(rows, copy.deepcopy(rows))

    def test_pinned_cli_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "summary.json"
            command = [sys.executable, "-B"]
            if sys.flags.optimize:
                command.append("-O")
            command += [native.__file__, "--probe", str(self.exe), "--case", "flat",
                        "--quality", "low", "--preflight", "--compact", "--output",
                        str(output), "--probe-sha256"]

            def run(digest):
                return subprocess.run(command + [digest], capture_output=True, timeout=30)

            self.assertNotEqual(run("0" * 64).returncode, 0)
            self.assertFalse(output.exists())
            digest = native.cf._executable_sha256(self.exe)
            self.assertEqual(run(digest).returncode, 0)
            original = output.read_bytes()
            report = json.loads(original)
            self.assertEqual(report["probe_sha256"], digest)
            self.assertEqual(len(report["records"]), 1)
            self.assertTrue(report["records"][0]["initial_lossless"])
            self.assertIsNone(report["records"][0]["no_extra_loss"])
            self.assertNotEqual(run(digest).returncode, 0)
            self.assertEqual(output.read_bytes(), original)

    def test_reject_invalid_probe_inputs(self):
        for raw in (self.source[:-1], self.source + b"\0", b"\x00\x04" + self.source[2:]):
            with self.assertRaises(ValueError):
                native.capture(self.exe, raw, "low", 1)
        for n in (0, 51, True):
            with self.assertRaises(ValueError):
                native.capture(self.exe, self.source, "low", n)
        with self.assertRaises(ValueError):
            native.capture(self.exe, self.source, "other", 1)
        with self.assertRaises(ValueError):
            native.check_probe(self.exe, "0" * 64)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
