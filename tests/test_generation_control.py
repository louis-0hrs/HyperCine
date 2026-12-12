# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
import importlib.util
import contextlib
import hashlib
import io
import json
import runpy
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("control", Path(__file__).resolve().parents[1] / "tools/measure_cfhd_generations.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)
COUNTS = (4, 2, 2)


def pack(values):
    return struct.pack("<8H", *values)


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
                original_open = Path.open

                @contextlib.contextmanager
                def observe_open(path, mode="r", *args, **kwargs):
                    with original_open(path, mode, *args, **kwargs) as handle:
                        if path == encoded and mode == "rb":
                            reader = mock.Mock(wraps=handle)
                            yield reader
                            reads.extend(reader.read.call_args_list)
                        else:
                            yield handle

                def process(argv, **kwargs):
                    target = Path(argv[-1])
                    if target == encoded:
                        self.assertEqual(argv[argv.index("-fs") + 1], str(limit))
                        target.write_bytes(avi)
                    else:
                        if size == limit:
                            self.assertEqual(reads, [mock.call(limit + 1)])
                        target.write_bytes(flat)
                    return subprocess.CompletedProcess(argv, 0, stderr=b"")

                with mock.patch.object(Path, "open", observe_open), \
                        mock.patch.object(m.subprocess, "run", side_effect=process) as invoked:
                    if size == limit:
                        output, evidence = control(flat, 1)
                        self.assertEqual(output, flat)
                        self.assertEqual(evidence["avi_bytes"], limit)
                        self.assertEqual(evidence["avi_sha256"], m.sha256(avi))
                        self.assertEqual(invoked.call_count, 6)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "encoded file exceeds experiment bound"):
                            control(flat, 1)
                        self.assertEqual(invoked.call_count, 1)
                        self.assertEqual(control.decoder_repeat_checks, [])
                    self.assertEqual(reads, [mock.call(limit + 1)])

    def run_decoder_repeat_control(self, root, frames):
        executable, digest = self.fixture(root)
        control = m.FFmpegControl(executable, digest, root)
        encoded = root / "g01.avi"
        frames = iter(frames)

        def process(argv, **kwargs):
            target = Path(argv[-1])
            if target == encoded:
                target.write_bytes(b"synthetic AVI")
            else:
                self.assertEqual(Path(argv[argv.index("-i") + 1]), encoded)
                self.assertEqual(encoded.read_bytes(), b"synthetic AVI")
                target.write_bytes(next(frames))
            return subprocess.CompletedProcess(argv, 0, stderr=b"")

        return control, mock.patch.object(m.subprocess, "run", side_effect=process)

    def test_fresh_decoder_repeats_reject_unequal_frames_with_equal_evidence_digests(self):
        flat = m.pattern("flat")
        with tempfile.TemporaryDirectory() as directory:
            control, process = self.run_decoder_repeat_control(
                Path(directory), [flat] * 4 + [m.pattern("ramp")])
            # Model equal report digests; no real hash collision is needed.
            with process as invoked, mock.patch.object(m, "sha256", return_value="0" * 64):
                with self.assertRaisesRegex(RuntimeError, "unstable decoder; control is unqualified"):
                    control(flat, 1)
            self.assertEqual(invoked.call_count, 6)  # One encode, five decodes.
            self.assertEqual(control.decoder_repeat_checks, [])

    def test_fresh_decoder_repeats_keep_all_five_stable_evidence_digests(self):
        flat = m.pattern("flat")
        with tempfile.TemporaryDirectory() as directory:
            control, process = self.run_decoder_repeat_control(Path(directory), [flat] * 5)
            with process as invoked:
                observed, _ = control(flat, 1)
            self.assertEqual(invoked.call_count, 6)
            self.assertEqual(observed, flat)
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
                    mock.patch.object(m.subprocess, "run") as process:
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
            with mock.patch.object(m.subprocess, "run") as process:
                with self.assertRaises(OSError):
                    m.FFmpegControl(root / "missing.bin", "0" * 64, root)
                process.assert_not_called()

    def test_wrong_executable_digest_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            wrong = ("0" if digest[0] != "0" else "1") + digest[1:]
            with mock.patch.object(m.subprocess, "run") as process:
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    m.FFmpegControl(executable, wrong, root)
                process.assert_not_called()

    def test_invalid_executable_digest_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, _ = self.fixture(root)
            for digest in ("", "0" * 63, "g" * 64):
                with self.subTest(digest_length=len(digest)):
                    with mock.patch.object(m.subprocess, "run") as process:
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
                    with mock.patch.object(m.subprocess, "run") as process:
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
                target = Path(argv[-1])
                if target == encoded:
                    self.assertEqual(argv[argv.index("-quality") + 1], "medium")
                    target.write_bytes(b"synthetic AVI")
                else:
                    target.write_bytes(flat)
                return subprocess.CompletedProcess(argv, 0, stderr=b"")

            with mock.patch.object(m.subprocess, "run", side_effect=process) as invoked:
                output, evidence = control(flat, 1)
            self.assertEqual(output, flat)
            self.assertEqual(evidence["encoder_quality_option"], "medium")
            self.assertEqual(evidence["sdk_quality_level"], "MEDIUM")
            self.assertEqual(invoked.call_count, 6)

    def test_nonzero_exit_or_stderr_is_not_success(self):
        sentinel = b"CONTROL_PRIVATE_SENTINEL"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            control = m.FFmpegControl(executable, digest, root)
            for code, stderr in ((1, b""), (0, sentinel), (1, sentinel)):
                with self.subTest(returncode=code, has_stderr=bool(stderr)):
                    outcome = subprocess.CompletedProcess([], code, stderr=stderr)
                    with mock.patch.object(m.subprocess, "run", return_value=outcome):
                        with self.assertRaises(RuntimeError) as raised:
                            control.command(["synthetic-argument"])
                    self.assertNotIn(sentinel.decode(), str(raised.exception))

    def assert_cli_refusal(self, failing_call, timeout):
        # Execute the actual __main__ exception handler, replacing only the
        # external process boundary. A decode failure must follow one encode.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            receipt = root / "receipt.json"
            argv = [m.__file__, "--ffmpeg", str(executable),
                    "--ffmpeg-sha256", digest, "--output", str(receipt),
                    "--case", "flat"]
            sentinel = b"CONTROL_PRIVATE_SENTINEL"
            failure = (subprocess.TimeoutExpired([sentinel.decode()], 8,
                       output=sentinel, stderr=sentinel) if timeout else
                       subprocess.CompletedProcess([], 1, stderr=sentinel))
            outcomes = iter([subprocess.CompletedProcess([], 0, stderr=b"")
                             for _ in range(failing_call - 1)] + [failure])

            def process_outcome(argv, **kwargs):
                outcome = next(outcomes)
                if isinstance(outcome, Exception):
                    raise outcome
                if outcome.returncode == 0:
                    Path(argv[-1]).write_bytes(b"synthetic AVI")
                return outcome

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", argv):
                with mock.patch.object(m.subprocess, "run", side_effect=process_outcome) as process:
                    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as raised:
                            runpy.run_path(m.__file__, run_name="__main__")
            self.assertEqual(str(raised.exception),
                             "Control failed; no qualification result claimed.")
            self.assertFalse(receipt.exists())
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(process.call_count, failing_call)
            self.assertIn("cfhd", process.call_args_list[0].args[0])
            if failing_call == 2:
                self.assertIn("rawvideo", process.call_args_list[1].args[0])
            for call in process.call_args_list:
                self.assertEqual(call.kwargs["timeout"], 8)
                self.assertEqual(call.kwargs["stdout"], subprocess.DEVNULL)
                self.assertEqual(call.kwargs["stderr"], subprocess.PIPE)
                self.assertIn("-nostdin", call.args[0])
                self.assertIn("-n", call.args[0])

    def test_encode_and_decode_failures_publish_no_receipt(self):
        for failing_call in (1, 2):
            with self.subTest(failing_call=failing_call):
                self.assert_cli_refusal(failing_call, timeout=False)

    def test_encode_and_decode_timeouts_publish_no_receipt(self):
        for failing_call in (1, 2):
            with self.subTest(failing_call=failing_call):
                self.assert_cli_refusal(failing_call, timeout=True)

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
        # sanitized with no final file, matching the existing refusal contract.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            receipt = root / "receipt.json"
            argv = [m.__file__, "--ffmpeg", str(executable),
                    "--ffmpeg-sha256", digest, "--output", str(receipt),
                    "--case", "flat"]

            def process_outcome(argv, **kwargs):
                Path(argv[-1]).write_bytes(b"synthetic AVI")
                return subprocess.CompletedProcess(argv, 0, stderr=b"")

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", argv):
                with mock.patch.object(m.subprocess, "run", side_effect=process_outcome):
                    with mock.patch.object(m, "publish_report",
                                           side_effect=OSError("injected")):
                        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                            with self.assertRaises(SystemExit) as raised:
                                runpy.run_path(m.__file__, run_name="__main__")
            self.assertEqual(str(raised.exception),
                             "Control failed; no qualification result claimed.")
            self.assertFalse(receipt.exists())
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "")


class ScratchAccountingControls(unittest.TestCase):
    """Synthetic scratch accounting; no FFmpeg installation or media required."""

    def fixture(self, root):
        executable = root / "synthetic-ffmpeg.bin"
        executable.write_bytes(b"non-executable identity fixture")
        return executable, m.sha256(executable.read_bytes())

    def control_with_child(self, root, frames, scratch_limit, side_file_bytes=None):
        """Synthetic child; an optional side file models a muxer spill."""
        executable, digest = self.fixture(root)
        control = m.FFmpegControl(executable, digest, root, scratch_limit=scratch_limit)
        frames = iter(frames)
        encodes = []

        def process(argv, **kwargs):
            target = Path(argv[-1])
            if "cfhd" in argv:
                target.write_bytes(b"synthetic AVI")
                encodes.append(target)
                if side_file_bytes is not None and len(encodes) == 1:
                    # Written by the child itself, so the post-generation
                    # accounting sees it before the next generation is admitted.
                    (root / "muxer-side-file.bin").write_bytes(b"S" * side_file_bytes)
            else:
                target.write_bytes(next(frames))
            return subprocess.CompletedProcess(argv, 0, stderr=b"")

        return control, mock.patch.object(m.subprocess, "run", side_effect=process)

    def test_completed_plan_is_the_documented_geometry_plus_sentinels(self):
        frame = m.FRAME_BYTES
        # Input frame is written exactly; the AVI and decoded children may each
        # add one sentinel byte. Generation 1 keeps four extra repeat frames.
        self.assertEqual(m.scratch_generation_bytes(2),
                         2 * frame + 2 + m._MAX_AVI_BYTES)
        self.assertEqual(m.scratch_generation_bytes(1) - m.scratch_generation_bytes(2),
                         4 * (frame + 1))
        self.assertEqual(m.scratch_budget_bytes(50),
                         50 * (2 * frame + 2 + m._MAX_AVI_BYTES) + 4 * (frame + 1))
        # The historical 53.25 MiB logical payload figure plus 50*2 + 4 bytes.
        self.assertEqual(m.scratch_budget_bytes(50), 55836672 + 104)
        self.assertEqual(m.scratch_budget_bytes(1), m.scratch_generation_bytes(1))
        for bad in (0, 51, True):
            with self.assertRaises(ValueError):
                m.scratch_budget_bytes(bad)
        for bad in (0, -1, True):
            with self.assertRaises(ValueError):
                m.scratch_generation_bytes(bad)

    def test_generation_is_refused_before_any_child_or_file(self):
        flat = m.pattern("flat")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control, process = self.control_with_child(root, [flat] * 20, m.scratch_generation_bytes(2) - 1)
            with process as invoked:
                with self.assertRaisesRegex(RuntimeError, "scratch budget would be exceeded"):
                    control(flat, 1)
            self.assertEqual(invoked.call_count, 0)
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["synthetic-ffmpeg.bin"])

    def test_exact_generation_admission_runs_and_one_byte_less_refuses(self):
        flat = m.pattern("flat")
        exact = m.scratch_generation_bytes(2)
        for limit, expected in ((exact, True), (exact - 1, False)):
            with self.subTest(limit=limit), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                control, process = self.control_with_child(root, [flat] * 20, limit)
                with process as invoked:
                    if expected:
                        observed, _ = control(flat, 2)
                        self.assertEqual(observed, flat)
                        self.assertEqual(invoked.call_count, 2)
                        self.assertLessEqual(control.scratch.peak, limit)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "scratch budget would be exceeded"):
                            control(flat, 2)
                        self.assertEqual(invoked.call_count, 0)

    def test_settle_aborts_the_chain_when_a_child_side_file_breaks_the_budget(self):
        flat = m.pattern("flat")
        limit = m.scratch_budget_bytes(2)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control, process = self.control_with_child(
                root, [flat] * 20, limit, side_file_bytes=limit + 1)
            calls = []

            def step(raw, generation):
                calls.append(generation)
                return control(raw, generation)

            with process:
                with self.assertRaisesRegex(RuntimeError, "scratch budget exceeded"):
                    m.run_chain(flat, step, 5)
            self.assertEqual(calls, [1])
            self.assertFalse((root / "g02-input.raw").exists())

    def test_without_settle_the_same_side_file_does_not_abort_the_chain(self):
        # Causal control: the accounting check, not the file itself, stops the
        # chain. Disabling it lets the identical scenario finish every step.
        flat = m.pattern("flat")
        limit = m.scratch_budget_bytes(2)
        with tempfile.TemporaryDirectory() as directory:
            control, process = self.control_with_child(
                Path(directory), [flat] * 20, limit, side_file_bytes=limit + 1)

            def step(raw, generation):
                return control(raw, generation)

            with process, mock.patch.object(m.ScratchLedger, "settle", return_value=0):
                report = m.run_chain(flat, step, 2)
            self.assertEqual(len(report["rows"]), 2)

    def test_admission_refuses_the_next_generation_after_a_measured_overshoot(self):
        flat = m.pattern("flat")
        limit = m.scratch_budget_bytes(2)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control, process = self.control_with_child(
                root, [flat] * 20, limit, side_file_bytes=1200000)
            calls = []

            def step(raw, generation):
                calls.append(generation)
                return control(raw, generation)

            with process:
                with self.assertRaisesRegex(RuntimeError, "scratch budget would be exceeded"):
                    m.run_chain(flat, step, 5)
            # Generation 2 was attempted and refused inside its own admission
            # check, before it created a file or started a child.
            self.assertEqual(calls, [1, 2])
            self.assertFalse((root / "g02-input.raw").exists())
            self.assertFalse((root / "g02.avi").exists())

    def test_scratch_volume_free_space_is_checked_before_the_control_starts(self):
        budget = m.scratch_budget_bytes(50)
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(m.require_scratch_space(directory, budget), m.shutil.disk_usage(directory).free)
            with mock.patch.object(m.shutil, "disk_usage",
                                   return_value=mock.Mock(free=budget - 1)):
                with self.assertRaisesRegex(RuntimeError, "insufficient scratch free space"):
                    m.require_scratch_space(directory, budget)
            with mock.patch.object(m.shutil, "disk_usage", side_effect=OSError("no volume")):
                with self.assertRaisesRegex(RuntimeError, "scratch volume size unavailable"):
                    m.require_scratch_space(directory, budget)
            for bad in (0, -1, True, 1.0):
                with self.assertRaises(ValueError):
                    m.require_scratch_space(directory, bad)

    def test_ledger_peak_is_the_walked_sum_and_never_decreases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = m.ScratchLedger(root, 1000)
            (root / "a.bin").write_bytes(b"A" * 400)
            self.assertEqual(ledger.settle(), 400)
            (root / "b.bin").write_bytes(b"B" * 100)
            self.assertEqual(ledger.settle(), 500)
            (root / "a.bin").unlink()
            # Removing bytes from the directory does not refund the plan.
            self.assertEqual(ledger.settle(), 500)
            ledger.admit(500)
            with self.assertRaisesRegex(RuntimeError, "scratch budget would be exceeded"):
                ledger.admit(501)
            with self.assertRaises(ValueError):
                m.ScratchLedger(root, 0)


if __name__ == "__main__":
    unittest.main()
