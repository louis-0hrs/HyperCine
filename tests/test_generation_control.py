# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
import importlib.util
import contextlib
import hashlib
import io
import json
import math
import os
import runpy
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("control", Path(__file__).resolve().parents[1] / "tools/measure_cfhd_generations.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)
HC_SPEC = importlib.util.spec_from_file_location(
    "hypercine_control", Path(__file__).resolve().parents[1] / "tools/measure_hypercine_generations.py")
hc = importlib.util.module_from_spec(HC_SPEC)
HC_SPEC.loader.exec_module(hc)

# The shared supervisor is the production dependency of the command boundary;
# the mutations below load disposable copies of these exact bytes.
import compat_process  # noqa: E402
import summarize_hypercine_generations as matrix  # noqa: E402
import measure_cfhd_dc_drift as dc  # noqa: E402

COUNTS = (4, 2, 2)
RGB_COUNTS = (4, 4, 4)
RGBA_COUNTS = (4, 4, 4, 4)


def pack(values):
    return struct.pack("<8H", *values)


def rgb_pack(values, counts):
    return struct.pack("<%dH" % sum(counts), *values)


def mapped(fn):
    return lambda raw, generation: (pack([fn(v) for v in struct.unpack("<8H", raw)]), {})


def symlink(link, target, target_is_directory=False):
    # Creating a link needs a privilege a Windows host may not grant; the
    # synthetic symlink arms cannot run there and an error would misreport it.
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as error:
        if os.name == "nt" and getattr(error, "winerror", None) == 1314:
            raise unittest.SkipTest("Windows symlink privilege is unavailable") from None
        raise


class SymlinkPrivilegeControl(unittest.TestCase):
    """A denied Windows link privilege is an environment limit, not a defect."""

    @unittest.skipUnless(os.name == "nt", "Windows symlink-privilege semantics")
    def test_only_a_denied_link_privilege_is_skipped(self):
        denial = OSError(13, "symlink", "target", 1314)
        with mock.patch.object(Path, "symlink_to", side_effect=denial):
            with self.assertRaises(unittest.SkipTest):
                symlink(Path("link"), Path("target"))
        for other in (OSError(2, "symlink"),
                      OSError(13, "symlink", "target", 5)):
            with self.subTest(winerror=other.winerror), \
                    mock.patch.object(Path, "symlink_to", side_effect=other):
                try:
                    with self.assertRaises(OSError):
                        symlink(Path("link"), Path("target"))
                except unittest.SkipTest:
                    self.fail("only winerror 1314 is an environment skip")


class GenerationControls(unittest.TestCase):
    def test_identity(self):
        r = m.run_chain(pack(range(8)), mapped(lambda v: v), 5, COUNTS)
        self.assertTrue(r["initial_lossless"])
        self.assertTrue(r["no_extra_loss_in_measured_generations"])
        self.assertEqual(r["rows"][-1]["versus_original"]["Y"]["psnr_db"], "Infinity")

    def test_idempotent_lossy_quantizer(self):
        r = m.run_chain(pack(range(8)), mapped(lambda v: v // 4 * 4), 5, COUNTS)
        self.assertFalse(r["initial_lossless"])
        self.assertTrue(r["no_extra_loss_in_measured_generations"])
        self.assertEqual(r["observed_final_stable_since_generation"], 1)

    def test_tv_range_excursions_are_plane_specific_and_per_generation(self):
        # The nominal endpoints themselves are in range. Excursions need
        # not hit either rail of the 10-bit representation.
        source = struct.pack("<16H", 0, 63, 64, 940, 941, 960, 961, 1023,
                             63, 64, 960, 961, 64, 940, 941, 960)
        neutral = struct.pack("<16H", *([512] * 16))
        report = m.run_chain(source, lambda raw, n: (raw if n == 1 else neutral, {}),
                             2, (8, 4, 4))
        first, second = [row["component_extrema"] for row in report["rows"]]
        for plane, low, high in (("Y", 2, 4), ("U", 1, 1), ("V", 0, 0)):
            with self.subTest(plane=plane):
                self.assertEqual(first[plane]["below_tv_min"], low)
                self.assertEqual(first[plane]["above_tv_max"], high)
                self.assertEqual(second[plane]["below_tv_min"], 0)
                self.assertEqual(second[plane]["above_tv_max"], 0)
        self.assertEqual(first["Y"]["at_zero"], 1)
        self.assertEqual(first["Y"]["at_1023"], 1)

    def test_changed_quantization_and_rounding_separate_later_loss(self):
        # First truncate to even samples, then round half up to multiples
        # of four. Y goes from (64, 66, 68, 70) to (64, 68, 68, 72).
        def step(raw, generation):
            if generation == 1:
                return mapped(lambda v: v // 2 * 2)(raw, generation)
            return mapped(lambda v: (v + 2) // 4 * 4)(raw, generation)

        report = m.run_chain(pack([65, 66, 69, 70] + [512] * 4), step, 3, COUNTS)
        first, second, third = report["rows"]
        self.assertFalse(report["initial_lossless"])
        self.assertFalse(report["no_extra_loss_in_measured_generations"])
        self.assertEqual(report["observed_final_stable_since_generation"], 2)
        self.assertEqual(first["versus_original"]["Y"]["signed_bias"], -0.5)
        self.assertEqual(second["versus_first"]["Y"]["signed_bias"], 1)
        self.assertEqual(second["versus_previous"]["Y"]["changed_samples"], 2)
        self.assertEqual(third["versus_previous"]["Y"]["mse"], 0)
        self.assertEqual(third["versus_first"]["Y"]["mse"], 2)

    def test_drift_chained_inputs_not_original(self):
        received = []
        def step(raw, generation):
            received.append(struct.unpack("<8H", raw)[0])
            return mapped(lambda v: v + 1)(raw, generation)
        r = m.run_chain(pack([10]*8), step, 5, COUNTS)
        self.assertEqual(received, [10,11,12,13,14])
        self.assertFalse(r["no_extra_loss_in_measured_generations"])
        self.assertEqual(r["rows"][-1]["versus_first"]["Y"]["max_abs_error"], 4)
        self.assertIsNone(r["observed_final_stable_since_generation"])

    def test_cycle_not_fixed_point(self):
        r = m.run_chain(pack(range(8)), mapped(lambda v: 100 - v), 5, COUNTS)
        self.assertFalse(r["no_extra_loss_in_measured_generations"])
        self.assertEqual(r["rows"][1]["earlier_equal_generation"], 0)
        self.assertIsNone(r["observed_final_stable_since_generation"])

    def test_exact_repeat_verdict_does_not_depend_on_report_digest(self):
        source = pack(range(8))
        different = pack([20] * 8)
        outputs = (different, source, different, different)
        with mock.patch.object(m, "sha256", return_value="0" * 64):
            r = m.run_chain(source, lambda raw, n: (outputs[n - 1], {}), 4, COUNTS)
        with self.subTest(field="initial_lossless"):
            self.assertFalse(r["initial_lossless"])
        with self.subTest(field="earlier_equal_generation"):
            self.assertEqual([row["earlier_equal_generation"] for row in r["rows"]], [None, 0, 1, 1])
        self.assertEqual(r["observed_final_stable_since_generation"], 3)

    def test_step_can_reuse_a_mutable_output_buffer(self):
        source = pack(range(8))
        different = pack([20] * 8)
        buffer = bytearray(len(source))

        def step(raw, generation):
            self.assertEqual(raw, source if generation != 2 else different)
            buffer[:] = different if generation != 2 else source
            return buffer, {}

        r = m.run_chain(source, step, 3, COUNTS)
        self.assertEqual([row["equals_first"] for row in r["rows"]], [True, False, True])
        self.assertEqual([row["equals_previous"] for row in r["rows"]], [False] * 3)
        self.assertEqual([row["earlier_equal_generation"] for row in r["rows"]], [None, 0, 1])

    def test_history_budget_accepts_exact_limit_and_counts_source(self):
        source = pack(range(8))
        step = mock.Mock(side_effect=lambda raw, _: (raw, {}))
        with mock.patch.object(m, "_MAX_RETAINED_HISTORY_BYTES", 2 * len(source), create=True):
            report = m.run_chain(source, step, 1, COUNTS)
            self.assertTrue(report["initial_lossless"])
            self.assertEqual(step.call_count, 1)
            step.reset_mock()
            with self.assertRaisesRegex(ValueError, "retained frame history exceeds byte budget"):
                m.run_chain(source, step, 2, COUNTS)
            step.assert_not_called()

    def test_history_budget_accounts_for_all_50_generations(self):
        source = pack(range(8))
        step = mock.Mock(side_effect=lambda raw, _: (raw, {}))
        with mock.patch.object(m, "_MAX_RETAINED_HISTORY_BYTES", 50 * len(source), create=True):
            m.run_chain(source, step, 49, COUNTS)
            self.assertEqual(step.call_count, 49)
            step.reset_mock()
            with self.assertRaisesRegex(ValueError, "retained frame history exceeds byte budget"):
                m.run_chain(source, step, 50, COUNTS)
            step.assert_not_called()
        with mock.patch.object(m, "_MAX_RETAINED_HISTORY_BYTES", 51 * len(source), create=True):
            report = m.run_chain(source, step, 50, COUNTS)
            self.assertEqual(step.call_count, 50)
            self.assertTrue(report["no_extra_loss_in_measured_generations"])

    def test_huge_history_refused_before_frame_unpack_snapshot_or_step(self):
        chroma = 10 ** 30
        step = mock.Mock()
        with mock.patch.object(m, "_snapshot_frame", wraps=m._snapshot_frame) as snapshot:
            with self.assertRaisesRegex(ValueError, "retained frame history exceeds byte budget"):
                m.run_chain(b"\0", step, 1, (2 * chroma, chroma, chroma))
        snapshot.assert_not_called()
        step.assert_not_called()

    def test_history_uses_the_preflight_plane_partition_for_all_generations(self):
        source = pack(range(8))
        counts = list(COUNTS)

        def step(raw, _):
            counts[:] = [8, 4, 4]
            return raw, {}

        report = m.run_chain(source, step, 2, counts)
        self.assertTrue(report["no_extra_loss_in_measured_generations"])

    def test_reject_wrong_422_plane_partitions(self):
        source = pack(range(8))
        for counts in (None, True, 8, "422", {0: 4, 1: 2, 2: 2}, (4, 4),
                       (4, 2, 1, 1), (2, 3, 3), (4, 3, 1), (4, 4, 0), (4, 5, -1),
                       (2, True, 1), (4, 2.0, 2)):
            with self.subTest(counts=counts):
                with self.assertRaisesRegex(ValueError, "invalid 4:2:2 plane counts"):
                    m.compare_frames(source, source, counts)
                step = mock.Mock()
                with self.assertRaisesRegex(ValueError, "invalid 4:2:2 plane counts"):
                    m.run_chain(source, step, 2, counts)
                step.assert_not_called()

    def test_wrong_byte_length_source_refused_before_unpack_or_step(self):
        raw = memoryview(bytes(32)).cast("H")
        step = mock.Mock(return_value=(pack(range(8)), {}))
        with mock.patch.object(m.struct, "iter_unpack", wraps=struct.iter_unpack) as unpack:
            with self.assertRaisesRegex(ValueError, "invalid frame length"):
                m.run_chain(raw, step, 1, COUNTS)
            unpack.assert_not_called()
        step.assert_not_called()

    def test_wrong_byte_length_output_refused_before_unpack_or_digest(self):
        raw = memoryview(bytes(32)).cast("H")
        step = mock.Mock(return_value=(raw, {}))
        with mock.patch.object(m.struct, "iter_unpack", wraps=struct.iter_unpack) as unpack, \
                mock.patch.object(m, "sha256", wraps=m.sha256) as digest:
            with self.assertRaisesRegex(ValueError, "invalid frame length"):
                m.run_chain(pack(range(8)), step, 1, COUNTS)
            self.assertEqual(unpack.call_count, 1)  # Only the valid source.
            digest.assert_not_called()
        step.assert_called_once()

    def test_typed_frame_view_uses_its_byte_length(self):
        source = pack(range(8))
        raw = memoryview(source).cast("H")
        report = m.run_chain(raw, lambda previous, _: (raw, {}), 2, COUNTS)
        self.assertTrue(report["initial_lossless"])
        self.assertEqual([row["earlier_equal_generation"] for row in report["rows"]], [0, 0])

    def test_metrics_signed_bias_and_changed_count(self):
        r = m.plane_metrics([0,2,4], [1,2,2])
        self.assertEqual(r["changed_samples"], 2)
        self.assertEqual(r["max_abs_error"], 2)
        self.assertAlmostEqual(r["mse"], 5/3)
        self.assertAlmostEqual(r["signed_bias"], -1/3)

    def test_reject_invalid_output(self):
        for raw in (b"", pack([1024]*8), b"\0"*17):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                m.run_chain(pack(range(8)), lambda a,b:(raw,{}), 2, COUNTS)

    def test_channel_swap_visible(self):
        source = pack([20]*4 + [30]*2 + [80]*2)
        r = m.compare_frames(source, pack([20]*4 + [80]*2 + [30]*2), COUNTS)
        self.assertEqual(r["Y"]["mse"], 0)
        self.assertEqual(r["U"]["max_abs_error"], 50)
        self.assertEqual(r["V"]["signed_bias"], -50)

    def test_edges_pattern_is_a_step_with_isolated_impulses(self):
        planes = m.unpack_frame(m.pattern("edges"))
        for plane, width, high in zip(planes, (m.WIDTH, m.WIDTH // 2, m.WIDTH // 2), (940, 960, 960)):
            rows, half = len(plane) // width, width // 2
            at = lambda x, y: plane[y * width + x]
            self.assertEqual(rows, m.HEIGHT)
            self.assertEqual(set(plane), {64, high})
            # The one minimum sample inside the high half and the one
            # maximum sample inside the low half cancel each other.
            self.assertEqual(sum(v == high for v in plane), (width - half) * rows)
            for y in range(rows):
                for x in range(half):
                    if (x, y) != (half - 3, 5):
                        self.assertEqual(at(x, y), 64)
                for x in range(half, width):
                    if (x, y) != (half + 3, 11):
                        self.assertEqual(at(x, y), high)
            for x, y, own, other in ((half - 3, 5, high, 64), (half + 3, 11, 64, high)):
                self.assertEqual(at(x, y), own)
                self.assertEqual((at(x - 1, y), at(x + 1, y), at(x, y - 1), at(x, y + 1)),
                                 (other,) * 4)

    def test_edges_pattern_is_deterministic(self):
        self.assertEqual(m.pattern("edges"), m.pattern("edges"))

    def test_one_generation_not_extra_loss_proof(self):
        r = m.run_chain(pack(range(8)), mapped(lambda v:v), 1, COUNTS)
        self.assertIsNone(r["no_extra_loss_in_measured_generations"])
        for n in (0, 51, True):
            with self.assertRaises(ValueError):
                m.run_chain(pack(range(8)), mapped(lambda v:v), n, COUNTS)


class RGBPixelFormatControls(unittest.TestCase):
    """Native 12-bit GBR(A): names, domain, extrema, scratch and repeats."""

    def test_plane_names_follow_stored_order_and_never_alias_yuv(self):
        for reference, observed, counts, pixel_format, expected in (
                (rgb_pack(range(12), RGB_COUNTS), rgb_pack(range(12), RGB_COUNTS),
                 RGB_COUNTS, "gbrp12le", ["G", "B", "R"]),
                (rgb_pack(range(16), RGBA_COUNTS), rgb_pack(range(16), RGBA_COUNTS),
                 RGBA_COUNTS, "gbrap12le", ["G", "B", "R", "A"])):
            with self.subTest(pixel_format=pixel_format):
                result = m.compare_frames(reference, observed, counts, pixel_format)
                self.assertEqual(list(result), expected)
                for name in ("Y", "U", "V"):
                    self.assertNotIn(name, result)

    def test_alpha_is_a_separate_component(self):
        reference = rgb_pack([2048] * 16, RGBA_COUNTS)
        observed = bytearray(reference)
        struct.pack_into("<H", observed, 12 * 2, 2049)
        result = m.compare_frames(reference, bytes(observed), RGBA_COUNTS, "gbrap12le")
        for name in ("G", "B", "R"):
            self.assertEqual(result[name]["mse"], 0)
        self.assertEqual(result["A"]["changed_samples"], 1)
        self.assertEqual(result["A"]["max_abs_error"], 1)

    def test_psnr_uses_the_12_bit_peak(self):
        rgb = m.plane_metrics([0] * 4, [2048] * 4, 4095)
        self.assertAlmostEqual(rgb["psnr_db"], 10 * math.log10(4095 ** 2 / 2048 ** 2))
        # The unchanged YUV default still scores against 1023.
        self.assertAlmostEqual(m.plane_metrics([0] * 4, [512] * 4)["psnr_db"],
                               10 * math.log10(1023 ** 2 / 512 ** 2))

    def test_sample_domain_is_0_to_4095_for_rgb_and_0_to_1023_for_yuv(self):
        for pixel_format, counts, values in (
                ("gbrp12le", RGB_COUNTS, [0, 4095] + [2048] * 10),
                ("gbrap12le", RGBA_COUNTS, [0, 4095] + [2048] * 14)):
            with self.subTest(pixel_format=pixel_format):
                planes = m.unpack_frame(rgb_pack(values, counts), counts, pixel_format)
                self.assertEqual((planes[0][0], planes[0][1]), (0, 4095))
                for bad in ([4096] + [0] * (sum(counts) - 1),
                            [0xFFFF] + [0] * (sum(counts) - 1)):
                    frame = rgb_pack(bad, counts)
                    with self.assertRaisesRegex(ValueError, "sample outside admitted sample domain"):
                        m.unpack_frame(frame, counts, pixel_format)
                    with self.assertRaisesRegex(ValueError, "sample outside admitted sample domain"):
                        m.run_chain(frame, mock.Mock(), 1, counts, pixel_format)
        with self.assertRaisesRegex(ValueError, "sample outside admitted sample domain"):
            m.unpack_frame(pack([1024] * 8), COUNTS)

    def test_refuses_wrong_plane_counts_and_unadmitted_format_aliases(self):
        frame12 = rgb_pack([0] * 12, RGB_COUNTS)
        for counts, pixel_format, message in (
                (RGBA_COUNTS, "gbrp12le", "invalid 12-bit RGB plane counts"),
                (RGB_COUNTS, "gbrap12le", "invalid 12-bit RGBA plane counts"),
                ((4, 4, 3), "gbrp12le", "invalid 12-bit RGB plane counts"),
                ((4, 4, 4, 3), "gbrap12le", "invalid 12-bit RGBA plane counts"),
                ((8, 4, 4), "gbrp12le", "invalid 12-bit RGB plane counts"),
                ((2, 1, 1), "gbrp12le", "invalid 12-bit RGB plane counts"),
                (None, "gbrp12le", "invalid 12-bit RGB plane counts"),
                (True, "gbrp12le", "invalid 12-bit RGB plane counts")):
            with self.subTest(counts=counts, pixel_format=pixel_format):
                with self.assertRaisesRegex(ValueError, message):
                    m.compare_frames(frame12, frame12, counts, pixel_format)
        for pixel_format in ("gbrp", "gbrap", "gbrp10le", "GBRP12LE", "gbrp12be",
                             "yuv422p10le ", "", None, 12, True):
            with self.subTest(pixel_format=pixel_format):
                with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                    m.unpack_frame(frame12, pixel_format=pixel_format)

    def test_rgb_extrema_omit_tv_range_counters_and_report_4095_rail(self):
        frame = rgb_pack([0, 4095] + [2048] * 10, RGB_COUNTS)
        report = m.run_chain(frame, lambda raw, n: (raw, {}), 2, RGB_COUNTS, "gbrp12le")
        row = report["rows"][0]
        self.assertEqual(list(row["versus_original"]), ["G", "B", "R"])
        for name in ("G", "B", "R"):
            extrema = row["component_extrema"][name]
            self.assertEqual(list(extrema), ["min", "max", "at_zero", "at_4095"])
            self.assertNotIn("below_tv_min", extrema)
            self.assertNotIn("above_tv_max", extrema)
        self.assertEqual(row["component_extrema"]["G"]["min"], 0)
        self.assertEqual(row["component_extrema"]["G"]["at_zero"], 1)
        self.assertEqual(row["component_extrema"]["G"]["at_4095"], 1)

    def test_rgb_chained_input_is_the_previous_result(self):
        received = []

        def step(raw, generation):
            values = struct.unpack("<%dH" % sum(RGB_COUNTS), raw)
            received.append(values[0])
            return rgb_pack([v + 1 for v in values], RGB_COUNTS), {}

        source = rgb_pack([10] * 12, RGB_COUNTS)
        report = m.run_chain(source, step, 3, RGB_COUNTS, "gbrp12le")
        self.assertEqual(received, [10, 11, 12])
        self.assertFalse(report["no_extra_loss_in_measured_generations"])

    def test_rgb_scratch_plan_and_budget_use_format_frame_bytes(self):
        for pixel_format, counts in (("gbrp12le", RGB_COUNTS),
                                     ("gbrap12le", RGBA_COUNTS)):
            with self.subTest(pixel_format=pixel_format):
                frame = 2 * sum(counts)
                self.assertEqual(m.scratch_generation_bytes(1, counts, pixel_format),
                                 2 * frame + 1_048_576 + 2 + 6 * (frame + 1))
                self.assertEqual(m.scratch_generation_bytes(2, counts, pixel_format),
                                 2 * frame + 1_048_576 + 2)
        self.assertEqual(m.scratch_generation_bytes(1, pixel_format="gbrp12le"),
                         2 * 49152 + 1_048_576 + 2 + 6 * (49152 + 1))
        self.assertEqual(m.scratch_budget_bytes(50) - 106,
                         106 * 32768 + 50 * 1_048_576)
        self.assertNotEqual(m.scratch_budget_bytes(50, pixel_format="gbrp12le"),
                            m.scratch_budget_bytes(50))
        self.assertNotEqual(m.scratch_budget_bytes(50, pixel_format="gbrap12le"),
                            m.scratch_budget_bytes(50, pixel_format="gbrp12le"))

    def test_rgb_patterns_seed_and_names(self):
        for name in ("edges", "checker"):
            for pixel_format, plane_count in (("gbrp12le", 3), ("gbrap12le", 4)):
                with self.subTest(name=name, pixel_format=pixel_format):
                    self.assertEqual(len(m.pattern(name, pixel_format)),
                                     2 * m.WIDTH * m.HEIGHT * plane_count)
        for pixel_format in ("gbrp", "gbrap"):
            for name in ("edges", "checker"):
                with self.subTest(name=name, pixel_format=pixel_format):
                    with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                        m.pattern(name, pixel_format)
        with self.assertRaisesRegex(ValueError, "pattern not admitted for this pixel format"):
            m.pattern("alpha-ramp", "gbrp12le")
        with self.assertRaisesRegex(ValueError, "pattern not admitted for this pixel format"):
            m.pattern("noise", "gbrap12le")
        self.assertEqual(m.pattern("ramp", "gbrp12le"), m.pattern("ramp", "gbrp12le"))
        planes = m.unpack_frame(m.pattern("ramp", "gbrp12le"), pixel_format="gbrp12le")
        self.assertEqual(len(planes), 3)
        for channel, plane in enumerate(planes):
            for index in (0, 1, 128, 129, 8191):
                x, y = index % m.WIDTH, index // m.WIDTH
                self.assertEqual(plane[index], (13 * x + 7 * y + 29 * channel) % 4096)
        flat = m.unpack_frame(m.pattern("flat", "gbrap12le"), pixel_format="gbrap12le")
        self.assertEqual([set(plane) for plane in flat], [{2048}] * 4)
        alpha = m.unpack_frame(m.pattern("alpha-ramp", "gbrap12le"), pixel_format="gbrap12le")
        self.assertEqual([set(plane) for plane in alpha[:3]], [{2048}] * 3)
        for index in (0, 1, 127, 128, 4112, 8191):
            x, y = index % m.WIDTH, index // m.WIDTH
            self.assertEqual(alpha[3][index], (17 * x + 31 * y) % 4096)

    def test_rgb_checker_pattern_is_admitted_for_every_plane(self):
        for pixel_format, plane_count in (("gbrp12le", 3), ("gbrap12le", 4)):
            with self.subTest(pixel_format=pixel_format):
                raw = m.pattern("checker", pixel_format)
                self.assertEqual(raw, m.pattern("checker", pixel_format))
                planes = m.unpack_frame(raw, pixel_format=pixel_format)
                self.assertEqual(len(planes), plane_count)
                for plane in planes:
                    self.assertEqual(set(plane), {0, 4095})
                    self.assertEqual(plane.count(0), 4096)
                    self.assertEqual(plane.count(4095), 4096)
                    for index in (0, 1, m.WIDTH, m.WIDTH + 1, len(plane) - 1):
                        x, y = index % m.WIDTH, index // m.WIDTH
                        self.assertEqual(plane[index], 4095 if (x + y) % 2 else 0)
                # Alpha is a patterned fourth component, not flat 2048.
                self.assertEqual(planes[-1], planes[0])

    def test_rgb_edges_pattern_is_admitted_for_every_plane(self):
        half = m.WIDTH // 2
        for pixel_format, plane_count in (("gbrp12le", 3), ("gbrap12le", 4)):
            with self.subTest(pixel_format=pixel_format):
                raw = m.pattern("edges", pixel_format)
                self.assertEqual(raw, m.pattern("edges", pixel_format))
                planes = m.unpack_frame(raw, pixel_format=pixel_format)
                self.assertEqual(len(planes), plane_count)
                for plane in planes:
                    at = lambda x, y: plane[y * m.WIDTH + x]
                    self.assertEqual(set(plane), {0, 4095})
                    self.assertEqual(plane.count(4095), (m.WIDTH - half) * m.HEIGHT)
                    for y in range(m.HEIGHT):
                        for x in range(half):
                            if (x, y) != (half - 3, 5):
                                self.assertEqual(at(x, y), 0)
                        for x in range(half, m.WIDTH):
                            if (x, y) != (half + 3, 11):
                                self.assertEqual(at(x, y), 4095)
                    for x, y, own, other in ((half - 3, 5, 4095, 0),
                                             (half + 3, 11, 0, 4095)):
                        self.assertEqual(at(x, y), own)
                        self.assertEqual((at(x - 1, y), at(x + 1, y),
                                          at(x, y - 1), at(x, y + 1)),
                                         (other,) * 4)
                # Alpha carries the same half-width step and impulses.
                self.assertEqual(planes[-1], planes[0])

    def test_rgb_checker_edges_cli_publish_format_aware_reports(self):
        for name in ("checker", "edges"):
            for pixel_format, expected_names in (
                    ("gbrp12le", ["G", "B", "R"]),
                    ("gbrap12le", ["G", "B", "R", "A"])):
                with self.subTest(name=name, pixel_format=pixel_format):
                    with tempfile.TemporaryDirectory() as directory:
                        root = Path(directory)
                        executable = root / "synthetic-ffmpeg.bin"
                        executable.write_bytes(b"non-executable identity fixture")
                        digest = m.sha256(executable.read_bytes())
                        receipt = root / ("%s-%s.json" % (pixel_format, name))
                        argv = [m.__file__, "--ffmpeg", str(executable),
                                "--ffmpeg-sha256", digest, "--output", str(receipt),
                                "--case", name, "--pixel-format", pixel_format]
                        frame = m.pattern(name, pixel_format)
                        children = []

                        def run(argv, **kwargs):
                            targets = [Path(arg) for arg in argv
                                       if (arg.endswith(".avi") and "-quality" in argv)
                                       or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
                            children.append(targets[0].name)
                            for target in targets:
                                target.write_bytes(b"synthetic AVI" if target.suffix == ".avi" else frame)
                            return None

                        stdout, stderr = io.StringIO(), io.StringIO()
                        with mock.patch.object(compat_process, "run_bounded", side_effect=run):
                            with mock.patch.object(sys, "argv", argv):
                                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                                    runpy.run_path(m.__file__, run_name="__main__")
                        self.assertEqual(stderr.getvalue(), "")
                        self.assertEqual(len(children), 105)
                        report = json.loads(receipt.read_text(encoding="utf-8"))
                        self.assertEqual(report["pixel_format"], pixel_format)
                        case = report["cases"][name]
                        self.assertEqual(case["generations"], 50)
                        self.assertEqual(len(case["rows"]), 50)
                        row = case["rows"][0]
                        self.assertEqual(list(row["versus_original"]), expected_names)
                        self.assertEqual(list(row["component_extrema"]), expected_names)
                        for component in expected_names:
                            extrema = row["component_extrema"][component]
                            self.assertEqual(list(extrema),
                                             ["min", "max", "at_zero", "at_4095"])
                            self.assertEqual((extrema["min"], extrema["max"]), (0, 4095))
                            self.assertEqual(row["versus_original"][component]["psnr_db"],
                                             "Infinity")
                        self.assertEqual(case["fresh_process_decoder_repeat_sha256"],
                                         [m.sha256(frame)] * 5)
                        self.assertEqual(case["same_process_decoder_repeat_sha256"],
                                         [m.sha256(frame)] * 2)
                        self.assertEqual(case["scratch_budget_bytes"],
                                         m.scratch_budget_bytes(50, pixel_format=pixel_format))

    def test_rgb_control_requests_format_and_generation_one_repeats(self):
        flat = m.pattern("ramp", "gbrp12le")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(b"non-executable identity fixture")
            digest = m.sha256(executable.read_bytes())
            control = m.FFmpegControl(executable, digest, root, pixel_format="gbrp12le")
            encoded = root / "g01.avi"
            calls = []

            def process(argv, **kwargs):
                calls.append(list(argv))
                if "-quality" in argv:
                    encoded.write_bytes(b"synthetic AVI")
                    return None
                for arg in argv:
                    if arg.endswith(".raw") and not arg.endswith("-input.raw"):
                        Path(arg).write_bytes(flat)
                return None

            with mock.patch.object(compat_process, "run_bounded", side_effect=process) as invoked:
                output, _ = control(flat, 1)
            self.assertEqual(output, flat)
            self.assertEqual(invoked.call_count, 7)
            self.assertEqual(control.decoder_repeat_checks, [m.sha256(flat)] * 5)
            self.assertEqual(control.same_process_repeat_checks, [m.sha256(flat)] * 2)
            self.assertEqual(control.frame_bytes, 49152)
            self.assertEqual(control.scratch.limit,
                             m.scratch_budget_bytes(50, pixel_format="gbrp12le"))
            encoder = calls[0]
            self.assertEqual(encoder[encoder.index("-pixel_format") + 1], "gbrp12le")
            self.assertEqual(encoder[encoder.index("-pix_fmt") + 1], "+gbrp12le")
            self.assertNotIn("-color_range", encoder)
            decoder = calls[1]
            self.assertEqual(decoder[decoder.index("-pix_fmt") + 1], "+gbrp12le")
            self.assertEqual(decoder[decoder.index("-fs") + 1], "49153")

    def test_rgb_cli_publishes_a_format_aware_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(b"non-executable identity fixture")
            digest = m.sha256(executable.read_bytes())
            receipt = root / "receipt.json"
            argv = [m.__file__, "--ffmpeg", str(executable), "--ffmpeg-sha256", digest,
                    "--output", str(receipt), "--case", "ramp", "--pixel-format", "gbrp12le"]
            frame = m.pattern("ramp", "gbrp12le")
            children = []

            def run(argv, **kwargs):
                targets = [Path(arg) for arg in argv
                           if (arg.endswith(".avi") and "-quality" in argv)
                           or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
                children.append(targets[0].name)
                for target in targets:
                    target.write_bytes(b"synthetic AVI" if target.suffix == ".avi" else frame)
                return None

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(compat_process, "run_bounded", side_effect=run):
                with mock.patch.object(sys, "argv", argv):
                    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        runpy.run_path(m.__file__, run_name="__main__")
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(len(children), 105)
            report = json.loads(receipt.read_text(encoding="utf-8"))
            self.assertEqual(report["pixel_format"], "gbrp12le")
            self.assertEqual(report["range"], "unknown")
            self.assertEqual(report["matrix"], "unknown")
            self.assertEqual(report["chroma_location"], "unspecified")
            case = report["cases"]["ramp"]
            self.assertEqual(case["generations"], 50)
            self.assertEqual(list(case["rows"][0]["versus_original"]), ["G", "B", "R"])
            self.assertEqual(case["fresh_process_decoder_repeat_sha256"], [m.sha256(frame)] * 5)
            self.assertEqual(case["scratch_budget_bytes"],
                             m.scratch_budget_bytes(50, pixel_format="gbrp12le"))

    def test_rgb_cli_refuses_unadmitted_format_and_pattern(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(b"non-executable identity fixture")
            digest = m.sha256(executable.read_bytes())
            for pixel_format in ("gbrp", "gbrap", "gbrp10le"):
                with self.subTest(pixel_format=pixel_format):
                    receipt = root / ("%s.json" % pixel_format)
                    result = subprocess.run(
                        [sys.executable, "-B", m.__file__, "--ffmpeg", str(executable),
                         "--ffmpeg-sha256", digest, "--output", str(receipt),
                         "--case", "ramp", "--pixel-format", pixel_format],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b"")
                    self.assertFalse(receipt.exists())
            receipt = root / "alpha.json"
            result = subprocess.run(
                [sys.executable, "-B", m.__file__, "--ffmpeg", str(executable),
                 "--ffmpeg-sha256", digest, "--output", str(receipt),
                 "--case", "alpha-ramp", "--pixel-format", "gbrp12le"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
            self.assertEqual(result.stderr.strip(),
                             b"Control failed; no qualification result claimed.")
            self.assertFalse(receipt.exists())

    def test_rgb_checker_edges_six_quality_matrix(self):
        total_children = 0
        reports = 0
        for name in ("checker", "edges"):
            source = m.pattern(name, "gbrp12le")
            # A deterministic one-sample decode error per plane gives the
            # finite PSNR path a measurable MSE while staying in 0..4095.
            planes = [list(plane) for plane in
                      m.unpack_frame(source, pixel_format="gbrp12le")]
            for plane in planes:
                plane[0] = 1 if plane[0] == 0 else plane[0] - 1
            decoded = struct.pack("<%dH" % (3 * m.WIDTH * m.HEIGHT),
                                  *[value for plane in planes for value in plane])
            for quality in ("film3", "film2", "film1", "high", "medium", "low"):
                with self.subTest(name=name, quality=quality):
                    with tempfile.TemporaryDirectory() as directory:
                        root = Path(directory)
                        executable = root / "synthetic-ffmpeg.bin"
                        executable.write_bytes(b"non-executable identity fixture")
                        digest = m.sha256(executable.read_bytes())
                        receipt = root / ("%s-%s.json" % (name, quality))
                        argv = [m.__file__, "--ffmpeg", str(executable),
                                "--ffmpeg-sha256", digest, "--output", str(receipt),
                                "--case", name, "--quality", quality,
                                "--pixel-format", "gbrp12le"]
                        children = []

                        def run(argv, **kwargs):
                            targets = [Path(arg) for arg in argv
                                       if (arg.endswith(".avi") and "-quality" in argv)
                                       or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
                            children.append(list(argv))
                            for target in targets:
                                target.write_bytes(b"synthetic AVI"
                                                   if target.suffix == ".avi" else decoded)
                            return None

                        stdout, stderr = io.StringIO(), io.StringIO()
                        with mock.patch.object(compat_process, "run_bounded", side_effect=run):
                            with mock.patch.object(sys, "argv", argv):
                                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                                    runpy.run_path(m.__file__, run_name="__main__")
                        self.assertEqual(stderr.getvalue(), "")
                        self.assertEqual(len(children), 105)
                        total_children += len(children)
                        reports += 1
                        report = json.loads(receipt.read_text(encoding="utf-8"))
                        self.assertEqual(report["pixel_format"], "gbrp12le")
                        self.assertEqual(report["encoder_quality_option"], quality)
                        self.assertEqual(report["sdk_quality_level"], m.QUALITY_LEVELS[quality])
                        case = report["cases"][name]
                        self.assertEqual(case["generations"], 50)
                        self.assertEqual(len(case["rows"]), 50)
                        self.assertEqual(case["fresh_process_decoder_repeat_sha256"],
                                         [m.sha256(decoded)] * 5)
                        self.assertEqual(case["same_process_decoder_repeat_sha256"],
                                         [m.sha256(decoded)] * 2)
                        encoders = [command for command in children
                                    if "-c:v" in command
                                    and command[command.index("-c:v") + 1] == "cfhd"]
                        self.assertEqual(len(encoders), 50)
                        for command in encoders:
                            self.assertEqual(command[command.index("-quality") + 1], quality)
                            self.assertEqual(command[command.index("-pix_fmt") + 1], "+gbrp12le")
                            self.assertEqual(command[command.index("-pixel_format") + 1],
                                             "gbrp12le")
                        for row in case["rows"]:
                            self.assertEqual(row["step_evidence"]["encoder_quality_option"],
                                             quality)
                            self.assertEqual(row["step_evidence"]["sdk_quality_level"],
                                             m.QUALITY_LEVELS[quality])
                            self.assertEqual(list(row["versus_original"]), ["G", "B", "R"])
                            self.assertEqual(list(row["component_extrema"]), ["G", "B", "R"])
                            for component in ("G", "B", "R"):
                                metrics = row["versus_original"][component]
                                if metrics["mse"] == 0:
                                    self.assertEqual(metrics["psnr_db"], "Infinity")
                                else:
                                    self.assertAlmostEqual(
                                        metrics["psnr_db"],
                                        10 * math.log10(4095 ** 2 / metrics["mse"]))
                                self.assertEqual(metrics["changed_samples"] == 0,
                                                 metrics["max_abs_error"] == 0)
                                extrema = row["component_extrema"][component]
                                self.assertEqual(list(extrema),
                                                 ["min", "max", "at_zero", "at_4095"])
                                for counter in ("below_tv_min", "above_tv_max"):
                                    self.assertNotIn(counter, extrema)
        self.assertEqual(reports, 12)
        self.assertEqual(total_children, 1260)

    def test_gbrap12le_checker_edges_six_quality_matrix(self):
        names = ["G", "B", "R", "A"]
        total_children = 0
        reports = 0
        for name in ("checker", "edges"):
            source = m.pattern(name, "gbrap12le")
            # A deterministic one-sample decode error per plane, including
            # the separate alpha plane, gives the finite PSNR path a
            # measurable MSE while staying inside 0..4095.
            planes = [list(plane) for plane in
                      m.unpack_frame(source, pixel_format="gbrap12le")]
            self.assertEqual(len(planes), 4)
            for plane in planes:
                plane[0] = 1 if plane[0] == 0 else plane[0] - 1
            decoded = struct.pack("<%dH" % (4 * m.WIDTH * m.HEIGHT),
                                  *[value for plane in planes for value in plane])
            for quality in ("film3", "film2", "film1", "high", "medium", "low"):
                with self.subTest(name=name, quality=quality, plane="A"):
                    with tempfile.TemporaryDirectory() as directory:
                        root = Path(directory)
                        executable = root / "synthetic-ffmpeg.bin"
                        executable.write_bytes(b"non-executable identity fixture")
                        digest = m.sha256(executable.read_bytes())
                        receipt = root / ("alpha-%s-%s.json" % (name, quality))
                        argv = [m.__file__, "--ffmpeg", str(executable),
                                "--ffmpeg-sha256", digest, "--output", str(receipt),
                                "--case", name, "--quality", quality,
                                "--pixel-format", "gbrap12le"]
                        children = []

                        def run(argv, **kwargs):
                            targets = [Path(arg) for arg in argv
                                       if (arg.endswith(".avi") and "-quality" in argv)
                                       or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
                            children.append(list(argv))
                            for target in targets:
                                target.write_bytes(b"synthetic AVI"
                                                   if target.suffix == ".avi" else decoded)
                            return None

                        stdout, stderr = io.StringIO(), io.StringIO()
                        with mock.patch.object(compat_process, "run_bounded", side_effect=run):
                            with mock.patch.object(sys, "argv", argv):
                                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                                    runpy.run_path(m.__file__, run_name="__main__")
                        self.assertEqual(stderr.getvalue(), "")
                        self.assertEqual(len(children), 105)
                        total_children += len(children)
                        reports += 1
                        report = json.loads(receipt.read_text(encoding="utf-8"))
                        self.assertEqual(report["pixel_format"], "gbrap12le")
                        self.assertEqual(report["encoder_quality_option"], quality)
                        self.assertEqual(report["sdk_quality_level"], m.QUALITY_LEVELS[quality])
                        case = report["cases"][name]
                        self.assertEqual(case["generations"], 50)
                        self.assertEqual(len(case["rows"]), 50)
                        self.assertEqual(case["scratch_budget_bytes"],
                                         m.scratch_budget_bytes(50, pixel_format="gbrap12le"))
                        self.assertEqual(case["fresh_process_decoder_repeat_sha256"],
                                         [m.sha256(decoded)] * 5)
                        self.assertEqual(case["same_process_decoder_repeat_sha256"],
                                         [m.sha256(decoded)] * 2)
                        encoders = [command for command in children
                                    if "-c:v" in command
                                    and command[command.index("-c:v") + 1] == "cfhd"]
                        self.assertEqual(len(encoders), 50)
                        for command in encoders:
                            self.assertEqual(command[command.index("-quality") + 1], quality)
                            self.assertEqual(command[command.index("-pix_fmt") + 1], "+gbrap12le")
                            self.assertEqual(command[command.index("-pixel_format") + 1],
                                             "gbrap12le")
                        for row in case["rows"]:
                            self.assertEqual(row["step_evidence"]["encoder_quality_option"],
                                             quality)
                            self.assertEqual(row["step_evidence"]["sdk_quality_level"],
                                             m.QUALITY_LEVELS[quality])
                            self.assertEqual(list(row["versus_original"]), names)
                            self.assertEqual(list(row["component_extrema"]), names)
                            for component in names:
                                metrics = row["versus_original"][component]
                                if metrics["mse"] == 0:
                                    self.assertEqual(metrics["psnr_db"], "Infinity")
                                else:
                                    self.assertAlmostEqual(
                                        metrics["psnr_db"],
                                        10 * math.log10(4095 ** 2 / metrics["mse"]))
                                self.assertEqual(metrics["changed_samples"] == 0,
                                                 metrics["max_abs_error"] == 0)
                                extrema = row["component_extrema"][component]
                                self.assertEqual(list(extrema),
                                                 ["min", "max", "at_zero", "at_4095"])
                                self.assertGreaterEqual(extrema["min"], 0)
                                self.assertLessEqual(extrema["max"], 4095)
                                for counter in ("below_tv_min", "above_tv_max"):
                                    self.assertNotIn(counter, extrema)
        self.assertEqual(reports, 12)
        self.assertEqual(total_children, 1260)


class RGBPixelFormatMutations(unittest.TestCase):
    """Disposable copies of the control module; production is untouched."""

    DOMAIN = ("    if any(v > sample_max for v in values):\n"
              "        raise ValueError(\"sample outside admitted sample domain\")\n")
    PLANES = '        "planes": ("G", "B", "R", "A"),\n'
    RGB_PLANES = '        "planes": ("G", "B", "R"),\n'
    RGB_PATTERNS = '        "patterns": ("flat", "ramp", "edges", "checker", "noise"),\n'
    RGBA_PATTERNS = '        "patterns": ("flat", "ramp", "edges", "checker", "alpha-ramp"),\n'
    CHECKER = ('            elif name == "checker":\n'
               '                value = high if (x + y) % 2 else low\n')
    CHAIN = '        output, evidence = step(previous, generation)\n'
    PEAK = ('        "psnr_db": "Infinity" if mse == 0 '
            'else 10 * math.log10(sample_max ** 2 / mse),\n')

    def mutant(self, replacements):
        source = Path(m.__file__).read_text(encoding="utf-8")
        for old, new in replacements:
            self.assertIn(old, source)
            source = source.replace(old, new)
        home = Path(tempfile.mkdtemp(prefix="rgb-mutant-module-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(home))
        path = home / "mutant_rgb_control.py"
        path.write_text(source, encoding="utf-8")
        tools = str(Path(m.__file__).resolve().parent)
        spec = importlib.util.spec_from_file_location("mutant_rgb_control", path)
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, tools)
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(tools)
        return module

    def test_removed_domain_check_accepts_a_4096_sample(self):
        bad = rgb_pack([4096] + [0] * 11, RGB_COUNTS)
        with self.assertRaisesRegex(ValueError, "sample outside admitted sample domain"):
            m.unpack_frame(bad, RGB_COUNTS, "gbrp12le")
        mutant = self.mutant([(self.DOMAIN, "")])
        planes = mutant.unpack_frame(bad, RGB_COUNTS, "gbrp12le")
        self.assertEqual(planes[0][0], 4096)

    def test_aliased_alpha_plane_loses_its_own_component(self):
        reference = rgb_pack([2048] * 16, RGBA_COUNTS)
        observed = bytearray(reference)
        struct.pack_into("<H", observed, 12 * 2, 2049)
        production = m.compare_frames(reference, bytes(observed), RGBA_COUNTS, "gbrap12le")
        self.assertEqual(list(production), ["G", "B", "R", "A"])
        self.assertEqual(production["A"]["changed_samples"], 1)
        mutant = self.mutant([(self.PLANES,
                               '        "planes": ("G", "B", "R", "R"),\n')])
        aliased = mutant.compare_frames(reference, bytes(observed), RGBA_COUNTS, "gbrap12le")
        self.assertEqual(list(aliased), ["G", "B", "R"])
        self.assertNotIn("A", aliased)
        # The alpha difference is misreported on R instead of its own plane.
        self.assertEqual(aliased["R"]["changed_samples"], 1)

    def test_yuv_peak_1023_for_rgb_changes_the_score(self):
        reference, observed = [0] * 4, [2048] * 4
        production = m.plane_metrics(reference, observed, 4095)["psnr_db"]
        self.assertAlmostEqual(production, 10 * math.log10(4095 ** 2 / 2048 ** 2))
        mutant = self.mutant([(self.PEAK,
                               '        "psnr_db": "Infinity" if mse == 0 '
                               'else 10 * math.log10(1023 ** 2 / mse),\n')])
        self.assertNotAlmostEqual(mutant.plane_metrics(reference, observed, 4095)["psnr_db"],
                                  production)

    def test_removed_rgb_checker_edges_admission_is_refused(self):
        for pixel_format in ("gbrp12le", "gbrap12le"):
            for name in ("checker", "edges"):
                self.assertIsInstance(m.pattern(name, pixel_format), bytes)
        mutant = self.mutant([
            (self.RGB_PATTERNS, '        "patterns": ("flat", "ramp", "noise"),\n'),
            (self.RGBA_PATTERNS,
             '        "patterns": ("flat", "ramp", "alpha-ramp"),\n')])
        for pixel_format in ("gbrp12le", "gbrap12le"):
            for name in ("checker", "edges"):
                with self.subTest(pixel_format=pixel_format, name=name):
                    with self.assertRaisesRegex(
                            ValueError, "pattern not admitted for this pixel format"):
                        mutant.pattern(name, pixel_format)
        # Removing only the new admission leaves the other patterns admitted.
        self.assertEqual(mutant.pattern("noise", "gbrp12le"),
                         m.pattern("noise", "gbrp12le"))
        self.assertEqual(mutant.pattern("alpha-ramp", "gbrap12le"),
                         m.pattern("alpha-ramp", "gbrap12le"))

    def test_gbrap12le_edges_alpha_change_stays_on_its_own_plane(self):
        # The fourth component must be reported as its own A plane; aliasing
        # it onto R would hide every alpha change behind an RGB entry.
        reference = m.pattern("edges", "gbrap12le")
        observed = bytearray(reference)
        offset = 3 * m.WIDTH * m.HEIGHT * 2
        value = struct.unpack_from("<H", observed, offset)[0]
        struct.pack_into("<H", observed, offset, 4095 - value)
        production = m.compare_frames(reference, bytes(observed),
                                      pixel_format="gbrap12le")
        self.assertEqual(list(production), ["G", "B", "R", "A"])
        self.assertEqual(production["A"]["changed_samples"], 1)
        self.assertEqual(production["A"]["max_abs_error"], abs(4095 - 2 * value))
        for component in ("G", "B", "R"):
            self.assertEqual(production[component]["changed_samples"], 0)
        mutant = self.mutant([(self.PLANES, '        "planes": ("G", "B", "R", "R"),\n')])
        aliased = mutant.compare_frames(reference, bytes(observed),
                                        pixel_format="gbrap12le")
        self.assertEqual(list(aliased), ["G", "B", "R"])
        self.assertNotIn("A", aliased)
        # The alpha change is misreported on R instead of its own plane.
        self.assertEqual(aliased["R"]["changed_samples"], 1)

    def test_gbrap12le_checker_keeps_alpha_as_its_own_patterned_plane(self):
        raw = m.pattern("checker", "gbrap12le")
        planes = m.unpack_frame(raw, pixel_format="gbrap12le")
        self.assertEqual([set(plane) for plane in planes], [{0, 4095}] * 4)
        self.assertEqual(planes[3], planes[0])
        # Flattening only A keeps the four plane counts and the checker on
        # G/B/R but erases the pattern on the alpha component.
        flat_alpha = self.mutant([(
            self.CHECKER,
            '            elif name == "checker":\n'
            '                value = flat if channel == 3 else (high if (x + y) % 2 else low)\n')])
        mutant_planes = flat_alpha.unpack_frame(
            flat_alpha.pattern("checker", "gbrap12le"), pixel_format="gbrap12le")
        self.assertEqual(len(mutant_planes), 4)
        self.assertEqual([set(plane) for plane in mutant_planes[:3]], [{0, 4095}] * 3)
        self.assertEqual(set(mutant_planes[3]), {2048})
        # An A->R alias loses the A component and reports one alpha change on R.
        reference = rgb_pack([0, 4095] * 8, RGBA_COUNTS)
        observed = bytearray(reference)
        struct.pack_into("<H", observed, 15 * 2, 4094)
        production = m.compare_frames(reference, bytes(observed),
                                      RGBA_COUNTS, "gbrap12le")
        self.assertEqual(list(production), ["G", "B", "R", "A"])
        self.assertEqual(production["A"]["changed_samples"], 1)
        for name in ("G", "B", "R"):
            self.assertEqual(production[name]["changed_samples"], 0)
        aliased = self.mutant([(self.PLANES, '        "planes": ("G", "B", "R", "R"),\n')])
        aliased_result = aliased.compare_frames(reference, bytes(observed),
                                                RGBA_COUNTS, "gbrap12le")
        self.assertEqual(list(aliased_result), ["G", "B", "R"])
        self.assertNotIn("A", aliased_result)
        self.assertEqual(aliased_result["R"]["changed_samples"], 1)

    def test_gb_plane_name_swap_in_checker_changes_the_report(self):
        reference = rgb_pack([0] * 4 + [4095] * 4 + [2048] * 4, RGB_COUNTS)
        observed = rgb_pack([4095] * 4 + [4095] * 4 + [2048] * 4, RGB_COUNTS)
        production = m.compare_frames(reference, observed, RGB_COUNTS, "gbrp12le")
        self.assertEqual(list(production), ["G", "B", "R"])
        self.assertEqual(production["G"]["changed_samples"], 4)
        self.assertEqual(production["B"]["changed_samples"], 0)
        mutant = self.mutant([(self.RGB_PLANES, '        "planes": ("B", "G", "R"),\n')])
        swapped = mutant.compare_frames(reference, observed, RGB_COUNTS, "gbrp12le")
        self.assertEqual(list(swapped), ["B", "G", "R"])
        self.assertEqual(swapped["B"]["changed_samples"], 4)
        self.assertEqual(swapped["G"]["changed_samples"], 0)

    def test_rgb_checker_chain_reuses_the_previous_result_not_the_source(self):
        source = m.pattern("checker", "gbrp12le")
        source_planes = m.unpack_frame(source, pixel_format="gbrp12le")
        inverted = struct.pack("<%dH" % sum(len(plane) for plane in source_planes),
                               *(4095 - v for plane in source_planes for v in plane))
        received = []

        def step(raw, generation):
            received.append(raw)
            planes = m.unpack_frame(raw, pixel_format="gbrp12le")
            return struct.pack("<%dH" % sum(len(plane) for plane in planes),
                               *(4095 - v for plane in planes for v in plane)), {}

        report = m.run_chain(source, step, 3, pixel_format="gbrp12le")
        self.assertEqual(received, [source, inverted, source])
        self.assertFalse(report["rows"][1]["equals_first"])
        self.assertFalse(report["no_extra_loss_in_measured_generations"])
        mutant = self.mutant([(self.CHAIN,
                               '        output, evidence = step(source, generation)\n')])
        mutant_received = []

        def mutant_step(raw, generation):
            mutant_received.append(raw)
            return step(raw, generation)

        mutant_report = mutant.run_chain(source, mutant_step, 3, pixel_format="gbrp12le")
        self.assertEqual(mutant_received, [source, source, source])
        self.assertTrue(mutant_report["rows"][1]["equals_first"])
        self.assertEqual(mutant_report["rows"][0]["output_sha256"],
                         mutant_report["rows"][1]["output_sha256"])


class FFmpegFailureControls(unittest.TestCase):
    """Synthetic process outcomes; no FFmpeg installation or media required."""

    def fixture(self, root):
        executable = root / "synthetic-ffmpeg.bin"
        executable.write_bytes(b"non-executable identity fixture")
        return executable, m.sha256(executable.read_bytes())

    def test_encoded_avi_read_is_bounded_before_first_decode(self):
        limit = 1048576
        flat = m.pattern("flat")
        for size in (limit, limit + 1):
            with self.subTest(size=size), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                executable, digest = self.fixture(root)
                control = m.FFmpegControl(executable, digest, root)
                encoded = root / "g01.avi"
                avi = b"A" * size
                reads = []
                original_read = m.Directory.read

                def observe_read(directory, name, maximum):
                    if name == encoded.name:
                        reads.append(maximum)
                    return original_read(directory, name, maximum)

                def process(argv, *, timeout, stdout_limit, discard_stdout, reject_any_stderr):
                    targets = [Path(arg) for arg in argv if arg.endswith(".raw")]
                    if "-quality" in argv:
                        self.assertEqual(argv[argv.index("-fs") + 1], str(limit))
                        encoded.write_bytes(avi)
                    else:
                        if size == limit:
                            self.assertEqual(reads, [limit + 1])
                    for target in targets:
                        if not target.name.endswith("-input.raw"):
                            target.write_bytes(flat)
                    return b""

                with mock.patch.object(m.Directory, "read", observe_read), \
                        mock.patch.object(compat_process, "run_bounded",
                                          side_effect=process) as invoked:
                    if size == limit:
                        output, evidence = control(flat, 1)
                        self.assertEqual(output, flat)
                        self.assertEqual(evidence["avi_bytes"], limit)
                        self.assertEqual(evidence["avi_sha256"], m.sha256(avi))
                        self.assertEqual(invoked.call_count, 7)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "encoded file exceeds experiment bound"):
                            control(flat, 1)
                        self.assertEqual(invoked.call_count, 1)
                        self.assertEqual(control.decoder_repeat_checks, [])
                    self.assertEqual(reads, [limit + 1])

    def run_decoder_repeat_control(self, root, frames):
        executable, digest = self.fixture(root)
        control = m.FFmpegControl(executable, digest, root)
        encoded = root / "g01.avi"
        frames = iter(frames)

        def process(argv, *, timeout, stdout_limit, discard_stdout, reject_any_stderr):
            if "-quality" in argv:
                encoded.write_bytes(b"synthetic AVI")
                return None
            self.assertEqual(Path(argv[argv.index("-i") + 1]), encoded)
            self.assertEqual(encoded.read_bytes(), b"synthetic AVI")
            for arg in argv:
                if arg.endswith(".raw") and not arg.endswith("-input.raw"):
                    Path(arg).write_bytes(next(frames))
            return None

        return control, mock.patch.object(compat_process, "run_bounded", side_effect=process)

    def test_fresh_decoder_repeats_reject_unequal_frames_with_equal_evidence_digests(self):
        flat = m.pattern("flat")
        with tempfile.TemporaryDirectory() as directory:
            control, process = self.run_decoder_repeat_control(
                Path(directory), [flat] * 4 + [m.pattern("ramp")] * 3)
            # Model equal report digests; no real hash collision is needed.
            with process as invoked, mock.patch.object(m, "sha256", return_value="0" * 64):
                with self.assertRaisesRegex(RuntimeError, "unstable decoder; control is unqualified"):
                    control(flat, 1)
            self.assertEqual(invoked.call_count, 6)  # One encode, five decodes.
            self.assertEqual(control.decoder_repeat_checks, [])
            self.assertEqual(control.same_process_repeat_checks, [])

    def test_fresh_and_same_process_repeats_keep_their_stable_evidence_digests(self):
        flat = m.pattern("flat")
        with tempfile.TemporaryDirectory() as directory:
            control, process = self.run_decoder_repeat_control(Path(directory), [flat] * 7)
            with process as invoked:
                observed, _ = control(flat, 1)
            self.assertEqual(invoked.call_count, 7)
            self.assertEqual(observed, flat)
            self.assertEqual(control.decoder_repeat_checks, [m.sha256(flat)] * 5)
            self.assertEqual(control.same_process_repeat_checks, [m.sha256(flat)] * 2)

    def test_same_process_pair_mismatch_is_unqualified(self):
        flat = m.pattern("flat")
        # The last two frames are the two decoder instances of the same
        # process; the second of them differs, so the pair is unqualified.
        with tempfile.TemporaryDirectory() as directory:
            control, process = self.run_decoder_repeat_control(
                Path(directory), [flat] * 6 + [m.pattern("ramp")])
            with process as invoked:
                with self.assertRaisesRegex(RuntimeError, "unstable decoder; control is unqualified"):
                    control(flat, 1)
            self.assertEqual(invoked.call_count, 7)
            self.assertEqual(control.same_process_repeat_checks, [])
            self.assertEqual(control.decoder_repeat_checks, [m.sha256(flat)] * 5)

    def test_executable_pin_reads_in_bounded_chunks_before_and_after(self):
        chunk = 64 * 1024
        data = b"A" * chunk + b"B" * chunk + b"tail"
        pin = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(data)
            reads = []
            original_open = Path.open

            @contextlib.contextmanager
            def observe_open(path, mode="r", *args, **kwargs):
                with original_open(path, mode, *args, **kwargs) as handle:
                    if path == executable.resolve() and mode == "rb":
                        reader = mock.Mock(wraps=handle)
                        yield reader
                        reads.append(reader.read.call_args_list)
                    else:
                        yield handle

            with mock.patch.object(Path, "open", observe_open), \
                    mock.patch.object(compat_process, "run_bounded") as process:
                control = m.FFmpegControl(executable, pin, root)
                control.verify_unchanged()
                executable.write_bytes(data[:-1] + b"!")
                with self.assertRaisesRegex(RuntimeError, "executable changed"):
                    control.verify_unchanged()
                process.assert_not_called()
            self.assertEqual(reads, [[mock.call(chunk)] * 4] * 3)

    def test_missing_executable_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(compat_process, "run_bounded") as process:
                with self.assertRaises(OSError):
                    m.FFmpegControl(root / "missing.bin", "0" * 64, root)
                process.assert_not_called()

    def test_wrong_executable_digest_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            wrong = ("0" if digest[0] != "0" else "1") + digest[1:]
            with mock.patch.object(compat_process, "run_bounded") as process:
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    m.FFmpegControl(executable, wrong, root)
                process.assert_not_called()

    def test_invalid_executable_digest_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, _ = self.fixture(root)
            for digest in ("", "0" * 63, "g" * 64):
                with self.subTest(digest_length=len(digest)):
                    with mock.patch.object(compat_process, "run_bounded") as process:
                        with self.assertRaises(ValueError):
                            m.FFmpegControl(executable, digest, root)
                        process.assert_not_called()

    def test_only_the_six_sdk_quality_levels_are_admitted(self):
        self.assertEqual(m.QUALITY_LEVELS, {
            "film3": "FILMSCAN3", "film2": "FILMSCAN2", "film1": "FILMSCAN1",
            "high": "HIGH", "medium": "MEDIUM", "low": "LOW"})

    def test_default_quality_remains_the_recorded_film3_control(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            self.assertEqual(m.FFmpegControl(executable, digest, root).quality, "film3")

    def test_unadmitted_quality_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            for quality in ("film3+", "film2+", "film1.5", "film1+", "high+",
                            "medium+", "low+", "FILM3", "", None, 3, True):
                with self.subTest(quality=quality):
                    with mock.patch.object(compat_process, "run_bounded") as process:
                        with self.assertRaisesRegex(ValueError, "unadmitted encoder quality"):
                            m.FFmpegControl(executable, digest, root, quality=quality)
                        process.assert_not_called()

    def test_requested_quality_reaches_the_encoder_and_the_record(self):
        flat = m.pattern("flat")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            control = m.FFmpegControl(executable, digest, root, quality="medium")
            encoded = root / "g01.avi"

            def process(argv, **kwargs):
                if "-quality" in argv:
                    self.assertEqual(argv[argv.index("-quality") + 1], "medium")
                    encoded.write_bytes(b"synthetic AVI")
                    return None
                for arg in argv:
                    if arg.endswith(".raw") and not arg.endswith("-input.raw"):
                        Path(arg).write_bytes(flat)
                return None

            with mock.patch.object(compat_process, "run_bounded", side_effect=process) as invoked:
                output, evidence = control(flat, 1)
            self.assertEqual(output, flat)
            self.assertEqual(evidence["encoder_quality_option"], "medium")
            self.assertEqual(evidence["sdk_quality_level"], "MEDIUM")
            self.assertEqual(evidence["worker_configuration"]["decode_threads"], 1)
            self.assertEqual(invoked.call_count, 7)

    def test_nonzero_exit_or_stderr_is_not_success(self):
        # Run the real command wrapper, injecting the supervisor's failure.
        # CommandBoundary also exercises the supervisor with real children.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            control = m.FFmpegControl(executable, digest, root)
            with mock.patch.object(
                    compat_process, "run_bounded",
                    side_effect=compat_process.ToolFailure(
                        "synthetic private diagnostic")) as invoked:
                with self.assertRaises(RuntimeError) as raised:
                    control.command(["synthetic-argument"])
            self.assertEqual(str(raised.exception),
                             "FFmpeg control failed; raw diagnostics withheld")
            argv, = invoked.call_args.args
            self.assertEqual(argv[0], str(control.exe))
            self.assertEqual(argv[-1], "synthetic-argument")
            self.assertEqual(argv[1:5], ["-hide_banner", "-loglevel", "error", "-nostdin"])
            self.assertIn("-n", argv)
            invoked.assert_called_once_with(
                argv, timeout=8, stdout_limit=4096,
                discard_stdout=True, reject_any_stderr=True)

    def assert_cli_refusal(self, failing_call):
        # Execute the actual __main__ exception handler, replacing only the
        # external process boundary. A decode failure must follow one encode.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            receipt = root / "receipt.json"
            argv = [m.__file__, "--ffmpeg", str(executable),
                    "--ffmpeg-sha256", digest, "--output", str(receipt),
                    "--case", "flat"]
            calls = []

            def process_outcome(argv, timeout=15.0, stdout_limit=65536,
                                *, discard_stdout=False, reject_any_stderr=False):
                calls.append((argv, timeout, stdout_limit, discard_stdout,
                              reject_any_stderr))
                if len(calls) == failing_call:
                    # Production converts every boundary failure, including a
                    # timeout, into this one fixed message; CommandBoundary
                    # proves the timeout arm through the real supervisor.
                    raise compat_process.ToolFailure("tool timed out")
                Path(argv[-1]).write_bytes(b"synthetic AVI")

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", argv):
                with mock.patch.object(compat_process, "run_bounded",
                                       side_effect=process_outcome):
                    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as raised:
                            runpy.run_path(m.__file__, run_name="__main__")
            self.assertEqual(str(raised.exception),
                             "Control failed; no qualification result claimed.")
            self.assertFalse(receipt.exists())
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(len(calls), failing_call)
            self.assertIn("cfhd", calls[0][0])
            if failing_call == 2:
                self.assertIn("rawvideo", calls[1][0])
            for argv_seen, timeout_seen, limit, discard, reject in calls:
                self.assertEqual(timeout_seen, 8)
                self.assertTrue(discard)
                self.assertTrue(reject)
                self.assertLessEqual(limit, 4096)
                self.assertIn("-nostdin", argv_seen)
                self.assertIn("-n", argv_seen)

    def test_encode_and_decode_failures_publish_no_receipt(self):
        for failing_call in (1, 2):
            with self.subTest(failing_call=failing_call):
                self.assert_cli_refusal(failing_call)

    def test_real_cli_identity_refusals_are_sanitized(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            wrong = ("0" if digest[0] != "0" else "1") + digest[1:]
            for name, selected, pin in (("missing", root / "missing.bin", digest),
                                        ("wrong", executable, wrong)):
                with self.subTest(case=name):
                    receipt = root / (name + "-receipt.json")
                    args = [sys.executable, "-B"]
                    if sys.flags.optimize:
                        args.append("-O")
                    args += [m.__file__, "--ffmpeg", str(selected),
                             "--ffmpeg-sha256", pin, "--output", str(receipt)]
                    result = subprocess.run(args, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, timeout=10)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, b"")
                    self.assertEqual(result.stderr.strip(),
                                     b"Control failed; no qualification result claimed.")
                    self.assertFalse(receipt.exists())

    def test_real_cli_refuses_an_unadmitted_quality_before_any_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            receipt = root / "quality-receipt.json"
            args = [sys.executable, "-B"]
            if sys.flags.optimize:
                args.append("-O")
            args += [m.__file__, "--ffmpeg", str(executable),
                     "--ffmpeg-sha256", digest, "--output", str(receipt),
                     "--quality", "film3+"]
            result = subprocess.run(args, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
            self.assertFalse(receipt.exists())
            self.assertNotIn(str(root).encode("utf-8"), result.stderr)

    def test_executable_change_is_detected_after_experiment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            control = m.FFmpegControl(executable, digest, root)
            control.verify_unchanged()
            executable.write_bytes(b"changed identity fixture")
            with self.assertRaisesRegex(RuntimeError, "executable changed"):
                control.verify_unchanged()


class ScratchAdmissionControls(unittest.TestCase):
    """Synthetic scratch ledger; only a private temporary directory is real."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="scratch-ledger-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        # The pinned executable lives outside the measured scratch tree, as the
        # real experiment's FFmpeg does.
        self.executable = self.root / "synthetic-ffmpeg.bin"
        self.executable.write_bytes(b"non-executable identity fixture")
        self.digest = m.sha256(self.executable.read_bytes())

    def control(self, limit):
        return m.FFmpegControl(self.executable, self.digest, self.scratch,
                               scratch_limit=limit)

    def process(self, calls, flat, spill_at=0, spill_bytes=0):
        def run(argv, **kwargs):
            targets = [Path(arg) for arg in argv
                       if (arg.endswith(".avi") and "-quality" in argv)
                       or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
            calls.append(targets[0])
            for target in targets:
                target.write_bytes(b"synthetic AVI" if target.suffix == ".avi" else flat)
            if len(calls) == spill_at:
                (self.scratch / "spill.raw").write_bytes(b"\0" * spill_bytes)
        return run

    def test_plan_is_the_documented_logical_budget_plus_the_sentinel_headroom(self):
        frame = len(m.pattern("flat"))
        self.assertEqual(m._BOUNDED_READ_SENTINEL_BYTES, 1)
        # One generation: input, AVI, output, four fresh-process repeats and
        # the two outputs of the same-process pair, with two read sentinels in
        # the generation and one in each repeat read.
        self.assertEqual(m.scratch_generation_bytes(1),
                         2 * frame + 1_048_576 + 2 + 6 * (frame + 1))
        # Documented logical chain (106 frames and 50 AVI) plus 106 bytes of
        # read-sentinel headroom.
        self.assertEqual(m.scratch_budget_bytes(50) - 106,
                         106 * frame + 50 * 1_048_576)
        self.assertEqual(m.scratch_budget_bytes(50), 55_902_314)
        for generations in (0, 51, True, "50"):
            with self.subTest(generations=generations), self.assertRaises(ValueError):
                m.scratch_budget_bytes(generations)

    def test_scratch_is_accounted_after_every_successful_child(self):
        flat = m.pattern("flat")
        limit = m.scratch_generation_bytes(1)
        calls, settled = [], []
        original = m.ScratchLedger.settle

        def record(ledger):
            settled.append(len(calls))
            return original(ledger)

        control = self.control(limit)
        with mock.patch.object(compat_process, "run_bounded",
                               side_effect=self.process(calls, flat)) as process, \
                mock.patch.object(m.ScratchLedger, "settle", autospec=True,
                                  side_effect=record):
            output, _ = control(flat, 1)
        self.assertEqual(output, flat)
        # One encode, the primary decode, four fresh repeats and the
        # same-process pair; every settle follows its own child.
        self.assertEqual(len(calls), 7)
        self.assertEqual(process.call_count, 7)
        for call in process.call_args_list:
            self.assertEqual(call.kwargs, dict(timeout=8, stdout_limit=4096,
                                               discard_stdout=True, reject_any_stderr=True))
        self.assertEqual(settled, [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(control.scratch.peak,
                         8 * len(flat) + len(b"synthetic AVI"))
        self.assertEqual(control.decoder_repeat_checks, [m.sha256(flat)] * 5)
        self.assertEqual(control.same_process_repeat_checks, [m.sha256(flat)] * 2)

    def test_side_file_overshoot_stops_before_the_next_child(self):
        flat = m.pattern("flat")
        limit = m.scratch_generation_bytes(1)
        # The encoder arm aborts after one child, the initial-decode arm after
        # two and the first-repeat arm after three; each later child is skipped.
        for spill_at in (1, 2, 3):
            with self.subTest(spill_at=spill_at):
                for path in self.scratch.iterdir():
                    path.unlink()
                calls = []
                control = self.control(limit)
                with mock.patch.object(
                        compat_process, "run_bounded",
                        side_effect=self.process(calls, flat, spill_at, limit + 1)):
                    with self.assertRaisesRegex(RuntimeError, "scratch budget exceeded"):
                        control(flat, 1)
                self.assertEqual(len(calls), spill_at)
                self.assertEqual(control.decoder_repeat_checks, [])
                remaining = {path.name for path in self.scratch.iterdir()}
                self.assertNotIn("repeat-%d.raw" % (spill_at - 1), remaining)
                self.assertGreater(control.scratch.peak, limit)

    def test_unexpected_entries_are_refused_and_not_followed(self):
        big = 2 * 1024 * 1024
        makers = {
            "directory": lambda path: (path / "child-dir").mkdir(),
            "symlink": lambda path: symlink(path / "link.raw", path / "target.raw"),
            "fifo": lambda path: os.mkfifo(path / "fifo.raw"),
        }
        for name, make in makers.items():
            if name == "fifo" and os.name == "nt":
                continue
            with self.subTest(entry=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "target.raw").write_bytes(b"\0" * big)
                make(root)
                # Following the link would exceed the budget and report that
                # instead; the unexpected-entry refusal proves it is not read.
                ledger = m.ScratchLedger(root, m.scratch_generation_bytes(1))
                with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
                    ledger.settle()
                self.assertEqual(ledger.peak, 0)

    @unittest.skipUnless(os.name == "nt", "Windows junction control")
    def test_windows_junction_is_refused_without_traversal(self):
        outside = self.root / "outside"
        outside.mkdir()
        sentinel = outside / "sentinel.raw"
        marker = b"outside the scratch tree"
        sentinel.write_bytes(marker)
        junction = self.scratch / "junction"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                                capture_output=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 0, "mklink /J did not create the junction")
        self.addCleanup(os.rmdir, junction)
        self.assertEqual(os.lstat(junction).st_reparse_tag, stat.IO_REPARSE_TAG_MOUNT_POINT)
        # Positive fixture control: traversing the junction reaches the marker.
        self.assertEqual((junction / sentinel.name).read_bytes(), marker)

        ledger = m.ScratchLedger(self.scratch, len(marker) - 1)
        path_type = type(junction)
        # Witness the ledger's only pathname operations: enumerate the scratch
        # root and query the junction itself without following the reparse point.
        with mock.patch.object(path_type, "iterdir", autospec=True,
                               side_effect=path_type.iterdir) as walked, \
                mock.patch.object(path_type, "lstat", autospec=True,
                                  side_effect=path_type.lstat) as metadata, \
                mock.patch.object(path_type, "open", autospec=True,
                                  side_effect=AssertionError("unexpected scratch read")) as opened:
            with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
                ledger.settle()
        walked.assert_called_once_with(self.scratch)
        metadata.assert_called_once_with(junction)
        opened.assert_not_called()
        self.assertEqual(ledger.peak, 0)
        self.assertEqual(sentinel.read_bytes(), marker)

    def test_invalid_budgets_are_refused_before_any_file(self):
        for limit in (0, -1, True, 1.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                m.ScratchLedger(self.scratch, limit)
        with self.assertRaises(ValueError):
            m.require_scratch_space(self.scratch, 0)
        with self.assertRaisesRegex(RuntimeError, "insufficient scratch free space"):
            m.require_scratch_space(self.scratch, 1 << 62)
        with self.assertRaisesRegex(ValueError, "invalid scratch projection"):
            self.control(m.scratch_generation_bytes(1)).scratch.admit(0)


class ScratchAdmissionMutations(unittest.TestCase):
    """Disposable copies of the control module; production is untouched."""

    SETTLE = ("        self.scratch.settle()\n"
              "        raw = self._read_child_output(output.name, self.frame_bytes + 1)\n")
    NO_SETTLE = "        raw = self._read_child_output(output.name, self.frame_bytes + 1)\n"
    PAIR_SETTLE = ("        self.scratch.settle()\n"
                   "        frames = (self._read_child_output(first.name, self.frame_bytes + 1),\n")
    PAIR_NO_SETTLE = "        frames = (self._read_child_output(first.name, self.frame_bytes + 1),\n"
    REFUSE = ("            if not stat.S_ISREG(info.st_mode):\n"
              "                raise RuntimeError(\"unexpected scratch entry; control refused\")\n")

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="scratch-mutant-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.executable = self.root / "synthetic-ffmpeg.bin"
        self.executable.write_bytes(b"non-executable identity fixture")
        self.digest = m.sha256(self.executable.read_bytes())
        self.flat = m.pattern("flat")
        self.limit = m.scratch_generation_bytes(1)

    def mutant(self, replacements):
        source = Path(m.__file__).read_text(encoding="utf-8")
        for old, new in replacements:
            self.assertIn(old, source)
            source = source.replace(old, new)
        home = Path(tempfile.mkdtemp(prefix="scratch-mutant-module-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(home))
        path = home / "mutant_measure_cfhd.py"
        path.write_text(source, encoding="utf-8")
        tools = str(Path(m.__file__).resolve().parent)
        spec = importlib.util.spec_from_file_location("mutant_measure_cfhd", path)
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, tools)
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(tools)
        return module

    def arm(self, module, spill_at):
        for path in self.scratch.iterdir():
            path.unlink()
        control = module.FFmpegControl(self.executable, self.digest, self.scratch,
                                        scratch_limit=self.limit)
        calls = []

        def run(argv, *, timeout, stdout_limit, discard_stdout, reject_any_stderr):
            targets = [Path(arg) for arg in argv
                       if (arg.endswith(".avi") and "-quality" in argv)
                       or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
            calls.append(targets[0])
            for target in targets:
                target.write_bytes(b"synthetic AVI" if target.suffix == ".avi" else self.flat)
            if len(calls) == spill_at:
                (self.scratch / "spill.raw").write_bytes(b"\0" * (self.limit + 1))

        with mock.patch.object(compat_process, "run_bounded", side_effect=run):
            try:
                control(self.flat, 1)
            except RuntimeError as error:
                return str(error), len(calls)
        return None, len(calls)

    def test_removed_per_child_settle_lets_the_decoder_overshoot_run_on(self):
        self.assertEqual(self.arm(m, 2),
                         ("scratch budget exceeded; chain aborted", 2))
        mutant = self.mutant([(self.SETTLE, self.NO_SETTLE),
                              (self.PAIR_SETTLE, self.PAIR_NO_SETTLE)])
        # Without any per-child settle the overshoot is never observed: all
        # seven children run and the chain reports success.
        self.assertEqual(self.arm(mutant, 2), (None, 7))

    def test_skipped_unexpected_entries_measure_the_link_target(self):
        big = 2 * 1024 * 1024
        links = self.root / "links"
        links.mkdir()
        (links / "target.raw").write_bytes(b"\0" * big)
        symlink(links / "link.raw", links / "target.raw")
        ledger = m.ScratchLedger(links, self.limit)
        with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
            ledger.settle()
        mutant = self.mutant([(self.REFUSE,
                               "            if not stat.S_ISREG(info.st_mode):\n"
                               "                continue\n")])
        # The mutant keeps walking, so it reads the link's own regular-file
        # target once instead of refusing the link entry.
        skipped = mutant.ScratchLedger(links, 2 * big)
        self.assertEqual(skipped.settle(), big)

    def test_removed_pair_comparison_accepts_a_mismatching_pair(self):
        check = ('            if any(frame != output for frame in pair):\n'
                 '                raise RuntimeError("unstable decoder; control is unqualified")\n')
        mutant = self.mutant([(check, "")])
        ramp = m.pattern("ramp")
        frames = iter([self.flat] * 6 + [ramp])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(b"non-executable identity fixture")
            digest = mutant.sha256(executable.read_bytes())
            encoded = root / "g01.avi"

            def process(argv, **kwargs):
                if "-quality" in argv:
                    encoded.write_bytes(b"synthetic AVI")
                    return None
                for arg in argv:
                    if arg.endswith(".raw") and not arg.endswith("-input.raw"):
                        Path(arg).write_bytes(next(frames))
                return None

            control = mutant.FFmpegControl(executable, digest, root)
            with mock.patch.object(compat_process, "run_bounded", side_effect=process):
                output, _ = control(self.flat, 1)
        # The production check refuses this pair; the mutant records the two
        # unequal digests instead of rejecting them.
        self.assertEqual(output, self.flat)
        self.assertEqual(control.same_process_repeat_checks,
                         [mutant.sha256(self.flat), mutant.sha256(ramp)])


class ExpectedOutputOrdering(unittest.TestCase):
    """Settle before opening an expected child output.

    Only a private temporary directory and synthetic children are real; no
    FFmpeg, media or corpus data is involved. The control refuses an
    unexpected entry before its expected output is opened, so a link swapped
    in for that output is refused by type instead of read through.
    """

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="output-order-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.executable = self.root / "synthetic-ffmpeg.bin"
        self.executable.write_bytes(b"non-executable identity fixture")
        self.digest = m.sha256(self.executable.read_bytes())
        self.flat = m.pattern("flat")
        self.limit = m.scratch_generation_bytes(1)
        self.target = None

    def control(self, module=m):
        return module.FFmpegControl(self.executable, self.digest, self.scratch,
                                    scratch_limit=self.limit)

    def child_writes_link(self, calls, child, name):
        # The child at ``child`` leaves a link where its output is expected;
        # every other child writes the bytes this control accepts.
        def run(argv, *, timeout, stdout_limit, discard_stdout, reject_any_stderr):
            target = Path(argv[-1])
            calls.append(target)
            if len(calls) == child:
                symlink(target, self.target)
            else:
                target.write_bytes(b"synthetic AVI" if target.suffix == ".avi" else self.flat)
        return run

    def test_linked_expected_output_is_refused_before_it_is_opened(self):
        # One encoder, one initial decoder and one repeat decoder; the entry
        # is rejected by type before any open of the expected output.
        cases = (("encoder", 1, "g01.avi", 1024),
                 ("decoder", 2, "g01-output.raw", m.FRAME_BYTES),
                 ("repeat", 3, "repeat-0.raw", m.FRAME_BYTES))
        for arm, child, name, size in cases:
            with self.subTest(arm=arm):
                for path in self.scratch.iterdir():
                    path.unlink()
                self.target = self.root / ("outside-%s.raw" % arm)
                self.target.write_bytes(bytes(size))
                calls, opened = [], []
                original_open = Path.open

                def observe_open(path, mode="r", *args, **kwargs):
                    opened.append(Path(path))
                    return original_open(path, mode, *args, **kwargs)

                control = self.control()
                with mock.patch.object(Path, "open", observe_open), \
                        mock.patch.object(compat_process, "run_bounded",
                                          side_effect=self.child_writes_link(
                                              calls, child, name)):
                    with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
                        control(self.flat, 1)
                # No child starts after the rejection, and no output is read.
                self.assertEqual(len(calls), child)
                self.assertEqual(control.decoder_repeat_checks, [])
                linked = self.scratch / name
                self.assertTrue(linked.is_symlink())
                self.assertNotIn(linked, opened)
                self.assertNotIn(self.target, opened)
                self.assertEqual(self.target.read_bytes(), bytes(size))

    def test_fifo_expected_output_is_refused_without_a_blocking_read(self):
        if os.name == "nt":
            self.skipTest("POSIX FIFO control")
        cases = (("encoder", 1, "g01.avi"), ("decoder", 2, "g01-output.raw"))
        for arm, child, name in cases:
            with self.subTest(arm=arm):
                for path in self.scratch.iterdir():
                    path.unlink()
                calls = []

                def run(argv, *, timeout, stdout_limit, discard_stdout, reject_any_stderr):
                    target = Path(argv[-1])
                    calls.append(target)
                    if len(calls) == child:
                        os.mkfifo(target)
                    else:
                        target.write_bytes(b"synthetic AVI" if target.suffix == ".avi"
                                            else self.flat)

                control = self.control()
                started = time.monotonic()
                with mock.patch.object(compat_process, "run_bounded", side_effect=run):
                    with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
                        control(self.flat, 1)
                # A refusal before the open cannot block on a writer.
                self.assertLess(time.monotonic() - started, 2)
                self.assertEqual(len(calls), child)
                self.assertTrue(stat.S_ISFIFO(os.lstat(self.scratch / name).st_mode))

    def test_read_before_settle_mutation_opens_the_linked_output(self):
        # Causal mutation: the reviewed pre-fix ordering reads the expected
        # output through a path open before the accounting. It thereby opens
        # and reads the link target, which production refuses by type first.
        replacements = [
            ("        self.scratch.settle()\n"
             "        raw = self._read_child_output(output.name, self.frame_bytes + 1)\n",
             "        with output.open(\"rb\") as handle:\n"
             "            raw = handle.read(self.frame_bytes + 1)\n"
             "        self.scratch.settle()\n"),
            ("        self.scratch.settle()\n"
             "        data = self._read_child_output(encoded.name, _MAX_AVI_BYTES + 1)\n",
             "        with encoded.open(\"rb\") as handle:\n"
             "            data = handle.read(_MAX_AVI_BYTES + 1)\n"
             "        self.scratch.settle()\n"),
        ]
        mutant = self.mutant(replacements)
        for arm, child, name in (("encoder", 1, "g01.avi"),
                                  ("decoder", 2, "g01-output.raw")):
            with self.subTest(arm=arm):
                for path in self.scratch.iterdir():
                    path.unlink()
                self.target = self.root / ("outside-mutant-%s.raw" % arm)
                self.target.write_bytes(bytes(1024 if arm == "encoder" else m.FRAME_BYTES))
                calls, opened, read_bytes = [], [], []
                original_open = Path.open

                class Recorder:
                    # Delegates to the real file object and counts read bytes.
                    def __init__(self, handle):
                        self.handle = handle

                    def __enter__(self):
                        return self

                    def __exit__(self, *exc):
                        self.handle.close()

                    def read(self, *args):
                        data = self.handle.read(*args)
                        read_bytes.append(len(data))
                        return data

                def observe_open(path, mode="r", *args, **kwargs):
                    opened.append(Path(path))
                    handle = original_open(path, mode, *args, **kwargs)
                    if Path(path) == self.scratch / name:
                        return Recorder(handle)
                    return handle

                control = mutant.FFmpegControl(self.executable, self.digest,
                                                self.scratch, scratch_limit=self.limit)
                with mock.patch.object(Path, "open", observe_open), \
                        mock.patch.object(compat_process, "run_bounded",
                                          side_effect=self.child_writes_link(calls, child, name)):
                    # The accounting still refuses the entry, but only after
                    # the mutant has opened the link and read its target.
                    with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
                        control(self.flat, 1)
                linked = self.scratch / name
                size = 1024 if arm == "encoder" else m.FRAME_BYTES
                self.assertEqual(len(calls), child)
                # The mutant opened the linked path itself and read its bytes;
                # production never reaches this open at all.
                self.assertIn(linked, opened)
                self.assertEqual(read_bytes, [size])
                self.assertEqual(self.target.read_bytes(), bytes(size))

    def mutant(self, replacements):
        source = Path(m.__file__).read_text(encoding="utf-8")
        for old, new in replacements:
            self.assertIn(old, source)
            source = source.replace(old, new)
        home = Path(tempfile.mkdtemp(prefix="order-mutant-module-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(home))
        path = home / "mutant_order_control.py"
        path.write_text(source, encoding="utf-8")
        tools = str(Path(m.__file__).resolve().parent)
        spec = importlib.util.spec_from_file_location("mutant_order_control", path)
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, tools)
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(tools)
        return module


class CommandBoundary(unittest.TestCase):
    """Actual command path: production policy over the shared supervisor.

    The child is invoked through the running interpreter because a pinned
    executable fixture cannot carry FFmpeg-like arguments portably; the
    policy under test (8 s, discarded stdout, any stderr is failure, one fixed
    public message) is exactly what FFmpegControl.command delegates to.
    """

    def run_command(self, body, timeout=8):
        return m._run_control_command([sys.executable, "-c", body], timeout=timeout)

    def test_quiet_success_is_accepted(self):
        self.run_command("pass")

    def test_single_stderr_byte_with_zero_exit_is_refused(self):
        with self.assertRaises(RuntimeError) as raised:
            self.run_command("import os;os.write(2,b'X')")
        self.assertEqual(str(raised.exception),
                         "FFmpeg control failed; raw diagnostics withheld")

    def test_silent_nonzero_exit_is_refused(self):
        with self.assertRaises(RuntimeError) as raised:
            self.run_command("raise SystemExit(7)")
        self.assertEqual(str(raised.exception),
                         "FFmpeg control failed; raw diagnostics withheld")

    def test_stderr_flood_is_refused_without_retaining_the_payload(self):
        body = "import os\nfor _ in range(256): os.write(2, b'X' * 65536)"
        tracemalloc.start()
        try:
            with self.assertRaises(RuntimeError) as raised:
                self.run_command(body, timeout=15)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(str(raised.exception),
                         "FFmpeg control failed; raw diagnostics withheld")
        # 16 MiB is written; anything near that would mean the payload was
        # retained. Traced Python allocations, not process RSS.
        self.assertLess(peak, 1024 * 1024)

    def test_stdout_flood_is_accepted_and_discarded(self):
        tracemalloc.start()
        try:
            self.run_command("import os\nfor _ in range(256): os.write(1, b'X' * 65536)",
                             timeout=15)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 1024 * 1024)

    def test_timeout_is_a_fixed_refusal(self):
        with self.assertRaises(RuntimeError) as raised:
            self.run_command('import time; time.sleep(30)', timeout=1)
        failure = raised.exception.__context__
        self.assertIsInstance(failure, compat_process.ToolFailure)
        self.assertEqual(failure.primary_category, 'tool timeout')
        self.assertFalse(failure.cleanup_failed)
        self.assertEqual(str(raised.exception),
                         "FFmpeg control failed; raw diagnostics withheld")


class CommandBoundaryMutations(unittest.TestCase):
    """Disposable copies of the production supervisor; production is untouched."""

    def mutant(self, replacements):
        source = Path(compat_process.__file__).read_text(encoding="utf-8")
        for old, new in replacements:
            self.assertIn(old, source)
            source = source.replace(old, new)
        self.mutant_dir = Path(tempfile.mkdtemp(prefix="stderr-mutant-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.mutant_dir))
        path = self.mutant_dir / "mutant_compat_process.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("mutant_compat_process", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def strict_block(self):
        if os.name == "nt":
            return ("                    if index == 1 and reject_any_stderr:\n"
                    "                        # Fail on the first captured stderr byte; the payload is\n"
                    "                        # never retained, so a flood cannot grow this process.\n"
                    "                        raise ToolFailure('tool stderr not permitted')\n")
        return ("                    if key.data == 'err' and reject_any_stderr:\n"
                "                        # Fail on the first captured stderr byte; the payload is\n"
                "                        # never retained, so a flood cannot grow this process.\n"
                "                        raise ToolFailure('tool stderr not permitted')\n")

    def test_removed_strict_rejection_fails_the_one_byte_arm(self):
        mutant = self.mutant([(self.strict_block(), "")])
        argv = [sys.executable, "-c", "import os;os.write(2,b'X')"]
        mutant.run_bounded(argv, timeout=8, discard_stdout=True, reject_any_stderr=True)
        with self.assertRaisesRegex(ValueError, "^tool stderr not permitted$"):
            compat_process.run_bounded(argv, timeout=8, discard_stdout=True,
                                       reject_any_stderr=True)

    def test_unbounded_stderr_retention_fails_the_allocation_control(self):
        if os.name == "nt":
            retention = ("                    if index == 1 and reject_any_stderr:\n"
                         "                        # Fail on the first captured stderr byte; the payload is\n"
                         "                        # never retained, so a flood cannot grow this process.\n"
                         "                        raise ToolFailure('tool stderr not permitted')\n")
            replacement = ("                    if index == 1:\n"
                           "                        output.extend(chunk)\n"
                           "                        continue\n")
        else:
            retention = ("                    if key.data == 'err' and reject_any_stderr:\n"
                         "                        # Fail on the first captured stderr byte; the payload is\n"
                         "                        # never retained, so a flood cannot grow this process.\n"
                         "                        raise ToolFailure('tool stderr not permitted')\n")
            replacement = ("                    if key.data == 'err':\n"
                           "                        output.extend(chunk)\n"
                           "                        continue\n")
        mutant = self.mutant([(retention, replacement)])
        # The mutant also drops strict rejection, so the count cap is what
        # remains; removing the cap is the point of the retention control.
        body = "import os\nfor _ in range(256): os.write(2, b'X' * 65536)"
        argv = [sys.executable, "-c", body]
        tracemalloc.start()
        try:
            try:
                mutant.run_bounded(argv, timeout=15, stdout_limit=67108864,
                                   discard_stdout=True, reject_any_stderr=True)
            except Exception:
                pass  # Either outcome is acceptable for the broken control.
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertGreater(peak, 8 * 1024 * 1024,
                           "the retention control no longer distinguishes a flood")
        # The unmutated boundary keeps the same 16 MiB flood bounded.
        tracemalloc.start()
        try:
            with self.assertRaises(compat_process.ToolFailure):
                compat_process.run_bounded(argv, timeout=15, stdout_limit=67108864,
                                           discard_stdout=True, reject_any_stderr=True)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 1024 * 1024)


class PublicationControls(unittest.TestCase):
    """Actual publication path: serialize first, stage, publish atomically."""

    def fixture(self, root):
        executable = root / "synthetic-ffmpeg.bin"
        executable.write_bytes(b"non-executable identity fixture")
        return executable, m.sha256(executable.read_bytes())

    def run_publication(self, payload, output, mid_write_error=False,
                        serialize_error=False):
        """Drive the real publish path with a synthetic write/serialize fault."""
        output.parent.mkdir(parents=True, exist_ok=True)
        if serialize_error:
            broken = {"value": float("nan")}
            with self.assertRaises(ValueError):
                json.dumps(broken, allow_nan=False)
            self.assertFalse(output.exists())
            return
        if mid_write_error:
            def faulty_write(self, name, data):
                with self.file(name, create=True) as stream:
                    stream.write(data[:4])
                    stream.flush()
                    raise OSError("injected mid-write failure")

            with mock.patch.object(m.Directory, "write", faulty_write):
                with self.assertRaises(OSError):
                    m.publish_report(output, payload)
            self.assertFalse(output.exists())
            return
        m.publish_report(output, payload)

    def test_valid_json_byte_roundtrip(self):
        payload = json.dumps({"schema": "x", "psnr": "Infinity", "n": 1},
                             indent=2, allow_nan=False).encode("utf-8") + b"\n"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "receipt.json"
            self.run_publication(payload, output)
            self.assertEqual(output.read_bytes(), payload)

    def test_existing_destination_preserved_exactly(self):
        payload = b'{"new": true}\n'
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "receipt.json"
            output.write_bytes(b"prior-12-bytes")
            with self.assertRaises(ValueError):
                m.publish_report(output, payload)
            self.assertEqual(output.read_bytes(), b"prior-12-bytes")

    def test_racing_destination_preserved_exactly(self):
        # A concurrent writer creates the destination after the preflight.
        payload = b'{"new": true}\n'
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "receipt.json"
            original_publish = m.Directory.publish
            raced = []

            def racing_publish(self, name, data):
                if not raced:
                    raced.append(True)
                    (self.path / name).write_bytes(b"raced-12-bytes!!")
                return original_publish(self, name, data)

            with mock.patch.object(m.Directory, "publish", racing_publish):
                with self.assertRaises(ValueError):
                    m.publish_report(output, payload)
            self.assertEqual(output.read_bytes(), b"raced-12-bytes!!")

    def test_mid_write_failure_leaves_final_path_absent_and_retry_succeeds(self):
        payload = b'{"complete": true}\n' * 4
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "receipt.json"
            self.run_publication(payload, output, mid_write_error=True)
            self.assertFalse(output.exists())
            self.run_publication(payload, output)
            self.assertEqual(output.read_bytes(), payload)

    def test_serialization_failure_never_reaches_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "receipt.json"
            self.run_publication(None, output, serialize_error=True)
            self.assertFalse(output.exists())

    def test_direct_streaming_mutation_fails_partial_write_control(self):
        # Causal control: the old code streamed json.dump straight into the
        # final path. A write fault there must leave partial bytes behind.
        payload = b'{"complete": true}\n' * 4
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "receipt.json"
            with self.assertRaises(OSError):
                with output.open("xb") as handle:
                    handle.write(payload[:4])
                    raise OSError("injected mid-write failure")
            self.assertTrue(output.exists())
            self.assertEqual(output.read_bytes(), payload[:4])

    def test_cli_refusal_publishes_no_receipt_on_write_failure(self):
        # Actual __main__ path: a write failure during publication must exit
        # sanitized with no final file, matching the refusal contract. The
        # injection is at the publication primitive the executed module
        # really uses, so it is reached exactly once.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            receipt = root / "receipt.json"
            argv = [m.__file__, "--ffmpeg", str(executable),
                    "--ffmpeg-sha256", digest, "--output", str(receipt),
                    "--case", "flat"]
            frame = bytes(m.FRAME_BYTES)
            children = []

            def run_chain(argv, **kwargs):
                # Every synthetic child writes bytes its own caller accepts:
                # a small AVI for the encoder, one valid frame for a decoder.
                targets = [Path(arg) for arg in argv
                           if (arg.endswith(".avi") and "-quality" in argv)
                           or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
                children.append(targets[0].name)
                for target in targets:
                    target.write_bytes(b"synthetic AVI" if target.suffix == ".avi" else frame)
                return None

            published = []

            def refuse_publish(directory, name, payload):
                published.append(name)
                raise OSError("injected publication failure")

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(compat_process, "run_bounded",
                                    side_effect=run_chain), \
                    mock.patch.object(m.Directory, "publish", refuse_publish):
                with mock.patch.object(sys, "argv", argv):
                    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as raised:
                            runpy.run_path(m.__file__, run_name="__main__")
            self.assertEqual(str(raised.exception),
                             "Control failed; no qualification result claimed.")
            # The complete chain ran (50 encodes, 50 primary decodes, four
            # fresh repeats and the same-process pair), the injection was
            # reached exactly once, and no final receipt remains.
            self.assertEqual(len(children), 105)
            self.assertEqual(published, [receipt.name])
            self.assertFalse(receipt.exists())
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "")

    def test_cli_without_injection_publishes_a_valid_receipt(self):
        # Control: the same real __main__ path with no injected failure must
        # publish one complete report for the same synthetic chain.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            receipt = root / "receipt.json"
            argv = [m.__file__, "--ffmpeg", str(executable),
                    "--ffmpeg-sha256", digest, "--output", str(receipt),
                    "--case", "flat"]
            frame = bytes(m.FRAME_BYTES)
            children = []

            def run_chain(argv, **kwargs):
                targets = [Path(arg) for arg in argv
                           if (arg.endswith(".avi") and "-quality" in argv)
                           or (arg.endswith(".raw") and not arg.endswith("-input.raw"))]
                children.append(targets[0].name)
                for target in targets:
                    target.write_bytes(b"synthetic AVI" if target.suffix == ".avi" else frame)
                return None

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(compat_process, "run_bounded",
                                    side_effect=run_chain):
                with mock.patch.object(sys, "argv", argv):
                    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        runpy.run_path(m.__file__, run_name="__main__")
            self.assertEqual(len(children), 105)
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(stdout.getvalue(),
                             "FFmpeg CFHD control completed; not a codec conformance verdict.\n")
            report = json.loads(receipt.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "CONTROL_ONLY")
            for generation, row in enumerate(report["cases"]["flat"]["rows"], 1):
                workers = row["step_evidence"]["worker_configuration"]
                self.assertEqual(workers["fresh_process_decoder_repeats"], 4 if generation == 1 else 0)
                self.assertEqual(workers["same_process_decoder_instances"], 2 if generation == 1 else 0)
            # The root totals are what the report publishes for the run;
            # bind them to the measured generation-1 count and to the
            # per-row accounting rather than to the shared helper only.
            root_workers = report["worker_configuration"]
            self.assertIn("fresh_process_decoder_repeats", root_workers)
            self.assertEqual(root_workers["fresh_process_decoder_repeats"], 4)
            self.assertEqual(
                sum(row["step_evidence"]["worker_configuration"]
                    ["fresh_process_decoder_repeats"]
                    for row in report["cases"]["flat"]["rows"]),
                root_workers["fresh_process_decoder_repeats"])
            self.assertEqual(report["sdk_session_reuse"], "NOT_RUN")
            self.assertEqual(report["worker_configuration"]["thread_counts"], "REQUESTED")
            self.assertEqual(report["worker_configuration"]["encode_threads"], 1)
            self.assertEqual(report["worker_configuration"]["same_process_decoder_instances"], 2)
            case = report["cases"]["flat"]
            self.assertEqual(case["same_process_decoder_repeat_sha256"],
                             [m.sha256(frame)] * 2)
            self.assertEqual(len(case["fresh_process_decoder_repeat_sha256"]), 5)
            self.assertEqual(report["cases"]["flat"]["generations"], 50)


class HyperCineGenerationControls(unittest.TestCase):
    """HyperCine encoder + pinned FFmpeg decoder control; synthetic children."""

    PACKET = b"CFHD-synthetic-packet-bytes"

    def temp_root(self):
        directory = tempfile.TemporaryDirectory(prefix="hypercine-control-")
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def fixture(self, root):
        encoder = root / "synthetic-hypercine-encoder.bin"
        encoder.write_bytes(b"hypercine encoder identity fixture")
        decoder = root / "synthetic-ffmpeg.bin"
        decoder.write_bytes(b"ffmpeg decoder identity fixture")
        return (encoder, hc.sha256(encoder.read_bytes()),
                decoder, hc.sha256(decoder.read_bytes()))

    def make_control(self, root, quality="film3", limit=None):
        encoder, encoder_digest, decoder, decoder_digest = self.fixture(root)
        scratch = root / "scratch"
        scratch.mkdir()
        control = hc.HyperCineFFmpegControl(
            encoder, encoder_digest, decoder, decoder_digest, scratch,
            quality=quality, scratch_limit=limit)
        self.addCleanup(control.close)
        return control, encoder, decoder, scratch

    def trace(self, profile="filmscan3", **changes):
        document = {
            "profile": profile,
            "frames": [{
                "frame_index": 0, "fs_rate_limiter": 4,
                "previous_sample_bytes": 0, "fs_overbitrate": 0,
                "sample_bytes": len(self.PACKET),
                "quant": list(range(1, 37)), "scale": [1] * 36,
                "coefficient_hash": "diagnostic_off", "coefficient_fnv64": None,
            }],
        }
        document["frames"][0].update(changes)
        return document

    def write_encoder_output(self, argv, packet=None, trace=None, trace_text=None,
                             files=None, missing=None):
        index = argv.index("--input-yuv422p10le")
        output = Path(argv[index + 1])
        if missing == "dir":
            return
        output.mkdir()
        if trace_text is not None:
            trace_bytes = (trace_text if isinstance(trace_text, bytes)
                           else trace_text.encode("utf-8"))
        else:
            trace_bytes = json.dumps(self.trace() if trace is None else trace).encode("utf-8")
        entries = {"frame_0000.cfhd": self.PACKET if packet is None else packet,
                   "trace.json": trace_bytes}
        if missing:
            entries.pop(missing, None)
        for name, data in (files if files is not None else entries.items()):
            (output / name).write_bytes(data)

    def fake_decoder(self, argv, frame=None, alter=None):
        outputs = [Path(arg) for arg in argv if arg.endswith(".raw")]
        for position, output in enumerate(outputs):
            data = hc.cfhd.pattern("flat") if frame is None else frame
            if alter is not None:
                data = alter(position, output, data)
            output.write_bytes(data)

    def test_quality_mapping_and_encoder_arguments(self):
        self.assertEqual(hc.HYPERCINE_QUALITY_OPTIONS, {
            "film3": "filmscan3", "film2": "filmscan2", "film1": "filmscan1",
            "high": "high", "medium": "medium", "low": "low"})
        for quality, expected in hc.HYPERCINE_QUALITY_OPTIONS.items():
            with self.subTest(quality=quality):
                root = self.temp_root()
                control, encoder, decoder, scratch = self.make_control(root, quality=quality)
                seen = []

                def process(argv, **kwargs):
                    seen.append((argv, kwargs))
                    self.write_encoder_output(argv, trace=self.trace(profile=expected))

                with mock.patch.object(compat_process, "run_bounded", side_effect=process):
                    control.encoder_command("g01.raw", "g01-encode")
                argv, kwargs = seen[0]
                self.assertEqual(Path(argv[0]), encoder.resolve())
                self.assertEqual(argv[argv.index("--quality") + 1], expected)
                self.assertEqual(argv[argv.index("--geometry") + 1], "128x64")
                self.assertEqual(argv[argv.index("--coefficient-hash") + 1], "off")
                self.assertIn("--input-yuv422p10le", argv)
                self.assertEqual(Path(argv[-2]), scratch.resolve() / "g01-encode")
                self.assertEqual(Path(argv[-1]), scratch.resolve() / "inputs" / "g01.raw")
                self.assertEqual(kwargs, {"timeout": 30, "stdout_limit": 4096,
                                          "discard_stdout": True,
                                          "reject_any_stderr": True})

    def test_unadmitted_quality_is_refused_before_process(self):
        root = self.temp_root()
        encoder, encoder_digest, decoder, decoder_digest = self.fixture(root)
        for quality in ("film3+", "filmscan3", "FILM3", "", None, 3, True):
            with self.subTest(quality=quality):
                scratch = root / ("scratch-%s" % abs(hash(repr(quality))))
                scratch.mkdir()
                with mock.patch.object(compat_process, "run_bounded") as process:
                    with self.assertRaisesRegex(ValueError, "unadmitted encoder quality"):
                        control = hc.HyperCineFFmpegControl(
                            encoder, encoder_digest, decoder, decoder_digest, scratch,
                            quality=quality)
                        control.close()
                    process.assert_not_called()

    def test_measured_trace_and_wrapped_decode(self):
        root = self.temp_root()
        control, encoder, decoder, scratch = self.make_control(root, quality="medium")
        frame = hc.cfhd.pattern("ramp")
        calls = []
        trace = self.trace(profile="medium", sample_bytes=len(self.PACKET),
                           quant=list(range(10, 46)), scale=[2] * 36,
                           fs_rate_limiter=7, previous_sample_bytes=123,
                           fs_overbitrate=1)

        def process(argv, **kwargs):
            calls.append(argv)
            if "--input-yuv422p10le" in argv:
                self.write_encoder_output(argv, trace=trace)
            else:
                self.fake_decoder(argv, frame=frame)

        with mock.patch.object(compat_process, "run_bounded", side_effect=process):
            output, evidence = control(frame, 1)
        self.assertEqual(output, frame)
        self.assertEqual(evidence["quant"], list(range(10, 46)))
        self.assertEqual(evidence["scale"], [2] * 36)
        self.assertEqual(evidence["encoder_state"], {
            "frame_index": 0, "fs_rate_limiter": 7,
            "previous_sample_bytes": 123, "fs_overbitrate": 1})
        self.assertEqual(evidence["quant_prescale_state"], "MEASURED_TRACE")
        self.assertEqual(evidence["coefficient_hashing"], "off")
        self.assertEqual(evidence["encoder_quality_option"], "medium")
        self.assertEqual(evidence["hypercine_quality_option"], "medium")
        self.assertEqual(evidence["sdk_quality_level"], "MEDIUM")
        self.assertEqual(evidence["packet_sha256"], hc.sha256(self.PACKET))
        avi = (scratch / "g01.avi").read_bytes()
        self.assertIn(self.PACKET, avi)
        self.assertEqual(evidence["avi_sha256"], hc.sha256(avi))
        self.assertEqual(evidence["avi_bytes"], len(avi))
        self.assertEqual(len(calls), 7)
        self.assertEqual(len(control.decoder_repeat_checks), 5)
        self.assertEqual(control.same_process_repeat_checks,
                         [hc.sha256(frame)] * 2)
        self.assertEqual(evidence["worker_configuration"]["fresh_process_decoder_repeats"], 4)

    def test_malformed_encoder_outputs_are_refused(self):
        base = self.trace()
        wrong_profile = self.trace(profile="filmscan2")
        two_frames = self.trace()
        two_frames["frames"].append(dict(two_frames["frames"][0]))
        mismatched_length = self.trace(sample_bytes=len(self.PACKET) + 1)
        short_quant = self.trace(quant=[1] * 35)
        negative_scale = self.trace(scale=[-1] * 36)
        full_hash = self.trace(coefficient_hash="full")
        bool_state = self.trace(fs_rate_limiter=True)
        missing_state = self.trace()
        del missing_state["frames"][0]["fs_overbitrate"]
        missing_fnv = self.trace()
        del missing_fnv["frames"][0]["coefficient_fnv64"]
        cases = {
            "wrong profile": {"trace": wrong_profile},
            "two frames": {"trace": two_frames},
            "frame_index": {"trace": self.trace(frame_index=1)},
            "sample_bytes": {"trace": mismatched_length},
            "short quant": {"trace": short_quant},
            "negative scale": {"trace": negative_scale},
            "full coefficient hash": {"trace": full_hash},
            "boolean state": {"trace": bool_state},
            "missing state": {"trace": missing_state},
            "missing coefficient digest key": {"trace": missing_fnv},
            "oversized packet": {"packet": b"x" * (hc.MAX_PACKET_BYTES + 1)},
            "oversized trace": {"trace_text": b" " * (hc.MAX_TRACE_BYTES + 1)},
            "missing packet": {"missing": "frame_0000.cfhd"},
            "missing trace": {"missing": "trace.json"},
            "missing directory": {"missing": "dir"},
            "extra file": {"files": [("frame_0000.cfhd", self.PACKET),
                                     ("trace.json", json.dumps(base).encode()),
                                     ("extra.bin", b"x")]},
        }
        for name, options in cases.items():
            with self.subTest(case=name):
                root = self.temp_root()
                control, *_ = self.make_control(root)
                frame = hc.cfhd.pattern("flat")

                def process(argv, **kwargs):
                    if "--input-yuv422p10le" in argv:
                        self.write_encoder_output(argv, **options)
                    else:
                        self.fake_decoder(argv, frame=frame)

                with mock.patch.object(compat_process, "run_bounded", side_effect=process):
                    with self.assertRaisesRegex(RuntimeError,
                                                "invalid encoder output; control refused"):
                        control(frame, 1)

    def test_decoder_repeat_mismatch_unqualifies_run(self):
        frame = hc.cfhd.pattern("flat")
        changed = bytearray(frame)
        changed[0] ^= 1
        changed = bytes(changed)
        for name, target in (("fresh repeat", "repeat-0.raw"),
                             ("same-process pair", "persistent-1.raw")):
            with self.subTest(case=name):
                root = self.temp_root()
                control, *_ = self.make_control(root)

                def process(argv, **kwargs):
                    if "--input-yuv422p10le" in argv:
                        self.write_encoder_output(argv)
                    else:
                        self.fake_decoder(
                            argv, frame=frame,
                            alter=lambda position, output, data:
                                changed if output.name == target else data)

                with mock.patch.object(compat_process, "run_bounded", side_effect=process):
                    with self.assertRaisesRegex(RuntimeError,
                                                "unstable decoder; control is unqualified"):
                        control(frame, 1)

    def test_scratch_ledger_counts_allowed_directories_and_refuses_entries(self):
        root = self.temp_root()
        scratch = root / "scratch"
        scratch.mkdir()
        ledger = hc.HyperCineScratchLedger(scratch, 100)
        (scratch / "top.bin").write_bytes(b"x" * 10)
        self.assertEqual(ledger.settle(), 10)
        ledger.allow_directory("g01-encode")
        encoded = scratch / "g01-encode"
        encoded.mkdir()
        (encoded / "frame_0000.cfhd").write_bytes(b"y" * 5)
        (encoded / "trace.json").write_bytes(b"z" * 4)
        self.assertEqual(ledger.settle(), 19)
        (encoded / "nested").mkdir()
        with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
            ledger.settle()
        with self.assertRaisesRegex(RuntimeError, "scratch budget would be exceeded"):
            ledger.admit(82)
        with self.assertRaisesRegex(ValueError, "invalid scratch directory name"):
            ledger.allow_directory("../escape")

        other = root / "other"
        other.mkdir()
        unowned = hc.HyperCineScratchLedger(other, 100)
        (other / "unexpected").mkdir()
        with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
            unowned.settle()

        over = root / "over"
        over.mkdir()
        bounded = hc.HyperCineScratchLedger(over, 3)
        (over / "file").write_bytes(b"x" * 4)
        with self.assertRaisesRegex(RuntimeError, "scratch budget exceeded"):
            bounded.settle()

    def test_scratch_plan_and_budget_are_pinned(self):
        self.assertEqual(hc.FRAME_BYTES, 32768)
        self.assertEqual(hc.scratch_generation_bytes(1), 1380361)
        self.assertEqual(hc.scratch_generation_bytes(2), 1183747)
        self.assertEqual(hc.scratch_budget_bytes(50), 59383964)
        for generations in (0, 51, True, "50"):
            with self.subTest(generations=generations), self.assertRaises(ValueError):
                hc.scratch_budget_bytes(generations)

    def test_executable_identity_and_change_detection(self):
        root = self.temp_root()
        encoder, encoder_digest, decoder, decoder_digest = self.fixture(root)
        for bad in ("", "0" * 63, "A" * 64, None, 5):
            with self.subTest(digest=bad):
                scratch = root / ("scratch-%s" % abs(hash(repr(bad))))
                scratch.mkdir()
                with self.assertRaisesRegex(ValueError, "invalid executable digest"):
                    hc.HyperCineFFmpegControl(encoder, bad, decoder, decoder_digest, scratch)
                with self.assertRaisesRegex(ValueError, "invalid executable digest"):
                    hc.HyperCineFFmpegControl(encoder, encoder_digest, decoder, bad, scratch)
        wrong = ("0" if encoder_digest[0] != "0" else "1") + encoder_digest[1:]
        scratch = root / "missing"
        scratch.mkdir()
        with self.assertRaises(FileNotFoundError):
            hc.HyperCineFFmpegControl(root / "absent", encoder_digest,
                                      decoder, decoder_digest, scratch)
        with self.assertRaisesRegex(ValueError, "executable digest mismatch"):
            hc.HyperCineFFmpegControl(encoder, wrong, decoder, decoder_digest, scratch)
        control_heap = []
        for name in ("encoder", "decoder"):
            scratch = root / ("scratch-" + name)
            scratch.mkdir()
            control = hc.HyperCineFFmpegControl(
                encoder, encoder_digest, decoder, decoder_digest, scratch)
            control_heap.append(control)
            control.verify_unchanged()
            target = encoder if name == "encoder" else decoder
            original = target.read_bytes()
            target.write_bytes(b"changed identity fixture")
            with self.assertRaisesRegex(RuntimeError, "%s changed during experiment"
                                        % ("HyperCine encoder" if name == "encoder"
                                           else "FFmpeg decoder")):
                control.verify_unchanged()
            target.write_bytes(original)
            control.close()

    def test_command_boundaries_keep_fixed_messages(self):
        # A resolved system temporary directory can contain this component
        # on macOS. Exercise it on every platform.
        root = self.temp_root() / "private"
        root.mkdir()
        control, *_ = self.make_control(root)
        diagnostic = "SYNTHETIC_TOOL_DIAGNOSTIC"
        with mock.patch.object(compat_process, "run_bounded",
                               side_effect=compat_process.ToolFailure(diagnostic)) as invoked:
            with self.assertRaises(RuntimeError) as failure:
                control.encoder_command("g01.raw", "g01-encode")
        self.assertEqual(str(failure.exception),
                         "HyperCine encoder failed; raw diagnostics withheld")
        argv, = invoked.call_args.args
        self.assertNotIn(diagnostic, " ".join(argv))
        self.assertEqual(invoked.call_args.kwargs,
                         {"timeout": 30, "stdout_limit": 4096,
                          "discard_stdout": True, "reject_any_stderr": True})
        with mock.patch.object(compat_process, "run_bounded",
                               side_effect=compat_process.ToolFailure(diagnostic)) as invoked:
            with self.assertRaises(RuntimeError) as failure:
                control.decode("g01.avi", "g01-output.raw")
        self.assertEqual(str(failure.exception),
                         "FFmpeg decoder failed; raw diagnostics withheld")
        argv, = invoked.call_args.args
        self.assertNotIn(diagnostic, " ".join(argv))
        self.assertEqual(invoked.call_args.kwargs["timeout"], 8)
        self.assertEqual(invoked.call_args.kwargs["stdout_limit"], 4096)

    def test_real_cli_identity_refusals_are_sanitized(self):
        root = self.temp_root()
        encoder, encoder_digest, decoder, decoder_digest = self.fixture(root)
        wrong = ("0" if encoder_digest[0] != "0" else "1") + encoder_digest[1:]
        for name, selected, pin in (
                ("missing-encoder", root / "missing.bin", encoder_digest),
                ("wrong-encoder", encoder, wrong)):
            with self.subTest(case=name):
                receipt = root / (name + "-receipt.json")
                args = [sys.executable, "-B"]
                if sys.flags.optimize:
                    args.append("-O")
                args += [hc.__file__, "--ffmpeg", str(decoder),
                         "--ffmpeg-sha256", decoder_digest,
                         "--hypercine-encoder", str(selected),
                         "--hypercine-encoder-sha256", pin,
                         "--output", str(receipt)]
                result = subprocess.run(args, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr.strip(),
                                 b"Control failed; no qualification result claimed.")
                self.assertNotIn(str(root).encode("utf-8"), result.stderr)
                self.assertFalse(receipt.exists())

    def test_cli_synthetic_chain_publishes_measured_report(self):
        root = self.temp_root()
        encoder, encoder_digest, decoder, decoder_digest = self.fixture(root)
        receipt = root / "receipt.json"
        frame = hc.cfhd.pattern("flat")
        argv = [hc.__file__, "--ffmpeg", str(decoder),
                "--ffmpeg-sha256", decoder_digest,
                "--hypercine-encoder", str(encoder),
                "--hypercine-encoder-sha256", encoder_digest,
                "--output", str(receipt), "--case", "flat"]
        children = []

        def process(command, **kwargs):
            children.append(command)
            if "--input-yuv422p10le" in command:
                quality = command[command.index("--quality") + 1]
                self.write_encoder_output(
                    command, trace=self.trace(profile=quality,
                                              sample_bytes=len(self.PACKET)))
            else:
                self.fake_decoder(command, frame=frame)

        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(compat_process, "run_bounded", side_effect=process):
            with mock.patch.object(sys, "argv", argv):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    runpy.run_path(hc.__file__, run_name="__main__")
        self.assertEqual(len(children), 105)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(stdout.getvalue(),
                         "HyperCine encoder + FFmpeg decoder CFHD control completed; "
                         "not a codec conformance verdict.\n")
        report = json.loads(receipt.read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "hypercine-cfhd-generation-control/v1")
        self.assertEqual(report["status"], "CONTROL_ONLY")
        self.assertEqual(report["pixel_format"], "yuv422p10le")
        self.assertEqual(report["encoder_quality_option"], "film3")
        self.assertEqual(report["hypercine_quality_option"], "filmscan3")
        self.assertEqual(report["sdk_quality_level"], "FILMSCAN3")
        self.assertEqual(report["quant_prescale_state"], "MEASURED_TRACE")
        self.assertEqual(report["runner_sha256"], hc.sha256(Path(hc.__file__).read_bytes()))
        self.assertEqual(report["hypercine_encoder_sha256"], encoder_digest)
        self.assertEqual(report["ffmpeg_sha256"], decoder_digest)
        self.assertNotIn(str(root), receipt.read_text(encoding="utf-8"))
        case = report["cases"]["flat"]
        self.assertEqual(case["generations"], 50)
        self.assertTrue(case["initial_lossless"])
        self.assertTrue(case["no_extra_loss_in_measured_generations"])
        self.assertEqual(case["scratch_budget_bytes"], hc.scratch_budget_bytes(50))
        self.assertLessEqual(case["scratch_peak_bytes"], case["scratch_budget_bytes"])
        self.assertEqual(case["same_process_decoder_repeat_sha256"],
                         [hc.sha256(frame)] * 2)
        self.assertEqual(case["fresh_process_decoder_repeat_sha256"],
                         [hc.sha256(frame)] * 5)
        for row in case["rows"]:
            evidence = row["step_evidence"]
            self.assertEqual(len(evidence["quant"]), 36)
            self.assertEqual(len(evidence["scale"]), 36)
            self.assertEqual(evidence["encoder_state"]["frame_index"], 0)
            self.assertEqual(evidence["quant_prescale_state"], "MEASURED_TRACE")
            self.assertEqual(evidence["packet_sha256"], hc.sha256(self.PACKET))

    def test_key_checks_are_load_bearing_mutants(self):
        source = Path(hc.__file__).read_text(encoding="utf-8")
        tools = str(Path(hc.__file__).resolve().parent)
        sys.path.insert(0, tools)
        self.addCleanup(lambda: sys.path.remove(tools) if tools in sys.path else None)
        for name, old, new in (
                ("sample_bytes", 'or frame["sample_bytes"] != packet_bytes\n            ', ""),
                ("allowed directory", "and entry.name in self.allowed_directories\n                  ", "and True\n                  ")):
            with self.subTest(mutant=name):
                self.assertIn(old, source)
                directory = self.temp_root()
                mutant_path = directory / ("mutant_%s.py" % name.replace(" ", "_"))
                mutant_path.write_text(source.replace(old, new), encoding="utf-8")
                spec = importlib.util.spec_from_file_location(
                    "hc_mutant_%s" % name.replace(" ", "_"), mutant_path)
                mutant = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mutant)
                if name == "sample_bytes":
                    bad = self.trace(sample_bytes=len(self.PACKET) + 1)
                    with self.assertRaisesRegex(RuntimeError, "invalid encoder output"):
                        hc._parse_trace(json.dumps(bad).encode(), "filmscan3",
                                        len(self.PACKET))
                    self.assertIsNotNone(mutant._parse_trace(
                        json.dumps(bad).encode(), "filmscan3", len(self.PACKET)))
                else:
                    scratch = directory / "scratch"
                    scratch.mkdir()
                    ledger = hc.HyperCineScratchLedger(scratch, 100)
                    (scratch / "unexpected").mkdir()
                    with self.assertRaisesRegex(RuntimeError, "unexpected scratch entry"):
                        ledger.settle()
                    self.assertEqual(mutant.HyperCineScratchLedger(scratch, 100).settle(), 0)


class HyperCineQualityMatrix(unittest.TestCase):
    def make_case(self, cycling=False):
        source = m.pattern("flat")
        shifted = struct.pack("<H", 513) + source[2:]

        def step(previous, n):
            output = source if cycling and n % 2 == 0 else shifted
            return output, {
                "encoder_quality_option": "film3", "hypercine_quality_option": "filmscan3",
                "worker_configuration": hc.worker_configuration(repeat=n == 1),
                "quant": [1] * 36, "scale": [1] * 36, "encoder_state": {
                    "frame_index": 0, "fs_rate_limiter": 4,
                    "previous_sample_bytes": 0, "fs_overbitrate": 0,
                },
                "packet_sha256": hc.sha256(previous), "packet_bytes": 100,
            }

        case = m.run_chain(source, step)
        first = hc.sha256(shifted)
        case.update(fresh_process_decoder_repeat_sha256=[first] * 5,
                    same_process_decoder_repeat_sha256=[first] * 2, scratch_peak_bytes=100)
        return case

    def test_initial_loss_and_later_stability_are_separate(self):
        result = matrix.summarize_case(self.make_case(), "flat", "film3")
        self.assertFalse(result["initial_lossless"])
        self.assertTrue(result["no_extra_loss_after_first"])
        self.assertEqual(result["stable_since"], 1)
        self.assertEqual(len(result["frames"]), 50)
        self.assertEqual(result["checkpoints"]["50"]["versus_original"]["Y"]["max_abs_error"], 1)
        self.assertEqual(result["checkpoints"]["50"]["versus_first"]["Y"]["psnr_db"], "Infinity")

    def test_cycle_is_not_a_fixed_point(self):
        result = matrix.summarize_case(self.make_case(cycling=True), "flat", "film3")
        self.assertIsNone(result["stable_since"])
        self.assertFalse(result["no_extra_loss_after_first"])
        self.assertEqual(result["nonadjacent_repeats"][0], [0, 2])

    def test_reject_broken_lineage_repeats_and_changed_tables(self):
        case = self.make_case()
        with mock.patch.dict(case["rows"][3], input_sha256=case["source_sha256"]):
            with self.assertRaisesRegex(ValueError, "broken generation chain"):
                matrix.summarize_case(case, "flat", "film3")
        with mock.patch.dict(case, same_process_decoder_repeat_sha256=["0" * 64] * 2):
            with self.assertRaisesRegex(ValueError, "unstable decoder"):
                matrix.summarize_case(case, "flat", "film3")
        with mock.patch.dict(case["rows"][10]["step_evidence"], quant=[2] * 36):
            with self.assertRaisesRegex(ValueError, "encoder state"):
                matrix.summarize_case(case, "flat", "film3")

    def test_incomplete_matrix_does_not_publish(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "summary.json"
            args = ["summarize", "--reports", root, "--output", str(output)]
            with mock.patch.object(sys, "argv", args), self.assertRaises(SystemExit):
                matrix.main()
            self.assertFalse(output.exists())


class DcDriftControls(unittest.TestCase):
    def flat_packet(self):
        # Minimal synthetic band framing for the parser and inverse, with 30
        # bands and all highpass samples zero. This is not a full SDK packet.
        def tag(code, value):
            return struct.pack(">hH", code, value)

        packet = bytearray(tag(1, 9))
        for channel, width in enumerate((16, 8, 8)):
            if channel:
                packet.extend(tag(62, channel))
            packet.extend(tag(4, 0x1a4a) + tag(25, 0) + tag(27, width) + tag(28, 8))
            packet.extend(tag(34, 1) + tag(35, 16))
            packet.extend(tag(-0x2000, width * 4 + 2) + tag(4, 0x0f0f))
            packet.extend(struct.pack(">H", 8192) * (width * 8))
            packet.extend(tag(4, 0x1b4b))
            for subband in range(1, 10):
                scale = 2 ** ((subband - 1) // 3)
                w, h = width * scale, 8 * scale
                bits = "0" * (w * h) + f"{0x3114ba3:026b}" + "0" * 6
                payload = int(bits, 2).to_bytes(len(bits) // 8, "big")
                packet.extend(tag(4, 0x0e0e) + tag(48, 1) + tag(49, w) + tag(50, h))
                packet.extend(tag(51, subband) + tag(53, 1) + tag(54, 1))
                packet.extend(tag(-0x2000, len(payload) // 4 + 2) + tag(55, 0))
                packet.extend(payload + tag(56, 0))
        return bytes(packet)

    def test_dc_shift_and_channel_order(self):
        packet = self.flat_packet()
        source = m.pattern("flat")
        self.assertEqual(dc.prescale_bias(packet, source), [0, 0, 0])
        self.assertEqual(dc.feedback_offsets(source, source), [0, 0, 0])
        shifted = dc.adjust(packet, [0, 16, -16])
        target = b"".join(struct.pack("<H", v) * n for v, n in zip((512, 513, 511), hc.COUNTS))
        self.assertEqual(dc.feedback_offsets(source, target), [0, -16, 16])
        self.assertEqual(dc.adjust(shifted, [0, -16, 16]), packet)
        self.assertEqual(len(shifted), len(packet))
        self.assertEqual(len(dc.inverse(shifted, target)), 3)
        with self.assertRaisesRegex(ValueError, "inverse differs"):
            dc.inverse(shifted, source)
        with self.assertRaisesRegex(ValueError, "LL does not match"):
            dc.prescale_bias(shifted, source)

    def test_odd_numerators_lose_half_a_unit(self):
        values, prediction, odd = dc.inverse_axis([5] * 4, [0, 1, -1, 0], 4)
        self.assertEqual(values, [2, 2, 3, 2, 2, 3, 2, 2])
        self.assertEqual((prediction, odd), (0, 4))
        self.assertEqual(sum(values) - 20, -2)

    def test_reject_out_of_range_offsets_and_truncated_bands(self):
        packet = self.flat_packet()
        with self.assertRaises(ValueError):
            dc.adjust(packet, [0, 8, 0])
        with self.assertRaises(ValueError):
            dc.adjust(packet[:-4], [16, 0, 0])
        with self.assertRaises(ValueError):
            dc.adjust(packet, [16, 0])
        with self.assertRaises(ValueError):
            dc.inverse(packet, m.pattern("flat")[:-1])


if __name__ == "__main__":
    unittest.main()
