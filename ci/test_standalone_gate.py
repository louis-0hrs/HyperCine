# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Regression checks for false-green CI results, independent of a codec build."""
import copy
import fnmatch
import os
from pathlib import Path, PureWindowsPath, PurePosixPath
import re
import shutil
import sys
import tempfile
import hashlib
import json
import subprocess
import unittest
from unittest.mock import patch
if __package__:
    from . import check_required_command_fixture_sources as fixture_guard
    from . import check_required_command_sources as source_guard
    from . import run_standalone as runner
else:
    import check_required_command_fixture_sources as fixture_guard
    import check_required_command_sources as source_guard
    import run_standalone as runner

REQUIRED = runner.REQUIRED
registered_tests = runner.registered_tests
completed_tests = runner.completed_tests
required_tests = runner.required_tests
validate_architecture = runner.validate_architecture
invalidate_results = runner.invalidate_results
main = runner.main


class CompatibilityCommandTests(unittest.TestCase):
    def test_windows_path_separators_case_and_identity(self):
        root = PureWindowsPath('C:/Work/Project')
        python = 'C:/Python/python.exe'
        names = {
            'compat_qualification_matrix': [python, '-B', 'C:/Work/Project/tests/test_compat_qualification.py'],
            'compat_qualification_matrix_optimized': [python, '-B', '-O', 'C:/Work/Project/tests/test_compat_qualification.py'],
            'compat_qualification_committed_matrix': [python, '-B', 'C:/Work/Project/tools/compat_qualification.py',
                '--verify', 'C:/Work/Project/tests/compatibility/matrix.json', '--fixtures', 'C:/Work/Project/tests/fixtures'],
        }
        document = {'tests': [{'name': n, 'command': c[:]} for n, c in names.items()]}
        # Windows semantics are case-insensitive, and separators can differ.
        runner.validate_compat_commands(document, root, r'c:\python\PYTHON.EXE', PureWindowsPath)
        for index, position, value in ((0, 0, 'D:/Python/python.exe'),
                (0, 2, 'C:/Work/Other/tests/test_compat_qualification.py'),
                (1, 2, '-b'), (2, 3, '--VERIFY'),
                (2, 4, 'D:/Work/Project/tests/compatibility/matrix.json'),
                (2, 6, '/' + '/other/share/tests/fixtures')):
            with self.subTest(index=index, position=position):
                changed = {'tests': [{'name': t['name'], 'command': t['command'][:]} for t in document['tests']]}
                changed['tests'][index]['command'][position] = value
                with self.assertRaises(ValueError):
                    runner.validate_compat_commands(changed, root, python, PureWindowsPath)
        # POSIX retains case-sensitive identity and does not translate backslashes.
        self.assertNotEqual(PurePosixPath('/A/test'), PurePosixPath('/a/test'))
        self.assertNotEqual(PurePosixPath('/A/test'), PurePosixPath(r'/A\test'))

    def test_actual_command_contract_mutations(self):
        root = Path(__file__).resolve().parent.parent
        python = '/test/python'
        specs = {
            'compat_qualification_matrix': [python, '-B', str(root / 'tests/test_compat_qualification.py')],
            'compat_qualification_matrix_optimized': [python, '-B', '-O', str(root / 'tests/test_compat_qualification.py')],
            'compat_qualification_committed_matrix': [python, '-B', str(root / 'tools/compat_qualification.py'),
                '--verify', str(root / 'tests/compatibility/matrix.json'), '--fixtures', str(root / 'tests/fixtures')],
        }
        document = {'tests': [{'name': n, 'command': c[:]} for n, c in specs.items()]}
        runner.validate_compat_commands(document, root, python)
        for index, position in ((0, 1), (1, 2), (2, 2), (2, 3), (2, 4), (2, 5)):
            with self.subTest(index=index, position=position):
                changed = {'tests': [{'name': t['name'], 'command': t['command'][:]} for t in document['tests']]}
                changed['tests'][index]['command'][position] = 'incorrect'
                with self.assertRaises(ValueError):
                    runner.validate_compat_commands(changed, root, python)
        for item in document['tests']:
            with self.subTest(missing=item['name']), self.assertRaises(ValueError):
                runner.validate_compat_commands({'tests': [t for t in document['tests'] if t is not item]}, root, python)


class Vc5CommandBindingTests(unittest.TestCase):
    def platforms(self):
        return (
            (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python',
             PurePosixPath('/Work/Build')),
            (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe',
             PureWindowsPath(r'C:\Work\Build')),
        )

    @staticmethod
    def vc5_document(root, python, encoder):
        def command(filename, optimized, *extra):
            return ([python, '-B'] + (['-O'] if optimized else [])
                    + [str(root / 'tests' / filename)] + list(extra))
        specs = {
            'test_vc5_inspect': (command('test_vc5_inspect.py', False), 30),
            'test_vc5_inspect_optimized': (command('test_vc5_inspect.py', True), 30),
            'test_vc5_inspect_mutations': (command('test_vc5_inspect_mutations.py', False), 30),
            'test_vc5_inspect_mutations_optimized': (command('test_vc5_inspect_mutations.py', True), 30),
            'test_vc5_synthetic_ledger': (command('test_vc5_synthetic_ledger.py', False), 120),
            'test_vc5_synthetic_ledger_optimized': (command('test_vc5_synthetic_ledger.py', True), 120),
            'test_vc5_artifact_scan': (command('test_vc5_artifact_scan.py', False), 30),
            'test_vc5_artifact_scan_optimized': (command('test_vc5_artifact_scan.py', True), 30),
            'test_vc5_artifact_scan_mutations': (command('test_vc5_artifact_scan_mutations.py', False), 45),
            'test_vc5_artifact_scan_mutations_optimized': (command('test_vc5_artifact_scan_mutations.py', True), 45),
            'test_vc5_artifact_scan_encoder': (command('test_vc5_artifact_scan_encoder.py', False, str(encoder)), 30),
            'test_vc5_artifact_scan_encoder_optimized': (command('test_vc5_artifact_scan_encoder.py', True, str(encoder)), 30),
        }
        return {'tests': [{'name': name, 'command': line,
                           'properties': [{'name': 'LABELS',
                                           'value': ['validation', 'vc5-structure']},
                                          {'name': 'TIMEOUT', 'value': float(timeout)}]}
                          for name, (line, timeout) in specs.items()]}

    def test_vc5_commands_and_properties_are_bound(self):
        for path_class, root, python, build in self.platforms():
            name = 'hypercine_encode_smoke.exe' if path_class is PureWindowsPath else 'hypercine_encode_smoke'
            encoder = path_class(build) / name
            with self.subTest(path_class=path_class.__name__):
                document = self.vc5_document(root, python, encoder)
                # An unrelated CTest entry must not matter to the VC-5 binding.
                document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
                runner.validate_vc5_commands(document, root, python, build, path_class)
                # Windows identity ignores case and separators; POSIX keeps both.
                if path_class is PureWindowsPath:
                    runner.validate_vc5_commands(document, r'c:\work\PROJECT',
                        r'c:\python\PYTHON.EXE', r'c:\work\build', path_class)
                else:
                    with self.assertRaises(ValueError):
                        runner.validate_vc5_commands(document, PurePosixPath('/work/project'),
                                                     python, build, path_class)

    def test_vc5_command_binding_mutations_are_rejected(self):
        for path_class, root, python, build in self.platforms():
            name = 'hypercine_encode_smoke.exe' if path_class is PureWindowsPath else 'hypercine_encode_smoke'
            encoder = path_class(build) / name
            document = self.vc5_document(root, python, encoder)
            for index, test in enumerate(document['tests']):
                entry_name = test['name']
                optimized = entry_name.endswith('_optimized')
                encoder_entry = entry_name.startswith('test_vc5_artifact_scan_encoder')
                file_position = 3 if optimized else 2
                option_positions = (1, 2) if optimized else (1,)

                def check(label, mutate):
                    changed = copy.deepcopy(document)
                    mutate(changed['tests'])
                    with self.subTest(name=entry_name, label=label), \
                         self.assertRaisesRegex(ValueError, entry_name):
                        runner.validate_vc5_commands(changed, root, python, build, path_class)

                for position in option_positions:
                    def wrong_option(tests, position=position):
                        token = tests[index]['command'][position]
                        tests[index]['command'][position] = '-O' if token == '-B' else '-B'
                    check('option', wrong_option)
                check('file', lambda tests: tests[index]['command'].__setitem__(
                    file_position, str(path_class(tests[index]['command'][file_position]).with_name('test_wrong.py'))))
                for labels in (['validation'], ['validation', 'unknown-label'],
                               ['validation', 'vc5-structure', 'extra']):
                    check('label', lambda tests, labels=labels: tests[index]['properties'][0].__setitem__('value', labels))
                timeout = test['properties'][1]['value']
                check('timeout-int', lambda tests: tests[index]['properties'][1].__setitem__('value', int(timeout) + 1))
                check('timeout-float', lambda tests: tests[index]['properties'][1].__setitem__('value', timeout + 0.5))
                if encoder_entry:
                    target = path_class(test['command'][-1])
                    check('encoder-name', lambda tests: tests[index]['command'].__setitem__(
                        len(tests[index]['command']) - 1, str(target.with_name('other' + target.suffix))))
                    check('encoder-directory', lambda tests: tests[index]['command'].__setitem__(
                        len(tests[index]['command']) - 1,
                        str(target.parent.parent / 'Other' / target.name)))
                check('duplicate', lambda tests: tests.append(copy.deepcopy(tests[index])))
                check('missing', lambda tests: tests.pop(index))

    def test_runner_calls_vc5_binding_before_ctest(self):
        source = (Path(__file__).resolve().parent / 'run_standalone.py').read_text()
        call = source.index('validate_vc5_commands(document, Path')
        line = source[call:source.index('\n', call)]
        self.assertIn("cache['_Python3_EXECUTABLE'], build)", line)
        self.assertLess(call, source.index("(build / 'registered-tests.json').write_text"))
        self.assertLess(call, source.index('ctest_execution_command(ctest, parallel_jobs, junit)'))


class Vc5NameInventoryTests(unittest.TestCase):
    @staticmethod
    def document_and_encoder(path_class, root, python, build):
        name = 'hypercine_encode_smoke.exe' if path_class is PureWindowsPath else 'hypercine_encode_smoke'
        encoder = path_class(build) / name
        return Vc5CommandBindingTests.vc5_document(root, python, encoder)

    def test_thirteenth_vc5_registration_is_refused(self):
        for path_class, root, python, build in Vc5CommandBindingTests().platforms():
            document = self.document_and_encoder(path_class, root, python, build)
            for extra in ('test_vc5_extra', 'test_vc5_artifact_scan_extra',
                          'test_vc5_artifact_scan_encoder_extra'):
                changed = copy.deepcopy(document)
                changed['tests'].append({'name': extra, 'command': ['true']})
                with self.subTest(path_class=path_class.__name__, extra=extra), \
                     self.assertRaisesRegex(ValueError,
                                            r'^unexpected VC-5 CTest registration: ' + extra + r'$'):
                    runner.validate_vc5_commands(changed, root, python, build, path_class)
            missing = copy.deepcopy(document)
            missing['tests'] = [test for test in missing['tests']
                                if test['name'] != 'test_vc5_inspect']
            with self.subTest(path_class=path_class.__name__, missing='test_vc5_inspect'), \
                 self.assertRaisesRegex(ValueError,
                                        r'^missing/duplicate VC-5 CTest registration: test_vc5_inspect$'):
                runner.validate_vc5_commands(missing, root, python, build, path_class)

    def test_unrelated_extra_ctest_is_still_allowed(self):
        for path_class, root, python, build in Vc5CommandBindingTests().platforms():
            document = self.document_and_encoder(path_class, root, python, build)
            document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
            with self.subTest(path_class=path_class.__name__):
                runner.validate_vc5_commands(document, root, python, build, path_class)


class Vc5InventoryTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    @staticmethod
    def vc5_document(root):
        encoder = root / 'build' / 'hypercine_encode_smoke'
        return Vc5CommandBindingTests.vc5_document(root, '/test/python', encoder)

    def source_copy(self, temp):
        source = Path(temp) / 'source'
        for entry in runner.vc5_inventory_entries(self.root, 'cmake'):
            relative = Path(entry).relative_to(self.root)
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / relative, target)
        guard = source / 'cmake' / 'vc5_contract_inventory.cmake'
        guard.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.root / 'cmake' / 'vc5_contract_inventory.cmake', guard)
        return source

    def test_command_closure_equals_inventory(self):
        document = self.vc5_document(self.root)
        test_files = runner.vc5_command_test_files(document, self.root)
        closure = runner.vc5_contract_closure(test_files, self.root)
        inventory = set(runner.vc5_inventory_entries(self.root, 'cmake'))
        self.assertEqual(len(test_files), 6)
        self.assertTrue(test_files <= inventory)
        self.assertTrue(all(Path(path).parent == self.root / 'tests' for path in test_files))
        self.assertEqual(len(closure), 9)
        self.assertEqual(closure, inventory)
        runner.validate_vc5_inventory(document, self.root, 'cmake')

    def test_inventory_entry_removed_or_added_refused(self):
        names = [Path(entry).relative_to(self.root).as_posix()
                 for entry in runner.vc5_inventory_entries(self.root, 'cmake')]
        self.assertEqual(len(names), 9)
        cases = [(name, 'removed') for name in names]
        cases += [('tests/test_vc5_extra.py', 'added'),
                  ('tests/test_vc5_unknown.py', 'unknown')]
        for name, label in cases:
            with self.subTest(name=name, label=label), tempfile.TemporaryDirectory() as temp:
                source = self.source_copy(temp)
                guard = source / 'cmake' / 'vc5_contract_inventory.cmake'
                text = guard.read_text(encoding='utf-8')
                if label == 'removed':
                    self.assertEqual(text.count(name), 1)
                    changed = text.replace(name, ' ')
                else:
                    changed = text.replace('set(HYPERCINE_VC5_CONTRACT_FILES',
                                           'set(HYPERCINE_VC5_CONTRACT_FILES ' + name, 1)
                guard.write_text(changed, encoding='utf-8')
                document = self.vc5_document(source)
                with self.assertRaisesRegex(ValueError, name.replace('.', r'\.')):
                    runner.validate_vc5_inventory(document, source, 'cmake')

    def test_command_pointing_at_uninventoried_test_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            source = self.source_copy(temp)
            document = self.vc5_document(source)
            target = document['tests'][0]
            self.assertEqual(target['name'], 'test_vc5_inspect')
            target['command'][2] = str(source / 'tests' / 'test_vc5_extra.py')
            with self.assertRaisesRegex(ValueError, 'tests/test_vc5_extra.py'):
                runner.validate_vc5_inventory(document, source, 'cmake')

    def test_inventory_comes_from_single_cmake_source(self):
        ledger = (self.root / 'tests' / 'test_vc5_synthetic_ledger.py').read_text(encoding='utf-8')
        self.assertNotIn('guarded_files', ledger)
        self.assertIn('vc5_inventory_entries', ledger)
        for name in ('tests/test_vc5_inspect.py', 'tests/test_vc5_inspect_mutations.py',
                     'tests/test_vc5_artifact_scan.py',
                     'tests/test_vc5_artifact_scan_mutations.py',
                     'tests/test_vc5_artifact_scan_encoder.py'):
            self.assertNotIn(name, ledger, name)
        first = runner.vc5_inventory_entries(self.root, 'cmake')
        second = runner.vc5_inventory_entries(self.root, 'cmake')
        self.assertEqual(len(first), 9)
        self.assertEqual(first, second)


class GateSelfBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    @staticmethod
    def gate_document(path_class, root, python):
        return {'tests': [{
            'name': 'standalone_gate_guardrails',
            'command': [str(python), '-B',
                        str(path_class(root) / 'ci' / 'test_standalone_gate.py')],
            'properties': [{'name': 'LABELS', 'value': ['validation', 'gate-integrity']},
                           {'name': 'TIMEOUT', 'value': 180}]}]}

    def test_gate_guardrails_command_and_properties_are_bound(self):
        name = 'standalone_gate_guardrails'
        for path_class, root, python in (
                (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python'),
                (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe')):
            with self.subTest(path_class=path_class.__name__):
                document = self.gate_document(path_class, root, python)
                document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
                runner.validate_gate_guardrails(document, root, python, path_class)
                if path_class is PureWindowsPath:
                    runner.validate_gate_guardrails(document, r'c:\work\PROJECT',
                                                   r'c:\python\PYTHON.EXE', path_class)
                else:
                    with self.assertRaises(ValueError):
                        runner.validate_gate_guardrails(document, PurePosixPath('/work/project'),
                                                       python, path_class)
                mutations = {
                    'option': lambda tests: tests[0]['command'].__setitem__(1, '-O'),
                    'file': lambda tests: tests[0]['command'].__setitem__(
                        2, str(path_class(root) / 'ci' / 'test_other.py')),
                    'labels-missing': lambda tests: tests[0]['properties'][0].__setitem__(
                        'value', ['validation']),
                    'labels-extra': lambda tests: tests[0]['properties'][0].__setitem__(
                        'value', ['validation', 'gate-integrity', 'extra']),
                    'labels-unknown': lambda tests: tests[0]['properties'][0].__setitem__(
                        'value', ['validation', 'unknown-label']),
                    'timeout-int': lambda tests: tests[0]['properties'][1].__setitem__('value', 181),
                    'timeout-float': lambda tests: tests[0]['properties'][1].__setitem__('value', 180.5),
                    'duplicate': lambda tests: tests.append(copy.deepcopy(tests[0])),
                    'missing': lambda tests: tests.pop(0),
                }
                for label, mutate in mutations.items():
                    changed = copy.deepcopy(document)
                    mutate(changed['tests'])
                    with self.subTest(path_class=path_class.__name__, label=label), \
                         self.assertRaisesRegex(ValueError, name):
                        runner.validate_gate_guardrails(changed, root, python, path_class)

    def test_gate_source_presence_guard_is_fail_closed(self):
        runner_source = (Path(__file__).resolve().parent / 'run_standalone.py').read_text(encoding='utf-8')
        call = runner_source.index('validate_gate_guardrails(document, Path')
        line = runner_source[call:runner_source.index('\n', call)]
        self.assertIn("cache['_Python3_EXECUTABLE'])", line)
        self.assertLess(runner_source.index('validate_vc5_commands(document, Path'), call)
        self.assertLess(runner_source.index('validate_vc5_inventory(document, Path'), call)
        self.assertLess(call, runner_source.index("(build / 'registered-tests.json').write_text"))
        self.assertLess(call, runner_source.index('ctest_execution_command(ctest, parallel_jobs, junit)'))
        cmake = (self.root / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertEqual(cmake.count('add_test(NAME standalone_gate_guardrails '), 1)
        registration = cmake.split('add_test(NAME standalone_gate_guardrails', 1)[1]
        registration = registration.split('set_tests_properties(standalone_gate_guardrails', 1)[0]
        self.assertIn('COMMAND "${Python3_EXECUTABLE}" -B', registration)
        self.assertIn('"${CMAKE_CURRENT_SOURCE_DIR}/ci/test_standalone_gate.py"', registration)
        properties = cmake.split('set_tests_properties(standalone_gate_guardrails', 1)[1].split(')', 1)[0]
        self.assertIn('LABELS "validation;gate-integrity"', properties)
        self.assertIn('TIMEOUT 180', properties)
        guard = cmake.split('# Issue #303 S9:', 1)[1].split('add_test(NAME standalone_gate_guardrails', 1)[0]
        for filename in ('ci/run_standalone.py', 'ci/test_standalone_gate.py'):
            self.assertIn('"${PROJECT_SOURCE_DIR}/' + filename + '"', guard)
        self.assertIn('if(NOT EXISTS "${guard_file}" OR IS_DIRECTORY "${guard_file}")', guard)
        self.assertIn('message(FATAL_ERROR "Required standalone gate source missing: ${guard_file}")', guard)


class UpstreamVerifierGuardTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    def test_upstream_verifier_source_guard_is_fail_closed(self):
        cmake = (self.root / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertEqual(len(re.findall(r'add_test\(NAME upstream_immutable\s', cmake)), 1)
        self.assertEqual(cmake.count('add_test(NAME upstream_immutable_guardrails'), 1)
        registration = cmake.split('add_test(NAME upstream_immutable', 1)[1]
        registration = registration.split('add_test(NAME upstream_immutable_guardrails', 1)[0]
        self.assertIn('COMMAND "${Python3_EXECUTABLE}" -B', registration)
        self.assertIn('"${PROJECT_SOURCE_DIR}/ci/check_upstream_immutable.py"', registration)
        guardrails = cmake.split('add_test(NAME upstream_immutable_guardrails', 1)[1]
        guardrails = guardrails.split('set_tests_properties(upstream_immutable', 1)[0]
        self.assertIn('COMMAND "${Python3_EXECUTABLE}" -B', guardrails)
        self.assertIn('"${PROJECT_SOURCE_DIR}/ci/test_upstream_immutable.py"', guardrails)
        properties = cmake.split('set_tests_properties(upstream_immutable upstream_immutable_guardrails', 1)[1]
        properties = properties.split(')', 1)[0]
        self.assertIn('LABELS "validation;reference-oracle"', properties)
        self.assertIn('TIMEOUT 120', properties)
        guard = cmake.split('# Issue #303 S11:', 1)[1].split('add_test(NAME rgb444_packet_probe', 1)[0]
        for filename in ('ci/check_upstream_immutable.py', 'ci/test_upstream_immutable.py'):
            self.assertIn('"${PROJECT_SOURCE_DIR}/' + filename + '"', guard)
        self.assertIn('if(NOT EXISTS "${guard_file}" OR IS_DIRECTORY "${guard_file}")', guard)
        self.assertIn('message(FATAL_ERROR "Required standalone upstream verifier source missing: ${guard_file}")', guard)
        self.assertNotIn('add_test(', guard)
        runner_source = (Path(__file__).resolve().parent / 'run_standalone.py').read_text(encoding='utf-8')
        self.assertIn('from .check_upstream_immutable import verify_upstream', runner_source)
        self.assertIn('from check_upstream_immutable import verify_upstream', runner_source)
        for name in ('upstream_immutable', 'upstream_immutable_guardrails'):
            self.assertIn(name, REQUIRED)


class RequiredCommandSourceGuardTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent
    legacy_guarded_sources = frozenset((
        'ci/check_upstream_immutable.py',
        'ci/test_upstream_immutable.py',
        'docs/validation/metal-packet-capture-381-20261118.json',
        'tests/test_ffmpeg_oracle_qualification.py',
        'tests/test_metal_packet_capture.py',
        'tools/metal_packet_capture.py',
    ))
    representative_sources = (
        'ci/test_cuda_host_compiler.py',
        'tests/test_media_asic_boundary.py',
        'tests/test_media_surface_include_boundary.py',
        'tests/test_measurement_artifact_contract.py',
        'docs/validation/extreme-geometry-c0.json',
        'tests/fixtures/macos-filmscan3/manifest.json',
        'tests/test_cuda_output_dir_platform.py',
    )

    def test_required_command_source_paths_are_complete(self):
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 166)
        paths = source_guard.required_command_source_paths(runner.REQUIRED_COMMAND_SPECS)
        self.assertEqual(len(paths), 71)
        self.assertEqual(len(set(paths)), 71)
        self.assertEqual(paths, tuple(sorted(paths)))
        self.assertEqual(sum(path.endswith('.py') for path in paths), 66)
        self.assertEqual(sum(path.endswith('.json') for path in paths), 5)
        self.assertNotIn('..', paths)
        self.assertFalse(any(Path(path).is_absolute() or '\\' in path for path in paths))
        self.assertIn('tests/test_media_asic_boundary.py', paths)
        self.assertIn('tests/test_media_surface_include_boundary.py', paths)
        self.assertIn('tests/test_measurement_artifact_contract.py', paths)
        self.assertIn('docs/validation/extreme-geometry-c0.json', paths)
        self.assertIn('docs/validation/macos-decode-p7/public-sdk-fixture.json', paths)
        for path in paths:
            self.assertTrue((self.root / path).is_file(), path)
        guarded = set(self.legacy_guarded_sources)
        self.assertEqual(len(guarded), 6)
        self.assertTrue(guarded <= set(paths))
        self.assertEqual(len(set(paths) - guarded), 65)
        for path_class in (PurePosixPath, PureWindowsPath):
            with self.subTest(path_class=path_class.__name__):
                self.assertEqual(
                    source_guard.required_command_source_paths(
                        runner.REQUIRED_COMMAND_SPECS, path_class),
                    paths)
        self.assertEqual(source_guard.check_required_command_sources(self.root), 71)
        result = subprocess.run(
            [sys.executable, '-B',
             str(self.root / 'ci' / 'check_required_command_sources.py'), str(self.root)],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'Required standalone command sources: 71')
        self.assertEqual(result.stderr, '')

    def test_missing_or_directory_command_source_is_refused(self):
        paths = source_guard.required_command_source_paths()
        self.assertEqual(len(paths), 71)
        for relative in self.representative_sources:
            self.assertIn(relative, paths)
        helper = self.root / 'ci' / 'check_required_command_sources.py'
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            for relative in paths:
                target = tree.joinpath(*relative.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('placeholder\n', encoding='utf-8')
            self.assertEqual(source_guard.check_required_command_sources(tree), 71)
            for relative in paths:
                target = tree.joinpath(*relative.split('/'))
                expected = 'Required standalone command source missing: ' + relative
                target.unlink()
                with self.subTest(missing=relative), self.assertRaises(ValueError) as caught:
                    source_guard.check_required_command_sources(tree)
                self.assertEqual(str(caught.exception), expected)
                if relative in self.representative_sources:
                    target.mkdir()
                    with self.subTest(directory=relative), self.assertRaises(ValueError) as caught:
                        source_guard.check_required_command_sources(tree)
                    self.assertEqual(str(caught.exception), expected)
                    result = subprocess.run(
                        [sys.executable, '-B', str(helper), str(tree)],
                        capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.stderr.strip(), expected)
                    self.assertNotIn(str(tree), result.stderr)
                    target.rmdir()
                target.write_text('placeholder\n', encoding='utf-8')

    def test_cmake_runs_the_command_source_guard_before_ctest(self):
        cmake = (self.root / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertEqual(cmake.count('# Issue #303 S12:'), 1)
        guard = cmake.split('# Issue #303 S12:', 1)[1]
        self.assertLess(cmake.index('# Issue #303 S11:'), cmake.index('# Issue #303 S12:'))
        self.assertLess(cmake.index('# Issue #303 S12:'),
                        cmake.index('add_test(NAME rgb444_packet_probe'))
        guard = guard.split('add_test(NAME rgb444_packet_probe', 1)[0]
        self.assertIn('execute_process(', guard)
        self.assertIn('COMMAND "${Python3_EXECUTABLE}" -B', guard)
        self.assertIn('"${PROJECT_SOURCE_DIR}/ci/check_required_command_sources.py"', guard)
        self.assertIn('"${PROJECT_SOURCE_DIR}"', guard)
        self.assertIn('if(NOT required_command_sources_result STREQUAL "0")', guard)
        self.assertIn('message(FATAL_ERROR "${required_command_sources_error}")', guard)
        self.assertNotIn('add_test(', guard)
        self.assertNotIn('check_required_command_sources', runner.REQUIRED)
        self.assertNotIn('check_required_command_sources', runner.REQUIRED_COMMAND_SPECS)
        helper = (self.root / 'ci' / 'check_required_command_sources.py').read_text(encoding='utf-8')
        self.assertIn('from .run_standalone import REQUIRED_COMMAND_SPECS', helper)
        self.assertIn('from run_standalone import REQUIRED_COMMAND_SPECS', helper)
        self.assertNotIn('subprocess', helper)


class RequiredCommandBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    @staticmethod
    def platforms():
        return (
            (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python',
             PurePosixPath('/Work/Build'),
             {'ffmpeg': PurePosixPath('/Tools/ffmpeg/bin/ffmpeg'),
              'ffprobe': PurePosixPath('/Tools/ffmpeg/bin/ffprobe'),
              'cmake': PurePosixPath('/Tools/cmake/bin/cmake')}),
            (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe',
             PureWindowsPath('C:/Work/Build'),
             {'ffmpeg': PureWindowsPath('C:/Tools/ffmpeg/bin/ffmpeg.exe'),
              'ffprobe': PureWindowsPath('C:/Tools/ffmpeg/bin/ffprobe.exe'),
              'cmake': PureWindowsPath('C:/Tools/cmake/bin/cmake.exe')}),
        )

    @staticmethod
    def required_document(path_class, root, python, build, tools):
        expected = runner.required_expected_commands(root, python, build, path_class, tools)
        tests = [{'name': name, 'command': list(spec['command']),
                  'properties': [{'name': 'LABELS', 'value': list(spec['labels'])},
                                 {'name': 'TIMEOUT', 'value': float(spec['timeout'])}]}
                 for name, spec in expected.items()]
        for name, (labels, timeout) in runner.COMPAT_COMMAND_PROPERTIES.items():
            tests.append({'name': name, 'command': ['true'],
                          'properties': [{'name': 'LABELS', 'value': list(labels)},
                                         {'name': 'TIMEOUT', 'value': float(timeout)}]})
        return {'tests': tests}

    @staticmethod
    def entry(document, name):
        matches = [test for test in document['tests'] if test['name'] == name]
        if len(matches) != 1:
            raise AssertionError(name)
        return matches[0]

    @staticmethod
    def property(entry, name):
        for prop in entry['properties']:
            if prop['name'] == name:
                return prop
        raise AssertionError(name)

    def test_required_commands_and_properties_are_bound(self):
        for path_class, root, python, build, tools in self.platforms():
            with self.subTest(path_class=path_class.__name__):
                document = self.required_document(path_class, root, python, build, tools)
                document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
                runner.validate_required_commands(document, root, python, build, path_class, tools)
                if path_class is PureWindowsPath:
                    upper_tools = {key: path_class(str(value).upper())
                                   for key, value in tools.items()}
                    runner.validate_required_commands(document, r'c:\work\PROJECT',
                                                      r'c:\python\PYTHON.EXE', r'c:\work\build',
                                                      path_class, upper_tools)
                else:
                    with self.assertRaises(ValueError):
                        runner.validate_required_commands(document, PurePosixPath('/work/project'),
                                                          python, build, path_class, tools)

    def test_required_command_binding_mutations_are_rejected(self):
        # Representative names cover every mutation class and each command
        # shape (Python options, source files, build targets, embedded
        # -D paths and the compatibility label/timeout pair).
        names = (
            'cuda_output_dir_platform_contract', 'test_compare_sdk_oracle_optimized',
            'filmscan3_geometry_reference_p10', 'filmscan3_fixture_integrity',
            'filmscan3_autonomous_manifest', 'standalone_oracle_fixtures',
            'cpu_isa_selection', 'wavelet_neon_bounds', 'rgb444_rg48_allocation_failure',
            'windows_reference_report_artifact', 'qualification_report_contract',
            'media_asic_boundary_contract_optimized', 'launch_guard_and_cg709_compose',
        ) + tuple(runner.COMPAT_COMMAND_PROPERTIES)
        for path_class, root, python, build, tools in self.platforms():
            document = self.required_document(path_class, root, python, build, tools)
            templates = {name: spec[0] for name, spec in runner.REQUIRED_COMMAND_SPECS.items()}

            def check(name, label, mutate):
                changed = {'tests': [copy.deepcopy(self.entry(document, name))
                                     if test['name'] == name else test
                                     for test in document['tests']]}
                mutate(changed)
                with self.subTest(path_class=path_class.__name__, name=name,
                                  label=label), \
                     self.assertRaisesRegex(ValueError, re.escape(name)):
                    runner.validate_required_commands(changed, root, python, build,
                                                      path_class, tools)

            for name in names:
                entry = self.entry(document, name)
                for index, template in enumerate(templates.get(name, ())):
                    if template in ('-B', '-O'):
                        def wrong_option(changed, index=index, name=name):
                            entry = self.entry(changed, name)
                            token = entry['command'][index]
                            entry['command'][index] = '-O' if token == '-B' else '-B'
                        check(name, 'option', wrong_option)
                    if '{target:' in template:
                        def wrong_target(changed, index=index, name=name):
                            entry = self.entry(changed, name)
                            entry['command'][index] = re.sub(
                                r'([^/\\=]+?)(\.exe)?$',
                                lambda match: 'other' + (match.group(2) or ''),
                                entry['command'][index])
                        check(name, 'target', wrong_target)
                    if '{source}/' in template and re.search(r'\.[A-Za-z0-9]+$', template):
                        def wrong_file(changed, index=index, name=name):
                            entry = self.entry(changed, name)
                            entry['command'][index] = re.sub(
                                r'([^/\\]+?)(\.[A-Za-z0-9]+)$', r'other\2',
                                entry['command'][index])
                        check(name, 'file', wrong_file)
                labels = list(self.property(entry, 'LABELS')['value'])
                timeout = self.property(entry, 'TIMEOUT')['value']
                for label, value in (
                        ('labels-missing', labels[1:]),
                        ('labels-extra', labels + ['extra']),
                        ('labels-unknown', ['unknown-label'] + labels[1:])):
                    check(name, label, lambda changed, value=value, name=name:
                          self.property(self.entry(changed, name), 'LABELS').__setitem__('value', value))
                for label, value in (
                        ('timeout-int', int(timeout) + 1),
                        ('timeout-float', timeout + 0.5),
                        ('timeout-bool', True),
                        ('timeout-string', str(int(timeout)))):
                    check(name, label, lambda changed, value=value, name=name:
                          self.property(self.entry(changed, name), 'TIMEOUT').__setitem__('value', value))
                check(name, 'duplicate', lambda changed, name=name: changed['tests'].append(
                    copy.deepcopy(self.entry(changed, name))))
                def missing(changed, name=name):
                    changed['tests'].remove(self.entry(changed, name))
                check(name, 'missing', missing)

    def test_metal_workspace_commands_are_bound(self):
        path_class, root, python, build, tools = self.platforms()[0]
        document = self.required_document(path_class, root, python, build, tools)
        variants = {'filmscan3_metal_workspace': [],
                    'filmscan3_metal_workspace_peak': ['--peak']}
        properties = [{'name': 'LABELS', 'value': ['metal', 'gpu-required', 'workspace', 'memory']},
                      {'name': 'TIMEOUT', 'value': 1800}]
        command = str(build / 'test_metal_filmscan3_workspace')
        for name, args in variants.items():
            props = list(properties)
            if args:
                props.append({'name': 'RUN_SERIAL', 'value': True})
            document['tests'].append({'name': name, 'command': [command] + args,
                                      'properties': props})
        def validate():
            runner.validate_required_commands(document, root, python, build, path_class, tools, metal=True)
        validate()
        for test in document['tests'][-2:]:
            props = test['properties']
            for key, value in (('WILL_FAIL', True), ('PASS_REGULAR_EXPRESSION', ['.']),
                               ('ENVIRONMENT', ['MODE=mock']), ('DISABLED', True),
                               ('SKIP_RETURN_CODE', 1), ('WORKING_DIRECTORY', str(build / 'other')),
                               ('TIMEOUT', 1800), ('RUN_SERIAL', True)):
                with self.subTest(name=test['name'], key=key):
                    test['properties'] = props + [{'name': key, 'value': value}]
                    with self.assertRaises(ValueError):
                        validate()
                    test['properties'] = props
        peak = document['tests'][-1]
        serial = peak['properties'].pop()
        with self.assertRaises(ValueError):
            validate()
        peak['properties'].append(serial)
        for invalid in (False, 1, 'TRUE'):
            serial['value'] = invalid
            with self.assertRaises(ValueError):
                validate()
        serial['value'] = True
        validate()
        peak['command'] = [command]
        with self.assertRaisesRegex(ValueError, 'invalid required CTest command: filmscan3_metal_workspace_peak'):
            runner.validate_required_commands(document, root, python, build, path_class, tools, metal=True)
        document['tests'].pop()
        with self.assertRaisesRegex(ValueError, 'missing/duplicate required CTest registration: filmscan3_metal_workspace_peak'):
            runner.validate_required_commands(document, root, python, build, path_class, tools, metal=True)
        runner.validate_required_commands(document, root, python, build, path_class, tools)

    def test_required_timeouts_match_cmake_registration(self):
        # The hosted standalone gate compares the registered CTest TIMEOUT with
        # REQUIRED_COMMAND_SPECS before any test runs; a one-sided CMake change
        # fails all three full-decode jobs at once. Bind both at source level.
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text(encoding='utf-8')
        registered = {}
        for block in re.findall(r'set_tests_properties\((.*?)\)', cmake, re.S):
            tokens = block.split()
            if 'PROPERTIES' not in tokens:
                continue
            split = tokens.index('PROPERTIES')
            properties = tokens[split + 1:]
            for index, token in enumerate(properties):
                if token == 'TIMEOUT' and index + 1 < len(properties):
                    value = properties[index + 1]
                    self.assertTrue(value.isdigit(), value)
                    for name in tokens[:split]:
                        registered[name] = int(value)
        specs = {name: spec[2] for name, spec in runner.REQUIRED_COMMAND_SPECS.items()}
        specs.update({name: spec[2] for name, spec in runner.VC5_TEST_SPECS.items()})
        specs.update({name: timeout
                      for name, (_, timeout) in runner.COMPAT_COMMAND_PROPERTIES.items()})
        compared = 0
        for name, timeout in sorted(specs.items()):
            if name not in registered:
                continue
            compared += 1
            self.assertEqual(registered[name], timeout, name)
        self.assertGreaterEqual(compared, 120)
        for name in ('test_generation_control', 'test_generation_control_optimized'):
            self.assertEqual(registered[name], 300)

    def test_required_command_coverage_and_runner_order(self):
        already = (set(runner.VC5_TEST_SPECS) | {'standalone_gate_guardrails'}
                   | set(runner.COMPAT_COMMAND_PROPERTIES))
        remaining = set(runner.REQUIRED) - already
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 166)
        self.assertEqual(set(runner.REQUIRED_COMMAND_SPECS), remaining)
        # The four Git-fixture contracts measured 103-295 s on Windows, so
        # their ceiling is 900 s rather than the 60 s static tier.
        for name in ('test_rca160_all_channel_contract', 'original_descale_review_contract',
                     'gop2_reference_inventory_integrity', 'gop2_stage_seal_contract'):
            self.assertEqual(runner.REQUIRED_COMMAND_SPECS[name][2], 900)
        path_class, root, python, build, tools = self.platforms()[0]
        document = self.required_document(path_class, root, python, build, tools)
        with patch.object(runner, 'REQUIRED', runner.REQUIRED | {'unbound_required_contract'}):
            with self.assertRaisesRegex(ValueError, 'unbound_required_contract'):
                runner.validate_required_commands(document, root, python, build,
                                                  path_class, tools)
        source = (Path(__file__).resolve().parent / 'run_standalone.py').read_text(encoding='utf-8')
        call = source.index('validate_required_commands(document, Path')
        self.assertLess(source.index('validate_gate_guardrails(document, Path'), call)
        self.assertLess(call, source.index("(build / 'registered-tests.json').write_text"))
        self.assertLess(call, source.index('ctest_execution_command(ctest, parallel_jobs, junit)'))
        segment = source[call:source.index("if cache.get('HYPERCINE_SCALAR_ORACLE_ROOT')", call)]
        for key in ("cache['_Python3_EXECUTABLE']", "cache['HYPERCINE_FFMPEG_EXECUTABLE']",
                    "cache['HYPERCINE_FFPROBE_EXECUTABLE']",
                    "cache.get('CMAKE_COMMAND', 'cmake')"):
            self.assertIn(key, segment)


class ConditionalCommandBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent
    name = 'vulkan_packet_parity'

    @staticmethod
    def platforms():
        return (
            (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python',
             PurePosixPath('/Work/Build')),
            (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe',
             PureWindowsPath('C:/Work/Build')),
        )

    @classmethod
    def canonical_document(cls, path_class, build):
        executable = path_class(build) / (
            'test_vulkan_packet_parity.exe' if path_class is PureWindowsPath
            else 'test_vulkan_packet_parity')
        return {'tests': [{
            'name': cls.name,
            'command': [str(executable)],
            'properties': [
                {'name': 'LABELS', 'value': ['vulkan', 'encoder']},
                {'name': 'TIMEOUT', 'value': 1800},
                {'name': 'SKIP_RETURN_CODE', 'value': 77}]}]}

    def test_enabled_registration_is_bound_and_disabled_is_not_required(self):
        for path_class, root, python, build in self.platforms():
            document = self.canonical_document(path_class, build)
            for value in ('ON', 'TRUE', 'YES', 'Y', '1', '2', 'custom', 'on', 'true'):
                cache = {'HYPERCINE_ENABLE_VULKAN': value}
                with self.subTest(path_class=path_class.__name__, enabled=value):
                    self.assertIn(self.name, required_tests(cache))
                    runner.validate_conditional_commands(
                        document, cache, root, python, build, path_class)
                    if path_class is PureWindowsPath:
                        runner.validate_conditional_commands(
                            document, cache, r'c:\work\PROJECT', r'c:\python\PYTHON.EXE',
                            r'c:\work\build', path_class)
                    with self.assertRaisesRegex(ValueError, self.name):
                        runner.validate_conditional_commands(
                            {'tests': []}, cache, root, python, build, path_class)
            for value in ('', '0', 'OFF', 'NO', 'FALSE', 'N', 'IGNORE', 'NOTFOUND',
                          'device-NOTFOUND', 'off', 'false'):
                cache = {'HYPERCINE_ENABLE_VULKAN': value}
                with self.subTest(path_class=path_class.__name__, disabled=value):
                    self.assertNotIn(self.name, required_tests(cache))
                    runner.validate_conditional_commands(
                        {'tests': []}, cache, root, python, build, path_class)
                    with self.assertRaisesRegex(ValueError, self.name):
                        runner.validate_conditional_commands(
                            document, cache, root, python, build, path_class)
            self.assertEqual(required_tests({}), REQUIRED)

    def test_conditional_registration_mutations_are_rejected(self):
        for path_class, root, python, build in self.platforms():
            cache = {'HYPERCINE_ENABLE_VULKAN': 'ON'}
            document = self.canonical_document(path_class, build)
            runner.validate_conditional_commands(
                document, cache, root, python, build, path_class)
            executable = 'test_vulkan_filmscan3.exe' if path_class is PureWindowsPath \
                else 'test_vulkan_filmscan3'
            other_real_test = str(path_class(build) / executable)
            mutations = {
                'missing': lambda tests: tests.clear(),
                'duplicate': lambda tests: tests.append(copy.deepcopy(tests[0])),
                'other-real-test': lambda tests: tests[0].__setitem__(
                    'command', [other_real_test]),
                'extra-gpu-required': lambda tests: tests[0]['command'].append(
                    '--gpu-required'),
                'renamed-target': lambda tests: tests[0]['command'].__setitem__(
                    0, tests[0]['command'][0].replace('packet_parity', 'other')),
                'labels-missing': lambda tests: tests[0]['properties'][0].__setitem__(
                    'value', ['encoder']),
                'labels-extra': lambda tests: tests[0]['properties'][0].__setitem__(
                    'value', ['vulkan', 'encoder', 'extra']),
                'labels-unknown': lambda tests: tests[0]['properties'][0].__setitem__(
                    'value', ['vulkan', 'unknown-label']),
                'labels-gpu-required': lambda tests: tests[0]['properties'][0].__setitem__(
                    'value', ['vulkan', 'encoder', 'gpu-required']),
                'timeout-int': lambda tests: tests[0]['properties'][1].__setitem__(
                    'value', 1801),
                'timeout-float': lambda tests: tests[0]['properties'][1].__setitem__(
                    'value', 1800.5),
                'timeout-bool': lambda tests: tests[0]['properties'][1].__setitem__(
                    'value', True),
                'timeout-string': lambda tests: tests[0]['properties'][1].__setitem__(
                    'value', '1800'),
                'timeout-missing': lambda tests: tests[0]['properties'].pop(1),
                'skip-other': lambda tests: tests[0]['properties'][2].__setitem__(
                    'value', 76),
                'skip-bool': lambda tests: tests[0]['properties'][2].__setitem__(
                    'value', True),
                'skip-string': lambda tests: tests[0]['properties'][2].__setitem__(
                    'value', '77'),
                'skip-missing': lambda tests: tests[0]['properties'].pop(2),
                'inverted-exit': lambda tests: tests[0]['properties'].append(
                    {'name': 'WILL_FAIL', 'value': True}),
                'output-overrides-exit': lambda tests: tests[0]['properties'].append(
                    {'name': 'PASS_REGULAR_EXPRESSION', 'value': ['synthetic']}),
                'duplicate-property': lambda tests: tests[0]['properties'].append(
                    {'name': 'SKIP_RETURN_CODE', 'value': 77}),
                'wrong-directory': lambda tests: tests[0]['properties'].append(
                    {'name': 'WORKING_DIRECTORY', 'value': str(root)}),
            }
            for prop in ('DISABLED', 'SKIP_REGULAR_EXPRESSION', 'FAIL_REGULAR_EXPRESSION',
                         'ENVIRONMENT', 'ENVIRONMENT_MODIFICATION'):
                mutations[prop] = lambda tests, key=prop: tests[0]['properties'].append(
                    {'name': key, 'value': True if key == 'DISABLED' else ['synthetic']})
            for label, mutate in mutations.items():
                changed = copy.deepcopy(document)
                mutate(changed['tests'])
                with self.subTest(path_class=path_class.__name__, label=label), \
                     self.assertRaisesRegex(ValueError, self.name):
                    runner.validate_conditional_commands(
                        changed, cache, root, python, build, path_class)

    def test_real_ctest_cannot_turn_a_parity_failure_into_a_pass(self):
        # Use a portable child with a controlled exit instead of requiring a GPU.
        # CTest computes the result and writes the actual inventory and JUnit.
        option, _, labels, timeout, skip = runner.CONDITIONAL_COMMAND_SPECS[self.name]
        spec = (option, ('{python}', '-B', '{source}/probe.py'), labels, timeout, skip)
        with tempfile.TemporaryDirectory() as temp, patch.dict(
                runner.CONDITIONAL_COMMAND_SPECS, {self.name: spec}):
            root = Path(temp).resolve()
            build = root / 'build'
            python = Path(sys.executable).resolve()
            (root / 'probe.py').write_text(
                'from pathlib import Path\nprint("parity_witness")\n'
                'raise SystemExit(int(Path("exit.txt").read_text()))\n', encoding='utf-8')
            (root / 'CMakeLists.txt').write_text(
                'cmake_minimum_required(VERSION 3.25)\nproject(parity NONE)\n'
                'enable_testing()\n'
                'add_test(NAME vulkan_packet_parity COMMAND "${CHILD}" -B '
                '"${CMAKE_CURRENT_SOURCE_DIR}/probe.py")\n'
                'set_tests_properties(vulkan_packet_parity PROPERTIES '
                'LABELS "encoder;vulkan" TIMEOUT 1800 SKIP_RETURN_CODE 77 ${EXTRA})\n',
                encoding='utf-8')
            ctest = ['ctest', '--test-dir', str(build), '-C', 'Release']
            report = build / 'results.xml'
            for extra, code in (('', 0), ('', 1), ('WILL_FAIL;TRUE', 1),
                                ('PASS_REGULAR_EXPRESSION;parity_witness', 1)):
                with self.subTest(extra=extra, code=code):
                    subprocess.run(['cmake', '-S', str(root), '-B', str(build),
                                    '-DCHILD=' + python.as_posix(), '-DEXTRA=' + extra],
                                   check=True, capture_output=True, timeout=30)
                    (build / 'exit.txt').write_text(str(code), encoding='ascii')
                    doc = json.loads(subprocess.check_output(
                        ctest + ['--show-only=json-v1'], timeout=30))
                    args = (doc, {option: 'ON'}, root, python, build)
                    if extra:
                        with self.assertRaisesRegex(ValueError, self.name):
                            runner.validate_conditional_commands(*args)
                    else:
                        runner.validate_conditional_commands(*args)
                    report.unlink(missing_ok=True)
                    run = subprocess.run(ctest + ['--output-junit', str(report)],
                                         capture_output=True, timeout=30)
                    if code and not extra:
                        self.assertNotEqual(run.returncode, 0)
                        with self.assertRaisesRegex(ValueError, self.name):
                            completed_tests(report, {self.name})
                    else:
                        self.assertEqual(run.returncode, 0)
                        self.assertEqual(completed_tests(report, {self.name}), 1)

    def test_cmake_registration_and_runner_order_match_the_spec(self):
        self.assertNotIn(self.name, REQUIRED)
        self.assertEqual(set(runner.CONDITIONAL_COMMAND_SPECS),
                         {self.name, 'opencl_filmscan3_gpu_parity',
                          'opencl_sdk_free_contract'})
        option, templates, labels, timeout, skip = \
            runner.CONDITIONAL_COMMAND_SPECS[self.name]
        self.assertEqual(option, 'HYPERCINE_ENABLE_VULKAN')
        self.assertEqual(templates, ('{target:test_vulkan_packet_parity}',))
        self.assertEqual(set(labels), {'encoder', 'vulkan'})
        self.assertNotIn('gpu-required', labels)
        self.assertEqual(skip, 77)
        opencl_parity = runner.CONDITIONAL_COMMAND_SPECS['opencl_filmscan3_gpu_parity']
        self.assertEqual(opencl_parity, (
            'HYPERCINE_ENABLE_OPENCL',
            ('{target:test_opencl_filmscan3}', '--gpu-required'),
            ('opencl', 'gpu-required'), 1800, None))
        opencl_sdk = runner.CONDITIONAL_COMMAND_SPECS['opencl_sdk_free_contract']
        self.assertEqual(opencl_sdk[0], 'HYPERCINE_ENABLE_OPENCL')
        self.assertEqual(opencl_sdk[1], (
            '{python}', '-B', '{source}/tests/test_opencl_sdk_free.py',
            '--binary', '{target:test_opencl_filmscan3}',
            '--source-root', '{source}'))
        self.assertEqual(set(opencl_sdk[2]), {'opencl', 'packaging'})
        self.assertEqual(opencl_sdk[3], 120)
        self.assertIsNone(opencl_sdk[4])
        cmake = (self.root / 'CMakeLists.txt').read_text(encoding='utf-8')
        marker = ('if(HYPERCINE_ENABLE_VULKAN)\n'
                  '            add_executable(test_vulkan_packet_parity')
        self.assertIn(marker, cmake)
        registration = cmake[cmake.index(marker):].split(
            'add_test(NAME vulkan_packet_parity', 1)[1]
        registration = registration.split(f'set_tests_properties({self.name}', 1)[0]
        self.assertIn('COMMAND test_vulkan_packet_parity)', registration)
        properties = cmake[cmake.index(marker):].split(
            f'set_tests_properties({self.name}', 1)[1].split(')', 1)[0]
        self.assertIn('LABELS "vulkan;encoder"', properties)
        self.assertIn('SKIP_RETURN_CODE ' + str(skip), properties)
        self.assertIn('TIMEOUT ' + str(timeout), properties)
        self.assertNotIn('gpu-required', properties)
        opencl_marker = ('if(HYPERCINE_ENABLE_OPENCL)\n'
                         '            # GPU-required stage parity')
        self.assertIn(opencl_marker, cmake)
        opencl_block = cmake[cmake.index(opencl_marker):].split(
            'if(HYPERCINE_ENABLE_VULKAN)', 1)[0]
        self.assertIn('add_executable(test_opencl_filmscan3 '
                      'tests/test_opencl_filmscan3.cpp)', opencl_block)
        self.assertIn('add_test(NAME opencl_filmscan3_gpu_parity '
                      'COMMAND test_opencl_filmscan3 --gpu-required)', opencl_block)
        parity_properties = opencl_block.split(
            'set_tests_properties(opencl_filmscan3_gpu_parity', 1)[1].split(')', 1)[0]
        self.assertIn('LABELS "opencl;gpu-required"', parity_properties)
        self.assertIn('TIMEOUT 1800', parity_properties)
        self.assertNotIn('SKIP_RETURN_CODE', parity_properties)
        self.assertNotIn('DISABLED', parity_properties)
        sdk_properties = opencl_block.split(
            'set_tests_properties(opencl_sdk_free_contract', 1)[1].split(')', 1)[0]
        self.assertIn('LABELS "opencl;packaging"', sdk_properties)
        self.assertIn('TIMEOUT 120', sdk_properties)
        self.assertNotIn('SKIP_RETURN_CODE', sdk_properties)
        self.assertNotIn('DISABLED', sdk_properties)
        self.assertNotIn('find_package(OpenCL', cmake)
        self.assertIn('src/opencl/opencl_frontend.cpp', cmake)
        source = (self.root / 'ci' / 'run_standalone.py').read_text(encoding='utf-8')
        call = source.index('validate_conditional_commands(document, cache, Path')
        self.assertLess(source.index('validate_required_commands(document, Path'), call)
        self.assertLess(call, source.index("(build / 'registered-tests.json').write_text"))
        self.assertLess(call, source.index('ctest_execution_command(ctest, parallel_jobs, junit)'))
        segment = source[call:source.index("if cache.get('HYPERCINE_SCALAR_ORACLE_ROOT')", call)]
        self.assertIn("cache['_Python3_EXECUTABLE']", segment)

    @staticmethod
    def runner_document(source, python, build, tools, vulkan_enabled):
        source = Path(source)
        tests = []
        required = runner.required_expected_commands(source, python, build, Path, tools)
        for name, spec in required.items():
            tests.append({'name': name, 'command': list(spec['command']),
                          'properties': [
                              {'name': 'LABELS', 'value': list(spec['labels'])},
                              {'name': 'TIMEOUT', 'value': float(spec['timeout'])}]})
        for name, spec in runner.vc5_expected_commands(source, python, build, Path).items():
            tests.append({'name': name, 'command': list(spec['command']),
                          'properties': [
                              {'name': 'LABELS', 'value': list(spec['labels'])},
                              {'name': 'TIMEOUT', 'value': float(spec['timeout'])}]})
        python_text = str(python)
        compat = {
            'compat_qualification_matrix': [
                python_text, '-B', str(source / 'tests/test_compat_qualification.py')],
            'compat_qualification_matrix_optimized': [
                python_text, '-B', '-O', str(source / 'tests/test_compat_qualification.py')],
            'compat_qualification_committed_matrix': [
                python_text, '-B', str(source / 'tools/compat_qualification.py'),
                '--verify', str(source / 'tests/compatibility/matrix.json'),
                '--fixtures', str(source / 'tests/fixtures')],
        }
        for name, command in compat.items():
            labels, timeout = runner.COMPAT_COMMAND_PROPERTIES[name]
            tests.append({'name': name, 'command': command,
                          'properties': [
                              {'name': 'LABELS', 'value': list(labels)},
                              {'name': 'TIMEOUT', 'value': float(timeout)}]})
        tests.append({
            'name': 'standalone_gate_guardrails',
            'command': [python_text, '-B', str(source / 'ci/test_standalone_gate.py')],
            'properties': [
                {'name': 'LABELS', 'value': ['validation', 'gate-integrity']},
                {'name': 'TIMEOUT', 'value': 180}]})
        if vulkan_enabled:
            suffix = '.exe' if bool(Path('C:/build').drive) else ''
            tests.append({
                'name': 'vulkan_packet_parity',
                'command': [str(Path(build) / ('test_vulkan_packet_parity' + suffix))],
                'properties': [
                    {'name': 'LABELS', 'value': ['vulkan', 'encoder']},
                    {'name': 'TIMEOUT', 'value': 1800},
                    {'name': 'SKIP_RETURN_CODE', 'value': 77}]})
        return {'tests': tests}

    def test_runner_invocation_binds_and_rejects_the_vulkan_registration(self):
        import xml.etree.ElementTree as ET
        source = self.root
        python = sys.executable
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            # main() resolves --build-dir; hosted Windows TEMP uses an 8.3
            # short name, so resolve here too or target paths diverge.
            build = (directory / 'build').resolve()
            build.mkdir()
            tools = {
                'ffmpeg': str(directory / 'ffmpeg'),
                'ffprobe': str(directory / 'ffprobe'),
                'cmake': str(directory / 'cmake')}
            cache_lines = [
                'HYPERCINE_BUILD_STANDALONE:BOOL=ON',
                'HYPERCINE_BUILD_UPSTREAM:BOOL=OFF',
                'HYPERCINE_ENABLE_CUDA:BOOL=OFF',
                'HYPERCINE_BUILD_TESTS:BOOL=ON',
                'HYPERCINE_REQUIRE_EXTERNAL_DECODE:BOOL=ON',
                'HYPERCINE_ENABLE_VULKAN:BOOL=ON',
                '_Python3_EXECUTABLE:FILEPATH=' + python,
                'CMAKE_COMMAND:FILEPATH=' + tools['cmake'],
                'HYPERCINE_FFMPEG_EXECUTABLE:FILEPATH=' + tools['ffmpeg'],
                'HYPERCINE_FFPROBE_EXECUTABLE:FILEPATH=' + tools['ffprobe']]
            (build / 'CMakeCache.txt').write_text('\n'.join(cache_lines) + '\n')
            (build / 'compile_commands.json').write_text(
                '[{"command": "cl /c src/core/x.cpp"}]\n')

            def invoke(document):
                names = [test['name'] for test in document['tests']]
                state = {'ran': 0}

                def run_command(command, check=False, **kwargs):
                    if '--output-junit' in command:
                        junit = Path(command[command.index('--output-junit') + 1])
                        root = ET.Element('testsuite')
                        for name in names:
                            ET.SubElement(root, 'testcase', name=name, status='run')
                        ET.ElementTree(root).write(junit, encoding='utf-8',
                                                   xml_declaration=True)
                        state['ran'] += 1
                    return subprocess.CompletedProcess(command, 0)

                closure = runner.vc5_contract_closure(
                    runner.vc5_command_test_files(document, source, Path), source, Path)
                with patch('sys.argv', ['run_standalone.py', '--build-dir', str(build),
                                        '--system', 'Windows', '--machine', 'x86_64']), \
                     patch.object(runner.platform, 'platform', return_value='Windows-TEST'), \
                     patch.object(runner.platform, 'system', return_value='Windows'), \
                     patch.object(runner.platform, 'machine', return_value='AMD64'), \
                     patch.object(runner, 'verify_upstream'), \
                     patch.object(runner, 'vc5_inventory_entries',
                                  return_value=list(closure)), \
                     patch.object(runner.subprocess, 'run', side_effect=run_command), \
                     patch.object(runner.subprocess, 'check_output',
                                  return_value=json.dumps(document)):
                    main()
                return state['ran']

            document = self.runner_document(source, python, build, tools, True)
            self.assertEqual(invoke(document), 1)
            result = json.loads((build / 'standalone-gate.json').read_text())
            self.assertEqual(result['status'], 'PASS')
            self.assertEqual(result['registered_tests'], len(document['tests']))

            mutant = copy.deepcopy(document)
            for test in mutant['tests']:
                if test['name'] == self.name:
                    test['command'] = [str(build / (
                        'test_vulkan_filmscan3.exe' if bool(Path('C:/build').drive)
                        else 'test_vulkan_filmscan3'))]
            with self.assertRaisesRegex(ValueError, self.name):
                invoke(mutant)
            self.assertFalse((build / 'standalone-gate.json').exists())

            off_document = self.runner_document(source, python, build, tools, False)
            cache = (build / 'CMakeCache.txt').read_text().replace(
                'HYPERCINE_ENABLE_VULKAN:BOOL=ON', 'HYPERCINE_ENABLE_VULKAN:BOOL=OFF')
            (build / 'CMakeCache.txt').write_text(cache)
            self.assertEqual(invoke(off_document), 1)
            result = json.loads((build / 'standalone-gate.json').read_text())
            self.assertEqual(result['status'], 'PASS')
            self.assertEqual(result['registered_tests'], len(off_document['tests']))


class OpenClConditionalBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent
    gpu = 'opencl_filmscan3_gpu_parity'
    sdk = 'opencl_sdk_free_contract'

    @staticmethod
    def platforms():
        return (
            (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python',
             PurePosixPath('/Work/Build')),
            (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe',
             PureWindowsPath('C:/Work/Build')),
        )

    @classmethod
    def canonical_document(cls, path_class, root, python, build):
        build_p, root_p = path_class(build), path_class(root)
        binary = str(build_p / (
            'test_opencl_filmscan3.exe' if path_class is PureWindowsPath
            else 'test_opencl_filmscan3'))
        return {'tests': [
            {'name': cls.gpu,
             'command': [binary, '--gpu-required'],
             'properties': [{'name': 'LABELS', 'value': ['opencl', 'gpu-required']},
                            {'name': 'TIMEOUT', 'value': 1800}]},
            {'name': cls.sdk,
             'command': [str(python), '-B',
                         str(root_p / 'tests' / 'test_opencl_sdk_free.py'),
                         '--binary', binary, '--source-root', str(root_p)],
             'properties': [{'name': 'LABELS', 'value': ['opencl', 'packaging']},
                            {'name': 'TIMEOUT', 'value': 120}]}]}

    def test_enabled_registration_is_bound_and_disabled_is_not_required(self):
        for path_class, root, python, build in self.platforms():
            document = self.canonical_document(path_class, root, python, build)
            for value in ('ON', 'TRUE', 'YES', 'Y', '1', '2', 'custom', 'on', 'true'):
                cache = {'HYPERCINE_ENABLE_OPENCL': value}
                with self.subTest(path_class=path_class.__name__, enabled=value):
                    required = required_tests(cache)
                    self.assertIn(self.gpu, required)
                    self.assertIn(self.sdk, required)
                    runner.validate_conditional_commands(
                        document, cache, root, python, build, path_class)
                    if path_class is PureWindowsPath:
                        runner.validate_conditional_commands(
                            document, cache, r'c:\work\PROJECT', r'c:\python\PYTHON.EXE',
                            r'c:\work\build', path_class)
                    for drop in (self.gpu, self.sdk):
                        changed = copy.deepcopy(document)
                        changed['tests'] = [test for test in changed['tests']
                                            if test['name'] != drop]
                        with self.assertRaisesRegex(ValueError, drop):
                            runner.validate_conditional_commands(
                                changed, cache, root, python, build, path_class)
            for value in ('', '0', 'OFF', 'NO', 'FALSE', 'N', 'IGNORE', 'NOTFOUND',
                          'device-NOTFOUND', 'off', 'false'):
                cache = {'HYPERCINE_ENABLE_OPENCL': value}
                with self.subTest(path_class=path_class.__name__, disabled=value):
                    required = required_tests(cache)
                    self.assertNotIn(self.gpu, required)
                    self.assertNotIn(self.sdk, required)
                    runner.validate_conditional_commands(
                        {'tests': []}, cache, root, python, build, path_class)
                    for name in (self.gpu, self.sdk):
                        changed = copy.deepcopy(document)
                        changed['tests'] = [test for test in changed['tests']
                                            if test['name'] == name]
                        with self.assertRaisesRegex(ValueError, name):
                            runner.validate_conditional_commands(
                                changed, cache, root, python, build, path_class)
            self.assertEqual(required_tests({}), REQUIRED)

    def test_opencl_registration_mutations_are_rejected(self):
        for path_class, root, python, build in self.platforms():
            cache = {'HYPERCINE_ENABLE_OPENCL': 'ON'}
            document = self.canonical_document(path_class, root, python, build)
            runner.validate_conditional_commands(
                document, cache, root, python, build, path_class)
            other_binary = str(path_class(build) / (
                'test_vulkan_filmscan3.exe' if path_class is PureWindowsPath
                else 'test_vulkan_filmscan3'))

            def find(tests, name):
                return next(test for test in tests if test['name'] == name)

            def prop(tests, name, key, value):
                find(tests, name)['properties'].append({'name': key, 'value': value})

            mutations = {
                'gpu-missing': (self.gpu, lambda tests: tests.remove(find(tests, self.gpu))),
                'sdk-missing': (self.sdk, lambda tests: tests.remove(find(tests, self.sdk))),
                'gpu-duplicate': (self.gpu, lambda tests: tests.append(
                    copy.deepcopy(find(tests, self.gpu)))),
                'gpu-no-flag': (self.gpu, lambda tests: find(tests, self.gpu)['command'].pop(1)),
                'gpu-extra-arg': (self.gpu, lambda tests: find(tests, self.gpu)['command'].append(
                    '--verbose')),
                'gpu-other-target': (self.gpu, lambda tests: find(tests, self.gpu)['command'].__setitem__(
                    0, other_binary)),
                'gpu-renamed-target': (self.gpu, lambda tests: find(tests, self.gpu)['command'].__setitem__(
                    0, find(tests, self.gpu)['command'][0].replace('filmscan3', 'other'))),
                'gpu-labels-missing': (self.gpu, lambda tests: find(tests, self.gpu)['properties'].pop(0)),
                'gpu-labels-subset': (self.gpu, lambda tests: find(tests, self.gpu)['properties'][0].__setitem__(
                    'value', ['opencl'])),
                'gpu-labels-extra': (self.gpu, lambda tests: find(tests, self.gpu)['properties'][0].__setitem__(
                    'value', ['opencl', 'gpu-required', 'extra'])),
                'gpu-labels-other': (self.gpu, lambda tests: find(tests, self.gpu)['properties'][0].__setitem__(
                    'value', ['opencl', 'encoder'])),
                'gpu-timeout': (self.gpu, lambda tests: find(tests, self.gpu)['properties'][1].__setitem__(
                    'value', 1801)),
                'gpu-timeout-float': (self.gpu, lambda tests: find(tests, self.gpu)['properties'][1].__setitem__(
                    'value', 1800.5)),
                'gpu-timeout-bool': (self.gpu, lambda tests: find(tests, self.gpu)['properties'][1].__setitem__(
                    'value', True)),
                'gpu-timeout-string': (self.gpu, lambda tests: find(tests, self.gpu)['properties'][1].__setitem__(
                    'value', '1800')),
                'gpu-timeout-missing': (self.gpu, lambda tests: find(tests, self.gpu)['properties'].pop(1)),
                'gpu-skip-return-code': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'SKIP_RETURN_CODE', 77)),
                'gpu-disabled': (self.gpu, lambda tests: prop(tests, self.gpu, 'DISABLED', True)),
                'gpu-will-fail': (self.gpu, lambda tests: prop(tests, self.gpu, 'WILL_FAIL', True)),
                'gpu-pass-regex': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'PASS_REGULAR_EXPRESSION', ['PASS'])),
                'gpu-skip-regex': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'SKIP_REGULAR_EXPRESSION', ['SKIP'])),
                'gpu-fail-regex': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'FAIL_REGULAR_EXPRESSION', ['FAIL'])),
                'gpu-environment': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'ENVIRONMENT', ['X=1'])),
                'gpu-run-serial': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'RUN_SERIAL', True)),
                'gpu-wrong-directory': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'WORKING_DIRECTORY', str(root))),
                'gpu-duplicate-labels': (self.gpu, lambda tests: prop(
                    tests, self.gpu, 'LABELS', ['opencl', 'gpu-required'])),
                'sdk-other-binary': (self.sdk, lambda tests: find(tests, self.sdk)['command'].__setitem__(
                    4, other_binary)),
                'sdk-missing-source-root': (self.sdk, lambda tests: find(tests, self.sdk)['command'].pop(5)),
                'sdk-source-root-other': (self.sdk, lambda tests: find(tests, self.sdk)['command'].__setitem__(
                    6, str(path_class(root).parent / 'other'))),
                'sdk-other-script': (self.sdk, lambda tests: find(tests, self.sdk)['command'].__setitem__(
                    2, str(path_class(root) / 'tests' / 'other.py'))),
                'sdk-optimized-flag': (self.sdk, lambda tests: find(tests, self.sdk)['command'].insert(
                    2, '-O')),
                'sdk-labels-missing': (self.sdk, lambda tests: find(tests, self.sdk)['properties'].pop(0)),
                'sdk-labels-subset': (self.sdk, lambda tests: find(tests, self.sdk)['properties'][0].__setitem__(
                    'value', ['opencl'])),
                'sdk-labels-extra': (self.sdk, lambda tests: find(tests, self.sdk)['properties'][0].__setitem__(
                    'value', ['opencl', 'packaging', 'extra'])),
                'sdk-timeout': (self.sdk, lambda tests: find(tests, self.sdk)['properties'][1].__setitem__(
                    'value', 121)),
                'sdk-timeout-bool': (self.sdk, lambda tests: find(tests, self.sdk)['properties'][1].__setitem__(
                    'value', True)),
                'sdk-timeout-missing': (self.sdk, lambda tests: find(tests, self.sdk)['properties'].pop(1)),
                'sdk-skip-return-code': (self.sdk, lambda tests: prop(
                    tests, self.sdk, 'SKIP_RETURN_CODE', 77)),
                'sdk-disabled': (self.sdk, lambda tests: prop(tests, self.sdk, 'DISABLED', True)),
                'sdk-will-fail': (self.sdk, lambda tests: prop(tests, self.sdk, 'WILL_FAIL', True)),
            }
            for label, (name, mutate) in mutations.items():
                changed = copy.deepcopy(document)
                mutate(changed['tests'])
                with self.subTest(path_class=path_class.__name__, label=label), \
                     self.assertRaisesRegex(ValueError, name):
                    runner.validate_conditional_commands(
                        changed, cache, root, python, build, path_class)


class RequiredCommandFixtureSourceTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent
    fixture_sources = {
        'cmake/require_success_marker.cmake':
            ('backend_capability_matrix', 'backend_capability_selection',
             'backend_capability_refusals', 'media_surface_contract',
             'measured_backend_selection_contract'),
        'tests/fixtures/macos-filmscan3/flat.cfhd':
            ('metal_packet_capture_evidence', 'wavelet_simd_packets'),
        'tests/fixtures/standalone': ('standalone_oracle_fixtures',),
        'tests/fixtures/windows-oracle': ('standalone_windows_oracle_replay',),
        'tests/verify_filmscan3_fixtures.cmake': ('filmscan3_fixture_integrity',),
        'tests/verify_oracle_fixtures.cmake': ('standalone_oracle_fixtures',),
    }
    fixture_directories = frozenset((
        'tests/fixtures/standalone',
        'tests/fixtures/windows-oracle',
    ))

    @staticmethod
    def command_source_bindings(specs=None, path_class=PurePosixPath):
        if specs is None:
            specs = runner.REQUIRED_COMMAND_SPECS
        bindings = {}
        for name, (templates, _labels, _timeout) in specs.items():
            for template in templates:
                for match in source_guard.SOURCE_PATTERN.finditer(template):
                    relative = match.group(1).lstrip('/')
                    path = source_guard.normalize_command_source(relative, path_class)
                    bindings.setdefault(path, set()).add(name)
        return bindings

    def test_six_non_file_command_source_paths_are_present(self):
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 166)
        bindings = self.command_source_bindings()
        paths = sorted(bindings)
        self.assertEqual(len(paths), 77)
        self.assertNotIn('..', paths)
        self.assertFalse(any(Path(path).is_absolute() or '\\' in path for path in paths))
        py_json = tuple(path for path in paths if path.endswith(('.py', '.json')))
        self.assertEqual(len(py_json), 71)
        self.assertEqual(sum(path.endswith('.py') for path in py_json), 66)
        self.assertEqual(sum(path.endswith('.json') for path in py_json), 5)
        self.assertEqual(
            py_json, source_guard.required_command_source_paths(runner.REQUIRED_COMMAND_SPECS))
        remaining = tuple(path for path in paths if path not in py_json)
        self.assertEqual(remaining, tuple(sorted(self.fixture_sources)))
        self.assertEqual(len(remaining), 6)
        for relative in remaining:
            target = self.root.joinpath(*relative.split('/'))
            if relative in self.fixture_directories:
                self.assertTrue(target.is_dir(), relative)
                self.assertFalse(target.is_file(), relative)
            else:
                self.assertTrue(target.is_file(), relative)
                self.assertFalse(target.is_dir(), relative)
        for path_class in (PurePosixPath, PureWindowsPath):
            with self.subTest(path_class=path_class.__name__):
                self.assertEqual(
                    self.command_source_bindings(path_class=path_class), bindings)

    def test_six_fixture_paths_keep_their_command_bindings(self):
        bindings = self.command_source_bindings()
        expected = {path: set(names) for path, names in self.fixture_sources.items()}
        self.assertEqual({path: bindings[path] for path in expected}, expected)
        commands = set().union(*expected.values())
        self.assertEqual(len(commands), 10)
        self.assertTrue(commands <= set(runner.REQUIRED_COMMAND_SPECS))
        self.assertEqual(sum(len(bindings[path]) for path in expected), 11)
        occurrences = 0
        for name in commands:
            for template in runner.REQUIRED_COMMAND_SPECS[name][0]:
                for match in source_guard.SOURCE_PATTERN.finditer(template):
                    relative = match.group(1).lstrip('/')
                    if source_guard.normalize_command_source(relative) in expected:
                        occurrences += 1
        self.assertEqual(occurrences, 11)
        self.assertFalse(set(expected) & set(source_guard.required_command_source_paths()))


class RequiredCommandFixtureSourceGuardTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent
    fixture_files = (
        'cmake/require_success_marker.cmake',
        'tests/verify_filmscan3_fixtures.cmake',
        'tests/fixtures/macos-filmscan3/flat.cfhd',
        'tests/verify_oracle_fixtures.cmake',
    )
    fixture_directories = (
        'tests/fixtures/standalone',
        'tests/fixtures/windows-oracle',
    )
    representative_fixtures = (
        'tests/fixtures/standalone',
        'tests/verify_oracle_fixtures.cmake',
    )

    def all_source_paths(self, path_class=PurePosixPath):
        paths = set()
        for templates, _labels, _timeout in runner.REQUIRED_COMMAND_SPECS.values():
            for template in templates:
                for match in source_guard.SOURCE_PATTERN.finditer(template):
                    relative = match.group(1).lstrip('/')
                    paths.add(source_guard.normalize_command_source(relative, path_class))
        return paths

    def test_six_fixture_source_paths_and_their_kinds_are_complete(self):
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 166)
        with_path = root_tokens = 0
        for templates, _labels, _timeout in runner.REQUIRED_COMMAND_SPECS.values():
            for template in templates:
                for group in re.findall(r'\{source\}(/[^{}\s]*)?', template):
                    if group:
                        with_path += 1
                    else:
                        root_tokens += 1
        self.assertEqual((with_path, root_tokens), (110, 2))
        source_paths = self.all_source_paths()
        self.assertEqual(len(source_paths), 77)
        py_json = source_guard.required_command_source_paths(runner.REQUIRED_COMMAND_SPECS)
        self.assertEqual(len(py_json), 71)
        self.assertEqual(sum(path.endswith('.py') for path in py_json), 66)
        self.assertEqual(sum(path.endswith('.json') for path in py_json), 5)
        remaining = source_paths - set(py_json)
        expected = set(self.fixture_files) | set(self.fixture_directories)
        self.assertEqual(remaining, expected)
        self.assertEqual(len(remaining), 6)
        entries = fixture_guard.required_command_fixture_source_paths(
            runner.REQUIRED_COMMAND_SPECS)
        self.assertEqual(len(entries), 6)
        self.assertEqual(tuple(sorted(path for path, _directory in entries if _directory)),
                         tuple(sorted(self.fixture_directories)))
        self.assertEqual(tuple(sorted(path for path, directory in entries if not directory)),
                         tuple(sorted(self.fixture_files)))
        self.assertEqual(tuple(path for path, _directory in entries), tuple(sorted(remaining)))
        self.assertEqual(sum(directory for _path, directory in entries), 2)
        self.assertEqual(sum(not directory for _path, directory in entries), 4)
        bindings = {}
        occurrences = 0
        for name, (templates, _labels, _timeout) in runner.REQUIRED_COMMAND_SPECS.items():
            for template in templates:
                for match in source_guard.SOURCE_PATTERN.finditer(template):
                    relative = match.group(1).lstrip('/')
                    normalized = source_guard.normalize_command_source(relative)
                    if normalized in expected:
                        bindings.setdefault(normalized, set()).add(name)
                        occurrences += 1
        commands = set().union(*bindings.values())
        self.assertEqual(len(commands), 10)
        self.assertTrue(commands <= set(runner.REQUIRED_COMMAND_SPECS))
        self.assertEqual(occurrences, 11)
        self.assertEqual(sum(len(names) for names in bindings.values()), 11)
        self.assertFalse(remaining & set(py_json))
        self.assertEqual(len(remaining | set(py_json)), 77)
        self.assertNotIn('..', remaining)
        self.assertFalse(any(Path(path).is_absolute() or '\\' in path for path in remaining))
        self.assertFalse(any(':' in path for path in remaining))
        for path_class in (PurePosixPath, PureWindowsPath):
            with self.subTest(path_class=path_class.__name__):
                self.assertEqual(
                    fixture_guard.required_command_fixture_source_paths(
                        runner.REQUIRED_COMMAND_SPECS, path_class),
                    entries)
        self.assertEqual(
            fixture_guard.check_required_command_fixture_sources(self.root), 6)
        result = subprocess.run(
            [sys.executable, '-B',
             str(self.root / 'ci' / 'check_required_command_fixture_sources.py'),
             str(self.root)],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         'Required standalone command fixture sources: 6')
        self.assertEqual(result.stderr, '')

    def test_missing_or_wrong_type_fixture_source_is_refused(self):
        py_json = source_guard.required_command_source_paths()
        entries = fixture_guard.required_command_fixture_source_paths()
        self.assertEqual(len(py_json), 71)
        self.assertEqual(len(entries), 6)
        helper = self.root / 'ci' / 'check_required_command_fixture_sources.py'
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            for relative in py_json:
                target = tree.joinpath(*relative.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('placeholder\n', encoding='utf-8')
            for relative, is_directory in entries:
                target = tree.joinpath(*relative.split('/'))
                if is_directory:
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text('placeholder\n', encoding='utf-8')
            self.assertEqual(
                fixture_guard.check_required_command_fixture_sources(tree), 6)
            for relative, is_directory in entries:
                target = tree.joinpath(*relative.split('/'))
                expected = ('Required standalone command fixture source is not a directory: '
                            if is_directory else
                            'Required standalone command fixture source missing: ') + relative
                if is_directory:
                    target.rmdir()
                else:
                    target.unlink()
                with self.subTest(missing=relative), self.assertRaises(ValueError) as caught:
                    fixture_guard.check_required_command_fixture_sources(tree)
                self.assertEqual(str(caught.exception), expected)
                if relative in self.representative_fixtures:
                    result = subprocess.run(
                        [sys.executable, '-B', str(helper), str(tree)],
                        capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.stderr.strip(), expected)
                    self.assertNotIn(str(tree), result.stderr)
                if is_directory:
                    target.mkdir()
                else:
                    target.write_text('placeholder\n', encoding='utf-8')
            for relative, is_directory in entries:
                target = tree.joinpath(*relative.split('/'))
                expected = (
                    'Required standalone command fixture source is not a directory: '
                    if is_directory else
                    'Required standalone command fixture source missing: ') + relative
                if is_directory:
                    target.rmdir()
                    target.write_text('placeholder\n', encoding='utf-8')
                else:
                    target.unlink()
                    target.mkdir()
                with self.subTest(wrong_type=relative), self.assertRaises(ValueError) as caught:
                    fixture_guard.check_required_command_fixture_sources(tree)
                self.assertEqual(str(caught.exception), expected)
                if relative in self.representative_fixtures:
                    result = subprocess.run(
                        [sys.executable, '-B', str(helper), str(tree)],
                        capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.stderr.strip(), expected)
                if is_directory:
                    target.unlink()
                    target.mkdir()
                else:
                    target.rmdir()
                    target.write_text('placeholder\n', encoding='utf-8')

    def test_cmake_runs_the_fixture_source_guard_after_the_command_source_guard(self):
        cmake = (self.root / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertEqual(cmake.count('# Issue #303 S14:'), 1)
        guard = cmake.split('# Issue #303 S14:', 1)[1]
        self.assertLess(cmake.index('# Issue #303 S12:'), cmake.index('# Issue #303 S14:'))
        self.assertLess(cmake.index('# Issue #303 S14:'),
                        cmake.index('add_test(NAME rgb444_packet_probe'))
        guard = guard.split('add_test(NAME rgb444_packet_probe', 1)[0]
        self.assertIn('execute_process(', guard)
        self.assertIn('COMMAND "${Python3_EXECUTABLE}" -B', guard)
        self.assertIn('"${PROJECT_SOURCE_DIR}/ci/check_required_command_fixture_sources.py"', guard)
        self.assertIn('"${PROJECT_SOURCE_DIR}"', guard)
        self.assertIn('if(NOT required_command_fixture_sources_result STREQUAL "0")', guard)
        self.assertIn('message(FATAL_ERROR "${required_command_fixture_sources_error}")', guard)
        self.assertNotIn('add_test(', guard)
        self.assertNotIn('check_required_command_fixture_sources', runner.REQUIRED)
        self.assertNotIn('check_required_command_fixture_sources', runner.REQUIRED_COMMAND_SPECS)
        helper = (self.root / 'ci' /
                  'check_required_command_fixture_sources.py').read_text(encoding='utf-8')
        self.assertIn('from .check_required_command_sources import (', helper)
        self.assertIn('from check_required_command_sources import (', helper)
        self.assertIn('from .run_standalone import REQUIRED_COMMAND_SPECS', helper)
        self.assertIn('from run_standalone import REQUIRED_COMMAND_SPECS', helper)
        self.assertNotIn('subprocess', helper)


class RequiredCommandFixtureContentTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    FIXTURE_FILES = (
        'cmake/require_success_marker.cmake',
        'tests/fixtures/macos-filmscan3/flat.cfhd',
        'tests/verify_filmscan3_fixtures.cmake',
        'tests/verify_oracle_fixtures.cmake',
    )
    FIXTURE_DIRECTORIES = (
        'tests/fixtures/standalone',
        'tests/fixtures/windows-oracle',
    )
    # Size and SHA-256 of the committed blobs. The two .cmake files and two
    # manifest.json files are text without a gitattributes pin, so a Windows
    # checkout with core.autocrlf=true rewrites their LF line endings and
    # changes the raw bytes; line endings are normalized before pinning.
    FIXTURE_FILE_CONTENT = {
        'cmake/require_success_marker.cmake':
            (2131, '33003619e64754e86276c1b803640c33c91b143b0b9f840f19f2c522edebfcbc'),
        'tests/fixtures/macos-filmscan3/flat.cfhd':
            (185648, 'd75e6af7980558e42a520e8ce3bd3513626a854c3210da1c8b78240f4d75d6df'),
        'tests/verify_filmscan3_fixtures.cmake':
            (806, '2be073a8a4047575aa647e6334e3ff2d895baa01c52f21a9a2668e99ea4c1004'),
        'tests/verify_oracle_fixtures.cmake':
            (2066, '70b56b8f415bdc85ce9986e0edfdaf3507f63f34bf6ab82b56ed0dcffe546ca8'),
    }
    MANIFEST_SIZES = {
        'tests/fixtures/standalone': 2035,
        'tests/fixtures/windows-oracle': 1648,
    }
    MANIFEST_FILE_COUNTS = {
        'tests/fixtures/standalone': 12,
        'tests/fixtures/windows-oracle': 8,
    }
    LFS_POINTER_PREFIX = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def committed_text_bytes(data):
        return data.replace(b'\r\n', b'\n')

    def test_three_fixture_files_are_non_empty_and_not_git_lfs_pointers(self):
        self.assertEqual(tuple(sorted(self.FIXTURE_FILES)),
                         tuple(sorted(self.FIXTURE_FILE_CONTENT)))
        self.assertEqual(len(self.FIXTURE_FILES), 4)
        checked = {}
        for relative in self.FIXTURE_FILES:
            target = self.root.joinpath(*relative.split('/'))
            self.assertTrue(target.is_file(), relative)
            self.assertFalse(target.is_dir(), relative)
            data = target.read_bytes()
            if relative.endswith('.cfhd'):
                committed = data
            else:
                committed = self.committed_text_bytes(data)
            expected_size, expected_sha256 = self.FIXTURE_FILE_CONTENT[relative]
            self.assertNotEqual(len(committed), 0, relative)
            self.assertFalse(committed.startswith(self.LFS_POINTER_PREFIX), relative)
            self.assertEqual(len(committed), expected_size, relative)
            self.assertEqual(hashlib.sha256(committed).hexdigest(), expected_sha256, relative)
            checked[relative] = committed
        manifest = json.loads(
            (self.root / 'tests/fixtures/macos-filmscan3/manifest.json').read_text(
                encoding='utf-8'))
        sample = manifest['samples'][0]
        flat = checked['tests/fixtures/macos-filmscan3/flat.cfhd']
        self.assertEqual(sample['file'], 'flat.cfhd')
        self.assertEqual(sample['byte_length'], len(flat))
        self.assertEqual(sample['byte_length'], 185648)
        self.assertEqual(sample['sha256'], hashlib.sha256(flat).hexdigest())
        self.assertEqual(
            sample['sha256'],
            self.FIXTURE_FILE_CONTENT['tests/fixtures/macos-filmscan3/flat.cfhd'][1])

    def test_two_fixture_manifests_declare_twenty_matching_files(self):
        self.assertEqual(tuple(sorted(self.FIXTURE_DIRECTORIES)),
                         tuple(sorted(self.MANIFEST_SIZES)))
        self.assertEqual(tuple(sorted(self.MANIFEST_SIZES)),
                         tuple(sorted(self.MANIFEST_FILE_COUNTS)))
        self.assertEqual(len(self.FIXTURE_DIRECTORIES), 2)
        declared_total = 0
        matched_total = 0
        for relative in self.FIXTURE_DIRECTORIES:
            directory = self.root.joinpath(*relative.split('/'))
            self.assertTrue(directory.is_dir(), relative)
            manifest_path = directory / 'manifest.json'
            self.assertTrue(manifest_path.is_file(), str(manifest_path))
            raw = manifest_path.read_bytes()
            self.assertEqual(len(self.committed_text_bytes(raw)), self.MANIFEST_SIZES[relative],
                             relative)
            manifest = json.loads(raw.decode('utf-8'))
            self.assertIsInstance(manifest, dict, relative)
            files = manifest['files']
            self.assertIsInstance(files, list, relative)
            self.assertEqual(len(files), self.MANIFEST_FILE_COUNTS[relative], relative)
            declared_total += len(files)
            names = [entry['file'] for entry in files]
            self.assertEqual(len(names), len(set(names)), relative)
            for entry in files:
                self.assertTrue({'file', 'bytes', 'sha256'} <= set(entry), relative)
                data = directory.joinpath(*entry['file'].split('/')).read_bytes()
                self.assertNotEqual(len(data), 0, str(entry['file']))
                self.assertEqual(len(data), entry['bytes'], str(entry['file']))
                self.assertEqual(hashlib.sha256(data).hexdigest(), entry['sha256'],
                                 str(entry['file']))
                matched_total += 1
        self.assertEqual(declared_total, 20)
        self.assertEqual(matched_total, 20)


class RequiredCommandFixturePathHygieneTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    FIXTURE_PATHS = {
        'cmake/require_success_marker.cmake': 'file',
        'tests/fixtures/macos-filmscan3/flat.cfhd': 'file',
        'tests/verify_filmscan3_fixtures.cmake': 'file',
        'tests/verify_oracle_fixtures.cmake': 'file',
        'tests/fixtures/standalone': 'directory',
        'tests/fixtures/windows-oracle': 'directory',
    }
    MANIFEST_DECLARATIONS = {
        'tests/fixtures/standalone/manifest.json': (12, 0, 0),
        'tests/fixtures/windows-oracle/manifest.json': (8, 0, 0),
        'tests/fixtures/macos-filmscan3/manifest.json': (0, 2, 9),
    }
    DECLARATION_FIELDS = {
        'files': ('file', True),
        'samples': ('file', True),
        'sources': ('path', False),
    }
    METADATA_FIELDS = frozenset((
        'copyright', 'license', 'encoder_commit', 'decoder', 'run_url', 'commit',
        'log_sha256', 'oracle', 'producer', 'base_commit',
    ))
    TOTAL_DECLARED_PATHS = 31
    TOTAL_FIXTURE_PATHS = 6

    @classmethod
    def declared_manifest_entries(cls, manifest, manifest_root, repository_root):
        if not isinstance(manifest, dict):
            raise ValueError('Required standalone fixture manifest is not an object')
        unknown = set(manifest) - set(cls.DECLARATION_FIELDS) - cls.METADATA_FIELDS
        if unknown:
            raise ValueError(
                'Required standalone fixture manifest has an unknown field: '
                + ', '.join(sorted(unknown)))
        entries = []
        for field, (key, single_component) in cls.DECLARATION_FIELDS.items():
            if field not in manifest:
                continue
            values = manifest[field]
            if not isinstance(values, list):
                raise ValueError(
                    'Required standalone fixture manifest field is not a list: ' + field)
            root = manifest_root if field in ('files', 'samples') else repository_root
            for entry in values:
                if not isinstance(entry, dict) or not isinstance(entry.get(key), str):
                    raise ValueError(
                        'Required standalone fixture manifest entry is invalid: ' + field)
                entries.append((field, entry[key], root, single_component))
        return entries

    @staticmethod
    def checked_fixture_path(root, relative, kind, single_component=False):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(relative, str) or not relative:
            raise ValueError('Required standalone fixture path is unsafe: ' + label)
        windows = PureWindowsPath(relative)
        if (relative.startswith('/') or windows.is_absolute() or windows.drive
                or '\\' in relative):
            raise ValueError('Required standalone fixture path is unsafe: ' + label)
        parts = relative.split('/')
        if any(part in ('', '.', '..') for part in parts):
            raise ValueError('Required standalone fixture path is unsafe: ' + label)
        if single_component and len(parts) != 1:
            raise ValueError('Required standalone fixture path is unsafe: ' + label)
        target = root.joinpath(*parts)
        current = root
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise ValueError('Required standalone fixture path is a symlink: ' + label)
        resolved_root = root.resolve()
        resolved_target = target.resolve()
        if resolved_target != resolved_root and resolved_root not in resolved_target.parents:
            raise ValueError(
                'Required standalone fixture path escapes its root: ' + label)
        if kind == 'file':
            if not target.is_file():
                raise ValueError('Required standalone fixture file is missing: ' + label)
        elif kind == 'directory':
            if not target.is_dir():
                raise ValueError(
                    'Required standalone fixture directory is missing: ' + label)
        else:
            raise ValueError('Required standalone fixture kind is unknown: ' + label)
        return target

    def test_six_fixture_paths_are_safe_symlink_free_and_inside_the_repository(self):
        self.assertEqual(len(self.FIXTURE_PATHS), 6)
        self.assertEqual(sum(kind == 'file' for kind in self.FIXTURE_PATHS.values()), 4)
        self.assertEqual(sum(kind == 'directory' for kind in self.FIXTURE_PATHS.values()), 2)
        targets = []
        for relative, kind in self.FIXTURE_PATHS.items():
            self.assertNotIn('\\', relative)
            self.assertNotIn('..', relative)
            self.assertFalse(relative.startswith('/') or relative.startswith('.'))
            self.assertEqual(relative, str(PurePosixPath(relative)))
            target = self.checked_fixture_path(self.root, relative, kind)
            self.assertFalse(target.is_symlink(), relative)
            self.assertTrue(target.resolve().is_relative_to(self.root.resolve()), relative)
            if kind == 'file':
                self.assertTrue(target.is_file(), relative)
                self.assertFalse(target.is_dir(), relative)
            else:
                self.assertTrue(target.is_dir(), relative)
                self.assertFalse(target.is_file(), relative)
            targets.append(target.resolve())
        self.assertEqual(len(targets), 6)
        self.assertEqual(len(set(targets)), 6)

    def test_three_manifests_declare_only_safe_existing_non_symlink_paths(self):
        self.assertEqual(len(self.MANIFEST_DECLARATIONS), 3)
        self.assertEqual(sum(sum(counts) for counts in self.MANIFEST_DECLARATIONS.values()),
                         self.TOTAL_DECLARED_PATHS)
        declared_total = 0
        checked_total = 0
        unique_declared = set()
        fixture_targets = {
            self.checked_fixture_path(self.root, relative, kind).resolve()
            for relative, kind in self.FIXTURE_PATHS.items()
        }
        for manifest_relative, counts in self.MANIFEST_DECLARATIONS.items():
            manifest_path = self.root.joinpath(*manifest_relative.split('/'))
            self.assertTrue(manifest_path.is_file(), manifest_relative)
            self.assertFalse(manifest_path.is_symlink(), manifest_relative)
            self.assertFalse(manifest_path.parent.is_symlink(), manifest_relative)
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            manifest_root = manifest_path.parent
            entries = self.declared_manifest_entries(manifest, manifest_root, self.root)
            per_field = {
                field: sum(entry[0] == field for entry in entries)
                for field in self.DECLARATION_FIELDS
            }
            self.assertEqual(
                (per_field['files'], per_field['samples'], per_field['sources']), counts,
                manifest_relative)
            self.assertEqual(len(entries), sum(counts), manifest_relative)
            declared_total += len(entries)
            paths_in_manifest = [entry[1] + '\0' + str(entry[3]) for entry in entries]
            self.assertEqual(len(paths_in_manifest), len(set(paths_in_manifest)),
                             manifest_relative)
            for field, relative, entry_root, single_component in entries:
                target = self.checked_fixture_path(
                    entry_root, relative, 'file', single_component)
                resolved = target.resolve()
                self.assertTrue(resolved.is_relative_to(entry_root.resolve()), relative)
                if field in ('files', 'samples'):
                    self.assertEqual(entry_root, manifest_root, relative)
                    self.assertTrue(resolved.is_relative_to(manifest_root.resolve()),
                                    relative)
                else:
                    self.assertEqual(entry_root, self.root, relative)
                unique_declared.add(resolved)
                checked_total += 1
        self.assertEqual(declared_total, 31)
        self.assertEqual(checked_total, 31)
        self.assertEqual(len(unique_declared), 31)
        combined = unique_declared | fixture_targets
        self.assertEqual(len(combined), 36)
        flat = (self.root / 'tests/fixtures/macos-filmscan3/flat.cfhd').resolve()
        self.assertEqual(len(unique_declared & fixture_targets), 1)
        self.assertIn(flat, unique_declared & fixture_targets)
        macos = json.loads(
            (self.root / 'tests/fixtures/macos-filmscan3/manifest.json').read_text(
                encoding='utf-8'))
        self.assertNotIn('files', macos)
        self.assertEqual(len(macos['samples']), 2)
        self.assertEqual(len(macos['sources']), 9)
        for entry in macos['samples']:
            self.assertIn('sha256', entry)
            self.assertIn('expected_sdk_normalized_sha256', entry)
        for entry in macos['sources']:
            self.assertEqual(set(entry), {'path', 'sha256'})

    def test_path_hygiene_refuses_traversal_absolute_backslash_and_symlinks(self):
        unsafe_names = (
            '', '.', './flat.cfhd', '../outside.cfhd', 'a/../../outside.cfhd',
            '/tmp/outside.cfhd', 'C:/outside.cfhd', 'C:x', 'C:\\outside.cfhd',
            'sub\\outside.cfhd', 'sub/flat.cfhd',
        )
        self.assertEqual(len(unsafe_names), 11)
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            (tree / 'flat.cfhd').write_bytes(b'inside')
            (tree / 'outside.cfhd').write_bytes(b'outside')
            (tree / 'outside').mkdir()
            (tree / 'outside' / 'x.h').write_bytes(b'outside')
            (tree / 'include').mkdir()
            (tree / 'sub').mkdir()
            (tree / 'sub' / 'flat.cfhd').write_bytes(b'inside')
            for relative in unsafe_names:
                with self.subTest(relative=relative):
                    with self.assertRaisesRegex(ValueError, 'is unsafe'):
                        self.checked_fixture_path(
                            tree, relative, 'file',
                            single_component=(relative == 'sub/flat.cfhd'))
            for relative in ('flat.cfhd', 'sub/flat.cfhd'):
                with self.subTest(accepted=relative):
                    self.assertTrue(self.checked_fixture_path(
                        tree, relative, 'file',
                        single_component=(relative == 'flat.cfhd')).is_file())
            symlink_cases = (
                ('linked-file.cfhd', 'file', 'linked-file.cfhd', 'outside.cfhd', False),
                ('linked-dir', 'directory', 'linked-dir', 'outside', True),
                ('include/link/x.h', 'file', 'include/link', 'outside', True),
            )
            for relative, kind, link_relative, target, is_directory in symlink_cases:
                with self.subTest(relative=relative):
                    link = tree.joinpath(*link_relative.split('/'))
                    try:
                        os.symlink(
                            tree.joinpath(*target.split('/')), link,
                            target_is_directory=is_directory)
                    except OSError:
                        self.skipTest('symlink unavailable')
                    self.assertTrue(link.is_symlink(), link_relative)
                    with self.assertRaisesRegex(ValueError, 'is a symlink'):
                        self.checked_fixture_path(tree, relative, kind)


class RequiredCommandFixtureSampleSourceTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    manifest_path = 'tests/fixtures/macos-filmscan3/manifest.json'
    sample_files = {
        'flat.cfhd': (
            0, 185648,
            'd75e6af7980558e42a520e8ce3bd3513626a854c3210da1c8b78240f4d75d6df',
            '760ea8d69feb7f0d9bc12a2ebcc0d4ed037deea9c85391e289021b4ce4bd74b9',
            '229dd7c474133b718808236b81796536e05a90d6babaa936e90226abca4313f3'),
        'gradient.cfhd': (
            3, 315720,
            '5e8ea4785c00dd6406e85be7ddee426dd093e1007aca7effa9e1aff4f95aa1ca',
            'b1a98238671a4911a493c980a7f42edd65ba2c1326e6afa64e6839759071ee57',
            '92c69dfed95cc1c6b164a4000a8c7c071f2c07593b9283841093ae3bffc0d33d'),
    }
    source_paths = (
        'include/hypercine/filmscan3.h',
        'include/hypercine/standalone.h',
        'src/cpu/filmscan3_frontend.cpp',
        'src/core/filmscan3_encoder.cpp',
        'src/cpu/wavelet_cpu.cpp',
        'src/cpu/standalone_frontend.cpp',
        'src/core/standalone_encoder.cpp',
        'src/core/standalone_codebook.h',
        'tools/hypercine_encode_filmscan3.cpp',
    )
    source_matches = frozenset(('src/core/standalone_codebook.h',))
    source_mismatches = frozenset((
        'include/hypercine/filmscan3.h',
        'include/hypercine/standalone.h',
        'src/cpu/filmscan3_frontend.cpp',
        'src/core/filmscan3_encoder.cpp',
        'src/cpu/wavelet_cpu.cpp',
        'src/cpu/standalone_frontend.cpp',
        'src/core/standalone_encoder.cpp',
        'tools/hypercine_encode_filmscan3.cpp',
    ))
    sample_fields = frozenset((
        'file', 'frame_index', 'width', 'height', 'byte_length', 'sha256',
        'input_sha256', 'expected_sdk_normalized_sha256',
    ))
    source_fields = frozenset(('path', 'sha256'))
    evidence_fields = frozenset(('sha256', 'input_sha256',
                                 'expected_sdk_normalized_sha256'))
    lfs_pointer_prefix = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def committed_text_bytes(data):
        return data.replace(b'\r\n', b'\n')

    @staticmethod
    def hex_digest(value):
        return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None

    @classmethod
    def sample_binding(cls, entry, directory, frame_index, byte_length, digest,
                       input_digest, sdk_digest):
        if not isinstance(entry, dict) or set(entry) != cls.sample_fields:
            raise ValueError('Filmscan3 sample entry fields differ')
        name = entry['file']
        label = name if isinstance(name, str) and name else '<non-string>'
        if (not isinstance(name, str) or not name or name in ('.', '..')
                or '/' in name or '\\' in name):
            raise ValueError('Filmscan3 sample file name is unsafe: ' + label)
        target = directory / name
        if not target.is_file():
            raise ValueError('Filmscan3 sample file is missing: ' + label)
        data = target.read_bytes()
        if not data:
            raise ValueError('Filmscan3 sample file is empty: ' + label)
        if data.startswith(cls.lfs_pointer_prefix):
            raise ValueError('Filmscan3 sample is a Git LFS pointer: ' + label)
        if len(data) != byte_length or entry['byte_length'] != byte_length:
            raise ValueError('Filmscan3 sample size differs: ' + label)
        actual = hashlib.sha256(data).hexdigest()
        if actual != digest or entry['sha256'] != digest:
            raise ValueError('Filmscan3 sample digest differs: ' + label)
        if entry['frame_index'] != frame_index:
            raise ValueError('Filmscan3 sample metadata differs: ' + label)
        if entry['width'] != 1920 or entry['height'] != 1080:
            raise ValueError('Filmscan3 sample geometry differs: ' + label)
        for key, pin in (('input_sha256', input_digest),
                         ('expected_sdk_normalized_sha256', sdk_digest)):
            if not cls.hex_digest(entry[key]) or not cls.hex_digest(pin):
                raise ValueError('Filmscan3 sample digest is malformed: ' + label)
            if entry[key] != pin:
                raise ValueError('Filmscan3 sample metadata differs: ' + label)
        return label, len(data), actual

    @classmethod
    def source_binding(cls, entry, root):
        label = entry.get('path') if isinstance(entry, dict) else None
        label = label if isinstance(label, str) and label else '<missing>'
        if not isinstance(entry, dict) or set(entry) != cls.source_fields:
            raise ValueError('Filmscan3 source entry fields differ: ' + label)
        relative = entry['path']
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or '\\' in relative):
            raise ValueError('Filmscan3 source path is unsafe: ' + label)
        parts = relative.split('/')
        if any(part in ('', '.', '..') for part in parts):
            raise ValueError('Filmscan3 source path is unsafe: ' + label)
        if not cls.hex_digest(entry['sha256']):
            raise ValueError('Filmscan3 source digest is malformed: ' + relative)
        target = root.joinpath(*parts)
        if not target.is_file():
            raise ValueError('Filmscan3 source file is missing: ' + relative)
        data = cls.committed_text_bytes(target.read_bytes())
        if not data:
            raise ValueError('Filmscan3 source file is empty: ' + relative)
        return relative, len(data), hashlib.sha256(data).hexdigest()

    def test_two_filmscan3_samples_match_manifest_bytes_and_hashes(self):
        manifest_path = self.root / self.manifest_path
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertIsInstance(manifest, dict)
        samples = manifest['samples']
        self.assertIsInstance(samples, list)
        self.assertEqual(len(samples), 2)
        names = [entry['file'] for entry in samples]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(self.sample_files))
        directory = manifest_path.parent
        checked = 0
        for entry in samples:
            with self.subTest(sample=entry['file']):
                frame_index, byte_length, digest, input_digest, sdk_digest = (
                    self.sample_files[entry['file']])
                name, size, actual = self.sample_binding(
                    entry, directory, frame_index, byte_length, digest,
                    input_digest, sdk_digest)
                self.assertEqual(name, entry['file'])
                self.assertEqual(size, byte_length)
                self.assertEqual(actual, digest)
                self.assertEqual(entry['frame_index'], frame_index)
                self.assertEqual((entry['width'], entry['height']), (1920, 1080))
                self.assertEqual(entry['input_sha256'], input_digest)
                self.assertEqual(entry['expected_sdk_normalized_sha256'], sdk_digest)
                self.assertEqual(
                    len({entry['sha256'], entry['input_sha256'],
                         entry['expected_sdk_normalized_sha256']}), 3)
                checked += 1
        self.assertEqual(checked, 2)
        flat = self.sample_files['flat.cfhd']
        self.assertEqual(
            (flat[1], flat[2]),
            (185648, 'd75e6af7980558e42a520e8ce3bd3513626a854c3210da1c8b78240f4d75d6df'))
        gradient = self.sample_files['gradient.cfhd']
        self.assertEqual((gradient[0], gradient[1]), (3, 315720))

    def test_nine_filmscan3_sources_are_present_with_recorded_manifest_drift(self):
        manifest = json.loads(
            (self.root / self.manifest_path).read_text(encoding='utf-8'))
        sources = manifest['sources']
        self.assertIsInstance(sources, list)
        self.assertEqual(len(sources), 9)
        paths = [entry['path'] for entry in sources]
        self.assertEqual(len(paths), len(set(paths)))
        self.assertEqual(set(paths), set(self.source_paths))
        matches = set()
        mismatches = set()
        checked = 0
        for entry in sources:
            with self.subTest(source=entry['path']):
                path, size, actual = self.source_binding(entry, self.root)
                self.assertNotEqual(size, 0, path)
                checked += 1
                if actual == entry['sha256']:
                    matches.add(path)
                else:
                    mismatches.add(path)
        self.assertEqual(checked, 9)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches, self.source_matches)
        self.assertEqual(len(mismatches), 8)
        self.assertEqual(mismatches, self.source_mismatches)
        self.assertEqual(len(matches) + len(mismatches), 9)
        self.assertEqual(
            self.source_matches | self.source_mismatches, set(self.source_paths))
        self.assertEqual(self.source_matches & self.source_mismatches, set())

    def test_sample_and_source_manifest_mutations_are_refused(self):
        manifest = json.loads(
            (self.root / self.manifest_path).read_text(encoding='utf-8'))
        samples_by_name = {entry['file']: entry for entry in manifest['samples']}
        sources_by_path = {entry['path']: entry for entry in manifest['sources']}
        self.assertEqual(set(samples_by_name), set(self.sample_files))
        self.assertEqual(set(sources_by_path), set(self.source_paths))
        gradient = samples_by_name['gradient.cfhd']
        gradient_pins = self.sample_files['gradient.cfhd']
        source_entry = {
            'path': 'src/inside.h',
            'sha256': hashlib.sha256(b'inside\n').hexdigest(),
        }
        refused = 0
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            samples = tree / 'samples'
            samples.mkdir()
            sample_file = samples / 'gradient.cfhd'
            original = (self.root / self.manifest_path).parent.joinpath(
                'gradient.cfhd').read_bytes()
            self.assertEqual(hashlib.sha256(original).hexdigest(), gradient['sha256'])
            sample_file.write_bytes(original)
            source_file = tree / 'src' / 'inside.h'
            source_file.parent.mkdir()
            source_file.write_bytes(b'inside\n')
            self.assertEqual(
                self.sample_binding(gradient, samples, *gradient_pins),
                ('gradient.cfhd', len(original), gradient['sha256']))
            self.assertEqual(
                self.source_binding(source_entry, tree),
                ('src/inside.h', len(b'inside\n'),
                 hashlib.sha256(b'inside\n').hexdigest()))

            def check_refused(pattern, callback):
                nonlocal refused
                refused += 1
                with self.assertRaises(ValueError) as caught:
                    callback()
                self.assertRegex(str(caught.exception), pattern)
                self.assertNotIn(str(tree), str(caught.exception))

            changed = bytearray(original)
            changed[0] ^= 0xFF
            sample_file.write_bytes(bytes(changed))
            check_refused(r'digest differs',
                          lambda: self.sample_binding(gradient, samples, *gradient_pins))
            sample_file.write_bytes(original[:-1])
            check_refused(r'size differs',
                          lambda: self.sample_binding(gradient, samples, *gradient_pins))
            sample_file.write_bytes(b'')
            check_refused(r'is empty',
                          lambda: self.sample_binding(gradient, samples, *gradient_pins))
            sample_file.write_bytes(
                b'version https://git-lfs.github.com/spec/abc\n')
            check_refused(
                r'Git LFS pointer',
                lambda: self.sample_binding(gradient, samples, *gradient_pins))
            sample_file.unlink()
            check_refused(r'is missing',
                          lambda: self.sample_binding(gradient, samples, *gradient_pins))
            sample_file.write_bytes(original)
            check_refused(
                r'sample metadata differs',
                lambda: self.sample_binding(
                    dict(gradient, frame_index=1), samples, *gradient_pins))
            check_refused(
                r'sample geometry differs',
                lambda: self.sample_binding(
                    dict(gradient, width=1921), samples, *gradient_pins))
            check_refused(
                r'digest differs',
                lambda: self.sample_binding(
                    dict(gradient, sha256='0' * 64), samples, *gradient_pins))

            source_file.unlink()
            check_refused(r'is missing',
                          lambda: self.source_binding(source_entry, tree))
            source_file.write_bytes(b'')
            check_refused(r'is empty',
                          lambda: self.source_binding(source_entry, tree))
            source_file.write_bytes(b'inside\n')
            check_refused(
                r'is unsafe',
                lambda: self.source_binding(
                    dict(source_entry, path='../outside.h'), tree))
            check_refused(
                r'is unsafe',
                lambda: self.source_binding(
                    dict(source_entry, path='/tmp/outside.h'), tree))
            check_refused(
                r'is malformed',
                lambda: self.source_binding(
                    dict(source_entry, sha256='z' * 64), tree))
            check_refused(
                r'fields differ',
                lambda: self.source_binding(dict(source_entry, uid='1234'), tree))
        self.assertEqual(refused, 14)


class RequiredCommandFixtureManifestProvenanceTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    manifests = {
        'tests/fixtures/standalone/manifest.json': (
            2035,
            '8aa35f8da3916876879f72f61c52269bebad47cbdd53429bc499ee707dfecafa',
            5,
            ('files',),
        ),
        'tests/fixtures/windows-oracle/manifest.json': (
            1648,
            'b725618d89c20da2e371cec604b2a5a51167f2d3e04881b583278136036153bb',
            7,
            ('files',),
        ),
        'tests/fixtures/macos-filmscan3/manifest.json': (
            2438,
            'b0e4d8dfd83f2fc15414a5e58dd89b2c0e093a3ee44788ac289fb11b4d6701b7',
            6,
            ('samples', 'sources'),
        ),
    }
    shared = {
        'copyright': 'Copyright (c) 2026 HyperCine Contributors.',
        'license': 'MIT OR Apache-2.0',
    }
    metadata = {
        'tests/fixtures/standalone/manifest.json': dict(shared, **{
            'encoder_commit': 'a0518c0f39649056116eba57547fea1b96457dcf',
            'decoder': 'FFmpeg n8.0 140fd653aed8cad774f991ba083e2d01e86420c7',
        }),
        'tests/fixtures/windows-oracle/manifest.json': dict(shared, **{
            'run_url': 'https://github.com/louis-0hrs/HyperCine/actions/runs/38627689864',
            'commit': 'b905e5038d947c19d4759f992696678e89d4745c',
            'log_sha256': 'bf6fa81f30c9bb0e5522768cf87790568efcb790271b931fbce356a6659f549f',
            'oracle': 'Pristine frozen GoPro SDK on Windows MSVC, TAG_CPU_MAX=1; five fresh instances per format',
        }),
        'tests/fixtures/macos-filmscan3/manifest.json': dict(shared, **{
            'producer': 'Native Apple Silicon autonomous FilmScan3Encoder; no reference tables or headers supplied',
            'base_commit': 'cf7a46dda868a4d65bd96eae71460f3a0258b32d',
        }),
    }
    hex_fields = {
        'encoder_commit': 40,
        'commit': 40,
        'base_commit': 40,
        'log_sha256': 64,
    }
    run_url_pattern = r'https://github\.com/louis-0hrs/HyperCine/actions/runs/[0-9]+'
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def metadata_field(manifest, relative, key, expected, pattern=None):
        value = manifest.get(key)
        if not isinstance(value, str):
            raise ValueError(
                'Fixture manifest metadata is not a string: '
                + relative + ':' + key)
        if pattern is not None and re.fullmatch(pattern, value) is None:
            raise ValueError(
                'Fixture manifest metadata is malformed: '
                + relative + ':' + key)
        if value != expected:
            raise ValueError(
                'Fixture manifest metadata differs: ' + relative + ':' + key)
        return value

    @classmethod
    def validate_manifest(cls, manifest, relative, expected_keys, list_keys,
                          metadata):
        if not isinstance(manifest, dict):
            raise ValueError(
                'Fixture manifest is not a JSON object: ' + relative)
        if set(manifest) != set(expected_keys):
            raise ValueError('Fixture manifest fields differ: ' + relative)
        for key in list_keys:
            if not isinstance(manifest[key], list):
                raise ValueError(
                    'Fixture manifest list field is not a list: '
                    + relative + ':' + key)
        for key, expected in metadata.items():
            pattern = None
            if key == 'run_url':
                pattern = cls.run_url_pattern
            elif key in cls.hex_fields:
                pattern = r'[0-9a-f]{%d}' % cls.hex_fields[key]
            cls.metadata_field(manifest, relative, key, expected, pattern)
        return manifest

    @classmethod
    def manifest_binding(cls, root, relative, byte_length, digest,
                         expected_keys, list_keys=(), metadata=None):
        if not relative or relative.startswith('/') or '\\' in relative:
            raise ValueError('Fixture manifest path is unsafe: ' + relative)
        path = root.joinpath(*relative.split('/'))
        if not path.is_file():
            raise ValueError('Fixture manifest is missing: ' + relative)
        raw = path.read_bytes()
        if cls.LFS_PREFIX in raw:
            raise ValueError('Fixture manifest is a Git LFS pointer: ' + relative)
        data = raw.replace(b'\r\n', b'\n')
        if not data:
            raise ValueError('Fixture manifest is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError('Fixture manifest size mismatch: ' + relative)
        actual = hashlib.sha256(data).hexdigest()
        if actual != digest:
            raise ValueError('Fixture manifest digest mismatch: ' + relative)
        try:
            manifest = json.loads(data.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(
                'Fixture manifest is not valid JSON: ' + relative) from error
        if not isinstance(manifest, dict):
            raise ValueError(
                'Fixture manifest is not a JSON object: ' + relative)
        cls.validate_manifest(manifest, relative, expected_keys, list_keys,
                              metadata or {})
        return manifest, len(data), actual

    def expected_keys(self, relative):
        list_keys = self.manifests[relative][3]
        return frozenset(self.metadata[relative]) | frozenset(list_keys)

    def test_three_fixture_manifests_match_pinned_bytes_and_hashes(self):
        self.assertEqual(len(self.manifests), 3)
        total_bytes = 0
        total_keys = 0
        list_fields = 0
        for relative, (byte_length, digest, key_count,
                       list_keys) in self.manifests.items():
            with self.subTest(manifest=relative):
                path = self.root.joinpath(*relative.split('/'))
                self.assertTrue(path.is_file())
                expected_keys = self.expected_keys(relative)
                self.assertEqual(len(expected_keys), key_count)
                manifest, size, actual = self.manifest_binding(
                    self.root, relative, byte_length, digest, expected_keys,
                    list_keys, self.metadata[relative])
                self.assertEqual(size, byte_length)
                self.assertEqual(actual, digest)
                self.assertEqual(set(manifest), expected_keys)
                self.assertEqual(len(manifest), key_count)
                for key in list_keys:
                    self.assertIsInstance(manifest[key], list)
                total_bytes += size
                total_keys += len(manifest)
                list_fields += len(list_keys)
        self.assertEqual(total_bytes, 6121)
        self.assertEqual(total_keys, 18)
        self.assertEqual(list_fields, 4)

    def test_three_fixture_manifests_pin_fourteen_provenance_values(self):
        fields = set()
        occurrences = 0
        hex_values = 0
        list_fields = 0
        for relative, (byte_length, digest, key_count,
                       list_keys) in self.manifests.items():
            with self.subTest(manifest=relative):
                path = self.root.joinpath(*relative.split('/'))
                self.assertTrue(path.is_file())
                manifest = json.loads(
                    path.read_bytes().replace(b'\r\n', b'\n').decode('utf-8'))
                self.assertIsInstance(manifest, dict)
                expected_keys = self.expected_keys(relative)
                self.assertEqual(len(expected_keys), key_count)
                self.assertEqual(set(manifest), expected_keys)
                for key, value in self.metadata[relative].items():
                    self.assertIsInstance(manifest[key], str)
                    self.assertEqual(manifest[key], value)
                    if key in self.shared:
                        self.assertEqual(manifest[key], self.shared[key])
                    if key in self.hex_fields:
                        self.assertIsNotNone(re.fullmatch(
                            r'[0-9a-f]{%d}' % self.hex_fields[key],
                            manifest[key]))
                        hex_values += 1
                    elif key == 'run_url':
                        self.assertEqual(
                            manifest[key],
                            'https://github.com/louis-0hrs/HyperCine/'
                            'actions/runs/38627689864')
                        self.assertIsNotNone(
                            re.fullmatch(self.run_url_pattern, manifest[key]))
                    self.assertIsNone(re.search(
                        r'(?i)(password|passwd|secret|api[_-]?key)',
                        manifest[key]))
                    self.assertIsNone(re.match(
                        r'(/|[A-Za-z]:[\\/]|\\\\)', manifest[key]))
                if relative == 'tests/fixtures/macos-filmscan3/manifest.json':
                    self.assertNotIn('files', manifest)
                else:
                    self.assertNotIn('samples', manifest)
                    self.assertNotIn('sources', manifest)
                fields |= set(self.metadata[relative])
                occurrences += len(self.metadata[relative])
                list_fields += len(list_keys)
        self.assertEqual(occurrences, 14)
        self.assertEqual(len(fields), 10)
        self.assertEqual(fields, frozenset((
            'copyright', 'license', 'encoder_commit', 'decoder', 'run_url',
            'commit', 'log_sha256', 'oracle', 'producer', 'base_commit')))
        self.assertEqual(set(self.shared), frozenset(('copyright', 'license')))
        self.assertEqual(hex_values, 4)
        self.assertEqual(list_fields, 4)
        self.assertEqual(occurrences + list_fields, 18)

    def test_manifest_provenance_mutations_are_refused(self):
        standalone = 'tests/fixtures/standalone/manifest.json'
        oracle = 'tests/fixtures/windows-oracle/manifest.json'
        macos = 'tests/fixtures/macos-filmscan3/manifest.json'
        refused = 0
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            healthy = {}
            for relative in self.manifests:
                target = tree.joinpath(*relative.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                data = (self.root / relative).read_bytes().replace(
                    b'\r\n', b'\n')
                target.write_bytes(data)
                healthy[relative] = data

            def bind(relative):
                byte_length, digest, _, list_keys = self.manifests[relative]
                return self.manifest_binding(
                    tree, relative, byte_length, digest,
                    self.expected_keys(relative), list_keys,
                    self.metadata[relative])

            def validate(relative, manifest):
                list_keys = self.manifests[relative][3]
                return self.validate_manifest(
                    manifest, relative, self.expected_keys(relative),
                    list_keys, self.metadata[relative])

            def check_refused(pattern, callback):
                nonlocal refused
                refused += 1
                with self.assertRaises(ValueError) as caught:
                    callback()
                self.assertRegex(str(caught.exception), pattern)
                self.assertNotIn(str(tree), str(caught.exception))

            def write(relative, data):
                tree.joinpath(*relative.split('/')).write_bytes(data)

            for relative in self.manifests:
                manifest, size, actual = bind(relative)
                self.assertEqual(size, self.manifests[relative][0])
                self.assertEqual(actual, self.manifests[relative][1])
                self.assertIsInstance(manifest, dict)

            parsed = {
                relative: json.loads(healthy[relative].decode('utf-8'))
                for relative in self.manifests
            }

            tree.joinpath(*standalone.split('/')).unlink()
            check_refused(r'is missing', lambda: bind(standalone))
            write(standalone, healthy[standalone])

            changed = bytearray(healthy[standalone])
            changed[0] ^= 0xFF
            write(standalone, bytes(changed))
            check_refused(r'digest mismatch', lambda: bind(standalone))

            write(standalone, healthy[standalone][:-1])
            check_refused(r'size mismatch', lambda: bind(standalone))
            write(standalone, healthy[standalone])

            write(oracle, healthy[oracle] + b' ')
            check_refused(r'size mismatch', lambda: bind(oracle))
            write(oracle, healthy[oracle])

            write(macos, b'')
            check_refused(r'is empty', lambda: bind(macos))
            write(macos, b'version https://git-lfs.github.com/spec/abc\n')
            check_refused(r'Git LFS pointer', lambda: bind(macos))
            write(macos, healthy[macos])

            check_refused(
                r'not a JSON object',
                lambda: validate(standalone, []))
            check_refused(
                r'fields differ',
                lambda: validate(
                    standalone,
                    dict(parsed[standalone], generated_by='mutation')))
            check_refused(
                r'list field is not a list',
                lambda: validate(
                    standalone, dict(parsed[standalone], files={})))

            metadata_cases = (
                (standalone, 'copyright',
                 'Copyright (c) 2025 HyperCine Contributors.',
                 r'metadata differs'),
                (standalone, 'license', 'MIT', r'metadata differs'),
                (standalone, 'encoder_commit', '0' * 39, r'is malformed'),
                (standalone, 'decoder',
                 'FFmpeg n8.0 0000000000000000000000000000000000000000',
                 r'metadata differs'),
                (oracle, 'run_url',
                 'http://github.com/louis-0hrs/HyperCine/'
                 'actions/runs/38627689864',
                 r'is malformed'),
                (oracle, 'commit', '0' * 40, r'metadata differs'),
                (oracle, 'log_sha256', 'z' * 64, r'is malformed'),
                (oracle, 'oracle', 'Unpinned oracle', r'metadata differs'),
                (macos, 'producer', 'Other producer', r'metadata differs'),
                (macos, 'base_commit', '0' * 40, r'metadata differs'),
            )
            for relative, key, value, pattern in metadata_cases:
                check_refused(
                    pattern,
                    lambda relative=relative, key=key, value=value:
                        validate(relative,
                                 dict(parsed[relative], **{key: value})))
        self.assertEqual(refused, 19)


class RequiredCommandFixtureDerivationSyncTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    fixture_commands = {
        'backend_capability_matrix': 1, 'backend_capability_selection': 1,
        'backend_capability_refusals': 1,
        'media_surface_contract': 1,
        'measured_backend_selection_contract': 1,
        'metal_packet_capture_evidence': 1, 'wavelet_simd_packets': 1,
        'standalone_oracle_fixtures': 2, 'standalone_windows_oracle_replay': 1,
        'filmscan3_fixture_integrity': 1,
    }
    root_tokens = {
        ('filmscan3_fixture_integrity', 1): '-DROOT={source}',
        ('upstream_immutable', 4): '{source}',
    }
    root_flags = {('upstream_immutable', 4): '--repo'}
    source_token_pattern = re.compile(r'\{source\}(/[^{}\s]*)?')
    specifications = 166
    fixture_files = 4
    fixture_directories = 2
    fixture_paths = 6
    literal_sets = 4
    path_literals = 24
    file_literals = 16
    directory_literals = 8
    pairwise_comparisons = 6
    source_tokens = 112
    path_tokens = 110
    root_token_count = 2
    py_json_paths = 71
    py_paths = 66
    json_paths = 5
    unique_paths = 77

    @classmethod
    def source_token_bindings(cls, specs=None):
        if specs is None:
            specs = runner.REQUIRED_COMMAND_SPECS
        with_path = []
        roots = {}
        other = 0
        for name, (templates, _labels, _timeout) in specs.items():
            for index, template in enumerate(templates):
                for match in cls.source_token_pattern.finditer(template):
                    if match.group(1) is not None:
                        with_path.append(source_guard.normalize_command_source(
                            match.group(1).lstrip('/')))
                        continue
                    flag = cls.root_flags.get((name, index))
                    if (cls.root_tokens.get((name, index)) != template
                            or (flag is not None and (index == 0 or templates[index - 1] != flag))
                            or (name, index) in roots):
                        raise ValueError(
                            'Required standalone source token is not a path or root token: ' + name)
                    roots[(name, index)] = template
        return with_path, roots, other

    @classmethod
    def literal_fixture_sets(cls):
        source = RequiredCommandFixtureSourceTests
        guard = RequiredCommandFixtureSourceGuardTests
        content = RequiredCommandFixtureContentTests
        hygiene = RequiredCommandFixturePathHygieneTests

        def normalized(paths, files, directories):
            return (tuple(sorted(paths)), tuple(sorted(files)), tuple(sorted(directories)))

        s13_directories = source.fixture_directories
        s14_paths = set(guard.fixture_files) | set(guard.fixture_directories)
        s15_paths = set(content.FIXTURE_FILES) | set(content.FIXTURE_DIRECTORIES)
        s16_files = tuple(path for path, kind in hygiene.FIXTURE_PATHS.items() if kind == 'file')
        s16_directories = tuple(path for path, kind in hygiene.FIXTURE_PATHS.items()
                                if kind == 'directory')
        return (
            normalized(set(source.fixture_sources) | set(s13_directories),
                        set(source.fixture_sources) - set(s13_directories), s13_directories),
            normalized(s14_paths, guard.fixture_files, guard.fixture_directories),
            normalized(s15_paths, content.FIXTURE_FILES, content.FIXTURE_DIRECTORIES),
            normalized(hygiene.FIXTURE_PATHS, s16_files, s16_directories),
        )

    @staticmethod
    def derivation_drift(label):
        raise ValueError('Required standalone fixture derivation drift: ' + label)

    @classmethod
    def check_derivation_sync(cls, derived, literals, roots, specs=None):
        if specs is None:
            specs = runner.REQUIRED_COMMAND_SPECS
        if len(specs) != cls.specifications:
            cls.derivation_drift('specifications')
        if not isinstance(derived, tuple) or len(derived) != 3:
            cls.derivation_drift('derived form')
        with_path, derived_roots, other = derived
        if not isinstance(with_path, list) or not isinstance(derived_roots, dict):
            cls.derivation_drift('derived kind')
        path_tokens = len(with_path)
        root_count = len(derived_roots)
        if path_tokens != cls.path_tokens:
            cls.derivation_drift('path token count')
        if root_count != cls.root_token_count:
            cls.derivation_drift('root token count')
        if other != 0:
            cls.derivation_drift('other token count')
        if path_tokens + root_count + other != cls.source_tokens:
            cls.derivation_drift('source token count')
        unique = tuple(sorted(set(with_path)))
        if len(unique) != cls.unique_paths:
            cls.derivation_drift('unique path count')
        py_paths = tuple(path for path in unique if path.endswith('.py'))
        json_paths = tuple(path for path in unique if path.endswith('.json'))
        py_json = set(py_paths) | set(json_paths)
        if len(py_json) != cls.py_json_paths:
            cls.derivation_drift('py json path count')
        if len(py_paths) != cls.py_paths:
            cls.derivation_drift('py path count')
        if len(json_paths) != cls.json_paths:
            cls.derivation_drift('json path count')
        fixture_paths = tuple(path for path in unique if path not in py_json)
        if len(fixture_paths) != cls.fixture_paths:
            cls.derivation_drift('fixture path count')
        entries = fixture_guard.required_command_fixture_source_paths(specs)
        if tuple(path for path, _directory in entries) != fixture_paths:
            cls.derivation_drift('fixture path kinds')
        derived_files = tuple(sorted(path for path, directory in entries if not directory))
        derived_directories = tuple(sorted(path for path, directory in entries if directory))
        if len(derived_files) != cls.fixture_files:
            cls.derivation_drift('fixture file count')
        if len(derived_directories) != cls.fixture_directories:
            cls.derivation_drift('fixture directory count')
        if not isinstance(roots, dict) or roots != cls.root_tokens:
            cls.derivation_drift('root token bindings')
        if derived_roots != roots:
            cls.derivation_drift('root token bindings')
        for (name, index), template in roots.items():
            if name not in specs:
                cls.derivation_drift('root token command')
            templates = specs[name][0]
            if index >= len(templates) or templates[index] != template:
                cls.derivation_drift('root token argument')
            flag = cls.root_flags.get((name, index))
            if flag is not None and (index == 0 or templates[index - 1] != flag):
                cls.derivation_drift('root token flag')
            if template.count('{source}') != 1:
                cls.derivation_drift('root token form')
            if sum(1 for item in templates if item == template) != 1:
                cls.derivation_drift('root token occurrence')
            if template in unique or template in fixture_paths:
                cls.derivation_drift('root token path overlap')
        if not isinstance(literals, (tuple, list)) or len(literals) != cls.literal_sets:
            cls.derivation_drift('literal set count')
        path_literal_total = 0
        file_literal_total = 0
        directory_literal_total = 0
        normalized = []
        for literal in literals:
            if not isinstance(literal, (tuple, list)) or len(literal) != 3:
                cls.derivation_drift('literal form')
            paths, files, directories = literal
            paths = tuple(sorted(paths))
            files = tuple(sorted(files))
            directories = tuple(sorted(directories))
            if len(paths) != cls.fixture_paths:
                cls.derivation_drift('literal path count')
            path_literal_total += len(paths)
            file_literal_total += len(files)
            directory_literal_total += len(directories)
            if files != derived_files:
                cls.derivation_drift('literal fixture files')
            if directories != derived_directories:
                cls.derivation_drift('literal fixture directories')
            if paths != fixture_paths:
                cls.derivation_drift('literal fixture set')
            if set(files) & set(directories) or set(files) | set(directories) != set(paths):
                cls.derivation_drift('literal fixture partition')
            normalized.append((paths, files, directories))
        if path_literal_total != cls.path_literals:
            cls.derivation_drift('path literal count')
        if file_literal_total != cls.file_literals:
            cls.derivation_drift('file literal count')
        if directory_literal_total != cls.directory_literals:
            cls.derivation_drift('directory literal count')
        pairwise = 0
        for first in range(len(normalized)):
            for second in range(first + 1, len(normalized)):
                pairwise += 1
                if normalized[first] != normalized[second]:
                    cls.derivation_drift('pairwise literal set')
        if pairwise != cls.pairwise_comparisons:
            cls.derivation_drift('pairwise comparison count')
        fixture_set = set(fixture_paths)
        occurrences = {}
        for name, (templates, _labels, _timeout) in specs.items():
            count = 0
            for template in templates:
                for match in cls.source_token_pattern.finditer(template):
                    if match.group(1) is None:
                        continue
                    relative = source_guard.normalize_command_source(
                        match.group(1).lstrip('/'))
                    if relative in fixture_set:
                        count += 1
            if count:
                occurrences[name] = count
        if occurrences != cls.fixture_commands:
            cls.derivation_drift('fixture command bindings')
        if len(occurrences) != len(cls.fixture_commands):
            cls.derivation_drift('fixture command count')
        if sum(occurrences.values()) != sum(cls.fixture_commands.values()):
            cls.derivation_drift('fixture occurrence count')
        return {
            'specifications': len(specs), 'source_tokens': path_tokens + root_count + other,
            'path_tokens': path_tokens, 'root_tokens': root_count, 'other_tokens': other,
            'unique_paths': len(unique), 'py_json_paths': len(py_json),
            'py_paths': len(py_paths), 'json_paths': len(json_paths),
            'fixture_paths': len(fixture_paths), 'fixture_files': len(derived_files),
            'fixture_directories': len(derived_directories), 'literal_sets': len(normalized),
            'path_literals': path_literal_total, 'file_literals': file_literal_total,
            'directory_literals': directory_literal_total, 'pairwise_comparisons': pairwise,
            'fixture_commands': len(occurrences),
            'fixture_occurrences': sum(occurrences.values()),
        }

    def test_source_tokens_are_107_paths_and_two_root_tokens(self):
        specs = runner.REQUIRED_COMMAND_SPECS
        self.assertEqual(len(specs), 166)
        with_path, roots, other = self.source_token_bindings(specs)
        self.assertEqual((len(with_path), len(roots), other), (110, 2, 0))
        self.assertEqual(len(with_path) + len(roots) + other, 112)
        self.assertEqual(with_path.count('tests/test_media_asic_boundary.py'), 2)
        self.assertEqual(with_path.count('tests/test_media_surface_include_boundary.py'), 2)
        self.assertEqual(with_path.count('tests/test_measurement_artifact_contract.py'), 2)
        unique = tuple(sorted(set(with_path)))
        py_json = tuple(path for path in unique if path.endswith(('.py', '.json')))
        fixture = tuple(path for path in unique if path not in set(py_json))
        self.assertEqual((len(unique), len(py_json), len(fixture)), (77, 71, 6))
        self.assertEqual(len(unique), len(py_json) + len(fixture))
        self.assertEqual((sum(path.endswith('.py') for path in py_json),
                          sum(path.endswith('.json') for path in py_json)), (66, 5))
        entries = fixture_guard.required_command_fixture_source_paths(specs)
        files = tuple(path for path, directory in entries if not directory)
        directories = tuple(path for path, directory in entries if directory)
        self.assertEqual((len(files), len(directories)), (4, 2))
        self.assertEqual(tuple(path for path, _directory in entries), fixture)
        self.assertEqual(roots, self.root_tokens)
        self.assertEqual(sorted(roots),
                         [('filmscan3_fixture_integrity', 1), ('upstream_immutable', 4)])
        self.assertEqual(roots[('filmscan3_fixture_integrity', 1)], '-DROOT={source}')
        self.assertEqual(roots[('upstream_immutable', 4)], '{source}')
        for template in roots.values():
            self.assertEqual(template.count('{source}'), 1)
            self.assertFalse(template.startswith('/') or template.endswith('/'))
            self.assertNotIn(template, unique)
            self.assertNotIn(template, fixture)
        integrity = specs['filmscan3_fixture_integrity'][0]
        self.assertEqual(integrity[1], '-DROOT={source}')
        self.assertEqual(sum(item == '-DROOT={source}' for item in integrity), 1)
        upstream = specs['upstream_immutable'][0]
        self.assertEqual((upstream[3], upstream[4]), ('--repo', '{source}'))
        self.assertEqual(sum(item == '{source}' for item in upstream), 1)
        fixture_set = set(fixture)
        occurrences = {}
        for name, (templates, _labels, _timeout) in specs.items():
            count = 0
            for template in templates:
                for match in self.source_token_pattern.finditer(template):
                    if match.group(1) is not None and source_guard.normalize_command_source(
                            match.group(1).lstrip('/')) in fixture_set:
                        count += 1
            if count:
                occurrences[name] = count
        self.assertEqual(occurrences, self.fixture_commands)
        self.assertEqual((len(occurrences), sum(occurrences.values())), (10, 11))
        self.assertEqual(len(fixture_set), 6)

    def test_four_fixture_literal_sets_match_the_required_command_derivation(self):
        specs = runner.REQUIRED_COMMAND_SPECS
        derived = self.source_token_bindings(specs)
        literals = self.literal_fixture_sets()
        counts = self.check_derivation_sync(derived, literals, self.root_tokens, specs)
        self.assertEqual(
            (counts['specifications'], counts['source_tokens'], counts['path_tokens'],
             counts['root_tokens'], counts['other_tokens'], counts['unique_paths'],
             counts['py_json_paths'], counts['py_paths'], counts['json_paths'],
             counts['fixture_paths'], counts['fixture_files'], counts['fixture_directories'],
             counts['literal_sets'], counts['path_literals'], counts['file_literals'],
             counts['directory_literals'], counts['pairwise_comparisons'],
             counts['fixture_commands'], counts['fixture_occurrences']),
            (166, 112, 110, 2, 0, 77, 71, 66, 5, 6, 4, 2, 4, 24, 16, 8, 6, 10, 11))
        self.assertEqual(len(literals), 4)
        for paths, files, directories in literals:
            self.assertEqual((len(paths), len(files), len(directories)), (6, 4, 2))
            self.assertEqual(set(files) & set(directories), set())
            self.assertEqual(set(files) | set(directories), set(paths))
        self.assertEqual(len(set(literals)), 1)
        self.assertEqual(literals[0], literals[1])
        self.assertEqual(literals[0], literals[2])
        self.assertEqual(literals[0], literals[3])
        source = RequiredCommandFixtureSourceTests
        guard = RequiredCommandFixtureSourceGuardTests
        content = RequiredCommandFixtureContentTests
        hygiene = RequiredCommandFixturePathHygieneTests
        self.assertEqual(len(source.fixture_sources), 6)
        self.assertEqual(len(source.fixture_directories), 2)
        self.assertEqual(len(guard.fixture_files), 4)
        self.assertEqual(len(guard.fixture_directories), 2)
        self.assertEqual(len(content.FIXTURE_FILES), 4)
        self.assertEqual(len(content.FIXTURE_DIRECTORIES), 2)
        self.assertEqual(len(hygiene.FIXTURE_PATHS), 6)
        self.assertEqual(sum(kind == 'file' for kind in hygiene.FIXTURE_PATHS.values()), 4)
        self.assertEqual(sum(kind == 'directory' for kind in hygiene.FIXTURE_PATHS.values()), 2)
        self.assertEqual(len(content.FIXTURE_FILE_CONTENT), 4)
        self.assertEqual(set(content.FIXTURE_FILE_CONTENT), set(content.FIXTURE_FILES))
        self.assertEqual(set(self.root_tokens.values()) & set(literals[0][0]), set())
        self.assertEqual(set(self.root_tokens.values()) & set(derived[0]), set())
        entries = fixture_guard.required_command_fixture_source_paths(specs)
        self.assertEqual(len(entries), 6)
        self.assertEqual(sum(directory for _path, directory in entries), 2)
        self.assertEqual(sum(not directory for _path, directory in entries), 4)
        self.assertEqual(len(source.command_source_bindings()), 77)

    def test_derivation_and_root_token_drift_is_refused(self):
        specs = runner.REQUIRED_COMMAND_SPECS
        literals = self.literal_fixture_sets()
        roots = dict(self.root_tokens)
        refused = 0

        def copy_specs():
            return {name: (tuple(templates), labels, timeout)
                    for name, (templates, labels, timeout) in specs.items()}

        def edited(target, name, index, value=None, append=False):
            templates, labels, timeout = target[name]
            changed = list(templates)
            if append:
                changed.append(value)
            else:
                changed[index] = value
            target[name] = (tuple(changed), labels, timeout)
            return target

        def check_refused(candidate_specs, candidate_literals, candidate_roots):
            with self.subTest(case=refused), self.assertRaises(ValueError) as caught:
                derived = self.source_token_bindings(candidate_specs)
                self.check_derivation_sync(
                    derived, candidate_literals, candidate_roots, candidate_specs)
            message = str(caught.exception)
            self.assertTrue(
                message.startswith('Required standalone source token is not a path or root token: ')
                or message.startswith('Required standalone fixture derivation drift: '), message)
            self.assertNotIn(str(self.root), message)

        def refuse_literals(candidate_literals):
            nonlocal refused
            check_refused(specs, candidate_literals, roots)
            refused += 1

        def refuse_specs(candidate_specs):
            nonlocal refused
            check_refused(candidate_specs, literals, roots)
            refused += 1

        def literals_with(index, paths=None, files=None, directories=None):
            changed = list(literals)
            old_paths, old_files, old_directories = literals[index]
            changed[index] = (
                tuple(sorted(paths)) if paths is not None else old_paths,
                tuple(sorted(files)) if files is not None else old_files,
                tuple(sorted(directories)) if directories is not None else old_directories,
            )
            return changed

        s13, s14, s15, s16 = literals
        flat = 'tests/fixtures/macos-filmscan3/flat.cfhd'
        other = 'tests/fixtures/other.cfhd'
        oracle = 'tests/verify_oracle_fixtures.cmake'
        before = refused
        refuse_literals(literals_with(0, paths=s13[0] + ('tests/fixtures/extra',)))
        refuse_literals(literals_with(0, paths=s13[0][1:]))
        refuse_literals(literals_with(
            0, paths=tuple(('tests/fixtures/macos-filmscan3/flat2.cfhd' if p == flat else p)
                           for p in s13[0])))
        refuse_literals(literals_with(0, directories=s13[2] + (oracle,)))
        refuse_literals(literals_with(1, files=s14[1] + ('tests/fixtures/standalone',)))
        refuse_literals(literals_with(2, files=s15[1][1:]))
        refuse_literals(literals_with(2, directories=s15[2] + (flat,)))
        refuse_literals(literals_with(3, paths=s16[0] + ('tests/fixtures/extra',)))
        refuse_literals(literals_with(3, paths=s16[0][1:]))
        refuse_literals(literals_with(
            3, files=s16[1][1:], directories=s16[2] + (s16[1][0],)))
        refuse_literals(literals_with(
            3, paths=tuple(other if p == flat else p for p in s16[0]),
            files=tuple(other if p == flat else p for p in s16[1])))
        refuse_literals(literals_with(
            3, paths=tuple(p + '.renamed' if p == oracle else p for p in s16[0]),
            files=tuple(p + '.renamed' if p == oracle else p for p in s16[1])))
        self.assertEqual(refused - before, 12)
        before = refused
        refuse_specs(edited(copy_specs(), 'standalone_oracle_fixtures', None,
                            '{source}', append=True))
        candidate_roots = dict(roots)
        del candidate_roots[('upstream_immutable', 4)]
        check_refused(specs, literals, candidate_roots)
        refused += 1
        refuse_specs(edited(copy_specs(), 'filmscan3_fixture_integrity', 1, '-ROOT={source}'))
        refuse_specs(edited(copy_specs(), 'upstream_immutable', 3, '--repository'))
        refuse_specs(edited(copy_specs(), 'filmscan3_fixture_integrity', 1,
                            '-DROOT={source}/tests'))
        refuse_specs(edited(copy_specs(), 'filmscan3_fixture_integrity', None,
                            '{source}', append=True))
        self.assertEqual(refused - before, 6)
        self.assertEqual(refused, 18)
        derived = self.source_token_bindings(specs)
        counts = self.check_derivation_sync(derived, literals, roots, specs)
        self.assertEqual((counts['source_tokens'], counts['literal_sets'],
                          counts['path_literals']), (112, 4, 24))


class RequiredCommandFixtureAttributeBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    ATTRIBUTES = {
        'tests/fixtures/standalone/.gitattributes': (
            182,
            'cc54db0db2ea7fa049fc761c1da605129da5decfa8618e1eab56585e8538041f',
            6,
            4,
        ),
        'tests/fixtures/windows-oracle/.gitattributes': (
            171,
            'db9d3401567330bcffa47df21c6f3be85a932eba8423553a924364023d9a1ed7',
            5,
            3,
        ),
        'tests/fixtures/macos-filmscan3/.gitattributes': (
            99,
            '539fda03ae33c52753506eec15457129b74c4c781d55cd8ed5ad9131a7e56b27',
            3,
            1,
        ),
    }
    RULES = {
        'tests/fixtures/standalone': (
            ('*.cfhd', 'binary'),
            ('*.p10', 'binary'),
            ('*.input-p10', 'binary'),
            ('*.bgra', 'binary'),
        ),
        'tests/fixtures/windows-oracle': (
            ('*.cfhd', 'binary'),
            ('*.sdk-p10', 'binary'),
            ('*.sdk-bgra', 'binary'),
        ),
        'tests/fixtures/macos-filmscan3': (
            ('*.cfhd', '-text'),
        ),
    }
    DIRECTIVES = {'binary': 7, '-text': 1}
    DECLARATIONS = {
        'tests/fixtures/standalone': (12, 0, 0),
        'tests/fixtures/windows-oracle': (8, 0, 0),
        'tests/fixtures/macos-filmscan3': (0, 2, 9),
    }
    PATTERN_HITS = {
        ('tests/fixtures/standalone', '*.cfhd'): 3,
        ('tests/fixtures/standalone', '*.p10'): 3,
        ('tests/fixtures/standalone', '*.input-p10'): 3,
        ('tests/fixtures/standalone', '*.bgra'): 3,
        ('tests/fixtures/windows-oracle', '*.cfhd'): 1,
        ('tests/fixtures/windows-oracle', '*.sdk-p10'): 4,
        ('tests/fixtures/windows-oracle', '*.sdk-bgra'): 3,
        ('tests/fixtures/macos-filmscan3', '*.cfhd'): 2,
    }
    SHARED = {'flat.cfhd': 2, 'gradient.cfhd': 2}
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def parse_attribute_lines(relative, data):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(data, bytes):
            raise ValueError('Fixture attribute file is not bytes: ' + label)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Fixture attribute file is not UTF-8: ' + label) from None
        if not text.endswith('\n'):
            raise ValueError('Fixture attribute file has no final newline: ' + label)
        lines = text[:-1].split('\n')
        if len(lines) < 2 or any(not line.startswith('#') for line in lines[:2]):
            raise ValueError('Fixture attribute header drift: ' + label)
        if any(line.startswith('#') for line in lines[2:]):
            raise ValueError('Fixture attribute header drift: ' + label)
        rules = []
        seen = set()
        for line in lines[2:]:
            if not line:
                raise ValueError('Fixture attribute file has a blank line: ' + label)
            tokens = line.split()
            if len(tokens) != 2:
                raise ValueError('Fixture attribute line drift: ' + label)
            pattern, directive = tokens
            if (not pattern.startswith('*')
                    or any(character in pattern for character in '/\\')
                    or any(character.isspace() for character in pattern)):
                raise ValueError('Fixture attribute pattern drift: ' + label)
            if directive not in ('binary', '-text'):
                raise ValueError('Fixture attribute directive drift: ' + label)
            if pattern in seen:
                raise ValueError('Fixture attribute duplicate pattern: ' + label)
            seen.add(pattern)
            rules.append((pattern, directive))
        return tuple(rules)

    @classmethod
    def check_attribute_file(cls, root, relative, byte_length, digest, line_count,
                             pattern_count):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative or relative.startswith('/')
                or '\\' in relative or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError('Fixture attribute path is unsafe: ' + label)
        target = root.joinpath(*parts)
        if not target.is_file():
            raise ValueError('Fixture attribute file is missing: ' + relative)
        raw = target.read_bytes()
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError('Fixture attribute file is a Git LFS pointer: ' + relative)
        data = raw.replace(b'\r\n', b'\n')
        if not data:
            raise ValueError('Fixture attribute file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError('Fixture attribute size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Fixture attribute digest mismatch: ' + relative)
        try:
            decoded = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Fixture attribute file is not UTF-8: ' + relative) from None
        if len(decoded.splitlines()) != line_count:
            raise ValueError('Fixture attribute line count mismatch: ' + relative)
        rules = cls.parse_attribute_lines(relative, data)
        if len(rules) != pattern_count:
            raise ValueError('Fixture attribute pattern count mismatch: ' + relative)
        return rules

    @classmethod
    def check_rules(cls, rules_by_dir, expected):
        if not isinstance(rules_by_dir, dict) or set(rules_by_dir) != set(expected):
            raise ValueError('Fixture attribute directory set drift')
        pattern_total = 0
        tokens = set()
        directives = {}
        for relative, wanted in expected.items():
            rules = rules_by_dir[relative]
            if not isinstance(rules, (tuple, list)) or tuple(rules) != tuple(wanted):
                raise ValueError('Fixture attribute rules differ: ' + relative)
            for pattern, directive in rules:
                pattern_total += 1
                tokens.add(pattern)
                directives[directive] = directives.get(directive, 0) + 1
        if pattern_total != 8:
            raise ValueError('Fixture attribute pattern count drift')
        if directives != cls.DIRECTIVES:
            raise ValueError('Fixture attribute directive count drift')
        if len(tokens) != 6:
            raise ValueError('Fixture attribute pattern token drift')
        return {
            'directories': len(expected), 'patterns': pattern_total,
            'tokens': len(tokens), 'directives': dict(directives),
        }

    @classmethod
    def check_coverage(cls, rules_by_dir, payloads_by_dir):
        if (not isinstance(rules_by_dir, dict) or not isinstance(payloads_by_dir, dict)
                or set(rules_by_dir) != set(cls.RULES)
                or set(payloads_by_dir) != set(cls.RULES)):
            raise ValueError('Fixture attribute coverage drift: directories')
        hits = {}
        occurrences = {}
        source_total = 0
        for relative in cls.RULES:
            rules = rules_by_dir[relative]
            if not isinstance(rules, (tuple, list)):
                raise ValueError('Fixture attribute coverage drift: ' + relative)
            patterns = [pattern for pattern, _directive in rules]
            entry = payloads_by_dir[relative]
            if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                raise ValueError('Fixture attribute coverage drift: ' + relative)
            payloads, sources = entry
            if (not isinstance(payloads, (tuple, list))
                    or not isinstance(sources, (tuple, list))):
                raise ValueError('Fixture attribute coverage drift: ' + relative)
            expected = cls.DECLARATIONS[relative]
            if ((len(payloads), len(sources))
                    != (expected[0] + expected[1], expected[2])):
                raise ValueError(
                    'Fixture attribute coverage drift: declarations: ' + relative)
            if len(set(patterns)) != len(patterns):
                raise ValueError(
                    'Fixture attribute coverage drift: duplicate pattern: ' + relative)
            for name in payloads:
                occurrences[name] = occurrences.get(name, 0) + 1
            for pattern in patterns:
                hits[(relative, pattern)] = sum(
                    1 for name in payloads if fnmatch.fnmatchcase(name, pattern))
            for name in payloads:
                matched = [pattern for pattern in patterns
                           if fnmatch.fnmatchcase(name, pattern)]
                if len(matched) != 1:
                    raise ValueError(
                        'Fixture attribute coverage drift: ' + relative + ':' + name)
            for name in sources:
                source_total += 1
                if any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns):
                    raise ValueError(
                        'Fixture attribute coverage drift: source '
                        + relative + ':' + name)
        if hits != cls.PATTERN_HITS:
            raise ValueError('Fixture attribute coverage drift: pattern hits')
        payload_total = sum(len(payloads_by_dir[relative][0]) for relative in cls.RULES)
        if payload_total != 22:
            raise ValueError('Fixture attribute coverage drift: payload count')
        if sum(hits.values()) != 22:
            raise ValueError('Fixture attribute coverage drift: hit count')
        if len(hits) != 8 or any(value == 0 for value in hits.values()):
            raise ValueError('Fixture attribute coverage drift: pattern usage')
        if len(occurrences) != 20 or sum(occurrences.values()) != 22:
            raise ValueError('Fixture attribute coverage drift: occurrences')
        shared = {name: count for name, count in occurrences.items() if count > 1}
        if shared != cls.SHARED:
            raise ValueError('Fixture attribute coverage drift: shared payloads')
        if source_total != 9:
            raise ValueError('Fixture attribute coverage drift: source count')
        return {
            'directories': len(rules_by_dir), 'payload_names': payload_total,
            'distinct_payloads': len(occurrences),
            'payload_occurrences': sum(occurrences.values()),
            'shared': dict(shared), 'matched': payload_total, 'unmatched': 0,
            'ambiguous': 0, 'patterns_used': len(hits), 'hits': sum(hits.values()),
            'sources': source_total, 'source_matches': 0,
        }

    @classmethod
    def check_no_overreach(cls, root, rules_by_dir, payloads_by_dir):
        if (not isinstance(rules_by_dir, dict) or not isinstance(payloads_by_dir, dict)
                or set(rules_by_dir) != set(cls.RULES)
                or set(payloads_by_dir) != set(cls.RULES)):
            raise ValueError('Fixture payload attribute match set drift: directories')
        total_files = 0
        total_matched = 0
        non_payload_total = 0
        matched_non_payload = 0
        for relative in cls.RULES:
            rules = rules_by_dir[relative]
            entry = payloads_by_dir[relative]
            if (not isinstance(rules, (tuple, list))
                    or not isinstance(entry, (tuple, list)) or len(entry) != 2):
                raise ValueError(
                    'Fixture payload attribute match set drift: ' + relative)
            payloads, _sources = entry
            if not isinstance(payloads, (tuple, list)):
                raise ValueError(
                    'Fixture payload attribute match set drift: ' + relative)
            patterns = [pattern for pattern, _directive in rules]
            directory = root.joinpath(*relative.split('/'))
            files = tuple(sorted(entry.name for entry in directory.iterdir()
                                 if entry.is_file()))
            expected = cls.DECLARATIONS[relative]
            if len(files) != expected[0] + expected[1] + 2:
                raise ValueError(
                    'Fixture payload attribute file count drift: ' + relative)
            if 'manifest.json' not in files or '.gitattributes' not in files:
                raise ValueError(
                    'Fixture payload attribute file count drift: ' + relative)
            matched = {name for name in files
                       if any(fnmatch.fnmatchcase(name, pattern)
                              for pattern in patterns)}
            declared = set(payloads)
            if matched != declared:
                raise ValueError(
                    'Fixture payload attribute match set drift: ' + relative)
            non_payload = set(files) - declared
            non_payload_total += len(non_payload)
            matched_non_payload += len(matched & non_payload)
            total_files += len(files)
            total_matched += len(matched)
        if non_payload_total != 6 or matched_non_payload != 0:
            raise ValueError('Fixture payload attribute match set drift: non-payload')
        if total_files != 28 or total_matched != 22:
            raise ValueError('Fixture payload attribute match set drift: totals')
        return {
            'directories': len(rules_by_dir), 'files': total_files,
            'matched': total_matched, 'declared': total_matched,
            'non_payload': non_payload_total, 'overreach': matched_non_payload,
        }

    @staticmethod
    def manifest_payloads(manifest):
        if not isinstance(manifest, dict):
            raise ValueError('Fixture manifest is not an object')
        collected = []
        for field, key in (('files', 'file'), ('samples', 'file'),
                           ('sources', 'path')):
            entries = manifest.get(field, [])
            if not isinstance(entries, list):
                raise ValueError('Fixture manifest field is not a list: ' + field)
            names = []
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get(key), str):
                    raise ValueError('Fixture manifest entry is invalid: ' + field)
                names.append(entry[key])
            collected.append(tuple(names))
        return tuple(collected)

    def test_three_fixture_attribute_files_pin_eight_payload_patterns(self):
        self.assertEqual(len(self.ATTRIBUTES), 3)
        rules_by_dir = {}
        total_bytes = 0
        total_lines = 0
        total_comments = 0
        all_patterns = []
        per_file_patterns = {}
        cfhd_directories = 0
        for relative, (byte_length, digest, line_count, pattern_count) in (
                self.ATTRIBUTES.items()):
            directory = relative.rsplit('/', 1)[0]
            self.assertIn(directory, self.RULES)
            rules = self.check_attribute_file(
                self.root, relative, byte_length, digest, line_count, pattern_count)
            raw = self.root.joinpath(*relative.split('/')).read_bytes()
            self.assertTrue(raw)
            self.assertFalse(raw.startswith(self.LFS_PREFIX))
            data = raw.replace(b'\r\n', b'\n')
            self.assertEqual(len(data), byte_length)
            text = data.decode('utf-8')
            lines = text[:-1].split('\n')
            comments = tuple(line for line in lines if line.startswith('#'))
            patterns = tuple(line.split()[0] for line in lines
                             if not line.startswith('#'))
            self.assertEqual(len(comments), 2)
            self.assertEqual(len(lines), line_count)
            self.assertEqual(len(patterns), pattern_count)
            self.assertEqual(len(lines), len(comments) + len(patterns))
            self.assertEqual(patterns, tuple(pattern for pattern, _directive in rules))
            self.assertEqual(len(set(patterns)), len(patterns))
            for pattern, directive in rules:
                self.assertIn(directive, ('binary', '-text'))
                self.assertTrue(pattern.startswith('*'))
            all_patterns.extend(patterns)
            per_file_patterns[directory] = len(rules)
            cfhd_directories += patterns.count('*.cfhd')
            total_bytes += len(data)
            total_lines += len(lines)
            total_comments += len(comments)
            rules_by_dir[directory] = rules
        self.assertEqual((total_bytes, total_lines, total_comments), (452, 14, 6))
        self.assertEqual(len(all_patterns), 8)
        self.assertEqual(len(set(all_patterns)), 6)
        self.assertEqual(cfhd_directories, 3)
        self.assertEqual(per_file_patterns, {
            'tests/fixtures/standalone': 4,
            'tests/fixtures/windows-oracle': 3,
            'tests/fixtures/macos-filmscan3': 1,
        })
        summary = self.check_rules(rules_by_dir, self.RULES)
        self.assertEqual(summary, {
            'directories': 3, 'patterns': 8, 'tokens': 6,
            'directives': {'binary': 7, '-text': 1},
        })

    def test_every_declared_payload_has_exactly_one_matching_attribute_pattern(self):
        rules_by_dir = {}
        for relative, (byte_length, digest, line_count, pattern_count) in (
                self.ATTRIBUTES.items()):
            directory = relative.rsplit('/', 1)[0]
            rules_by_dir[directory] = self.check_attribute_file(
                self.root, relative, byte_length, digest, line_count, pattern_count)
        self.check_rules(rules_by_dir, self.RULES)
        payloads_by_dir = {}
        declarations = {}
        for directory, expected in self.DECLARATIONS.items():
            manifest = json.loads(self.root.joinpath(
                *directory.split('/'), 'manifest.json').read_text(encoding='utf-8'))
            files, samples, sources = self.manifest_payloads(manifest)
            declarations[directory] = (len(files), len(samples), len(sources))
            payloads_by_dir[directory] = (files + samples, sources)
        self.assertEqual(declarations, self.DECLARATIONS)
        self.assertEqual(sum(entry[0] for entry in declarations.values()), 20)
        self.assertEqual(sum(entry[1] for entry in declarations.values()), 2)
        self.assertEqual(sum(entry[2] for entry in declarations.values()), 9)
        self.assertEqual(sum(len(payloads_by_dir[d][0]) for d in self.RULES), 22)
        counts = self.check_coverage(rules_by_dir, payloads_by_dir)
        self.assertEqual(counts, {
            'directories': 3, 'payload_names': 22, 'distinct_payloads': 20,
            'payload_occurrences': 22,
            'shared': {'flat.cfhd': 2, 'gradient.cfhd': 2},
            'matched': 22, 'unmatched': 0, 'ambiguous': 0, 'patterns_used': 8,
            'hits': 22, 'sources': 9, 'source_matches': 0,
        })
        names = {}
        for directory in self.RULES:
            payloads, sources = payloads_by_dir[directory]
            for name in payloads:
                names[name] = names.get(name, 0) + 1
            patterns = tuple(pattern for pattern, _directive in rules_by_dir[directory])
            for name in payloads:
                self.assertEqual(
                    sum(1 for pattern in patterns if fnmatch.fnmatchcase(name, pattern)), 1)
            for name in sources:
                self.assertFalse(
                    any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns),
                    name)
        self.assertEqual(len(names), 20)
        self.assertEqual(sum(names.values()), 22)
        self.assertEqual({name: count for name, count in names.items() if count > 1},
                         self.SHARED)
        overreach = self.check_no_overreach(self.root, rules_by_dir, payloads_by_dir)
        self.assertEqual(overreach, {
            'directories': 3, 'files': 28, 'matched': 22, 'declared': 22,
            'non_payload': 6, 'overreach': 0,
        })

    def test_attribute_rule_drift_is_refused(self):
        base_rules = {directory: tuple(rules) for directory, rules in self.RULES.items()}
        payloads_by_dir = {}
        for directory in self.RULES:
            manifest = json.loads(self.root.joinpath(
                *directory.split('/'), 'manifest.json').read_text(encoding='utf-8'))
            files, samples, sources = self.manifest_payloads(manifest)
            payloads_by_dir[directory] = (files + samples, sources)
        standalone = 'tests/fixtures/standalone'
        oracle = 'tests/fixtures/windows-oracle'
        macos = 'tests/fixtures/macos-filmscan3'
        refused = 0

        def copy_rules():
            return {directory: tuple(rules) for directory, rules in base_rules.items()}

        def copy_payloads():
            return {directory: (tuple(payloads), tuple(sources))
                    for directory, (payloads, sources) in payloads_by_dir.items()}

        def refuse(check, forbidden=None):
            nonlocal refused
            with self.subTest(case=refused), self.assertRaises(ValueError) as caught:
                check()
            message = str(caught.exception)
            self.assertTrue(
                message.startswith('Fixture attribute ')
                or message.startswith('Fixture payload attribute '), message)
            self.assertNotIn(str(self.root), message)
            if forbidden is not None:
                self.assertNotIn(forbidden, message)
            self.assertNotRegex(message, r'[A-Za-z]:[\\/]')
            refused += 1

        changes = [
            lambda rules: rules.__setitem__(
                standalone, rules[standalone] + (('*.bin', 'binary'),)),
            lambda rules: rules.__setitem__(
                standalone, tuple(rule for rule in rules[standalone]
                                  if rule[0] != '*.bgra')),
            lambda rules: rules.__setitem__(
                standalone, tuple(('*.input', directive)
                                  if pattern == '*.input-p10' else (pattern, directive)
                                  for pattern, directive in rules[standalone])),
            lambda rules: rules.__setitem__(
                oracle, rules[oracle] + (('*.cfhd', 'binary'),)),
            lambda rules: rules.__setitem__(
                standalone, tuple(('*.cfhd', 'text')
                                  if pattern == '*.cfhd' else (pattern, directive)
                                  for pattern, directive in rules[standalone])),
            lambda rules: rules.__setitem__(macos, (('*.cfhd', 'binary'),)),
            lambda rules: rules.__setitem__(
                standalone, tuple(reversed(rules[standalone]))),
        ]
        before = refused
        for change in changes:
            candidate = copy_rules()
            change(candidate)
            self.assertNotEqual(candidate, base_rules)
            refuse(lambda candidate=candidate: self.check_rules(candidate, self.RULES))
        self.assertEqual(refused - before, 7)

        standalone_relative = standalone + '/.gitattributes'
        original = self.root.joinpath(
            *standalone_relative.split('/')).read_bytes().replace(b'\r\n', b'\n')
        syntax = (
            original.replace(b'*.cfhd binary\n', b'*.cfhd binary eol=crlf\n'),
            original.replace(b'*.bgra binary\n', b'*.bgra diff\n'),
            original.replace(b'*.cfhd binary\n', b'# extra comment\n*.cfhd binary\n'),
            original.replace(b'*.bgra binary\n', b'\n*.bgra binary\n'),
            original.replace(b'*.cfhd binary\n',
                             b'tests/fixtures/standalone/*.cfhd binary\n'),
        )
        before = refused
        for data in syntax:
            self.assertNotEqual(data, original)
            refuse(lambda data=data: self.parse_attribute_lines(
                standalone_relative, data))
        self.assertEqual(refused - before, 5)

        coverage = (
            lambda rules, payloads: rules.__setitem__(
                oracle, rules[oracle] + (('*.bgra', 'binary'),)),
            lambda rules, payloads: rules.__setitem__(
                macos, (('*.cfhd', '-text'), ('*.h', 'binary'))),
            lambda rules, payloads: rules.__setitem__(macos, ()),
            lambda rules, payloads: payloads.__setitem__(
                standalone, (tuple(name for name in payloads[standalone][0]
                                   if name != 'flat.bgra'),
                             payloads[standalone][1])),
            lambda rules, payloads: payloads.__setitem__(
                standalone, (payloads[standalone][0] + ('extra.cfhd',),
                             payloads[standalone][1])),
        )
        before = refused
        for change in coverage:
            candidate_rules = copy_rules()
            candidate_payloads = copy_payloads()
            change(candidate_rules, candidate_payloads)
            refuse(lambda candidate_rules=candidate_rules,
                   candidate_payloads=candidate_payloads: self.check_coverage(
                       candidate_rules, candidate_payloads))
        self.assertEqual(refused - before, 5)

        oracle_relative = oracle + '/.gitattributes'
        byte_length, digest, line_count, pattern_count = (
            self.ATTRIBUTES[oracle_relative])
        oracle_bytes = self.root.joinpath(
            *oracle_relative.split('/')).read_bytes().replace(b'\r\n', b'\n')
        swapped = oracle_bytes.replace(b'sdk-bgra', b'sdk-bgrA')
        self.assertEqual(len(swapped), byte_length)
        self.assertNotEqual(swapped, oracle_bytes)
        self.assertEqual(len(oracle_bytes[:-1]), byte_length - 1)
        before = refused
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            target = temporary_root.joinpath(*oracle_relative.split('/'))
            target.parent.mkdir(parents=True)

            def check_candidate(data=None):
                if data is not None:
                    target.write_bytes(data)
                return self.check_attribute_file(
                    temporary_root, oracle_relative, byte_length, digest,
                    line_count, pattern_count)

            refuse(lambda: check_candidate(), forbidden=str(temporary_root))
            self.assertFalse(target.exists())
            for data in (
                swapped,
                oracle_bytes[:-1],
                b'',
                b'version https://git-lfs.github.com/spec/v1\n',
            ):
                refuse(lambda data=data: check_candidate(data),
                       forbidden=str(temporary_root))
            restored = check_candidate(oracle_bytes)
            self.assertEqual(restored, base_rules[oracle])
        self.assertEqual(refused - before, 5)
        self.assertEqual(refused, 22)


class RequiredCommandReferenceAttributeBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    ATTRIBUTE_FILE = (
        'tests/.gitattributes',
        344,
        'e98dce6b5e4552193761f7532fd06b7de2386097dc5b86c7828be36e313d27f2',
        6,
        3,
        3,
        9,
    )
    RULES = (
        ('/reference_frame_generator.h', 'text', 'eol=lf'),
        ('/reference_corpus/manifest.json', 'text', 'eol=lf'),
        ('/reference_corpus/phase3a_1080p_120_manifest.json', 'text', 'eol=lf'),
    )
    TARGETS = {
        'tests/reference_frame_generator.h': (
            12041,
            '14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672',
        ),
        'tests/reference_corpus/manifest.json': (
            684587,
            'aabd1ef9c1ebc02891c8b229f0adf85130c0218ad9d32280aadcf2df3c1ebb43',
        ),
        'tests/reference_corpus/phase3a_1080p_120_manifest.json': (
            1457090,
            '67e4e8e062a561b6d2cb3ea06f563cf68e9be2a2f398f7ba7e1b745fe9b9954d',
        ),
    }
    UNBOUND = 'tests/reference_corpus/manifest.schema.json'
    PROVENANCE = 'tests/reference_corpus/import_provenance.json'
    IMPORT_COMMIT = 'addd8f46ca78a968b9c235baf3f7e3d53d8238f7'
    GENERATOR_SOURCE_SHA256 = '569dfc35ba063e0cd20a450a866b6d7eec600ee643e051b08784c3a8c1c1697b'
    ADAPTATIONS = (
        'Explicit FloorHalf for negative arithmetic shifts in C++17',
        'Caller generates archetype at index=pattern then restamps sequence index',
        'Aligned uint32 storage serialized in explicit little-endian BGRA byte order',
    )
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def parse_reference_attribute_lines(relative, data):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(data, bytes):
            raise ValueError('Reference attribute file is not bytes: ' + label)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Reference attribute file is not UTF-8: ' + label) from None
        if not text.endswith('\n'):
            raise ValueError('Reference attribute file has no final newline: ' + label)
        lines = text[:-1].split('\n')
        if len(lines) < 4 or any(not line.startswith('#') for line in lines[:3]):
            raise ValueError('Reference attribute header drift: ' + label)
        if any(line.startswith('#') for line in lines[3:]):
            raise ValueError('Reference attribute header drift: ' + label)
        rules = []
        seen = set()
        for line in lines[3:]:
            if not line:
                raise ValueError('Reference attribute file has a blank line: ' + label)
            tokens = line.split()
            if len(tokens) != 3:
                raise ValueError('Reference attribute line drift: ' + label)
            pattern, text_attr, eol_attr = tokens
            if (not pattern.startswith('/')
                    or any(character in pattern for character in '*?[]\\')
                    or any(character.isspace() for character in pattern)
                    or '..' in pattern.split('/')):
                raise ValueError('Reference attribute pattern drift: ' + label)
            if text_attr != 'text' or eol_attr != 'eol=lf':
                raise ValueError('Reference attribute directive drift: ' + label)
            if pattern in seen:
                raise ValueError('Reference attribute duplicate pattern: ' + label)
            seen.add(pattern)
            rules.append((pattern, text_attr, eol_attr))
        return tuple(rules)

    @classmethod
    def check_reference_attribute_file(cls, root, relative, byte_length, digest,
                                       line_count, comment_count, rule_count,
                                       token_count):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative or relative.startswith('/')
                or '\\' in relative or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError('Reference attribute path is unsafe: ' + label)
        target = root.joinpath(*parts)
        if not target.is_file() or target.is_symlink():
            raise ValueError('Reference attribute file is missing: ' + relative)
        raw = target.read_bytes()
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError('Reference attribute file is a Git LFS pointer: ' + relative)
        data = raw.replace(b'\r\n', b'\n')
        if not data:
            raise ValueError('Reference attribute file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError('Reference attribute size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Reference attribute digest mismatch: ' + relative)
        try:
            decoded = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Reference attribute file is not UTF-8: ' + relative) from None
        lines = decoded[:-1].split('\n') if decoded.endswith('\n') else decoded.split('\n')
        if len(lines) != line_count:
            raise ValueError('Reference attribute line count mismatch: ' + relative)
        if len([line for line in lines if line.startswith('#')]) != comment_count:
            raise ValueError('Reference attribute comment count mismatch: ' + relative)
        rules = cls.parse_reference_attribute_lines(relative, data)
        if len(rules) != rule_count:
            raise ValueError('Reference attribute rule count mismatch: ' + relative)
        if sum(len(rule) for rule in rules) != token_count:
            raise ValueError('Reference attribute token count mismatch: ' + relative)
        return rules

    @classmethod
    def check_reference_rules(cls, rules):
        if not isinstance(rules, (tuple, list)):
            raise ValueError('Reference attribute rule set drift: not a sequence')
        normalized = []
        seen = set()
        for rule in rules:
            if not isinstance(rule, (tuple, list)) or len(rule) != 3:
                raise ValueError('Reference attribute rule shape drift')
            pattern, text_attr, eol_attr = rule
            if (not isinstance(pattern, str) or not pattern.startswith('/')
                    or any(character in pattern for character in '*?[]\\')
                    or any(character.isspace() for character in pattern)
                    or '..' in pattern.split('/')):
                raise ValueError('Reference attribute pattern drift: ' + str(pattern))
            if text_attr != 'text' or eol_attr != 'eol=lf':
                raise ValueError('Reference attribute directive drift: ' + str(pattern))
            if pattern in seen:
                raise ValueError('Reference attribute duplicate pattern: ' + str(pattern))
            seen.add(pattern)
            normalized.append((pattern, text_attr, eol_attr))
        if tuple(normalized) != cls.RULES:
            raise ValueError('Reference attribute rules differ')
        leading = sum(1 for pattern, _text, _eol in normalized
                      if pattern.startswith('/'))
        texts = sum(1 for _pattern, text_attr, _eol in normalized
                    if text_attr == 'text')
        eols = sum(1 for _pattern, _text, eol_attr in normalized
                   if eol_attr == 'eol=lf')
        wildcards = sum(1 for pattern, _text, _eol in normalized
                        if any(character in pattern for character in '*?[]'))
        binaries = sum(1 for _pattern, text_attr, _eol in normalized
                       if text_attr == 'binary')
        duplicates = len(normalized) - len(seen)
        tokens = sum(len(rule) for rule in normalized)
        if (len(normalized), leading, texts, eols, wildcards, binaries,
                duplicates, tokens) != (3, 3, 3, 3, 0, 0, 0, 9):
            raise ValueError('Reference attribute rule count drift')
        return {
            'rules': len(normalized), 'leading_slash': leading, 'text': texts,
            'eol_lf': eols, 'wildcard': wildcards, 'binary': binaries,
            'duplicates': duplicates, 'tokens': tokens,
        }

    @classmethod
    def check_reference_targets(cls, root, rules):
        patterns = tuple(pattern for pattern, _text, _eol in rules)
        if patterns != tuple(rule[0] for rule in cls.RULES):
            raise ValueError('Reference attribute target drift: rules')
        paths = []
        sizes = []
        digests = []
        total_bytes = 0
        for pattern in patterns:
            relative = 'tests' + pattern
            if relative not in cls.TARGETS:
                raise ValueError('Reference attribute target drift: ' + relative)
            byte_length, digest = cls.TARGETS[relative]
            target = root.joinpath(*relative.split('/'))
            if not target.is_file() or target.is_symlink():
                raise ValueError('Reference attribute target is missing: ' + relative)
            raw = target.read_bytes()
            if raw.startswith(cls.LFS_PREFIX):
                raise ValueError(
                    'Reference attribute target is a Git LFS pointer: ' + relative)
            data = raw.replace(b'\r\n', b'\n')
            if not data:
                raise ValueError('Reference attribute target is empty: ' + relative)
            if len(data) != byte_length:
                raise ValueError('Reference attribute target size mismatch: ' + relative)
            actual = hashlib.sha256(data).hexdigest()
            if actual != digest:
                raise ValueError('Reference attribute target digest mismatch: ' + relative)
            paths.append(relative)
            sizes.append(len(data))
            digests.append(actual)
            total_bytes += len(data)
        if len(paths) != 3 or total_bytes != 2153718:
            raise ValueError('Reference attribute target totals drift')
        return {
            'targets': len(paths), 'bytes': total_bytes,
            'sizes': tuple(sizes), 'digests': tuple(digests),
            'paths': tuple(paths),
        }

    @classmethod
    def check_reference_scope(cls, root, rules):
        if not isinstance(rules, (tuple, list)):
            raise ValueError('Reference attribute scope drift: rules')
        patterns = tuple(pattern for pattern, _text, _eol in rules)
        if patterns != tuple(rule[0] for rule in cls.RULES):
            raise ValueError('Reference attribute scope drift: rules')
        tests_dir = root.joinpath('tests')
        corpus = tests_dir.joinpath('reference_corpus')
        if not corpus.is_dir():
            raise ValueError('Reference attribute scope drift: corpus directory')
        entries = [('tests/reference_frame_generator.h',
                    tests_dir.joinpath('reference_frame_generator.h'))]
        for entry in sorted(corpus.iterdir(), key=lambda item: item.name):
            entries.append(('tests/reference_corpus/' + entry.name, entry))
        files = [(relative, entry) for relative, entry in entries if entry.is_file()]
        if len(entries) != 6 or len(files) != 6:
            raise ValueError('Reference attribute scope drift: file count')
        bound = {'tests' + pattern for pattern in patterns}
        matched = [relative for relative, _entry in files if relative in bound]
        outside = [relative for relative, _entry in files if relative not in bound]
        if len(matched) != 3 or len(outside) != 3:
            raise ValueError('Reference attribute scope drift: coverage')
        outside_names = tuple(sorted(PurePosixPath(relative).name
                                     for relative in outside))
        if outside_names != ('README.md', 'import_provenance.json',
                             'manifest.schema.json'):
            raise ValueError('Reference attribute scope drift: outside')
        return {
            'files': len(files), 'bound': len(matched),
            'outside': len(outside), 'outside_names': outside_names,
        }

    @classmethod
    def check_provenance_records(cls, provenance, rules, targets):
        if not isinstance(provenance, dict):
            raise ValueError('Reference provenance is not an object')
        files = provenance.get('files')
        generator = provenance.get('portable_generator')
        if not isinstance(files, list) or not isinstance(generator, dict):
            raise ValueError('Reference provenance records drift')
        records = []
        for entry in files:
            if (not isinstance(entry, dict) or set(entry) != {'path', 'sha256'}
                    or not isinstance(entry['path'], str)
                    or not isinstance(entry['sha256'], str)):
                raise ValueError('Reference provenance file entry drift')
            records.append((entry['path'], entry['sha256']))
        if (not isinstance(generator.get('path'), str)
                or not isinstance(generator.get('sha256'), str)):
            raise ValueError('Reference provenance generator entry drift')
        records.append((generator['path'], generator['sha256']))
        if len(files) != 3 or len(records) != 4:
            raise ValueError('Reference provenance record count drift')
        paths = [path for path, _digest in records]
        digests = [digest for _path, digest in records]
        if len(set(paths)) != 4 or len(set(digests)) != 4:
            raise ValueError('Reference provenance record duplication drift')
        for digest in digests:
            if re.fullmatch(r'[0-9a-f]{64}', digest) is None:
                raise ValueError('Reference provenance digest drift')
        top_level_digests = [
            value for value in provenance.values()
            if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value)
        ]
        if top_level_digests != [cls.GENERATOR_SOURCE_SHA256]:
            raise ValueError('Reference provenance generator source drift')
        commit = provenance.get('import_commit')
        if (not isinstance(commit, str)
                or re.fullmatch(r'[0-9a-f]{40}', commit) is None):
            raise ValueError('Reference provenance import commit drift')
        if commit != cls.IMPORT_COMMIT:
            raise ValueError('Reference provenance import commit drift')
        adaptations = generator.get('adaptations')
        if not isinstance(adaptations, list) or len(adaptations) != 3:
            raise ValueError('Reference provenance adaptations drift')
        if tuple(adaptations) != cls.ADAPTATIONS:
            raise ValueError('Reference provenance adaptations drift')
        rule_paths = {'tests' + pattern for pattern, _text, _eol in rules}
        if set(paths) != set(cls.TARGETS) | {cls.UNBOUND}:
            raise ValueError('Reference provenance record paths drift')
        bound = [(path, digest) for path, digest in records if path in rule_paths]
        unbound = [(path, digest) for path, digest in records
                   if path not in rule_paths]
        if len(bound) != 3 or len(unbound) != 1 or unbound[0][0] != cls.UNBOUND:
            raise ValueError('Reference provenance binding drift')
        actual = dict(zip(targets['paths'], targets['digests']))
        matched = 0
        for path, digest in bound:
            if actual.get(path) != digest:
                raise ValueError('Reference provenance digest mismatch: ' + path)
            matched += 1
        if matched != 3:
            raise ValueError('Reference provenance digest matched drift')
        return {
            'records': len(records), 'files': len(files),
            'portable_generators': len(records) - len(files),
            'record_digests': len(digests), 'unrecorded_digests': len(top_level_digests),
            'bound': len(bound), 'unbound': len(unbound), 'matched': matched,
            'unbound_path': unbound[0][0], 'import_commit': commit,
            'adaptations': len(adaptations),
        }

    def test_tests_gitattributes_pins_three_reference_lf_rules(self):
        self.assertEqual(len(self.RULES), 3)
        self.assertEqual(len(self.TARGETS), 3)
        (relative, byte_length, digest, line_count, comment_count,
         rule_count, token_count) = self.ATTRIBUTE_FILE
        raw = self.root.joinpath(*relative.split('/')).read_bytes()
        self.assertTrue(raw)
        self.assertFalse(raw.startswith(self.LFS_PREFIX))
        data = raw.replace(b'\r\n', b'\n')
        self.assertEqual(len(data), byte_length)
        self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
        rules = self.check_reference_attribute_file(
            self.root, relative, byte_length, digest, line_count,
            comment_count, rule_count, token_count)
        text = data.decode('utf-8')
        lines = text[:-1].split('\n')
        comments = tuple(line for line in lines if line.startswith('#'))
        rule_lines = tuple(line for line in lines if not line.startswith('#'))
        tokens = tuple(token for line in rule_lines for token in line.split())
        self.assertEqual(len(comments), 3)
        self.assertEqual(len(rule_lines), 3)
        self.assertEqual(len(lines), line_count)
        self.assertEqual(len(lines), len(comments) + len(rule_lines))
        self.assertEqual(len(tokens), token_count)
        self.assertEqual(tuple(tuple(line.split()) for line in rule_lines), self.RULES)
        self.assertEqual(rules, self.RULES)
        leading = sum(1 for pattern, _text, _eol in rules if pattern.startswith('/'))
        texts = sum(1 for _pattern, text_attr, _eol in rules if text_attr == 'text')
        eols = sum(1 for _pattern, _text, eol_attr in rules if eol_attr == 'eol=lf')
        wildcards = sum(1 for pattern, _text, _eol in rules
                        if any(character in pattern for character in '*?[]'))
        binaries = tokens.count('binary')
        self.assertEqual((leading, texts, eols, wildcards, binaries), (3, 3, 3, 0, 0))
        self.assertEqual(len(set(pattern for pattern, _text, _eol in rules)), 3)
        summary = self.check_reference_rules(rules)
        self.assertEqual(summary, {
            'rules': 3, 'leading_slash': 3, 'text': 3, 'eol_lf': 3,
            'wildcard': 0, 'binary': 0, 'duplicates': 0, 'tokens': 9,
        })
        targets = self.check_reference_targets(self.root, rules)
        self.assertEqual(targets, {
            'targets': 3, 'bytes': 2153718,
            'sizes': (12041, 684587, 1457090),
            'digests': (
                '14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672',
                'aabd1ef9c1ebc02891c8b229f0adf85130c0218ad9d32280aadcf2df3c1ebb43',
                '67e4e8e062a561b6d2cb3ea06f563cf68e9be2a2f398f7ba7e1b745fe9b9954d',
            ),
            'paths': (
                'tests/reference_frame_generator.h',
                'tests/reference_corpus/manifest.json',
                'tests/reference_corpus/phase3a_1080p_120_manifest.json',
            ),
        })
        scope = self.check_reference_scope(self.root, rules)
        self.assertEqual(scope, {
            'files': 6, 'bound': 3, 'outside': 3,
            'outside_names': ('README.md', 'import_provenance.json',
                              'manifest.schema.json'),
        })

    def test_reference_pins_match_import_provenance_records(self):
        (relative, byte_length, digest, line_count, comment_count,
         rule_count, token_count) = self.ATTRIBUTE_FILE
        rules = self.check_reference_attribute_file(
            self.root, relative, byte_length, digest, line_count,
            comment_count, rule_count, token_count)
        self.check_reference_rules(rules)
        targets = self.check_reference_targets(self.root, rules)
        provenance_bytes = self.root.joinpath(
            *self.PROVENANCE.split('/')).read_bytes()
        self.assertTrue(provenance_bytes)
        self.assertFalse(provenance_bytes.startswith(self.LFS_PREFIX))
        provenance = json.loads(
            provenance_bytes.replace(b'\r\n', b'\n').decode('utf-8'))
        self.assertEqual(len(provenance['files']), 3)
        self.assertEqual(provenance['import_commit'], self.IMPORT_COMMIT)
        self.assertRegex(provenance['import_commit'], r'^[0-9a-f]{40}$')
        generator = provenance['portable_generator']
        self.assertEqual(generator['path'], 'tests/reference_frame_generator.h')
        self.assertEqual(generator['sha256'],
                         self.TARGETS['tests/reference_frame_generator.h'][1])
        self.assertEqual(generator['adaptations'], list(self.ADAPTATIONS))
        self.assertEqual(provenance['generator_source_sha256'],
                         self.GENERATOR_SOURCE_SHA256)
        self.assertRegex(provenance['generator_source_sha256'], r'^[0-9a-f]{64}$')
        pins = {
            entry['path']: entry['sha256'] for entry in provenance['files']}
        self.assertEqual(pins, {
            'tests/reference_corpus/manifest.json':
                'aabd1ef9c1ebc02891c8b229f0adf85130c0218ad9d32280aadcf2df3c1ebb43',
            'tests/reference_corpus/manifest.schema.json':
                '1a923ebc709651333987c0f3cb00af3e596391ad5a89b13c08f7bfb7447017a3',
            'tests/reference_corpus/phase3a_1080p_120_manifest.json':
                '67e4e8e062a561b6d2cb3ea06f563cf68e9be2a2f398f7ba7e1b745fe9b9954d',
        })
        self.assertEqual(targets['sizes'], (12041, 684587, 1457090))
        self.assertEqual(sum(targets['sizes']), 2153718)
        for path, pin in pins.items():
            if path in self.TARGETS:
                self.assertEqual(pin, dict(zip(targets['paths'],
                                              targets['digests']))[path])
        summary = self.check_provenance_records(provenance, rules, targets)
        self.assertEqual(summary, {
            'records': 4, 'files': 3, 'portable_generators': 1,
            'record_digests': 4, 'unrecorded_digests': 1,
            'bound': 3, 'unbound': 1, 'matched': 3,
            'unbound_path': 'tests/reference_corpus/manifest.schema.json',
            'import_commit': self.IMPORT_COMMIT, 'adaptations': 3,
        })

    def test_reference_attribute_rule_drift_is_refused(self):
        (relative, byte_length, digest, line_count, comment_count,
         rule_count, token_count) = self.ATTRIBUTE_FILE
        base_rules = self.check_reference_attribute_file(
            self.root, relative, byte_length, digest, line_count,
            comment_count, rule_count, token_count)
        original = self.root.joinpath(
            *relative.split('/')).read_bytes().replace(b'\r\n', b'\n')
        refused = 0

        def refuse(check, forbidden=None):
            nonlocal refused
            with self.subTest(case=refused), self.assertRaises(ValueError) as caught:
                check()
            message = str(caught.exception)
            self.assertTrue(message.startswith('Reference attribute '), message)
            self.assertNotIn(str(self.root), message)
            if forbidden is not None:
                self.assertNotIn(forbidden, message)
            self.assertNotRegex(message, r'[A-Za-z]:[\\/]')
            refused += 1

        rule_cases = (
            tuple(rule for rule in base_rules
                  if rule[0] != '/reference_frame_generator.h'),
            tuple(rule for rule in base_rules
                  if rule[0] != '/reference_corpus/manifest.json'),
            tuple(rule for rule in base_rules
                  if rule[0] != '/reference_corpus/phase3a_1080p_120_manifest.json'),
            base_rules + (('/reference_corpus/manifest.schema.json',
                           'text', 'eol=lf'),),
            base_rules + (('/reference_corpus/*.json', 'text', 'eol=lf'),),
            base_rules + (base_rules[0],),
            tuple(reversed(base_rules)),
        )
        before = refused
        for candidate in rule_cases:
            self.assertNotEqual(candidate, base_rules)
            refuse(lambda candidate=candidate: self.check_reference_rules(candidate))
        self.assertEqual(refused - before, 7)

        syntax = (
            original.replace(b'/reference_frame_generator.h text eol=lf\n',
                             b'/reference_frame_generator.h text\n'),
            original.replace(b'/reference_corpus/manifest.json text eol=lf\n',
                             b'/reference_corpus/manifest.json text eol=lf extra\n'),
            original.replace(b'/reference_corpus/manifest.json text eol=lf\n',
                             b'reference_corpus/manifest.json text eol=lf\n'),
            original.replace(b'/reference_corpus/manifest.json text eol=lf\n',
                             b'/reference_corpus/manifest.json text eol=crlf\n'),
            original.replace(b'/reference_frame_generator.h text eol=lf\n',
                             b'/reference_frame_generator.h -text eol=lf\n'),
        )
        before = refused
        for data in syntax:
            self.assertNotEqual(data, original)
            refuse(lambda data=data: self.parse_reference_attribute_lines(
                relative, data))
        self.assertEqual(refused - before, 5)

        structure = (
            original.replace(b'/reference_frame_generator.h text eol=lf\n',
                             b'# extra comment\n/reference_frame_generator.h text eol=lf\n'),
            original.replace(b'/reference_frame_generator.h text eol=lf\n',
                             b'\n/reference_frame_generator.h text eol=lf\n'),
            original[:-1],
            original.replace(b'# Copyright', b'# Copyr\xffght'),
        )
        before = refused
        for data in structure:
            self.assertNotEqual(data, original)
            refuse(lambda data=data: self.parse_reference_attribute_lines(
                relative, data))
        self.assertEqual(refused - before, 4)

        swapped = original.replace(b'# Copyright', b'# copyright')
        self.assertEqual(len(swapped), byte_length)
        self.assertNotEqual(swapped, original)
        self.assertEqual(len(original[:-1]), byte_length - 1)
        before = refused
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            target = temporary_root.joinpath(*relative.split('/'))
            target.parent.mkdir(parents=True)

            def check_candidate(data=None):
                if data is not None:
                    target.write_bytes(data)
                return self.check_reference_attribute_file(
                    temporary_root, relative, byte_length, digest,
                    line_count, comment_count, rule_count, token_count)

            refuse(lambda: check_candidate(), forbidden=str(temporary_root))
            self.assertFalse(target.exists())
            for data in (
                swapped,
                original[:-1],
                b'',
                b'version https://git-lfs.github.com/spec/v1\n',
            ):
                refuse(lambda data=data: check_candidate(data),
                       forbidden=str(temporary_root))
            restored = check_candidate(original)
            self.assertEqual(restored, base_rules)
        self.assertEqual(refused - before, 5)
        self.assertEqual(refused, 21)


class RequiredCommandReferenceCorpusContentTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    FILES = {
        'tests/reference_corpus/import_provenance.json': (
            1137,
            '43feb87843398db1b6eb6efbbaf89e8b2b6efccf64cdf255c8484d7406b8b9a9',
            28,
        ),
        'tests/reference_corpus/manifest.schema.json': (
            2678,
            '1526b6e80edfec45fb73fdd76dd1197f9b2d3805e69d14aff1a1c2e9849c1de0',
            137,
        ),
        'tests/reference_corpus/README.md': (
            5201,
            '2ac4dacd01d76e4bc10f4a83fc4f0c47616ca55f23fe193411efbf0f3651927e',
            33,
        ),
    }
    BOUND_PATTERNS = (
        '/reference_frame_generator.h',
        '/reference_corpus/manifest.json',
        '/reference_corpus/phase3a_1080p_120_manifest.json',
    )
    BOUND_FILES = (
        'tests/reference_frame_generator.h',
        'tests/reference_corpus/manifest.json',
        'tests/reference_corpus/phase3a_1080p_120_manifest.json',
    )
    CORPUS_FILES = (
        'tests/reference_corpus/README.md',
        'tests/reference_corpus/import_provenance.json',
        'tests/reference_corpus/manifest.json',
        'tests/reference_corpus/manifest.schema.json',
        'tests/reference_corpus/phase3a_1080p_120_manifest.json',
    )
    OUTSIDE_FILES = (
        'tests/reference_corpus/README.md',
        'tests/reference_corpus/import_provenance.json',
        'tests/reference_corpus/manifest.schema.json',
    )
    JSON_FILES = (
        'tests/reference_corpus/import_provenance.json',
        'tests/reference_corpus/manifest.schema.json',
    )
    GENERATOR = (
        'tests/reference_frame_generator.h',
        12041,
        '14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672',
        231,
    )
    BOUND_TARGETS = {
        'tests/reference_corpus/manifest.json': (
            684587,
            'aabd1ef9c1ebc02891c8b229f0adf85130c0218ad9d32280aadcf2df3c1ebb43',
            1,
        ),
        'tests/reference_corpus/phase3a_1080p_120_manifest.json': (
            1457090,
            '67e4e8e062a561b6d2cb3ea06f563cf68e9be2a2f398f7ba7e1b745fe9b9954d',
            1,
        ),
    }
    PROVENANCE_RECORDS = {
        'tests/reference_corpus/manifest.json':
            'aabd1ef9c1ebc02891c8b229f0adf85130c0218ad9d32280aadcf2df3c1ebb43',
        'tests/reference_corpus/manifest.schema.json':
            '1a923ebc709651333987c0f3cb00af3e596391ad5a89b13c08f7bfb7447017a3',
        'tests/reference_corpus/phase3a_1080p_120_manifest.json':
            '67e4e8e062a561b6d2cb3ea06f563cf68e9be2a2f398f7ba7e1b745fe9b9954d',
        'tests/reference_frame_generator.h':
            '14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672',
    }
    UNBOUND = 'tests/reference_corpus/manifest.schema.json'
    UNBOUND_PIN = (
        '1a923ebc709651333987c0f3cb00af3e596391ad5a89b13c08f7bfb7447017a3')
    UNBOUND_ACTUAL = (
        '1526b6e80edfec45fb73fdd76dd1197f9b2d3805e69d14aff1a1c2e9849c1de0')
    UNRECORDED = (
        'tests/reference_corpus/README.md',
        'tests/reference_corpus/import_provenance.json',
    )
    SCHEMA_REQUIRED = (
        'schema_version', 'generator', 'source_files', 'sdk', 'cuda',
        'host', 'profile', 'runs', 'frames', 'artifacts',
    )
    SCHEMA_PROPERTIES = (
        'schema_version', 'generator', 'source_files', 'sdk', 'cuda',
        'host', 'profile', 'runs', 'frames', 'artifacts', 'artifact_bundle',
    )
    README_HEADINGS = (
        '# Windows/CUDA Reference Corpus',
        '## Build and export (Windows, MSVC, CUDA)',
        '## File and sample conventions',
        '## Captured local bundle (2026-10-14)',
        '## Verification performed',
    )
    PROVENANCE_KEYS = (
        'import_commit', 'repository', 'files',
        'generator_source_sha256', 'portable_generator',
    )
    IMPORT_COMMIT = 'addd8f46ca78a968b9c235baf3f7e3d53d8238f7'
    GENERATOR_SOURCE_SHA256 = (
        '569dfc35ba063e0cd20a450a866b6d7eec600ee643e051b08784c3a8c1c1697b')
    REPOSITORY = 'https://github.com/louis-0hrs/HyperCine'
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def reference_corpus_parts(relative):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or '\\' in relative
                or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError('Reference corpus path is unsafe: ' + label)
        return parts

    @classmethod
    def normalize_reference_corpus_bytes(cls, relative, raw):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(raw, bytes):
            raise ValueError(
                'Reference corpus file content is not bytes: ' + label)
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError(
                'Reference corpus file is a Git LFS pointer: ' + label)
        data = raw.replace(b'\r\n', b'\n')
        if b'\r' in data:
            raise ValueError(
                'Reference corpus file has a lone carriage return: ' + label)
        return data

    @classmethod
    def check_reference_corpus_file(cls, root, relative, byte_length, digest,
                                    line_count):
        parts = cls.reference_corpus_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError('Reference corpus file is missing: ' + relative)
        data = cls.normalize_reference_corpus_bytes(
            relative, target.read_bytes())
        if not data:
            raise ValueError('Reference corpus file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError(
                'Reference corpus file size mismatch: ' + relative)
        actual = hashlib.sha256(data).hexdigest()
        if actual != digest:
            raise ValueError(
                'Reference corpus file digest mismatch: ' + relative)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Reference corpus file is not UTF-8: ' + relative) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Reference corpus file has no final newline: ' + relative)
        if text.count('\n') != line_count:
            raise ValueError(
                'Reference corpus file line count mismatch: ' + relative)
        return data, text, actual

    @classmethod
    def check_reference_corpus_scope(cls, root, patterns):
        if not isinstance(patterns, (tuple, list)):
            raise ValueError('Reference corpus scope drift: patterns')
        bound = tuple('tests' + pattern for pattern in patterns)
        if bound != cls.BOUND_FILES:
            raise ValueError('Reference corpus scope drift: bound files')
        if set(bound) & set(cls.OUTSIDE_FILES):
            raise ValueError('Reference corpus scope drift: overlap')
        corpus = root.joinpath('tests', 'reference_corpus')
        if corpus.is_symlink() or not corpus.is_dir():
            raise ValueError('Reference corpus scope drift: corpus directory')
        names = tuple(sorted(entry.name for entry in corpus.iterdir()))
        if tuple('tests/reference_corpus/' + name
                 for name in names) != cls.CORPUS_FILES:
            raise ValueError('Reference corpus scope drift: corpus entries')
        corpus_files = []
        for relative in cls.CORPUS_FILES:
            target = root.joinpath(*relative.split('/'))
            if target.is_symlink() or not target.is_file():
                raise ValueError(
                    'Reference corpus scope drift: missing corpus file')
            corpus_files.append(relative)
        generator = root.joinpath(*cls.GENERATOR[0].split('/'))
        if generator.is_symlink() or not generator.is_file():
            raise ValueError('Reference corpus scope drift: missing generator')
        outside = [relative for relative in corpus_files
                   if relative in cls.OUTSIDE_FILES]
        bound_corpus = [relative for relative in corpus_files
                        if relative in bound]
        if (len(corpus_files), len(bound_corpus), len(outside)) != (5, 2, 3):
            raise ValueError('Reference corpus scope drift: counts')
        if tuple(outside) != cls.OUTSIDE_FILES:
            raise ValueError('Reference corpus scope drift: outside files')
        if len(bound) != 3 or len(bound) + len(outside) != 6:
            raise ValueError('Reference corpus scope drift: reference total')
        return {
            'corpus_files': len(corpus_files),
            'bound_corpus': len(bound_corpus),
            'outside': len(outside),
            'reference_files': len(bound) + len(outside),
            'bound': len(bound),
            'outside_names': tuple(PurePosixPath(relative).name
                                   for relative in outside),
        }

    @staticmethod
    def parse_reference_json(relative, data):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(data, bytes):
            raise ValueError('Reference corpus JSON is not bytes: ' + label)

        def unique_pairs(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        'Reference corpus JSON has a duplicate key: ' + label)
                result[key] = value
            return result

        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Reference corpus JSON is not UTF-8: ' + label) from None
        try:
            document = json.loads(text, object_pairs_hook=unique_pairs)
        except json.JSONDecodeError:
            raise ValueError(
                'Reference corpus JSON is malformed: ' + label) from None
        if not isinstance(document, dict):
            raise ValueError(
                'Reference corpus JSON is not an object: ' + label)
        return document

    @classmethod
    def check_reference_provenance(cls, provenance, actual_digests):
        if not isinstance(provenance, dict):
            raise ValueError('Reference corpus provenance is not an object')
        if set(provenance) != set(cls.PROVENANCE_KEYS):
            raise ValueError('Reference corpus provenance fields drift')
        commit = provenance['import_commit']
        if (not isinstance(commit, str)
                or re.fullmatch(r'[0-9a-f]{40}', commit) is None):
            raise ValueError(
                'Reference corpus provenance import commit drift')
        if commit != cls.IMPORT_COMMIT:
            raise ValueError(
                'Reference corpus provenance import commit drift')
        if provenance['repository'] != cls.REPOSITORY:
            raise ValueError('Reference corpus provenance repository drift')
        source = provenance['generator_source_sha256']
        if (not isinstance(source, str)
                or re.fullmatch(r'[0-9a-f]{64}', source) is None):
            raise ValueError(
                'Reference corpus provenance generator source drift')
        if source != cls.GENERATOR_SOURCE_SHA256:
            raise ValueError(
                'Reference corpus provenance generator source drift')
        files = provenance['files']
        generator = provenance['portable_generator']
        if not isinstance(files, list) or not isinstance(generator, dict):
            raise ValueError('Reference corpus provenance records drift')
        records = []
        for entry in files:
            if (not isinstance(entry, dict) or set(entry) != {'path', 'sha256'}
                    or not isinstance(entry['path'], str)
                    or not isinstance(entry['sha256'], str)):
                raise ValueError(
                    'Reference corpus provenance record shape drift')
            records.append((entry['path'], entry['sha256']))
        if (not isinstance(generator.get('path'), str)
                or not isinstance(generator.get('sha256'), str)):
            raise ValueError(
                'Reference corpus provenance generator shape drift')
        records.append((generator['path'], generator['sha256']))
        if len(files) != 3 or len(records) != 4:
            raise ValueError('Reference corpus provenance record count drift')
        paths = [path for path, _digest in records]
        if len(set(paths)) != 4:
            raise ValueError(
                'Reference corpus provenance record duplication drift')
        for path, digest in records:
            if re.fullmatch(r'[0-9a-f]{64}', digest) is None:
                raise ValueError(
                    'Reference corpus provenance digest format drift')
            if path not in cls.PROVENANCE_RECORDS:
                raise ValueError(
                    'Reference corpus provenance unknown record path')
        pins = dict(records)
        if pins != cls.PROVENANCE_RECORDS:
            raise ValueError('Reference corpus provenance pin drift')
        if not isinstance(actual_digests, dict):
            raise ValueError('Reference corpus actual digests drift')
        matched = []
        unbound = []
        for path, digest in records:
            actual = actual_digests.get(path)
            if not isinstance(actual, str):
                raise ValueError('Reference corpus actual digest missing')
            if digest == actual:
                matched.append(path)
            else:
                unbound.append(path)
        if len(matched) != 3 or len(unbound) != 1 or unbound[0] != cls.UNBOUND:
            raise ValueError('Reference corpus provenance binding drift')
        actual = actual_digests[cls.UNBOUND]
        if actual != cls.UNBOUND_ACTUAL:
            raise ValueError(
                'Reference corpus provenance schema actual drift')
        if pins[cls.UNBOUND] != cls.UNBOUND_PIN:
            raise ValueError('Reference corpus provenance schema pin drift')
        if pins[cls.UNBOUND] == actual:
            raise ValueError('Reference corpus provenance schema pin matches')
        recorded = set(paths)
        unrecorded = tuple(sorted(
            relative for relative in tuple(cls.FILES) + tuple(cls.BOUND_FILES)
            if relative not in recorded))
        if unrecorded != cls.UNRECORDED:
            raise ValueError(
                'Reference corpus provenance unrecorded drift')
        return {
            'records': len(records), 'files': len(files),
            'portable_generators': len(records) - len(files),
            'matched': len(matched), 'unbound': len(unbound),
            'unbound_path': unbound[0], 'unbound_pin': pins[unbound[0]],
            'unbound_actual': actual, 'unrecorded': len(unrecorded),
            'import_commit': commit, 'generator_source_sha256': source,
        }

    @classmethod
    def check_reference_schema(cls, schema):
        if not isinstance(schema, dict):
            raise ValueError('Reference corpus schema is not an object')
        if schema.get('$schema') != 'https://json-schema.org/draft/2020-12/schema':
            raise ValueError('Reference corpus schema dialect drift')
        if schema.get('title') != 'HyperCine Reference Corpus Manifest':
            raise ValueError('Reference corpus schema title drift')
        if schema.get('type') != 'object':
            raise ValueError('Reference corpus schema type drift')
        required = schema.get('required')
        if not isinstance(required, list) or tuple(required) != cls.SCHEMA_REQUIRED:
            raise ValueError('Reference corpus schema required drift')
        properties = schema.get('properties')
        if not isinstance(properties, dict):
            raise ValueError('Reference corpus schema properties drift')
        if tuple(sorted(properties)) != tuple(sorted(cls.SCHEMA_PROPERTIES)):
            raise ValueError('Reference corpus schema properties drift')
        return {
            'dialect': schema['$schema'], 'title': schema['title'],
            'required': len(required), 'properties': len(properties),
        }

    @classmethod
    def check_reference_readme(cls, text):
        if not isinstance(text, str):
            raise ValueError('Reference corpus README is not text')
        if not text.endswith('\n'):
            raise ValueError('Reference corpus README has no final newline')
        lines = text[:-1].split('\n')
        if len(lines) != 33:
            raise ValueError('Reference corpus README line count mismatch')
        headings = tuple(line for line in lines if line.startswith('#'))
        if headings != cls.README_HEADINGS:
            raise ValueError('Reference corpus README headings drift')
        if '`manifest.schema.json` defines schema version 1.' not in text:
            raise ValueError('Reference corpus README schema sentence drift')
        return {
            'lines': len(lines), 'headings': len(headings),
            'schema_mentions': text.count('manifest.schema.json'),
        }

    def test_three_outside_reference_files_match_pinned_lf_content(self):
        self.assertEqual(len(self.FILES), 3)
        self.assertEqual(len(self.BOUND_PATTERNS), 3)
        self.assertEqual(len(self.BOUND_FILES), 3)
        self.assertEqual(len(self.CORPUS_FILES), 5)
        self.assertEqual(tuple(sorted(self.BOUND_PATTERNS)), (
            '/reference_corpus/manifest.json',
            '/reference_corpus/phase3a_1080p_120_manifest.json',
            '/reference_frame_generator.h',
        ))
        self.assertEqual(tuple(sorted(self.FILES)), self.OUTSIDE_FILES)
        total_bytes = 0
        total_lines = 0
        contents = {}
        texts = {}
        for relative in sorted(self.FILES):
            byte_length, digest, line_count = self.FILES[relative]
            with self.subTest(file=relative):
                data, text, actual = self.check_reference_corpus_file(
                    self.root, relative, byte_length, digest, line_count)
                self.assertEqual(len(data), byte_length)
                self.assertEqual(actual, digest)
                self.assertEqual(text.count('\n'), line_count)
                self.assertTrue(text.endswith('\n'))
                self.assertNotIn('\r', text)
                contents[relative] = data
                texts[relative] = text
                total_bytes += len(data)
                total_lines += line_count
        self.assertEqual(total_bytes, 9016)
        self.assertEqual(total_lines, 198)
        self.assertEqual(tuple(sorted(self.JSON_FILES)), (
            'tests/reference_corpus/import_provenance.json',
            'tests/reference_corpus/manifest.schema.json',
        ))
        for relative in self.JSON_FILES:
            self.assertIsInstance(
                self.parse_reference_json(relative, contents[relative]), dict)
        readme = self.check_reference_readme(
            texts['tests/reference_corpus/README.md'])
        self.assertEqual(readme, {
            'lines': 33, 'headings': 5, 'schema_mentions': 1,
        })
        scope = self.check_reference_corpus_scope(
            self.root, self.BOUND_PATTERNS)
        self.assertEqual(scope, {
            'corpus_files': 5, 'bound_corpus': 2, 'outside': 3,
            'reference_files': 6, 'bound': 3,
            'outside_names': ('README.md', 'import_provenance.json',
                              'manifest.schema.json'),
        })

    def test_unbound_schema_record_keeps_as_imported_pin(self):
        self.assertEqual(len(self.PROVENANCE_RECORDS), 4)
        actual = {}
        decoded = {}
        for relative in sorted(self.FILES):
            byte_length, digest, line_count = self.FILES[relative]
            data, text, measured = self.check_reference_corpus_file(
                self.root, relative, byte_length, digest, line_count)
            actual[relative] = measured
            decoded[relative] = (data, text)
        generator_relative, generator_bytes, generator_digest, generator_lines = (
            self.GENERATOR)
        bound_specs = dict(self.BOUND_TARGETS)
        bound_specs[generator_relative] = (
            generator_bytes, generator_digest, generator_lines)
        self.assertEqual(len(bound_specs), 3)
        for relative in sorted(bound_specs):
            byte_length, digest, line_count = bound_specs[relative]
            data, text, measured = self.check_reference_corpus_file(
                self.root, relative, byte_length, digest, line_count)
            self.assertEqual(text.count('\n'), line_count)
            actual[relative] = measured
        self.assertEqual(len(actual), 6)
        provenance = self.parse_reference_json(
            'tests/reference_corpus/import_provenance.json',
            decoded['tests/reference_corpus/import_provenance.json'][0])
        self.assertEqual(tuple(provenance), self.PROVENANCE_KEYS)
        self.assertEqual(len(provenance), 5)
        summary = self.check_reference_provenance(provenance, actual)
        self.assertEqual(summary, {
            'records': 4, 'files': 3, 'portable_generators': 1,
            'matched': 3, 'unbound': 1, 'unbound_path': self.UNBOUND,
            'unbound_pin': self.UNBOUND_PIN,
            'unbound_actual': self.UNBOUND_ACTUAL,
            'unrecorded': 2, 'import_commit': self.IMPORT_COMMIT,
            'generator_source_sha256': self.GENERATOR_SOURCE_SHA256,
        })
        self.assertNotEqual(self.UNBOUND_PIN, self.UNBOUND_ACTUAL)
        self.assertEqual(actual[self.UNBOUND], self.UNBOUND_ACTUAL)
        self.assertEqual(
            self.PROVENANCE_RECORDS[self.UNBOUND], self.UNBOUND_PIN)
        schema = self.parse_reference_json(
            self.UNBOUND, decoded[self.UNBOUND][0])
        self.assertEqual(self.check_reference_schema(schema), {
            'dialect': 'https://json-schema.org/draft/2020-12/schema',
            'title': 'HyperCine Reference Corpus Manifest',
            'required': 10, 'properties': 11,
        })
        self.assertEqual(tuple(schema['required']), self.SCHEMA_REQUIRED)
        self.assertEqual(
            tuple(schema['properties']), self.SCHEMA_PROPERTIES)
        self.assertEqual(len(decoded[self.UNBOUND][0]), 2678)

    def test_reference_corpus_content_and_record_drift_is_refused(self):
        refused = 0

        def refuse(check, fragment=None, forbidden=None):
            nonlocal refused
            with self.subTest(case=refused), self.assertRaises(ValueError) as caught:
                check()
            message = str(caught.exception)
            self.assertTrue(message.startswith('Reference corpus '), message)
            self.assertNotIn(str(self.root), message)
            if forbidden is not None:
                self.assertNotIn(forbidden, message)
            if fragment is not None:
                self.assertIn(fragment, message)
            self.assertNotRegex(message, r'[A-Za-z]:[\\/]')
            refused += 1

        relative = 'tests/reference_corpus/README.md'
        byte_length, digest, line_count = self.FILES[relative]
        for unsafe in (
            '/tests/reference_corpus/README.md',
            'tests\\reference_corpus\\README.md',
            'tests/reference_corpus/../README.md',
            'tests//reference_corpus/README.md',
        ):
            refuse(lambda unsafe=unsafe: self.check_reference_corpus_file(
                self.root, unsafe, byte_length, digest, line_count),
                fragment='Reference corpus path is unsafe')
        self.assertEqual(refused, 4)

        original = self.root.joinpath(*relative.split('/')).read_bytes()
        original = original.replace(b'\r\n', b'\n')
        swapped = original.replace(b'Reference Corpus', b'reference corpus')
        self.assertNotEqual(swapped, original)
        self.assertEqual(len(swapped), len(original))
        non_utf8 = original.replace(b'# Windows', b'# W\xffndows')
        self.assertNotEqual(non_utf8, original)
        self.assertEqual(len(non_utf8), len(original))
        self.assertNotEqual(original[:-1], original)
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            target = temporary_root.joinpath(*relative.split('/'))
            target.parent.mkdir(parents=True)

            def check_candidate(data=None):
                if data is not None:
                    target.write_bytes(data)
                return self.check_reference_corpus_file(
                    temporary_root, relative, byte_length, digest, line_count)

            refuse(lambda: check_candidate(),
                   fragment='Reference corpus file is missing',
                   forbidden=str(temporary_root))
            self.assertFalse(target.exists())
            for data, fragment in (
                (b'', 'Reference corpus file is empty'),
                (b'version https://git-lfs.github.com/spec/v1\n',
                 'Reference corpus file is a Git LFS pointer'),
                (swapped, 'Reference corpus file digest mismatch'),
                (original[:-1], 'Reference corpus file size mismatch'),
                (non_utf8, 'Reference corpus file digest mismatch'),
            ):
                refuse(lambda data=data: check_candidate(data),
                       fragment=fragment, forbidden=str(temporary_root))
            restored, restored_text, restored_digest = check_candidate(original)
            self.assertEqual(restored, original)
            self.assertEqual(restored_digest, digest)
            self.assertEqual(restored_text.count('\n'), line_count)
        self.assertEqual(refused, 10)

        json_relative = 'tests/reference_corpus/manifest.schema.json'
        parser_cases = (
            (b'{"a": 1, "a": 2}', 'Reference corpus JSON has a duplicate key'),
            (b'{"a": ', 'Reference corpus JSON is malformed'),
            (b'[]', 'Reference corpus JSON is not an object'),
            (b'{"a": "\xff"}', 'Reference corpus JSON is not UTF-8'),
            ('{}', 'Reference corpus JSON is not bytes'),
        )
        for data, fragment in parser_cases:
            refuse(lambda data=data: self.parse_reference_json(
                json_relative, data), fragment=fragment)
        self.assertEqual(refused, 15)
        self.assertEqual(
            self.parse_reference_json(json_relative, b'{"a": 1}'), {'a': 1})

        provenance_relative = 'tests/reference_corpus/import_provenance.json'
        base = self.parse_reference_json(
            provenance_relative,
            self.root.joinpath(*provenance_relative.split('/')).read_bytes())
        actual = {
            'tests/reference_corpus/import_provenance.json':
                '43feb87843398db1b6eb6efbbaf89e8b2b6efccf64cdf255c8484d7406b8b9a9',
            'tests/reference_corpus/manifest.schema.json': self.UNBOUND_ACTUAL,
            'tests/reference_corpus/README.md':
                '2ac4dacd01d76e4bc10f4a83fc4f0c47616ca55f23fe193411efbf0f3651927e',
            'tests/reference_corpus/manifest.json':
                'aabd1ef9c1ebc02891c8b229f0adf85130c0218ad9d32280aadcf2df3c1ebb43',
            'tests/reference_corpus/phase3a_1080p_120_manifest.json':
                '67e4e8e062a561b6d2cb3ea06f563cf68e9be2a2f398f7ba7e1b745fe9b9954d',
            'tests/reference_frame_generator.h':
                '14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672',
        }
        self.assertEqual(
            self.check_reference_provenance(base, actual)['matched'], 3)

        def mutated(change):
            candidate = copy.deepcopy(base)
            change(candidate)
            return candidate

        provenance_cases = (
            (lambda candidate: candidate['files'][0].pop('sha256'),
             'Reference corpus provenance record shape drift'),
            (lambda candidate: candidate['files'][0].update({'extra': 'x'}),
             'Reference corpus provenance record shape drift'),
            (lambda candidate: candidate['files'][0].update({'sha256': 123}),
             'Reference corpus provenance record shape drift'),
            (lambda candidate: candidate.update({'portable_generator': []}),
             'Reference corpus provenance records drift'),
            (lambda candidate: candidate['files'].pop(),
             'Reference corpus provenance record count drift'),
            (lambda candidate: candidate['files'][1].update(
                {'path': candidate['files'][0]['path']}),
             'Reference corpus provenance record duplication drift'),
            (lambda candidate: candidate['files'][0].update(
                {'path': 'tests/reference_corpus/unknown.json'}),
             'Reference corpus provenance unknown record path'),
            (lambda candidate: candidate['files'][1].update(
                {'sha256': self.UNBOUND_ACTUAL}),
             'Reference corpus provenance pin drift'),
        )
        for change, fragment in provenance_cases:
            refuse(lambda change=change: self.check_reference_provenance(
                mutated(change), actual), fragment=fragment)
        old_schema = dict(actual)
        old_schema[self.UNBOUND] = self.UNBOUND_PIN
        refuse(lambda: self.check_reference_provenance(base, old_schema),
               fragment='Reference corpus provenance binding drift')
        self.assertEqual(refused, 24)


class RequiredCommandFixtureTextLfBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    TEXT_FILES = {
        'tests/verify_filmscan3_fixtures.cmake': (
            806,
            '2be073a8a4047575aa647e6334e3ff2d895baa01c52f21a9a2668e99ea4c1004',
            16,
        ),
        'tests/verify_oracle_fixtures.cmake': (
            2066,
            '70b56b8f415bdc85ce9986e0edfdaf3507f63f34bf6ab82b56ed0dcffe546ca8',
            46,
        ),
        'tests/fixtures/standalone/manifest.json': (
            2035,
            '8aa35f8da3916876879f72f61c52269bebad47cbdd53429bc499ee707dfecafa',
            68,
        ),
        'tests/fixtures/windows-oracle/manifest.json': (
            1648,
            'b725618d89c20da2e371cec604b2a5a51167f2d3e04881b583278136036153bb',
            50,
        ),
        'tests/fixtures/macos-filmscan3/manifest.json': (
            2438,
            'b0e4d8dfd83f2fc15414a5e58dd89b2c0e093a3ee44788ac289fb11b4d6701b7',
            66,
        ),
    }
    JSON_FILES = (
        'tests/fixtures/macos-filmscan3/manifest.json',
        'tests/fixtures/standalone/manifest.json',
        'tests/fixtures/windows-oracle/manifest.json',
    )
    CMAKE_FILES = (
        'tests/verify_filmscan3_fixtures.cmake',
        'tests/verify_oracle_fixtures.cmake',
    )
    FIXTURE_ATTRIBUTES = {
        'tests/fixtures/standalone/.gitattributes': (
            182,
            'cc54db0db2ea7fa049fc761c1da605129da5decfa8618e1eab56585e8538041f',
            6,
            4,
        ),
        'tests/fixtures/windows-oracle/.gitattributes': (
            171,
            'db9d3401567330bcffa47df21c6f3be85a932eba8423553a924364023d9a1ed7',
            5,
            3,
        ),
        'tests/fixtures/macos-filmscan3/.gitattributes': (
            99,
            '539fda03ae33c52753506eec15457129b74c4c781d55cd8ed5ad9131a7e56b27',
            3,
            1,
        ),
    }
    FIXTURE_RULES = {
        'tests/fixtures/standalone': (
            ('*.cfhd', 'binary'),
            ('*.p10', 'binary'),
            ('*.input-p10', 'binary'),
            ('*.bgra', 'binary'),
        ),
        'tests/fixtures/windows-oracle': (
            ('*.cfhd', 'binary'),
            ('*.sdk-p10', 'binary'),
            ('*.sdk-bgra', 'binary'),
        ),
        'tests/fixtures/macos-filmscan3': (
            ('*.cfhd', '-text'),
        ),
    }
    REFERENCE_ATTRIBUTE_FILE = (
        'tests/.gitattributes',
        344,
        'e98dce6b5e4552193761f7532fd06b7de2386097dc5b86c7828be36e313d27f2',
        6,
        3,
    )
    REFERENCE_RULES = (
        '/reference_frame_generator.h',
        '/reference_corpus/manifest.json',
        '/reference_corpus/phase3a_1080p_120_manifest.json',
    )
    TOTAL_BYTES = 8993
    TOTAL_LINES = 246
    TOTAL_CRLF_BYTES = 9239
    COPYRIGHT = '# Copyright (c) 2026 HyperCine Contributors.'
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def text_file_parts(relative):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or '\\' in relative
                or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError('Fixture text file path is unsafe: ' + label)
        return parts

    @classmethod
    def normalize_text_file_bytes(cls, relative, raw):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(raw, bytes):
            raise ValueError('Fixture text file content is not bytes: ' + label)
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError(
                'Fixture text file is a Git LFS pointer: ' + label)
        if raw.count(b'\r') != raw.count(b'\r\n'):
            raise ValueError(
                'Fixture text file has a lone carriage return: ' + label)
        data = raw.replace(b'\r\n', b'\n')
        if raw not in (data, data.replace(b'\n', b'\r\n')):
            raise ValueError(
                'Fixture text file line ending drift: ' + label)
        return data

    @classmethod
    def check_text_file(cls, root, relative, byte_length, digest, line_count):
        parts = cls.text_file_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError('Fixture text file is missing: ' + relative)
        data = cls.normalize_text_file_bytes(relative, target.read_bytes())
        if not data:
            raise ValueError('Fixture text file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError('Fixture text file size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Fixture text file digest mismatch: ' + relative)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Fixture text file is not UTF-8: ' + relative) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Fixture text file has no final newline: ' + relative)
        lines = text[:-1].split('\n')
        if len(lines) != line_count:
            raise ValueError(
                'Fixture text file line count mismatch: ' + relative)
        crlf = data.replace(b'\n', b'\r\n')
        return {
            'data': data, 'text': text, 'crlf_bytes': len(crlf),
        }

    @staticmethod
    def parse_fixture_attribute_lines(relative, data):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(data, bytes):
            raise ValueError(
                'Fixture text file attribute is not bytes: ' + label)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Fixture text file attribute is not UTF-8: ' + label) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Fixture text file attribute has no final newline: ' + label)
        lines = text[:-1].split('\n')
        if len(lines) < 2 or any(not line.startswith('#') for line in lines[:2]):
            raise ValueError(
                'Fixture text file attribute header drift: ' + label)
        if any(line.startswith('#') for line in lines[2:]):
            raise ValueError(
                'Fixture text file attribute header drift: ' + label)
        rules = []
        seen = set()
        for line in lines[2:]:
            if not line:
                raise ValueError(
                    'Fixture text file attribute has a blank line: ' + label)
            tokens = line.split()
            if len(tokens) != 2:
                raise ValueError(
                    'Fixture text file attribute line drift: ' + label)
            pattern, directive = tokens
            if (not pattern.startswith('*')
                    or any(character in pattern for character in '/\\')
                    or any(character.isspace() for character in pattern)):
                raise ValueError(
                    'Fixture text file attribute pattern drift: ' + label)
            if directive not in ('binary', '-text'):
                raise ValueError(
                    'Fixture text file attribute directive drift: ' + label)
            if pattern in seen:
                raise ValueError(
                    'Fixture text file attribute duplicate pattern: ' + label)
            seen.add(pattern)
            rules.append((pattern, directive))
        return tuple(rules)

    @classmethod
    def check_fixture_attribute_file(cls, root, relative, byte_length, digest,
                                     line_count, pattern_count):
        parts = cls.text_file_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(
                'Fixture text file attribute is missing: ' + relative)
        data = cls.normalize_text_file_bytes(relative, target.read_bytes())
        if not data:
            raise ValueError(
                'Fixture text file attribute is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError(
                'Fixture text file attribute size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(
                'Fixture text file attribute digest mismatch: ' + relative)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Fixture text file attribute is not UTF-8: ' + relative) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Fixture text file attribute has no final newline: ' + relative)
        if len(text[:-1].split('\n')) != line_count:
            raise ValueError(
                'Fixture text file attribute line count mismatch: ' + relative)
        rules = cls.parse_fixture_attribute_lines(relative, data)
        if len(rules) != pattern_count:
            raise ValueError(
                'Fixture text file attribute pattern count mismatch: ' + relative)
        return rules

    @staticmethod
    def parse_reference_attribute_patterns(relative, data):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(data, bytes):
            raise ValueError(
                'Fixture text file reference attribute is not bytes: ' + label)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Fixture text file reference attribute is not UTF-8: '
                + label) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Fixture text file reference attribute has no final newline: '
                + label)
        lines = text[:-1].split('\n')
        if len(lines) < 3 or any(not line.startswith('#') for line in lines[:3]):
            raise ValueError(
                'Fixture text file reference attribute header drift: ' + label)
        if any(line.startswith('#') for line in lines[3:]):
            raise ValueError(
                'Fixture text file reference attribute header drift: ' + label)
        patterns = []
        seen = set()
        for line in lines[3:]:
            if not line:
                raise ValueError(
                    'Fixture text file reference attribute has a blank line: '
                    + label)
            tokens = line.split()
            if len(tokens) != 3:
                raise ValueError(
                    'Fixture text file reference attribute line drift: ' + label)
            pattern, text_attr, eol_attr = tokens
            if (not pattern.startswith('/')
                    or any(character in pattern for character in '*?[]\\')
                    or any(character.isspace() for character in pattern)
                    or '..' in pattern.split('/')):
                raise ValueError(
                    'Fixture text file reference attribute pattern drift: '
                    + label)
            if text_attr != 'text' or eol_attr != 'eol=lf':
                raise ValueError(
                    'Fixture text file reference attribute directive drift: '
                    + label)
            if pattern in seen:
                raise ValueError(
                    'Fixture text file reference attribute duplicate pattern: '
                    + label)
            seen.add(pattern)
            patterns.append(pattern)
        return tuple(patterns)

    @staticmethod
    def text_attribute_state(relative, rules_by_dir, reference_patterns):
        parts = RequiredCommandFixtureTextLfBindingTests.text_file_parts(relative)
        directory = '/'.join(parts[:-1])
        name = parts[-1]
        for pattern, directive in rules_by_dir.get(directory, ()):
            if fnmatch.fnmatchcase(name, pattern):
                return 'unset' if directive in ('binary', '-text') else 'other'
        for pattern in reference_patterns:
            if relative == 'tests' + pattern:
                return 'lf'
        return 'unspecified'

    @classmethod
    def check_text_attribute_scope(cls, relative, rules_by_dir,
                                   reference_patterns):
        if (not isinstance(rules_by_dir, dict)
                or set(rules_by_dir) != set(cls.FIXTURE_RULES)):
            raise ValueError('Fixture text file attribute scope drift')
        state = cls.text_attribute_state(
            relative, rules_by_dir, reference_patterns)
        if state == 'unset':
            raise ValueError(
                'Fixture text file fixture attribute pin: ' + relative)
        if state == 'lf':
            raise ValueError(
                'Fixture text file reference attribute pin: ' + relative)
        if state != 'unspecified':
            raise ValueError(
                'Fixture text file attribute scope drift: ' + relative)
        return state

    def test_five_fixture_text_files_pin_committed_lf_content(self):
        self.assertEqual(len(self.TEXT_FILES), 5)
        self.assertEqual(tuple(sorted(self.TEXT_FILES)),
                         tuple(sorted(self.JSON_FILES + self.CMAKE_FILES)))
        self.assertEqual(len(self.JSON_FILES), 3)
        self.assertEqual(len(self.CMAKE_FILES), 2)
        total_bytes = 0
        total_lines = 0
        total_crlf = 0
        contents = {}
        texts = {}
        for relative in sorted(self.TEXT_FILES):
            byte_length, digest, line_count = self.TEXT_FILES[relative]
            with self.subTest(file=relative):
                checked = self.check_text_file(
                    self.root, relative, byte_length, digest, line_count)
                data = checked['data']
                text = checked['text']
                self.assertEqual(len(data), byte_length)
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                self.assertNotIn(b'\r', data)
                self.assertTrue(data.endswith(b'\n'))
                self.assertEqual(len(text[:-1].split('\n')), line_count)
                crlf = data.replace(b'\n', b'\r\n')
                self.assertEqual(len(crlf), byte_length + line_count)
                self.assertEqual(checked['crlf_bytes'], len(crlf))
                self.assertEqual(
                    self.normalize_text_file_bytes(relative, crlf), data)
                contents[relative] = data
                texts[relative] = text
                total_bytes += len(data)
                total_lines += line_count
                total_crlf += len(crlf)
        self.assertEqual(total_bytes, self.TOTAL_BYTES)
        self.assertEqual(total_lines, self.TOTAL_LINES)
        self.assertEqual(total_crlf, self.TOTAL_CRLF_BYTES)

        def reject_duplicates(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        'Fixture text file JSON duplicate key: ' + key)
                result[key] = value
            return result

        for relative in self.JSON_FILES:
            manifest = json.loads(
                texts[relative], object_pairs_hook=reject_duplicates)
            self.assertIsInstance(manifest, dict, relative)
            self.assertTrue(manifest, relative)
            self.assertTrue(contents[relative].startswith(b'{\n'), relative)
        for relative in self.CMAKE_FILES:
            self.assertTrue(
                texts[relative].startswith(self.COPYRIGHT + '\n'), relative)

    def test_text_files_stay_outside_fixture_and_reference_attributes(self):
        rules_by_dir = {}
        for relative in sorted(self.FIXTURE_ATTRIBUTES):
            byte_length, digest, line_count, pattern_count = (
                self.FIXTURE_ATTRIBUTES[relative])
            rules_by_dir[relative.rsplit('/', 1)[0]] = (
                self.check_fixture_attribute_file(
                    self.root, relative, byte_length, digest, line_count,
                    pattern_count))
        self.assertEqual(set(rules_by_dir), set(self.FIXTURE_RULES))
        self.assertEqual(rules_by_dir, self.FIXTURE_RULES)
        directives = {}
        tokens = set()
        for rules in rules_by_dir.values():
            for pattern, directive in rules:
                tokens.add(pattern)
                directives[directive] = directives.get(directive, 0) + 1
        self.assertEqual(sum(directives.values()), 8)
        self.assertEqual(directives, {'binary': 7, '-text': 1})
        self.assertEqual(len(tokens), 6)

        relative, byte_length, digest, line_count, pattern_count = (
            self.REFERENCE_ATTRIBUTE_FILE)
        data = self.normalize_text_file_bytes(
            relative, self.root.joinpath(*relative.split('/')).read_bytes())
        self.assertEqual(len(data), byte_length)
        self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
        self.assertEqual(len(data.decode('utf-8')[:-1].split('\n')), line_count)
        reference_patterns = self.parse_reference_attribute_patterns(
            relative, data)
        self.assertEqual(reference_patterns, self.REFERENCE_RULES)
        self.assertEqual(len(reference_patterns), pattern_count)

        states = {}
        hits = 0
        for relative in sorted(self.TEXT_FILES):
            states[relative] = self.check_text_attribute_scope(
                relative, rules_by_dir, reference_patterns)
            parts = relative.split('/')
            directory = '/'.join(parts[:-1])
            name = parts[-1]
            for pattern, directive in rules_by_dir.get(directory, ()):
                hits += fnmatch.fnmatchcase(name, pattern)
            for pattern in reference_patterns:
                hits += relative == 'tests' + pattern
        self.assertEqual(states, {relative: 'unspecified'
                                  for relative in sorted(self.TEXT_FILES)})
        self.assertEqual(hits, 0)
        self.assertEqual(
            self.text_attribute_state(
                'tests/fixtures/standalone/canonical.cfhd', rules_by_dir,
                reference_patterns), 'unset')
        self.assertEqual(
            self.text_attribute_state(
                'tests/fixtures/macos-filmscan3/flat.cfhd', rules_by_dir,
                reference_patterns), 'unset')
        self.assertEqual(
            self.text_attribute_state(
                'tests/reference_corpus/manifest.json', rules_by_dir,
                reference_patterns), 'lf')
        self.assertEqual(
            self.text_attribute_state(
                'tests/reference_frame_generator.h', rules_by_dir,
                reference_patterns), 'lf')

    def test_crlf_checkout_normalization_and_attribute_drift_is_refused(self):
        refused = 0

        def refuse(check, forbidden=None):
            nonlocal refused
            with self.subTest(case=refused), self.assertRaises(ValueError) as caught:
                check()
            message = str(caught.exception)
            self.assertTrue(message.startswith('Fixture text file'), message)
            self.assertNotIn(str(self.root), message)
            if forbidden is not None:
                self.assertNotIn(forbidden, message)
            self.assertNotRegex(message, r'[A-Za-z]:[\\/]')
            refused += 1

        relative = 'tests/fixtures/standalone/manifest.json'
        byte_length, digest, line_count = self.TEXT_FILES[relative]
        original = self.normalize_text_file_bytes(
            relative, self.root.joinpath(*relative.split('/')).read_bytes())
        self.assertEqual(len(original), byte_length)
        self.assertEqual(hashlib.sha256(original).hexdigest(), digest)
        self.assertEqual(
            self.normalize_text_file_bytes(
                relative, original.replace(b'\n', b'\r\n')), original)
        self.assertEqual(
            self.normalize_text_file_bytes(relative, original), original)

        base_rules = {directory: tuple(rules)
                      for directory, rules in self.FIXTURE_RULES.items()}
        before = refused
        for unsafe in (
                '/etc/passwd',
                'tests\\fixtures\\standalone\\manifest.json',
                'tests/fixtures/../manifest.json',
                'tests//fixtures/standalone/manifest.json',
        ):
            refuse(lambda unsafe=unsafe: self.text_file_parts(unsafe))
        self.assertEqual(refused - before, 4)

        before = refused
        for relative, directory, rule in (
                ('tests/fixtures/standalone/manifest.json',
                 'tests/fixtures/standalone', ('*.json', 'binary')),
                ('tests/fixtures/windows-oracle/manifest.json',
                 'tests/fixtures/windows-oracle', ('*.json', '-text')),
                ('tests/fixtures/macos-filmscan3/manifest.json',
                 'tests/fixtures/macos-filmscan3', ('*.json', 'binary')),
        ):
            candidate = {key: tuple(value)
                         for key, value in self.FIXTURE_RULES.items()}
            candidate[directory] = candidate[directory] + (rule,)
            refuse(lambda relative=relative, candidate=candidate:
                   self.check_text_attribute_scope(
                       relative, candidate, self.REFERENCE_RULES))
        for relative in self.CMAKE_FILES:
            candidate = self.REFERENCE_RULES + (
                '/' + relative.split('/')[-1],)
            refuse(lambda relative=relative, candidate=candidate:
                   self.check_text_attribute_scope(
                       relative, base_rules, candidate))
        self.assertEqual(refused - before, 5)

        standalone_attribute = (
            'tests/fixtures/standalone/.gitattributes')
        attribute_data = self.normalize_text_file_bytes(
            standalone_attribute, self.root.joinpath(
                *standalone_attribute.split('/')).read_bytes())
        reference_relative, reference_length, reference_digest, _, _ = (
            self.REFERENCE_ATTRIBUTE_FILE)
        reference_data = self.normalize_text_file_bytes(
            reference_relative, self.root.joinpath(
                *reference_relative.split('/')).read_bytes())
        self.assertEqual(len(reference_data), reference_length)
        self.assertEqual(
            hashlib.sha256(reference_data).hexdigest(), reference_digest)
        reference_line = b'/reference_corpus/manifest.json text eol=lf\n'
        self.assertIn(reference_line, reference_data)
        before = refused
        for check in (
                lambda: self.parse_fixture_attribute_lines(
                    standalone_attribute,
                    attribute_data.replace(
                        b'*.cfhd binary\n', b'# extra\n*.cfhd binary\n', 1)),
                lambda: self.parse_fixture_attribute_lines(
                    standalone_attribute,
                    attribute_data.replace(
                        b'*.bgra binary\n', b'*.bgra text\n', 1)),
                lambda: self.parse_reference_attribute_patterns(
                    reference_relative,
                    reference_data.replace(b'eol=lf', b'eol=crlf', 1)),
                lambda: self.parse_reference_attribute_patterns(
                    reference_relative, reference_data + reference_line),
        ):
            refuse(check)
        self.assertEqual(refused - before, 4)

        swapped = original.replace(b'"files"', b'"Files"')
        self.assertEqual(len(swapped), len(original))
        self.assertNotEqual(swapped, original)
        lines = original.split(b'\n')
        half = len(lines) // 2
        mixed = (b'\r\n'.join(lines[:half]) + b'\n'
                 + b'\n'.join(lines[half:]))
        lone_cr = original.replace(b'\n', b'\r', 1)
        no_final_newline = original[:-1] + b' '
        self.assertEqual(len(no_final_newline), len(original))
        non_utf8 = bytearray(original)
        non_utf8[original.index(b'"files"')] = 0xFF
        non_utf8 = bytes(non_utf8)
        self.assertEqual(len(non_utf8), len(original))
        before = refused
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            target = temporary_root.joinpath(*relative.split('/'))
            target.parent.mkdir(parents=True)

            def check_candidate(raw=None):
                if raw is not None:
                    target.write_bytes(raw)
                return self.check_text_file(
                    temporary_root, relative, byte_length, digest, line_count)

            refuse(lambda: check_candidate(), forbidden=str(temporary_root))
            self.assertFalse(target.exists())
            for raw in (
                    b'',
                    b'version https://git-lfs.github.com/spec/v1\n',
                    lone_cr,
                    mixed,
                    swapped,
                    original[:-1],
                    no_final_newline,
                    non_utf8,
                    original + b'\n',
            ):
                refuse(lambda raw=raw: check_candidate(raw),
                       forbidden=str(temporary_root))
            restored = check_candidate(original)
            self.assertEqual(restored['data'], original)
            self.assertEqual(restored['text'], original.decode('utf-8'))
            self.assertEqual(
                restored['crlf_bytes'], byte_length + line_count)
        self.assertEqual(refused - before, 10)
        self.assertEqual(refused, 23)


class RequiredCommandDocsAttributeBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    DOCS_ATTRIBUTE_FILE = (
        'docs/.gitattributes',
        770,
        'ec362a9a99eba2b15d3e72f5e6cf69529cc2e7b108b6057fefd825cc009fa8ae',
        12,
        10,
        2,
        6,
    )
    EVIDENCE_ATTRIBUTE_FILE = (
        'docs/evidence/.gitattributes',
        337,
        '8bb1712fee7646c72ad053354805cbbb0ede02e5d3cd74416db02da6c6e35db5',
        4,
        2,
        2,
        6,
    )
    WHITESPACE = (
        'whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol')
    DOCS_RULES = (
        ('/SDK_GAP_PARITY_46.json', '-text', WHITESPACE),
        ('/SDK_GAP_TRAJECTORY_46.json', '-text', WHITESPACE),
    )
    EVIDENCE_RULES = (
        ('sdk-rca-2026-10-28/*.json', '-text', WHITESPACE),
        ('sdk-rca-all-channels-2026-10-28/*.json', '-text', WHITESPACE),
    )
    FILES = {
        'docs/SDK_GAP_PARITY_46.json': (
            101654,
            '24ae84d6221e602f96d851a7a75874bc2ecd6caa89dcb8c481651dc4c797882c',
            501, 'lf', True, 'dict'),
        'docs/SDK_GAP_TRAJECTORY_46.json': (
            46414,
            '1b79278947c259fa010d4c5d33d9dafcb8fc30d412c45c0229501b70a1494a10',
            136, 'lf', True, 'dict'),
        'docs/evidence/sdk-rca-2026-10-28/calls.json': (
            268892,
            '367b6d91f3580073ac55bc1a06012a1a6408952782ebb50a05b9218846368723',
            11822, 'crlf', True, 'list'),
        'docs/evidence/sdk-rca-2026-10-28/plan.json': (
            1816,
            '2764cea503478a67955a1e734388e40e268b90bae7ba61275f35f70f59f87227',
            63, 'crlf', True, 'dict'),
        'docs/evidence/sdk-rca-2026-10-28/provenance.json': (
            1242,
            'b62a899caf7709f28c3ef54ac71081de29f1b72fae6fb8ad95423ac12ca552f8',
            28, 'crlf', True, 'dict'),
        'docs/evidence/sdk-rca-2026-10-28/summary.json': (
            16645,
            'd9ea088759090a9616eb2f18c2ebd90ddc674fb84b495f57a67f40cea5918156',
            746, 'crlf', True, 'list'),
        'docs/evidence/sdk-rca-2026-10-28/validation.json': (
            6815,
            '43bb4958ead35eb04d9785d26bb6fb53461ca6ec6f23c0f1b9a10746ec51baf6',
            293, 'crlf', True, 'dict'),
        'docs/evidence/sdk-rca-2026-10-28/verification.json': (
            1241,
            'd378d196eb1f9fe0250b57f08b3f0a25c334de2872745e2aa69f867b22367903',
            67, 'crlf', True, 'dict'),
        'docs/evidence/sdk-rca-all-channels-2026-10-28/calls.json': (
            131167,
            'fadee70e6360186efc76fa99e5d083afcc69645b5e9e3ea1a6944c403b6988b1',
            6966, 'crlf', False, 'list'),
        'docs/evidence/sdk-rca-all-channels-2026-10-28/plan.json': (
            1146,
            '7bcde0897670e3aa8ace2dcce0b540fcfcf98b9055b134ec600e6504ff026928',
            57, 'crlf', False, 'dict'),
        'docs/evidence/sdk-rca-all-channels-2026-10-28/provenance.json': (
            1012,
            'b859b0da9933596f7eab8597fa45183cf97829b3bcf70850c54e974e1711551d',
            17, 'crlf', True, 'dict'),
        'docs/evidence/sdk-rca-all-channels-2026-10-28/summary.json': (
            222639,
            '786a4d468f23754c2fc68d9002742f072fa3c6c547598e24835311052f84adbc',
            8873, 'crlf', False, 'list'),
        'docs/evidence/sdk-rca-all-channels-2026-10-28/verification.json': (
            164,
            'f68e73fcca8cb02adc00a05d8e94db364fcd29bd725b7ee9ba6cd700f778b843',
            6, 'crlf', True, 'dict'),
    }
    MANIFEST = (
        'docs/evidence/rca160-public-manifest.json',
        1491,
        '811368524537a29e37388080df30cfe59951573607ae6946eccf42eb8bc4399b',
        18,
    )
    TOTAL_BYTES = 800847
    TOTAL_LINES = 29575
    TOTAL_NEWLINES = 29572
    TOTAL_CRLF = 28935
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'

    @staticmethod
    def docs_attribute_parts(relative):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or '\\' in relative
                or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError('Docs evidence path is unsafe: ' + label)
        return parts

    @classmethod
    def normalize_docs_file_bytes(cls, relative, raw):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(raw, bytes):
            raise ValueError(
                'Docs evidence file content is not bytes: ' + label)
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError('Docs evidence file is a Git LFS pointer: ' + label)
        if raw.count(b'\r') != raw.count(b'\r\n'):
            raise ValueError(
                'Docs evidence file has a lone carriage return: ' + label)
        data = raw.replace(b'\r\n', b'\n')
        if raw not in (data, data.replace(b'\n', b'\r\n')):
            raise ValueError('Docs evidence file line ending drift: ' + label)
        return data

    @classmethod
    def parse_docs_attribute_lines(cls, relative, data, header_comments):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(data, bytes):
            raise ValueError(
                'Docs evidence attribute file is not bytes: ' + label)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Docs evidence attribute file is not UTF-8: ' + label) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Docs evidence attribute file has no final newline: ' + label)
        lines = text[:-1].split('\n')
        if header_comments < 1 or len(lines) <= header_comments:
            raise ValueError('Docs evidence attribute header drift: ' + label)
        if any(not line.startswith('#') for line in lines[:header_comments]):
            raise ValueError('Docs evidence attribute header drift: ' + label)
        if any(line.startswith('#') for line in lines[header_comments:]):
            raise ValueError('Docs evidence attribute header drift: ' + label)
        rules = []
        seen = set()
        for line in lines[header_comments:]:
            if not line:
                raise ValueError(
                    'Docs evidence attribute file has a blank line: ' + label)
            tokens = line.split()
            if len(tokens) != 3:
                raise ValueError(
                    'Docs evidence attribute line drift: ' + label)
            pattern, text_attr, whitespace_attr = tokens
            if (any(character.isspace() for character in pattern)
                    or '\\' in pattern or '..' in pattern.split('/')
                    or '//' in pattern or pattern.endswith('/')):
                raise ValueError(
                    'Docs evidence attribute pattern drift: ' + label)
            if text_attr != '-text':
                raise ValueError(
                    'Docs evidence attribute directive drift: ' + label)
            if whitespace_attr != cls.WHITESPACE:
                raise ValueError(
                    'Docs evidence attribute whitespace drift: ' + label)
            if pattern in seen:
                raise ValueError(
                    'Docs evidence attribute duplicate pattern: ' + label)
            seen.add(pattern)
            rules.append((pattern, text_attr, whitespace_attr))
        return tuple(rules)

    @classmethod
    def check_docs_attribute_file(cls, root, relative, byte_length, digest,
                                  line_count, comment_count, rule_count,
                                  token_count, expected_rules):
        parts = cls.docs_attribute_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(
                'Docs evidence attribute file is missing: ' + relative)
        data = cls.normalize_docs_file_bytes(relative, target.read_bytes())
        if not data:
            raise ValueError('Docs evidence attribute file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError(
                'Docs evidence attribute file size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(
                'Docs evidence attribute file digest mismatch: ' + relative)
        rules = cls.parse_docs_attribute_lines(relative, data, comment_count)
        lines = data.decode('utf-8')[:-1].split('\n')
        if len(lines) != line_count:
            raise ValueError(
                'Docs evidence attribute file line count mismatch: ' + relative)
        if len(rules) != rule_count:
            raise ValueError(
                'Docs evidence attribute rule count mismatch: ' + relative)
        if sum(len(rule) for rule in rules) != token_count:
            raise ValueError(
                'Docs evidence attribute token count mismatch: ' + relative)
        if rules != expected_rules:
            raise ValueError(
                'Docs evidence attribute rules differ: ' + relative)
        return rules

    @staticmethod
    def docs_rule_match(parts, pattern):
        wanted = pattern.split('/')
        if len(wanted) != len(parts):
            return False
        return all(fnmatch.fnmatchcase(part, item)
                   for part, item in zip(parts, wanted))

    @staticmethod
    def docs_attribute_state(relative, docs_rules, evidence_rules):
        parts = RequiredCommandDocsAttributeBindingTests.docs_attribute_parts(
            relative)
        if len(parts) == 2 and parts[0] == 'docs':
            for pattern, _text_attr, _whitespace in docs_rules:
                if pattern == '/' + parts[1]:
                    return 'unset'
        if len(parts) >= 3 and parts[0] == 'docs' and parts[1] == 'evidence':
            inside = parts[2:]
            for pattern, _text_attr, _whitespace in evidence_rules:
                if RequiredCommandDocsAttributeBindingTests.docs_rule_match(
                        inside, pattern):
                    return 'unset'
        return 'unspecified'

    @classmethod
    def check_docs_attribute_scope(cls, relative, docs_rules, evidence_rules):
        if (not isinstance(docs_rules, (tuple, list))
                or tuple(tuple(rule) for rule in docs_rules) != cls.DOCS_RULES):
            raise ValueError('Docs evidence attribute docs rule set drift')
        if (not isinstance(evidence_rules, (tuple, list))
                or tuple(tuple(rule) for rule in evidence_rules)
                != cls.EVIDENCE_RULES):
            raise ValueError('Docs evidence attribute evidence rule set drift')
        state = cls.docs_attribute_state(relative, docs_rules, evidence_rules)
        if relative in cls.FILES:
            if state != 'unset':
                raise ValueError(
                    'Docs evidence attribute pin drift: ' + relative)
        elif state != 'unspecified':
            raise ValueError(
                'Docs evidence attribute scope drift: ' + relative)
        return state

    @staticmethod
    def load_docs_json(relative, text):
        label = relative if isinstance(relative, str) else repr(relative)

        def reject_duplicates(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        'Docs evidence file JSON duplicate key: ' + label)
                result[key] = value
            return result

        try:
            return json.loads(text, object_pairs_hook=reject_duplicates)
        except ValueError as caught:
            if str(caught).startswith('Docs evidence file'):
                raise
            raise ValueError(
                'Docs evidence file is not valid JSON: ' + label) from None

    @classmethod
    def check_docs_evidence_file(cls, root, relative, byte_length, digest,
                                 line_count, ending, final_newline,
                                 json_kind):
        parts = cls.docs_attribute_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError('Docs evidence file is missing: ' + relative)
        raw = target.read_bytes()
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError('Docs evidence file is a Git LFS pointer: ' + relative)
        if not raw:
            raise ValueError('Docs evidence file is empty: ' + relative)
        if len(raw) != byte_length:
            raise ValueError('Docs evidence file size mismatch: ' + relative)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('Docs evidence file digest mismatch: ' + relative)
        data = cls.normalize_docs_file_bytes(relative, raw)
        if data != raw and ending != 'crlf':
            raise ValueError('Docs evidence file line ending drift: ' + relative)
        newlines = raw.count(b'\n')
        crlf = raw.count(b'\r\n')
        if ending == 'lf' and crlf != 0:
            raise ValueError('Docs evidence file line ending drift: ' + relative)
        if ending == 'crlf' and crlf != newlines:
            raise ValueError('Docs evidence file line ending drift: ' + relative)
        if raw.endswith(b'\n') != final_newline:
            raise ValueError(
                'Docs evidence file final newline drift: ' + relative)
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Docs evidence file is not UTF-8: ' + relative) from None
        lines = text.splitlines()
        if len(lines) != line_count:
            raise ValueError('Docs evidence file line count mismatch: ' + relative)
        document = cls.load_docs_json(relative, text)
        kinds = {'dict': dict, 'list': list}
        if json_kind not in kinds or not isinstance(document, kinds[json_kind]):
            raise ValueError('Docs evidence file JSON type drift: ' + relative)
        if not document:
            raise ValueError('Docs evidence file JSON is empty: ' + relative)
        return {
            'bytes': len(raw), 'lines': len(lines), 'newlines': newlines,
            'crlf': crlf,
        }

    def test_two_docs_attribute_files_pin_thirteen_held_evidence_files(self):
        (docs_relative, docs_length, docs_digest, docs_lines,
         docs_comments, docs_rule_count, docs_token_count) = (
             self.DOCS_ATTRIBUTE_FILE)
        (evidence_relative, evidence_length, evidence_digest,
         evidence_lines, evidence_comments, evidence_rule_count,
         evidence_token_count) = self.EVIDENCE_ATTRIBUTE_FILE
        docs_rules = self.check_docs_attribute_file(
            self.root, *self.DOCS_ATTRIBUTE_FILE, self.DOCS_RULES)
        evidence_rules = self.check_docs_attribute_file(
            self.root, *self.EVIDENCE_ATTRIBUTE_FILE, self.EVIDENCE_RULES)
        self.assertEqual((docs_length, evidence_length), (770, 337))
        self.assertEqual(docs_length + evidence_length, 1107)
        self.assertEqual((docs_lines, evidence_lines), (12, 4))
        self.assertEqual(docs_lines + evidence_lines, 16)
        self.assertEqual((docs_comments, evidence_comments), (10, 2))
        self.assertEqual(docs_comments + evidence_comments, 12)
        self.assertEqual((docs_rule_count, evidence_rule_count), (2, 2))
        self.assertEqual(docs_rule_count + evidence_rule_count, 4)
        self.assertEqual((docs_token_count, evidence_token_count), (6, 6))
        self.assertEqual(docs_token_count + evidence_token_count, 12)
        rules = docs_rules + evidence_rules
        self.assertEqual(docs_rules, self.DOCS_RULES)
        self.assertEqual(evidence_rules, self.EVIDENCE_RULES)
        self.assertEqual(len(rules), 4)
        self.assertEqual(len(set(pattern for pattern, _text, _ws in rules)), 4)
        self.assertEqual(
            sum(1 for _p, text_attr, _ws in rules if text_attr == '-text'), 4)
        self.assertEqual(
            sum(1 for _p, text_attr, _ws in rules
                if text_attr in ('text', 'binary')), 0)
        self.assertEqual(
            sum(1 for _p, _t, whitespace in rules
                if whitespace == self.WHITESPACE), 4)
        self.assertIn('blank-at-eol', self.WHITESPACE)
        self.assertIn('blank-at-eof', self.WHITESPACE)
        self.assertIn('space-before-tab', self.WHITESPACE)
        self.assertIn('cr-at-eol', self.WHITESPACE)
        self.assertEqual(
            sum(1 for pattern, _t, _w in docs_rules
                if pattern.startswith('/')
                and not any(character in pattern for character in '*?[]')), 2)
        self.assertEqual(
            sum(1 for pattern, _t, _w in evidence_rules
                if pattern.endswith('/*.json') and pattern.count('/') == 1), 2)

        self.assertEqual(len(self.FILES), 13)
        total_bytes = 0
        total_lines = 0
        total_newlines = 0
        total_crlf = 0
        endings = {}
        kinds = {}
        digests = {}
        for relative in sorted(self.FILES):
            byte_length, digest, line_count, ending, final_newline, kind = (
                self.FILES[relative])
            with self.subTest(file=relative):
                checked = self.check_docs_evidence_file(
                    self.root, relative, byte_length, digest, line_count,
                    ending, final_newline, kind)
                self.assertEqual(checked['bytes'], byte_length)
                self.assertEqual(
                    hashlib.sha256(self.root.joinpath(
                        *relative.split('/')).read_bytes()).hexdigest(),
                    digest)
                endings[relative] = ending
                kinds[relative] = kind
                digests[relative] = digest
                total_bytes += checked['bytes']
                total_lines += checked['lines']
                total_newlines += checked['newlines']
                total_crlf += checked['crlf']
        self.assertEqual(total_bytes, self.TOTAL_BYTES)
        self.assertEqual(total_lines, self.TOTAL_LINES)
        self.assertEqual(total_newlines, self.TOTAL_NEWLINES)
        self.assertEqual(total_crlf, self.TOTAL_CRLF)
        self.assertEqual(total_newlines - total_crlf, 637)
        self.assertEqual(
            sum(1 for ending in endings.values() if ending == 'lf'), 2)
        self.assertEqual(
            sum(1 for ending in endings.values() if ending == 'crlf'), 11)
        self.assertEqual(sum(1 for kind in kinds.values() if kind == 'dict'), 9)
        self.assertEqual(sum(1 for kind in kinds.values() if kind == 'list'), 4)
        self.assertEqual(
            sum(1 for value in self.FILES.values() if not value[4]), 3)
        self.assertEqual(len(set(digests.values())), 13)

        (manifest_relative, manifest_length, manifest_digest,
         manifest_lines) = self.MANIFEST
        manifest_raw = self.root.joinpath(
            *manifest_relative.split('/')).read_bytes()
        manifest_data = self.normalize_docs_file_bytes(
            manifest_relative, manifest_raw)
        self.assertEqual(len(manifest_data), manifest_length)
        self.assertEqual(
            hashlib.sha256(manifest_data).hexdigest(), manifest_digest)
        self.assertNotIn(b'\r', manifest_data)
        self.assertEqual(manifest_data.count(b'\n'), manifest_lines)
        manifest = self.load_docs_json(
            manifest_relative, manifest_data.decode('utf-8'))
        self.assertEqual(set(manifest),
                         {'copyright', 'license', 'scope', 'files'})
        self.assertEqual(len(manifest['files']), 11)
        self.assertEqual(sum(
            1 for name, digest in manifest['files'].items()
            if self.FILES['docs/evidence/' + name][1] == digest), 11)

    def test_thirteen_held_files_stay_outside_other_docs_attributes(self):
        docs_rules = self.check_docs_attribute_file(
            self.root, *self.DOCS_ATTRIBUTE_FILE, self.DOCS_RULES)
        evidence_rules = self.check_docs_attribute_file(
            self.root, *self.EVIDENCE_ATTRIBUTE_FILE, self.EVIDENCE_RULES)
        states = {}
        hits = {}
        for relative in sorted(self.FILES):
            states[relative] = self.check_docs_attribute_scope(
                relative, docs_rules, evidence_rules)
            parts = relative.split('/')
            docs_hits = 0
            for pattern, _text_attr, _whitespace in docs_rules:
                if (len(parts) == 2 and parts[0] == 'docs'
                        and pattern == '/' + parts[1]):
                    docs_hits += 1
            evidence_hits = 0
            if len(parts) >= 3 and parts[0] == 'docs' and parts[1] == 'evidence':
                inside = parts[2:]
                for pattern, _text_attr, _whitespace in evidence_rules:
                    if self.docs_rule_match(inside, pattern):
                        evidence_hits += 1
            hits[relative] = (docs_hits, evidence_hits)
        self.assertEqual(
            states, {relative: 'unset' for relative in sorted(self.FILES)})
        self.assertEqual(sum(d + e for d, e in hits.values()), 13)
        self.assertEqual(sum(d for d, _e in hits.values()), 2)
        self.assertEqual(sum(e for _d, e in hits.values()), 11)
        self.assertTrue(all(d + e == 1 for d, e in hits.values()))

        controls = (
            'docs/PROFILE_BACKEND_INTEGRATION_259.json',
            'docs/PROFILE_INTEGRATION_320_322_331.json',
            'docs/SDK_GOLDENS_CURRENT_46.json',
            'docs/SDK_GOLDENS_REFRESH_46.json',
            'docs/SDK_GAP_ORACLES_46.md',
            'docs/evidence/rca160-public-manifest.json',
            'docs/evidence/publication-validation.json',
            'docs/evidence/README_RCA160.md',
            'docs/evidence/golden_rca160_preservation_receipt.json',
            'docs/evidence/issue120-native-validation-20261030.json',
            'docs/evidence/issue321-native-validation-20261030.json',
            'tests/.gitattributes',
            'tests/fixtures/standalone/canonical.cfhd',
            'tests/fixtures/standalone/.gitattributes',
            'tests/verify_filmscan3_fixtures.cmake',
        )
        self.assertEqual(len(controls), 15)
        for relative in controls:
            with self.subTest(control=relative):
                self.assertEqual(
                    self.docs_attribute_state(
                        relative, docs_rules, evidence_rules),
                    'unspecified')
                self.assertEqual(
                    self.check_docs_attribute_scope(
                        relative, docs_rules, evidence_rules),
                    'unspecified')

        expected_directories = {
            'docs/evidence/sdk-rca-2026-10-28': 6,
            'docs/evidence/sdk-rca-all-channels-2026-10-28': 5,
        }
        self.assertEqual(
            [pattern for pattern, _t, _w in evidence_rules],
            [directory.rsplit('/', 1)[-1] + '/*.json'
             for directory in expected_directories])
        for directory, count in expected_directories.items():
            entries = sorted(
                entry.name for entry in self.root.joinpath(
                    *directory.split('/')).iterdir())
            self.assertEqual(len(entries), count)
            for name in entries:
                self.assertIn(directory + '/' + name, self.FILES)
                self.assertEqual(
                    self.docs_attribute_state(
                        directory + '/' + name, docs_rules, evidence_rules),
                    'unset')

        top_json = sorted(
            entry.name for entry in self.root.joinpath('docs').iterdir()
            if entry.is_file() and entry.name.endswith('.json'))
        self.assertEqual(top_json, [
            'PROFILE_BACKEND_INTEGRATION_259.json',
            'PROFILE_INTEGRATION_320_322_331.json',
            'SDK_GAP_PARITY_46.json',
            'SDK_GAP_TRAJECTORY_46.json',
            'SDK_GOLDENS_CURRENT_46.json',
            'SDK_GOLDENS_REFRESH_46.json',
        ])
        matched = [
            name for name in top_json
            if self.docs_attribute_state(
                'docs/' + name, docs_rules, evidence_rules) == 'unset']
        self.assertEqual(matched, [
            'SDK_GAP_PARITY_46.json', 'SDK_GAP_TRAJECTORY_46.json'])
        self.assertEqual(len(top_json) - len(matched), 4)
        self.assertEqual(
            sum(1 for relative in states
                if not relative.startswith('docs/')), 0)

    def test_docs_attribute_and_evidence_drift_is_refused(self):
        refused = 0

        def refuse(check, forbidden=None):
            nonlocal refused
            with self.subTest(case=refused), self.assertRaises(ValueError) as caught:
                check()
            message = str(caught.exception)
            self.assertTrue(message.startswith('Docs evidence'), message)
            self.assertNotIn(str(self.root), message)
            if forbidden is not None:
                self.assertNotIn(forbidden, message)
            self.assertNotRegex(message, r'[A-Za-z]:[\\/]')
            refused += 1

        (docs_relative, docs_length, docs_digest, docs_lines,
         docs_comments, docs_rule_count, docs_token_count) = (
             self.DOCS_ATTRIBUTE_FILE)
        docs_raw = self.root.joinpath(*docs_relative.split('/')).read_bytes()
        docs_data = self.normalize_docs_file_bytes(docs_relative, docs_raw)
        self.assertEqual(len(docs_data), docs_length)
        self.assertEqual(
            hashlib.sha256(docs_data).hexdigest(), docs_digest)
        self.assertEqual(
            self.normalize_docs_file_bytes(
                docs_relative, docs_data.replace(b'\n', b'\r\n')), docs_data)
        self.assertEqual(
            self.normalize_docs_file_bytes(docs_relative, docs_data), docs_data)

        before = refused
        for unsafe in (
                '/etc/passwd',
                'docs\\SDK_GAP_PARITY_46.json',
                'docs/../docs/SDK_GAP_PARITY_46.json',
                'docs//SDK_GAP_PARITY_46.json',
        ):
            refuse(lambda unsafe=unsafe: self.docs_attribute_parts(unsafe))
        self.assertEqual(refused - before, 4)

        base_docs = self.DOCS_RULES
        base_evidence = self.EVIDENCE_RULES
        before = refused
        scope_cases = (
            (base_docs[1:], base_evidence, 'docs/SDK_GAP_PARITY_46.json'),
            (base_docs + (('/SDK_GAP_ORACLES_46.md', '-text',
                           self.WHITESPACE),), base_evidence,
             'docs/SDK_GAP_ORACLES_46.md'),
            (base_docs, (base_evidence[0], (base_evidence[1][0].replace(
                '*.json', '*.JSON'), base_evidence[1][1],
                base_evidence[1][2])),
             'docs/evidence/sdk-rca-all-channels-2026-10-28/'
             'verification.json'),
            (base_docs, base_evidence[:1],
             'docs/evidence/sdk-rca-all-channels-2026-10-28/calls.json'),
            (base_docs, (base_evidence[0], (
                'sdk-rca-all-channels-2026-10-28/calls.json',
                base_evidence[1][1], base_evidence[1][2])),
             'docs/evidence/sdk-rca-all-channels-2026-10-28/plan.json'),
        )
        for docs_rules, evidence_rules, relative in scope_cases:
            refuse(lambda docs_rules=docs_rules,
                   evidence_rules=evidence_rules, relative=relative:
                   self.check_docs_attribute_scope(
                       relative, docs_rules, evidence_rules))
        self.assertEqual(refused - before, 5)

        before = refused
        syntax = (
            docs_data.replace(b'/SDK_GAP_PARITY_46.json -text ',
                              b'/SDK_GAP_PARITY_46.json text ', 1),
            docs_data.replace(
                b'whitespace=blank-at-eol,blank-at-eof,'
                b'space-before-tab,cr-at-eol',
                b'whitespace=blank-at-eol', 1),
            docs_data.replace(
                b'/SDK_GAP_PARITY_46.json -text whitespace=blank-at-eol,'
                b'blank-at-eof,space-before-tab,cr-at-eol\n',
                b'/SDK_GAP_PARITY_46.json -text\n', 1),
            docs_data.replace(b'/SDK_GAP_PARITY_46.json',
                              b'# extra comment\n/SDK_GAP_PARITY_46.json', 1),
            docs_data + (
                b'/SDK_GAP_PARITY_46.json -text whitespace=blank-at-eol,'
                b'blank-at-eof,space-before-tab,cr-at-eol\n'),
            docs_data[:-1],
            docs_data.replace(b'# Copyright', b'# Copyr\xffght', 1),
            docs_data.replace(b'/SDK_GAP_PARITY_46.json',
                              b'\n/SDK_GAP_PARITY_46.json', 1),
        )
        self.assertEqual(len(syntax), 8)
        for data in syntax:
            self.assertNotEqual(data, docs_data)
            refuse(lambda data=data: self.parse_docs_attribute_lines(
                docs_relative, data, docs_comments))
        self.assertEqual(refused - before, 8)

        swapped = docs_data.replace(b'# Copyright', b'# copyright', 1)
        self.assertEqual(len(swapped), len(docs_data))
        self.assertNotEqual(swapped, docs_data)
        before = refused
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            target = temporary_root.joinpath(*docs_relative.split('/'))
            target.parent.mkdir(parents=True)

            def check_candidate(raw=None):
                if raw is not None:
                    target.write_bytes(raw)
                return self.check_docs_attribute_file(
                    temporary_root, docs_relative, docs_length, docs_digest,
                    docs_lines, docs_comments, docs_rule_count,
                    docs_token_count, self.DOCS_RULES)

            refuse(lambda: check_candidate(), forbidden=str(temporary_root))
            self.assertFalse(target.exists())
            for raw in (
                    b'',
                    b'version https://git-lfs.github.com/spec/v1\n',
                    swapped,
                    docs_data[:-1],
            ):
                refuse(lambda raw=raw: check_candidate(raw),
                       forbidden=str(temporary_root))
            restored = check_candidate(docs_data)
            self.assertEqual(restored, self.DOCS_RULES)
        self.assertEqual(refused - before, 5)

        (evidence_relative, evidence_length, evidence_digest,
         evidence_lines, evidence_comments, evidence_rule_count,
         evidence_token_count) = self.EVIDENCE_ATTRIBUTE_FILE
        evidence_raw = self.root.joinpath(
            *evidence_relative.split('/')).read_bytes()
        evidence_data = self.normalize_docs_file_bytes(
            evidence_relative, evidence_raw)
        self.assertEqual(len(evidence_data), evidence_length)
        self.assertEqual(
            hashlib.sha256(evidence_data).hexdigest(), evidence_digest)
        self.assertEqual(
            self.normalize_docs_file_bytes(
                evidence_relative,
                evidence_data.replace(b'\n', b'\r\n')), evidence_data)

        held_relative = (
            'docs/evidence/sdk-rca-all-channels-2026-10-28/plan.json')
        (held_length, held_digest, held_lines, held_ending, held_final,
         held_kind) = self.FILES[held_relative]
        held_original = self.root.joinpath(
            *held_relative.split('/')).read_bytes()
        self.assertEqual(len(held_original), held_length)
        self.assertEqual(
            hashlib.sha256(held_original).hexdigest(), held_digest)
        held_lf = self.normalize_docs_file_bytes(
            held_relative, held_original)
        self.assertEqual(held_lf, held_original.replace(b'\r\n', b'\n'))
        self.assertEqual(
            self.normalize_docs_file_bytes(held_relative, held_lf),
            held_lf)
        changed = bytearray(held_original)
        position = held_original.index(b'p')
        changed[position] = ord('P')
        mutated = bytes(changed)
        self.assertEqual(len(mutated), len(held_original))
        self.assertNotEqual(mutated, held_original)
        lf_form = held_original.replace(b'\r\n', b'\n')
        self.assertLess(len(lf_form), len(held_original))
        before = refused
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            target = temporary_root.joinpath(*held_relative.split('/'))
            target.parent.mkdir(parents=True)

            def check_held(raw=None):
                if raw is not None:
                    target.write_bytes(raw)
                return self.check_docs_evidence_file(
                    temporary_root, held_relative, held_length, held_digest,
                    held_lines, held_ending, held_final, held_kind)

            refuse(lambda: check_held(), forbidden=str(temporary_root))
            self.assertFalse(target.exists())
            for raw in (
                    b'',
                    b'version https://git-lfs.github.com/spec/v1\n',
                    mutated,
                    lf_form,
                    held_original + b'\n',
            ):
                refuse(lambda raw=raw: check_held(raw),
                       forbidden=str(temporary_root))
            restored = check_held(held_original)
            self.assertEqual(restored['bytes'], held_length)
            self.assertEqual(restored['lines'], held_lines)
        self.assertEqual(refused - before, 6)
        self.assertEqual(refused, 28)


class _Vc5ContentBase:
    """Shared helpers for the #303 S25-S32 receipt-content gate classes."""
    root = Path(__file__).resolve().parents[1]
    PREFIX = 'VC5 receipt content'
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'
    _frozen_source = Path(__file__).resolve().parents[1].joinpath(
        'ci', 'check_upstream_immutable.py').read_text(encoding='utf-8')
    _frozen_match = re.search(
        r"FROZEN_UPSTREAM_TREE = '([0-9a-f]{40})'", _frozen_source)
    FROZEN_UPSTREAM_TREE = (
        _frozen_match.group(1) if _frozen_match is not None else '')
    del _frozen_source, _frozen_match
    _baseline_source = Path(__file__).resolve().parents[1].joinpath(
        'ci', 'test_upstream_immutable.py').read_text(encoding='utf-8')
    _baseline_match = re.search(
        r"FROZEN_UPSTREAM_BASELINE = '([0-9a-f]{40})'", _baseline_source)
    FROZEN_UPSTREAM_BASELINE = (
        _baseline_match.group(1) if _baseline_match is not None else '')
    del _baseline_source, _baseline_match

    @classmethod
    def require(cls, condition, message):
        if not condition:
            raise ValueError(cls.PREFIX + ' ' + message)

    @classmethod
    def require_int(cls, value, expected, message):
        if type(value) is not int or value != expected:
            raise ValueError(cls.PREFIX + ' ' + message)

    @classmethod
    def require_hex(cls, value, length, message):
        cls.require(
            isinstance(value, str) and len(value) == length
            and all(character in '0123456789abcdef' for character in value),
            message)

    @classmethod
    def require_hashes(cls, mapping, label):
        cls.require(isinstance(mapping, dict) and mapping,
                    label + ' hash table type drift')
        for key, value in mapping.items():
            cls.require(isinstance(key, str) and key
                        and chr(92) not in key and not key.startswith('/')
                        and '..' not in key,
                        label + ' hash key drift')
            cls.require_hex(value, 64, label + ' hash format drift: ' + key)

    @staticmethod
    def canonical_digest(value):
        return hashlib.sha256(json.dumps(
            value, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False).encode('utf-8')).hexdigest()

    @classmethod
    def require_digest(cls, value, expected, message):
        if cls.canonical_digest(value) != expected:
            raise ValueError(cls.PREFIX + ' ' + message)

    @classmethod
    def path_parts(cls, relative):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or chr(92) in relative
                or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError(cls.PREFIX + ' file path is unsafe: ' + label)
        return parts

    @classmethod
    def normalize_file_bytes(cls, relative, raw):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(relative, str) or not relative:
            raise ValueError(
                cls.PREFIX + ' file path is unsafe: ' + label)
        if not isinstance(raw, bytes):
            raise ValueError(
                cls.PREFIX + ' file content is not bytes: ' + label)
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError(
                cls.PREFIX + ' file is a Git LFS pointer: ' + label)
        if raw.count(b'\r') != raw.count(b'\r\n'):
            raise ValueError(
                cls.PREFIX + ' file has a lone carriage return: ' + label)
        data = raw.replace(b'\r\n', b'\n')
        if raw not in (data, data.replace(b'\n', b'\r\n')):
            raise ValueError(
                cls.PREFIX + ' file line ending drift: ' + label)
        return data

    @classmethod
    def check_file_bytes(cls, relative, raw, byte_length, digest, line_count):
        data = cls.normalize_file_bytes(relative, raw)
        if not data:
            raise ValueError(cls.PREFIX + ' file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError(cls.PREFIX + ' file size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(cls.PREFIX + ' file digest mismatch: ' + relative)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                cls.PREFIX + ' file is not UTF-8: ' + relative) from None
        if not text.endswith('\n'):
            raise ValueError(
                cls.PREFIX + ' file has no final newline: ' + relative)
        lines = text[:-1].split('\n')
        if len(lines) != line_count:
            raise ValueError(
                cls.PREFIX + ' file line count mismatch: ' + relative)
        return data

    @classmethod
    def check_content_file_bytes(cls, root, relative):
        parts = cls.path_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(cls.PREFIX + ' file is missing: ' + relative)
        return target.read_bytes()

    @classmethod
    def check_content_file(cls, root, relative):
        parts = cls.path_parts(relative)
        meta = cls.FILES[relative]
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(cls.PREFIX + ' file is missing: ' + relative)
        return cls.check_file_bytes(
            relative, target.read_bytes(), meta[0], meta[1], meta[2])

    @classmethod
    def load_json(cls, relative, text):
        label = relative if isinstance(relative, str) else repr(relative)
        prefix = cls.PREFIX

        def reject_duplicates(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        prefix + ' JSON duplicate key: ' + label)
                result[key] = value
            return result

        try:
            return json.loads(text, object_pairs_hook=reject_duplicates)
        except ValueError as caught:
            if str(caught).startswith(prefix):
                raise
            raise ValueError(prefix + ' is not valid JSON: ' + label) from None

    @classmethod
    def load_documents(cls, root):
        documents = {}
        total_bytes = 0
        total_lines = 0
        for relative in sorted(cls.FILES):
            data = cls.check_content_file(root, relative)
            total_bytes += len(data)
            total_lines += cls.FILES[relative][2]
            documents[relative] = cls.load_json(
                relative, data.decode('utf-8'))
        if total_bytes != cls.TOTAL_BYTES or total_lines != cls.TOTAL_LINES:
            raise ValueError(cls.PREFIX + ' total size or line drift')
        return documents

    @classmethod
    def load_text_documents(cls, root):
        texts = {}
        documents = {}
        total_bytes = 0
        total_lines = 0
        for relative in sorted(cls.FILES):
            data = cls.check_content_file(root, relative)
            meta = cls.FILES[relative]
            total_bytes += len(data)
            total_lines += meta[2]
            text = data.decode('utf-8')
            if meta[3] == 'markdown':
                texts[relative] = text
            else:
                documents[relative] = cls.load_json(relative, text)
        if getattr(cls, 'TOTAL_BYTES', None) is not None and (
                total_bytes != cls.TOTAL_BYTES
                or total_lines != cls.TOTAL_LINES):
            raise ValueError(cls.PREFIX + ' total size or line drift')
        return documents, texts

    @classmethod
    def apply_doc_mutation(cls, documents, alias, path, value):
        target = documents[cls.DOC_ALIASES[alias]]
        for key in path[:-1]:
            target = target[key]
        last = path[-1]
        if value == 'POP':
            del target[last]
        elif value == 'DUP':
            target[last] = target[last] + [target[last][0]]
        elif value == 'FLIP':
            items = list(target[last])
            items[0], items[1] = items[1], items[0]
            target[last] = items
        else:
            target[last] = value

    @classmethod
    def require_needles(cls, relative, text, needles):
        for needle in needles:
            if needle not in text:
                raise ValueError(
                    cls.PREFIX + ' content pin drift: ' + relative + ': '
                    + needle[:48])

    @classmethod
    def check_links(cls, root, relative, text):
        links = tuple(re.findall(r'\[[^\]]*\]\(([^)]+)\)', text))
        if links != cls.LINKS[relative]:
            raise ValueError(cls.PREFIX + ' markdown link drift: ' + relative)
        base = root.joinpath(*relative.split('/')[:-1])
        root_resolved = root.resolve()
        for link in links:
            if link.startswith('https://') or link.startswith('http://'):
                continue
            parts = link.split('/')
            if (not link or link.startswith('/') or chr(92) in link
                    or any(part in ('', '.', '..') for part in parts)):
                raise ValueError(
                    cls.PREFIX + ' markdown link path drift: ' + relative)
            target = base.joinpath(*parts)
            if target.is_symlink() or not target.is_file():
                raise ValueError(
                    cls.PREFIX + ' markdown link target missing: '
                    + relative + ' -> ' + link)
            resolved = target.resolve()
            if (resolved != root_resolved
                    and root_resolved not in resolved.parents):
                raise ValueError(
                    cls.PREFIX + ' markdown link escapes root: ' + relative)
        return links

class _DocsContentBase(_Vc5ContentBase):
    """Shared helpers for the #303 S25/S26 docs-content gate classes."""
    _LABEL = ''

    @classmethod
    def content_file_parts(cls, relative):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or '\\' in relative
                or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError(cls._LABEL + ' path is unsafe: ' + label)
        return parts

    @classmethod
    def normalize_content_file_bytes(cls, relative, raw):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(raw, bytes):
            raise ValueError(cls._LABEL + ' content is not bytes: ' + label)
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError(cls._LABEL + ' is a Git LFS pointer: ' + label)
        if raw.count(b'\r') != raw.count(b'\r\n'):
            raise ValueError(
                cls._LABEL + ' has a lone carriage return: ' + label)
        data = raw.replace(b'\r\n', b'\n')
        if raw not in (data, data.replace(b'\n', b'\r\n')):
            raise ValueError(cls._LABEL + ' line ending drift: ' + label)
        return data

    @classmethod
    def load_content_json(cls, relative, text):
        label = relative if isinstance(relative, str) else repr(relative)

        def reject_duplicates(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        cls._LABEL + ' JSON duplicate key: ' + label)
                result[key] = value
            return result

        try:
            return json.loads(text, object_pairs_hook=reject_duplicates)
        except ValueError as caught:
            if str(caught).startswith(cls._LABEL):
                raise
            raise ValueError(
                cls._LABEL + ' is not valid JSON: ' + label) from None

    @classmethod
    def check_content_file(cls, root, relative, byte_length, digest,
                           line_count):
        parts = cls.content_file_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(cls._LABEL + ' is missing: ' + relative)
        data = cls.normalize_content_file_bytes(relative, target.read_bytes())
        if not data:
            raise ValueError(cls._LABEL + ' is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError(cls._LABEL + ' size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(cls._LABEL + ' digest mismatch: ' + relative)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                cls._LABEL + ' is not UTF-8: ' + relative
            ) from None
        if not text.endswith('\n'):
            raise ValueError(cls._LABEL + ' has no final newline: ' + relative)
        lines = text[:-1].split('\n')
        if len(lines) != line_count:
            raise ValueError(
                cls._LABEL + ' line count mismatch: ' + relative)
        return data


class SharedReceiptHelperControlTests(_Vc5ContentBase, unittest.TestCase):
    def test_shared_receipt_helper_controls_are_refused(self):
        cases = []

        def expect_value_error(description, callback):
            def run():
                with self.assertRaises(ValueError) as caught:
                    callback()
                message = str(caught.exception)
                self.assertTrue(message.startswith(self.PREFIX + ' '))
                self.assertNotIn(str(self.root), message)
                self.assertNotIn('C:' + chr(92), message)
            cases.append((description, run))

        for bad in ('', '/docs/x', 'docs' + chr(92) + 'x', 'C:/docs/x',
                    'docs//x', 'docs/../x'):
            expect_value_error(
                'path safety ' + repr(bad),
                lambda bad=bad: self.path_parts(bad))

        for description, callback in (
                ('non-bytes content',
                 lambda: self.normalize_file_bytes('docs/x', 'text')),
                ('non-string path',
                 lambda: self.normalize_file_bytes(123, b'x')),
                ('lfs pointer',
                 lambda: self.normalize_file_bytes(
                     'docs/x', self.LFS_PREFIX + b'x\n')),
                ('lone carriage return',
                 lambda: self.normalize_file_bytes('docs/x', b'a\rb')),
                ('mixed line endings',
                 lambda: self.normalize_file_bytes(
                     'docs/x', b'a\r\nb\n'))):
            expect_value_error(description, callback)

        self.assertEqual(len(cases), 11)
        for description, run in cases:
            with self.subTest(description=description):
                run()


class RequiredCommandDocsEvidenceContentTests(_DocsContentBase, unittest.TestCase):
    _LABEL = 'Docs evidence content file'
    BASE = '04c348f848de1eb3a47d3b90fe191722c1ab559e'
    FILES = {
        'docs/PROFILE_BACKEND_INTEGRATION_259.json': (
            6184,
            '42d46c03bfbedcec6d7ce96162a94892d32b5c47848b71389ca7d29b7e52fbf8',
            127,
        ),
        'docs/PROFILE_INTEGRATION_320_322_331.json': (
            11920,
            'a46eb0779fb80ef10669eae099ba04cfb319418d275d79781ff29df74d154bad',
            310,
        ),
        'docs/SDK_GOLDENS_CURRENT_46.json': (
            6582,
            '352bc1231fc404adc20a51e0765825834330851f0023a6918495817bb21dda88',
            184,
        ),
        'docs/SDK_GOLDENS_REFRESH_46.json': (
            14708,
            '05f5ca42bd70f5304eb34b19c4d3b36059eddb858e644c07d86dc3c2c9007465',
            567,
        ),
        'docs/SDK_GAP_ORACLES_46.md': (
            7473,
            'c62f37670b03762267e23aa28bda78f92b7a977709fa46221c427b7b4de8d5e3',
            132,
        ),
    }
    JSON_FILES = (
        'docs/PROFILE_BACKEND_INTEGRATION_259.json',
        'docs/PROFILE_INTEGRATION_320_322_331.json',
        'docs/SDK_GOLDENS_CURRENT_46.json',
        'docs/SDK_GOLDENS_REFRESH_46.json',
    )
    TABLE_FILE = (
        'docs/PROFILE_INTEGRATION_320_322_331.md',
        9123,
        '79ed8157c691fcccf91f64fd02a426a59a8ca4781c3155d63b991eac6961ca37',
        131,
    )
    ORACLE_LINKS = (
        'SDK_GOLDENS_REFRESH_46.md',
        'SDK_GAP_TRAJECTORY_46.json',
        'SDK_GAP_PARITY_46.json',
    )
    JSON_KEYS = {
        'docs/PROFILE_BACKEND_INTEGRATION_259.json': (
            'base', 'boundaries', 'corpus_evidence', 'evidence_attribution',
            'evidence_head', 'gpu_measurement', 'historical_hosted_ci',
            'main', 'nightly_documentation_verification', 'schema', 'scope',
            'suites', 'tested_source_blobs'),
        'docs/PROFILE_INTEGRATION_320_322_331.json': (
            'additional_changes', 'base', 'composition', 'inventory',
            'limits', 'preexisting_qualified_union_tree', 'sources'),
        'docs/SDK_GOLDENS_CURRENT_46.json': (
            'encoder_sha256', 'historical_artifact_sha256',
            'implementation_matches_main', 'main', 'measurement_head',
            'open_gates', 'premerge_head', 'schema', 'scope',
            'status_attribution', 'suites', 'tested_git_blobs'),
        'docs/SDK_GOLDENS_REFRESH_46.json': (
            'corrected_original_sdk', 'historical_artifact_sha256',
            'incomplete_attempts', 'main_original_sdk_baseline',
            'negative_ramp_verdict', 'open_gates',
            'optimized_windows_comparison_controls', 'schema', 'scope',
            'source', 'suites', 'toolchain'),
    }
    HISTORICAL_PINS = {
        'docs/SDK_GAP_PARITY_46.json':
            '24ae84d6221e602f96d851a7a75874bc2ecd6caa89dcb8c481651dc4c797882c',
        'docs/SDK_GAP_TRAJECTORY_46.json':
            '1b79278947c259fa010d4c5d33d9dafcb8fc30d412c45c0229501b70a1494a10',
    }
    ENCODER_SHA256 = (
        '5f04056e11c6b6f89130ba1db5d3d649eef06e5f10664ddb3c870ad0c8cb497e')
    MEASUREMENT_HEAD = '31b9c8f0502049f9ff23a75a1f05b9b4eaf99fe3'
    EVIDENCE_HEAD = 'a1861102eed283bff01df435727dc2b5c9a17784'
    TABLE_SOURCES = {
        '320': '6fbee4a072681247feef55b9cf1317eceecdced9',
        '322': 'c9172d497e3de5d827e0d4b77439ca910fe89af7',
        '331': '59febad252d0ca9f65790542622a11b034b1a039',
    }
    DECISIONS = (
        'unchanged from source',
        'explicit union of all registrations; base definitions occur once',
        'branch-specific status omitted; combined status replaces it, '
        'canonical history retained',
    )
    PREFIX = 'Docs evidence content'

    @classmethod
    def check_docs_evidence_content(cls, root):
        documents = {}
        for relative in cls.JSON_FILES:
            byte_length, digest, line_count = cls.FILES[relative]
            data = cls.check_content_file(
                root, relative, byte_length, digest, line_count)
            documents[relative] = cls.load_content_json(
                relative, data.decode('utf-8'))
        markdown_relative = 'docs/SDK_GAP_ORACLES_46.md'
        markdown_length, markdown_digest, markdown_lines = (
            cls.FILES[markdown_relative])
        markdown = cls.check_content_file(
            root, markdown_relative, markdown_length, markdown_digest,
            markdown_lines)
        table = cls.check_content_file(root, *cls.TABLE_FILE)
        docs_dir = root.joinpath('docs')
        for link in cls.ORACLE_LINKS:
            target = docs_dir.joinpath(link)
            if target.is_symlink() or not target.is_file():
                raise ValueError(
                    cls.PREFIX + ' link target is missing: ' + link)
        table_text = table.decode('utf-8')
        markdown_text = markdown.decode('utf-8')
        cls.check_docs_evidence_structure(
            documents, table_text, markdown_text)
        return documents, table_text, markdown_text

    @classmethod
    def check_docs_evidence_structure(cls, documents, table_text, markdown):
        require = cls.require
        require(
            isinstance(documents, dict)
            and tuple(sorted(documents)) == tuple(sorted(cls.JSON_FILES)),
            'document set drift')
        for relative in cls.JSON_FILES:
            document = documents[relative]
            require(isinstance(document, dict),
                    'JSON object drift: ' + relative)
            require(tuple(sorted(document)) == cls.JSON_KEYS[relative],
                    'top-level key drift: ' + relative)
            if 'schema' in cls.JSON_KEYS[relative]:
                schema = document.get('schema')
                require(type(schema) is int and schema == 1,
                        'schema drift: ' + relative)

        profile = documents['docs/PROFILE_BACKEND_INTEGRATION_259.json']
        integration = documents['docs/PROFILE_INTEGRATION_320_322_331.json']
        current = documents['docs/SDK_GOLDENS_CURRENT_46.json']
        refresh = documents['docs/SDK_GOLDENS_REFRESH_46.json']
        require(isinstance(table_text, str) and isinstance(markdown, str),
                'text document type drift')
        require(
            profile['main'] == cls.BASE and integration['base'] == cls.BASE
            and current['main'] == cls.BASE
            and ('\nBase: `' + cls.BASE + '`.\n') in table_text,
            'base pin drift')
        require(profile['base'] == 'dbe715a5682f3b934290088a3ca5a887fc4d7957',
                '259 base pin drift')

        require(
            isinstance(profile['suites'], dict)
            and tuple(sorted(profile['suites'])) == (
                'native_cuda_standalone', 'native_metal_standalone',
                'regular_sdk'),
            '259 suite set drift')
        for name, total, passed, failed, skipped in (
                ('native_cuda_standalone', 130, 130, 0, []),
                ('regular_sdk', 59, 58, 0, ['ffmpeg_oracle_qualification']),
                ('native_metal_standalone', 114, 114, 0, [])):
            suite = profile['suites'][name]
            require(isinstance(suite, dict),
                    '259 suite type drift: ' + name)
            require(
                all(type(suite.get(key)) is int
                    for key in ('total', 'passed', 'failed'))
                and (suite.get('total'), suite.get('passed'),
                     suite.get('failed')) == (total, passed, failed),
                '259 suite counter drift: ' + name)
            require(isinstance(suite.get('skipped'), list)
                    and suite['skipped'] == skipped,
                    '259 suite skip drift: ' + name)
            require(suite.get('tested_head') == cls.EVIDENCE_HEAD,
                    '259 tested head drift: ' + name)
        require(
            isinstance(profile['tested_source_blobs'], dict)
            and len(profile['tested_source_blobs']) == 12,
            '259 blob inventory drift')
        for name, value in profile['tested_source_blobs'].items():
            cls.require_hex(value, 40, '259 blob hash drift: ' + str(name))
        require(profile['evidence_head'] == cls.EVIDENCE_HEAD,
                '259 evidence head drift')
        require(
            isinstance(profile['boundaries'], list)
            and len(profile['boundaries']) == 10
            and all(isinstance(item, str) and item
                    for item in profile['boundaries']),
            '259 boundary list drift')
        hosted = profile['historical_hosted_ci']
        require(
            isinstance(hosted, dict)
            and hosted.get('head') == cls.EVIDENCE_HEAD
            and hosted.get('reported_successful_checks') == 28,
            '259 hosted check drift')
        corpus = profile['corpus_evidence']
        require(
            isinstance(corpus, dict)
            and corpus.get('pr322_head') == cls.MEASUREMENT_HEAD
            and corpus.get('pr331_head')
            == 'd34eefd025cb6f423c672b540e64a8066aa5103e',
            '259 corpus head drift')
        gpu = profile['gpu_measurement']
        require(
            isinstance(gpu, dict) and gpu.get('profiles') == 6
            and gpu.get('patterns')
            == ['deterministic gradient', 'seeded noise']
            and gpu.get('frames_per_profile_per_pattern') == 20
            and gpu.get('total_frames_per_backend') == 240
            and gpu.get('metal_wavelet_dispatches') == 6480
            and gpu.get('metal_color_dispatches') == 240
            and gpu.get('metal_command_buffers') == 240
            and gpu.get('metal_waits') == 240,
            '259 GPU measurement drift')
        nightly = profile['nightly_documentation_verification']
        require(
            isinstance(nightly, dict) and nightly.get('date') == '2026-10-31'
            and nightly.get('documentation_assertions_passed') == 47
            and nightly.get('source_test_blobs_verified_unchanged') == 12,
            '259 nightly record drift')
        official = nightly.get('standalone_official_gate')
        require(
            isinstance(official, dict)
            and (official.get('registered'), official.get('passed'),
                 official.get('failed'), official.get('skipped'))
            == (120, 120, 0, 0)
            and official.get('required_external_decode') is True,
            '259 standalone gate drift')
        regular = nightly.get('regular_sdk')
        require(
            isinstance(regular, dict)
            and (regular.get('registered'), regular.get('passed'),
                 regular.get('failed')) == (58, 57, 0)
            and regular.get('skipped') == ['ffmpeg_oracle_qualification'],
            '259 regular suite drift')

        require(
            isinstance(integration['sources'], dict)
            and integration['sources'] == cls.TABLE_SOURCES,
            '320 source map drift')
        require(
            integration['preexisting_qualified_union_tree']
            == '96ef5d99aa7853db328bd94773bd6b592c8726e9',
            '320 union tree drift')
        require(
            isinstance(integration['composition'], str)
            and 'Three-parent merge' in integration['composition'],
            '320 composition drift')
        require(
            integration['additional_changes'] == [
                'PROJECT.md combined status prefix',
                'docs/PROFILE_INTEGRATION_320_322_331.md',
                'docs/PROFILE_INTEGRATION_320_322_331.json'],
            '320 additional change drift')
        require(isinstance(integration['limits'], list)
                and len(integration['limits']) == 4,
                '320 limit list drift')
        inventory = integration['inventory']
        require(isinstance(inventory, list) and len(inventory) == 41,
                '320 inventory size drift')
        rows = []
        counts = {}
        decisions = {}
        for index, entry in enumerate(inventory):
            require(
                isinstance(entry, dict)
                and tuple(sorted(entry)) == (
                    'decision', 'path', 'source_blob', 'source_pr',
                    'union_blob'),
                '320 inventory entry drift: ' + str(index))
            source_pr = entry['source_pr']
            require(type(source_pr) is int
                    and str(source_pr) in cls.TABLE_SOURCES,
                    '320 inventory source drift: ' + str(index))
            cls.content_file_parts(entry['path'])
            cls.require_hex(entry['source_blob'], 40,
                            '320 inventory source blob drift: '
                            + str(index))
            cls.require_hex(entry['union_blob'], 40,
                            '320 inventory union blob drift: ' + str(index))
            decision = entry['decision']
            require(decision in cls.DECISIONS,
                    '320 inventory decision drift: ' + str(index))
            if decision == 'unchanged from source':
                require(
                    entry['source_blob'] == entry['union_blob'],
                    '320 unchanged row blob drift: ' + str(index))
            rows.append((source_pr, entry['path'], decision))
            counts[source_pr] = counts.get(source_pr, 0) + 1
            decisions[decision] = decisions.get(decision, 0) + 1
        require(counts == {320: 19, 322: 17, 331: 5},
                '320 inventory source counts drift')
        require(
            decisions == {'unchanged from source': 35, cls.DECISIONS[1]: 3,
                          cls.DECISIONS[2]: 3},
            '320 inventory decision counts drift')
        entries_by_path = {
            (entry['source_pr'], entry['path']): entry
            for entry in inventory}
        for path, pr in (
                ('docs/PROFILE_BACKEND_INTEGRATION_259.json', 320),
                ('docs/SDK_GOLDENS_CURRENT_46.json', 322),
                ('docs/SDK_GOLDENS_REFRESH_46.json', 322),
                ('docs/SDK_GAP_ORACLES_46.md', 322)):
            entry = entries_by_path.get((pr, path))
            require(
                entry is not None
                and entry['decision'] == 'unchanged from source',
                '320 pinned docs row drift: ' + path)
        table_rows = []
        for line in table_text.splitlines():
            match = re.match(
                r'^\| #(\d+) \| ([^|]+) \| ([^|]+) \|$', line)
            if match:
                table_rows.append((
                    int(match.group(1)), match.group(2).strip(),
                    match.group(3).strip()))
        require(table_rows == rows, '320 markdown table drift')
        source_lines = [
            (int(pr), sha) for pr, sha in re.findall(
                r'^- \[#(\d+)\]\(https://github\.com/louis-0hrs/'
                r'HyperCine/pull/\d+\): ([0-9a-f]{40})$',
                table_text, re.MULTILINE)]
        require(len(source_lines) == 3,
                '320 markdown source line count drift')
        require(
            sorted(str(pr) for pr, _sha in source_lines)
            == sorted(cls.TABLE_SOURCES),
            '320 markdown source set drift')
        for pr, sha in source_lines:
            require(cls.TABLE_SOURCES.get(str(pr)) == sha,
                    '320 markdown source pin drift: ' + str(pr))

        require(
            current['premerge_head']
            == '8fc92e0295781619b79af49ebfcfeb20a2febb24',
            'current premerge head drift')
        require(current['implementation_matches_main'] is True,
                'current implementation match drift')
        require(current['measurement_head'] == cls.MEASUREMENT_HEAD,
                'current measurement head drift')
        require(current['encoder_sha256'] == cls.ENCODER_SHA256,
                'current encoder hash drift')
        require(
            current['historical_artifact_sha256'] == cls.HISTORICAL_PINS,
            'current historical pin drift')
        require(
            isinstance(current['tested_git_blobs'], dict)
            and len(current['tested_git_blobs']) == 11,
            'current blob inventory drift')
        for name, value in current['tested_git_blobs'].items():
            cls.require_hex(value, 40,
                            'current blob hash drift: ' + str(name))
        require(
            isinstance(current['open_gates'], list)
            and len(current['open_gates']) == 5,
            'current open gate list drift')
        suites = current['suites']
        require(
            isinstance(suites, dict)
            and tuple(sorted(suites)) == (
                'private_standalone', 'public_standalone',
                'required_regular'),
            'current suite set drift')
        for name, total, passed, failed, skipped in (
                ('private_standalone', 129, 129, 0, 0),
                ('public_standalone', 122, 122, 0, 0),
                ('required_regular', 59, 58, 0, 1)):
            suite = suites[name]
            require(
                isinstance(suite, dict)
                and all(type(suite.get(key)) is int
                        for key in ('total', 'passed', 'failed',
                                    'skipped'))
                and (suite.get('total'), suite.get('passed'),
                     suite.get('failed'), suite.get('skipped'))
                == (total, passed, failed, skipped),
                'current suite counter drift: ' + name)
        require(
            suites['required_regular'].get('skipped_tests')
            == ['ffmpeg_oracle_qualification']
            and suites['required_regular'].get('failed_tests') == [],
            'current regular skip drift')
        status = current['status_attribution']
        require(isinstance(status, dict), 'current status attribution drift')
        baseline_checks = status.get('baseline_hosted_checks')
        require(
            isinstance(baseline_checks, dict)
            and baseline_checks.get('head') == cls.MEASUREMENT_HEAD
            and baseline_checks.get('success') == 28
            and baseline_checks.get('total') == 28,
            'current hosted baseline drift')

        source = refresh['source']
        require(isinstance(source, dict), 'refresh source record drift')
        require(
            source.get('main')
            == '9909bfccf220ec914a3c1ebf3e57fc9d95696f99'
            and source.get('main_merge')
            == '68e4dd5d68d638cdec1847d4378a82b9848cd5ce'
            and source.get('local_ladder_dependency')
            == '0be5bef090906ac047fb018b7c10d6e23da6212b',
            'refresh source pin drift')
        require(
            source.get('baseline_encoder_sha256')
            == '854b5d4ce1274fc06d5cb3c7e92a000eb293437a357a4ebe'
               '96adf67c1dc9655b'
            and source.get('corrected_encoder_sha256') == cls.ENCODER_SHA256
            and source.get('baseline_encoder_sha256')
            != source.get('corrected_encoder_sha256'),
            'refresh encoder hash drift')
        blobs = source.get('tested_working_tree_git_blobs')
        require(isinstance(blobs, dict) and len(blobs) == 9,
                'refresh blob inventory drift')
        for name, value in blobs.items():
            cls.require_hex(value, 40,
                            'refresh blob hash drift: ' + str(name))
        require(
            refresh['toolchain'] == {
                'compiler': 'GCC 14.2.0', 'cmake': '3.31.6',
                'python': '3.13.5', 'platform': 'Linux x86_64'},
            'refresh toolchain drift')
        require(
            isinstance(refresh['suites'], dict)
            and tuple(sorted(refresh['suites'])) == (
                'corrected_private_standalone',
                'corrected_public_standalone', 'corrected_regular',
                'main_regular'),
            'refresh suite set drift')
        for name, passed, total, failed, skipped in (
                ('main_regular', 55, 56, 0, 1),
                ('corrected_regular', 55, 56, 0, 1),
                ('corrected_public_standalone', 118, 118, 0, 0),
                ('corrected_private_standalone', 125, 125, 0, 0)):
            suite = refresh['suites'][name]
            require(
                isinstance(suite, dict)
                and all(type(suite.get(key)) is int
                        for key in ('total', 'passed', 'failed',
                                    'skipped'))
                and (suite.get('passed'), suite.get('total'),
                     suite.get('failed'), suite.get('skipped'))
                == (passed, total, failed, skipped),
                'refresh suite counter drift: ' + name)
        require(
            refresh['negative_ramp_verdict']
            == 'NON_QUALIFYING_NO_HOLD; negative-control PASS is '
               'successful rejection, never profile admission',
            'refresh negative ramp verdict drift')
        require(
            refresh['historical_artifact_sha256'] == cls.HISTORICAL_PINS,
            'refresh historical pin drift')
        require(
            isinstance(refresh['open_gates'], list)
            and len(refresh['open_gates']) == 5
            and isinstance(refresh['incomplete_attempts'], list)
            and len(refresh['incomplete_attempts']) == 3,
            'refresh open gate list drift')
        require(
            refresh['optimized_windows_comparison_controls'] == {
                'passed': 7, 'total': 7,
                'scope': 'fake emitter using verified real SDK packets; '
                         'not encoder parity evidence'},
            'refresh optimized control drift')
        baseline = refresh['main_original_sdk_baseline']
        require(
            isinstance(baseline, dict)
            and tuple(sorted(baseline)) == (
                'gap', 'group-a-sequences', 'group-b-hysteresis',
                'group-c-sdk-state'),
            'refresh baseline groups drift')
        for name, size in (('group-a-sequences', 4),
                           ('group-b-hysteresis', 4),
                           ('group-c-sdk-state', 3), ('gap', 7)):
            require(
                isinstance(baseline[name], dict)
                and len(baseline[name]) == size,
                'refresh baseline group size drift: ' + name)
        for group, profile_name, expected_status, matched, requested in (
                ('group-a-sequences', 'low/sequence-120f', 'PASS', 120, 120),
                ('group-a-sequences', 'medium/sequence-120f', 'FAIL', 78,
                 120),
                ('group-a-sequences', 'high/sequence-120f', 'FAIL', 78, 120),
                ('group-a-sequences', 'filmscan1/sequence-120f', 'PASS',
                 120, 120),
                ('group-b-hysteresis', 'low/hold-ramp', 'PASS', 43, 43),
                ('group-b-hysteresis', 'medium/hold-ramp', 'FAIL', 39, 43),
                ('group-b-hysteresis', 'high/hold-ramp', 'FAIL', 41, 43),
                ('group-b-hysteresis', 'low/hold-calibration', 'PASS', 16,
                 16),
                ('gap', 'low/sequence-120f', 'PASS', 120, 120),
                ('gap', 'low/hold-ramp', 'PASS', 40, 40),
                ('gap', 'medium/sequence-120f', 'FAIL', 78, 120),
                ('gap', 'medium/hold-ramp', 'PASS', 40, 40),
                ('gap', 'high/sequence-120f', 'FAIL', 78, 120),
                ('gap', 'high/hold-ramp', 'PASS', 40, 40),
                ('gap', 'filmscan1/sequence-120f', 'PASS', 120, 120)):
            row = baseline[group].get(profile_name)
            require(
                isinstance(row, dict)
                and (row.get('status'), row.get('matched'),
                     row.get('requested'))
                == (expected_status, matched, requested),
                'refresh baseline row drift: ' + group + '/'
                + profile_name)
        for profile_name in ('low/direct-state', 'medium/direct-state',
                             'high/direct-state'):
            row = baseline['group-c-sdk-state'].get(profile_name)
            require(
                isinstance(row, dict) and row.get('status') == 'FAIL'
                and row.get('matched') == 7 and row.get('requested') == 7
                and row.get('state_matched') == 4
                and row.get('direct_sdk_overbitrate')
                == [0, 2, 3, 2, 1, 1, 0]
                and row.get('writer_overbitrate') == [0, 1, 1, 1, 1, 1, 0],
                'refresh sdk-state row drift: ' + profile_name)
        corrected = refresh['corrected_original_sdk']
        require(
            isinstance(corrected, dict)
            and tuple(sorted(corrected)) == (
                'group-a-sequences', 'group-b-hysteresis',
                'group-c-sdk-state', 'linux-120f', 'negative-40f-ramp'),
            'refresh corrected groups drift')
        for name, size in (('group-a-sequences', 4),
                           ('group-b-hysteresis', 4),
                           ('group-c-sdk-state', 3),
                           ('negative-40f-ramp', 3), ('linux-120f', 4)):
            group = corrected[name]
            require(isinstance(group, dict) and len(group) == size,
                    'refresh corrected group size drift: ' + name)
            for profile_name, row in group.items():
                require(isinstance(row, dict) and row.get('status') == 'PASS',
                        'refresh corrected status drift: ' + name + '/'
                        + str(profile_name))

        links = re.findall(r'\[[^\]]*\]\(([^)]+)\)', markdown)
        require(tuple(links) == cls.ORACLE_LINKS, 'markdown link drift')
        for needle in (
                'Transfer index pin: `dfb7cace17a73b7bfd1871be545d07acf146'
                '92adaafda25907370edec5b6dffb`',
                'Capture executable SHA256: `335c3eb3b22fcdbaec0ffdcb4f1da84'
                'ce61571192fa9caaf12618db4986b3e05`',
                '| Low | 120/120 | PASS | none |',
                '| Medium | 78/120 | FAIL | 9 or 10 |',
                '| High | 78/120 | FAIL | 9 or 10 |',
                '| FilmScan1 | 120/120 | PASS | none |',
                'Medium frame 17 is 165,116 SDK bytes vs 167,532 writer '
                'bytes',
                '`f25c4b55341e3db0c5738bc7951075ed706c09ad9c62506f7cc7e302'
                '5acd5131`'):
            require(needle in markdown,
                    'markdown pin drift: ' + needle[:40])

    def test_five_docs_evidence_files_match_pinned_content(self):
        for relative, (byte_length, digest, line_count) in self.FILES.items():
            with self.subTest(file=relative):
                data = self.check_content_file(
                    self.root, relative, byte_length, digest, line_count)
                self.assertEqual(len(data), byte_length)
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                self.assertEqual(data.count(b'\n'), line_count)
                self.assertNotIn(b'\r', data)
                self.assertEqual(data, data.replace(b'\r\n', b'\n'))
                self.assertEqual(
                    self.normalize_content_file_bytes(
                        relative, data.replace(b'\n', b'\r\n')), data)
                self.assertEqual(
                    self.normalize_content_file_bytes(relative, data), data)
        self.assertEqual(
            (sum(value[0] for value in self.FILES.values()),
             sum(value[2] for value in self.FILES.values()),
             len(self.FILES)), (46867, 1320, 5))
        self.assertEqual(
            len(set(value[1] for value in self.FILES.values())), 5)
        self.assertEqual(len(self.JSON_FILES), 4)
        self.assertEqual(len(self.TABLE_FILE), 4)
        table_relative, table_length, table_digest, table_lines = (
            self.TABLE_FILE)
        table = self.check_content_file(self.root, *self.TABLE_FILE)
        self.assertEqual(len(table), table_length)
        self.assertEqual(hashlib.sha256(table).hexdigest(), table_digest)
        self.assertEqual(table.count(b'\n'), table_lines)
        self.assertNotIn(b'\r', table)
        documents, table_text, markdown = (
            self.check_docs_evidence_content(self.root))
        for relative in self.JSON_FILES:
            with self.subTest(json=relative):
                document = documents[relative]
                self.assertIsInstance(document, dict)
                if 'schema' in self.JSON_KEYS[relative]:
                    self.assertEqual(document['schema'], 1)
                self.assertEqual(tuple(sorted(document)),
                                 self.JSON_KEYS[relative])
        self.assertEqual(len(table_text.splitlines()), 131)
        self.assertEqual(markdown.count('\n'), 132)
        self.assertTrue(markdown.endswith('\n'))
        self.assertEqual(
            tuple(re.findall(r'\[[^\]]*\]\(([^)]+)\)', markdown)),
            self.ORACLE_LINKS)

    def test_docs_evidence_cross_references_and_ranges_are_consistent(self):
        documents, table_text, markdown = (
            self.check_docs_evidence_content(self.root))
        profile = documents['docs/PROFILE_BACKEND_INTEGRATION_259.json']
        integration = documents['docs/PROFILE_INTEGRATION_320_322_331.json']
        current = documents['docs/SDK_GOLDENS_CURRENT_46.json']
        refresh = documents['docs/SDK_GOLDENS_REFRESH_46.json']
        self.assertEqual(profile['main'], self.BASE)
        self.assertEqual(integration['base'], self.BASE)
        self.assertEqual(current['main'], self.BASE)
        self.assertIn('\nBase: `' + self.BASE + '`.\n', table_text)
        self.assertEqual(integration['sources'], self.TABLE_SOURCES)
        self.assertEqual(profile['base'],
                         'dbe715a5682f3b934290088a3ca5a887fc4d7957')
        self.assertEqual(profile['evidence_head'], self.EVIDENCE_HEAD)
        self.assertEqual(
            profile['corpus_evidence']['pr322_head'],
            current['measurement_head'])
        self.assertEqual(current['measurement_head'], self.MEASUREMENT_HEAD)
        self.assertEqual(
            current['encoder_sha256'],
            refresh['source']['corrected_encoder_sha256'])
        self.assertEqual(current['encoder_sha256'], self.ENCODER_SHA256)
        self.assertNotEqual(
            refresh['source']['baseline_encoder_sha256'],
            refresh['source']['corrected_encoder_sha256'])
        self.assertEqual(current['historical_artifact_sha256'],
                         self.HISTORICAL_PINS)
        self.assertEqual(refresh['historical_artifact_sha256'],
                         self.HISTORICAL_PINS)
        inventory = integration['inventory']
        rows = [
            (int(match.group(1)), match.group(2).strip(),
             match.group(3).strip())
            for match in (re.match(
                r'^\| #(\d+) \| ([^|]+) \| ([^|]+) \|$', line)
                for line in table_text.splitlines()) if match]
        self.assertEqual(len(inventory), 41)
        self.assertEqual(len(rows), 41)
        self.assertEqual(
            rows,
            [(entry['source_pr'], entry['path'], entry['decision'])
             for entry in inventory])
        self.assertEqual(
            sum(1 for entry in inventory if entry['source_pr'] == 320), 19)
        self.assertEqual(
            sum(1 for entry in inventory if entry['source_pr'] == 322), 17)
        self.assertEqual(
            sum(1 for entry in inventory if entry['source_pr'] == 331), 5)
        self.assertEqual(
            sum(1 for entry in inventory
                if entry['decision'] == 'unchanged from source'), 35)
        self.assertEqual(
            sum(1 for entry in inventory
                if entry['decision'] == self.DECISIONS[1]), 3)
        self.assertEqual(
            sum(1 for entry in inventory
                if entry['decision'] == self.DECISIONS[2]), 3)
        self.assertEqual(
            [entry['path'] for entry in inventory
             if entry['decision'] != 'unchanged from source'],
            ['CMakeLists.txt', 'PROJECT.md', 'CMakeLists.txt', 'PROJECT.md',
             'CMakeLists.txt', 'PROJECT.md'])
        self.assertEqual(len(profile['boundaries']), 10)
        self.assertEqual(len(profile['tested_source_blobs']), 12)
        self.assertEqual(len(current['tested_git_blobs']), 11)
        self.assertEqual(
            len(refresh['source']['tested_working_tree_git_blobs']), 9)
        self.assertEqual(
            len(refresh['main_original_sdk_baseline']), 4)
        self.assertEqual(
            len(refresh['corrected_original_sdk']), 5)
        self.assertEqual(markdown.count('\n'), 132)
        self.assertEqual(
            tuple(re.findall(r'\[[^\]]*\]\(([^)]+)\)', markdown)),
            self.ORACLE_LINKS)
        for link in self.ORACLE_LINKS:
            target = self.root.joinpath('docs').joinpath(link)
            self.assertTrue(target.is_file())
            self.assertFalse(target.is_symlink())

    def test_docs_evidence_content_and_structure_drift_is_refused(self):
        refused = 0

        def refuse(check, forbidden=None):
            nonlocal refused
            with self.subTest(case=refused), self.assertRaises(
                    ValueError) as caught:
                check()
            message = str(caught.exception)
            self.assertTrue(
                message.startswith(self.PREFIX + ' '), message)
            self.assertNotIn(str(self.root), message)
            if forbidden is not None:
                self.assertNotIn(forbidden, message)
            self.assertNotRegex(message, r'[A-Za-z]:[\\/]')
            refused += 1

        before = refused
        for unsafe in (
                '/etc/passwd',
                'docs\\SDK_GAP_ORACLES_46.md',
                'docs/../docs/SDK_GAP_ORACLES_46.md',
                'docs//SDK_GAP_ORACLES_46.md',
        ):
            refuse(lambda unsafe=unsafe: self.content_file_parts(unsafe))
        self.assertEqual(refused - before, 4)

        before = refused
        sample_relative = 'docs/SDK_GAP_ORACLES_46.md'
        sample_data = self.normalize_content_file_bytes(
            sample_relative,
            self.root.joinpath('docs', 'SDK_GAP_ORACLES_46.md').read_bytes())
        for raw in (
                'text',
                b'version https://git-lfs.github.com/spec/v1\n',
                sample_data.replace(b'\n', b'\r'),
                sample_data.replace(b'\n', b'\r\n', 1),
        ):
            refuse(lambda raw=raw: self.normalize_content_file_bytes(
                sample_relative, raw))
        self.assertEqual(refused - before, 4)

        before = refused
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            for relative, (byte_length, digest, line_count) in (
                    self.FILES.items()):
                data = self.normalize_content_file_bytes(
                    relative,
                    self.root.joinpath(*relative.split('/')).read_bytes())
                target = temporary_root.joinpath(*relative.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                forbidden = str(temporary_root)

                def check_candidate(raw=None, relative=relative,
                                    byte_length=byte_length, digest=digest,
                                    line_count=line_count, target=target):
                    if raw is not None:
                        target.write_bytes(raw)
                    return self.check_content_file(
                        temporary_root, relative, byte_length, digest,
                        line_count)

                refuse(lambda: check_candidate(), forbidden=forbidden)
                for raw in (
                        b'',
                        b'version https://git-lfs.github.com/spec/v1\n',
                        data[:-1] + b' ',
                        data + b'\n',
                        data.replace(b'\n', b'\r'),
                ):
                    refuse(lambda raw=raw: check_candidate(raw),
                           forbidden=forbidden)
                restored = check_candidate(data)
                self.assertEqual(restored, data)
                refuse(
                    lambda relative=relative, byte_length=byte_length,
                    digest=digest, line_count=line_count:
                    self.check_content_file(
                        temporary_root, relative, byte_length, digest,
                        line_count + 1),
                    forbidden=forbidden)
                trimmed = data[:-1]
                refuse(
                    lambda relative=relative, trimmed=trimmed,
                    line_count=line_count: self.check_content_file(
                        temporary_root, relative, len(trimmed),
                        hashlib.sha256(trimmed).hexdigest(), line_count),
                    forbidden=forbidden)
        self.assertEqual(refused - before, 40)

        before = refused
        documents, table_text, markdown = (
            self.check_docs_evidence_content(self.root))
        for relative in self.JSON_FILES:
            refuse(lambda relative=relative: self.load_content_json(
                relative, '{'))
            refuse(lambda relative=relative: self.load_content_json(
                relative, '{"a": 1, "a": 2}'))
        self.assertEqual(refused - before, 8)

        profile = 'docs/PROFILE_BACKEND_INTEGRATION_259.json'
        integration = 'docs/PROFILE_INTEGRATION_320_322_331.json'
        current = 'docs/SDK_GOLDENS_CURRENT_46.json'
        refresh = 'docs/SDK_GOLDENS_REFRESH_46.json'

        def refuse_structure(change):
            mutated = copy.deepcopy(documents)
            change(mutated)
            refuse(lambda: self.check_docs_evidence_structure(
                mutated, table_text, markdown))

        def refuse_table(change):
            updated = change(table_text)
            self.assertNotEqual(updated, table_text)
            refuse(lambda: self.check_docs_evidence_structure(
                copy.deepcopy(documents), updated, markdown))

        def refuse_markdown(change):
            updated = change(markdown)
            self.assertNotEqual(updated, markdown)
            refuse(lambda: self.check_docs_evidence_structure(
                copy.deepcopy(documents), table_text, updated))

        before = refused
        structure_cases = (
            lambda m: m[profile].__setitem__('schema', 2),
            lambda m: m[profile].__setitem__('extra', 1),
            lambda m: m.__setitem__(refresh, []),
            lambda m: m[integration].__setitem__('base', '0' * 40),
            lambda m: m[profile].__setitem__('base', '0' * 40),
            lambda m: m[integration]['sources'].__setitem__('320', '0' * 40),
            lambda m: m[integration]['inventory'][0].__setitem__(
                'source_pr', 999),
            lambda m: m[integration]['inventory'][0].__setitem__(
                'path', 'docs/../x.json'),
            lambda m: m[integration]['inventory'][0].__setitem__(
                'source_blob', 'G' * 40),
            lambda m: m[integration]['inventory'][0].__setitem__(
                'decision', 'changed'),
            lambda m: m[integration]['inventory'][0].__setitem__(
                'union_blob', 'f' * 40),
            lambda m: m[integration]['inventory'].pop(),
            lambda m: m[profile]['suites']['native_cuda_standalone'].__setitem__(
                'total', 131),
            lambda m: m[profile]['suites']['regular_sdk'].__setitem__(
                'skipped', []),
            lambda m: m[profile]['suites']['native_cuda_standalone'].__setitem__(
                'tested_head', '0' * 40),
            lambda m: m[profile]['tested_source_blobs'].__setitem__(
                next(iter(m[profile]['tested_source_blobs'])), 'G' * 40),
            lambda m: m[profile]['corpus_evidence'].__setitem__(
                'pr322_head', '0' * 40),
            lambda m: m[profile]['gpu_measurement'].__setitem__(
                'metal_wavelet_dispatches', 0),
            lambda m: m[profile]['historical_hosted_ci'].__setitem__(
                'reported_successful_checks', 27),
            lambda m: m[profile]['nightly_documentation_verification'][
                'standalone_official_gate'].__setitem__('passed', 119),
            lambda m: m[current].__setitem__('premerge_head', '0' * 40),
            lambda m: m[current].__setitem__(
                'implementation_matches_main', 1),
            lambda m: m[current].__setitem__('encoder_sha256', '0' * 64),
            lambda m: m[current]['historical_artifact_sha256'].__setitem__(
                'docs/SDK_GAP_PARITY_46.json', '0' * 64),
            lambda m: m[current]['open_gates'].pop(),
            lambda m: m[current]['suites']['required_regular'].__setitem__(
                'skipped_tests', []),
            lambda m: m[current]['status_attribution'][
                'baseline_hosted_checks'].__setitem__('success', 27),
            lambda m: m[refresh]['source'].__setitem__(
                'baseline_encoder_sha256',
                m[refresh]['source']['corrected_encoder_sha256']),
            lambda m: m[refresh]['toolchain'].__setitem__(
                'python', '3.14'),
            lambda m: m[refresh]['suites']['main_regular'].__setitem__(
                'passed', 56),
            lambda m: m[refresh].__setitem__(
                'negative_ramp_verdict', 'QUALIFYING'),
            lambda m: m[refresh]['historical_artifact_sha256'].__setitem__(
                'docs/SDK_GAP_PARITY_46.json', '0' * 64),
            lambda m: m[refresh]['corrected_original_sdk'][
                'group-a-sequences']['low/sequence-120f'].__setitem__(
                'status', 'FAIL'),
            lambda m: m[refresh]['main_original_sdk_baseline'][
                'group-a-sequences']['medium/sequence-120f'].__setitem__(
                'matched', 120),
            lambda m: m[refresh]['main_original_sdk_baseline'][
                'group-c-sdk-state']['low/direct-state'].__setitem__(
                'state_matched', 7),
            lambda m: m[refresh]['open_gates'].pop(),
            lambda m: m[refresh][
                'optimized_windows_comparison_controls'].__setitem__(
                'passed', 8),
        )
        self.assertEqual(len(structure_cases), 37)
        for change in structure_cases:
            refuse_structure(change)
        self.assertEqual(refused - before, 37)

        before = refused
        refuse_table(lambda text: text.replace(
            '| #320 | .gitignore | unchanged from source |',
            '| #320 | .gitignore | changed |', 1))
        refuse_table(lambda text: text.replace(
            'Base: `' + self.BASE + '`', 'Base: `' + '0' * 40 + '`', 1))
        refuse_table(lambda text: text.replace(
            self.TABLE_SOURCES['320'], '0' * 40, 1))
        self.assertEqual(refused - before, 3)

        before = refused
        refuse_markdown(lambda text: text.replace(
            '](SDK_GAP_PARITY_46.json)', '](SDK_GAP_PARITY_47.json)', 1))
        refuse_markdown(lambda text: text.replace(
            'dfb7cace', 'fb7cace0', 1))
        refuse_markdown(lambda text: text.replace(
            '335c3eb3', '335c3eb4', 1))
        refuse_markdown(lambda text: text.replace(
            '| Medium | 78/120 | FAIL | 9 or 10 |',
            '| Medium | 79/120 | FAIL | 9 or 10 |', 1))
        self.assertEqual(refused - before, 4)
        self.assertEqual(refused, 100)


class RequiredCommandDocsMirrorsAndRcaContentTests(_DocsContentBase, unittest.TestCase):
    _LABEL = 'Docs mirror and RCA content file'
    BASE = '04c348f848de1eb3a47d3b90fe191722c1ab559e'
    EVIDENCE_HEAD = 'a1861102eed283bff01df435727dc2b5c9a17784'
    MEASUREMENT_HEAD = '31b9c8f0502049f9ff23a75a1f05b9b4eaf99fe3'
    PR331_HEAD = 'd34eefd025cb6f423c672b540e64a8066aa5103e'
    REFRESH_MAIN = '9909bfccf220ec914a3c1ebf3e57fc9d95696f99'
    REFRESH_DEPENDENCY = '0be5bef090906ac047fb018b7c10d6e23da6212b'
    TRANSFER_INDEX = (
        'dfb7cace17a73b7bfd1871be545d07acf14692adaafda25907370edec5b6dffb')
    GROUP_TRANSFER = {
        'A': '62c6f4c9297d760f1f14bde73ad15f62ca254371fa8b05f55c7ddf68e1d2e0bc',
        'B': '72e7c314e0e28a9831d1e9270045642b28ade24aec9363f550c825a6a6fa5857',
        'C': 'a718243eb1f0d9efdd1c8fb030720eff7d2321d20d24fad5860b26bb8f91a4e5',
    }
    STATIC_LIBRARY_HASH = (
        '65ba13a8f7d26f5c94cc18520a6e7ce1e4ca5b35ae084d65b5b16b022b7fc84f')
    INPUT_SHA256 = (
        'fc046231223e537bb221524b2d6f9c0d9f24a71ea23f79deb140f44f7bd063c8')
    SUMMARY_PIN = (
        '786a4d468f23754c2fc68d9002742f072fa3c6c547598e24835311052f84adbc')
    VERIFICATION_PIN = (
        'f68e73fcca8cb02adc00a05d8e94db364fcd29bd725b7ee9ba6cd700f778b843')
    MANIFEST_HASHES = {
        'primary':
            '4cda2e52379014b3ba6c70c6d3de5aee06a037d6147c88e664b06d41f25b9dcd',
        'supplemental':
            '4036b7ba9d226508262d2b6f2398ba2398331b8ba758af4a4cc7928192aee089',
        'index':
            'c9a686881f445d87d90e3c5eb3ea3232f36c4d9bf7f73e6471922788856c6eee',
    }
    PRESERVATION_DIRECTORY = 'rca160-2026-10-28-preservation-01'
    PROFILE_MARKDOWN = 'docs/PROFILE_BACKEND_INTEGRATION_259.md'
    REFRESH_MARKDOWN = 'docs/SDK_GOLDENS_REFRESH_46.md'
    README_MARKDOWN = 'docs/evidence/README_RCA160.md'
    PRESERVATION_MARKDOWN = 'docs/evidence/GOLDEN_RCA160_PRESERVATION.md'
    REPORT_MARKDOWN = 'docs/SDK_RCA_2026-10-28.md'
    ALL_CHANNELS_MARKDOWN = 'docs/SDK_RCA_ALL_CHANNELS_2026-10-28.md'
    FILES = {
        'docs/PROFILE_BACKEND_INTEGRATION_259.md': (
            5286,
            '65fe8dd904c896c88385d06ea904ac6d05519d9aab42a52dd2c5943a2c8a72ec',
            66,
        ),
        'docs/SDK_GOLDENS_REFRESH_46.md': (
            10230,
            'f7122d8c432216e17bb6233323d7e972662b6a6f63f77bb1f71828450e3209d3',
            179,
        ),
        'docs/evidence/README_RCA160.md': (
            5327,
            '40832c506dbd54d7d1666f97435628b990ddc63d39071a4c18d0aa96f47ba72d',
            95,
        ),
        'docs/evidence/GOLDEN_RCA160_PRESERVATION.md': (
            5525,
            '49adddc8cfceca19a3c725da255189c86ec5ca51a49717743d9f373b1449cedd',
            95,
        ),
        'docs/SDK_RCA_2026-10-28.md': (
            15292,
            '8461728eb4cb34c8cacb1d16842ffa2cf4d8bcd56a5a7986910cf44009f13176',
            230,
        ),
        'docs/SDK_RCA_ALL_CHANNELS_2026-10-28.md': (
            9771,
            '144c6ce0a531ef55bbc0ad3cf8ebd612903ffb9afd3c968f94393487edb55a9a',
            180,
        ),
    }
    RECEIPT_FILE = (
        'docs/evidence/golden_rca160_preservation_receipt.json',
        976,
        'c6c35945be74729e75146d9833e40cb24c46b6e7096187123af32434895470a3',
        21,
    )
    RECEIPT_KEYS = (
        'bytes', 'copyright', 'directory', 'files',
        'harness_binary_and_sdk_identity_checks', 'historical_hash_checks',
        'license', 'original_golden_files_overwritten',
        'preservation_index_sha256', 'preserved_public_audit',
        'primary_manifest_sha256', 'private_sdk_and_media_publicly_uploaded',
        'scope', 'status', 'supplemental_manifest_sha256')
    LINKS = {
        'docs/PROFILE_BACKEND_INTEGRATION_259.md': (
            'https://github.com/louis-0hrs/HyperCine/pull/320'
            '#issuecomment-6526417925',
        ),
        'docs/SDK_GOLDENS_REFRESH_46.md': ('SDK_GOLDENS_REFRESH_46.json',),
        'docs/evidence/README_RCA160.md': (
            'https://github.com/louis-0hrs/HyperCine/issues/160'
            '#issuecomment-6472901842',
            'https://github.com/louis-0hrs/HyperCine/pull/298',
            'GOLDEN_RCA160_PRESERVATION.md',
        ),
        'docs/evidence/GOLDEN_RCA160_PRESERVATION.md': (),
        'docs/SDK_RCA_2026-10-28.md': (
            'evidence/README_RCA160.md',
            'https://github.com/louis-0hrs/HyperCine/issues/205',
            'https://github.com/louis-0hrs/HyperCine/issues/160',
            'https://github.com/louis-0hrs/HyperCine/issues/195',
            'evidence/sdk-rca-2026-10-28/provenance.json',
            'evidence/sdk-rca-2026-10-28/plan.json',
            'evidence/sdk-rca-2026-10-28/calls.json',
            'evidence/sdk-rca-2026-10-28/summary.json',
            'evidence/sdk-rca-2026-10-28/verification.json',
            'https://learn.microsoft.com/en-us/cpp/c-runtime-library/'
            'reference/srand?view=msvc-170',
            'evidence/sdk-rca-2026-10-28/validation.json',
        ),
        'docs/SDK_RCA_ALL_CHANNELS_2026-10-28.md': (
            'evidence/README_RCA160.md',
            'SDK_RCA_2026-10-28.md',
            'https://github.com/louis-0hrs/HyperCine/issues/160'
            '#issuecomment-6472740284',
        ),
    }
    ADJACENT_PROFILE_JSON = 'docs/PROFILE_BACKEND_INTEGRATION_259.json'
    ADJACENT_REFRESH_JSON = 'docs/SDK_GOLDENS_REFRESH_46.json'
    RCA_TEST_FILES = (
        'tests/rca160/verify_evidence.py',
        'tests/rca160/test_evidence.py',
    )
    PREFIX = 'Docs mirror and RCA content'

    @classmethod
    def load_adjacent_json(cls, root, relative):
        parts = cls.content_file_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(
                'Docs mirror and RCA adjacent JSON is missing: ' + relative)
        try:
            text = target.read_bytes().decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Docs mirror and RCA adjacent JSON is not UTF-8: ' + relative
            ) from None
        return cls.load_content_json(relative, text)

    @classmethod
    def check_repository_file(cls, root, relative):
        parts = cls.content_file_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(
                'Docs mirror and RCA content repository file missing: '
                + relative)
        return target

    @classmethod
    def check_doc_links(cls, root, relative, text):
        links = tuple(re.findall(r'\[[^\]]*\]\(([^)]+)\)', text))
        if links != cls.LINKS[relative]:
            raise ValueError(
                'Docs mirror and RCA content markdown link drift: ' + relative)
        base = root.joinpath(*relative.split('/')[:-1])
        root_resolved = root.resolve()
        for link in links:
            if link.startswith('https://') or link.startswith('http://'):
                continue
            parts = link.split('/')
            if (not link or link.startswith('/') or '\\' in link
                    or any(part in ('', '.', '..') for part in parts)):
                raise ValueError(
                    'Docs mirror and RCA content markdown link path drift: '
                    + relative)
            target = base.joinpath(*parts)
            if target.is_symlink() or not target.is_file():
                raise ValueError(
                    'Docs mirror and RCA content markdown link target '
                    'missing: ' + relative + ' -> ' + link)
            resolved = target.resolve()
            if resolved != root_resolved and root_resolved not in resolved.parents:
                raise ValueError(
                    'Docs mirror and RCA content markdown link escapes root: '
                    + relative)
        return links

    @classmethod
    def load_mirror_rca_content(cls, root):
        texts = {}
        for relative in cls.FILES:
            byte_length, digest, line_count = cls.FILES[relative]
            data = cls.check_content_file(
                root, relative, byte_length, digest, line_count)
            texts[relative] = data.decode('utf-8')
        receipt_relative, byte_length, digest, line_count = cls.RECEIPT_FILE
        receipt_data = cls.check_content_file(
            root, receipt_relative, byte_length, digest, line_count)
        receipt = cls.load_content_json(
            receipt_relative, receipt_data.decode('utf-8'))
        documents = {receipt_relative: receipt}
        return texts, documents

    @classmethod
    def check_mirror_rca_structure(cls, root, texts, documents):
        require = cls.require
        cls.content_file_parts(cls.RECEIPT_FILE[0])
        require(
            isinstance(texts, dict)
            and tuple(sorted(texts)) == tuple(sorted(cls.FILES)),
            'text document set drift')
        for relative in cls.FILES:
            require(isinstance(texts[relative], str),
                    'text document type drift: ' + relative)
        require(
            isinstance(documents, dict)
            and tuple(sorted(documents)) == (cls.RECEIPT_FILE[0],),
            'document set drift')
        receipt = documents[cls.RECEIPT_FILE[0]]
        require(isinstance(receipt, dict), 'receipt JSON type drift')
        require(tuple(sorted(receipt)) == cls.RECEIPT_KEYS,
                'receipt top-level key drift')
        require(receipt.get('status') == 'COMPLETE_SHA256_VERIFIED',
                'receipt status drift')
        require(
            receipt.get('directory') == cls.PRESERVATION_DIRECTORY,
            'receipt directory drift')
        files = receipt.get('files')
        require(type(files) is int and files == 2034,
                'receipt file count drift')
        byte_count = receipt.get('bytes')
        require(type(byte_count) is int and byte_count == 1713257925,
                'receipt byte count drift')
        for key, expected in (
                ('primary_manifest_sha256', cls.MANIFEST_HASHES['primary']),
                ('supplemental_manifest_sha256',
                 cls.MANIFEST_HASHES['supplemental']),
                ('preservation_index_sha256', cls.MANIFEST_HASHES['index'])):
            cls.require_hex(receipt.get(key), 64,
                            'receipt hash format drift: ' + key)
            require(receipt.get(key) == expected,
                    'receipt hash value drift: ' + key)
        history = receipt.get('historical_hash_checks')
        require(
            isinstance(history, dict)
            and tuple(sorted(history)) == (
                'all_channel_bgra', 'coefficient_snapshots',
                'legacy_bgra'),
            'receipt historical checks key drift')
        for key, expected in (
                ('coefficient_snapshots', 600),
                ('all_channel_bgra', 28), ('legacy_bgra', 96)):
            value = history.get(key)
            require(type(value) is int and value == expected,
                    'receipt historical check drift: ' + key)
        require(
            receipt.get('harness_binary_and_sdk_identity_checks') == 'MATCH',
            'receipt harness identity drift')
        require(
            receipt.get('preserved_public_audit')
            == 'RECORDED_LEDGER_AUDIT_PASS',
            'receipt preserved audit drift')
        require(
            receipt.get('original_golden_files_overwritten') is False,
            'receipt overwrite flag drift')
        require(
            receipt.get('private_sdk_and_media_publicly_uploaded') is False,
            'receipt private upload flag drift')
        require(
            receipt.get('copyright')
            == 'Copyright (c) 2026 HyperCine Contributors.',
            'receipt copyright drift')
        require(receipt.get('license') == 'MIT OR Apache-2.0',
                'receipt license drift')
        require(
            receipt.get('scope')
            == 'Artifact preservation and hash verification, not a new '
               'decoder experiment or independent numerical replay',
            'receipt scope drift')

        profile_md = texts[cls.PROFILE_MARKDOWN]
        profile_tokens = re.findall(r'[0-9a-f]{40,64}', profile_md)
        require(
            tuple(profile_tokens)
            == (cls.BASE, cls.EVIDENCE_HEAD, cls.MEASUREMENT_HEAD,
                cls.PR331_HEAD),
            'profile markdown token sequence drift')
        cls.require_needles(cls.PROFILE_MARKDOWN, profile_md, (
            'Forward-integrate main ' + cls.BASE
            + ' (including #325/#329/#326/#328);',
            'Historical canonical source head: `' + cls.EVIDENCE_HEAD + '`.',
            '- Native owner A2 CUDA Release: **130/130**, zero '
            'failures/skips, 268.04 s.',
            '- Native owner M2 Pro Metal Release: **114/114**, zero '
            'failures/skips, 116.93 s;',
            '  240 frames, 6,480 wavelet dispatches and 240 '
            'color/command-buffer/wait operations.',
            '- Required regular suite at that source: **58/59**, zero '
            'failures, one',
            '  `ffmpeg_oracle_qualification` skip, not decoder proof.',
            '- Independent #322 `' + cls.MEASUREMENT_HEAD
            + '`: 129/129 private,',
            '  122/122 public; Linux 480/480 and Windows A 480/480, '
            'B 145/145, C 21/21 packets',
            '- Independent #331 `' + cls.PR331_HEAD
            + '`: 42/42, 606/606',
            '  artifacts, 480/480 observable tables. Neither corpus is '
            'freshly replayed here.',
            '  review report 28/28 successful checks on `a186110`. That is '
            'not a hosted',
            'Original #330 `9e60f0c` failed native Metal overbitrate '
            'coverage. The corrected',
            'private bindings use HYPERCINE_GOLDEN_DIR.',
            'release or SMPTE/VC-5 conformance claim. '
            'Keep #259/#46 open and #320 Draft.',
        ))
        cls.check_doc_links(root, cls.PROFILE_MARKDOWN, profile_md)
        profile_record = cls.load_adjacent_json(root, cls.ADJACENT_PROFILE_JSON)
        require(
            isinstance(profile_record, dict)
            and profile_record.get('main') == cls.BASE
            and profile_record.get('evidence_head') == cls.EVIDENCE_HEAD,
            'profile adjacent JSON pin drift')
        corpus = profile_record.get('corpus_evidence')
        require(
            isinstance(corpus, dict)
            and corpus.get('pr322_head') == cls.MEASUREMENT_HEAD
            and corpus.get('pr331_head') == cls.PR331_HEAD,
            'profile adjacent JSON corpus drift')
        profile_suites = profile_record.get('suites')
        require(
            isinstance(profile_suites, dict)
            and (profile_suites['native_cuda_standalone']['passed'],
                 profile_suites['native_cuda_standalone']['total'])
            == (130, 130)
            and (profile_suites['native_metal_standalone']['passed'],
                 profile_suites['native_metal_standalone']['total'])
            == (114, 114)
            and (profile_suites['regular_sdk']['passed'],
                 profile_suites['regular_sdk']['total'])
            == (58, 59),
            'profile adjacent JSON suite drift')

        refresh_md = texts[cls.REFRESH_MARKDOWN]
        refresh_tokens = re.findall(r'[0-9a-f]{40,64}', refresh_md)
        require(len(refresh_tokens) == 10,
                'refresh markdown token count drift')
        require(
            tuple(refresh_tokens[:8])
            == (cls.BASE, cls.REFRESH_MAIN, cls.REFRESH_DEPENDENCY,
                cls.TRANSFER_INDEX, cls.GROUP_TRANSFER['A'],
                cls.GROUP_TRANSFER['B'], cls.GROUP_TRANSFER['C'],
                cls.TRANSFER_INDEX),
            'refresh markdown token sequence drift')
        require(
            re.fullmatch(r'[0-9a-f]{40}', refresh_tokens[8]) is not None,
            'refresh markdown frozen commit format drift')
        require(
            refresh_tokens[9] == cls.STATIC_LIBRARY_HASH,
            'refresh markdown static library hash drift')
        verifier = cls.check_repository_file(
            root, 'ci/check_upstream_immutable.py')
        baseline_match = re.search(
            r'root tree of original SDK commit\s+([0-9a-f]{40})',
            verifier.read_bytes().decode('utf-8'))
        require(baseline_match is not None,
                'refresh markdown frozen commit unavailable')
        require(
            refresh_tokens[8] == baseline_match.group(1),
            'refresh markdown frozen commit drift')
        cls.require_needles(cls.REFRESH_MARKDOWN, refresh_md, (
            'This is Linux x64 CPU replay of original SDK packets, '
            'not production or VC-5',
            '- The first forward merge brings in main `' + cls.REFRESH_MAIN
            + '`,',
            '- The corrected candidate also forward-integrates the exact '
            '#325 dependency',
            '  `' + cls.REFRESH_DEPENDENCY + '` into this test branch only.',
            '| Linux SDK gaps | 776 | 2,024,958,339 | '
            + cls.TRANSFER_INDEX + ' |',
            '| Windows group A | 606 | 1,520,292,514 | '
            + cls.GROUP_TRANSFER['A'] + ' |',
            '| Windows group B | 177 | 390,885,680 | '
            + cls.GROUP_TRANSFER['B'] + ' |',
            '| Windows group C | 35 | 59,385,771 | '
            + cls.GROUP_TRANSFER['C'] + ' |',
            'Linux x86_64, GCC 14.2.0, CMake 3.31.6, Python 3.13.5.',
            '[Sanitized machine-readable evidence]'
            '(SDK_GOLDENS_REFRESH_46.json) binds tested',
            '| Main implementation, regular Release | 55/56 | 0 | 1 | '
            '74.27 |',
            '| Corrected implementation, required regular Release | 55/56 | '
            '0 | 1 | 75.50 |',
            '| Corrected standalone, no private corpus | 118/118 | 0 | 0 | '
            '199.18 |',
            '| Corrected standalone, both private corpus roots | 125/125 | '
            '0 | 0 | 432.69 |',
            'Linux 120f Low/Medium/High/FS1 = 120/78/78/120 matched; '
            'Windows group A gives',
            'the same 120/78/78/120, first Medium/High divergence at '
            'frame 17. Windows B',
            'Low/Medium/High ramps = 43/39/41 out of 43 and Low '
            'calibration 16/16.',
            'Windows C has 21/21 identical packets but **fails direct '
            'state parity**:',
            'main counters `0,1,1,1,1,1,0` vs original '
            '`0,2,3,2,1,1,0` for every profile.',
            '- `p6_sdk_gap_sequences`: Linux original SDK 480/480 '
            'packets, four \u00d7120.',
            '- `p6_windows_sdk_group-a-sequences`: independent Windows '
            'originals 480/480.',
            '- `p6_windows_sdk_group-b-hysteresis`: 145/145 '
            '(3\u00d743 +16 calibration).',
            '- `p6_windows_sdk_group-c-sdk-state`: 21/21 packets, all 21 '
            'exact direct SDK',
            '| Low | 105,835,200 bps | 2 / 1 |',
            '| Medium | 124,896,000 bps | 2 / 1 |',
            '| High | 126,132,480 bps | 2 / 1 |',
            'fixed experiment is rejected as `NON_QUALIFYING_NO_HOLD`, '
            'with zero in-band',
            '`' + refresh_tokens[8] + '` and static-library hash',
            'Those are pinned provenance declarations; this Linux replay '
            'does not rebuild',
            '30 fps is the documented SDK fallback, not evidence of '
            'explicit FRMR.',
            'exact-head hosted CI remain separate acceptance gates. '
            'Issues #46/#321 stay open.',
        ))
        cls.check_doc_links(root, cls.REFRESH_MARKDOWN, refresh_md)
        refresh_record = cls.load_adjacent_json(root, cls.ADJACENT_REFRESH_JSON)
        require(isinstance(refresh_record, dict),
                'refresh adjacent JSON type drift')
        source = refresh_record.get('source')
        require(
            isinstance(source, dict)
            and source.get('main') == cls.REFRESH_MAIN
            and source.get('local_ladder_dependency')
            == cls.REFRESH_DEPENDENCY,
            'refresh adjacent JSON source drift')
        require(
            refresh_record.get('toolchain') == {
                'compiler': 'GCC 14.2.0', 'cmake': '3.31.6',
                'python': '3.13.5', 'platform': 'Linux x86_64'},
            'refresh adjacent JSON toolchain drift')
        refresh_suites = refresh_record.get('suites')
        require(isinstance(refresh_suites, dict),
                'refresh adjacent JSON suites drift')
        for name, label, passed, total, failed, skipped, seconds in (
                ('main_regular', 'Main implementation, regular Release',
                 55, 56, 0, 1, '74.27'),
                ('corrected_regular',
                 'Corrected implementation, required regular Release',
                 55, 56, 0, 1, '75.50'),
                ('corrected_public_standalone',
                 'Corrected standalone, no private corpus',
                 118, 118, 0, 0, '199.18'),
                ('corrected_private_standalone',
                 'Corrected standalone, both private corpus roots',
                 125, 125, 0, 0, '432.69')):
            suite = refresh_suites.get(name)
            require(
                isinstance(suite, dict)
                and (suite.get('passed'), suite.get('total'),
                     suite.get('failed'), suite.get('skipped'))
                == (passed, total, failed, skipped),
                'refresh adjacent JSON suite drift: ' + name)
            row = ('| ' + label + ' | ' + str(passed) + '/' + str(total)
                   + ' | ' + str(failed) + ' | ' + str(skipped) + ' | '
                   + seconds + ' |')
            require(row in refresh_md,
                    'refresh markdown suite row drift: ' + name)

        readme = texts[cls.README_MARKDOWN]
        cls.require_needles(cls.README_MARKDOWN, readme, (
            'This publication closes the local-only evidence gap in',
            'implementation remains in #292 / [Draft #298]'
            '(https://github.com/louis-0hrs/HyperCine/pull/298).',
            '* `sdk-rca-2026-10-28/`: complete 96-call plan and event '
            'ledger, pixel-difference',
            '* `sdk-rca-all-channels-2026-10-28/`: complete 28-call plan, '
            'event ledger,',
            '* `rca160-public-manifest.json`: SHA-256 inventory of all '
            'eleven JSON records.',
            'python -B tests/rca160/verify_evidence.py',
            'python -B tests/rca160/test_evidence.py',
            'python -O -B tests/rca160/test_evidence.py',
            'The audit returns `RECORDED_LEDGER_AUDIT_PASS`: the published '
            'records support the',
            'Bind reference media through `HYPERCINE_GOLDEN_DIR` locally; '
            'never publish its',
            'context. See [the preservation record]'
            '(GOLDEN_RCA160_PRESERVATION.md) for its',
            'The 96-call matrix orders channel V only: its remaining FULL '
            'deviations in other',
            'channels are preserved. The later 28-call matrix independently '
            'induces Y/V/U,',
            'input coefficient is (0,0): Y 2700\u21920, V 1063\u21920, '
            'U 709\u21920. The ordered arm matches',
            'The bounded historical `ROOT_CAUSE_CONFIRMED` applies to this '
            'spatial packet',
            'The two reports in `docs/SDK_RCA*_2026-10-28.md` retain the '
            'historical explanation;',
        ))
        require(
            re.search(r'^summary\.json\s+' + cls.SUMMARY_PIN + r'$',
                      readme, re.MULTILINE) is not None,
            'readme summary pin drift')
        require(
            re.search(r'^verification\.json\s+' + cls.VERIFICATION_PIN + r'$',
                      readme, re.MULTILINE) is not None,
            'readme verification pin drift')
        cls.check_doc_links(root, cls.README_MARKDOWN, readme)
        for relative in cls.RCA_TEST_FILES:
            cls.check_repository_file(root, relative)

        preservation = texts[cls.PRESERVATION_MARKDOWN]
        cls.require_needles(cls.PRESERVATION_MARKDOWN, preservation, (
            'Status: **COMPLETE_SHA256_VERIFIED**, 2026-10-28.',
            'Use the locally configured `HYPERCINE_GOLDEN_DIR`. The '
            'Golden-relative folder is:',
            cls.PRESERVATION_DIRECTORY + '/',
            '**' + format(files, ',') + ' source files / '
            + format(byte_count, ',') + ' bytes**, plus the generated '
            'manifests,',
            '| `original-checkout/build-rca-all/matrix/` | Canonical '
            '28-call FULL/HALF run: 600 coefficient snapshots, 28 BGRA '
            'images, plans, ledgers and summaries |',
            '| `original-checkout/build-rca/matrix-final/` | Canonical '
            '96-call run and all 96 BGRA images |',
            '`MANIFEST.json` covers the primary 2,018 files. The separate',
            '`SUPPLEMENTAL_MANIFEST.json` covers 16 generator/build/guard '
            'artifacts.',
            '| `MANIFEST.json` | `' + receipt['primary_manifest_sha256']
            + '` |',
            '| `SUPPLEMENTAL_MANIFEST.json` | `'
            + receipt['supplemental_manifest_sha256'] + '` |',
            '| `PRESERVATION_INDEX.json` | `'
            + receipt['preservation_index_sha256'] + '` |',
            'checked. The preserved 600 coefficient snapshots, 28 '
            'all-channel BGRA files,',
            '96 earlier BGRA files, input packet, harness sources, three '
            'executables and SDK',
            'The published offline ledger audit also passed directly '
            'against the NAS copy.',
            'The sanitized receipt is '
            '`golden_rca160_preservation_receipt.json`.',
            "$preserved = Join-Path $env:HYPERCINE_GOLDEN_DIR '"
            + cls.PRESERVATION_DIRECTORY + "'",
        ))
        cls.check_doc_links(root, cls.PRESERVATION_MARKDOWN, preservation)

        report = texts[cls.REPORT_MARKDOWN]
        cls.require_needles(cls.REPORT_MARKDOWN, report, (
            'The faulty readiness predicate is',
            '`BANDS_ALL_VALID` in `upstream/Codec/image.h:230`: equality '
            'of the *started* and',
            'fixed caller seed `0x1337BEEF`, aligned output and a '
            '4096-byte output guard.',
            '`' + cls.INPUT_SHA256 + '`.',
            'The retained host/device samples are both 900396 bytes and '
            'differ only at byte',
            '| Stock SDK, CPU_MAX=1 | 0/8 | 0/8 |',
            '| Stock SDK, CPU_MAX=8 | 0/8 | 1/8 |',
            '| Observer, CPU_MAX=1 | 0/8 | 0/8 |',
            '| Observer, CPU_MAX=8 | 1/8 | 0/8 |',
            '| Induce channel1 read before write | 8/8 | 8/8 |',
            '| Order channel1 write before read | 2/8 | 0/8 |',
            'All **96/96 calls returned SDK success and retained their '
            'output guard**. Those',
            'changed **6,195,775 bytes**, maximum byte delta **238**. Its '
            'channel0 and channel2',
            '--output-on-failure`, ran all 47 registered tests in '
            '**1883.24 seconds**:',
            '44 passed, two skipped and the explicit release gate failed. '
            'Inspection of its',
        ))
        cls.check_doc_links(root, cls.REPORT_MARKDOWN, report)

        all_channels = texts[cls.ALL_CHANNELS_MARKDOWN]
        cls.require_needles(cls.ALL_CHANNELS_MARKDOWN, all_channels, (
            '**Verdict: ROOT_CAUSE_CONFIRMED for the measured 1080p '
            'spatial Phase2A packet,',
            'Input remains the 900396-byte retained guard-smoke packet with '
            'SHA-256',
            '`' + cls.INPUT_SHA256 + '`.',
            'FULL/HALF = **28 decodes**. Arms are serial',
            'Multithreaded arms use CPU_MAX=8; caller seed is '
            '`0x1337BEEF`. Output is aligned,',
            '(0,0), offset 0: expected 2700, actual 0',
            '(0,0), offset 0: expected 1063, actual 0',
            '(0,0), offset 0: expected 709, actual 0',
            '| Serial controls | 0/2 | all captured planes equal |',
            '| Induce Y | 2/2 | Y wrong 2/2 |',
            '| Induce V | 2/2 | V wrong 2/2 |',
            '| Induce U | 2/2 | U wrong 2/2 |',
            '| Induce all | 2/2 | Y/V/U each wrong 2/2 |',
            '| Publish all | 0/2 | every captured coefficient plane '
            'equal |',
            '| Reinduce all | 2/2 | Y/V/U each wrong again 2/2 |',
            'All **28/28** calls returned SDK OK, retained guards, and '
            'completed every',
            'are rejected. Its result is recorded as '
            '`ROOT_CAUSE_CONFIRMED`.',
        ))
        cls.check_doc_links(root, cls.ALL_CHANNELS_MARKDOWN, all_channels)
        return receipt

    def test_seven_docs_mirror_and_rca_files_match_pinned_content(self):
        for relative, (byte_length, digest, line_count) in self.FILES.items():
            with self.subTest(file=relative):
                data = self.check_content_file(
                    self.root, relative, byte_length, digest, line_count)
                self.assertEqual(len(data), byte_length)
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                self.assertEqual(data.count(b'\n'), line_count)
                self.assertNotIn(b'\r', data)
                self.assertEqual(
                    self.normalize_content_file_bytes(
                        relative, data.replace(b'\n', b'\r\n')), data)
                self.assertEqual(
                    self.normalize_content_file_bytes(relative, data), data)
        self.assertEqual(
            (sum(value[0] for value in self.FILES.values()),
             sum(value[2] for value in self.FILES.values()),
             len(self.FILES)), (51431, 845, 6))
        self.assertEqual(
            len(set(value[1] for value in self.FILES.values())), 6)
        receipt_relative, receipt_length, receipt_digest, receipt_lines = (
            self.RECEIPT_FILE)
        receipt_data = self.check_content_file(
            self.root, *self.RECEIPT_FILE)
        self.assertEqual(len(receipt_data), receipt_length)
        self.assertEqual(
            hashlib.sha256(receipt_data).hexdigest(), receipt_digest)
        self.assertEqual(receipt_data.count(b'\n'), receipt_lines)
        self.assertNotIn(b'\r', receipt_data)
        texts, documents = self.load_mirror_rca_content(self.root)
        receipt = documents[receipt_relative]
        self.assertIsInstance(receipt, dict)
        self.assertEqual(tuple(sorted(receipt)), self.RECEIPT_KEYS)
        self.assertEqual(receipt['status'], 'COMPLETE_SHA256_VERIFIED')
        self.assertEqual(receipt['files'], 2034)
        self.assertEqual(receipt['bytes'], 1713257925)
        self.assertEqual(
            receipt['historical_hash_checks'],
            {'coefficient_snapshots': 600, 'all_channel_bgra': 28,
             'legacy_bgra': 96})
        for relative in self.FILES:
            self.assertEqual(
                texts[relative].count('\n'), self.FILES[relative][2])

    def test_docs_mirror_and_rca_cross_references_and_links_are_consistent(self):
        texts, documents = self.load_mirror_rca_content(self.root)
        receipt = self.check_mirror_rca_structure(
            self.root, texts, documents)
        self.assertEqual(receipt['directory'], self.PRESERVATION_DIRECTORY)
        self.assertEqual(receipt['files'], 2034)
        self.assertEqual(receipt['bytes'], 1713257925)
        self.assertEqual(
            receipt['preservation_index_sha256'],
            self.MANIFEST_HASHES['index'])
        profile_tokens = re.findall(
            r'[0-9a-f]{40,64}', texts[self.PROFILE_MARKDOWN])
        self.assertEqual(
            tuple(profile_tokens),
            (self.BASE, self.EVIDENCE_HEAD, self.MEASUREMENT_HEAD,
             self.PR331_HEAD))
        refresh_tokens = re.findall(
            r'[0-9a-f]{40,64}', texts[self.REFRESH_MARKDOWN])
        self.assertEqual(len(refresh_tokens), 10)
        self.assertEqual(
            tuple(refresh_tokens[:8]),
            (self.BASE, self.REFRESH_MAIN, self.REFRESH_DEPENDENCY,
             self.TRANSFER_INDEX, self.GROUP_TRANSFER['A'],
             self.GROUP_TRANSFER['B'], self.GROUP_TRANSFER['C'],
             self.TRANSFER_INDEX))
        self.assertEqual(refresh_tokens[9], self.STATIC_LIBRARY_HASH)
        self.assertEqual(refresh_tokens[3], refresh_tokens[7])
        self.assertNotEqual(
            refresh_tokens[8], self.STATIC_LIBRARY_HASH)
        for relative, links in self.LINKS.items():
            with self.subTest(links=relative):
                self.assertEqual(
                    tuple(re.findall(
                        r'\[[^\]]*\]\(([^)]+)\)', texts[relative])),
                    links)
                self.check_doc_links(self.root, relative, texts[relative])
        for relative in self.RCA_TEST_FILES:
            target = self.root.joinpath(*relative.split('/'))
            self.assertTrue(target.is_file())
            self.assertFalse(target.is_symlink())
        self.assertIn(
            'summary.json       ' + self.SUMMARY_PIN,
            texts[self.README_MARKDOWN])
        self.assertIn(
            'verification.json  ' + self.VERIFICATION_PIN,
            texts[self.README_MARKDOWN])
        self.assertIn(
            '| `MANIFEST.json` | `' + self.MANIFEST_HASHES['primary']
            + '` |', texts[self.PRESERVATION_MARKDOWN])
        self.assertIn(
            '`' + self.INPUT_SHA256 + '`.', texts[self.REPORT_MARKDOWN])
        self.assertIn(
            '`' + self.INPUT_SHA256 + '`.',
            texts[self.ALL_CHANNELS_MARKDOWN])

    def test_docs_mirror_and_rca_content_and_link_drift_is_refused(self):
        refused = 0

        def refuse(check, forbidden=None):
            nonlocal refused
            with self.subTest(case=refused), self.assertRaises(
                    ValueError) as caught:
                check()
            message = str(caught.exception)
            self.assertTrue(
                message.startswith(self.PREFIX + ' '), message)
            self.assertNotIn(str(self.root), message)
            if forbidden is not None:
                self.assertNotIn(forbidden, message)
            self.assertNotRegex(message, r'[A-Za-z]:[\\/]')
            refused += 1

        before = refused
        for unsafe in (
                '/etc/passwd',
                'docs\\SDK_RCA_2026-10-28.md',
                'docs/../docs/SDK_RCA_2026-10-28.md',
                'docs//SDK_RCA_2026-10-28.md',
        ):
            refuse(lambda unsafe=unsafe: self.content_file_parts(unsafe))
        self.assertEqual(refused - before, 4)

        before = refused
        sample_relative = self.README_MARKDOWN
        sample_data = self.normalize_content_file_bytes(
            sample_relative,
            self.root.joinpath(
                *sample_relative.split('/')).read_bytes())
        for raw in (
                'text',
                b'version https://git-lfs.github.com/spec/v1\n',
                sample_data.replace(b'\n', b'\r'),
                sample_data.replace(b'\n', b'\r\n', 1),
        ):
            refuse(lambda raw=raw: self.normalize_content_file_bytes(
                sample_relative, raw))
        self.assertEqual(refused - before, 4)

        before = refused
        all_files = dict(self.FILES)
        all_files[self.RECEIPT_FILE[0]] = self.RECEIPT_FILE[1:]
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            for relative, (byte_length, digest, line_count) in (
                    all_files.items()):
                data = self.normalize_content_file_bytes(
                    relative,
                    self.root.joinpath(*relative.split('/')).read_bytes())
                target = temporary_root.joinpath(*relative.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                forbidden = str(temporary_root)

                def check_candidate(raw=None, relative=relative,
                                    byte_length=byte_length, digest=digest,
                                    line_count=line_count, target=target):
                    if raw is not None:
                        target.write_bytes(raw)
                    return self.check_content_file(
                        temporary_root, relative, byte_length, digest,
                        line_count)

                refuse(lambda: check_candidate(), forbidden=forbidden)
                for raw in (
                        b'',
                        b'version https://git-lfs.github.com/spec/v1\n',
                        data[:-1] + b' ',
                        data + b'\n',
                        data.replace(b'\n', b'\r'),
                ):
                    refuse(lambda raw=raw: check_candidate(raw),
                           forbidden=forbidden)
                restored = check_candidate(data)
                self.assertEqual(restored, data)
                refuse(
                    lambda relative=relative, byte_length=byte_length,
                    digest=digest, line_count=line_count:
                    self.check_content_file(
                        temporary_root, relative, byte_length, digest,
                        line_count + 1),
                    forbidden=forbidden)
                trimmed = data[:-1]
                refuse(
                    lambda relative=relative, trimmed=trimmed,
                    line_count=line_count: self.check_content_file(
                        temporary_root, relative, len(trimmed),
                        hashlib.sha256(trimmed).hexdigest(), line_count),
                    forbidden=forbidden)
        self.assertEqual(refused - before, 56)

        before = refused
        receipt_relative = self.RECEIPT_FILE[0]
        refuse(lambda: self.load_content_json(receipt_relative, '{'))
        refuse(lambda: self.load_content_json(
            receipt_relative, '{"a": 1, "a": 2}'))
        self.assertEqual(refused - before, 2)

        before = refused
        texts, documents = self.load_mirror_rca_content(self.root)

        def refuse_document(change):
            mutated = copy.deepcopy(documents)
            change(mutated)
            refuse(lambda: self.check_mirror_rca_structure(
                self.root, copy.deepcopy(texts), mutated))

        def refuse_text(relative, change):
            updated = change(texts[relative])
            self.assertNotEqual(updated, texts[relative])
            mutated_texts = dict(texts)
            mutated_texts[relative] = updated
            refuse(lambda: self.check_mirror_rca_structure(
                self.root, mutated_texts, copy.deepcopy(documents)))

        receipt_cases = (
            lambda m: m[receipt_relative].__setitem__('status', 'PENDING'),
            lambda m: m[receipt_relative].__setitem__(
                'directory', 'rca160-other'),
            lambda m: m[receipt_relative].__setitem__('files', 2033),
            lambda m: m[receipt_relative].__setitem__('bytes', 1713257924),
            lambda m: m[receipt_relative].__setitem__(
                'primary_manifest_sha256', '0' * 64),
            lambda m: m[receipt_relative].__setitem__(
                'supplemental_manifest_sha256', '0' * 64),
            lambda m: m[receipt_relative].__setitem__(
                'preservation_index_sha256', '0' * 64),
            lambda m: m[receipt_relative]['historical_hash_checks'].__setitem__(
                'coefficient_snapshots', 601),
            lambda m: m[receipt_relative]['historical_hash_checks'].__setitem__(
                'all_channel_bgra', 27),
            lambda m: m[receipt_relative]['historical_hash_checks'].__setitem__(
                'legacy_bgra', 95),
            lambda m: m[receipt_relative].__setitem__(
                'harness_binary_and_sdk_identity_checks', 'MISMATCH'),
            lambda m: m[receipt_relative].__setitem__(
                'preserved_public_audit', 'UNQUALIFIED'),
            lambda m: m[receipt_relative].__setitem__(
                'original_golden_files_overwritten', True),
            lambda m: m[receipt_relative].__setitem__(
                'private_sdk_and_media_publicly_uploaded', True),
            lambda m: m[receipt_relative].__setitem__('extra', 1),
            lambda m: m.__setitem__(receipt_relative, []),
        )
        self.assertEqual(len(receipt_cases), 16)
        for change in receipt_cases:
            refuse_document(change)
        self.assertEqual(refused - before, 16)

        before = refused
        profile_cases = (
            lambda text: text.replace(self.BASE, '0' * 40, 1),
            lambda text: text.replace(self.EVIDENCE_HEAD, '0' * 40, 1),
            lambda text: text.replace('**130/130**', '**129/130**', 1),
            lambda text: text.replace('**114/114**', '**113/114**', 1),
            lambda text: text.replace('**58/59**', '**59/59**', 1),
            lambda text: text.replace(
                '`ffmpeg_oracle_qualification` skip', '`other` skip', 1),
            lambda text: text.replace('122/122 public', '121/122 public', 1),
            lambda text: text.replace('B 145/145', 'B 144/145', 1),
            lambda text: text.replace(
                '42/42, 606/606', '41/42, 606/606', 1),
            lambda text: text.replace(
                'review report 28/28', 'review report 27/28', 1),
            lambda text: text.replace(
                'artifacts, 480/480', 'artifacts, 479/480', 1),
            lambda text: text.replace('6,480 wavelet', '6,481 wavelet', 1),
            lambda text: text.replace(
                'pull/320#issuecomment-6526417925',
                'pull/321#issuecomment-6526417925', 1),
            lambda text: text.replace(
                'Keep #259/#46 open and #320 Draft.',
                'Keep #259/#46 open.', 1),
            lambda text: text.replace(
                'HYPERCINE_GOLDEN_DIR', 'HYPERCINE_GOLDEN_ROOT', 1),
        )
        self.assertEqual(len(profile_cases), 15)
        for change in profile_cases:
            refuse_text(self.PROFILE_MARKDOWN, change)
        self.assertEqual(refused - before, 15)

        before = refused
        refresh_cases = (
            lambda text: text.replace(self.REFRESH_MAIN, '0' * 40, 1),
            lambda text: text.replace(self.REFRESH_DEPENDENCY, '0' * 40, 1),
            lambda text: text.replace(self.TRANSFER_INDEX, '0' * 64, 1),
            lambda text: text.replace(
                self.GROUP_TRANSFER['A'], '0' * 64, 1),
            lambda text: text.replace(
                self.GROUP_TRANSFER['B'], '0' * 64, 1),
            lambda text: text.replace(
                self.GROUP_TRANSFER['C'], '0' * 64, 1),
            lambda text: text.replace(
                'Python 3.13.5', 'Python 3.14.5', 1),
            lambda text: text.replace(
                '| Main implementation, regular Release | 55/56 | 0 | 1 | '
                '74.27 |',
                '| Main implementation, regular Release | 55/56 | 0 | 1 | '
                '74.28 |', 1),
            lambda text: text.replace(
                '| Corrected standalone, no private corpus | 118/118 | 0 | '
                '0 | 199.18 |',
                '| Corrected standalone, no private corpus | 117/118 | 0 | '
                '0 | 199.18 |', 1),
            lambda text: text.replace(
                '`0,1,1,1,1,1,0`', '`0,1,1,1,1,1,1`', 1),
            lambda text: text.replace(
                '| Low | 105,835,200 bps | 2 / 1 |',
                '| Low | 105,835,201 bps | 2 / 1 |', 1),
            lambda text: text.replace(
                '`NON_QUALIFYING_NO_HOLD`', '`QUALIFYING_NO_HOLD`', 1),
            lambda text: text.replace(
                '(SDK_GOLDENS_REFRESH_46.json)',
                '(SDK_GOLDENS_REFRESH_47.json)', 1),
            lambda text: text.replace('65ba13a8', '65ba13a9', 1),
            lambda text: text.replace('30 fps', '24 fps', 1),
        )
        self.assertEqual(len(refresh_cases), 15)
        for change in refresh_cases:
            refuse_text(self.REFRESH_MARKDOWN, change)
        self.assertEqual(refused - before, 15)

        before = refused
        readme_cases = (
            lambda text: text.replace(self.SUMMARY_PIN, '0' * 64, 1),
            lambda text: text.replace(self.VERIFICATION_PIN, '0' * 64, 1),
            lambda text: text.replace('96-call plan', '95-call plan', 1),
            lambda text: text.replace('28-call plan', '27-call plan', 1),
            lambda text: text.replace(
                'all eleven JSON records', 'all ten JSON records', 1),
            lambda text: text.replace(
                '(https://github.com/louis-0hrs/HyperCine/pull/298)',
                '(https://github.com/louis-0hrs/HyperCine/pull/299)', 1),
            lambda text: text.replace(
                'input coefficient is (0,0): Y 2700\u21920, V 1063\u21920, '
                'U 709\u21920.',
                'input coefficient is (0,0): Y 2700\u21920, V 1063\u21920, '
                'U 710\u21920.', 1),
        )
        self.assertEqual(len(readme_cases), 7)
        for change in readme_cases:
            refuse_text(self.README_MARKDOWN, change)
        missing_link = texts[self.README_MARKDOWN].replace(
            '(GOLDEN_RCA160_PRESERVATION.md)',
            '(GOLDEN_RCA160_PRESERVATION_X.md)', 1)
        self.assertNotEqual(missing_link, texts[self.README_MARKDOWN])
        missing_links = tuple(re.findall(
            r'\[[^\]]*\]\(([^)]+)\)', missing_link))
        self.assertNotEqual(missing_links, self.LINKS[self.README_MARKDOWN])
        refuse(lambda: self.check_doc_links(
            self.root, self.README_MARKDOWN, missing_link))
        self.assertEqual(refused - before, 8)

        before = refused
        preservation_cases = (
            lambda text: text.replace(
                'COMPLETE_SHA256_VERIFIED', 'COMPLETE', 1),
            lambda text: text.replace(
                self.PRESERVATION_DIRECTORY, 'rca160-other'),
            lambda text: text.replace(
                '**2,034 source files', '**2,035 source files', 1),
            lambda text: text.replace(
                '1,713,257,925 bytes**', '1,713,257,926 bytes**', 1),
            lambda text: text.replace(
                self.MANIFEST_HASHES['primary'], '0' * 64, 1),
            lambda text: text.replace(
                self.MANIFEST_HASHES['supplemental'], '0' * 64, 1),
            lambda text: text.replace(
                self.MANIFEST_HASHES['index'], '0' * 64, 1),
            lambda text: text.replace(
                'primary 2,018 files', 'primary 2,019 files', 1),
            lambda text: text.replace(
                'preserved 600 coefficient snapshots',
                'preserved 601 coefficient snapshots', 1),
            lambda text: text.replace(
                'HYPERCINE_GOLDEN_DIR', 'HYPERCINE_GOLDEN_ROOT', 1),
        )
        self.assertEqual(len(preservation_cases), 10)
        for change in preservation_cases:
            refuse_text(self.PRESERVATION_MARKDOWN, change)
        self.assertEqual(refused - before, 10)

        before = refused
        report_cases = (
            lambda text: text.replace(self.INPUT_SHA256, '0' * 64, 1),
            lambda text: text.replace('900396 bytes', '900397 bytes', 1),
            lambda text: text.replace('0x1337BEEF', '0x1337BEEE', 1),
            lambda text: text.replace(
                '(evidence/sdk-rca-2026-10-28/verification.json)',
                '(evidence/sdk-rca-2026-10-28/verification-X.json)', 1),
            lambda text: text.replace(
                'All **96/96 calls', 'All **95/96 calls', 1),
            lambda text: text.replace(
                'ran all 47 registered', 'ran all 48 registered', 1),
        )
        self.assertEqual(len(report_cases), 6)
        for change in report_cases:
            refuse_text(self.REPORT_MARKDOWN, change)
        self.assertEqual(refused - before, 6)

        before = refused
        all_channels_cases = (
            lambda text: text.replace(
                'ROOT_CAUSE_CONFIRMED', 'ROOT_CAUSE_UNCONFIRMED'),
            lambda text: text.replace(
                'All **28/28** calls', 'All **27/28** calls', 1),
            lambda text: text.replace(
                'FULL/HALF = **28 decodes**',
                'FULL/HALF = **27 decodes**', 1),
            lambda text: text.replace(
                'expected 2700, actual 0', 'expected 2701, actual 0', 1),
            lambda text: text.replace(
                '(SDK_RCA_2026-10-28.md)',
                '(SDK_RCA_2026-11-28.md)', 1),
        )
        self.assertEqual(len(all_channels_cases), 5)
        for change in all_channels_cases:
            refuse_text(self.ALL_CHANNELS_MARKDOWN, change)
        self.assertEqual(refused - before, 5)
        self.assertEqual(refused, 141)


class RequiredCommandSafetyContinuationContentTests(_Vc5ContentBase, unittest.TestCase):
    MAIN_BASE = 'dca0c0707a0d460fb8cb7ca7d198c0a7aa4be8e7'
    INTEGRATION_BASE = '5b1724c3097da12ca655000c688e2251278bd9aa'
    COPYRIGHT = 'Copyright (c) 2026 HyperCine Contributors.'
    LICENSE = 'MIT OR Apache-2.0'
    FOCUSED_COMMITS = {
        'output_and_bounded_reads':
            '1aeb76190049d75ff2853450e02efaf150f095c2',
        'encoder_ownership':
            'a170e9451859040a9462ecc247900cf9b12cd277',
        'sdk_entropy_bounds':
            'a423f9196f55f40dadc987a116c0a1c12d725489',
    }
    FILES = {
        'docs/SAFETY_CONTINUATION_20261112.md': (
            11318,
            '201c8276032fced003e4983d8976e56963ca3b6e04b4f32f48b8b283248f8643',
            153, 'markdown'),
        'docs/FUNDAMENTAL_SAFETY_FOLLOWUP_20261112.md': (
            7917,
            'f977a9cfbf6d63cac79e1200eb5fc058c47d4711ded1f756017d0686b98931a8',
            105, 'markdown'),
        'docs/OUTPUT_OWNERSHIP_367.md': (
            8560,
            '01826f1a4eb28490ac31ca9d5a18894356cf88c36df512e9ad1b9519b609da29',
            164, 'markdown'),
        'docs/ENCODER_SESSION_OWNERSHIP.md': (
            9034,
            'd6002bfa79bd45db8bf8c9a74fd12b4c79bebc93ed7b1d5544e234f1d2fcfb34',
            152, 'markdown'),
        'docs/SDK_ENTROPY_BOUNDS_ISSUE372.md': (
            8170,
            'a3856338ad755842501d739fabeebcd1b1c47eff854aeebf523912799e0c299d',
            138, 'markdown'),
        'docs/SDK_EVIDENCE_SNAPSHOTS_374.md': (
            9452,
            'e2c565d71af1c630b5d0c5a7088945718ebc2b5ebda7775c6afb3c798f8bad51',
            166, 'markdown'),
        'docs/validation/SAFETY_CONTINUATION_20261112.json': (
            13057,
            'f2683b145e87c4c1fc02fbed03c9985dfa7825781cbb8cb7b6231290ccc9b75e',
            210, 'json'),
        'docs/validation/P6_BOUNDED_READS_20261112.json': (
            5409,
            '7bf8311ba27f5cca713fc8a28f7098ac1a6d380f6e4e5efb0370869634ac40f2',
            103, 'json'),
        'docs/validation/OUTPUT_OWNERSHIP_367_20261112.json': (
            11665,
            '799592bd7f206aad97a5b61f2cd0278655f44634bc66e2c425fcd0b30e02aa28',
            272, 'json'),
        'docs/validation/ENCODER_OWNERSHIP_371_20261112.json': (
            6000,
            'c0437e56e945aaa6195da59bd2ac88b1ffeb1078b3e859b950f8a6f3b82cfbc4',
            133, 'json'),
        'docs/validation/SDK_ENTROPY_BOUNDS_372_20261112.json': (
            8227,
            '00d030c4498381949f5512392f1cdc90e54b673f36535438e41c410435fcfdc9',
            154, 'json'),
        'docs/validation/SDK_EVIDENCE_SNAPSHOTS_374_20261112.json': (
            17872,
            'e5966ca6e0fad16bfd31ab78cd23a58533b54330f74586336d1e9b47d3104c83',
            348, 'json'),
    }
    MARKDOWN_FILES = tuple(sorted(
        path for path, meta in FILES.items() if meta[3] == 'markdown'))
    JSON_FILES = tuple(sorted(
        path for path, meta in FILES.items() if meta[3] == 'json'))
    SAFETY_JSON = 'docs/validation/SAFETY_CONTINUATION_20261112.json'
    P6_JSON = 'docs/validation/P6_BOUNDED_READS_20261112.json'
    OUTPUT_JSON = 'docs/validation/OUTPUT_OWNERSHIP_367_20261112.json'
    ENCODER_JSON = 'docs/validation/ENCODER_OWNERSHIP_371_20261112.json'
    ENTROPY_JSON = 'docs/validation/SDK_ENTROPY_BOUNDS_372_20261112.json'
    SNAPSHOTS_JSON = 'docs/validation/SDK_EVIDENCE_SNAPSHOTS_374_20261112.json'
    DOC_ALIASES = {
        'safety': SAFETY_JSON,
        'p6': P6_JSON,
        'output': OUTPUT_JSON,
        'encoder': ENCODER_JSON,
        'entropy': ENTROPY_JSON,
        'snapshots': SNAPSHOTS_JSON,
    }
    JSON_KEYS = {
        SAFETY_JSON: tuple(sorted((
            'copyright', 'license', 'tracking_issues', 'main_base',
            'integration_base', 'focused_local_commits',
            'frozen_upstream_tree', 'source_sha256', 'source_binding',
            'environment', 'standalone_full_gate', 'sdk_full_suite',
            'integration_review', 'integration_regressions',
            'initial_sdk_environment_attempt', 'focused_receipts',
            'timing_context', 'publication', 'remaining_acceptance',
            'excluded_lineage', 'coverage_note'))),
        P6_JSON: tuple(sorted((
            'copyright', 'license', 'tracking_issue', 'base_commit',
            'source_sha256', 'scope', 'environment', 'full_gate',
            'focused_cases', 'tool_limits_bytes', 'focused_log_sha256',
            'negative_controls', 'limits'))),
        OUTPUT_JSON: tuple(sorted((
            'schema_version', 'copyright', 'license', 'issue',
            'execution_date', 'status', 'source_binding', 'environment',
            'cmake_options', 'full_ctest', 'new_gates', 'additional_cli',
            'discriminating_evidence', 'sanitized_log_sha256', 'upstream',
            'review', 'not_run_or_not_claimed', 'notes'))),
        ENCODER_JSON: tuple(sorted((
            'copyright', 'license', 'tracking_issue', 'base_commit',
            'source_sha256', 'environment', 'full_gate', 'focused_gate',
            'guardrail_cases', 'baseline_probe', 'mutations',
            'mutation_method', 'independent_review', 'integration_note',
            'limitations'))),
        ENTROPY_JSON: tuple(sorted((
            'copyright', 'license', 'tracking_issue', 'base_commit',
            'reviewed_source_manifest_sha256', 'manifest_scope',
            'source_sha256', 'environment', 'full_sdk_suite', 'sdk_bounds',
            'sanitizer', 'retained_artifact_sha256', 'mutation_controls',
            'independent_review', 'dependency_preparation',
            'prior_full_attempt', 'limitations'))),
        SNAPSHOTS_JSON: tuple(sorted((
            'copyright', 'ctest', 'date', 'environment', 'focused',
            'frozen_upstream_tree', 'issue', 'license', 'limits',
            'main_baseline', 'original_source_controls', 'parent_commit',
            'parent_pr', 'publication', 'remaining', 'review', 'scope',
            'source_binding'))),
    }
    SAFETY_STANDALONE_LOG = (
        'e48a16753d24d7286f0e720d6dc1f2551393dffdd0f5c07dbbb24d46bb5c1d80')
    SAFETY_SDK_LOG = (
        '845977666e10200e57fd6e49416ff0110d7ac70074dacc6a542a2a9561421777')
    SAFETY_ATTEMPT_LOG = (
        '867507001f1f2629eae78b18f3e54f0f89a4f3b6519b2bf462a3397e30d31dcc')
    P6_GATE_LOG = (
        '83b5255545a6823709621f1aa3ec1724a28e745f2da49e6b5ed19aa3ed875ac2')
    ENCODER_GATE_LOG = (
        '5b669f3cfe2e07bf61a383416813ecf75ba233fb76eaefc4deb166e8a50003f2')
    ENTROPY_MANIFEST = (
        '02c3785dc187da23dd89164bb0fe3d78e72f7995e7ce43b7f195df80fbccca5e')
    ENTROPY_SDK_LOG = (
        '1f87b04712afdeeebcb0b01c86b5f4c1adb955f7319910daf7e7a4939dfde299')
    SNAPSHOTS_STANDALONE_LOG = (
        'a069691545fa91ebefa6fdd5267dd928dc4d0b877535ed8465be847df057e211')
    SNAPSHOTS_SDK_LOG = (
        '38193ac2ce2ddc3e7e4714182282cadfc1dec300b03a0703375eb9e26bd78926')
    SAFETY_SOURCE_PINS = {
        'CMakeLists.txt':
            '81484d1996de5a6ba52cc1f79a027c4a298c90fa80e54e9fe06a0359d5716df5',
        'ci/test_standalone_gate.py':
            'a0e69da29fa4b1a842012442a2e140db6ce065c750d9bece0b34e8177f0e5085',
        'include/hypercine/filmscan3.h':
            '054655a9377f4ce4359c5c50ebb508f635fa844c9e3d989b3c50681eb17004de',
        'src/core/encoder_backend_selection.cpp':
            '9fec166c924910fd57257bd051bd7d69c16b6c839c17b7a47d7d7ecdae77f5dc',
        'src/cpu/entropy_parallel.cpp':
            'b97eeee46c38c3872ab6b2c72a2b5787b72167452b46b05a12a8ee2b9240934c',
        'src/cpu/entropy_stages.cpp':
            'b344351c2f2f808f35d86d363c3dc5736920637d0236580f7115a2218de25232',
        'tests/CMakeLists.txt':
            '15bbdbb0551bd2c0fec456702451cca1ebf9e1b60349eab2c579b79816b5d5cb',
        'tests/test_public_header.cpp':
            '5ababc31e72d67637ed972199013acfa268586d5b3261d859681f8610d0652b6',
        'tools/p6_writer_parity.py':
            'b3a506dc2770510ae4f960932d24eee80d95d96654cf4f9e1cc6c0c2016ae629',
    }
    P6_SOURCE_PINS = {
        'CMakeLists.txt':
            'edda2b1c5254fbd5df724185d5e03058e2067347f3ff379b5429104297bffc67',
        'tests/test_filmscan3_4k_gate.py':
            '7fa5106000beb30c9c232fce2b4c6f6343317bc8796e99bb5a4079fc06f53571',
        'tools/p6_sdk_gap_gate.py':
            'ae39ab3a83f1c53c3a0b1a93080d0da27bb524bc7ac396ff281e8896561d8309',
        'tools/p6_writer_parity.py':
            'b3a506dc2770510ae4f960932d24eee80d95d96654cf4f9e1cc6c0c2016ae629',
    }
    OUTPUT_SOURCE_PINS = {
        'CMakeLists.txt':
            'edda2b1c5254fbd5df724185d5e03058e2067347f3ff379b5429104297bffc67',
        'tests/test_filmscan3_4k_gate.py':
            '7fa5106000beb30c9c232fce2b4c6f6343317bc8796e99bb5a4079fc06f53571',
        'tools/p6_sdk_gap_gate.py':
            'ae39ab3a83f1c53c3a0b1a93080d0da27bb524bc7ac396ff281e8896561d8309',
        'tools/p6_writer_parity.py':
            '44649d2f0259e9e4ef5b17ea041eb681827716be049edd8d7cfea79d1a0311a7',
    }
    ENCODER_SOURCE_PINS = {
        'include/hypercine/filmscan3.h':
            '054655a9377f4ce4359c5c50ebb508f635fa844c9e3d989b3c50681eb17004de',
        'src/core/encoder_backend_selection.cpp':
            '9fec166c924910fd57257bd051bd7d69c16b6c839c17b7a47d7d7ecdae77f5dc',
        'tests/test_encoder_ownership.cpp':
            '71e48650e8f7cd62de5ef166a1bfa298deea47db5b9afb579b8edeac07a56fcd',
    }
    ENTROPY_SOURCE_PINS = {
        'src/cpu/entropy_parallel.cpp':
            'b97eeee46c38c3872ab6b2c72a2b5787b72167452b46b05a12a8ee2b9240934c',
        'src/cpu/entropy_sdk_guard.h':
            '5d610e401fd0bdd0cdd46d2f73ad10e658052e6d338f2523b068860146fec785',
        'tests/CMakeLists.txt':
            '15bbdbb0551bd2c0fec456702451cca1ebf9e1b60349eab2c579b79816b5d5cb',
        'tests/test_entropy_sdk_bounds.cpp':
            '8d75a052e1ea1099bf7c620636311cb2c469147f963b196bef1bb4a81322957d',
    }
    SAFETY_ENVIRONMENT = {
        'system': 'Linux', 'architecture': 'x86_64',
        'compiler': 'GCC 14.2.0', 'configuration': 'Release',
        'python': '3.12.14', 'cmake': '3.31.6',
        'ffmpeg': '7.1.5-0+deb13u1', 'ffprobe': '7.1.5-0+deb13u1',
    }
    P6_ENVIRONMENT = {
        'system': 'Linux', 'architecture': 'x86_64', 'python': '3.12.14',
        'compiler': 'GCC 14.2.0', 'cmake': '3.31.6',
        'ffmpeg': '7.1.5-0+deb13u1',
    }
    OUTPUT_ENVIRONMENT = {
        'system': 'Linux', 'architecture': 'x86_64',
        'compiler': 'GCC 14.2.0', 'cmake_ctest': '3.31.6',
        'python': '3.12.14', 'ffmpeg_ffprobe': '7.1.5-0+deb13u1',
        'ctest_parallel_level': 2,
    }
    OUTPUT_CMAKE_OPTIONS = {
        'CMAKE_BUILD_TYPE': 'Release',
        'HYPERCINE_BUILD_STANDALONE': 'ON',
        'HYPERCINE_BUILD_UPSTREAM': 'OFF',
        'HYPERCINE_ENABLE_CUDA': 'OFF',
        'HYPERCINE_ENABLE_METAL': 'OFF',
        'HYPERCINE_ENABLE_VULKAN': 'OFF',
        'HYPERCINE_BUILD_TESTS': 'ON',
        'HYPERCINE_BUILD_BENCHMARKS': 'OFF',
        'HYPERCINE_REQUIRE_EXTERNAL_DECODE': 'ON',
        'CMAKE_EXPORT_COMPILE_COMMANDS': 'ON',
    }
    OUTPUT_NEW_GATES = (
        'filmscan3_cli_4k_ffmpeg_gate', 'filmscan3_output_safety',
        'filmscan3_output_transaction', 'p6_output_cli_integration',
        'p6_output_ownership_contract', 'p6_output_ownership_optimized',
    )
    ENCODER_ENVIRONMENT = {
        'system': 'Linux', 'architecture': 'x86_64',
        'compiler': 'GCC 14.2.0', 'configuration': 'Release',
        'python': '3.12.14', 'cmake': '3.31.6',
        'ffmpeg': '7.1.5-0+deb13u1',
    }
    ENTROPY_ENVIRONMENT = {
        'system': 'Linux', 'architecture': 'x86_64',
        'compiler': 'GCC 14.2.0', 'configuration': 'Release',
        'python': '3.12.14', 'cmake': '3.31.6',
        'ffmpeg': '7.1.5-0+deb13u1', 'CUDA': False,
    }
    SNAPSHOTS_ENVIRONMENT = {
        'architecture': 'x86_64', 'cmake': '3.31.6',
        'compiler': 'GCC 14.2.0', 'ffmpeg': '7.1.5-0+deb13u1',
        'ffprobe': '7.1.5-0+deb13u1', 'python': '3.12.14',
        'system': 'Linux',
    }
    SNAPSHOTS_LIMITS = {
        'artifact_bytes': 134217728,
        'ascii_component_characters': 255,
        'decimal_size_digits': 20,
        'index_bytes': 8388608,
        'metadata_bytes': 4194304,
        'overflow_probe_bytes': 1,
        'packet_bytes': 134217728,
        'read_request_bytes': 65536,
        'relative_path_components': 32,
    }
    SNAPSHOTS_NEGATIVE_NAMES = (
        'SnapshotIntegrity.test_same_length_packet_swap_after_index_is_rejected_before_parser',
        'SnapshotIntegrity.test_index_hash_then_parse_swap_cannot_authorize_replacement',
        'VerifierBoundaries.test_run_rejects_manifest_swap_before_json_parser',
        'VerifierBoundaries.test_run_rejects_trace_swap_before_any_packet_parser',
        'VerifierBoundaries.test_report_destination_created_during_run_is_preserved',
        'VerifierBoundaries.test_report_destination_symlink_race_preserves_target',
        'VerifierBoundaries.test_report_parent_replacement_cannot_redirect_publication',
        'VerifierBoundaries.test_report_parent_moved_into_corpus_is_rejected',
        'VerifierBoundaries.test_corpus_parent_replacement_invalidates_publication',
    )
    SAFETY_INCLUDED = [
        'encoder_move_ownership',
        'wavelet_cpu_bounds',
        'p6_output_ownership_contract',
        'p6_output_ownership_optimized',
        'filmscan3_output_safety',
        'filmscan3_output_transaction',
        'p6_output_cli_integration',
        'filmscan3_cli_4k_ffmpeg_gate',
        'filmscan3_geometry_external_decode',
    ]
    P6_FOCUSED_LOGS = {
        'ownership-normal.log':
            '50bc7e5e652ae48088a6efaa515c59e4db7c0c8fc4d523966a9bc2d69ff667b8',
        'ownership-optimized.log':
            'a8e5a78458ad97e99bd0def59db950a3bd416fc3c8f73e54d2b947b159e6255e',
        'trace-normal.log':
            '0ba231bf0463d6f48728d7dd3a090b3c740faa98ec9d63f85044ef25f699e82b',
        'trace-optimized.log':
            '8fc96ac30adc7d06c8be21e6ae7f5f8845d6489cdfeb4ca34d5c9f5b4b880bc8',
        'sdk-gap-import-compat.log':
            'bc5ea51cabe254fc55995b9cde3b23d64b3a731604adda8e93d0bb99e027c3bc',
        'windows-gate-import-compat.log':
            '3a905aace2e1cbc8da64ecd798002d2117c841640327ac68bf5f59551402f908',
        'real-cli-parity.log':
            'c98bcb80bc45af89dc565b342bb5862b19fc4c567399c5b3f1609d840da8f795',
        'old-source-negative-controls.log':
            'cb7769cf022f91f3bc009b20ad64c423693f4440ad64f4b15f1897d7841de4bf',
    }
    LINKS = {
        'docs/SAFETY_CONTINUATION_20261112.md': (
            'https://github.com/louis-0hrs/HyperCine/issues/364',
            'https://github.com/louis-0hrs/HyperCine/issues/367',
            'https://github.com/louis-0hrs/HyperCine/issues/371',
            'https://github.com/louis-0hrs/HyperCine/issues/372',
            'OUTPUT_OWNERSHIP_367.md',
            'validation/P6_BOUNDED_READS_20261112.json',
            'ENCODER_SESSION_OWNERSHIP.md',
            'SDK_ENTROPY_BOUNDS_ISSUE372.md',
            'validation/SAFETY_CONTINUATION_20261112.json',
        ),
        'docs/FUNDAMENTAL_SAFETY_FOLLOWUP_20261112.md': (
            'https://github.com/louis-0hrs/HyperCine/issues/364',
            'https://github.com/louis-0hrs/HyperCine/issues/367',
            'SAFETY_CONTINUATION_20261112.md',
            'OUTPUT_OWNERSHIP_367.md',
            'validation/OUTPUT_OWNERSHIP_367_20261112.json',
            'validation/INTEGRATION370_LINUX_20261112.json',
        ),
        'docs/OUTPUT_OWNERSHIP_367.md': (
            'https://github.com/louis-0hrs/HyperCine/issues/367',
            'https://github.com/louis-0hrs/HyperCine/issues/364',
            'validation/P6_BOUNDED_READS_20261112.json',
            'https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info',
            'https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info',
        ),
        'docs/ENCODER_SESSION_OWNERSHIP.md': (
            'validation/ENCODER_OWNERSHIP_371_20261112.json',
            'validation/ENCODER_OWNERSHIP_371_20261212.json',
            'https://github.com/louis-0hrs/HyperCine/pull/510#issuecomment-7661372465',
        ),
        'docs/SDK_ENTROPY_BOUNDS_ISSUE372.md': (
            'validation/SDK_ENTROPY_BOUNDS_372_20261112.json',
        ),
        'docs/SDK_EVIDENCE_SNAPSHOTS_374.md': (
            'https://github.com/louis-0hrs/HyperCine/issues/374',
            'https://github.com/louis-0hrs/HyperCine/issues/364',
            'https://github.com/louis-0hrs/HyperCine/pull/373',
            'validation/SDK_EVIDENCE_SNAPSHOTS_374_20261112.json',
        ),
    }
    PREFIX = 'Safety continuation content'

    @classmethod
    def check_safety_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        safety = documents[cls.SAFETY_JSON]
        require(safety.get('copyright') == cls.COPYRIGHT,
                'safety copyright drift')
        require(safety.get('license') == cls.LICENSE, 'safety license drift')
        issues = safety.get('tracking_issues')
        require(isinstance(issues, list)
                and all(type(item) is int for item in issues)
                and issues == [364, 367, 371, 372],
                'safety tracking issues drift')
        require(safety.get('main_base') == cls.MAIN_BASE,
                'safety main base drift')
        require(safety.get('integration_base') == cls.INTEGRATION_BASE,
                'safety integration base drift')
        require(safety.get('focused_local_commits') == cls.FOCUSED_COMMITS,
                'safety focused commits drift')
        require(safety.get('frozen_upstream_tree')
                == cls.FROZEN_UPSTREAM_TREE,
                'safety frozen upstream drift')
        sources = safety.get('source_sha256')
        cls.require_hashes(sources, 'safety source')
        require_int(len(sources), 56, 'safety source count drift')
        for relative, digest in cls.SAFETY_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'safety source pin drift: ' + relative)
        require(safety.get('environment') == cls.SAFETY_ENVIRONMENT,
                'safety environment drift')
        require(str(safety.get('source_binding')).startswith(
            'All 56 changed implementation/build/test inputs relative to main '
            'were fingerprinted before and after'),
            'safety source binding drift')
        gate = safety.get('standalone_full_gate')
        require(isinstance(gate, dict), 'safety standalone gate type drift')
        require(gate.get('status') == 'PASS',
                'safety standalone status drift')
        require_int(gate.get('registered'), 137, 'safety standalone registered')
        require_int(gate.get('passed'), 137, 'safety standalone passed')
        require_int(gate.get('failed'), 0, 'safety standalone failed')
        require_int(gate.get('errors'), 0, 'safety standalone errors')
        require_int(gate.get('skipped'), 0, 'safety standalone skipped')
        require(gate.get('ctest_seconds') == 387.97,
                'safety standalone seconds drift')
        require(gate.get('external_decode_required') is True,
                'safety standalone external decode drift')
        require(gate.get('source_unchanged') is True,
                'safety standalone source unchanged drift')
        require_int(gate.get('fingerprints_verified'), 56,
                    'safety standalone fingerprints drift')
        require(gate.get('log_sha256') == cls.SAFETY_STANDALONE_LOG,
                'safety standalone log drift')
        require(gate.get('command')
                == 'python3 ci/run_standalone.py --build-dir build-standalone '
                   '--system Linux --machine x86_64',
                'safety standalone command drift')
        require_int(gate.get('required_inventory_names'), 95,
                    'safety standalone inventory drift')
        require(gate.get('observed_included_tests') == cls.SAFETY_INCLUDED,
                'safety standalone included tests drift')
        sdk = safety.get('sdk_full_suite')
        require(isinstance(sdk, dict), 'safety sdk gate type drift')
        require(sdk.get('status') == 'EXECUTED_WITH_BLOCKED_REFERENCE_ORACLE',
                'safety sdk status drift')
        require_int(sdk.get('registered'), 67, 'safety sdk registered')
        require_int(sdk.get('completed'), 67, 'safety sdk completed')
        require_int(sdk.get('passed'), 66, 'safety sdk passed')
        require_int(sdk.get('failed'), 0, 'safety sdk failed')
        require_int(sdk.get('errors'), 0, 'safety sdk errors')
        require_int(sdk.get('skipped'), 1, 'safety sdk skipped')
        require_int(sdk.get('ctest_exit_code'), 0, 'safety sdk exit drift')
        require(sdk.get('strict_all_pass_acceptance') is False,
                'safety sdk strict acceptance drift')
        require(sdk.get('ctest_seconds') == 64.32,
                'safety sdk seconds drift')
        require(sdk.get('source_unchanged') is True,
                'safety sdk source unchanged drift')
        require_int(sdk.get('fingerprints_verified'), 56,
                    'safety sdk fingerprints drift')
        require(sdk.get('log_sha256') == cls.SAFETY_SDK_LOG,
                'safety sdk log drift')
        require(sdk.get('command')
                == 'ctest --test-dir build-sdk -C Release '
                   '--output-on-failure --no-tests=error',
                'safety sdk command drift')
        require(sdk.get('skipped_test') == 'ffmpeg_oracle_qualification',
                'safety sdk skipped test drift')
        require(sdk.get('reason')
                == 'Installed decoder 7.1.5-0+deb13u1 is not on the unchanged '
                   'measured list (n8.0, 9.0.2).',
                'safety sdk reason drift')
        require(sdk.get('bounds_test')
                == 'entropy_sdk_bounds passed with 133 negative controls and '
                   '69 positive comparisons.',
                'safety sdk bounds drift')
        require('CMAKE_PREFIX_PATH' in str(sdk.get('dependency_context'))
                and 'focused #372 receipt' in str(
                    sdk.get('dependency_context')),
                'safety sdk dependency context drift')
        review = safety.get('integration_review')
        require(isinstance(review, dict), 'safety review type drift')
        require(review.get('status')
                == 'No remaining concrete integration blocker',
                'safety review status drift')
        require_int(review.get('sdk_files_exact_from_focus'), 15,
                    'safety review sdk files drift')
        common = review.get('common_changes_reviewed')
        require(isinstance(common, list) and len(common) == 4
                and str(common[0]).startswith('Union of CMake registrations'),
                'safety review common changes drift')
        require(review.get('post_sdk_manifests_identical') is True,
                'safety review manifests drift')
        initial = review.get('initial_component_review')
        require(isinstance(initial, dict)
                and initial.get('exclusive_paths_exact')
                == {'output': 21, 'ownership': 6}
                and 'not final identical-file counts' in str(
                    initial.get('phase')),
                'safety review initial components drift')
        final = review.get('final_exclusive_component_comparison')
        require(isinstance(final, dict), 'safety review final type drift')
        require(final.get('output') == {
            'identical': 20, 'total': 21, 'intentional_differences': [
                'docs/FUNDAMENTAL_SAFETY_FOLLOWUP_20261112.md: '
                'continuation pointer preserves historical results']},
            'safety review output comparison drift')
        require(final.get('ownership') == {
            'identical': 5, 'total': 6, 'intentional_differences': [
                'tests/test_encoder_ownership.cpp: combined move/geometry '
                'regression']},
            'safety review ownership comparison drift')
        require(final.get('sdk') == {
            'identical': 17, 'total': 17, 'intentional_differences': []},
            'safety review sdk comparison drift')
        regressions = safety.get('integration_regressions')
        require(isinstance(regressions, dict)
                and sorted(regressions)
                == ['move_and_geometry', 'reset_copy_migration']
                and str(regressions.get('move_and_geometry')).startswith(
                    'Move construction with changed live width')
                and str(regressions.get('reset_copy_migration')).startswith(
                    'The first combined build exposed'),
                'safety integration regressions drift')
        attempt = safety.get('initial_sdk_environment_attempt')
        require(isinstance(attempt, dict),
                'safety initial attempt type drift')
        require_int(attempt.get('registered'), 67,
                    'safety attempt registered')
        require_int(attempt.get('failed'), 2, 'safety attempt failed')
        require_int(attempt.get('errors'), 0, 'safety attempt errors')
        require_int(attempt.get('skipped'), 1, 'safety attempt skipped')
        require(attempt.get('ctest_seconds') == 66.87,
                'safety attempt seconds drift')
        require(attempt.get('log_sha256') == cls.SAFETY_ATTEMPT_LOG,
                'safety attempt log drift')
        require(attempt.get('failed_tests') == [
            'upstream_off_configure_contract',
            'cpu_isa_include_boundary_contract'],
            'safety attempt failed tests drift')
        require(str(attempt.get('resolution')).startswith(
            'Propagated the real local uuid development prefix'),
            'safety attempt resolution drift')
        require(safety.get('focused_receipts') == [
            'OUTPUT_OWNERSHIP_367_20261112.json',
            'P6_BOUNDED_READS_20261112.json',
            'ENCODER_OWNERSHIP_371_20261112.json',
            'SDK_ENTROPY_BOUNDS_372_20261112.json'],
            'safety focused receipts drift')
        require(safety.get('timing_context')
                == 'Concurrent local qualification; durations are not '
                   'performance or regression benchmarks.',
                'safety timing context drift')
        require(safety.get('publication') == {
            'state': 'LOCAL_PREPARED',
            'remote_code_push_attempted_in_continuation': False,
            'reason': 'Earlier automatic approval review rejected publication '
                      'of the exact output-safety payload for lack of '
                      'explicit authorization. No alternate transport, main '
                      'merge, release or paid CI dispatch was used.'},
            'safety publication drift')
        remaining = safety.get('remaining_acceptance')
        require(isinstance(remaining, list) and len(remaining) == 5
                and remaining[0] == 'Measured FFmpeg reference-oracle build '
                   'and pinned-output gate',
                'safety remaining acceptance drift')
        require('#361/#370' in str(safety.get('excluded_lineage')),
                'safety excluded lineage drift')
        require(safety.get('coverage_note')
                == 'Focused and combined test counts overlap; do not add them '
                   'as unique tests. No claim of an exhaustive security '
                   'certification.',
                'safety coverage note drift')

    @classmethod
    def check_p6_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        p6 = documents[cls.P6_JSON]
        require(p6.get('copyright') == cls.COPYRIGHT, 'p6 copyright drift')
        require(p6.get('license') == cls.LICENSE, 'p6 license drift')
        require_int(p6.get('tracking_issue'), 367, 'p6 tracking issue drift')
        require(p6.get('base_commit')
                == '373d836474ad535143ee21360242e714a50e5d3a',
                'p6 base commit drift')
        sources = p6.get('source_sha256')
        cls.require_hashes(sources, 'p6 source')
        require_int(len(sources), 19, 'p6 source count drift')
        for relative, digest in cls.P6_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'p6 source pin drift: ' + relative)
        require(p6.get('scope')
                == 'Bounded P6 reads after output-ownership correction; no '
                   'Oracle source change',
                'p6 scope drift')
        require(p6.get('environment') == cls.P6_ENVIRONMENT,
                'p6 environment drift')
        gate = p6.get('full_gate')
        require(isinstance(gate, dict), 'p6 full gate type drift')
        require_int(gate.get('registered'), 133, 'p6 gate registered')
        require_int(gate.get('passed'), 133, 'p6 gate passed')
        require_int(gate.get('failed'), 0, 'p6 gate failed')
        require_int(gate.get('errors'), 0, 'p6 gate errors')
        require_int(gate.get('skipped'), 0, 'p6 gate skipped')
        require(gate.get('ctest_seconds') == 367.94, 'p6 gate seconds drift')
        require(gate.get('external_decode_required') is True,
                'p6 gate external decode drift')
        require(gate.get('source_unchanged') is True,
                'p6 gate source unchanged drift')
        require_int(gate.get('fingerprints_verified'), 19,
                    'p6 gate fingerprints drift')
        require(gate.get('log_sha256') == cls.P6_GATE_LOG,
                'p6 gate log drift')
        require(gate.get('command')
                == 'python3 ci/run_standalone.py --build-dir build --system '
                   'Linux --machine x86_64',
                'p6 gate command drift')
        require(gate.get('timing_context')
                == 'Concurrent local qualification and builds; not a '
                   'throughput benchmark',
                'p6 gate timing drift')
        require(p6.get('focused_cases') == {
            'ownership_normal': 43,
            'ownership_python_optimized': 43,
            'trace_normal': 9,
            'trace_python_optimized': 9,
            'sdk_gap_import_compatibility': 26,
            'windows_gate_import_contract_on_linux': 6,
            'real_cli_p6_integration': 'PASS',
        }, 'p6 focused cases drift')
        require(p6.get('tool_limits_bytes') == {
            'bgra_frame': 33177600,
            'packet': 134217728,
            'transfer_index': 8388608,
            'manifest': 4194304,
            'trace': 4194304,
        }, 'p6 tool limits drift')
        logs = p6.get('focused_log_sha256')
        cls.require_hashes(logs, 'p6 focused log')
        require(logs == cls.P6_FOCUSED_LOGS, 'p6 focused log pins drift')
        controls = p6.get('negative_controls')
        require(isinstance(controls, list) and len(controls) == 3,
                'p6 negative controls drift')
        require([(row.get('function'), row.get('status'))
                 for row in controls]
                == [('_verified_bytes', 'OLD_SOURCE_REJECTED'),
                    ('load_transfer_index', 'OLD_SOURCE_REJECTED'),
                    ('require_pinned', 'OLD_SOURCE_REJECTED')],
                'p6 negative control rows drift')
        require(all(row.get('baseline')
                    == '373d836474ad535143ee21360242e714a50e5d3a'
                    for row in controls),
                'p6 negative control baselines drift')
        require([row.get('expected_failure') for row in controls]
                == ['AssertionError: unbounded payload read',
                    'AssertionError: unbounded payload read',
                    'AssertionError: 116 != 17'],
                'p6 negative control failures drift')
        limits = p6.get('limits')
        require(isinstance(limits, list) and len(limits) == 5
                and limits[0] == 'Synthetic small-file growth/EOF controls; '
                   'no memory-exhaustion experiment.',
                'p6 limits drift')

    @classmethod
    def check_output_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        output = documents[cls.OUTPUT_JSON]
        require(output.get('copyright') == cls.COPYRIGHT,
                'output copyright drift')
        require(output.get('license') == cls.LICENSE, 'output license drift')
        require_int(output.get('schema_version'), 1,
                    'output schema version drift')
        require_int(output.get('issue'), 367, 'output issue drift')
        require(output.get('execution_date') == '2026-11-12',
                'output date drift')
        require(output.get('status')
                == 'LINUX_STANDALONE_PASS_NATIVE_ACCEPTANCE_PENDING',
                'output status drift')
        binding = output.get('source_binding')
        require(isinstance(binding, dict), 'output binding type drift')
        require(binding.get('base_commit') == cls.MAIN_BASE,
                'output base commit drift')
        require(str(binding.get('scope')).startswith(
            'Working-tree implementation/test/build bytes'),
            'output binding scope drift')
        sources = binding.get('sha256')
        cls.require_hashes(sources, 'output source')
        require_int(len(sources), 19, 'output source count drift')
        for relative, digest in cls.OUTPUT_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'output source pin drift: ' + relative)
        require(binding.get('post_run_fingerprints_verified') is True,
                'output post-run fingerprints drift')
        require(output.get('environment') == cls.OUTPUT_ENVIRONMENT,
                'output environment drift')
        require(output.get('cmake_options') == cls.OUTPUT_CMAKE_OPTIONS,
                'output cmake options drift')
        full = output.get('full_ctest')
        require(isinstance(full, dict), 'output full ctest type drift')
        for key in ('registered', 'completed', 'passed'):
            require_int(full.get(key), 133, 'output full ctest ' + key)
        for key in ('failed', 'errors', 'skipped'):
            require_int(full.get(key), 0, 'output full ctest ' + key)
        require(full.get('wall_seconds') == 195.45,
                'output full ctest seconds drift')
        require(full.get('unique_registration_matches_completed') is True,
                'output full ctest unique drift')
        require(full.get('all_test_status_run') is True,
                'output full ctest status drift')
        names = full.get('test_names')
        require(isinstance(names, list) and len(names) == 133
                and len(set(names)) == 133 and names == sorted(names)
                and names[0] == 'cpu_isa_selection'
                and names[-1] == 'windows_sdk_corpus_contract'
                and 'filmscan3_output_safety' in names
                and 'p6_output_ownership_optimized' in names
                and 'standalone_windows_oracle_replay' in names,
                'output full ctest names drift')
        gates = output.get('new_gates')
        require(isinstance(gates, dict)
                and tuple(sorted(gates)) == cls.OUTPUT_NEW_GATES,
                'output new gates drift')
        for name in cls.OUTPUT_NEW_GATES:
            require(isinstance(gates.get(name), dict)
                    and gates[name].get('status') == 'PASS',
                    'output new gate status drift: ' + name)
        require(gates['filmscan3_output_transaction'].get('scenarios') == 6,
                'output transaction scenarios drift')
        require(gates['p6_output_ownership_contract'].get('unit_cases') == 26
                and gates['p6_output_ownership_optimized'].get('unit_cases')
                == 26,
                'output ownership cases drift')
        cli = output.get('additional_cli')
        require(isinstance(cli, dict)
                and cli.get('normal') == 19 and cli.get('optimized') == 19
                and cli.get('all_passed') is True and cli.get('skipped') == 0
                and str(cli.get('reason_for_complete_normal_log')).startswith(
                    'CTest JUnit truncates verbose successful output'),
                'output additional cli drift')
        evidence = output.get('discriminating_evidence')
        require(isinstance(evidence, dict) and len(evidence) == 7
                and '3840x2160 CPU CLI' in str(evidence.get('actual_4k_cli')),
                'output discriminating evidence drift')
        sanitized = output.get('sanitized_log_sha256')
        cls.require_hashes(sanitized, 'output sanitized log')
        require_int(len(sanitized), 3, 'output sanitized log count drift')
        require(output.get('upstream')
                == {'tree': cls.FROZEN_UPSTREAM_TREE, 'modified': False},
                'output upstream drift')
        require(str(output.get('review')).startswith(
            'Independent source review accepted scoped correction'),
            'output review drift')
        not_run = output.get('not_run_or_not_claimed')
        require(isinstance(not_run, list) and len(not_run) == 9
                and 'Hosted GitHub Actions acceptance' in not_run,
                'output not run drift')
        notes = output.get('notes')
        require(isinstance(notes, list) and len(notes) == 3
                and notes[0].startswith('The133 CTests include overlapping')
                and 'PR370' in notes[2],
                'output notes drift')

    @classmethod
    def check_encoder_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        encoder = documents[cls.ENCODER_JSON]
        require(encoder.get('copyright') == cls.COPYRIGHT,
                'encoder copyright drift')
        require(encoder.get('license') == cls.LICENSE,
                'encoder license drift')
        require_int(encoder.get('tracking_issue'), 371,
                    'encoder tracking issue drift')
        require(encoder.get('base_commit') == cls.MAIN_BASE,
                'encoder base commit drift')
        sources = encoder.get('source_sha256')
        cls.require_hashes(sources, 'encoder source')
        require_int(len(sources), 9, 'encoder source count drift')
        for relative, digest in cls.ENCODER_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'encoder source pin drift: ' + relative)
        require(encoder.get('environment') == cls.ENCODER_ENVIRONMENT,
                'encoder environment drift')
        gate = encoder.get('full_gate')
        require(isinstance(gate, dict), 'encoder full gate type drift')
        require_int(gate.get('registered'), 128, 'encoder gate registered')
        require_int(gate.get('passed'), 128, 'encoder gate passed')
        require_int(gate.get('failed'), 0, 'encoder gate failed')
        require_int(gate.get('errors'), 0, 'encoder gate errors')
        require_int(gate.get('skipped'), 0, 'encoder gate skipped')
        require(gate.get('ctest_seconds') == 355.83,
                'encoder gate seconds drift')
        require(gate.get('external_decode_required') is True,
                'encoder gate external decode drift')
        require(gate.get('source_unchanged') is True,
                'encoder gate source unchanged drift')
        require_int(gate.get('fingerprints_verified'), 9,
                    'encoder gate fingerprints drift')
        require(gate.get('log_sha256') == cls.ENCODER_GATE_LOG,
                'encoder gate log drift')
        require(gate.get('command')
                == 'python3 ci/run_standalone.py --build-dir build --system '
                   'Linux --machine x86_64',
                'encoder gate command drift')
        require(gate.get('timing_context')
                == 'Concurrent local qualification and builds; not a '
                   'throughput benchmark',
                'encoder gate timing drift')
        require(encoder.get('focused_gate') == 'encoder_move_ownership',
                'encoder focused gate drift')
        require_int(encoder.get('guardrail_cases'), 31,
                    'encoder guardrail cases drift')
        probe = encoder.get('baseline_probe')
        require(isinstance(probe, dict)
                and probe.get('name') == 'review_encoder_copy_probe'
                and probe.get('exit_code') == 0
                and probe.get('status') == 'REPRODUCED'
                and probe.get('compile_time_checks') == [
                    'FilmScan3Encoder is copy constructible',
                    'FilmScan3Encoder is copy assignable',
                    'detail::EncoderSession is copy constructible',
                    'detail::EncoderSession is move constructible']
                and probe.get('observed_stdout') == [
                    'copied_encoders_same_tombstone=1',
                    'moved_target_geometry=128x24 frame=2',
                    'moved_source_geometry=1920x1080 frame=2 hashing=0',
                    'moved_session_source_selection_valid=1 '
                    'config_width=128 geometry_width=1920']
                and probe.get('raw_log') == {
                    'retained': False,
                    'note': 'Observed tool output only; raw log not retained.'},
                'encoder baseline probe drift')
        mutations = encoder.get('mutations')
        require(isinstance(mutations, list) and len(mutations) == 3,
                'encoder mutations drift')
        require([row.get('name') for row in mutations]
                == ['source_still_active', 'diagnostic_identity_reset',
                    'stale_selection_status'],
                'encoder mutation names drift')
        require([row.get('exit_code') for row in mutations] == [1, 1, 1],
                'encoder mutation exit drift')
        require([row.get('file') for row in mutations]
                == ['src/core/filmscan3_encoder.cpp',
                    'src/core/filmscan3_encoder.cpp',
                    'src/core/encoder_backend_selection.cpp'],
                'encoder mutation files drift')
        require([row.get('replace') for row in mutations] == [
            {'before': 'other.active_ = false;',
             'after': 'other.active_ = true;'},
            {'before': 'hash_session_ = other.hash_session_;',
             'after': 'hash_session_ = 0;'},
            {'before': 'other.selection_ = BackendSelection{};',
             'after': '(void)0;'}],
            'encoder mutation replacements drift')
        require([row.get('expected_failure') for row in mutations] == [
            'move left the source active',
            'move construction minted or duplicated a diagnostic sequence',
            'moved-from session still claims a selected backend'],
            'encoder mutation failures drift')
        require(all(str(row.get('expected_failure')) in str(
                        row.get('observed_stderr'))
                    for row in mutations),
                'encoder mutation bodies drift')
        method = encoder.get('mutation_method')
        require(isinstance(method, dict)
                and method.get('compile_exit_codes') == [0, 0, 0]
                and method.get('link_exit_codes') == [0, 0, 0]
                and str(method.get('description')).startswith(
                    'For each mutation, compiled the changed actual C++'),
                'encoder mutation method drift')
        independent = encoder.get('independent_review')
        require(isinstance(independent, dict)
                and independent.get('status') == 'No functional blockers found'
                and isinstance(independent.get('scope'), list)
                and len(independent['scope']) == 5,
                'encoder independent review drift')
        require(encoder.get('integration_note')
                == '#365 stores pinned geometry inside BoundFrontend behind '
                   'frontend_. Transfer preserves it; integration must retain '
                   'BindFrontend, inactive guards and the successful '
                   'lazy-binding commit.',
                'encoder integration note drift')
        limitations = encoder.get('limitations')
        require(isinstance(limitations, list) and len(limitations) == 4,
                'encoder limitations drift')

    @classmethod
    def check_entropy_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        entropy = documents[cls.ENTROPY_JSON]
        require(entropy.get('copyright') == cls.COPYRIGHT,
                'entropy copyright drift')
        require(entropy.get('license') == cls.LICENSE,
                'entropy license drift')
        require_int(entropy.get('tracking_issue'), 372,
                    'entropy tracking issue drift')
        require(entropy.get('base_commit') == cls.MAIN_BASE,
                'entropy base commit drift')
        require(entropy.get('reviewed_source_manifest_sha256')
                == cls.ENTROPY_MANIFEST,
                'entropy manifest pin drift')
        require(str(entropy.get('manifest_scope')).startswith(
            '16 implementation/build/test/document files'),
            'entropy manifest scope drift')
        sources = entropy.get('source_sha256')
        cls.require_hashes(sources, 'entropy source')
        require_int(len(sources), 15, 'entropy source count drift')
        for relative, digest in cls.ENTROPY_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'entropy source pin drift: ' + relative)
        require(entropy.get('environment') == cls.ENTROPY_ENVIRONMENT,
                'entropy environment drift')
        sdk = entropy.get('full_sdk_suite')
        require(isinstance(sdk, dict), 'entropy sdk suite type drift')
        require(sdk.get('status') == 'EXECUTED_WITH_BLOCKED_REFERENCE_ORACLE',
                'entropy sdk status drift')
        require_int(sdk.get('registered'), 62, 'entropy sdk registered')
        require_int(sdk.get('completed'), 62, 'entropy sdk completed')
        require_int(sdk.get('passed'), 61, 'entropy sdk passed')
        require_int(sdk.get('failed'), 0, 'entropy sdk failed')
        require_int(sdk.get('errors'), 0, 'entropy sdk errors')
        require_int(sdk.get('skipped'), 1, 'entropy sdk skipped')
        require(sdk.get('skipped_tests') == ['ffmpeg_oracle_qualification'],
                'entropy sdk skipped tests drift')
        require_int(sdk.get('ctest_exit_code'), 0, 'entropy sdk exit drift')
        require(sdk.get('strict_all_pass_acceptance') is False,
                'entropy sdk strict acceptance drift')
        require(sdk.get('ctest_seconds') == 60.27,
                'entropy sdk seconds drift')
        require(sdk.get('log_sha256') == cls.ENTROPY_SDK_LOG,
                'entropy sdk log drift')
        require(sdk.get('source_unchanged') is True,
                'entropy sdk source unchanged drift')
        require_int(sdk.get('fingerprints_verified'), 15,
                    'entropy sdk fingerprints drift')
        require(sdk.get('command')
                == 'ctest --test-dir build-sdk-bounds -C Release '
                   '--output-on-failure --no-tests=error',
                'entropy sdk command drift')
        require('n8.0, 9.0.2' in str(sdk.get('reason')),
                'entropy sdk reason drift')
        require(str(sdk.get('next_step')).startswith(
            'Use an already qualified decoder build'),
            'entropy sdk next step drift')
        bounds = entropy.get('sdk_bounds')
        require(isinstance(bounds, dict)
                and bounds.get('ctest') == 'entropy_sdk_bounds'
                and bounds.get('status') == 'PASS'
                and type(bounds.get('negative_controls')) is int
                and bounds.get('negative_controls') == 133
                and type(bounds.get('positive_comparisons')) is int
                and bounds.get('positive_comparisons') == 69,
                'entropy bounds drift')
        sanitizer = entropy.get('sanitizer')
        require(isinstance(sanitizer, dict)
                and sanitizer.get('status') == 'PASS'
                and sanitizer.get('negative_controls') == 133
                and sanitizer.get('positive_comparisons') == 69
                and sanitizer.get('exit_code') == 0
                and sanitizer.get('raw_log_retained') is False
                and isinstance(sanitizer.get('compiler_flags'), list)
                and len(sanitizer['compiler_flags']) == 8
                and isinstance(sanitizer.get('translation_units'), list)
                and len(sanitizer['translation_units']) == 3
                and isinstance(sanitizer.get('linked_dependencies'), list)
                and len(sanitizer['linked_dependencies']) == 4
                and sanitizer.get('ASAN_OPTIONS')
                == 'detect_leaks=0:halt_on_error=1'
                and sanitizer.get('UBSAN_OPTIONS') == 'halt_on_error=1'
                and str(sanitizer.get('scope')).startswith(
                    'Actual wrapper and test instrumentation only'),
                'entropy sanitizer drift')
        retained = entropy.get('retained_artifact_sha256')
        cls.require_hashes(retained, 'entropy retained artifact')
        require(retained == {
            'test_entropy_sdk_bounds_asan':
                '12c27c02b3403112eb80ac721ed92127fdd1c4ebbb89702340124761dae1da93',
            'libCFHDCodec.a':
                'd72b2ba804871e57ca9fe080c91848833f687e8ea1e87fa8c79670131b764791',
        }, 'entropy retained artifact pins drift')
        controls = entropy.get('mutation_controls')
        require(isinstance(controls, list) and len(controls) == 2
                and [row.get('name') for row in controls]
                == ['Relax exact valuebook extent',
                    'Convert before Refresh preflight']
                and all(row.get('observed_exit_code') == 1
                        for row in controls),
                'entropy mutation controls drift')
        independent = entropy.get('independent_review')
        require(isinstance(independent, dict)
                and independent.get('status')
                == 'No remaining functional blockers in scoped '
                   'wrapper/Refresh changes'
                and isinstance(independent.get('review_corrections'), list)
                and len(independent['review_corrections']) == 4,
                'entropy independent review drift')
        dependency = entropy.get('dependency_preparation')
        require(isinstance(dependency, dict)
                and dependency.get('header_sha256')
                == 'd9319bc9b66c1e34137356b67b03ad41b44b0f8f12a284b47484086aee49f499'
                and dependency.get('runtime_sha256')
                == '632fd43a9d8d6f3496833b7e62e7840f397163373dddf8b8eb0b2b7f36593117'
                and 'util-linux' in str(dependency.get('header_source')),
                'entropy dependency preparation drift')
        prior = entropy.get('prior_full_attempt')
        require(isinstance(prior, dict)
                and prior.get('failed') == 2
                and prior.get('skipped') == 1
                and prior.get('ctest_seconds') == 69.26
                and prior.get('log_sha256')
                == 'ebb17fdb07b0026af892f52451a69b47c7a4b812021711327ea270157bc01e5b'
                and prior.get('failed_tests') == [
                    'upstream_off_configure_contract',
                    'cpu_isa_include_boundary_contract']
                and str(prior.get('cause')).startswith(
                    'Nested CMake processes did not inherit')
                and prior.get('oracle_skip')
                == 'Unchanged and still blocked in final run.',
                'entropy prior attempt drift')
        limitations = entropy.get('limitations')
        require(isinstance(limitations, list) and len(limitations) == 6
                and limitations[5] == 'CTest exit 0 with one explicit skip '
                   'is not an all-pass acceptance.',
                'entropy limitations drift')

    @classmethod
    def check_snapshots_receipt(cls, documents):
        require = cls.require
        snapshots = documents[cls.SNAPSHOTS_JSON]
        require(snapshots.get('copyright') == cls.COPYRIGHT,
                'snapshots copyright drift')
        require(snapshots.get('license')
                == 'MIT OR Apache-2.0; see LICENSE-MIT and LICENSE-APACHE.',
                'snapshots license drift')
        require_int_key = snapshots.get('issue')
        require(type(require_int_key) is int and require_int_key == 374,
                'snapshots issue drift')
        require(snapshots.get('date') == '2026-11-12',
                'snapshots date drift')
        require(snapshots.get('frozen_upstream_tree')
                == cls.FROZEN_UPSTREAM_TREE,
                'snapshots frozen upstream drift')
        require(snapshots.get('main_baseline') == cls.MAIN_BASE,
                'snapshots main baseline drift')
        require(snapshots.get('parent_commit')
                == 'd44528aa49f650c50276710319067f8a7d6381f3',
                'snapshots parent commit drift')
        require(snapshots.get('parent_pr')
                == 'https://github.com/louis-0hrs/HyperCine/pull/373',
                'snapshots parent pr drift')
        require(snapshots.get('scope')
                == 'Bounded, hash-bound Windows SDK evidence observations '
                   'and no-clobber report publication.',
                'snapshots scope drift')
        require(snapshots.get('environment') == cls.SNAPSHOTS_ENVIRONMENT,
                'snapshots environment drift')
        ctest = snapshots.get('ctest')
        require(isinstance(ctest, dict), 'snapshots ctest type drift')
        require(ctest.get('added_registrations')
                == ['windows_sdk_snapshot_contract',
                    'windows_sdk_snapshot_optimized']
                and ctest.get('removed_registrations') == [],
                'snapshots registrations drift')
        require(ctest.get('configuration') == {
            'build_type': 'Release', 'cuda': False, 'metal': False,
            'sdk_build_upstream': True,
            'sdk_require_external_decode': False,
            'standalone_require_external_decode': True,
            'standalone_upstream': False, 'vulkan': False},
            'snapshots configuration drift')
        require(ctest.get('timing_scope')
                == 'Concurrent local qualification; not a throughput '
                   'benchmark.',
                'snapshots timing scope drift')
        standalone = ctest.get('standalone')
        require(isinstance(standalone, dict)
                and standalone.get('registered') == 139
                and standalone.get('completed') == 139
                and standalone.get('passed_tests') == 139
                and standalone.get('failed') == 0
                and standalone.get('errors') == 0
                and standalone.get('skipped') == 0
                and standalone.get('skipped_names') == []
                and standalone.get('ctest_exit_code') == 0
                and standalone.get('ctest_seconds') == 375.28
                and standalone.get('inventory_matches') is True
                and standalone.get('source_unchanged') is True
                and standalone.get('strict_no_skip_acceptance') is True
                and standalone.get('log_sha256')
                == cls.SNAPSHOTS_STANDALONE_LOG,
                'snapshots standalone ctest drift')
        sdk = ctest.get('sdk_enabled')
        require(isinstance(sdk, dict)
                and sdk.get('registered') == 69
                and sdk.get('completed') == 69
                and sdk.get('passed_tests') == 68
                and sdk.get('failed') == 0
                and sdk.get('errors') == 0
                and sdk.get('skipped') == 1
                and sdk.get('skipped_names') == ['ffmpeg_oracle_qualification']
                and sdk.get('ctest_exit_code') == 0
                and sdk.get('ctest_seconds') == 82.46
                and sdk.get('inventory_matches') is True
                and sdk.get('source_unchanged') is True
                and sdk.get('strict_no_skip_acceptance') is False
                and sdk.get('log_sha256') == cls.SNAPSHOTS_SDK_LOG
                and '7.1.5-0+deb13u1' in str(
                    sdk.get('blocked_oracle_reason'))
                and 'n8.0, 9.0.2' in str(
                    sdk.get('blocked_oracle_reason')),
                'snapshots sdk ctest drift')
        focused = snapshots.get('focused')
        require(isinstance(focused, dict), 'snapshots focused type drift')
        require(focused.get('agent_evidence_sha256')
                == 'a49fc8f0a22b436e640bc354f5bde0f2bfa57bc1951e65513a616ec7c42bf906',
                'snapshots focused agent evidence drift')
        require(focused.get('duplicate_test_method_names') is False,
                'snapshots duplicate test methods drift')
        guards = focused.get('ci_inventory_guards')
        require(isinstance(guards, dict)
                and guards.get('normal_passed') == 35
                and guards.get('optimized_passed') == 35
                and guards.get('normal_log_sha256')
                == 'aa2d5e6389a1a7fe309a70253ca4331ebbd6871aacb88dc6434a8ac6643a2882'
                and guards.get('optimized_log_sha256')
                == '028d5ab2140843ea9d2ff8bf0559ac894a3d5bc46cfac695af56ae0b3ecd615a',
                'snapshots inventory guards drift')
        verifier = focused.get('existing_verifier_contract')
        require(isinstance(verifier, dict)
                and verifier.get('normal')
                == {'failed': 0, 'passed': 23, 'skipped': 0}
                and verifier.get('optimized')
                == {'failed': 0, 'passed': 23, 'skipped': 0}
                and str(verifier.get('evidence')).startswith(
                    'Observed implementation-agent tool output'),
                'snapshots verifier contract drift')
        regressions = focused.get('snapshot_regressions')
        require(isinstance(regressions, list) and len(regressions) == 2
                and regressions[0] == {
                    'command': 'python -B '
                               'tests/test_windows_sdk_snapshots.py -v',
                    'exit_code': 0, 'passed': 25,
                    'raw_log': 'snapshot-normal.log', 'skipped': 0,
                    'tests': 25}
                and regressions[1] == {
                    'command': 'python -B -O '
                               'tests/test_windows_sdk_snapshots.py -v',
                    'exit_code': 0, 'passed': 25,
                    'raw_log': 'snapshot-optimized.log', 'skipped': 0,
                    'tests': 25},
                'snapshots regressions drift')
        logs = focused.get('raw_logs_retained_outside_git')
        require(isinstance(logs, dict) and len(logs) == 4
                and logs.get('published373-controls.log')
                == '95f34de87701f77e17fd2332cdaea8ec345117dff88505f2475f06678e584e4e'
                and logs.get('published373-deep-metadata-10000.log')
                == '97a5c90a49ce17162c0ad67c4d0249cb78684ea685a26d1ad9d9592fe9c65847'
                and logs.get('snapshot-normal.log')
                == '7dd2d28699e32b393b38dc68ad12a28fbc8ccd091b09607eae4797a30734cfea'
                and logs.get('snapshot-optimized.log')
                == 'be08039555860b519c470cfc93a529b2904d36a29cbbeeddc17fe6baeabb469a',
                'snapshots raw log hashes drift')
        original = snapshots.get('original_source_controls')
        require(isinstance(original, dict), 'snapshots original type drift')
        require(original.get('commit')
                == 'd44528aa49f650c50276710319067f8a7d6381f3',
                'snapshots original commit drift')
        require(original.get('expected_uncaught_recursion_errors') == 1
                and original.get('missing_api_failures') == 0
                and original.get('negative_assertion_failures') == 9,
                'snapshots original counters drift')
        cases = original.get('negative_assertion_cases')
        require(isinstance(cases, list) and len(cases) == 9
                and all(row.get('actual_pass') is False
                        and row.get('expected_pass') is False
                        and row.get('errors') == 0
                        and row.get('failures') == 1
                        and row.get('missing_api_failure') is False
                        and row.get('tests_run') == 1
                        and isinstance(row.get('finding'), str)
                        and row.get('name')
                        in cls.SNAPSHOTS_NEGATIVE_NAMES
                        for row in cases)
                and [row.get('name') for row in cases]
                == list(cls.SNAPSHOTS_NEGATIVE_NAMES),
                'snapshots negative assertion cases drift')
        require(original.get('unchanged_valid_packet_positive') == {
            'passed': 1, 'raw_log': 'published373-controls.log'},
            'snapshots valid packet positive drift')
        require(original.get('verifier_sha256')
                == 'f70d2cef570be769a3fbe31f3af28da6bcb9d63a7d20cee7c85d99db708f21fc',
                'snapshots verifier hash drift')
        deep = original.get('deep_metadata_control')
        require(isinstance(deep, dict)
                and deep.get('bytes') == 20001
                and deep.get('depth') == 10000
                and deep.get('errors') == 1
                and deep.get('failures') == 0
                and deep.get('tests_run') == 1
                and deep.get('expected_RecursionError_observed') is True
                and deep.get('raw_log')
                == 'published373-deep-metadata-10000.log'
                and deep.get('test')
                == 'VerifierBoundaries.'
                   'test_deep_metadata_is_a_clean_cli_failure_without_report'
                and deep.get('test_source_sha256')
                == 'b28e2806b9633daf402d59af69eb2d4de5d12d951f0a3c432c3b977871b20ff5',
                'snapshots deep metadata control drift')
        require('RecursionError' in str(original.get('setup_correction')),
                'snapshots setup correction drift')
        require(original.get('raw_log') == 'published373-controls.log',
                'snapshots original raw log drift')
        require(snapshots.get('limits') == cls.SNAPSHOTS_LIMITS,
                'snapshots limits drift')
        require(snapshots.get('publication') == {
            'commit_and_pr_binding':
                'Recorded in the issue and PR after publication.',
            'intended_base_branch': 'audit/safety-continuation-20261112',
            'intended_branch':
                'audit/sdk-evidence-snapshots-374-20261112',
            'intended_state': 'Draft'},
            'snapshots publication drift')
        remaining = snapshots.get('remaining')
        require(isinstance(remaining, list) and len(remaining) == 5
                and str(remaining[0]).startswith('P6 replay gates need'),
                'snapshots remaining drift')
        review = snapshots.get('review')
        require(isinstance(review, dict)
                and review.get('fixed_during_review') == [
                    'repeated inventory entry',
                    'report parent same-inode relocation into corpus']
                and review.get('verdict')
                == 'No remaining blocker in agreed filesystem/snapshot/'
                   'report scope.'
                and isinstance(review.get('limitations'), list)
                and len(review['limitations']) == 4,
                'snapshots review drift')
        sbinding = snapshots.get('source_binding')
        require(isinstance(sbinding, dict), 'snapshots binding type drift')
        require(sbinding.get('before_after_manifests_identical') is True
                and sbinding.get('parse_packet_ast_unchanged') is True
                and sbinding.get('shared_filesystem_helper_unchanged') is True
                and sbinding.get('combined_changed_vs_main_count') == 59
                and sbinding.get('combined_changed_vs_main_sha256')
                == '4b32059112d32300455c40b5995bdbc1f42765d4be7221274498f68e63611b8f',
                'snapshots binding counters drift')
        changed_parent = sbinding.get('changed_vs_parent')
        combined = sbinding.get('combined_changed_vs_main')
        cls.require_hashes(changed_parent, 'snapshots parent change')
        cls.require_hashes(combined, 'snapshots combined change')
        require(len(changed_parent) == 6 and len(combined) == 59,
                'snapshots binding table sizes drift')
        for relative, digest in changed_parent.items():
            require(combined.get(relative) == digest,
                    'snapshots changed/parent overlap drift: ' + relative)

    @classmethod
    def check_shared_pins(cls, documents):
        require = cls.require
        safety = documents[cls.SAFETY_JSON]
        p6 = documents[cls.P6_JSON]
        output = documents[cls.OUTPUT_JSON]
        encoder = documents[cls.ENCODER_JSON]
        entropy = documents[cls.ENTROPY_JSON]
        snapshots = documents[cls.SNAPSHOTS_JSON]
        safety_sources = safety.get('source_sha256')
        p6_sources = p6.get('source_sha256')
        output_sources = output.get('source_binding', {}).get('sha256')
        encoder_sources = encoder.get('source_sha256')
        entropy_sources = entropy.get('source_sha256')
        require(output.get('source_binding', {}).get('base_commit')
                == cls.MAIN_BASE
                and encoder.get('base_commit') == cls.MAIN_BASE
                and entropy.get('base_commit') == cls.MAIN_BASE
                and snapshots.get('main_baseline') == cls.MAIN_BASE,
                'shared main base drift')
        require(safety.get('frozen_upstream_tree')
                == cls.FROZEN_UPSTREAM_TREE
                and snapshots.get('frozen_upstream_tree')
                == cls.FROZEN_UPSTREAM_TREE
                and output.get('upstream', {}).get('tree')
                == cls.FROZEN_UPSTREAM_TREE,
                'shared frozen upstream drift')
        require(safety_sources.get('include/hypercine/filmscan3.h')
                == encoder_sources.get('include/hypercine/filmscan3.h')
                == '054655a9377f4ce4359c5c50ebb508f635fa844c9e3d989b3c50681eb17004de',
                'safety/encoder filmscan3 header pin drift')
        require(safety_sources.get('src/core/encoder_backend_selection.cpp')
                == encoder_sources.get(
                    'src/core/encoder_backend_selection.cpp')
                == '9fec166c924910fd57257bd051bd7d69c16b6c839c17b7a47d7d7ecdae77f5dc',
                'safety/encoder backend selection pin drift')
        require(safety_sources.get('src/cpu/entropy_parallel.cpp')
                == entropy_sources.get('src/cpu/entropy_parallel.cpp')
                == 'b97eeee46c38c3872ab6b2c72a2b5787b72167452b46b05a12a8ee2b9240934c',
                'safety/entropy parallel pin drift')
        require(safety_sources.get('tests/CMakeLists.txt')
                == entropy_sources.get('tests/CMakeLists.txt')
                == '15bbdbb0551bd2c0fec456702451cca1ebf9e1b60349eab2c579b79816b5d5cb',
                'safety/entropy tests CMake pin drift')
        require(p6_sources.get('tests/test_filmscan3_4k_gate.py')
                == output_sources.get('tests/test_filmscan3_4k_gate.py')
                == '7fa5106000beb30c9c232fce2b4c6f6343317bc8796e99bb5a4079fc06f53571',
                'p6/output filmscan3 4k gate pin drift')
        require(p6_sources.get('tools/p6_sdk_gap_gate.py')
                == output_sources.get('tools/p6_sdk_gap_gate.py')
                == 'ae39ab3a83f1c53c3a0b1a93080d0da27bb524bc7ac396ff281e8896561d8309',
                'p6/output gap gate pin drift')
        require(safety['standalone_full_gate']['fingerprints_verified']
                == safety['sdk_full_suite']['fingerprints_verified']
                == len(safety_sources) == 56,
                'safety fingerprint count drift')
        require(p6['full_gate']['fingerprints_verified']
                == len(p6_sources) == 19
                and len(output_sources) == 19
                and p6['full_gate']['fingerprints_verified']
                == len(output_sources),
                'p6/output fingerprint count drift')
        require(encoder['full_gate']['fingerprints_verified']
                == len(encoder_sources) == 9,
                'encoder fingerprint count drift')
        require(entropy['full_sdk_suite']['fingerprints_verified']
                == len(entropy_sources) == 15,
                'entropy fingerprint count drift')
        for relative in safety.get('focused_receipts', []):
            require('docs/validation/' + relative in cls.JSON_FILES,
                    'focused receipt missing from pinned files: ' + relative)

    @classmethod
    def check_markdowns(cls, root, texts):
        cls.require_needles(
            'docs/SAFETY_CONTINUATION_20261112.md',
            texts['docs/SAFETY_CONTINUATION_20261112.md'], (
                '# Safety repair continuation \u2014 12 November 2026',
                'The candidate starts from #369 at',
                '`' + cls.INTEGRATION_BASE + '`.',
                '`1aeb76190049d75ff2853450e02efaf150f095c2`; '
                'the ownership branch ends at',
                '`a170e9451859040a9462ecc247900cf9b12cd277`.',
                'The focused SDK commit is '
                '`a423f9196f55f40dadc987a116c0a1c12d725489`.',
                '| Strict SDK-free Linux CTest, real FFmpeg/ffprobe required '
                '| **137/137 passed**, zero failed/error/skipped; 387.97 '
                'seconds. |',
                '| Complete available Linux SDK CTest | **66 passed, zero '
                'failed/error, one explicit skip**, out of 67; 64.32 seconds. |',
                '| SDK external-band and Refresh controls inside that inventory '
                '| **133 negative controls and 69 positive comparisons '
                'passed** against the actual SDK. |',
                '| Source consistency | All **56** changed '
                'implementation/build/test fingerprints agree before and after '
                'both final runs. |',
                'The one SDK skip is `ffmpeg_oracle_qualification`: this '
                'environment\'s FFmpeg',
                'The limits are tool acceptance budgets: 33,177,600 bytes for '
                'a BGRA input,',
                'The unchanged frozen upstream tree is',
                '`' + cls.FROZEN_UPSTREAM_TREE + '`.',
            ))
        cls.require_needles(
            'docs/FUNDAMENTAL_SAFETY_FOLLOWUP_20261112.md',
            texts['docs/FUNDAMENTAL_SAFETY_FOLLOWUP_20261112.md'], (
                'Baseline main: `' + cls.MAIN_BASE + '`.',
                'The final main-based source passed **133/133 strict '
                'standalone CTests**, zero',
                'failure/error/skip, with real FFmpeg/ffprobe required '
                '(195.45 seconds). All 19',
                '19/19 under Python `-O`. These overlapping counts must not '
                'be added as unique',
                'Exact head `5eb3ac9b8543ab155782a7e962a66cff6d984a02`, tree',
                '`503fc5824c9937b763f69c842bcf2b2da5bc7433`, was '
                'independently checked without',
                '- Full strict Linux standalone CTest: **130/130 PASS**, zero '
                'failure/error/skip,',
                '- Oracle contracts: **23/23 normal and 23/23 optimized**.',
                '- Frozen-reference controls: **26/26 normal and 26/26 '
                'optimized**; workflow',
                'event matrix **48/48**; compute-policy tests **57/57**. The '
                'initial policy',
                '`ec35f3c59ee11cfbb69a46657f97c4a57f597451`,',
            ))
        cls.require_needles(
            'docs/OUTPUT_OWNERSHIP_367.md',
            texts['docs/OUTPUT_OWNERSHIP_367.md'], (
                '# Output ownership and failure preservation',
                'The follow-up passed 43 ownership/reader cases in each Python '
                'mode, including',
                'passed **133/133 CTests**, with zero failure/error/skip. The '
                'original execution',
                '`docs/validation/OUTPUT_OWNERSHIP_367_20261112.json`. '
                'Native Windows/macOS and',
                '| BGRA frame | 33,177,600 bytes, the existing 3840 \u00d7 '
                '2160 \u00d7 4 input budget |',
                '| SDK or writer packet | 128 MiB |',
                '$HYPERCINE_GOLDEN_DIR',
                'This is ordinary-error atomic visibility and preservation, '
                'not a claim of',
            ))
        cls.require_needles(
            'docs/ENCODER_SESSION_OWNERSHIP.md',
            texts['docs/ENCODER_SESSION_OWNERSHIP.md'], (
                '# Encoder session ownership (#371)',
                '**128/128 CTests, zero failure/error/skip**, with real '
                'FFmpeg/ffprobe required.',
                'run. The CTest wall time was 355.83 seconds during '
                'concurrent local qualification;',
                'All nine implementation/build/test fingerprints matched '
                'before and after the',
                '`encoder_move_ownership` is a mandatory SDK-free CPU CTest.',
                'The Windows MSVC x86_64 run at `6a39248`, before #506, '
                'passed the strict',
                'standalone gate: **181/181 CTests, zero failure/error/skip**, '
                'with real',
                'The 181 registrations at `6a39248` are 53 more than the 128 '
                'the 2026-11-12',
                '`ENCODER_OWNERSHIP_371_20261112.json`',
            ))
        cls.require_needles(
            'docs/SDK_ENTROPY_BOUNDS_ISSUE372.md',
            texts['docs/SDK_ENTROPY_BOUNDS_ISSUE372.md'], (
                '# SDK entropy wrapper bounds \u2014 issue #372',
                '`EncodeOneExternalBand` and `MatchUpstreamHighpass` now '
                'require an explicit',
                '`num_levels == num_wavelets == num_spatial + 1`.',
                'The scoped Linux x86-64 GCC 14.2 Release test passed with '
                '**133 negative controls',
                'then executed on the unchanged 15 implementation/build/test '
                'files: **61 passed,',
                'zero failed, one explicitly skipped**, out of 62 registered '
                'tests (60.27 seconds).',
            ))
        cls.require_needles(
            'docs/SDK_EVIDENCE_SNAPSHOTS_374.md',
            texts['docs/SDK_EVIDENCE_SNAPSHOTS_374.md'], (
                '# Bounded Windows SDK evidence snapshots \u2014 issue #374',
                'commit `d44528aa49f650c50276710319067f8a7d6381f3`, tree',
                '`268e503fd7111a3f8877663821d427e30c7c5e3b`.',
                '| Existing and extended verifier tests | 23/23 in each of '
                'normal and optimized Python |',
                '| Independent snapshot and report regression tests | 25/25 in '
                'each Python mode, zero skips |',
                '| CI inventory guard tests | 35/35 in each Python mode |',
                '| Complete strict standalone CTest | 139/139 PASS; zero '
                'failure, error or skip; 375.28 seconds |',
                '| Complete SDK-enabled CTest | 68 PASS and one explicit '
                'oracle skip out of 69; zero failure/error; 82.46 seconds |',
                '| CTest registration delta from #373 | Exactly two added in '
                'each build mode; none removed |',
                'Nine selected regression',
                'one further 20,001-byte metadata fixture',
            ))
        for relative in cls.MARKDOWN_FILES:
            cls.check_links(root, relative, texts[relative])

    @classmethod
    def check_structure(cls, root, documents, texts):
        require = cls.require
        require(isinstance(documents, dict)
                and tuple(sorted(documents)) == cls.JSON_FILES,
                'receipt document set drift')
        require(isinstance(texts, dict)
                and tuple(sorted(texts)) == cls.MARKDOWN_FILES,
                'markdown document set drift')
        for relative in cls.JSON_FILES:
            document = documents[relative]
            require(isinstance(document, dict),
                    'JSON object drift: ' + relative)
            require(tuple(sorted(document)) == cls.JSON_KEYS[relative],
                    'top-level key drift: ' + relative)
        for relative in cls.MARKDOWN_FILES:
            require(isinstance(texts[relative], str),
                    'markdown type drift: ' + relative)
        cls.check_safety_receipt(documents)
        cls.check_p6_receipt(documents)
        cls.check_output_receipt(documents)
        cls.check_encoder_receipt(documents)
        cls.check_entropy_receipt(documents)
        cls.check_snapshots_receipt(documents)
        cls.check_shared_pins(documents)
        cls.check_markdowns(root, texts)
        return documents, texts

    STRUCTURE_MUTATIONS = [
        ('safety', ('main_base',), '0' * 40),
        ('safety', ('integration_base',), '0' * 40),
        ('safety', ('frozen_upstream_tree',), '0' * 40),
        ('safety', ('focused_local_commits', 'output_and_bounded_reads'),
         '0' * 40),
        ('safety', ('focused_local_commits', 'extra'), '0' * 40),
        ('safety', ('tracking_issues',), [364, 367, 371]),
        ('safety', ('tracking_issues',), [364, 367, 371, '372']),
        ('safety', ('source_sha256', 'CMakeLists.txt'), '0' * 64),
        ('safety', ('source_sha256', 'CMakeLists.txt'), 'abc'),
        ('safety', ('source_sha256', 'unlisted.txt'), '0' * 64),
        ('safety', ('environment', 'compiler'), 'GCC 13.0'),
        ('safety', ('environment', 'ffprobe'), '7.1.5'),
        ('safety', ('standalone_full_gate', 'status'), 'FAIL'),
        ('safety', ('standalone_full_gate', 'registered'), 136),
        ('safety', ('standalone_full_gate', 'passed'), 136),
        ('safety', ('standalone_full_gate', 'failed'), 1),
        ('safety', ('standalone_full_gate', 'skipped'), 1),
        ('safety', ('standalone_full_gate', 'ctest_seconds'), 387.98),
        ('safety', ('standalone_full_gate', 'log_sha256'), '0' * 64),
        ('safety', ('standalone_full_gate', 'fingerprints_verified'), 55),
        ('safety', ('standalone_full_gate', 'required_inventory_names'), 94),
        ('safety', ('standalone_full_gate', 'observed_included_tests'), 'POP'),
        ('safety', ('standalone_full_gate', 'command'), 'ctest'),
        ('safety', ('sdk_full_suite', 'status'), 'PASS'),
        ('safety', ('sdk_full_suite', 'registered'), 68),
        ('safety', ('sdk_full_suite', 'passed'), 65),
        ('safety', ('sdk_full_suite', 'skipped'), 0),
        ('safety', ('sdk_full_suite', 'ctest_seconds'), 64.33),
        ('safety', ('sdk_full_suite', 'log_sha256'), '0' * 64),
        ('safety', ('sdk_full_suite', 'skipped_test'), 'other'),
        ('safety', ('sdk_full_suite', 'strict_all_pass_acceptance'), True),
        ('safety', ('sdk_full_suite', 'bounds_test'), 'other'),
        ('safety', ('integration_review', 'sdk_files_exact_from_focus'), 14),
        ('safety', ('integration_review', 'post_sdk_manifests_identical'),
         False),
        ('safety', ('integration_review', 'final_exclusive_component_comparison',
                    'output', 'identical'), 19),
        ('safety', ('integration_review', 'final_exclusive_component_comparison',
                    'ownership', 'total'), 5),
        ('safety', ('integration_review', 'final_exclusive_component_comparison',
                    'sdk', 'identical'), 16),
        ('safety', ('integration_review', 'status'), 'blocked'),
        ('safety', ('initial_sdk_environment_attempt', 'failed'), 1),
        ('safety', ('initial_sdk_environment_attempt', 'failed_tests'), 'POP'),
        ('safety', ('initial_sdk_environment_attempt', 'ctest_seconds'),
         66.88),
        ('safety', ('focused_receipts',), 'POP'),
        ('safety', ('focused_receipts',), 'FLIP'),
        ('safety', ('publication', 'state'), 'PUBLISHED'),
        ('safety', ('publication',
                    'remote_code_push_attempted_in_continuation'), True),
        ('safety', ('coverage_note',), 'other'),
        ('safety', ('excluded_lineage',), 'other'),
        ('safety', ('source_binding',), 'other'),
        ('safety', ('integration_regressions', 'move_and_geometry'), 'other'),
        ('safety', ('timing_context',), 'other'),
        ('safety', ('remaining_acceptance',), 'POP'),
        ('p6', ('tracking_issue',), 368),
        ('p6', ('base_commit',), '0' * 40),
        ('p6', ('source_sha256', 'CMakeLists.txt'), '0' * 64),
        ('p6', ('source_sha256', 'unlisted.txt'), '0' * 64),
        ('p6', ('full_gate', 'registered'), 132),
        ('p6', ('full_gate', 'passed'), 132),
        ('p6', ('full_gate', 'ctest_seconds'), 367.95),
        ('p6', ('full_gate', 'fingerprints_verified'), 18),
        ('p6', ('full_gate', 'log_sha256'), '0' * 64),
        ('p6', ('full_gate', 'external_decode_required'), False),
        ('p6', ('full_gate', 'command'), 'ctest'),
        ('p6', ('focused_cases', 'ownership_normal'), 42),
        ('p6', ('focused_cases', 'real_cli_p6_integration'), 'FAIL'),
        ('p6', ('tool_limits_bytes', 'packet'), 134217727),
        ('p6', ('tool_limits_bytes', 'transfer_index'), 8388609),
        ('p6', ('focused_log_sha256', 'real-cli-parity.log'), '0' * 64),
        ('p6', ('focused_log_sha256', 'other.log'), '0' * 64),
        ('p6', ('negative_controls',), 'POP'),
        ('p6', ('negative_controls', 0, 'status'), 'OLD_SOURCE_ACCEPTED'),
        ('p6', ('negative_controls', 1, 'baseline'), '0' * 40),
        ('p6', ('negative_controls', 2, 'expected_failure'), 'other'),
        ('p6', ('limits',), 'POP'),
        ('p6', ('environment', 'python'), '3.13.5'),
        ('p6', ('scope',), 'other'),
        ('output', ('schema_version',), 2),
        ('output', ('issue',), 368),
        ('output', ('status',), 'PASS'),
        ('output', ('source_binding', 'base_commit'), '0' * 40),
        ('output', ('source_binding', 'sha256', 'CMakeLists.txt'),
         '0' * 64),
        ('output', ('source_binding', 'sha256', 'unlisted.txt'),
         '0' * 64),
        ('output', ('source_binding', 'post_run_fingerprints_verified'),
         False),
        ('output', ('cmake_options', 'HYPERCINE_ENABLE_CUDA'), 'ON'),
        ('output', ('full_ctest', 'passed'), 132),
        ('output', ('full_ctest', 'wall_seconds'), 195.46),
        ('output', ('full_ctest', 'test_names'), 'POP'),
        ('output', ('full_ctest', 'test_names'), 'DUP'),
        ('output', ('full_ctest', 'unique_registration_matches_completed'),
         False),
        ('output', ('new_gates', 'filmscan3_output_transaction',
                    'scenarios'), 5),
        ('output', ('new_gates', 'extra'), {}),
        ('output', ('new_gates', 'filmscan3_output_safety', 'status'),
         'FAIL'),
        ('output', ('additional_cli', 'normal'), 18),
        ('output', ('additional_cli', 'optimized'), 18),
        ('output', ('discriminating_evidence',), 'POP'),
        ('output', ('sanitized_log_sha256',), 'POP'),
        ('output', ('upstream', 'tree'), '0' * 40),
        ('output', ('upstream', 'modified'), True),
        ('output', ('not_run_or_not_claimed',), 'POP'),
        ('output', ('notes',), 'POP'),
        ('output', ('environment', 'ctest_parallel_level'), 1),
        ('output', ('review',), 'other'),
        ('encoder', ('tracking_issue',), 370),
        ('encoder', ('base_commit',), '0' * 40),
        ('encoder', ('source_sha256', 'include/hypercine/filmscan3.h'),
         '0' * 64),
        ('encoder', ('source_sha256', 'unlisted.txt'), '0' * 64),
        ('encoder', ('full_gate', 'registered'), 127),
        ('encoder', ('full_gate', 'passed'), 127),
        ('encoder', ('full_gate', 'ctest_seconds'), 355.84),
        ('encoder', ('full_gate', 'fingerprints_verified'), 8),
        ('encoder', ('full_gate', 'log_sha256'), '0' * 64),
        ('encoder', ('full_gate', 'command'), 'ctest'),
        ('encoder', ('focused_gate',), 'other'),
        ('encoder', ('guardrail_cases',), 30),
        ('encoder', ('baseline_probe', 'status'), 'other'),
        ('encoder', ('baseline_probe', 'observed_stdout'), 'POP'),
        ('encoder', ('baseline_probe', 'compile_time_checks'), 'POP'),
        ('encoder', ('mutations',), 'POP'),
        ('encoder', ('mutations', 0, 'exit_code'), 0),
        ('encoder', ('mutations', 1, 'replace', 'after'), 'other'),
        ('encoder', ('mutation_method', 'compile_exit_codes'), [0, 0, 1]),
        ('encoder', ('independent_review', 'status'), 'other'),
        ('encoder', ('independent_review', 'scope'), 'POP'),
        ('encoder', ('limitations',), 'POP'),
        ('encoder', ('integration_note',), 'other'),
        ('encoder', ('environment', 'configuration'), 'Debug'),
        ('entropy', ('tracking_issue',), 371),
        ('entropy', ('base_commit',), '0' * 40),
        ('entropy', ('reviewed_source_manifest_sha256',), '0' * 64),
        ('entropy', ('source_sha256', 'CMakeLists.txt'), '0' * 64),
        ('entropy', ('source_sha256', 'unlisted.txt'), '0' * 64),
        ('entropy', ('full_sdk_suite', 'registered'), 61),
        ('entropy', ('full_sdk_suite', 'passed'), 60),
        ('entropy', ('full_sdk_suite', 'skipped'), 0),
        ('entropy', ('full_sdk_suite', 'ctest_seconds'), 60.28),
        ('entropy', ('full_sdk_suite', 'log_sha256'), '0' * 64),
        ('entropy', ('full_sdk_suite', 'skipped_tests'), 'POP'),
        ('entropy', ('full_sdk_suite', 'strict_all_pass_acceptance'), True),
        ('entropy', ('full_sdk_suite', 'command'), 'ctest'),
        ('entropy', ('full_sdk_suite', 'reason'), 'other'),
        ('entropy', ('full_sdk_suite', 'next_step'), 'other'),
        ('entropy', ('sdk_bounds', 'negative_controls'), 132),
        ('entropy', ('sdk_bounds', 'positive_comparisons'), 68),
        ('entropy', ('sdk_bounds', 'status'), 'FAIL'),
        ('entropy', ('sanitizer', 'exit_code'), 1),
        ('entropy', ('sanitizer', 'negative_controls'), 132),
        ('entropy', ('sanitizer', 'positive_comparisons'), 68),
        ('entropy', ('sanitizer', 'compiler_flags'), 'POP'),
        ('entropy', ('sanitizer', 'translation_units'), 'POP'),
        ('entropy', ('sanitizer', 'linked_dependencies'), 'POP'),
        ('entropy', ('sanitizer', 'ASAN_OPTIONS'), 'other'),
        ('entropy', ('sanitizer', 'scope'), 'other'),
        ('entropy', ('retained_artifact_sha256', 'libCFHDCodec.a'), '0' * 64),
        ('entropy', ('retained_artifact_sha256', 'extra'), '0' * 64),
        ('entropy', ('mutation_controls',), 'POP'),
        ('entropy', ('mutation_controls', 0, 'observed_exit_code'), 0),
        ('entropy', ('independent_review', 'status'), 'other'),
        ('entropy', ('independent_review', 'review_corrections'), 'POP'),
        ('entropy', ('dependency_preparation', 'header_sha256'), '0' * 64),
        ('entropy', ('dependency_preparation', 'runtime_sha256'), '0' * 64),
        ('entropy', ('prior_full_attempt', 'failed'), 1),
        ('entropy', ('prior_full_attempt', 'failed_tests'), 'POP'),
        ('entropy', ('prior_full_attempt', 'ctest_seconds'), 69.27),
        ('entropy', ('prior_full_attempt', 'log_sha256'), '0' * 64),
        ('entropy', ('prior_full_attempt', 'cause'), 'other'),
        ('entropy', ('limitations',), 'POP'),
        ('entropy', ('environment', 'CUDA'), True),
        ('entropy', ('manifest_scope',), 'other'),
        ('snapshots', ('issue',), 373),
        ('snapshots', ('date',), '2026-11-13'),
        ('snapshots', ('frozen_upstream_tree',), '0' * 40),
        ('snapshots', ('main_baseline',), '0' * 40),
        ('snapshots', ('parent_commit',), '0' * 40),
        ('snapshots', ('license',), 'other'),
        ('snapshots', ('scope',), 'other'),
        ('snapshots', ('ctest', 'standalone', 'registered'), 138),
        ('snapshots', ('ctest', 'standalone', 'passed_tests'), 138),
        ('snapshots', ('ctest', 'standalone', 'skipped'), 1),
        ('snapshots', ('ctest', 'standalone', 'ctest_seconds'), 375.29),
        ('snapshots', ('ctest', 'standalone', 'log_sha256'), '0' * 64),
        ('snapshots', ('ctest', 'standalone',
                       'strict_no_skip_acceptance'), False),
        ('snapshots', ('ctest', 'sdk_enabled', 'registered'), 68),
        ('snapshots', ('ctest', 'sdk_enabled', 'passed_tests'), 67),
        ('snapshots', ('ctest', 'sdk_enabled', 'skipped'), 2),
        ('snapshots', ('ctest', 'sdk_enabled', 'skipped_names'), 'POP'),
        ('snapshots', ('ctest', 'sdk_enabled', 'ctest_seconds'), 82.47),
        ('snapshots', ('ctest', 'sdk_enabled', 'log_sha256'), '0' * 64),
        ('snapshots', ('ctest', 'sdk_enabled',
                       'strict_no_skip_acceptance'), True),
        ('snapshots', ('ctest', 'configuration', 'cuda'), True),
        ('snapshots', ('ctest', 'timing_scope'), 'other'),
        ('snapshots', ('ctest', 'added_registrations'), 'POP'),
        ('snapshots', ('focused', 'existing_verifier_contract', 'normal',
                       'passed'), 22),
        ('snapshots', ('focused', 'snapshot_regressions'), 'POP'),
        ('snapshots', ('focused', 'snapshot_regressions', 0, 'passed'), 24),
        ('snapshots', ('focused', 'ci_inventory_guards', 'normal_passed'),
         34),
        ('snapshots', ('focused', 'duplicate_test_method_names'), True),
        ('snapshots', ('focused', 'agent_evidence_sha256'), '0' * 64),
        ('snapshots', ('focused', 'raw_logs_retained_outside_git',
                       'snapshot-normal.log'), '0' * 64),
        ('snapshots', ('original_source_controls', 'commit'), '0' * 40),
        ('snapshots', ('original_source_controls',
                       'negative_assertion_cases'), 'POP'),
        ('snapshots', ('original_source_controls',
                       'negative_assertion_failures'), 8),
        ('snapshots', ('original_source_controls',
                       'expected_uncaught_recursion_errors'), 0),
        ('snapshots', ('original_source_controls', 'verifier_sha256'),
         '0' * 64),
        ('snapshots', ('original_source_controls', 'deep_metadata_control',
                       'depth'), 9999),
        ('snapshots', ('original_source_controls', 'deep_metadata_control',
                       'bytes'), 20002),
        ('snapshots', ('original_source_controls', 'deep_metadata_control',
                       'test_source_sha256'), '0' * 64),
        ('snapshots', ('original_source_controls', 'deep_metadata_control',
                       'expected_RecursionError_observed'), False),
        ('snapshots', ('original_source_controls',
                       'unchanged_valid_packet_positive', 'passed'), 0),
        ('snapshots', ('limits', 'index_bytes'), 8388609),
        ('snapshots', ('limits', 'metadata_bytes'), 4194305),
        ('snapshots', ('publication', 'intended_state'), 'Ready'),
        ('snapshots', ('publication', 'intended_branch'), 'other'),
        ('snapshots', ('review', 'verdict'), 'other'),
        ('snapshots', ('review', 'limitations'), 'POP'),
        ('snapshots', ('remaining',), 'POP'),
        ('snapshots', ('source_binding', 'combined_changed_vs_main_count'),
         58),
        ('snapshots', ('source_binding', 'combined_changed_vs_main_sha256'),
         '0' * 64),
        ('snapshots', ('source_binding', 'changed_vs_parent',
                       'CMakeLists.txt'), '0' * 64),
        ('snapshots', ('source_binding', 'combined_changed_vs_main',
                       'CMakeLists.txt'), '0' * 64),
        ('snapshots', ('source_binding', 'parse_packet_ast_unchanged'), False),
        ('snapshots', ('source_binding', 'before_after_manifests_identical'),
         False),
    ]
    MARKDOWN_NEEDLES = {
        'docs/SAFETY_CONTINUATION_20261112.md':
            '# Safety repair continuation \u2014 12 November 2026',
        'docs/FUNDAMENTAL_SAFETY_FOLLOWUP_20261112.md':
            'Baseline main: `' + MAIN_BASE + '`.',
        'docs/OUTPUT_OWNERSHIP_367.md':
            '# Output ownership and failure preservation',
        'docs/ENCODER_SESSION_OWNERSHIP.md':
            '# Encoder session ownership (#371)',
        'docs/SDK_ENTROPY_BOUNDS_ISSUE372.md':
            '# SDK entropy wrapper bounds \u2014 issue #372',
        'docs/SDK_EVIDENCE_SNAPSHOTS_374.md':
            '# Bounded Windows SDK evidence snapshots \u2014 issue #374',
    }

    def test_twelve_safety_continuation_files_match_pinned_content(self):
        documents, texts = self.load_text_documents(self.root)
        self.assertEqual(len(documents), 6)
        self.assertEqual(len(texts), 6)
        self.assertEqual(tuple(sorted(documents)), self.JSON_FILES)
        self.assertEqual(tuple(sorted(texts)), self.MARKDOWN_FILES)
        for relative in self.JSON_FILES:
            self.assertEqual(
                tuple(sorted(documents[relative])), self.JSON_KEYS[relative])

    def test_safety_continuation_cross_references_and_links_are_consistent(self):
        documents, texts = self.load_text_documents(self.root)
        self.check_structure(self.root, documents, texts)

    def test_safety_continuation_content_and_link_drift_is_refused(self):
        documents, texts = self.load_text_documents(self.root)
        cases = []

        def expect_value_error(description, callback):
            def run():
                with self.assertRaises(ValueError) as caught:
                    callback()
                message = str(caught.exception)
                self.assertTrue(message.startswith(self.PREFIX + ' '))
                self.assertNotIn(str(self.root), message)
                self.assertNotIn('C:' + chr(92), message)
            cases.append((description, run))

        with tempfile.TemporaryDirectory() as tmp:
            missing_root = Path(tmp)
            for relative in sorted(self.FILES):
                byte_length, digest, line_count, _kind = self.FILES[relative]
                data = self.check_content_file(self.root, relative)
                expect_value_error(
                    'missing ' + relative,
                    lambda relative=relative: self.check_content_file(
                        missing_root, relative))
                cases_for = (
                    ('empty', b'', (0, hashlib.sha256(b'').hexdigest(),
                                    line_count)),
                    ('lfs', self.LFS_PREFIX + b'x\n',
                     (byte_length, digest, line_count)),
                    ('size', data + b'x', (byte_length, digest, line_count)),
                    ('digest', bytes([data[0] ^ 1]) + data[1:],
                     (byte_length, digest, line_count)),
                )
                for label, raw, (size, sha, lines) in cases_for:
                    expect_value_error(
                        label + ' ' + relative,
                        lambda relative=relative, raw=raw, size=size,
                               sha=sha, lines=lines:
                            self.check_file_bytes(
                                relative, raw, size, sha, lines))
                first_newline = data.find(b'\n')
                without_line = data[first_newline + 1:]
                expect_value_error(
                    'line count ' + relative,
                    lambda relative=relative, raw=without_line:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                without_newline = data[:-1]
                expect_value_error(
                    'final newline ' + relative,
                    lambda relative=relative, raw=without_newline:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                expect_value_error(
                    'lone cr ' + relative,
                    lambda relative=relative, data=data:
                        self.check_file_bytes(
                            relative, data.replace(b'\n', b'\r', 1),
                            byte_length, digest, line_count))

        for relative in self.JSON_FILES:
            expect_value_error(
                'json syntax ' + relative,
                lambda relative=relative: self.load_json(relative, 'not json'))
            expect_value_error(
                'json duplicate key ' + relative,
                lambda relative=relative: self.load_json(
                    relative, '{"x": 1, "x": 2}'))

        for index, (alias, path, value) in enumerate(self.STRUCTURE_MUTATIONS):
            def mutate(alias=alias, path=path, value=value):
                docs = copy.deepcopy(documents)
                texts_copy = copy.deepcopy(texts)
                self.apply_doc_mutation(docs, alias, path, value)
                self.check_structure(self.root, docs, texts_copy)
            expect_value_error(
                'structure %d %s %r' % (index, alias, path), mutate)

        for relative in self.MARKDOWN_FILES:
            def needle_drift(relative=relative):
                texts_copy = copy.deepcopy(texts)
                needle = self.MARKDOWN_NEEDLES[relative]
                texts_copy[relative] = texts_copy[relative].replace(
                    needle, 'DRIFT', 1)
                self.check_markdowns(self.root, texts_copy)
            expect_value_error('needle ' + relative, needle_drift)

            def link_drift(relative=relative):
                texts_copy = copy.deepcopy(texts)
                text = texts_copy[relative]
                target = next(link for link in self.LINKS[relative]
                              if not link.startswith('http'))
                texts_copy[relative] = text.replace(
                    '](' + target + ')', '](validation/missing.json)', 1)
                self.check_links(self.root, relative, texts_copy[relative])
            expect_value_error('link drift ' + relative, link_drift)

            def link_escape(relative=relative):
                texts_copy = copy.deepcopy(texts)
                text = texts_copy[relative]
                target = next(link for link in self.LINKS[relative]
                              if not link.startswith('http'))
                texts_copy[relative] = text.replace(
                    '](' + target + ')', '](../outside.json)', 1)
                self.check_links(self.root, relative, texts_copy[relative])
            expect_value_error('link escape ' + relative, link_escape)

        self.assertEqual(len(cases), 346)
        for description, run in cases:
            with self.subTest(description=description):
                run()

class RequiredCommandFundamentalSafetyReceiptsTests(_Vc5ContentBase, unittest.TestCase):
    MAIN_BASE = 'dca0c0707a0d460fb8cb7ca7d198c0a7aa4be8e7'
    AUDIT_PARENT = '5b1724c3097da12ca655000c688e2251278bd9aa'
    ORACLE_COMMIT = 'b7933c842c3459ee0553a6b4f22f0dde29c8b02c'
    COPYRIGHT = 'Copyright (c) 2026 HyperCine Contributors.'
    LICENSE = 'MIT OR Apache-2.0'
    FILES = {
        'docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md': (
            22891,
            'bd8283ecdcb8648f1c0a8343ae387d867d45a3b157988c31037be99756b9b3ee',
            369, 'markdown'),
        'docs/validation/CPU_API_BOUNDARIES_20261111.md': (
            7684,
            'e183a09ccc078689ba2671175a36065211a0d1f9b133187358c7b798f8170ee7',
            126, 'markdown'),
        'docs/validation/cpu-api-boundaries-20261111.json': (
            19012,
            '4671ac433a33551eab6934970fe306d4e2a44a382c41910240743cf3a964b1e7',
            731, 'json'),
        'docs/validation/fundamental-integration-20261111.json': (
            11365,
            'ddc11cf442851ffc1f041af631b1f1f36bd695f2b458a33432aed0b964631ed7',
            278, 'json'),
        'docs/validation/INTEGRATION370_LINUX_20261112.json': (
            3929,
            'c5301e3e0435c497cb174994385e9a10a9cf811ffddbb3776aa6ea910e92924b',
            110, 'json'),
        'docs/validation/ENCODER_OWNERSHIP_371_20261212.json': (
            3742,
            '7ab3e4e9c67f0632bd222842c60f98dfcff3aef779aef570674ba57946602dc8',
            58, 'json'),
    }
    MARKDOWN_FILES = tuple(sorted(
        path for path, meta in FILES.items() if meta[3] == 'markdown'))
    JSON_FILES = tuple(sorted(
        path for path, meta in FILES.items() if meta[3] == 'json'))
    TOTAL_BYTES = 68623
    TOTAL_LINES = 1672
    CPU_JSON = 'docs/validation/cpu-api-boundaries-20261111.json'
    FUNDAMENTAL_JSON = 'docs/validation/fundamental-integration-20261111.json'
    INTEGRATION_JSON = 'docs/validation/INTEGRATION370_LINUX_20261112.json'
    ENCODER_JSON = 'docs/validation/ENCODER_OWNERSHIP_371_20261212.json'
    DOC_ALIASES = {
        'cpu': CPU_JSON,
        'fundamental': FUNDAMENTAL_JSON,
        'integration370': INTEGRATION_JSON,
        'encoder371': ENCODER_JSON,
    }
    JSON_KEYS = {
        CPU_JSON: ('copyright', 'date', 'excluded_claims', 'focused',
                   'header_smoke', 'inventory_guard', 'issue', 'license',
                   'platform', 'sanitizers', 'scope', 'source_binding',
                   'strict_standalone'),
        FUNDAMENTAL_JSON: ('artifact_sha256', 'audit_issue', 'cmake_options',
                           'copyright', 'environment', 'execution_date_utc',
                           'external_decode', 'integration_provenance',
                           'license', 'not_run_or_not_claimed',
                           'receipt_notes', 'schema_version',
                           'source_binding', 'status', 'upstream',
                           'validation'),
        INTEGRATION_JSON: ('copyright', 'environment', 'excluded_attempt',
                           'focused', 'license', 'not_run', 'pr', 'privacy',
                           'review_date', 'sanitized_log_sha256',
                           'schema_version', 'source', 'status',
                           'strict_standalone'),
        ENCODER_JSON: ('base_commit', 'copyright', 'environment',
                       'focused_gate', 'full_gate',
                       'independent_linux_receipt',
                       'independent_linux_receipt_scope', 'license',
                       'limitations', 'measurement',
                       'registered_since_recorded_base',
                       'runtime_evidence_basis', 'slice', 'source_sha256',
                       'source_sha256_basis', 'superseded_record',
                       'tracking_issue'),
    }
    CPU_SOURCE_PINS = {
        'CMakeLists.txt':
            '483f02456868576a78977cfc8c64a096e6638c0c5b0097dd7476609ef4feaf73',
        'ci/run_standalone.py':
            '630cde442523ceb253ac54722d3a4b17be3cc34e7c3272d13c0e016432842775',
        'ci/test_standalone_gate.py':
            '55bf392b64ecb8a17b61a92c8ce774d6e91ad3f4c8a21fb6faac01a3b1c43ea1',
        'include/hypercine/hypercine.h':
            'dd2047386531356690ed9d00790dbe7d36191ced1a63e82cc059733e84e2f75e',
        'include/hypercine/wavelet.h':
            '535be0c705d2ccc45321e78875e34e39c1cf23650e85f83ac5ef8e5b5047d96a',
        'src/cpu/wavelet_cpu.cpp':
            '5d2ad326532558fbae9dc30655707bc68cd21c606738a08e8ed25f20163d32c3',
        'tests/test_public_header.c':
            '14260242ad7ab40e7bd6d8a83800cefbf4f70086629d82a5ad89d68899af19c0',
        'tests/test_public_header.cpp':
            '5ababc31e72d67637ed972199013acfa268586d5b3261d859681f8610d0652b6',
        'tests/test_wavelet_cpu_bounds.cpp':
            'e51b767094a56e63e7ce3de246a025d761891a80923b5de0fde8ec3f0256237d',
    }
    FUNDAMENTAL_SOURCE_PINS = {
        '.github/workflows/ci-cpu.yml':
            '186989eab5231388afdbd51469e86ded58e53099e01ef7d61dba9617fa34d975',
        '.github/workflows/ci-cuda-build.yml':
            '70cff2ae0fa343eb2555a3acad1914d0f403bd0b7e8389f880c513ef5808cfc7',
        'CMakeLists.txt':
            '9d77baeee88ea05b44756b1b19311003f5c0d6cca2391c3125b85df895465967',
        'ci/check_upstream_immutable.py':
            '05ae7acdb61d501b499e023b2fd1e0de967fc1224cc75258817c853004541ca1',
        'ci/compute_policy/tests/hosted_non_mac_baseline.json':
            'da0aaf50582dac72c0bfaf502c02656354a231c2ca56cc7d372f69a562ccf468',
        'ci/compute_policy/tests/test_routing_scope.py':
            '30b74aa84ad8fbd82bba83e4ad1d924aef9cd71463997ad12f5a180489da5c40',
        'ci/run_standalone.py':
            '08c544b747a42207c74524343c6aacb446904acb03caf2626366d197b7e03cdc',
        'ci/test_standalone_gate.py':
            '9ad3cc5430c04f9d9f1549b1b718bceff2fe3f8edfc61ae85185820157060346',
        'ci/test_upstream_immutable.py':
            'cd1090b1b34545c91d9c081d668695340f0cd2266d48d18b98c6bd27aa2e177d',
        'ci/test_workflow_event_matrix.py':
            'f8f659fc4edf113f98936656a60a3c709feabd2cb43f0d0ad527142b70a703d2',
        'ci/workflow_event_matrix.py':
            '2668ecc2f44b138f853b3b97ec733cbe057c0457030a51ca10ff0d7a98503c1f',
        'include/hypercine/hypercine.h':
            'dd2047386531356690ed9d00790dbe7d36191ced1a63e82cc059733e84e2f75e',
        'include/hypercine/wavelet.h':
            '535be0c705d2ccc45321e78875e34e39c1cf23650e85f83ac5ef8e5b5047d96a',
        'src/core/filmscan3_backend.cpp':
            '4a17a34e29abb07bc0f14341a2fe130daaacc34406f680662015fef2d57b1271',
        'src/core/filmscan3_backend.h':
            '66c3fc8f7f4197cefdc32ba659aad819b348addfcc48367e5af3a3000df688a8',
        'src/core/filmscan3_encoder.cpp':
            '0e7cc034c24c2fc95ad9b855cd0000933841faf093730da1a009d43001474ffe',
        'src/cpu/wavelet_cpu.cpp':
            '5d2ad326532558fbae9dc30655707bc68cd21c606738a08e8ed25f20163d32c3',
        'tests/test_filmscan3_geometry.cpp':
            '3f9bbeb405aa11bba38007037cb5f5903196f9063098dc32e426d9db8fdce252',
        'tests/test_public_header.c':
            '14260242ad7ab40e7bd6d8a83800cefbf4f70086629d82a5ad89d68899af19c0',
        'tests/test_public_header.cpp':
            '5ababc31e72d67637ed972199013acfa268586d5b3261d859681f8610d0652b6',
        'tests/test_wavelet_cpu_bounds.cpp':
            'e51b767094a56e63e7ce3de246a025d761891a80923b5de0fde8ec3f0256237d',
    }
    ENCODER_SOURCE_PINS = {
        'CMakeLists.txt':
            '4e3692d68c6ec608006ece8d081f1c29c4344acce49be4c30382d97ff5b4b1c0',
        'ci/run_standalone.py':
            '283a6d502f8d078d593b05afd9ad5544acfb71ef496726716ede565d7973f5fe',
        'ci/test_standalone_gate.py':
            'd97d6729cf337dc39f5a368addbf045462822146e578333438346c743f18e50e',
        'include/hypercine/filmscan3.h':
            '5c801b77eccff07c8d68b4e5ce25e23ba587a63d5db0e2a668946d6cb3decf45',
        'src/core/encoder_backend_selection.cpp':
            '5486e3a30683e6f6a3f8dbf585142891854ed2f8633699bc20d1412f349697be',
        'src/core/encoder_backend_selection.h':
            '3b25d4a2270c9b6129ec5fd6616622102858b6542958e1cc551445222d6e0bf3',
        'src/core/filmscan3_backend.h':
            '743b784502b5ef5fccccbc085fd233970e65ccdbf8ec681c9d588e47390dded2',
        'src/core/filmscan3_encoder.cpp':
            '3a9cf2562eaf2e211fd2c55c9d324c7b6dbe5c4cddcd21d673985a5e351a00a9',
        'tests/test_encoder_ownership.cpp':
            '433cfe05d744a148f2df311f6e84b402255a0896fdcba39f0acf379333a135cf',
    }
    SHARED_BUILD_KEYS = (
        'CMakeLists.txt', 'ci/run_standalone.py',
        'ci/test_standalone_gate.py')
    SHARED_EVIDENCE_KEYS = (
        'include/hypercine/hypercine.h', 'include/hypercine/wavelet.h',
        'src/cpu/wavelet_cpu.cpp', 'tests/test_public_header.c',
        'tests/test_public_header.cpp', 'tests/test_wavelet_cpu_bounds.cpp')
    SUPERSEDED_RECORD = (
        'docs/validation/ENCODER_OWNERSHIP_371_20261112.json',
        6000,
        'c0437e56e945aaa6195da59bd2ac88b1ffeb1078b3e859b950f8a6f3b82cfbc4',
        133)
    CPU_PLATFORM = {
        'os': 'Linux', 'architecture': 'x86_64',
        'compiler': 'g++ (Debian 14.2.0-19) 14.2.0',
        'cmake': 'cmake version 3.31.6', 'python': '3.12.14',
        'ffmpeg': 'ffmpeg version 7.1.5-0+deb13u1'}
    CPU_SANITIZER_FLAGS = [
        '-O1', '-g', '-fsanitize=address,undefined',
        '-fno-sanitize-recover=all', '-fno-omit-frame-pointer']
    CPU_EXCLUDED_CLAIMS = [
        'Native Windows/MSVC execution', 'Native ARM64/NEON execution',
        'CUDA/Metal execution', 'GoPro SDK qualification',
        'Private golden corpus replay',
        'SMPTE VC-5 or product-release qualification',
        'Performance improvement']
    FUNDAMENTAL_ENVIRONMENT = {
        'system': 'Linux', 'architecture': 'x86_64',
        'compiler': 'GCC 14.2.0', 'cmake_ctest': '3.31.6',
        'python': '3.12.14', 'ffmpeg_ffprobe': '7.1.5-0+deb13u1',
        'generator': 'Unix Makefiles', 'build_type': 'Release',
        'ctest_parallel_level': 2,
        'temporary_media': 'Dedicated filesystem-backed directory; local '
                           'value not published'}
    FUNDAMENTAL_CMAKE_OPTIONS = {
        'HYPERCINE_BUILD_STANDALONE': 'ON',
        'HYPERCINE_BUILD_UPSTREAM': 'OFF',
        'HYPERCINE_ENABLE_CUDA': 'OFF',
        'HYPERCINE_ENABLE_METAL': 'OFF',
        'HYPERCINE_ENABLE_VULKAN': 'OFF',
        'HYPERCINE_BUILD_TESTS': 'ON',
        'HYPERCINE_BUILD_BENCHMARKS': 'OFF',
        'HYPERCINE_REQUIRE_EXTERNAL_DECODE': 'ON',
        'CMAKE_EXPORT_COMPILE_COMMANDS': 'ON'}
    FUNDAMENTAL_SOURCES = [
        {'pr': 365,
         'commit': '8dcb15c2e82e1d1dd7757ad68d4a9655ac54250e',
         'tree': '1c9633fa145edec42b299d92a9cb4e8305fc49e4',
         'changed_files': 5},
        {'pr': 366,
         'commit': 'cc8e11159fe37d01e7950feb5160bf4735bf4225',
         'tree': '274d3822da35ac651478b50ddf9c54952409fa77',
         'changed_files': 11},
        {'pr': 368,
         'commit': 'a0afd29703f006b84f5d662de7c701c9bd7638c6',
         'tree': '21a3a12ff5fc1ff4f4505e743cc770fc4e78f596',
         'changed_files': 13},
    ]
    FUNDAMENTAL_ARTIFACTS = {
        'standalone-results.xml':
            '62adddb277e6303d134c1ae3292a5d9e7639fd1281d3ed01f504c46c58fef835',
        'standalone-gate.json':
            '994ef6a7f162d439b1934adb79136ab2c5cc59dfe951ffa2d39d3d3a21ed536d',
        'geometry-p4/geometry.json':
            '62e2611a99f3b12a6b1e94dee7f13ebbf14414720ad394f65965bcb40533e15e',
        'sanitized_full_ctest_log':
            '9ed269c90fff0fb57cfd5c47cb17d87da1f4fb0a4bea16f2acfb16eb7e84ec53'}
    FUNDAMENTAL_NOT_RUN = [
        'Native Windows/MSVC', 'Native ARM64/NEON',
        'Native Metal/CUDA/Vulkan execution',
        'Private original-SDK replay', 'LeakSanitizer',
        'Full-suite ASan/UBSan (focused CPU evidence belongs to PR366)',
        'Hosted GitHub Actions acceptance', 'Performance improvement',
        'SMPTE VC-5 conformance', 'Main merge or release']
    FUNDAMENTAL_RECEIPT_NOTES = [
        '130 is the combined CTest registration count, not the sum of '
        'overlapping candidate runs.',
        'Raw logs and synthetic media remain outside Git.',
        'Source union independently reviewed; all 23 nonshared contributed '
        'files are byte-identical and three shared files preserve the '
        'additive gate union.']
    INTEGRATION_ENVIRONMENT = {
        'system': 'Linux', 'architecture': 'x86_64',
        'compiler': 'GCC 14.2.0', 'cmake': '3.31.6',
        'python': '3.12.14', 'ffmpeg': '7.1.5-0+deb13u1'}
    INTEGRATION_FOCUSED = {
        'oracle_normal': 23, 'oracle_optimized': 23,
        'upstream_normal': 26, 'upstream_optimized': 26,
        'routing_policy': 57, 'workflow_event_matrix': 48,
        'all_passed': True,
        'replay_and_mutation': {
            'retained': {
                'exit': 0, 'samples': 3,
                'log_sha256': 'b957a8dfd3f15624aa984ae55c5f2d05867f4d40'
                              '896b6d2b6902ac443bfeac1c'},
            'eight-record-log': {
                'exit': 0, 'samples': 3,
                'log_sha256': '5e92330e17d33318df346cdf7737c8c677f1a7f7'
                              'c25830351c8c742fc9f1463c'},
            'ffmpeg-failure': {
                'exit': 1, 'child_secrets_suppressed': True,
                'report_absent': True},
            'ffprobe-failure': {
                'exit': 1, 'child_secrets_suppressed': True,
                'report_absent': True},
            'mutation_controls': {
                'double_read': 'KILLED_expected_second_read_assertion',
                'overwrite': 'KILLED_expected_no_clobber_assertion',
                'source_files_modified': False}}}
    INTEGRATION_LOG_HASHES = {
        '370-full-ctest.log':
            '222213f3ba4bdc8240601666f124aa16983418833122e87bc40323bac1e2c251',
        '370-oracle-normal.log':
            '75ad69161f3c55f557abc03bd59bd4c536c3ecbaa5e9500a62e73d2c20ad6949',
        '370-oracle-optimized.log':
            '1c7e3b26097e933817c37747be23411fc7b097878a5147c7d2f22310047de6a6',
        '370-upstream.log':
            '4b05811b5e32998ef5e3e0a713352e8856daf42129376b2368d229b8625dbd2e',
        '370-upstream-optimized.log':
            'c2f3e50539fdec2b8727cbcf616a9f523a2346efd54b62320b41b123a331f046',
        '370-routing-qualified-temp.log':
            '20394e86b01986ead8de5d16596d8e5e04a50fb29dc97892229e1e0fe276ebef',
        '370-event-matrix.log':
            '95e649dfc0ddfbef772cf265ab35394dc27c73ba0694e32c1fd458d9172ef149',
        '370-privacy.log':
            'b665ea0f3c439cfb3fd3ce82169e47bfe5a575540a66ad980329f15a22ae67e5'}
    INTEGRATION_PRIVACY = {
        'status': 'BLOCKED', 'commits_scanned': 31,
        'finding': 'POSSIBLE_CREDENTIAL',
        'historical_commit':
            'ec35f3c59ee11cfbb69a46657f97c4a57f597451',
        'path': 'tests/test_compare_sdk_oracle.py', 'line': 214,
        'classification':
            'Synthetic URL-rejection test marker; no live secret identified',
        'current_head_uses_accepted_placeholder': True,
        'historical_added_text_still_rejected': True,
        'guard_bypassed': False, 'history_rewritten': False}
    INTEGRATION_EXCLUDED_ATTEMPT = {
        'routing_initial': '38 errors from untrusted workspace ancestor '
                           'permissions; rerun only these small tests in '
                           'owner-private temporary directory passed; no '
                           'shared permission changes'}
    INTEGRATION_NOT_RUN = [
        'Windows/MSVC', 'macOS/ARM64/NEON/Metal', 'CUDA/Vulkan',
        'private original-SDK replay', 'hosted Actions']
    ENCODER_ENVIRONMENT = {
        'system': 'Windows', 'architecture': 'x86_64',
        'compiler': 'MSVC 19.44.35229.0', 'configuration': 'Release',
        'python': '3.12.10', 'cmake': '3.31.12',
        'ffmpeg': '9.0.2-essentials_build-www.gyan.dev'}
    ENCODER_FULL_GATE = {
        'registered': 181, 'passed': 181, 'failed': 0, 'errors': 0,
        'skipped': 0, 'ctest_seconds': 2081.48, 'wall_seconds': 2096,
        'ctest_parallel_jobs': 1, 'external_decode_required': True,
        'source_unchanged': True, 'fingerprints_verified': 9,
        'log_sha256':
            '3ebc7616d56e2277e26e96a161c665f08c06ce2725d0bd89c5ee61e9f3e13333',
        'command': 'python ci/run_standalone.py --build-dir build-371-s1 '
                   '--system Windows --machine x86_64',
        'timing_context': 'Serial local qualification on an otherwise idle '
                          'host; not a throughput benchmark'}
    ENCODER_LIMITATIONS = [
        'Native Metal move and resource destruction are NOT_RUN on this '
        'CPU-only host.',
        'Native CUDA move, device switching and completion-failure transfer '
        'are NOT_RUN.',
        'Cross-thread moves and same-object concurrency stay outside the '
        'contract.',
        'The 120-frame manifest replay, the Windows-SDK oracle and macOS '
        'are NOT_RUN.',
        'The marker is a gate re-baseline on a second host, not a '
        're-measurement of the Linux record, and no codec, performance or '
        'conformance claim follows.']
    LINKS = {
        'docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md': (
            'https://github.com/louis-0hrs/HyperCine/issues/364',
            'https://github.com/louis-0hrs/HyperCine/pull/366',
            'https://github.com/louis-0hrs/HyperCine/pull/365',
            'https://github.com/louis-0hrs/HyperCine/pull/368',
            'https://github.com/louis-0hrs/HyperCine/issues/367',
            'https://github.com/louis-0hrs/HyperCine/issues/367',
            'https://github.com/louis-0hrs/HyperCine/pull/361',
            'https://github.com/louis-0hrs/HyperCine/pull/365',
            'ENCODER_GEOMETRY_BINDING.md',
            'https://github.com/louis-0hrs/HyperCine/pull/366',
            'validation/CPU_API_BOUNDARIES_20261111.md',
            'validation/cpu-api-boundaries-20261111.json',
            'https://github.com/louis-0hrs/HyperCine/pull/368',
            'validation/frozen_reference_gates_363.md',
            'validation/frozen_reference_gates_363.json',
            'validation/fundamental-integration-20261111.json',
        ),
        'docs/validation/CPU_API_BOUNDARIES_20261111.md': (
            'https://github.com/louis-0hrs/HyperCine/issues/362',
            'cpu-api-boundaries-20261111.json',
        ),
    }
    PREFIX = 'Fundamental safety receipts content'

    @classmethod
    def check_superseded_record(cls, root):
        relative, byte_length, digest, line_count = cls.SUPERSEDED_RECORD
        data = cls.check_file_bytes(
            relative, cls.check_content_file_bytes(root, relative),
            byte_length, digest, line_count)
        record = cls.load_json(relative, data.decode('utf-8'))
        sources = record.get('source_sha256')
        cls.require_hashes(sources, 'superseded encoder source')
        cls.require(tuple(sorted(sources)) == tuple(sorted(
            cls.ENCODER_SOURCE_PINS)),
            'superseded encoder source key set drift')
        gate = record.get('full_gate')
        cls.require(isinstance(gate, dict)
                    and gate.get('registered') == 128
                    and gate.get('passed') == 128
                    and gate.get('ctest_seconds') == 355.83,
                    'superseded encoder full gate drift')
        return record

    @classmethod
    def check_cpu_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        cpu = documents[cls.CPU_JSON]
        require(cpu.get('copyright') == cls.COPYRIGHT,
                'cpu copyright drift')
        require(cpu.get('license') == cls.LICENSE, 'cpu license drift')
        require_int(cpu.get('issue'), 362, 'cpu issue drift')
        require(cpu.get('date') == '2026-11-11', 'cpu date drift')
        require(cpu.get('scope')
                == 'Direct public scalar CPU wavelet bounds/allocation '
                   'status and main-header C/C++ compatibility; no NEON or '
                   'GPU runtime edits.',
                'cpu scope drift')
        binding = cpu.get('source_binding')
        require(isinstance(binding, dict), 'cpu binding type drift')
        require(binding.get('base_commit') == cls.MAIN_BASE,
                'cpu base commit drift')
        require(binding.get('candidate')
                == 'Uncommitted candidate bound by the changed-file SHA-256 '
                   'inventory below; base commit alone is not the tested '
                   'source.',
                'cpu candidate drift')
        require(binding.get('branch')
                == 'audit/cpu-wavelet-boundaries-20261111',
                'cpu branch drift')
        sources = binding.get('changed_files_sha256')
        cls.require_hashes(sources, 'cpu source')
        require_int(len(sources), 9, 'cpu source count drift')
        for relative, digest in cls.CPU_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'cpu source pin drift: ' + relative)
        require(binding.get('upstream_unchanged') is True,
                'cpu upstream unchanged drift')
        require(cpu.get('platform') == cls.CPU_PLATFORM,
                'cpu platform drift')
        standalone = cpu.get('strict_standalone')
        require(isinstance(standalone, dict),
                'cpu standalone type drift')
        require(standalone.get('status') == 'PASS',
                'cpu standalone status drift')
        require(standalone.get('build') == 'Release',
                'cpu standalone build drift')
        require(standalone.get('external_decode_required') is True,
                'cpu standalone external decode drift')
        require_int(standalone.get('registered'), 128,
                    'cpu standalone registered')
        require_int(standalone.get('passed'), 128,
                    'cpu standalone passed')
        require_int(standalone.get('failed'), 0,
                    'cpu standalone failed')
        require_int(standalone.get('skipped'), 0,
                    'cpu standalone skipped')
        require(standalone.get('elapsed_seconds') == 222.67,
                'cpu standalone seconds drift')
        require(standalone.get('sanitized_ctest_summary_sha256')
                == 'fb39815304e7f02068233727c0f389c2ba1a5fb0e5dc47f3a70'
                   'b591c8086c455',
                'cpu standalone summary drift')
        tests = standalone.get('tests')
        require(isinstance(tests, list) and len(tests) == 128,
                'cpu standalone tests drift')
        names = []
        for row in tests:
            require(isinstance(row, dict)
                    and tuple(sorted(row))
                    == ('name', 'seconds', 'status'),
                    'cpu standalone test row drift')
            require(isinstance(row.get('name'), str) and row['name'],
                    'cpu standalone test name drift')
            require(row.get('status') == 'PASS',
                    'cpu standalone test status drift')
            require(isinstance(row.get('seconds'), (int, float))
                    and type(row.get('seconds')) is not bool
                    and row['seconds'] >= 0,
                    'cpu standalone test seconds drift')
            names.append(row['name'])
        require(len(set(names)) == 128
                and names[0] == 'independent_ffmpeg_1080_contract'
                and names[-1] == 'scalar_inverse_replay_contract'
                and 'wavelet_cpu_bounds' in names
                and 'public_header_c' not in names,
                'cpu standalone test names drift')
        focused = cpu.get('focused')
        require(focused == {
            'status': 'PASS', 'rejected_calls': 116,
            'valid_padded_transforms': 6,
            'scratch_allocation_failures_with_cleanup_and_retry': 4,
            'stdout': 'PASS: 116 rejected calls before allocation/stores, '
                      'six valid padded transforms, four scratch allocation '
                      'failures with cleanup and retry',
            'stdout_sha256': 'ea855299d85e525fb897e6be08e55f01460aad69b'
                             '44c2f447a7193fc86ce92ce'},
            'cpu focused drift')
        sanitizers = cpu.get('sanitizers')
        require(isinstance(sanitizers, dict),
                'cpu sanitizers type drift')
        require(sanitizers.get('address_sanitizer') == 'PASS'
                and sanitizers.get('undefined_behavior_sanitizer') == 'PASS'
                and sanitizers.get('flags') == cls.CPU_SANITIZER_FLAGS
                and sanitizers.get('environment') == {
                    'ASAN_OPTIONS': 'detect_leaks=0'}
                and sanitizers.get('stdout_sha256')
                == 'ea855299d85e525fb897e6be08e55f01460aad69b44c2f447a71'
                   '93fc86ce92ce'
                and sanitizers.get('leak_sanitizer')
                == 'NOT RUN: runtime reports LeakSanitizer does not work '
                   'under ptrace. Only leak detection was disabled; '
                   'test-local live-allocation accounting passed.',
                'cpu sanitizers drift')
        header = cpu.get('header_smoke')
        require(header == {
            'C11_O0_compile_link_run': 'PASS',
            'CXX17_O0_compile_link_run': 'PASS',
            'sdk_mode_ctest_registration': [
                'public_header_c', 'public_header_cpp'],
            'standalone_registration':
                'Intentionally absent because the main header exposes '
                'frozen SDK types; standalone remains SDK-free.'},
            'cpu header smoke drift')
        require(cpu.get('inventory_guard') == {
            'status': 'PASS', 'unittest_methods': 32},
            'cpu inventory guard drift')
        require(cpu.get('excluded_claims') == cls.CPU_EXCLUDED_CLAIMS,
                'cpu excluded claims drift')

    @classmethod
    def check_fundamental_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        fundamental = documents[cls.FUNDAMENTAL_JSON]
        require(fundamental.get('schema_version') == 1,
                'fundamental schema drift')
        require(fundamental.get('license') == cls.LICENSE,
                'fundamental license drift')
        require(fundamental.get('copyright') == cls.COPYRIGHT,
                'fundamental copyright drift')
        require_int(fundamental.get('audit_issue'), 364,
                    'fundamental audit issue drift')
        require(fundamental.get('execution_date_utc') == '2026-11-11',
                'fundamental date drift')
        require(fundamental.get('status') == 'LOCAL_LINUX_STANDALONE_PASS',
                'fundamental status drift')
        binding = fundamental.get('source_binding')
        require(isinstance(binding, dict),
                'fundamental binding type drift')
        require(binding.get('base_commit') == cls.MAIN_BASE,
                'fundamental base commit drift')
        require(binding.get('scope')
                == 'Combined working-tree source bytes tested before '
                   'documentation-only finalization; publication verifies '
                   'exact Git tree identity.',
                'fundamental binding scope drift')
        sources = binding.get('source_sha256')
        cls.require_hashes(sources, 'fundamental source')
        require_int(len(sources), 21, 'fundamental source count drift')
        for relative, digest in cls.FUNDAMENTAL_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'fundamental source pin drift: ' + relative)
        require(binding.get('post_run_fingerprints_verified') is True,
                'fundamental post-run fingerprints drift')
        provenance = fundamental.get('integration_provenance')
        require(isinstance(provenance, dict),
                'fundamental provenance type drift')
        require(provenance.get('sources') == cls.FUNDAMENTAL_SOURCES,
                'fundamental provenance sources drift')
        require_int(provenance.get('contributed_files'), 26,
                    'fundamental contributed files drift')
        require_int(provenance.get('byte_exact_files'), 23,
                    'fundamental byte exact files drift')
        require(provenance.get('shared_reconciled_files')
                == list(cls.SHARED_BUILD_KEYS),
                'fundamental shared reconciled drift')
        require(provenance.get('independent_union_review') == 'SCOPED_ACCEPT',
                'fundamental union review drift')
        require_int(provenance.get('required_names'), 88,
                    'fundamental required names drift')
        require_int(provenance.get('standalone_guard_methods'), 34,
                    'fundamental guard methods drift')
        require_int(provenance.get('standalone_guard_tests'), 33,
                    'fundamental guard tests drift')
        require(fundamental.get('environment') == cls.FUNDAMENTAL_ENVIRONMENT,
                'fundamental environment drift')
        require(fundamental.get('cmake_options')
                == cls.FUNDAMENTAL_CMAKE_OPTIONS,
                'fundamental cmake options drift')
        validation = fundamental.get('validation')
        require(isinstance(validation, dict),
                'fundamental validation type drift')
        for key in ('registered', 'passed', 'required_names',
                    'standalone_guard_methods', 'standalone_guard_tests'):
            expected = {'registered': 130, 'passed': 130,
                        'required_names': 88,
                        'standalone_guard_methods': 34,
                        'standalone_guard_tests': 33}[key]
            require_int(validation.get(key), expected,
                        'fundamental validation ' + key)
        for key in ('failed', 'errors', 'skipped'):
            require_int(validation.get(key), 0,
                        'fundamental validation ' + key)
        require(validation.get('wall_seconds') == 188.3,
                'fundamental validation seconds drift')
        require(validation.get('registered_and_completed_names_equal') is True,
                'fundamental validation names equal drift')
        require(validation.get('all_test_status_run') is True,
                'fundamental validation status drift')
        names = validation.get('test_names')
        require(isinstance(names, list) and len(names) == 130
                and names == sorted(names) and len(set(names)) == 130
                and names[0] == 'cpu_isa_selection'
                and names[-1] == 'windows_sdk_corpus_contract'
                and 'wavelet_cpu_bounds' in names
                and 'public_header_c' not in names,
                'fundamental validation test names drift')
        external = fundamental.get('external_decode')
        require(external == {
            'geometry': [3840, 2160], 'independent_4k_decodes': 19,
            'sequence_frames': 16, 'sequence_pixel_identity': 'PASS',
            'minimum_finite_p10_psnr_db': 52.32134949615484,
            'sequence_120_frame_manifest': 'PASS',
            'source_sdk': 'REFERENCE_BLOCKED',
            'eight_k': 'PENDING_8K'},
            'fundamental external decode drift')
        require(fundamental.get('upstream') == {
            'original_commit': cls.FROZEN_UPSTREAM_BASELINE,
            'tree': cls.FROZEN_UPSTREAM_TREE, 'modified': False},
            'fundamental upstream drift')
        artifacts = fundamental.get('artifact_sha256')
        cls.require_hashes(artifacts, 'fundamental artifact')
        require(artifacts == cls.FUNDAMENTAL_ARTIFACTS,
                'fundamental artifact pins drift')
        require(fundamental.get('not_run_or_not_claimed')
                == cls.FUNDAMENTAL_NOT_RUN,
                'fundamental not run drift')
        require(fundamental.get('receipt_notes')
                == cls.FUNDAMENTAL_RECEIPT_NOTES,
                'fundamental receipt notes drift')

    @classmethod
    def check_integration_receipt(cls, documents):
        require = cls.require
        require_int = cls.require_int
        integration = documents[cls.INTEGRATION_JSON]
        require(integration.get('schema_version') == 1,
                'integration schema drift')
        require(integration.get('copyright') == cls.COPYRIGHT,
                'integration copyright drift')
        require(integration.get('license') == cls.LICENSE,
                'integration license drift')
        require(integration.get('review_date') == '2026-11-12',
                'integration date drift')
        require_int(integration.get('pr'), 370, 'integration pr drift')
        source = integration.get('source')
        require(source == {
            'head': '5eb3ac9b8543ab155782a7e962a66cff6d984a02',
            'tree': '503fc5824c9937b763f69c842bcf2b2da5bc7433',
            'main': cls.MAIN_BASE,
            'audit_parent': cls.AUDIT_PARENT,
            'oracle_parent': cls.ORACLE_COMMIT,
            'only_changes_from_audit': [
                'docs/WINDOWS_STANDALONE_ORACLE.md',
                'tests/compare_sdk_oracle.py',
                'tests/test_compare_sdk_oracle.py'],
            'oracle_files_byte_identical': True,
            'frozen_upstream_tree': cls.FROZEN_UPSTREAM_TREE,
            'source_unchanged_after_run': True},
            'integration source drift')
        require(integration.get('environment')
                == cls.INTEGRATION_ENVIRONMENT,
                'integration environment drift')
        require(integration.get('strict_standalone') == {
            'registered': 130, 'completed': 130, 'passed': 130,
            'failed': 0, 'skipped': 0, 'errors': 0,
            'wall_seconds': 220.18, 'external_decode_required': True},
            'integration standalone drift')
        require(integration.get('focused') == cls.INTEGRATION_FOCUSED,
                'integration focused drift')
        logs = integration.get('sanitized_log_sha256')
        cls.require_hashes(logs, 'integration log')
        require(logs == cls.INTEGRATION_LOG_HASHES,
                'integration log pins drift')
        require(integration.get('privacy') == cls.INTEGRATION_PRIVACY,
                'integration privacy drift')
        require(integration.get('excluded_attempt')
                == cls.INTEGRATION_EXCLUDED_ATTEMPT,
                'integration excluded attempt drift')
        require(integration.get('not_run') == cls.INTEGRATION_NOT_RUN,
                'integration not run drift')
        require(integration.get('status') == 'LINUX_PASS_PUBLICATION_BLOCKED',
                'integration status drift')

    @classmethod
    def check_encoder_receipt(cls, root, documents):
        require = cls.require
        require_int = cls.require_int
        encoder = documents[cls.ENCODER_JSON]
        require(encoder.get('copyright') == cls.COPYRIGHT,
                'encoder copyright drift')
        require(encoder.get('license') == cls.LICENSE,
                'encoder license drift')
        require_int(encoder.get('tracking_issue'), 371,
                    'encoder tracking issue drift')
        require(encoder.get('slice') == 'S1', 'encoder slice drift')
        require(encoder.get('base_commit')
                == '6a3924844fa2455bc271f6e6ddffca64faf7b366',
                'encoder base commit drift')
        require(encoder.get('source_sha256_basis')
                == 'Windows worktree bytes at base_commit with CRLF line '
                   'endings',
                'encoder source basis drift')
        require(encoder.get('runtime_evidence_basis')
                == 'Author-recorded Windows execution, timings and retained '
                   'raw-log hash at base_commit. The private raw log was '
                   'not independently reviewed here.',
                'encoder runtime basis drift')
        require(encoder.get('independent_linux_receipt')
                == 'https://github.com/louis-0hrs/HyperCine/pull/510'
                   '#issuecomment-7661372465',
                'encoder linux receipt drift')
        require(encoder.get('independent_linux_receipt_scope')
                == 'Linux/GCC, 181/181 at earlier Draft head '
                   'ff8694a0e02fd125eae2fc46eb65b0501fd532b9; a separate '
                   'source tree and platform.',
                'encoder linux scope drift')
        sources = encoder.get('source_sha256')
        cls.require_hashes(sources, 'encoder source')
        require_int(len(sources), 9, 'encoder source count drift')
        for relative, digest in cls.ENCODER_SOURCE_PINS.items():
            require(sources.get(relative) == digest,
                    'encoder source pin drift: ' + relative)
        require(encoder.get('environment') == cls.ENCODER_ENVIRONMENT,
                'encoder environment drift')
        require(encoder.get('full_gate') == cls.ENCODER_FULL_GATE,
                'encoder full gate drift')
        require(encoder.get('focused_gate') == 'encoder_move_ownership',
                'encoder focused gate drift')
        require(encoder.get('superseded_record') == cls.SUPERSEDED_RECORD[0],
                'encoder superseded record drift')
        require(encoder.get('registered_since_recorded_base')
                == 'The 2026-11-12 record counts 128 CTests at base '
                   'dca0c07; this run registers 181 at main 6a39248. This '
                   'slice adds no test, registration or source change, '
                   'and does not investigate the delta.',
                'encoder registered delta drift')
        require(encoder.get('limitations') == cls.ENCODER_LIMITATIONS,
                'encoder limitations drift')
        require(encoder.get('measurement')
                == 'The Windows run at base_commit predates #506. The '
                   'registered and passed counts are '
                   'ci/run_standalone.py\'s own registration check and '
                   'JUnit report; the gate refuses a missing, duplicate or '
                   'skipped test and verifies the frozen upstream tree '
                   'before running. The raw log stays outside Git; only '
                   'its SHA-256 is recorded.',
                'encoder measurement drift')
        superseded = cls.check_superseded_record(root)
        require(superseded.get('source_sha256') != sources
                and all(superseded['source_sha256'][key] != digest
                        for key, digest in sources.items()),
                'encoder superseded source overlap drift')
        require(superseded.get('tracking_issue') == 371
                and superseded.get('focused_gate')
                == 'encoder_move_ownership',
                'encoder superseded identity drift')

    @classmethod
    def check_shared_pins(cls, documents):
        require = cls.require
        cpu = documents[cls.CPU_JSON]
        fundamental = documents[cls.FUNDAMENTAL_JSON]
        integration = documents[cls.INTEGRATION_JSON]
        encoder = documents[cls.ENCODER_JSON]
        cpu_sources = cpu.get('source_binding', {}).get(
            'changed_files_sha256', {})
        fundamental_sources = fundamental.get('source_binding', {}).get(
            'source_sha256', {})
        require(cpu.get('source_binding', {}).get('base_commit')
                == cls.MAIN_BASE
                and fundamental.get('source_binding', {}).get('base_commit')
                == cls.MAIN_BASE
                and integration.get('source', {}).get('main') == cls.MAIN_BASE
                and integration.get('source', {}).get('audit_parent')
                == cls.AUDIT_PARENT,
                'shared main base drift')
        require(fundamental.get('upstream', {}).get('tree')
                == cls.FROZEN_UPSTREAM_TREE
                and integration.get('source', {}).get('frozen_upstream_tree')
                == cls.FROZEN_UPSTREAM_TREE,
                'shared frozen upstream drift')
        require(tuple(sorted(cpu_sources)) == tuple(sorted(
            cls.CPU_SOURCE_PINS))
                and tuple(sorted(fundamental_sources)) == tuple(sorted(
                    cls.FUNDAMENTAL_SOURCE_PINS)),
                'shared source key set drift')
        require(all(cpu_sources.get(relative)
                    == cls.CPU_SOURCE_PINS[relative]
                    for relative in cls.CPU_SOURCE_PINS),
                'cpu source pins not bound')
        require(all(fundamental_sources.get(relative)
                    == cls.FUNDAMENTAL_SOURCE_PINS[relative]
                    for relative in cls.FUNDAMENTAL_SOURCE_PINS),
                'fundamental source pins not bound')
        require(all(cpu_sources.get(relative)
                    == fundamental_sources.get(relative)
                    for relative in cls.SHARED_EVIDENCE_KEYS),
                'shared cpu/fundamental evidence pins drift')
        require(all(cpu_sources.get(relative)
                    != fundamental_sources.get(relative)
                    for relative in cls.SHARED_BUILD_KEYS),
                'shared cpu/fundamental build pins drift')
        require(tuple(sorted(encoder.get('source_sha256', {})))
                == tuple(sorted(cls.ENCODER_SOURCE_PINS)),
                'encoder source key set drift')
        require(cpu.get('strict_standalone', {}).get(
                    'sanitized_ctest_summary_sha256')
                == 'fb39815304e7f02068233727c0f389c2ba1a5fb0e5dc47f3a70'
                   'b591c8086c455'
                and cpu.get('strict_standalone', {}).get('registered')
                == cpu.get('strict_standalone', {}).get('passed') == 128,
                'cpu summary pin drift')
        require(fundamental.get('validation', {}).get('registered')
                == fundamental.get('validation', {}).get('passed') == 130
                and integration.get('strict_standalone', {}).get(
                    'registered') == 130
                and integration.get('strict_standalone', {}).get(
                    'passed') == 130
                and encoder.get('full_gate', {}).get('registered') == 181
                and encoder.get('full_gate', {}).get('passed') == 181,
                'shared standalone count drift')

    @classmethod
    def check_markdowns(cls, root, texts):
        cls.require_needles(
            'docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md',
            texts['docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md'], (
                '# Fundamental safety audit \u2014 11 November 2026',
                'Baseline: `main` commit `' + cls.MAIN_BASE + '`.',
                'Tracking: [#364](https://github.com/louis-0hrs/HyperCine/'
                'issues/364).',
                'original SDK commit: '
                + cls.FROZEN_UPSTREAM_BASELINE,
                'frozen tree:         ' + cls.FROZEN_UPSTREAM_TREE,
                '| Unmodified baseline `dca0c07` | 127/127 PASS, zero '
                'fail/skip | 393.90 s |',
                '| CPU API candidate #366 | 128/128 PASS, zero fail/skip '
                '| 222.67 s |',
                '| Combined candidate | 130/130 PASS, zero fail/skip | '
                '188.30 s |',
                'The coordinator branch `audit/fundamental-hardening-'
                '20261111` combines these',
                'independent source-union review verified all 26 '
                'contributed paths: 23 retain',
                'All 88 required test names',
                '`5cb19b6203a2a4ef8b9faed0a7b185d567b0b4ec11e224ccc6ce43b'
                '22815f0f9`',
                '`a498c795c82a57066bd0edc457957e0ff6dc24bca9a4e0a1d50d2'
                'e8039777e12`',
                'The FilmScan3 session stops after 65,535 frames: 36 '
                'minutes 24.5 seconds at',
                'Automatic TIMC currently admits only 30/1.',
                'ID `25220927`',
                '`' + cls.ORACLE_COMMIT + '`',
                '23 unittest methods passed normally and 23 passed under '
                '`-O`.',
            ))
        cls.require_needles(
            'docs/validation/CPU_API_BOUNDARIES_20261111.md',
            texts['docs/validation/CPU_API_BOUNDARIES_20261111.md'], (
                '# CPU API boundary audit and validation \u2014 2026-11-11',
                '`' + cls.MAIN_BASE + '`.',
                '| Strict full standalone runner with external decode '
                'required | **128 registered, 128 PASS, 0 FAIL, 0 SKIP** |',
                '| Direct CPU boundary regression | **116 rejected calls**, '
                'six valid padded transforms, four injected scratch '
                'allocation failures with cleanup and successful retry |',
                'The full suite completed in 222.67 seconds;',
                '`wavelet_cpu_bounds` is mandatory in',
                'LeakSanitizer is NOT RUN',
                'Receipt SHA-256: `4671ac433a33551eab6934970fe306d4e2a44'
                'a382c41910240743cf3a964b1e7`.',
                '`fb39815304e7f02068233727c0f389c2ba1a5fb0e5dc47f3a70b591'
                'c8086c455`.',
                'The [sanitized execution receipt](cpu-api-boundaries-'
                '20261111.json) records the',
            ))
        for relative in cls.MARKDOWN_FILES:
            cls.check_links(root, relative, texts[relative])

    @classmethod
    def check_structure(cls, root, documents, texts):
        require = cls.require
        require(isinstance(documents, dict)
                and tuple(sorted(documents)) == cls.JSON_FILES,
                'receipt document set drift')
        require(isinstance(texts, dict)
                and tuple(sorted(texts)) == cls.MARKDOWN_FILES,
                'markdown document set drift')
        for relative in cls.JSON_FILES:
            document = documents[relative]
            require(isinstance(document, dict),
                    'JSON object drift: ' + relative)
            require(tuple(sorted(document)) == cls.JSON_KEYS[relative],
                    'top-level key drift: ' + relative)
        for relative in cls.MARKDOWN_FILES:
            require(isinstance(texts[relative], str),
                    'markdown type drift: ' + relative)
        cls.check_cpu_receipt(documents)
        cls.check_fundamental_receipt(documents)
        cls.check_integration_receipt(documents)
        cls.check_encoder_receipt(root, documents)
        cls.check_shared_pins(documents)
        cls.check_markdowns(root, texts)
        return documents, texts

    STRUCTURE_MUTATIONS = [
        ('cpu', ('issue',), 363),
        ('cpu', ('date',), '2026-11-12'),
        ('cpu', ('scope',), 'other'),
        ('cpu', ('source_binding', 'base_commit'), '0' * 40),
        ('cpu', ('source_binding', 'candidate'), 'other'),
        ('cpu', ('source_binding', 'branch'), 'other'),
        ('cpu', ('source_binding', 'changed_files_sha256',
                 'CMakeLists.txt'), '0' * 64),
        ('cpu', ('source_binding', 'changed_files_sha256', 'unlisted.txt'),
         '0' * 64),
        ('cpu', ('source_binding', 'upstream_unchanged'), False),
        ('cpu', ('platform', 'compiler'), 'other'),
        ('cpu', ('platform', 'ffmpeg'), 'other'),
        ('cpu', ('strict_standalone', 'status'), 'FAIL'),
        ('cpu', ('strict_standalone', 'build'), 'Debug'),
        ('cpu', ('strict_standalone', 'external_decode_required'), False),
        ('cpu', ('strict_standalone', 'registered'), 127),
        ('cpu', ('strict_standalone', 'passed'), 127),
        ('cpu', ('strict_standalone', 'failed'), 1),
        ('cpu', ('strict_standalone', 'skipped'), 1),
        ('cpu', ('strict_standalone', 'elapsed_seconds'), 222.68),
        ('cpu', ('strict_standalone', 'sanitized_ctest_summary_sha256'),
         '0' * 64),
        ('cpu', ('strict_standalone', 'tests'), 'POP'),
        ('cpu', ('strict_standalone', 'tests', 0, 'status'), 'FAIL'),
        ('cpu', ('strict_standalone', 'tests', 0, 'seconds'), -1),
        ('cpu', ('strict_standalone', 'tests', 0, 'name'), 'other'),
        ('cpu', ('strict_standalone', 'tests', 5, 'name'), 'other'),
        ('cpu', ('strict_standalone', 'tests', 0), 'POP'),
        ('cpu', ('focused', 'status'), 'FAIL'),
        ('cpu', ('focused', 'rejected_calls'), 115),
        ('cpu', ('focused', 'valid_padded_transforms'), 5),
        ('cpu', ('focused',
                 'scratch_allocation_failures_with_cleanup_and_retry'), 3),
        ('cpu', ('focused', 'stdout'), 'other'),
        ('cpu', ('focused', 'stdout_sha256'), '0' * 64),
        ('cpu', ('sanitizers', 'address_sanitizer'), 'FAIL'),
        ('cpu', ('sanitizers', 'undefined_behavior_sanitizer'), 'FAIL'),
        ('cpu', ('sanitizers', 'flags'), 'POP'),
        ('cpu', ('sanitizers', 'environment', 'ASAN_OPTIONS'), 'other'),
        ('cpu', ('sanitizers', 'stdout_sha256'), '0' * 64),
        ('cpu', ('sanitizers', 'leak_sanitizer'), 'other'),
        ('cpu', ('header_smoke', 'C11_O0_compile_link_run'), 'FAIL'),
        ('cpu', ('header_smoke', 'CXX17_O0_compile_link_run'), 'FAIL'),
        ('cpu', ('header_smoke', 'sdk_mode_ctest_registration'), 'POP'),
        ('cpu', ('header_smoke', 'sdk_mode_ctest_registration'), 'FLIP'),
        ('cpu', ('header_smoke', 'standalone_registration'), 'other'),
        ('cpu', ('inventory_guard', 'status'), 'FAIL'),
        ('cpu', ('inventory_guard', 'unittest_methods'), 31),
        ('cpu', ('excluded_claims',), 'POP'),
        ('cpu', ('excluded_claims',), 'FLIP'),
        ('cpu', ('source_binding',), 'POP'),
        ('cpu', ('platform',), 'POP'),
        ('fundamental', ('schema_version',), 2),
        ('fundamental', ('license',), 'other'),
        ('fundamental', ('copyright',), 'other'),
        ('fundamental', ('audit_issue',), 363),
        ('fundamental', ('execution_date_utc',), '2026-11-12'),
        ('fundamental', ('status',), 'PASS'),
        ('fundamental', ('source_binding', 'base_commit'), '0' * 40),
        ('fundamental', ('source_binding', 'scope'), 'other'),
        ('fundamental', ('source_binding', 'source_sha256',
                         'CMakeLists.txt'), '0' * 64),
        ('fundamental', ('source_binding', 'source_sha256', 'unlisted.txt'),
         '0' * 64),
        ('fundamental', ('source_binding', 'post_run_fingerprints_verified'),
         False),
        ('fundamental', ('integration_provenance', 'sources'), 'POP'),
        ('fundamental', ('integration_provenance', 'sources', 0, 'commit'),
         '0' * 40),
        ('fundamental', ('integration_provenance', 'sources', 1, 'tree'),
         '0' * 40),
        ('fundamental', ('integration_provenance', 'sources', 2,
                         'changed_files'), 12),
        ('fundamental', ('integration_provenance', 'contributed_files'), 25),
        ('fundamental', ('integration_provenance', 'byte_exact_files'), 22),
        ('fundamental', ('integration_provenance',
                         'shared_reconciled_files'), 'POP'),
        ('fundamental', ('integration_provenance',
                         'shared_reconciled_files'), 'FLIP'),
        ('fundamental', ('integration_provenance',
                         'independent_union_review'), 'REJECT'),
        ('fundamental', ('integration_provenance', 'required_names'), 87),
        ('fundamental', ('integration_provenance',
                         'standalone_guard_methods'), 33),
        ('fundamental', ('integration_provenance',
                         'standalone_guard_tests'), 32),
        ('fundamental', ('environment', 'compiler'), 'GCC 13.0'),
        ('fundamental', ('environment', 'ctest_parallel_level'), 1),
        ('fundamental', ('environment', 'temporary_media'), 'other'),
        ('fundamental', ('cmake_options', 'HYPERCINE_ENABLE_CUDA'), 'ON'),
        ('fundamental', ('validation', 'registered'), 129),
        ('fundamental', ('validation', 'passed'), 129),
        ('fundamental', ('validation', 'failed'), 1),
        ('fundamental', ('validation', 'errors'), 1),
        ('fundamental', ('validation', 'skipped'), 1),
        ('fundamental', ('validation', 'wall_seconds'), 188.4),
        ('fundamental', ('validation',
                         'registered_and_completed_names_equal'), False),
        ('fundamental', ('validation', 'required_names'), 87),
        ('fundamental', ('validation', 'standalone_guard_methods'), 33),
        ('fundamental', ('validation', 'standalone_guard_tests'), 32),
        ('fundamental', ('validation', 'all_test_status_run'), False),
        ('fundamental', ('validation', 'test_names'), 'POP'),
        ('fundamental', ('validation', 'test_names'), 'FLIP'),
        ('fundamental', ('external_decode', 'geometry'), 'POP'),
        ('fundamental', ('external_decode', 'independent_4k_decodes'), 18),
        ('fundamental', ('external_decode', 'sequence_frames'), 15),
        ('fundamental', ('external_decode', 'sequence_pixel_identity'),
         'FAIL'),
        ('fundamental', ('external_decode', 'minimum_finite_p10_psnr_db'),
         52.321),
        ('fundamental', ('external_decode', 'sequence_120_frame_manifest'),
         'FAIL'),
        ('fundamental', ('external_decode', 'source_sdk'), 'PASS'),
        ('fundamental', ('external_decode', 'eight_k'), 'PASS'),
        ('fundamental', ('upstream', 'original_commit'), '0' * 40),
        ('fundamental', ('upstream', 'tree'), '0' * 40),
        ('fundamental', ('upstream', 'modified'), True),
        ('fundamental', ('artifact_sha256', 'standalone-results.xml'),
         '0' * 64),
        ('fundamental', ('artifact_sha256', 'extra'), '0' * 64),
        ('fundamental', ('not_run_or_not_claimed',), 'POP'),
        ('fundamental', ('not_run_or_not_claimed',), 'FLIP'),
        ('fundamental', ('receipt_notes',), 'POP'),
        ('fundamental', ('receipt_notes',), 'FLIP'),
        ('fundamental', ('integration_provenance',), 'POP'),
        ('fundamental', ('source_binding',), 'POP'),
        ('integration370', ('schema_version',), 2),
        ('integration370', ('review_date',), '2026-11-13'),
        ('integration370', ('pr',), 371),
        ('integration370', ('source', 'head'), '0' * 40),
        ('integration370', ('source', 'tree'), '0' * 40),
        ('integration370', ('source', 'main'), '0' * 40),
        ('integration370', ('source', 'audit_parent'), '0' * 40),
        ('integration370', ('source', 'oracle_parent'), '0' * 40),
        ('integration370', ('source', 'only_changes_from_audit'), 'POP'),
        ('integration370', ('source', 'only_changes_from_audit'), 'FLIP'),
        ('integration370', ('source', 'oracle_files_byte_identical'),
         False),
        ('integration370', ('source', 'frozen_upstream_tree'), '0' * 40),
        ('integration370', ('source', 'source_unchanged_after_run'), False),
        ('integration370', ('environment', 'compiler'), 'other'),
        ('integration370', ('environment', 'python'), 'other'),
        ('integration370', ('strict_standalone', 'registered'), 129),
        ('integration370', ('strict_standalone', 'completed'), 129),
        ('integration370', ('strict_standalone', 'passed'), 129),
        ('integration370', ('strict_standalone', 'failed'), 1),
        ('integration370', ('strict_standalone', 'skipped'), 1),
        ('integration370', ('strict_standalone', 'errors'), 1),
        ('integration370', ('strict_standalone', 'wall_seconds'), 220.19),
        ('integration370', ('strict_standalone',
                            'external_decode_required'), False),
        ('integration370', ('focused', 'oracle_normal'), 22),
        ('integration370', ('focused', 'oracle_optimized'), 22),
        ('integration370', ('focused', 'upstream_normal'), 25),
        ('integration370', ('focused', 'upstream_optimized'), 25),
        ('integration370', ('focused', 'routing_policy'), 56),
        ('integration370', ('focused', 'workflow_event_matrix'), 47),
        ('integration370', ('focused', 'all_passed'), False),
        ('integration370', ('focused', 'replay_and_mutation', 'retained',
                            'log_sha256'), '0' * 64),
        ('integration370', ('focused', 'replay_and_mutation', 'retained',
                            'exit'), 1),
        ('integration370', ('focused', 'replay_and_mutation', 'retained',
                            'samples'), 2),
        ('integration370', ('focused', 'replay_and_mutation',
                            'eight-record-log', 'log_sha256'), '0' * 64),
        ('integration370', ('focused', 'replay_and_mutation',
                            'ffmpeg-failure', 'exit'), 0),
        ('integration370', ('focused', 'replay_and_mutation',
                            'ffmpeg-failure', 'child_secrets_suppressed'),
         False),
        ('integration370', ('focused', 'replay_and_mutation',
                            'ffmpeg-failure', 'report_absent'), False),
        ('integration370', ('focused', 'replay_and_mutation',
                            'ffprobe-failure', 'exit'), 0),
        ('integration370', ('focused', 'replay_and_mutation',
                            'mutation_controls', 'double_read'), 'other'),
        ('integration370', ('focused', 'replay_and_mutation',
                            'mutation_controls', 'overwrite'), 'other'),
        ('integration370', ('focused', 'replay_and_mutation',
                            'mutation_controls', 'source_files_modified'),
         True),
        ('integration370', ('sanitized_log_sha256', '370-full-ctest.log'),
         '0' * 64),
        ('integration370', ('sanitized_log_sha256', 'extra.log'), '0' * 64),
        ('integration370', ('privacy', 'status'), 'PASS'),
        ('integration370', ('privacy', 'commits_scanned'), 30),
        ('integration370', ('privacy', 'finding'), 'NONE'),
        ('integration370', ('privacy', 'historical_commit'), '0' * 40),
        ('integration370', ('privacy', 'path'), 'other'),
        ('integration370', ('privacy', 'line'), 213),
        ('integration370', ('privacy',
                            'current_head_uses_accepted_placeholder'),
         False),
        ('integration370', ('privacy',
                            'historical_added_text_still_rejected'), False),
        ('integration370', ('privacy', 'guard_bypassed'), True),
        ('integration370', ('privacy', 'history_rewritten'), True),
        ('integration370', ('excluded_attempt', 'routing_initial'), 'other'),
        ('integration370', ('not_run',), 'POP'),
        ('integration370', ('not_run',), 'FLIP'),
        ('integration370', ('status',), 'PASS'),
        ('integration370', ('privacy',), 'POP'),
        ('encoder371', ('tracking_issue',), 370),
        ('encoder371', ('slice',), 'S2'),
        ('encoder371', ('base_commit',), '0' * 40),
        ('encoder371', ('source_sha256_basis',), 'other'),
        ('encoder371', ('runtime_evidence_basis',), 'other'),
        ('encoder371', ('independent_linux_receipt',), 'other'),
        ('encoder371', ('independent_linux_receipt_scope',), 'other'),
        ('encoder371', ('source_sha256', 'CMakeLists.txt'), '0' * 64),
        ('encoder371', ('source_sha256', 'unlisted.txt'), '0' * 64),
        ('encoder371', ('environment', 'configuration'), 'Debug'),
        ('encoder371', ('environment', 'compiler'), 'other'),
        ('encoder371', ('full_gate', 'registered'), 180),
        ('encoder371', ('full_gate', 'passed'), 180),
        ('encoder371', ('full_gate', 'failed'), 1),
        ('encoder371', ('full_gate', 'errors'), 1),
        ('encoder371', ('full_gate', 'skipped'), 1),
        ('encoder371', ('full_gate', 'ctest_seconds'), 2081.49),
        ('encoder371', ('full_gate', 'wall_seconds'), 2095),
        ('encoder371', ('full_gate', 'ctest_parallel_jobs'), 2),
        ('encoder371', ('full_gate', 'external_decode_required'), False),
        ('encoder371', ('full_gate', 'source_unchanged'), False),
        ('encoder371', ('full_gate', 'fingerprints_verified'), 8),
        ('encoder371', ('full_gate', 'log_sha256'), '0' * 64),
        ('encoder371', ('full_gate', 'command'), 'ctest'),
        ('encoder371', ('full_gate', 'timing_context'), 'other'),
        ('encoder371', ('focused_gate',), 'other'),
        ('encoder371', ('superseded_record',), 'other'),
        ('encoder371', ('registered_since_recorded_base',), 'other'),
        ('encoder371', ('limitations',), 'POP'),
        ('encoder371', ('limitations',), 'FLIP'),
        ('encoder371', ('measurement',), 'other'),
        ('encoder371', ('full_gate',), 'POP'),
    ]
    MARKDOWN_NEEDLES = {
        'docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md':
            '# Fundamental safety audit \u2014 11 November 2026',
        'docs/validation/CPU_API_BOUNDARIES_20261111.md':
            '# CPU API boundary audit and validation \u2014 2026-11-11',
    }

    def test_six_fundamental_safety_receipt_files_match_pinned_content(self):
        documents, texts = self.load_text_documents(self.root)
        self.assertEqual(len(documents), 4)
        self.assertEqual(len(texts), 2)
        self.assertEqual(tuple(sorted(documents)), self.JSON_FILES)
        self.assertEqual(tuple(sorted(texts)), self.MARKDOWN_FILES)
        for relative in self.JSON_FILES:
            self.assertEqual(
                tuple(sorted(documents[relative])), self.JSON_KEYS[relative])

    def test_fundamental_safety_receipts_cross_references_and_links_are_consistent(self):
        documents, texts = self.load_text_documents(self.root)
        self.check_structure(self.root, documents, texts)

    def test_fundamental_safety_receipt_content_and_link_drift_is_refused(self):
        documents, texts = self.load_text_documents(self.root)
        cases = []

        def expect_value_error(description, callback):
            def run():
                with self.assertRaises(ValueError) as caught:
                    callback()
                message = str(caught.exception)
                self.assertTrue(message.startswith(self.PREFIX + ' '))
                self.assertNotIn(str(self.root), message)
                self.assertNotIn('C:' + chr(92), message)
            cases.append((description, run))

        with tempfile.TemporaryDirectory() as tmp:
            missing_root = Path(tmp)
            for relative in sorted(self.FILES):
                byte_length, digest, line_count, _kind = self.FILES[relative]
                data = self.check_content_file(self.root, relative)
                expect_value_error(
                    'missing ' + relative,
                    lambda relative=relative: self.check_content_file(
                        missing_root, relative))
                cases_for = (
                    ('empty', b'', (0, hashlib.sha256(b'').hexdigest(),
                                    line_count)),
                    ('lfs', self.LFS_PREFIX + b'x\n',
                     (byte_length, digest, line_count)),
                    ('size', data + b'x', (byte_length, digest, line_count)),
                    ('digest', bytes([data[0] ^ 1]) + data[1:],
                     (byte_length, digest, line_count)),
                )
                for label, raw, (size, sha, lines) in cases_for:
                    expect_value_error(
                        label + ' ' + relative,
                        lambda relative=relative, raw=raw, size=size,
                               sha=sha, lines=lines:
                            self.check_file_bytes(
                                relative, raw, size, sha, lines))
                first_newline = data.find(b'\n')
                without_line = data[first_newline + 1:]
                expect_value_error(
                    'line count ' + relative,
                    lambda relative=relative, raw=without_line:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                without_newline = data[:-1]
                expect_value_error(
                    'final newline ' + relative,
                    lambda relative=relative, raw=without_newline:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                expect_value_error(
                    'lone cr ' + relative,
                    lambda relative=relative, data=data:
                        self.check_file_bytes(
                            relative, data.replace(b'\n', b'\r', 1),
                            byte_length, digest, line_count))

            superseded_relative = self.SUPERSEDED_RECORD[0]
            superseded_data = self.check_content_file_bytes(
                self.root, superseded_relative)
            corrupted_root = Path(tmp) / 'docs' / 'validation'
            corrupted_root.mkdir(parents=True, exist_ok=True)
            (corrupted_root / superseded_relative.split('/')[-1]).write_bytes(
                superseded_data + b'x')
            expect_value_error(
                'superseded record drift',
                lambda: self.check_superseded_record(Path(tmp)))

        for relative in self.JSON_FILES:
            expect_value_error(
                'json syntax ' + relative,
                lambda relative=relative: self.load_json(relative, 'not json'))
            expect_value_error(
                'json duplicate key ' + relative,
                lambda relative=relative: self.load_json(
                    relative, '{"x": 1, "x": 2}'))

        for index, (alias, path, value) in enumerate(self.STRUCTURE_MUTATIONS):
            def mutate(alias=alias, path=path, value=value):
                docs = copy.deepcopy(documents)
                texts_copy = copy.deepcopy(texts)
                self.apply_doc_mutation(docs, alias, path, value)
                self.check_structure(self.root, docs, texts_copy)
            expect_value_error(
                'structure %d %s %r' % (index, alias, path), mutate)

        for relative in self.MARKDOWN_FILES:
            def needle_drift(relative=relative):
                texts_copy = copy.deepcopy(texts)
                needle = self.MARKDOWN_NEEDLES[relative]
                texts_copy[relative] = texts_copy[relative].replace(
                    needle, 'DRIFT', 1)
                self.check_markdowns(self.root, texts_copy)
            expect_value_error('needle ' + relative, needle_drift)

            def link_drift(relative=relative):
                texts_copy = copy.deepcopy(texts)
                text = texts_copy[relative]
                target = next(link for link in self.LINKS[relative]
                              if not link.startswith('http'))
                texts_copy[relative] = text.replace(
                    '](' + target + ')', '](validation/missing.json)', 1)
                self.check_links(self.root, relative, texts_copy[relative])
            expect_value_error('link drift ' + relative, link_drift)

            def link_escape(relative=relative):
                texts_copy = copy.deepcopy(texts)
                text = texts_copy[relative]
                target = next(link for link in self.LINKS[relative]
                              if not link.startswith('http'))
                texts_copy[relative] = text.replace(
                    '](' + target + ')', '](../outside.json)', 1)
                self.check_links(self.root, relative, texts_copy[relative])
            expect_value_error('link escape ' + relative, link_escape)

        self.assertEqual(len(cases), 261)
        for description, run in cases:
            with self.subTest(description=description):
                run()

class RequiredCommandEvidenceJsonReceiptTests(_Vc5ContentBase, unittest.TestCase):
    COPYRIGHT = 'Copyright (c) 2026 HyperCine Contributors. ' \
                'Dual-licensed MIT OR Apache-2.0.'
    FILES = {
        'docs/evidence/issue120-ffmpeg-1080-20261030.json': (
            3211,
            '26dab876af1d32355e859e7ca63bd5491fe71df70ed575b82a0a7a3c3c'
            '82d77b', 103),
        'docs/evidence/issue120-reference-lane-20261030.json': (
            4764,
            '459f4aa98b719eaee3e4e54aae464e3dd0b7bc1ffba78d318a67c4617b'
            '524992', 171),
        'docs/evidence/issue144-native-validation-20261030.json': (
            12922,
            '855d8208a606430cb132dfc66c7f4590220887e3ecfcb079fc115516a5'
            '427c76', 418),
        'docs/evidence/issue144-original-graph-asan-20261030.json': (
            10667,
            'e2a8cfc1391158151d1570976b43b7835a074b8a6a5bdc34ba44b8d20f'
            'f41de9', 425),
        'docs/evidence/issue144-original-graph-release-20261030.json': (
            10667,
            'f05a33bf4188a26bbf17f8f27faffc031e8e8b5c89198f25ac3aa6d7e6'
            '674455', 425),
        'docs/evidence/issue321-independent-replay-20261031.json': (
            12416,
            '23c10501dde9a5df79904b41d2667fdd2358c55f1b264fb2f3d5f5b336'
            '9d3d8d', 409),
        'docs/evidence/issue321-independent-validation-20261031.json': (
            4768,
            '50b88348db59ca28b1f0fd432f9203028a3ef2973519cf8266af4b2ac7'
            '839a7b', 188),
        'docs/evidence/issue321-origin-inspection-20261031.json': (
            37356,
            '947f74d92993d77d48803f2cb43db504733d89aee0b468257d2f8a00c5'
            '9be6d6', 1023),
        'docs/evidence/issue321-path-normalization-20261031.json': (
            5667,
            'fc3007ba210e6af1f0b753f705520ab0dc872956a82a59beb77d4d117c'
            'cf6151', 209),
        'docs/evidence/issue321-retained-archive-20261030.json': (
            491,
            '0be2affcf1f2a59cb33b0fea4882bbca6c087f36ba26e78dc028b79927'
            'baec45', 9),
        'docs/evidence/issue321-retained-provenance-20261030.json': (
            11973,
            'f6d8fd567363ffb0843c263ffec1265a0700505d9748c8c22b4ca2386b5'
            'c8ef2', 403),
        'docs/evidence/issue321-retained-replay-20261102.json': (
            12528,
            '691839c752790d8db8102e3f4b4a9b09f3163163566ca7ba08087cbde4'
            'eaf7d2', 412),
        'docs/evidence/issue321-toolchain-drift-20261102.json': (
            1222,
            'ceb707d135eee1016fecc4d5cc8f43ebd02400f71ad183b04dbe113cf3'
            '467841', 25),
        'docs/evidence/issue321-toolchain-validation-20261102.json': (
            4853,
            '43014993b8d9ea4be1868834563e55d0ccb790a4180a89ac7876fe6b6f'
            '8e4003', 189),
        'docs/evidence/issue321-windows-corpus.json': (
            326334,
            '951569cf21c00cf18bef4fb39292a30aa6786a0bd091c32e5ed7a04139'
            '70031f', 836),
        'docs/evidence/pr337-independent-windows-20261101.json': (
            43320,
            '4fcbad6718fa6dbf1f3d9073e1e4d48b7f45181d2acaebfff1db145f84'
            '93c8e4', 1405),
    }
    TOTAL_BYTES = 503159
    TOTAL_LINES = 6650
    FFMPEG_1080 = 'docs/evidence/issue120-ffmpeg-1080-20261030.json'
    REFERENCE_LANE = 'docs/evidence/issue120-reference-lane-20261030.json'
    NATIVE_VALIDATION = \
        'docs/evidence/issue144-native-validation-20261030.json'
    GRAPH_ASAN = \
        'docs/evidence/issue144-original-graph-asan-20261030.json'
    GRAPH_RELEASE = \
        'docs/evidence/issue144-original-graph-release-20261030.json'
    INDEPENDENT_REPLAY = \
        'docs/evidence/issue321-independent-replay-20261031.json'
    INDEPENDENT_VALIDATION = \
        'docs/evidence/issue321-independent-validation-20261031.json'
    ORIGIN_INSPECTION = \
        'docs/evidence/issue321-origin-inspection-20261031.json'
    PATH_NORMALIZATION = \
        'docs/evidence/issue321-path-normalization-20261031.json'
    RETAINED_ARCHIVE = \
        'docs/evidence/issue321-retained-archive-20261030.json'
    RETAINED_PROVENANCE = \
        'docs/evidence/issue321-retained-provenance-20261030.json'
    RETAINED_REPLAY = \
        'docs/evidence/issue321-retained-replay-20261102.json'
    TOOLCHAIN_DRIFT = \
        'docs/evidence/issue321-toolchain-drift-20261102.json'
    TOOLCHAIN_VALIDATION = \
        'docs/evidence/issue321-toolchain-validation-20261102.json'
    WINDOWS_CORPUS = 'docs/evidence/issue321-windows-corpus.json'
    PR337 = 'docs/evidence/pr337-independent-windows-20261101.json'
    DOC_ALIASES = {
        'ffmpeg': FFMPEG_1080,
        'reference_lane': REFERENCE_LANE,
        'native': NATIVE_VALIDATION,
        'graph_asan': GRAPH_ASAN,
        'graph_release': GRAPH_RELEASE,
        'independent_replay': INDEPENDENT_REPLAY,
        'independent_validation': INDEPENDENT_VALIDATION,
        'origin_inspection': ORIGIN_INSPECTION,
        'path_normalization': PATH_NORMALIZATION,
        'retained_archive': RETAINED_ARCHIVE,
        'retained_provenance': RETAINED_PROVENANCE,
        'retained_replay': RETAINED_REPLAY,
        'toolchain_drift': TOOLCHAIN_DRIFT,
        'toolchain_validation': TOOLCHAIN_VALIDATION,
        'windows_corpus': WINDOWS_CORPUS,
        'pr337': PR337,
    }
    JSON_KEYS = {
        FFMPEG_1080: (
            'arms', 'controls', 'oracle_qualified', 'plan',
            'quant_mutation_evidence', 'release_gate', 'state', 'stream',
            'zero_initial_tag_decoder_exit',
            'zero_initial_tag_output_equal_original'),
        REFERENCE_LANE: (
            'counts', 'coverage', 'ctest_exit', 'gate_exit',
            'independent_pixel_oracle', 'reference_lane', 'release_gate',
            'schema_version', 'scope', 'tests'),
        NATIVE_VALIDATION: (
            'asan_options', 'asan_runtime_dependency_verified', 'base',
            'cmake', 'configuration', 'copyright', 'date',
            'frame_decoder_qualified', 'hash_basis',
            'initial_invalid_asan_configuration', 'platform',
            'protocol_unit_methods', 'python', 'runs',
            'scalar_arithmetic_unchanged', 'scheduler_unchanged', 'scope',
            'staged_test_source_sha256', 'tested_revision',
            'unchanged_core_git_blobs', 'upstream_unchanged',
            'working_test_source_sha256'),
        GRAPH_ASAN: (
            'copyright', 'frame_decoder_qualified', 'graph_profile',
            'identity_rejections', 'json_sha_sidecars', 'observations',
            'original_artifacts', 'original_cases', 'originals_unchanged',
            'pins_sha256', 'positive_comparisons', 'probe_sha256',
            'stage_only', 'status'),
        GRAPH_RELEASE: (
            'copyright', 'frame_decoder_qualified', 'graph_profile',
            'identity_rejections', 'json_sha_sidecars', 'observations',
            'original_artifacts', 'original_cases', 'originals_unchanged',
            'pins_sha256', 'positive_comparisons', 'probe_sha256',
            'stage_only', 'status'),
        INDEPENDENT_REPLAY: (
            'captures', 'checker_sha256', 'copyright', 'date',
            'executed_from_head', 'independence_scope',
            'indexed_files_verified', 'limitations',
            'previous_observations_equal', 'replay', 'scope',
            'sdk_build_record', 'sdk_library'),
        INDEPENDENT_VALIDATION: (
            'base_head', 'command', 'configuration', 'copyright', 'date',
            'failed', 'file_sha256', 'file_sha256_basis', 'passed',
            'platform', 'skipped', 'tests', 'unit_controls',
            'wall_seconds'),
        ORIGIN_INSPECTION: (
            'archive_sha256', 'baseline_commit', 'compile_record_sha256',
            'copyright', 'date', 'historical_source_to_binary', 'members',
            'observed_checkout_head', 'scope', 'source_sha256', 'sources'),
        PATH_NORMALIZATION: (
            'base_head', 'copyright', 'ctest', 'date', 'file_sha256',
            'file_sha256_basis', 'limitations',
            'provenance_unit_controls', 'provenance_unit_result',
            'regression_before_fix', 'retained_record_recheck', 'scope'),
        RETAINED_ARCHIVE: (
            'index_sha256', 'indexed_files', 'manifest_sha256',
            'private_records', 'readback_files_including_index',
            'relative_root', 'status'),
        RETAINED_PROVENANCE: (
            'captures', 'indexed_files_verified', 'limitations', 'replay',
            'scope', 'sdk_build_record', 'sdk_library'),
        RETAINED_REPLAY: (
            'captures', 'checker_sha256', 'companion', 'copyright', 'date',
            'executed_from_head', 'independence_scope',
            'indexed_files_verified', 'limitations', 'replay', 'scope',
            'sdk_build_record', 'sdk_library'),
        TOOLCHAIN_DRIFT: (
            'checker_sha256', 'compiler_record_sha256', 'copyright',
            'current_compiler_sha256', 'date', 'executed_from_head',
            'historical_compiler_identity', 'limitations',
            'observed_version', 'platform', 'probe_arguments',
            'probe_exit_code', 'recorded_version', 'scope', 'status',
            'version_equal'),
        TOOLCHAIN_VALIDATION: (
            'base_head', 'command', 'configuration', 'copyright', 'date',
            'elapsed_seconds', 'failed', 'file_sha256', 'file_sha256_basis',
            'passed', 'platform', 'provenance_contract_controls',
            'registered', 'skipped', 'tests'),
        WINDOWS_CORPUS: (
            'codec_equal_indices', 'comparison', 'differences', 'indexes',
            'limitations', 'order_counts', 'packet_frmr_records',
            'provenance_verified', 'scope', 'state_trace', 'validation',
            'volatile_metadata_differences'),
        PR337: (
            'changed_file_blobs', 'cmake', 'compiler_version', 'copyright',
            'crash_control', 'date', 'frame_decoder_qualified',
            'graph_profile', 'platform', 'publication', 'python', 'runs',
            'source_sha'),
    }
    PREFIX = 'Evidence JSON receipts content'

    @staticmethod
    def git_blob_sha1(data):
        return hashlib.sha1(
            b'blob %d\0' % len(data) + data).hexdigest()

    FFMPEG_DOCUMENT = {
        'arms': {
            'bt709_full_neighbor': {
                'distinct': 1,
                'output_sha256':
                    'fd3e7b7207d4510e083945aab5a4e1a59fa6a1c4dd63d9654c0d'
                    'ce781e476586',
                'repeats': 5,
                'source_rows_as_stored': {
                    'alpha_equal': True, 'rgb_exact': False,
                    'rgb_max_abs': 217,
                    'rgb_psnr_db': 10.735392884780602},
                'source_rows_reversed': {
                    'alpha_equal': True, 'rgb_exact': False,
                    'rgb_max_abs': 22,
                    'rgb_psnr_db': 29.86866085286325},
            },
            'bt709_limited_neighbor': {
                'distinct': 1,
                'output_sha256':
                    '584a661436701b446fb962a41db1830531693164d2a60ad539308e'
                    '0761fdc67b',
                'repeats': 5,
                'source_rows_as_stored': {
                    'alpha_equal': True, 'rgb_exact': False,
                    'rgb_max_abs': 230,
                    'rgb_psnr_db': 10.133647709398982},
                'source_rows_reversed': {
                    'alpha_equal': True, 'rgb_exact': False,
                    'rgb_max_abs': 11,
                    'rgb_psnr_db': 41.072952918488085},
            },
            'native_yuv422p10le': {
                'distinct': 1,
                'output_sha256':
                    '70e62e689dffb9f33ea5ed1ebf17d651b12b1d583a0505aed9d40'
                    '549f2b3d4ca',
                'repeats': 5,
            },
        },
        'controls': {
            'quant_mutation': 'PIXELS_DIFFER',
            'zero_initial_tag': 'ACCEPTED',
        },
        'oracle_qualified': False,
        'plan': {
            'arms': [
                'native_yuv422p10le', 'bt709_limited_neighbor',
                'bt709_full_neighbor'],
            'avi_cadence':
                'adapter synthetic 25 fps; NOT original playback '
                'measurement',
            'controls': {
                'quant_mutation': 'reject or emit different valid pixels',
                'zero_initial_tag':
                    'require nonzero decoder exit; retain acceptance as '
                    'failure'},
            'harness_sha256':
                'feb7e4d6a45fcbcdea35838c72abd8d51ad76f2b0f97c8c5e33a4'
                'f2caf779f14',
            'height': 1080,
            'mutation': {
                'original_quant': 16, 'tag': 53,
                'value_byte_offset': 65671, 'xor': 1},
            'orientation_hypotheses': [
                'source_rows_as_stored', 'source_rows_reversed'],
            'packet_sha256':
                '2b9a28dec5b015bf76a1ba3bce5a458167bd07bd061dbb59a97c00'
                'eece4fec52',
            'qualification_policy':
                'observation only; oracle remains unqualified',
            'repeats_per_arm': 5,
            'schema': 1,
            'source_sha256':
                '45c166c3d6a3710d620ff5d738980224edf53cf9ce1bceb87267e4'
                '74294afff1',
            'tools': {
                'ffmpeg': {
                    'sha256':
                        'daeea959fd6a400eec29bf1ede560962e92546ec31fe5f60cc'
                        'dc076a4c3db3fa',
                    'version': 'n9.0.1-11-ge47273f4d9-20260831'},
                'ffprobe': {
                    'sha256':
                        'fe3a94d2b2899191234870d95e85fd2bcc9c0cee830e7d8d78'
                        'fcea8a2375155f',
                    'version': 'n9.0.1-11-ge47273f4d9-20260831'},
            },
            'width': 1920,
        },
        'quant_mutation_evidence': {
            'decoder_exit': 0,
            'mutated_packet_sha256':
                '0d75706b4cfe4b1f40abab982cb9ea1ca40581a9b6ea479e886de'
                '5789ab74777',
            'output_sha256':
                '58bc157f2cc15f985bc6cd108f2bf02962834524edbb8481ccc3d8'
                '7a3f62c7b6',
        },
        'release_gate': 'BLOCKED',
        'state': 'CONTROL_NOT_DISCRIMINATED',
        'stream': {
            'codec_name': 'cfhd', 'height': 1080,
            'pix_fmt': 'yuv422p10le', 'width': 1920},
        'zero_initial_tag_decoder_exit': 0,
        'zero_initial_tag_output_equal_original': True,
    }
    REFERENCE_LANE_COVERAGE = {
        'complete': False,
        'lane_registered': [
            'ffmpeg_oracle_qualification',
            'ffmpeg_oracle_qualification_contract',
            'qualification_report_contract',
            'standalone_sdk_decode_3_packets',
            'test_compare_sdk_oracle',
            'test_filmscan3_windows_decoder',
            'test_reference_oracle',
            'test_reference_release_inventory',
            'windows_reference_process_contract',
            'windows_sdk_corpus_contract'],
        'registration_mismatch': [],
        'registration_missing': [
            'test_phase2a', 'test_phase2b', 'test_phase2c', 'test_phase2d'],
        'required': 5,
        'required_registered': ['test_reference_oracle'],
        'results': [
            'ffmpeg_oracle_qualification',
            'ffmpeg_oracle_qualification_contract',
            'qualification_report_contract',
            'standalone_sdk_decode_3_packets',
            'test_compare_sdk_oracle',
            'test_filmscan3_windows_decoder',
            'test_reference_oracle',
            'test_reference_release_inventory',
            'windows_reference_process_contract',
            'windows_sdk_corpus_contract'],
        'unregistered': [],
    }
    REFERENCE_LANE_TESTS = (
        ('ffmpeg_oracle_qualification', 'REFERENCE_ORACLE_BLOCKED', 77,
         False, 'BLOCKED',
         'original-SDK pixel gate blocked via SKIP_RETURN_CODE=77'),
        ('ffmpeg_oracle_qualification_contract', 'PASS_EXECUTION_ONLY', 0,
         False, 'PASS', 'CTest executed successfully'),
        ('qualification_report_contract', 'PASS_EXECUTION_ONLY', 0, False,
         'PASS', 'CTest executed successfully'),
        ('standalone_sdk_decode_3_packets', 'REFERENCE_ORACLE_BLOCKED', 77,
         False, 'BLOCKED',
         'original-SDK pixel gate blocked via SKIP_RETURN_CODE=77'),
        ('test_compare_sdk_oracle', 'PASS_EXECUTION_ONLY', 0, False, 'PASS',
         'CTest executed successfully'),
        ('test_filmscan3_windows_decoder', 'PASS_EXECUTION_ONLY', 0, False,
         'PASS', 'CTest executed successfully'),
        ('test_phase2a', 'REGISTRATION_MISSING', 77, True, 'BLOCKED',
         'required test is not registered on this build'),
        ('test_phase2b', 'REGISTRATION_MISSING', 77, True, 'BLOCKED',
         'required test is not registered on this build'),
        ('test_phase2c', 'REGISTRATION_MISSING', 77, True, 'BLOCKED',
         'required test is not registered on this build'),
        ('test_phase2d', 'REGISTRATION_MISSING', 77, True, 'BLOCKED',
         'required test is not registered on this build'),
        ('test_reference_oracle', 'PASS_EXECUTION_ONLY', 0, True, 'PASS',
         'CTest executed successfully'),
        ('test_reference_release_inventory', 'PASS_EXECUTION_ONLY', 0,
         False, 'PASS', 'CTest executed successfully'),
        ('windows_reference_process_contract', 'PASS_EXECUTION_ONLY', 0,
         False, 'PASS', 'CTest executed successfully'),
        ('windows_sdk_corpus_contract', 'PASS_EXECUTION_ONLY', 0, False,
         'PASS', 'CTest executed successfully'),
    )
    FAILED_16 = (
        'decode_task_graph_workers_1', 'decode_task_graph_workers_2',
        'decode_task_graph_workers_4', 'decode_task_graph_workers_16',
        'scheduler_t1_t2_144_workers_1', 'scheduler_t1_t2_144_workers_2',
        'scheduler_t1_t2_144_workers_4', 'scheduler_t1_t2_144_workers_16',
        'scheduler_s2_output_144_workers_1',
        'scheduler_s2_output_144_workers_2',
        'scheduler_s2_output_144_workers_4',
        'scheduler_s2_output_144_workers_16',
        'scheduler_t4_plane_144_workers_1', 'scheduler_t4_plane_144_workers_2',
        'scheduler_t4_plane_144_workers_4', 'scheduler_t4_plane_144_workers_8',
    )
    NATIVE_TESTS = (
        'decoder_attachment_292_workers_1',
        'decoder_attachment_292_workers_2',
        'decoder_attachment_292_workers_4',
        'decoder_attachment_292_workers_16',
        's3_original_replay_protocol', 's3_original_stage_144',
        'rca160_public_evidence',
        'decode_task_graph_workers_1', 'decode_task_graph_workers_2',
        'decode_task_graph_workers_4', 'decode_task_graph_workers_16',
        'scheduler_contract_195_workers_1',
        'scheduler_contract_195_workers_2',
        'scheduler_contract_195_workers_4',
        'scheduler_contract_195_workers_16',
        'scheduler_t1_t2_144_workers_1', 'scheduler_t1_t2_144_workers_2',
        'scheduler_t1_t2_144_workers_4', 'scheduler_t1_t2_144_workers_16',
        'scheduler_s2_output_144_workers_1',
        'scheduler_s2_output_144_workers_2',
        'scheduler_s2_output_144_workers_4',
        'scheduler_s2_output_144_workers_16',
        'decode_s3_plane',
        'scheduler_t4_plane_144_workers_1', 'scheduler_t4_plane_144_workers_2',
        'scheduler_t4_plane_144_workers_4', 'scheduler_t4_plane_144_workers_8',
        'scheduler_t5_publish_after_stop_144_workers_1',
        'scheduler_t5_publish_after_stop_144_workers_2',
        'scheduler_t5_publish_after_stop_144_workers_4',
        'scheduler_t5_publish_after_stop_144_workers_16',
    )
    NATIVE_STAGED_PINS = {
        'tests/decode_task_graph/CMakeLists.txt':
            'aed6c3a2bfda0fc3df7ef0379de780d6c22a1a9189150c796db98'
            '203ebb6ba9f',
        'tests/decode_task_graph/replay_original_s3_144.cpp':
            '698cb7a80adfbe366099b3dc1d342c65f1a38003a0c617d847a2a5'
            'da0c726a54',
        'tests/test_spatial_attachment_replay_144.py':
            '1f6a230d63088a72670d4aeb8d941732e0deffc078eb7a5f56735d'
            '68092c9d60',
        'tests/validate_spatial_attachment_144.py':
            '8916d5b7721b6733e7243e5aabd1e4c63c0a47e81dec39f4f393e6'
            '7cffbf31ed',
    }
    NATIVE_WORKING_PINS = {
        'tests/decode_task_graph/CMakeLists.txt':
            '253732d86e61d77887a1f4ed392cd7df63c5c8814fd84186fe7bfb'
            '49766af27c',
        'tests/decode_task_graph/replay_original_s3_144.cpp':
            '698cb7a80adfbe366099b3dc1d342c65f1a38003a0c617d847a2a5'
            'da0c726a54',
        'tests/test_spatial_attachment_replay_144.py':
            '1f6a230d63088a72670d4aeb8d941732e0deffc078eb7a5f56735d'
            '68092c9d60',
        'tests/validate_spatial_attachment_144.py':
            '8916d5b7721b6733e7243e5aabd1e4c63c0a47e81dec39f4f393e6'
            '7cffbf31ed',
    }
    NATIVE_CORE_BLOBS = {
        'src/core/decode_s3_attachment.cpp':
            'e769c8124a827f35e8c398c0867e7eaea66da598',
        'src/core/decode_s3_attachment.h':
            '0e242148bbe82b632cc89d16164d114cba59b566',
        'src/core/decode_s3_consumer.cpp':
            '04ad06cb1dc7b09a0c33adecffde8bde768c991d',
        'src/core/decode_s3_plane.h':
            'ececa5dab535f23b2ab91252cea900b8d6e5784d',
        'src/core/decode_task_graph.cpp':
            '54794c8b78e6c10fdedc05398a4673da12b96893',
        'src/core/decode_task_graph.h':
            'd5a646f0d758276cbce58ade0da1d339206e1ca7',
        'src/cpu/decode_spatial_scalar.cpp':
            '7da29aec10e721e92487bc19fe670e354466fb5d',
        'src/cpu/decode_spatial_scalar.h':
            'b7219135f90a6eff15dcd94f5cb6988641620e7a',
    }
    GRAPH_ASAN_PROBE = \
        'bbab694bee0991cba72fe509140bf70d753ca86e2ed92904456727dd3b16bc2d'
    GRAPH_RELEASE_PROBE = \
        '6a9d5a3b4e75f71beddcc714fa0627d8d6af50ad6ba9c22fa0737a7d381feebb'
    GRAPH_ROW_KEYS = (
        'byte_exact', 'expected_bytes', 'expected_sha256',
        'identity_controls', 'packet_geometry', 'positive_exit',
        'sdk_channel', 'workers', 'wrong_channel_source')
    GRAPH_ROWS = {
        (0, (1920, 1080)):
            (259200,
             '2bbf8b587e41553a0dd67a557532bb9b36aaae4fdd6a784f48dc9e'
             '3a0591e629'),
        (0, (3840, 2160)):
            (1036800,
             'e73cb854e786af0da3d333ba25cbd28572f80072d84251a9b67437'
             '3dbcf305e2'),
        (1, (1920, 1080)):
            (129600,
             '45017fd6f9e101e1abeb86d0b0fc85b797781ca44fdce1b2da0b09'
             '4141dc99ce'),
        (1, (3840, 2160)):
            (518400,
             'e448bf31fb36e7ae33e1d47f6476e8bcb5d9374a2f406d7a5e98a2'
             '66070f03d4'),
        (2, (1920, 1080)):
            (129600,
             '35172ece6d004ada9a592e108bc62b628d72f0f0785b1c8a1a0fea'
             '9281608835'),
        (2, (3840, 2160)):
            (518400,
             'b7660cf26a0f0fe8c28d74b8ce69b4ef1f3cf85646d98faba305b9'
             '2dec630633'),
    }
    GRAPH_KEYS = tuple(sorted(
        (sdk, workers, geometry)
        for sdk in (0, 1, 2) for workers in (1, 2, 4, 16)
        for geometry in ((1920, 1080), (3840, 2160))))
    REPLAY_CAPTURES = {
        'api': {
            'binary': {
                'bytes': 1021440,
                'sha256':
                    '6b1b88ddbfc45f56390e77e63ac4bcbb496723b86af292ac78'
                    '8a1531f6924d53'},
            'build_record': {
                'compile_record_sha256':
                    'f5711318a1d6777621e81589c50045e4c0d3df5b95a6de29cf'
                    'f8aefef6fbb9d2',
                'compiler_id': 'MSVC',
                'compiler_record_sha256':
                    '1ed505f284475901263f1eb5e215be5b0d8685e7955b1a987c4'
                    '3cb94384a3bb2',
                'compiler_version': '19.44.35229.0',
                'evidence_class': 'retained_local_records_not_attestation',
                'link_or_archive_record_sha256':
                    'b23ea4cf280ca28c115acb4aedcc2645a565b930e14ef22a32'
                    '80399abf3e79f8',
                'selected_compile_flags': [
                    '/O2', '/Ob2', '/MD', '/std:c++17']},
            'cmake_recipe': {
                'bytes': 446,
                'sha256':
                    '4ad8650b07f08f83b8d68c782cd029b985a2d94415cad4953a'
                    'aa587d60a7ed77'},
            'source': {
                'bytes': 2950,
                'sha256':
                    '564d9813e91f05ca11c70c549c72343a4ad9601721936c7fc5'
                    '3069a4c84cbdbe'},
        },
        'state': {
            'binary': {
                'bytes': 1021440,
                'sha256':
                    '6e218944b0a5724c3da4e3482a9efe11fdfd3447a204b81d44'
                    '56b03847e7106a'},
            'build_record': {
                'compile_record_sha256':
                    '510f335c66d0dce9886aa1a980c801d8e4a3adea4c37e95c07'
                    '01072f302d5a63',
                'compiler_id': 'MSVC',
                'compiler_record_sha256':
                    '1ed505f284475901263f1eb5e215be5b0d8685e7955b1a987c4'
                    '3cb94384a3bb2',
                'compiler_version': '19.44.35229.0',
                'evidence_class': 'retained_local_records_not_attestation',
                'link_or_archive_record_sha256':
                    '72c092b04c0e9e841fd14bf8ef92a10fb659be6849e568c999'
                    '7302b352195bec',
                'selected_compile_flags': [
                    '/O2', '/Ob2', '/MD', '/std:c++17']},
            'cmake_recipe': {
                'bytes': 739,
                'sha256':
                    'ed45ce71003c6eb8d8449cc1304580d1cd696fa85e58a900c15'
                    '50c30943973f4'},
            'source': {
                'bytes': 3402,
                'sha256':
                    '63f1419cc0a7fcfbc57b3c00f732297379ab790253873aac84'
                    '04981f11b9beb4'},
        },
    }
    REPLAY_SDK_BUILD = {
        'compile_record_sha256':
            'eb4acfe3f833bbd2791c4d97c7b1d7aa453ab6c5f907a038da71'
            '99ea94ea2b57',
        'compiler_id': 'MSVC',
        'compiler_record_sha256':
            'a5c5754928e40e21838b2182d534a58cf6724a42251b864672dac5'
            '13f899f233',
        'compiler_version': '19.44.35228.0',
        'evidence_class': 'retained_local_records_not_attestation',
        'link_or_archive_record_sha256':
            '849d50fe994d32bf29ec733dc969ca267ee1716ef369d7e0c4f958'
            '3fbd9d88aa',
        'selected_compile_flags': ['/O2', '/Ob2', '/MD', '/std:c++17'],
    }
    REPLAY_SDK_LIBRARY = {
        'bytes': 2778866,
        'sha256':
            '65ba13a8f7d26f5c94cc18520a6e7ce1e4ca5b35ae084d65b5b1'
            '6b022b7fc84f',
    }
    REPLAY_API = [
        {'bytes': 163452, 'frame': 0, 'normalized_equal': True,
         'normalized_sha256':
             '1accc07424316f0e7a06f6298a7138bcf7f34720c8b41c0a6e4d48'
             'c61257b4fa',
         'profile': 'low', 'raw_equal': False},
        {'bytes': 167256, 'frame': 0, 'normalized_equal': True,
         'normalized_sha256':
             '71a25181a3a23a489e2739d54128abcb7805c200fd2ac88a51fe2be'
             '097e0cc6a',
         'profile': 'medium', 'raw_equal': False},
        {'bytes': 170824, 'frame': 0, 'normalized_equal': True,
         'normalized_sha256':
             'bf08c45d3194fbd8c8fdc8b3a1a01251bc9be2006530aadf277be0'
             'f8711bad72',
         'profile': 'high', 'raw_equal': False},
        {'bytes': 173876, 'frame': 0, 'normalized_equal': True,
         'normalized_sha256':
             'adc11de12eb518d2b920f80929585d9aaed2d25e1f39fd6f4502a7'
             '2af6b21a3a',
         'profile': 'filmscan1', 'raw_equal': False},
    ]
    REPLAY_STATE_BYTES = {
        'low': [1655372, 1655372, 440980, 440980, 440980, 163452, 163452],
        'medium': [2117644, 1834008, 520400, 520400, 520400, 165024, 167256],
        'high': [2712844, 2336132, 525552, 525552, 525552, 168408, 170824],
    }
    REPLAY_STATE_SHA = {
        'low': [
            '799f642a9168b747a2f5145bcb2fd657748f8da3a0f6913efb909f'
            '01f7bb91f4',
            'f2d7f848f4dd1152298b4aa097dd3f87bab0f810d4bc640d9ef78d'
            'ef986a2b5d',
            '02b7c98e904096a93a55f5af1a7f7967245cb85f412f27a2a58293'
            '009e0d58d3',
            '444e9900021bf4226967b3200b12728007e507ef29cb1318b38f0f'
            'a24eee07a9',
            '2267d6936a83e7f6d78dddc7d765149b1329985e9e5e4ab76ab54d'
            'c52467bea0',
            'e15efdc9e6643518ea5db203a7984011b590919debb5f27851515d'
            'fe66e69280',
            '0848a945a271534a2046d7020ec08890172b09943775200c64dc6b'
            '34abe71175'],
        'medium': [
            '4a445c6745bad3b2677c6a2fbba9a790ddaf441e6397e9836934da'
            '29a681b0f2',
            'a5d6449c50c877b32aab0e34443e1b673484c8324e4532c7662ce5'
            '7992a86bef',
            'e4d75213977c103a9eb1b980778ffcead01fb54c83b0643c1fb204'
            'f800003887',
            '8b63b1baac40d3d18914e433a73d7b08aae205b26ee3db4af40f34'
            '69167fb4fc',
            'd232834d61a2d6d0cdc4454b4ba19891d2093864040942304e951f'
            '6c8159a8a7',
            '43f9844726444d9b7d26e0e076ca7f93751933233b9f2c64eb6ef0'
            '794eb955d5',
            '02316529dab1c4650f29c6132ca0073c4384859316d27ea51e5d93'
            '52196962be'],
        'high': [
            'ce8f09ac9f9fe065cd2d6a29dec563178819c67ba1a485fe5e7932'
            'bca8e03031',
            '7fe05ecd1e6afeccbce32c178a016432b75968c5348a24a540a831'
            '47bae444a6',
            'a43d1e300013ee3f40f19001f3b7f1149d57f202fefc6e0b57dd3c'
            '7b776cd038',
            'db0267acfe8cf482d04320c183587c2b7ff1bd692be16d10237bf7'
            'f026f1347b',
            '923c38d0c3856604ef0c7926b8defce38c8af93041663b55f01c83'
            '36fc3ac98c',
            'f1590c78f3a132a33d4538ca566af5610a35825ef48a33074667b6'
            '2ea1f5f22b',
            'b1ca46a44e48efa031479da176c7fc697ed44dbe47854599d0efbf'
            '2a2067bb95'],
    }
    REPLAY_LIMITATIONS = (
        'Retained records are not a historical build or execution '
        'attestation.',
        'Archive-to-pristine-source reproduction remains NOT_ESTABLISHED.',
        'Historical generator seed and actual playback cadence remain '
        'NOT_MEASURED.',
        '30 fps is the inspected SDK quantizer fallback, not measured '
        'playback.',
        'Replay covers four first frames and three seven-frame state '
        'sequences only.',
        'No independent pixel decoder, GPU or product qualification.',
    )
    REPLAY_KEYS = (
        'captures', 'checker_sha256', 'copyright', 'date',
        'executed_from_head', 'independence_scope',
        'indexed_files_verified', 'limitations',
        'previous_observations_equal', 'replay', 'scope',
        'sdk_build_record', 'sdk_library')
    PROVENANCE_KEYS = (
        'captures', 'indexed_files_verified', 'limitations', 'replay',
        'scope', 'sdk_build_record', 'sdk_library')
    RETAINED_REPLAY_KEYS = (
        'captures', 'checker_sha256', 'companion', 'copyright', 'date',
        'executed_from_head', 'independence_scope',
        'indexed_files_verified', 'limitations', 'replay', 'scope',
        'sdk_build_record', 'sdk_library')
    IV_TESTS = (
        'issue321_provenance_contract',
        'reference_decode_contract',
        'diagnostic_summary_contract',
        'decoder_differential_metrics',
        'cpu_isa_selection',
        'quality_state_unit',
        'overbitrate_hysteresis_sdk_sequence',
        'quality_state_probe_arguments',
        'quality_cmake_mode_contract',
        'decoder_attachment_292_workers_1',
        'decoder_attachment_292_workers_2',
        'decoder_attachment_292_workers_4',
        'decoder_attachment_292_workers_16',
        'rca160_public_evidence',
        'decode_task_graph_workers_1',
        'decode_task_graph_workers_2',
        'decode_task_graph_workers_4',
        'decode_task_graph_workers_16',
        'scheduler_contract_195_workers_1',
        'scheduler_contract_195_workers_2',
        'scheduler_contract_195_workers_4',
        'scheduler_contract_195_workers_16',
        'scheduler_t1_t2_144_workers_1',
        'scheduler_t1_t2_144_workers_2',
        'scheduler_t1_t2_144_workers_4',
        'scheduler_t1_t2_144_workers_16',
        'scheduler_s2_output_144_workers_1',
        'scheduler_s2_output_144_workers_2',
        'scheduler_s2_output_144_workers_4',
        'scheduler_s2_output_144_workers_16',
        'decode_s3_plane',
        'scheduler_t4_plane_144_workers_1',
        'scheduler_t4_plane_144_workers_2',
        'scheduler_t4_plane_144_workers_4',
        'scheduler_t4_plane_144_workers_8',
        'scheduler_t5_publish_after_stop_144_workers_1',
        'scheduler_t5_publish_after_stop_144_workers_2',
        'scheduler_t5_publish_after_stop_144_workers_4',
        'scheduler_t5_publish_after_stop_144_workers_16',
        'extreme_geometry_c0_arithmetic',
        'extreme_geometry_c0_report',
    )
    IV_FILE_SHA = {
        'CMakeLists.txt':
            '1c4dcc96b25ecef860cafe1372b7ad1899b4c25b8294e288c5fe64'
            'f5b01d3d89',
        'docs/evidence/issue321-independent-replay-20261031.json':
            '4099a91393c15ddce3b06fb9e35d908074ef42e78c2f0d40917ca2'
            'e20f1f1c14',
        'docs/evidence/issue321-origin-inspection-20261031.json':
            '220236502c4948600f89f688ceea32a52b4ca8d3d3afe6a3290c2c'
            '8cba10d86e',
        'tests/test_issue321_provenance.py':
            '62c8cb1c8c313e356ccf1b5a217e36d30ef4f0f6ece73dfc6557f3'
            'e423059e42',
        'tools/inspect_issue321_origin.py':
            '47bc5bbfbfdbc8b188e56dbcfb48a14c5b9945367d163b10c2b0f7'
            '63455b20d6',
        'tools/verify_issue321_provenance.py':
            '8d11939dbf4f3396c665d2705449a68a929a11c36f7a8520e15c0a'
            '15ddbdbe34',
    }
    PN_FILE_SHA = {
        'CMakeLists.txt':
            '1c4dcc96b25ecef860cafe1372b7ad1899b4c25b8294e288c5fe64'
            'f5b01d3d89',
        'tests/test_issue321_provenance.py':
            '174299020d23d2848d3c06ae32b9eaf957ff590e49506ec221dc5d'
            'ee316a91dd',
        'tools/verify_issue321_provenance.py':
            '8d11939dbf4f3396c665d2705449a68a929a11c36f7a8520e15c0a'
            '15ddbdbe34',
    }
    TV_FILE_SHA = {
        'CMakeLists.txt':
            '1c4dcc96b25ecef860cafe1372b7ad1899b4c25b8294e288c5fe64'
            'f5b01d3d89',
        'docs/evidence/issue321-retained-replay-20261102.json':
            '977d3c6ec98422f8bc2146b2f36d868cf2cad0fd555070b817ae31'
            '13b214f5b1',
        'docs/evidence/issue321-toolchain-drift-20261102.json':
            'cc1e5f73c5baa8a65f81ecaf4f6a4d80c9457346f32f6f1221aa00'
            'fb8142a920',
        'tests/test_issue321_provenance.py':
            '334c57ea0880b2f0ca4791acc3fa23ecca98e118e196e64be48d66'
            'a394d2fbe7',
        'tools/verify_issue321_provenance.py':
            '8d11939dbf4f3396c665d2705449a68a929a11c36f7a8520e15c0a'
            '15ddbdbe34',
        'tools/verify_issue321_toolchain.py':
            '94a5c45b4845f9a484aa367c393b7494f5da736c8fc7973ff96395'
            'e94aa30342',
    }
    PN_CTEST_CONFIG = {
        'HYPERCINE_BUILD_BENCHMARKS': False,
        'HYPERCINE_BUILD_QUALITY_STATE_ONLY': True,
        'HYPERCINE_BUILD_TESTS': True,
        'HYPERCINE_BUILD_UPSTREAM': False,
        'HYPERCINE_ENABLE_CUDA': False,
    }
    PN_LIMITATIONS = (
        'No new packet replay or historical execution attestation.',
        'Hosted Windows/macOS/Linux CI has not been rerun for this local '
        'correction.',
        'PR remains draft and issue #321 remains open.',
    )
    PN_RECHECK = {
        'archive_indexed_files_verified': 17,
        'exact_library_inputs': 'PASS',
        'expected_parent_components': 'PASS',
        'private_paths_published': False,
        'retained_link_records': 2,
        'wrong_directory_same_basename_rejected': 'PASS',
    }
    TD_LIMITATIONS = (
        'The retained record is not an authenticated historical process '
        'log.',
        'A current executable hash cannot recover the historical compiler '
        'hash.',
        'Matching versions alone do not bind source, headers, commands, '
        'environment or binaries.',
        'No compilation, corpus export or historical execution proof is '
        'performed.',
    )
    OI_SOURCE_SHA = {
        'tests/test_issue321_provenance.py':
            '62c8cb1c8c313e356ccf1b5a217e36d30ef4f0f6ece73dfc6557f3'
            'e423059e42',
        'tools/inspect_issue321_origin.py':
            '47bc5bbfbfdbc8b188e56dbcfb48a14c5b9945367d163b10c2b0f7'
            '63455b20d6',
    }
    RETAINED_ARCHIVE_DOCUMENT = {
        'index_sha256':
            'dabb98270e8b8a11ebb02001bebd5f8077d8cc2d315732a4783862'
            'ff65e1c424',
        'indexed_files': 17,
        'manifest_sha256':
            '0ca042dae6cab669e2b47102665396de84b2fa97f5acfc78f48bb7'
            '101a7d1a62',
        'private_records':
            'Retained raw compiler/compile/link records are PRIVATE; do '
            'not upload to GitHub.',
        'readback_files_including_index': 18,
        'relative_root':
            'golden/windows/qualities/2026-10-30-issue321-retained-build-'
            'provenance',
        'status': 'PASS_FULL_SHA256_AND_LENGTH_READBACK',
    }
    WC_COMPARISON = {
        profile: {
            'frames': 120, 'input_equal': 120,
            'normalized_packet_equal': 120, 'quant_scale_equal': 120,
            'raw_packet_equal': 0, 'size_equal': 120}
        for profile in ('filmscan1', 'high', 'low', 'medium')
    }
    WC_INDEXES = {
        'group-a-sequences': {
            'bytes_ok': 1520292514, 'files_ok': 606,
            'index_sha256':
                '62c6f4c9297d760f1f14bde73ad15f62ca254371fa8b05f55c7dd'
                'f68e1d2e0bc'},
        'group-b-hysteresis': {
            'bytes_ok': 390885680, 'files_ok': 177,
            'index_sha256':
                '72e7c314e0e28a9831d1e9270045642b28ade24aec9363f550c8'
                '25a6a6fa5857'},
        'group-c-sdk-state': {
            'bytes_ok': 59385771, 'files_ok': 35,
            'index_sha256':
                'a718243eb1f0d9efdd1c8fb030720eff7d2321d20d24fad5860b'
                '26bb8f91a4e5'},
        'linux-sdk-gaps': {
            'bytes_ok': 2024958339, 'files_ok': 776,
            'index_sha256':
                'dfb7cace17a73b7bfd1871be545d07acf14692adaafda2590737'
                '0edec5b6dffb'},
    }
    WC_LIMITATIONS = (
        'No FRMR in parsed metadata: actual playback framerate '
        'NOT_MEASURED.',
        '30 fps bitrate below is a source-fallback scenario, not measured '
        'cadence.',
        'overbitrate/FSratelimiter/lastgopbitcount come from indexed '
        'trace, NOT packets.',
        'Trace/source consistency does not authenticate historic process '
        'execution.',
        'Input bytes/order are bound by manifests; input-to-packet '
        'causality needs replay.',
        'Windows static library and capture executables absent; hashes are '
        'assertions only.',
        'Compiler, flags, link inputs, pristine source used by historic '
        'build are unproven.',
        'Original generator seed, build timestamps and capture host are '
        'unproven.',
        'Linux executable reproduction claim and generator hash cannot be '
        'checked here.',
    )
    WC_FROZEN_SOURCE_PINS = {
        'upstream/Codec/config.h':
            '53d038c2850b878cf579ffbb4db3b76d83bb74964bbd0d4a358d57'
            '9550fc477f',
        'upstream/Codec/encoder.c':
            '99478b9eafacc50b1fd96a7c09dd19ed19037bd6c86f4ebcb512c1'
            'be12811be6',
        'upstream/Codec/quantize.c':
            'a02f10aa6fce80df378adda041a15583c90b9f3fe95ec52bb2bc20'
            '2f53e1dfa5',
        'upstream/EncoderSDK/CFHDEncoder.cpp':
            '83d4ee8b21f4480911c97a02b1bffcc2c98206efb577396c743499'
            'e51146cd48',
        'upstream/EncoderSDK/SampleEncoder.cpp':
            '910db27f55972026fb4842fd9002c6fc8d8fb78c84deadf6c5c96a'
            '3140e22a38',
    }
    WC_PROVENANCE_REST = {
        'capture_source_semantics':
            'inspected separately; no execution of corpus source',
        'frozen_source_sha256': WC_FROZEN_SOURCE_PINS,
        'linux_capture_source_sha256':
            '70633459c0243e2ddeebb59d94b06632ef117892d382fe0d9dd114'
            '9d6ac6e1e7',
    }
    WC_VALIDATION = {
        'ctest_failed': 0, 'ctest_passed': 55, 'ctest_registered': 56,
        'ctest_skipped': 1, 'platform': 'Linux x86-64 CPU',
        'skipped': ['ffmpeg_oracle_qualification'],
        'synthetic_controls': 16,
    }
    WC_STATE_LIMITS = {
        'low': 110000000, 'medium': 130000000, 'high': 150000000}
    WC_STATE_OVERRATE = [0, 2, 3, 2, 1, 1, 0]
    WC_STATE_KEYS = (
        'bytes', 'frame', 'frame_number_tag_69', 'fs_rate_limiter_trace',
        'lastgopbitcount_trace', 'limit', 'overbitrate_trace',
        'prior_bitrate_at_fallback_30', 'profile', 'ufrm')
    WC_STATE_LASTGOP = {
        'low': [13242976, 13242976, 3527840, 3527840, 3527840, 1307616,
                1307616],
        'medium': [16941152, 14672064, 4163200, 4163200, 4163200, 1320192,
                   1338048],
        'high': [21702752, 18689056, 4204416, 4204416, 4204416, 1347264,
                 1366592],
    }
    WC_STATE_PRIOR = {
        'low': [None, 397289280, 397289280, 105835200, 105835200,
                105835200, 39228480],
        'medium': [None, 508234560, 440161920, 124896000, 124896000,
                   124896000, 39605760],
        'high': [None, 651082560, 560671680, 126132480, 126132480,
                 126132480, 40417920],
    }
    WC_VOL_FIRST = {
        'fields': [
            {'field': 'GUID',
             'linux_value_sha256':
                 '5f9749402b13fa68632a25521186b07211cb50a35633b1b70cd'
                 'c0b589a7ac039',
             'windows_value_sha256':
                 'b55fc1bbe2c3cb935c4c2ef00f23f81dea898d447a6187f631'
                 '2ca734c8e18057'},
            {'field': 'TIMC',
             'linux_value_sha256':
                 'd69c49cebb2d8466a7510d4e3cba1733982efc768ef60ca51be3'
                 '53994da72f87',
             'windows_value_sha256':
                 'f7daccd7dc94a17c30ae839ac5e5ee1e6c881e88a55cc751de21'
                 '58ff02e9c11a'},
            {'field': 'TIME',
             'linux_value_sha256':
                 '15e5c8cf30f7102003a84b10ee4f8d2c9688a60f124e8071378f'
                 '564242f5b935',
             'windows_value_sha256':
                 '35fb5e12ce534c34008552ff372477e8c35f9e8dd288619d75'
                 '6bc3b8eee33061'},
        ],
        'frame': 0,
        'profile': 'low',
    }
    WC_VOL_LAST = {
        'fields': [
            {'field': 'GUID',
             'linux_value_sha256':
                 '0615d8040f95c1ed6a44d933289ae963f4da7e29656cc9b7c3a3'
                 '4bca51706c39',
             'windows_value_sha256':
                 'cebd65293eba6649cf152d12c77ad877042c00c3fd69e7972b44'
                 'b2e2671c20b7'},
            {'field': 'TIMC',
             'linux_value_sha256':
                 'ff2392410f670b91f9f7a1f6b0fdf4cf4bfe1f3a4bf9d1583f25'
                 'e2b00af7c61a',
             'windows_value_sha256':
                 '8c08ca8a11cd995117b77211c9525608eb7d1608d5b54ee74127'
                 'a2cdc4a8152e'},
            {'field': 'TIME',
             'linux_value_sha256':
                 '0044a636f4b9b2326dd948a6ed89544060771a1f4b52c79bb3b2'
                 '649efe2b7529',
             'windows_value_sha256':
                 '2514855f94abef71c4285c6aa80ae6f233ea364eebf4db79397d'
                 'e0327b709e5e'},
        ],
        'frame': 119,
        'profile': 'filmscan1',
    }
    PR337_CHANGED = {
        'docs/evidence/issue144-native-validation-20261030.json': {
            'git_blob':
                'c741f572a3cd33d2ccf7492582469995d9aae392',
            'working_sha256':
                '6b2979a77ca9c5b0d03ae0980c4ac4f122bf642ebca9a9af405c'
                'e08465f9c2b1'},
        'docs/evidence/issue144-original-graph-asan-20261030.json': {
            'git_blob':
                '903d5539b298c9b81a71e2e97352458bc2873f40',
            'working_sha256':
                '56fde50d97393eebe665d1b10eafa83e34c9701d5e25842f496de5'
                '661f68fb47'},
        'docs/evidence/issue144-original-graph-release-20261030.json': {
            'git_blob':
                '9688d44d2b1485b9aea55a8562fb0402e2630a19',
            'working_sha256':
                'f8fa78f7d70685d5aca568733a4f5e4b86495712f56b72dc04b7'
                '512be335126e'},
        'docs/validation/ISSUE144_ORIGINAL_S3_GRAPH_20261030.md': {
            'git_blob':
                '1ff8f0b2c95c98963238c203969bdc666cf28497',
            'working_sha256':
                'a32288f72588fa2f2576cfe181bac832c5c00413b6ff72b82fcc'
                '20d9c27bd8d2'},
        'tests/decode_task_graph/CMakeLists.txt': {
            'git_blob':
                '2cd31e9d57495a65c49aacab1e1f2463c4af93a3',
            'working_sha256':
                '253732d86e61d77887a1f4ed392cd7df63c5c8814fd84186fe7b'
                'fb49766af27c'},
        'tests/decode_task_graph/replay_original_s3_144.cpp': {
            'git_blob':
                'cd8c5f62852a5989217e767e94342cb51f06b956',
            'working_sha256':
                'f1937af9d4ef1fa7b67ce28bd99c9a1d8ce1e85c76d70cd4cb94'
                '9ee16a199a61'},
        'tests/test_spatial_attachment_replay_144.py': {
            'git_blob':
                '37061c17ac3a1979f55cf9ce93c70c3f9f8ceb0e',
            'working_sha256':
                '0b7ac726a107fc6d81e27686d5fa5dd3042f62302fdd8717b820'
                'c489def1fc1b'},
        'tests/validate_spatial_attachment_144.py': {
            'git_blob':
                '1bbbe4b7333536fd188ff8331892f6fa3d1ecd53',
            'working_sha256':
                '48a506d8deb3e4fb1daa096a1717e41bfcbb83fc3f5793af250f'
                '719a1edda011'},
    }
    PR337_ASAN_FLAGS = {
        'CMAKE_CXX_FLAGS':
            '/DWIN32 /D_WINDOWS /EHsc /fsanitize=address /Zi',
        'CMAKE_CXX_FLAGS_RELEASE': '/O2 /Ob2 /DNDEBUG',
        'CMAKE_EXE_LINKER_FLAGS': '/INCREMENTAL:NO /DEBUG',
    }
    PR337_RELEASE_FLAGS = {
        'CMAKE_CXX_FLAGS': '/DWIN32 /D_WINDOWS /EHsc',
        'CMAKE_CXX_FLAGS_RELEASE': '/O2 /Ob2 /DNDEBUG',
        'CMAKE_EXE_LINKER_FLAGS': '/machine:x64',
    }
    PR337_INSTRUMENTED = {
        'hypercine_decode_spatial_attachment': True,
        'hypercine_decode_task_graph': True,
        'replay_original_s3_144': True,
    }
    PR337_REPLAY_PROBES = {
        'asan':
            '735272f5d5d3679659b0b99cf5d3145aa5d1bc4338cd50501f29'
            '2b225249c727',
        'release':
            '15ff03406945823a7029add33390e3e5c937096f2f1d95e93ec99544'
            '6344e978',
    }
    PR337_TEST_KEYS = ('failure', 'name', 'seconds', 'skipped', 'status')
    PR337_ASAN_TEST_KEYS = (
        'asan_runtime_executed_help', 'asan_runtime_import',
        'asan_runtime_startup_exit', 'build_exit', 'configure_exit',
        'ctest_exit', 'failed', 'flags', 'instrumented_projects',
        'junit_sha256', 'original_replay', 'passed', 'probe_sha256',
        'skipped', 'tests')
    PR337_RELEASE_TEST_KEYS = (
        'build_exit', 'configure_exit', 'ctest_exit', 'failed', 'flags',
        'junit_sha256', 'original_replay', 'passed', 'probe_sha256',
        'skipped', 'tests')
    @classmethod
    def check_ffmpeg_1080(cls, document):
        require = cls.require
        require(document == cls.FFMPEG_DOCUMENT,
                'issue120 ffmpeg-1080 document drift')
        require(document['quant_mutation_evidence']['mutated_packet_sha256']
                != document['plan']['packet_sha256'],
                'issue120 mutated packet equals original')
        require(document['quant_mutation_evidence']['output_sha256']
                != document['arms']['native_yuv422p10le']['output_sha256'],
                'issue120 mutated output equals original')

    @classmethod
    def check_reference_lane(cls, document):
        require = cls.require
        require_int = cls.require_int
        require(document['counts'] == {'BLOCKED': 6, 'FAIL': 0, 'PASS': 8},
                'reference lane counts drift')
        require(document['coverage'] == cls.REFERENCE_LANE_COVERAGE,
                'reference lane coverage drift')
        require_int(document['ctest_exit'], 0, 'reference lane ctest exit')
        require_int(document['gate_exit'], 77, 'reference lane gate exit')
        require(document['independent_pixel_oracle'] == {
            'qualified': False,
            'reason': 'no reviewed independent pixel-oracle adapter '
                      'implemented',
            'state': 'BLOCKED'}, 'reference lane pixel oracle drift')
        require(document['reference_lane'] == 'BLOCKED',
                'reference lane state drift')
        require(document['release_gate'] == 'BLOCKED',
                'reference lane release gate drift')
        require_int(document['schema_version'], 3,
                    'reference lane schema drift')
        require(document['scope'] == 'reference-oracle lane only',
                'reference lane scope drift')
        tests = document['tests']
        require(isinstance(tests, list) and len(tests) == 14,
                'reference lane tests drift')
        rows = []
        for row in tests:
            require(isinstance(row, dict) and tuple(sorted(row)) == (
                'classification', 'gate_exit', 'reason', 'required',
                'state', 'test'), 'reference lane test row drift')
            rows.append((
                row['test'], row['classification'], row['gate_exit'],
                row['required'], row['state'], row['reason']))
        require(tuple(rows) == cls.REFERENCE_LANE_TESTS,
                'reference lane test values drift')
        counts = {'BLOCKED': 0, 'FAIL': 0, 'PASS': 0}
        for row in rows:
            counts[row[4]] += 1
        require(counts == document['counts'],
                'reference lane test counts drift')
        require(tuple(row[0] for row in rows
                      if row[1] != 'REGISTRATION_MISSING')
                == tuple(cls.REFERENCE_LANE_COVERAGE['results']),
                'reference lane test names drift')
        require(sum(1 for row in rows if row[3] is True) == 5,
                'reference lane required test count drift')

    @classmethod
    def check_native_validation(cls, document):
        require = cls.require
        require_int = cls.require_int
        require(document['asan_options'] == 'halt_on_error=1',
                'native asan options drift')
        require(document['asan_runtime_dependency_verified'] is True,
                'native asan dependency drift')
        require(document['base'] ==
                '04c348f848de1eb3a47d3b90fe191722c1ab559e',
                'native base drift')
        require(document['cmake'] == '3.31.6', 'native cmake drift')
        require(document['configuration'] == {
            'HYPERCINE_BUILD_BENCHMARKS': False,
            'HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY': True,
            'HYPERCINE_BUILD_UPSTREAM': False,
            'HYPERCINE_S3_ORIGINAL_ROOT':
                'explicit private binding; value redacted'},
            'native configuration drift')
        require(document['copyright'] == cls.COPYRIGHT,
                'native copyright drift')
        require(document['date'] == '2026-10-30', 'native date drift')
        require(document['frame_decoder_qualified'] is False,
                'native frame decoder qualified drift')
        require(document['hash_basis'] ==
                'Working bytes identify executed sources; staged hashes '
                'record normalized Git bytes.', 'native hash basis drift')
        require(document['platform'] ==
                'native Windows x64 / MSVC 19.44.35229.0',
                'native platform drift')
        require_int(document['protocol_unit_methods'], 8,
                    'native protocol unit methods drift')
        require(document['python'] == '3.10.9', 'native python drift')
        require(document['scalar_arithmetic_unchanged'] is True,
                'native scalar arithmetic drift')
        require(document['scheduler_unchanged'] is True,
                'native scheduler drift')
        require(document['scope'] ==
                'Original coefficient stage replay through existing '
                'Synthetic-profile S3 attachment; no frame decoder.',
                'native scope drift')
        require(document['tested_revision'] ==
                'Modified pre-evidence working tree; final source hashes '
                'recorded below.', 'native tested revision drift')
        require(document['upstream_unchanged'] is True,
                'native upstream unchanged drift')
        initial = document['initial_invalid_asan_configuration']
        require(initial == {
            'CMAKE_CXX_FLAGS': '/fsanitize=address /Zi',
            'compiler_C4530_warnings': 9,
            'disposition':
                'preserved invalid configuration result; restored baseline '
                'compiler flags before final validation',
            'failed': 16,
            'failed_tests': list(cls.FAILED_16),
            'missing_required_flag': '/EHsc',
            'passed': 16}, 'native initial invalid configuration drift')
        for run, flags in (
                ('asan', {
                    'CMAKE_CXX_FLAGS':
                        '/DWIN32 /D_WINDOWS /EHsc /fsanitize=address /Zi',
                    'CMAKE_CXX_FLAGS_RELEASE': '/O2 /Ob2 /DNDEBUG',
                    'CMAKE_EXE_LINKER_FLAGS': '/INCREMENTAL:NO /DEBUG'}),
                ('release', cls.PR337_RELEASE_FLAGS)):
            data = document['runs'][run]
            require(tuple(sorted(data)) == (
                'failed', 'flags', 'passed', 'skipped', 'tests'),
                'native run keys drift: ' + run)
            require_int(data['failed'], 0, 'native failed drift: ' + run)
            require_int(data['passed'], 32, 'native passed drift: ' + run)
            require_int(data['skipped'], 0, 'native skipped drift: ' + run)
            require(data['flags'] == flags, 'native flags drift: ' + run)
            tests = data['tests']
            require(isinstance(tests, list) and len(tests) == 32,
                    'native tests drift: ' + run)
            require(tuple(row['name'] for row in tests)
                    == cls.NATIVE_TESTS, 'native test names drift: ' + run)
            for row in tests:
                require(tuple(sorted(row)) == ('name', 'result', 'seconds'),
                        'native test row drift: ' + run)
                require(row['result'] == 'PASS',
                        'native test result drift: ' + run)
                require(type(row['seconds']) in (int, float)
                        and not isinstance(row['seconds'], bool)
                        and row['seconds'] >= 0,
                        'native test seconds drift: ' + run)
        require(document['staged_test_source_sha256']
                == cls.NATIVE_STAGED_PINS, 'native staged pins drift')
        require(document['working_test_source_sha256']
                == cls.NATIVE_WORKING_PINS, 'native working pins drift')
        require(document['unchanged_core_git_blobs']
                == cls.NATIVE_CORE_BLOBS, 'native core blobs drift')
        require(document['staged_test_source_sha256'][
                    'tests/decode_task_graph/CMakeLists.txt']
                != document['working_test_source_sha256'][
                    'tests/decode_task_graph/CMakeLists.txt'],
                'native staged and working CMakeLists pins must differ')

    @classmethod
    def check_original_graph(cls, documents):
        require = cls.require
        require_int = cls.require_int
        pairs = (('asan', documents[cls.GRAPH_ASAN], cls.GRAPH_ASAN_PROBE),
                 ('release', documents[cls.GRAPH_RELEASE],
                  cls.GRAPH_RELEASE_PROBE))
        for label, document, probe in pairs:
            require(document['copyright'] == cls.COPYRIGHT,
                    'graph copyright drift: ' + label)
            require(document['frame_decoder_qualified'] is False,
                    'graph decoder drift: ' + label)
            require(document['graph_profile'] == 'Synthetic',
                    'graph profile drift: ' + label)
            require_int(document['identity_rejections'], 48,
                        'graph identity rejections drift: ' + label)
            require_int(document['json_sha_sidecars'], 60,
                        'graph json sidecars drift: ' + label)
            require_int(document['original_artifacts'], 30,
                        'graph original artifacts drift: ' + label)
            require_int(document['original_cases'], 6,
                        'graph original cases drift: ' + label)
            require(document['originals_unchanged'] is True,
                    'graph originals unchanged drift: ' + label)
            require(document['pins_sha256'] ==
                    'e71500661ccf26aaf2a74c623a3037fb899ec844b9dee1feeb'
                    '8135bb2b9b0111', 'graph pins drift: ' + label)
            require_int(document['positive_comparisons'], 24,
                        'graph positive comparisons drift: ' + label)
            require(document['stage_only'] is True,
                    'graph stage only drift: ' + label)
            require(document['status'] ==
                    'ORIGINAL_STAGE_S3_GRAPH_REPLAY_PASS',
                    'graph status drift: ' + label)
            require_hex = cls.require_hex
            require_hex(document['probe_sha256'], 64,
                        'graph probe format drift: ' + label)
            require(document['probe_sha256'] == probe,
                    'graph probe drift: ' + label)
            observations = document['observations']
            require(isinstance(observations, list)
                    and len(observations) == 24,
                    'graph observations drift: ' + label)
            seen = set()
            for row in observations:
                require(tuple(sorted(row)) == cls.GRAPH_ROW_KEYS,
                        'graph observation keys drift: ' + label)
                require(row['byte_exact'] is True
                        and row['positive_exit'] == 0,
                        'graph observation pass drift: ' + label)
                require(row['identity_controls'] == {
                    'wrong-band': 2, 'wrong-channel': 2},
                    'graph identity controls drift: ' + label)
                sdk = row['sdk_channel']
                workers = row['workers']
                geometry = row['packet_geometry']
                require(type(sdk) is int and sdk in (0, 1, 2),
                        'graph sdk channel drift: ' + label)
                require(type(workers) is int and workers in (1, 2, 4, 16),
                        'graph workers drift: ' + label)
                require(geometry in ([1920, 1080], [3840, 2160]),
                        'graph geometry drift: ' + label)
                require(row['wrong_channel_source'] ==
                        {0: 1, 1: 2, 2: 1}[sdk],
                        'graph wrong channel source drift: ' + label)
                require_hex(row['expected_sha256'], 64,
                            'graph expected hash format drift: ' + label)
                expected = cls.GRAPH_ROWS.get(
                    (sdk, tuple(geometry)))
                require(expected == (row['expected_bytes'],
                                     row['expected_sha256']),
                        'graph expected matrix drift: ' + label)
                seen.add((sdk, workers, tuple(geometry)))
            require(seen == set(cls.GRAPH_KEYS),
                    'graph observation matrix drift: ' + label)
        asan = documents[cls.GRAPH_ASAN]
        release = documents[cls.GRAPH_RELEASE]
        require(asan['probe_sha256'] != release['probe_sha256'],
                'graph probe must differ between modes')
        require({key: value for key, value in asan.items()
                 if key != 'probe_sha256'}
                == {key: value for key, value in release.items()
                    if key != 'probe_sha256'},
                'graph modes must differ only in probe')

    @classmethod
    def check_replay_family(cls, documents):
        require = cls.require
        require_int = cls.require_int
        require_hex = cls.require_hex
        independent = documents[cls.INDEPENDENT_REPLAY]
        provenance = documents[cls.RETAINED_PROVENANCE]
        retained = documents[cls.RETAINED_REPLAY]
        require(tuple(sorted(independent)) == cls.REPLAY_KEYS,
                'independent replay key set drift')
        require(tuple(sorted(provenance)) == cls.PROVENANCE_KEYS,
                'retained provenance key set drift')
        require(tuple(sorted(retained)) == cls.RETAINED_REPLAY_KEYS,
                'retained replay key set drift')
        for key in ('captures', 'sdk_build_record', 'sdk_library',
                    'replay'):
            require(independent[key] == provenance[key] == retained[key],
                    'issue321 shared block drift: ' + key)
        require(independent['captures'] == cls.REPLAY_CAPTURES,
                'issue321 captures drift')
        require(independent['sdk_build_record'] == cls.REPLAY_SDK_BUILD,
                'issue321 sdk build record drift')
        require(independent['sdk_library'] == cls.REPLAY_SDK_LIBRARY,
                'issue321 sdk library drift')
        for document, label in ((independent, 'independent'),
                                (provenance, 'provenance'),
                                (retained, 'retained')):
            require_int(document['indexed_files_verified'], 818,
                        'issue321 indexed files drift: ' + label)
            require(document['scope'] ==
                    'retained Windows artifacts and bounded replay; no '
                    'conformance claim',
                    'issue321 scope drift: ' + label)
            require(list(document['limitations']) ==
                    list(cls.REPLAY_LIMITATIONS),
                    'issue321 limitations drift: ' + label)
        require(independent['checker_sha256']
                == retained['checker_sha256'] ==
                '8d11939dbf4f3396c665d2705449a68a929a11c36f7a8520e15'
                'c0a15ddbdbe34', 'issue321 checker drift')
        require(independent['copyright'] == cls.COPYRIGHT
                == retained['copyright'], 'issue321 local copyright drift')
        require(independent['date'] == '2026-10-31',
                'independent replay date drift')
        require(retained['date'] == '2026-11-02',
                'retained replay date drift')
        require(independent['executed_from_head']
                == '9e263c2dbea86a8fee4c10e0372924a9346755f0',
                'independent replay head drift')
        require(retained['executed_from_head']
                == '1554d403ff9b16dbbaa6bdace7853df5f9e5ab6a',
                'retained replay head drift')
        require(independent['independence_scope'] ==
                'Fresh execution in the same Windows machine/trust '
                'environment; not third-party historical attestation.',
                'independent replay scope drift')
        require(retained['independence_scope'] ==
                'Fresh bounded execution in the same Windows machine/trust '
                'environment; not third-party historical attestation.',
                'retained replay scope drift')
        require(independent['previous_observations_equal'] is True,
                'independent replay previous observations drift')
        require(retained['companion'] == {
            'index_sha256':
                'dabb98270e8b8a11ebb02001bebd5f8077d8cc2d315732a47838'
                '62ff65e1c424',
            'indexed_files_verified': 17}, 'retained replay companion '
            'drift')
        replay = independent['replay']
        require(tuple(sorted(replay)) == ('frames', 'observations', 'status'),
                'issue321 replay keys drift')
        require_int(replay['frames'], 25, 'issue321 replay frames drift')
        require(replay['status'] == 'PASS', 'issue321 replay status drift')
        observations = replay['observations']
        require(isinstance(observations, dict)
                and tuple(sorted(observations)) == ('api', 'state'),
                'issue321 replay observation keys drift')
        require(observations['api'] == cls.REPLAY_API,
                'issue321 api observations drift')
        state = observations['state']
        require(isinstance(state, list) and len(state) == 21,
                'issue321 state observations drift')
        for row in state:
            require(tuple(sorted(row)) == (
                'bytes', 'frame', 'normalized_equal', 'normalized_sha256',
                'profile', 'raw_equal', 'sdk_state'),
                'issue321 state row keys drift')
            require(row['normalized_equal'] is True
                    and row['raw_equal'] is False,
                    'issue321 state row equality drift')
            require_hex(row['normalized_sha256'], 64,
                        'issue321 state hash format drift')
            require(isinstance(row['sdk_state'], list)
                    and len(row['sdk_state']) == 3
                    and all(type(value) is int for value in row['sdk_state']),
                    'issue321 state sdk_state drift')
        for profile in ('low', 'medium', 'high'):
            rows = [row for row in state if row['profile'] == profile]
            require([row['frame'] for row in rows]
                    == [0, 1, 2, 3, 4, 5, 6],
                    'issue321 state frames drift: ' + profile)
            require([row['bytes'] for row in rows]
                    == cls.REPLAY_STATE_BYTES[profile],
                    'issue321 state bytes drift: ' + profile)
            require([row['normalized_sha256'] for row in rows]
                    == cls.REPLAY_STATE_SHA[profile],
                    'issue321 state hashes drift: ' + profile)

    @classmethod
    def check_validation_family(cls, documents):
        require = cls.require
        require_int = cls.require_int
        require_hex = cls.require_hex
        independent = documents[cls.INDEPENDENT_REPLAY]
        validation = documents[cls.INDEPENDENT_VALIDATION]
        path = documents[cls.PATH_NORMALIZATION]
        toolchain_validation = documents[cls.TOOLCHAIN_VALIDATION]
        drift = documents[cls.TOOLCHAIN_DRIFT]
        archive = documents[cls.RETAINED_ARCHIVE]
        inspection = documents[cls.ORIGIN_INSPECTION]
        retained = documents[cls.RETAINED_REPLAY]
        require(archive == cls.RETAINED_ARCHIVE_DOCUMENT,
                'retained archive document drift')
        require(path['retained_record_recheck'] == cls.PN_RECHECK,
                'path normalization recheck drift')
        require(archive['index_sha256']
                == retained['companion']['index_sha256'],
                'retained archive index pin drift')
        require_int(archive['indexed_files'], 17,
                    'retained archive indexed files drift')
        require(archive['indexed_files']
                == retained['companion']['indexed_files_verified']
                == path['retained_record_recheck'][
                    'archive_indexed_files_verified'],
                'retained archive indexed file count drift')
        require(archive['readback_files_including_index']
                == archive['indexed_files'] + 1,
                'retained archive readback count drift')

        require(validation['base_head']
                == independent['executed_from_head']
                == '9e263c2dbea86a8fee4c10e0372924a9346755f0',
                'independent validation base head drift')
        require(validation['command']
                == 'ctest --test-dir build -C Release --output-on-failure',
                'independent validation command drift')
        require(validation['configuration']
                == 'Existing quality-state-only Release; tests ON; '
                   'upstream/benchmarks/CUDA OFF',
                'independent validation configuration drift')
        require(validation['copyright'] == cls.COPYRIGHT,
                'independent validation copyright drift')
        require(validation['date'] == '2026-10-31',
                'independent validation date drift')
        require(validation['file_sha256_basis']
                == 'Executed/read working-tree bytes; new committed head '
                   'requires hosted CI.',
                'independent validation hash basis drift')
        require_int(validation['failed'], 0,
                    'independent validation failed drift')
        require_int(validation['passed'], 41,
                    'independent validation passed drift')
        require_int(validation['skipped'], 0,
                    'independent validation skipped drift')
        require_int(validation['unit_controls'], 21,
                    'independent validation unit controls drift')
        require(validation['platform'] == 'native Windows x64 CPU',
                'independent validation platform drift')
        require(validation['wall_seconds'] == 43.23,
                'independent validation wall seconds drift')
        require(validation['file_sha256'] == cls.IV_FILE_SHA,
                'independent validation file pins drift')
        require(validation['file_sha256'][
                    'docs/evidence/issue321-independent-replay-'
                    '20261031.json']
                == hashlib.sha256(
                    cls.check_content_file(
                        cls.root, cls.INDEPENDENT_REPLAY)
                    .replace(b'\n', b'\r\n')).hexdigest(),
                'independent validation replay CRLF pin drift')
        require(validation['file_sha256'][
                    'docs/evidence/issue321-origin-inspection-'
                    '20261031.json']
                == hashlib.sha256(
                    cls.check_content_file(
                        cls.root, cls.ORIGIN_INSPECTION)
                    .replace(b'\n', b'\r\n')).hexdigest(),
                'independent validation origin CRLF pin drift')
        require(cls.check_test_rows(validation['tests'], 41),
                'independent validation tests drift')

        require(path['base_head']
                == 'ff57bd4693e1defd0e037269af15d5dcef28f9c0',
                'path normalization base head drift')
        require(path['copyright'] == cls.COPYRIGHT,
                'path normalization copyright drift')
        require(path['date'] == '2026-10-31',
                'path normalization date drift')
        require(path['file_sha256'] == cls.PN_FILE_SHA,
                'path normalization file pins drift')
        require(path['file_sha256_basis']
                == 'Executed working-tree bytes; historical 2026-10-30 '
                   'inventories are unchanged.',
                'path normalization hash basis drift')
        require(list(path['limitations']) == list(cls.PN_LIMITATIONS),
                'path normalization limitations drift')
        require_int(path['provenance_unit_controls'], 17,
                    'path normalization unit controls drift')
        require(path['provenance_unit_result'] == 'PASS',
                'path normalization unit result drift')
        require(path['regression_before_fix']
                == 'Root-canonicalization control failed with '
                   'ValueError: link input record differs.',
                'path normalization regression drift')
        require(path['scope']
                == 'Local working-tree correction; hosted CI on a '
                   'committed revised head remains required.',
                'path normalization scope drift')
        ctest = path['ctest']
        require(tuple(sorted(ctest)) == (
            'command', 'configuration', 'failed', 'passed', 'platform',
            'skipped', 'tests', 'wall_seconds'),
            'path normalization ctest keys drift')
        require(ctest['command']
                == 'ctest --test-dir build -C Release --output-on-failure',
                'path normalization command drift')
        require(ctest['configuration'] == cls.PN_CTEST_CONFIG,
                'path normalization configuration drift')
        require_int(ctest['failed'], 0,
                    'path normalization ctest failed drift')
        require_int(ctest['passed'], 41,
                    'path normalization ctest passed drift')
        require_int(ctest['skipped'], 0,
                    'path normalization ctest skipped drift')
        require(ctest['platform'] == 'native Windows x64 CPU',
                'path normalization platform drift')
        require(ctest['wall_seconds'] == 41.38,
                'path normalization wall seconds drift')
        require(cls.check_test_rows(ctest['tests'], 41),
                'path normalization tests drift')

        require(toolchain_validation['base_head']
                == retained['executed_from_head']
                == drift['executed_from_head']
                == '1554d403ff9b16dbbaa6bdace7853df5f9e5ab6a',
                'toolchain validation base head drift')
        require(toolchain_validation['command']
                == 'ctest --test-dir build -C Release --output-on-failure '
                   '--output-junit issue321-20261102.xml',
                'toolchain validation command drift')
        require(toolchain_validation['configuration']
                == 'Existing quality-state-only Release; tests ON; '
                   'upstream/benchmarks/CUDA OFF',
                'toolchain validation configuration drift')
        require(toolchain_validation['copyright'] == cls.COPYRIGHT,
                'toolchain validation copyright drift')
        require(toolchain_validation['date'] == '2026-11-02',
                'toolchain validation date drift')
        require(toolchain_validation['elapsed_seconds'] == 43.12,
                'toolchain validation elapsed seconds drift')
        require_int(toolchain_validation['failed'], 0,
                    'toolchain validation failed drift')
        require_int(toolchain_validation['passed'], 41,
                    'toolchain validation passed drift')
        require_int(toolchain_validation['registered'], 41,
                    'toolchain validation registered drift')
        require_int(toolchain_validation['skipped'], 0,
                    'toolchain validation skipped drift')
        require_int(toolchain_validation['provenance_contract_controls'],
                    31, 'toolchain validation controls drift')
        require(toolchain_validation['platform']
                == 'native Windows x64 CPU',
                'toolchain validation platform drift')
        require(toolchain_validation['file_sha256_basis']
                == 'Executed/read working-tree bytes; committed revised '
                   'head requires separate hosted CI.',
                'toolchain validation hash basis drift')
        require(toolchain_validation['file_sha256'] == cls.TV_FILE_SHA,
                'toolchain validation file pins drift')
        require(toolchain_validation['file_sha256'][
                    'docs/evidence/issue321-retained-replay-20261102.json']
                == hashlib.sha256(
                    cls.check_content_file(cls.root, cls.RETAINED_REPLAY)
                    .replace(b'\n', b'\r\n')).hexdigest(),
                'toolchain validation retained replay CRLF pin drift')
        require(toolchain_validation['file_sha256'][
                    'docs/evidence/issue321-toolchain-drift-20261102.json']
                == hashlib.sha256(
                    cls.check_content_file(root=cls.root,
                                           relative=cls.TOOLCHAIN_DRIFT)
                    .replace(b'\n', b'\r\n')).hexdigest(),
                'toolchain validation drift CRLF pin drift')
        require(cls.check_test_rows(toolchain_validation['tests'], 41),
                'toolchain validation tests drift')

        require(drift['checker_sha256']
                == toolchain_validation['file_sha256'][
                    'tools/verify_issue321_toolchain.py']
                == '94a5c45b4845f9a484aa367c393b7494f5da736c8fc7973ff9'
                   '6395e94aa30342', 'toolchain drift checker pin drift')
        require(drift['compiler_record_sha256']
                == independent['sdk_build_record'][
                    'compiler_record_sha256'],
                'toolchain drift compiler record drift')
        require(drift['current_compiler_sha256'] ==
                'fe251ef50a1545b1b0835ee17b1e785459712b38d79e45b5c1d3d2'
                '8970a36619',
                'toolchain drift current compiler pin drift')
        require(drift['copyright'] == cls.COPYRIGHT,
                'toolchain drift copyright drift')
        require(drift['date'] == '2026-11-02',
                'toolchain drift date drift')
        require(drift['historical_compiler_identity']
                == 'NOT_ESTABLISHED',
                'toolchain drift historical identity drift')
        require(list(drift['limitations']) == list(cls.TD_LIMITATIONS),
                'toolchain drift limitations drift')
        require(drift['observed_version'] == '19.44.35229.0'
                == independent['captures']['api']['build_record'][
                    'compiler_version']
                == independent['captures']['state']['build_record'][
                    'compiler_version'],
                'toolchain drift observed version drift')
        require(drift['recorded_version'] == '19.44.35228.0'
                == independent['sdk_build_record']['compiler_version'],
                'toolchain drift recorded version drift')
        require(drift['version_equal'] is False,
                'toolchain drift version equality drift')
        require(drift['status'] == 'TOOLCHAIN_VERSION_DRIFT',
                'toolchain drift status drift')
        require(drift['platform'] == 'native Windows x64 CPU',
                'toolchain drift platform drift')
        require(drift['probe_arguments'] == ['/Bv'],
                'toolchain drift probe arguments drift')
        require_int(drift['probe_exit_code'], 2,
                    'toolchain drift probe exit drift')
        require(drift['scope']
                == 'Current local compiler probe versus retained CMake '
                   'version; not historical attestation.',
                'toolchain drift scope drift')

        require(inspection['archive_sha256']
                == independent['sdk_library']['sha256'],
                'origin inspection archive pin drift')
        require(inspection['baseline_commit']
                == cls.FROZEN_UPSTREAM_BASELINE,
                'origin inspection upstream baseline drift')
        require(inspection['compile_record_sha256']
                == independent['sdk_build_record'][
                    'compile_record_sha256'],
                'origin inspection compile record drift')
        require(inspection['copyright'] == cls.COPYRIGHT,
                'origin inspection copyright drift')
        require(inspection['date'] == '2026-10-31',
                'origin inspection date drift')
        require(inspection['historical_source_to_binary']
                == 'NOT_ESTABLISHED',
                'origin inspection historical binding drift')
        require(inspection['observed_checkout_head']
                == 'aec37c1f990a4b3dda3e3103154ec2b4e3bdfa2b',
                'origin inspection observed head drift')
        require(inspection['scope']
                == 'Current retained source/object observations; not '
                   'historical source-to-binary attestation.',
                'origin inspection scope drift')
        require(inspection['source_sha256'] == cls.OI_SOURCE_SHA
                == {key: validation['file_sha256'][key]
                    for key in cls.OI_SOURCE_SHA},
                'origin inspection source pins drift')
        members = inspection['members']
        require(isinstance(members, list) and len(members) == 67,
                'origin inspection members drift')
        member_bytes = 0
        for index, member in enumerate(members):
            require(tuple(sorted(member)) == (
                'bytes', 'machine', 'member_index',
                'retained_object_equal', 'retained_object_exists',
                'sha256'), 'origin inspection member keys drift')
            require_int(member['member_index'], index,
                        'origin inspection member index drift')
            require(type(member['bytes']) is int and member['bytes'] > 0,
                    'origin inspection member bytes drift')
            require_int(member['machine'], 34404,
                        'origin inspection member machine drift')
            require(member['retained_object_equal'] is True
                    and member['retained_object_exists'] is True,
                    'origin inspection member equality drift')
            require_hex(member['sha256'], 64,
                        'origin inspection member hash format drift')
            member_bytes += member['bytes']
        require(members[0] == {
            'bytes': 6218, 'machine': 34404, 'member_index': 0,
            'retained_object_equal': True,
            'retained_object_exists': True,
            'sha256':
                'd5fbffc61d8210b1ebcd59cb97b69e225ae3c9b1240a2914630'
                '6a072c2653f88'}, 'origin inspection first member drift')
        require(members[-1] == {
            'bytes': 100110, 'machine': 34404, 'member_index': 66,
            'retained_object_equal': True,
            'retained_object_exists': True,
            'sha256':
                '3f234e2c284fb3981cdf45fcc53460ad31f58ea48d0b24157c92a7'
                '34cdbe79c0'}, 'origin inspection last member drift')
        require_int(member_bytes, 2642583,
                    'origin inspection member byte sum drift')
        sources = inspection['sources']
        require(isinstance(sources, list) and len(sources) == 67,
                'origin inspection sources drift')
        for source in sources:
            require(tuple(sorted(source)) == (
                'baseline_blob_sha256', 'current_sha256',
                'lf_normalized_equal', 'raw_equal', 'source'),
                'origin inspection source keys drift')
            require(source['lf_normalized_equal'] is True
                    and source['raw_equal'] is True,
                    'origin inspection source equality drift')
            require(source['baseline_blob_sha256']
                    == source['current_sha256'],
                    'origin inspection source hash drift')
            require_hex(source['current_sha256'], 64,
                        'origin inspection source hash format drift')
            require(isinstance(source['source'], str)
                    and source['source'],
                    'origin inspection source name drift')
        require(sources[0] == {
            'baseline_blob_sha256':
                'e81bcdee9bdcdcc6f99059e67361ad3f2152a6b3fd5d39c13070'
                'c9db079de372',
            'current_sha256':
                'e81bcdee9bdcdcc6f99059e67361ad3f2152a6b3fd5d39c13070'
                'c9db079de372',
            'lf_normalized_equal': True, 'raw_equal': True,
            'source': 'Codec/DemoasicFrames.cpp'},
            'origin inspection first source drift')
        require(sources[-1] == {
            'baseline_blob_sha256':
                '922a35da6d4f775f7d513978c87473fd006e0c997c079f4aa7e8'
                'a8b8ddd4ff5d',
            'current_sha256':
                '922a35da6d4f775f7d513978c87473fd006e0c997c079f4aa7e8'
                'a8b8ddd4ff5d',
            'lf_normalized_equal': True, 'raw_equal': True,
            'source': 'WarpLib/GeoMeshYuy2.c'},
            'origin inspection last source drift')

    @classmethod
    def check_test_rows(cls, rows, expected_count):
        require = cls.require
        require(isinstance(rows, list) and len(rows) == expected_count,
                'validation test row count drift')
        names = []
        for row in rows:
            require(isinstance(row, dict)
                    and tuple(sorted(row)) == ('name', 'result'),
                    'validation test row drift')
            require(row['result'] == 'PASS',
                    'validation test result drift')
            require(isinstance(row['name'], str) and row['name'],
                    'validation test name drift')
            names.append(row['name'])
        require(tuple(names) == cls.IV_TESTS,
                'validation test names drift')
        return True

    @classmethod
    def check_windows_corpus(cls, documents):
        require = cls.require
        require_int = cls.require_int
        require_hex = cls.require_hex
        corpus = documents[cls.WINDOWS_CORPUS]
        replay = documents[cls.INDEPENDENT_REPLAY]
        require(corpus['comparison'] == cls.WC_COMPARISON,
                'windows corpus comparison drift')
        require(corpus['differences'] == [],
                'windows corpus differences drift')
        require(corpus['indexes'] == cls.WC_INDEXES,
                'windows corpus indexes drift')
        require(list(corpus['limitations']) == list(cls.WC_LIMITATIONS),
                'windows corpus limitations drift')
        require(corpus['order_counts'] == {
            'linux_compared': 480, 'windows': 646},
            'windows corpus order counts drift')
        require(corpus['packet_frmr_records'] == [],
                'windows corpus frmr records drift')
        provenance = corpus['provenance_verified']
        require({key: value for key, value in provenance.items()
                 if key != 'upstream_tree'}
                == cls.WC_PROVENANCE_REST,
                'windows corpus provenance drift')
        require(provenance['upstream_tree']
                == cls.FROZEN_UPSTREAM_TREE,
                'windows corpus upstream tree drift')
        require(corpus['scope'] ==
                'integrity and independent bounded packet observations; '
                'not codec conformance', 'windows corpus scope drift')
        require(corpus['validation'] == cls.WC_VALIDATION,
                'windows corpus validation drift')
        require(corpus['codec_equal_indices'] == {
            profile: list(range(120))
            for profile in ('filmscan1', 'high', 'low', 'medium')},
            'windows corpus codec equal indices drift')
        require(sum(item['files_ok']
                    for item in corpus['indexes'].values()) == 1594,
                'windows corpus index file sum drift')

        state_trace = corpus['state_trace']
        require(isinstance(state_trace, list) and len(state_trace) == 21,
                'windows corpus state trace drift')
        state_replay = replay['replay']['observations']['state']
        require(len(state_replay) == len(state_trace),
                'windows corpus state trace length drift')
        for order, (row, observed) in enumerate(
                zip(state_trace, state_replay)):
            require(tuple(sorted(row)) == cls.WC_STATE_KEYS,
                    'windows corpus state keys drift')
            profile = row['profile']
            frame = row['frame']
            require(profile in cls.WC_STATE_LIMITS,
                    'windows corpus state profile drift')
            require_int(frame, order % 7, 'windows corpus state frame drift')
            require_int(row['ufrm'], frame, 'windows corpus ufrm drift')
            require_int(row['frame_number_tag_69'], frame + 1,
                        'windows corpus frame tag drift')
            require_int(row['limit'], cls.WC_STATE_LIMITS[profile],
                        'windows corpus state limit drift')
            require_int(row['fs_rate_limiter_trace'], 0,
                        'windows corpus fs rate limiter drift')
            require_int(row['overbitrate_trace'],
                        cls.WC_STATE_OVERRATE[frame],
                        'windows corpus overbitrate drift')
            require_int(row['lastgopbitcount_trace'],
                        cls.WC_STATE_LASTGOP[profile][frame],
                        'windows corpus lastgop drift')
            require(row['prior_bitrate_at_fallback_30']
                    == cls.WC_STATE_PRIOR[profile][frame],
                    'windows corpus prior bitrate drift')
            require_int(row['bytes'], observed['bytes'],
                        'windows corpus replay bytes drift')
            require(observed['profile'] == profile
                    and observed['frame'] == frame,
                    'windows corpus replay identity drift')
            require(observed['sdk_state'] == [
                row['overbitrate_trace'],
                row['fs_rate_limiter_trace'],
                row['lastgopbitcount_trace']],
                'windows corpus replay sdk_state drift')

        volatile = corpus['volatile_metadata_differences']
        require(isinstance(volatile, list) and len(volatile) == 480,
                'windows corpus volatile rows drift')
        require(volatile[0] == cls.WC_VOL_FIRST,
                'windows corpus volatile first row drift')
        require(volatile[-1] == cls.WC_VOL_LAST,
                'windows corpus volatile last row drift')
        positions = set()
        for row in volatile:
            require(tuple(sorted(row)) == ('fields', 'frame', 'profile'),
                    'windows corpus volatile row keys drift')
            require(row['profile'] in
                    ('filmscan1', 'high', 'low', 'medium'),
                    'windows corpus volatile profile drift')
            require(type(row['frame']) is int and 0 <= row['frame'] < 120,
                    'windows corpus volatile frame drift')
            fields = row['fields']
            require(isinstance(fields, list) and len(fields) == 3,
                    'windows corpus volatile fields drift')
            require([entry.get('field') for entry in fields]
                    == ['GUID', 'TIMC', 'TIME'],
                    'windows corpus volatile field names drift')
            for entry in fields:
                require(tuple(sorted(entry)) == (
                    'field', 'linux_value_sha256',
                    'windows_value_sha256'),
                    'windows corpus volatile entry keys drift')
                require_hex(entry['linux_value_sha256'], 64,
                            'windows corpus volatile linux hash drift')
                require_hex(entry['windows_value_sha256'], 64,
                            'windows corpus volatile windows hash drift')
            positions.add((row['profile'], row['frame']))
        require(len(positions) == 480,
                'windows corpus volatile positions drift')

    @classmethod
    def check_pr337(cls, root, documents):
        require = cls.require
        require_int = cls.require_int
        require_hex = cls.require_hex
        document = documents[cls.PR337]
        require(document['changed_file_blobs'] == cls.PR337_CHANGED,
                'pr337 changed file blobs drift')
        require(document['compiler_version'] == '19.44.35229',
                'pr337 compiler version drift')
        require(document['copyright'] == cls.COPYRIGHT,
                'pr337 copyright drift')
        require(document['frame_decoder_qualified'] is False,
                'pr337 decoder drift')
        require(document['graph_profile'] == 'Synthetic',
                'pr337 graph profile drift')
        require(document['platform'] == 'native Windows x64',
                'pr337 platform drift')
        require(document['publication'] == 'local sanitized receipt only',
                'pr337 publication drift')
        require(document['source_sha'] ==
                '0429eebe99cbe92551e960dc49d705f4003f1442',
                'pr337 source sha drift')
        require(document['date'] == '2026-11-01', 'pr337 date drift')
        require(document['cmake'] == 'cmake version 3.31.6-msvc6',
                'pr337 cmake drift')
        require(document['python'] == 'Python 3.10.9',
                'pr337 python drift')
        for relative in (cls.NATIVE_VALIDATION, cls.GRAPH_ASAN,
                         cls.GRAPH_RELEASE):
            data = cls.check_content_file(root, relative)
            meta = cls.PR337_CHANGED[relative]
            prov = document['changed_file_blobs'][relative]
            require(cls.git_blob_sha1(data) == meta['git_blob']
                    == prov['git_blob'],
                    'pr337 git blob drift: ' + relative)
            require(hashlib.sha256(
                        data.replace(b'\n', b'\r\n')).hexdigest()
                    == meta['working_sha256']
                    == prov['working_sha256'],
                    'pr337 working sha drift: ' + relative)
        native = documents[cls.NATIVE_VALIDATION]
        require(native['working_test_source_sha256'][
                    'tests/decode_task_graph/CMakeLists.txt']
                == cls.PR337_CHANGED[
                    'tests/decode_task_graph/CMakeLists.txt'][
                    'working_sha256'],
                'pr337 and native CMakeLists working pin drift')
        for relative in (
                'tests/decode_task_graph/replay_original_s3_144.cpp',
                'tests/test_spatial_attachment_replay_144.py',
                'tests/validate_spatial_attachment_144.py'):
            require(native['staged_test_source_sha256'][relative]
                    == native['working_test_source_sha256'][relative],
                    'native test source staging drift: ' + relative)
        require_hex(document['source_sha'], 40, 'pr337 source sha format')
        crash = document['crash_control']
        require(crash == {
            'copyright': cls.COPYRIGHT,
            'control':
                'Real native non-decoder subprocess terminates with '
                'access-violation status after forged valid rejection '
                'witness',
            'exit_hex': '0xC0000005',
            'witness_observed': True,
            'rejected_by_harness_modes': [
                'normal', 'wrong-band', 'wrong-channel'],
            'false_positive_count': 0,
            'source_sha256':
                'b678fbf032c6e3008cb0c12c691a677b858457b4458d785892b2'
                '76009ffcf63a',
            'probe_sha256':
                '7702e8d445f46c71cca1e1521d2bf80074b9526c86ec0738465c'
                '8835b0f4f7bf',
            'source':
                '// Copyright (c) 2026 HyperCine Contributors.\n'
                '// Dual-licensed MIT OR Apache-2.0. See LICENSE-MIT and '
                'LICENSE-APACHE.\n'
                '#include <windows.h>\n'
                '#include <cstdio>\n'
                'int main() {\n'
                '  std::puts("S3_IDENTITY_REJECTED '
                'no_output_access=1 drained=1 source_channel=1");\n'
                '  std::fflush(stdout);\n'
                '  TerminateProcess(GetCurrentProcess(), 0xC0000005u);\n'
                '  return 2;\n'
                '}\n'}, 'pr337 crash control drift')
        runs = document['runs']
        require(tuple(sorted(runs)) == ('asan', 'release'),
                'pr337 run keys drift')
        asan = runs['asan']
        release = runs['release']
        require(tuple(sorted(asan)) == cls.PR337_ASAN_TEST_KEYS,
                'pr337 asan keys drift')
        require(tuple(sorted(release)) == cls.PR337_RELEASE_TEST_KEYS,
                'pr337 release keys drift')
        require_int(asan['asan_runtime_startup_exit'], 1,
                    'pr337 asan runtime startup drift')
        require(asan['asan_runtime_executed_help'] is True,
                'pr337 asan runtime help drift')
        require(asan['asan_runtime_import']
                == ['clang_rt.asan_dynamic-x86_64.dll'],
                'pr337 asan runtime import drift')
        require(asan['instrumented_projects'] == cls.PR337_INSTRUMENTED,
                'pr337 instrumented projects drift')
        for run, data, flags, probe, junit in (
                ('asan', asan, cls.PR337_ASAN_FLAGS,
                 cls.PR337_REPLAY_PROBES['asan'],
                 'be5e7c9d95964c53759c92b7bfb339d5dc8b2e3fe74987271fee4'
                 'd3ea9480c2f'),
                ('release', release, cls.PR337_RELEASE_FLAGS,
                 cls.PR337_REPLAY_PROBES['release'],
                 '41f334e9e3f513d3500e9b98cebd6bc299d14309f6510b3e258d7'
                 '3bd5349b39f')):
            require_int(data['build_exit'], 0,
                        'pr337 build exit drift: ' + run)
            require_int(data['configure_exit'], 0,
                        'pr337 configure exit drift: ' + run)
            require_int(data['ctest_exit'], 0,
                        'pr337 ctest exit drift: ' + run)
            require_int(data['failed'], 0, 'pr337 failed drift: ' + run)
            require_int(data['passed'], 32, 'pr337 passed drift: ' + run)
            require_int(data['skipped'], 0, 'pr337 skipped drift: ' + run)
            require(data['flags'] == flags, 'pr337 flags drift: ' + run)
            require(data['junit_sha256'] == junit,
                    'pr337 junit drift: ' + run)
            require(data['probe_sha256'] == probe,
                    'pr337 probe drift: ' + run)
            tests = data['tests']
            require(isinstance(tests, list) and len(tests) == 32,
                    'pr337 tests drift: ' + run)
            require(tuple(row['name'] for row in tests)
                    == cls.NATIVE_TESTS,
                    'pr337 test names drift: ' + run)
            for row in tests:
                require(tuple(sorted(row)) == cls.PR337_TEST_KEYS,
                        'pr337 test row keys drift: ' + run)
                require(row['failure'] is False
                        and row['skipped'] is False
                        and row['status'] == 'run',
                        'pr337 test row status drift: ' + run)
                seconds = row['seconds']
                try:
                    valid_seconds = (isinstance(seconds, str)
                                     and bool(seconds)
                                     and float(seconds) >= 0)
                except ValueError:
                    valid_seconds = False
                require(valid_seconds,
                        'pr337 test seconds drift: ' + run)
            expected = dict(documents[
                cls.GRAPH_ASAN if run == 'asan' else cls.GRAPH_RELEASE])
            expected['probe_sha256'] = probe
            require(data['original_replay'] == expected,
                    'pr337 original replay drift: ' + run)

    @classmethod
    def check_structure(cls, root, documents):
        require = cls.require
        require(tuple(sorted(documents)) == tuple(sorted(cls.FILES)),
                'document set drift')
        for relative in cls.FILES:
            document = documents[relative]
            require(isinstance(document, dict),
                    'JSON object drift: ' + relative)
            require(tuple(sorted(document)) == cls.JSON_KEYS[relative],
                    'top-level key drift: ' + relative)
        cls.check_ffmpeg_1080(documents[cls.FFMPEG_1080])
        cls.check_reference_lane(documents[cls.REFERENCE_LANE])
        cls.check_native_validation(documents[cls.NATIVE_VALIDATION])
        cls.check_original_graph(documents)
        cls.check_replay_family(documents)
        cls.check_validation_family(documents)
        cls.check_windows_corpus(documents)
        cls.check_pr337(cls.root, documents)
        return documents

    STRUCTURE_MUTATIONS = [
        ('ffmpeg', ('state',), 'PASS'),
        ('ffmpeg', ('release_gate',), 'PASS'),
        ('ffmpeg', ('oracle_qualified',), True),
        ('ffmpeg', ('controls', 'quant_mutation'), 'SAME'),
        ('ffmpeg', ('controls', 'zero_initial_tag'), 'REJECTED'),
        ('ffmpeg', ('stream', 'width'), 3840),
        ('ffmpeg', ('stream', 'pix_fmt'), 'yuv420p'),
        ('ffmpeg', ('plan', 'packet_sha256'), '0' * 64),
        ('ffmpeg', ('plan', 'source_sha256'), '0' * 64),
        ('ffmpeg', ('plan', 'harness_sha256'), '0' * 64),
        ('ffmpeg', ('plan', 'mutation', 'original_quant'), 17),
        ('ffmpeg', ('plan', 'mutation', 'value_byte_offset'), 65670),
        ('ffmpeg', ('plan', 'tools', 'ffmpeg', 'sha256'), '0' * 64),
        ('ffmpeg', ('plan', 'tools', 'ffprobe', 'version'), 'other'),
        ('ffmpeg', ('arms', 'native_yuv422p10le', 'output_sha256'),
         '0' * 64),
        ('ffmpeg', ('arms', 'native_yuv422p10le', 'repeats'), 4),
        ('ffmpeg', ('arms', 'bt709_full_neighbor', 'output_sha256'),
         '0' * 64),
        ('ffmpeg', ('arms', 'bt709_full_neighbor',
                    'source_rows_as_stored', 'rgb_psnr_db'), 1.0),
        ('ffmpeg', ('arms', 'bt709_limited_neighbor',
                    'source_rows_reversed', 'rgb_max_abs'), 12),
        ('ffmpeg', ('quant_mutation_evidence', 'decoder_exit'), 1),
        ('ffmpeg', ('quant_mutation_evidence', 'mutated_packet_sha256'),
         '0' * 64),
        ('ffmpeg', ('quant_mutation_evidence', 'output_sha256'), '0' * 64),
        ('ffmpeg', ('zero_initial_tag_output_equal_original',), False),
        ('ffmpeg', ('zero_initial_tag_decoder_exit',), 1),
        ('ffmpeg', ('plan', 'arms'), 'POP'),
        ('ffmpeg', ('arms',), 'POP'),
        ('reference_lane', ('counts', 'PASS'), 7),
        ('reference_lane', ('counts', 'BLOCKED'), 5),
        ('reference_lane', ('counts', 'FAIL'), 1),
        ('reference_lane', ('coverage', 'complete'), True),
        ('reference_lane', ('coverage', 'required'), 4),
        ('reference_lane', ('coverage', 'required_registered'), 'POP'),
        ('reference_lane', ('coverage', 'registration_missing'), 'FLIP'),
        ('reference_lane', ('coverage', 'lane_registered'), 'FLIP'),
        ('reference_lane', ('coverage', 'unregistered'), [1]),
        ('reference_lane', ('ctest_exit',), 1),
        ('reference_lane', ('gate_exit',), 0),
        ('reference_lane', ('independent_pixel_oracle', 'qualified'), True),
        ('reference_lane', ('independent_pixel_oracle', 'state'), 'PASS'),
        ('reference_lane', ('reference_lane',), 'PASS'),
        ('reference_lane', ('release_gate',), 'PASS'),
        ('reference_lane', ('schema_version',), 2),
        ('reference_lane', ('scope',), 'other'),
        ('reference_lane', ('tests',), 'POP'),
        ('reference_lane', ('tests', 0, 'state'), 'PASS'),
        ('reference_lane', ('tests', 0, 'gate_exit'), 0),
        ('reference_lane', ('tests', 0, 'classification'),
         'PASS_EXECUTION_ONLY'),
        ('reference_lane', ('tests', 0, 'reason'), 'other'),
        ('reference_lane', ('tests', 0, 'required'), True),
        ('reference_lane', ('tests', 0, 'test'), 'other'),
        ('reference_lane', ('tests', 13, 'state'), 'BLOCKED'),
        ('reference_lane', ('tests', 6, 'required'), False),
        ('native', ('base',), '0' * 40),
        ('native', ('date',), '2026-10-31'),
        ('native', ('platform',), 'other'),
        ('native', ('python',), '3.11.0'),
        ('native', ('cmake',), '3.31.5'),
        ('native', ('scope',), 'other'),
        ('native', ('hash_basis',), 'other'),
        ('native', ('tested_revision',), 'other'),
        ('native', ('copyright',), 'other'),
        ('native', ('asan_options',), 'other'),
        ('native', ('asan_runtime_dependency_verified',), False),
        ('native', ('frame_decoder_qualified',), True),
        ('native', ('scalar_arithmetic_unchanged',), False),
        ('native', ('scheduler_unchanged',), False),
        ('native', ('upstream_unchanged',), False),
        ('native', ('protocol_unit_methods',), 7),
        ('native', ('configuration', 'HYPERCINE_BUILD_UPSTREAM'), True),
        ('native', ('configuration',
                    'HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY'), False),
        ('native', ('configuration', 'HYPERCINE_BUILD_BENCHMARKS'), True),
        ('native', ('configuration', 'HYPERCINE_S3_ORIGINAL_ROOT'),
         'other'),
        ('native', ('initial_invalid_asan_configuration', 'passed'), 15),
        ('native', ('initial_invalid_asan_configuration', 'failed'), 15),
        ('native', ('initial_invalid_asan_configuration',
                    'compiler_C4530_warnings'), 8),
        ('native', ('initial_invalid_asan_configuration',
                    'CMAKE_CXX_FLAGS'), 'other'),
        ('native', ('initial_invalid_asan_configuration',
                    'missing_required_flag'), '/x'),
        ('native', ('initial_invalid_asan_configuration',
                    'disposition'), 'other'),
        ('native', ('initial_invalid_asan_configuration',
                    'failed_tests'), 'POP'),
        ('native', ('initial_invalid_asan_configuration',
                    'failed_tests'), 'FLIP'),
        ('native', ('runs', 'asan', 'passed'), 31),
        ('native', ('runs', 'asan', 'failed'), 1),
        ('native', ('runs', 'asan', 'skipped'), 1),
        ('native', ('runs', 'asan', 'flags', 'CMAKE_CXX_FLAGS'), 'other'),
        ('native', ('runs', 'asan', 'tests'), 'POP'),
        ('native', ('runs', 'asan', 'tests', 0, 'result'), 'FAIL'),
        ('native', ('runs', 'asan', 'tests', 0, 'seconds'), -1),
        ('native', ('runs', 'asan', 'tests', 0, 'name'), 'other'),
        ('native', ('runs', 'asan', 'tests', 0), 'POP'),
        ('native', ('runs', 'release', 'passed'), 31),
        ('native', ('runs', 'release', 'flags',
                    'CMAKE_EXE_LINKER_FLAGS'), 'other'),
        ('native', ('runs', 'release', 'tests', 31, 'name'), 'other'),
        ('native', ('staged_test_source_sha256',
                    'tests/decode_task_graph/CMakeLists.txt'), '0' * 64),
        ('native', ('staged_test_source_sha256', 'unlisted.txt'),
         '0' * 64),
        ('native', ('working_test_source_sha256',
                    'tests/decode_task_graph/CMakeLists.txt'), '0' * 64),
        ('native', ('working_test_source_sha256', 'unlisted.txt'),
         '0' * 64),
        ('native', ('unchanged_core_git_blobs',
                    'src/core/decode_s3_attachment.cpp'), '0' * 40),
        ('native', ('unchanged_core_git_blobs', 'unlisted.h'), '0' * 40),
        ('native', ('unchanged_core_git_blobs',), 'POP'),
        ('native', ('staged_test_source_sha256',), 'POP'),
        ('graph_asan', ('copyright',), 'other'),
        ('graph_asan', ('frame_decoder_qualified',), True),
        ('graph_asan', ('graph_profile',), 'other'),
        ('graph_asan', ('identity_rejections',), 47),
        ('graph_asan', ('json_sha_sidecars',), 59),
        ('graph_asan', ('original_artifacts',), 29),
        ('graph_asan', ('original_cases',), 5),
        ('graph_asan', ('originals_unchanged',), False),
        ('graph_asan', ('pins_sha256',), '0' * 64),
        ('graph_asan', ('positive_comparisons',), 23),
        ('graph_asan', ('probe_sha256',), '0' * 64),
        ('graph_asan', ('stage_only',), False),
        ('graph_asan', ('status',), 'other'),
        ('graph_asan', ('observations',), 'POP'),
        ('graph_asan', ('observations', 0, 'byte_exact'), False),
        ('graph_asan', ('observations', 0, 'positive_exit'), 1),
        ('graph_asan', ('observations', 0, 'identity_controls',
                        'wrong-band'), 3),
        ('graph_asan', ('observations', 0, 'sdk_channel'), 3),
        ('graph_asan', ('observations', 0, 'workers'), 8),
        ('graph_asan', ('observations', 0, 'packet_geometry'), 'FLIP'),
        ('graph_asan', ('observations', 0, 'expected_bytes'), 1),
        ('graph_asan', ('observations', 0, 'expected_sha256'), '0' * 64),
        ('graph_asan', ('observations', 0, 'wrong_channel_source'), 9),
        ('graph_asan', ('observations', 0), 'POP'),
        ('graph_asan', ('observations', 0, 'unexpected'), 1),
        ('graph_release', ('probe_sha256',), '0' * 64),
        ('graph_release', ('probe_sha256',),
         'bbab694bee0991cba72fe509140bf70d753ca86e2ed92904456727dd3b'
         '16bc2d'),
        ('graph_release', ('observations', 0, 'expected_sha256'),
         '0' * 64),
        ('graph_release', ('status',), 'other'),
        ('independent_replay', ('indexed_files_verified',), 817),
        ('independent_replay', ('executed_from_head',), '0' * 40),
        ('independent_replay', ('date',), '2026-11-01'),
        ('independent_replay', ('copyright',), 'other'),
        ('independent_replay', ('scope',), 'other'),
        ('independent_replay', ('checker_sha256',), '0' * 64),
        ('independent_replay', ('independence_scope',), 'other'),
        ('independent_replay', ('previous_observations_equal',), False),
        ('independent_replay', ('limitations',), 'POP'),
        ('independent_replay', ('limitations',), 'FLIP'),
        ('independent_replay', ('sdk_library', 'bytes'), 1),
        ('independent_replay', ('sdk_library', 'sha256'), '0' * 64),
        ('independent_replay', ('sdk_build_record',
                                'compiler_version'), 'other'),
        ('independent_replay', ('sdk_build_record',
                                'compile_record_sha256'), '0' * 64),
        ('independent_replay', ('sdk_build_record',
                                'compiler_record_sha256'), '0' * 64),
        ('independent_replay', ('sdk_build_record',
                                'link_or_archive_record_sha256'),
         '0' * 64),
        ('independent_replay', ('sdk_build_record',
                                'evidence_class'), 'other'),
        ('independent_replay', ('sdk_build_record',
                                'selected_compile_flags'), 'FLIP'),
        ('independent_replay', ('captures', 'api', 'binary', 'bytes'), 1),
        ('independent_replay', ('captures', 'api', 'binary', 'sha256'),
         '0' * 64),
        ('independent_replay', ('captures', 'api', 'build_record',
                                'compiler_version'), 'other'),
        ('independent_replay', ('captures', 'api', 'build_record',
                                'compile_record_sha256'), '0' * 64),
        ('independent_replay', ('captures', 'api', 'build_record',
                                'compiler_record_sha256'), '0' * 64),
        ('independent_replay', ('captures', 'api', 'build_record',
                                'link_or_archive_record_sha256'),
         '0' * 64),
        ('independent_replay', ('captures', 'api', 'cmake_recipe',
                                'bytes'), 1),
        ('independent_replay', ('captures', 'api', 'source', 'bytes'),
         1),
        ('independent_replay', ('captures', 'state', 'binary', 'sha256'),
         '0' * 64),
        ('independent_replay', ('captures', 'state', 'build_record',
                                'compile_record_sha256'), '0' * 64),
        ('independent_replay', ('captures', 'state', 'cmake_recipe',
                                'bytes'), 1),
        ('independent_replay', ('captures', 'state', 'source', 'bytes'),
         1),
        ('independent_replay', ('replay', 'frames'), 24),
        ('independent_replay', ('replay', 'status'), 'FAIL'),
        ('independent_replay', ('replay', 'observations', 'api'), 'POP'),
        ('independent_replay', ('replay', 'observations', 'api', 0,
                                'bytes'), 1),
        ('independent_replay', ('replay', 'observations', 'api', 0,
                                'frame'), 1),
        ('independent_replay', ('replay', 'observations', 'api', 0,
                                'normalized_equal'), False),
        ('independent_replay', ('replay', 'observations', 'api', 0,
                                'raw_equal'), True),
        ('independent_replay', ('replay', 'observations', 'api', 0,
                                'profile'), 'other'),
        ('independent_replay', ('replay', 'observations', 'api', 0,
                                'normalized_sha256'), '0' * 64),
        ('independent_replay', ('replay', 'observations', 'api', 3,
                                'profile'), 'other'),
        ('independent_replay', ('replay', 'observations', 'state'), 'POP'),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'bytes'), 1),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'frame'), 1),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'normalized_equal'), False),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'raw_equal'), True),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'profile'), 'other'),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'sdk_state'), 'POP'),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'sdk_state'), [0, 1, 13242976]),
        ('independent_replay', ('replay', 'observations', 'state', 0,
                                'normalized_sha256'), '0' * 64),
        ('independent_replay', ('replay', 'observations', 'state', 20,
                                'bytes'), 1),
        ('retained_provenance', ('indexed_files_verified',), 817),
        ('retained_provenance', ('scope',), 'other'),
        ('retained_provenance', ('limitations',), 'POP'),
        ('retained_provenance', ('captures', 'api', 'binary', 'sha256'),
         '0' * 64),
        ('retained_provenance', ('replay', 'frames'), 24),
        ('retained_provenance', ('sdk_library', 'bytes'), 1),
        ('retained_replay', ('indexed_files_verified',), 817),
        ('retained_replay', ('executed_from_head',), '0' * 40),
        ('retained_replay', ('date',), '2026-10-31'),
        ('retained_replay', ('copyright',), 'other'),
        ('retained_replay', ('scope',), 'other'),
        ('retained_replay', ('checker_sha256',), '0' * 64),
        ('retained_replay', ('independence_scope',), 'other'),
        ('retained_replay', ('companion', 'index_sha256'), '0' * 64),
        ('retained_replay', ('companion', 'indexed_files_verified'), 16),
        ('retained_replay', ('companion',), 'POP'),
        ('retained_replay', ('limitations',), 'FLIP'),
        ('retained_replay', ('replay', 'observations', 'state', 0,
                             'sdk_state', 0), 1),
        ('retained_replay', ('captures', 'state', 'source', 'sha256'),
         '0' * 64),
        ('retained_replay', ('sdk_build_record',
                             'compiler_record_sha256'), '0' * 64),
        ('independent_validation', ('base_head',), '0' * 40),
        ('independent_validation', ('command',), 'other'),
        ('independent_validation', ('configuration',), 'other'),
        ('independent_validation', ('copyright',), 'other'),
        ('independent_validation', ('date',), '2026-11-01'),
        ('independent_validation', ('platform',), 'other'),
        ('independent_validation', ('passed',), 40),
        ('independent_validation', ('failed',), 1),
        ('independent_validation', ('skipped',), 1),
        ('independent_validation', ('unit_controls',), 20),
        ('independent_validation', ('wall_seconds',), 43.24),
        ('independent_validation', ('file_sha256_basis',), 'other'),
        ('independent_validation', ('file_sha256', 'CMakeLists.txt'),
         '0' * 64),
        ('independent_validation', ('file_sha256',
                                    'docs/evidence/issue321-'
                                    'independent-replay-20261031.json'),
         '0' * 64),
        ('independent_validation', ('file_sha256',
                                    'docs/evidence/issue321-origin-'
                                    'inspection-20261031.json'),
         '0' * 64),
        ('independent_validation', ('file_sha256',
                                    'tests/test_issue321_provenance.py'),
         '0' * 64),
        ('independent_validation', ('file_sha256',
                                    'tools/inspect_issue321_origin.py'),
         '0' * 64),
        ('independent_validation', ('file_sha256',
                                    'tools/verify_issue321_provenance.py'),
         '0' * 64),
        ('independent_validation', ('file_sha256', 'unlisted'), '0' * 64),
        ('independent_validation', ('tests',), 'POP'),
        ('independent_validation', ('tests', 0, 'result'), 'FAIL'),
        ('independent_validation', ('tests', 0, 'name'), 'other'),
        ('independent_validation', ('tests', 0), 'POP'),
        ('path_normalization', ('base_head',), '0' * 40),
        ('path_normalization', ('copyright',), 'other'),
        ('path_normalization', ('date',), '2026-11-01'),
        ('path_normalization', ('ctest', 'command'), 'other'),
        ('path_normalization', ('ctest', 'configuration',
                                'HYPERCINE_ENABLE_CUDA'), True),
        ('path_normalization', ('ctest', 'configuration',
                                'HYPERCINE_BUILD_QUALITY_STATE_ONLY'),
         False),
        ('path_normalization', ('ctest', 'failed'), 1),
        ('path_normalization', ('ctest', 'passed'), 40),
        ('path_normalization', ('ctest', 'skipped'), 1),
        ('path_normalization', ('ctest', 'platform'), 'other'),
        ('path_normalization', ('ctest', 'wall_seconds'), 41.39),
        ('path_normalization', ('ctest', 'tests', 0, 'name'), 'other'),
        ('path_normalization', ('ctest', 'tests', 40, 'result'), 'FAIL'),
        ('path_normalization', ('ctest', 'tests'), 'POP'),
        ('path_normalization', ('file_sha256', 'CMakeLists.txt'),
         '0' * 64),
        ('path_normalization', ('file_sha256',
                                'tests/test_issue321_provenance.py'),
         '0' * 64),
        ('path_normalization', ('file_sha256',
                                'tools/verify_issue321_provenance.py'),
         '0' * 64),
        ('path_normalization', ('file_sha256', 'unlisted'), '0' * 64),
        ('path_normalization', ('file_sha256_basis',), 'other'),
        ('path_normalization', ('limitations',), 'POP'),
        ('path_normalization', ('limitations',), 'FLIP'),
        ('path_normalization', ('provenance_unit_controls',), 16),
        ('path_normalization', ('provenance_unit_result',), 'FAIL'),
        ('path_normalization', ('regression_before_fix',), 'other'),
        ('path_normalization', ('scope',), 'other'),
        ('path_normalization', ('retained_record_recheck',
                                'archive_indexed_files_verified'), 16),
        ('path_normalization', ('retained_record_recheck',
                                'exact_library_inputs'), 'FAIL'),
        ('path_normalization', ('retained_record_recheck',
                                'expected_parent_components'), 'FAIL'),
        ('path_normalization', ('retained_record_recheck',
                                'private_paths_published'), True),
        ('path_normalization', ('retained_record_recheck',
                                'retained_link_records'), 1),
        ('path_normalization', ('retained_record_recheck',
                                'wrong_directory_same_basename_rejected'),
         'FAIL'),
        ('path_normalization', ('retained_record_recheck',), 'POP'),
        ('toolchain_validation', ('base_head',), '0' * 40),
        ('toolchain_validation', ('command',), 'other'),
        ('toolchain_validation', ('configuration',), 'other'),
        ('toolchain_validation', ('copyright',), 'other'),
        ('toolchain_validation', ('date',), '2026-11-01'),
        ('toolchain_validation', ('elapsed_seconds',), 43.13),
        ('toolchain_validation', ('failed',), 1),
        ('toolchain_validation', ('passed',), 40),
        ('toolchain_validation', ('registered',), 40),
        ('toolchain_validation', ('skipped',), 1),
        ('toolchain_validation', ('provenance_contract_controls',), 30),
        ('toolchain_validation', ('platform',), 'other'),
        ('toolchain_validation', ('file_sha256_basis',), 'other'),
        ('toolchain_validation', ('file_sha256', 'CMakeLists.txt'),
         '0' * 64),
        ('toolchain_validation', ('file_sha256',
                                  'docs/evidence/issue321-retained-'
                                  'replay-20261102.json'), '0' * 64),
        ('toolchain_validation', ('file_sha256',
                                  'docs/evidence/issue321-toolchain-'
                                  'drift-20261102.json'), '0' * 64),
        ('toolchain_validation', ('file_sha256',
                                  'tests/test_issue321_provenance.py'),
         '0' * 64),
        ('toolchain_validation', ('file_sha256',
                                  'tools/verify_issue321_provenance.py'),
         '0' * 64),
        ('toolchain_validation', ('file_sha256',
                                  'tools/verify_issue321_toolchain.py'),
         '0' * 64),
        ('toolchain_validation', ('file_sha256', 'unlisted'), '0' * 64),
        ('toolchain_validation', ('tests',), 'POP'),
        ('toolchain_validation', ('tests', 0, 'name'), 'other'),
        ('toolchain_validation', ('tests', 40, 'result'), 'FAIL'),
        ('toolchain_drift', ('checker_sha256',), '0' * 64),
        ('toolchain_drift', ('compiler_record_sha256',), '0' * 64),
        ('toolchain_drift', ('copyright',), 'other'),
        ('toolchain_drift', ('current_compiler_sha256',), '0' * 64),
        ('toolchain_drift', ('date',), '2026-11-01'),
        ('toolchain_drift', ('executed_from_head',), '0' * 40),
        ('toolchain_drift', ('historical_compiler_identity',),
         'ESTABLISHED'),
        ('toolchain_drift', ('limitations',), 'POP'),
        ('toolchain_drift', ('limitations',), 'FLIP'),
        ('toolchain_drift', ('observed_version',), 'other'),
        ('toolchain_drift', ('platform',), 'other'),
        ('toolchain_drift', ('probe_arguments',), ['/Bv', '/x']),
        ('toolchain_drift', ('probe_exit_code',), 0),
        ('toolchain_drift', ('recorded_version',), 'other'),
        ('toolchain_drift', ('scope',), 'other'),
        ('toolchain_drift', ('status',), 'other'),
        ('toolchain_drift', ('version_equal',), True),
        ('retained_archive', ('index_sha256',), '0' * 64),
        ('retained_archive', ('indexed_files',), 16),
        ('retained_archive', ('manifest_sha256',), '0' * 64),
        ('retained_archive', ('private_records',), 'other'),
        ('retained_archive', ('readback_files_including_index',), 17),
        ('retained_archive', ('relative_root',), 'other'),
        ('retained_archive', ('status',), 'other'),
        ('origin_inspection', ('archive_sha256',), '0' * 64),
        ('origin_inspection', ('baseline_commit',), '0' * 40),
        ('origin_inspection', ('compile_record_sha256',), '0' * 64),
        ('origin_inspection', ('copyright',), 'other'),
        ('origin_inspection', ('date',), '2026-11-01'),
        ('origin_inspection', ('historical_source_to_binary',),
         'ESTABLISHED'),
        ('origin_inspection', ('observed_checkout_head',), '0' * 40),
        ('origin_inspection', ('scope',), 'other'),
        ('origin_inspection', ('source_sha256',
                               'tests/test_issue321_provenance.py'),
         '0' * 64),
        ('origin_inspection', ('source_sha256',
                               'tools/inspect_issue321_origin.py'),
         '0' * 64),
        ('origin_inspection', ('source_sha256', 'unlisted'), '0' * 64),
        ('origin_inspection', ('members',), 'POP'),
        ('origin_inspection', ('members', 0, 'bytes'), 1),
        ('origin_inspection', ('members', 0, 'machine'), 1),
        ('origin_inspection', ('members', 0, 'member_index'), 1),
        ('origin_inspection', ('members', 0, 'retained_object_equal'),
         False),
        ('origin_inspection', ('members', 0, 'retained_object_exists'),
         False),
        ('origin_inspection', ('members', 0, 'sha256'), '0' * 64),
        ('origin_inspection', ('members', 0), 'POP'),
        ('origin_inspection', ('members', 66, 'sha256'), '0' * 64),
        ('origin_inspection', ('sources',), 'POP'),
        ('origin_inspection', ('sources', 0, 'baseline_blob_sha256'),
         '0' * 64),
        ('origin_inspection', ('sources', 0, 'current_sha256'), '0' * 64),
        ('origin_inspection', ('sources', 0, 'lf_normalized_equal'),
         False),
        ('origin_inspection', ('sources', 0, 'raw_equal'), False),
        ('origin_inspection', ('sources', 0, 'source'), 'other'),
        ('origin_inspection', ('sources', 0), 'POP'),
        ('origin_inspection', ('sources', 66, 'current_sha256'),
         '0' * 64),
        ('windows_corpus', ('scope',), 'other'),
        ('windows_corpus', ('differences',), [1]),
        ('windows_corpus', ('packet_frmr_records',), [1]),
        ('windows_corpus', ('order_counts', 'linux_compared'), 479),
        ('windows_corpus', ('order_counts', 'windows'), 645),
        ('windows_corpus', ('comparison', 'low', 'frames'), 119),
        ('windows_corpus', ('comparison', 'low', 'input_equal'), 119),
        ('windows_corpus', ('comparison', 'low', 'normalized_packet_equal'),
         119),
        ('windows_corpus', ('comparison', 'low', 'quant_scale_equal'),
         119),
        ('windows_corpus', ('comparison', 'low', 'raw_packet_equal'), 1),
        ('windows_corpus', ('comparison', 'low', 'size_equal'), 119),
        ('windows_corpus', ('comparison', 'filmscan1', 'frames'), 119),
        ('windows_corpus', ('comparison',), 'POP'),
        ('windows_corpus', ('indexes', 'group-a-sequences', 'bytes_ok'),
         1),
        ('windows_corpus', ('indexes', 'group-a-sequences', 'files_ok'),
         605),
        ('windows_corpus', ('indexes', 'group-a-sequences',
                            'index_sha256'), '0' * 64),
        ('windows_corpus', ('indexes', 'group-b-hysteresis', 'files_ok'),
         176),
        ('windows_corpus', ('indexes', 'group-c-sdk-state', 'bytes_ok'),
         1),
        ('windows_corpus', ('indexes', 'linux-sdk-gaps', 'index_sha256'),
         '0' * 64),
        ('windows_corpus', ('indexes', 'unlisted'), {}),
        ('windows_corpus', ('limitations',), 'POP'),
        ('windows_corpus', ('limitations',), 'FLIP'),
        ('windows_corpus', ('provenance_verified',
                            'capture_source_semantics'), 'other'),
        ('windows_corpus', ('provenance_verified',
                            'linux_capture_source_sha256'), '0' * 64),
        ('windows_corpus', ('provenance_verified', 'upstream_tree'),
         '0' * 40),
        ('windows_corpus', ('provenance_verified',
                            'frozen_source_sha256',
                            'upstream/Codec/config.h'), '0' * 64),
        ('windows_corpus', ('provenance_verified',
                            'frozen_source_sha256', 'unlisted'),
         '0' * 64),
        ('windows_corpus', ('provenance_verified',), 'POP'),
        ('windows_corpus', ('state_trace',), 'POP'),
        ('windows_corpus', ('state_trace', 0, 'bytes'), 1),
        ('windows_corpus', ('state_trace', 0, 'frame'), 1),
        ('windows_corpus', ('state_trace', 0, 'frame_number_tag_69'), 2),
        ('windows_corpus', ('state_trace', 0, 'fs_rate_limiter_trace'),
         1),
        ('windows_corpus', ('state_trace', 0, 'lastgopbitcount_trace'),
         1),
        ('windows_corpus', ('state_trace', 0, 'limit'), 1),
        ('windows_corpus', ('state_trace', 0, 'overbitrate_trace'), 1),
        ('windows_corpus', ('state_trace', 0,
                            'prior_bitrate_at_fallback_30'), 1),
        ('windows_corpus', ('state_trace', 0, 'profile'), 'other'),
        ('windows_corpus', ('state_trace', 0, 'ufrm'), 1),
        ('windows_corpus', ('state_trace', 0), 'POP'),
        ('windows_corpus', ('state_trace', 20, 'overbitrate_trace'), 1),
        ('windows_corpus', ('validation', 'ctest_failed'), 1),
        ('windows_corpus', ('validation', 'ctest_passed'), 54),
        ('windows_corpus', ('validation', 'ctest_registered'), 55),
        ('windows_corpus', ('validation', 'ctest_skipped'), 0),
        ('windows_corpus', ('validation', 'platform'), 'other'),
        ('windows_corpus', ('validation', 'skipped'), 'POP'),
        ('windows_corpus', ('validation', 'synthetic_controls'), 15),
        ('windows_corpus', ('codec_equal_indices', 'low'), 'POP'),
        ('windows_corpus', ('codec_equal_indices', 'low', 0), 1),
        ('windows_corpus', ('codec_equal_indices', 'high'), [0] * 120),
        ('windows_corpus', ('codec_equal_indices', 'unlisted'), []),
        ('windows_corpus', ('volatile_metadata_differences',), 'POP'),
        ('windows_corpus', ('volatile_metadata_differences', 0, 'frame'),
         1),
        ('windows_corpus', ('volatile_metadata_differences', 0,
                            'profile'), 'other'),
        ('windows_corpus', ('volatile_metadata_differences', 0,
                            'fields'), 'POP'),
        ('windows_corpus', ('volatile_metadata_differences', 0,
                            'fields', 0, 'field'), 'other'),
        ('windows_corpus', ('volatile_metadata_differences', 0,
                            'fields', 0, 'linux_value_sha256'),
         '0' * 64),
        ('windows_corpus', ('volatile_metadata_differences', 0,
                            'fields', 0, 'windows_value_sha256'),
         '0' * 64),
        ('windows_corpus', ('volatile_metadata_differences', 0,
                            'fields', 0), 'POP'),
        ('windows_corpus', ('volatile_metadata_differences', 0,
                            'fields'), 'FLIP'),
        ('windows_corpus', ('volatile_metadata_differences', 479,
                            'frame'), 1),
        ('pr337', ('compiler_version',), 'other'),
        ('pr337', ('copyright',), 'other'),
        ('pr337', ('frame_decoder_qualified',), True),
        ('pr337', ('graph_profile',), 'other'),
        ('pr337', ('platform',), 'other'),
        ('pr337', ('publication',), 'other'),
        ('pr337', ('source_sha',), '0' * 40),
        ('pr337', ('date',), '2026-11-02'),
        ('pr337', ('cmake',), 'other'),
        ('pr337', ('python',), 'other'),
        ('pr337', ('changed_file_blobs',), 'POP'),
        ('pr337', ('changed_file_blobs', 'unlisted'),
         {'git_blob': '0' * 40, 'working_sha256': '0' * 64}),
        ('pr337', ('changed_file_blobs',
                   'docs/evidence/issue144-native-validation-20261030.json',
                   'git_blob'), '0' * 40),
        ('pr337', ('changed_file_blobs',
                   'docs/evidence/issue144-native-validation-20261030.json',
                   'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'docs/evidence/issue144-original-graph-asan-20261030'
                   '.json', 'git_blob'), '0' * 40),
        ('pr337', ('changed_file_blobs',
                   'docs/evidence/issue144-original-graph-asan-20261030'
                   '.json', 'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'docs/evidence/issue144-original-graph-release-'
                   '20261030.json', 'git_blob'), '0' * 40),
        ('pr337', ('changed_file_blobs',
                   'docs/evidence/issue144-original-graph-release-'
                   '20261030.json', 'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'docs/validation/ISSUE144_ORIGINAL_S3_GRAPH_20261030.md',
                   'git_blob'), '0' * 40),
        ('pr337', ('changed_file_blobs',
                   'docs/validation/ISSUE144_ORIGINAL_S3_GRAPH_20261030.md',
                   'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'tests/decode_task_graph/CMakeLists.txt',
                   'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'tests/decode_task_graph/replay_original_s3_144.cpp',
                   'git_blob'), '0' * 40),
        ('pr337', ('changed_file_blobs',
                   'tests/decode_task_graph/replay_original_s3_144.cpp',
                   'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'tests/test_spatial_attachment_replay_144.py',
                   'git_blob'), '0' * 40),
        ('pr337', ('changed_file_blobs',
                   'tests/test_spatial_attachment_replay_144.py',
                   'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'tests/validate_spatial_attachment_144.py',
                   'git_blob'), '0' * 40),
        ('pr337', ('changed_file_blobs',
                   'tests/validate_spatial_attachment_144.py',
                   'working_sha256'), '0' * 64),
        ('pr337', ('changed_file_blobs',
                   'docs/evidence/issue144-native-validation-20261030.json'),
         'POP'),
        ('pr337', ('crash_control', 'copyright'), 'other'),
        ('pr337', ('crash_control', 'control'), 'other'),
        ('pr337', ('crash_control', 'exit_hex'), 'other'),
        ('pr337', ('crash_control', 'witness_observed'), False),
        ('pr337', ('crash_control', 'rejected_by_harness_modes'), 'FLIP'),
        ('pr337', ('crash_control', 'false_positive_count'), 1),
        ('pr337', ('crash_control', 'source_sha256'), '0' * 64),
        ('pr337', ('crash_control', 'probe_sha256'), '0' * 64),
        ('pr337', ('crash_control', 'source'), 'other'),
        ('pr337', ('crash_control',), 'POP'),
        ('pr337', ('runs', 'asan', 'asan_runtime_executed_help'), False),
        ('pr337', ('runs', 'asan', 'asan_runtime_import'), ['other.dll']),
        ('pr337', ('runs', 'asan', 'asan_runtime_startup_exit'), 0),
        ('pr337', ('runs', 'asan', 'build_exit'), 1),
        ('pr337', ('runs', 'asan', 'configure_exit'), 1),
        ('pr337', ('runs', 'asan', 'ctest_exit'), 1),
        ('pr337', ('runs', 'asan', 'failed'), 1),
        ('pr337', ('runs', 'asan', 'passed'), 31),
        ('pr337', ('runs', 'asan', 'skipped'), 1),
        ('pr337', ('runs', 'asan', 'flags', 'CMAKE_CXX_FLAGS'), 'other'),
        ('pr337', ('runs', 'asan', 'junit_sha256'), '0' * 64),
        ('pr337', ('runs', 'asan', 'probe_sha256'), '0' * 64),
        ('pr337', ('runs', 'asan', 'instrumented_projects',
                   'hypercine_decode_spatial_attachment'), False),
        ('pr337', ('runs', 'asan', 'instrumented_projects', 'unlisted'),
         True),
        ('pr337', ('runs', 'asan', 'tests'), 'POP'),
        ('pr337', ('runs', 'asan', 'tests', 0, 'status'), 'other'),
        ('pr337', ('runs', 'asan', 'tests', 0, 'failure'), True),
        ('pr337', ('runs', 'asan', 'tests', 0, 'skipped'), True),
        ('pr337', ('runs', 'asan', 'tests', 0, 'seconds'), 'x'),
        ('pr337', ('runs', 'asan', 'tests', 0, 'name'), 'other'),
        ('pr337', ('runs', 'asan', 'tests', 0), 'POP'),
        ('pr337', ('runs', 'asan', 'original_replay', 'probe_sha256'),
         '0' * 64),
        ('pr337', ('runs', 'asan', 'original_replay', 'status'),
         'other'),
        ('pr337', ('runs', 'asan', 'original_replay', 'observations'),
         'POP'),
        ('pr337', ('runs', 'asan', 'original_replay', 'observations',
                   0, 'byte_exact'), False),
        ('pr337', ('runs', 'asan', 'original_replay', 'pins_sha256'),
         '0' * 64),
        ('pr337', ('runs', 'asan', 'original_replay',), 'POP'),
        ('pr337', ('runs', 'release', 'build_exit'), 1),
        ('pr337', ('runs', 'release', 'configure_exit'), 1),
        ('pr337', ('runs', 'release', 'ctest_exit'), 1),
        ('pr337', ('runs', 'release', 'failed'), 1),
        ('pr337', ('runs', 'release', 'passed'), 31),
        ('pr337', ('runs', 'release', 'skipped'), 1),
        ('pr337', ('runs', 'release', 'flags',
                   'CMAKE_EXE_LINKER_FLAGS'), 'other'),
        ('pr337', ('runs', 'release', 'junit_sha256'), '0' * 64),
        ('pr337', ('runs', 'release', 'probe_sha256'), '0' * 64),
        ('pr337', ('runs', 'release', 'tests', 0, 'name'), 'other'),
        ('pr337', ('runs', 'release', 'tests'), 'POP'),
        ('pr337', ('runs', 'release', 'original_replay', 'probe_sha256'),
         '0' * 64),
        ('pr337', ('runs', 'release', 'original_replay', 'status'),
         'other'),
        ('pr337', ('runs', 'release', 'original_replay',), 'POP'),
        ('pr337', ('runs',), 'POP'),
        ('pr337', ('runs', 'asan'), 'POP'),
        ('pr337', ('runs', 'release'), 'POP'),
    ]

    def test_sixteen_evidence_json_files_match_pinned_content(self):
        documents = self.load_documents(self.root)
        self.assertEqual(len(documents), 16)
        self.assertEqual(tuple(sorted(documents)),
                         tuple(sorted(self.FILES)))
        for relative in sorted(documents):
            self.assertEqual(
                tuple(sorted(documents[relative])),
                self.JSON_KEYS[relative])

    def test_evidence_json_receipts_cross_references_and_pins_are_consistent(self):
        documents = self.load_documents(self.root)
        self.check_structure(self.root, documents)

    def test_evidence_json_receipt_content_and_pin_drift_is_refused(self):
        documents = self.load_documents(self.root)
        cases = []

        def expect_value_error(description, callback):
            def run():
                with self.assertRaises(ValueError) as caught:
                    callback()
                message = str(caught.exception)
                self.assertTrue(message.startswith(self.PREFIX + ' '))
                self.assertNotIn(str(self.root), message)
                self.assertNotIn('C:' + chr(92), message)
            cases.append((description, run))

        with tempfile.TemporaryDirectory() as tmp:
            missing_root = Path(tmp)
            for relative in sorted(self.FILES):
                byte_length, digest, line_count = self.FILES[relative]
                data = self.check_content_file(self.root, relative)
                expect_value_error(
                    'missing ' + relative,
                    lambda relative=relative: self.check_content_file(
                        missing_root, relative))
                cases_for = (
                    ('empty', b'',
                     (0, hashlib.sha256(b'').hexdigest(), line_count)),
                    ('lfs', self.LFS_PREFIX + b'x\n',
                     (byte_length, digest, line_count)),
                    ('size', data + b'x',
                     (byte_length, digest, line_count)),
                    ('digest', bytes([data[0] ^ 1]) + data[1:],
                     (byte_length, digest, line_count)),
                )
                for label, raw, (size, sha, lines) in cases_for:
                    expect_value_error(
                        label + ' ' + relative,
                        lambda relative=relative, raw=raw, size=size,
                               sha=sha, lines=lines:
                            self.check_file_bytes(
                                relative, raw, size, sha, lines))
                first_newline = data.find(b'\n')
                without_line = data[first_newline + 1:]
                expect_value_error(
                    'line count ' + relative,
                    lambda relative=relative, raw=without_line:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                without_newline = data[:-1]
                expect_value_error(
                    'final newline ' + relative,
                    lambda relative=relative, raw=without_newline:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                expect_value_error(
                    'lone cr ' + relative,
                    lambda relative=relative, data=data:
                        self.check_file_bytes(
                            relative, data.replace(b'\n', b'\r', 1),
                            byte_length, digest, line_count))

        for relative in sorted(self.FILES):
            expect_value_error(
                'json syntax ' + relative,
                lambda relative=relative: self.load_json(
                    relative, 'not json'))
            expect_value_error(
                'json duplicate key ' + relative,
                lambda relative=relative: self.load_json(
                    relative, '{"x": 1, "x": 2}'))

        for index, (alias, path, value) in enumerate(
                self.STRUCTURE_MUTATIONS):
            def mutate(alias=alias, path=path, value=value):
                docs = copy.deepcopy(documents)
                self.apply_doc_mutation(docs, alias, path, value)
                self.check_structure(self.root, docs)
            expect_value_error(
                'structure %d %s %r' % (index, alias, path), mutate)

        self.assertEqual(len(cases), 633)
        for description, run in cases:
            with self.subTest(description=description):
                run()

class RequiredCommandNovemberReviewReceiptTests(_Vc5ContentBase, unittest.TestCase):
    FILES = {
        'docs/validation/premerge-controller-review-20261104.json': (
            9756,
            '6fff2607e98c5bb4398593eaaedcc6a49cefe008e659b2ade2222e0bf4937f60',
            323),
        'docs/validation/premerge-state-trust-review-20261104.json': (
            13010,
            '9fb5ca5d2f567708209cd8e3ecf6f7c2933f695529267beec79496dfc76bf6ff',
            370),
        'docs/validation/admission-race-review-20261105.json': (
            21136,
            '9555636a7c106ef7b975bdb3b01bfaa8232672a55b78a4e1009589aa1dbc31c4',
            587),
        'docs/validation/compute-policy-review-20261105.json': (
            19591,
            '5dd179440f7fd4c187ebe0a34fed5020cd5b0db70b7fbd21d635ce3098253635',
            541),
        'docs/validation/mac-only-event-matrix-20261105.json': (
            10715,
            '427a5c382cfc7656603e4e7cae790a4e37ef9f8c4250593e4cec880f52a833f6',
            265),
        'docs/validation/mac-only-scope-review-20261105.json': (
            22054,
            'cb3ce351966f68b432b4a6329de824f39045bd1b0695c2f5cde14eb9cee81fa8',
            579),
        'docs/validation/private-candidate-20261105.json': (
            6738,
            'ffc4acd919882bf7e8a5cc0a694ffc8cc58abe56cc520bbc6e6be9804a0826c8',
            184),
        'docs/validation/private-candidate-review2-20261105.json': (
            10606,
            '0ba05f7dbf333278a117b1528237239242daa6155174edb82311e3ce2ff28d7b',
            286),
        'docs/validation/private-candidate-review3-20261105.json': (
            12396,
            '8ffb1bd64c1320049ebe12fa34d6397e9df0758f302423788feedd9160da7364',
            331),
        'docs/validation/relay-deployment-audit-20261105.json': (
            7118,
            '914c001498c29bd0cfd51f8b21549bba4ab0383535861f7d445a1a4ef1f5db33',
            178),
    }
    TOTAL_BYTES = 133120
    TOTAL_LINES = 3644
    PC = 'docs/validation/premerge-controller-review-20261104.json'
    ST = 'docs/validation/premerge-state-trust-review-20261104.json'
    AR = 'docs/validation/admission-race-review-20261105.json'
    CP = 'docs/validation/compute-policy-review-20261105.json'
    MEM = 'docs/validation/mac-only-event-matrix-20261105.json'
    MS = 'docs/validation/mac-only-scope-review-20261105.json'
    P1 = 'docs/validation/private-candidate-20261105.json'
    P2 = 'docs/validation/private-candidate-review2-20261105.json'
    P3 = 'docs/validation/private-candidate-review3-20261105.json'
    RL = 'docs/validation/relay-deployment-audit-20261105.json'
    DOC_ALIASES = {
        'pc': PC,
        'st': ST,
        'ar': AR,
        'cp': CP,
        'mem': MEM,
        'ms': MS,
        'p1': P1,
        'p2': P2,
        'p3': P3,
        'rl': RL,
    }
    JSON_KEYS = {
        PC: ('advisory_preview', 'boundaries', 'controller',
             'exact_head_receipt', 'mutation_results', 'native',
             'parent_source_sha', 'scope'),
        ST: ('boundaries', 'coverage', 'environment', 'exact_head_receipt',
             'historical_evidence', 'mutation_results', 'package_sha256',
             'results', 'review_comment_id', 'reviewed_previous_head',
             'scope'),
        AR: ('additional_regressions', 'compute_mutation_results',
             'concurrency_cases', 'controller_mutation_results',
             'environment', 'parent_commit', 'production',
             'reproduction', 'results', 'review_comment', 'scope',
             'source_binding', 'source_sha256', 'submission_contract'),
        CP: ('compute_mutation_results', 'controller_mutation_results',
             'environment', 'negative_and_failure_coverage',
             'parent_commit', 'policy_review_comment', 'production',
             'reproduction', 'results', 'scope', 'source_binding',
             'source_sha256'),
        MEM: ('cases', 'executed_github_jobs',
              'integration_budget_uses_complete_stack_paths_not_'
              'representative_fixture', 'license',
              'non_mac_job_definitions', 'parent_source',
              'predicted_integration_job_counts',
              'representative_changed_paths'),
        MS: ('controller_mutation_results', 'environment', 'event_cases',
             'event_matrix', 'hosted_non_mac_baseline', 'license',
             'mac_scope_mutation_results', 'new_guards',
             'parent_commit', 'production', 'reproduction', 'results',
             'review_comment', 'scope', 'scope_test_migration',
             'source_binding', 'source_sha256'),
        P1: ('crypto_and_transport', 'deadline_observation',
             'manifest_files', 'manifest_sha256',
             'negative_side_effects', 'positive_fixture_side_effects',
             'private_head', 'private_ref', 'private_tree',
             'production_status', 'public_runtime_equivalent',
             'public_source_head', 'qualification_id',
             'real_external_execution', 'remaining_qualification',
             'schema', 'scope', 'tests'),
        P2: ('cleanup_evidence', 'crypto_and_transport',
             'deadline_observation', 'manifest_files',
             'manifest_sha256', 'negative_side_effects',
             'positive_fixture_side_effects', 'private_head',
             'private_ref', 'private_tree', 'production_status',
             'public_runtime_equivalent', 'public_source_head',
             'qualification_id', 'real_external_execution',
             'remaining_qualification', 'reservation_evidence',
             'review', 'schema', 'scope', 'tests'),
        P3: ('cleanup_evidence', 'crypto_and_transport',
             'deadline_observation', 'manifest_files',
             'manifest_sha256', 'negative_side_effects',
             'positive_fixture_side_effects', 'private_head',
             'private_ref', 'private_tree', 'production_status',
             'public_runtime_equivalent', 'public_source_head',
             'qualification_id', 'real_external_execution',
             'remaining_qualification',
             'reservation_capacity_evidence', 'reservation_evidence',
             'review', 'schema', 'scope', 'tests'),
        RL: ('audit_script_sha256', 'deployment_qualification',
             'external_mutations', 'installed',
             'installed_source_sha256', 'isolated_lifecycle',
             'private_workflow_sha256', 'reporter_outcome_cases',
             'reviewed_head', 'reviewed_source_sha256', 'reviewed_tree',
             'schema', 'scope', 'worker_controls',
             'worker_negative_cases'),
    }
    ENVIRONMENT = {
        'os': 'macOS 26.5.2',
        'architecture': 'arm64',
        'python': '3.9.6',
    }
    MS_ENVIRONMENT = {
        'os': 'macOS 26.5.2',
        'architecture': 'arm64',
        'python': '3.9.6',
        'pyyaml': '6.0.2',
    }
    PC_NATIVE = {
        'os': '15.7.7',
        'architecture': 'arm64',
        'passed': 126,
        'failed': 0,
        'native_inputs_unchanged_from_parent': True,
        'initial_fixture_failure': {
            'passed': 124,
            'failed': 2,
            'cause': 'source archive initially lacked public Git objects/index',
            'tests': [
                'original_descale_review_contract',
                'standalone_gate_guardrails',
            ],
        },
        'correction':
            'restored public Git objects/index without host config or '
            'credentials; clean full rerun passed',
    }
    PC_CONTROLLER = {
        'unit_tests_passed': 79,
        'mutation_guards': 37,
        'mutation_guards_killed': 37,
        'host_python': '3.9.6',
        'vm_python': '3.14.8',
        'ctest_passed': 2,
        'ctest_total': 2,
    }
    PC_SCOPE = 'sanitized portable premerge controller; no deployment'
    PC_PARENT = '61f8b095759bf178f46a6e2bd220c33a406df52a'
    PC_BASE = '815be4718220644cf7f158bfd2418c00c0955200'
    PC_MERGE = 'ad18bb42f0cfba18b73459f8091c281de915b6cd'
    PC_TREE = '9c3a3e3c0dbb0f18c5226dd4b51a1bf7f59c4a13'
    PC_RECEIPT = (
        'The Draft PR body/comment records the final commit SHA and '
        'post-commit controller rerun.')
    PC_ADVISORY_PREVIEW = {
        'repository': 'louis-0hrs/HyperCine',
        'pull_number': 352,
        'head_sha': PC_PARENT,
        'base_sha': PC_BASE,
        'draft': True,
        'controller_enabled': False,
        'advisory': True,
        'mutation_performed': False,
        'candidate': {
            'repository': 'louis-0hrs/HyperCine',
            'pull_number': 352,
            'head_sha': PC_PARENT,
            'base_sha': PC_BASE,
            'candidate_sha': PC_PARENT,
            'selection': 'head-current-base-advisory',
            'test_merge_sha': PC_MERGE,
            'tree_sha': PC_TREE,
            'advisory_allow_draft': True,
        },
        'can_approve': True,
        'public_owner_identity_verified': True,
    }
    PC_BOUNDARIES = {
        'branch_protection_changed': False,
        'reporter_required': False,
        'production_activated': False,
        'app_access_expanded': False,
        'merge_performed': False,
        'paid_hosted_ci_restarted': False,
    }
    ST_BOUNDARIES = {
        'branch_protection_changed': False,
        'reporter_required': False,
        'production_activated': False,
        'app_access_expanded': False,
        'merge_performed': False,
        'hosted_ci_started': False,
    }
    PC_MUTATION_IDS = [
        'controller-disabled', 'reporter-enabled', 'reporter-identity',
        'source-identity', 'advisory-privacy', 'advisory-not-required',
        'required-strict', 'required-bypass', 'required-app',
        'approval-revalidation', 'approval-pin-ready',
        'approval-dedup-binding', 'nonce-match', 'workflow-pin',
        'actor-match', 'run-attempt', 'job-attempt', 'unknown-lane',
        'run-complete', 'last-revalidation', 'no-redispatch',
        'public-proof-source', 'main-ref', 'main-protected',
        'draft-permission', 'lane-run-id', 'duplicate-lane',
        'failed-lane', 'token-repository', 'check-app-source',
        'token-excess-rights', 'queue-private', 'reader-digest',
        'cli-write-boundary', 'worker-disabled', 'example-disabled',
        'check-before-dispatch',
    ]
    CONTROLLER_MUTATION_IDS = [
        'controller-disabled', 'reporter-enabled', 'reporter-identity',
        'source-identity', 'advisory-privacy', 'advisory-not-required',
        'required-strict', 'required-bypass', 'required-app',
        'approval-revalidation', 'approval-pin-ready',
        'approval-dedup-binding', 'nonce-match', 'workflow-pin',
        'actor-match', 'run-attempt', 'job-attempt', 'unknown-lane',
        'run-complete', 'last-revalidation', 'no-redispatch',
        'public-proof-source', 'main-ref', 'main-protected',
        'draft-permission', 'lane-run-id', 'duplicate-lane',
        'failed-lane', 'token-repository', 'check-app-source',
        'token-excess-rights', 'queue-private', 'reader-digest',
        'cli-write-boundary', 'worker-disabled', 'example-disabled',
        'state-directory-private', 'state-file-private',
        'state-ancestor-private', 'state-temp-exclusive',
        'state-legacy-temp', 'state-record-binding',
        'check-before-dispatch',
    ]
    PC_MODULES = (
        'adapters.py', 'bridge.py', 'candidate_binding.py',
        'check_protocol.py', 'checks_reporter.py',
        'config.example.json', 'controller.py', 'worker_hook.py')
    ST_MODULES = (
        'adapters.py', 'bridge.py', 'candidate_binding.py',
        'check_protocol.py', 'checks_reporter.py',
        'config.example.json', 'controller.py', 'state_store.py',
        'worker_hook.py')
    PC_MUTATION_DIGEST = (
        '07dbe0e5ba4f04a5c2e612187eada89a67a721450b4df8fa1cfd1b406986f913')
    ST_MUTATION_DIGEST = (
        '9d1016efb8271fa2da676588b42ac588bc63eacc8fe4efbdccebabffa8cdb4e4')
    AR_CTRL_MUTATION_DIGEST = (
        '9fa928e1307b5150bada0bd13413bc1d54427e87cc294f40968c6c5f7be6c381')
    CP_CTRL_MUTATION_DIGEST = (
        'e6a453524acee0cb156d38917c4cdc8f36baa098eaff2ca29a9e4a59d96d62cc')
    MS_CTRL_MUTATION_DIGEST = (
        '5fd1773004248df65d0fc4c5ef642377a552342ae1fba7b4abefad4fab90de0a')
    ST_RESULTS = {
        'unit_tests_passed': 108,
        'new_state_tests': 29,
        'ctest_passed': 2,
        'ctest_total': 2,
        'mutations_killed': 43,
        'mutations_total': 43,
    }
    ST_COVERAGE = [
        'private state positive and missing-leaf creation',
        'group/world writable and readable directories',
        'foreign owners (isolated simulation)',
        'untrusted writable ancestors',
        'state/ancestor/ledger/lock/legacy-temp symlinks',
        'FIFOs, directory ledger, hardlinks, unsafe file modes',
        'malformed/duplicate-key JSON and inconsistent candidate '
        'binding',
        'exclusive temp symlink and regular-file collisions',
        'file fsync, atomic replace, directory fsync ordering',
        'failed replace preserves ledger and cleans own temp',
        'approve/cycle CLI reject unsafe state before API or signing',
    ]
    ST_SCOPE = (
        'focused approval-ledger trust correction; disabled portable '
        'package, no deployment')
    ST_REVIEWED_PREVIOUS = 'b97fd5428f93d6087809d391bff50ae88458bb7a'
    ST_RECEIPT = (
        'The PR body and follow-up comment record the actual final '
        'commit SHA and post-commit full component CTest rerun.')
    ST_HISTORICAL = {
        'original_package_receipt': PC,
        'native_or_fixture_rerun': False,
        'native_results_attribution':
            'Prior #352 qualification and original #353 package receipt '
            'only; not a current correction-head hardware run.',
    }
    ST_PACKAGE_DIGEST = (
        'c4662dd84bb4614c6b88ed4b0a94c33e255773b7f0f7d5bfdf89bec41f2bd1cb')
    AR_SCOPE = (
        'Focused owner-pause/private-admission linearization correction; '
        'disabled review package only')
    AR_SOURCE_BINDING = (
        'SHA256 manifest; final commit SHA recorded in Draft PR353 '
        'handoff, no self-referential hash')
    AR_PARENT = '10780f3116d1265c892d27aa1b027613ade0bb3f'
    AR_RESULTS = {
        'ctest_passed': 4,
        'ctest_total': 4,
        'controller_unit_tests': 108,
        'compute_policy_unit_tests': 70,
        'unit_tests_total': 178,
        'new_admission_tests': 5,
        'controller_mutations_killed': 43,
        'compute_mutations_killed': 28,
        'mutations_killed_total': 71,
    }
    AR_CONCURRENCY_CASES = [
        {
            'test': 'test_pause_after_watch_snapshot_prevents_private_'
                    'dispatch',
            'barrier_order': [
                'old watch completed',
                'authenticated owner pause completed',
                'worker final admission attempted'],
            'expected_private_submissions': 0,
            'result': 'PASS',
        },
        {
            'test': 'test_dispatch_boundary_serializes_overlapping_owner_'
                    'pause',
            'barrier_order': [
                'worker holds final lock and enters queue submit',
                'owner nonblocking probe observes actual flock busy',
                'queue acknowledgment released',
                'owner pause completes'],
            'expected_private_submissions': 1,
            'after_pause_new_submissions': 0,
            'vm_execution_holds_lock': False,
            'result': 'PASS',
        },
    ]
    AR_ADDITIONAL_REGRESSIONS = [
        'Fresh post-watch health session, live inventory and security '
        'checked immediately before submission',
        'Explicit ten-second queue-only timeout keyword passed; timeout '
        'pauses without retry',
        'Legacy zero-argument VM-lifecycle callbacks fail closed before '
        'invocation',
        'Older submission failure cannot overwrite a later owner '
        'generation',
    ]
    AR_SUBMISSION_CONTRACT = {
        'interface': 'dispatch_private(*, timeout)',
        'timeout_seconds': 10,
        'trusted_adapter_must_enforce_network_deadline': True,
        'lock_covers':
            'Final journal reload, generation/policy/health/live '
            'revalidation, synchronous bounded queue submission',
        'lock_does_not_cover': 'VM allocation or job execution',
        'linearization':
            'Owner pause completed first denies old worker; submission '
            'lock first allows that pre-existing request, then owner '
            'pause proceeds',
        'uncertain_acknowledgment':
            'May already be accepted; no automatic retry; reconcile '
            'nonce/run before owner resume',
        'production_transport_installed': False,
    }
    AR_REPRODUCTION = [
        'cmake -S ci/premerge_controller -B build/premerge-controller',
        'ctest --test-dir build/premerge-controller -C Release '
        '--output-on-failure',
    ]
    AR_PRODUCTION = {
        'deployed': False,
        'workflow_mutations': 0,
        'workflow_dispatches': 0,
        'rules_mutations': 0,
        'merges': 0,
        'new_eligible_integration_head_created': False,
        'native_hardware_rerun': 'NOT RUN; operations-only correction',
        'privacy_and_routing_regression_receipts':
            'Historical parent evidence in compute-policy-review-'
            '20261105.json; no new full privacy/routing unit run '
            'claimed here',
    }
    AR_COMPUTE_IDS = [
        'final-admission-state', 'dispatch-owner-lock',
        'final-admission-check', 'watch-failure-generation',
        'owner-auth', 'write-capability', 'privacy-active',
        'unknown-required-gate', 'privacy-definition',
        'ruleset-no-bypass', 'owner-plan-expiry', 'quiet-plan',
        'quiet-execute', 'plan-generation', 'execution-generation',
        'inventory-drift', 'original-disabled', 'deployment-disabled',
        'durable-intent', 'put-readback', 'watch-owner-hosted',
        'health-session', 'admission-generation', 'no-auto-resume',
        'worker-no-passthrough', 'old-worker-generation',
        'watch-transport-enable', 'security-write-boundary',
    ]
    AR_COMPUTE_DIGEST = (
        'd485179035c21d3a7f4b33c8d885ed45b45e3f846949a714662ab35b95e53490')
    AR_SOURCE_DIGEST = (
        '3eefb54d2fa6718aa9687f91eb39bf2fe945d7679c466eb50fce23623b2074be')
    CP_SCOPE = (
        'Disabled cost fail-closed policy review update to Draft PR353; '
        'no production activation')
    CP_SOURCE_BINDING = (
        'SHA256 manifest; final commit SHA is recorded in PR353 '
        'handoff, avoiding self-reference')
    CP_PARENT = '543a73ec5587c0b11c018a00fdec268800c439db'
    CP_RESULTS = {
        'ctest_passed': 4,
        'ctest_total': 4,
        'controller_unit_tests': 108,
        'compute_policy_unit_tests': 65,
        'controller_mutations_killed': 43,
        'compute_mutations_killed': 25,
        'privacy_tests_passed': 158,
        'routing_tests_passed': 44,
    }
    CP_NEGATIVE_COVERAGE = [
        'Each of four disable calls: before write and after applied '
        'write with lost response',
        'Each explicit manual enable: failed response and OFF-only '
        'compensation',
        'Persistent compensation/readback failure, unapplied successful '
        'PUT, durable intent',
        'Signal and process-loss pending intent; explicit manual '
        'reconcile',
        'Stale generation/plan, expiry, snapshot/audit tampering, '
        'external workflow drift',
        'Owner/repo/write grant, mandatory privacy blob/provenance/'
        'rules/no bypass',
        'Complete unrelated active-run inventory and quiet-window change',
        'Unhealthy/stale/future/nonfinite probe, changed availability '
        'session',
        'API/auth outage invalidates old resume decisions; health '
        'return never resumes',
        'Worker no-passthrough/no-hosted-fallback; stale worker cannot '
        'overwrite newer owner',
        'Disabled config, explicit hosted acknowledgment, strict '
        'endpoint/host/write boundaries',
        'Canonical owned private state, symlink and legacy temporary '
        'guards',
    ]
    CP_PRODUCTION = {
        'deployed': False,
        'workflow_mutations': 0,
        'workflow_dispatches': 0,
        'rules_mutations': 0,
        'merges': 0,
        'new_eligible_integration_head_created': False,
        'native_hardware_tests_this_revision':
            'NOT RUN; no native code or recipe changes',
    }
    CP_REPRODUCTION = [
        'cmake -S ci/premerge_controller -B build/premerge-controller',
        'ctest --test-dir build/premerge-controller -C Release '
        '--output-on-failure',
        "python3 -m unittest discover -s ci -p 'test_privacy*.py'",
        'python3 -m unittest ci.test_workflow_event_matrix '
        'ci.test_runner_capability (PyYAML6.0.2)',
    ]
    CP_COMPUTE_IDS = [
        'watch-failure-generation', 'owner-auth', 'write-capability',
        'privacy-active', 'unknown-required-gate', 'privacy-definition',
        'ruleset-no-bypass', 'owner-plan-expiry', 'quiet-plan',
        'quiet-execute', 'plan-generation', 'execution-generation',
        'inventory-drift', 'original-disabled', 'deployment-disabled',
        'durable-intent', 'put-readback', 'watch-owner-hosted',
        'health-session', 'admission-generation', 'no-auto-resume',
        'worker-no-passthrough', 'old-worker-generation',
        'watch-transport-enable', 'security-write-boundary',
    ]
    CP_COMPUTE_DIGEST = (
        'b0b2bcb1c5c3ffe4bdb58bbb58063e031da27a7d965e82ff07e96260cc79073a')
    CP_SOURCE_DIGEST = (
        'f2aa5544469a2cad8fe2da89293f392527555c29b6397e3e7fb34ccadd73f5c9')
    ST_AR_DIFF = (
        'ci/premerge_controller/CMakeLists.txt',
        'ci/premerge_controller/README.md',
        'ci/premerge_controller/state_store.py')
    AR_CP_DIFF = (
        'ci/compute_policy/README.md',
        'ci/compute_policy/gate.py',
        'ci/compute_policy/mutation_suite.py',
        'ci/compute_policy/tests/test_adapter_cli.py',
        'docs/FAIL_CLOSED_CI_RUNBOOK.md')
    AR_CP_ONLY_AR = ('ci/compute_policy/tests/test_admission_race.py',)
    MEM_LICENSE = 'MIT OR Apache-2.0'
    MEM_PARENT = '4ceab0361b792b571b3f6c59bc57b57a3de65eb9'
    MEM_NON_MAC_BASELINE = (
        'ci/compute_policy/tests/hosted_non_mac_baseline.json')
    MEM_REPRESENTATIVE = [
        'CMakeLists.txt', 'ci/workflow_event_matrix.py',
        'src/core/pipeline.cpp',
    ]
    MEM_PREDICTED = {
        'empty_push_all_active': 3,
        'pr_all_active': 11,
        'pr_privacy_window': 3,
        'empty_push_privacy_window': 2,
        'main_non_mac_normal': 11,
    }
    MEM_APPROVAL = (
        'separate explicit Head/Base/repository policy; this is not a '
        'dispatch')
    MEM_LANES = ['macOS arm64 Release', 'macOS arm64 ASan UBSan',
                 'macOS arm64']
    MEM_PLAN_SHAS = (
        '8f82e1802fcd7fd472d381e8926d80fd53a8b08546dc14c9861b007fa16269a4',
        '8f82e1802fcd7fd472d381e8926d80fd53a8b08546dc14c9861b007fa16269a4',
        '8f82e1802fcd7fd472d381e8926d80fd53a8b08546dc14c9861b007fa16269a4',
        '964dbf89bce720868e04d3adbf3f798e9bb7a338cc46007f5a42bc77c1bc5351',
        '1a46a2d0d037b4c6b53ba87b089bd4dd7bc1745ad631382e8584080c410eadbc',
    )
    MEM_EVENT_GROUPS = (
        ('push', 'refs/heads/main', False, 'main'),
        ('pull_request', 'refs/pull/42/merge', False, 'pr42'),
        ('pull_request', 'refs/pull/7/merge', True, 'fork7'),
        ('workflow_dispatch', 'refs/heads/main', False, 'dispatch'),
        ('push', 'refs/heads/feature/x', False, 'feature'),
    )
    MEM_CASE_MODES = (
        'normal', 'paused/host-unavailable', 'owner-authorized-hosted')
    MEM_CASES_DIGEST = (
        '1534af059418ffbb93ba7a8a3785e272ae59c894b01d6100d408609924e668d4')
    MEM_NON_MAC_COUNTS = {'main': 13, 'pr42': 13, 'fork7': 13,
                          'dispatch': 10, 'feature': 11}
    MS_SCOPE = (
        'Owner6655103747: Mac-only routing/admission; hosted non-Mac '
        'preserved; disabled review candidate')
    MS_SOURCE_BINDING = (
        'Manifest verified against final commit; actual SHA in PR353 '
        'handoff, no self-referential hash')
    MS_SCOPE_MIGRATION = (
        'Old steady-state global-disable/restore expectations deliberately '
        'replaced; preserved original108 controller/protocol/state tests '
        'and43 mutations. Current Mac tests reject all remote writes and '
        'compare non-Mac jobs/steps to frozen parent; old counts are not '
        'transferred.')
    MS_RESULTS = {
        'controller_unit_tests': 108,
        'mac_policy_workflow_unit_tests': 57,
        'routing_capability_tests': 44,
        'ctest_passed': 5,
        'ctest_total': 5,
        'unit_tests_total': 209,
        'controller_mutations_killed': 43,
        'mac_scope_mutations_killed': 29,
        'mutations_killed_total': 72,
        'privacy_tests': 158,
    }
    MS_GUARDS = [
        'Offline Mac: no hosted Mac, non-Mac jobs identical to parent',
        'No global workflow toggles in any runtime mode; adapter rejects '
        'every non-GET',
        'Owner-only manual typed fallback plus original/triggering actor '
        'and exact selected-ref SHA',
        'Candidate-bound local hosted grant; no automatic dispatch or '
        'aggregate success',
        'Owner-pause/final-state reload under canonical OS lock, no '
        'VM-lifetime lock',
        'Legacy global schema1 rejected; no stale owner/health/API '
        'approvals imported',
    ]
    MS_REPRODUCTION = [
        'cmake -S ci/premerge_controller -B build/premerge-controller '
        '-DPython3_EXECUTABLE="$TEST_PYTHON"',
        'ctest --test-dir build/premerge-controller -C Release '
        '--output-on-failure',
        "python3 -m unittest discover -s ci -p 'test_privacy*.py'",
    ]
    MS_PRODUCTION = {
        'deployed': False,
        'workflow_state_mutations': 0,
        'workflow_dispatches': 0,
        'rule_mutations': 0,
        'merges': 0,
        'eligible_integration_H_created': False,
        'native_hardware_rerun':
            'NOT RUN; recipes unchanged and all step hashes compared',
        'reporter_required': False,
        'hosted_fallback_reporter_adapter':
            'NOT QUALIFIED; real Actions success does not synthesize App '
            'aggregate success',
        'collector_and_private_adapter':
            'Separate trusted deployment qualification required',
    }
    MS_SCOPE_IDS = [
        'final-admission-state', 'dispatch-owner-lock',
        'final-admission-check', 'owner-identity', 'owner-admin',
        'privacy-active', 'privacy-blob', 'unknown-required-context',
        'rules-no-bypass', 'current-owner-plan', 'execute-generation',
        'plan-expiry', 'plan-live-inventory', 'enabled-deployment',
        'offline-local-only', 'health-freshness',
        'no-healthy-auto-resume', 'legacy-schema',
        'admission-generation', 'hosted-candidate-binding',
        'no-workflow-toggle-in-runtime', 'transport-rejects-all-writes',
        'old-worker-fence', 'workflow-owner-approval',
        'workflow-rerun-owner', 'workflow-explicit-ack',
        'workflow-exact-sha', 'offline-no-automatic-mac',
        'non-mac-job-preserved',
    ]
    MS_SCOPE_DIGEST = (
        '3d6ad16792b9297e523b438dad05f189bddfae7371d054dde2d13d2d9875df5b')
    MS_SOURCE_DIGEST = (
        'ed3eb8394a735d942102c67e29ea40e93d7c192b1ae6ba5a093ea8a6089940f7')
    MS_EXTRA_VS_RL = (
        '.github/workflows/ci-standalone.yml',
        '.github/workflows/privacy-guard.yml',
        '.github/workflows/quality-state.yml',
        'ci/compute_policy/README.md',
        'ci/compute_policy/config.example.json',
        'ci/compute_policy/tests/hosted_non_mac_baseline.json',
        'ci/premerge_controller/CMakeLists.txt',
        'ci/premerge_controller/README.md',
        'ci/premerge_controller/config.example.json',
        'ci/test_workflow_event_matrix.py',
        'ci/workflow_event_matrix.py',
        'docs/FAIL_CLOSED_CI_RUNBOOK.md',
        'docs/INTEGRATION_PRIVACY_WINDOW.md',
        'docs/PREMERGE_ADVISORY_REVIEW.md',
        'docs/SELF_HOSTED_CI_TRANSITION.md',
        'docs/validation/mac-only-event-matrix-20261105.json')
    MS_CP_DIFF = (
        'ci/compute_policy/README.md',
        'ci/compute_policy/admin.py',
        'ci/compute_policy/api.py',
        'ci/compute_policy/gate.py',
        'ci/compute_policy/mutation_suite.py',
        'ci/compute_policy/policy.py',
        'ci/compute_policy/tests/test_adapter_cli.py',
        'ci/compute_policy/tests/test_policy.py',
        'ci/premerge_controller/CMakeLists.txt',
        'ci/premerge_controller/README.md',
        'docs/FAIL_CLOSED_CI_RUNBOOK.md',
        'docs/INTEGRATION_PRIVACY_WINDOW.md',
        'docs/PREMERGE_ADVISORY_REVIEW.md')
    MS_CP_ONLY_MS = (
        '.github/workflows/ci-standalone.yml',
        '.github/workflows/privacy-guard.yml',
        '.github/workflows/quality-state.yml',
        'ci/compute_policy/tests/hosted_non_mac_baseline.json',
        'ci/compute_policy/tests/test_admission_race.py',
        'ci/compute_policy/tests/test_routing_scope.py',
        'ci/test_workflow_event_matrix.py',
        'ci/workflow_event_matrix.py',
        'docs/SELF_HOSTED_CI_TRANSITION.md',
        'docs/validation/mac-only-event-matrix-20261105.json')
    PRIVATE_SCOPE = (
        'disabled uninstalled private candidate; isolated integration '
        'with simulated infrastructure ports')
    PRIVATE_PUBLIC_HEAD = '62361da0cf5c40f89457a0602f4f3efd22a039cd'
    PRIVATE_RUNTIME_HEAD = '693a87b14426ef6771d889bcf65fb730ed217b7d'
    PRIVATE_REF = 'review/private-mac-integration-20261105'
    PRIVATE_STATUS = 'HOLD; installed source/config not changed'
    PRIVATE_CRYPTO = (
        'real ECDSA signatures, separate local producer process and Unix '
        'socket; temporary test keys only')
    PRIVATE_POSITIVE = {
        'simulated_queue': 1,
        'simulated_vms': 3,
        'simulated_registrations': 3,
        'simulated_success_report': 1,
    }
    PRIVATE_REAL = {
        'github_requests_in_tests': 0,
        'vms': 0,
        'runner_registrations': 0,
        'hosted_jobs': 0,
        'app_checks': 0,
    }
    PRIVATE_SCOPE_NOTE = (
        'nine admission-denial fixtures; later reservation and cleanup '
        'negatives may call simulated lifecycle ports and assert zero '
        'Reporter calls')
    PRIVATE_LAST_REMAINING = (
        'separately authorized deployment/activation/required App gate '
        'and genuine integration privacy evidence')
    PRIVATE_VARIANTS = {
        P1: (
            'private-mac-20261105-v1', 63,
            'a961b799b8105bffec8ec7f6d8fd0dc56c30a776',
            'f2aca6d6b44621ec7bf204a0989746a654918234',
            '5277c29dfb15bcf56200c45a7901412e860027041b93772a4beb79c971301c3c',
            64, 24, 8.0296,
            '6724974ea70bb38968731d21a459caad57b8624fbd5eac8be94cd6dbfc6de6dc',
            'f500d811384cbfeb73676d9af73cd90519bf38eacd7d6a05bf00d6f715531f3b',
            '1d0ecff9682f5983b16d635ae389d956a84efe09e410edb180ade92c631a3c69',
            '034a46448566c200f1026ad3c9a2fe5c43ff750715cb2963d9b02609943e0895',
            '29ec111943d19d9281e9d768bd3f8095b0109dac9cf0b69cd021ff6a1151ba97'),
        P2: (
            'private-mac-20261105-v2', 66,
            '2c8212a07459f7e737abd57095a97bb76be0a5a2',
            'b6345da2e97113d4c80d5604225246f6d5ff35ee',
            '162de97d30fc08c1663150e0b32acc5809cbe7de52f07ee8a9d3d4d4f236bc88',
            98, 36, 8.0231,
            '802de19a3d8809b642f8be965cec58a96ce29d3535a73bd5bb9d8e3c69df35cb',
            '96d7a430ec77626234630f5893237cfe2f65134522875b822aa2f76787337825',
            '34e1f4acb16c6be02f6e3f39b38ab2fbc6c0f6928548d6d4fe5ac5bf4e4e19f9',
            '2334295a04bc1538890d56557063615a6ea1df8cb0a897e091641bccc4caccc3',
            '4b2140ce8a292cfcfa7fec3f551c8680cd19e58cc81644faec40c30715ad5358'),
        P3: (
            'private-mac-20261105-v3', 67,
            'a148312c8b8ba9dcbab16effead925eb00ca02d8',
            '75c35f597c73c4d4a4364779312027f3a7d5fa4b',
            '4ed655b769ade22df3561d266d2e4fefcb62b36e2d905a57652b6814676b114c',
            119, 39, 8.0236,
            '9371d070d32949b7ee239f9d65d8faf4b2672faabe2a3044cdb6aa4ddbd790dd',
            '93e8dfd146162aa6836730ffdaeb83c2b627f898e7923ddc839680c0b042ae97',
            '34e1f4acb16c6be02f6e3f39b38ab2fbc6c0f6928548d6d4fe5ac5bf4e4e19f9',
            '83027da1538c929fba19705330d15101bc2d96c07acfb8300eae414da8a258db',
            'ed40a5acfb519085b159bbd260176bd18bd9a68f18691f03102ca45d62d65016'),
    }
    PRIVATE_POSITIVE_DIGEST = (
        '989e1ca6662ec5185bd0d9a52b18c241815405e12479a544fc72aa450abc3f79')
    PRIVATE_REAL_DIGEST = (
        '92c624ff9e4795907b2f03577642d6f8ced63b8957e105077868941cae117668')
    P2_REVIEW = (
        'private review5785265965: protected reservation/Actions identity '
        'and independent durable cleanup')
    P3_REVIEW = (
        'private review5785671091: affirmative cleanup receipt and '
        'bounded reservation retention')
    P2_RESERVATION = {
        'protected_binding': [
            'candidate', 'nonce', 'run', 'job', 'attempt', 'lane', 'VM',
            'runner'],
        'independent_actions_reads': ['job', 'run'],
        'durable_job_runner_identity': True,
        'receipt_digest_bound': True,
        'authority_restart':
            'old receipts denied; no automatic authority recovery',
        'collector_restart': 'protected records re-read',
        'test_identity': 'same UID; no separate-UID deployment claim',
    }
    P2_CLEANUP_DIGEST = (
        '51c4b07b4de9dec1c432dd88ad4d745fd3b07dde970a04489003d597d2a8ec2c')
    P3_CLEANUP_DIGEST = (
        'daf7e44c5b5cb29382c8076afbd6264daea9b79edef62a6a57c6f6d4e7db56cd')
    P3_CAPACITY = {
        'maximum_rows': 64,
        'maximum_ledger_bytes_exclusive': 262144,
        'maximum_assignment_bytes': 2048,
        'future_update_headroom_bytes': 32768,
        'eviction': 'none',
        'capacity_disposition':
            'durable attention and owner pause; proof/report deny; no new '
            'VM at preflight exhaustion',
        'retention':
            'all active, uncertain, completed, revoked/recovery and '
            'expired replay rows retained across restarts',
        'repeated_job_count': 64,
        'old_16kib_limit_exceeded_and_readable': True,
        'archive_reconciliation':
            'not implemented; reviewed procedure required for sustained '
            'deployment; no reset/delete authorized',
    }
    P3_CAPACITY_DIGEST = (
        '7686808b4dd8283d8570631c1a07b9c04b2b330e93861726cb92b8a7db9a1a2f')
    RL_SCOPE = (
        'Installed file inventory, extracted exact pure eligibility '
        'predicate, public outcome evaluator, isolated policy journal. '
        'NOT end-to-end deployment or live attack.')
    RL_DEPLOYMENT = (
        'HOLD: installed adapter/health/package and pre-provisioning Mac '
        'allowlist not qualified')
    RL_TREE = 'ba30556b09091339140796669b2b9c89d038bdc9'
    RL_AUDIT_SCRIPT = (
        'ee52e0eb6fe17f813b97530fe9120a4b72f67e6d2afaa9decc7dca9c6b95b05b')
    RL_PRIVATE_WORKFLOW = (
        '9c13b4ef02c78a50ebfcc3d29974a598dd9ac891446594a97b06e41c5b9d36d4')
    RL_INSTALLED = {
        'legacy_relay_enabled': False,
        'premerge_configured': False,
        'compute_policy_configured': False,
        'reviewed_package_present': False,
        'health_files_found': 0,
    }
    RL_LIFECYCLE = {
        'disabled_admitted': False,
        'initial_mode': 'paused/host-unavailable',
        'owner_resume_admitted': True,
        'outage_mode': 'paused/host-unavailable',
        'healthy_return_mode': 'paused/host-unavailable',
        'new_owner_resume_admitted': True,
        'network_calls': 0,
        'mock_api_writes': 0,
        'queue_callback_calls': 0,
        'health_source':
            'synthetic test fixture, NOT installed authenticated '
            'collector',
    }
    RL_EXTERNAL = {
        'dispatches': 0,
        'runner_registrations': 0,
        'vms_started': 0,
        'hosted_jobs': 0,
        'checks_written': 0,
    }
    RL_INSTALLED_MAP_DIGEST = (
        '683277718a56bbeba36b9256f61cfd1359a5ee903d0a545f19d304e71925afb0')
    RL_REVIEWED_MAP_DIGEST = (
        '7294d95e7c0dd004625693b8754cc806174fbd64efd9a93e16ad95112e508c48')
    RL_CONTROLS_DIGEST = (
        '7e6ae3b4c5c3cfafcd2c4d2a607728cd442f45f2d5938755968af0853cf029db')
    RL_NEGATIVE_DIGEST = (
        '8d81768693a7120605ab35f14f7ef162ef941ffe66768ed1f969dbe170f922a8')
    RL_REPORTER_DIGEST = (
        'a1b4eeca5361b6fcf691c1b1378cc5fd3a1a447d7526b2540686ad1129847173')
    PREFIX = 'November review receipts content'
    @classmethod
    def require_mutation_table(cls, entries, digest, message, test_key,
                               timed):
        require = cls.require
        require(isinstance(entries, list) and entries,
                message + ' type drift')
        expected_keys = ((test_key, 'id', 'killed', 'module', 'seconds')
                         if timed else
                         (test_key, 'id', 'killed', 'module'))
        ids = []
        for entry in entries:
            require(isinstance(entry, dict), message + ' entry type drift')
            require(tuple(sorted(entry)) == expected_keys,
                    message + ' entry keys drift')
            require(isinstance(entry['id'], str) and entry['id'] != '',
                    message + ' id drift')
            require(isinstance(entry['module'], str)
                    and entry['module'] != ''
                    and chr(92) not in entry['module'],
                    message + ' module drift')
            require(isinstance(entry[test_key], str)
                    and entry[test_key].startswith('test_')
                    and chr(92) not in entry[test_key],
                    message + ' test drift')
            require(entry['killed'] is True, message + ' killed drift')
            if timed:
                seconds = entry['seconds']
                require(isinstance(seconds, (int, float))
                        and not isinstance(seconds, bool)
                        and 0 < seconds < 10,
                        message + ' seconds drift')
            ids.append(entry['id'])
        require(len(set(ids)) == len(ids), message + ' duplicate id')
        cls.require_digest(entries, digest, message)

    @classmethod
    def check_premerge_controller(cls, documents):
        require = cls.require
        document = documents[cls.PC]
        require(document['scope'] == cls.PC_SCOPE,
                'premerge controller scope drift')
        cls.require_hex(document['parent_source_sha'], 40,
                        'premerge controller parent sha drift')
        require(document['parent_source_sha'] == cls.PC_PARENT,
                'premerge controller parent pin drift')
        require(document['controller'] == cls.PC_CONTROLLER,
                'premerge controller results drift')
        require(document['native'] == cls.PC_NATIVE,
                'premerge controller native results drift')
        require(document['advisory_preview'] == cls.PC_ADVISORY_PREVIEW,
                'premerge controller preview drift')
        require(document['boundaries'] == cls.PC_BOUNDARIES,
                'premerge controller boundaries drift')
        require(document['exact_head_receipt'] == cls.PC_RECEIPT,
                'premerge controller receipt drift')
        entries = document['mutation_results']
        cls.require_mutation_table(
            entries, cls.PC_MUTATION_DIGEST,
            'premerge controller mutations', 'expected_test', True)
        require(len(entries) == 37, 'premerge controller mutation count drift')
        require([entry['id'] for entry in entries] == cls.PC_MUTATION_IDS,
                'premerge controller mutation ids drift')
        require(tuple(sorted(set(entry['module'] for entry in entries)))
                == cls.PC_MODULES,
                'premerge controller mutation modules drift')
        require(len(set(entry['expected_test'] for entry in entries)) == 29,
                'premerge controller mutation tests drift')
        require(round(sum(entry['seconds'] for entry in entries), 3)
                == 8.621,
                'premerge controller mutation seconds drift')
        preview = document['advisory_preview']
        require(document['parent_source_sha'] == preview['head_sha']
                == preview['candidate']['head_sha']
                == preview['candidate']['candidate_sha'],
                'premerge controller head pins drift')
        require(preview['base_sha'] == preview['candidate']['base_sha']
                == cls.PC_BASE,
                'premerge controller base pins drift')
        require(preview['pull_number'] == preview['candidate']['pull_number']
                == 352,
                'premerge controller pull pins drift')

    @classmethod
    def check_state_trust(cls, documents):
        require = cls.require
        document = documents[cls.ST]
        require(document['scope'] == cls.ST_SCOPE,
                'state trust scope drift')
        cls.require_hex(document['reviewed_previous_head'], 40,
                        'state trust previous head drift')
        require(document['reviewed_previous_head']
                == cls.ST_REVIEWED_PREVIOUS,
                'state trust previous head pin drift')
        cls.require_int(document['review_comment_id'], 6641625870,
                        'state trust review comment drift')
        require(document['environment'] == cls.ENVIRONMENT,
                'state trust environment drift')
        require(document['results'] == cls.ST_RESULTS,
                'state trust results drift')
        require(document['coverage'] == cls.ST_COVERAGE,
                'state trust coverage drift')
        require(document['exact_head_receipt'] == cls.ST_RECEIPT,
                'state trust receipt drift')
        require(document['boundaries'] == cls.ST_BOUNDARIES,
                'state trust boundaries drift')
        require(document['historical_evidence'] == cls.ST_HISTORICAL,
                'state trust historical evidence drift')
        entries = document['mutation_results']
        cls.require_mutation_table(
            entries, cls.ST_MUTATION_DIGEST, 'state trust mutations',
            'expected_test', True)
        require(len(entries) == 43, 'state trust mutation count drift')
        require([entry['id'] for entry in entries]
                == cls.CONTROLLER_MUTATION_IDS,
                'state trust mutation ids drift')
        require(tuple(sorted(set(entry['module'] for entry in entries)))
                == cls.ST_MODULES,
                'state trust mutation modules drift')
        require(len(set(entry['expected_test'] for entry in entries)) == 35,
                'state trust mutation tests drift')
        require(round(sum(entry['seconds'] for entry in entries), 3)
                == 11.748,
                'state trust mutation seconds drift')
        mapping = document['package_sha256']
        cls.require_hashes(mapping, 'state trust package')
        require(len(mapping) == 20, 'state trust package count drift')
        cls.require_digest(
            mapping, cls.ST_PACKAGE_DIGEST, 'state trust package drift')
        require(mapping['ci/premerge_controller/state_store.py']
                == '85214aca9d2ebc32c7479a705e9900a575bf539729a4c3e77'
                   '8a01089fede0ef3',
                'state trust state store pin drift')

    @classmethod
    def check_admission_race(cls, documents):
        require = cls.require
        document = documents[cls.AR]
        require(document['scope'] == cls.AR_SCOPE,
                'admission race scope drift')
        require(document['source_binding'] == cls.AR_SOURCE_BINDING,
                'admission race source binding drift')
        cls.require_hex(document['parent_commit'], 40,
                        'admission race parent drift')
        require(document['parent_commit'] == cls.AR_PARENT,
                'admission race parent pin drift')
        cls.require_int(document['review_comment'], 6647744665,
                        'admission race review comment drift')
        require(document['environment'] == cls.ENVIRONMENT,
                'admission race environment drift')
        require(document['results'] == cls.AR_RESULTS,
                'admission race results drift')
        require(document['concurrency_cases'] == cls.AR_CONCURRENCY_CASES,
                'admission race concurrency cases drift')
        require(document['additional_regressions']
                == cls.AR_ADDITIONAL_REGRESSIONS,
                'admission race additional regressions drift')
        require(document['submission_contract']
                == cls.AR_SUBMISSION_CONTRACT,
                'admission race submission contract drift')
        require(document['reproduction'] == cls.AR_REPRODUCTION,
                'admission race reproduction drift')
        require(document['production'] == cls.AR_PRODUCTION,
                'admission race production drift')
        controller = document['controller_mutation_results']
        cls.require_mutation_table(
            controller, cls.AR_CTRL_MUTATION_DIGEST,
            'admission race controller mutations', 'expected_test', True)
        require(len(controller) == 43,
                'admission race controller mutation count drift')
        require([entry['id'] for entry in controller]
                == cls.CONTROLLER_MUTATION_IDS,
                'admission race controller mutation ids drift')
        require(tuple(sorted(set(entry['module']
                                for entry in controller)))
                == cls.ST_MODULES,
                'admission race controller mutation modules drift')
        require(len(set(entry['expected_test']
                        for entry in controller)) == 35,
                'admission race controller mutation tests drift')
        require(round(sum(entry['seconds'] for entry in controller), 3)
                == 11.644,
                'admission race controller mutation seconds drift')
        compute = document['compute_mutation_results']
        cls.require_mutation_table(
            compute, cls.AR_COMPUTE_DIGEST,
            'admission race compute mutations', 'designated_test', False)
        require(len(compute) == 28,
                'admission race compute mutation count drift')
        require([entry['id'] for entry in compute]
                == cls.AR_COMPUTE_IDS,
                'admission race compute mutation ids drift')
        require(tuple(sorted(set(entry['module'] for entry in compute)))
                == ('../premerge_controller/state_store.py', 'api.py',
                    'gate.py', 'policy.py'),
                'admission race compute mutation modules drift')
        require(len(set(entry['designated_test'] for entry in compute))
                == 25,
                'admission race compute mutation tests drift')
        mapping = document['source_sha256']
        cls.require_hashes(mapping, 'admission race source')
        require(len(mapping) == 35, 'admission race source count drift')
        cls.require_digest(
            mapping, cls.AR_SOURCE_DIGEST,
            'admission race source table drift')
        require(mapping['ci/premerge_controller/state_store.py']
                == '284d7bdb7a7fc2d252087e3b32cf499d56412159c7fbdbaebd'
                   '8a6f2e439e9c05',
                'admission race state store pin drift')
        require(mapping['ci/compute_policy/tests/test_admission_race.py']
                == 'da735ad819dd3f4b0f33c6c1cd522c25f873ed9b1f4cf16cc3'
                   '2131fdbd661274',
                'admission race admission test pin drift')

    @classmethod
    def check_compute_policy(cls, documents):
        require = cls.require
        document = documents[cls.CP]
        require(document['scope'] == cls.CP_SCOPE,
                'compute policy scope drift')
        require(document['source_binding'] == cls.CP_SOURCE_BINDING,
                'compute policy source binding drift')
        cls.require_hex(document['parent_commit'], 40,
                        'compute policy parent drift')
        require(document['parent_commit'] == cls.CP_PARENT,
                'compute policy parent pin drift')
        cls.require_int(document['policy_review_comment'], 6645766280,
                        'compute policy review comment drift')
        require(document['environment'] == cls.ENVIRONMENT,
                'compute policy environment drift')
        require(document['results'] == cls.CP_RESULTS,
                'compute policy results drift')
        require(document['negative_and_failure_coverage']
                == cls.CP_NEGATIVE_COVERAGE,
                'compute policy negative coverage drift')
        require(document['production'] == cls.CP_PRODUCTION,
                'compute policy production drift')
        require(document['reproduction'] == cls.CP_REPRODUCTION,
                'compute policy reproduction drift')
        controller = document['controller_mutation_results']
        cls.require_mutation_table(
            controller, cls.CP_CTRL_MUTATION_DIGEST,
            'compute policy controller mutations', 'expected_test', True)
        require(len(controller) == 43,
                'compute policy controller mutation count drift')
        require([entry['id'] for entry in controller]
                == cls.CONTROLLER_MUTATION_IDS,
                'compute policy controller mutation ids drift')
        require(tuple(sorted(set(entry['module']
                                for entry in controller)))
                == cls.ST_MODULES,
                'compute policy controller mutation modules drift')
        require(len(set(entry['expected_test']
                        for entry in controller)) == 35,
                'compute policy controller mutation tests drift')
        require(round(sum(entry['seconds'] for entry in controller), 3)
                == 11.488,
                'compute policy controller mutation seconds drift')
        compute = document['compute_mutation_results']
        cls.require_mutation_table(
            compute, cls.CP_COMPUTE_DIGEST,
            'compute policy compute mutations', 'designated_test', False)
        require(len(compute) == 25,
                'compute policy compute mutation count drift')
        require([entry['id'] for entry in compute]
                == cls.CP_COMPUTE_IDS,
                'compute policy compute mutation ids drift')
        require(tuple(sorted(set(entry['module'] for entry in compute)))
                == ('api.py', 'gate.py', 'policy.py'),
                'compute policy compute mutation modules drift')
        require(len(set(entry['designated_test'] for entry in compute))
                == 22,
                'compute policy compute mutation tests drift')
        mapping = document['source_sha256']
        cls.require_hashes(mapping, 'compute policy source')
        require(len(mapping) == 34, 'compute policy source count drift')
        cls.require_digest(
            mapping, cls.CP_SOURCE_DIGEST,
            'compute policy source table drift')
        require(mapping['ci/premerge_controller/state_store.py']
                == '284d7bdb7a7fc2d252087e3b32cf499d56412159c7fbdbaebd'
                   '8a6f2e439e9c05',
                'compute policy state store pin drift')
    @classmethod
    def check_mac_only(cls, documents):
        require = cls.require
        matrix = documents[cls.MEM]
        review = documents[cls.MS]
        require(matrix['license'] == cls.MEM_LICENSE,
                'mac-only matrix license drift')
        cls.require_hex(matrix['parent_source'], 40,
                        'mac-only matrix parent drift')
        require(matrix['parent_source'] == cls.MEM_PARENT,
                'mac-only matrix parent pin drift')
        cls.require_int(matrix['executed_github_jobs'], 0,
                        'mac-only matrix executed jobs drift')
        require(matrix['non_mac_job_definitions']
                == cls.MEM_NON_MAC_BASELINE,
                'mac-only matrix baseline path drift')
        require(matrix['representative_changed_paths']
                == cls.MEM_REPRESENTATIVE,
                'mac-only matrix representative paths drift')
        require(matrix['integration_budget_uses_complete_stack_paths_not_'
                        'representative_fixture'] is True,
                'mac-only matrix integration budget drift')
        require(matrix['predicted_integration_job_counts']
                == cls.MEM_PREDICTED,
                'mac-only matrix predicted counts drift')
        cases = matrix['cases']
        require(isinstance(cases, list) and len(cases) == 15,
                'mac-only matrix case count drift')
        cls.require_digest(
            cases, cls.MEM_CASES_DIGEST, 'mac-only matrix cases drift')
        case_keys = (
            'after_hosted_mac_jobs', 'after_hosted_mac_lanes',
            'after_hosted_non_mac_jobs', 'before_hosted_mac_jobs',
            'before_hosted_non_mac_jobs', 'event', 'fork',
            'hosted_mac_requires_new_owner_manual_request', 'mode',
            'non_mac_exactly_equal', 'private_candidate_approval',
            'private_mac_admission', 'ref',
            'unchanged_non_mac_plan_sha256')
        for index, case in enumerate(cases):
            require(isinstance(case, dict), 'mac-only case type drift')
            require(tuple(sorted(case)) == case_keys,
                    'mac-only case keys drift')
            group = index // 3
            event, ref, fork, family = cls.MEM_EVENT_GROUPS[group]
            require(case['event'] == event and case['ref'] == ref
                    and case['fork'] is fork,
                    'mac-only case event drift ' + str(index))
            require(case['mode'] == cls.MEM_CASE_MODES[index % 3],
                    'mac-only case mode drift ' + str(index))
            cls.require_int(case['before_hosted_mac_jobs'], 3,
                            'mac-only case before mac drift')
            non_mac = cls.MEM_NON_MAC_COUNTS[family]
            cls.require_int(case['before_hosted_non_mac_jobs'], non_mac,
                            'mac-only case before non-mac drift')
            cls.require_int(case['after_hosted_non_mac_jobs'], non_mac,
                            'mac-only case after non-mac drift')
            require(case['non_mac_exactly_equal'] is True,
                    'mac-only case non-mac equality drift')
            require(case['hosted_mac_requires_new_owner_manual_request']
                    is True,
                    'mac-only case manual request drift')
            require(case['private_mac_admission']
                    is (index in (0, 3, 9, 12)),
                    'mac-only case private admission drift')
            require(case['private_candidate_approval'] == cls.MEM_APPROVAL,
                    'mac-only case approval drift')
            require(case['unchanged_non_mac_plan_sha256']
                    == cls.MEM_PLAN_SHAS[group],
                    'mac-only case plan sha drift')
            if index == 11:
                cls.require_int(case['after_hosted_mac_jobs'], 3,
                                'mac-only dispatch lane count drift')
                require(case['after_hosted_mac_lanes'] == cls.MEM_LANES,
                        'mac-only dispatch lanes drift')
            else:
                cls.require_int(case['after_hosted_mac_jobs'], 0,
                                'mac-only case after mac drift')
                require(case['after_hosted_mac_lanes'] == [],
                        'mac-only case after lanes drift')

        require(review['license'] == cls.MEM_LICENSE,
                'mac-only review license drift')
        require(review['scope'] == cls.MS_SCOPE, 'mac-only review scope drift')
        require(review['source_binding'] == cls.MS_SOURCE_BINDING,
                'mac-only review source binding drift')
        cls.require_hex(review['parent_commit'], 40,
                        'mac-only review parent drift')
        require(review['parent_commit'] == matrix['parent_source'],
                'mac-only review parent pin drift')
        cls.require_int(review['review_comment'], 6655103747,
                        'mac-only review comment drift')
        require(review['environment'] == cls.MS_ENVIRONMENT,
                'mac-only review environment drift')
        require(review['results'] == cls.MS_RESULTS,
                'mac-only review results drift')
        require(review['scope_test_migration'] == cls.MS_SCOPE_MIGRATION,
                'mac-only review migration drift')
        require(review['event_matrix']
                == 'mac-only-event-matrix-20261105.json',
                'mac-only review matrix pointer drift')
        cls.require_int(review['event_cases'], 15,
                        'mac-only review event case drift')
        require(review['event_cases'] == len(cases),
                'mac-only review event case pin drift')
        require(review['hosted_non_mac_baseline']
                == matrix['non_mac_job_definitions'],
                'mac-only review baseline pointer drift')
        require(review['new_guards'] == cls.MS_GUARDS,
                'mac-only review guards drift')
        require(review['reproduction'] == cls.MS_REPRODUCTION,
                'mac-only review reproduction drift')
        require(review['production'] == cls.MS_PRODUCTION,
                'mac-only review production drift')
        controller = review['controller_mutation_results']
        cls.require_mutation_table(
            controller, cls.MS_CTRL_MUTATION_DIGEST,
            'mac-only review controller mutations', 'expected_test', True)
        require(len(controller) == 43,
                'mac-only review controller mutation count drift')
        require([entry['id'] for entry in controller]
                == cls.CONTROLLER_MUTATION_IDS,
                'mac-only review controller mutation ids drift')
        require(tuple(sorted(set(entry['module']
                                for entry in controller)))
                == cls.ST_MODULES,
                'mac-only review controller mutation modules drift')
        require(len(set(entry['expected_test']
                        for entry in controller)) == 35,
                'mac-only review controller mutation tests drift')
        require(round(sum(entry['seconds'] for entry in controller), 3)
                == 11.583,
                'mac-only review controller mutation seconds drift')
        scope_mutations = review['mac_scope_mutation_results']
        cls.require_mutation_table(
            scope_mutations, cls.MS_SCOPE_DIGEST,
            'mac-only review scope mutations', 'designated_test', False)
        require(len(scope_mutations) == 29,
                'mac-only review scope mutation count drift')
        require([entry['id'] for entry in scope_mutations]
                == cls.MS_SCOPE_IDS,
                'mac-only review scope mutation ids drift')
        require(tuple(sorted(set(entry['module']
                                for entry in scope_mutations)))
                == ('../../.github/workflows/ci-standalone.yml',
                    '../premerge_controller/state_store.py',
                    'api.py', 'gate.py', 'policy.py'),
                'mac-only review scope mutation modules drift')
        require(len(set(entry['designated_test']
                        for entry in scope_mutations)) == 22,
                'mac-only review scope mutation tests drift')
        mapping = review['source_sha256']
        cls.require_hashes(mapping, 'mac-only review source')
        require(len(mapping) == 44, 'mac-only review source count drift')
        cls.require_digest(
            mapping, cls.MS_SOURCE_DIGEST,
            'mac-only review source table drift')
        require(mapping['docs/validation/'
                        'mac-only-event-matrix-20261105.json']
                == cls.FILES[cls.MEM][1],
                'mac-only review matrix digest drift')

    @classmethod
    def check_private_candidates(cls, documents):
        require = cls.require
        private_heads = set()
        private_trees = set()
        manifests = set()
        for alias in (cls.P1, cls.P2, cls.P3):
            document = documents[alias]
            (qualification, manifest_files, private_head, private_tree,
             manifest_sha, units, mutations, seconds, tests_digest,
             deadline_digest, negative_digest, remaining_digest,
             mutation_results_digest) = cls.PRIVATE_VARIANTS[alias]
            cls.require_int(document['schema'], 1,
                            'private candidate schema drift')
            require(document['scope'] == cls.PRIVATE_SCOPE,
                    'private candidate scope drift')
            require(document['public_source_head']
                    == cls.PRIVATE_PUBLIC_HEAD,
                    'private candidate public source drift')
            require(document['public_runtime_equivalent']
                    == cls.PRIVATE_RUNTIME_HEAD,
                    'private candidate runtime head drift')
            require(document['private_ref'] == cls.PRIVATE_REF,
                    'private candidate ref drift')
            require(document['qualification_id'] == qualification,
                    'private candidate qualification drift')
            cls.require_int(document['manifest_files'], manifest_files,
                            'private candidate manifest count drift')
            cls.require_hex(document['private_head'], 40,
                            'private candidate head format drift')
            cls.require_hex(document['private_tree'], 40,
                            'private candidate tree format drift')
            require(document['private_head'] == private_head
                    and document['private_tree'] == private_tree,
                    'private candidate private pins drift')
            cls.require_hex(document['manifest_sha256'], 64,
                            'private candidate manifest format drift')
            require(document['manifest_sha256'] == manifest_sha,
                    'private candidate manifest pin drift')
            require(document['production_status'] == cls.PRIVATE_STATUS,
                    'private candidate production status drift')
            require(document['crypto_and_transport'] == cls.PRIVATE_CRYPTO,
                    'private candidate crypto drift')
            private_heads.add(private_head)
            private_trees.add(private_tree)
            manifests.add(manifest_sha)
            tests = document['tests']
            cls.require_digest(
                tests, tests_digest, 'private candidate tests drift')
            require(tuple(sorted(tests)) == (
                'component_ctest', 'designated_mutations',
                'integrated_units', 'legacy_forbidden_cases_now_rejected',
                'lock_stress_scenarios', 'positive_lane_count'),
                'private candidate test keys drift')
            require(tests['component_ctest']
                    == {'passed': 3, 'total': 3},
                    'private candidate component ctest drift')
            cls.require_int(tests['integrated_units'], units,
                            'private candidate integrated units drift')
            designated = tests['designated_mutations']
            require(tuple(sorted(designated))
                    == ('killed', 'mutations', 'results'),
                    'private candidate designated keys drift')
            cls.require_int(designated['mutations'], mutations,
                            'private candidate mutation count drift')
            cls.require_int(designated['killed'], mutations,
                            'private candidate killed count drift')
            results = designated['results']
            require(isinstance(results, list) and len(results) == mutations,
                    'private candidate result count drift')
            cls.require_digest(
                results, mutation_results_digest,
                'private candidate mutation results drift')
            for entry in results:
                require(isinstance(entry, dict)
                        and tuple(sorted(entry))
                        == ('designated_test', 'killed', 'mutation'),
                        'private candidate result entry drift')
                require(isinstance(entry['mutation'], str)
                        and entry['mutation'] != '',
                        'private candidate mutation id drift')
                require(isinstance(entry['designated_test'], str)
                        and entry['designated_test'] != '',
                        'private candidate designated test drift')
                require(entry['killed'] is True,
                        'private candidate killed drift')
            cls.require_int(tests['lock_stress_scenarios'], 30,
                            'private candidate lock stress drift')
            cls.require_int(
                tests['legacy_forbidden_cases_now_rejected'], 9,
                'private candidate legacy rejection drift')
            cls.require_int(tests['positive_lane_count'], 3,
                            'private candidate positive lane drift')
            deadline = document['deadline_observation']
            cls.require_digest(
                deadline, deadline_digest,
                'private candidate deadline drift')
            require(tuple(sorted(deadline)) == (
                'github_network_requests',
                'integrated_submission_seconds', 'maximum_seconds',
                'real_sleeping_subprocess'),
                'private candidate deadline keys drift')
            value = deadline['integrated_submission_seconds']
            require(isinstance(value, float) and value == seconds
                    and 8 < value < 10,
                    'private candidate deadline seconds drift')
            cls.require_int(deadline['maximum_seconds'], 10,
                            'private candidate maximum seconds drift')
            require(deadline['real_sleeping_subprocess'] is True,
                    'private candidate sleeping subprocess drift')
            cls.require_int(deadline['github_network_requests'], 0,
                            'private candidate network request drift')
            negative = document['negative_side_effects']
            cls.require_digest(
                negative, negative_digest,
                'private candidate negative side effects drift')
            for key in ('queue_port_calls', 'vm_port_calls',
                        'registration_port_calls', 'reporter_port_calls'):
                cls.require_int(negative[key], 0,
                                'private candidate ' + key + ' drift')
            if alias == cls.P1:
                require(tuple(sorted(negative)) == (
                    'queue_port_calls', 'registration_port_calls',
                    'reporter_port_calls', 'vm_port_calls'),
                    'private candidate negative keys drift')
            else:
                require(tuple(sorted(negative)) == (
                    'queue_port_calls', 'registration_port_calls',
                    'reporter_port_calls', 'scope', 'vm_port_calls'),
                    'private candidate negative keys drift')
                require(negative['scope'] == cls.PRIVATE_SCOPE_NOTE,
                        'private candidate negative scope drift')
            require(document['positive_fixture_side_effects']
                    == cls.PRIVATE_POSITIVE,
                    'private candidate positive side effects drift')
            cls.require_digest(
                document['positive_fixture_side_effects'],
                cls.PRIVATE_POSITIVE_DIGEST,
                'private candidate positive side effects digest drift')
            require(document['real_external_execution']
                    == cls.PRIVATE_REAL,
                    'private candidate real execution drift')
            cls.require_digest(
                document['real_external_execution'],
                cls.PRIVATE_REAL_DIGEST,
                'private candidate real execution digest drift')
            remaining = document['remaining_qualification']
            require(isinstance(remaining, list) and len(remaining) == 7
                    and len(set(remaining)) == 7,
                    'private candidate remaining qualification drift')
            cls.require_digest(
                remaining, remaining_digest,
                'private candidate remaining qualification digest drift')
            require(remaining[-1] == cls.PRIVATE_LAST_REMAINING,
                    'private candidate last remaining drift')
            if alias == cls.P2:
                require(document['review'] == cls.P2_REVIEW,
                        'private candidate review2 review drift')
                require(document['reservation_evidence']
                        == cls.P2_RESERVATION,
                        'private candidate review2 reservation drift')
                require(len(document['cleanup_evidence']) == 6,
                        'private candidate review2 cleanup keys drift')
                cls.require_digest(
                    document['cleanup_evidence'], cls.P2_CLEANUP_DIGEST,
                    'private candidate review2 cleanup drift')
            elif alias == cls.P3:
                require(document['review'] == cls.P3_REVIEW,
                        'private candidate review3 review drift')
                require(document['reservation_evidence']
                        == cls.P2_RESERVATION,
                        'private candidate review3 reservation drift')
                require(len(document['cleanup_evidence']) == 11,
                        'private candidate review3 cleanup keys drift')
                cls.require_digest(
                    document['cleanup_evidence'], cls.P3_CLEANUP_DIGEST,
                    'private candidate review3 cleanup drift')
                require(document['reservation_capacity_evidence']
                        == cls.P3_CAPACITY,
                        'private candidate review3 capacity drift')
                cls.require_digest(
                    document['reservation_capacity_evidence'],
                    cls.P3_CAPACITY_DIGEST,
                    'private candidate review3 capacity digest drift')
        require(len(private_heads) == 3 and len(private_trees) == 3
                and len(manifests) == 3,
                'private candidate distinct pins drift')

    @classmethod
    def check_relay_audit(cls, documents):
        require = cls.require
        document = documents[cls.RL]
        cls.require_int(document['schema'], 1, 'relay audit schema drift')
        cls.require_hex(document['reviewed_head'], 40,
                        'relay audit reviewed head drift')
        require(document['reviewed_head'] == cls.PRIVATE_RUNTIME_HEAD,
                'relay audit reviewed head pin drift')
        cls.require_hex(document['reviewed_tree'], 40,
                        'relay audit reviewed tree drift')
        require(document['reviewed_tree'] == cls.RL_TREE,
                'relay audit reviewed tree pin drift')
        cls.require_hex(document['audit_script_sha256'], 64,
                        'relay audit script drift')
        require(document['audit_script_sha256'] == cls.RL_AUDIT_SCRIPT,
                'relay audit script pin drift')
        require(document['scope'] == cls.RL_SCOPE,
                'relay audit scope drift')
        require(document['deployment_qualification']
                == cls.RL_DEPLOYMENT,
                'relay audit deployment drift')
        require(document['installed'] == cls.RL_INSTALLED,
                'relay audit installed drift')
        cls.require_hex(document['private_workflow_sha256'], 64,
                        'relay audit private workflow drift')
        require(document['private_workflow_sha256']
                == cls.RL_PRIVATE_WORKFLOW,
                'relay audit private workflow pin drift')
        installed = document['installed_source_sha256']
        cls.require_hashes(installed, 'relay audit installed source')
        require(tuple(sorted(installed))
                == ('relay.py', 'telemetry.py', 'worker.py'),
                'relay audit installed source keys drift')
        cls.require_digest(
            installed, cls.RL_INSTALLED_MAP_DIGEST,
            'relay audit installed source drift')
        reviewed = document['reviewed_source_sha256']
        cls.require_hashes(reviewed, 'relay audit reviewed source')
        require(len(reviewed) == 28,
                'relay audit reviewed source count drift')
        cls.require_digest(
            reviewed, cls.RL_REVIEWED_MAP_DIGEST,
            'relay audit reviewed source drift')
        controls = document['worker_controls']
        require(isinstance(controls, list) and len(controls) == 6,
                'relay audit worker controls drift')
        cls.require_digest(
            controls, cls.RL_CONTROLS_DIGEST,
            'relay audit worker controls digest drift')
        admitted = sum(1 for entry in controls
                       if entry.get('admitted') is True)
        denied = sum(1 for entry in controls
                     if entry.get('denied') is True)
        require(admitted == 3 and denied == 3,
                'relay audit worker control outcomes drift')
        negative = document['worker_negative_cases']
        require(isinstance(negative, list) and len(negative) == 9,
                'relay audit worker negative count drift')
        cls.require_digest(
            negative, cls.RL_NEGATIVE_DIGEST,
            'relay audit worker negative digest drift')
        for entry in negative:
            require(isinstance(entry, dict)
                    and tuple(sorted(entry)) == (
                        'actual_admitted', 'case', 'contract_pass',
                        'expected_admitted'),
                    'relay audit worker negative entry drift')
            require(entry['expected_admitted'] is False
                    and entry['actual_admitted'] is True
                    and entry['contract_pass'] is False,
                    'relay audit worker negative outcome drift')
        reporter = document['reporter_outcome_cases']
        require(isinstance(reporter, list) and len(reporter) == 6,
                'relay audit reporter case count drift')
        cls.require_digest(
            reporter, cls.RL_REPORTER_DIGEST,
            'relay audit reporter digest drift')
        for entry in reporter:
            require(isinstance(entry, dict)
                    and tuple(sorted(entry)) == ('case', 'outcome'),
                    'relay audit reporter entry drift')
        require(sum(1 for entry in reporter
                    if entry['outcome'] == 'success') == 2
                and sum(1 for entry in reporter
                        if entry['outcome'] == 'failure') == 4,
                'relay audit reporter outcomes drift')
        require(document['isolated_lifecycle'] == cls.RL_LIFECYCLE,
                'relay audit lifecycle drift')
        require(document['external_mutations'] == cls.RL_EXTERNAL,
                'relay audit external mutations drift')

    @classmethod
    def check_cross_references(cls, documents):
        require = cls.require
        shared = documents[cls.ST]['mutation_results']
        shared_triples = [
            (entry['id'], entry['module'], entry['expected_test'])
            for entry in shared]
        for alias, key in ((cls.AR, 'controller_mutation_results'),
                           (cls.CP, 'controller_mutation_results'),
                           (cls.MS, 'controller_mutation_results')):
            entries = documents[alias][key]
            require(
                [(entry['id'], entry['module'], entry['expected_test'])
                 for entry in entries] == shared_triples,
                alias + ' shared controller mutation triples drift')
        pc_entries = documents[cls.PC]['mutation_results']
        pc_triples = [
            (entry['id'], entry['module'], entry['expected_test'])
            for entry in pc_entries]
        require(len(pc_triples) == 37 and len(set(pc_triples)) == 37,
                'premerge controller triple count drift')
        require(set(pc_triples) <= set(shared_triples),
                'premerge controller triples not shared')
        require(
            set(entry['id'] for entry in pc_entries)
            | set(entry['id'] for entry in shared
                  if entry['id'].startswith('state-'))
            == set(entry['id'] for entry in shared),
            'premerge controller shared id set drift')

        ar_compute = [
            (entry['id'], entry['module'], entry['designated_test'])
            for entry in documents[cls.AR]['compute_mutation_results']]
        cp_compute = [
            (entry['id'], entry['module'], entry['designated_test'])
            for entry in documents[cls.CP]['compute_mutation_results']]
        require(len(cp_compute) == 25
                and set(cp_compute) <= set(ar_compute),
                'compute policy compute subset drift')
        require(
            set(ar_compute) - set(cp_compute) == {
                ('final-admission-state', 'gate.py',
                 'test_pause_after_watch_snapshot_prevents_private_'
                 'dispatch'),
                ('dispatch-owner-lock',
                 '../premerge_controller/state_store.py',
                 'test_dispatch_boundary_serializes_overlapping_owner_'
                 'pause'),
                ('final-admission-check', 'gate.py',
                 'test_final_admission_refreshes_health_session_and_live_'
                 'inventory'),
            },
            'admission race compute extras drift')

        st_package = documents[cls.ST]['package_sha256']
        ar_source = documents[cls.AR]['source_sha256']
        cp_source = documents[cls.CP]['source_sha256']
        ms_source = documents[cls.MS]['source_sha256']
        rl_source = documents[cls.RL]['reviewed_source_sha256']
        for name, other in (('admission', ar_source),
                            ('compute', cp_source)):
            require(set(st_package) <= set(other),
                    'state trust package keys drift ' + name)
            require(
                sorted(key for key in st_package
                       if st_package[key] != other[key])
                == list(cls.ST_AR_DIFF),
                'state trust package diff keys drift ' + name)
            require(
                sum(1 for key in st_package
                    if st_package[key] == other[key]) == 17,
                'state trust package equal count drift ' + name)
        common = set(ar_source) & set(cp_source)
        require(len(common) == 34,
                'admission compute source common drift')
        require(tuple(sorted(set(ar_source) - set(cp_source)))
                == cls.AR_CP_ONLY_AR,
                'admission compute source extra drift')
        require(
            sorted(key for key in common
                   if ar_source[key] != cp_source[key])
            == list(cls.AR_CP_DIFF),
            'admission compute source diff keys drift')
        require(
            sum(1 for key in common
                if ar_source[key] == cp_source[key]) == 29,
            'admission compute source equal count drift')

        ms_common = set(ms_source) & set(cp_source)
        require(len(ms_common) == 34,
                'mac-only compute source common drift')
        require(
            sorted(key for key in ms_common
                   if ms_source[key] != cp_source[key])
            == list(cls.MS_CP_DIFF),
            'mac-only compute source diff keys drift')
        require(tuple(sorted(set(ms_source) - set(cp_source)))
                == cls.MS_CP_ONLY_MS,
                'mac-only compute source extra drift')
        require(
            sum(1 for key in ms_common
                if ms_source[key] == cp_source[key]) == 21,
            'mac-only compute source equal count drift')

        require(len(rl_source) == 28
                and set(rl_source) <= set(ms_source),
                'relay audit reviewed source subset drift')
        require(all(ms_source[key] == rl_source[key]
                    for key in rl_source),
                'relay audit reviewed source equality drift')
        require(tuple(sorted(set(ms_source) - set(rl_source)))
                == cls.MS_EXTRA_VS_RL,
                'mac-only relay source extra drift')

        ms_results = documents[cls.MS]['results']
        cp_results = documents[cls.CP]['results']
        st_results = documents[cls.ST]['results']
        require(
            ms_results['privacy_tests']
            == cp_results['privacy_tests_passed'] == 158,
            'privacy test count cross reference drift')
        require(
            ms_results['routing_capability_tests']
            == cp_results['routing_tests_passed'] == 44,
            'routing test count cross reference drift')
        require(
            ms_results['controller_unit_tests']
            == st_results['unit_tests_passed'] == 108,
            'controller unit count cross reference drift')
        require(
            ms_results['controller_mutations_killed']
            == st_results['mutations_killed'] == 43,
            'controller mutation count cross reference drift')
        require(
            'compute-policy-review-20261105.json'
            in documents[cls.AR]['production']
            ['privacy_and_routing_regression_receipts'],
            'admission race production cross reference drift')
        require(
            documents[cls.ST]['historical_evidence']
            ['original_package_receipt'] == cls.PC,
            'state trust historical cross reference drift')
        private_runtime = documents[cls.P1]['public_runtime_equivalent']
        require(
            all(documents[alias]['public_runtime_equivalent']
                == private_runtime
                for alias in (cls.P1, cls.P2, cls.P3)),
            'private candidate runtime head drift')
        require(
            private_runtime == documents[cls.RL]['reviewed_head']
            == cls.PRIVATE_RUNTIME_HEAD,
            'private candidate relay head drift')
        require(
            all(documents[alias]['public_source_head']
                == cls.PRIVATE_PUBLIC_HEAD
                for alias in (cls.P1, cls.P2, cls.P3)),
            'private candidate public head drift')

    @classmethod
    def check_structure(cls, root, documents):
        require = cls.require
        require(tuple(sorted(documents)) == tuple(sorted(cls.FILES)),
                'document set drift')
        for relative in cls.FILES:
            document = documents[relative]
            require(isinstance(document, dict),
                    'JSON object drift: ' + relative)
            require(tuple(sorted(document)) == cls.JSON_KEYS[relative],
                    'top-level key drift: ' + relative)
        cls.check_premerge_controller(documents)
        cls.check_state_trust(documents)
        cls.check_admission_race(documents)
        cls.check_compute_policy(documents)
        cls.check_mac_only(documents)
        cls.check_private_candidates(documents)
        cls.check_relay_audit(documents)
        cls.check_cross_references(documents)
        return documents

    STRUCTURE_MUTATIONS = [
        ('pc', ('scope',), 'other'),
        ('pc', ('parent_source_sha',), '0' * 40),
        ('pc', ('controller', 'unit_tests_passed'), 78),
        ('pc', ('controller', 'mutation_guards'), 36),
        ('pc', ('controller', 'mutation_guards_killed'), 36),
        ('pc', ('controller', 'host_python'), '3.9.5'),
        ('pc', ('controller', 'vm_python'), '3.14.7'),
        ('pc', ('controller', 'ctest_passed'), 1),
        ('pc', ('controller', 'ctest_total'), 1),
        ('pc', ('native', 'passed'), 125),
        ('pc', ('native', 'failed'), 1),
        ('pc', ('native', 'os'), '15.7.6'),
        ('pc', ('native', 'architecture'), 'x86_64'),
        ('pc', ('native', 'native_inputs_unchanged_from_parent'), False),
        ('pc', ('native', 'initial_fixture_failure', 'passed'), 125),
        ('pc', ('native', 'initial_fixture_failure', 'failed'), 1),
        ('pc', ('native', 'initial_fixture_failure', 'cause'), 'other'),
        ('pc', ('native', 'initial_fixture_failure', 'tests'),
         ['original_descale_review_contract']),
        ('pc', ('native', 'correction'), 'other'),
        ('pc', ('native',), 'POP'),
        ('pc', ('advisory_preview', 'repository'), 'other/repo'),
        ('pc', ('advisory_preview', 'pull_number'), 351),
        ('pc', ('advisory_preview', 'head_sha'), '0' * 40),
        ('pc', ('advisory_preview', 'base_sha'), '0' * 40),
        ('pc', ('advisory_preview', 'draft'), False),
        ('pc', ('advisory_preview', 'controller_enabled'), True),
        ('pc', ('advisory_preview', 'advisory'), False),
        ('pc', ('advisory_preview', 'mutation_performed'), True),
        ('pc', ('advisory_preview', 'candidate', 'repository'),
         'other/repo'),
        ('pc', ('advisory_preview', 'candidate', 'pull_number'), 351),
        ('pc', ('advisory_preview', 'candidate', 'head_sha'),
         '0' * 40),
        ('pc', ('advisory_preview', 'candidate', 'base_sha'),
         '0' * 40),
        ('pc', ('advisory_preview', 'candidate', 'candidate_sha'),
         '0' * 40),
        ('pc', ('advisory_preview', 'candidate', 'selection'), 'other'),
        ('pc', ('advisory_preview', 'candidate', 'test_merge_sha'),
         '0' * 40),
        ('pc', ('advisory_preview', 'candidate', 'tree_sha'),
         '0' * 40),
        ('pc', ('advisory_preview', 'candidate',
                'advisory_allow_draft'), False),
        ('pc', ('advisory_preview', 'can_approve'), False),
        ('pc', ('advisory_preview', 'public_owner_identity_verified'),
         False),
        ('pc', ('boundaries', 'branch_protection_changed'), True),
        ('pc', ('boundaries', 'reporter_required'), True),
        ('pc', ('boundaries', 'production_activated'), True),
        ('pc', ('boundaries', 'app_access_expanded'), True),
        ('pc', ('boundaries', 'merge_performed'), True),
        ('pc', ('boundaries', 'paid_hosted_ci_restarted'), True),
        ('pc', ('boundaries',), 'POP'),
        ('pc', ('exact_head_receipt',), 'other'),
        ('pc', ('mutation_results',), 'FLIP'),
        ('pc', ('mutation_results', 0, 'id'), 'other'),
        ('pc', ('mutation_results', 0, 'module'), 'other'),
        ('pc', ('mutation_results', 0, 'expected_test'), 'other'),
        ('pc', ('mutation_results', 0, 'killed'), False),
        ('pc', ('mutation_results', 0, 'seconds'), 0.0),
        ('pc', ('mutation_results', 0, 'seconds'), 9.0),
        ('pc', ('mutation_results', 36, 'seconds'), 0.2),
        ('pc', ('mutation_results', 0), 'POP'),
        ('st', ('scope',), 'other'),
        ('st', ('reviewed_previous_head',), '0' * 40),
        ('st', ('review_comment_id',), 6641625871),
        ('st', ('environment', 'os'), 'other'),
        ('st', ('environment', 'architecture'), 'x86_64'),
        ('st', ('environment', 'python'), '3.9.5'),
        ('st', ('results', 'unit_tests_passed'), 107),
        ('st', ('results', 'new_state_tests'), 28),
        ('st', ('results', 'ctest_passed'), 1),
        ('st', ('results', 'ctest_total'), 1),
        ('st', ('results', 'mutations_killed'), 42),
        ('st', ('results', 'mutations_total'), 42),
        ('st', ('coverage',), 'FLIP'),
        ('st', ('coverage', 0), 'other'),
        ('st', ('exact_head_receipt',), 'other'),
        ('st', ('boundaries', 'hosted_ci_started'), True),
        ('st', ('historical_evidence', 'original_package_receipt'),
         'other'),
        ('st', ('historical_evidence', 'native_or_fixture_rerun'), True),
        ('st', ('historical_evidence', 'native_results_attribution'),
         'other'),
        ('st', ('mutation_results',), 'FLIP'),
        ('st', ('mutation_results', 0, 'killed'), False),
        ('st', ('mutation_results', 0, 'id'), 'other'),
        ('st', ('mutation_results', 0, 'expected_test'), 'other'),
        ('st', ('mutation_results', 42, 'seconds'), 0.2),
        ('st', ('mutation_results', 0), 'POP'),
        ('st', ('package_sha256', 'ci/premerge_controller/state_store.py'),
         '0' * 64),
        ('st', ('package_sha256',
                'ci/premerge_controller/CMakeLists.txt'), '0' * 64),
        ('st', ('package_sha256', 'unlisted'), '0' * 64),
        ('st', ('package_sha256', 'ci/premerge_controller/state_store.py'),
         'POP'),
        ('ar', ('scope',), 'other'),
        ('ar', ('source_binding',), 'other'),
        ('ar', ('parent_commit',), '0' * 40),
        ('ar', ('review_comment',), 6647744664),
        ('ar', ('environment', 'python'), '3.9.5'),
        ('ar', ('results', 'ctest_passed'), 3),
        ('ar', ('results', 'controller_unit_tests'), 107),
        ('ar', ('results', 'compute_policy_unit_tests'), 69),
        ('ar', ('results', 'unit_tests_total'), 177),
        ('ar', ('results', 'new_admission_tests'), 4),
        ('ar', ('results', 'controller_mutations_killed'), 42),
        ('ar', ('results', 'compute_mutations_killed'), 27),
        ('ar', ('results', 'mutations_killed_total'), 70),
        ('ar', ('concurrency_cases',), 'FLIP'),
        ('ar', ('concurrency_cases', 0, 'result'), 'FAIL'),
        ('ar', ('concurrency_cases', 1, 'expected_private_submissions'),
         2),
        ('ar', ('concurrency_cases', 1, 'vm_execution_holds_lock'), True),
        ('ar', ('concurrency_cases', 0, 'barrier_order'), 'POP'),
        ('ar', ('additional_regressions',), 'FLIP'),
        ('ar', ('additional_regressions', 0), 'other'),
        ('ar', ('submission_contract', 'timeout_seconds'), 9),
        ('ar', ('submission_contract', 'linearization'), 'other'),
        ('ar', ('submission_contract', 'production_transport_installed'),
         True),
        ('ar', ('submission_contract', 'lock_covers'), 'other'),
        ('ar', ('reproduction',), 'FLIP'),
        ('ar', ('production', 'merges'), 1),
        ('ar', ('production',
                'privacy_and_routing_regression_receipts'), 'other'),
        ('ar', ('controller_mutation_results',), 'FLIP'),
        ('ar', ('controller_mutation_results', 0, 'killed'), False),
        ('ar', ('controller_mutation_results', 0, 'expected_test'),
         'other'),
        ('ar', ('controller_mutation_results', 0, 'seconds'), 0.0),
        ('ar', ('controller_mutation_results', 0), 'POP'),
        ('ar', ('compute_mutation_results',), 'FLIP'),
        ('ar', ('compute_mutation_results', 0, 'killed'), False),
        ('ar', ('compute_mutation_results', 0, 'module'), 'other'),
        ('ar', ('compute_mutation_results', 0, 'designated_test'),
         'other'),
        ('ar', ('compute_mutation_results', 0), 'POP'),
        ('ar', ('source_sha256', 'ci/premerge_controller/state_store.py'),
         '0' * 64),
        ('ar', ('source_sha256',
                'ci/compute_policy/tests/test_admission_race.py'),
         '0' * 64),
        ('ar', ('source_sha256', 'unlisted'), '0' * 64),
        ('ar', ('source_sha256', 'ci/compute_policy/gate.py'), 'POP'),
        ('cp', ('scope',), 'other'),
        ('cp', ('source_binding',), 'other'),
        ('cp', ('parent_commit',), '0' * 40),
        ('cp', ('policy_review_comment',), 6645766279),
        ('cp', ('environment', 'os'), 'other'),
        ('cp', ('results', 'compute_policy_unit_tests'), 64),
        ('cp', ('results', 'compute_mutations_killed'), 24),
        ('cp', ('results', 'privacy_tests_passed'), 157),
        ('cp', ('results', 'routing_tests_passed'), 43),
        ('cp', ('results', 'controller_unit_tests'), 107),
        ('cp', ('negative_and_failure_coverage',), 'FLIP'),
        ('cp', ('negative_and_failure_coverage', 0), 'other'),
        ('cp', ('production', 'merges'), 1),
        ('cp', ('production', 'native_hardware_tests_this_revision'),
         'other'),
        ('cp', ('reproduction',), 'FLIP'),
        ('cp', ('reproduction', 3), 'other'),
        ('cp', ('controller_mutation_results',), 'FLIP'),
        ('cp', ('controller_mutation_results', 0, 'killed'), False),
        ('cp', ('controller_mutation_results', 0, 'seconds'), 0.0),
        ('cp', ('compute_mutation_results',), 'FLIP'),
        ('cp', ('compute_mutation_results', 0, 'killed'), False),
        ('cp', ('compute_mutation_results', 0, 'id'), 'other'),
        ('cp', ('source_sha256', 'ci/premerge_controller/state_store.py'),
         '0' * 64),
        ('cp', ('source_sha256', 'ci/compute_policy/gate.py'), '0' * 64),
        ('cp', ('source_sha256', 'unlisted'), '0' * 64),
        ('cp', ('source_sha256', 'ci/compute_policy/gate.py'), 'POP'),
        ('mem', ('license',), 'other'),
        ('mem', ('parent_source',), '0' * 40),
        ('mem', ('executed_github_jobs',), 1),
        ('mem', ('non_mac_job_definitions',), 'other'),
        ('mem', ('representative_changed_paths',), 'FLIP'),
        ('mem', ('representative_changed_paths', 0), 'other'),
        ('mem', ('integration_budget_uses_complete_stack_paths_not_'
                 'representative_fixture',), False),
        ('mem', ('predicted_integration_job_counts',
                 'empty_push_all_active'), 4),
        ('mem', ('predicted_integration_job_counts', 'pr_all_active'), 10),
        ('mem', ('cases',), 'FLIP'),
        ('mem', ('cases', 0, 'event'), 'other'),
        ('mem', ('cases', 0, 'ref'), 'other'),
        ('mem', ('cases', 0, 'fork'), True),
        ('mem', ('cases', 1, 'mode'), 'other'),
        ('mem', ('cases', 0, 'before_hosted_mac_jobs'), 4),
        ('mem', ('cases', 0, 'before_hosted_non_mac_jobs'), 12),
        ('mem', ('cases', 0, 'after_hosted_non_mac_jobs'), 12),
        ('mem', ('cases', 0, 'non_mac_exactly_equal'), False),
        ('mem', ('cases', 0,
                 'hosted_mac_requires_new_owner_manual_request'), False),
        ('mem', ('cases', 0, 'private_mac_admission'), False),
        ('mem', ('cases', 1, 'private_mac_admission'), True),
        ('mem', ('cases', 0, 'private_candidate_approval'), 'other'),
        ('mem', ('cases', 0, 'unchanged_non_mac_plan_sha256'), '0' * 64),
        ('mem', ('cases', 9, 'unchanged_non_mac_plan_sha256'), '0' * 64),
        ('mem', ('cases', 0, 'after_hosted_mac_jobs'), 3),
        ('mem', ('cases', 0, 'after_hosted_mac_lanes'), ['x']),
        ('mem', ('cases', 11, 'after_hosted_mac_jobs'), 0),
        ('mem', ('cases', 11, 'after_hosted_mac_lanes'), 'FLIP'),
        ('mem', ('cases', 0), 'POP'),
        ('ms', ('license',), 'other'),
        ('ms', ('scope',), 'other'),
        ('ms', ('source_binding',), 'other'),
        ('ms', ('parent_commit',), '0' * 40),
        ('ms', ('review_comment',), 6655103746),
        ('ms', ('environment', 'pyyaml'), '6.0.1'),
        ('ms', ('results', 'controller_unit_tests'), 107),
        ('ms', ('results', 'mac_policy_workflow_unit_tests'), 56),
        ('ms', ('results', 'routing_capability_tests'), 43),
        ('ms', ('results', 'ctest_passed'), 4),
        ('ms', ('results', 'ctest_total'), 4),
        ('ms', ('results', 'unit_tests_total'), 208),
        ('ms', ('results', 'controller_mutations_killed'), 42),
        ('ms', ('results', 'mac_scope_mutations_killed'), 28),
        ('ms', ('results', 'mutations_killed_total'), 71),
        ('ms', ('results', 'privacy_tests'), 157),
        ('ms', ('scope_test_migration',), 'other'),
        ('ms', ('event_matrix',), 'other'),
        ('ms', ('event_cases',), 14),
        ('ms', ('hosted_non_mac_baseline',), 'other'),
        ('ms', ('new_guards',), 'FLIP'),
        ('ms', ('new_guards', 0), 'other'),
        ('ms', ('reproduction',), 'FLIP'),
        ('ms', ('production', 'deployed'), True),
        ('ms', ('production', 'native_hardware_rerun'), 'other'),
        ('ms', ('production', 'reporter_required'), True),
        ('ms', ('controller_mutation_results',), 'FLIP'),
        ('ms', ('controller_mutation_results', 0, 'killed'), False),
        ('ms', ('controller_mutation_results', 0, 'seconds'), 0.0),
        ('ms', ('mac_scope_mutation_results',), 'FLIP'),
        ('ms', ('mac_scope_mutation_results', 0, 'killed'), False),
        ('ms', ('mac_scope_mutation_results', 0, 'id'), 'other'),
        ('ms', ('mac_scope_mutation_results', 0, 'module'), 'other'),
        ('ms', ('source_sha256', 'docs/validation/'
                'mac-only-event-matrix-20261105.json'), '0' * 64),
        ('ms', ('source_sha256', 'unlisted'), '0' * 64),
        ('ms', ('source_sha256', 'ci/compute_policy/gate.py'), 'POP'),
        ('p1', ('schema',), 2),
        ('p1', ('scope',), 'other'),
        ('p1', ('public_source_head',), '0' * 40),
        ('p1', ('public_runtime_equivalent',), '0' * 40),
        ('p1', ('private_ref',), 'other'),
        ('p1', ('qualification_id',), 'other'),
        ('p1', ('manifest_files',), 62),
        ('p1', ('private_head',), '0' * 40),
        ('p1', ('private_tree',), '0' * 40),
        ('p1', ('manifest_sha256',), '0' * 64),
        ('p1', ('production_status',), 'other'),
        ('p1', ('crypto_and_transport',), 'other'),
        ('p1', ('tests',), 'FLIP'),
        ('p1', ('tests', 'component_ctest', 'passed'), 2),
        ('p1', ('tests', 'integrated_units'), 63),
        ('p1', ('tests', 'designated_mutations', 'mutations'), 23),
        ('p1', ('tests', 'designated_mutations', 'killed'), 23),
        ('p1', ('tests', 'designated_mutations', 'results'), 'FLIP'),
        ('p1', ('tests', 'designated_mutations', 'results', 0,
                'killed'), False),
        ('p1', ('tests', 'designated_mutations', 'results', 0,
                'mutation'), 'other'),
        ('p1', ('tests', 'lock_stress_scenarios'), 29),
        ('p1', ('tests', 'legacy_forbidden_cases_now_rejected'), 8),
        ('p1', ('tests', 'positive_lane_count'), 2),
        ('p1', ('deadline_observation',
                'integrated_submission_seconds'), 8.0295),
        ('p1', ('deadline_observation', 'maximum_seconds'), 9),
        ('p1', ('deadline_observation', 'real_sleeping_subprocess'),
         False),
        ('p1', ('deadline_observation', 'github_network_requests'), 1),
        ('p1', ('negative_side_effects', 'queue_port_calls'), 1),
        ('p1', ('negative_side_effects', 'reporter_port_calls'), 1),
        ('p1', ('positive_fixture_side_effects', 'simulated_queue'), 2),
        ('p1', ('positive_fixture_side_effects', 'simulated_vms'), 2),
        ('p1', ('real_external_execution', 'vms'), 1),
        ('p1', ('remaining_qualification',), 'FLIP'),
        ('p1', ('remaining_qualification', 0), 'other'),
        ('p1', ('remaining_qualification', 6), 'other'),
        ('p2', ('qualification_id',), 'other'),
        ('p2', ('manifest_files',), 65),
        ('p2', ('review',), 'other'),
        ('p2', ('private_head',), '0' * 40),
        ('p2', ('manifest_sha256',), '0' * 64),
        ('p2', ('tests', 'integrated_units'), 97),
        ('p2', ('tests', 'designated_mutations', 'mutations'), 35),
        ('p2', ('tests', 'designated_mutations', 'results', 0,
                'killed'), False),
        ('p2', ('reservation_evidence',
                'durable_job_runner_identity'), False),
        ('p2', ('reservation_evidence', 'protected_binding'), 'FLIP'),
        ('p2', ('cleanup_evidence', 'persistent_attention'), False),
        ('p2', ('cleanup_evidence', 'independent_attempts'), 'FLIP'),
        ('p2', ('negative_side_effects', 'scope'), 'other'),
        ('p2', ('deadline_observation',
                'integrated_submission_seconds'), 8.0232),
        ('p2', ('remaining_qualification', 0), 'other'),
        ('p3', ('qualification_id',), 'other'),
        ('p3', ('manifest_files',), 66),
        ('p3', ('review',), 'other'),
        ('p3', ('private_tree',), '0' * 40),
        ('p3', ('manifest_sha256',), '0' * 64),
        ('p3', ('tests', 'integrated_units'), 118),
        ('p3', ('tests', 'designated_mutations', 'mutations'), 38),
        ('p3', ('tests', 'designated_mutations', 'results', 0,
                'killed'), False),
        ('p3', ('cleanup_evidence',
                'reporter_requires_completed_reservation'), False),
        ('p3', ('cleanup_evidence', 'identity_binding'), 'FLIP'),
        ('p3', ('reservation_capacity_evidence', 'maximum_rows'), 63),
        ('p3', ('reservation_capacity_evidence',
                'maximum_ledger_bytes_exclusive'), 262143),
        ('p3', ('reservation_capacity_evidence',
                'maximum_assignment_bytes'), 4096),
        ('p3', ('reservation_capacity_evidence',
                'future_update_headroom_bytes'), 16384),
        ('p3', ('reservation_capacity_evidence', 'eviction'), 'drop'),
        ('p3', ('reservation_capacity_evidence', 'repeated_job_count'),
         63),
        ('p3', ('reservation_capacity_evidence',
                'old_16kib_limit_exceeded_and_readable'), False),
        ('p3', ('reservation_capacity_evidence',
                'archive_reconciliation'), 'other'),
        ('p3', ('reservation_capacity_evidence',), 'POP'),
        ('p3', ('deadline_observation',
                'integrated_submission_seconds'), 8.0235),
        ('p3', ('remaining_qualification', 0), 'other'),
        ('rl', ('schema',), 2),
        ('rl', ('reviewed_head',), '0' * 40),
        ('rl', ('reviewed_tree',), '0' * 40),
        ('rl', ('audit_script_sha256',), '0' * 64),
        ('rl', ('scope',), 'other'),
        ('rl', ('deployment_qualification',), 'other'),
        ('rl', ('installed', 'legacy_relay_enabled'), True),
        ('rl', ('installed', 'health_files_found'), 1),
        ('rl', ('private_workflow_sha256',), '0' * 64),
        ('rl', ('installed_source_sha256', 'worker.py'), '0' * 64),
        ('rl', ('installed_source_sha256', 'unlisted'), '0' * 64),
        ('rl', ('reviewed_source_sha256', 'unlisted'), '0' * 64),
        ('rl', ('reviewed_source_sha256',
                'ci/compute_policy/gate.py'), '0' * 64),
        ('rl', ('worker_controls',), 'FLIP'),
        ('rl', ('worker_controls', 0, 'admitted'), False),
        ('rl', ('worker_controls', 0, 'denied'), True),
        ('rl', ('worker_negative_cases',), 'FLIP'),
        ('rl', ('worker_negative_cases', 0, 'contract_pass'), True),
        ('rl', ('worker_negative_cases', 0, 'expected_admitted'), True),
        ('rl', ('reporter_outcome_cases',), 'FLIP'),
        ('rl', ('reporter_outcome_cases', 0, 'outcome'), 'failure'),
        ('rl', ('isolated_lifecycle', 'network_calls'), 1),
        ('rl', ('isolated_lifecycle', 'initial_mode'), 'other'),
        ('rl', ('external_mutations', 'dispatches'), 1),
        ('rl', ('external_mutations', 'hosted_jobs'), 1),
    ]

    def test_ten_november_review_json_files_match_pinned_content(self):
        documents = self.load_documents(self.root)
        self.assertEqual(len(documents), 10)
        self.assertEqual(tuple(sorted(documents)),
                         tuple(sorted(self.FILES)))
        for relative in sorted(documents):
            self.assertEqual(
                tuple(sorted(documents[relative])),
                self.JSON_KEYS[relative])
            self.assertTrue(relative.startswith('docs/validation/'))
        rules = RequiredCommandDocsAttributeBindingTests
        for relative in sorted(self.FILES):
            with self.subTest(attribute=relative):
                self.assertEqual(
                    rules.docs_attribute_state(
                        relative, rules.DOCS_RULES, rules.EVIDENCE_RULES),
                    'unspecified')

    def test_november_review_receipts_cross_references_and_pins_are_consistent(self):
        documents = self.load_documents(self.root)
        self.check_structure(self.root, documents)

    def test_november_review_receipt_content_and_pin_drift_is_refused(self):
        documents = self.load_documents(self.root)
        cases = []

        def expect_value_error(description, callback):
            def run():
                with self.assertRaises(ValueError) as caught:
                    callback()
                message = str(caught.exception)
                self.assertTrue(message.startswith(self.PREFIX + ' '))
                self.assertNotIn(str(self.root), message)
                self.assertNotIn('C:' + chr(92), message)
            cases.append((description, run))

        with tempfile.TemporaryDirectory() as tmp:
            missing_root = Path(tmp)
            for relative in sorted(self.FILES):
                byte_length, digest, line_count = self.FILES[relative]
                data = self.check_content_file(self.root, relative)
                expect_value_error(
                    'missing ' + relative,
                    lambda relative=relative: self.check_content_file(
                        missing_root, relative))
                cases_for = (
                    ('empty', b'',
                     (0, hashlib.sha256(b'').hexdigest(), line_count)),
                    ('lfs', self.LFS_PREFIX + b'x\n',
                     (byte_length, digest, line_count)),
                    ('size', data + b'x',
                     (byte_length, digest, line_count)),
                    ('digest', bytes([data[0] ^ 1]) + data[1:],
                     (byte_length, digest, line_count)),
                )
                for label, raw, (size, sha, lines) in cases_for:
                    expect_value_error(
                        label + ' ' + relative,
                        lambda relative=relative, raw=raw, size=size,
                               sha=sha, lines=lines:
                            self.check_file_bytes(
                                relative, raw, size, sha, lines))
                first_newline = data.find(b'\n')
                without_line = data[first_newline + 1:]
                expect_value_error(
                    'line count ' + relative,
                    lambda relative=relative, raw=without_line:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                without_newline = data[:-1]
                expect_value_error(
                    'final newline ' + relative,
                    lambda relative=relative, raw=without_newline:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                expect_value_error(
                    'lone cr ' + relative,
                    lambda relative=relative, data=data:
                        self.check_file_bytes(
                            relative, data.replace(b'\n', b'\r', 1),
                            byte_length, digest, line_count))

        for relative in sorted(self.FILES):
            expect_value_error(
                'json syntax ' + relative,
                lambda relative=relative: self.load_json(
                    relative, 'not json'))
            expect_value_error(
                'json duplicate key ' + relative,
                lambda relative=relative: self.load_json(
                    relative, '{"x": 1, "x": 2}'))

        for index, (alias, path, value) in enumerate(
                self.STRUCTURE_MUTATIONS):
            def mutate(alias=alias, path=path, value=value):
                docs = copy.deepcopy(documents)
                self.apply_doc_mutation(docs, alias, path, value)
                self.check_structure(self.root, docs)
            expect_value_error(
                'structure %d %s %r' % (index, alias, path), mutate)

        self.assertEqual(len(cases), 100 + len(self.STRUCTURE_MUTATIONS))
        for description, run in cases:
            with self.subTest(description=description):
                run()

class RequiredCommandNovemberDecemberReceiptTests(_Vc5ContentBase, unittest.TestCase):
    FILES = {
        'docs/validation/standalone_repeatability_20261116.json': (
            3291,
            'cce99187ed9d6d9c74e97c7136b8d13d1b242549c1278620dc2549c551b9ca0b',
            89),
        'docs/validation/metal-packet-capture-381-20261117.json': (
            3161,
            '7bb27ecba0adf3cae8cf8508c2c1166a4c446c6876c4f8ef0fad35d3e68e5b10',
            100),
        'docs/validation/frozen_reference_gates_363_windows_20261209.json': (
            6977,
            '9c74b1408fa1b1b614f0acb6b6b5232562fb0f0c22947a81fabff51d687d882e',
            190),
        'docs/validation/issue303_ledger_cost_centre_20261209.json': (
            3013,
            'c38b8e3b6dd1bdcd4e27f829106123700f0c7a3cbfeb6b29fc2be3dc29ffde8e',
            62),
    }
    TOTAL_BYTES = 16442
    TOTAL_LINES = 441
    R = 'docs/validation/standalone_repeatability_20261116.json'
    M = 'docs/validation/metal-packet-capture-381-20261117.json'
    F = 'docs/validation/frozen_reference_gates_363_windows_20261209.json'
    L = 'docs/validation/issue303_ledger_cost_centre_20261209.json'
    DOC_ALIASES = {'r': R, 'm': M, 'f': F, 'l': L}
    JSON_KEYS = {
        R: ('base_head', 'defect', 'fix', 'full_gate_runs', 'host',
            'identical_pass_set', 'issue', 'limits', 'schema', 'scope',
            'targeted_repeats'),
        M: ('capture', 'compared', 'container', 'decoder', 'interpretation',
            'issue', 'limits', 'negatives', 'packet', 'question', 'schema',
            'stability'),
        F: ('cmake_options', 'defect_covered', 'environment', 'issue',
            'license', 'native_negative_controls', 'not_claimed',
            'prior_attempts', 'schema_version', 'scope', 'source_binding',
            'status', 'upstream', 'validation'),
        L: ('base_head', 'change', 'defect', 'full_gate', 'host', 'issue',
            'measured', 'not_claimed'),
    }
    PREFIX = 'November December receipts content'
    # Standalone repeatability receipt (2026-11-16, issue 349).
    R_BASE_HEAD = 'd8b6adc4b95809776b7d4f635d277405908db13d'
    R_UNSAFE_HEAD = '0c80a9f768bcac5dd6195b314db004e0820286ea'
    R_SCOPE = (
        'test-harness repeatability and CTest slot check; no '
        'codec/SDK/GPU/VC-5 qualification')
    R_ISSUE = 'https://github.com/louis-0hrs/HyperCine/issues/349'
    R_DEFECT = {
        'cause': "fixed CTest output directory plus the harness's deliberate "
                 'occupied-destination refusal',
        'first_execution': '158/158 PASS',
        'observed_on': 'untouched base head',
        'second_execution_same_tree':
            '157/158, exit 8, FAIL: SDK oracle replay rejected or '
            'unavailable (0.07 s)',
        'test': 'standalone_windows_oracle_replay',
    }
    R_FIX = {
        'strategy':
            'per-invocation exclusive TemporaryDirectory; no deletion of '
            'pre-existing files',
        'oracle_source':
            'restored to main unchanged; exclusive evidence writes retained',
        'ctest_entry': 'tests/run_isolated_oracle_replay.py',
        'negative_controls':
            'tests/test_isolated_oracle_replay.py (new mandatory CTest)',
        'previously_claimed_report_key_ownership': 'REJECTED_UNSAFE',
        'previous_unsafe_head': R_UNSAFE_HEAD,
        'candidate_status':
            'pending fresh exact-head hosted qualification and independent '
            'review',
    }
    R_HOST = {
        'architecture': 'x86_64',
        'cmake': '3.31.6',
        'compiler': 'GCC 14.2.0',
        'ffmpeg': '7.1.5',
        'logical_cpus': 48,
        'ninja': '1.13',
        'os': 'Linux',
        'python': '3.13.5',
    }
    R_LIMITS = [
        'one host',
        'n=2 per slot setting',
        'no hosted or Windows timing claim',
        'summed test seconds are not CPU utilization',
        'measurements were executed on superseded destructive candidate; '
        'not qualification of new code',
    ]
    R_TARGETED = {
        'consecutive_passes_in_one_tree': 3,
        'foreign_entry_negative_control':
            'refused; foreign file and prior evidence preserved '
            'byte-identical',
        'test': 'standalone_windows_oracle_replay',
        'previous_head': R_UNSAFE_HEAD,
        'current_candidate_status': 'needs exact-head verification',
    }
    R_FULL_GATE_RUNS = [
        {
            'ctest_parallel_jobs': 1,
            'failed_tests': 0,
            'junit_sha256':
                'ec3013f88c9427d9afd8368a3163c80da1aae7a0f411fd6e'
                '9136db322db69858',
            'registered_tests': 158,
            'run': 'A',
            'skipped_tests': 0,
            'summed_test_seconds': 463.8,
            'wall_seconds': 464.6,
        },
        {
            'ctest_parallel_jobs': 1,
            'failed_tests': 0,
            'junit_sha256':
                '34ce09a94c4ad83172272937290c18f14299f5abbc77e9c391'
                'cf64feb1834442',
            'registered_tests': 158,
            'run': 'B',
            'skipped_tests': 0,
            'summed_test_seconds': 464.3,
            'wall_seconds': 465.1,
        },
        {
            'ctest_parallel_jobs': 2,
            'failed_tests': 0,
            'junit_sha256':
                '94221f41a957f140c2cbd762acfdab7d79ba9769ec04adef84'
                'a0730e1f6c86ce',
            'registered_tests': 158,
            'run': 'C',
            'skipped_tests': 0,
            'summed_test_seconds': 467.5,
            'wall_seconds': 234.5,
        },
        {
            'ctest_parallel_jobs': 2,
            'failed_tests': 0,
            'junit_sha256':
                '07da19400693cec4d033043c8b63da981471e37dee6ab7ded'
                'e0bbf46d79140be',
            'registered_tests': 158,
            'run': 'D',
            'skipped_tests': 0,
            'summed_test_seconds': 470.1,
            'wall_seconds': 235.8,
        },
    ]
    R_RUNS_DIGEST = (
        'd827146be2539573c20ed841c8ccfbd3ac5b375dba5e735f99db5f2c4a4a8557')
    # Metal packet capture receipt (2026-11-17, issue 381).
    M_SCHEMA = 'hypercine.metal-packet-capture/1'
    M_ISSUE = '#381'
    M_QUESTION = (
        'Decode the committed 1920x1080 Metal FilmScan3 packet to 10-bit '
        'planar pixels on Linux and bind the result to the retained macOS '
        'decode digest.')
    M_CAPTURE = {
        'bit_depth': 10,
        'byte_length': 8294400,
        'pixel_format': 'yuv422p10le',
        'samples': 4147200,
        'sha256':
            'ab5fd41c064b943e53877d0ba6106614e1983d9c0d2701e255'
            'a632564b95f774',
    }
    M_COMPARED = {
        'against':
            'retained macOS external-FFmpeg decode of the same packet and '
            'frame',
        'frame_index': 0,
        'macos_decoded_sha256':
            'ab5fd41c064b943e53877d0ba6106614e1983d9c0d2701e255'
            'a632564b95f774',
        'match': True,
        'source': 'docs/validation/metal-filmscan3-ffmpeg.json',
    }
    M_CONTAINER = {
        'codec': 'cfhd',
        'height': 1080,
        'kind': 'single-frame AVI wrapper of the raw CFHD packet',
        'pixel_format': 'yuv422p10le',
        'width': 1920,
    }
    M_DECODER = {
        'binary_sha256':
            'e8a8d46f5225f3062cec7c07fb145d58ae73c603cb740dcd5bad34'
            'bfb54e455a',
        'host': 'Linux-6.12.107+deb13-amd64-x86_64-with-glibc2.41',
        'id': 'ffmpeg-cfhd',
        'version': 'ffmpeg version 7.1.5-0+deb13u1',
    }
    M_PLANES = [
        {
            'byte_length': 4147200,
            'height': 1080,
            'offset_bytes': 0,
            'plane': 'y',
            'stride_bytes': 3840,
            'width': 1920,
        },
        {
            'byte_length': 2073600,
            'height': 1080,
            'offset_bytes': 4147200,
            'plane': 'u',
            'stride_bytes': 1920,
            'width': 960,
        },
        {
            'byte_length': 2073600,
            'height': 1080,
            'offset_bytes': 6220800,
            'plane': 'v',
            'stride_bytes': 1920,
            'width': 960,
        },
    ]
    M_PLANES_DIGEST = (
        'c94fae57a5906c784a09f8365a08ab9a1e63e5c39a9b1fe7c7c20c194666bf5f')
    M_INTERPRETATION = {
        'chroma_siting': 'not asserted by this packet',
        'planes': M_PLANES,
        'range': 'studio (64-940)',
        'sample_domain': '0..1023 code values, peak 1023 for error metrics',
        'storage': '16-bit little-endian per sample, tightly packed planes',
    }
    M_LIMITS = [
        'One packet, one frame, one decoder executable and one host.',
        'No committed encoder input and no committed macOS capture bytes, so '
        'no sample-level difference against a source pattern is recomputed '
        'here.',
        'Decoder agreement on these bytes is not a HyperCine decoder, GoPro '
        'product, SDK or SMPTE VC-5 conformance result.',
    ]
    M_NEGATIVES = {
        'changed_capture': {
            'applied': 'first sample raised by one code value',
            'detected': True,
            'max_error': 1,
            'mismatches': 1,
        },
        'forged_metrics': {
            'claim': 'identity (0 mismatches, 0 maximum error)',
            'rejected': True,
        },
    }
    M_PACKET = {
        'artifact': 'macos-filmscan3/flat.cfhd',
        'byte_length': 185648,
        'frame_index': 0,
        'producer': 'HyperCine Metal FilmScan3 encoder (macOS)',
        'sha256':
            'd75e6af7980558e42a520e8ce3bd3513626a854c3210da1c8b78'
            '240f4d75d6df',
    }
    M_STABILITY = {
        'digest':
            'ab5fd41c064b943e53877d0ba6106614e1983d9c0d2701e255'
            'a632564b95f774',
        'distinct_digests': 1,
        'identical': True,
        'runs': 4,
        'variants': [
            'default',
            'single-thread',
            'four-thread',
            'single-filter-thread',
        ],
    }
    # Frozen reference gates Windows receipt (2026-12-09, issue 363).
    F_LICENSE = 'MIT OR Apache-2.0'
    F_STATUS = 'NATIVE_WINDOWS_STANDALONE_PASS'
    F_SCOPE = (
        'Native Windows acceptance of the merged #368 verifier, CMake '
        'registration and CUDA path filters; no source, workflow or codec '
        'change')
    F_MAIN_AT_TEST = 'e76f8883e7cd83f9c632803fdb653fbda201c2ef'
    F_TESTED_MERGE = '1836a4267ddffd9ca4ae2244ab262fcbd84bf285'
    F_TESTED_TREE = '357a77c86834f7156494e6c88ce009cd99050794'
    F_DOCUMENTATION = '8f11139b67852d6169ec40240b14a41d76a2e08d'
    F_SOURCE_SCOPE = (
        'Documentation receipt plus a forward merge of current main; no '
        'bound implementation file changed')
    F_SOURCE_SHA256 = {
        'ci/check_upstream_immutable.py':
            'eac0937cec683cca132e4e4a08af2d88dfec952ab8ae13403a1540'
            '0dc43d1f1b',
        'ci/test_upstream_immutable.py':
            'e805335c1c1707eed90b7d3c54f3ba6f4ebc985ebfe1d500aa6dbc'
            '23c357867a',
        'ci/workflow_event_matrix.py':
            '8a504b14d89051de9ce995b67ae53e741301c639ae4094fff834c4'
            '97146044c9',
        'ci/test_workflow_event_matrix.py':
            'acf7f989efb0aacaa94e1e889fae02c76d77bbf22c21e2a53958fa'
            'f29be4286c',
        'ci/test_runner_capability.py':
            '8c10a1187324e937effe25f8170d51d5061625c20b437070289ebe'
            '044f9ec66d',
        'ci/run_standalone.py':
            '4a46e6efe01a5e770a9add07c2e00de70d0169a98170aebb31389c'
            'c4bc9781d3',
        'CMakeLists.txt':
            '5f1d22e3ad51e5d9becd88e32cb7633cd0929f0da9366e320c0635'
            '008dc9b357',
        '.github/workflows/ci-cuda-build.yml':
            '2dd57eb284468441c3aa9fa8b9f0eea9f004beee59082fa0699e0c'
            'ec2cc9c867',
        '.github/workflows/ci-cpu.yml':
            '70c0ced538175bb380de3845acd81ce2253fca822e827364caa6f9e'
            '47985fddf',
        '.github/workflows/ci-standalone.yml':
            '24dad95ebe84af5ec19b29731fd13f6f1747b4ac4176011e97a6b0'
            'a4585624a4',
    }
    F_SOURCE_DIGEST = (
        'd34cc49e318f734d36cb586066ecb21ddbb2c715b0412f057004426c194371aa')
    F_ENVIRONMENT = {
        'system': 'Windows',
        'architecture': 'AMD64',
        'os_version': '10.0.26100',
        'logical_cpus': 16,
        'compiler': 'MSVC 19.44 (Build Tools 14.44.35207)',
        'generator': 'Visual Studio 17 2022',
        'build_type': 'Release',
        'cmake_ctest': '3.31.12',
        'python': '3.12.10',
        'git': '2.56.0.windows.2',
        'ffmpeg': '9.0.2',
    }
    F_CMAKE_OPTIONS = {
        'HYPERCINE_BUILD_STANDALONE': 'ON',
        'HYPERCINE_BUILD_UPSTREAM': 'OFF',
        'HYPERCINE_ENABLE_CUDA': 'OFF',
        'HYPERCINE_ENABLE_METAL': 'OFF',
        'HYPERCINE_BUILD_TESTS': 'ON',
        'HYPERCINE_BUILD_BENCHMARKS': 'OFF',
        'HYPERCINE_REQUIRE_EXTERNAL_DECODE': 'ON',
    }
    F_STANDALONE = {
        'registered': 173,
        'passed': 173,
        'failed': 0,
        'errors': 0,
        'skipped': 0,
        'seconds': 1822.94,
        'gate_green': True,
        'serial': True,
    }
    F_LEDGER_ENTRIES = {
        'test_vc5_synthetic_ledger': {
            'number': 16,
            'result': 'PASS',
            'seconds': 81.96,
        },
        'test_vc5_synthetic_ledger_optimized': {
            'number': 17,
            'result': 'PASS',
            'seconds': 84.5,
        },
    }
    F_CTEST_GUARD_ENTRIES = {
        'upstream_immutable': {
            'number': 27,
            'result': 'PASS',
            'seconds': 6.54,
        },
        'upstream_immutable_guardrails': {
            'number': 28,
            'result': 'PASS',
            'seconds': 77.97,
        },
    }
    F_IMMUTABLE_CONTROLS = {
        'tests': 27,
        'passed': 25,
        'skipped': 2,
        'seconds': 76.4,
        'python_optimized_passed': 25,
        'python_optimized_skipped': 2,
        'python_optimized_seconds': 78.0,
    }
    F_SKIPS = [
        {
            'test': 'test_assume_unchanged_cannot_hide_executable_mode_drift',
            'reason': 'native executable bits require POSIX',
            'counted_as': 'SKIP',
        },
        {
            'test': 'test_ignorecase_cannot_hide_a_distinct_extra_file',
            'reason': 'filesystem cannot store both case variants',
            'counted_as': 'SKIP',
        },
    ]
    F_ROUTING_MODEL = {
        'workflows': 7,
        'events': 8,
        'job_instances': 66,
        'rules': 15,
        'seconds': 1.2,
    }
    F_ROUTING_CAPABILITY = {
        'tests': 63,
        'passed': 63,
        'seconds': 2.2,
        'python_optimized_passed': 63,
    }
    F_VALIDATION_DIGEST = (
        '43c78e7065b500b67f1772c67cafaa3a9b60fe9713eeb56a92ec039e73b540ba')
    F_NATIVE_CONTROLS = {
        'disposable_shared_clone': True,
        'real_repository_modified': False,
        'results': [
            {
                'mutation': 'committed byte change inside upstream/',
                'result': 'REJECTED',
                'message': 'committed upstream tree differs from the '
                           'frozen SDK',
            },
            {
                'mutation': 'staged-only change, nothing committed',
                'result': 'REJECTED',
                'message': 'upstream index differs from the frozen SDK',
            },
            {
                'mutation': 'untracked file inside upstream/',
                'result': 'REJECTED',
                'message': 'upstream worktree contains untracked files',
            },
            {
                'mutation': 'file hidden by an info/exclude pattern',
                'result': 'REJECTED',
                'message': 'upstream worktree contains untracked files',
            },
            {
                'mutation': 'non-newline worktree byte change',
                'result': 'REJECTED',
                'message': 'upstream worktree bytes differ from the frozen '
                           'SDK',
            },
            {
                'mutation': 'restored tree',
                'result': 'PASS',
                'message': 'Frozen upstream committed tree, index and '
                           'worktree: PASS',
            },
        ],
    }
    F_DEFECT_COVERED = {
        'description':
            'A committed upstream change keeps the checkout clean, so a '
            'plain worktree/HEAD comparison accepts it. The merged verifier '
            'rejects it natively on Windows.',
        'native_rejected': True,
    }
    F_PRIOR_ATTEMPTS = {
        'not_receipts': True,
        'attempts': [
            'Pre-merge tree b5c8f528: full gate 171/173 with '
            'test_vc5_synthetic_ledger (#16) and _optimized (#17) at '
            'TIMEOUT 120.06 s, no assertion failure and no ERROR.',
            'Pre-merge tree b5c8f528: the ledger suite executed directly '
            'was 10/10 OK in 123.74 s, i.e. above the registered budget '
            'on that host.',
            'Forward merge 1836a426 of main e76f888 (the integrated #451 '
            'ledger cost-centre change) brought both entries to 81.96 s '
            'and 84.50 s, and the same serial gate then passed 173/173.',
        ],
    }
    F_NOT_CLAIMED = [
        'No conformance, pixel, GoPro, SMPTE VC-5, codec or performance '
        'result',
        'No macOS or native GPU execution; CUDA stays compile-only and was '
        'not run',
        'No PowerShell-specific defect found or fixed',
        'Hosted Actions checks for this documentation head are NOT_RUN, not '
        'green',
        'No merge, Ready transition or release',
    ]
    # Issue 303 synthetic-ledger cost-centre receipt (2026-12-09).
    L_BASE_HEAD = 'fdd118dffa08985eb0ce8c70dba370bc65eff780'
    L_CHANGE = {
        'file': 'tests/test_vc5_synthetic_ledger.py',
        'blob_sha1': 'eb2d7406af824b7614a13efdd1fc4d6e0ea286fb',
        'sha256':
            'f94ba781b6303638fd38647c83ad2cb168dafbf3d43f735d49d742f'
            '67c89a1fa',
        'bytes': 24899,
        'what':
            'test_negative_framing_tag_truncation_and_ambiguity emits the '
            'CLI ledger and packet once per run instead of once per case',
        'unchanged': [
            'registered TIMEOUT 120 for both ledger tests',
            'CTest names, count and listing',
            'all assertions and the three per-case inspector subprocesses',
            'the RED/GREEN causal controls and the strict deadline '
            'controls',
            'packet generator, ledger schema, inspector, docs, CI and '
            'upstream/',
        ],
    }
    L_DEFECT = {
        'test': 'test_vc5_synthetic_ledger',
        'symptom':
            'reaches the registered TIMEOUT 120 on a slow guest and is '
            'reported as a failure with no ledger defect behind it',
        'cause':
            'the negative-case loop re-emits a full ledger plus packet for '
            'each of its three cases, although all three inspect bytes from '
            'the same unchanged tree',
        'observed_on':
            'untouched origin/main fdd118dffa08985eb0ce8c70dba370bc65eff780, '
            'no other change in the tree',
    }
    L_HOST = {
        'os': 'Windows 11 Pro x86_64 QEMU guest, 16 logical CPUs',
        'python': '3.12.10',
        'toolchain': 'MSVC 19.44 / Visual Studio 17 2022',
        'cmake': '3.31.12',
        'ffmpeg': '9.0.2',
        'note':
            'slow guest storage makes interpreter and git startup dominate '
            'this suite; the same registrations pass on hosted runners',
    }
    L_MEASURED = {
        'negative_case_test_alone_seconds': {'before': 9.05, 'after': 3.72},
        'causal_guard_test_alone_seconds': {'before': 55.60, 'after': 22.23},
        'full_ledger_suite_seconds': {
            'before': {'normal': 133.32, 'optimized': 125.77},
            'after': {'normal': 85.53, 'optimized': 84.57},
        },
        'earlier_same_test_seconds': {'normal': 117.0, 'optimized': 121.0},
        'avoided_cli_emissions_per_run': 6,
        'avoided_cli_emissions_in_causal_guard': 42,
    }
    L_FULL_GATE = {
        'configure':
            'cmake -DHYPERCINE_BUILD_STANDALONE=ON '
            '-DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=OFF '
            '-DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_BUILD_TESTS=ON '
            '-DHYPERCINE_BUILD_BENCHMARKS=OFF '
            '-DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON',
        'ctest': 'ctest --test-dir <build> -C Release --output-on-failure',
        'ctest_parallel_jobs': 1,
        'registered_tests': 173,
        'passed_tests': 173,
        'failed_tests': 0,
        'skipped_tests': 0,
        'external_decode_required': True,
        'wall_seconds': 1786.03,
        'ledger_tests_seconds': {
            'test_vc5_synthetic_ledger': 83.88,
            'test_vc5_synthetic_ledger_optimized': 83.28,
        },
        'exit_code': 0,
    }
    L_NOT_CLAIMED = [
        'no conformance, pixel, GoPro or performance result',
        'no hosted CI receipt for this head',
        'no change to the registered budget, so a slower host can still '
        'reach it',
        'no qualification of the retained original-SDK compiler or corpus',
    ]

    @classmethod
    def check_repeatability(cls, documents):
        require = cls.require
        document = documents[cls.R]
        require(document['schema'] == 'hypercine/standalone-repeatability/v1',
                'repeatability schema drift')
        require(document['issue'] == cls.R_ISSUE,
                'repeatability issue drift')
        cls.require_hex(document['base_head'], 40, 'repeatability base drift')
        require(document['base_head'] == cls.R_BASE_HEAD,
                'repeatability base pin drift')
        require(document['base_head'] != cls.R_UNSAFE_HEAD,
                'repeatability base equals unsafe head')
        require(document['scope'] == cls.R_SCOPE,
                'repeatability scope drift')
        require(document['identical_pass_set'] is True,
                'repeatability pass set drift')
        require(document['defect'] == cls.R_DEFECT,
                'repeatability defect drift')
        require(document['fix'] == cls.R_FIX, 'repeatability fix drift')
        require(document['host'] == cls.R_HOST,
                'repeatability host drift')
        require(document['limits'] == cls.R_LIMITS,
                'repeatability limits drift')
        require(document['targeted_repeats'] == cls.R_TARGETED,
                'repeatability targeted repeats drift')
        runs = document['full_gate_runs']
        require(isinstance(runs, list) and len(runs) == 4,
                'repeatability full gate run count drift')
        require(runs == cls.R_FULL_GATE_RUNS,
                'repeatability full gate runs drift')
        cls.require_digest(
            runs, cls.R_RUNS_DIGEST, 'repeatability full gate runs digest '
            'drift')
        require([entry['run'] for entry in runs] == ['A', 'B', 'C', 'D'],
                'repeatability run letters drift')
        require([entry['ctest_parallel_jobs'] for entry in runs]
                == [1, 1, 2, 2],
                'repeatability run jobs drift')
        junit = [entry['junit_sha256'] for entry in runs]
        for digest in junit:
            cls.require_hex(digest, 64, 'repeatability junit digest format')
        require(len(set(junit)) == 4, 'repeatability junit digests drift')
        for entry in runs:
            cls.require_int(entry['registered_tests'], 158,
                            'repeatability registered tests drift')
            cls.require_int(entry['failed_tests'], 0,
                            'repeatability failed tests drift')
            cls.require_int(entry['skipped_tests'], 0,
                            'repeatability skipped tests drift')
            if entry['ctest_parallel_jobs'] == 1:
                require(round(entry['wall_seconds']
                              - entry['summed_test_seconds'], 2) == 0.8,
                        'repeatability serial overhead drift')
            else:
                require(round(2 * entry['wall_seconds']
                              - entry['summed_test_seconds'], 2) == 1.5,
                        'repeatability parallel overhead drift')

    @classmethod
    def check_packet_capture(cls, documents):
        require = cls.require
        document = documents[cls.M]
        require(document['schema'] == cls.M_SCHEMA,
                'packet capture schema drift')
        require(document['issue'] == cls.M_ISSUE,
                'packet capture issue drift')
        require(document['question'] == cls.M_QUESTION,
                'packet capture question drift')
        require(document['capture'] == cls.M_CAPTURE,
                'packet capture capture drift')
        require(document['compared'] == cls.M_COMPARED,
                'packet capture compared drift')
        require(document['container'] == cls.M_CONTAINER,
                'packet capture container drift')
        require(document['decoder'] == cls.M_DECODER,
                'packet capture decoder drift')
        require(document['interpretation'] == cls.M_INTERPRETATION,
                'packet capture interpretation drift')
        require(document['limits'] == cls.M_LIMITS,
                'packet capture limits drift')
        require(document['negatives'] == cls.M_NEGATIVES,
                'packet capture negatives drift')
        require(document['packet'] == cls.M_PACKET,
                'packet capture packet drift')
        require(document['stability'] == cls.M_STABILITY,
                'packet capture stability drift')
        capture = document['capture']
        cls.require_hex(capture['sha256'], 64,
                        'packet capture capture digest format')
        cls.require_hex(document['decoder']['binary_sha256'], 64,
                        'packet capture decoder binary format')
        cls.require_hex(document['packet']['sha256'], 64,
                        'packet capture packet digest format')
        planes = document['interpretation']['planes']
        cls.require_digest(
            planes, cls.M_PLANES_DIGEST, 'packet capture planes digest '
            'drift')
        require(len(planes) == 3, 'packet capture plane count drift')
        require([plane['plane'] for plane in planes] == ['y', 'u', 'v'],
                'packet capture plane names drift')
        offset = 0
        for plane in planes:
            cls.require_int(plane['offset_bytes'], offset,
                            'packet capture plane offset drift')
            cls.require_int(
                plane['byte_length'],
                2 * plane['width'] * plane['height'],
                'packet capture plane byte length drift')
            cls.require_int(
                plane['stride_bytes'], 2 * plane['width'],
                'packet capture plane stride drift')
            offset += plane['byte_length']
        cls.require_int(offset, capture['byte_length'],
                        'packet capture plane total drift')
        cls.require_int(capture['byte_length'],
                        2 * capture['samples'],
                        'packet capture capture bytes drift')
        container = document['container']
        cls.require_int(
            container['width'] * container['height'] * 2,
            capture['samples'], 'packet capture sample count drift')
        require(document['compared']['source']
                == 'docs/validation/metal-filmscan3-ffmpeg.json',
                'packet capture compared source drift')
        require(document['compared']['frame_index']
                == document['packet']['frame_index'] == 0,
                'packet capture frame index drift')
        require(capture['sha256']
                == document['compared']['macos_decoded_sha256']
                == document['stability']['digest'],
                'packet capture cross digest drift')
        require(document['packet']['sha256'] != capture['sha256'],
                'packet capture packet equals decode')
        require(document['compared']['match'] is True
                and document['stability']['identical'] is True,
                'packet capture match drift')
        cls.require_int(document['stability']['runs'],
                        len(document['stability']['variants']),
                        'packet capture stability runs drift')
        cls.require_int(document['stability']['distinct_digests'], 1,
                        'packet capture distinct digests drift')

    @classmethod
    def check_frozen_reference(cls, documents):
        require = cls.require
        cls.require_hex(cls.FROZEN_UPSTREAM_TREE, 40,
                        'frozen upstream tree pin missing')
        cls.require_hex(cls.FROZEN_UPSTREAM_BASELINE, 40,
                        'frozen upstream baseline pin missing')
        document = documents[cls.F]
        cls.require_int(document['schema_version'], 1,
                        'frozen reference schema version drift')
        cls.require_int(document['issue'], 363,
                        'frozen reference issue drift')
        require(document['license'] == cls.F_LICENSE,
                'frozen reference license drift')
        require(document['status'] == cls.F_STATUS,
                'frozen reference status drift')
        require(document['scope'] == cls.F_SCOPE,
                'frozen reference scope drift')
        binding = document['source_binding']
        require(isinstance(binding, dict) and tuple(sorted(binding)) == (
            'documentation_commit', 'main_at_test', 'merge_parents',
            'post_run_fingerprints_verified', 'scope', 'source_sha256',
            'tested_merge_commit', 'tested_tree'),
            'frozen reference source binding keys drift')
        for key, expected in (
                ('main_at_test', cls.F_MAIN_AT_TEST),
                ('tested_merge_commit', cls.F_TESTED_MERGE),
                ('tested_tree', cls.F_TESTED_TREE),
                ('documentation_commit', cls.F_DOCUMENTATION)):
            cls.require_hex(binding[key], 40,
                            'frozen reference binding format: ' + key)
            require(binding[key] == expected,
                    'frozen reference binding pin: ' + key)
        require(binding['merge_parents']
                == [cls.F_DOCUMENTATION, cls.F_MAIN_AT_TEST],
                'frozen reference merge parents drift')
        require(binding['scope'] == cls.F_SOURCE_SCOPE,
                'frozen reference binding scope drift')
        require(binding['post_run_fingerprints_verified'] is True,
                'frozen reference fingerprints drift')
        source_sha = binding['source_sha256']
        require(source_sha == cls.F_SOURCE_SHA256,
                'frozen reference source sha drift')
        cls.require_digest(
            source_sha, cls.F_SOURCE_DIGEST,
            'frozen reference source sha digest drift')
        for name, digest in source_sha.items():
            require(isinstance(name, str) and name
                    and chr(92) not in name and not name.startswith('/')
                    and '..' not in name,
                    'frozen reference source key drift')
            cls.require_hex(digest, 64,
                            'frozen reference source sha format: ' + name)
        upstream = document['upstream']
        require(isinstance(upstream, dict) and tuple(sorted(upstream)) == (
            'files', 'modified', 'observed_crlf_checkout_accepted',
            'original_commit', 'tree'),
            'frozen reference upstream keys drift')
        cls.require_hex(upstream['original_commit'], 40,
                        'frozen reference upstream commit format')
        cls.require_hex(upstream['tree'], 40,
                        'frozen reference upstream tree format')
        require(upstream['original_commit'] == cls.FROZEN_UPSTREAM_BASELINE,
                'frozen reference upstream commit pin drift')
        require(upstream['tree'] == cls.FROZEN_UPSTREAM_TREE,
                'frozen reference upstream tree pin drift')
        cls.require_int(upstream['files'], 222,
                        'frozen reference upstream files drift')
        require(upstream['modified'] is False,
                'frozen reference upstream modified drift')
        require(upstream['observed_crlf_checkout_accepted'] is True,
                'frozen reference crlf acceptance drift')
        require(document['environment'] == cls.F_ENVIRONMENT,
                'frozen reference environment drift')
        require(document['cmake_options'] == cls.F_CMAKE_OPTIONS,
                'frozen reference cmake options drift')
        validation = document['validation']
        require(isinstance(validation, dict) and tuple(sorted(validation)) == (
            'ctest_guard_entries', 'frozen_reference_verifier',
            'immutable_controls', 'ledger_entries',
            'platform_inherent_skips', 'routing_capability',
            'routing_model', 'standalone'),
            'frozen reference validation keys drift')
        cls.require_digest(
            validation, cls.F_VALIDATION_DIGEST,
            'frozen reference validation digest drift')
        require(validation['standalone'] == cls.F_STANDALONE,
                'frozen reference standalone drift')
        require(validation['ledger_entries'] == cls.F_LEDGER_ENTRIES,
                'frozen reference ledger entries drift')
        require(validation['ctest_guard_entries']
                == cls.F_CTEST_GUARD_ENTRIES,
                'frozen reference ctest guard entries drift')
        verifier = validation['frozen_reference_verifier']
        require(isinstance(verifier, dict) and tuple(sorted(verifier))
                == ('result', 'tree', 'wall_seconds'),
                'frozen reference verifier keys drift')
        require(verifier['result'] == 'PASS',
                'frozen reference verifier result drift')
        cls.require_hex(verifier['tree'], 40,
                        'frozen reference verifier tree format')
        require(verifier['tree'] == cls.FROZEN_UPSTREAM_TREE,
                'frozen reference verifier tree pin drift')
        require(verifier['tree'] == upstream['tree'],
                'frozen reference verifier tree mismatch')
        require(verifier['wall_seconds'] == 10.0
                and not isinstance(verifier['wall_seconds'], bool),
                'frozen reference verifier seconds drift')
        require(validation['immutable_controls']
                == cls.F_IMMUTABLE_CONTROLS,
                'frozen reference immutable controls drift')
        require(validation['platform_inherent_skips'] == cls.F_SKIPS,
                'frozen reference platform skips drift')
        require(validation['routing_model'] == cls.F_ROUTING_MODEL,
                'frozen reference routing model drift')
        require(validation['routing_capability']
                == cls.F_ROUTING_CAPABILITY,
                'frozen reference routing capability drift')
        require(document['native_negative_controls']
                == cls.F_NATIVE_CONTROLS,
                'frozen reference native negative controls drift')
        results = document['native_negative_controls']['results']
        require([entry['result'] for entry in results]
                == ['REJECTED'] * 5 + ['PASS'],
                'frozen reference native control outcomes drift')
        require(document['defect_covered'] == cls.F_DEFECT_COVERED,
                'frozen reference defect covered drift')
        require(document['prior_attempts'] == cls.F_PRIOR_ATTEMPTS,
                'frozen reference prior attempts drift')
        require(document['not_claimed'] == cls.F_NOT_CLAIMED,
                'frozen reference not claimed drift')
        attempts = document['prior_attempts']['attempts']
        require(document['source_binding']['tested_merge_commit'][:8]
                == '1836a426'
                and 'Forward merge 1836a426 of main e76f888'
                in attempts[2],
                'frozen reference forward merge pin drift')
        require(document['source_binding']['main_at_test'][:7]
                == 'e76f888'
                and 'main e76f888' in attempts[2],
                'frozen reference main pin drift')
        require(document['source_binding']['merge_parents'][0]
                == document['source_binding']['documentation_commit']
                and document['source_binding']['merge_parents'][1]
                == document['source_binding']['main_at_test'],
                'frozen reference merge parents pins drift')

    @classmethod
    def check_ledger_cost_centre(cls, documents):
        require = cls.require
        document = documents[cls.L]
        cls.require_int(document['issue'], 303, 'ledger cost issue drift')
        cls.require_hex(document['base_head'], 40, 'ledger cost base format')
        require(document['base_head'] == cls.L_BASE_HEAD,
                'ledger cost base pin drift')
        require(document['change'] == cls.L_CHANGE,
                'ledger cost change drift')
        require(document['defect'] == cls.L_DEFECT,
                'ledger cost defect drift')
        require(document['host'] == cls.L_HOST, 'ledger cost host drift')
        require(document['measured'] == cls.L_MEASURED,
                'ledger cost measured drift')
        require(document['full_gate'] == cls.L_FULL_GATE,
                'ledger cost full gate drift')
        require(document['not_claimed'] == cls.L_NOT_CLAIMED,
                'ledger cost not claimed drift')
        change = document['change']
        cls.require_hex(change['blob_sha1'], 40,
                        'ledger cost blob sha1 format')
        cls.require_hex(change['sha256'], 64,
                        'ledger cost sha256 format')
        cls.require_int(change['bytes'], 24899, 'ledger cost change bytes')
        require(document['defect']['test']
                == 'test_vc5_synthetic_ledger'
                and change['file'] == 'tests/test_vc5_synthetic_ledger.py',
                'ledger cost test file drift')
        measured = document['measured']
        for key in ('negative_case_test_alone_seconds',
                    'causal_guard_test_alone_seconds'):
            pair = measured[key]
            require(isinstance(pair, dict) and set(pair) == {'before', 'after'},
                    'ledger cost measured pair keys: ' + key)
        require(set(measured['earlier_same_test_seconds'])
                == {'normal', 'optimized'},
                'ledger cost earlier suite keys drift')
        for key in ('normal', 'optimized'):
            require(measured['full_ledger_suite_seconds']['before'][key]
                    > measured['full_ledger_suite_seconds']['after'][key],
                    'ledger cost suite improvement drift: ' + key)
            require(measured['earlier_same_test_seconds'][key]
                    > measured['full_ledger_suite_seconds']['after'][key],
                    'ledger cost earlier suite drift: ' + key)
        require(measured['negative_case_test_alone_seconds']['before']
                > measured['negative_case_test_alone_seconds']['after']
                and measured['causal_guard_test_alone_seconds']['before']
                > measured['causal_guard_test_alone_seconds']['after'],
                'ledger cost alone improvement drift')
        gate = document['full_gate']
        cls.require_int(gate['registered_tests'], 173,
                        'ledger cost registered tests drift')
        cls.require_int(gate['passed_tests'], 173,
                        'ledger cost passed tests drift')
        cls.require_int(gate['failed_tests'], 0,
                        'ledger cost failed tests drift')
        cls.require_int(gate['skipped_tests'], 0,
                        'ledger cost skipped tests drift')
        cls.require_int(gate['ctest_parallel_jobs'], 1,
                        'ledger cost jobs drift')
        cls.require_int(gate['exit_code'], 0,
                        'ledger cost exit code drift')
        require(gate['external_decode_required'] is True,
                'ledger cost external decode drift')
        require(gate['wall_seconds'] > max(
            gate['ledger_tests_seconds'].values()),
            'ledger cost wall seconds drift')

    @classmethod
    def check_cross_references(cls, documents):
        require = cls.require
        repeatability = documents[cls.R]
        packet = documents[cls.M]
        frozen = documents[cls.F]
        ledger = documents[cls.L]
        require(repeatability['defect']['test']
                == repeatability['targeted_repeats']['test'],
                'repeatability test name drift')
        require(repeatability['fix']['previous_unsafe_head']
                == repeatability['targeted_repeats']['previous_head'],
                'repeatability previous head drift')
        require(repeatability['targeted_repeats']['consecutive_passes_in_one_tree']
                == 3, 'repeatability consecutive passes drift')
        require(packet['capture']['samples'] == 4147200
                and sum(plane['byte_length']
                        for plane in packet['interpretation']['planes'])
                == packet['capture']['byte_length'],
                'packet capture plane sum drift')
        require(packet['stability']['variants']
                == ['default', 'single-thread', 'four-thread',
                    'single-filter-thread'],
                'packet capture variants drift')
        require(packet['negatives']['changed_capture']['max_error'] == 1
                and packet['negatives']['changed_capture']['mismatches'] == 1
                and packet['negatives']['changed_capture']['detected'] is True
                and packet['negatives']['forged_metrics']['rejected'] is True,
                'packet capture negative controls drift')
        require(frozen['validation']['standalone']['registered']
                == frozen['validation']['standalone']['passed'] == 173
                and ledger['full_gate']['registered_tests']
                == ledger['full_gate']['passed_tests'] == 173,
                'frozen and ledger full gate counts drift')
        require(set(frozen['validation']['ledger_entries'])
                == set(ledger['full_gate']['ledger_tests_seconds']),
                'frozen and ledger ledger test names drift')
        require(frozen['source_binding']['source_sha256'] is not None
                and 'ci/check_upstream_immutable.py'
                in frozen['source_binding']['source_sha256'],
                'frozen source binding verifier drift')
        require(frozen['validation']['frozen_reference_verifier']['tree']
                == frozen['upstream']['tree'],
                'frozen verifier tree drift')
        require(frozen['prior_attempts']['attempts'][2].find(
            'Forward merge 1836a426 of main e76f888') >= 0,
                'frozen prior attempt merge pin drift')
        require(ledger['full_gate']['ledger_tests_seconds'][
            'test_vc5_synthetic_ledger'] > 0
                and ledger['full_gate']['ledger_tests_seconds'][
            'test_vc5_synthetic_ledger_optimized'] > 0,
                'ledger test seconds drift')

    @classmethod
    def check_structure(cls, root, documents):
        require = cls.require
        require(tuple(sorted(documents)) == tuple(sorted(cls.FILES)),
                'document set drift')
        for relative in cls.FILES:
            document = documents[relative]
            require(isinstance(document, dict),
                    'JSON object drift: ' + relative)
            require(tuple(sorted(document)) == cls.JSON_KEYS[relative],
                    'top-level key drift: ' + relative)
        cls.check_repeatability(documents)
        cls.check_packet_capture(documents)
        cls.check_frozen_reference(documents)
        cls.check_ledger_cost_centre(documents)
        cls.check_cross_references(documents)
        return documents

    STRUCTURE_MUTATIONS = [
        ('r', ('schema',), 'other'),
        ('r', ('issue',), 'other'),
        ('r', ('base_head',), '0' * 40),
        ('r', ('scope',), 'other'),
        ('r', ('identical_pass_set',), False),
        ('r', ('defect', 'cause'), 'other'),
        ('r', ('defect', 'first_execution'), '157/158 PASS'),
        ('r', ('defect', 'observed_on'), 'other'),
        ('r', ('defect', 'second_execution_same_tree'), 'other'),
        ('r', ('defect', 'test'), 'other'),
        ('r', ('defect',), 'POP'),
        ('r', ('fix', 'strategy'), 'other'),
        ('r', ('fix', 'oracle_source'), 'other'),
        ('r', ('fix', 'ctest_entry'), 'other'),
        ('r', ('fix', 'negative_controls'), 'other'),
        ('r', ('fix', 'previously_claimed_report_key_ownership'),
         'ACCEPTED'),
        ('r', ('fix', 'previous_unsafe_head'), '0' * 40),
        ('r', ('fix', 'candidate_status'), 'other'),
        ('r', ('fix',), 'POP'),
        ('r', ('host', 'architecture'), 'arm64'),
        ('r', ('host', 'cmake'), 'other'),
        ('r', ('host', 'compiler'), 'other'),
        ('r', ('host', 'ffmpeg'), 'other'),
        ('r', ('host', 'logical_cpus'), 47),
        ('r', ('host', 'ninja'), 'other'),
        ('r', ('host', 'os'), 'other'),
        ('r', ('host', 'python'), 'other'),
        ('r', ('host',), 'POP'),
        ('r', ('limits',), 'FLIP'),
        ('r', ('limits', 0), 'other'),
        ('r', ('limits', 4), 'other'),
        ('r', ('targeted_repeats', 'consecutive_passes_in_one_tree'), 2),
        ('r', ('targeted_repeats', 'foreign_entry_negative_control'),
         'other'),
        ('r', ('targeted_repeats', 'test'), 'other'),
        ('r', ('targeted_repeats', 'previous_head'), '0' * 40),
        ('r', ('targeted_repeats', 'current_candidate_status'), 'other'),
        ('r', ('targeted_repeats',), 'POP'),
        ('r', ('full_gate_runs',), 'FLIP'),
        ('r', ('full_gate_runs', 0, 'ctest_parallel_jobs'), 2),
        ('r', ('full_gate_runs', 0, 'failed_tests'), 1),
        ('r', ('full_gate_runs', 0, 'junit_sha256'), '0' * 64),
        ('r', ('full_gate_runs', 0, 'registered_tests'), 157),
        ('r', ('full_gate_runs', 0, 'run'), 'E'),
        ('r', ('full_gate_runs', 0, 'skipped_tests'), 1),
        ('r', ('full_gate_runs', 0, 'summed_test_seconds'), 463.7),
        ('r', ('full_gate_runs', 0, 'wall_seconds'), 464.5),
        ('r', ('full_gate_runs', 2, 'ctest_parallel_jobs'), 1),
        ('r', ('full_gate_runs', 0), 'POP'),
        ('m', ('schema',), 'other'),
        ('m', ('issue',), '#380'),
        ('m', ('question',), 'other'),
        ('m', ('capture', 'bit_depth'), 8),
        ('m', ('capture', 'byte_length'), 8294399),
        ('m', ('capture', 'pixel_format'), 'yuv420p'),
        ('m', ('capture', 'samples'), 4147199),
        ('m', ('capture', 'sha256'), '0' * 64),
        ('m', ('capture',), 'POP'),
        ('m', ('compared', 'against'), 'other'),
        ('m', ('compared', 'frame_index'), 1),
        ('m', ('compared', 'macos_decoded_sha256'), '0' * 64),
        ('m', ('compared', 'match'), False),
        ('m', ('compared', 'source'), 'other'),
        ('m', ('compared',), 'POP'),
        ('m', ('container', 'codec'), 'other'),
        ('m', ('container', 'height'), 2160),
        ('m', ('container', 'kind'), 'other'),
        ('m', ('container', 'pixel_format'), 'yuv420p'),
        ('m', ('container', 'width'), 3840),
        ('m', ('container',), 'POP'),
        ('m', ('decoder', 'binary_sha256'), '0' * 64),
        ('m', ('decoder', 'host'), 'other'),
        ('m', ('decoder', 'id'), 'other'),
        ('m', ('decoder', 'version'), 'other'),
        ('m', ('decoder',), 'POP'),
        ('m', ('interpretation', 'chroma_siting'), 'other'),
        ('m', ('interpretation', 'planes'), 'FLIP'),
        ('m', ('interpretation', 'planes', 0, 'byte_length'), 4147199),
        ('m', ('interpretation', 'planes', 0, 'offset_bytes'), 1),
        ('m', ('interpretation', 'planes', 0, 'stride_bytes'), 1920),
        ('m', ('interpretation', 'planes', 0, 'width'), 960),
        ('m', ('interpretation', 'planes', 1, 'plane'), 'v'),
        ('m', ('interpretation', 'planes', 1, 'height'), 540),
        ('m', ('interpretation', 'planes', 1), 'POP'),
        ('m', ('interpretation', 'range'), 'other'),
        ('m', ('interpretation', 'sample_domain'), 'other'),
        ('m', ('interpretation', 'storage'), 'other'),
        ('m', ('interpretation',), 'POP'),
        ('m', ('limits',), 'FLIP'),
        ('m', ('limits', 0), 'other'),
        ('m', ('limits', 2), 'other'),
        ('m', ('negatives', 'changed_capture', 'applied'), 'other'),
        ('m', ('negatives', 'changed_capture', 'detected'), False),
        ('m', ('negatives', 'changed_capture', 'max_error'), 2),
        ('m', ('negatives', 'changed_capture', 'mismatches'), 2),
        ('m', ('negatives', 'changed_capture'), 'POP'),
        ('m', ('negatives', 'forged_metrics', 'claim'), 'other'),
        ('m', ('negatives', 'forged_metrics', 'rejected'), False),
        ('m', ('negatives',), 'POP'),
        ('m', ('packet', 'artifact'), 'other'),
        ('m', ('packet', 'byte_length'), 185649),
        ('m', ('packet', 'frame_index'), 1),
        ('m', ('packet', 'producer'), 'other'),
        ('m', ('packet', 'sha256'), '0' * 64),
        ('m', ('packet',), 'POP'),
        ('m', ('stability', 'digest'), '0' * 64),
        ('m', ('stability', 'distinct_digests'), 2),
        ('m', ('stability', 'identical'), False),
        ('m', ('stability', 'runs'), 3),
        ('m', ('stability', 'variants'), 'FLIP'),
        ('m', ('stability', 'variants', 0), 'other'),
        ('m', ('stability',), 'POP'),
        ('f', ('schema_version',), 2),
        ('f', ('issue',), 364),
        ('f', ('license',), 'MIT'),
        ('f', ('status',), 'other'),
        ('f', ('scope',), 'other'),
        ('f', ('source_binding', 'main_at_test'), '0' * 40),
        ('f', ('source_binding', 'tested_merge_commit'), '0' * 40),
        ('f', ('source_binding', 'tested_tree'), '0' * 40),
        ('f', ('source_binding', 'documentation_commit'), '0' * 40),
        ('f', ('source_binding', 'merge_parents'), 'FLIP'),
        ('f', ('source_binding', 'merge_parents', 1), '0' * 40),
        ('f', ('source_binding', 'scope'), 'other'),
        ('f', ('source_binding', 'post_run_fingerprints_verified'), False),
        ('f', ('source_binding', 'source_sha256', 'CMakeLists.txt'),
         '0' * 64),
        ('f', ('source_binding', 'source_sha256', 'ci/run_standalone.py'),
         '0' * 64),
        ('f', ('source_binding', 'source_sha256'), 'POP'),
        ('f', ('source_binding',), 'POP'),
        ('f', ('upstream', 'original_commit'), '0' * 40),
        ('f', ('upstream', 'tree'), '0' * 40),
        ('f', ('upstream', 'files'), 221),
        ('f', ('upstream', 'modified'), True),
        ('f', ('upstream', 'observed_crlf_checkout_accepted'), False),
        ('f', ('upstream',), 'POP'),
        ('f', ('environment', 'system'), 'Linux'),
        ('f', ('environment', 'architecture'), 'x86_64'),
        ('f', ('environment', 'os_version'), 'other'),
        ('f', ('environment', 'logical_cpus'), 15),
        ('f', ('environment', 'compiler'), 'other'),
        ('f', ('environment', 'generator'), 'other'),
        ('f', ('environment', 'build_type'), 'Debug'),
        ('f', ('environment', 'cmake_ctest'), 'other'),
        ('f', ('environment', 'python'), '3.12.9'),
        ('f', ('environment', 'git'), 'other'),
        ('f', ('environment', 'ffmpeg'), 'other'),
        ('f', ('environment',), 'POP'),
        ('f', ('cmake_options', 'HYPERCINE_BUILD_STANDALONE'), 'OFF'),
        ('f', ('cmake_options', 'HYPERCINE_BUILD_UPSTREAM'), 'ON'),
        ('f', ('cmake_options', 'HYPERCINE_ENABLE_CUDA'), 'ON'),
        ('f', ('cmake_options', 'HYPERCINE_ENABLE_METAL'), 'ON'),
        ('f', ('cmake_options', 'HYPERCINE_BUILD_TESTS'), 'OFF'),
        ('f', ('cmake_options', 'HYPERCINE_BUILD_BENCHMARKS'), 'ON'),
        ('f', ('cmake_options', 'HYPERCINE_REQUIRE_EXTERNAL_DECODE'),
         'OFF'),
        ('f', ('cmake_options',), 'POP'),
        ('f', ('validation', 'standalone', 'registered'), 174),
        ('f', ('validation', 'standalone', 'passed'), 172),
        ('f', ('validation', 'standalone', 'failed'), 1),
        ('f', ('validation', 'standalone', 'errors'), 1),
        ('f', ('validation', 'standalone', 'skipped'), 1),
        ('f', ('validation', 'standalone', 'seconds'), 1822.93),
        ('f', ('validation', 'standalone', 'gate_green'), False),
        ('f', ('validation', 'standalone', 'serial'), False),
        ('f', ('validation', 'standalone'), 'POP'),
        ('f', ('validation', 'ledger_entries',
               'test_vc5_synthetic_ledger', 'number'), 17),
        ('f', ('validation', 'ledger_entries',
               'test_vc5_synthetic_ledger', 'result'), 'FAIL'),
        ('f', ('validation', 'ledger_entries',
               'test_vc5_synthetic_ledger', 'seconds'), 81.95),
        ('f', ('validation', 'ledger_entries'), 'POP'),
        ('f', ('validation', 'ctest_guard_entries', 'upstream_immutable',
               'number'), 28),
        ('f', ('validation', 'ctest_guard_entries',
               'upstream_immutable_guardrails', 'result'), 'FAIL'),
        ('f', ('validation', 'ctest_guard_entries'), 'POP'),
        ('f', ('validation', 'frozen_reference_verifier', 'result'),
         'FAIL'),
        ('f', ('validation', 'frozen_reference_verifier', 'tree'),
         '0' * 40),
        ('f', ('validation', 'frozen_reference_verifier', 'wall_seconds'),
         9.0),
        ('f', ('validation', 'frozen_reference_verifier'), 'POP'),
        ('f', ('validation', 'immutable_controls', 'tests'), 26),
        ('f', ('validation', 'immutable_controls', 'passed'), 24),
        ('f', ('validation', 'immutable_controls', 'skipped'), 3),
        ('f', ('validation', 'immutable_controls', 'seconds'), 76.3),
        ('f', ('validation', 'immutable_controls',
               'python_optimized_passed'), 24),
        ('f', ('validation', 'immutable_controls',
               'python_optimized_skipped'), 3),
        ('f', ('validation', 'immutable_controls',
               'python_optimized_seconds'), 78.1),
        ('f', ('validation', 'immutable_controls'), 'POP'),
        ('f', ('validation', 'platform_inherent_skips'), 'FLIP'),
        ('f', ('validation', 'platform_inherent_skips', 0, 'test'),
         'other'),
        ('f', ('validation', 'platform_inherent_skips', 0, 'reason'),
         'other'),
        ('f', ('validation', 'platform_inherent_skips', 0, 'counted_as'),
         'PASS'),
        ('f', ('validation', 'platform_inherent_skips', 0), 'POP'),
        ('f', ('validation', 'routing_model', 'workflows'), 6),
        ('f', ('validation', 'routing_model', 'events'), 7),
        ('f', ('validation', 'routing_model', 'job_instances'), 65),
        ('f', ('validation', 'routing_model', 'rules'), 14),
        ('f', ('validation', 'routing_model', 'seconds'), 1.1),
        ('f', ('validation', 'routing_model'), 'POP'),
        ('f', ('validation', 'routing_capability', 'tests'), 62),
        ('f', ('validation', 'routing_capability', 'passed'), 62),
        ('f', ('validation', 'routing_capability', 'seconds'), 2.1),
        ('f', ('validation', 'routing_capability',
               'python_optimized_passed'), 62),
        ('f', ('validation', 'routing_capability'), 'POP'),
        ('f', ('validation',), 'POP'),
        ('f', ('native_negative_controls', 'disposable_shared_clone'),
         False),
        ('f', ('native_negative_controls', 'real_repository_modified'),
         True),
        ('f', ('native_negative_controls', 'results'), 'FLIP'),
        ('f', ('native_negative_controls', 'results', 0, 'mutation'),
         'other'),
        ('f', ('native_negative_controls', 'results', 0, 'result'), 'PASS'),
        ('f', ('native_negative_controls', 'results', 0, 'message'),
         'other'),
        ('f', ('native_negative_controls', 'results', 5, 'result'),
         'REJECTED'),
        ('f', ('native_negative_controls', 'results', 0), 'POP'),
        ('f', ('native_negative_controls',), 'POP'),
        ('f', ('defect_covered', 'description'), 'other'),
        ('f', ('defect_covered', 'native_rejected'), False),
        ('f', ('defect_covered',), 'POP'),
        ('f', ('prior_attempts', 'not_receipts'), False),
        ('f', ('prior_attempts', 'attempts'), 'FLIP'),
        ('f', ('prior_attempts', 'attempts', 0), 'other'),
        ('f', ('prior_attempts',), 'POP'),
        ('f', ('not_claimed',), 'FLIP'),
        ('f', ('not_claimed', 0), 'other'),
        ('f', ('not_claimed', 4), 'other'),
        ('l', ('issue',), 364),
        ('l', ('base_head',), '0' * 40),
        ('l', ('change', 'file'), 'other'),
        ('l', ('change', 'blob_sha1'), '0' * 40),
        ('l', ('change', 'sha256'), '0' * 64),
        ('l', ('change', 'bytes'), 24898),
        ('l', ('change', 'what'), 'other'),
        ('l', ('change', 'unchanged'), 'FLIP'),
        ('l', ('change', 'unchanged', 0), 'other'),
        ('l', ('change',), 'POP'),
        ('l', ('defect', 'test'), 'other'),
        ('l', ('defect', 'symptom'), 'other'),
        ('l', ('defect', 'cause'), 'other'),
        ('l', ('defect', 'observed_on'), 'other'),
        ('l', ('defect',), 'POP'),
        ('l', ('host', 'os'), 'other'),
        ('l', ('host', 'python'), 'other'),
        ('l', ('host', 'toolchain'), 'other'),
        ('l', ('host', 'cmake'), 'other'),
        ('l', ('host', 'ffmpeg'), 'other'),
        ('l', ('host', 'note'), 'other'),
        ('l', ('host',), 'POP'),
        ('l', ('measured', 'negative_case_test_alone_seconds', 'before'),
         9.04),
        ('l', ('measured', 'negative_case_test_alone_seconds', 'after'),
         3.73),
        ('l', ('measured', 'causal_guard_test_alone_seconds', 'before'),
         55.59),
        ('l', ('measured', 'causal_guard_test_alone_seconds', 'after'),
         22.24),
        ('l', ('measured', 'full_ledger_suite_seconds', 'before',
               'normal'), 133.33),
        ('l', ('measured', 'full_ledger_suite_seconds', 'before',
               'optimized'), 125.76),
        ('l', ('measured', 'full_ledger_suite_seconds', 'after',
               'normal'), 85.54),
        ('l', ('measured', 'full_ledger_suite_seconds', 'after',
               'optimized'), 84.56),
        ('l', ('measured', 'full_ledger_suite_seconds'), 'POP'),
        ('l', ('measured', 'earlier_same_test_seconds', 'normal'), 117.1),
        ('l', ('measured', 'earlier_same_test_seconds', 'optimized'),
         121.1),
        ('l', ('measured', 'earlier_same_test_seconds'), 'POP'),
        ('l', ('measured', 'avoided_cli_emissions_per_run'), 5),
        ('l', ('measured', 'avoided_cli_emissions_in_causal_guard'), 41),
        ('l', ('measured',), 'POP'),
        ('l', ('full_gate', 'configure'), 'other'),
        ('l', ('full_gate', 'ctest'), 'other'),
        ('l', ('full_gate', 'ctest_parallel_jobs'), 2),
        ('l', ('full_gate', 'registered_tests'), 174),
        ('l', ('full_gate', 'passed_tests'), 172),
        ('l', ('full_gate', 'failed_tests'), 1),
        ('l', ('full_gate', 'skipped_tests'), 1),
        ('l', ('full_gate', 'external_decode_required'), False),
        ('l', ('full_gate', 'wall_seconds'), 1786.04),
        ('l', ('full_gate', 'ledger_tests_seconds',
               'test_vc5_synthetic_ledger'), 83.87),
        ('l', ('full_gate', 'ledger_tests_seconds',
               'test_vc5_synthetic_ledger_optimized'), 83.29),
        ('l', ('full_gate', 'ledger_tests_seconds'), 'POP'),
        ('l', ('full_gate', 'exit_code'), 1),
        ('l', ('full_gate',), 'POP'),
        ('l', ('not_claimed',), 'FLIP'),
        ('l', ('not_claimed', 0), 'other'),
        ('l', ('not_claimed', 3), 'other'),
    ]

    def test_four_november_december_json_files_match_pinned_content(self):
        documents = self.load_documents(self.root)
        self.assertEqual(len(documents), 4)
        self.assertEqual(tuple(sorted(documents)),
                         tuple(sorted(self.FILES)))
        for relative in sorted(documents):
            self.assertEqual(
                tuple(sorted(documents[relative])),
                self.JSON_KEYS[relative])
            self.assertTrue(relative.startswith('docs/validation/'))
        rules = RequiredCommandDocsAttributeBindingTests
        for relative in sorted(self.FILES):
            with self.subTest(attribute=relative):
                self.assertEqual(
                    rules.docs_attribute_state(
                        relative, rules.DOCS_RULES, rules.EVIDENCE_RULES),
                    'unspecified')

    def test_november_december_receipts_cross_references_and_pins_are_consistent(self):
        documents = self.load_documents(self.root)
        self.check_structure(self.root, documents)

    def test_november_december_receipt_content_and_pin_drift_is_refused(self):
        documents = self.load_documents(self.root)
        cases = []

        def expect_value_error(description, callback):
            def run():
                with self.assertRaises(ValueError) as caught:
                    callback()
                message = str(caught.exception)
                self.assertTrue(message.startswith(self.PREFIX + ' '))
                self.assertNotIn(str(self.root), message)
                self.assertNotIn('C:' + chr(92), message)
            cases.append((description, run))

        with tempfile.TemporaryDirectory() as tmp:
            missing_root = Path(tmp)
            for relative in sorted(self.FILES):
                byte_length, digest, line_count = self.FILES[relative]
                data = self.check_content_file(self.root, relative)
                expect_value_error(
                    'missing ' + relative,
                    lambda relative=relative: self.check_content_file(
                        missing_root, relative))
                cases_for = (
                    ('empty', b'',
                     (0, hashlib.sha256(b'').hexdigest(), line_count)),
                    ('lfs', self.LFS_PREFIX + b'x\n',
                     (byte_length, digest, line_count)),
                    ('size', data + b'x',
                     (byte_length, digest, line_count)),
                    ('digest', bytes([data[0] ^ 1]) + data[1:],
                     (byte_length, digest, line_count)),
                )
                for label, raw, (size, sha, lines) in cases_for:
                    expect_value_error(
                        label + ' ' + relative,
                        lambda relative=relative, raw=raw, size=size,
                               sha=sha, lines=lines:
                            self.check_file_bytes(
                                relative, raw, size, sha, lines))
                first_newline = data.find(b'\n')
                without_line = data[first_newline + 1:]
                expect_value_error(
                    'line count ' + relative,
                    lambda relative=relative, raw=without_line:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                without_newline = data[:-1]
                expect_value_error(
                    'final newline ' + relative,
                    lambda relative=relative, raw=without_newline:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                expect_value_error(
                    'lone cr ' + relative,
                    lambda relative=relative, data=data:
                        self.check_file_bytes(
                            relative, data.replace(b'\n', b'\r', 1),
                            byte_length, digest, line_count))

        for relative in sorted(self.FILES):
            expect_value_error(
                'json syntax ' + relative,
                lambda relative=relative: self.load_json(
                    relative, 'not json'))
            expect_value_error(
                'json duplicate key ' + relative,
                lambda relative=relative: self.load_json(
                    relative, '{"x": 1, "x": 2}'))

        for index, (alias, path, value) in enumerate(
                self.STRUCTURE_MUTATIONS):
            def mutate(alias=alias, path=path, value=value):
                docs = copy.deepcopy(documents)
                self.apply_doc_mutation(docs, alias, path, value)
                self.check_structure(self.root, docs)
            expect_value_error(
                'structure %d %s %r' % (index, alias, path), mutate)

        self.assertEqual(len(cases), 40 + len(self.STRUCTURE_MUTATIONS))
        for description, run in cases:
            with self.subTest(description=description):
                run()

class RequiredCommandGop2Issue189ReceiptTests(_Vc5ContentBase, unittest.TestCase):
    FILES = {
        'docs/validation/gop2_issue189_verifier_revision_2026-10-19.json': (
            2328,
            'c5673fab49f6ec5cb4baef40bed5005d36669bbf17c72955da7f3526f6914fae',
            68),
        'docs/validation/gop2_issue189_phaseb_tools_2026-10-19.json': (
            2434,
            'f4a5813a5647ce397d982bc067a98bf5c4c344fb1b1923bfcd009facbb4f077a',
            80),
        'docs/validation/gop2_issue189_phaseb_handoff_2026-10-19.json': (
            2762,
            '3ba897999911702ea2427b054cc5007356dcdf2fac736ade1130e4a0939ad4f4',
            75),
        'docs/validation/gop2_issue189_handoff_2026-10-19.json': (
            4491,
            '6aace6620de174f5011e5b17663dbf0f948d0f37c428c5da40b93d63941626df',
            139),
        'docs/validation/gop2_issue189_windows_length_binding_review_2026-10-20.json': (
            2923,
            '835b1b9239d37fee77c9033ce0c655e36c31239ec82ffb8e60bb5a6ceb2e3d9d',
            82),
        'docs/validation/gop2_issue189_windows_readonly_review_2026-10-19.json': (
            3501,
            '2432811b6c9e76bf01b00ea1af3e1dd9f1aa6b656eb6ca5a9b9dd96d3b269939',
            100),
    }
    TOTAL_BYTES = 18439
    TOTAL_LINES = 544
    V = 'docs/validation/gop2_issue189_verifier_revision_2026-10-19.json'
    T = 'docs/validation/gop2_issue189_phaseb_tools_2026-10-19.json'
    B = 'docs/validation/gop2_issue189_phaseb_handoff_2026-10-19.json'
    H = 'docs/validation/gop2_issue189_handoff_2026-10-19.json'
    L = ('docs/validation/'
         'gop2_issue189_windows_length_binding_review_2026-10-20.json')
    R = ('docs/validation/'
         'gop2_issue189_windows_readonly_review_2026-10-19.json')
    DOC_ALIASES = {'v': V, 't': T, 'b': B, 'h': H, 'l': L, 'r': R}
    JSON_KEYS = {
        V: ('actual_phase_a_file_comparisons_verified',
            'actual_phase_b_file_comparisons_verified',
            'artifacts_regenerated',
            'full_windows_standalone_external_suite_rerun',
            'independent_child_sha', 'license', 'method_counts',
            'native_cpu_ctest', 'reason', 'schema',
            'sdk_free_gop2_contract_ctest', 'sources'),
        B: ('candidate_bytes', 'candidate_files', 'corpus_relative_id',
            'cpu_ctest', 'date', 'destination_readback',
            'full_cuda_suite_rerun', 'geometries', 'issue', 'license',
            'new_comparisons', 'new_mismatches', 'original_bytes',
            'original_files', 'original_stage_binaries',
            'phase_a_224_comparisons_rerun', 'phase_a_originals_modified',
            'private_binding', 'reference_result', 'reference_status',
            'release_gate', 'remaining_owner_action', 'schema',
            'upstream_modified'),
        H: ('corpus_binding', 'corpus_relative_id', 'date', 'issue',
            'license', 'original_sdk_revision',
            'raw_original_artifacts', 'raw_original_byte_length',
            'raw_original_files_including_sidecars', 'references',
            'release_gate', 'schema', 'sdk_upstream_tree',
            'tool_index', 'validation'),
        L: ('archived_tool_and_observer_scope', 'corpus_modified', 'date',
            'exact_parent_length_rejections',
            'external_decode_limitation',
            'full_sdk_free_external_decode_rerun', 'geometries',
            'historical_verifier', 'historical_windows_review',
            'length_binding_fix', 'license',
            'native_sdk_or_cuda_replayed', 'native_windows_cpu_ctest',
            'new_corpus_copy', 'optimized_python_methods',
            'persistent_corpus_reread', 'promotion_gate', 'schema',
            'scoped_reference_review', 'snapshot_rehash',
            'snapshot_reused', 'validator_sources'),
        R: ('archived_tools_rehashed', 'candidate_sha', 'corpus_modified',
            'date', 'encoder_executed',
            'exact_parent_representation_rejections',
            'external_decode_limitation',
            'full_sdk_free_external_decode_rerun', 'geometries', 'issue',
            'length_binding_followup', 'license',
            'native_candidate_replayed', 'native_observer_replayed',
            'native_windows_cpu_ctest', 'observer_patch_reproduction',
            'optimized_python_methods', 'promotion_gate',
            'reference_parent', 'representation_fix', 'review_scope',
            'schema', 'scope_condition', 'scoped_reference_review',
            'sdk_free_gop2_ctest', 'sdk_revision',
            'snapshot_readback', 'validator_sources',
            'verifier_integration'),
    }
    TOOL_KEYS = ('byte_length', 'id', 'license', 'sha256')
    PREFIX = 'GOP2 issue 189 receipts content'
    DOC_DIGESTS = {
        V: '7023350d20d875137372aa52492cf40d66ed9c98da2c6a5668d43b45c96f05b3',
        T: 'e6e1c571916224597c72825666241d6e34f7d9147660a7151124aebda8871d2f',
        B: '808cc8a88b9ffcf232a07b4fcde2f8f0e2fbb18498bf6842b6b4c43b32bdb8ee',
        H: 'c873b7194f7b02e28ff1d0a56e43d1c5ecc35feafbfdbf11d37ce06490789b22',
        L: 'd7ec716b970f65390063330c55cd94766e5ac5e8505147eb1644c0d970af4149',
        R: '4dc3dbc9c4744dace674827bd30c27bb3d8cbc6d9c2d852836286ab32cadacbd',
    }
    V_SOURCES = (
        ('tools_gop2_reference_inventory.py',
         'tools/gop2_reference_inventory.py',
         'a05c8c451f1a0d9552469ba0af26c37507ddffadb6acfdb31c3f7a18ac823fec',
         23926),
        ('tools_gop2_stage_contract.py', 'tools/gop2_stage_contract.py',
         '8c5d05d1af6bc7c05478e261ba10219d94974b10cffea6c63935a5b5fe17056f',
         18243),
        ('tests_test_gop2_reference_inventory.py',
         'tests/test_gop2_reference_inventory.py',
         '7e0814a393edf824ff015dd0a2f6ce46fed9707c9d154061db010a856e0b3103',
         13350),
        ('tests_test_gop2_stage_contract.py',
         'tests/test_gop2_stage_contract.py',
         '600eef3a628ae6f6c653f0bd8f36403d8159246deb022557e96c343080245794',
         5820),
        ('ci_run_standalone.py', 'ci/run_standalone.py',
         'ee2ca657074c520565b315ccf7dd5f0107c43ef9ed8e19c95f9b64d895c3ded6',
         5721),
        ('ci_test_standalone_gate.py', 'ci/test_standalone_gate.py',
         '3ccc7e13cdf007efacd9b6cfa4280ad464fab4fd5dcb8ebdc258ba1a41eeec60',
         4093),
        ('CMakeLists.txt', 'CMakeLists.txt',
         'eceb2395297791119487a3fd1ca96785ac05a6bec02f0ac3e443aa5b182d18e2',
         25117),
    )
    T_TOOLS = (
        ('gop2_stage_extract.exe', 924160,
         '0a773e9497f60e66089c29462bfa2626a65a8ceac0b38494e2d1f7aae984d154'),
        ('gop2_stage_compare.exe', 1186816,
         '0e576d9ec6986e904cd7c86c76775a2db5a8f794fb75b7be909c6fe97a0bc86a'),
        ('gop2_stage_extract.cpp', 12007,
         'dbcd14f3439e46e073ea337e49fe36a824f9f9d9ce1d47ae1b041c4e4128b6c1'),
        ('gop2_reference_export.cpp', 16316,
         '75167622aa0c81ee4fab151836eb03679d81616f4edc552d7ec316443ba8559f'),
        ('gop2_stage_compare.cpp', 6526,
         'e63f4a1c3a3907debaab6c449a22acec9cccd2b94a0b88bb7f5c6a732fa69956'),
        ('gop2_candidate_compare.cpp', 10327,
         '459ae9f4ad75320f80d288681ec33311649987d4617f5688088bdda7bae8b9e1'),
        ('prepare_gop2_stage_sdk.py', 5750,
         'ed0ebb86b9f318df1145289376d4b5e678f2343cc8a32d486c76567094579878'),
        ('gop2_stage_contract.py', 14610,
         '2e08082a6bb0d9d10339c645553c2ba37352137048d3ae24ab517881597a3967'),
        ('observer.json', 1283,
         'fcd4897f5935c653191481d1faaf6d6be97d1b7eb9a900b4484d2c065b292db8'),
        ('Codec/decoder.c', 763217,
         'c9849be236c44216a770c498a4ccfc1550e2149040b727ebfd3c94006aff306f'),
        ('Codec/wavelet.c', 260319,
         'e086dc747c2c0d6ab0d8e402c90860049fc7397dc57f6024996bf453fa5ca5e9'),
        ('stage_CMakeLists.txt', 1434,
         'c09c976573d4954552b9dfe713f7bb44997565ff41fa3f66ef5ff12caa454b65'),
        ('candidate_CMakeLists.txt', 1951,
         '2cf76e2871e3e988bdc199b23798a8eae7c1f418f8456bb4be0fe8932c54cd75'),
    )
    B_GEOMETRIES = (
        {
            'geometry': [1920, 1080],
            'pre_inverse_entropy_oracle': 'AVAILABLE',
            'unclipped_signed_planes': 'AVAILABLE',
            'signed_path': 'alternate_original_SDK_spatial_signed_path_'
                           'with_default_output_parity',
            'neutrality_frame_checks': 12,
            'neutrality_resident_checks': 198,
            'alternate_original_path_checks': 18,
            'original_stage_count': 57,
            'compared': 90,
            'mismatched': 0,
            'candidate_sha':
                '7ed4a82ed97598454c2680bd264dedf259e6e7dc',
            'input_packet': {
                'byte_length': 897552,
                'sha256': 'fab22de68bc73eaf99d204a5a569e215'
                          '40dc346d2e72d1c76de9afe401b858f2',
            },
            'index_id': 'docs/validation/'
                        'gop2_issue189_phaseb_1920x1080_2026-10-19.json',
            'index_sha256': '0cee37d4a288f6ad6d7a27237e09c9d1c1d3953'
                            '90b8b5daf6fad31e3fabac98a',
        },
        {
            'geometry': [3840, 2160],
            'pre_inverse_entropy_oracle': 'AVAILABLE',
            'unclipped_signed_planes': 'AVAILABLE',
            'signed_path': 'alternate_original_SDK_spatial_signed_path_'
                           'with_default_output_parity',
            'neutrality_frame_checks': 12,
            'neutrality_resident_checks': 198,
            'alternate_original_path_checks': 18,
            'original_stage_count': 57,
            'compared': 90,
            'mismatched': 0,
            'candidate_sha':
                '7ed4a82ed97598454c2680bd264dedf259e6e7dc',
            'input_packet': {
                'byte_length': 2930956,
                'sha256': '1ab74a2f6f72009d0216763bd4d2d820a8'
                          '491d84b198064a1bf58ee1522f3804',
            },
            'index_id': 'docs/validation/'
                        'gop2_issue189_phaseb_3840x2160_2026-10-19.json',
            'index_sha256': 'b88fd92e14b3d03532dadbecc9c5b0c23fc2dae2'
                            'f244d1375ec4ff8bbc66081e',
        },
    )
    H_REFERENCES = (
        {
            'geometry': '1920x1080',
            'source': [
                {'frame_index': 0, 'producer': 'versioned_test_source_'
                 'generator', 'status': 'AVAILABLE'},
                {'frame_index': 1, 'producer': 'versioned_test_source_'
                 'generator', 'status': 'AVAILABLE'},
            ],
            'packet_status': 'AVAILABLE',
            'decoded_frames': [
                {'YU64': 'AVAILABLE', 'frame_index': 0,
                 'BGRA': 'AVAILABLE'},
                {'YU64': 'AVAILABLE', 'frame_index': 1,
                 'BGRA': 'AVAILABLE'},
            ],
            'reference_qualification':
                'bounded_original_sdk_single_cpu_control',
            'post_inverse_resident_stages': {
                'count': 66, 'status': 'AVAILABLE'},
            'pre_inverse_entropy_coefficients': {
                'reason': 'no independently extracted original SDK '
                          'pre-inverse dump',
                'status': 'MISSING'},
            'final_unclipped_signed_planes': {
                'reason': 'packed clipped YU64 cannot substitute for '
                          'original signed planes',
                'status': 'MISSING'},
            'candidate_sha': '7ed4a82ed97598454c2680bd264dedf259e6e7dc',
            'candidate_comparisons': 112,
            'candidate_mismatches': 0,
            'topology': {
                'chunks': 54, 'coefficient_bands': 51,
                'control_records': 3,
                'parser': 'candidate_strict_FIELDPLUS_parser'},
            'raw_reference_manifest_sha256':
                'b9eac9db4bae0a795240718b36f34e63973f9128f854eae2'
                '12e68a7282cc4780',
            'reference_index_sha256':
                'b9eac9db4bae0a795240718b36f34e63973f9128f854eae2'
                '12e68a7282cc4780',
            'comparison_index_sha256':
                '591f52589a97b3498179fbde793602067d8d8773f95b7e26'
                '1940343d1624868b',
        },
        {
            'geometry': '3840x2160',
            'source': [
                {'frame_index': 0, 'producer': 'versioned_test_source_'
                 'generator', 'status': 'AVAILABLE'},
                {'frame_index': 1, 'producer': 'versioned_test_source_'
                 'generator', 'status': 'AVAILABLE'},
            ],
            'packet_status': 'AVAILABLE',
            'decoded_frames': [
                {'YU64': 'AVAILABLE', 'frame_index': 0,
                 'BGRA': 'AVAILABLE'},
                {'YU64': 'AVAILABLE', 'frame_index': 1,
                 'BGRA': 'AVAILABLE'},
            ],
            'reference_qualification':
                'bounded_original_sdk_single_cpu_control',
            'post_inverse_resident_stages': {
                'count': 66, 'status': 'AVAILABLE'},
            'pre_inverse_entropy_coefficients': {
                'reason': 'no independently extracted original SDK '
                          'pre-inverse dump',
                'status': 'MISSING'},
            'final_unclipped_signed_planes': {
                'reason': 'packed clipped YU64 cannot substitute for '
                          'original signed planes',
                'status': 'MISSING'},
            'candidate_sha': '7ed4a82ed97598454c2680bd264dedf259e6e7dc',
            'candidate_comparisons': 112,
            'candidate_mismatches': 0,
            'topology': {
                'chunks': 54, 'coefficient_bands': 51,
                'control_records': 3,
                'parser': 'candidate_strict_FIELDPLUS_parser'},
            'raw_reference_manifest_sha256':
                '7c0326b9a961d5f5167cb43eb498097946e78cfc432f2d89'
                '43e4ccdf75800d20',
            'reference_index_sha256':
                '7c0326b9a961d5f5167cb43eb498097946e78cfc432f2d89'
                '43e4ccdf75800d20',
            'comparison_index_sha256':
                'ed513e71b2d42343470d11679f03a753aa491bf2169ba1fd'
                '4eed8100d9a82284',
        },
    )
    L_VALIDATOR_SOURCES = {
        'gop2_reference_inventory.py': {
            'byte_length': 23497,
            'sha256': '0523852ea18189f1868dd36cb1d938b0a57eef7ff68334fa'
                      '7b64056518f089c6',
            'identity_basis':
                'Git blob; checkout CRLF normalized for identity check'},
        'gop2_stage_contract.py': {
            'byte_length': 20199,
            'sha256': 'd69ed9cde4a02b37272a6ce8bd93577085e66fbedcb4a1e'
                      'de051bceb2ee99e58',
            'identity_basis':
                'Git blob; checkout CRLF normalized for identity check'},
        'prepare_gop2_stage_sdk.py': {
            'byte_length': 5750,
            'sha256': 'ed0ebb86b9f318df1145289376d4b5e678f2343cc8a32d4'
                      '86c76567094579878',
            'identity_basis':
                'Git blob; checkout CRLF normalized for identity check'},
    }
    L_GEOMETRIES = (
        {
            'geometry': '1920x1080',
            'phase_a_originals_rehashed': 82,
            'phase_a_comparisons_reverified': 112,
            'phase_b_originals_rehashed': 57,
            'phase_b_comparisons_reverified': 90,
            'phase_b_direct_byte_comparisons': 90,
            'public_private_index_identity': 'PASS',
            'mismatched': 0,
            'new_length_binding': 'PASS',
        },
        {
            'geometry': '3840x2160',
            'phase_a_originals_rehashed': 82,
            'phase_a_comparisons_reverified': 112,
            'phase_b_originals_rehashed': 57,
            'phase_b_comparisons_reverified': 90,
            'phase_b_direct_byte_comparisons': 90,
            'public_private_index_identity': 'PASS',
            'mismatched': 0,
            'new_length_binding': 'PASS',
        },
    )
    L_SNAPSHOT_REHASH = {
        'files': 2144,
        'byte_length': 1377743781,
        'sorted_file_inventory_sha256':
            '9be8c2f1e0a64c5c3e28a111bffbe4df1dfd5c03c83cad10f934b5e4c5f0b2c0',
        'historical_inventory_identity': 'PASS',
    }
    L_OPTIMIZED_METHODS = {
        'stage_contract': 17, 'reference_integrity': 20, 'ci_inventory': 8}
    R_VALIDATOR_SOURCES = {
        'gop2_reference_inventory.py': {
            'byte_length': 23926,
            'sha256': 'a05c8c451f1a0d9552469ba0af26c37507ddffadb6acfdb31'
                      'c3f7a18ac823fec'},
        'gop2_stage_contract.py': {
            'byte_length': 19765,
            'sha256': '4f30205281c7e7cb8b279220fd5b0d12437ee00f3c91702e'
                      '45fa9c2564a538a8'},
        'prepare_gop2_stage_sdk.py': {
            'byte_length': 5862,
            'sha256': 'c72edd48048d4d62b1ea41373eb758f4a20caee027bfd4b8'
                      'b9b086ce20d9946a'},
    }
    R_GEOMETRIES = (
        {
            'geometry': '1920x1080',
            'phase_a_artifacts_rehashed': 82,
            'phase_a_comparisons_reverified': 112,
            'phase_b_original_stages_rehashed': 57,
            'phase_b_comparisons_reverified': 90,
            'phase_b_direct_byte_comparisons': 90,
            'mismatched': 0,
            'input_packet': {
                'byte_length': 897552,
                'sha256': 'fab22de68bc73eaf99d204a5a569e215'
                          '40dc346d2e72d1c76de9afe401b858f2',
            },
            'public_private_index_identity': 'PASS',
            'toolchain_identity': 'PASS',
        },
        {
            'geometry': '3840x2160',
            'phase_a_artifacts_rehashed': 82,
            'phase_a_comparisons_reverified': 112,
            'phase_b_original_stages_rehashed': 57,
            'phase_b_comparisons_reverified': 90,
            'phase_b_direct_byte_comparisons': 90,
            'mismatched': 0,
            'input_packet': {
                'byte_length': 2930956,
                'sha256': '1ab74a2f6f72009d0216763bd4d2d820a8'
                          '491d84b198064a1bf58ee1522f3804',
            },
            'public_private_index_identity': 'PASS',
            'toolchain_identity': 'PASS',
        },
    )
    R_SNAPSHOT_READBACK = {
        'schema': 'hypercine.gop2.review_snapshot/1',
        'files': 2144,
        'byte_length': 1377743781,
        'sorted_file_inventory_sha256':
            '9be8c2f1e0a64c5c3e28a111bffbe4df1dfd5c03c83cad10f934b5e4c5f0b2c0',
        'source_open_mode': 'rb',
        'destination_readback': 'SHA256_AND_LENGTH_PASS',
        'private_corpus_modified': False,
    }
    R_OPTIMIZED_METHODS = {
        'stage_contract': 14, 'reference_integrity': 20, 'ci_inventory': 8}

    @classmethod
    def require_value(cls, value, expected, message):
        if type(value) is not type(expected):
            raise ValueError(cls.PREFIX + ' ' + message + ' type drift')
        if isinstance(expected, dict):
            if tuple(sorted(value)) != tuple(sorted(expected)):
                raise ValueError(cls.PREFIX + ' ' + message + ' key drift')
            for key in expected:
                cls.require_value(value[key], expected[key], message)
        elif isinstance(expected, list):
            if len(value) != len(expected):
                raise ValueError(cls.PREFIX + ' ' + message + ' length drift')
            for item, expected_item in zip(value, expected):
                cls.require_value(item, expected_item, message)
        elif isinstance(expected, (str, int, float, bool)):
            if value != expected:
                raise ValueError(cls.PREFIX + ' ' + message)
        else:
            raise ValueError(cls.PREFIX + ' ' + message + ' unsupported pin')

    @classmethod
    def check_verifier_revision(cls, document):
        rv = cls.require_value
        rv(document['schema'], 'hypercine.gop2.verifier_revision/1',
           'verifier revision schema drift')
        rv(document['license'], 'MIT OR Apache-2.0',
           'verifier revision license drift')
        cls.require_hex(
            document['independent_child_sha'], 40,
            'verifier revision child pin drift')
        rv(document['artifacts_regenerated'], False,
           'verifier revision artifact flag drift')
        rv(document['actual_phase_a_file_comparisons_verified'], 224,
           'verifier revision phase A count drift')
        rv(document['actual_phase_b_file_comparisons_verified'], 180,
           'verifier revision phase B count drift')
        rv(document['native_cpu_ctest'],
           {'passed': 16, 'failed': 0, 'skipped': 0},
           'verifier revision native ctest drift')
        rv(document['sdk_free_gop2_contract_ctest'],
           {'passed': 2, 'failed': 0},
           'verifier revision contract ctest drift')
        rv(document['method_counts'],
           {'ci_inventory': 8, 'reference_integrity': 20,
            'original_stage_contract': 11},
           'verifier revision method counts drift')
        rv(document['full_windows_standalone_external_suite_rerun'], False,
           'verifier revision rerun flag drift')
        rv(document['reason'],
           'FFmpeg and ffprobe unavailable; only the two GOP2 contract '
           'CTests run in SDK-free configuration',
           'verifier revision reason drift')
        sources = document['sources']
        cls.require(isinstance(sources, list),
                    'verifier revision sources type drift')
        rv(len(sources), 7, 'verifier revision source count drift')
        for index, expected in enumerate(cls.V_SOURCES):
            entry = sources[index]
            specialized = tuple(sorted(entry)) == (
                'byte_length', 'id', 'repository_source', 'sha256')
            if not specialized:
                raise ValueError(
                    cls.PREFIX + ' verifier revision source keys drift')
            rv(entry['id'], expected[0],
               'verifier revision source id drift')
            rv(entry['repository_source'], expected[1],
               'verifier revision source path drift')
            rv(entry['sha256'], expected[2],
               'verifier revision source digest drift')
            rv(entry['byte_length'], expected[3],
               'verifier revision source size drift')

    @classmethod
    def check_phaseb_tools(cls, document):
        rv = cls.require_value
        cls.require(isinstance(document, list),
                    'phaseb tools JSON type drift')
        rv(len(document), 13, 'phaseb tools count drift')
        for index, expected in enumerate(cls.T_TOOLS):
            entry = document[index]
            if tuple(sorted(entry)) != cls.TOOL_KEYS:
                raise ValueError(cls.PREFIX + ' phaseb tools keys drift')
            rv(entry['id'], expected[0], 'phaseb tools id drift')
            rv(entry['byte_length'], expected[1], 'phaseb tools size drift')
            rv(entry['sha256'], expected[2],
               'phaseb tools digest drift')
            rv(entry['license'], 'MIT OR Apache-2.0',
               'phaseb tools license drift')

    @classmethod
    def check_phaseb_handoff(cls, root, document):
        rv = cls.require_value
        rv(document['schema'], 'hypercine.gop2.phaseb_handoff/1',
           'phaseb handoff schema drift')
        rv(document['license'], 'MIT OR Apache-2.0',
           'phaseb handoff license drift')
        rv(document['issue'], 189, 'phaseb handoff issue drift')
        rv(document['date'], '2026-10-19', 'phaseb handoff date drift')
        rv(document['reference_status'], 'AVAILABLE',
           'phaseb handoff reference status drift')
        rv(document['reference_result'],
           'PASS_FOR_PINNED_ORIGINAL_SDK_CONTROL_PACKETS',
           'phaseb handoff reference result drift')
        rv(document['release_gate'], 'OWNER_REVIEW_REQUIRED',
           'phaseb handoff release gate drift')
        rv(document['private_binding'], 'HYPERCINE_GOLDEN_DIR',
           'phaseb handoff private binding drift')
        rv(document['corpus_relative_id'],
           'golden/windows/gop2/issue189-20261019-phaseb-r1',
           'phaseb handoff corpus id drift')
        rv(document['original_stage_binaries'], 114,
           'phaseb handoff original stage binaries drift')
        rv(document['original_files'], 350,
           'phaseb handoff original files drift')
        rv(document['original_bytes'], 166391923,
           'phaseb handoff original bytes drift')
        rv(document['candidate_files'], 544,
           'phaseb handoff candidate files drift')
        rv(document['candidate_bytes'], 186785696,
           'phaseb handoff candidate bytes drift')
        rv(document['new_comparisons'], 180,
           'phaseb handoff comparisons drift')
        rv(document['new_mismatches'], 0,
           'phaseb handoff mismatches drift')
        rv(document['phase_a_originals_modified'], False,
           'phaseb handoff phase A modified flag drift')
        rv(document['phase_a_224_comparisons_rerun'], False,
           'phaseb handoff phase A rerun flag drift')
        rv(document['upstream_modified'], False,
           'phaseb handoff upstream modified flag drift')
        rv(document['full_cuda_suite_rerun'], False,
           'phaseb handoff CUDA rerun flag drift')
        rv(document['cpu_ctest'],
           {'passed': 16, 'skipped': 0, 'failed': 0},
           'phaseb handoff cpu ctest drift')
        rv(document['remaining_owner_action'],
           'Independently review v2 observer source and alternate frozen '
           'SDK signed-path qualification before accepting #189; no '
           'release or merge authorization',
           'phaseb handoff remaining owner action drift')
        rv(document['destination_readback'],
           'VERIFIED_SHA256_AND_LENGTH',
           'phaseb handoff destination readback drift')
        geometries = document['geometries']
        cls.require(isinstance(geometries, list),
                    'phaseb handoff geometries type drift')
        rv(len(geometries), 2, 'phaseb handoff geometry count drift')
        for index, expected in enumerate(cls.B_GEOMETRIES):
            geometry = geometries[index]
            rv(geometry, expected, 'phaseb handoff geometry drift')
            parts = cls.path_parts(geometry['index_id'])
            cls.require(
                tuple(parts[:2]) == ('docs', 'validation')
                and geometry['index_id'].endswith('.json'),
                'phaseb handoff index path scope drift')
            target = root.joinpath(*parts)
            if target.is_symlink() or not target.is_file():
                raise ValueError(
                    cls.PREFIX + ' phaseb handoff index is missing: '
                    + geometry['index_id'])
            data = cls.normalize_file_bytes(
                geometry['index_id'], target.read_bytes())
            if hashlib.sha256(data).hexdigest() != geometry['index_sha256']:
                raise ValueError(
                    cls.PREFIX + ' phaseb handoff index digest drift: '
                    + geometry['index_id'])

    @classmethod
    def check_handoff(cls, document):
        rv = cls.require_value
        rv(document['schema'], 'hypercine.gop2.handoff/1',
           'handoff schema drift')
        rv(document['license'], 'MIT OR Apache-2.0',
           'handoff license drift')
        rv(document['issue'], 189, 'handoff issue drift')
        rv(document['date'], '2026-10-19', 'handoff date drift')
        rv(document['release_gate'], 'BLOCKED',
           'handoff release gate drift')
        rv(document['corpus_binding'], 'HYPERCINE_GOLDEN_DIR',
           'handoff corpus binding drift')
        rv(document['corpus_relative_id'],
           'golden/windows/gop2/issue189-20261019-r1',
           'handoff corpus id drift')
        cls.require_hex(cls.FROZEN_UPSTREAM_BASELINE, 40,
                        'frozen upstream baseline derivation failed')
        cls.require_hex(cls.FROZEN_UPSTREAM_TREE, 40,
                        'frozen upstream tree derivation failed')
        rv(document['original_sdk_revision'], cls.FROZEN_UPSTREAM_BASELINE,
           'handoff original SDK revision drift')
        rv(document['sdk_upstream_tree'], cls.FROZEN_UPSTREAM_TREE,
           'handoff SDK upstream tree drift')
        rv(document['raw_original_artifacts'], 164,
           'handoff raw original artifacts drift')
        rv(document['raw_original_files_including_sidecars'], 496,
           'handoff raw original files drift')
        rv(document['raw_original_byte_length'], 670478145,
           'handoff raw original bytes drift')
        rv(document['tool_index'], {
            'id': 'tools/tool_index.json',
            'byte_length': 1779,
            'sha256': 'a827dc76a10169a59da98ab7141227a329ec6898cdcffcef'
                      '0c9a4101dc6287e6',
        }, 'handoff tool index drift')
        rv(document['validation'], {
            'performance_claim': False,
            'cpu_release_ctest': {'passed': 15, 'skipped': 0, 'failed': 0},
            'candidate_exact_comparisons': 224,
            'upstream_modified': False,
            'candidate_mismatches': 0,
            'full_candidate_cuda_suite_rerun': False,
        }, 'handoff validation drift')
        references = document['references']
        cls.require(isinstance(references, list),
                    'handoff references type drift')
        rv(len(references), 2, 'handoff reference count drift')
        for index, expected in enumerate(cls.H_REFERENCES):
            rv(references[index], expected,
               'handoff reference drift %d' % index)

    @classmethod
    def check_length_binding_review(cls, document):
        rv = cls.require_value
        rv(document['schema'],
           'hypercine.gop2.windows_length_binding_review/1',
           'length binding schema drift')
        rv(document['license'], 'MIT OR Apache-2.0',
           'length binding license drift')
        rv(document['date'], '2026-10-20', 'length binding date drift')
        cls.require_hex(
            document['historical_windows_review'], 40,
            'length binding historical windows review drift')
        cls.require_hex(
            document['historical_verifier'], 40,
            'length binding historical verifier drift')
        cls.require_hex(
            document['length_binding_fix'], 40,
            'length binding fix pin drift')
        rv(document['snapshot_reused'], True,
           'length binding snapshot reuse drift')
        rv(document['new_corpus_copy'], False,
           'length binding corpus copy flag drift')
        rv(document['corpus_modified'], False,
           'length binding corpus modified flag drift')
        rv(document['native_sdk_or_cuda_replayed'], False,
           'length binding native replay flag drift')
        rv(document['promotion_gate'], 'OWNER_2_16_DECISION_REQUIRED',
           'length binding promotion gate drift')
        rv(document['validator_sources'], cls.L_VALIDATOR_SOURCES,
           'length binding validator sources drift')
        rv(document['geometries'], list(cls.L_GEOMETRIES),
           'length binding geometries drift')
        rv(document['exact_parent_length_rejections'],
           {'methods_run': 17, 'expected_failures': 4, 'errors': 0},
           'length binding length rejections drift')
        rv(document['scoped_reference_review'],
           'PINNED_REFERENCE_LENGTH_BINDING_PASS_AT_9c37423',
           'length binding scoped reference review drift')
        rv(document['snapshot_rehash'], cls.L_SNAPSHOT_REHASH,
           'length binding snapshot rehash drift')
        rv(document['native_windows_cpu_ctest'], {
            'passed': 16, 'failed': 0, 'skipped': 0,
            'seconds': 28.23, 'python_optimize': True,
        }, 'length binding native ctest drift')
        rv(document['optimized_python_methods'],
           cls.L_OPTIMIZED_METHODS,
           'length binding optimized method counts drift')
        rv(document['full_sdk_free_external_decode_rerun'], False,
           'length binding external decode flag drift')
        rv(document['external_decode_limitation'],
           'FFmpeg and ffprobe unavailable',
           'length binding external decode limitation drift')
        rv(document['archived_tool_and_observer_scope'],
           'Historical #200 semantic review; full snapshot bytes rehashed '
           'unchanged',
           'length binding archived scope drift')
        rv(document['persistent_corpus_reread'], False,
           'length binding persistent reread flag drift')

    @classmethod
    def check_readonly_review(cls, document):
        rv = cls.require_value
        rv(document['schema'],
           'hypercine.gop2.windows_readonly_review/1',
           'readonly review schema drift')
        rv(document['license'], 'MIT OR Apache-2.0',
           'readonly review license drift')
        rv(document['date'], '2026-10-19', 'readonly review date drift')
        rv(document['issue'], 189, 'readonly review issue drift')
        cls.require_hex(document['reference_parent'], 40,
                        'readonly review reference parent drift')
        cls.require_hex(document['representation_fix'], 40,
                        'readonly review representation fix drift')
        cls.require_hex(document['candidate_sha'], 40,
                        'readonly review candidate pin drift')
        cls.require_hex(document['sdk_revision'], 40,
                        'readonly review SDK revision drift')
        rv(document['geometries'], list(cls.R_GEOMETRIES),
           'readonly review geometries drift')
        rv(document['archived_tools_rehashed'], 22,
           'readonly review archived tools drift')
        rv(document['observer_patch_reproduction'], 'PASS',
           'readonly review observer patch drift')
        rv(document['corpus_modified'], False,
           'readonly review corpus modified flag drift')
        rv(document['encoder_executed'], False,
           'readonly review encoder flag drift')
        rv(document['native_candidate_replayed'], False,
           'readonly review native candidate flag drift')
        rv(document['native_observer_replayed'], False,
           'readonly review native observer flag drift')
        rv(document['review_scope'],
           'Two pinned original SDK packets and named stages only',
           'readonly review scope drift')
        rv(document['promotion_gate'], 'OWNER_2_16_DECISION_REQUIRED',
           'readonly review promotion gate drift')
        rv(document['verifier_integration'],
           'PR_196_REQUIRED_BEFORE_PR_190_ACCEPTANCE',
           'readonly review verifier integration drift')
        rv(document['snapshot_readback'], cls.R_SNAPSHOT_READBACK,
           'readonly review snapshot readback drift')
        rv(document['validator_sources'], cls.R_VALIDATOR_SOURCES,
           'readonly review validator sources drift')
        rv(document['native_windows_cpu_ctest'], {
            'passed': 16, 'failed': 0, 'skipped': 0, 'seconds': 26.51},
           'readonly review native ctest drift')
        rv(document['sdk_free_gop2_ctest'],
           {'passed': 2, 'failed': 0, 'skipped': 0},
           'readonly review contract ctest drift')
        rv(document['optimized_python_methods'],
           cls.R_OPTIMIZED_METHODS,
           'readonly review optimized method counts drift')
        rv(document['exact_parent_representation_rejections'],
           {'methods': 3, 'expected_failures': 15, 'errors': 0},
           'readonly review representation rejections drift')
        rv(document['full_sdk_free_external_decode_rerun'], False,
           'readonly review external decode flag drift')
        rv(document['external_decode_limitation'],
           'FFmpeg and ffprobe unavailable',
           'readonly review external decode limitation drift')
        rv(document['scoped_reference_review'],
           'PINNED_REFERENCE_REVIEW_ACCEPTED_AT_4a9f3f1',
           'readonly review scoped reference review drift')
        rv(document['scope_condition'],
           'Historical review at #196 4a9f3f1 only; #199 length checks '
           'were not present',
           'readonly review scope condition drift')
        rv(document['length_binding_followup'],
           'gop2_issue189_windows_length_binding_review_2026-10-20.json',
           'readonly review length binding followup drift')

    @classmethod
    def check_cross_references(cls, documents):
        require = cls.require
        rv = cls.require_value
        v = documents[cls.V]
        t = documents[cls.T]
        b = documents[cls.B]
        h = documents[cls.H]
        l = documents[cls.L]
        r = documents[cls.R]
        require(h['issue'] == r['issue'] == b['issue'] == 189,
                'cross-file issue pin drift')
        require(h['original_sdk_revision'] == r['sdk_revision']
                == cls.FROZEN_UPSTREAM_BASELINE,
                'cross-file SDK revision pin drift')
        for reference in h['references']:
            require(reference['candidate_sha'] == r['candidate_sha'],
                    'cross-file candidate pin drift')
        for geometry in b['geometries']:
            require(geometry['candidate_sha'] == r['candidate_sha'],
                    'cross-file phaseb candidate pin drift')
        require(r['representation_fix'] == l['historical_verifier'],
                'cross-file representation fix pin drift')
        require(r['length_binding_followup']
                == 'gop2_issue189_windows_length_binding_review_'
                   '2026-10-20.json',
                'cross-file length binding followup pin drift')
        require(r['snapshot_readback']['files']
                == l['snapshot_rehash']['files'] == 2144,
                'cross-file snapshot files pin drift')
        require(r['snapshot_readback']['byte_length']
                == l['snapshot_rehash']['byte_length'] == 1377743781,
                'cross-file snapshot bytes pin drift')
        require(r['snapshot_readback']['sorted_file_inventory_sha256']
                == l['snapshot_rehash']['sorted_file_inventory_sha256'],
                'cross-file snapshot inventory pin drift')
        require(l['snapshot_reused'] is True
                and l['new_corpus_copy'] is False
                and l['corpus_modified'] is False
                and r['corpus_modified'] is False,
                'cross-file corpus reuse drift')
        require(l['promotion_gate'] == r['promotion_gate']
                == 'OWNER_2_16_DECISION_REQUIRED',
                'cross-file promotion gate pin drift')
        require(l['external_decode_limitation']
                == r['external_decode_limitation']
                == 'FFmpeg and ffprobe unavailable',
                'cross-file external decode limitation drift')
        require(set(l['validator_sources']) == set(r['validator_sources']),
                'cross-file validator source set drift')
        require(tuple(sorted(
            l['validator_sources']['prepare_gop2_stage_sdk.py']))
                == ('byte_length', 'identity_basis', 'sha256'),
                'cross-file validator source keys drift')
        tools = {item['id']: item for item in t}
        require(tools['prepare_gop2_stage_sdk.py']['byte_length']
                == l['validator_sources']
                ['prepare_gop2_stage_sdk.py']['byte_length'] == 5750,
                'cross-file prepare SDK size pin drift')
        require(tools['prepare_gop2_stage_sdk.py']['sha256']
                == l['validator_sources']
                ['prepare_gop2_stage_sdk.py']['sha256'],
                'cross-file prepare SDK digest pin drift')
        require(l['validator_sources']['gop2_reference_inventory.py']
                ['byte_length'] == 23497
                and l['validator_sources']['gop2_stage_contract.py']
                ['byte_length'] == 20199,
                'cross-file validator sizes drift')
        require(r['validator_sources']['gop2_reference_inventory.py']
                ['byte_length'] == 23926
                and r['validator_sources']['gop2_stage_contract.py']
                ['byte_length'] == 19765
                and r['validator_sources']['prepare_gop2_stage_sdk.py']
                ['byte_length'] == 5862,
                'cross-file review validator sizes drift')
        require(v['sources'][0]['sha256']
                == r['validator_sources']['gop2_reference_inventory.py']
                ['sha256']
                == 'a05c8c451f1a0d9552469ba0af26c37507ddffadb6acfdb31'
                   'c3f7a18ac823fec',
                'cross-file reference inventory digest drift')
        require(tuple(item['id'] for item in t)
                == tuple(item[0] for item in cls.T_TOOLS),
                'cross-file tool order drift')
        require(v['method_counts']['reference_integrity']
                == l['optimized_python_methods']['reference_integrity']
                == r['optimized_python_methods']['reference_integrity']
                == 20,
                'cross-file reference integrity count drift')
        require(v['method_counts']['ci_inventory']
                == l['optimized_python_methods']['ci_inventory']
                == r['optimized_python_methods']['ci_inventory'] == 8,
                'cross-file ci inventory count drift')
        require(v['method_counts']['original_stage_contract'] == 11
                and l['optimized_python_methods']['stage_contract'] == 17
                and r['optimized_python_methods']['stage_contract'] == 14,
                'cross-file stage contract count drift')
        require(v['native_cpu_ctest']['passed']
                == l['native_windows_cpu_ctest']['passed']
                == r['native_windows_cpu_ctest']['passed'] == 16,
                'cross-file native ctest pass pin drift')
        require(v['sdk_free_gop2_contract_ctest']['passed']
                == r['sdk_free_gop2_ctest']['passed'] == 2,
                'cross-file contract ctest pass pin drift')
        require(h['validation']['cpu_release_ctest']['passed'] == 15
                and b['cpu_ctest']['passed'] == 16,
                'cross-file release ctest count drift')
        require(b['new_comparisons']
                == v['actual_phase_b_file_comparisons_verified']
                == 2 * l['geometries'][0]['phase_b_comparisons_reverified']
                == 180,
                'cross-file phase B comparison count drift')
        require(v['actual_phase_a_file_comparisons_verified']
                == 2 * r['geometries'][0]['phase_a_comparisons_reverified']
                == 224,
                'cross-file phase A comparison count drift')
        for index in range(2):
            require(r['geometries'][index]['geometry']
                    == l['geometries'][index]['geometry']
                    == '%dx%d' % tuple(b['geometries'][index]['geometry'])
                    == h['references'][index]['geometry'],
                    'cross-file geometry string drift')
            require(r['geometries'][index]['input_packet']
                    == b['geometries'][index]['input_packet'],
                    'cross-file input packet drift')
            require(r['geometries'][index]['phase_a_artifacts_rehashed']
                    == l['geometries'][index]['phase_a_originals_rehashed']
                    == 82,
                    'cross-file phase A rehash count drift')
            require(r['geometries'][index]['phase_a_comparisons_reverified']
                    == l['geometries'][index]
                    ['phase_a_comparisons_reverified'] == 112,
                    'cross-file phase A reverify count drift')
            require(r['geometries'][index]
                    ['phase_b_original_stages_rehashed']
                    == l['geometries'][index]['phase_b_originals_rehashed']
                    == b['geometries'][index]['original_stage_count'] == 57,
                    'cross-file phase B rehash count drift')
            require(r['geometries'][index]
                    ['phase_b_comparisons_reverified']
                    == l['geometries'][index]
                    ['phase_b_comparisons_reverified']
                    == b['geometries'][index]['compared'] == 90,
                    'cross-file phase B reverify count drift')
            require(r['geometries'][index]
                    ['phase_b_direct_byte_comparisons']
                    == l['geometries'][index]
                    ['phase_b_direct_byte_comparisons'] == 90,
                    'cross-file phase B direct compare drift')
            require(r['geometries'][index]['mismatched']
                    == l['geometries'][index]['mismatched']
                    == b['geometries'][index]['mismatched']
                    == h['references'][index]['candidate_mismatches'] == 0,
                    'cross-file mismatch count drift')
            require(r['geometries'][index]
                    ['public_private_index_identity']
                    == l['geometries'][index]
                    ['public_private_index_identity'] == 'PASS'
                    and h['references'][index]['packet_status']
                    == 'AVAILABLE'
                    and b['geometries'][index]
                    ['pre_inverse_entropy_oracle'] == 'AVAILABLE'
                    and b['geometries'][index]
                    ['unclipped_signed_planes'] == 'AVAILABLE',
                    'cross-file packet availability drift')
        require(h['references'][0]['candidate_comparisons']
                == h['references'][1]['candidate_comparisons'] == 112
                and h['validation']['candidate_exact_comparisons'] == 224,
                'cross-file handoff comparison count drift')
        require(h['references'][0]['topology']
                == h['references'][1]['topology'],
                'cross-file topology drift')
        rv(h['references'][0]['raw_reference_manifest_sha256'],
           h['references'][0]['reference_index_sha256'],
           'handoff reference manifest/index identity drift')
        rv(h['references'][1]['raw_reference_manifest_sha256'],
           h['references'][1]['reference_index_sha256'],
           'handoff reference manifest/index identity drift')
        require(b['new_mismatches'] == 0
                and b['phase_a_originals_modified'] is False
                and b['phase_a_224_comparisons_rerun'] is False
                and b['upstream_modified'] is False
                and h['validation']['upstream_modified'] is False
                and v['artifacts_regenerated'] is False,
                'cross-file immutability flag drift')
        require(l['native_windows_cpu_ctest']['failed'] == 0
                and l['native_windows_cpu_ctest']['skipped'] == 0
                and r['native_windows_cpu_ctest']['failed'] == 0
                and r['native_windows_cpu_ctest']['skipped'] == 0
                and v['native_cpu_ctest']['failed'] == 0
                and v['native_cpu_ctest']['skipped'] == 0,
                'cross-file native ctest failure drift')
        require(l['exact_parent_length_rejections']['errors'] == 0
                and r['exact_parent_representation_rejections']['errors']
                == 0,
                'cross-file rejection error drift')
        require(len(h['references'][0]['source']) == 2
                and len(h['references'][1]['source']) == 2
                and len(h['references'][0]['decoded_frames']) == 2
                and len(h['references'][1]['decoded_frames']) == 2,
                'cross-file frame count drift')

    @classmethod
    def check_structure(cls, root, documents):
        require = cls.require
        require(tuple(sorted(documents)) == tuple(sorted(cls.FILES)),
                'document set drift')
        for relative in sorted(cls.FILES):
            document = documents[relative]
            if relative == cls.T:
                require(isinstance(document, list),
                        'phaseb tools JSON type drift')
            else:
                require(isinstance(document, dict),
                        'JSON object drift: ' + relative)
                require(tuple(sorted(document)) == cls.JSON_KEYS[relative],
                        'top-level key drift: ' + relative)
            if cls.canonical_digest(document) != cls.DOC_DIGESTS[relative]:
                raise ValueError(
                    cls.PREFIX + ' canonical digest drift: ' + relative)
        cls.check_verifier_revision(documents[cls.V])
        cls.check_phaseb_tools(documents[cls.T])
        cls.check_phaseb_handoff(root, documents[cls.B])
        cls.check_handoff(documents[cls.H])
        cls.check_length_binding_review(documents[cls.L])
        cls.check_readonly_review(documents[cls.R])
        cls.check_cross_references(documents)
        return documents

    @staticmethod
    def structure_mutations(documents):
        label = RequiredCommandGop2Issue189ReceiptTests

        def walk(alias, value, path):
            if isinstance(value, dict):
                for key in sorted(value):
                    yield (alias, path + (key,), 'POP')
                    yield from walk(alias, value[key], path + (key,))
            elif isinstance(value, list):
                for index in range(len(value)):
                    yield (alias, path + (index,), 'POP')
                    yield from walk(alias, value[index], path + (index,))
            elif isinstance(value, bool):
                yield (alias, path, not value)
            elif isinstance(value, int):
                yield (alias, path, value + 1)
            elif isinstance(value, float):
                yield (alias, path, value + 1.0)
            elif isinstance(value, str):
                yield (alias, path, value + 'x')
            else:
                raise AssertionError(repr(value))

        for alias in sorted(label.DOC_ALIASES):
            relative = label.DOC_ALIASES[alias]
            yield from walk(alias, documents[relative], ())

    @staticmethod
    def apply_structure_mutation(documents, alias, path, action):
        label = RequiredCommandGop2Issue189ReceiptTests
        target = documents[label.DOC_ALIASES[alias]]
        for key in path[:-1]:
            target = target[key]
        last = path[-1]
        if action == 'POP':
            del target[last]
        else:
            target[last] = action

    def test_six_gop2_issue189_json_files_match_pinned_content(self):
        documents = self.load_documents(self.root)
        self.assertEqual(len(documents), 6)
        self.assertEqual(tuple(sorted(documents)),
                         tuple(sorted(self.FILES)))
        for relative in sorted(documents):
            with self.subTest(document=relative):
                if relative == self.T:
                    self.assertIsInstance(documents[relative], list)
                    self.assertEqual(len(documents[relative]), 13)
                else:
                    self.assertEqual(
                        tuple(sorted(documents[relative])),
                        self.JSON_KEYS[relative])
                self.assertEqual(
                    self.canonical_digest(documents[relative]),
                    self.DOC_DIGESTS[relative])
                self.assertTrue(relative.startswith('docs/validation/'))
        rules = RequiredCommandDocsAttributeBindingTests
        for relative in sorted(self.FILES):
            with self.subTest(attribute=relative):
                self.assertEqual(
                    rules.docs_attribute_state(
                        relative, rules.DOCS_RULES, rules.EVIDENCE_RULES),
                    'unspecified')

    def test_gop2_issue189_receipts_cross_references_and_pins_are_consistent(self):
        documents = self.load_documents(self.root)
        self.check_structure(self.root, documents)

    def test_gop2_issue189_receipt_content_and_pin_drift_is_refused(self):
        documents = self.load_documents(self.root)
        mutations = list(self.structure_mutations(documents))
        cases = []

        def expect_value_error(description, callback):
            def run():
                with self.assertRaises(ValueError) as caught:
                    callback()
                message = str(caught.exception)
                self.assertTrue(message.startswith(self.PREFIX + ' '))
                self.assertNotIn(str(self.root), message)
                self.assertNotIn('C:' + chr(92), message)
            cases.append((description, run))

        with tempfile.TemporaryDirectory() as tmp:
            missing_root = Path(tmp)
            for relative in sorted(self.FILES):
                byte_length, digest, line_count = self.FILES[relative]
                data = self.check_content_file(self.root, relative)
                expect_value_error(
                    'missing ' + relative,
                    lambda relative=relative: self.check_content_file(
                        missing_root, relative))
                cases_for = (
                    ('empty', b'',
                     (0, hashlib.sha256(b'').hexdigest(), line_count)),
                    ('lfs', self.LFS_PREFIX + b'x\n',
                     (byte_length, digest, line_count)),
                    ('size', data + b'x',
                     (byte_length, digest, line_count)),
                    ('digest', bytes([data[0] ^ 1]) + data[1:],
                     (byte_length, digest, line_count)),
                )
                for label, raw, (size, sha, lines) in cases_for:
                    expect_value_error(
                        label + ' ' + relative,
                        lambda relative=relative, raw=raw, size=size,
                               sha=sha, lines=lines:
                            self.check_file_bytes(
                                relative, raw, size, sha, lines))
                first_newline = data.find(b'\n')
                without_line = data[first_newline + 1:]
                expect_value_error(
                    'line count ' + relative,
                    lambda relative=relative, raw=without_line:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                without_newline = data[:-1]
                expect_value_error(
                    'final newline ' + relative,
                    lambda relative=relative, raw=without_newline:
                        self.check_file_bytes(
                            relative, raw, len(raw),
                            hashlib.sha256(raw).hexdigest(), line_count))
                expect_value_error(
                    'lone cr ' + relative,
                    lambda relative=relative, data=data:
                        self.check_file_bytes(
                            relative, data.replace(b'\n', b'\r', 1),
                            byte_length, digest, line_count))

        for relative in sorted(self.FILES):
            expect_value_error(
                'json syntax ' + relative,
                lambda relative=relative: self.load_json(
                    relative, 'not json'))
            expect_value_error(
                'json duplicate key ' + relative,
                lambda relative=relative: self.load_json(
                    relative, '{"x": 1, "x": 2}'))

        for index, (alias, path, action) in enumerate(mutations):
            def mutate(alias=alias, path=path, action=action):
                docs = copy.deepcopy(documents)
                self.apply_structure_mutation(docs, alias, path, action)
                self.check_structure(self.root, docs)
            expect_value_error(
                'structure %d %s %r' % (index, alias, path), mutate)

        self.assertEqual(
            len(cases), 48 + 12 + len(mutations))
        for description, run in cases:
            with self.subTest(description=description):
                run()


class SanitizerParallelPilotTests(unittest.TestCase):
    def test_parallelism_is_bounded_and_fail_closed(self):
        self.assertEqual(runner.ctest_parallel_jobs('1'), 1)
        self.assertEqual(runner.ctest_parallel_jobs('2'), 2)
        for invalid in ('', '0', '3', '4', '-1', '1.5', 'auto', None, 2, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                runner.ctest_parallel_jobs(invalid)

    def test_parallel_command_retains_required_fail_closed_options(self):
        original = ['ctest', '--test-dir', 'build', '-C', 'Release']
        command = runner.ctest_execution_command(original, 2, 'results.xml')
        self.assertEqual(command, original + ['--parallel', '2', '--output-on-failure',
                                              '--no-tests=error', '--output-junit', 'results.xml'])
        self.assertEqual(original, ['ctest', '--test-dir', 'build', '-C', 'Release'])

    def test_workflow_uses_bounded_two_slots_on_non_mac_lanes(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    '.github/workflows/ci-standalone.yml').read_text()
        self.assertIn("HYPERCINE_STANDALONE_CTEST_JOBS: '2'", workflow)
        self.assertIn('python ci/test_ci_performance.py', workflow)
        self.assertIn('python ci/ci_performance.py prepare-linux --install', workflow)
        self.assertIn("ctest_execution_command(ctest, parallel_jobs, junit)",
                      (Path(__file__).resolve().parent / 'run_standalone.py').read_text())


class StandaloneGateTests(unittest.TestCase):
    def test_p7_audit_registrations_are_mandatory(self):
        for name in ('p7_plane_contract', 'p7_json_contract', 'p7_public_sdk_fixture'):
            with self.subTest(name=name):
                self.assertIn(name, REQUIRED)
                with self.assertRaises(ValueError):
                    registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_vc5_inspector_registrations_are_mandatory(self):
        for name in ('test_vc5_inspect', 'test_vc5_inspect_optimized',
                     'test_vc5_inspect_mutations', 'test_vc5_inspect_mutations_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_vc5_artifact_scan_registrations_are_mandatory(self):
        for name in ('test_vc5_artifact_scan', 'test_vc5_artifact_scan_optimized',
                     'test_vc5_artifact_scan_mutations', 'test_vc5_artifact_scan_mutations_optimized',
                     'test_vc5_artifact_scan_encoder', 'test_vc5_artifact_scan_encoder_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_vc5_synthetic_ledger_registrations_are_mandatory(self):
        for name in ('test_vc5_synthetic_ledger', 'test_vc5_synthetic_ledger_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_dialect_capability_proof_registration_is_required(self):
        name = 'dialect_capability_proof'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_public_cpu_wavelet_bounds_are_binding(self):
        name = 'wavelet_cpu_bounds'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_frozen_reference_and_its_negative_controls_are_mandatory(self):
        for missing in ('upstream_immutable', 'upstream_immutable_guardrails'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': name} for name in REQUIRED
                                            if name != missing]})

    def test_output_safety_gates_are_mandatory(self):
        for name in ('filmscan3_output_safety', 'filmscan3_output_transaction',
                     'p6_output_cli_integration', 'p6_output_ownership_contract',
                     'p6_output_ownership_optimized', 'filmscan3_cli_4k_ffmpeg_gate'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_internal_backend_session_gates_are_binding(self):
        for name in ('encoder_backend_selection_contract', 'encoder_backend_session_packets',
                     'encoder_wire_request_normal', 'encoder_wire_request_optimized',
                     'encoder_move_ownership',
                     'encoder_profile_session_matrix', 'overbitrate_hysteresis_sdk_sequence'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_native_planes_source_domain_gates_are_binding(self):
        # #259: both modes must stay registered, or a GPU-native request answered
        # by BGRA/CPU could be reintroduced without any gate noticing.
        for name in ('encoder_native_planes_normal', 'encoder_native_planes_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_windows_evidence_snapshot_gates_are_mandatory(self):
        for name in ('windows_sdk_corpus_contract', 'windows_sdk_snapshot_contract',
                     'windows_sdk_snapshot_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_missing_optimized_acceptance_fails(self):
        name = 'optimized_standalone_acceptance'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgb444_plane_allocation_failure_is_mandatory(self):
        name = 'rgb444_allocation_failure'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_profile_enter_contract_is_mandatory(self):
        # #46: the shared six-profile calculator is the encoder's only table
        # producer; dropping the registration must not stay green.
        name = 'profile_enter_contract'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_missing_reference_decode_contract_fails(self):
        self.assertIn('reference_decode_contract', REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED
                                       if n != 'reference_decode_contract']})

    def test_each_simd_registration_is_mandatory(self):
        for missing in ('wavelet_simd_exact', 'wavelet_simd_packets'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': name} for name in REQUIRED
                                            if name != missing]})

    def test_metal_cache_truth_matches_cmake(self):
        # CMake's variable truth rules also apply to BOOL cache entries.
        values = ('ON', 'TRUE', 'YES', 'Y', '1', '2', '0.0', 'custom',
                  'on', 'true', 'yes', '', '0', 'OFF', 'NO', 'FALSE',
                  'N', 'IGNORE', 'NOTFOUND', 'device-NOTFOUND', 'off',
                  'false', 'device-notfound')
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'truth.cmake'
            script.write_text('if(HYPERCINE_ENABLE_METAL)\n'
                              'message(STATUS "METAL_ENABLED")\n'
                              'else()\nmessage(STATUS "METAL_DISABLED")\nendif()\n')
            for value in values:
                with self.subTest(value=value):
                    result = subprocess.run(['cmake',
                        '-DHYPERCINE_ENABLE_METAL:BOOL=' + value, '-P', str(script)],
                        check=True, capture_output=True, text=True)
                    enabled = 'METAL_ENABLED' in result.stdout
                    required = required_tests({'HYPERCINE_ENABLE_METAL': value})
                    self.assertEqual('filmscan3_metal_required' in required, enabled)
                    self.assertEqual('metal_inverse26_scalar_parity' in required, enabled)
                    inventory = {'tests': [{'name': name} for name in REQUIRED]}
                    if enabled:
                        with self.assertRaises(ValueError):
                            registered_tests(inventory, required)
                    else:
                        self.assertEqual(registered_tests(inventory, required), REQUIRED)

    def test_every_baseline_registration_is_binding(self):
        for omitted in REQUIRED:
            with self.subTest(omitted=omitted), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED - {omitted}]})

    def test_encoder_capability_and_isa_gates_are_mandatory(self):
        gates = ('encoder_capability_contract', 'filmscan3_geometry_budget',
                 'wavelet_isa_session_policy', 'wavelet_isa_parallel_sessions',
                 'neon_wavelet_bitexact', 'neon_inverse_wavelet_bitexact', 'wavelet_neon_bounds',
                 'neon_concurrency_contract', 'filmscan3_cg709_neon',
                 'filmscan3_cg709_simd', 'filmscan3_quantize_simd')
        for missing in gates:
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': name} for name in REQUIRED
                                            if name != missing]})

    def test_backend_capability_matrix_registration_is_required(self):
        name = 'backend_capability_matrix'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_backend_capability_selection_registration_is_required(self):
        name = 'backend_capability_selection'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_backend_capability_refusals_registration_is_required(self):
        name = 'backend_capability_refusals'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_media_surface_registration_is_required(self):
        for name in ('media_surface_contract',
                     'media_surface_include_boundary_contract',
                     'media_surface_include_boundary_contract_optimized'):
            with self.subTest(name=name):
                self.assertIn(name, REQUIRED)
                with self.assertRaisesRegex(ValueError, name):
                    registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_media_asic_boundary_registrations_are_required(self):
        # #34 S6: dropping either Python-mode registration of the fixed-function
        # ASIC boundary would let a factory reference enter the CFHD path quietly.
        for name in ('media_asic_boundary_contract',
                     'media_asic_boundary_contract_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(missing=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_media_asic_boundary_registration_in_cmake(self):
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text(encoding='utf-8')
        for name, command in (
                ('media_asic_boundary_contract',
                 '-B "${contracts}/test_media_asic_boundary.py"'),
                ('media_asic_boundary_contract_optimized',
                 '-B -O "${contracts}/test_media_asic_boundary.py"')):
            with self.subTest(name=name):
                block = cmake.split(f'add_test(NAME {name}', 1)[1].split(')', 1)[0]
                self.assertIn(command, block)
        for required in ('tests/test_media_asic_boundary.py',
                         'tests/compatibility/asic-boundary.json',
                         'docs/architecture/MEDIA_ASIC_BOUNDARY.md'):
            self.assertIn(required, cmake)

    def test_measurement_selection_registration_is_required(self):
        # #34 S7: losing the measured-performance selection seam or its schema
        # verifier (normal and optimized) must turn the standalone gate red.
        for name in ('measured_backend_selection_contract',
                     'media_measurement_schema_contract',
                     'media_measurement_schema_contract_optimized'):
            with self.subTest(name=name):
                self.assertIn(name, REQUIRED)
                with self.assertRaisesRegex(ValueError, name):
                    registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_measurement_selection_gate_uses_marker_wrapper(self):
        # #34 S7: the C++ selection gate must print its marker only through the
        # exit-zero-checking wrapper, like the capability gates, and the Python
        # schema contract must stay bound in both Python modes.
        root = Path(__file__).resolve().parent.parent
        cmake_text = (root / 'CMakeLists.txt').read_text()
        name = 'measured_backend_selection_contract'
        target = 'test_measured_backend_selection'
        marker = 'MEDIA-MEASUREMENT-SELECTION PASS'
        block = cmake_text.split(f'add_test(NAME {name}', 1)[1]
        block = block.split(f'set_tests_properties({name}', 1)[0]
        self.assertIn('require_success_marker.cmake', block)
        self.assertIn(f'-DTEST_EXECUTABLE=$<TARGET_FILE:{target}>', block)
        self.assertIn(f'-DTEST_MARKER={marker}', block)
        self.assertNotIn(f'COMMAND {target}', block)
        properties = cmake_text.split(f'set_tests_properties({name}', 1)[1]
        properties = properties.split(')', 1)[0]
        self.assertIn(f'PASS_REGULAR_EXPRESSION "{marker}"', properties)
        self.assertNotIn(name, runner.COMPAT_COMMAND_PROPERTIES)
        for python_name in ('media_measurement_schema_contract',
                            'media_measurement_schema_contract_optimized'):
            spec = runner.REQUIRED_COMMAND_SPECS[python_name]
            self.assertIn('tests/test_measurement_artifact_contract.py', ' '.join(spec[0]))
            self.assertEqual(spec[2], 120)

    def test_cuda_measurement_benchmark_contracts_are_gpu_required(self):
        # #34 S7: the CUDA-on measurement benchmark contracts must stay inside
        # the benchmark_media_measurement block, stay GPU-required, serialize
        # on the device and never turn a missing device into a skip-as-pass.
        # They are CUDA-on registrations and are not part of REQUIRED.
        benchmarks = (Path(__file__).resolve().parent.parent / 'benchmarks'
                      / 'CMakeLists.txt').read_text()
        self.assertIn('if(HYPERCINE_BUILD_TESTS AND TARGET benchmark_media_measurement)',
                      benchmarks)
        block = benchmarks.split(
            'if(HYPERCINE_BUILD_TESTS AND TARGET benchmark_media_measurement)', 1)[1]
        block = block.split('endif()', 1)[0]
        for name in ('media_measurement_artifact_contract',
                     'media_measurement_real_artifact_contract'):
            with self.subTest(name=name):
                self.assertIn(f'add_test(NAME {name}', block)
                properties = block.split(f'set_tests_properties({name}', 1)[1].split(')', 1)[0]
                self.assertIn('gpu-required', properties)
                self.assertIn('RUN_SERIAL TRUE', properties)
                self.assertNotIn('SKIP_RETURN_CODE', properties)
                self.assertNotIn(name, REQUIRED)

    def test_backend_capability_gates_require_exit_zero_and_marker(self):
        # #653: PASS_REGULAR_EXPRESSION alone makes CTest ignore a failing exit
        # code once the marker matches. The registrations must run the wrapper
        # that prints the marker only after exit 0 and a marker hit, and must
        # keep the marker property it checks.
        root = Path(__file__).resolve().parent.parent
        cmake_text = (root / 'CMakeLists.txt').read_text()
        self.assertTrue((root / 'cmake' / 'require_success_marker.cmake').is_file())
        gates = (
            ('backend_capability_matrix', 'test_backend_capability_matrix',
             'CAPABILITY-MATRIX PASS'),
            ('backend_capability_selection', 'test_backend_capability_selection',
             'CAPABILITY-SELECTION PASS'),
            ('backend_capability_refusals', 'test_backend_capability_refusals',
             'CAPABILITY-REFUSALS PASS'),
        )
        for name, target, marker in gates:
            with self.subTest(name=name):
                block = cmake_text.split(f'add_test(NAME {name}', 1)[1]
                block = block.split(f'set_tests_properties({name}', 1)[0]
                self.assertIn('require_success_marker.cmake', block)
                self.assertIn(f'-DTEST_EXECUTABLE=$<TARGET_FILE:{target}>', block)
                self.assertIn(f'-DTEST_MARKER={marker}', block)
                self.assertNotIn(f'COMMAND {target}', block)
                properties = cmake_text.split(f'set_tests_properties({name}', 1)[1]
                properties = properties.split(')', 1)[0]
                self.assertIn(f'PASS_REGULAR_EXPRESSION "{marker}"', properties)

    def test_marker_wrapper_rejects_exit_one_even_with_marker(self):
        # Real negative controls for the wrapper itself. CMake -P is the child so
        # the test stays portable and needs no codec build. A child that exits 1
        # after printing the marker, or exits 0 without the marker, must fail;
        # on failure the marker must be redacted so PASS_REGULAR_EXPRESSION on
        # the outer CTest registration cannot match a failed child.
        cmake = shutil.which('cmake')
        self.assertIsNotNone(cmake, 'cmake is required to verify the marker wrapper')
        root = Path(__file__).resolve().parent.parent
        wrapper = root / 'cmake' / 'require_success_marker.cmake'
        marker = 'CAPABILITY-MATRIX PASS'
        cases = (
            ('success',
             'execute_process(COMMAND "${CMAKE_COMMAND}" -E echo '
             '"CAPABILITY-MATRIX PASS")\n', True),
            ('exit-one-with-marker',
             'execute_process(COMMAND "${CMAKE_COMMAND}" -E echo '
             '"CAPABILITY-MATRIX PASS")\n'
             'message(FATAL_ERROR "forced exit 1")\n', False),
            ('exit-zero-without-marker',
             'execute_process(COMMAND "${CMAKE_COMMAND}" -E echo '
             '"something else")\n', False),
        )
        for label, script, success in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temp:
                fake = Path(temp) / 'fake_gate.cmake'
                fake.write_text(script, encoding='utf-8')
                result = subprocess.run(
                    [cmake, f'-DTEST_EXECUTABLE={cmake}',
                     f'-DTEST_ARGUMENTS=-P;{fake}', f'-DTEST_MARKER={marker}',
                     '-DTEST_NAME=negative-control', '-P', str(wrapper)],
                    capture_output=True, text=True, timeout=60)
                output = result.stdout + result.stderr
                if success:
                    self.assertEqual(result.returncode, 0, output)
                    # CMake message() writes to stderr; CTest's marker property
                    # matches the combined stdout/stderr output.
                    self.assertIn(marker, output)
                else:
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertNotIn(marker, output)

    def test_metal_4k_gate_invokes_mandatory_metal_binary(self):
        # Reviewable source guard: otherwise a green FFmpeg 4K decode could be CPU-only.
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        gate = cmake.split('add_test(NAME filmscan3_metal_4k_ffmpeg_gate', 1)[1]
        gate = gate.split('set_tests_properties(filmscan3_metal_4k_ffmpeg_gate', 1)[0]
        self.assertIn('--encoder $<TARGET_FILE:hypercine_encode_filmscan3_metal>', gate)
        self.assertNotIn('--encoder $<TARGET_FILE:hypercine_encode_filmscan3>', gate)
        self.assertIn('HYPERCINE_METAL_AUDIT=1', cmake)

    def test_cuda_session_gate_is_gpu_required_and_inside_cuda_block(self):
        # #259 step 2. The strict standalone inventory deliberately refuses a
        # CUDA-on tree, so this registration cannot be expressed as a REQUIRED
        # entry: it is checked at the source instead. Losing the gate, moving it
        # out of the CUDA block, or making it skippable must fail here.
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        registration = 'add_test(NAME encoder_cuda_session_packets COMMAND test_encoder_cuda_session)'
        self.assertIn(registration, cmake)
        properties = cmake.split('set_tests_properties(encoder_cuda_session_packets', 1)[1]
        properties = properties.split(')', 1)[0]
        self.assertIn('gpu-required', properties)
        self.assertIn('RUN_SERIAL TRUE', properties)
        self.assertNotIn('SKIP_RETURN_CODE', properties)
        # The gate must sit in the CUDA branch, not in the shared standalone block.
        cuda_block = cmake.split('# Issue #259 step 2: the same capability-gated session', 1)
        self.assertEqual(len(cuda_block), 2, 'CUDA session gate lost its CUDA guard')
        self.assertTrue(cuda_block[0].rstrip().endswith('if(HYPERCINE_ENABLE_CUDA)'))
        block = cuda_block[1].split('endif()', 1)[0]
        self.assertIn(registration, block)

    def test_cuda_profile_measurement_is_gpu_required_and_guarded(self):
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        block = cmake.split('# Issue #259 step 2: the same capability-gated session', 1)[1].split('endif()', 1)[0]
        registration = 'add_test(NAME encoder_cuda_profile_matrix COMMAND test_encoder_cuda_profile_matrix)'
        self.assertIn(registration, block)
        properties = block.split('set_tests_properties(encoder_cuda_profile_matrix', 1)[1].split(')', 1)[0]
        self.assertIn('gpu-required', properties)
        self.assertIn('RUN_SERIAL TRUE', properties)
        self.assertNotIn('SKIP_RETURN_CODE', properties)

    def test_cuda_native_planes_gate_is_gpu_required_and_guarded(self):
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        block = cmake.split('# Issue #259 step 2: the same capability-gated session', 1)[1].split('endif()', 1)[0]
        registration = 'add_test(NAME encoder_cuda_native_planes COMMAND test_encoder_cuda_native_planes)'
        self.assertIn(registration, block)
        properties = block.split('set_tests_properties(encoder_cuda_native_planes', 1)[1].split(')', 1)[0]
        self.assertIn('gpu-required', properties)
        self.assertIn('RUN_SERIAL TRUE', properties)
        self.assertNotIn('SKIP_RETURN_CODE', properties)

    def test_cuda_backend_proof_is_gpu_required_and_guarded(self):
        # Issue #34 slice S5: the native CUDA backend proof must stay inside the
        # CUDA block, stay GPU-required and never turn a missing device into a
        # skip-as-pass. It is a CUDA-on registration and is not in REQUIRED.
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        block = cmake.split('# Issue #259 step 2: the same capability-gated session', 1)[1].split('endif()', 1)[0]
        registration = 'add_test(NAME encoder_cuda_backend_proof COMMAND test_encoder_cuda_backend_proof)'
        self.assertIn(registration, block)
        properties = block.split('set_tests_properties(encoder_cuda_backend_proof', 1)[1].split(')', 1)[0]
        self.assertIn('gpu-required', properties)
        self.assertIn('RUN_SERIAL TRUE', properties)
        self.assertNotIn('SKIP_RETURN_CODE', properties)
        self.assertNotIn('encoder_cuda_backend_proof', REQUIRED)

    def test_vulkan_packet_parity_registration_tracks_the_backend(self):
        name = 'vulkan_packet_parity'
        self.assertNotIn(name, REQUIRED)
        self.assertNotIn(name, required_tests({'HYPERCINE_ENABLE_VULKAN': 'OFF'}))
        required = required_tests({'HYPERCINE_ENABLE_VULKAN': 'ON'})
        self.assertIn(name, required)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in required - {name}]}, required)

    def test_metal_enabled_requires_all_existing_metal_gates(self):
        cache = {'HYPERCINE_ENABLE_METAL': 'ON'}
        required = required_tests(cache)
        metal = {'filmscan3_metal_required', 'filmscan3_metal_autonomous_manifest',
                 'filmscan3_metal_sequence_manifest', 'filmscan3_metal_external_decode',
                 'filmscan3_metal_4k_ffmpeg_gate', 'filmscan3_metal_4k_encoder',
                 'filmscan3_metal_multisession', 'filmscan3_metal_geometry_matrix',
                 'encoder_metal_session_packets', 'encoder_metal_profile_matrix',
                 'filmscan3_metal_workspace', 'filmscan3_metal_workspace_peak',
                 'metal_inverse26_scalar_parity'}
        self.assertEqual(required - REQUIRED, metal)
        for omitted in metal:
            with self.subTest(omitted=omitted), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in required - {omitted}]}, required)
        self.assertEqual(required_tests({'HYPERCINE_ENABLE_METAL': 'OFF'}), REQUIRED)

    def test_metal_inverse26_registration_is_bound_only_under_metal(self):
        name = 'metal_inverse26_scalar_parity'
        build = Path('/work/build')

        def document():
            return {'tests': [{
                'name': name,
                'command': [str(build / 'test_metal_inverse26')],
                'properties': [
                    {'name': 'LABELS', 'value': ['metal', 'gpu-required']},
                    {'name': 'TIMEOUT', 'value': 600},
                    {'name': 'SKIP_RETURN_CODE', 'value': 77},
                ],
            }]}

        runner.validate_metal_inverse26_registration(document(), build)
        # No Metal branch: absent registration is not an error.
        runner.validate_metal_inverse26_registration({'tests': []}, build, enabled=False)
        with self.assertRaisesRegex(ValueError, name):
            runner.validate_metal_inverse26_registration({'tests': []}, build)

        def entry(mutator):
            doc = document()
            mutator(doc['tests'][0])
            return doc

        mutations = (
            ('target', lambda t: t.__setitem__('command', [str(build / 'other_target')])),
            ('command-extra', lambda t: t['command'].append('extra')),
            ('labels-missing', lambda t: t['properties'][0].__setitem__('value', ['metal'])),
            ('labels-extra', lambda t: t['properties'][0].__setitem__(
                'value', ['metal', 'gpu-required', 'extra'])),
            ('labels-other', lambda t: t['properties'][0].__setitem__('value', ['metal', 'contract'])),
            ('timeout', lambda t: t['properties'][1].__setitem__('value', 601)),
            ('timeout-bool', lambda t: t['properties'][1].__setitem__('value', True)),
            ('skip', lambda t: t['properties'][2].__setitem__('value', 0)),
            ('skip-string', lambda t: t['properties'][2].__setitem__('value', '77')),
        )
        for label, mutator in mutations:
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, name):
                runner.validate_metal_inverse26_registration(entry(mutator), build)

        duplicate = document()
        duplicate['tests'].append(copy.deepcopy(duplicate['tests'][0]))
        with self.assertRaisesRegex(ValueError, name):
            runner.validate_metal_inverse26_registration(duplicate, build)

    def test_metal_inverse26_cmake_registration_and_skip_are_guarded(self):
        root = Path(__file__).resolve().parent.parent
        name = 'metal_inverse26_scalar_parity'
        registration = 'add_test(NAME metal_inverse26_scalar_parity COMMAND test_metal_inverse26)'
        self.assertNotIn(name, REQUIRED)
        self.assertNotIn(name, required_tests({'HYPERCINE_ENABLE_METAL': 'OFF'}))
        self.assertIn(name, required_tests({'HYPERCINE_ENABLE_METAL': 'ON'}))
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED]},
                             required_tests({'HYPERCINE_ENABLE_METAL': 'ON'}))
        cmake = (root / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertIn('add_executable(test_metal_inverse26 tests/test_metal_inverse26.cpp)', cmake)
        self.assertIn(registration, cmake)
        metal_blocks = cmake.split('if(HYPERCINE_ENABLE_METAL)')[1:]
        self.assertTrue(any(registration in block.split('endif()', 1)[0]
                            for block in metal_blocks))
        properties = (cmake.split(f'set_tests_properties({name}', 1)[1]
                      .split(')', 1)[0])
        for token in ('metal', 'gpu-required', 'TIMEOUT 600', 'SKIP_RETURN_CODE 77'):
            self.assertIn(token, properties)
        test_source = (root / 'tests' / 'test_metal_inverse26.cpp').read_text(encoding='utf-8')
        self.assertIn('SKIP: no Metal device', test_source)
        self.assertIn('return 77;', test_source)

    def test_configured_original_corpora_are_binding(self):
        for key, expected in (
            ('HYPERCINE_REFERENCE_CORPUS_ROOT', {'windows_reference_binaries', 'filmscan3_actual_tier_a'}),
            ('HYPERCINE_FS3_SEQUENCE_ROOT', {'filmscan3_actual_sequence'}),
        ):
            cache = {key: 'corpus'}
            required = required_tests(cache)
            self.assertEqual(required - REQUIRED, expected)
            with self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED]}, required)
            cache['HYPERCINE_ENABLE_METAL'] = 'ON'
            metal_required = required_tests(cache)
            for name in expected - {'windows_reference_binaries'}:
                self.assertIn(name.replace('filmscan3_', 'filmscan3_metal_'), metal_required)
        self.assertEqual(required_tests({}), REQUIRED)

    def test_apple_target_must_match_declared_native_architecture(self):
        for architecture in ('', 'x86_64', 'arm64;x86_64', 'arm64e'):
            with self.subTest(architecture=architecture), self.assertRaises(ValueError):
                validate_architecture({'CMAKE_OSX_ARCHITECTURES': architecture}, 'Darwin', 'arm64')
        validate_architecture({'CMAKE_OSX_ARCHITECTURES': 'arm64'}, 'Darwin', 'arm64')
        validate_architecture({}, 'Linux', 'x86_64')
        validate_architecture({}, 'Windows', 'x86_64')

    def test_failed_preflight_removes_stale_pass_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            build = Path(directory)
            names = ('standalone-gate.json', 'standalone-results.xml', 'registered-tests.json')
            for name in names:
                (build / name).write_text('stale PASS')
            (build / 'diagnostic.log').write_text('retain diagnostics')
            with patch('sys.argv', ['run_standalone.py', '--build-dir', str(build),
                                    '--system', 'Darwin', '--machine', 'arm64']), \
                 patch.object(runner.platform, 'system', return_value='Linux'), \
                 self.assertRaises(ValueError):
                main()
            self.assertTrue(all(not (build / name).exists() for name in names))
            self.assertTrue((build / 'diagnostic.log').exists())
            invalidate_results(build)  # Also safe before any results exist.

    def test_windows_qualification_contracts_are_required(self):
        for name in ('qualification_report_contract', 'cuda_output_dir_platform_contract',
                     'windows_reference_process_contract'):
            self.assertIn(name, REQUIRED)
            with self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_unit_only_inventory_fails(self):
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': 'standalone_color'}]})

    def test_missing_external_decode_fails(self):
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != 'standalone_external_decode']})

    def test_missing_gop2_integrity_fails(self):
        self.assertIn('gop2_reference_inventory_integrity', REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED
                                       if n != 'gop2_reference_inventory_integrity']})

    def test_missing_gop2_stage_contract_fails(self):
        self.assertIn('gop2_original_stage_contract', REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED
                                       if n != 'gop2_original_stage_contract']})
    def test_rgb444_probe_is_mandatory(self):
        # A green full suite must never silently omit the structural RGB444 gate.
        name = 'rgb444_packet_probe'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgb444_p12_quality_registrations_are_mandatory(self):
        # #37: losing the measured p12 table would let the encoder fall back to
        # the p10 YUV quantizers without any failing test.
        for name in ('rgb444_p12_quality_table', 'rgb444_p12_quality_pin'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgb444_p12_reference_registration_is_mandatory(self):
        # #17 S2: losing the synthetic reference would let the pinned hashes,
        # geometry and G/R/B source mapping vanish from the standalone gate.
        name = 'rgb444_p12_reference'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgba4444_identity_registration_is_mandatory(self):
        # #18: losing the identity gate would let a three-plane packet be
        # labelled RGBA_4444 from the tag alone, with the decoder's downgrade
        # asserted nowhere.
        name = 'rgba4444_family_identity'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgba4444_reference_report_registration_is_mandatory(self):
        # #18 S4: losing the reference-report gate would let the committed
        # synthetic RGBA4444 artifact drift from its fixture regeneration or
        # silently drop a not_claimed exclusion (alpha semantics, pixel parity,
        # production acceptance).
        name = 'rgba4444_reference_report'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgba4444_f1_alpha_binding_registration_is_mandatory(self):
        # #18/#36: losing the hash binding would let the three original
        # FilmScan1 packets disappear from the gate, or let an unqualified
        # prescale word be treated as an alpha contract.
        name = 'rgba4444_f1_alpha_binding'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_descale_contract_registrations_are_mandatory(self):
        # #144: the oracle grades a later C++ unit, and the mutation harness
        # is what shows its rules are load-bearing instead of compared with a
        # same-author alternative. Losing either registration would restore
        # exactly the gap slice 1 exists to close.
        for name in ('spatial_descale_contract', 'spatial_descale_contract_optimized',
                     'spatial_descale_contract_mutations',
                     'spatial_descale_contract_mutations_optimized'):
            with self.subTest(name=name):
                self.assertIn(name, REQUIRED)
                with self.assertRaisesRegex(ValueError, name):
                    registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_both_geometry_checks_must_be_registered(self):
        for name in ('extreme_geometry_c0_arithmetic', 'extreme_geometry_c0_report'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_real_report_artifact_registration_is_mandatory(self):
        name = 'windows_reference_report_artifact'
        self.assertIn(name, REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_public_report_provenance_registration_is_mandatory(self):
        name = 'windows_reference_report_provenance'
        self.assertIn(name, REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_complete_inventory(self):
        self.assertEqual(registered_tests({'tests': [{'name': n} for n in REQUIRED]}), REQUIRED)

    def test_rg48_contract_registrations_are_mandatory(self):
        for missing in ('rgb444_frame_storage', 'rgb444_frame_rejection',
                        'rgb444_rg48_import', 'rgb444_rg48_rejection',
                        'rgb444_rg48_replay_contract',
                        'rgb444_rg48_allocation_failure'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != missing]})

    def test_merged_scalar_and_gop2_inventory_is_mandatory(self):
        # A merge that drops either lane must fail even if its other tests pass.
        merged = {'gop2_original_stage_contract', 'gop2_reference_inventory_integrity',
                  'scalar_inverse_arithmetic', 'scalar_inverse_rejection',
                  'scalar_inverse_vectors', 'scalar_inverse_replay_contract',
                  'scalar_inverse_oracle_derivation_contract'}
        merged |= {'scalar_inverse_graph_workers_' + str(w) for w in (1, 2, 4, 16)}
        self.assertTrue(merged <= REQUIRED)
        for missing in sorted(merged):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != missing]})

    def test_each_shared_contract_registration_is_mandatory(self):
        # These contracts are registered through hypercine_register_sdk_free_contracts()
        # or the merged P4 geometry block; dropping any single registration must
        # fail the gate, not shrink it back to the old green inventory.
        for missing in ('test_reference_release_inventory', 'test_compare_sdk_oracle',
                        'test_compare_sdk_oracle_optimized',
                        'test_generation_control', 'test_generation_control_optimized',
                        'test_rca159_witness_contract',
                        'filmscan3_geometry_reference_p10'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != missing]})

    def check_xml(self, xml, names, expect_error):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'result.xml'
            path.write_text(xml)
            if expect_error:
                with self.assertRaises(ValueError):
                    completed_tests(path, names)
            else:
                self.assertEqual(completed_tests(path, names), len(names))

    def test_skipped_disabled_failed_or_missing_results_fail(self):
        for body in ('<skipped/>', '<failure/>', '<error/>'):
            self.check_xml('<testsuite><testcase name="decode" status="run">'+body+'</testcase></testsuite>', {'decode'}, True)
        self.check_xml('<testsuite><testcase name="decode" status="notrun"/></testsuite>', {'decode'}, True)
        self.check_xml('<testsuite/>', {'decode'}, True)
        self.check_xml('<testsuite><testcase name="decode" status="run"/><testcase name="decode" status="run"/></testsuite>', {'decode'}, True)

    def test_windows_autocrlf_preserves_pinned_reference_bytes(self):
        root = Path(__file__).resolve().parents[1]
        provenance = json.loads((root/'tests/reference_corpus/import_provenance.json').read_text())
        # load_manifest verifies these two imported manifests and the generator.
        # The schema has since evolved for the quality exporter (PR #27).
        manifests = {'tests/reference_corpus/manifest.json',
                     'tests/reference_corpus/phase3a_1080p_120_manifest.json'}
        files = [f for f in provenance['files'] if f['path'] in manifests]
        self.assertEqual({f['path'] for f in files}, manifests)
        files += [provenance['portable_generator']]
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory).as_posix() + '/'
            subprocess.run(['git', '-c', 'core.autocrlf=true', 'checkout-index',
                            '--prefix=' + prefix, '--'] + [f['path'] for f in files],
                           cwd=root, check=True)
            for record in files:
                data = (Path(directory)/record['path']).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), record['sha256'], record['path'])

    def test_completed_pass(self):
        self.check_xml('<testsuite><testcase name="decode" status="run"/></testsuite>', {'decode'}, False)


if __name__ == '__main__':
    unittest.main()
