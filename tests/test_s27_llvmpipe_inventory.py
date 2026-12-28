#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S27 explicit opt-in inventory controls. The two llvmpipe tests (S26 gate and
# S27 ceilings) share one condition: HYPERCINE_LLVMPIPE_ICD must be explicitly
# set at configure time. This portable test builds a minimal CMake project from
# the exact S26/S27 blocks of the repository CMakeLists.txt and checks:
#   * default (no ICD): neither test is registered; a default run is green and
#     the llvmpipe lanes are simply NOT_RUN, never red;
#   * opt-in (valid manifest): both tests are registered with the opt-in
#     environment and both PASS against a synthetic S25 binary;
#   * wrong-path (explicit missing/invalid ICD): both tests are registered and
#     fail closed with a clear message, never skip;
#   * direct wrapper invocation with an unset/empty/malformed ICD also fails
#     closed for S26 and S27 alike.
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
S26 = "vulkan_host_cached_memory_4k_llvmpipe"
S27 = "vulkan_host_cached_memory_4k_llvmpipe_ceilings"

FAKE_ROWS = [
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
    "S25 cases=3 samples=33177600 wall_checks=3 checks=18",
    "S25 wall_ms color=80.0 wavelet_h=60.0 wavelet_v=60.0 "
    "ceilings=260.0/150.0/170.0",
    "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8",
    "S25 measured_samples color=132710400 wavelet_h=66355200 "
    "wavelet_v=66355200 poison=0x5A5A",
    "S25 LLVMPIPE_QUALIFICATION: PASS (software llvmpipe identity; "
    "3/3 timed calls within ceilings 260.0/150.0/170.0)",
    "S25 RESULT: PASS (3 parity cases, 33177600 samples, "
    "3 host-cached 4K wall ceilings, 12 negative controls; "
    "host-specific llvmpipe (LLVM 19.1.7, 256 bits))",
]

VALID_MESA_DEVICE = "llvmpipe (LLVM 19.1.7, 256 bits)"
MALFORMED_DEVICE = "llvmpipeNOT_A_DEVICE/WRAPPER_SENTINEL_XY"


def _s27_output(device=VALID_MESA_DEVICE):
    return "\n".join([
        *FAKE_ROWS[:16],
        FAKE_ROWS[17].replace(VALID_MESA_DEVICE, device),
        'S26 device="%s" cases=3 samples=33177600 wall_checks=3' % device,
        "S26 env=clean cleared=4 pinned=2",
        "S26 RESULT: PASS (S25 4K copy-out on llvmpipe; 33177600 samples, "
        "3 wall ceilings; not a six-profile or throughput-table qualification)",
    ]) + "\n"


def _load_s27_wrapper():
    path = TESTS / "test_vulkan_host_cached_memory_4k_llvmpipe_ceilings.py"
    spec = importlib.util.spec_from_file_location(
        "hypercine_s27_wrapper_device_controls", path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the S27 wrapper")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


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


def _source():
    return (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")


def _extract_test_block(source, test_name):
    lines = source.splitlines()
    add_index = None
    for index, line in enumerate(lines):
        if "add_test(NAME %s" % test_name in line:
            add_index = index
            break
    if add_index is None:
        raise AssertionError("add_test(NAME %s ...) missing from CMakeLists.txt" % test_name)
    start = None
    for index in range(add_index, -1, -1):
        if re.match(r"\s*if\(", lines[index]):
            start = index
            break
    if start is None:
        raise AssertionError("no enclosing if() for %s" % test_name)
    depth = 0
    for index in range(start, len(lines)):
        stripped = lines[index].strip()
        if re.match(r"if\(", stripped):
            depth += 1
        elif stripped == "endif()" or stripped.startswith("endif("):
            depth -= 1
            if depth == 0:
                return "\n".join(lines[start:index + 1])
    raise AssertionError("unterminated if() block for %s" % test_name)


def _extract_icd_setup(source):
    match = re.search(
        r"(?ms)^set\(HYPERCINE_LLVMPIPE_ICD \"\" CACHE FILEPATH.*?^endif\(\)$",
        source,
    )
    if match is None:
        raise AssertionError("HYPERCINE_LLVMPIPE_ICD opt-in setup missing from CMakeLists.txt")
    return match.group(0)


def _fake_c_source():
    rows = ",\n".join("    " + json.dumps(row) for row in FAKE_ROWS)
    return (
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    static const char *rows[] = {\n%s\n    };\n"
        "    for (size_t i = 0; i < sizeof(rows) / sizeof(rows[0]); ++i) {\n"
        "        puts(rows[i]);\n"
        "    }\n"
        "    return 0;\n"
        "}\n" % rows
    )


def _base_env():
    env = {key: value for key, value in os.environ.items()
           if key != "HYPERCINE_LLVMPIPE_ICD"}
    return env


def _run(command, env=None, timeout=120):
    return subprocess.run(
        command,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )


class InventoryProject:
    def __init__(self, icd_value=None, icd_env=None):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.source = self.root / "src"
        self.build = self.root / "build"
        (self.source / "tests").mkdir(parents=True)
        for name in (
            "test_vulkan_host_cached_memory_4k_llvmpipe.py",
            "test_vulkan_host_cached_memory_4k_llvmpipe_ceilings.py",
            "s26_s25_output.py",
        ):
            shutil.copy2(TESTS / name, self.source / "tests" / name)
        (self.source / "fake_s25.c").write_text(_fake_c_source(), encoding="utf-8")
        source = _source()
        icd_setup = _extract_icd_setup(source)
        s26_block = _extract_test_block(source, S26)
        s27_block = _extract_test_block(source, S27)
        cmake = "\n".join([
            "cmake_minimum_required(VERSION 3.25)",
            "project(S27Inventory C)",
            "enable_testing()",
            "set(CMAKE_SYSTEM_NAME Linux)",
            'set(Python3_EXECUTABLE "%s")' % Path(sys.executable).as_posix(),
            "add_executable(test_vulkan_host_cached_memory_4k fake_s25.c)",
            icd_setup,
            s26_block,
            s27_block,
            'add_test(NAME default_baseline COMMAND "${CMAKE_COMMAND}" -E echo baseline)',
            "",
        ])
        (self.source / "CMakeLists.txt").write_text(cmake, encoding="utf-8")
        configure = [_cmake_tool("cmake"), "-S", str(self.source), "-B", str(self.build)]
        if icd_value is not None:
            configure.append("-DHYPERCINE_LLVMPIPE_ICD=%s" % icd_value)
        env = _base_env()
        if icd_env is not None:
            env["HYPERCINE_LLVMPIPE_ICD"] = icd_env
        proc = _run(configure, env=env)
        if proc.returncode != 0:
            raise AssertionError("synthetic configure failed:\n%s" % proc.stdout)
        self.cmake = _cmake_tool("cmake")
        self.ctest = _cmake_tool("ctest")

    def cleanup(self):
        self._tmp.cleanup()

    def inventory(self):
        proc = _run([
            self.ctest, "--test-dir", str(self.build),
            "-C", "Release", "--show-only=json-v1",
        ])
        if proc.returncode != 0:
            raise AssertionError("ctest inventory failed:\n%s" % proc.stdout)
        document = json.loads(proc.stdout)
        return {test["name"]: test for test in document.get("tests", [])}

    def build_fake(self):
        proc = _run([
            self.cmake, "--build", str(self.build), "--config", "Release",
            "--target", "test_vulkan_host_cached_memory_4k",
        ])
        if proc.returncode != 0:
            raise AssertionError("fake S25 build failed:\n%s" % proc.stdout)

    def run_tests(self, pattern, verbose=False):
        command = [
            self.ctest, "--test-dir", str(self.build), "-C", "Release",
            "-R", "^%s$" % pattern, "--output-on-failure",
        ]
        if verbose:
            command.append("-V")
        return _run(command)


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


def _normalize_icd_path(value):
    """Compare paths after separator normalization; keep the path exact."""
    return value.replace("\\", "/")


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self._projects = []

    def tearDown(self):
        for project in self._projects:
            project.cleanup()

    def _project(self, **kwargs):
        project = InventoryProject(**kwargs)
        self._projects.append(project)
        return project

    def test_default_does_not_register_llvmpipe_and_stays_green(self):
        project = self._project()
        inventory = project.inventory()
        self.assertNotIn(S26, inventory)
        self.assertNotIn(S27, inventory)
        self.assertIn("default_baseline", inventory)
        run = project.run_tests("default_baseline")
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn("100% tests passed", run.stdout)
        self.assertNotIn(S27, run.stdout)

    def test_icd_environment_compare_normalizes_windows_separators(self):
        manifest = r"C:\ci\Temp\lvp_icd.json"
        self.assertEqual(
            _normalize_icd_path("C:/ci/Temp/lvp_icd.json"),
            _normalize_icd_path(manifest),
        )
        self.assertNotEqual(
            _normalize_icd_path("C:/ci/Temp/other_lvp_icd.json"),
            _normalize_icd_path(manifest),
        )
        self.assertNotEqual(
            _normalize_icd_path("C:/ci/Other/lvp_icd.json"),
            _normalize_icd_path(manifest),
        )

    def test_opt_in_registers_and_runs_both_lanes(self):
        manifest = Path(tempfile.mkdtemp()) / "lvp_icd.json"
        self.addCleanup(shutil.rmtree, str(manifest.parent), True)
        manifest.write_text(json.dumps({
            "file_format_version": "1.0.0",
            "ICD": {"api_version": "1.4.305", "library_path": "libvulkan_lvp.so"},
        }), encoding="utf-8")
        project = self._project(icd_env=str(manifest))
        inventory = project.inventory()
        self.assertIn(S26, inventory)
        self.assertIn(S27, inventory)
        for name in (S26, S27):
            properties = _properties(inventory[name])
            self.assertIn("llvmpipe-opt-in", _labels(inventory[name]))
            self.assertNotIn("SKIP_RETURN_CODE", properties)
            environment = properties.get("ENVIRONMENT", [])
            if not isinstance(environment, list):
                environment = [environment]
            icd_entries = [
                entry for entry in environment
                if entry.startswith("HYPERCINE_LLVMPIPE_ICD=")
            ]
            self.assertEqual(len(icd_entries), 1, environment)
            icd_value = icd_entries[0].split("=", 1)[1]
            self.assertEqual(
                _normalize_icd_path(icd_value),
                _normalize_icd_path(str(manifest)),
            )
        s27_command = inventory[S27]["command"]
        self.assertTrue(any("llvmpipe_ceilings.py" in part for part in s27_command))
        self.assertTrue(any(part.endswith("test_vulkan_host_cached_memory_4k_llvmpipe.py")
                            for part in s27_command))

        project.build_fake()
        run = project.run_tests("%s|%s" % (S26, S27), verbose=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn("S26 RESULT: PASS", run.stdout)
        self.assertIn("S27 RESULT: PASS", run.stdout)
        self.assertRegex(
            run.stdout,
            r"100% tests passed(?:, 0 tests failed)? out of 2",
        )

    def test_wrong_path_missing_icd_is_registered_and_fails_closed(self):
        sentinel = "HC_S27_SENTINEL_7c3f"
        missing = Path(tempfile.mkdtemp()) / (sentinel + "_missing_lvp_icd.json")
        self.addCleanup(shutil.rmtree, str(missing.parent), True)
        project = self._project(icd_env=str(missing))
        inventory = project.inventory()
        self.assertIn(S26, inventory)
        self.assertIn(S27, inventory)
        project.build_fake()
        run = project.run_tests("%s|%s" % (S26, S27))
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertIn("S26 RESULT: FAIL", run.stdout)
        self.assertIn("S27 RESULT: FAIL", run.stdout)
        self.assertIn(
            "S26 RESULT: FAIL (lane=s26-llvmpipe stage=preflight "
            "code=ICD_MISSING env=HYPERCINE_LLVMPIPE_ICD)",
            run.stdout,
        )
        self.assertIn(
            "S27 RESULT: FAIL (lane=s27-llvmpipe-ceilings stage=preflight "
            "code=ICD_MISSING env=HYPERCINE_LLVMPIPE_ICD)",
            run.stdout,
        )
        self.assertNotIn(sentinel, run.stdout)
        self.assertNotIn("Traceback", run.stdout)
        self.assertIn("2 tests failed out of 2", run.stdout)
        self.assertNotIn("100% tests passed", run.stdout)

    def test_wrappers_fail_closed_on_unset_empty_and_malformed_icd(self):
        s26_wrapper = TESTS / "test_vulkan_host_cached_memory_4k_llvmpipe.py"
        s27_wrapper = TESTS / "test_vulkan_host_cached_memory_4k_llvmpipe_ceilings.py"
        sentinel = "HC_S27_SENTINEL_7c3f"
        malformed = Path(tempfile.mkdtemp()) / (sentinel + "_lvp_icd.json")
        self.addCleanup(shutil.rmtree, str(malformed.parent), True)
        malformed.write_text("{}", encoding="utf-8")

        cases = (
            ("unset", None, "ICD_ENV_UNSET"),
            ("empty", "", "ICD_ENV_EMPTY"),
            ("malformed", str(malformed), "ICD_NOT_MANIFEST"),
        )
        for label, value, code in cases:
            with self.subTest(label=label):
                env = _base_env()
                if value is not None:
                    env["HYPERCINE_LLVMPIPE_ICD"] = value
                s26 = _run([sys.executable, "-B", str(s26_wrapper), sys.executable],
                           env=env, timeout=30)
                self.assertEqual(s26.returncode, 1, s26.stdout)
                self.assertEqual(
                    s26.stdout,
                    "S26 RESULT: FAIL (lane=s26-llvmpipe stage=preflight "
                    "code=%s env=HYPERCINE_LLVMPIPE_ICD)\n" % code,
                )
                self.assertNotIn("S26 RESULT: PASS", s26.stdout)
                self.assertNotIn(sentinel, s26.stdout)
                s27 = _run([
                    sys.executable, "-B", str(s27_wrapper),
                    str(s26_wrapper), sys.executable,
                ], env=env, timeout=30)
                self.assertEqual(s27.returncode, 1, s27.stdout)
                self.assertEqual(
                    s27.stdout,
                    "S27 RESULT: FAIL (lane=s27-llvmpipe-ceilings stage=preflight "
                    "code=%s env=HYPERCINE_LLVMPIPE_ICD)\n" % code,
                )
                self.assertNotIn("S27 RESULT: PASS", s27.stdout)
                self.assertNotIn(sentinel, s27.stdout)
                self.assertNotIn("Traceback", s26.stdout + s27.stdout)


class S27DeviceBoundaryControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wrapper = _load_s27_wrapper()

    def test_accepts_canonical_mesa_and_exact_llvmpipe_device(self):
        for device in (VALID_MESA_DEVICE, "llvmpipe",
                       "llvmpipe (LLVM 18.0.0, 128 bits)"):
            with self.subTest(device=device):
                validated, reason = self.wrapper.validate_child(0, _s27_output(device))
                self.assertIsNone(reason)
                self.assertEqual(
                    validated[0][-3],
                    'S26 device="%s" cases=3 samples=33177600 wall_checks=3'
                    % device,
                )

    def test_rejects_malformed_device_suffix_and_path_or_control_chars(self):
        for device in (
            MALFORMED_DEVICE,
            "llvmpipe (LLVM 19.1.7, 256 bits) extra",
            "llvmpipe (LLVM 19.1.7, 256 bits",
            "llvmpipe /usr/lib/llvmpipe",
            "llvmpipe\\sentinel",
            "llvmpipe\t",
            "llvmpipe\x1b[31m",
            "llvmpipe (LLVM 19.1.7, 0 bits)",
            "llvmpipe (LLVM , 256 bits)",
            "llvmpipe (LLVM 19..1, 256 bits)",
            "llvmpipe ",
        ):
            with self.subTest(device=device):
                validated, reason = self.wrapper.validate_child(
                    0, _s27_output(device)
                )
                self.assertIsNone(validated)
                self.assertEqual(
                    reason, ("validate", "DEVICE_MISMATCH", None)
                )

    def test_rejects_malformed_s26_device_row(self):
        for device in (MALFORMED_DEVICE, "llvmpipe /tmp/x",
                       "llvmpipe\\sentinel", "llvmpipe\x01"):
            with self.subTest(device=device):
                output = _s27_output().replace(
                    'S26 device="%s"' % VALID_MESA_DEVICE,
                    'S26 device="%s"' % device,
                )
                validated, reason = self.wrapper.validate_child(0, output)
                self.assertIsNone(validated)
                self.assertEqual(
                    reason, ("validate", "DEVICE_MISMATCH", None)
                )


if __name__ == "__main__":
    unittest.main()
