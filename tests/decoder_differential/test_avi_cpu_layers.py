# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Synthetic controls for the manual AVI layer diagnostic. No SDK or media."""

import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

import check_avi_cpu_layers as layers

avi = layers.avi


class Layers(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.probe = self.root / "probe"
        self.probe.write_bytes(b"synthetic probe")
        self.pin = avi.sha(self.probe.read_bytes())
        self.saved = self.root / "saved"
        self.saved.mkdir()
        self.frames = []
        self.rows = []
        self.assets = {}
        for i in range(24):
            packet = bytes([i]) * 8
            self.assets[f"in_{i:04d}.cfhd"] = packet
            self.rows.append(b"row" + packet)
            frame = [bytes(range(i + 10 * k, i + 10 * k + n)) for k, n in enumerate((16, 8, 4, 2))]
            self.frames.append(frame)
            (self.saved / f"frame_{i:04d}.p10").write_bytes(frame[0])
        self.assets["records.bin"] = b"".join(self.rows)
        self.assets["avi_p10_inverse.inc"] = b"test arithmetic"
        for name, data in self.assets.items():
            (self.root / name).write_bytes(data)

        def identities(series):
            return avi.sha(b"".join(series)), avi.sha(b"".join(hashlib.sha256(s).digest() for s in series))

        self.digests = tuple(identities(series) for series in zip(*self.frames))
        self.outputs = [row + struct.pack("<I", i) + b"".join(self.frames[i])
                        for i, row in enumerate(self.rows)]
        self.calls = []
        self.change = lambda i, data: data
        patches = [
            mock.patch.multiple(layers, SIZES=(16, 8, 4, 2), DIGESTS=self.digests,
                                NONZERO=sum(range(24))),
            mock.patch.object(avi, "bundle", return_value=self.assets),
            mock.patch.object(avi, "describe", side_effect=lambda packet: b"row" + packet),
            mock.patch.object(avi, "pictures", return_value=self.digests[0]),
            mock.patch.object(avi.compat_process, "run_bounded", side_effect=self.child),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def child(self, argv, *, timeout, stdout_limit, reject_any_stderr):
        i = int(argv[2])
        self.assertEqual(argv, [str(self.probe.resolve()), str((self.root / "records.bin").resolve()), str(i)])
        self.assertEqual((timeout, stdout_limit, reject_any_stderr), (30, len(self.outputs[i]), True))
        self.calls.append(i)
        return self.change(i, self.outputs[i])

    def check(self, saved=None):
        return layers.check(self.root, self.probe, self.pin, saved)

    def test_digest_and_direct_modes(self):
        self.assertEqual(self.check(), self.digests)
        avi.pictures.assert_not_called()
        self.assertEqual(self.check(self.saved), self.digests)
        self.assertEqual(avi.pictures.call_count, 2)
        self.assertEqual(self.calls, list(range(24)) * 2)

    def test_wrong_executable_and_missing_inputs_prevent_launch(self):
        with self.assertRaisesRegex(avi.Mismatch, "executable"):
            layers.check(self.root, self.probe, "0" * 64)
        with self.assertRaises(OSError):
            layers.check(self.root, self.root / "absent", self.pin)
        for name in ("in_0023.cfhd", "records.bin", "avi_p10_inverse.inc"):
            with self.subTest(name=name):
                f = self.root / name
                f.write_bytes(self.assets[name][:-1])
                with self.assertRaisesRegex(avi.Mismatch, "prepared input"):
                    self.check()
                f.write_bytes(self.assets[name])
        self.assertFalse(self.calls)

    def test_child_failure_propagates(self):
        def fail(i, data):
            raise avi.compat_process.ToolFailure("exit")

        self.change = fail
        with self.assertRaises(avi.compat_process.ToolFailure):
            self.check()
        self.assertEqual(self.calls, [0])

    def test_wrong_size_or_record(self):
        for change, error in ((lambda x: x[:-1], "extent"), (lambda x: x + b"x", "extent"),
                              (lambda x: self.outputs[1], "record")):
            with self.subTest(error=error):
                self.change = lambda i, data: change(data)
                with self.assertRaisesRegex(avi.Mismatch, error):
                    self.check()

    def test_detail_count(self):
        pos = len(self.rows[0])
        self.change = lambda i, b: b[:pos] + bytes(4) + b[pos + 4:]
        with self.assertRaisesRegex(avi.Mismatch, "nonzero"):
            self.check()

    def test_single_value_in_each_resolution(self):
        for k, name in enumerate(layers.NAMES):
            for boundary in (0, layers.SIZES[k] - 2):
                at = len(self.rows[0]) + 4 + sum(layers.SIZES[:k]) + boundary
                with self.subTest(name=name, at=at):
                    self.change = lambda i, b: b if i != 23 else b[:at] + bytes([b[at] ^ 1]) + b[at+1:]
                    with self.assertRaisesRegex(avi.Mismatch, name):
                        self.check()

    def test_wrong_frame_order_or_chroma_order(self):
        pos = len(self.rows[0]) + 4
        self.change = lambda i, b: b[:pos] + self.outputs[23-i][pos:]
        with self.assertRaisesRegex(avi.Mismatch, "Full"):
            self.check()
        self.change = lambda i, b: b[:pos+8] + b[pos+12:pos+16] + b[pos+8:pos+12] + b[pos+16:]
        with self.assertRaisesRegex(avi.Mismatch, "Full"):
            self.check()

    def test_ordered_digest_checked_separately(self):
        bad = ((self.digests[0][0], "0" * 64),) + self.digests[1:]
        with mock.patch.object(layers, "DIGESTS", bad), self.assertRaisesRegex(avi.Mismatch, "Full"):
            self.check()

    def test_saved_picture_actually_compared(self):
        (self.saved / "frame_0003.p10").write_bytes(self.frames[4][0])
        with self.assertRaisesRegex(avi.Mismatch, "saved Full"):
            self.check(self.saved)
        self.assertEqual(self.calls, [0, 1, 2, 3])

    def test_changed_after_final_picture(self):
        def change(i, data):
            if i == 23:
                (self.root / "records.bin").write_bytes(b"changed")
            return data

        self.change = change
        with self.assertRaisesRegex(avi.Mismatch, "prepared input"):
            self.check()
        self.assertEqual(self.calls, list(range(24)))


if __name__ == "__main__":
    unittest.main()
