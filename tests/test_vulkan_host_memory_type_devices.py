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
# Any error prints "S29 RESULT: FAIL (...)" and exits 1; there is no skip, so a
# missing device, a missing binary or an Exit 77 is red, never green.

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


def fail(reason):
    print("S29 RESULT: FAIL (%s)" % reason)
    return 1


def expected_session_line(device_line):
    return device_line.replace("S29 device=", "S29 session device=", 1)


def resolve_icd(environ, env_name):
    """Return the explicit ICD manifest path; fail closed when absent."""
    icd = environ.get(env_name, "")
    if not icd:
        raise LaneError(
            "%s is not set; set it to the Vulkan ICD manifest to opt in" % env_name
        )
    if not os.path.isfile(icd):
        raise LaneError("%s is not a file: %r" % (env_name, icd))
    if not os.access(icd, os.R_OK):
        raise LaneError("%s is not readable: %r" % (env_name, icd))
    try:
        with open(icd, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as exc:
        raise LaneError("%s is not a readable JSON manifest: %s" % (env_name, exc))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("ICD"), dict):
        raise LaneError("%s is not a Vulkan ICD manifest" % env_name)
    if not isinstance(manifest["ICD"].get("library_path"), str):
        raise LaneError("%s has no ICD library_path" % env_name)
    return icd


def build_child_env(base_environ, icd):
    """Remove inherited Vulkan driver selectors and pin the explicit ICD."""
    env = {k: v for k, v in base_environ.items() if k not in REMOVED_ENV}
    for name in VK_PINNED:
        env[name] = icd
    return env


def validate_child(name, returncode, output, expected):
    """Check one child's output; return (device_line, None) or (None, reason)."""
    lines = (output or "").splitlines()
    if any(line.startswith("S29 RESULT: FAIL") for line in lines):
        return None, "%s child reported FAIL" % name
    if returncode != 0:
        return None, "%s child exit %d" % (name, returncode)
    device_lines = [line for line in lines if line.startswith("S29 device=")]
    if len(device_lines) != 1:
        return None, "%s: expected one S29 device= line" % name
    if device_lines[0] != expected:
        return None, (
            "%s: device line %r, expected %r" % (name, device_lines[0], expected)
        )
    session_lines = [
        line for line in lines if line.startswith("S29 session device=")
    ]
    if len(session_lines) != 1:
        return None, "%s: expected one S29 session device= line" % name
    expected_session = expected_session_line(expected)
    if session_lines[0] != expected_session:
        return None, (
            "%s: session line %r, expected %r"
            % (name, session_lines[0], expected_session)
        )
    return device_lines[0], None


def run_child(binary, base_env, name, icd, expected):
    if not os.path.isfile(icd):
        return None, fail("%s ICD missing: %s" % (name, icd))
    env = build_child_env(base_env, icd)
    proc = subprocess.Popen(
        [binary],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        output, _ = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            output, _ = proc.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            output = ""
        for line in (output or "").splitlines():
            print(line)
        return None, fail("%s child exceeded %d s" % (name, TIMEOUT_S))
    except OSError as exc:
        return None, fail("cannot start S29 binary: %s" % exc)

    for line in (output or "").splitlines():
        print(line)
    device_line, reason = validate_child(name, proc.returncode, output, expected)
    if reason is not None:
        return None, fail(reason)
    return device_line, 0


def main():
    if len(sys.argv) != 2:
        return fail("usage: %s <test_vulkan_host_memory_type>" % sys.argv[0])
    binary = sys.argv[1]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return fail("S29 binary missing")

    base_env = dict(os.environ)
    plan = []
    for name, env_name, expected in EXPECTED:
        try:
            icd = resolve_icd(base_env, env_name)
        except LaneError as exc:
            return fail(str(exc))
        plan.append((name, icd, expected))
    for name, icd, expected in plan:
        _, rc = run_child(binary, base_env, name, icd, expected)
        if rc:
            return rc

    print("S29 devices=2 a2_type=4 llvmpipe_type=0 cached=2")
    print(
        "S29 RESULT: PASS (device-bound HOST_CACHED type proof on A2 type 4 and "
        "llvmpipe type 0 for discovery and the opened session; 2 fresh child "
        "processes; not a 4K, wall-time or throughput qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
