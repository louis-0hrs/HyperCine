# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class QualityMode(unittest.TestCase):
    def configure(self, *options):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        result = subprocess.run(
            [
                'cmake', '-S', str(ROOT), '-B', temporary.name,
                '-DHYPERCINE_BUILD_QUALITY_STATE_ONLY=ON', *options,
            ],
            capture_output=True, text=True)
        return result, temporary.name

    def configure_opencl_mode(self, *options):
        # Disabling discovery proves the OpenCL path no longer requires the SDK.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        result = subprocess.run(
            [
                'cmake', '-S', str(ROOT), '-B', temporary.name,
                '-DHYPERCINE_BUILD_UPSTREAM=OFF',
                '-DHYPERCINE_BUILD_TESTS=OFF',
                '-DHYPERCINE_BUILD_BENCHMARKS=OFF',
                '-DCMAKE_DISABLE_FIND_PACKAGE_OpenCL=TRUE',
                *options,
            ],
            capture_output=True, text=True)
        return result, temporary.name

    def test_tests_off_registers_none(self):
        result, build = self.configure('-DHYPERCINE_BUILD_TESTS=OFF')
        self.assertEqual(result.returncode, 0, result.stderr)
        tests = json.loads(subprocess.check_output(
            ['ctest', '--test-dir', build, '--show-only=json-v1'], text=True))
        self.assertEqual(tests['tests'], [])

    def test_incompatible_requested_modes_fail_closed(self):
        for option in [
                'HYPERCINE_BUILD_STANDALONE', 'HYPERCINE_ENABLE_CUDA',
                'HYPERCINE_ENABLE_METAL', 'HYPERCINE_ENABLE_VULKAN',
                'HYPERCINE_ENABLE_OPENCL', 'HYPERCINE_REQUIRE_EXTERNAL_DECODE']:
            with self.subTest(option=option):
                result, _ = self.configure('-D' + option + '=ON')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Quality-state-only', result.stderr)

    def test_opencl_off_does_not_require_sdk(self):
        for options in ((), ('-DHYPERCINE_ENABLE_OPENCL=OFF',)):
            with self.subTest(options=options):
                result, build = self.configure_opencl_mode(
                    '-DHYPERCINE_BUILD_STANDALONE=ON', *options)
                self.assertEqual(result.returncode, 0, result.stderr)
                cache = (Path(build) / 'CMakeCache.txt').read_text(encoding='utf-8')
                self.assertIn('HYPERCINE_ENABLE_OPENCL:BOOL=OFF', cache)

    def test_opencl_on_configures_without_sdk(self):
        result, build = self.configure_opencl_mode(
            '-DHYPERCINE_BUILD_STANDALONE=ON', '-DHYPERCINE_ENABLE_OPENCL=ON')
        self.assertEqual(result.returncode, 0, result.stderr)
        cache = (Path(build) / 'CMakeCache.txt').read_text(encoding='utf-8')
        self.assertIn('HYPERCINE_ENABLE_OPENCL:BOOL=ON', cache)

    def test_opencl_refuses_quality_state_only(self):
        result, _ = self.configure_opencl_mode(
            '-DHYPERCINE_ENABLE_OPENCL=ON',
            '-DHYPERCINE_BUILD_QUALITY_STATE_ONLY=ON')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Quality-state-only', result.stderr)

    def test_opencl_refuses_task_graph_only(self):
        result, _ = self.configure_opencl_mode(
            '-DHYPERCINE_ENABLE_OPENCL=ON',
            '-DHYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Task graph only mode', result.stderr)

    def test_opencl_requires_standalone(self):
        result, _ = self.configure_opencl_mode('-DHYPERCINE_ENABLE_OPENCL=ON')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('OpenCL stage frontend requires', result.stderr)


if __name__ == '__main__':
    unittest.main()
