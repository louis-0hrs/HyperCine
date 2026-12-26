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
# Any error prints "S26 RESULT: FAIL (...)" and exits 1; a missing explicit
# lane, missing device, missing binary or an Exit 77 is red, never green.

import importlib.util
import json
import os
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


def fail(reason):
    print("S26 RESULT: FAIL (%s)" % reason)
    return 1


def resolve_icd(environ):
    """Return the explicit lvp ICD manifest path; fail closed when absent."""
    icd = environ.get(ICD_ENV, "")
    if not icd:
        raise LaneError(
            "%s is not set; set it to the llvmpipe ICD manifest to opt in"
            % ICD_ENV
        )
    if not os.path.isfile(icd):
        raise LaneError("%s is not a file: %r" % (ICD_ENV, icd))
    if not os.access(icd, os.R_OK):
        raise LaneError("%s is not readable: %r" % (ICD_ENV, icd))
    try:
        with open(icd, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as exc:
        raise LaneError("%s is not a readable JSON manifest: %s" % (ICD_ENV, exc))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("ICD"), dict):
        raise LaneError("%s is not a Vulkan ICD manifest" % ICD_ENV)
    if not isinstance(manifest["ICD"].get("library_path"), str):
        raise LaneError("%s has no ICD library_path" % ICD_ENV)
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
        raise LaneError("inherited Vulkan selectors remain: %s" % ", ".join(leftovers))
    for name in VK_PINNED:
        if env.get(name) != icd:
            raise LaneError("%s is not pinned to %s" % (name, ICD_ENV))
    extra = sorted(
        name for name in env if name in VK_ALL and name not in VK_PINNED
    )
    if extra:
        raise LaneError("unexpected Vulkan selectors remain: %s" % ", ".join(extra))
    return ENV_LINE


def main():
    if len(sys.argv) != 2:
        return fail("usage: %s <test_vulkan_host_cached_memory_4k>" % sys.argv[0])
    binary = sys.argv[1]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return fail("S25 binary missing")

    try:
        icd = resolve_icd(os.environ)
        env = build_child_env(os.environ, icd)
        env_line = verify_child_env(env, icd)
    except LaneError as exc:
        return fail(str(exc))

    try:
        child = subprocess.run(
            [binary, "--require-llvmpipe"],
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
    # The shared parser validates the S25 LLVMPIPE_QUALIFICATION row, but S26
    # keeps its published twenty-line stdout contract (12 negative + 5 S25
    # summary + 3 S26 rows) so downstream S27 wrappers stay unchanged.
    for line in output.splitlines():
        if line.startswith("S25 LLVMPIPE_QUALIFICATION: "):
            continue
        print(line)

    try:
        parsed = parse_s25_output(output)
    except OutputError as exc:
        return fail(str(exc))
    if child.returncode != 0:
        return fail("S25 exit %d" % child.returncode)

    device_row = s26_device_line(parsed)
    try:
        verify_s26_device_line(device_row, parsed)
    except OutputError as exc:
        return fail(str(exc))

    print(device_row)
    print(env_line)
    print(
        "S26 RESULT: PASS (S25 4K copy-out on llvmpipe; 33177600 samples, "
        "3 wall ceilings; not a six-profile or throughput-table qualification)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
