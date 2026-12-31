# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Portable controls for the manual macOS probe. No native execution."""
import hashlib
import unittest
from unittest.mock import patch

import check_macos_neon_stages as gate


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = gate.corpus()
        cls.lines = []
        for i, row in enumerate(cls.rows):
            stages = [hashlib.sha256(f"test {i} {j}".encode()).hexdigest() for j in range(60)]
            cls.lines.append(",".join(row[1] + stages).encode() + b"\n")
        cls.data = b"".join(cls.lines)

    def test_public_inputs(self):
        plan = gate.plan(self.rows)
        self.assertEqual(len(plan), 136 * 33)
        self.assertEqual(hashlib.sha256(plan).hexdigest(),
                         "0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777")
        for other in (self.rows[:-1], self.rows[::-1], self.rows + self.rows[:1]):
            with self.assertRaises(ValueError):
                gate.plan(other)

    def test_reference_pin(self):
        with patch.object(gate.Path, "read_bytes", return_value=b"{}"):
            with self.assertRaisesRegex(ValueError, "reference"):
                gate.corpus()

    def test_receipt_requires_recorded_bytes(self):
        for _, _, _, mac, pin in gate.SOURCES:
            name = f"docs/validation/macos_filmscan3_{mac}.json"
            raw = (gate.ROOT / name).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), pin)
            for changed in (raw.replace(b"\n", b"\r\n"), raw.replace(b"\n", b"\r\n", 1), raw + b"\n"):
                with self.subTest(receipt=mac, size=len(changed)):
                    with patch.object(gate.Path, "read_bytes", return_value=changed):
                        with self.assertRaisesRegex(ValueError, "reference"):
                            gate.pinned(name, pin)

    def test_synthetic_never_passes_the_measured_pin(self):
        with self.assertRaisesRegex(ValueError, "stage fingerprint"):
            gate.verify(self.rows, self.data)

    def test_shape_and_order(self):
        for candidate in (self.data[:-1], self.data + b"\n", self.data.replace(b"\n", b"\r\n"),
                          self.data[len(self.lines[0]):], self.data + self.lines[0],
                          b"".join(self.lines[16:] + self.lines[:16])):
            with self.assertRaises(ValueError):
                gate.verify(self.rows, candidate)

    def test_every_field(self):
        first = self.lines[0].rstrip(b"\n").split(b",")
        self.assertEqual(len(first), 8 + 36 + 36 + 30 + 60)
        for i in range(len(first)):
            with self.subTest(field=i):
                changed = first[:]
                changed[i] = b"?"
                data = b",".join(changed) + b"\n" + b"".join(self.lines[1:])
                with self.assertRaisesRegex(ValueError, "frame 0"):
                    gate.verify(self.rows, data)

    def test_changed_stage_with_valid_hex_and_identical_packet(self):
        # The synthetic digest is deliberately scoped to this test.
        with patch.object(gate, "TRACE_SHA256", hashlib.sha256(self.data).hexdigest()):
            gate.verify(self.rows, self.data)
            for i in (0, 15, 16, 135):
                for j in (0, 7, 8, 19, 20, 39, 40, 59):
                    with self.subTest(row=i, stage=j):
                        lines = self.lines[:]
                        cols = lines[i].split(b",")
                        cols[-60+j] = b"0" * 64 + (b"\n" if j == 59 else b"")
                        lines[i] = b",".join(cols)
                        with self.assertRaisesRegex(ValueError, "stage fingerprint"):
                            gate.verify(self.rows, b"".join(lines))


if __name__ == "__main__":
    unittest.main()
