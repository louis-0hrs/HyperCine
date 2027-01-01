#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# Capability-refusal matrix for the experimental Vulkan frontend (#420 S3).
#
# Four explicit rows, each with a deterministic error, no success or partial
# state and an empty output directory:
#
#   no_device        zero physical devices (fake loader) AND real loader with a
#                    missing ICD; the existing filmscan3 parity binary must
#                    return 77 without --gpu-required and 1 with it
#   format_contract  public input-contract refusals on a real device:
#                    invalid color input, stride too small, input bytes too
#                    small, invalid wavelet dimensions
#   memory_type      one device + compute queue, memory types DEVICE_LOCAL only
#   queue_family     one device, graphics queue only
#
# Every check runs in a fresh process and an isolated empty temporary working
# directory; after the process exits the directory must still be recursively
# empty. There is no skip: a missing binary, a missing device, an unexpected
# exit code or Exit 77 turns the row red. Exit 0 only when all four rows pass.

import argparse
import os
import shutil
import subprocess
import sys
import tempfile

EXIT_TIMEOUT = 120

EXPECT_DISCOVER_UNAVAILABLE = 10
EXPECT_CONSTRUCT_UNAVAILABLE = 11
EXPECT_USE_THREW = 12


class RowFailure(Exception):
    pass


def empty_tree(path):
    """True only when the directory is recursively empty."""
    for _root, dirs, files in os.walk(path):
        if files or dirs:
            return False
    return True


def run(cmd, cwd, env, label):
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=EXIT_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise RowFailure(f"{label}: timeout after {EXIT_TIMEOUT}s: {' '.join(cmd)}")
    except OSError as exc:
        raise RowFailure(f"{label}: cannot run {cmd[0]}: {exc}")
    return proc


def base_env():
    env = os.environ.copy()
    for key in (
        "HYPERCINE_VULKAN_FAKE_MODE",
        "VK_DRIVER_FILES",
        "VK_ICD_FILENAMES",
        "VK_ADD_DRIVER_FILES",
        "VK_LOADER_DRIVERS_SELECT",
        "VK_LOADER_DRIVERS_DISABLE",
    ):
        env.pop(key, None)
    return env


def real_env():
    env = base_env()
    # No fake loader from the test build directory in the real-device rows.
    env["LD_LIBRARY_PATH"] = ""
    return env


def no_icd_env():
    env = real_env()
    missing = "/nonexistent/hypercine-s3-vk_icd.json"
    env["VK_DRIVER_FILES"] = missing
    env["VK_ICD_FILENAMES"] = missing
    return env


def fake_env(fake_dir, mode):
    env = base_env()
    previous = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = fake_dir + (os.pathsep + previous if previous else "")
    env["HYPERCINE_VULKAN_FAKE_MODE"] = mode
    return env


def check_probe(probe, args, env, expect_code, expect_notes=None, expect_error=None, label=""):
    cwd = tempfile.mkdtemp(prefix="hc-s3-")
    try:
        proc = run([probe] + args, cwd, env, label)
        out = proc.stdout.strip()
        err = proc.stderr.strip()
        if proc.returncode != expect_code:
            raise RowFailure(
                f"{label}: exit {proc.returncode} != {expect_code}; "
                f"stdout={out!r} stderr={err!r}"
            )
        if expect_notes is not None:
            need = f'notes="{expect_notes}"'
            if need not in out:
                raise RowFailure(f"{label}: expected {need} in stdout={out!r} stderr={err!r}")
        if expect_error is not None:
            need = f'error="{expect_error}"'
            if need not in out:
                raise RowFailure(f"{label}: expected {need} in stdout={out!r} stderr={err!r}")
        if not empty_tree(cwd):
            raise RowFailure(f"{label}: output directory not empty: {os.listdir(cwd)}")
    finally:
        shutil.rmtree(cwd, ignore_errors=True)


def check_filmscan3(filmscan3, args, env, expect_code, expect_line, label):
    cwd = tempfile.mkdtemp(prefix="hc-s3-")
    try:
        proc = run([filmscan3] + args, cwd, env, label)
        out = proc.stdout.strip()
        err = proc.stderr.strip()
        if proc.returncode != expect_code:
            raise RowFailure(
                f"{label}: exit {proc.returncode} != {expect_code}; "
                f"stdout={out!r} stderr={err!r}"
            )
        if expect_line not in out:
            raise RowFailure(f"{label}: expected {expect_line!r} in stdout={out!r} stderr={err!r}")
        if not empty_tree(cwd):
            raise RowFailure(f"{label}: output directory not empty: {os.listdir(cwd)}")
    finally:
        shutil.rmtree(cwd, ignore_errors=True)


def row_no_device(probe, fake_dir, filmscan3):
    fake = fake_env(fake_dir, "null_devices")
    check_probe(probe, ["--discover"], fake, EXPECT_DISCOVER_UNAVAILABLE,
                expect_notes="no Vulkan physical devices", label="no_device/fake discover")
    check_probe(probe, ["--construct"], fake, EXPECT_CONSTRUCT_UNAVAILABLE,
                expect_notes="no Vulkan physical devices", label="no_device/fake construct")
    check_probe(probe, ["--use-color", "width_1"], fake, EXPECT_USE_THREW,
                expect_error="Vulkan frontend not available: no Vulkan physical devices",
                label="no_device/fake use")

    # Real loader with no ICD: on this Linux loader vkCreateInstance itself
    # fails (VK_ERROR_INCOMPATIBLE_DRIVER, no driver present), which is the
    # measured deterministic refusal for this host. The fake null-device row
    # above covers the "no Vulkan physical devices" path.
    isolated = no_icd_env()
    check_probe(probe, ["--discover"], isolated, EXPECT_DISCOVER_UNAVAILABLE,
                expect_notes="vkCreateInstance failed", label="no_device/no-icd discover")
    check_probe(probe, ["--construct"], isolated, EXPECT_CONSTRUCT_UNAVAILABLE,
                expect_notes="vkCreateInstance failed", label="no_device/no-icd construct")

    # Existing parity binary: skip without the required flag, fail closed with it.
    check_filmscan3(filmscan3, [], isolated, 77,
                    "SKIP (no Vulkan device; not required)", "no_device/filmscan3 optional")
    check_filmscan3(filmscan3, ["--gpu-required"], isolated, 1,
                    "GPU REQUIRED run: FAIL (no Vulkan device)",
                    "no_device/filmscan3 gpu-required")


def row_format_contract(probe, fake_dir, filmscan3):
    env = real_env()
    # The contract checks need a constructed frontend: report a missing device
    # as a red row, never as a skip.
    cwd = tempfile.mkdtemp(prefix="hc-s3-")
    try:
        proc = run([probe, "--construct"], cwd, env, "format_contract/construct")
        out = proc.stdout.strip()
        if proc.returncode != 0:
            raise RowFailure(
                "format_contract: no usable Vulkan device on this host "
                f"(exit {proc.returncode}, stdout={out!r}); the input contract is not provable"
            )
        if not empty_tree(cwd):
            raise RowFailure(f"format_contract/construct: output directory not empty: {os.listdir(cwd)}")
    finally:
        shutil.rmtree(cwd, ignore_errors=True)

    check_probe(probe, ["--use-color", "width_1"], env, EXPECT_USE_THREW,
                expect_error="color request rejected: color-width-too-small", label="format_contract/width_1")
    check_probe(probe, ["--use-color", "stride"], env, EXPECT_USE_THREW,
                expect_error="color request rejected: source-stride-too-small", label="format_contract/stride")
    check_probe(probe, ["--use-color", "bytes"], env, EXPECT_USE_THREW,
                expect_error="color request rejected: source-bytes-too-small", label="format_contract/bytes")
    check_probe(probe, ["--use-wavelet", "h"], env, EXPECT_USE_THREW,
                expect_error="horizontal wavelet request rejected: width-too-small", label="format_contract/wavelet_h")
    check_probe(probe, ["--use-wavelet", "v"], env, EXPECT_USE_THREW,
                expect_error="vertical wavelet request rejected: height-too-small", label="format_contract/wavelet_v")


def row_memory_type(probe, fake_dir, filmscan3):
    fake = fake_env(fake_dir, "no_host_memory")
    # Discovery does not check host-visible memory, so the device is "available"
    # here; the constructor must refuse with the exact message.
    check_probe(probe, ["--discover"], fake, 0, expect_notes="",
                label="memory_type/discover")
    check_probe(probe, ["--construct"], fake, EXPECT_CONSTRUCT_UNAVAILABLE,
                expect_notes="no host-visible memory type", label="memory_type/construct")
    check_probe(probe, ["--use-color", "width_1"], fake, EXPECT_USE_THREW,
                expect_error="Vulkan frontend not available: no host-visible memory type",
                label="memory_type/use")


def row_queue_family(probe, fake_dir, filmscan3):
    fake = fake_env(fake_dir, "graphics_only_queue")
    check_probe(probe, ["--discover"], fake, EXPECT_DISCOVER_UNAVAILABLE,
                expect_notes="no compute-capable queue family", label="queue_family/discover")
    check_probe(probe, ["--construct"], fake, EXPECT_CONSTRUCT_UNAVAILABLE,
                expect_notes="no compute-capable queue family", label="queue_family/construct")
    check_probe(probe, ["--use-color", "width_1"], fake, EXPECT_USE_THREW,
                expect_error="Vulkan frontend not available: no compute-capable queue family",
                label="queue_family/use")


ROWS = (
    ("no_device", "no Vulkan physical devices", row_no_device),
    ("format_contract", "color request rejected: color-width-too-small", row_format_contract),
    ("memory_type", "no host-visible memory type", row_memory_type),
    ("queue_family", "no compute-capable queue family", row_queue_family),
)


def main(argv=None):
    parser = argparse.ArgumentParser(description="HyperCine Vulkan S3 capability-refusal matrix")
    parser.add_argument("--probe", required=True, help="test_vulkan_capability_refusal_probe binary")
    parser.add_argument("--fake-dir", required=True, help="directory containing the fake libvulkan.so.1")
    parser.add_argument("--filmscan3", required=True, help="test_vulkan_filmscan3 binary")
    args = parser.parse_args(argv)

    # Every check runs with an isolated temporary cwd, so resolve to absolute.
    args.probe = os.path.abspath(args.probe)
    args.fake_dir = os.path.abspath(args.fake_dir)
    args.filmscan3 = os.path.abspath(args.filmscan3)

    for path in (args.probe, args.filmscan3):
        if not os.path.isfile(path) or not os.access(path, os.X_OK):
            print(f"S3 capability refusal matrix: FAIL (missing executable {path})")
            return 1
    fake_lib = os.path.join(args.fake_dir, "libvulkan.so.1")
    if not os.path.isfile(fake_lib):
        print(f"S3 capability refusal matrix: FAIL (missing fake loader {fake_lib})")
        return 1

    failures = 0
    for name, error, check in ROWS:
        try:
            check(args.probe, args.fake_dir, args.filmscan3)
        except RowFailure as exc:
            failures += 1
            print(f"S3 FAIL {name}: {exc}")
            continue
        print(f'S3 refusal {name} error="{error}" output_empty=1')

    if failures:
        print(f"S3 capability refusal matrix: FAIL ({failures} of {len(ROWS)} rows)")
        return 1
    print(f"S3 capability refusal matrix: PASS ({len(ROWS)}/{len(ROWS)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
