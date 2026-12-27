#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S29 portable controls. No Vulkan loader, device or S29 binary is required.
# They prove that the two-device wrapper consumes the explicit
# HYPERCINE_A2_ICD / HYPERCINE_LLVMPIPE_ICD opt-ins and fails closed when one
# is missing, empty or malformed, that the pinned discovery and session lines
# still gate the output, and that the real CMake registration leaves the
# default CTest inventory without the S29 device proof while registering it
# only when both ICD opt-ins are requested.

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = Path(HERE).resolve().parent
WRAPPER_PATH = os.path.join(HERE, "test_vulkan_host_memory_type_devices.py")

A2_LINE = 'S29 device="NVIDIA A2" type_index=4 cached=1'
LVP_LINE = 'S29 device="llvmpipe (LLVM 19.1.7, 256 bits)" type_index=0 cached=1'
VALID_ICD = {
    "file_format_version": "1.0.0",
    "ICD": {
        "library_path": "/usr/lib/x86_64-linux-gnu/libvulkan_lvp.so",
        "api_version": "1.4.305",
    },
}


def _load_wrapper():
    spec = importlib.util.spec_from_file_location(
        "hypercine_s29_wrapper_test", WRAPPER_PATH
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the S29 wrapper")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


wrapper = _load_wrapper()


def _cmake_tool(name):
    tool = shutil.which(name)
    if tool:
        return tool
    sibling = shutil.which("cmake")
    if sibling:
        candidate = Path(sibling).with_name(name)
        if candidate.is_file() and os.access(str(candidate), os.X_OK):
            return str(candidate)
    raise RuntimeError("%s executable not found" % name)


class WrapperControlsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.a2_icd = os.path.join(self.tmp.name, "nvidia_icd.json")
        self.lvp_icd = os.path.join(self.tmp.name, "lvp_icd.json")
        with open(self.a2_icd, "w", encoding="utf-8") as handle:
            json.dump(VALID_ICD, handle)
        with open(self.lvp_icd, "w", encoding="utf-8") as handle:
            json.dump(VALID_ICD, handle)

    def run_wrapper(self, child_outputs=None, env=None):
        calls = []
        outputs = list(child_outputs or [A2_LINE + "\n" + A2_LINE.replace(
            "S29 device=", "S29 session device=", 1) + "\n",
            LVP_LINE + "\n" + LVP_LINE.replace(
                "S29 device=", "S29 session device=", 1) + "\n"])

        def fake_run(binary, base_env, name, icd, expected):
            calls.append((name, icd, expected))
            output = outputs.pop(0) if outputs else ""
            line, reason = wrapper.validate_child(name, 0, output, expected)
            if reason is not None:
                return None, wrapper.fail(reason)
            return line, 0

        runtime_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            wrapper.A2_ICD_ENV: self.a2_icd,
            wrapper.LVP_ICD_ENV: self.lvp_icd,
        }
        if env:
            runtime_env.update(env)
        stdout = io.StringIO()
        with patch.dict(os.environ, runtime_env, clear=True), \
                patch.object(sys, "argv", [WRAPPER_PATH, sys.executable]), \
                patch.object(wrapper, "run_child", side_effect=fake_run), \
                contextlib.redirect_stdout(stdout):
            rc = wrapper.main()
        return rc, stdout.getvalue(), calls

    def test_unset_and_empty_icd_are_fail_closed(self):
        for env_name in (wrapper.A2_ICD_ENV, wrapper.LVP_ICD_ENV):
            for environ in ({}, {env_name: ""}):
                with self.subTest(env=env_name, environ=environ):
                    with self.assertRaises(wrapper.LaneError) as caught:
                        wrapper.resolve_icd(environ, env_name)
                    self.assertIn("%s is not set" % env_name, str(caught.exception))

        base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        for missing in (wrapper.A2_ICD_ENV, wrapper.LVP_ICD_ENV):
            with self.subTest(missing=missing):
                env = dict(base)
                if missing == wrapper.LVP_ICD_ENV:
                    env[wrapper.A2_ICD_ENV] = self.a2_icd
                else:
                    env[wrapper.LVP_ICD_ENV] = self.lvp_icd
                proc = subprocess.run(
                    [sys.executable, "-B", WRAPPER_PATH, sys.executable],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertIn("%s is not set" % missing, proc.stdout)
                self.assertNotIn("S29 RESULT: PASS", proc.stdout)

    def test_missing_or_invalid_icd_manifest_is_fail_closed(self):
        missing = os.path.join(self.tmp.name, "missing_icd.json")
        bad_json = os.path.join(self.tmp.name, "bad.json")
        with open(bad_json, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        not_icd = os.path.join(self.tmp.name, "not_icd.json")
        with open(not_icd, "w", encoding="utf-8") as handle:
            json.dump({"file_format_version": "1.0.0"}, handle)
        no_library = os.path.join(self.tmp.name, "no_library.json")
        with open(no_library, "w", encoding="utf-8") as handle:
            json.dump({"file_format_version": "1.0.0", "ICD": {}}, handle)

        cases = (
            (missing, "is not a file"),
            (self.tmp.name, "is not a file"),
            (bad_json, "not a readable JSON manifest"),
            (not_icd, "not a Vulkan ICD manifest"),
            (no_library, "has no ICD library_path"),
        )
        for env_name in (wrapper.A2_ICD_ENV, wrapper.LVP_ICD_ENV):
            for path, message in cases:
                with self.subTest(env=env_name, path=path):
                    with self.assertRaises(wrapper.LaneError) as caught:
                        wrapper.resolve_icd({env_name: path}, env_name)
                    self.assertIn(message, str(caught.exception))
                    self.assertIn(env_name, str(caught.exception))

    def test_child_env_pins_configured_icd_and_clears_inherited_selectors(self):
        env = wrapper.build_child_env(
            {
                "PATH": "/usr/bin",
                wrapper.A2_ICD_ENV: self.a2_icd,
                wrapper.LVP_ICD_ENV: self.lvp_icd,
                "VK_DRIVER_FILES": "/inherited/other_icd.json",
                "VK_ICD_FILENAMES": "/inherited/other_icd.json",
                "VK_ADD_DRIVER_FILES": "/inherited/extra.json",
                "VK_ADD_ICD_FILENAMES": "/inherited/extra.json",
                "VK_LOADER_DRIVERS_SELECT": "nvidia*",
                "VK_LOADER_DRIVERS_DISABLE": "lvp*",
                "MESA_VK_DEVICE_SELECT": "0",
                "DRI_PRIME": "1",
            },
            self.lvp_icd,
        )
        for name in wrapper.VK_PINNED:
            self.assertEqual(env[name], self.lvp_icd)
        for name in wrapper.REMOVED_ENV:
            self.assertNotIn(name, env)

    def test_each_child_gets_its_own_configured_icd(self):
        rc, output, calls = self.run_wrapper()
        self.assertEqual(rc, 0, output)
        self.assertIn("S29 RESULT: PASS", output)
        self.assertEqual(
            [(name, icd) for name, icd, _ in calls],
            [("NVIDIA", self.a2_icd), ("llvmpipe", self.lvp_icd)],
        )
        self.assertEqual([expected for _, _, expected in calls], [A2_LINE, LVP_LINE])

    def test_wrong_icd_path_fails_before_launch(self):
        missing = os.path.join(self.tmp.name, "missing_lvp.json")
        rc, output, calls = self.run_wrapper(env={wrapper.LVP_ICD_ENV: missing})
        self.assertEqual(rc, 1, output)
        self.assertIn("HYPERCINE_LLVMPIPE_ICD is not a file", output)
        self.assertNotIn("S29 RESULT: PASS", output)
        self.assertEqual(calls, [])

    def test_validate_child_pins_discovery_and_session_lines(self):
        good_output = (
            A2_LINE + "\n"
            + A2_LINE.replace("S29 device=", "S29 session device=", 1) + "\n"
        )
        line, reason = wrapper.validate_child("NVIDIA", 0, good_output, A2_LINE)
        self.assertEqual(line, A2_LINE)
        self.assertIsNone(reason)

        session_only = A2_LINE.replace(
            "S29 device=", "S29 session device=", 1
        ) + "\n"
        bad_outputs = (
            ("wrong_index", good_output.replace("type_index=4", "type_index=0")),
            ("wrong_cached", good_output.replace("cached=1", "cached=0")),
            ("missing_session", A2_LINE + "\n"),
            ("session_differs", good_output.replace(
                "S29 session device=\"NVIDIA A2\" type_index=4",
                "S29 session device=\"NVIDIA A2\" type_index=255",
            )),
            ("session_not_cached", good_output.replace(
                "S29 session device=\"NVIDIA A2\" type_index=4 cached=1",
                "S29 session device=\"NVIDIA A2\" type_index=4 cached=0",
            )),
            ("duplicate_device", good_output + A2_LINE + "\n"),
            ("duplicate_session", good_output + session_only),
            ("reported_fail", good_output + "S29 RESULT: FAIL (x)\n"),
        )
        for label, output in bad_outputs:
            with self.subTest(label=label):
                line, reason = wrapper.validate_child("NVIDIA", 0, output, A2_LINE)
                self.assertIsNone(line)
                self.assertIsNotNone(reason)

        for returncode in (1, 77):
            with self.subTest(returncode=returncode):
                line, reason = wrapper.validate_child(
                    "NVIDIA", returncode, good_output, A2_LINE
                )
                self.assertIsNone(line)
                self.assertIn("exit %d" % returncode, reason)

    def test_no_hard_coded_icd_paths_remain(self):
        source = Path(WRAPPER_PATH).read_text(encoding="utf-8")
        self.assertNotIn("/usr/share/vulkan/icd.d", source)
        self.assertNotIn("nvidia_icd.json\"", source)
        self.assertNotIn("lvp_icd.json\"", source)
        self.assertIn("HYPERCINE_A2_ICD", source)
        self.assertIn("HYPERCINE_LLVMPIPE_ICD", source)


def _extract_block(source, needle):
    lines = source.splitlines()
    index = None
    for position, line in enumerate(lines):
        if needle in line:
            index = position
            break
    if index is None:
        raise AssertionError("%s missing from CMakeLists.txt" % needle)
    start = None
    for position in range(index, -1, -1):
        if re.match(r"\s*if\(", lines[position]):
            start = position
            break
    if start is None:
        raise AssertionError("no enclosing if() for %s" % needle)
    depth = 0
    for position in range(start, len(lines)):
        stripped = lines[position].strip()
        if re.match(r"if\(", stripped):
            depth += 1
        elif stripped == "endif()" or stripped.startswith("endif("):
            depth -= 1
            if depth == 0:
                return "\n".join(lines[start:position + 1])
    raise AssertionError("unterminated if() block for %s" % needle)


def _extract_icd_setup(source, variable):
    match = re.search(
        r'(?ms)^set\(%s "" CACHE FILEPATH.*?^endif\(\)$' % variable,
        source,
    )
    if match is None:
        raise AssertionError("%s opt-in setup missing from CMakeLists.txt" % variable)
    return match.group(0)


def _properties(test):
    raw = test.get("properties", {})
    if isinstance(raw, dict):
        return raw
    return {entry["name"]: entry.get("value") for entry in raw}


def _labels(test):
    value = _properties(test).get("LABELS", [])
    if isinstance(value, list):
        return value
    return str(value).split(";")


def _normalize_path(value):
    return value.replace("\\", "/")


class CTestInventoryControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        cls.lvp_setup = _extract_icd_setup(cls.source, "HYPERCINE_LLVMPIPE_ICD")
        cls.a2_setup = _extract_icd_setup(cls.source, "HYPERCINE_A2_ICD")
        cls.s29_block = _extract_block(
            cls.source, "add_executable(test_vulkan_host_memory_type"
        )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "cmake"
        (self.project / "tests").mkdir(parents=True)
        (self.project / "tests" / "test_vulkan_host_memory_type.cpp").write_text(
            "int main() { return 0; }\n", encoding="utf-8"
        )
        (self.project / "CMakeLists.txt").write_text(
            "\n".join([
                "cmake_minimum_required(VERSION 3.25)",
                "project(S29Inventory CXX)",
                "enable_testing()",
                "set(CMAKE_SYSTEM_NAME Linux)",
                'set(Python3_EXECUTABLE "%s")' % Path(sys.executable).as_posix(),
                "add_library(hypercine_standalone INTERFACE)",
                self.lvp_setup,
                self.a2_setup,
                self.s29_block,
                'add_test(NAME default_baseline COMMAND "${CMAKE_COMMAND}" -E echo baseline)',
                "",
            ]),
            encoding="utf-8",
        )
        self.counter = 0

    def configure_and_inventory(self, extra_args=(), env_extra=None):
        self.counter += 1
        build = self.root / ("build-%d" % self.counter)
        env = dict(os.environ)
        env.pop("HYPERCINE_A2_ICD", None)
        env.pop("HYPERCINE_LLVMPIPE_ICD", None)
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            [
                _cmake_tool("cmake"), "-S", str(self.project), "-B", str(build),
                "-G", "Ninja", *extra_args,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise AssertionError("synthetic configure failed:\n%s\n%s"
                                 % (proc.stdout, proc.stderr))
        inventory = subprocess.run(
            [_cmake_tool("ctest"), "--test-dir", str(build), "--show-only=json-v1"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if inventory.returncode != 0:
            raise AssertionError("ctest inventory failed:\n%s" % inventory.stdout)
        return {test["name"]: test for test in json.loads(inventory.stdout)["tests"]}

    def test_default_inventory_does_not_register_s29_device_proof(self):
        inventory = self.configure_and_inventory()
        self.assertNotIn("vulkan_host_memory_type", inventory)
        self.assertIn("default_baseline", inventory)

    def test_single_icd_opt_in_does_not_register_s29_device_proof(self):
        only_a2 = self.configure_and_inventory(
            env_extra={"HYPERCINE_A2_ICD": "/opt/a2/nvidia_icd.json"}
        )
        self.assertNotIn("vulkan_host_memory_type", only_a2)
        only_lvp = self.configure_and_inventory(
            env_extra={"HYPERCINE_LLVMPIPE_ICD": "/opt/lvp/lvp_icd.json"}
        )
        self.assertNotIn("vulkan_host_memory_type", only_lvp)

    def test_both_cache_opt_ins_register_lane_with_environment(self):
        inventory = self.configure_and_inventory(extra_args=[
            "-DHYPERCINE_A2_ICD=/opt/a2/nvidia_icd.json",
            "-DHYPERCINE_LLVMPIPE_ICD=/opt/lvp/lvp_icd.json",
        ])
        self.assertIn("vulkan_host_memory_type", inventory)
        test = inventory["vulkan_host_memory_type"]
        command = " ".join(test["command"])
        self.assertIn("test_vulkan_host_memory_type_devices.py", command)
        self.assertIn("test_vulkan_host_memory_type", command)
        properties = _properties(test)
        labels = _labels(test)
        self.assertIn("vulkan", labels)
        self.assertIn("linux", labels)
        self.assertIn("a2-opt-in", labels)
        self.assertIn("llvmpipe-opt-in", labels)
        self.assertTrue(properties.get("RUN_SERIAL"))
        self.assertNotIn("SKIP_RETURN_CODE", properties)
        environment = properties.get("ENVIRONMENT", [])
        if not isinstance(environment, list):
            environment = [environment]
        entries = {
            entry.split("=", 1)[0]: entry.split("=", 1)[1]
            for entry in environment
            if "=" in entry
        }
        self.assertEqual(_normalize_path(entries.get("HYPERCINE_A2_ICD", "")),
                         "/opt/a2/nvidia_icd.json")
        self.assertEqual(_normalize_path(entries.get("HYPERCINE_LLVMPIPE_ICD", "")),
                         "/opt/lvp/lvp_icd.json")

    def test_both_environment_opt_ins_register_same_lane(self):
        inventory = self.configure_and_inventory(env_extra={
            "HYPERCINE_A2_ICD": "/opt/a2/env_nvidia_icd.json",
            "HYPERCINE_LLVMPIPE_ICD": "/opt/lvp/env_lvp_icd.json",
        })
        self.assertIn("vulkan_host_memory_type", inventory)
        properties = _properties(inventory["vulkan_host_memory_type"])
        environment = properties.get("ENVIRONMENT", [])
        if not isinstance(environment, list):
            environment = [environment]
        flat = " ".join(environment)
        self.assertIn("HYPERCINE_A2_ICD=/opt/a2/env_nvidia_icd.json", flat)
        self.assertIn("HYPERCINE_LLVMPIPE_ICD=/opt/lvp/env_lvp_icd.json", flat)

    def test_explicit_missing_paths_stay_registered(self):
        inventory = self.configure_and_inventory(extra_args=[
            "-DHYPERCINE_A2_ICD=/missing/nvidia_icd.json",
            "-DHYPERCINE_LLVMPIPE_ICD=/missing/lvp_icd.json",
        ])
        self.assertIn("vulkan_host_memory_type", inventory)


if __name__ == "__main__":
    unittest.main()
