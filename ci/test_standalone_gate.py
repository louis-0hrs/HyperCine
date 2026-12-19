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
                           {'name': 'TIMEOUT', 'value': 60}]}]}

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
                    'timeout-int': lambda tests: tests[0]['properties'][1].__setitem__('value', 61),
                    'timeout-float': lambda tests: tests[0]['properties'][1].__setitem__('value', 60.5),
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
        self.assertIn('TIMEOUT 60', properties)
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
        'docs/validation/extreme-geometry-c0.json',
        'tests/fixtures/macos-filmscan3/manifest.json',
        'tests/test_cuda_output_dir_platform.py',
    )

    def test_required_command_source_paths_are_complete(self):
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 135)
        paths = source_guard.required_command_source_paths(runner.REQUIRED_COMMAND_SPECS)
        self.assertEqual(len(paths), 64)
        self.assertEqual(len(set(paths)), 64)
        self.assertEqual(paths, tuple(sorted(paths)))
        self.assertEqual(sum(path.endswith('.py') for path in paths), 60)
        self.assertEqual(sum(path.endswith('.json') for path in paths), 4)
        self.assertNotIn('..', paths)
        self.assertFalse(any(Path(path).is_absolute() or '\\' in path for path in paths))
        self.assertIn('docs/validation/extreme-geometry-c0.json', paths)
        self.assertIn('docs/validation/macos-decode-p7/public-sdk-fixture.json', paths)
        for path in paths:
            self.assertTrue((self.root / path).is_file(), path)
        guarded = set(self.legacy_guarded_sources)
        self.assertEqual(len(guarded), 6)
        self.assertTrue(guarded <= set(paths))
        self.assertEqual(len(set(paths) - guarded), 58)
        for path_class in (PurePosixPath, PureWindowsPath):
            with self.subTest(path_class=path_class.__name__):
                self.assertEqual(
                    source_guard.required_command_source_paths(
                        runner.REQUIRED_COMMAND_SPECS, path_class),
                    paths)
        self.assertEqual(source_guard.check_required_command_sources(self.root), 64)
        result = subprocess.run(
            [sys.executable, '-B',
             str(self.root / 'ci' / 'check_required_command_sources.py'), str(self.root)],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'Required standalone command sources: 64')
        self.assertEqual(result.stderr, '')

    def test_missing_or_directory_command_source_is_refused(self):
        paths = source_guard.required_command_source_paths()
        self.assertEqual(len(paths), 64)
        for relative in self.representative_sources:
            self.assertIn(relative, paths)
        helper = self.root / 'ci' / 'check_required_command_sources.py'
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            for relative in paths:
                target = tree.joinpath(*relative.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('placeholder\n', encoding='utf-8')
            self.assertEqual(source_guard.check_required_command_sources(tree), 64)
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
            'cpu_isa_selection', 'rgb444_rg48_allocation_failure',
            'windows_reference_report_artifact', 'qualification_report_contract',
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

    def test_required_command_coverage_and_runner_order(self):
        already = (set(runner.VC5_TEST_SPECS) | {'standalone_gate_guardrails'}
                   | set(runner.COMPAT_COMMAND_PROPERTIES))
        remaining = set(runner.REQUIRED) - already
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 135)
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


class RequiredCommandFixtureSourceTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent
    fixture_sources = {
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

    def test_five_non_file_command_source_paths_are_present(self):
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 135)
        bindings = self.command_source_bindings()
        paths = sorted(bindings)
        self.assertEqual(len(paths), 69)
        self.assertNotIn('..', paths)
        self.assertFalse(any(Path(path).is_absolute() or '\\' in path for path in paths))
        py_json = tuple(path for path in paths if path.endswith(('.py', '.json')))
        self.assertEqual(len(py_json), 64)
        self.assertEqual(sum(path.endswith('.py') for path in py_json), 60)
        self.assertEqual(sum(path.endswith('.json') for path in py_json), 4)
        self.assertEqual(
            py_json, source_guard.required_command_source_paths(runner.REQUIRED_COMMAND_SPECS))
        remaining = tuple(path for path in paths if path not in py_json)
        self.assertEqual(remaining, tuple(sorted(self.fixture_sources)))
        self.assertEqual(len(remaining), 5)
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

    def test_five_fixture_paths_keep_their_command_bindings(self):
        bindings = self.command_source_bindings()
        expected = {path: set(names) for path, names in self.fixture_sources.items()}
        self.assertEqual({path: bindings[path] for path in expected}, expected)
        commands = set().union(*expected.values())
        self.assertEqual(len(commands), 5)
        self.assertTrue(commands <= set(runner.REQUIRED_COMMAND_SPECS))
        self.assertEqual(sum(len(bindings[path]) for path in expected), 6)
        occurrences = 0
        for name in commands:
            for template in runner.REQUIRED_COMMAND_SPECS[name][0]:
                for match in source_guard.SOURCE_PATTERN.finditer(template):
                    relative = match.group(1).lstrip('/')
                    if source_guard.normalize_command_source(relative) in expected:
                        occurrences += 1
        self.assertEqual(occurrences, 6)
        self.assertFalse(set(expected) & set(source_guard.required_command_source_paths()))


class RequiredCommandFixtureSourceGuardTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent
    fixture_files = (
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

    def test_five_fixture_source_paths_and_their_kinds_are_complete(self):
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 135)
        with_path = root_tokens = 0
        for templates, _labels, _timeout in runner.REQUIRED_COMMAND_SPECS.values():
            for template in templates:
                for group in re.findall(r'\{source\}(/[^{}\s]*)?', template):
                    if group:
                        with_path += 1
                    else:
                        root_tokens += 1
        self.assertEqual((with_path, root_tokens), (95, 2))
        source_paths = self.all_source_paths()
        self.assertEqual(len(source_paths), 69)
        py_json = source_guard.required_command_source_paths(runner.REQUIRED_COMMAND_SPECS)
        self.assertEqual(len(py_json), 64)
        self.assertEqual(sum(path.endswith('.py') for path in py_json), 60)
        self.assertEqual(sum(path.endswith('.json') for path in py_json), 4)
        remaining = source_paths - set(py_json)
        expected = set(self.fixture_files) | set(self.fixture_directories)
        self.assertEqual(remaining, expected)
        self.assertEqual(len(remaining), 5)
        entries = fixture_guard.required_command_fixture_source_paths(
            runner.REQUIRED_COMMAND_SPECS)
        self.assertEqual(len(entries), 5)
        self.assertEqual(tuple(sorted(path for path, _directory in entries if _directory)),
                         tuple(sorted(self.fixture_directories)))
        self.assertEqual(tuple(sorted(path for path, directory in entries if not directory)),
                         tuple(sorted(self.fixture_files)))
        self.assertEqual(tuple(path for path, _directory in entries), tuple(sorted(remaining)))
        self.assertEqual(sum(directory for _path, directory in entries), 2)
        self.assertEqual(sum(not directory for _path, directory in entries), 3)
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
        self.assertEqual(len(commands), 5)
        self.assertTrue(commands <= set(runner.REQUIRED_COMMAND_SPECS))
        self.assertEqual(occurrences, 6)
        self.assertEqual(sum(len(names) for names in bindings.values()), 6)
        self.assertFalse(remaining & set(py_json))
        self.assertEqual(len(remaining | set(py_json)), 69)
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
            fixture_guard.check_required_command_fixture_sources(self.root), 5)
        result = subprocess.run(
            [sys.executable, '-B',
             str(self.root / 'ci' / 'check_required_command_fixture_sources.py'),
             str(self.root)],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         'Required standalone command fixture sources: 5')
        self.assertEqual(result.stderr, '')

    def test_missing_or_wrong_type_fixture_source_is_refused(self):
        py_json = source_guard.required_command_source_paths()
        entries = fixture_guard.required_command_fixture_source_paths()
        self.assertEqual(len(py_json), 64)
        self.assertEqual(len(entries), 5)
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
                fixture_guard.check_required_command_fixture_sources(tree), 5)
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
        self.assertEqual(len(self.FIXTURE_FILES), 3)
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
    TOTAL_FIXTURE_PATHS = 5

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

    def test_five_fixture_paths_are_safe_symlink_free_and_inside_the_repository(self):
        self.assertEqual(len(self.FIXTURE_PATHS), 5)
        self.assertEqual(sum(kind == 'file' for kind in self.FIXTURE_PATHS.values()), 3)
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
        self.assertEqual(len(targets), 5)
        self.assertEqual(len(set(targets)), 5)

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
        self.assertEqual(len(combined), 35)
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
    specifications = 135
    fixture_files = 3
    fixture_directories = 2
    fixture_paths = 5
    literal_sets = 4
    path_literals = 20
    file_literals = 12
    directory_literals = 8
    pairwise_comparisons = 6
    source_tokens = 97
    path_tokens = 95
    root_token_count = 2
    py_json_paths = 64
    py_paths = 60
    json_paths = 4
    unique_paths = 69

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

    def test_source_tokens_are_95_paths_and_two_root_tokens(self):
        specs = runner.REQUIRED_COMMAND_SPECS
        self.assertEqual(len(specs), 135)
        with_path, roots, other = self.source_token_bindings(specs)
        self.assertEqual((len(with_path), len(roots), other), (95, 2, 0))
        self.assertEqual(len(with_path) + len(roots) + other, 97)
        unique = tuple(sorted(set(with_path)))
        py_json = tuple(path for path in unique if path.endswith(('.py', '.json')))
        fixture = tuple(path for path in unique if path not in set(py_json))
        self.assertEqual((len(unique), len(py_json), len(fixture)), (69, 64, 5))
        self.assertEqual(len(unique), len(py_json) + len(fixture))
        self.assertEqual((sum(path.endswith('.py') for path in py_json),
                          sum(path.endswith('.json') for path in py_json)), (60, 4))
        entries = fixture_guard.required_command_fixture_source_paths(specs)
        files = tuple(path for path, directory in entries if not directory)
        directories = tuple(path for path, directory in entries if directory)
        self.assertEqual((len(files), len(directories)), (3, 2))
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
        self.assertEqual((len(occurrences), sum(occurrences.values())), (5, 6))
        self.assertEqual(len(fixture_set), 5)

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
            (135, 97, 95, 2, 0, 69, 64, 60, 4, 5, 3, 2, 4, 20, 12, 8, 6, 5, 6))
        self.assertEqual(len(literals), 4)
        for paths, files, directories in literals:
            self.assertEqual((len(paths), len(files), len(directories)), (5, 3, 2))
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
        self.assertEqual(len(source.fixture_sources), 5)
        self.assertEqual(len(source.fixture_directories), 2)
        self.assertEqual(len(guard.fixture_files), 3)
        self.assertEqual(len(guard.fixture_directories), 2)
        self.assertEqual(len(content.FIXTURE_FILES), 3)
        self.assertEqual(len(content.FIXTURE_DIRECTORIES), 2)
        self.assertEqual(len(hygiene.FIXTURE_PATHS), 5)
        self.assertEqual(sum(kind == 'file' for kind in hygiene.FIXTURE_PATHS.values()), 3)
        self.assertEqual(sum(kind == 'directory' for kind in hygiene.FIXTURE_PATHS.values()), 2)
        self.assertEqual(len(content.FIXTURE_FILE_CONTENT), 3)
        self.assertEqual(set(content.FIXTURE_FILE_CONTENT), set(content.FIXTURE_FILES))
        self.assertEqual(set(self.root_tokens.values()) & set(literals[0][0]), set())
        self.assertEqual(set(self.root_tokens.values()) & set(derived[0]), set())
        entries = fixture_guard.required_command_fixture_source_paths(specs)
        self.assertEqual(len(entries), 5)
        self.assertEqual(sum(directory for _path, directory in entries), 2)
        self.assertEqual(sum(not directory for _path, directory in entries), 3)
        self.assertEqual(len(source.command_source_bindings()), 69)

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
                          counts['path_literals']), (97, 4, 20))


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
            684566,
            '8c995f2c86dffadb67c6964d11b1f92921699165f7aeda4253b29c8ff60efd0f',
        ),
        'tests/reference_corpus/phase3a_1080p_120_manifest.json': (
            1457069,
            'ebe40fcf14bf35847d4be2990051d0675cb8f7dd38e91d83a584c60fdbf0b865',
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
        if len(paths) != 3 or total_bytes != 2153676:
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
            'targets': 3, 'bytes': 2153676,
            'sizes': (12041, 684566, 1457069),
            'digests': (
                '14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672',
                '8c995f2c86dffadb67c6964d11b1f92921699165f7aeda4253b29c8ff60efd0f',
                'ebe40fcf14bf35847d4be2990051d0675cb8f7dd38e91d83a584c60fdbf0b865',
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
                '8c995f2c86dffadb67c6964d11b1f92921699165f7aeda4253b29c8ff60efd0f',
            'tests/reference_corpus/manifest.schema.json':
                '1a923ebc709651333987c0f3cb00af3e596391ad5a89b13c08f7bfb7447017a3',
            'tests/reference_corpus/phase3a_1080p_120_manifest.json':
                'ebe40fcf14bf35847d4be2990051d0675cb8f7dd38e91d83a584c60fdbf0b865',
        })
        self.assertEqual(targets['sizes'], (12041, 684566, 1457069))
        self.assertEqual(sum(targets['sizes']), 2153676)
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
            'fab5482814a29b808dd5e591b57ae46d886ccd2b72cea1f200d95be1469e4aa6',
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
            684566,
            '8c995f2c86dffadb67c6964d11b1f92921699165f7aeda4253b29c8ff60efd0f',
            1,
        ),
        'tests/reference_corpus/phase3a_1080p_120_manifest.json': (
            1457069,
            'ebe40fcf14bf35847d4be2990051d0675cb8f7dd38e91d83a584c60fdbf0b865',
            1,
        ),
    }
    PROVENANCE_RECORDS = {
        'tests/reference_corpus/manifest.json':
            '8c995f2c86dffadb67c6964d11b1f92921699165f7aeda4253b29c8ff60efd0f',
        'tests/reference_corpus/manifest.schema.json':
            '1a923ebc709651333987c0f3cb00af3e596391ad5a89b13c08f7bfb7447017a3',
        'tests/reference_corpus/phase3a_1080p_120_manifest.json':
            'ebe40fcf14bf35847d4be2990051d0675cb8f7dd38e91d83a584c60fdbf0b865',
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
                'fab5482814a29b808dd5e591b57ae46d886ccd2b72cea1f200d95be1469e4aa6',
            'tests/reference_corpus/manifest.schema.json': self.UNBOUND_ACTUAL,
            'tests/reference_corpus/README.md':
                '2ac4dacd01d76e4bc10f4a83fc4f0c47616ca55f23fe193411efbf0f3651927e',
            'tests/reference_corpus/manifest.json':
                '8c995f2c86dffadb67c6964d11b1f92921699165f7aeda4253b29c8ff60efd0f',
            'tests/reference_corpus/phase3a_1080p_120_manifest.json':
                'ebe40fcf14bf35847d4be2990051d0675cb8f7dd38e91d83a584c60fdbf0b865',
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


class RequiredCommandDocsEvidenceContentTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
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
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'
    PREFIX = 'Docs evidence content'

    @classmethod
    def require(cls, condition, message):
        if not condition:
            raise ValueError(cls.PREFIX + ' ' + message)

    @classmethod
    def require_hex(cls, value, length, message):
        cls.require(
            isinstance(value, str) and len(value) == length
            and all(character in '0123456789abcdef' for character in value),
            message)

    @staticmethod
    def content_file_parts(relative):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or '\\' in relative
                or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError(
                'Docs evidence content file path is unsafe: ' + label)
        return parts

    @classmethod
    def normalize_content_file_bytes(cls, relative, raw):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(raw, bytes):
            raise ValueError(
                'Docs evidence content file content is not bytes: ' + label)
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError(
                'Docs evidence content file is a Git LFS pointer: ' + label)
        if raw.count(b'\r') != raw.count(b'\r\n'):
            raise ValueError(
                'Docs evidence content file has a lone carriage return: '
                + label)
        data = raw.replace(b'\r\n', b'\n')
        if raw not in (data, data.replace(b'\n', b'\r\n')):
            raise ValueError(
                'Docs evidence content file line ending drift: ' + label)
        return data

    @classmethod
    def check_content_file(cls, root, relative, byte_length, digest,
                           line_count):
        parts = cls.content_file_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(
                'Docs evidence content file is missing: ' + relative)
        data = cls.normalize_content_file_bytes(relative, target.read_bytes())
        if not data:
            raise ValueError(
                'Docs evidence content file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError(
                'Docs evidence content file size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(
                'Docs evidence content file digest mismatch: ' + relative)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Docs evidence content file is not UTF-8: ' + relative
            ) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Docs evidence content file has no final newline: ' + relative)
        lines = text[:-1].split('\n')
        if len(lines) != line_count:
            raise ValueError(
                'Docs evidence content file line count mismatch: ' + relative)
        return data

    @staticmethod
    def load_content_json(relative, text):
        label = relative if isinstance(relative, str) else repr(relative)

        def reject_duplicates(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        'Docs evidence content file JSON duplicate key: '
                        + label)
                result[key] = value
            return result

        try:
            return json.loads(text, object_pairs_hook=reject_duplicates)
        except ValueError as caught:
            if str(caught).startswith('Docs evidence content file'):
                raise
            raise ValueError(
                'Docs evidence content file is not valid JSON: ' + label
            ) from None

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


class RequiredCommandDocsMirrorsAndRcaContentTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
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
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'
    PREFIX = 'Docs mirror and RCA content'

    @classmethod
    def require(cls, condition, message):
        if not condition:
            raise ValueError(cls.PREFIX + ' ' + message)

    @classmethod
    def require_hex(cls, value, length, message):
        cls.require(
            isinstance(value, str) and len(value) == length
            and all(character in '0123456789abcdef' for character in value),
            message)

    @staticmethod
    def content_file_parts(relative):
        label = relative if isinstance(relative, str) else repr(relative)
        parts = relative.split('/') if isinstance(relative, str) else []
        if (not isinstance(relative, str) or not relative
                or relative.startswith('/') or '\\' in relative
                or PureWindowsPath(relative).drive
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError(
                'Docs mirror and RCA content file path is unsafe: ' + label)
        return parts

    @classmethod
    def normalize_content_file_bytes(cls, relative, raw):
        label = relative if isinstance(relative, str) else repr(relative)
        if not isinstance(raw, bytes):
            raise ValueError(
                'Docs mirror and RCA content file content is not bytes: '
                + label)
        if raw.startswith(cls.LFS_PREFIX):
            raise ValueError(
                'Docs mirror and RCA content file is a Git LFS pointer: '
                + label)
        if raw.count(b'\r') != raw.count(b'\r\n'):
            raise ValueError(
                'Docs mirror and RCA content file has a lone carriage return: '
                + label)
        data = raw.replace(b'\r\n', b'\n')
        if raw not in (data, data.replace(b'\n', b'\r\n')):
            raise ValueError(
                'Docs mirror and RCA content file line ending drift: ' + label)
        return data

    @classmethod
    def check_content_file(cls, root, relative, byte_length, digest,
                           line_count):
        parts = cls.content_file_parts(relative)
        target = root.joinpath(*parts)
        if target.is_symlink() or not target.is_file():
            raise ValueError(
                'Docs mirror and RCA content file is missing: ' + relative)
        data = cls.normalize_content_file_bytes(relative, target.read_bytes())
        if not data:
            raise ValueError(
                'Docs mirror and RCA content file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError(
                'Docs mirror and RCA content file size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(
                'Docs mirror and RCA content file digest mismatch: ' + relative)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(
                'Docs mirror and RCA content file is not UTF-8: ' + relative
            ) from None
        if not text.endswith('\n'):
            raise ValueError(
                'Docs mirror and RCA content file has no final newline: '
                + relative)
        lines = text[:-1].split('\n')
        if len(lines) != line_count:
            raise ValueError(
                'Docs mirror and RCA content file line count mismatch: '
                + relative)
        return data

    @staticmethod
    def load_content_json(relative, text):
        label = relative if isinstance(relative, str) else repr(relative)

        def reject_duplicates(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(
                        'Docs mirror and RCA content file JSON duplicate key: '
                        + label)
                result[key] = value
            return result

        try:
            return json.loads(text, object_pairs_hook=reject_duplicates)
        except ValueError as caught:
            if str(caught).startswith('Docs mirror and RCA content file'):
                raise
            raise ValueError(
                'Docs mirror and RCA content file is not valid JSON: ' + label
            ) from None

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
    def require_needles(cls, relative, text, needles):
        for needle in needles:
            if needle not in text:
                raise ValueError(
                    cls.PREFIX + ' content pin drift: ' + relative + ': '
                    + needle[:48])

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
                 'neon_wavelet_bitexact', 'neon_concurrency_contract')
        for missing in gates:
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': name} for name in REQUIRED
                                            if name != missing]})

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

    def test_metal_enabled_requires_all_existing_metal_gates(self):
        cache = {'HYPERCINE_ENABLE_METAL': 'ON'}
        required = required_tests(cache)
        metal = {'filmscan3_metal_required', 'filmscan3_metal_autonomous_manifest',
                 'filmscan3_metal_sequence_manifest', 'filmscan3_metal_external_decode',
                 'filmscan3_metal_4k_ffmpeg_gate', 'filmscan3_metal_4k_encoder',
                 'filmscan3_metal_multisession', 'filmscan3_metal_geometry_matrix',
                 'encoder_metal_session_packets', 'encoder_metal_profile_matrix'}
        self.assertEqual(required - REQUIRED, metal)
        for omitted in metal:
            with self.subTest(omitted=omitted), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in required - {omitted}]}, required)
        self.assertEqual(required_tests({'HYPERCINE_ENABLE_METAL': 'OFF'}), REQUIRED)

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

    def test_rgba4444_identity_registration_is_mandatory(self):
        # #18: losing the identity gate would let a three-plane packet be
        # labelled RGBA_4444 from the tag alone, with the decoder's downgrade
        # asserted nowhere.
        name = 'rgba4444_family_identity'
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
                  'scalar_inverse_vectors', 'scalar_inverse_replay_contract'}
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
