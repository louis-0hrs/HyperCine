#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S29: run the new device-bound HOST_CACHED type proof on both configured ICDs
# and turn it into one registered, non-skipping CTest. test-only; no Vulkan
# headers, no 4K geometry, no wall-time claim. The C++ binary (small, no
# arguments) is not modified here; each run starts one fresh child process with
# its own process group and a 60 s timeout:
#   * explicit opt-in: HYPERCINE_A2_ICD and HYPERCINE_LLVMPIPE_ICD must name
#     the two ICD manifests; there is no hard-coded ICD path and no silent
#     skip, and a missing/empty/malformed manifest fails closed before launch;
#   * A2 ICD -> discovery line 'S29 device="NVIDIA A2" type_index=4 cached=1'
#     and the same session line with 'S29 session device=';
#   * lvp ICD -> discovery line 'S29 device="llvmpipe (LLVM 19.1.7, 256 bits)"
#     type_index=0 cached=1' and the same session line;
#   * Exit 0, no "S29 RESULT: FAIL" line, exactly one "S29 device=" line and
#     exactly one "S29 session device=" line, each exactly as expected.
# Any error prints one fixed, wrapper-owned diagnostic
# "S29 RESULT: FAIL (lane=s29-devices stage=... code=...)"; no path, exception
# text or child output is ever forwarded. Child output is used only for the
# equality checks, and the four pinned device/session lines are printed after
# both children validate. There is no skip, so a missing device, a missing
# binary or an Exit 77 is red, never green.

import json
import os
import signal
import subprocess
import sys

A2_ICD_ENV = "HYPERCINE_A2_ICD"
LVP_ICD_ENV = "HYPERCINE_LLVMPIPE_ICD"
TIMEOUT_S = 60
EXPECTED = (
    ("NVIDIA", A2_ICD_ENV, 'S29 device="NVIDIA A2" type_index=4 cached=1'),
    (
        "llvmpipe",
        LVP_ICD_ENV,
        'S29 device="llvmpipe (LLVM 19.1.7, 256 bits)" type_index=0 cached=1',
    ),
)
REMOVED_ENV = (
    "VK_ADD_DRIVER_FILES",
    "VK_ADD_ICD_FILENAMES",
    "VK_LOADER_DRIVERS_SELECT",
    "VK_LOADER_DRIVERS_DISABLE",
    "MESA_VK_DEVICE_SELECT",
    "DRI_PRIME",
)
VK_PINNED = ("VK_DRIVER_FILES", "VK_ICD_FILENAMES")


class LaneError(Exception):
    """The explicit S29 two-device lane is missing or invalid."""

    def __init__(self, code, env_name):
        super().__init__(code)
        self.code = code
        self.env_name = env_name


def format_failure(stage, code, device=None, env=None):
    """Return a fixed diagnostic built only from enumerated tokens."""
    fields = ["lane=s29-devices", "stage=%s" % stage, "code=%s" % code]
    if device is not None:
        fields.append("device=%s" % device)
    if env is not None:
        fields.append("env=%s" % env)
    return "S29 RESULT: FAIL (%s)" % " ".join(fields)


def fail(stage, code, device=None, env=None):
    print(format_failure(stage, code, device=device, env=env))
    return 1


def expected_session_line(device_line):
    return device_line.replace("S29 device=", "S29 session device=", 1)


def resolve_icd(environ, env_name):
    """Return the explicit ICD manifest path; fail closed when absent."""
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


def validate_child(name, returncode, output, expected):
    """Check one child's output; return (expected, None) or (None, (stage, code))."""
    lines = (output or "").splitlines()
    if any(line.startswith("S29 RESULT: FAIL") for line in lines):
        return None, ("validate", "CHILD_REPORTED_FAIL")
    if returncode != 0:
        code = "CHILD_SIGNALED" if returncode < 0 else "CHILD_EXIT"
        return None, ("validate", code)
    device_lines = [line for line in lines if line.startswith("S29 device=")]
    if not device_lines:
        return None, ("validate", "DEVICE_MISSING")
    if len(device_lines) > 1:
        return None, ("validate", "DEVICE_DUPLICATE")
    if device_lines[0] != expected:
        return None, ("validate", "DEVICE_MISMATCH")
    session_lines = [
        line for line in lines if line.startswith("S29 session device=")
    ]
    if not session_lines:
        return None, ("validate", "SESSION_MISSING")
    if len(session_lines) > 1:
        return None, ("validate", "SESSION_DUPLICATE")
    if session_lines[0] != expected_session_line(expected):
        return None, ("validate", "SESSION_MISMATCH")
    return expected, None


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


def run_child(binary, base_env, name, icd, expected):
    if not os.path.isfile(icd):
        return None, ("preflight", "ICD_MISSING")
    env = build_child_env(base_env, icd)
    try:
        proc = subprocess.Popen(
            [binary],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except (OSError, ValueError):
        return None, ("spawn", "SPAWN_FAILED")
    try:
        raw, _ = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        kill_group(proc)
        reap_child(proc)
        return None, ("timeout", "CHILD_TIMEOUT")
    except (OSError, ValueError):
        kill_group(proc)
        reap_child(proc)
        return None, ("read", "CHILD_READ_FAILED")
    if isinstance(raw, bytes):
        output = raw.decode("utf-8", "replace")
    else:
        output = raw or ""
    _, reason = validate_child(name, proc.returncode, output, expected)
    if reason is not None:
        return None, reason
    return [expected, expected_session_line(expected)], None


def main():
    if len(sys.argv) != 2:
        return fail("usage", "USAGE")
    binary = sys.argv[1]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return fail("preflight", "BINARY_MISSING")

    base_env = dict(os.environ)
    plan = []
    for name, env_name, expected in EXPECTED:
        try:
            icd = resolve_icd(base_env, env_name)
        except LaneError as exc:
            return fail("preflight", exc.code, env=exc.env_name)
        plan.append((name, icd, expected))
    validated = []
    for name, icd, expected in plan:
        lines, error = run_child(binary, base_env, name, icd, expected)
        if error is not None:
            stage, code = error
            return fail(stage, code, device=name)
        validated.extend(lines)

    for line in validated:
        print(line)
    print("S29 devices=2 a2_type=4 llvmpipe_type=0 cached=2")
    print(
        "S29 RESULT: PASS (device-bound HOST_CACHED type proof on A2 type 4 and "
        "llvmpipe type 0 for discovery and the opened session; 2 fresh child "
        "processes; not a 4K, wall-time or throughput qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
