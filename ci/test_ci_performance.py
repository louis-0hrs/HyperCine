# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fast controls for reuse-only setup and non-authoritative timing receipts."""
import contextlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
if __package__:
    from . import ci_performance as perf
    from . import leak_scope
else:
    import ci_performance as perf
    import leak_scope


class CIPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()
        self.addCleanup(self.quiet.__exit__, None, None, None)

    def test_available_tools_need_no_package_manager(self):
        with patch.object(perf.platform, 'system', return_value='Linux'), \
             patch.object(perf.shutil, 'which', side_effect=lambda name: name), \
             patch.object(perf.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            report = perf.prepare_linux()
        self.assertEqual(report['setup'], 'reused_image_tools')
        self.assertEqual(run.call_count, 3)
        self.assertTrue(all(call.args[0][0] != 'sudo' for call in run.call_args_list))
        for call in run.call_args_list:
            self.assertEqual(call.kwargs['timeout'], 15)
            self.assertEqual(call.kwargs['stdout'], subprocess.DEVNULL)
            self.assertEqual(call.kwargs['stderr'], subprocess.DEVNULL)

    def test_ffmpeg_and_ffprobe_share_one_package(self):
        with patch.object(perf.shutil, 'which', return_value=None):
            self.assertEqual(perf.missing_packages(), ['ffmpeg', 'ninja-build'])

    def test_missing_ffprobe_is_not_hidden_by_ffmpeg(self):
        with patch.object(perf.shutil, 'which', side_effect=lambda n: None if n == 'ffprobe' else n), \
             patch.object(perf.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)):
            self.assertEqual(perf.missing_packages(), ['ffmpeg'])

    def test_broken_existing_tool_is_not_reused(self):
        for effect in (subprocess.CompletedProcess([], 1), OSError('private-marker'),
                       subprocess.TimeoutExpired('private-marker', 15)):
            with self.subTest(effect=type(effect).__name__), \
                 patch.object(perf.shutil, 'which', return_value='ffmpeg'), \
                 patch.object(perf.subprocess, 'run') as run:
                if isinstance(effect, BaseException):
                    run.side_effect = effect
                else:
                    run.return_value = effect
                with self.assertRaisesRegex(RuntimeError, '^installed tool probe failed: ffmpeg$'):
                    perf.missing_packages()

    def test_missing_tools_cannot_install_without_hosted_optin(self):
        for install, actions, runner in ((False, 'true', 'github-hosted'),
                (True, 'false', 'github-hosted'), (True, 'true', 'self-hosted'),
                (True, None, None)):
            env = {k: v for k, v in {'GITHUB_ACTIONS': actions, 'HC_RUNNER_ENVIRONMENT': runner}.items() if v}
            with self.subTest(install=install, runner=runner), \
                 patch.object(perf.platform, 'system', return_value='Linux'), \
                 patch.object(perf, 'missing_packages', return_value=['ffmpeg']), \
                 patch.dict(perf.os.environ, env, clear=True), \
                 patch.object(perf.subprocess, 'run') as run, self.assertRaises(RuntimeError):
                perf.prepare_linux(install)
            run.assert_not_called()

    def test_non_linux_setup_is_refused(self):
        with patch.object(perf.platform, 'system', return_value='Windows'), self.assertRaises(RuntimeError):
            perf.prepare_linux()

    def test_install_only_missing_then_reprobe(self):
        env = {'GITHUB_ACTIONS': 'true', 'HC_RUNNER_ENVIRONMENT': 'github-hosted'}
        with patch.object(perf.platform, 'system', return_value='Linux'), \
             patch.dict(perf.os.environ, env, clear=True), \
             patch.object(perf, 'missing_packages', side_effect=[['ninja-build'], []]) as probe, \
             patch.object(perf.subprocess, 'run') as run:
            report = perf.prepare_linux(True)
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[0], ['sudo', '-n', 'apt-get', 'update'])
        self.assertEqual(run.call_args_list[1].args[0],
                         ['sudo', '-n', 'apt-get', 'install', '--no-install-recommends', '-y', 'ninja-build'])
        self.assertEqual(report['installed_packages'], ['ninja-build'])
        self.assertTrue(all(call.kwargs['check'] for call in run.call_args_list))
        self.assertEqual([call.kwargs['timeout'] for call in run.call_args_list], [600, 1200])

    def test_slow_install_exceeding_extended_bound_is_still_failure(self):
        env = {'GITHUB_ACTIONS': 'true', 'HC_RUNNER_ENVIRONMENT': 'github-hosted'}
        with patch.object(perf.platform, 'system', return_value='Linux'), \
             patch.dict(perf.os.environ, env, clear=True), \
             patch.object(perf, 'missing_packages', return_value=['ffmpeg']), \
             patch.object(perf.subprocess, 'run', side_effect=[
                 subprocess.CompletedProcess([], 0),
                 subprocess.TimeoutExpired('apt-get install', 1200)]) as run, \
             self.assertRaises(subprocess.TimeoutExpired):
            perf.prepare_linux(True)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[1].kwargs['timeout'], 1200)

    def test_failed_install_never_reports_setup_success(self):
        env = {'GITHUB_ACTIONS': 'true', 'HC_RUNNER_ENVIRONMENT': 'github-hosted'}
        with patch.object(perf.platform, 'system', return_value='Linux'), \
             patch.dict(perf.os.environ, env, clear=True), \
             patch.object(perf, 'missing_packages', return_value=['ffmpeg']), \
             patch.object(perf.subprocess, 'run', side_effect=subprocess.CalledProcessError(100, 'apt')), \
             self.assertRaises(subprocess.CalledProcessError):
            perf.prepare_linux(True)

    def test_missing_after_install_is_failure(self):
        env = {'GITHUB_ACTIONS': 'true', 'HC_RUNNER_ENVIRONMENT': 'github-hosted'}
        with patch.object(perf.platform, 'system', return_value='Linux'), \
             patch.dict(perf.os.environ, env, clear=True), \
             patch.object(perf, 'missing_packages', return_value=['ffmpeg']), \
             patch.object(perf.subprocess, 'run'), self.assertRaises(RuntimeError):
            perf.prepare_linux(True)

    def xml(self, body):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'timing.xml'
        path.write_text(body, encoding='utf-8')
        return path

    def test_timing_totals_ranking_and_skip_are_explicit(self):
        path = self.xml('<testsuite><testcase name="fast" time="0.25" status="run"/>'
                        '<testcase name="slow" time="2.5" status="run"><failure/></testcase>'
                        '<testcase name="blocked" time="0" status="notrun"><skipped/></testcase></testsuite>')
        report = perf.junit_timings(path)
        self.assertEqual((report['test_count'], report['skipped_count'], report['failed_count']), (3, 1, 1))
        self.assertEqual(report['summed_test_seconds'], 2.75)
        self.assertEqual(report['slowest_tests'][0]['name'], 'slow')
        self.assertNotIn('PASS', json.dumps(report))

    def test_invalid_timing_is_rejected(self):
        for value in ('-1', 'nan', 'inf', '-inf', '', 'text'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                perf.junit_timings(self.xml('<testsuite><testcase name="x" time="'+value+'"/></testsuite>'))

    def test_empty_duplicate_and_missing_timing_rejected(self):
        for body in ('<testsuite/>', '<testsuite><testcase name="x"/></testsuite>',
                '<testsuite><testcase name="x" time="1"/><testcase name="x" time="1"/></testsuite>'):
            with self.subTest(body=body), self.assertRaises((ValueError, KeyError)):
                perf.junit_timings(self.xml(body))

    def test_xml_limits_and_entities_rejected(self):
        for body in ('<!DOCTYPE testsuite><testsuite/>', '<!ENTITY x "x"><testsuite/>'):
            with self.assertRaises(ValueError):
                perf.junit_timings(self.xml(body))
        with patch.object(perf, 'MAX_JUNIT_BYTES', 8), self.assertRaises(ValueError):
            perf.junit_timings(self.xml('<testsuite/>'))

    def test_arbitrary_test_name_not_published(self):
        result = perf.junit_timings(self.xml('<testsuite><testcase name="private/marker" time="1"/></testsuite>'))
        self.assertNotIn('private', json.dumps(result))
        self.assertTrue(result['slowest_tests'][0]['name'].startswith('redacted-test-'))

    def test_measure_preserves_real_child_failure_and_removes_stale_xml(self):
        with tempfile.TemporaryDirectory() as temp:
            output, junit = Path(temp) / 'report.json', Path(temp) / 'junit.xml'
            output.write_text('stale PASS')
            junit.write_text('stale PASS')
            with patch.object(perf, 'checkout_sha', return_value='a'*40):
                code = perf.measure([sys.executable, '-c', 'raise SystemExit(7)'], output, 'standalone-tests', junit)
            self.assertEqual(code, 7)
            self.assertFalse(junit.exists())
            report = json.loads(output.read_text())
            self.assertEqual(report['command_exit_code'], 7)
            self.assertNotEqual(report['status'], 'MEASURED')
            self.assertNotIn('PASS', output.read_text())

    def test_real_successful_child_timing(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'report.json'
            with patch.object(perf, 'checkout_sha', return_value='a'*40):
                code = perf.measure([sys.executable, '-c', 'pass'], output, 'standalone-build')
            report = json.loads(output.read_text())
            self.assertEqual(code, 0)
            self.assertEqual(report['status'], 'MEASURED')
            self.assertGreater(report['wall_seconds'], 0)
            self.assertEqual(report['checkout_sha'], 'a'*40)

    def test_success_without_expected_junit_is_not_success(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(perf, 'checkout_sha', return_value='a'*40):
            self.assertEqual(perf.measure([sys.executable, '-c', 'pass'], Path(temp)/'out.json',
                                        'standalone-tests', Path(temp)/'missing.xml'), 2)

    def test_real_child_writes_valid_junit(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(perf, 'checkout_sha', return_value='a'*40):
            output, junit = Path(temp)/'report.json', Path(temp)/'result.xml'
            script = "from pathlib import Path; Path(" + repr(str(junit)) + ").write_text('<testsuite><testcase name=\"x\" time=\"1.25\" status=\"run\"/></testsuite>')"
            self.assertEqual(perf.measure([sys.executable, '-c', script], output, 'standalone-tests', junit), 0)
            self.assertEqual(json.loads(output.read_text())['summed_test_seconds'], 1.25)

    def test_successful_child_with_malformed_junit_fails_measurement(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(perf, 'checkout_sha', return_value='a'*40):
            output, junit = Path(temp)/'report.json', Path(temp)/'result.xml'
            script = "from pathlib import Path; Path(" + repr(str(junit)) + ").write_text('not XML')"
            self.assertEqual(perf.measure([sys.executable, '-c', script], output, 'standalone-tests', junit), 2)
            report = json.loads(output.read_text())
            self.assertEqual(report['command_exit_code'], 0)
            self.assertEqual(report['measurement_exit_code'], 2)

    def test_private_or_invalid_job_value_not_published(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(perf.os.environ, {'HYPERCINE_STANDALONE_CTEST_JOBS': 'private-marker'}):
            output = Path(temp)/'report.json'
            output.write_text('stale PASS')
            with self.assertRaises(ValueError):
                perf.measure([sys.executable, '-c', 'pass'], output, 'standalone-build')
            self.assertFalse(output.exists())

    def test_identical_report_paths_refused(self):
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(ValueError):
            output = Path(temp) / 'same.json'
            perf.measure([sys.executable, '-c', 'pass'], output, 'standalone-tests', output)

    def test_negative_exit_is_failure(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(perf, 'checkout_sha', return_value='a'*40), \
             patch.object(perf.subprocess, 'run', return_value=subprocess.CompletedProcess([], -9)):
            self.assertEqual(perf.measure(['synthetic'], Path(temp)/'out.json', 'standalone-build'), 137)

    def test_bad_checkout_identity_refused(self):
        with patch.object(perf.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'not-a-sha')), \
             self.assertRaises(ValueError):
            perf.checkout_sha()

    def test_workflow_keeps_full_tests_and_mac_lane(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / '.github/workflows/ci-standalone.yml').read_text()
        self.assertIn('python ci/test_ci_performance.py', workflow)
        self.assertIn('python ci/run_standalone.py --system "$EXPECTED_SYSTEM" --machine "$EXPECTED_MACHINE"', workflow)
        self.assertIn("HYPERCINE_STANDALONE_CTEST_JOBS: '2'", workflow)
        self.assertIn('mac_candidate_sha == github.sha', workflow)
        self.assertNotIn('ASAN_OPTIONS: detect_leaks=0:halt_on_error=1', workflow)
        self.assertIn('ASAN_OPTIONS: ' + leak_scope.SANITIZED_OPTIONS, workflow)
        self.assertIn('UBSAN_OPTIONS: halt_on_error=1:print_stacktrace=1', workflow)
        self.assertIn("if: runner.os != 'macOS'", workflow)
        self.assertNotIn('continue-on-error', workflow)
        cpu = (root / '.github/workflows/ci-cpu.yml').read_text()
        self.assertIn('cmake --build build-cpu --config Release --parallel 3', cpu)
        self.assertIn('ctest --test-dir build-cpu -C Release --output-on-failure', cpu)
        self.assertNotIn('ctest --test-dir build-cpu -C Release --parallel', cpu)


class LeakSanitizerScopeTests(unittest.TestCase):
    """The Linux sanitizer entry must measure leaks, not inherit a macOS fix."""

    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.text = (root / '.github' / 'workflows' / leak_scope.WORKFLOW).read_text(encoding='utf-8')

    def _refused(self, code, replacements):
        text = self.text
        for old, new in replacements:
            self.assertIn(old, text)
            text = text.replace(old, new)
        with self.assertRaises(leak_scope.LeakScopeError) as caught:
            leak_scope.verify(text)
        self.assertEqual(code, caught.exception.code)

    def test_real_workflow_measures_linux_leaks(self):
        self.assertIsNone(leak_scope.verify(self.text))

    def test_sanitized_linux_job_runs_the_real_leak_control(self):
        self.assertIn(
            '          if [[ "$EXPECTED_SYSTEM" == Linux && "$ASAN_OPTIONS" == '
            'detect_leaks=1:halt_on_error=1 ]]; then\n'
            '            python ci/check_leak_runtime.py\n'
            '          fi\n'
            '          python ci/test_standalone_gate.py', self.text)

    def test_mac_workaround_on_a_non_mac_step_is_refused(self):
        # The historical state: one unconditional value copied from the macOS
        # measurement, on a step that only ever runs on Linux or Windows.
        self._refused('L2', [(
            '          ASAN_OPTIONS: ' + leak_scope.SANITIZED_OPTIONS,
            '          ASAN_OPTIONS: detect_leaks=0:halt_on_error=1')])

    def test_leak_detection_without_failure_is_refused(self):
        self._refused('L2', [(
            "'detect_leaks=1:halt_on_error=1'", "'detect_leaks=1'")])

    def test_missing_gate_step_is_refused(self):
        self._refused('L1', [(
            '      - name: ' + leak_scope.STEP_NAME,
            '      - name: Renamed sanitizer gate')])

    def test_gate_step_that_could_run_on_mac_is_refused(self):
        self._refused('L3', [(
            '      - name: ' + leak_scope.STEP_NAME + "\n"
            "        if: runner.os != 'macOS'\n",
            '      - name: ' + leak_scope.STEP_NAME + '\n        if: always()\n')])

    def test_matrix_without_the_sanitized_entry_is_refused(self):
        self._refused('L4', [
            (leak_scope.SANITIZED_ENTRY, 'Linux x64 Release ASan UBSan')])

    def test_inline_env_mapping_is_refused(self):
        self._refused('L5', [(
            '      - name: ' + leak_scope.STEP_NAME + '\n        if: '
            "runner.os != 'macOS'\n        env:\n",
            '      - name: ' + leak_scope.STEP_NAME + '\n        if: '
            "runner.os != 'macOS'\n        env: {ASAN_OPTIONS: detect_leaks=0}\n")])

    def _matrix_changed(self, mutate, branch=None):
        seen = []

        def change(match):
            rows = json.loads(match[1])
            index = len(seen)
            seen.append(index)
            if branch is None or index == branch:
                mutate(rows)
            return "'" + json.dumps(rows, separators=(',', ':')) + "'"

        text = re.sub(r"'(\[\{\"name\":[^']*\])'", change, self.text)
        self.assertEqual(len(seen), 2)
        return text

    def _matrix_refused(self, text):
        with self.assertRaises(leak_scope.LeakScopeError) as caught:
            leak_scope.verify(text)
        self.assertEqual(caught.exception.code, 'L4')

    def test_sanitizer_release_swap_is_refused(self):
        def swap(rows):
            for row in rows:
                if row['system'] == 'Linux':
                    row['sanitize'] = 'OFF' if row['sanitize'] == 'ON' else 'ON'
        self._matrix_refused(self._matrix_changed(swap))

    def test_normal_branch_cannot_borrow_optional_branch_sanitizer(self):
        def disable(rows):
            for row in rows:
                if row['name'] == leak_scope.SANITIZED_ENTRY:
                    row['sanitize'] = 'OFF'
        self._matrix_refused(self._matrix_changed(disable, branch=1))

    def test_each_linux_tuple_field_is_bound_in_both_branches(self):
        for branch in (0, 1):
            for key, value in (('runner', 'windows-2022'), ('system', 'Darwin'),
                               ('machine', 'arm64'), ('config', 'Release'),
                               ('capability', 'hc-other'), ('sanitize', 'OFF')):
                def change(rows):
                    for row in rows:
                        if row['name'] == leak_scope.SANITIZED_ENTRY:
                            row[key] = value
                with self.subTest(branch=branch, key=key):
                    self._matrix_refused(self._matrix_changed(change, branch=branch))

    def test_missing_or_duplicate_linux_entry_is_refused(self):
        for name in ('Linux x64 Release', leak_scope.SANITIZED_ENTRY):
            for duplicate in (False, True):
                def change(rows):
                    row = next(row for row in rows if row['name'] == name)
                    if duplicate:
                        rows.append(dict(row))
                    else:
                        rows.remove(row)
                with self.subTest(name=name, duplicate=duplicate):
                    self._matrix_refused(self._matrix_changed(change))

    def test_duplicate_matrix_row_key_is_refused(self):
        self._matrix_refused(self.text.replace(
            '"sanitize":"ON"', '"sanitize":"OFF","sanitize":"ON"'))

    def test_duplicate_relevant_step_and_environment_keys_are_refused(self):
        for original, duplicate in (
            ('        if: ' + leak_scope.STEP_CONDITION,
             '        if: always()\n        if: ' + leak_scope.STEP_CONDITION),
            ('          ASAN_OPTIONS: ' + leak_scope.SANITIZED_OPTIONS,
             '          ASAN_OPTIONS: detect_leaks=0\n          ASAN_OPTIONS: ' + leak_scope.SANITIZED_OPTIONS),
            ('        env:\n          EXPECTED_SYSTEM:',
             '        env:\n          ASAN_OPTIONS: detect_leaks=0\n        env:\n          EXPECTED_SYSTEM:'),
        ):
            with self.subTest(key=original):
                self._refused('L5', [(original, duplicate)])

    def test_duplicate_job_or_matrix_is_refused(self):
        self._refused('L1', [('  standalone:\n', '  standalone:\n  standalone:\n')])
        self._refused('L4', [('      matrix:\n', '      matrix:\n      matrix:\n')])

    def test_quoted_aliases_of_relevant_keys_are_refused(self):
        for key in ('ASAN_OPTIONS', "'ASAN_OPTIONS'", '"ASAN_OPTIONS"'):
            with self.subTest(key=key):
                original = '          ASAN_OPTIONS: ' + leak_scope.SANITIZED_OPTIONS
                self._refused('L5', [(original, original + '\n          ' + key + ': detect_leaks=0')])
        self._refused('L5', [('        if: ' + leak_scope.STEP_CONDITION,
                             '        "if": ' + leak_scope.STEP_CONDITION)])
        self._refused('L5', [('    steps:\n', '    "steps": []\n    steps:\n')])
        self._refused('L4', [('      matrix:\n', '      "matrix": {}\n      matrix:\n')])


if __name__ == '__main__':
    unittest.main()
