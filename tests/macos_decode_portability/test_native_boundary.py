# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Portable controls for the fixed P7.A audit. No native decode is implied."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import check_native_boundary as audit


class BoundaryTests(unittest.TestCase):
    def test_inventory(self):
        base = audit.baseline
        avi = (base.ROOT / base.FIXTURE).read_bytes()
        index = base.load_object((base.ROOT / "docs/validation/macos-decode-p7/public-sdk-fixture.json")
                                 .read_text(encoding="utf-8"))["packets"]
        self.assertEqual(len(list(audit.packets(avi, index))), 24)
        for entries in (index[::-1], index[:-1], index + index[:1],
                        [dict(index[0], size="0")] + index[1:]):
            with self.assertRaises(ValueError):
                list(audit.packets(avi, entries))
        for pos in (4104, 4108, 4112, 4116, 6868703, 6868704):
            changed = bytearray(avi)
            changed[pos] ^= 1
            with self.subTest(offset=pos), self.assertRaises(ValueError):
                list(audit.packets(changed, index))

    def test_complete_replay_and_pin(self):
        path = Path(__file__).resolve()
        pin = audit.baseline.sha(path.read_bytes())
        with patch.object(audit.compat_process, "run_bounded") as run:
            with self.assertRaises(ValueError):
                audit.verify(path, "0" * 64)
            run.assert_not_called()
            for bad in (b"", audit.OBSERVATION[:-1], audit.OBSERVATION + b"extra",
                        audit.OBSERVATION.replace(b"96", b"95"),
                        audit.OBSERVATION.replace(b"pictures=0", b"pictures=1")):
                run.reset_mock()
                run.side_effect = [audit.OBSERVATION, bad]
                with self.assertRaises(ValueError):
                    audit.verify(path, pin)
                self.assertEqual(run.call_count, 2)

    def test_isolated_replays_and_changed_executable(self):
        source = audit.prepare()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "probe"
            path.write_bytes(b"first")
            pin = audit.baseline.sha(path.read_bytes())
            seen = []

            def replay(args, **opts):
                staged = Path(args[1])
                self.assertEqual(staged.read_bytes(), source)
                self.assertNotIn(staged.parent, seen)
                seen.append(staged.parent)
                if len(seen) == 2:
                    path.write_bytes(b"second")
                return audit.OBSERVATION

            with patch.object(audit.compat_process, "run_bounded", side_effect=replay):
                with self.assertRaises(ValueError):
                    audit.verify(path, pin)
            self.assertEqual(len(seen), 2)
            self.assertFalse(any(parent.exists() for parent in seen))

    def test_cli_has_no_implicit_success_or_path_echo(self):
        for args in ([], ["missing-marker", "pin"], ["--verify-refusal", "missing-marker", "pin"],
                     ["--verify-fields", "missing-marker", "pin"]):
            with patch.object(sys, "argv", ["check"] + args), self.assertRaises(SystemExit) as caught:
                audit.main()
            self.assertEqual(caught.exception.code, "P7.A observation unavailable or changed.")

    def test_field_inventory_and_error_categories(self):
        rows = [line.split() for line in audit.FIELDS.splitlines()]
        self.assertEqual(len(rows), 41)
        self.assertEqual(rows.pop(), [b"requests=160", b"accepted=24", b"invalid=80",
                                      b"unsupported=56", b"recoveries=136", b"exact_values=4456448"])
        cases = {(fmt, extra): (size, status) for fmt, extra, size, status in rows}
        self.assertEqual(len(cases), 40)
        for fmt in (b"-71/12", b"-71/120", b"71/12", b"71/120"):
            for extra in (b"none", b"-80/0", b"-80/0,-80/0", b"-93/0", b"-93/1",
                          b"-92/1", b"-92/2", b"-92/1,-93/0", b"-92/2,-93/0", b"-92/2,-93/1"):
                words = 0 if extra == b"none" else 1 + extra.count(b",")
                size, status = cases[fmt, extra]
                self.assertEqual(int(size), 9184 + 4 * words)
                if not fmt.startswith(b"-"):
                    self.assertEqual(status, b"InvalidSample")
                elif b"-9" in extra:
                    self.assertEqual(status, b"UnsupportedEncodingMode")
                else:
                    self.assertEqual(status, b"Ready")

    def test_fields_use_only_the_pinned_control(self):
        path = Path(__file__).resolve()
        pin = audit.baseline.sha(path.read_bytes())
        calls = []

        def replay(args, **opts):
            self.assertEqual(args[:2], [str(path), "--control-fields"])
            self.assertEqual(opts, dict(timeout=30, stdout_limit=len(audit.FIELDS),
                                        reject_any_stderr=True))
            staged = Path(args[2])
            self.assertNotIn(staged.parent, calls)
            calls.append(staged.parent)
            data = staged.read_bytes()
            self.assertEqual(len(data), 9184 + 65536)
            self.assertEqual(audit.baseline.sha(data[:9184]), audit.CONTROL)
            self.assertEqual(audit.baseline.sha(data[9184:]), audit.PIXELS)
            return audit.FIELDS

        with patch.object(audit, "prepare", side_effect=AssertionError("unexpected AVI read")), \
                patch.object(audit.compat_process, "run_bounded", side_effect=replay):
            audit.verify(path, pin, fields=True)
        self.assertEqual(len(calls), 2)
        self.assertFalse(any(folder.exists() for folder in calls))

    def test_staged_input_changed_in_second_process(self):
        path = Path(__file__).resolve()
        pin = audit.baseline.sha(path.read_bytes())

        def replay(args, **opts):
            if run.call_count == 2:
                staged = Path(args[-1])
                data = staged.read_bytes()
                staged.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            return audit.FIELDS if fields else audit.OBSERVATION

        for fields in (False, True):
            with self.subTest(fields=fields), \
                    patch.object(audit.compat_process, "run_bounded", side_effect=replay) as run:
                with self.assertRaises(ValueError):
                    audit.verify(path, pin, fields=fields)
                self.assertEqual(run.call_count, 2)

    def test_field_replay_cannot_report_partial_or_mixed_results(self):
        path = Path(__file__).resolve()
        pin = audit.baseline.sha(path.read_bytes())
        report = audit.FIELDS
        rows = report.splitlines(keepends=True)
        with patch.object(audit.compat_process, "run_bounded") as run:
            with self.assertRaises(ValueError):
                audit.verify(path, "0" * 64, fields=True)
            run.assert_not_called()
            for bad in (audit.OBSERVATION, b"".join(rows[1:]), b"".join(rows[::-1]),
                        report.replace(b"-93/0", b"-93/1", 1), report.replace(b"9188", b"9192", 1),
                        report.replace(b"UnsupportedEncodingMode", b"InvalidSample", 1),
                        report.replace(b"Ready", b"InvalidSample", 1),
                        report.replace(b"recoveries=136", b"recoveries=135"), report + b"x"):
                run.reset_mock()
                run.side_effect = [report, bad]
                with self.assertRaises(ValueError):
                    audit.verify(path, pin, fields=True)
                self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()
