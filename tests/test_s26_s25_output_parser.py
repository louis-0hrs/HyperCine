#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S26 negative controls for the shared strict S25 output parser and the
# explicit opt-in llvmpipe environment. Portable: no Vulkan loader, device or
# binary is required. The cases cover invalid, duplicate, missing, mismatched
# and no-op rows; every failure must raise or exit non-zero, never skip.

import importlib.util
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load %s" % filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


parser = _load("hypercine_s26_s25_output_test", "s26_s25_output.py")
wrapper = _load(
    "hypercine_s26_llvmpipe_wrapper_test",
    "test_vulkan_host_cached_memory_4k_llvmpipe.py",
)

CASES_LINE = "S25 cases=3 samples=33177600 wall_checks=3 checks=6"
WALL_LINE = (
    "S25 wall_ms color=154.9 wavelet_h=107.4 wavelet_v=107.6 "
    "ceilings=260.0/150.0/170.0"
)
RESULT_LINE = (
    "S25 RESULT: PASS (3 parity cases, 33177600 samples, "
    "3 host-cached 4K wall ceilings; host-specific llvmpipe (LLVM 19.1.7, 256 bits))"
)
VALID = [CASES_LINE, WALL_LINE, RESULT_LINE]


def text(lines):
    return "\n".join(lines) + "\n"


class StrictParserTest(unittest.TestCase):
    def assertRejected(self, lines, fragment=None):
        with self.assertRaises(parser.OutputError) as caught:
            parser.parse_s25_output(text(lines))
        if fragment is not None:
            self.assertIn(fragment, str(caught.exception))

    def test_accepts_complete_valid_rows(self):
        parsed = parser.parse_s25_output(text(VALID))
        self.assertEqual(parsed.cases, 3)
        self.assertEqual(parsed.samples, 33177600)
        self.assertEqual(parsed.wall_checks, 3)
        self.assertEqual(parsed.checks, 6)
        self.assertEqual(
            [row.phase for row in parsed.walls],
            ["color", "wavelet_h", "wavelet_v"],
        )
        self.assertEqual(
            [row.wall_ms for row in parsed.walls], [154.9, 107.4, 107.6]
        )
        self.assertEqual(
            [row.ceiling_ms for row in parsed.walls], [260.0, 150.0, 170.0]
        )
        self.assertEqual(parsed.device, "llvmpipe (LLVM 19.1.7, 256 bits)")

    def test_accepts_blank_lines(self):
        parsed = parser.parse_s25_output(text([""] + VALID + [""]))
        self.assertEqual(parsed.checks, 6)

    def test_rejects_nan(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace("color=154.9", "color=nan"), RESULT_LINE],
            "not a finite number",
        )

    def test_rejects_inf(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace("wavelet_h=107.4", "wavelet_h=inf"), RESULT_LINE],
            "not a finite number",
        )

    def test_rejects_zero(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace("color=154.9", "color=0.0"), RESULT_LINE],
            "not positive",
        )

    def test_rejects_negative(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace("color=154.9", "color=-1.0"), RESULT_LINE],
            "not positive",
        )

    def test_rejects_duplicate_color_line(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE, WALL_LINE, RESULT_LINE],
            "duplicate S25 wall_ms phase color",
        )

    def test_rejects_duplicate_color_field(self):
        duplicate = WALL_LINE.replace(
            "color=154.9", "color=154.9 color=155.0"
        )
        self.assertRejected([CASES_LINE, duplicate, RESULT_LINE], "duplicate")

    def test_rejects_missing_wall_line(self):
        self.assertRejected([CASES_LINE, RESULT_LINE], "missing S25 wall_ms line")

    def test_rejects_missing_phase(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace(" wavelet_v=107.6", ""), RESULT_LINE],
            "missing phase(s) wavelet_v",
        )

    def test_rejects_missing_ceilings(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace(" ceilings=260.0/150.0/170.0", ""), RESULT_LINE],
            "missing ceilings",
        )

    def test_rejects_short_ceilings(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace("260.0/150.0/170.0", "260.0/150.0"), RESULT_LINE],
            "ceilings must list exactly 3 values",
        )

    def test_rejects_wrong_ceilings(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace("260.0/150.0/170.0", "260.0/150.0/170.1"), RESULT_LINE],
            "unexpected ceilings",
        )

    def test_rejects_wall_over_ceiling(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE.replace("color=154.9", "color=260.1"), RESULT_LINE],
            "over ceiling",
        )

    def test_rejects_missing_cases_line(self):
        self.assertRejected([WALL_LINE, RESULT_LINE], "missing S25 cases line")

    def test_rejects_missing_result_line(self):
        self.assertRejected([CASES_LINE, WALL_LINE], "missing S25 RESULT: PASS line")

    def test_rejects_malformed_cases_line(self):
        self.assertRejected(
            [CASES_LINE.replace(" checks=6", ""), WALL_LINE, RESULT_LINE],
            "malformed S25 cases line",
        )

    def test_rejects_duplicate_cases_line(self):
        self.assertRejected(
            [CASES_LINE, CASES_LINE, WALL_LINE, RESULT_LINE],
            "duplicate S25 cases line",
        )

    def test_rejects_result_count_mismatch(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE, RESULT_LINE.replace("3 parity cases", "2 parity cases")],
            "does not match cases line",
        )

    def test_rejects_noop_empty_output(self):
        self.assertRejected(["", ""], "missing S25 cases line")

    def test_rejects_noop_zero_counts(self):
        self.assertRejected(
            [CASES_LINE.replace("cases=3 samples=33177600 wall_checks=3 checks=6",
                                "cases=0 samples=0 wall_checks=0 checks=0"),
             WALL_LINE, RESULT_LINE],
            "unexpected cases=0",
        )

    def test_rejects_mismatch_line(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE, "MISMATCH case=color,plane=Y,x=1,y=2", RESULT_LINE],
            "MISMATCH",
        )

    def test_rejects_fail_result(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE, "S25 RESULT: FAIL (parity_ok=0 wall_ok=0 failures=1 samples=33177600)"],
            "S25 reported FAIL",
        )

    def test_rejects_unknown_line(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE, RESULT_LINE, "warning: device fallback"],
            "unexpected output line",
        )

    def test_rejects_non_llvmpipe_device(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE, RESULT_LINE.replace("llvmpipe (LLVM 19.1.7, 256 bits)", "NVIDIA A2")],
            "device is not llvmpipe",
        )

    def test_rejects_mismatched_device_identity(self):
        with self.assertRaises(parser.OutputError) as caught:
            parser.parse_s25_output(text(VALID), expected_device="llvmpipe (other)")
        self.assertIn("mismatched device identity", str(caught.exception))

    def test_rejects_duplicate_result_line(self):
        self.assertRejected(
            [CASES_LINE, WALL_LINE, RESULT_LINE, RESULT_LINE],
            "duplicate S25 RESULT: PASS line",
        )

    def test_s26_device_line_matches(self):
        parsed = parser.parse_s25_output(text(VALID))
        row = parser.s26_device_line(parsed)
        self.assertEqual(parser.verify_s26_device_line(row, parsed), parsed.device)

    def test_rejects_s26_device_mismatch(self):
        parsed = parser.parse_s25_output(text(VALID))
        row = 'S26 device="llvmpipe other" cases=3 samples=33177600 wall_checks=3'
        with self.assertRaises(parser.OutputError) as caught:
            parser.verify_s26_device_line(row, parsed)
        self.assertIn("mismatched device identity", str(caught.exception))

    def test_rejects_s26_device_not_llvmpipe(self):
        parsed = parser.parse_s25_output(text(VALID))
        row = 'S26 device="NVIDIA A2" cases=3 samples=33177600 wall_checks=3'
        with self.assertRaises(parser.OutputError) as caught:
            parser.verify_s26_device_line(row, parsed)
        self.assertIn("device is not llvmpipe", str(caught.exception))


class OptInLaneTest(unittest.TestCase):
    def test_missing_lane_is_fail_closed(self):
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({})
        self.assertIn("HYPERCINE_LLVMPIPE_ICD is not set", str(caught.exception))

    def test_inherited_nvidia_vk_selectors_do_not_slip_through(self):
        icd = "/explicit/lane/lvp_icd.json"
        env = {
            "PATH": "/usr/bin",
            "HYPERCINE_LLVMPIPE_ICD": icd,
            "VK_DRIVER_FILES": "/inherited/nvidia/nvidia_icd.json",
            "VK_ICD_FILENAMES": "/inherited/nvidia/nvidia_icd.json",
            "VK_ADD_DRIVER_FILES": "/inherited/nvidia/extra.json",
            "VK_ADD_ICD_FILENAMES": "/inherited/nvidia/extra.json",
            "VK_LOADER_DRIVERS_SELECT": "nvidia*",
            "VK_LOADER_DRIVERS_DISABLE": "lvp*",
        }
        child_env = wrapper.build_child_env(env, icd)
        self.assertEqual(wrapper.verify_child_env(child_env, icd), wrapper.ENV_LINE)
        self.assertEqual(child_env["VK_DRIVER_FILES"], icd)
        self.assertEqual(child_env["VK_ICD_FILENAMES"], icd)
        for name in wrapper.VK_ALL:
            if name not in wrapper.VK_PINNED:
                self.assertNotIn(name, child_env)
        self.assertNotIn("nvidia", child_env["VK_DRIVER_FILES"])
        self.assertNotIn("nvidia", child_env["VK_ICD_FILENAMES"])

    def test_leftover_selector_is_rejected(self):
        icd = "/explicit/lane/lvp_icd.json"
        child_env = wrapper.build_child_env({}, icd)
        child_env["VK_LOADER_DRIVERS_SELECT"] = "nvidia*"
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.verify_child_env(child_env, icd)
        self.assertIn("VK_LOADER_DRIVERS_SELECT", str(caught.exception))

    def test_wrapper_exits_one_without_explicit_lane(self):
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "VK_DRIVER_FILES": "/inherited/nvidia/nvidia_icd.json",
            "VK_ICD_FILENAMES": "/inherited/nvidia/nvidia_icd.json",
        }
        proc = subprocess.run(
            [sys.executable, "-B", wrapper.__file__, sys.executable],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("HYPERCINE_LLVMPIPE_ICD is not set", proc.stdout)
        self.assertNotIn("S26 RESULT: PASS", proc.stdout)


if __name__ == "__main__":
    unittest.main()
