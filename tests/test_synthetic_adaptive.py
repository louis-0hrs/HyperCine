# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Offline controls for the public 1920x1080 native p10 experiment."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import measure_synthetic_adaptive as synth

hd = synth.hd


def identity_report():
    # A true identity transform with the declared initial state at each order.
    # Its internally consistent data must *not* pass as the measured codec.
    trials = {}
    for q, profile in enumerate(hd.PROFILES, 1):
        rows = []
        for n in range(1, 51):
            state = [0, 4, 0, 0]
            for i, digest in enumerate(synth.INPUTS):
                limiter, over = hd.feedback(q, state)
                used = [i, limiter, state[2], over]
                after = [i + 1, limiter, 400, over]
                rows.append(dict(n=n, position=i, quality=q, size=400, input=digest,
                                 output=digest, packet="b" * 64, before=state, used=used,
                                 after=after, quant=[1] * 36, fnv64=[1] * 30,
                                 scale=[4, 2, 2, 1, 16, 8, 8, 4, 64, 32, 32, 16] * 3,
                                 capacity=hd.FRAME, rss=hd.FRAME, ns=[10, 10, 0, 0],
                                 source=[[0] * 6] * 3, previous=[[0] * 6] * 3,
                                 first=[[0] * 6] * 3))
                state = after
        pairs = [[i, k, n] for n in range(51) for k in range(n) for i in range(4)]
        trials[profile] = dict(rows=rows, start=0, period=1, matches=pairs, elapsed_ns=1000000)
    return dict(version=1, probe="a" * 64, mode=synth.MODE, source=synth.SOURCE, trials=trials)


def identity_digest(trial):
    lines = []
    for record in trial["rows"]:
        row = record.copy()
        for key in ("capacity", "ns", "rss"):
            del row[key]
        lines.append(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    return hashlib.sha256("".join(lines).encode("ascii")).hexdigest()


def paired_identity():
    obj = identity_report()
    pins = tuple(identity_digest(obj["trials"][name]) for name in hd.PROFILES)
    obj["mode"] = "synthetic-hd-apple"
    for trial in obj["trials"].values():
        for step, row in enumerate(trial["rows"], 1):
            row.update(ns=[10, 10, 20, 30],
                       metal=[step, 27 * step, hd.FRAME * step, 23328000],
                       opencl=[27 * step, 54 * step, 81 * step, hd.FRAME])
    return obj, pins


class Synthetic(unittest.TestCase):
    def test_exact_native_order(self):
        raw = synth.order()
        self.assertEqual(len(raw), 33177600)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "09012a56beb771b6eb948f07814249e5fa4335f076ff77ac4082226da8158bfc")
        frames = [raw[i:i+hd.FRAME] for i in range(0, len(raw), hd.FRAME)]
        starts = [(64, 512, 512), (401, 479, 626), (64, 960, 64), (64, 64, 960)]
        for frame, values in zip(frames, starts):
            self.assertEqual(tuple(int.from_bytes(p[:2], "little") for p in hd.components(frame)), values)
        self.assertEqual(frames[1].count(b"\x1a"), 16184)
        y = memoryview(frames[2]).cast("H")
        self.assertEqual((y[16], y[17], y[13 * 1920], y[13 * 1920 + 17]), (64, 940, 940, 64))
        self.assertEqual([int.from_bytes(p[-2:], "little") for p in hd.components(frames[3])],
                         [940, 960, 64])
        with mock.patch.object(synth, "pictures", return_value=frames[::-1]):
            with self.assertRaisesRegex(ValueError, "input pictures"):
                synth.order()

    def test_history_checks_actual_bytes(self):
        raw = b"\x40\0" * 10000
        a, b = hd._StoredPlane(raw), hd._StoredPlane(raw + b"\x41\0")
        b.checksum = a.checksum
        self.assertNotEqual(a, b)
        c = hd._StoredPlane(raw)
        c.packed = zlib.compress(raw, 9)
        self.assertEqual(a, c)
        first = (a, a, a, a)
        second = (a, a, b, a)
        self.assertEqual(hd.history([first, second]), (None, None))
        self.assertEqual(hd.repeated_positions([first, second]), [[0, 0, 1], [1, 0, 1], [3, 0, 1]])
        self.assertEqual(hd.history([first, second, (c, a, a, a)]), (0, 2))
        with mock.patch.object(zlib, "decompress", return_value=b"changed"):
            with self.assertRaisesRegex(ValueError, "history storage"):
                hd._StoredPlane(raw)

    def test_camera_keeps_separate_pilot(self):
        with mock.patch.object(hd, "observe_order") as call:
            hd.observe("probe", "apple", 6, b"camera")
            call.assert_called_once_with("probe", "apple", 6, b"camera", (
                "6c1a7c6e1feffde92aac1ef5fad2b3938d07c7c785500d388b798ed3e8c7981d",
                "919d7076cfeed99799577f56f86656954738e25c636095f7cdff098c4b74a7f2"))
        self.assertNotEqual(synth.PILOT, hd.PILOT)
        with self.assertRaisesRegex(ValueError, "four HD input pictures"):
            hd.observe_order("probe", "cpu", 6, b"", synth.FS3_PREFIX, compact=True)

    def test_all_rows_bound_before_csv(self):
        obj = identity_report()
        with self.assertRaisesRegex(ValueError, "different from pilot"):
            synth.validate(obj)
        pins = tuple(identity_digest(obj["trials"][name]) for name in hd.PROFILES)
        with mock.patch.object(synth, "PILOT", pins), tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rows.json"
            path.write_bytes(json.dumps(obj, separators=(",", ":")).encode())
            data = synth.checkpoints(path)
            self.assertEqual(data.count(b"\n"), 109)
            self.assertNotIn(b"\r", data)
            self.assertEqual(data.count(b",inf"), 324)
            trial = obj["trials"]["medium"]
            item = trial["rows"][4 * 13 + 2]
            for target, key, value, reason in [
                (obj, "source", hd.NATIVE, "report identity"),
                (obj, "version", True, "report identity"),
                (obj, "mode", "apple", "report identity"),
                (obj, "probe", "X" * 64, "hexadecimal|digest"),
                (trial, "rows", trial["rows"][:-1], "trial extent"),
                (trial, "matches", trial["matches"][1:], "position matches"),
                (trial, "period", True, "cycle"),
                (trial, "elapsed_ns", 1, "inconsistent elapsed"),
                (item, "input", synth.INPUTS[0], "stale input"),
                (item, "before", [0, 4, 0, 0], "rate state"),
                (item, "quant", [1, 2] + [1] * 34, "different from pilot"),
                (item, "packet", "c" * 64, "different from pilot"),
                (item, "fnv64", [2] * 30, "different from pilot"),
            ]:
                with self.subTest(key=key):
                    with mock.patch.dict(target, {key: value}), self.assertRaisesRegex(ValueError, reason):
                        synth.validate(obj)

    def test_apple_command_requires_both_devices_for_every_quality(self):
        obj, pins = paired_identity()
        path = Path("unused-probe").absolute()
        probe = b"synthetic executable identity"
        obj["probe"] = hashlib.sha256(probe).hexdigest()
        order = (6, 1, 2, 3, 4, 5)
        results = [obj["trials"][hd.PROFILES[q-1]] for q in order]
        with mock.patch.object(synth, "PILOT", pins), \
                mock.patch.object(hd, "read_file", return_value=probe), \
                mock.patch.object(synth, "order", return_value=b"native"), \
                mock.patch.object(hd, "observe_order", side_effect=results) as observe, \
                mock.patch.object(sys, "stdout") as out, mock.patch.object(sys, "stderr"):
            synth.main(["run-apple", str(path)])
            self.assertEqual(observe.call_args_list, [
                mock.call(path, "apple", q, b"native", synth.FS3_PREFIX, compact=True) for q in order])
            out.buffer.write.assert_called_once()
            self.assertEqual(json.loads(out.buffer.write.call_args.args[0]), obj)
            out.reset_mock()
            observe.reset_mock()
            observe.side_effect = ValueError("device unavailable")
            with self.assertRaisesRegex(ValueError, "device unavailable"):
                synth.main(["run-apple", str(path)])
            observe.assert_called_once_with(path, "apple", 6, b"native", synth.FS3_PREFIX, compact=True)
            out.buffer.write.assert_not_called()

    def test_apple_rows_require_device_evidence_and_cpu_pins(self):
        obj, pins = paired_identity()
        with self.assertRaisesRegex(ValueError, "different from pilot"):
            synth.validate(obj, apple=True)
        row = obj["trials"]["medium"]["rows"][54]  # Generation 14, outside the CSV.
        with mock.patch.object(synth, "PILOT", pins):
            synth.validate(obj, apple=True)
            for key, value, reason in [
                ("metal", [55, 27 * 55, 54 * hd.FRAME, 23328000], "device counters"),
                ("opencl", [27 * 55, 54 * 55, 81 * 55 - 1, hd.FRAME], "device counters"),
                ("ns", [10, 10, 0, 30], "timers"),
                ("ns", [10, 10, 20, 0], "timers"),
                ("packet", "c" * 64, "different from pilot"),
                ("fnv64", [2] * 30, "different from pilot"),
                ("quant", [1, 2] + [1] * 34, "different from pilot"),
            ]:
                with self.subTest(key=key), mock.patch.dict(row, {key: value}), \
                        self.assertRaisesRegex(ValueError, reason):
                    synth.validate(obj, apple=True)
            for key in ("metal", "opencl"):
                with self.subTest(missing=key), mock.patch.dict(row):
                    del row[key]
                    with self.assertRaisesRegex(ValueError, "fields"):
                        synth.validate(obj, apple=True)

    def test_apple_csv_cannot_be_substituted_for_a_cpu_run(self):
        obj, pins = paired_identity()
        with mock.patch.object(synth, "PILOT", pins), tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rows.json"
            path.write_text(json.dumps(obj, separators=(",", ":")))
            with self.assertRaisesRegex(ValueError, "report identity"):
                synth.checkpoints(path)
            with mock.patch.object(sys, "stdout") as out:
                synth.main(["csv-apple", str(path)])
            data = out.buffer.write.call_args.args[0]
            self.assertEqual(data.count(b"\n"), 109)
            path.write_text(json.dumps(identity_report(), separators=(",", ":")))
            self.assertEqual(synth.checkpoints(path), data)
            with self.assertRaisesRegex(ValueError, "report identity"):
                synth.checkpoints(path, apple=True)
            with mock.patch.dict(obj, mode=synth.MODE), self.assertRaisesRegex(ValueError, "fields"):
                synth.validate(obj)

    def test_failures_have_no_partial_output(self):
        flags = ["-O"] if sys.flags.optimize else []
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "failed-measurement.json"
            path.write_bytes(b'{"trials":{},"trials":{}}')
            with self.assertRaisesRegex(ValueError, "duplicate key"):
                synth.checkpoints(path)
            for args in [[], ["csv", str(path)], ["csv-apple", str(path)],
                         ["run", str(path.with_suffix(".missing"))],
                         ["run-apple", str(path.with_suffix(".missing"))]]:
                cmd = [sys.executable, "-B", *flags, synth.__file__, *args]
                result = subprocess.run(cmd, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr.strip(), b"Synthetic HD measurement failed")


if __name__ == "__main__":
    unittest.main()
