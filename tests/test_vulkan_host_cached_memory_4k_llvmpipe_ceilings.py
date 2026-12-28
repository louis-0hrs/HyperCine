#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S27: run the S26 llvmpipe software gate once and additionally enforce
# llvmpipe-calibrated 4K wall ceilings. test-only; no Vulkan headers, no new
# geometry, no C++ harness. S26 stays the gate with 260/150/170 ms; S27 is the
# tighter follow-up check on the same three S25 measurements:
#   * exactly one fresh S26 wrapper process (S25 binary as its argument),
#     timeout 600 s, Exit 0 (not 77, not 1);
#   * explicit opt-in before starting S26: HYPERCINE_LLVMPIPE_ICD must be set
#     to a readable JSON ICD manifest, checked with the same S26 resolver; an
#     unset/empty/invalid value fails closed here as well;
#   * S27 sets no VK_* variable; S26 selects lvp and clears the add/disable
#     variables itself;
#   * child output must be exactly twenty lines in this order: the twelve
#     "S25 NEGATIVE: " rows from #660, then five "S25 " summary lines, then
#     three "S26 " lines, nothing extra and nothing missing;
#   * the twelve negative rows must be the exact held/rejected rows, in
#     order; the S25 cases line must be the exact pin (checks=18), the S25
#     wall_ms line must carry ceilings=260.0/150.0/170.0, and every wall must
#     be a well-formed, finite, strictly positive measurement for exactly one
#     of color/wavelet_h/wavelet_v before any ceiling is applied;
#   * the S25 measured_checks line must be the exact complete 8/8 pin and the
#     S25 measured_samples line must be the exact #660 sample totals with
#     poison=0x5A5A, so an unchecked or no-op repetition cannot pass;
#   * the S25 RESULT line must be PASS and name a canonical llvmpipe device:
#     exact "llvmpipe" or the recognized Mesa form
#     "llvmpipe (LLVM <version>, <bits> bits)" (no arbitrary suffix, path or
#     control characters); the S26 device line must use the same canonical
#     text, the S26 env line must be the exact clean-env line and the S26
#     result must be the exact S26 PASS line;
#   * no "MISMATCH", no "S25 RESULT: FAIL", no "NVIDIA A2" device.
# Any error prints one fixed, wrapper-owned diagnostic
# "S27 RESULT: FAIL (lane=s27-llvmpipe-ceilings stage=... code=...)"; no path,
# exception text or child output is forwarded. Child output is used only for
# validation, and only the twenty allowlisted child lines plus the three S27
# rows are printed after the whole output validates. There is no skip, so a
# missing device, a missing binary or an Exit 77 is red, never green.

import importlib.util
import math
import os
import re
import signal
import subprocess
import sys

TIMEOUT_S = 600
EXPECTED_DEVICE_PREFIX = "llvmpipe"
EXPECTED_NEGATIVE_LINES = (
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
)
EXPECTED_NEGATIVE_COUNT = len(EXPECTED_NEGATIVE_LINES)
EXPECTED_CASES_LINE = "S25 cases=3 samples=33177600 wall_checks=3 checks=18"
EXPECTED_SUMMARY_LINES = 5
EXPECTED_S26_LINES = 3
EXPECTED_LINE_COUNT = (
    EXPECTED_NEGATIVE_COUNT + EXPECTED_SUMMARY_LINES + EXPECTED_S26_LINES
)
EXPECTED_S25_CEILINGS = "ceilings=260.0/150.0/170.0"
WALL_PHASES = ("color", "wavelet_h", "wavelet_v")
TIGHT_CEILINGS = (("color", 165.0), ("wavelet_h", 125.0), ("wavelet_v", 130.0))
EXPECTED_S26_RESULT = (
    "S26 RESULT: PASS (S25 4K copy-out on llvmpipe; 33177600 samples, "
    "3 wall ceilings; not a six-profile or throughput-table qualification)"
)
EXPECTED_S26_ENV_LINE = "S26 env=clean cleared=4 pinned=2"
EXPECTED_MEASURED_CHECKS = "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8"
EXPECTED_MEASURED_SAMPLES = (
    "S25 measured_samples color=132710400 wavelet_h=66355200 "
    "wavelet_v=66355200 poison=0x5A5A"
)
NUMBER_RE = re.compile(
    r"\A[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z"
)
S25_PASS_RE = re.compile(
    r"^S25 RESULT: PASS \(3 parity cases, 33177600 samples, "
    r"3 host-cached 4K wall ceilings, 12 negative controls; "
    r"host-specific (llvmpipe.*)\)$"
)
S26_DEVICE_RE = re.compile(
    r'^S26 device="([^"]+)" cases=3 samples=33177600 wall_checks=3$'
)
ALLOWED_ICD_CODES = frozenset((
    "ICD_ENV_UNSET",
    "ICD_ENV_EMPTY",
    "ICD_MISSING",
    "ICD_UNREADABLE",
    "ICD_INVALID_JSON",
    "ICD_NOT_MANIFEST",
    "ICD_NO_LIBRARY",
))


def _load_output_module():
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "s26_s25_output.py"
    )
    spec = importlib.util.spec_from_file_location(
        "hypercine_s27_s26_s25_output", path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the shared S25 output parser")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


_output = _load_output_module()
LLVMPIPE_DEVICE_RE = _output.LLVMPIPE_DEVICE_RE


class LaneError(Exception):
    """The explicit llvmpipe ceilings lane is missing or invalid."""

    def __init__(self, code, env_name=None):
        super().__init__(code)
        self.code = code
        self.env_name = env_name


class WallError(Exception):
    """One S25 wall_ms row or ceiling field is malformed or out of range."""

    def __init__(self, code, phase=None):
        super().__init__(code)
        self.code = code
        self.phase = phase


def format_failure(stage, code, phase=None, env_name=None):
    """Return a fixed diagnostic built only from enumerated tokens."""
    fields = ["lane=s27-llvmpipe-ceilings", "stage=%s" % stage, "code=%s" % code]
    if phase is not None:
        fields.append("phase=%s" % phase)
    if env_name is not None:
        fields.append("env=%s" % env_name)
    return "S27 RESULT: FAIL (%s)" % " ".join(fields)


def fail(stage, code, phase=None, env_name=None):
    print(format_failure(stage, code, phase=phase, env_name=env_name))
    return 1


def _load_s26_wrapper(path):
    spec = importlib.util.spec_from_file_location("hypercine_s26_llvmpipe_wrapper", path)
    if spec is None or spec.loader is None:
        raise LaneError("S26_WRAPPER_INVALID")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    try:
        spec.loader.exec_module(module)
    except Exception:
        raise LaneError("S26_WRAPPER_INVALID") from None
    return module


def require_explicit_icd(s26_wrapper):
    """Validate the same explicit opt-in the S26 wrapper requires."""
    module = _load_s26_wrapper(s26_wrapper)
    try:
        return module.resolve_icd(dict(os.environ))
    except module.LaneError as exc:
        code = getattr(exc, "code", "ICD_RESOLVER_FAILED")
        if code not in ALLOWED_ICD_CODES:
            code = "ICD_RESOLVER_FAILED"
        env_name = getattr(exc, "env_name", "HYPERCINE_LLVMPIPE_ICD")
        if env_name != "HYPERCINE_LLVMPIPE_ICD":
            env_name = "HYPERCINE_LLVMPIPE_ICD"
        raise LaneError(code, env_name) from None
    except Exception:
        raise LaneError("ICD_RESOLVER_FAILED", "HYPERCINE_LLVMPIPE_ICD") from None


def _positive_wall(phase, raw):
    lowered = raw.lower()
    if lowered in (
        "nan", "+nan", "-nan", "inf", "+inf", "-inf",
        "infinity", "+infinity", "-infinity",
    ):
        raise WallError("WALL_NOT_FINITE", phase)
    if not NUMBER_RE.fullmatch(raw):
        raise WallError("WALL_MALFORMED", phase)
    value = float(raw)
    if not math.isfinite(value):
        raise WallError("WALL_NOT_FINITE", phase)
    if value <= 0.0:
        raise WallError("WALL_NOT_POSITIVE", phase)
    return value


def parse_wall_line(line):
    """Require exactly one positive finite measurement per phase first."""
    prefix = "S25 wall_ms "
    if not line.startswith(prefix):
        raise WallError("WALL_LINE_MALFORMED")
    body = line[len(prefix):]
    tokens = body.split(" ")
    if not body or any(not token for token in tokens):
        raise WallError("WALL_LINE_MALFORMED")
    walls = {}
    ceilings_raw = None
    for token in tokens:
        if "=" not in token:
            raise WallError("WALL_MALFORMED")
        key, raw = token.split("=", 1)
        if not key or not raw:
            raise WallError("WALL_MALFORMED")
        if key == "ceilings":
            if ceilings_raw is not None:
                raise WallError("CEILINGS_DUPLICATE")
            ceilings_raw = raw
        elif key in WALL_PHASES:
            if key in walls:
                raise WallError("WALL_DUPLICATE", key)
            walls[key] = _positive_wall(key, raw)
        else:
            raise WallError("WALL_FIELD_UNKNOWN")
    for phase in WALL_PHASES:
        if phase not in walls:
            raise WallError("WALL_MISSING", phase)
    if ceilings_raw is None:
        raise WallError("CEILINGS_MISSING")
    if "ceilings=" + ceilings_raw != EXPECTED_S25_CEILINGS:
        raise WallError("CEILINGS_MISMATCH")
    return walls, ceilings_raw


def kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def reap_child(proc):
    try:
        proc.communicate(timeout=10)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


def run_s26(s26_wrapper, s25_binary):
    """Run one fresh S26 wrapper; failures are returned as fixed (stage, code)."""
    try:
        proc = subprocess.Popen(
            [sys.executable, "-B", s26_wrapper, s25_binary],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except (OSError, ValueError):
        return None, None, ("spawn", "SPAWN_FAILED")
    try:
        raw, _ = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        kill_group(proc)
        reap_child(proc)
        return None, None, ("timeout", "CHILD_TIMEOUT")
    except (OSError, ValueError):
        kill_group(proc)
        reap_child(proc)
        return None, None, ("read", "CHILD_READ_FAILED")
    if isinstance(raw, bytes):
        output = raw.decode("utf-8", "replace")
    else:
        output = raw or ""
    return output, proc.returncode, None


def validate_child(returncode, output):
    """Validate the complete S26 output; return (lines, walls, ceilings) or error."""
    lines = (output or "").splitlines()
    if any("NVIDIA A2" in line for line in lines):
        return None, ("validate", "DEVICE_MISMATCH", None)
    if any("MISMATCH" in line for line in lines):
        return None, ("validate", "MISMATCH_DETECTED", None)
    if any(
        line.startswith("S25 RESULT: FAIL") or line.startswith("S26 RESULT: FAIL")
        for line in lines
    ):
        return None, ("validate", "CHILD_REPORTED_FAIL", None)
    if returncode < 0:
        return None, ("validate", "CHILD_SIGNALED", None)
    if returncode != 0:
        return None, ("validate", "CHILD_EXIT", None)
    if len(lines) != EXPECTED_LINE_COUNT:
        return None, ("validate", "LINE_COUNT_MISMATCH", None)
    for index, expected in enumerate(EXPECTED_NEGATIVE_LINES):
        if lines[index] != expected:
            return None, ("validate", "NEGATIVE_MISMATCH", None)

    base = EXPECTED_NEGATIVE_COUNT
    if lines[base] != EXPECTED_CASES_LINE:
        return None, ("validate", "CASES_MISMATCH", None)
    try:
        walls, ceilings = parse_wall_line(lines[base + 1])
    except WallError as exc:
        return None, ("validate", exc.code, exc.phase)
    if lines[base + 2] != EXPECTED_MEASURED_CHECKS:
        return None, ("validate", "MEASURED_CHECKS_MISMATCH", None)
    if lines[base + 3] != EXPECTED_MEASURED_SAMPLES:
        return None, ("validate", "MEASURED_SAMPLES_MISMATCH", None)
    s25_pass = S25_PASS_RE.fullmatch(lines[base + 4])
    if s25_pass is None:
        return None, ("validate", "RESULT_MISMATCH", None)
    s25_device = s25_pass.group(1)
    s26_device = S26_DEVICE_RE.fullmatch(lines[base + 5])
    if s26_device is None:
        return None, ("validate", "DEVICE_MISMATCH", None)
    if LLVMPIPE_DEVICE_RE.fullmatch(s25_device) is None:
        return None, ("validate", "DEVICE_MISMATCH", None)
    if LLVMPIPE_DEVICE_RE.fullmatch(s26_device.group(1)) is None:
        return None, ("validate", "DEVICE_MISMATCH", None)
    if s26_device.group(1) != s25_device:
        return None, ("validate", "DEVICE_MISMATCH", None)
    if lines[base + 6] != EXPECTED_S26_ENV_LINE:
        return None, ("validate", "ENV_LINE_MISMATCH", None)
    if lines[base + 7] != EXPECTED_S26_RESULT:
        return None, ("validate", "RESULT_MISMATCH", None)
    for name, ceiling in TIGHT_CEILINGS:
        if walls[name] > ceiling:
            return None, ("validate", "CEILING_EXCEEDED", name)
    return (lines, walls, ceilings), None


def main():
    if len(sys.argv) != 3:
        return fail("usage", "USAGE")
    s26_wrapper, s25_binary = sys.argv[1], sys.argv[2]
    if not os.path.isfile(s26_wrapper):
        return fail("preflight", "S26_WRAPPER_MISSING")
    if not os.path.isfile(s25_binary) or not os.access(s25_binary, os.X_OK):
        return fail("preflight", "S25_BINARY_MISSING")

    try:
        require_explicit_icd(s26_wrapper)
    except LaneError as exc:
        return fail("preflight", exc.code, env_name=exc.env_name)

    output, returncode, error = run_s26(s26_wrapper, s25_binary)
    if error is not None:
        stage, code = error
        return fail(stage, code)
    validated, reason = validate_child(returncode, output)
    if reason is not None:
        stage, code, phase = reason
        return fail(stage, code, phase=phase)

    lines, walls, ceilings = validated
    for line in lines:
        print(line)
    print("S27 cases=3 samples=33177600 wall_checks=6 checks=9")
    print(
        "S27 wall_ms color=%.1f wavelet_h=%.1f wavelet_v=%.1f "
        "s25_ceilings=%s tight_ceilings=165.0/125.0/130.0"
        % (
            walls["color"], walls["wavelet_h"], walls["wavelet_v"],
            "ceilings=" + ceilings,
        )
    )
    print(
        "S27 RESULT: PASS (S25 4K copy-out via S26 llvmpipe gate; "
        "33177600 samples; 260/150/170 pins + 165/125/130 llvmpipe ceilings; "
        "not an NVIDIA A2 qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
