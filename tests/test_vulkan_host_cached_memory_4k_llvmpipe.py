#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S26: opt-in qualification of the S25 4K host-cached copy-out on llvmpipe.
# test-only; no Vulkan headers, no new geometry. The S25 binary is invoked in
# its explicit --require-llvmpipe timed qualification mode, which pins the
# software llvmpipe identity and the 260/150/170 ms ceilings (--measure-wall
# remains the identity-agnostic timing mode for wrappers that do not pin the
# device); the default S25 parity-only CTest entry stays device-independent:
#   * explicit opt-in: HYPERCINE_LLVMPIPE_ICD must name the llvmpipe ICD
#     manifest; there is no hard-coded default and no silent skip;
#   * inherited VK_* driver/ICD overrides are removed and both ICD path
#     variables are pinned to that one explicit manifest;
#   * exactly one fresh child process, timeout 540 s, Exit 0 (not 77, not 1);
#   * the shared strict parser checks the complete S25 rows, exact counts,
#     finite positive timings, ceilings, one row per phase, matching device
#     identity and llvmpipe, and rejects MISMATCH or S25 RESULT: FAIL.
# Any error prints one fixed, wrapper-owned diagnostic
# "S26 RESULT: FAIL (lane=s26-llvmpipe stage=... code=...)"; no path,
# exception text or child output is forwarded. Child output is used only for
# validation, and only the validated allowlisted S25 rows plus the three S26
# rows are printed after the whole output validates. There is no skip, so a
# missing explicit lane, missing device, missing binary or an Exit 77 is red,
# never green.

import importlib.util
import json
import os
import signal
import subprocess
import sys

ICD_ENV = "HYPERCINE_LLVMPIPE_ICD"
TIMEOUT_S = 540
VK_CLEARED = (
    "VK_ADD_DRIVER_FILES",
    "VK_ADD_ICD_FILENAMES",
    "VK_LOADER_DRIVERS_SELECT",
    "VK_LOADER_DRIVERS_DISABLE",
)
VK_PINNED = ("VK_DRIVER_FILES", "VK_ICD_FILENAMES")
VK_ALL = VK_CLEARED + VK_PINNED
ENV_LINE = "S26 env=clean cleared=4 pinned=2"
S26_RESULT_PASS = (
    "S26 RESULT: PASS (S25 4K copy-out on llvmpipe; 33177600 samples, "
    "3 wall ceilings; not a six-profile or throughput-table qualification)"
)


def _load_output_module():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "s26_s25_output.py")
    spec = importlib.util.spec_from_file_location("hypercine_s26_s25_output", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the shared S25 output parser")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


_output = _load_output_module()
OutputError = _output.OutputError
parse_s25_output = _output.parse_s25_output
s26_device_line = _output.s26_device_line
verify_s26_device_line = _output.verify_s26_device_line


class LaneError(Exception):
    """The explicit llvmpipe qualification lane is missing or invalid."""

    def __init__(self, code, env_name=None):
        super().__init__(code)
        self.code = code
        self.env_name = env_name


def format_failure(stage, code, env_name=None):
    """Return a fixed diagnostic built only from enumerated tokens."""
    fields = ["lane=s26-llvmpipe", "stage=%s" % stage, "code=%s" % code]
    if env_name is not None:
        fields.append("env=%s" % env_name)
    return "S26 RESULT: FAIL (%s)" % " ".join(fields)


def fail(stage, code, env_name=None):
    print(format_failure(stage, code, env_name=env_name))
    return 1


def resolve_icd(environ, env_name=ICD_ENV):
    """Return the explicit lvp ICD manifest path; fail closed when absent."""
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
    env = {key: value for key, value in base_environ.items() if key not in VK_ALL}
    for name in VK_PINNED:
        env[name] = icd
    return env


def verify_child_env(env, icd):
    """Assert that the child env has exactly the pinned VK driver variables."""
    leftovers = [name for name in VK_CLEARED if name in env]
    if leftovers:
        raise LaneError("ENV_UNCLEAN")
    for name in VK_PINNED:
        if env.get(name) != icd:
            raise LaneError("ENV_PIN_MISMATCH")
    extra = sorted(
        name for name in env if name in VK_ALL and name not in VK_PINNED
    )
    if extra:
        raise LaneError("ENV_UNCLEAN")
    return ENV_LINE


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
            [binary, "--require-llvmpipe"],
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
    """Validate the complete S25 output and return allowlisted wrapper lines."""
    lines = (output or "").splitlines()
    if any("MISMATCH" in line for line in lines):
        return None, ("validate", "MISMATCH_DETECTED")
    if any(line.startswith("S25 RESULT: FAIL") for line in lines):
        return None, ("validate", "CHILD_REPORTED_FAIL")
    if returncode < 0:
        return None, ("validate", "CHILD_SIGNALED")
    if returncode != 0:
        return None, ("validate", "CHILD_EXIT")
    try:
        parsed = parse_s25_output(output or "")
    except OutputError:
        return None, ("validate", "CHILD_OUTPUT_INVALID")
    if tuple(parsed.negative_lines) != tuple(_output.EXPECTED_NEGATIVE_LINES):
        return None, ("validate", "CHILD_OUTPUT_INVALID")
    device_row = s26_device_line(parsed)
    try:
        verify_s26_device_line(device_row, parsed)
    except OutputError:
        return None, ("validate", "DEVICE_MISMATCH")
    allowlisted = [
        *parsed.negative_lines,
        parsed.cases_line,
        parsed.wall_lines[0],
        parsed.measured_checks_line,
        parsed.measured_samples_line,
        parsed.result_line,
        device_row,
        ENV_LINE,
        S26_RESULT_PASS,
    ]
    return allowlisted, None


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
    allowlisted, reason = validate_child(returncode, output)
    if reason is not None:
        stage, code = reason
        return fail(stage, code)
    for line in allowlisted:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
