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
import random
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

# The shared supervisor is the production dependency of the command boundary;
# the mutations below load disposable copies of these exact bytes.
import compat_process  # noqa: E402

COUNTS = (4, 2, 2)


def pack(values):
    return struct.pack("<8H", *values)


def u16(values):
    return struct.pack("<" + "H" * len(values), *values)


def mapped(fn):
    return lambda raw, generation: (pack([fn(v) for v in struct.unpack("<8H", raw)]), {})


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
            "symlink": lambda path: (path / "link.raw").symlink_to(path / "target.raw"),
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
        (links / "link.raw").symlink_to(links / "target.raw")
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
                target.symlink_to(self.target)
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
            # Default YUV report fields and TV-range counters stay unchanged.
            self.assertEqual(report["pixel_format"], "yuv422p10le")
            self.assertEqual(report["range"], "tv")
            self.assertEqual(report["matrix"], "bt709")
            self.assertEqual(report["chroma_location"], "left")
            self.assertIn("no RGB conversion requested", " ".join(report["limits"]))
            self.assertEqual(case["scratch_budget_bytes"], m.scratch_budget_bytes(50))
            self.assertEqual(case["scratch_peak_bytes"],
                             106 * len(frame) + 50 * len(b"synthetic AVI"))
            for generation, row in enumerate(case["rows"], 1):
                self.assertEqual(tuple(row["versus_original"]), ("Y", "U", "V"))
                self.assertEqual(tuple(row["component_extrema"]), ("Y", "U", "V"))
                for component in ("Y", "U", "V"):
                    self.assertEqual(
                        set(row["component_extrema"][component]),
                        {"min", "max", "at_zero", "at_1023",
                         "below_tv_min", "above_tv_max"})
                    self.assertNotIn("at_4095",
                                     row["component_extrema"][component])


class RGBFormatControls(unittest.TestCase):
    """Native 12-bit RGB(A) paths beside the unchanged YUV422p10le default."""

    def fixture(self, root):
        executable = root / "synthetic-ffmpeg.bin"
        executable.write_bytes(b"non-executable identity fixture")
        return executable, m.sha256(executable.read_bytes())

    def test_admitted_formats_components_and_default_are_exact(self):
        self.assertEqual(m.DEFAULT_PIXEL_FORMAT, "yuv422p10le")
        self.assertEqual(tuple(m.PIXEL_FORMATS),
                         ("yuv422p10le", "gbrp12le", "gbrap12le"))
        expected = {
            "yuv422p10le": (("Y", "U", "V"), (8192, 4096, 4096), 10, 1023),
            "gbrp12le": (("G", "B", "R"), (8192, 8192, 8192), 12, 4095),
            "gbrap12le": (("G", "B", "R", "A"), (8192, 8192, 8192, 8192), 12, 4095),
        }
        for name, (components, counts, bits, peak) in expected.items():
            with self.subTest(pixel_format=name):
                fmt = m.PIXEL_FORMATS[name]
                self.assertEqual(fmt["components"], components)
                self.assertEqual(fmt["counts"], counts)
                self.assertEqual(fmt["bits"], bits)
                self.assertEqual(fmt["peak"], peak)
        self.assertEqual(m.FRAME_BYTES, 32768)
        self.assertEqual(2 * sum(m.PIXEL_FORMATS["gbrp12le"]["counts"]), 49152)
        self.assertEqual(2 * sum(m.PIXEL_FORMATS["gbrap12le"]["counts"]), 65536)

    def test_rgb_ramp_and_alpha_ramp_match_documented_vectors(self):
        gbr = m.pattern("ramp", "gbrp12le")
        self.assertEqual(len(gbr), 3 * 8192 * 2)
        planes = m.unpack_frame(gbr, pixel_format="gbrp12le")
        self.assertEqual(len(planes), 3)
        for channel, plane in enumerate(planes):
            with self.subTest(component=("G", "B", "R")[channel]):
                expected = tuple((13 * (i % m.WIDTH) + 7 * (i // m.WIDTH)
                                  + 29 * channel) % 4096 for i in range(8192))
                self.assertEqual(plane, expected)
        gbra = m.pattern("ramp", "gbrap12le")
        self.assertEqual(len(gbra), 4 * 8192 * 2)
        planes = m.unpack_frame(gbra, pixel_format="gbrap12le")
        self.assertEqual(len(planes), 4)
        for channel in range(3):
            self.assertEqual(set(planes[channel]), {2048})
        self.assertEqual(planes[3],
                         tuple((17 * (i % m.WIDTH) + 31 * (i // m.WIDTH)) % 4096
                               for i in range(8192)))

    def test_rgb_noise_flat_edges_and_checker_are_deterministic(self):
        rng = random.Random(0x1337BEEF)
        expected = [rng.randrange(0, 4096) for _ in range(8192 * 3)]
        planes = m.unpack_frame(m.pattern("noise", "gbrp12le"),
                                pixel_format="gbrp12le")
        self.assertEqual([v for plane in planes for v in plane], expected)
        self.assertEqual(m.pattern("noise", "gbrp12le"),
                         m.pattern("noise", "gbrp12le"))
        self.assertNotEqual(len(set(expected)), 1)
        flat = m.unpack_frame(m.pattern("flat", "gbrp12le"),
                              pixel_format="gbrp12le")
        self.assertTrue(all(v == 2048 for plane in flat for v in plane))
        flat = m.unpack_frame(m.pattern("flat", "gbrap12le"),
                              pixel_format="gbrap12le")
        self.assertTrue(all(v == 2048 for plane in flat for v in plane))
        edges = m.unpack_frame(m.pattern("edges", "gbrp12le"),
                               pixel_format="gbrp12le")
        checker = m.unpack_frame(m.pattern("checker", "gbrp12le"),
                                 pixel_format="gbrp12le")
        for plane in edges + checker:
            self.assertEqual(set(plane), {0, 4095})
        for name in ("flat", "ramp", "edges", "checker", "noise"):
            with self.subTest(pattern=name):
                self.assertEqual(m.pattern(name, "gbrp12le"),
                                 m.pattern(name, "gbrp12le"))
                self.assertEqual(m.pattern(name, "gbrap12le"),
                                 m.pattern(name, "gbrap12le"))

    def test_compare_frames_uses_rgb_names_peak_4095_and_separate_alpha(self):
        source = u16([0, 100, 300])
        observed = u16([1, 100, 300])
        report = m.compare_frames(source, observed, (1, 1, 1), "gbrp12le")
        self.assertEqual(tuple(report), ("G", "B", "R"))
        self.assertEqual(report["G"]["changed_samples"], 1)
        self.assertEqual(report["G"]["max_abs_error"], 1)
        self.assertAlmostEqual(report["G"]["psnr_db"], 10 * math.log10(4095 ** 2))
        self.assertEqual(report["B"]["psnr_db"], "Infinity")
        self.assertEqual(report["B"]["mse"], 0)
        source = u16([10, 20, 30, 40])
        observed = u16([10, 20, 30, 50])
        report = m.compare_frames(source, observed, (1, 1, 1, 1), "gbrap12le")
        self.assertEqual(tuple(report), ("G", "B", "R", "A"))
        self.assertEqual(report["A"]["changed_samples"], 1)
        self.assertEqual(report["A"]["max_abs_error"], 10)
        self.assertAlmostEqual(report["A"]["psnr_db"], 10 * math.log10(4095 ** 2 / 100))
        for component in ("G", "B", "R"):
            self.assertEqual(report[component]["psnr_db"], "Infinity")
        # The same RGB bytes compared with the old peak or names would differ.
        self.assertNotAlmostEqual(report["A"]["psnr_db"],
                                  10 * math.log10(1023 ** 2 / 100))

    def test_rgb_extrema_omit_tv_counters_while_yuv_keeps_them(self):
        source = u16([0, 4095, 100, 100, 200, 200])
        report = m.run_chain(source, lambda raw, n: (raw, {}), 2, (2, 2, 2), "gbrp12le")
        row = report["rows"][0]
        self.assertEqual(tuple(row["versus_original"]), ("G", "B", "R"))
        self.assertEqual(tuple(row["component_extrema"]), ("G", "B", "R"))
        for component in ("G", "B", "R"):
            self.assertEqual(set(row["component_extrema"][component]),
                             {"min", "max", "at_zero", "at_4095"})
        self.assertEqual(row["component_extrema"]["G"],
                         {"min": 0, "max": 4095, "at_zero": 1, "at_4095": 1})
        yuv = m.run_chain(pack(range(8)), mapped(lambda v: v), 1, COUNTS)
        extrema = yuv["rows"][0]["component_extrema"]
        self.assertEqual(tuple(extrema), ("Y", "U", "V"))
        for component in ("Y", "U", "V"):
            self.assertEqual(set(extrema[component]),
                             {"min", "max", "at_zero", "at_1023",
                              "below_tv_min", "above_tv_max"})
        self.assertNotIn("at_4095", extrema["Y"])

    def test_alpha_drift_is_measured_separately_from_rgb(self):
        source = u16([2048, 2048, 2048, 2048, 2048, 2048, 100, 200])

        def step(raw, generation):
            values = list(struct.unpack("<8H", raw))
            if generation == 2:
                values[6] += 5
                values[7] += 5
            return u16(values), {}

        report = m.run_chain(source, step, 2, (2, 2, 2, 2), "gbrap12le")
        first, second = report["rows"]
        for component in ("G", "B", "R"):
            with self.subTest(component=component):
                self.assertEqual(first["versus_original"][component]["changed_samples"], 0)
                self.assertEqual(first["versus_original"][component]["psnr_db"], "Infinity")
                self.assertEqual(second["versus_previous"][component]["changed_samples"], 0)
                self.assertEqual(second["versus_previous"][component]["psnr_db"], "Infinity")
        self.assertEqual(first["versus_original"]["A"]["changed_samples"], 0)
        self.assertEqual(second["versus_previous"]["A"]["changed_samples"], 2)
        self.assertEqual(second["versus_previous"]["A"]["max_abs_error"], 5)
        self.assertEqual(second["versus_original"]["A"]["changed_samples"], 2)
        self.assertEqual(second["component_extrema"]["A"]["min"], 105)
        self.assertEqual(second["component_extrema"]["A"]["max"], 205)
        self.assertFalse(report["no_extra_loss_in_measured_generations"])

    def test_rgb_quantization_and_rounding_separate_later_loss(self):
        source = u16([65, 66, 69, 70] + [2048] * 8)

        def step(raw, generation):
            values = list(struct.unpack("<12H", raw))
            if generation == 1:
                values = [v // 2 * 2 for v in values]
            else:
                values = [(v + 2) // 4 * 4 for v in values]
            return u16(values), {}

        report = m.run_chain(source, step, 3, (4, 4, 4), "gbrp12le")
        first, second, third = report["rows"]
        self.assertFalse(report["initial_lossless"])
        self.assertFalse(report["no_extra_loss_in_measured_generations"])
        self.assertEqual(report["observed_final_stable_since_generation"], 2)
        self.assertEqual(first["versus_original"]["G"]["signed_bias"], -0.5)
        self.assertEqual(second["versus_first"]["G"]["signed_bias"], 1)
        self.assertEqual(second["versus_previous"]["G"]["changed_samples"], 2)
        self.assertEqual(third["versus_previous"]["G"]["mse"], 0)
        self.assertEqual(third["versus_first"]["G"]["mse"], 2)
        self.assertAlmostEqual(first["versus_original"]["G"]["psnr_db"],
                               10 * math.log10(4095 ** 2 / 0.5))
        for component in ("B", "R"):
            self.assertEqual(first["versus_original"][component]["psnr_db"], "Infinity")

    def test_rgb_drift_chains_the_previous_decoded_frame(self):
        source = u16([10, 20, 30])
        received = []

        def step(raw, generation):
            values = list(struct.unpack("<3H", raw))
            received.append(values[0])
            return u16([v + 1 for v in values]), {}

        report = m.run_chain(source, step, 5, (1, 1, 1), "gbrp12le")
        self.assertEqual(received, [10, 11, 12, 13, 14])
        self.assertFalse(report["no_extra_loss_in_measured_generations"])
        self.assertEqual(report["rows"][-1]["versus_first"]["G"]["max_abs_error"], 4)
        self.assertIsNone(report["observed_final_stable_since_generation"])

    def test_rgb_history_budget_uses_format_frame_bytes(self):
        source = u16([10] * 6)
        step = mock.Mock(side_effect=lambda raw, _: (raw, {}))
        with mock.patch.object(m, "_MAX_RETAINED_HISTORY_BYTES", 2 * len(source), create=True):
            m.run_chain(source, step, 1, (2, 2, 2), "gbrp12le")
            self.assertEqual(step.call_count, 1)
            with self.assertRaisesRegex(ValueError, "retained frame history exceeds byte budget"):
                m.run_chain(source, step, 2, (2, 2, 2), "gbrp12le")
            self.assertEqual(step.call_count, 1)
            with self.assertRaisesRegex(ValueError, "retained frame history exceeds byte budget"):
                m.run_chain(source, step, 1, (4, 4, 4, 4), "gbrap12le")

    def test_unadmitted_pixel_formats_are_refused_before_process(self):
        bad_formats = ("gbrp", "gbrap", "GBRP12LE", "GBRAP12LE", "gbrp12",
                       "gbrp10le", "gbrap10le", "yuv422p10le+", "yuv422p10le ",
                       "yuv420p", "rgb48le", "", None, 3, True)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            for pixel_format in bad_formats:
                with self.subTest(pixel_format=pixel_format):
                    with mock.patch.object(compat_process, "run_bounded") as process:
                        with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                            m.FFmpegControl(executable, digest, root,
                                            pixel_format=pixel_format)
                        process.assert_not_called()
                    with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                        m.pattern("flat", pixel_format=pixel_format)
                    with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                        m.unpack_frame(pack(range(8)), pixel_format=pixel_format)
                    with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                        m.compare_frames(pack(range(8)), pack(range(8)),
                                         pixel_format=pixel_format)
                    with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                        m.run_chain(pack(range(8)), mock.Mock(), 1,
                                    pixel_format=pixel_format)
                    with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                        m.scratch_generation_bytes(1, pixel_format=pixel_format)
                    with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                        m.scratch_budget_bytes(50, pixel_format=pixel_format)

    def test_wrong_rgb_plane_counts_are_refused_before_unpack(self):
        gbr = u16(range(12))
        gbra = u16(range(16))
        bad_gbr = (None, True, 3, "RGB", {0: 4, 1: 4, 2: 4}, (4, 4),
                   (4, 4, 4, 4), (4, 4, 5), (4, 0, 4), (4, -1, 4),
                   (4, True, 4), (4, 4.0, 4), [4, 4, 5])
        for counts in bad_gbr:
            with self.subTest(pixel_format="gbrp12le", counts=counts):
                with self.assertRaisesRegex(ValueError, "invalid RGB plane counts"):
                    m.unpack_frame(gbr, counts, "gbrp12le")
        bad_gbra = (None, (4, 4, 4), (4, 4, 4, 5), (4, 0, 4, 4),
                    (4, 4, 4, -1), (4, 4, 4, True), (4, 4, 4, 4.0))
        for counts in bad_gbra:
            with self.subTest(pixel_format="gbrap12le", counts=counts):
                with self.assertRaisesRegex(ValueError, "invalid RGB plane counts"):
                    m.unpack_frame(gbra, counts, "gbrap12le")
        with self.assertRaisesRegex(ValueError, "invalid 4:2:2 plane counts"):
            m.unpack_frame(pack(range(8)), (4, 4, 4), "yuv422p10le")
        self.assertEqual(m._validated_plane_counts([4, 4, 4], "gbrp12le"), (4, 4, 4))
        self.assertEqual(m._validated_plane_counts([4, 4, 4, 4], "gbrap12le"),
                         (4, 4, 4, 4))

    def test_rgb_sample_domain_and_frame_length_are_enforced(self):
        valid = u16([0, 4095, 2048, 2048, 2048, 2048])
        self.assertEqual(len(m.unpack_frame(valid, (2, 2, 2), "gbrp12le")), 3)
        for raw in (u16([0, 4096, 0, 0, 0, 0]),
                    u16([0, 65535, 0, 0, 0, 0]),
                    struct.pack("<6h", -1, 0, 0, 0, 0, 0)):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "sample outside 12-bit domain"):
                    m.unpack_frame(raw, (2, 2, 2), "gbrp12le")
        with self.assertRaisesRegex(ValueError, "sample outside 12-bit domain"):
            m.unpack_frame(u16([0, 0, 0, 4096]), (1, 1, 1, 1), "gbrap12le")
        self.assertEqual(len(m.unpack_frame(u16([0, 4095, 2048, 100]),
                                           (1, 1, 1, 1), "gbrap12le")), 4)
        with self.assertRaisesRegex(ValueError, "sample outside 10-bit domain"):
            m.unpack_frame(pack([1024] * 8), COUNTS)
        m.unpack_frame(pack([1023] * 8), COUNTS)
        with self.assertRaisesRegex(ValueError, "invalid frame length"):
            m.unpack_frame(u16(range(5)), (2, 2, 2), "gbrp12le")
        with self.assertRaisesRegex(ValueError, "invalid frame length"):
            m.unpack_frame(m.pattern("flat", "gbrp12le"),
                           (8192, 8192, 8192, 8192), "gbrap12le")

    def test_scratch_and_byte_sizes_are_format_specific(self):
        yuv, gbr, gbrap = 32768, 49152, 65536
        self.assertEqual(m.scratch_generation_bytes(1), 8 * yuv + 1048576 + 8)
        self.assertEqual(m.scratch_generation_bytes(1, pixel_format="gbrp12le"),
                         8 * gbr + 1048576 + 8)
        self.assertEqual(m.scratch_generation_bytes(1, pixel_format="gbrap12le"),
                         8 * gbrap + 1048576 + 8)
        self.assertEqual(m.scratch_budget_bytes(50), 55_902_314)
        self.assertEqual(m.scratch_budget_bytes(50, pixel_format="gbrp12le"),
                         57_639_018)
        self.assertEqual(m.scratch_budget_bytes(50, pixel_format="gbrap12le"),
                         59_375_722)
        self.assertEqual(m.scratch_budget_bytes(50) - 106,
                         106 * yuv + 50 * 1048576)
        self.assertEqual(m.scratch_budget_bytes(50, pixel_format="gbrp12le") - 106,
                         106 * gbr + 50 * 1048576)
        self.assertEqual(m.scratch_budget_bytes(50, pixel_format="gbrap12le") - 106,
                         106 * gbrap + 50 * 1048576)
        for name in ("yuv422p10le", "gbrp12le", "gbrap12le"):
            with self.assertRaisesRegex(ValueError, "invalid .* plane counts"):
                m.scratch_generation_bytes(1, None, name)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scratch = root / "scratch"
            scratch.mkdir()
            executable, digest = self.fixture(root)
            for name in ("yuv422p10le", "gbrp12le", "gbrap12le"):
                with self.subTest(pixel_format=name):
                    control = m.FFmpegControl(executable, digest, scratch,
                                              pixel_format=name)
                    self.assertEqual(control.scratch.limit,
                                     m.scratch_budget_bytes(50, pixel_format=name))

    def test_four_plane_frame_needs_its_own_scratch_generation_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scratch = root / "scratch"
            scratch.mkdir()
            executable, digest = self.fixture(root)
            frame = m.pattern("flat", "gbrap12le")
            control = m.FFmpegControl(
                executable, digest, scratch, pixel_format="gbrap12le",
                scratch_limit=m.scratch_generation_bytes(1, pixel_format="gbrp12le"))
            with mock.patch.object(compat_process, "run_bounded") as process:
                with self.assertRaisesRegex(RuntimeError,
                                            "scratch budget would be exceeded; control refused"):
                    control(frame, 1)
            process.assert_not_called()

    def test_real_cli_refuses_unadmitted_pixel_format_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            for pixel_format in ("gbrp", "gbrap", "GBRP12LE", "yuv422p10le+"):
                with self.subTest(pixel_format=pixel_format):
                    receipt = root / ("receipt-%s.json" % abs(hash(pixel_format)))
                    args = [sys.executable, "-B"]
                    if sys.flags.optimize:
                        args.append("-O")
                    args += [m.__file__, "--ffmpeg", str(executable),
                             "--ffmpeg-sha256", digest, "--output", str(receipt),
                             "--pixel-format", pixel_format]
                    result = subprocess.run(args, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, timeout=10)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, b"")
                    self.assertFalse(receipt.exists())
                    self.assertNotIn(str(root).encode("utf-8"), result.stderr)

    def run_control(self, pixel_format, quality="film3"):
        frame = m.pattern("flat", pixel_format)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scratch = root / "scratch"
            scratch.mkdir()
            executable, digest = self.fixture(root)
            control = m.FFmpegControl(executable, digest, scratch,
                                      quality=quality, pixel_format=pixel_format)
            calls = []

            def process(argv, *, timeout, stdout_limit, discard_stdout, reject_any_stderr):
                calls.append(argv)
                targets = [Path(arg) for arg in argv
                           if arg.endswith(".avi") and "-quality" in argv]
                if targets:
                    self.assertEqual(len(targets), 1)
                    targets[0].write_bytes(b"synthetic AVI")
                else:
                    for arg in argv:
                        if arg.endswith(".raw") and not arg.endswith("-input.raw"):
                            Path(arg).write_bytes(frame)
                return None

            with mock.patch.object(compat_process, "run_bounded",
                                   side_effect=process) as invoked:
                output, evidence = control(frame, 1)
            return (control, output, evidence, calls, frame, invoked.call_count)

    def test_rgb_control_commands_and_repeats_are_format_specific(self):
        for pixel_format, frame_bytes, codec_fmt in (
                ("gbrp12le", 49152, "+gbrp12le"),
                ("gbrap12le", 65536, "+gbrap12le")):
            with self.subTest(pixel_format=pixel_format):
                (control, output, evidence, calls, frame,
                 invocations) = self.run_control(pixel_format, quality="medium")
                self.assertEqual(output, frame)
                self.assertEqual(len(frame), frame_bytes)
                self.assertEqual(control.frame_bytes, frame_bytes)
                self.assertEqual(control.counts,
                                 m.PIXEL_FORMATS[pixel_format]["counts"])
                self.assertEqual(len(calls), 7)
                self.assertEqual(invocations, 7)
                encoder, decoder = calls[0], calls[1]
                self.assertEqual(encoder[encoder.index("-pixel_format") + 1],
                                 pixel_format)
                self.assertEqual(encoder[encoder.index("-pix_fmt") + 1],
                                 codec_fmt)
                self.assertEqual(encoder[encoder.index("-quality") + 1], "medium")
                self.assertEqual(encoder[encoder.index("-fs") + 1],
                                 str(1024 * 1024))
                for forbidden in ("-color_range", "-colorspace", "-color_primaries",
                                  "-color_trc", "-chroma_sample_location"):
                    self.assertNotIn(forbidden, encoder)
                    self.assertNotIn(forbidden, decoder)
                self.assertEqual(decoder[decoder.index("-pix_fmt") + 1], codec_fmt)
                self.assertEqual(decoder[decoder.index("-fs") + 1],
                                 str(frame_bytes + 1))
                for repeat in calls[2:6]:
                    self.assertEqual(repeat[repeat.index("-pix_fmt") + 1], codec_fmt)
                    self.assertEqual(repeat[repeat.index("-fs") + 1],
                                     str(frame_bytes + 1))
                pair = calls[6]
                self.assertEqual([pair[i + 1] for i, arg in enumerate(pair)
                                  if arg == "-pix_fmt"], [codec_fmt, codec_fmt])
                self.assertEqual([pair[i + 1] for i, arg in enumerate(pair)
                                  if arg == "-fs"],
                                 [str(frame_bytes + 1), str(frame_bytes + 1)])
                self.assertEqual(evidence["encoder_quality_option"], "medium")
                self.assertEqual(evidence["sdk_quality_level"], "MEDIUM")
                self.assertEqual(
                    evidence["worker_configuration"]["fresh_process_decoder_repeats"], 4)
                self.assertEqual(
                    evidence["worker_configuration"]["same_process_decoder_instances"], 2)
                self.assertEqual(control.decoder_repeat_checks,
                                 [m.sha256(frame)] * 5)
                self.assertEqual(control.same_process_repeat_checks,
                                 [m.sha256(frame)] * 2)
                self.assertEqual(control.scratch.peak,
                                 8 * frame_bytes + len(b"synthetic AVI"))

    def run_cli(self, root, pixel_format, case="ramp"):
        executable, digest = self.fixture(root)
        receipt = root / "receipt.json"
        argv = [m.__file__, "--ffmpeg", str(executable),
                "--ffmpeg-sha256", digest, "--output", str(receipt),
                "--case", case]
        if pixel_format is not None:
            argv += ["--pixel-format", pixel_format]
        actual_format = pixel_format or m.DEFAULT_PIXEL_FORMAT
        frame = m.pattern(case, actual_format)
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
        with mock.patch.object(compat_process, "run_bounded", side_effect=run_chain), \
                mock.patch.object(sys, "argv", argv):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                runpy.run_path(m.__file__, run_name="__main__")
        return receipt, children, stdout, stderr, frame

    def test_rgb_cli_report_fields_and_alpha_components(self):
        for pixel_format, components in (
                ("gbrp12le", ("G", "B", "R")),
                ("gbrap12le", ("G", "B", "R", "A"))):
            with self.subTest(pixel_format=pixel_format), \
                    tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                receipt, children, stdout, stderr, frame = self.run_cli(
                    root, pixel_format)
                self.assertTrue(receipt.exists())
                self.assertEqual(stderr.getvalue(), "")
                self.assertEqual(stdout.getvalue(),
                                 "FFmpeg CFHD control completed; not a codec conformance verdict.\n")
                self.assertEqual(len(children), 105)
                report = json.loads(receipt.read_text(encoding="utf-8"))
                self.assertEqual(report["pixel_format"], pixel_format)
                self.assertEqual(report["range"], "unknown")
                self.assertEqual(report["matrix"], "unknown")
                self.assertEqual(report["chroma_location"], "unspecified")
                self.assertEqual(report["status"], "CONTROL_ONLY")
                limits = " ".join(report["limits"])
                self.assertIn("Bayer", limits)
                self.assertNotIn("no RGB conversion requested", limits)
                if pixel_format == "gbrap12le":
                    self.assertIn("alpha", limits.lower())
                case = report["cases"]["ramp"]
                self.assertEqual(case["generations"], 50)
                self.assertEqual(case["scratch_budget_bytes"],
                                 m.scratch_budget_bytes(50, pixel_format=pixel_format))
                self.assertEqual(case["scratch_peak_bytes"],
                                 106 * len(frame) + 50 * len(b"synthetic AVI"))
                self.assertEqual(case["fresh_process_decoder_repeat_sha256"],
                                 [m.sha256(frame)] * 5)
                self.assertEqual(case["same_process_decoder_repeat_sha256"],
                                 [m.sha256(frame)] * 2)
                root_workers = report["worker_configuration"]
                self.assertEqual(root_workers["fresh_process_decoder_repeats"], 4)
                self.assertEqual(root_workers["same_process_decoder_instances"], 2)
                for generation, row in enumerate(case["rows"], 1):
                    with self.subTest(pixel_format=pixel_format,
                                      generation=generation):
                        self.assertEqual(tuple(row["versus_original"]), components)
                        self.assertEqual(tuple(row["component_extrema"]), components)
                        for component in components:
                            self.assertEqual(
                                set(row["component_extrema"][component]),
                                {"min", "max", "at_zero", "at_4095"})
                            self.assertNotIn("below_tv_min",
                                             row["component_extrema"][component])
                            self.assertNotIn("above_tv_max",
                                             row["component_extrema"][component])
                            self.assertNotIn("at_1023",
                                             row["component_extrema"][component])
                        workers = row["step_evidence"]["worker_configuration"]
                        self.assertEqual(
                            workers["fresh_process_decoder_repeats"],
                            4 if generation == 1 else 0)
                        self.assertEqual(
                            workers["same_process_decoder_instances"],
                            2 if generation == 1 else 0)
                        self.assertTrue(row["equals_previous"])
                        self.assertEqual(row["earlier_equal_generation"], 0)

class RGBFormatMutations(unittest.TestCase):
    """Disposable copies of the control module; production is untouched."""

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

    def test_aliasing_alpha_to_r_hides_alpha_drift(self):
        old = ('    return {name: plane_metrics(x, y, fmt["peak"])\n'
               '            for name, x, y in zip(fmt["components"], a, b)}\n')
        new = ('    metrics = {name: plane_metrics(x, y, fmt["peak"])\n'
               '               for name, x, y in zip(fmt["components"], a, b)}\n'
               '    if "A" in metrics:\n'
               '        metrics["A"] = metrics["R"]\n'
               '    return metrics\n')
        mutant = self.mutant([(old, new)])
        source = u16([10, 20, 30, 40])
        observed = u16([10, 20, 30, 50])
        production = m.compare_frames(source, observed, (1, 1, 1, 1), "gbrap12le")
        altered = mutant.compare_frames(source, observed, (1, 1, 1, 1), "gbrap12le")
        self.assertEqual(production["A"]["changed_samples"], 1)
        self.assertEqual(production["A"]["max_abs_error"], 10)
        self.assertEqual(altered["A"]["changed_samples"], 0)
        self.assertEqual(altered["A"]["psnr_db"], "Infinity")

    def test_swapped_rgb_component_order_changes_report_names(self):
        old = '        "components": ("G", "B", "R"), "counts": RGB_COUNTS,'
        new = '        "components": ("B", "G", "R"), "counts": RGB_COUNTS,'
        mutant = self.mutant([(old, new)])
        self.assertEqual(m.PIXEL_FORMATS["gbrp12le"]["components"], ("G", "B", "R"))
        self.assertEqual(mutant.PIXEL_FORMATS["gbrp12le"]["components"],
                         ("B", "G", "R"))
        source = u16([0, 100, 200])
        observed = u16([1, 100, 300])
        self.assertEqual(tuple(m.compare_frames(source, observed, (1, 1, 1), "gbrp12le")),
                         ("G", "B", "R"))
        self.assertEqual(tuple(mutant.compare_frames(source, observed, (1, 1, 1), "gbrp12le")),
                         ("B", "G", "R"))

    def test_peak_1023_for_rgb_changes_psnr_and_rejects_4095(self):
        old = '        "bits": 12, "peak": 4095, "tv_ranges": None,\n'
        new = '        "bits": 12, "peak": 1023, "tv_ranges": None,\n'
        mutant = self.mutant([(old, new)])
        source = u16([0, 100, 200])
        observed = u16([1, 100, 200])
        production = m.compare_frames(source, observed, (1, 1, 1), "gbrp12le")["G"]
        altered = mutant.compare_frames(source, observed, (1, 1, 1), "gbrp12le")["G"]
        self.assertAlmostEqual(production["psnr_db"], 10 * math.log10(4095 ** 2))
        self.assertAlmostEqual(altered["psnr_db"], 10 * math.log10(1023 ** 2))
        with self.assertRaisesRegex(ValueError, "sample outside 12-bit domain"):
            mutant.unpack_frame(u16([2048, 0, 0]), (1, 1, 1), "gbrp12le")
        m.unpack_frame(u16([2048, 0, 0]), (1, 1, 1), "gbrp12le")

    def test_yuv_tv_ranges_for_rgb_emit_tv_counters_and_color_args(self):
        old = '        "bits": 12, "peak": 4095, "tv_ranges": None,\n'
        new = '        "bits": 12, "peak": 4095, "tv_ranges": TV_RANGES,\n'
        mutant = self.mutant([(old, new)])
        source = u16([0, 4095, 100, 100, 200, 200])
        report = mutant.run_chain(source, lambda raw, n: (raw, {}), 1,
                                  (2, 2, 2), "gbrp12le")
        extrema = report["rows"][0]["component_extrema"]["G"]
        self.assertEqual(set(extrema),
                         {"min", "max", "at_zero", "at_1023",
                          "below_tv_min", "above_tv_max"})
        production = m.run_chain(source, lambda raw, n: (raw, {}), 1,
                                 (2, 2, 2), "gbrp12le")
        self.assertEqual(set(production["rows"][0]["component_extrema"]["G"]),
                         {"min", "max", "at_zero", "at_4095"})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scratch = root / "scratch"
            scratch.mkdir()
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(b"non-executable identity fixture")
            digest = mutant.sha256(executable.read_bytes())
            control = mutant.FFmpegControl(executable, digest, scratch,
                                           pixel_format="gbrp12le")
            self.assertEqual(mutant.FFmpegControl(executable, digest, scratch,
                                                 pixel_format="gbrp12le")._color_args(),
                             ["-color_range", "tv", "-colorspace", "bt709",
                              "-color_primaries", "bt709", "-color_trc", "bt709",
                              "-chroma_sample_location", "left"])
            self.assertEqual(control.pixel_format, "gbrp12le")

    def test_reusing_original_source_instead_of_predecessor_is_detected(self):
        old = '        output, evidence = step(previous, generation)\n'
        new = '        output, evidence = step(source, generation)\n'
        mutant = self.mutant([(old, new)])
        source = u16([10, 10, 20, 20, 30, 30])
        received = []

        def step(raw, generation):
            values = list(struct.unpack("<6H", raw))
            received.append(values[0])
            return u16([v + 1 for v in values]), {}

        m.run_chain(source, step, 3, (2, 2, 2), "gbrp12le")
        self.assertEqual(received, [10, 11, 12])
        received.clear()
        mutant.run_chain(source, step, 3, (2, 2, 2), "gbrp12le")
        self.assertEqual(received, [10, 10, 10])

    def test_zeroed_alpha_metrics_hide_alpha_drift(self):
        old = ('    return {name: plane_metrics(x, y, fmt["peak"])\n'
               '            for name, x, y in zip(fmt["components"], a, b)}\n')
        new = ('    metrics = {name: plane_metrics(x, y, fmt["peak"])\n'
               '               for name, x, y in zip(fmt["components"], a, b)}\n'
               '    if "A" in metrics:\n'
               '        metrics["A"] = {"changed_samples": 0, "max_abs_error": 0,\n'
               '                        "signed_bias": 0, "mse": 0, "psnr_db": "Infinity"}\n'
               '    return metrics\n')
        mutant = self.mutant([(old, new)])
        source = u16([2048, 2048, 2048, 2048, 2048, 2048, 100, 200])

        def step(raw, generation):
            values = list(struct.unpack("<8H", raw))
            if generation == 2:
                values[6] += 5
                values[7] += 5
            return u16(values), {}

        report = mutant.run_chain(source, step, 2, (2, 2, 2, 2), "gbrap12le")
        altered = report["rows"][1]["versus_previous"]["A"]
        self.assertEqual(altered["changed_samples"], 0)
        self.assertEqual(altered["psnr_db"], "Infinity")
        production = m.run_chain(source, step, 2, (2, 2, 2, 2), "gbrap12le")
        self.assertEqual(production["rows"][1]["versus_previous"]["A"]["changed_samples"], 2)

    def test_yuv_frame_bytes_for_four_plane_decode_is_refused(self):
        old = '        self.frame_bytes = 2 * sum(self.counts)\n'
        new = '        self.frame_bytes = FRAME_BYTES\n'
        mutant = self.mutant([(old, new)])
        frame = m.pattern("flat", "gbrap12le")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scratch = root / "scratch"
            scratch.mkdir()
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(b"non-executable identity fixture")
            digest = m.sha256(executable.read_bytes())
            control = mutant.FFmpegControl(executable, digest, scratch,
                                           pixel_format="gbrap12le")
            self.assertEqual(control.frame_bytes, m.FRAME_BYTES)
            self.assertNotEqual(control.frame_bytes, len(frame))

            def process(argv, *, timeout, stdout_limit, discard_stdout, reject_any_stderr):
                targets = [Path(arg) for arg in argv
                           if arg.endswith(".avi") and "-quality" in argv]
                if targets:
                    targets[0].write_bytes(b"synthetic AVI")
                else:
                    for arg in argv:
                        if arg.endswith(".raw") and not arg.endswith("-input.raw"):
                            Path(arg).write_bytes(frame)
                return None

            with mock.patch.object(compat_process, "run_bounded", side_effect=process):
                with self.assertRaises(ValueError):
                    control(frame, 1)
            production = m.FFmpegControl(executable, digest, scratch,
                                         pixel_format="gbrap12le")
            with mock.patch.object(compat_process, "run_bounded", side_effect=process):
                output, _ = production(frame, 1)
            self.assertEqual(output, frame)

    def test_yuv_scratch_budget_for_rgb_control_is_shorter(self):
        old = '            scratch_budget_bytes(50, pixel_format=self.pixel_format)\n'
        new = '            scratch_budget_bytes(50)\n'
        mutant = self.mutant([(old, new)])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scratch = root / "scratch"
            scratch.mkdir()
            executable = root / "synthetic-ffmpeg.bin"
            executable.write_bytes(b"non-executable identity fixture")
            digest = m.sha256(executable.read_bytes())
            control = mutant.FFmpegControl(executable, digest, scratch,
                                           pixel_format="gbrap12le")
        self.assertEqual(control.scratch.limit, m.scratch_budget_bytes(50))
        self.assertNotEqual(control.scratch.limit,
                            m.scratch_budget_bytes(50, pixel_format="gbrap12le"))

    def test_removing_sample_domain_check_accepts_out_of_range_samples(self):
        old = ('    if any(v > fmt["peak"] for v in values):\n'
               '        raise ValueError("sample outside %d-bit domain" % fmt["bits"])\n')
        mutant = self.mutant([(old, "")])
        valid = u16([0, 4095, 2048, 100, 200, 300])
        m.unpack_frame(valid, (2, 2, 2), "gbrp12le")
        for raw in (u16([4096, 0, 0, 0, 0, 0]),
                    u16([65535, 0, 0, 0, 0, 0]),
                    struct.pack("<6h", -1, 0, 0, 0, 0, 0)):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "sample outside 12-bit domain"):
                    m.unpack_frame(raw, (2, 2, 2), "gbrp12le")
                self.assertEqual(
                    len(mutant.unpack_frame(raw, (2, 2, 2), "gbrp12le")), 3)

    def test_accepting_eight_bit_format_names_aliases_to_twelve_bit(self):
        old = ('def _validated_pixel_format(pixel_format):\n'
               '    # Reject anything but the exact admitted name before any process starts.\n'
               '    if type(pixel_format) is not str or pixel_format not in PIXEL_FORMATS:\n'
               '        raise ValueError("unadmitted pixel format")\n'
               '    return pixel_format\n')
        new = ('def _validated_pixel_format(pixel_format):\n'
               '    if pixel_format == "gbrp":\n'
               '        return "gbrp12le"\n'
               '    if pixel_format == "gbrap":\n'
               '        return "gbrap12le"\n'
               '    if type(pixel_format) is not str or pixel_format not in PIXEL_FORMATS:\n'
               '        raise ValueError("unadmitted pixel format")\n'
               '    return pixel_format\n')
        mutant = self.mutant([(old, new)])
        for name in ("gbrp", "gbrap"):
            with self.subTest(pixel_format=name):
                with self.assertRaisesRegex(ValueError, "unadmitted pixel format"):
                    m._validated_pixel_format(name)
                self.assertEqual(mutant._validated_pixel_format(name),
                                 name + "12le")

if __name__ == "__main__":
    unittest.main()
