# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Registration control for the CUDA multigeometry CTest tool handoff.

The native test resolves FFmpeg/ffprobe from HYPERCINE_FFMPEG_EXECUTABLE and
HYPERCINE_FFPROBE_EXECUTABLE. A configured build must register those two paths
with the test so a plain CTest run needs no shell overrides. This portable
contract builds a minimal CMake project from the actual registration blocks and
checks the generated CTest JSON. It uses no CUDA toolkit or GPU.
"""
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_NAME = "cuda_filmscan3_multigeometry_sequence"
FFMPEG_ENV = "HYPERCINE_FFMPEG_EXECUTABLE"
FFPROBE_ENV = "HYPERCINE_FFPROBE_EXECUTABLE"
FFMPEG_VALUE = "configured-ffmpeg-tool"
FFPROBE_VALUE = "configured-ffprobe-tool"


def _source():
    return (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")


def _set_tests_properties_calls(source):
    """Return (start, end, text) for each call naming the CUDA test."""
    calls = []
    for match in re.finditer(r"set_tests_properties\s*\(", source):
        open_index = source.find("(", match.start())
        depth = 0
        quote = None
        index = open_index
        while index < len(source):
            character = source[index]
            if quote is not None:
                if character == quote:
                    quote = None
            elif character in ('"', "'"):
                quote = character
            elif character == "#":
                newline = source.find("\n", index)
                index = len(source) if newline < 0 else newline
                continue
            elif character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0:
                    text = source[match.start():index + 1]
                    if re.search(r"\b" + re.escape(TEST_NAME) + r"\b", text):
                        calls.append((match.start(), index + 1, text))
                    break
            index += 1
    return calls


def _line_starts(lines):
    starts = []
    offset = 0
    for line in lines:
        starts.append(offset)
        offset += len(line)
    return starts


def _find_enclosing_if(source, offset):
    lines = source.splitlines(keepends=True)
    starts = _line_starts(lines)
    current = 0
    for index, start in enumerate(starts):
        if start <= offset:
            current = index
        else:
            break
    depth = 0
    start_index = None
    for index in range(current, -1, -1):
        stripped = lines[index].lstrip()
        if re.match(r"endif\s*\(", stripped):
            depth += 1
        elif re.match(r"if\s*\(", stripped):
            if depth == 0:
                start_index = index
                break
            depth -= 1
    if start_index is None:
        return None, None, None
    depth = 0
    for index in range(start_index, len(lines)):
        stripped = lines[index].lstrip()
        if re.match(r"if\s*\(", stripped):
            depth += 1
        elif re.match(r"endif\s*\(", stripped):
            depth -= 1
            if depth == 0:
                return "".join(lines[start_index:index + 1]), starts[start_index], offset
    return None, None, None


def _extract_registration(source):
    calls = _set_tests_properties_calls(source)
    initial = [call[2] for call in calls if "ENVIRONMENT" not in call[2]]
    binding = next((call for call in calls if "ENVIRONMENT" in call[2]), None)
    if binding is None:
        return initial, "", None, None
    block, block_start, block_end = _find_enclosing_if(source, binding[0])
    if block is None:
        block, block_start, block_end = binding[2], binding[0], binding[1]
    return initial, block, block_start, block_end


def _synthetic_project(initial_calls, binding_block):
    if not initial_calls:
        raise AssertionError("initial CUDA multigeometry registration missing from CMakeLists.txt")
    initial = "\n  ".join(initial_calls)
    return (
        'cmake_minimum_required(VERSION 3.25)\n'
        'project(CudaMultigeometryToolsRegistration NONE)\n'
        'enable_testing()\n'
        'if(DEFINE_TARGET)\n'
        '  add_executable(test_cuda_multigeometry IMPORTED)\n'
        '  set_target_properties(test_cuda_multigeometry PROPERTIES\n'
        '    IMPORTED_LOCATION "${CMAKE_CURRENT_SOURCE_DIR}/test_cuda_multigeometry")\n'
        'endif()\n'
        'if(REGISTER_TEST)\n'
        '  add_test(NAME ' + TEST_NAME + ' COMMAND test_cuda_multigeometry --gpu-required)\n'
        '  ' + initial + '\n'
        'endif()\n'
        'if(HYPERCINE_FFMPEG_EXECUTABLE AND HYPERCINE_FFPROBE_EXECUTABLE)\n'
        + binding_block +
        '\nendif()\n'
    )


class CudaMultigeometryToolsRegistrationTests(unittest.TestCase):
    def configure(self, root, tools, register_test=True, define_target=True,
                  reject_semicolon=False):
        source = _source()
        initial, binding_block, _, _ = _extract_registration(source)
        project = root / "project"
        build = root / "build"
        project.mkdir()
        (project / "CMakeLists.txt").write_text(
            _synthetic_project(initial, binding_block), encoding="utf-8")
        command = [
            "cmake", "-S", str(project), "-B", str(build),
            "-DREGISTER_TEST=" + ("ON" if register_test else "OFF"),
            "-DDEFINE_TARGET=" + ("ON" if define_target else "OFF"),
            "-DHYPERCINE_FFMPEG_EXECUTABLE=" + tools[0],
            "-DHYPERCINE_FFPROBE_EXECUTABLE=" + tools[1],
        ]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
        if reject_semicolon:
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("CUDA multigeometry tool paths cannot contain semicolons",
                          " ".join(completed.stderr.split()))
            self.assertNotIn("private-sentinel", completed.stderr)
            return
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return subprocess.check_output(
            ["ctest", "--test-dir", str(build), "-C", "Release", "--show-only=json-v1"],
            text=True, timeout=30)

    def registration_properties(self, document):
        rows = [row for row in json.loads(document)["tests"] if row["name"] == TEST_NAME]
        self.assertEqual(len(rows), 1, "expected exactly one registration")
        return {prop["name"]: prop.get("value") for prop in rows[0]["properties"]}

    def test_configured_tools_are_exported_to_registration(self):
        with tempfile.TemporaryDirectory(prefix="cuda-tools-registration-") as temporary:
            document = self.configure(Path(temporary), (FFMPEG_VALUE, FFPROBE_VALUE))
        properties = self.registration_properties(document)
        environment = properties.get("ENVIRONMENT")
        self.assertIsNotNone(
            environment,
            "registration has no ENVIRONMENT; configured FFmpeg/ffprobe paths are not passed")
        self.assertCountEqual(environment, [
            FFMPEG_ENV + "=" + FFMPEG_VALUE,
            FFPROBE_ENV + "=" + FFPROBE_VALUE,
        ])
        self.assertEqual(set(properties.get("LABELS", [])), {"cuda", "gpu-required"})
        self.assertEqual(properties.get("TIMEOUT"), 1800.0)
        for forbidden in ("SKIP_RETURN_CODE", "SKIP_REGULAR_EXPRESSION",
                          "PASS_REGULAR_EXPRESSION", "WILL_FAIL", "DISABLED"):
            self.assertNotIn(forbidden, properties)

    def test_spaces_survive_in_both_paths(self):
        tools = ("media tools/ffmpeg", "other tools/ffprobe")
        with tempfile.TemporaryDirectory(prefix="cuda-tools-spaces-") as temporary:
            document = self.configure(Path(temporary), tools)
        self.assertCountEqual(self.registration_properties(document)["ENVIRONMENT"], [
            FFMPEG_ENV + "=" + tools[0], FFPROBE_ENV + "=" + tools[1]])

    def test_semicolon_in_either_path_is_rejected_without_printing_it(self):
        for tools in (("private-sentinel;sub/ffmpeg", FFPROBE_VALUE),
                      (FFMPEG_VALUE, "private-sentinel;sub/ffprobe")):
            with self.subTest(tools=tools), \
                    tempfile.TemporaryDirectory(prefix="cuda-tools-list-") as temporary:
                self.configure(Path(temporary), tools, reject_semicolon=True)

    def test_one_tool_does_not_export_a_partial_environment(self):
        for tools in ((FFMPEG_VALUE, ""), ("", FFPROBE_VALUE)):
            with self.subTest(tools=tools), \
                    tempfile.TemporaryDirectory(prefix="cuda-tools-partial-") as temporary:
                document = self.configure(Path(temporary), tools)
                self.assertNotIn("ENVIRONMENT", self.registration_properties(document))

    def test_registration_is_guarded_when_cuda_is_off(self):
        source = _source()
        _, binding_block, _, _ = _extract_registration(source)
        self.assertTrue(binding_block, "CUDA tool binding block missing from CMakeLists.txt")
        for define_target in (False, True):
            with self.subTest(define_target=define_target), \
                    tempfile.TemporaryDirectory(prefix="cuda-tools-guard-") as temporary:
                document = self.configure(Path(temporary), (FFMPEG_VALUE, FFPROBE_VALUE),
                                          register_test=False, define_target=define_target)
                self.assertEqual(json.loads(document)["tests"], [])

    def test_absent_tools_leave_registration_without_environment(self):
        with tempfile.TemporaryDirectory(prefix="cuda-tools-absent-") as temporary:
            document = self.configure(Path(temporary), ("", ""))
        properties = self.registration_properties(document)
        self.assertNotIn("ENVIRONMENT", properties)
        self.assertEqual(set(properties.get("LABELS", [])), {"cuda", "gpu-required"})
        self.assertEqual(properties.get("TIMEOUT"), 1800.0)

    def test_binding_stays_in_two_tools_branch_after_tool_discovery(self):
        source = _source()
        _, _, start, _ = _extract_registration(source)
        self.assertIsNotNone(start, "CUDA tool binding block missing from CMakeLists.txt")
        branch = re.search(
            r"if\(HYPERCINE_FFMPEG_EXECUTABLE AND HYPERCINE_FFPROBE_EXECUTABLE\)", source)
        self.assertIsNotNone(branch, "two-tools branch missing from CMakeLists.txt")
        block, branch_start, _ = _find_enclosing_if(source, branch.start())
        self.assertIsNotNone(block)
        self.assertLessEqual(branch_start, start)
        self.assertLess(start, branch_start + len(block))
        ffmpeg_find = source.find("find_program(HYPERCINE_FFMPEG_EXECUTABLE")
        ffprobe_find = source.find("find_program(HYPERCINE_FFPROBE_EXECUTABLE")
        self.assertGreaterEqual(ffmpeg_find, 0)
        self.assertGreaterEqual(ffprobe_find, 0)
        self.assertLess(ffmpeg_find, start)
        self.assertLess(ffprobe_find, start)


if __name__ == "__main__":
    unittest.main()
