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
                staged.write_bytes(b"changed")
                if len(seen) == 2:
                    path.write_bytes(b"second")
                return audit.OBSERVATION

            with patch.object(audit.compat_process, "run_bounded", side_effect=replay):
                with self.assertRaises(ValueError):
                    audit.verify(path, pin)
            self.assertEqual(len(seen), 2)
            self.assertFalse(any(parent.exists() for parent in seen))

    def test_cli_has_no_implicit_success_or_path_echo(self):
        for args in ([], ["missing-marker", "pin"], ["--verify-refusal", "missing-marker", "pin"]):
            with patch.object(sys, "argv", ["check"] + args), self.assertRaises(SystemExit) as caught:
                audit.main()
            self.assertEqual(caught.exception.code, "P7.A observation unavailable or changed.")


if __name__ == "__main__":
    unittest.main()
