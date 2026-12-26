#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S29: run the new device-bound HOST_CACHED type proof on both ICDs and turn it
# into one registered, non-skipping CTest. test-only; no Vulkan headers, no 4K
# geometry, no wall-time claim. The C++ binary (small, no arguments) is not
# modified here; each run starts one fresh child process with its own process
# group and a 60 s timeout:
#   * NVIDIA ICD -> exactly "S29 device=\"NVIDIA A2\" type_index=4 cached=1";
#   * lvp ICD    -> exactly "S29 device=\"llvmpipe (LLVM 19.1.7, 256 bits)\"
#                             " type_index=0 cached=1";
#   * Exit 0, no "S29 RESULT: FAIL" line, exactly one "S29 device=" line.
# Any error prints "S29 RESULT: FAIL (...)" and exits 1; there is no skip, so a
# missing device, a missing binary or an Exit 77 is red, never green.

import os
import signal
import subprocess
import sys

NVIDIA_ICD = "/usr/share/vulkan/icd.d/nvidia_icd.json"
LVP_ICD = "/usr/share/vulkan/icd.d/lvp_icd.json"
TIMEOUT_S = 60
EXPECTED = (
    ("NVIDIA", NVIDIA_ICD, 'S29 device="NVIDIA A2" type_index=4 cached=1'),
    (
        "llvmpipe",
        LVP_ICD,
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


def fail(reason):
    print("S29 RESULT: FAIL (%s)" % reason)
    return 1


def run_child(binary, base_env, name, icd, expected):
    if not os.path.isfile(icd):
        return None, fail("%s ICD missing: %s" % (name, icd))
    env = dict(base_env)
    env["VK_DRIVER_FILES"] = icd
    env["VK_ICD_FILENAMES"] = icd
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

    lines = (output or "").splitlines()
    for line in lines:
        print(line)
    if any(line.startswith("S29 RESULT: FAIL") for line in lines):
        return None, fail("%s child reported FAIL" % name)
    if proc.returncode != 0:
        return None, fail("%s child exit %d" % (name, proc.returncode))
    device_lines = [line for line in lines if line.startswith("S29 device=")]
    if len(device_lines) != 1:
        return None, fail("%s: expected one S29 device= line" % name)
    if device_lines[0] != expected:
        return None, fail(
            "%s: device line %r, expected %r" % (name, device_lines[0], expected)
        )
    return device_lines[0], 0


def main():
    if len(sys.argv) != 2:
        return fail("usage: %s <test_vulkan_host_memory_type>" % sys.argv[0])
    binary = sys.argv[1]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return fail("S29 binary missing")

    base_env = {k: v for k, v in os.environ.items() if k not in REMOVED_ENV}
    for name, icd, expected in EXPECTED:
        _, rc = run_child(binary, base_env, name, icd, expected)
        if rc:
            return rc

    print("S29 devices=2 a2_type=4 llvmpipe_type=0 cached=2")
    print(
        "S29 RESULT: PASS (device-bound HOST_CACHED type proof on A2 type 4 and "
        "llvmpipe type 0; 2 fresh child processes; not a 4K, wall-time or "
        "throughput qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
