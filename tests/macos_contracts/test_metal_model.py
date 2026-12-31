# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
import ast
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import metal_budget

class ModelContract(unittest.TestCase):
    def test_acceptance_checks_survive_optimization(self):
        source = Path(metal_budget.__file__).read_text()
        self.assertFalse(any(isinstance(node, ast.Assert) for node in ast.walk(ast.parse(source))))

    def test_faulty_padding_accounting_fails(self):
        original=metal_budget.budget
        def corrupt(width,height,padding=0):
            row=original(width,height,padding)
            if padding:
                row['resident_bytes']+=1
            return row
        with patch.object(metal_budget,'budget',side_effect=corrupt):
            with self.assertRaisesRegex(ValueError,'padding accounting'):
                metal_budget.main()

    def test_padding_and_buffer_count(self):
        for w, h in [(1920,1080), (3840,2160), (7680,4320), (12288,8040), (17520,8040)]:
            row, padded = metal_budget.budget(w,h), metal_budget.budget(w,h,16)
            self.assertEqual(row['buffer_count'],42)
            self.assertEqual(padded['resident_bytes']-row['resident_bytes'],16*(h-1))

    def test_receipt_describes_reviewed_sources(self):
        data = json.loads(metal_budget.REPORT.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], 2)
        self.assertEqual(data["source_sha256"], data["sources"]["src/metal/filmscan3_metal.mm"])
        self.assertTrue({"src/core/filmscan3_memory.cpp", "src/core/filmscan3_memory.h",
                         "src/core/filmscan3_backend.cpp", "src/core/filmscan3_writer.h",
                         "include/hypercine/standalone.h", "include/hypercine/filmscan3.h"}
                        <= data["sources"].keys())
        self.assertNotIn("rejects 4K+", json.dumps(data))
        metal_budget.check_report(metal_budget.REPORT)

    def test_independent_inventory_and_limits(self):
        data = metal_budget.document()
        self.assertEqual(data["writer_payload_limit_bytes"], 67_108_860)
        self.assertEqual(data["pixel_limit"], 8_294_400)
        expected = [
            (1920, 1080, 31622400, 8294400, 16605184),
            (3840, 2160, 126489600, 33177600, 66371584),
            (7680, 4320, 505958400, 132710400, 265437184),
            (12288, 8040, 1506631680, 395182080, 790380544),
            (17520, 8040, 2148545280, 563443200, 1126902784),
        ]
        self.assertEqual((len(data["rows"]), len(data["native_rows"])), (5, 5))
        for i, (w, h, total, largest, capacity) in enumerate(expected):
            bgra, native = data["rows"][i], data["native_rows"][i]
            for row in (bgra, native):
                self.assertEqual((row["width"], row["height"]), (w, h))
                self.assertIs(row["form_ok"], i != 4)
                self.assertIs(row["pixel_budget_ok"], i < 2)
                self.assertIs(row["sample_capacity_fits_writer"], i < 2)
                self.assertEqual(row["sample_capacity_bytes"], capacity)
                self.assertIs(row["input_index_fits_uint32"], True)
                self.assertEqual(row["status"], "ESTIMATE_ONLY")
            self.assertEqual((bgra["resident_bytes"], bgra["largest_buffer_bytes"]), (total, largest))
            self.assertEqual((bgra["stride_bytes"], bgra["input_index_product"]), (w * 4, w * h * 4))
            self.assertEqual(native["buffer_count"], 41)
            self.assertEqual(native["stride_bytes"], 0)
            self.assertEqual(native["resident_bytes"], total - w * h * 4)
            self.assertEqual(native["largest_buffer_bytes"], w * h * 2)
            self.assertEqual(native["input_index_product"], w * h)
        # A legal shape above the pixel budget can still fit the writer.
        row = metal_budget.budget(3840, 2168)
        self.assertTrue(row["form_ok"] and row["sample_capacity_fits_writer"])
        self.assertFalse(row["pixel_budget_ok"])

    def test_two_slot_stride_changes(self):
        data = metal_budget.document()
        self.assertEqual([x["minimum_overlap_bytes"] for x in data["transitions"]],
                         [158112000, 632448000, 2012590080, 3655176960])
        self.assertEqual(data["stride_replacement"], [
            dict(width=1920, height=1080, padding_bytes=16, two_tight_bytes=63244800,
                 padded_bytes=31639664, same_slot_overlap_bytes=63262064, aggregate_bytes=94884464),
            dict(width=3840, height=2160, padding_bytes=16, two_tight_bytes=252979200,
                 padded_bytes=126524144, same_slot_overlap_bytes=253013744, aggregate_bytes=379503344),
        ])

    def test_stale_or_altered_record_fails(self):
        doc = metal_budget.document()
        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "record.json"
            def write(data):
                filename.write_bytes((json.dumps(data, indent=2) + "\n").encode())
            write(doc)
            metal_budget.check_report(filename)
            for section, key, wrong in [
                    ("rows", "buffer_count", 41), ("rows", "buffer_count", 43),
                    ("native_rows", "buffer_count", 42), ("rows", "form_ok", 1),
                    ("rows", "stride_bytes", 7681), ("rows", "resident_bytes", 31622399),
                    ("native_rows", "input_index_product", 4147200),
                    ("transitions", "minimum_overlap_bytes", 126489600),
                    ("stride_replacement", "aggregate_bytes", 63262064)]:
                with self.subTest(section=section, key=key, wrong=wrong):
                    damaged = copy.deepcopy(doc)
                    damaged[section][0][key] = wrong
                    write(damaged)
                    with self.assertRaises(ValueError):
                        metal_budget.check_report(filename)
            for path in doc["sources"]:
                damaged = copy.deepcopy(doc)
                damaged["sources"][path] = "0" * 64
                write(damaged)
                with self.subTest(path=path), self.assertRaises(ValueError):
                    metal_budget.check_report(filename)
            write(doc)
            with filename.open("ab") as out:
                out.write(b"{}")
            with self.assertRaises(ValueError):
                metal_budget.check_report(filename)

    def test_integer_and_alignment_boundaries(self):
        for w, h in ((128, 24), (128, 65528), (65408, 24)):
            self.assertTrue(metal_budget.budget(w, h)["form_ok"])
        for w, h in ((124, 24), (128, 16), (128, 25), (132, 24),
                     (65536, 24), (128, 65536)):
            self.assertFalse(metal_budget.budget(w, h)["form_ok"])
        for args in [(0, 24), (128, -1), (False, 24), (128, 24.0), (128, 24, True),
                     (128, 24, -16), (128, 24, 1), (128, 24, 15), (128, 24, 17),
                     (1 << 62, 1), (128, 1 << 55), (128, 24, 1 << 64)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                metal_budget.budget(*args)
        self.assertFalse(metal_budget.budget(32768, 32768)["input_index_fits_uint32"])
        self.assertTrue(metal_budget.native_budget(32768, 32768)["input_index_fits_uint32"])
        self.assertFalse(metal_budget.native_budget(65536, 65536)["input_index_fits_uint32"])
        self.assertEqual(metal_budget.checked_sum((1 << 64) - 2, 1), (1 << 64) - 1)
        with self.assertRaises(ValueError):
            metal_budget.checked_sum((1 << 64) - 1, 1)

    def test_bad_inventory_stops_generation(self):
        for fn, count in (("budget", 41), ("budget", 43), ("native_budget", 42)):
            original = getattr(metal_budget, fn)

            def damaged(*args):
                return dict(original(*args), buffer_count=count)

            with self.subTest(fn=fn, count=count), patch.object(metal_budget, fn, damaged):
                with self.assertRaisesRegex(ValueError, "inventory"):
                    metal_budget.document()

    def test_native_pitch_and_checked_limits(self):
        with self.assertRaises(ValueError):
            metal_budget._workspace(1920, 1080, 16, True)
        for arg in (None, "1", True, 1.0, -1):
            with self.subTest(value=arg), self.assertRaises(ValueError):
                metal_budget.checked_sum(arg, 12)
        # Model only. This width deliberately fails the shape check.
        at = metal_budget.native_budget(1, 8386559)
        over = metal_budget.native_budget(1, 8386560)
        self.assertEqual(at["sample_capacity_bytes"], 67_108_856)
        self.assertTrue(at["sample_capacity_fits_writer"])
        self.assertEqual(over["sample_capacity_bytes"], 67_108_864)
        self.assertFalse(over["sample_capacity_fits_writer"])
        self.assertFalse(at["form_ok"] or over["form_ok"])


if __name__ == '__main__':
    unittest.main()
