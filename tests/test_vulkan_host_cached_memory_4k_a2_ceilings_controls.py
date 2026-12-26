#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S28 portable controls. No Vulkan loader, device or S25 binary is required.
# They prove that the A2 qualification lane is explicitly opt-in, that a
# missing/invalid ICD manifest and a wrong device fail closed, that the
# calibrated 260/150/170 ms pins and 200/115/125 ms A2 ceilings still gate the
# output, and that the real CMake registration leaves the default CTest
# inventory without the A2 test while registering it only when requested.

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = Path(HERE).resolve().parent
WRAPPER_PATH = os.path.join(
    HERE, "test_vulkan_host_cached_memory_4k_a2_ceilings.py"
)

NEGATIVE_LINES = (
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
VALID_ICD = {
    "file_format_version": "1.0.0",
    "ICD": {
        "library_path": "/usr/lib/x86_64-linux-gnu/libvulkan_nvidia.so.1",
        "api_version": "1.3.277",
    },
}


def _load_wrapper():
    spec = importlib.util.spec_from_file_location(
        "hypercine_s28_a2_wrapper_test", WRAPPER_PATH
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the S28 wrapper")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


wrapper = _load_wrapper()


def make_output(
    device="NVIDIA A2",
    walls=("164.6", "74.1", "80.4"),
    ceilings="260.0/150.0/170.0",
):
    return "\n".join(
        [
            *NEGATIVE_LINES,
            "S25 cases=3 samples=33177600 wall_checks=3 checks=18",
            "S25 wall_ms color=%s wavelet_h=%s wavelet_v=%s ceilings=%s"
            % (walls[0], walls[1], walls[2], ceilings),
            "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8",
            "S25 measured_samples color=132710400 wavelet_h=66355200 "
            "wavelet_v=66355200 poison=0x5A5A",
            "S25 RESULT: PASS (3 parity cases, 33177600 samples, "
            "3 host-cached 4K wall ceilings, 12 negative controls; "
            "host-specific %s)" % device,
        ]
    ) + "\n"


class A2WrapperControlsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.icd = os.path.join(self.tmp.name, "nvidia_icd.json")
        with open(self.icd, "w", encoding="utf-8") as handle:
            json.dump(VALID_ICD, handle)

    def run_wrapper(self, output=None, returncode=0, env=None):
        captured = {}

        def fake_run(binary, child_env):
            captured["binary"] = binary
            captured["env"] = dict(child_env)
            return output, returncode

        runtime_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            wrapper.ICD_ENV: self.icd,
        }
        if env:
            runtime_env.update(env)
        stdout = io.StringIO()
        with patch.dict(os.environ, runtime_env, clear=True), \
                patch.object(sys, "argv", [WRAPPER_PATH, sys.executable]), \
                patch.object(wrapper, "run_s25", side_effect=fake_run), \
                contextlib.redirect_stdout(stdout):
            rc = wrapper.main()
        return rc, stdout.getvalue(), captured

    def test_missing_explicit_icd_is_fail_closed(self):
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({})
        self.assertIn("HYPERCINE_A2_ICD is not set", str(caught.exception))

        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        proc = subprocess.run(
            [sys.executable, "-B", WRAPPER_PATH, sys.executable],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("HYPERCINE_A2_ICD is not set", proc.stdout)
        self.assertNotIn("S28 RESULT: PASS", proc.stdout)

    def test_missing_or_invalid_icd_path_is_fail_closed(self):
        missing = os.path.join(self.tmp.name, "missing_icd.json")
        for path, message in (
            (missing, "is not a file"),
            (self.tmp.name, "is not a file"),
        ):
            with self.subTest(path=path), self.assertRaises(wrapper.LaneError) as caught:
                wrapper.resolve_icd({wrapper.ICD_ENV: path})
            self.assertIn(message, str(caught.exception))

        bad_json = os.path.join(self.tmp.name, "bad.json")
        with open(bad_json, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({wrapper.ICD_ENV: bad_json})
        self.assertIn("not a readable JSON manifest", str(caught.exception))

        not_icd = os.path.join(self.tmp.name, "not_icd.json")
        with open(not_icd, "w", encoding="utf-8") as handle:
            json.dump({"file_format_version": "1.0.0"}, handle)
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({wrapper.ICD_ENV: not_icd})
        self.assertIn("not a Vulkan ICD manifest", str(caught.exception))

        no_library = os.path.join(self.tmp.name, "no_library.json")
        with open(no_library, "w", encoding="utf-8") as handle:
            json.dump({"file_format_version": "1.0.0", "ICD": {}}, handle)
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({wrapper.ICD_ENV: no_library})
        self.assertIn("has no ICD library_path", str(caught.exception))

        rc, output, captured = self.run_wrapper(
            output=make_output(), env={wrapper.ICD_ENV: missing}
        )
        self.assertEqual(rc, 1)
        self.assertIn("is not a file", output)
        self.assertNotIn("binary", captured)

    def test_explicit_icd_is_pinned_and_inherited_selectors_are_cleared(self):
        env = wrapper.build_child_env(
            {
                "PATH": "/usr/bin",
                wrapper.ICD_ENV: self.icd,
                "VK_DRIVER_FILES": "/inherited/nvidia_icd.json",
                "VK_ICD_FILENAMES": "/inherited/nvidia_icd.json",
                "VK_ADD_DRIVER_FILES": "/inherited/extra.json",
                "VK_ADD_ICD_FILENAMES": "/inherited/extra.json",
                "VK_LOADER_DRIVERS_SELECT": "nvidia*",
                "VK_LOADER_DRIVERS_DISABLE": "lvp*",
                "MESA_VK_DEVICE_SELECT": "0",
                "DRI_PRIME": "1",
            },
            self.icd,
        )
        for name in wrapper.VK_PINNED:
            self.assertEqual(env[name], self.icd)
        for name in wrapper.REMOVED_ENV:
            self.assertNotIn(name, env)

        leftover = dict(env)
        leftover["VK_LOADER_DRIVERS_SELECT"] = "nvidia*"
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.verify_child_env(leftover, self.icd)
        self.assertIn("VK_LOADER_DRIVERS_SELECT", str(caught.exception))

    def test_requested_positive_passes_with_explicit_icd(self):
        rc, output, captured = self.run_wrapper(
            output=make_output(),
            env={
                "VK_DRIVER_FILES": "/inherited/other_icd.json",
                "VK_LOADER_DRIVERS_SELECT": "nvidia*",
            },
        )
        self.assertEqual(rc, 0, output)
        self.assertIn("S28 RESULT: PASS", output)
        self.assertEqual(captured["env"]["VK_DRIVER_FILES"], self.icd)
        self.assertEqual(captured["env"]["VK_ICD_FILENAMES"], self.icd)
        self.assertNotIn("VK_LOADER_DRIVERS_SELECT", captured["env"])

    def test_wrong_device_fails_closed(self):
        for device, fragment in (
            ("NVIDIA RTX A6000", "expected 'NVIDIA A2'"),
            ("NVIDIA A2 Fake", "expected 'NVIDIA A2'"),
            ("llvmpipe (LLVM 19.1.7, 256 bits)", "llvmpipe present"),
        ):
            with self.subTest(device=device):
                rc, output, _ = self.run_wrapper(
                    output=make_output(device=device)
                )
                self.assertEqual(rc, 1)
                self.assertIn(fragment, output)
                self.assertNotIn("S28 RESULT: PASS", output)

    def test_child_failure_and_skip_code_are_red(self):
        for returncode in (1, 77):
            with self.subTest(returncode=returncode):
                rc, output, _ = self.run_wrapper(
                    output=make_output(), returncode=returncode
                )
                self.assertEqual(rc, 1)
                self.assertIn("S25 exit %d" % returncode, output)
                self.assertNotIn("S28 RESULT: PASS", output)

    def test_a2_ceilings_and_s25_pins_still_gate(self):
        rc, output, _ = self.run_wrapper(output=make_output())
        self.assertEqual(rc, 0, output)
        borderline = {
            "color": ("200.0", "74.1", "80.4"),
            "wavelet_h": ("164.6", "115.0", "80.4"),
            "wavelet_v": ("164.6", "74.1", "125.0"),
        }
        for name, walls in borderline.items():
            with self.subTest(name=name, limit="exact"):
                rc, output, _ = self.run_wrapper(output=make_output(walls=walls))
                self.assertEqual(rc, 0, output)
        over = {
            "color": ("200.1", "74.1", "80.4"),
            "wavelet_h": ("164.6", "115.1", "80.4"),
            "wavelet_v": ("164.6", "74.1", "125.1"),
        }
        for name, walls in over.items():
            with self.subTest(name=name, limit="over"):
                rc, output, _ = self.run_wrapper(output=make_output(walls=walls))
                self.assertEqual(rc, 1)
                self.assertIn("over A2 ceiling", output)
                self.assertNotIn("S28 RESULT: PASS", output)

        rc, output, _ = self.run_wrapper(
            output=make_output(ceilings="300.0/150.0/170.0")
        )
        self.assertEqual(rc, 1)
        self.assertIn("unexpected S25 ceilings", output)


class CTestInventoryControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        cls.config_block = re.search(
            r'(?s)set\(HYPERCINE_A2_ICD "" CACHE FILEPATH.*?\n    endif\(\)\nendif\(\)',
            cls.source,
        )
        cls.registration = re.search(
            r'(?s)if\(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND HYPERCINE_A2_ICD\).*?'
            r'add_test\(NAME vulkan_host_cached_memory_4k_a2_ceilings\b.*?'
            r'set_tests_properties\(vulkan_host_cached_memory_4k_a2_ceilings\b.*?'
            r'ENVIRONMENT "HYPERCINE_A2_ICD=\$\{HYPERCINE_A2_ICD\}"\)\s*endif\(\)',
            cls.source,
        )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "cmake"
        self.project.mkdir()
        self.assertIsNotNone(self.config_block, "A2 ICD cache block missing")
        self.assertIsNotNone(self.registration, "A2 CTest registration missing")
        (self.project / "fake-s25").write_bytes(b"")
        (self.project / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.25)\n"
            "project(S28Contract NONE)\n"
            "enable_testing()\n"
            'set(Python3_EXECUTABLE "' + Path(sys.executable).as_posix() + '")\n'
            "add_executable(test_vulkan_host_cached_memory_4k IMPORTED)\n"
            "set_target_properties(test_vulkan_host_cached_memory_4k PROPERTIES\n"
            '    IMPORTED_LOCATION "${CMAKE_CURRENT_SOURCE_DIR}/fake-s25")\n'
            + self.config_block.group(0)
            + "\n"
            + self.registration.group(0)
            + "\n",
            encoding="utf-8",
        )

    def configure_and_inventory(self, extra_args=(), env_extra=None):
        build = self.root / ("build-%d" % len(list(self.root.iterdir())))
        self.last_build = build
        env = dict(os.environ)
        env.pop("HYPERCINE_A2_ICD", None)
        if env_extra:
            env.update(env_extra)
        subprocess.run(
            [
                "cmake", "-S", str(self.project), "-B", str(build),
                "-G", "Ninja", "-DCMAKE_SYSTEM_NAME=Linux",
                *extra_args,
            ],
            check=True,
            capture_output=True,
            env=env,
        )
        proc = subprocess.run(
            ["ctest", "--test-dir", str(build), "--show-only=json-v1"],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return json.loads(proc.stdout).get("tests", [])

    def test_default_inventory_does_not_register_a2_ceiling(self):
        tests = self.configure_and_inventory()
        self.assertEqual(tests, [])
        plain = subprocess.run(
            ["ctest", "--test-dir", str(self.last_build), "-N"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("Total Tests: 0", plain.stdout)

    def test_requested_inventory_registers_positive_lane(self):
        tests = self.configure_and_inventory(
            extra_args=["-DHYPERCINE_A2_ICD=/opt/a2/nvidia_icd.json"]
        )
        self.assertEqual(len(tests), 1)
        test = tests[0]
        self.assertEqual(test["name"], "vulkan_host_cached_memory_4k_a2_ceilings")
        self.assertIn("test_vulkan_host_cached_memory_4k_a2_ceilings.py",
                      " ".join(test["command"]))
        properties = {p["name"]: p["value"] for p in test["properties"]}
        self.assertIn("nvidia-a2-opt-in", properties["LABELS"])
        self.assertTrue(properties["RUN_SERIAL"])
        self.assertNotIn("SKIP_RETURN_CODE", properties)
        flat_env = " ".join(properties["ENVIRONMENT"])
        self.assertIn("HYPERCINE_A2_ICD=/opt/a2/nvidia_icd.json", flat_env)

    def test_environment_opt_in_registers_same_lane(self):
        tests = self.configure_and_inventory(
            env_extra={"HYPERCINE_A2_ICD": "/opt/a2/env_icd.json"}
        )
        self.assertEqual(len(tests), 1)
        properties = {p["name"]: p["value"] for p in tests[0]["properties"]}
        self.assertIn("HYPERCINE_A2_ICD=/opt/a2/env_icd.json",
                      " ".join(properties["ENVIRONMENT"]))


if __name__ == "__main__":
    unittest.main()
