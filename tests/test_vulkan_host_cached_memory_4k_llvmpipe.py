#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S26: run the S25 4K host-cached copy-out binary on llvmpipe and turn it
# into a registered, non-skipping software CTest. test-only; no Vulkan
# headers, no new geometry. The S25 binary (284 lines) is not modified:
#   * exactly one fresh child process, timeout 540 s, Exit 0 (not 77, not 1);
#   * exact line "S25 cases=3 samples=33177600 wall_checks=3 checks=6";
#   * "S25 wall_ms ... ceilings=260.0/150.0/170.0" and every wall <= ceiling;
#   * "S25 RESULT: PASS" naming a device that starts with "llvmpipe";
#   * no "MISMATCH" line and no "S25 RESULT: FAIL" line.
# Any error prints "S26 RESULT: FAIL (...)" and exits 1; there is no skip,
# so a missing device, a missing binary or an Exit 77 is red, never green.

import os
import re
import subprocess
import sys

LVP_ICD = "/usr/share/vulkan/icd.d/lvp_icd.json"
TIMEOUT_S = 540
EXPECTED_DEVICE_PREFIX = "llvmpipe"
EXPECTED_CASES_LINE = "S25 cases=3 samples=33177600 wall_checks=3 checks=6"
EXPECTED_CEILINGS = "ceilings=260.0/150.0/170.0"
CEILING_COLOR = 260.0
CEILING_H = 150.0
CEILING_V = 170.0
WALL_RE = re.compile(
    r"^S25 wall_ms color=([0-9.]+) wavelet_h=([0-9.]+) wavelet_v=([0-9.]+) "
    r"ceilings=([0-9./]+)$"
)
REMOVED_ENV = (
    "VK_ADD_DRIVER_FILES",
    "VK_ADD_ICD_FILENAMES",
    "VK_LOADER_DRIVERS_SELECT",
    "VK_LOADER_DRIVERS_DISABLE",
)


def fail(reason):
    print("S26 RESULT: FAIL (%s)" % reason)
    return 1


def main():
    if len(sys.argv) != 2:
        return fail("usage: %s <test_vulkan_host_cached_memory_4k>" % sys.argv[0])
    binary = sys.argv[1]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return fail("S25 binary missing")

    env = {k: v for k, v in os.environ.items() if k not in REMOVED_ENV}
    env["VK_DRIVER_FILES"] = LVP_ICD
    env["VK_ICD_FILENAMES"] = LVP_ICD

    try:
        child = subprocess.run(
            [binary],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return fail("S25 child exceeded %d s" % TIMEOUT_S)
    except OSError as exc:
        return fail("cannot start S25 binary: %s" % exc)

    output = child.stdout or ""
    lines = output.splitlines()
    for line in lines:
        print(line)

    if any("MISMATCH" in line for line in lines):
        return fail("S25 reported MISMATCH")
    if any(line.startswith("S25 RESULT: FAIL") for line in lines):
        return fail("S25 reported FAIL")
    if child.returncode != 0:
        return fail("S25 exit %d" % child.returncode)
    if EXPECTED_CASES_LINE not in lines:
        return fail("missing exact S25 cases line")

    walls = [WALL_RE.match(line) for line in lines]
    walls = [m for m in walls if m is not None]
    if len(walls) != 1:
        return fail("expected one S25 wall_ms line")
    color_raw, h_raw, v_raw, ceilings = walls[0].groups()
    if "ceilings=" + ceilings != EXPECTED_CEILINGS:
        return fail("unexpected S25 ceilings %r" % ceilings)
    for name, raw, ceiling in (
        ("color", color_raw, CEILING_COLOR),
        ("wavelet_h", h_raw, CEILING_H),
        ("wavelet_v", v_raw, CEILING_V),
    ):
        value = float(raw)
        if value > ceiling:
            return fail("%s wall %.1f ms over ceiling %.1f ms" % (name, value, ceiling))

    pass_lines = [line for line in lines if line.startswith("S25 RESULT: PASS")]
    if len(pass_lines) != 1:
        return fail("expected one S25 RESULT: PASS line")
    marker = "host-specific "
    at = pass_lines[0].find(marker)
    if at < 0:
        return fail("S25 PASS line has no device name")
    device = pass_lines[0][at + len(marker):]
    if device.endswith(")"):
        device = device[:-1]
    if not device.startswith(EXPECTED_DEVICE_PREFIX):
        return fail("device is not llvmpipe: %r" % device)

    print('S26 device="%s" cases=3 samples=33177600 wall_checks=3' % device)
    print(
        "S26 RESULT: PASS (S25 4K copy-out on llvmpipe; 33177600 samples, "
        "3 wall ceilings; not a six-profile or throughput-table qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
