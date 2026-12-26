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
#     wall_ms line must carry ceilings=260.0/150.0/170.0, and every wall
#     must be <= 165/125/130;
#   * the S25 measured_checks line must be the exact complete 8/8 pin and the
#     S25 measured_samples line must be the exact #660 sample totals with
#     poison=0x5A5A, so an unchecked or no-op repetition cannot pass;
#   * the S25 RESULT line must be PASS and name a device that starts with
#     "llvmpipe"; the S26 device line must start with llvmpipe too, the S26
#     env line must be the exact clean-env line and the S26 result must be
#     the exact S26 PASS line;
#   * no "MISMATCH", no "S25 RESULT: FAIL", no "NVIDIA A2" device.
# Any error prints "S27 RESULT: FAIL (...)" and exits 1; there is no skip,
# so a missing device, a missing binary or an Exit 77 is red, never green.

import importlib.util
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
TIGHT_CEILINGS = (("color", 165.0), ("wavelet_h", 125.0), ("wavelet_v", 130.0))
EXPECTED_S26_RESULT = (
    "S26 RESULT: PASS (S25 4K copy-out on llvmpipe; 33177600 samples, "
    "3 wall ceilings; not a six-profile or throughput-table qualification)"
)
EXPECTED_PREFIXES = (
    ("S25 NEGATIVE: ",) * EXPECTED_NEGATIVE_COUNT
    + ("S25 ",) * EXPECTED_SUMMARY_LINES
    + ("S26 ",) * EXPECTED_S26_LINES
)
EXPECTED_S26_ENV_LINE = "S26 env=clean cleared=4 pinned=2"
EXPECTED_MEASURED_CHECKS = "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8"
EXPECTED_MEASURED_SAMPLES = (
    "S25 measured_samples color=132710400 wavelet_h=66355200 "
    "wavelet_v=66355200 poison=0x5A5A"
)
WALL_RE = re.compile(
    r"^S25 wall_ms color=([0-9.]+) wavelet_h=([0-9.]+) wavelet_v=([0-9.]+) "
    r"ceilings=([0-9./]+)$"
)
S25_PASS_RE = re.compile(
    r"^S25 RESULT: PASS \(3 parity cases, 33177600 samples, "
    r"3 host-cached 4K wall ceilings, 12 negative controls; "
    r"host-specific (llvmpipe.*)\)$"
)
S26_DEVICE_RE = re.compile(
    r'^S26 device="([^"]+)" cases=3 samples=33177600 wall_checks=3$'
)


def fail(reason):
    print("S27 RESULT: FAIL (%s)" % reason)
    return 1


def _load_s26_wrapper(path):
    spec = importlib.util.spec_from_file_location("hypercine_s26_llvmpipe_wrapper", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the S26 wrapper %r" % path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


def require_explicit_icd(s26_wrapper):
    """Validate the same explicit opt-in the S26 wrapper requires."""
    module = _load_s26_wrapper(s26_wrapper)
    return module.resolve_icd(dict(os.environ))


def run_s26(s26_wrapper, s25_binary):
    proc = subprocess.Popen(
        [sys.executable, "-B", s26_wrapper, s25_binary],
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
    if len(sys.argv) != 3:
        return fail(
            "usage: %s <s26-wrapper.py> <test_vulkan_host_cached_memory_4k>"
            % os.path.basename(sys.argv[0])
        )
    s26_wrapper, s25_binary = sys.argv[1], sys.argv[2]
    if not os.path.isfile(s26_wrapper):
        return fail("S26 wrapper missing")
    if not os.path.isfile(s25_binary) or not os.access(s25_binary, os.X_OK):
        return fail("S25 binary missing")

    try:
        require_explicit_icd(s26_wrapper)
    except Exception as exc:
        return fail(str(exc))

    try:
        output, returncode = run_s26(s26_wrapper, s25_binary)
    except OSError as exc:
        return fail("cannot start S26 wrapper: %s" % exc)
    if returncode is None:
        return fail("S26 wrapper exceeded %d s" % TIMEOUT_S)

    lines = output.splitlines()

    def fail_with_output(reason):
        for line in lines:
            print(line)
        return fail(reason)

    if returncode != 0:
        return fail_with_output("S26 wrapper exit %d" % returncode)
    if any("MISMATCH" in line for line in lines):
        return fail_with_output("S25 reported MISMATCH")
    if any(line.startswith("S25 RESULT: FAIL") for line in lines):
        return fail_with_output("S25 reported FAIL")
    if any("NVIDIA A2" in line for line in lines):
        return fail_with_output("device is not llvmpipe: NVIDIA A2 present")
    if len(lines) != EXPECTED_LINE_COUNT:
        return fail_with_output(
            "expected twenty S26 wrapper lines, got %d" % len(lines)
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
                "%s wall %.1f ms over llvmpipe ceiling %.1f ms"
                % (name, walls[name], ceiling)
            )

    if lines[base + 2] != EXPECTED_MEASURED_CHECKS:
        return fail_with_output("unexpected S25 measured_checks line")
    if lines[base + 3] != EXPECTED_MEASURED_SAMPLES:
        return fail_with_output("unexpected S25 measured_samples line")

    s25_pass = S25_PASS_RE.match(lines[base + 4])
    if s25_pass is None:
        return fail_with_output("unexpected S25 RESULT line")
    s25_device = s25_pass.group(1)

    s26_device = S26_DEVICE_RE.match(lines[base + 5])
    if s26_device is None:
        return fail_with_output("unexpected S26 device line")
    if not s26_device.group(1).startswith(EXPECTED_DEVICE_PREFIX):
        return fail_with_output("S26 device is not llvmpipe")
    if not s25_device.startswith(EXPECTED_DEVICE_PREFIX):
        return fail_with_output("S25 device is not llvmpipe")

    if lines[base + 6] != EXPECTED_S26_ENV_LINE:
        return fail_with_output("unexpected S26 env line")

    if lines[base + 7] != EXPECTED_S26_RESULT:
        return fail_with_output("unexpected S26 RESULT line")

    print("S27 cases=3 samples=33177600 wall_checks=6 checks=9")
    print(
        "S27 wall_ms color=%.1f wavelet_h=%.1f wavelet_v=%.1f "
        "s25_ceilings=%s tight_ceilings=165.0/125.0/130.0"
        % (walls["color"], walls["wavelet_h"], walls["wavelet_v"], ceilings)
    )
    print(
        "S27 RESULT: PASS (S25 4K copy-out via S26 llvmpipe gate; "
        "33177600 samples; 260/150/170 pins + 165/125/130 llvmpipe ceilings; "
        "not an NVIDIA A2 qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
