# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Offline controls for the manual four-position adaptive test."""
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import measure_macos_adaptive as hd


class AdaptiveOrder(unittest.TestCase):
    def test_equal_but_altered_replays_are_refused(self):
        # Two reports can agree after a common edit. Bind every row in
        # order, including a non-checkpoint, separately from the clocks.
        def replay(apple):
            result = {"probe": "a" * 64, "trials": {}}
            for q, name in enumerate(hd.PROFILES, 1):
                rows = [dict(n=i // 4 + 1, position=i % 4, quality=q, sample=i,
                             ns=[11, 12, 13, 14] if apple else [9, 10, 0, 0],
                             capacity=100, rss=99 + apple) for i in range(200)]
                if apple:
                    for row in rows:
                        row.update(metal=[1], opencl=[2])
                result["trials"][name] = dict(start=None, period=None, rows=rows)
            return result

        pins = []
        for q in range(1, 7):
            data = "".join('{"n":%d,"position":%d,"quality":%d,"sample":%d}\n'
                           % (i // 4 + 1, i % 4, q, i) for i in range(200))
            pins.append(hashlib.sha256(data.encode("ascii")).hexdigest())
        with mock.patch.object(hd, "PILOT", pins, create=True):
            cpu, gpu = replay(False), replay(True)
            hd.compare(cpu, gpu)
            for name in hd.PROFILES:
                for position in (0, 43, 199):
                    with self.subTest(name=name, position=position):
                        for capture in (cpu, gpu):
                            capture["trials"][name]["rows"][position]["sample"] += 1
                        with self.assertRaisesRegex(ValueError, "pilot"):
                            hd.compare(cpu, gpu)
                        for capture in (cpu, gpu):
                            capture["trials"][name]["rows"][position]["sample"] -= 1
            gpu["trials"]["medium"]["rows"][43]["sample"] += 1
            with self.assertRaisesRegex(ValueError, "different replay"):
                hd.compare(cpu, gpu)

    def test_exact_history(self):
        # Repeated values in one position need not repeat the whole order.
        a = (0, 0, 0, 0)
        b = (1, 0, 0, 0)
        c = (1, 2, 0, 0)
        self.assertEqual(hd.history([a, a, a, a]), (0, 1))
        self.assertEqual(hd.history([a, b, b, b]), (1, 1))
        self.assertEqual(hd.history([a, b, c, c]), (2, 1))
        self.assertEqual(hd.history([a, b, c, b, c, b]), (1, 2))
        self.assertEqual(hd.history([a, b, c]), (None, None))
        with self.assertRaises(ValueError):
            hd.history([a, b, a, c])

    def test_local_recurrence_does_not_imply_a_sequence_cycle(self):
        # A later position may have a different setup on the next pass.
        # Include a repeat from x[0], a partly repeated period and a
        # value shared by different positions which must not count.
        orders = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 5, 4, 8), (9, 1, 6, 7)]
        self.assertEqual(hd.history(orders), (None, None))
        self.assertEqual(hd.repeated_positions(orders),
                         [[0, 0, 2], [1, 1, 2], [1, 0, 3], [2, 1, 3], [3, 1, 3]])
        self.assertEqual(hd.repeated_positions([orders[0]] * 3),
                         [[i, k, n] for n in (1, 2) for k in range(n) for i in range(4)])

    def test_source_feedback_and_state(self):
        # Four different source and decoded identities at each step.
        h = [hashlib.sha256(bytes([i])).hexdigest() for i in range(12)]
        last = [1, 4, 1985700, 0]
        used = [1, 5, 1985700, 0]
        after = [2, 5, 400, 0]
        good = dict(n=2, position=1, quality=6, input=h[5], before=last, used=used,
                    after=after, size=400)
        hd.check_step(good, 6, 2, 1, h[5], last)
        for key, wrong in [("input", h[1]), ("input", h[4]), ("n", 1), ("quality", 1),
                           ("position", True), ("before", [0, 4, 0, 0]), ("used", [0, 4, 0, 0]),
                           ("used", [1, 5, 0, 0]), ("after", [2, 5, 321, 0]),
                           ("after", [2, 6, 400, 0]), ("after", [2, 5, 400, 1]),
                           ("after", [2, 5, 400, False]), ("size", -1)]:
            with self.subTest(key=key, value=wrong), self.assertRaises(ValueError):
                hd.check_step(dict(good, **{key: wrong}), 6, 2, 1, h[5], last)

    def test_coupled_rate_state(self):
        # A self-consistent lie in used and after can propagate to the
        # next picture. The prior byte count fixes the correct transition.
        cases = [
            (1, [1, 0, 800000, 0], 0, 2),
            (2, [1, 0, 500000, 1], 0, 1),
            (2, [2, 0, 400000, 1], 0, 0),
            (3, [1, 0, 625000, 2], 0, 2),
            (3, [2, 0, 624996, 2], 0, 1),
            (4, [0, 4, 0, 0], 0, 0),
            (5, [0, 4, 0, 0], 8, 0),
            (5, [1, 8, 1985700, 0], 11, 0),
            (6, [1, 4, 1985700, 0], 5, 0),
            (6, [2, 3, 500000, 0], 0, 0),
        ]
        for q, before, limiter, over in cases:
            i = before[0]
            row = dict(n=1, quality=q, position=i, input=hd.INPUTS[i], size=400, before=before,
                       used=[i, limiter, before[2], over], after=[i + 1, limiter, 400, over])
            hd.check_step(row, q, 1, i, hd.INPUTS[i], before)
            for j in (1, 3):
                bad = dict(row, used=row["used"].copy(), after=row["after"].copy())
                bad["used"][j] += 1
                bad["after"][j] += 1
                with self.subTest(q=q, before=before, j=j), self.assertRaises(ValueError):
                    hd.check_step(bad, q, 1, i, hd.INPUTS[i], before)
            with self.assertRaises(ValueError):
                hd.check_step(dict(row, size=401, after=[i + 1, limiter, 401, over]),
                              q, 1, i, hd.INPUTS[i], before)

    def test_error_units(self):
        exact = hd.errors([0, 0, 0, 0, 0, 0], 4)
        self.assertEqual(exact["mse"], 0)
        self.assertEqual(exact["psnr"], "inf")
        # Signed differences +1, 0, -3, 0 with one changed sample hitting zero.
        stats = hd.errors([2, -2, 10, 3, 1, 0], 4)
        self.assertEqual(stats["mse"], 2.5)
        self.assertEqual(stats["bias"], -0.5)
        self.assertAlmostEqual(stats["psnr"], 10 * math.log10(1023 ** 2 / 2.5))
        for bad in ([1, 1, 0, 1, 0, 0], [1, 1, 1, 1024, 0, 0],
                    [2, 0, 4, 2, 0, 0], [1, 1, 1, 1, 1, 0],
                    [2, 0, 2, 1, 0, 2],
                    [0, -1, 0, 0, 0, 0], [2, 0, 2, 1, 1, 2],
                    [1, True, 1, 1, 0, 0], [1, 2, 1, 1, 0, 0]):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                hd.errors(bad, 4)

    def test_pooled_halfway_values_round_from_exact_totals(self):
        # Four chroma planes contain 4,147,200 samples. Division as a
        # binary float can place a true decimal tie just below halfway.
        def one_plane(v):
            return {"source": [None, v, None]}

        for changed, signed, sse, peak, field, expected in [
            (227286, -227286, 227286, 1, 6, "-0.054804688"),
            (949734, 2849202, 8547606, 3, 7, "2.061054688"),
            (486, -486, 486, 1, 6, "-0.000117188"),
            (162, 162, 162, 1, 6, "0.000039062"),
        ]:
            with self.subTest(signed=signed, sse=sse):
                rows = [one_plane([changed, signed, sse, peak, 0, 0])]
                rows.extend(one_plane([0] * 6) for _ in range(3))
                result = hd.pooled(rows, 1, "source")
                self.assertEqual(result[:6], [changed, signed, sse, peak, 0, 0])
                self.assertEqual(result[field], expected)

    def test_bounded_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / "report"
            p.write_bytes(b"test")
            self.assertEqual(hd.read_file(p, 4), b"test")
            with self.assertRaises(ValueError):
                hd.read_file(p, 3)
            (root / "link").symlink_to(p)
            refused = [root, root / "link", root / "absent"]
            if os.name == "nt":
                with self.assertRaisesRegex(ValueError, "file extent"):
                    hd.read_file(p, 5, exact=True)
            else:
                os.mkfifo(root / "fifo")
                refused.append(root / "fifo")
            for f in refused:
                with self.subTest(path=f.name), self.assertRaises((ValueError, OSError)):
                    hd.read_file(f, 4)

    def test_measurement_bounds(self):
        first = dict(ns=[10, 20, 30, 40], rss=3 * hd.FRAME, capacity=hd.FRAME)
        second = dict(first, rss=4 * hd.FRAME)
        hd.measurements([first, second], 201)
        for last, elapsed in [(second, 199), (second, 200),
                              (dict(second, rss=first["rss"] - 1), 201),
                              (dict(second, capacity=hd.FRAME + 1), 201)]:
            with self.subTest(last=last, elapsed=elapsed), self.assertRaises(ValueError):
                hd.measurements([first, last], elapsed)

    def test_pinned_conversion(self):
        def floating(word):
            value, = struct.unpack("<e", struct.pack("<H", word))
            if not math.isfinite(value):
                return None
            v = min(1.0, max(0.0, value))
            return int(0.5 + 255 * (4.5*v if v < 0.018 else 1.099*v**0.45 - 0.099))
        self.assertEqual(list(map(hd.transfer, range(65536))), list(map(floating, range(65536))))
        self.assertEqual(len(set(hd.PLATES)), 4)
        self.assertEqual(len(set(hd.INPUTS)), 4)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "02_3a_00640.exr"
            with first.open("xb") as f:
                f.truncate(53119147)
            with self.assertRaisesRegex(ValueError, "EXR digest"):
                hd.crop(root)
            first.rename(root / "bad")
            first.symlink_to("bad")
            if os.name == "nt":
                with self.assertRaisesRegex(ValueError, "linked or unexpected filesystem entry"):
                    hd.crop(root)
            else:
                with self.assertRaises(OSError):
                    hd.crop(root)

    @unittest.skipUnless(os.environ.get("HYPERCINE_ADAPTIVE_PROBE"), "optional Mac executable")
    def test_real_packet_and_bad_fresh_decode(self):
        exe = os.environ["HYPERCINE_ADAPTIVE_PROBE"]
        source = b"\x40\0" * hd.SAMPLES[0] + b"\0\x02" * hd.SAMPLES[0]
        self.assertEqual(hd.one(exe, "prepare", bytes(4 * hd.FRAME), 4 * hd.FRAME), source * 4)
        # Present a wrong fresh result. The first valid packet and trace
        # are available for controls, but position 1 must never be reached.
        result = subprocess.run([exe, "cpu", "6"], input=source * 4 + b"\xff" * hd.FRAME,
                                capture_output=True, timeout=30)
        self.assertEqual((result.returncode, result.stderr), (1, b"FAIL fresh decoder\n"))
        header, packet = result.stdout.split(b"\n", 1)
        row = json.loads(header)
        hd.check_row(row, "cpu", 6, 1, 0, hd.sha(source), [0, 4, 0, 0])
        hd.packet_check(packet, row)
        actual = hd.one(exe, "repeat", struct.pack("<I", len(packet)) + packet, hd.FRAME)
        self.assertEqual(hd.sha(actual), row["output"])
        bands = hd.parse_sample(packet)["bands"]
        framing = [b["chunk_offset"] - distance for b in bands if b["subband"]
                   for distance in (25, 21, 17, 9)]
        for offset in [5, 11, 15, 19, 51, 63, 71, 87, 95, 99, 112, 137, 171, 192, 195,
                       199, 203, 207, 211, 711, 715, 719, 723, 727, 731, len(packet)-1, *framing]:
            bad = bytearray(packet)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                hd.packet_check(bad, row)
        for k in ("quant", "scale"):
            for j in range(36):
                bad = row[k].copy()
                bad[j] += 1
                with self.subTest(key=k, index=j), self.assertRaises(ValueError):
                    other = dict(row, **{k: bad})
                    hd.check_row(other, "cpu", 6, 1, 0, hd.sha(source), [0, 4, 0, 0])
                    hd.packet_check(packet, other)
        with self.assertRaisesRegex(ValueError, "fields"):
            hd.check_row(row, "apple", 6, 1, 0, hd.sha(source), [0, 4, 0, 0])

    def test_decode_protocol(self):
        exe = os.environ.get("HYPERCINE_ADAPTIVE_PROBE")
        if not exe:
            self.skipTest("set HYPERCINE_ADAPTIVE_PROBE to run the binary checks")
        for args, data in [([], b""), (["prepare"], b"short"), (["repeat"], b""),
                           (["repeat"], struct.pack("<I", 0xffffffff)),
                           (["repeat"], struct.pack("<I", 32) + bytes(33)),
                           (["cpu", "0"], b""), (["cpu", "6x"], b""),
                           (["cpu", "6"], bytes(100)), (["gpu", "6"], b"")]:
            result = subprocess.run([exe, *args], input=data, capture_output=True, timeout=30)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertTrue(result.stderr.startswith(b"FAIL "))
        result = subprocess.run([exe, "controls"], input=b"", capture_output=True, timeout=30)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, b"[2,-2,10,3,1,0]\n", b""))


if __name__ == "__main__":
    unittest.main()
