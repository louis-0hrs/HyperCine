#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S28: run the S25 4K host-cached copy-out binary once on NVIDIA A2 with the
# explicit --require-a2 hardware-identity proof and --measure-wall timing mode
# and additionally enforce A2-calibrated 4K wall ceilings. test-only; no
# Vulkan headers, no new geometry, no C++ harness, no new target. S25's binary
# stays the measurement; S28 is the tighter follow-up check on the same three
# wall measurements:
#   * explicit opt-in: HYPERCINE_A2_ICD must name the NVIDIA A2 ICD manifest;
#     there is no hard-coded default ICD path and no silent skip;
#   * exactly one fresh S25 child process, timeout 600 s, Exit 0 (not 77),
#     started as `<binary> --require-a2 --measure-wall`; --require-a2 makes the
#     binary itself check the exact hardware identity (name NVIDIA A2, vendor
#     0x10de, device 0x25b6, not software) for discovery and the opened
#     session, so --measure-wall alone cannot pass as an A2 timing receipt;
#   * the explicit manifest is verified as a readable Vulkan ICD JSON manifest
#     and both ICD path variables are pinned to it; inherited loader add/disable
#     and device-selection variables are cleared; the standard library only;
#   * child output must be exactly twenty-one lines in this order: the A2
#     synthetic self-test row, the twelve "S25 NEGATIVE: " rows from #660,
#     the S25 SESSION identity row, the A2 IDENTITY PASS row, the five
#     "S25 " summary lines, the A2 qualification PASS row, and the S25 RESULT
#     row, nothing extra and nothing missing. The merged child stream is
#     deterministic under default, line-buffered and unbuffered stdout: the
#     S25 binary writes the self-test success row and the twelve NEGATIVE rows
#     to stderr before the deferred SESSION/IDENTITY and summary rows on
#     stdout, so the order does not depend on pipe buffering or a discovery
#     flush;
#   * the S25 SESSION row must name NVIDIA A2, vendor 0x10de, device 0x25b6,
#     device_type discrete-gpu and software=false; the IDENTITY PASS row must
#     be exact; no "llvmpipe" device is accepted;
#   * the twelve negative rows must be the exact held/rejected rows, in
#     order; the S25 cases line must be the exact pin (checks=18), the S25
#     wall_ms line must carry ceilings=260.0/150.0/170.0, and every wall
#     must be a well-formed, finite, strictly positive measurement for
#     exactly one of color/wavelet_h/wavelet_v before any ceiling is applied;
#   * the S25 measured_checks line must be the exact complete 8/8 pin and the
#     S25 measured_samples line must be the exact #660 sample totals with
#     poison=0x5A5A, so an unchecked or no-op repetition cannot pass;
#   * the S25 RESULT line must be the exact 3-parity-case PASS line with
#     12 negative controls and name the device exactly "NVIDIA A2";
#   * no "MISMATCH", no "S25 RESULT: FAIL".
# Any error prints one fixed, wrapper-owned diagnostic
# "S28 RESULT: FAIL (lane=s28-a2-ceilings stage=... code=...)" and exits 1;
# no path, exception text or child output is forwarded. Child output is used
# only for validation, and the twenty allowlisted S25 lines are printed after
# the whole child output validates. There is no skip, so a missing device, a
# missing binary, malformed timing or an Exit 77 is red, never green.

import json
import math
import os
import re
import signal
import subprocess
import sys

ICD_ENV = "HYPERCINE_A2_ICD"
TIMEOUT_S = 600
EXPECTED_DEVICE = "NVIDIA A2"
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
EXPECTED_S25_LINES = EXPECTED_NEGATIVE_COUNT + EXPECTED_SUMMARY_LINES
EXPECTED_SELFTEST_LINE = (
    "S25 A2_SELFTEST: 13 synthetic identity/ceiling decisions passed"
)
EXPECTED_LINE_COUNT = 1 + EXPECTED_S25_LINES + 2 + 1
EXPECTED_S25_CEILINGS = "ceilings=260.0/150.0/170.0"
EXPECTED_IDENTITY_LINE = (
    "S25 A2_QUALIFICATION: IDENTITY PASS "
    "(exact NVIDIA A2, vendor=0x10de, device=0x25b6)"
)
EXPECTED_A2_PASS_LINE = (
    "S25 A2_QUALIFICATION: PASS (3/3 timed calls within ceilings "
    "260.0/150.0/170.0)"
)
EXPECTED_MEASURED_CHECKS = "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8"
EXPECTED_MEASURED_SAMPLES = (
    "S25 measured_samples color=132710400 wavelet_h=66355200 "
    "wavelet_v=66355200 poison=0x5A5A"
)
WALL_PHASES = ("color", "wavelet_h", "wavelet_v")
TIGHT_CEILINGS = (("color", 200.0), ("wavelet_h", 115.0), ("wavelet_v", 125.0))
REMOVED_ENV = (
    "VK_ADD_DRIVER_FILES",
    "VK_ADD_ICD_FILENAMES",
    "VK_LOADER_DRIVERS_SELECT",
    "VK_LOADER_DRIVERS_DISABLE",
    "MESA_VK_DEVICE_SELECT",
    "DRI_PRIME",
)
VK_PINNED = ("VK_DRIVER_FILES", "VK_ICD_FILENAMES")
NUMBER_RE = re.compile(
    r"\A[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z"
)
SESSION_RE = re.compile(
    r'\AS25 SESSION: device_name="NVIDIA A2" vendor_id=0x10de '
    r"device_id=0x25b6 device_type=discrete-gpu software=false "
    r"api_version=0x[0-9a-fA-F]+ driver_version=0x[0-9a-fA-F]+\Z"
)
S25_PASS_RE = re.compile(
    r"^S25 RESULT: PASS \(3 parity cases, 33177600 samples, "
    r"3 host-cached 4K wall ceilings, 12 negative controls; "
    r"host-specific ([^()]+)\)$"
)


class LaneError(Exception):
    """The explicit NVIDIA A2 qualification lane is missing or invalid."""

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
    fields = ["lane=s28-a2-ceilings", "stage=%s" % stage, "code=%s" % code]
    if phase is not None:
        fields.append("phase=%s" % phase)
    if env_name is not None:
        fields.append("env=%s" % env_name)
    return "S28 RESULT: FAIL (%s)" % " ".join(fields)


def fail(stage, code, phase=None, env_name=None):
    print(format_failure(stage, code, phase=phase, env_name=env_name))
    return 1


def resolve_icd(environ, env_name=ICD_ENV):
    """Return the explicit A2 ICD manifest path; fail closed when absent."""
    if env_name not in environ:
        raise LaneError("ICD_ENV_UNSET", env_name)
    icd = environ[env_name]
    if not icd:
        raise LaneError("ICD_ENV_EMPTY", env_name)
    if not os.path.isfile(icd):
        raise LaneError("ICD_MISSING", env_name)
    if not os.access(icd, os.R_OK):
        raise LaneError("ICD_UNREADABLE", env_name)
    try:
        with open(icd, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except OSError:
        raise LaneError("ICD_UNREADABLE", env_name) from None
    except ValueError:
        raise LaneError("ICD_INVALID_JSON", env_name) from None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("ICD"), dict):
        raise LaneError("ICD_NOT_MANIFEST", env_name)
    if not isinstance(manifest["ICD"].get("library_path"), str):
        raise LaneError("ICD_NO_LIBRARY", env_name)
    return icd


def build_child_env(base_environ, icd):
    """Remove inherited Vulkan driver selectors and pin the explicit ICD."""
    env = {k: v for k, v in base_environ.items() if k not in REMOVED_ENV}
    for name in VK_PINNED:
        env[name] = icd
    return env


def verify_child_env(env, icd):
    """Assert that the child env has only the pinned ICD path variables."""
    leftovers = [name for name in REMOVED_ENV if name in env]
    if leftovers:
        raise LaneError("ENV_UNCLEAN")
    for name in VK_PINNED:
        if env.get(name) != icd:
            raise LaneError("ENV_PIN_MISMATCH")
    return "S28 env=clean"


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


def run_s25(binary, env):
    """Run one fresh S25 child; failures are returned as fixed (stage, code)."""
    try:
        proc = subprocess.Popen(
            [binary, "--require-a2", "--measure-wall"],
            env=env,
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
    """Validate the complete S25 output; return (lines, walls, ceilings) or error."""
    lines = (output or "").splitlines()
    if any("MISMATCH" in line for line in lines):
        return None, ("validate", "MISMATCH_DETECTED", None)
    if any(line.startswith("S25 RESULT: FAIL") for line in lines):
        return None, ("validate", "CHILD_REPORTED_FAIL", None)
    if returncode < 0:
        return None, ("validate", "CHILD_SIGNALED", None)
    if returncode != 0:
        return None, ("validate", "CHILD_EXIT", None)
    if any("llvmpipe" in line for line in lines):
        return None, ("validate", "DEVICE_MISMATCH", None)
    if len(lines) != EXPECTED_LINE_COUNT:
        return None, ("validate", "LINE_COUNT_MISMATCH", None)
    if lines[0] != EXPECTED_SELFTEST_LINE:
        return None, ("validate", "SELFTEST_MISMATCH", None)
    for index, expected in enumerate(EXPECTED_NEGATIVE_LINES, start=1):
        if lines[index] != expected:
            return None, ("validate", "NEGATIVE_MISMATCH", None)

    base = 1 + EXPECTED_NEGATIVE_COUNT
    if SESSION_RE.fullmatch(lines[base]) is None:
        return None, ("validate", "SESSION_MISMATCH", None)
    if lines[base + 1] != EXPECTED_IDENTITY_LINE:
        return None, ("validate", "IDENTITY_MISMATCH", None)
    base += 2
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
    if lines[base + 4] != EXPECTED_A2_PASS_LINE:
        return None, ("validate", "A2_QUALIFICATION_MISMATCH", None)
    s25_pass = S25_PASS_RE.fullmatch(lines[base + 5])
    if s25_pass is None:
        return None, ("validate", "RESULT_MISMATCH", None)
    if s25_pass.group(1) != EXPECTED_DEVICE:
        return None, ("validate", "DEVICE_MISMATCH", None)
    for name, ceiling in TIGHT_CEILINGS:
        if walls[name] > ceiling:
            return None, ("validate", "CEILING_EXCEEDED", name)
    return (lines, walls, ceilings), None


def main():
    if len(sys.argv) != 2:
        return fail("usage", "USAGE")
    binary = sys.argv[1]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return fail("preflight", "BINARY_MISSING")

    try:
        icd = resolve_icd(os.environ)
        env = build_child_env(os.environ, icd)
        verify_child_env(env, icd)
    except LaneError as exc:
        return fail("preflight", exc.code, env_name=exc.env_name)

    output, returncode, error = run_s25(binary, env)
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
    print("S28 cases=3 samples=33177600 wall_checks=6 checks=9")
    print(
        "S28 wall_ms color=%.1f wavelet_h=%.1f wavelet_v=%.1f "
        "s25_ceilings=%s tight_ceilings=200.0/115.0/125.0"
        % (
            walls["color"], walls["wavelet_h"], walls["wavelet_v"],
            "ceilings=" + ceilings,
        )
    )
    print(
        "S28 RESULT: PASS (S25 4K copy-out on NVIDIA A2; "
        "33177600 samples; 260/150/170 pins + 200/115/125 A2 ceilings; "
        "not an llvmpipe qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
