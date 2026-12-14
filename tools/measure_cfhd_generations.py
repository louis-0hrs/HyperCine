#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bounded FFmpeg/CFHD control, NOT a HyperCine/GoPro/VC-5 qualification.

Trusted local FFmpeg only; no user media. Native YUV422p10le, 128x64,
one admitted encoder quality option (default film3), fresh single-frame
encoder/decoder processes at every generation. Run the independent unit
tests before interpreting a real experiment.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import re
import shutil
import stat
import struct
import sys
import tempfile

# Publication staging lives beside the report so the hardlink publish stays
# inside one filesystem; resolve this file's directory regardless of CWD.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import compat_process  # noqa: E402
from p6_output_paths import Directory  # noqa: E402

WIDTH, HEIGHT = 128, 64
TV_RANGES = ((64, 940), (64, 960), (64, 960))  # Y, U, V
COUNTS = (WIDTH * HEIGHT, WIDTH * HEIGHT // 2, WIDTH * HEIGHT // 2)
FRAME_BYTES = sum(COUNTS) * 2
_MAX_AVI_BYTES = 1024 * 1024
_EXECUTABLE_HASH_CHUNK_BYTES = 64 * 1024
# Defense in depth only: the command boundary rejects the first stderr byte,
# so this cap never retains a payload; it bounds a future caller that forgets
# the reject policy.
_COMMAND_STDERR_BOUND_BYTES = 4096
CHECKPOINTS = (1, 2, 5, 10, 25, 50)
# Raw payload of the source and retained generation frames only; not a bound
# on process RSS, transient metrics, subprocess memory or scratch disk usage.
_MAX_RETAINED_HISTORY_BYTES = 64 * 1024 * 1024
# Conservative accounting headroom for a bounded *read* sentinel, not an extra
# byte a child can legitimately add. The individual size checks refuse even
# one byte over the accepted limit, and -fs is not a hard write limit.
_BOUNDED_READ_SENTINEL_BYTES = 1


def scratch_generation_bytes(generation, counts=COUNTS):
    """Scratch plan for one generation of the fixed one-frame experiment.

    A generation keeps its input frame (written here), its encoded AVI and its
    decoded frame; both files come from a bounded child that may legitimately
    add one sentinel byte beyond its own limit. Generation 1 also keeps its
    four fresh-process decoder repeat frames and the two outputs of the
    same-process pair. These are planned bytes for this control, not a
    filesystem quota and not a bound on what a child writes before the
    post-child accounting observes it.
    """
    if type(generation) is not int or generation < 1:
        raise ValueError("generation must be positive")
    frame_bytes = 2 * sum(_validated_plane_counts(counts))
    planned = 2 * frame_bytes + 2 * _BOUNDED_READ_SENTINEL_BYTES + _MAX_AVI_BYTES
    if generation == 1:
        planned += 6 * (frame_bytes + _BOUNDED_READ_SENTINEL_BYTES)
    return planned


def scratch_budget_bytes(generations, counts=COUNTS):
    """Completed-chain fail-closed admission budget for the fixed experiment."""
    if type(generations) is not int or not 1 <= generations <= 50:
        raise ValueError("generations must be 1..50")
    return sum(scratch_generation_bytes(n, counts) for n in range(1, generations + 1))


# The six SDK encoder quality levels this control admits, by the local
# FFmpeg option name. The "+"/film1.5 variants of the option are not the
# six SDK levels and stay unadmitted rather than silently mapping to one.
QUALITY_LEVELS = {
    "film3": "FILMSCAN3", "film2": "FILMSCAN2", "film1": "FILMSCAN1",
    "high": "HIGH", "medium": "MEDIUM", "low": "LOW",
}


def _validated_quality(quality):
    # Reject an unadmitted option before any encoder/decoder process starts.
    if type(quality) is not str or quality not in QUALITY_LEVELS:
        raise ValueError("unadmitted encoder quality option")
    return quality


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _executable_sha256(path):
    # Hash the complete file without retaining an executable-sized buffer.
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_EXECUTABLE_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _validated_plane_counts(counts):
    # Snapshot a list so a step cannot change the measured geometry after preflight.
    if type(counts) is list and len(counts) == 3:
        counts = tuple(counts)
    if (type(counts) is not tuple or len(counts) != 3
            or any(type(count) is not int or count <= 0 for count in counts)
            or counts[0] != 2 * counts[1] or counts[1] != counts[2]):
        raise ValueError("invalid 4:2:2 plane counts")
    return counts


def _unpack_planes(view, counts):
    # The buffer's element count can differ from its byte length.
    if view.nbytes != sum(counts) * 2:
        raise ValueError("invalid frame length")
    if not view.c_contiguous:
        raise ValueError("frame buffer must be C-contiguous")
    values = tuple(v[0] for v in struct.iter_unpack("<H", view))
    if any(v > 1023 for v in values):
        raise ValueError("sample outside 10-bit domain")
    planes, start = [], 0
    for count in counts:
        planes.append(values[start:start + count])
        start += count
    return planes


def unpack_frame(raw, counts=COUNTS):
    counts = _validated_plane_counts(counts)
    with memoryview(raw) as view:
        return _unpack_planes(view, counts)


def _snapshot_frame(raw, counts):
    # Validate and copy through the same view so the admitted byte extent
    # is also the extent of the immutable snapshot.
    with memoryview(raw) as view:
        _unpack_planes(view, counts)
        return raw if type(raw) is bytes else view.tobytes()


def plane_metrics(reference, observed):
    if not reference or len(reference) != len(observed):
        raise ValueError("mismatched or empty planes")
    errors = [b - a for a, b in zip(reference, observed)]
    mse = sum(e * e for e in errors) / len(errors)
    return {
        "changed_samples": sum(e != 0 for e in errors),
        "max_abs_error": max(abs(e) for e in errors),
        "signed_bias": sum(errors) / len(errors),
        "mse": mse,
        # JSON has no portable numeric infinity; never invent a finite score.
        "psnr_db": "Infinity" if mse == 0 else 10 * math.log10(1023 ** 2 / mse),
    }


def compare_frames(reference, observed, counts=COUNTS):
    a, b = unpack_frame(reference, counts), unpack_frame(observed, counts)
    return {name: plane_metrics(x, y) for name, x, y in zip(("Y", "U", "V"), a, b)}


def _component_extrema(plane, low, high):
    # Excursions outside the declared TV range do not by themselves prove
    # clipping. Keep the 10-bit rail counts separate and never clamp samples.
    return {
        "min": min(plane), "max": max(plane),
        "at_zero": plane.count(0), "at_1023": plane.count(1023),
        "below_tv_min": sum(v < low for v in plane),
        "above_tv_max": sum(v > high for v in plane),
    }


def run_chain(source, step, generations=50, counts=COUNTS):
    if type(generations) is not int or not 1 <= generations <= 50:
        raise ValueError("generations must be 1..50")
    counts = _validated_plane_counts(counts)
    # Preflight the source plus one distinct full frame per generation, even
    # if some frames might ultimately repeat. Samples occupy two bytes each.
    if (generations + 1) * 2 * sum(counts) > _MAX_RETAINED_HISTORY_BYTES:
        raise ValueError("retained frame history exceeds byte budget")
    source = _snapshot_frame(source, counts)
    previous, first = source, None
    # Keep one immutable frame per distinct result (at most 51 frames).
    # Digests are evidence identifiers, not the equality oracle.
    seen = {source: 0}
    rows = []
    stable_since = None
    for generation in range(1, generations + 1):
        # Critical: pass the PREVIOUS decoded result, not the original source.
        output, evidence = step(previous, generation)
        output = _snapshot_frame(output, counts)
        if first is None:
            first = output
        digest = sha256(output)
        same_previous = output == previous
        stable_since = (generation - 1 if stable_since is None else stable_since) if same_previous else None
        row = {
            "generation": generation,
            "input_sha256": sha256(previous),
            "output_sha256": digest,
            "equals_previous": same_previous,
            "equals_first": output == first,
            "earlier_equal_generation": seen.get(output),
            "versus_original": compare_frames(source, output, counts),
            "versus_first": compare_frames(first, output, counts),
            "versus_previous": compare_frames(previous, output, counts),
            "component_extrema": {
                name: _component_extrema(plane, *limits)
                for name, plane, limits in zip(("Y", "U", "V"), unpack_frame(output, counts), TV_RANGES)
            },
            "step_evidence": evidence,
        }
        rows.append(row)
        seen.setdefault(output, generation)
        previous = output
    return {
        "source_sha256": sha256(source), "generations": generations,
        "initial_lossless": first == source,
        "no_extra_loss_in_measured_generations": all(r["equals_first"] for r in rows[1:]) if generations >= 2 else None,
        "observed_final_stable_since_generation": stable_since,
        "rows": rows,
    }


def pattern(name):
    rng = random.Random(0x1337BEEF)
    planes = []
    for channel, count in enumerate(COUNTS):
        width = WIDTH if channel == 0 else WIDTH // 2
        low, high = TV_RANGES[channel]
        values = []
        for index in range(count):
            x, y = index % width, index // width
            if name == "flat":
                value = 512
            elif name == "ramp":
                value = low + ((x * 13 + y * 7 + channel * 29) % (high - low + 1))
            elif name == "edges":
                # A hard step at half width with one isolated impulse on
                # each side of it: a maximum sample in the low half and a
                # minimum sample in the high half, so both polarities of
                # lone-sample response are measurable next to the edge.
                half = width // 2
                value = high if ((x >= half and (x, y) != (half + 3, 11))
                                 or (x, y) == (half - 3, 5)) else low
            elif name == "checker":
                value = high if (x + y) % 2 else low
            elif name == "noise":
                value = rng.randrange(low, high + 1)
            else:
                raise ValueError("unknown pattern")
            values.append(value)
        planes.extend(values)
    return struct.pack("<" + "H" * len(planes), *planes)


def _run_control_command(argv, timeout=8):
    """Run one pinned trusted-tool command with bounded capture.

    Any stderr byte, nonzero exit, timeout or capture failure is a failure;
    only a fixed public message leaves this boundary. Stderr bytes are never
    retained, so a diagnostic flood cannot grow this process.
    """
    try:
        compat_process.run_bounded(argv, timeout=timeout,
                                   stdout_limit=_COMMAND_STDERR_BOUND_BYTES,
                                   discard_stdout=True, reject_any_stderr=True)
    except compat_process.ToolFailure:
        raise RuntimeError("FFmpeg control failed; raw diagnostics withheld") from None


class ScratchLedger:
    """Admission and post-child accounting for one private scratch tree.

    The budget is the completed-chain worst case computed by
    ``scratch_budget_bytes``. ``admit`` refuses a generation *before* any file
    is created or any child starts; ``settle`` walks the top-level entries
    after every successful child so a chain cannot continue past its plan.
    Both are fail-closed checks inside this process; neither is a filesystem
    quota, so a child that overshoots has already written those bytes when it
    is rejected.

    The walk never follows links and never accepts anything other than a plain
    regular file: a directory, symlink, junction or other special entry is a
    refusal, not something to be measured recursively.
    """
    def __init__(self, directory, limit):
        if type(limit) is not int or limit <= 0:
            raise ValueError("invalid scratch budget")
        self.directory = Path(directory)
        self.limit = limit
        self.peak = 0

    def admit(self, planned):
        if type(planned) is not int or planned <= 0:
            raise ValueError("invalid scratch projection")
        # Account against the observed peak, not the last walk, so a
        # replacement file cannot hide bytes that were already written.
        if self.peak + planned > self.limit:
            raise RuntimeError("scratch budget would be exceeded; control refused")

    def settle(self):
        total = 0
        try:
            entries = list(self.directory.iterdir())
        except OSError:
            raise RuntimeError("scratch accounting failed; control refused") from None
        for entry in entries:
            try:
                # Refuse anything that is not a plain regular file; do not
                # follow a link or recurse into a directory a child created.
                info = entry.lstat()
            except OSError:
                raise RuntimeError("scratch accounting failed; control refused") from None
            if not stat.S_ISREG(info.st_mode):
                raise RuntimeError("unexpected scratch entry; control refused")
            total += info.st_size
        self.peak = max(self.peak, total)
        if self.peak > self.limit:
            raise RuntimeError("scratch budget exceeded; chain aborted")
        return self.peak


def require_scratch_space(directory, budget):
    """Refuse to start the control when the scratch volume cannot hold the plan."""
    if type(budget) is not int or budget <= 0:
        raise ValueError("invalid scratch budget")
    try:
        usage = shutil.disk_usage(directory)
    except OSError:
        raise RuntimeError("scratch volume size unavailable; control refused") from None
    if usage.free < budget:
        raise RuntimeError("insufficient scratch free space; control refused")
    return usage.free


class FFmpegControl:
    """Fixed trusted-binary experiment; not a hostile subprocess sandbox."""
    def __init__(self, executable, expected_sha256, directory, quality="film3",
                 *, scratch_limit=None):
        self.quality = _validated_quality(quality)
        self.exe = Path(executable).resolve(strict=True)
        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
            raise ValueError("invalid executable digest")
        if _executable_sha256(self.exe) != expected_sha256:
            raise ValueError("executable digest mismatch")
        self.pin, self.directory = expected_sha256, Path(directory)
        # Pin the scratch directory once. Every expected child output is read
        # relative to this held directory descriptor and never follows a link,
        # so a path swapped in after the accounting is refused rather than
        # read. This is bounded defense in depth, not a hostile sandbox.
        self.pinned = Directory.open(self.directory)
        self.decoder_repeat_checks = []
        self.persistent_session_repeat_checks = []
        # Default to the documented completed 50-generation plan; a caller may
        # pass a stricter limit, never a looser one than its own experiment.
        self.scratch = ScratchLedger(
            self.directory, scratch_budget_bytes(50) if scratch_limit is None else scratch_limit)

    def command(self, args):
        # Fixed synthetic small inputs, one frame, bounded output and wall time.
        _run_control_command([str(self.exe), "-hide_banner", "-loglevel", "error", "-nostdin", "-n"] + args)

    def _read_child_output(self, name, maximum):
        """Read one expected child output after its own accounting.

        The per-child accounting has already refused any entry that is not a
        plain regular file, and this open is relative to the pinned scratch
        directory without following a link. The caller's bounded read and
        exact-size checks remain the accepted extent.
        """
        return self.pinned.read(name, maximum)

    def decode(self, encoded, output):
        self.command(["-threads", "1", "-i", str(encoded), "-map", "0:v:0", "-frames:v", "1",
                      "-pix_fmt", "+yuv422p10le", "-c:v", "rawvideo", "-threads", "1",
                      "-f", "rawvideo", "-fs", str(FRAME_BYTES + 1), str(output)])
        # Account what the decoder child actually wrote before opening its
        # expected output, so an unexpected entry is refused, not read.
        self.scratch.settle()
        raw = self._read_child_output(output.name, FRAME_BYTES + 1)
        unpack_frame(raw)
        return raw

    def decode_pair(self, encoded, first, second):
        """Decode one immutable packet twice inside a single child process.

        Two separate decoder instances share process-global state, which is
        the persistent-session companion of the fresh-process repeats. It is
        not one decoder session fed two frames and not an adaptive sequence.
        """
        self.command(["-threads", "1", "-i", str(encoded), "-threads", "1", "-i", str(encoded),
                      "-map", "0:v:0", "-frames:v", "1", "-pix_fmt", "+yuv422p10le",
                      "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo",
                      "-fs", str(FRAME_BYTES + 1), str(first),
                      "-map", "1:v:0", "-frames:v", "1", "-pix_fmt", "+yuv422p10le",
                      "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo",
                      "-fs", str(FRAME_BYTES + 1), str(second)])
        # Account what the pair child actually wrote before opening either
        # expected output, so an unexpected entry is refused, not read.
        self.scratch.settle()
        frames = (self._read_child_output(first.name, FRAME_BYTES + 1),
                  self._read_child_output(second.name, FRAME_BYTES + 1))
        for frame in frames:
            unpack_frame(frame)
        return frames

    def __call__(self, raw, generation):
        unpack_frame(raw)
        # Admit the whole generation before its first byte reaches the disk.
        self.scratch.admit(scratch_generation_bytes(generation))
        source = self.directory / ("g%02d-input.raw" % generation)
        encoded = self.directory / ("g%02d.avi" % generation)
        decoded = self.directory / ("g%02d-output.raw" % generation)
        source.write_bytes(raw)
        self.command(["-f", "rawvideo", "-pixel_format", "yuv422p10le", "-video_size", "128x64",
                      "-framerate", "30", "-color_range", "tv", "-colorspace", "bt709",
                      "-color_primaries", "bt709", "-color_trc", "bt709", "-chroma_sample_location", "left",
                      "-i", str(source), "-map", "0:v:0", "-frames:v", "1",
                      "-c:v", "cfhd", "-quality", self.quality, "-pix_fmt", "+yuv422p10le",
                      "-threads", "1", "-color_range", "tv", "-colorspace", "bt709",
                      "-color_primaries", "bt709", "-color_trc", "bt709", "-chroma_sample_location", "left",
                      "-f", "avi", "-fs", str(_MAX_AVI_BYTES), str(encoded)])
        # The muxer's -fs limit can overshoot. Account what the encoder
        # child actually wrote before opening its output, then read at most
        # one extra byte to distinguish an exact-limit file from an oversized
        # one before decode.
        self.scratch.settle()
        data = self._read_child_output(encoded.name, _MAX_AVI_BYTES + 1)
        if len(data) > _MAX_AVI_BYTES:
            raise RuntimeError("encoded file exceeds experiment bound")
        output = self.decode(encoded, decoded)
        if generation == 1:
            # Compare actual decoded bytes; digests are report evidence only.
            hashes = [sha256(output)]
            for repeat in range(4):
                target = self.directory / ("repeat-%d.raw" % repeat)
                repeated = self.decode(encoded, target)
                if repeated != output:
                    raise RuntimeError("unstable decoder; control is unqualified")
                hashes.append(sha256(repeated))
            self.decoder_repeat_checks = hashes
            pair = self.decode_pair(encoded, self.directory / "persistent-0.raw",
                                    self.directory / "persistent-1.raw")
            if any(frame != output for frame in pair):
                raise RuntimeError("unstable decoder; control is unqualified")
            self.persistent_session_repeat_checks = [sha256(frame) for frame in pair]
        return output, {"avi_sha256": sha256(data), "avi_bytes": len(data),
                        "encoder_quality_option": self.quality,
                        "sdk_quality_level": QUALITY_LEVELS[self.quality],
                        "quant_prescale_state": "NOT_MEASURED",
                        "worker_configuration": {"encode_threads": 1, "decode_threads": 1,
                                                 "fresh_process_decoder_repeats": 4,
                                                 "persistent_process_decoder_instances": 2}}

    def verify_unchanged(self):
        if _executable_sha256(self.exe) != self.pin:
            raise RuntimeError("executable changed during experiment")


def publish_report(output, payload):
    """Publish serialized JSON atomically without replacing any destination.

    The complete bytes are serialized and staged with fsync inside the
    destination directory before publication. POSIX publishes through a
    no-clobber hardlink; Windows uses rename, which also refuses an existing
    destination. A failure after staging never leaves the final name present,
    and the intentionally retained private staging directory is documented in
    the receipt policy rather than silently cleaned by pathname.
    """
    output = Path(output)
    parent = output.parent if output.parent != Path("") else Path(".")
    if not parent.exists():
        raise FileNotFoundError("report destination directory is absent")
    with Directory.open(parent) as directory:
        directory.publish(output.name, payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--ffmpeg-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", choices=("flat", "ramp", "edges", "checker", "noise"), default="ramp")
    parser.add_argument("--quality", choices=tuple(QUALITY_LEVELS), default="film3")
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("report already exists")
    report = {
        "schema": "cfhd-generation-control/v1", "status": "CONTROL_ONLY",
        "runner_sha256": sha256(Path(__file__).read_bytes()), "ffmpeg_sha256": args.ffmpeg_sha256,
        "width": WIDTH, "height": HEIGHT, "pixel_format": "yuv422p10le", "range": "tv",
        "matrix": "bt709", "chroma_location": "left", "seed": "0x1337BEEF", "checkpoints": CHECKPOINTS,
        "encoder_quality_option": args.quality, "sdk_quality_level": QUALITY_LEVELS[args.quality],
        "worker_configuration": {"encode_threads": 1, "decode_threads": 1,
                                 "fresh_process_decoder_repeats": 4,
                                 "persistent_process_decoder_instances": 2},
        "limits": ["FFmpeg encoder/decoder only; no HyperCine or GoPro result", "no normative VC-5 qualification",
                   "fresh single-frame encodes plus one two-instance same-process decode; no adaptive-sequence or "
                   "multi-frame sequence-state proof",
                   "one fixed quality option per run; actual quant/prescale tables NOT_MEASURED",
                   "one worker per encode/decode; a one-worker setting or majority output is not an independent oracle",
                   "repeatability is not independent pixel correctness", "binary pinned; dynamic-library hashes not recorded",
                   "no RGB conversion requested; no coefficient-domain instrumentation",
                   "scratch budget is a fail-closed admission plan for this control, not a filesystem quota"],
        "cases": {},
    }
    budget = scratch_budget_bytes(50)
    for name in (args.case,):
        with tempfile.TemporaryDirectory(prefix="cfhd-generation-control-") as directory:
            require_scratch_space(directory, budget)
            step = FFmpegControl(args.ffmpeg, args.ffmpeg_sha256, directory,
                                 quality=args.quality, scratch_limit=budget)
            report["cases"][name] = run_chain(pattern(name), step)
            step.verify_unchanged()
            report["cases"][name]["scratch_budget_bytes"] = budget
            report["cases"][name]["scratch_peak_bytes"] = step.scratch.peak
            report["cases"][name]["fresh_process_decoder_repeat_sha256"] = step.decoder_repeat_checks
            report["cases"][name]["persistent_session_decoder_repeat_sha256"] = \
                step.persistent_session_repeat_checks
    # Serialize and validate the complete document before touching the
    # destination; a nonfinite value or encoding error must never leave a
    # partial file at the final path.
    payload = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode("utf-8")
    publish_report(args.output, payload)
    print("FFmpeg CFHD control completed; not a codec conformance verdict.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError):
        raise SystemExit("Control failed; no qualification result claimed.") from None
