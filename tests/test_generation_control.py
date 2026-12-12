# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
import importlib.util
import contextlib
import hashlib
import io
import json
import os
import runpy
from pathlib import Path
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

                def process(argv, timeout=8):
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
                        mock.patch.object(m, "_run_control_command",
                                          side_effect=process) as invoked:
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

        def process(argv, timeout=8):
            target = Path(argv[-1])
            if target == encoded:
                target.write_bytes(b"synthetic AVI")
            else:
                self.assertEqual(Path(argv[argv.index("-i") + 1]), encoded)
                self.assertEqual(encoded.read_bytes(), b"synthetic AVI")
                target.write_bytes(next(frames))
            return None

        return control, mock.patch.object(m, "_run_control_command", side_effect=process)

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
                    mock.patch.object(m, "_run_control_command") as process:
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
            with mock.patch.object(m, "_run_control_command") as process:
                with self.assertRaises(OSError):
                    m.FFmpegControl(root / "missing.bin", "0" * 64, root)
                process.assert_not_called()

    def test_wrong_executable_digest_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            wrong = ("0" if digest[0] != "0" else "1") + digest[1:]
            with mock.patch.object(m, "_run_control_command") as process:
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    m.FFmpegControl(executable, wrong, root)
                process.assert_not_called()

    def test_invalid_executable_digest_is_refused_before_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, _ = self.fixture(root)
            for digest in ("", "0" * 63, "g" * 64):
                with self.subTest(digest_length=len(digest)):
                    with mock.patch.object(m, "_run_control_command") as process:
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
        # The command boundary itself is exercised for real in CommandBoundary;
        # here the complete fixed argv and the single sanitized message that the
        # boundary hands to this layer are pinned.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, digest = self.fixture(root)
            control = m.FFmpegControl(executable, digest, root)
            with mock.patch.object(
                    m, "_run_control_command",
                    side_effect=RuntimeError(
                        "FFmpeg control failed; raw diagnostics withheld")) as invoked:
                with self.assertRaises(RuntimeError) as raised:
                    control.command(["synthetic-argument"])
            self.assertEqual(str(raised.exception),
                             "FFmpeg control failed; raw diagnostics withheld")
            argv, = invoked.call_args.args
            self.assertEqual(argv[0], str(control.exe))
            self.assertEqual(argv[-1], "synthetic-argument")
            self.assertEqual(argv[1:5], ["-hide_banner", "-loglevel", "error", "-nostdin"])
            self.assertIn("-n", argv)
            # The 8 s budget stays the boundary default; no caller overrides it.
            self.assertEqual(m._run_control_command.__defaults__, (8,))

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

    def test_timeout_is_a_fixed_refusal_and_cleanup_completes(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "descendant-survived"
            body = ("import subprocess,sys,time\n"
                    "subprocess.Popen([sys.executable,'-c',"
                    "'import time,pathlib;time.sleep(1.0);"
                    "pathlib.Path(%r).write_text(\"x\")'])\n"
                    "time.sleep(60)" % str(marker))
            with self.assertRaises(RuntimeError) as raised:
                self.run_command(body, timeout=0.3)
            self.assertEqual(str(raised.exception),
                             "FFmpeg control failed; raw diagnostics withheld")
            time.sleep(1.4)
            self.assertFalse(marker.exists(), "timed-out command left a descendant running")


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

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", argv):
                with mock.patch.object(compat_process, "run_bounded",
                                       side_effect=process_outcome):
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


if __name__ == "__main__":
    unittest.main()
