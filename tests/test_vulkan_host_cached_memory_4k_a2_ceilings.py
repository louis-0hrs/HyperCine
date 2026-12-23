#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S28: run the S25 4K host-cached copy-out binary once on NVIDIA A2 and
# additionally enforce A2-calibrated 4K wall ceilings. test-only; no Vulkan
# headers, no new geometry, no C++ harness, no new target. S25's binary stays
# the measurement; S28 is the tighter follow-up check on the same three wall
# measurements:
#   * exactly one fresh S25 child process, timeout 600 s, Exit 0 (not 77);
#   * S28 selects nvidia_icd.json and clears the loader add/disable and
#     device-selection variables; the standard library only;
#   * child output must be exactly seventeen lines in this order: the twelve
#     "S25 NEGATIVE: " rows from #660, then five "S25 " summary lines,
#     nothing extra and nothing missing;
#   * the twelve negative rows must be the exact held/rejected rows, in
#     order; the S25 cases line must be the exact pin (checks=18), the S25
#     wall_ms line must carry ceilings=260.0/150.0/170.0, and every wall
#     must be <= 200/115/125;
#   * the S25 measured_checks line must be the exact complete 8/8 pin and the
#     S25 measured_samples line must be the exact #660 sample totals with
#     poison=0x5A5A, so an unchecked or no-op repetition cannot pass;
#   * the S25 RESULT line must be the exact 3-parity-case PASS line with
#     12 negative controls and name the device exactly "NVIDIA A2"; no
#     "llvmpipe" device is accepted;
#   * no "MISMATCH", no "S25 RESULT: FAIL", no other device name.
# Any error prints "S28 RESULT: FAIL (...)" and exits 1; there is no skip,
# so a missing device, a missing binary or an Exit 77 is red, never green.

import os
import re
import signal
import subprocess
import sys

NVIDIA_ICD = "/usr/share/vulkan/icd.d/nvidia_icd.json"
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
EXPECTED_LINE_COUNT = EXPECTED_NEGATIVE_COUNT + EXPECTED_SUMMARY_LINES
EXPECTED_S25_CEILINGS = "ceilings=260.0/150.0/170.0"
EXPECTED_MEASURED_CHECKS = "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8"
EXPECTED_MEASURED_SAMPLES = (
    "S25 measured_samples color=132710400 wavelet_h=66355200 "
    "wavelet_v=66355200 poison=0x5A5A"
)
TIGHT_CEILINGS = (("color", 200.0), ("wavelet_h", 115.0), ("wavelet_v", 125.0))
EXPECTED_PREFIXES = (
    ("S25 NEGATIVE: ",) * EXPECTED_NEGATIVE_COUNT
    + ("S25 ",) * EXPECTED_SUMMARY_LINES
)
REMOVED_ENV = (
    "VK_ADD_DRIVER_FILES",
    "VK_ADD_ICD_FILENAMES",
    "VK_LOADER_DRIVERS_SELECT",
    "VK_LOADER_DRIVERS_DISABLE",
    "MESA_VK_DEVICE_SELECT",
    "DRI_PRIME",
)
WALL_RE = re.compile(
    r"^S25 wall_ms color=([0-9.]+) wavelet_h=([0-9.]+) wavelet_v=([0-9.]+) "
    r"ceilings=([0-9./]+)$"
)
S25_PASS_RE = re.compile(
    r"^S25 RESULT: PASS \(3 parity cases, 33177600 samples, "
    r"3 host-cached 4K wall ceilings, 12 negative controls; "
    r"host-specific ([^()]+)\)$"
)


def fail(reason):
    print("S28 RESULT: FAIL (%s)" % reason)
    return 1


def run_s25(binary):
    env = {k: v for k, v in os.environ.items() if k not in REMOVED_ENV}
    env["VK_DRIVER_FILES"] = NVIDIA_ICD
    env["VK_ICD_FILENAMES"] = NVIDIA_ICD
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
        proc.communicate()
        return None, None
    return output or "", proc.returncode


def main():
    if len(sys.argv) != 2:
        return fail(
            "usage: %s <test_vulkan_host_cached_memory_4k>"
            % os.path.basename(sys.argv[0])
        )
    binary = sys.argv[1]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return fail("S25 binary missing")
    if not os.path.isfile(NVIDIA_ICD):
        return fail("NVIDIA ICD missing")

    try:
        output, returncode = run_s25(binary)
    except OSError as exc:
        return fail("cannot start S25 binary: %s" % exc)
    if returncode is None:
        return fail("S25 child exceeded %d s" % TIMEOUT_S)

    lines = output.splitlines()

    def fail_with_output(reason):
        for line in lines:
            print(line)
        return fail(reason)

    if returncode != 0:
        return fail_with_output("S25 exit %d" % returncode)
    if any("MISMATCH" in line for line in lines):
        return fail_with_output("S25 reported MISMATCH")
    if any(line.startswith("S25 RESULT: FAIL") for line in lines):
        return fail_with_output("S25 reported FAIL")
    if any("llvmpipe" in line for line in lines):
        return fail_with_output("device is not NVIDIA A2: llvmpipe present")
    if len(lines) != EXPECTED_LINE_COUNT:
        return fail_with_output(
            "expected seventeen S25 lines, got %d" % len(lines)
        )
    for line, prefix in zip(lines, EXPECTED_PREFIXES):
        if not line.startswith(prefix):
            return fail_with_output("unexpected line order")
    for index, expected in enumerate(EXPECTED_NEGATIVE_LINES):
        if lines[index] != expected:
            return fail_with_output("unexpected S25 NEGATIVE line")

    base = EXPECTED_NEGATIVE_COUNT
    if lines[base] != EXPECTED_CASES_LINE:
        return fail_with_output("unexpected S25 cases line")

    wall = WALL_RE.match(lines[base + 1])
    if wall is None:
        return fail_with_output("unexpected S25 wall_ms line")
    color_raw, h_raw, v_raw, ceilings = wall.groups()
    if "ceilings=" + ceilings != EXPECTED_S25_CEILINGS:
        return fail_with_output("unexpected S25 ceilings %r" % ceilings)
    walls = {"color": float(color_raw), "wavelet_h": float(h_raw),
             "wavelet_v": float(v_raw)}
    for name, ceiling in TIGHT_CEILINGS:
        if walls[name] > ceiling:
            return fail_with_output(
                "%s wall %.1f ms over A2 ceiling %.1f ms"
                % (name, walls[name], ceiling)
            )

    if lines[base + 2] != EXPECTED_MEASURED_CHECKS:
        return fail_with_output("unexpected S25 measured_checks line")
    if lines[base + 3] != EXPECTED_MEASURED_SAMPLES:
        return fail_with_output("unexpected S25 measured_samples line")

    s25_pass = S25_PASS_RE.match(lines[base + 4])
    if s25_pass is None:
        return fail_with_output("unexpected S25 RESULT line")
    device = s25_pass.group(1)
    if device != EXPECTED_DEVICE:
        return fail_with_output(
            "device is %r, expected %r" % (device, EXPECTED_DEVICE)
        )

    print("S28 cases=3 samples=33177600 wall_checks=6 checks=9")
    print(
        "S28 wall_ms color=%.1f wavelet_h=%.1f wavelet_v=%.1f "
        "s25_ceilings=%s tight_ceilings=200.0/115.0/125.0"
        % (walls["color"], walls["wavelet_h"], walls["wavelet_v"], ceilings)
    )
    print(
        "S28 RESULT: PASS (S25 4K copy-out on NVIDIA A2; "
        "33177600 samples; 260/150/170 pins + 200/115/125 A2 ceilings; "
        "not an llvmpipe qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
