#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bounded HyperCine-encoder / FFmpeg-decoder CFHD generation control.

This is a control and measurement record, not a VC-5 conformance or GoPro
qualification. It feeds one 128x64 native yuv422p10le frame through fresh
HyperCine standalone encoder and pinned FFmpeg decoder processes at every
generation. The encoder trace supplies the actual quant/scale tables and rate
state; the decoder is a separate pinned executable, not a HyperCine decoder.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compat_process  # noqa: E402
from p6_output_paths import Directory  # noqa: E402
import measure_cfhd_generations as cfhd  # noqa: E402

WIDTH, HEIGHT = cfhd.WIDTH, cfhd.HEIGHT
PIXEL_FORMAT = "yuv422p10le"
SPEC = cfhd.PIXEL_FORMATS[PIXEL_FORMAT]
COUNTS = SPEC["counts"]
FRAME_BYTES = 2 * sum(COUNTS)

MAX_PACKET_BYTES = 512 * 1024
MAX_TRACE_BYTES = 64 * 1024
MAX_AVI_BYTES = MAX_PACKET_BYTES + 4096
ENCODER_TIMEOUT = 30
DECODER_TIMEOUT = 8
COMMAND_STDOUT_LIMIT = 4096

# HyperCine option names for the same six local FFmpeg quality options. The
# "+"/film1.5 FFmpeg variants remain unadmitted, exactly as in the control.
HYPERCINE_QUALITY_OPTIONS = {
    "film3": "filmscan3", "film2": "filmscan2", "film1": "filmscan1",
    "high": "high", "medium": "medium", "low": "low",
}

_TABLE_COUNT = 36
_STATE_FIELDS = ("frame_index", "fs_rate_limiter", "previous_sample_bytes", "fs_overbitrate")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _validated_quality(quality):
    if type(quality) is not str or quality not in HYPERCINE_QUALITY_OPTIONS:
        raise ValueError("unadmitted encoder quality option")
    return quality


def sha256(data):
    return cfhd.sha256(data)


def _executable_sha256(path):
    return cfhd._executable_sha256(path)


def scratch_generation_bytes(generation):
    """Fail-closed scratch plan for one generation of the fixed experiment."""
    if type(generation) is not int or generation < 1:
        raise ValueError("generation must be positive")
    planned = (FRAME_BYTES
               + (MAX_PACKET_BYTES + 1) + (MAX_TRACE_BYTES + 1)
               + MAX_AVI_BYTES + (FRAME_BYTES + 1))
    if generation == 1:
        planned += 6 * (FRAME_BYTES + 1)
    return planned


def scratch_budget_bytes(generations=50):
    """Completed-chain admission budget for the fixed experiment."""
    if type(generations) is not int or not 1 <= generations <= 50:
        raise ValueError("generations must be 1..50")
    return sum(scratch_generation_bytes(n) for n in range(1, generations + 1))


def _avi(packet):
    """Wrap one raw CFHD packet in the minimal unindexed AVI FFmpeg decodes."""
    if not 0 < len(packet) <= MAX_PACKET_BYTES:
        raise RuntimeError("invalid encoded packet; control refused")

    def chunk(tag, data):
        return tag + struct.pack("<I", len(data)) + data + bytes(len(data) & 1)

    avih = struct.pack("<14I", 40000, 0, 0, 0, 1, 0, 1, len(packet),
                       WIDTH, HEIGHT, 0, 0, 0, 0)
    strh = struct.pack("<4s4sIHH8I4h", b"vids", b"CFHD", 0, 0, 0, 0, 1, 25, 0, 1,
                       len(packet), 0xFFFFFFFF, 0, 0, 0, WIDTH, HEIGHT)
    strf = struct.pack("<IiiHH4sIiiII", 40, WIDTH, HEIGHT, 1, 24, b"CFHD",
                       len(packet), 0, 0, 0, 0)
    hdrl = chunk(b"LIST", b"hdrl" + chunk(b"avih", avih) +
                 chunk(b"LIST", b"strl" + chunk(b"strh", strh) +
                       chunk(b"strf", strf)))
    avi = chunk(b"RIFF", b"AVI " + hdrl +
                chunk(b"LIST", b"movi" + chunk(b"00dc", packet)))
    if len(avi) > MAX_AVI_BYTES:
        raise RuntimeError("encoded container exceeds experiment bound")
    return avi


def _bounded_int(value):
    return type(value) is int and not isinstance(value, bool)


def _parse_trace(raw, expected_profile, packet_bytes):
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("invalid encoder output; control refused") from None
    if type(document) is not dict or document.get("profile") != expected_profile:
        raise RuntimeError("invalid encoder output; control refused")
    frames = document.get("frames")
    if type(frames) is not list or len(frames) != 1 or type(frames[0]) is not dict:
        raise RuntimeError("invalid encoder output; control refused")
    frame = frames[0]
    if (not _bounded_int(frame.get("frame_index")) or frame["frame_index"] != 0
            or not _bounded_int(frame.get("sample_bytes"))
            or frame["sample_bytes"] != packet_bytes
            or frame.get("coefficient_hash") != "diagnostic_off"
            or "coefficient_fnv64" not in frame
            or frame["coefficient_fnv64"] is not None):
        raise RuntimeError("invalid encoder output; control refused")
    for field in ("quant", "scale"):
        table = frame.get(field)
        if (type(table) is not list or len(table) != _TABLE_COUNT
                or any(not _bounded_int(value) or value < 0 for value in table)):
            raise RuntimeError("invalid encoder output; control refused")
    state = {}
    for field in _STATE_FIELDS:
        if not _bounded_int(frame.get(field)):
            raise RuntimeError("invalid encoder output; control refused")
        state[field] = frame[field]
    return {"quant": list(frame["quant"]), "scale": list(frame["scale"]),
            "state": state, "coefficient_hashing": "off"}


def _run_command(argv, timeout, label):
    try:
        compat_process.run_bounded(argv, timeout=timeout,
                                   stdout_limit=COMMAND_STDOUT_LIMIT,
                                   discard_stdout=True, reject_any_stderr=True)
    except compat_process.ToolFailure:
        raise RuntimeError(label + " failed; raw diagnostics withheld") from None


class HyperCineScratchLedger:
    """Bounded scratch accounting that admits only named encoder directories."""

    def __init__(self, directory, limit):
        if type(limit) is not int or limit <= 0:
            raise ValueError("invalid scratch budget")
        self.directory = Path(directory)
        self.limit = limit
        self.peak = 0
        self.allowed_directories = set()

    def allow_directory(self, name):
        if type(name) is not str or not name or "/" in name or "\\" in name:
            raise ValueError("invalid scratch directory name")
        self.allowed_directories.add(name)

    def admit(self, planned):
        if type(planned) is not int or planned <= 0:
            raise ValueError("invalid scratch projection")
        if self.peak + planned > self.limit:
            raise RuntimeError("scratch budget would be exceeded; control refused")

    def _regular_size(self, entry):
        try:
            info = entry.lstat()
        except OSError:
            raise RuntimeError("scratch accounting failed; control refused") from None
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError("unexpected scratch entry; control refused")
        return info.st_size

    def settle(self):
        total = 0
        try:
            entries = list(self.directory.iterdir())
        except OSError:
            raise RuntimeError("scratch accounting failed; control refused") from None
        for entry in entries:
            try:
                info = entry.lstat()
            except OSError:
                raise RuntimeError("scratch accounting failed; control refused") from None
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
            elif (stat.S_ISDIR(info.st_mode)
                  and entry.name in self.allowed_directories
                  and not (getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)):
                try:
                    children = list(entry.iterdir())
                except OSError:
                    raise RuntimeError("scratch accounting failed; control refused") from None
                for child in children:
                    total += self._regular_size(child)
            else:
                raise RuntimeError("unexpected scratch entry; control refused")
        self.peak = max(self.peak, total)
        if self.peak > self.limit:
            raise RuntimeError("scratch budget exceeded; chain aborted")
        return self.peak


def worker_configuration(repeat):
    return {
        "hypercine_encoder_processes": 1,
        "hypercine_encoder_threads": "NOT_EXPOSED",
        "ffmpeg_decoder_processes": 1,
        "ffmpeg_decode_threads": 1,
        "fresh_process_decoder_repeats": 4 if repeat else 0,
        "same_process_decoder_instances": 2 if repeat else 0,
    }


class HyperCineFFmpegControl:
    """Pinned HyperCine encoder plus pinned FFmpeg decoder; not a sandbox."""

    def __init__(self, hypercine_executable, hypercine_sha256,
                 ffmpeg_executable, ffmpeg_sha256, directory,
                 quality="film3", *, scratch_limit=None):
        self.quality = _validated_quality(quality)
        self.hypercine_quality = HYPERCINE_QUALITY_OPTIONS[self.quality]
        self.encoder = self._pinned_executable(hypercine_executable, hypercine_sha256)
        self.decoder = self._pinned_executable(ffmpeg_executable, ffmpeg_sha256)
        self.encoder_pin, self.decoder_pin = hypercine_sha256, ffmpeg_sha256
        self.pinned = Directory.open(directory)
        self.directory = self.pinned.path
        try:
            self.scratch = HyperCineScratchLedger(
                self.directory,
                scratch_budget_bytes(50) if scratch_limit is None else scratch_limit)
            self.pinned.require_absent("inputs")
            self.inputs = self.pinned.child("inputs", create=True)
            self.scratch.allow_directory("inputs")
        except BaseException:
            self.pinned.close()
            raise
        self.decoder_repeat_checks = []
        self.same_process_repeat_checks = []

    @staticmethod
    def _pinned_executable(value, expected_sha256):
        if type(expected_sha256) is not str or not _HEX64.fullmatch(expected_sha256):
            raise ValueError("invalid executable digest")
        executable = Path(value).resolve(strict=True)
        if _executable_sha256(executable) != expected_sha256:
            raise ValueError("executable digest mismatch")
        return executable

    def close(self):
        if getattr(self, "inputs", None) is not None:
            self.inputs.close()
        self.pinned.close()

    def encoder_command(self, input_name, output_name):
        self.pinned.require_absent(output_name)
        self.scratch.allow_directory(output_name)
        argv = [str(self.encoder), "--geometry", "%dx%d" % (WIDTH, HEIGHT),
                "--quality", self.hypercine_quality,
                "--coefficient-hash", "off", "--input-yuv422p10le",
                str(self.directory / output_name), str(self.directory / "inputs" / input_name)]
        _run_command(argv, ENCODER_TIMEOUT, "HyperCine encoder")

    def decode(self, encoded_name, output_name):
        argv = [str(self.decoder), "-hide_banner", "-loglevel", "error",
                "-nostdin", "-n", "-threads", "1", "-i",
                str(self.directory / encoded_name), "-map", "0:v:0",
                "-frames:v", "1", "-pix_fmt", SPEC["pix_fmt"],
                "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo",
                "-fs", str(FRAME_BYTES + 1), str(self.directory / output_name)]
        _run_command(argv, DECODER_TIMEOUT, "FFmpeg decoder")
        self.scratch.settle()
        raw = self.pinned.read(output_name, FRAME_BYTES + 1)
        cfhd.unpack_frame(raw, COUNTS, PIXEL_FORMAT)
        return raw

    def decode_pair(self, encoded_name, first_name, second_name):
        argv = [str(self.decoder), "-hide_banner", "-loglevel", "error",
                "-nostdin", "-n", "-threads", "1", "-i",
                str(self.directory / encoded_name), "-threads", "1", "-i",
                str(self.directory / encoded_name), "-map", "0:v:0",
                "-frames:v", "1", "-pix_fmt", SPEC["pix_fmt"], "-c:v", "rawvideo",
                "-threads", "1", "-f", "rawvideo", "-fs", str(FRAME_BYTES + 1),
                str(self.directory / first_name), "-map", "1:v:0", "-frames:v", "1",
                "-pix_fmt", SPEC["pix_fmt"], "-c:v", "rawvideo", "-threads", "1",
                "-f", "rawvideo", "-fs", str(FRAME_BYTES + 1),
                str(self.directory / second_name)]
        _run_command(argv, DECODER_TIMEOUT, "FFmpeg decoder")
        self.scratch.settle()
        frames = (self.pinned.read(first_name, FRAME_BYTES + 1),
                  self.pinned.read(second_name, FRAME_BYTES + 1))
        for frame in frames:
            cfhd.unpack_frame(frame, COUNTS, PIXEL_FORMAT)
        return frames

    def _read_encoder_output(self, output_name):
        try:
            with self.pinned.child(output_name) as encoded:
                if set(encoded.names()) != {"frame_0000.cfhd", "trace.json"}:
                    raise RuntimeError("invalid encoder output; control refused")
                packet = encoded.read("frame_0000.cfhd", MAX_PACKET_BYTES + 1)
                trace = encoded.read("trace.json", MAX_TRACE_BYTES + 1)
        except (OSError, ValueError):
            raise RuntimeError("invalid encoder output; control refused") from None
        if (not packet or len(packet) > MAX_PACKET_BYTES
                or len(trace) > MAX_TRACE_BYTES):
            raise RuntimeError("invalid encoder output; control refused")
        return packet, _parse_trace(trace, self.hypercine_quality, len(packet))

    def __call__(self, raw, generation):
        cfhd.unpack_frame(raw, COUNTS, PIXEL_FORMAT)
        self.scratch.admit(scratch_generation_bytes(generation))
        input_name = "g%02d.raw" % generation
        output_name = "g%02d-encode" % generation
        avi_name = "g%02d.avi" % generation
        decoded_name = "g%02d-output.raw" % generation
        self.inputs.write(input_name, raw)
        self.encoder_command(input_name, output_name)
        self.scratch.settle()
        packet, measured = self._read_encoder_output(output_name)
        avi = _avi(packet)
        self.pinned.write(avi_name, avi)
        output = self.decode(avi_name, decoded_name)
        if generation == 1:
            hashes = [sha256(output)]
            for repeat in range(4):
                repeated = self.decode(avi_name, "repeat-%d.raw" % repeat)
                if repeated != output:
                    raise RuntimeError("unstable decoder; control is unqualified")
                hashes.append(sha256(repeated))
            self.decoder_repeat_checks = hashes
            pair = self.decode_pair(avi_name, "persistent-0.raw", "persistent-1.raw")
            if any(frame != output for frame in pair):
                raise RuntimeError("unstable decoder; control is unqualified")
            self.same_process_repeat_checks = [sha256(frame) for frame in pair]
        evidence = {
            "packet_sha256": sha256(packet), "packet_bytes": len(packet),
            "avi_sha256": sha256(avi), "avi_bytes": len(avi),
            "encoder_quality_option": self.quality,
            "hypercine_quality_option": self.hypercine_quality,
            "sdk_quality_level": cfhd.QUALITY_LEVELS[self.quality],
            "quant_prescale_state": "MEASURED_TRACE",
            "quant": measured["quant"], "scale": measured["scale"],
            "encoder_state": measured["state"],
            "coefficient_hashing": measured["coefficient_hashing"],
            "decoder": "pinned FFmpeg; not a VC-5 or GoPro oracle",
            "worker_configuration": worker_configuration(repeat=generation == 1),
        }
        return output, evidence

    def verify_unchanged(self):
        if _executable_sha256(self.encoder) != self.encoder_pin:
            raise RuntimeError("HyperCine encoder changed during experiment")
        if _executable_sha256(self.decoder) != self.decoder_pin:
            raise RuntimeError("FFmpeg decoder changed during experiment")


def report_limits():
    return [
        "HyperCine standalone CPU encoder plus pinned FFmpeg decoder only; "
        "not HyperCine->HyperCine, GoPro or a normative VC-5 qualification",
        "no normative VC-5 qualification",
        "fresh single-frame encodes plus one two-instance same-process decode; "
        "no adaptive-sequence or multi-frame sequence-state proof",
        "one fixed quality option per run; actual quant/prescale tables and rate "
        "state are read from the encoder trace per generation",
        "one HyperCine encoder process and one requested decoder thread per step; "
        "repeatability is not independent pixel correctness",
        "both binaries pinned; dynamic-library hashes not recorded",
        "no RGB conversion requested; native yuv422p10le only; no coefficient-domain instrumentation",
        "scratch budget is a fail-closed admission plan for this control, not a filesystem quota",
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--ffmpeg-sha256", required=True)
    parser.add_argument("--hypercine-encoder", required=True)
    parser.add_argument("--hypercine-encoder-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", choices=SPEC["patterns"], default="ramp")
    parser.add_argument("--quality", choices=tuple(HYPERCINE_QUALITY_OPTIONS), default="film3")
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("report already exists")
    report = {
        "schema": "hypercine-cfhd-generation-control/v1", "status": "CONTROL_ONLY",
        "runner_sha256": sha256(Path(__file__).read_bytes()),
        "ffmpeg_sha256": args.ffmpeg_sha256,
        "hypercine_encoder_sha256": args.hypercine_encoder_sha256,
        "width": WIDTH, "height": HEIGHT, "pixel_format": PIXEL_FORMAT,
        "range": SPEC["range"], "matrix": SPEC["matrix"],
        "chroma_location": SPEC["chroma_location"],
        "seed": "0x1337BEEF", "checkpoints": cfhd.CHECKPOINTS,
        "encoder_quality_option": args.quality,
        "hypercine_quality_option": HYPERCINE_QUALITY_OPTIONS[args.quality],
        "sdk_quality_level": cfhd.QUALITY_LEVELS[args.quality],
        "quant_prescale_state": "MEASURED_TRACE",
        "worker_configuration": worker_configuration(repeat=True),
        "sdk_session_reuse": "NOT_RUN",
        "limits": report_limits(),
        "cases": {},
    }
    budget = scratch_budget_bytes(50)
    for name in (args.case,):
        with tempfile.TemporaryDirectory(prefix="hypercine-generation-control-") as directory:
            cfhd.require_scratch_space(directory, budget)
            step = HyperCineFFmpegControl(
                args.hypercine_encoder, args.hypercine_encoder_sha256,
                args.ffmpeg, args.ffmpeg_sha256, directory,
                quality=args.quality, scratch_limit=budget)
            try:
                report["cases"][name] = cfhd.run_chain(
                    cfhd.pattern(name, PIXEL_FORMAT), step, pixel_format=PIXEL_FORMAT)
                step.verify_unchanged()
                report["cases"][name]["scratch_budget_bytes"] = budget
                report["cases"][name]["scratch_peak_bytes"] = step.scratch.peak
                report["cases"][name]["fresh_process_decoder_repeat_sha256"] = \
                    step.decoder_repeat_checks
                report["cases"][name]["same_process_decoder_repeat_sha256"] = \
                    step.same_process_repeat_checks
            finally:
                step.close()
    payload = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode("utf-8")
    cfhd.publish_report(args.output, payload)
    print("HyperCine encoder + FFmpeg decoder CFHD control completed; "
          "not a codec conformance verdict.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError):
        raise SystemExit("Control failed; no qualification result claimed.") from None
