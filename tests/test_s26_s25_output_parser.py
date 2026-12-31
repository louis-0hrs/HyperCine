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
import json
import os
import subprocess
import sys
import tempfile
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

CASES_LINE = "S25 cases=3 samples=33177600 wall_checks=3 checks=18"
WALL_LINE = (
    "S25 wall_ms color=154.9 wavelet_h=107.4 wavelet_v=107.6 "
    "ceilings=260.0/150.0/170.0"
)
RESULT_LINE = (
    "S25 RESULT: PASS (3 parity cases, 33177600 samples, "
    "3 host-cached 4K wall ceilings, 12 negative controls; "
    "host-specific llvmpipe (LLVM 19.1.7, 256 bits))"
)
MEASURED_CHECKS_LINE = (
    "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8"
)
MEASURED_SAMPLES_LINE = (
    "S25 measured_samples color=132710400 wavelet_h=66355200 "
    "wavelet_v=66355200 poison=0x5A5A"
)
QUALIFICATION_LINE = (
    "S25 LLVMPIPE_QUALIFICATION: PASS (software llvmpipe identity; "
    "3/3 timed calls within ceilings 260.0/150.0/170.0)"
)
NEGATIVE_LINES = [
    "S25 NEGATIVE: held color poison+input change",
    "S25 NEGATIVE: held wavelet_h poison+input change",
    "S25 NEGATIVE: held wavelet_v poison+input change",
    "S25 NEGATIVE: rejected color partial planes (only Y written)",
    "S25 NEGATIVE: rejected color one sample changed",
    "S25 NEGATIVE: rejected color post-warmup no-op",
    "S25 NEGATIVE: rejected wavelet_h partial planes (only low written)",
    "S25 NEGATIVE: rejected wavelet_h one sample changed",
    "S25 NEGATIVE: rejected wavelet_h post-warmup no-op",
    "S25 NEGATIVE: rejected wavelet_v partial planes (only low written)",
    "S25 NEGATIVE: rejected wavelet_v one sample changed",
    "S25 NEGATIVE: rejected wavelet_v post-warmup no-op",
]
VALID = [
    *NEGATIVE_LINES,
    CASES_LINE,
    WALL_LINE,
    MEASURED_CHECKS_LINE,
    MEASURED_SAMPLES_LINE,
    QUALIFICATION_LINE,
    RESULT_LINE,
]


def text(lines):
    return "\n".join(lines) + "\n"


MALFORMED_DEVICE = "llvmpipeNOT_A_DEVICE/WRAPPER_SENTINEL_XY"
VALID_MESA_DEVICE = "llvmpipe (LLVM 19.1.7, 256 bits)"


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
        self.assertEqual(parsed.checks, 18)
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
        self.assertEqual(
            parsed.measured_checks,
            (("color", 8, 8), ("wavelet_h", 8, 8), ("wavelet_v", 8, 8)),
        )
        self.assertEqual(
            parsed.measured_samples,
            (
                ("color", 132710400),
                ("wavelet_h", 66355200),
                ("wavelet_v", 66355200),
            ),
        )
        self.assertEqual(parsed.poison, 0x5A5A)
        self.assertEqual(parsed.device, "llvmpipe (LLVM 19.1.7, 256 bits)")

    def test_accepts_blank_lines(self):
        parsed = parser.parse_s25_output(text([""] + VALID + [""]))
        self.assertEqual(parsed.checks, 18)

    def test_rejects_nan(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace("color=154.9", "color=nan"),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "not a finite number",
        )

    def test_rejects_inf(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace("wavelet_h=107.4", "wavelet_h=inf"),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "not a finite number",
        )

    def test_rejects_zero(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace("color=154.9", "color=0.0"),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "not positive",
        )

    def test_rejects_negative(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace("color=154.9", "color=-1.0"),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "not positive",
        )

    def test_rejects_duplicate_color_line(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "duplicate S25 wall_ms phase color",
        )

    def test_rejects_duplicate_color_field(self):
        duplicate = WALL_LINE.replace(
            "color=154.9", "color=154.9 color=155.0"
        )
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                duplicate,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "duplicate",
        )

    def test_rejects_missing_wall_line(self):
        self.assertRejected([*NEGATIVE_LINES, CASES_LINE, RESULT_LINE], "missing S25 wall_ms line")

    def test_rejects_missing_phase(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace(" wavelet_v=107.6", ""),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "missing phase(s) wavelet_v",
        )

    def test_rejects_missing_ceilings(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace(" ceilings=260.0/150.0/170.0", ""),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "missing ceilings",
        )

    def test_rejects_short_ceilings(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace("260.0/150.0/170.0", "260.0/150.0"),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "ceilings must list exactly 3 values",
        )

    def test_rejects_wrong_ceilings(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace("260.0/150.0/170.0", "260.0/150.0/170.1"),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "unexpected ceilings",
        )

    def test_rejects_wall_over_ceiling(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE.replace("color=154.9", "color=260.1"),
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "over ceiling",
        )

    def test_rejects_missing_cases_line(self):
        self.assertRejected([WALL_LINE, RESULT_LINE], "missing S25 cases line")

    def test_rejects_missing_result_line(self):
        self.assertRejected([*NEGATIVE_LINES, CASES_LINE, WALL_LINE], "missing S25 RESULT: PASS line")

    def test_rejects_malformed_cases_line(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE.replace(" checks=18", ""), WALL_LINE, RESULT_LINE],
            "malformed S25 cases line",
        )

    def test_rejects_duplicate_cases_line(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, CASES_LINE, WALL_LINE, RESULT_LINE],
            "duplicate S25 cases line",
        )

    def test_rejects_result_count_mismatch(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE.replace("3 parity cases", "2 parity cases"),
            ],
            "does not match cases line",
        )

    def test_rejects_noop_empty_output(self):
        self.assertRejected(["", ""], "missing S25 cases line")

    def test_rejects_noop_zero_counts(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE.replace("cases=3 samples=33177600 wall_checks=3 checks=18",
                                "cases=0 samples=0 wall_checks=0 checks=0"),
             WALL_LINE, MEASURED_CHECKS_LINE, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "unexpected cases=0",
        )

    def test_rejects_mismatch_line(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, "MISMATCH case=color,plane=Y,x=1,y=2", RESULT_LINE],
            "MISMATCH",
        )

    def test_rejects_fail_result(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, "S25 RESULT: FAIL (parity_ok=0 wall_ok=0 failures=1 samples=33177600)"],
            "S25 reported FAIL",
        )

    def test_rejects_unknown_line(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, RESULT_LINE, "warning: device fallback"],
            "unexpected output line",
        )

    def test_rejects_non_llvmpipe_device(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE.replace(
                    "llvmpipe (LLVM 19.1.7, 256 bits)", "NVIDIA A2"
                ),
            ],
            "device is not llvmpipe",
        )

    def test_rejects_mismatched_device_identity(self):
        with self.assertRaises(parser.OutputError) as caught:
            parser.parse_s25_output(text(VALID), expected_device="llvmpipe (other)")
        self.assertIn("mismatched device identity", str(caught.exception))

    def test_accepts_canonical_llvmpipe_device_names(self):
        for device in ("llvmpipe", VALID_MESA_DEVICE,
                       "llvmpipe (LLVM 18.0.0, 128 bits)"):
            with self.subTest(device=device):
                lines = [
                    RESULT_LINE.replace(VALID_MESA_DEVICE, device)
                    if line == RESULT_LINE else line
                    for line in VALID
                ]
                parsed = parser.parse_s25_output(text(lines))
                self.assertEqual(parsed.device, device)
                self.assertEqual(parser.s26_device_line(parsed).split('"')[1],
                                 device)

    def test_rejects_malformed_llvmpipe_device_suffix(self):
        for device in (
            MALFORMED_DEVICE,
            "llvmpipe (LLVM 19.1.7, 256 bits) extra",
            "llvmpipe (LLVM 19.1.7, 256 bits",
            "llvmpipe /usr/lib/llvmpipe",
            "llvmpipe\t",
            "llvmpipe\x1b[31m",
            "llvmpipe (LLVM 19.1.7, 0 bits)",
            "llvmpipe (LLVM , 256 bits)",
            "llvmpipe (LLVM 19..1, 256 bits)",
        ):
            with self.subTest(device=device):
                self.assertRejected(
                    [
                        line.replace(VALID_MESA_DEVICE, device)
                        if line == RESULT_LINE else line
                        for line in VALID
                    ],
                    "device is not llvmpipe",
                )

    def test_rejects_malformed_s26_device_row(self):
        parsed = parser.parse_s25_output(text(VALID))
        for device in (MALFORMED_DEVICE, "llvmpipe /tmp/x",
                       "llvmpipe\\sentinel", "llvmpipe\x01",
                       "llvmpipe "):
            with self.subTest(device=device):
                row = 'S26 device="%s" cases=3 samples=33177600 wall_checks=3' % device
                with self.assertRaises(parser.OutputError) as caught:
                    parser.verify_s26_device_line(row, parsed)
                self.assertIn("device is not llvmpipe", str(caught.exception))

    def test_accepts_valid_mesa_s26_device_row(self):
        parsed = parser.parse_s25_output(text(VALID))
        row = ('S26 device="%s" cases=3 samples=33177600 wall_checks=3'
               % VALID_MESA_DEVICE)
        self.assertEqual(parser.verify_s26_device_line(row, parsed),
                         VALID_MESA_DEVICE)

    def test_rejects_duplicate_result_line(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, RESULT_LINE, RESULT_LINE],
            "duplicate S25 RESULT: PASS line",
        )

    def test_rejects_missing_qualification_line(self):
        self.assertRejected(
            [*VALID[:-2], RESULT_LINE],
            "missing S25 LLVMPIPE_QUALIFICATION line",
        )

    def test_rejects_duplicate_qualification_line(self):
        self.assertRejected(
            [*VALID[:-1], QUALIFICATION_LINE, RESULT_LINE],
            "duplicate S25 LLVMPIPE_QUALIFICATION line",
        )

    def test_rejects_failed_qualification_line(self):
        bad = QUALIFICATION_LINE.replace(
            "PASS (software llvmpipe identity; 3/3 timed calls within ceilings",
            "FAIL (ceiling check: measured 300.0/100.0/100.0 >",
        )
        self.assertRejected(
            [line if line != QUALIFICATION_LINE else bad for line in VALID],
            "unexpected S25 LLVMPIPE_QUALIFICATION line",
        )

    def test_rejects_missing_measured_checks_line(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "missing S25 measured_checks line",
        )

    def test_rejects_duplicate_measured_checks_line(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "duplicate S25 measured_checks line",
        )

    def test_rejects_missing_measured_samples_line(self):
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_CHECKS_LINE, RESULT_LINE],
            "missing S25 measured_samples line",
        )

    def test_rejects_duplicate_measured_samples_line(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "duplicate S25 measured_samples line",
        )

    def test_rejects_malformed_measured_checks_phase(self):
        bad = MEASURED_CHECKS_LINE.replace("color=8/8", "color=8")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, bad, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "malformed S25 measured_checks color",
        )

    def test_rejects_missing_measured_checks_phase(self):
        bad = MEASURED_CHECKS_LINE.replace(" wavelet_v=8/8", "")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, bad, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "missing field(s) wavelet_v",
        )

    def test_rejects_incomplete_measured_checks(self):
        bad = MEASURED_CHECKS_LINE.replace("color=8/8", "color=7/8")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, bad, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "S25 measured_checks color=7/8 is incomplete",
        )

    def test_rejects_noop_zero_measured_checks(self):
        bad = MEASURED_CHECKS_LINE.replace("color=8/8", "color=0/8")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, bad, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "measured_checks color checked is not positive",
        )

    def test_rejects_wrong_measured_checks_total(self):
        bad = MEASURED_CHECKS_LINE.replace("8/8", "7/7")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, bad, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "unexpected S25 measured_checks color=7/7",
        )

    def test_rejects_duplicate_measured_checks_field(self):
        bad = MEASURED_CHECKS_LINE + " color=8/8"
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, bad, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "duplicate S25 measured_checks field color",
        )

    def test_rejects_malformed_measured_checks_field(self):
        bad = MEASURED_CHECKS_LINE.replace("color=8/8", "color8")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, bad, MEASURED_SAMPLES_LINE, RESULT_LINE],
            "malformed S25 measured_checks field",
        )

    def test_rejects_noop_zero_measured_samples(self):
        bad = MEASURED_SAMPLES_LINE.replace("color=132710400", "color=0")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_CHECKS_LINE, bad, RESULT_LINE],
            "measured_samples color is not positive",
        )

    def test_rejects_measured_samples_mismatch(self):
        bad = MEASURED_SAMPLES_LINE.replace("color=132710400", "color=132710399")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_CHECKS_LINE, bad, RESULT_LINE],
            "does not match samples",
        )

    def test_rejects_missing_measured_samples_field(self):
        bad = MEASURED_SAMPLES_LINE.replace(" poison=0x5A5A", "")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_CHECKS_LINE, bad, RESULT_LINE],
            "missing field(s) poison",
        )

    def test_rejects_malformed_measured_samples_poison(self):
        bad = MEASURED_SAMPLES_LINE.replace("poison=0x5A5A", "poison=0x5A5")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_CHECKS_LINE, bad, RESULT_LINE],
            "malformed measured_samples poison",
        )

    def test_rejects_wrong_measured_samples_poison(self):
        bad = MEASURED_SAMPLES_LINE.replace("poison=0x5A5A", "poison=0x5A5B")
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_CHECKS_LINE, bad, RESULT_LINE],
            "unexpected measured_samples poison 0x5A5B",
        )

    def test_rejects_duplicate_measured_samples_field(self):
        bad = MEASURED_SAMPLES_LINE + " poison=0x5A5A"
        self.assertRejected(
            [*NEGATIVE_LINES, CASES_LINE, WALL_LINE, MEASURED_CHECKS_LINE, bad, RESULT_LINE],
            "duplicate S25 measured_samples field poison",
        )

    def test_rejects_noop_measured_fail_result(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                "S25 RESULT: FAIL (parity_ok=1 measured_ok=0 wall_ok=1 "
                "failures=1 samples=33177600)",
            ],
            "S25 reported FAIL",
        )

    def test_accepts_complete_negative_controls(self):
        parsed = parser.parse_s25_output(text(VALID))
        self.assertEqual(parsed.negative_lines, tuple(NEGATIVE_LINES))

    def test_rejects_missing_negative_control(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES[1:],
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "missing S25 NEGATIVE line(s)",
        )

    def test_rejects_duplicate_negative_control(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                NEGATIVE_LINES[0],
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "duplicate S25 NEGATIVE line",
        )

    def test_rejects_unexpected_negative_control(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES[:-1],
                "S25 NEGATIVE: rejected color unknown control",
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "unexpected S25 NEGATIVE line",
        )

    def test_rejects_negative_control_failure_line(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                "S25 NEGATIVE FAIL: color accepted by parity",
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "S25 reported negative-control failure",
        )

    def test_rejects_checks_without_negative_controls(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE.replace("checks=18", "checks=6"),
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE,
            ],
            "unexpected checks=6, expected 18",
        )

    def test_rejects_result_negative_count_mismatch(self):
        self.assertRejected(
            [
                *NEGATIVE_LINES,
                CASES_LINE,
                WALL_LINE,
                MEASURED_CHECKS_LINE,
                MEASURED_SAMPLES_LINE,
                RESULT_LINE.replace(
                    "12 negative controls", "11 negative controls"
                ),
            ],
            "unexpected RESULT negative controls=11",
        )

    def test_s26_device_line_matches(self):
        parsed = parser.parse_s25_output(text(VALID))
        row = parser.s26_device_line(parsed)
        self.assertEqual(parser.verify_s26_device_line(row, parsed), parsed.device)

    def test_rejects_s26_device_mismatch(self):
        parsed = parser.parse_s25_output(text(VALID))
        row = ('S26 device="llvmpipe (LLVM 18.0.0, 128 bits)" '
               "cases=3 samples=33177600 wall_checks=3")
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
        self.assertEqual(caught.exception.code, "ICD_ENV_UNSET")
        self.assertEqual(caught.exception.env_name, wrapper.ICD_ENV)
        self.assertEqual(str(caught.exception), "ICD_ENV_UNSET")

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
        self.assertEqual(caught.exception.code, "ENV_UNCLEAN")
        self.assertNotIn("nvidia", str(caught.exception))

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
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(
            proc.stdout,
            "S26 RESULT: FAIL (lane=s26-llvmpipe stage=preflight "
            "code=ICD_ENV_UNSET env=HYPERCINE_LLVMPIPE_ICD)\n",
        )
        self.assertNotIn("S26 RESULT: PASS", proc.stdout)
        self.assertNotIn("/inherited/nvidia", proc.stdout)
        self.assertNotIn("/inherited/nvidia", proc.stderr)
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)

    @unittest.skipUnless(os.name == "posix", "sentinel controls require POSIX")
    def test_missing_icd_path_sentinel_is_not_published(self):
        sentinel = "HC_S26_SENTINEL_4b7e1c"
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, sentinel + "_missing.json")
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                wrapper.ICD_ENV: missing,
            }
            proc = subprocess.run(
                [sys.executable, "-B", wrapper.__file__, sys.executable],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(
            proc.stdout,
            "S26 RESULT: FAIL (lane=s26-llvmpipe stage=preflight "
            "code=ICD_MISSING env=HYPERCINE_LLVMPIPE_ICD)\n",
        )
        self.assertNotIn(sentinel, proc.stdout + proc.stderr)
        self.assertNotIn("S26 RESULT: PASS", proc.stdout)

    @unittest.skipUnless(os.name == "posix", "sentinel controls require POSIX")
    def test_child_noise_and_failure_sentinels_are_not_published(self):
        sentinel = "HC_S26_CHILD_SENTINEL_9d2a"
        with tempfile.TemporaryDirectory() as tmp:
            icd = os.path.join(tmp, "lvp_icd.json")
            with open(icd, "w", encoding="utf-8") as handle:
                json.dump({"ICD": {"library_path": "libvulkan_lvp.so"}}, handle)
            valid = text([
                *NEGATIVE_LINES, CASES_LINE, WALL_LINE,
                MEASURED_CHECKS_LINE, MEASURED_SAMPLES_LINE,
                QUALIFICATION_LINE, RESULT_LINE,
            ])
            script = os.path.join(tmp, "fake_s25.py")
            with open(script, "w", encoding="utf-8") as handle:
                handle.write(
                    "#!%s\n"
                    "import sys\n"
                    "SENTINEL = %r\n"
                    "VALID = %r\n"
                    "if sys.argv[1:] != ['--require-llvmpipe']:\n"
                    "    sys.exit(9)\n"
                    "mode = sys.argv[0]\n"
                    "sys.stdout.write(VALID)\n"
                    % (sys.executable, sentinel, valid)
                )
            os.chmod(script, 0o755)
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                   wrapper.ICD_ENV: icd}
            proc = subprocess.run(
                [sys.executable, "-B", wrapper.__file__, script],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(proc.stderr, "")
            self.assertEqual(len(proc.stdout.splitlines()), 20, proc.stdout)
            self.assertIn("S26 RESULT: PASS", proc.stdout)

            with open(script, "w", encoding="utf-8") as handle:
                handle.write(
                    "#!%s\n"
                    "import sys\n"
                    "SENTINEL = %r\n"
                    "sys.stdout.write('noise ' + SENTINEL + '\\n')\n"
                    "sys.stderr.write(SENTINEL + ' stderr\\n')\n"
                    "sys.exit(77)\n"
                    % (sys.executable, sentinel)
                )
            os.chmod(script, 0o755)
            proc = subprocess.run(
                [sys.executable, "-B", wrapper.__file__, script],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout)
            self.assertEqual(proc.stderr, "")
            self.assertEqual(
                proc.stdout,
                "S26 RESULT: FAIL (lane=s26-llvmpipe stage=validate "
                "code=CHILD_EXIT)\n",
            )
            self.assertNotIn(sentinel, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
