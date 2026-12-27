#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Synthetic controls for the SDK-free CUDA compile/inventory gate.

No CUDA toolkit or GPU is used. Each missing/substituted registration is tested
individually, and a real CTest show-only invocation checks the JSON contract.
"""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import check_cuda_standalone_inventory as gate


TARGETS = (
    ('encoder_cuda_session_packets', 'test_encoder_cuda_session', 1800),
    ('encoder_cuda_native_planes', 'test_encoder_cuda_native_planes', 300),
    ('encoder_cuda_profile_matrix', 'test_encoder_cuda_profile_matrix', 1800),
)


class StandaloneInventoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='cuda-inventory-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.build = self.root / 'build'
        (self.source / 'tests').mkdir(parents=True)
        self.build.mkdir()
        self.inventory = self.build / 'inventory.json'
        self.cache = {
            'CMAKE_BUILD_TYPE': 'Release',
            'CMAKE_EXPORT_COMPILE_COMMANDS': 'ON',
            'CMAKE_HOME_DIRECTORY': str(self.source),
            'HYPERCINE_BUILD_STANDALONE': 'ON',
            'HYPERCINE_BUILD_UPSTREAM': 'OFF',
            'HYPERCINE_ENABLE_CUDA': 'ON',
            'HYPERCINE_BUILD_TESTS': 'ON',
            'HYPERCINE_BUILD_BENCHMARKS': 'OFF',
        }
        self.commands = []
        self.document = {'kind': 'ctestInfo', 'version': {'major': 1, 'minor': 0},
                         'tests': []}
        for name, target, timeout in TARGETS:
            binary = self.build / target
            binary.write_text('#!/bin/sh\nexit 37\n', encoding='utf-8')
            binary.chmod(0o755)
            source = self.source / 'tests' / (target + '.cpp')
            source.write_text('// Synthetic compile-inventory fixture.\n', encoding='utf-8')
            self.commands.append({
                'file': str(source), 'directory': str(self.build),
                'arguments': ['c++', '-c', str(source), '-o',
                              'CMakeFiles/' + target + '.dir/tests/' + target + '.cpp.o'],
            })
            self.document['tests'].append({
                'name': name, 'command': [str(binary)],
                'properties': [
                    {'name': 'LABELS', 'value': ['cuda', 'encoder', 'gpu-required']},
                    {'name': 'RUN_SERIAL', 'value': True},
                    {'name': 'TIMEOUT', 'value': float(timeout)},
                ],
            })
        # These are the production CUDA translation units in the SDK-free
        # library. Test executables alone must not disguise a CPU-only build.
        for name in ('filmscan3_cuda_frontend.cpp', 'wavelet_cuda_reference.cu',
                     'wavelet_cuda_optimized.cu', 'wavelet_cuda_api.cu'):
            source = self.source / 'src' / 'cuda' / name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text('// Synthetic CUDA source inventory.\n', encoding='utf-8')
            self.commands.append({
                'file': str(source), 'directory': str(self.build),
                'arguments': ['nvcc', '-c', str(source), '-o',
                              'CMakeFiles/hypercine_standalone.dir/src/cuda/' + name + '.o'],
            })

    def write_fixture(self):
        (self.build / 'CMakeCache.txt').write_text(
            ''.join(key + ':STRING=' + value + '\n' for key, value in self.cache.items()),
            encoding='utf-8')
        (self.build / 'compile_commands.json').write_text(
            json.dumps(self.commands), encoding='utf-8')
        self.inventory.write_text(json.dumps(self.document), encoding='utf-8')

    def run_gate(self):
        self.write_fixture()
        return gate.check_inventory(self.build, self.inventory, self.source)

    def test_complete_inventory_passes_without_executing_binaries(self):
        result = self.run_gate()
        self.assertEqual(result['status'], 'COMPILE_INVENTORY_PASS')
        self.assertEqual(result['gpu_execution'], 'NOT_RUN')
        self.assertEqual(len(result['targets']), 3)
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertTrue(all(len(item['binary_sha256']) == 64 for item in result['targets']))

    def test_each_removed_registration_fails_while_binary_exists(self):
        original = copy.deepcopy(self.document)
        for name, target, _ in TARGETS:
            with self.subTest(test=name):
                self.document = copy.deepcopy(original)
                self.document['tests'] = [r for r in self.document['tests'] if r['name'] != name]
                self.assertTrue((self.build / target).is_file())
                with self.assertRaisesRegex(ValueError, 'missing.*registration'):
                    self.run_gate()

    def test_each_substituted_command_fails(self):
        for row in self.document['tests']:
            original = row['command']
            for replacement in ([sys.executable, '-c', 'pass'],
                                [str(self.build / 'test_encoder_cpu_session')],
                                original + ['--no-fault-injection']):
                with self.subTest(test=row['name'], replacement=replacement):
                    row['command'] = replacement
                    with self.assertRaisesRegex(ValueError, 'CTest command'):
                        self.run_gate()
            row['command'] = original

    def test_each_unbuilt_target_fails(self):
        for _, target, _ in TARGETS:
            with self.subTest(target=target):
                binary = self.build / target
                moved = binary.with_suffix('.saved')
                binary.rename(moved)
                with self.assertRaisesRegex(ValueError, 'not built'):
                    self.run_gate()
                moved.rename(binary)

    def test_each_missing_compilation_fails_even_with_binary_and_registration(self):
        original = copy.deepcopy(self.commands)
        for index in range(len(original)):
            with self.subTest(source=original[index]['file']):
                self.commands = [entry for i, entry in enumerate(original) if i != index]
                with self.assertRaisesRegex(ValueError, 'absent from compile database'):
                    self.run_gate()
        self.commands = original

    def test_each_source_bound_to_a_different_target_fails(self):
        for entry in self.commands:
            output = entry['arguments'][-1]
            entry['arguments'][-1] = 'CMakeFiles/another_target.dir/fake.o'
            with self.assertRaisesRegex(ValueError, 'another target'):
                self.run_gate()
            entry['arguments'][-1] = output

    def test_each_changed_source_fails(self):
        for entry in self.commands:
            original = entry['file']
            entry['file'] = str(self.source / 'tests' / 'unrelated.cpp')
            with self.assertRaisesRegex(ValueError, 'absent from compile database'):
                self.run_gate()
            entry['file'] = original

    def test_gpu_label_and_serial_are_required_on_every_test(self):
        for row in self.document['tests']:
            for index in (0, 1):
                original = copy.deepcopy(row['properties'][index])
                row['properties'][index]['value'] = ['encoder'] if index == 0 else False
                with self.assertRaises(ValueError):
                    self.run_gate()
                row['properties'][index] = original

    def test_each_skip_and_verdict_override_is_rejected(self):
        for row in self.document['tests']:
            for name in ('SKIP_RETURN_CODE', 'SKIP_REGULAR_EXPRESSION',
                         'PASS_REGULAR_EXPRESSION', 'WILL_FAIL', 'DISABLED'):
                row['properties'].append({'name': name, 'value': 77})
                with self.assertRaisesRegex(ValueError, 'skipping or changes'):
                    self.run_gate()
                row['properties'].pop()

    def test_missing_or_unbounded_timeout_fails(self):
        for row in self.document['tests']:
            original = row['properties'][-1]['value']
            for timeout in (None, 0, -1, True, '300', float('nan'), original + 1):
                row['properties'][-1]['value'] = timeout
                with self.assertRaisesRegex(ValueError, 'bounded runtime'):
                    self.run_gate()
            row['properties'][-1]['value'] = original

    def test_wrong_configurations_fail(self):
        for key in self.cache:
            original = self.cache[key]
            self.cache[key] = 'incorrect'
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.run_gate()
            self.cache[key] = original

    def test_missing_source_directory_fails_even_from_the_source_root(self):
        del self.cache['CMAKE_HOME_DIRECTORY']
        with patch('os.getcwd', return_value=str(self.source)):
            with self.assertRaisesRegex(ValueError, 'different source tree'):
                self.run_gate()

    def test_duplicate_registration_and_property_fail(self):
        self.document['tests'].append(copy.deepcopy(self.document['tests'][0]))
        with self.assertRaisesRegex(ValueError, 'duplicate CTest registration'):
            self.run_gate()
        self.document['tests'].pop()
        props = self.document['tests'][0]['properties']
        props.append(copy.deepcopy(props[0]))
        with self.assertRaisesRegex(ValueError, 'duplicate CTest property'):
            self.run_gate()

    def test_frozen_sdk_source_or_include_fails(self):
        original = self.commands[0]['file']
        self.commands[0]['file'] = str(self.source / 'upstream' / 'Codec' / 'source.c')
        with self.assertRaisesRegex(ValueError, 'frozen SDK source'):
            self.run_gate()
        self.commands[0]['file'] = original
        self.commands[0]['arguments'].append('-I' + str(self.source / 'upstream' / 'Common'))
        with self.assertRaisesRegex(ValueError, 'frozen SDK paths'):
            self.run_gate()

    def test_shell_compile_command_is_supported(self):
        import shlex
        for entry in self.commands:
            entry['command'] = ' '.join(shlex.quote(arg) for arg in entry.pop('arguments'))
        self.assertEqual(self.run_gate()['gpu_execution'], 'NOT_RUN')

    def test_oversized_document_and_binary_are_rejected(self):
        self.write_fixture()
        with patch.object(gate, 'MAX_DOCUMENT_BYTES', 8):
            with self.assertRaisesRegex(ValueError, 'document exceeds'):
                gate.check_inventory(self.build, self.inventory, self.source)
        with patch.object(gate, 'MAX_EXECUTABLE_BYTES', 8):
            with self.assertRaisesRegex(ValueError, 'executable exceeds'):
                gate.check_inventory(self.build, self.inventory, self.source)

    def test_actual_ctest_json_and_cli_do_not_execute_tests(self):
        self.write_fixture()
        ctest = shutil.which('ctest')
        self.assertIsNotNone(ctest, 'CTest is required for the inventory protocol control')
        definitions = []
        for name, target, timeout in TARGETS:
            definitions.extend([
                'add_test(' + name + ' "' + (self.build / target).as_posix() + '")',
                'set_tests_properties(' + name + ' PROPERTIES LABELS "cuda;encoder;gpu-required" '
                'RUN_SERIAL TRUE TIMEOUT ' + str(timeout) + ')',
            ])
        (self.build / 'CTestTestfile.cmake').write_text('\n'.join(definitions) + '\n', encoding='utf-8')
        result = subprocess.run([ctest, '--test-dir', str(self.build), '-C', 'Release',
                                 '--show-only=json-v1'], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.inventory.write_text(result.stdout, encoding='utf-8')
        self.assertEqual(gate.check_inventory(self.build, self.inventory, self.source)['gpu_execution'],
                         'NOT_RUN')
        (self.source / 'ci').mkdir()
        checker = self.source / 'ci' / 'check_cuda_standalone_inventory.py'
        shutil.copyfile(gate.__file__, checker)
        args = [sys.executable]
        if sys.flags.optimize:
            args.append('-O')
        args.extend([str(checker), '--build-dir', str(self.build), '--inventory', str(self.inventory)])
        result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'COMPILE_INVENTORY_PASS')
        self.assertNotIn(str(self.root), result.stdout)
        self.inventory.write_text('{invalid', encoding='utf-8')
        failed = subprocess.run(args, capture_output=True, text=True, timeout=30)
        self.assertEqual(failed.returncode, 1)
        self.assertNotIn(str(self.root), failed.stderr)


if __name__ == '__main__':
    unittest.main()
