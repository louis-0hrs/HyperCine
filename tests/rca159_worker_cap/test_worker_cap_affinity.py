# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Synthetic controls and negative controls for the #159 S4 arm harness.

The positive real-probe arm is registered separately in CTest. These tests use
a small fake probe so invalid LP plans, forced timeouts and unavailable CPU
affinity are deterministic and fast, and so the report vocabulary stays tied to
``ci/build_rca159_evidence.py``. No private bytes are required.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import worker_cap_affinity as arms

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
HARNESS = HERE / 'worker_cap_affinity.py'
BUILDER = REPO / 'ci' / 'build_rca159_evidence.py'

FAKE_PROBE_SOURCE = r'''#!/usr/bin/env python3
import hashlib
import json
import os
import sys
import time

def main():
    calls = int(sys.argv[1])
    cpu_max = int(sys.argv[2])
    encode = int(sys.argv[3])
    packet_path = sys.argv[4]
    affinity = len(os.sched_getaffinity(0))
    if calls == 0 and encode:
        data = (b'HCSYNTH' * 32)
        with open(packet_path, 'wb') as handle:
            handle.write(data)
        print(json.dumps({
            'packet_bytes': len(data),
            'packet_sha256': hashlib.sha256(data).hexdigest(),
            'affinity_cpus': affinity,
            'cpu_max': cpu_max,
        }))
        return 0
    sleep = os.environ.get('FAKE_SLEEP')
    if sleep:
        time.sleep(float(sleep))
    exit_code = int(os.environ.get('FAKE_EXIT', '0'))
    if exit_code:
        return exit_code
    data = open(packet_path, 'rb').read()
    digest = hashlib.sha256(data).hexdigest()
    print(json.dumps({
        'packet_bytes': len(data),
        'packet_sha256': digest,
        'affinity_cpus': affinity,
        'cpu_max': cpu_max,
    }))
    workers = min(cpu_max, 4) if cpu_max > 0 else 4
    code = int(os.environ.get('FAKE_CALL_CODE', '0'))
    frame = os.environ.get(
        'FAKE_FRAME_SHA',
        'a' * 64)
    print(json.dumps({
        'call': 0,
        'status': 'ok' if code == 0 else 'decode_failed',
        'code': code,
        'width': 1920,
        'height': 1080,
        'pitch': 7680,
        'frame_sha256': frame,
        'elapsed_ms': 1.0,
        'decoder_threads': workers + 1,
        'worker_threads': workers,
        'affinity_cpus': affinity,
        'cpu_max': cpu_max,
        'oversubscribed': workers > affinity,
    }))
    return 0

if __name__ == '__main__':
    sys.exit(main())
'''


class FakeProbeMixin:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.probe = self.root / 'fake_probe.py'
        self.probe.write_text(FAKE_PROBE_SOURCE, encoding='utf-8')
        self.probe.chmod(self.probe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.out = self.root / 'out'

    def clean_environment(self, **extra):
        environment = {
            key: value for key, value in os.environ.items()
            if not key.startswith('FAKE_')
        }
        environment.update(extra)
        return environment

    def run_cli(self, *arguments, **environment):
        return subprocess.run(
            [sys.executable, '-B', str(HARNESS), *arguments],
            capture_output=True, text=True,
            env=self.clean_environment(**environment))

    def read_report(self):
        path = self.out / 'report.json'
        self.assertTrue(path.is_file(), 'report.json was not written')
        text = path.read_text(encoding='utf-8')
        self.assertNotIn(str(self.root), text)
        return json.loads(text)


class PlanAndVocabularyTests(FakeProbeMixin, unittest.TestCase):
    def test_default_plan_is_exactly_the_four_lp_arms(self):
        plan = arms.build_plan([1, 2, 4, 8], allowed_cpus=list(range(8)))
        arms.validate_plan(plan)
        self.assertEqual([arm['lp'] for arm in plan['arms']], [1, 2, 4, 8])
        self.assertEqual([arm['cpu_max'] for arm in plan['arms']], [1, 2, 4, 8])
        self.assertEqual([arm['affinity_cpus'] for arm in plan['arms']], [1, 2, 4, 8])
        self.assertEqual([arm['affinity_spec'] for arm in plan['arms']],
                         ['0', '0-1', '0-3', '0-7'])
        self.assertEqual(plan['processes_per_arm'], 20)
        self.assertEqual(plan['calls_per_process'], 1)
        self.assertEqual(plan['child_timeout_seconds'], 20)
        for arm in plan['arms']:
            self.assertIn('TAG_CPU_MAX', arm['metadata_tags'])
            self.assertIn('TAG_PROCESS_PATH', arm['metadata_tags'])

    def test_invalid_lp_counts_are_rejected(self):
        for bad in (0, 3, 5, 16, -1):
            with self.assertRaises(arms.UsageError):
                arms.build_plan([bad], allowed_cpus=list(range(40)))
        with self.assertRaises(arms.UsageError):
            arms.validate_plan({'arms': [], 'processes_per_arm': 1,
                                'calls_per_process': 1,
                                'child_timeout_seconds': 20})
        plan = arms.build_plan([4], allowed_cpus=list(range(8)))
        plan['arms'][0]['cpu_max'] = 2
        with self.assertRaises(arms.UsageError):
            arms.validate_plan(plan)
        result = self.run_cli('--probe', str(self.probe), '--out', str(self.out),
                              '--lp', '3', '--processes', '1')
        self.assertEqual(result.returncode, 2)
        self.assertIn('LP arm must be one of', result.stderr)
        self.assertFalse((self.out / 'report.json').exists())

    def test_rejects_invalid_affinity_map(self):
        result = self.run_cli('--probe', str(self.probe), '--out', str(self.out),
                              '--lp', '1', '--processes', '1',
                              '--affinity-map', '1=abc')
        self.assertEqual(result.returncode, 2)
        self.assertIn('invalid affinity CPU spec', result.stderr)

    def test_positive_fake_run_emits_clean_exit_and_existing_vocabulary(self):
        result = self.run_cli(
            '--probe', str(self.probe), '--out', str(self.out),
            '--lp', '1', '2', '4', '8', '--processes', '1',
            '--timeout', '20', '--date', '2026-12-25')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.read_report()
        self.assertEqual(report['schema'], arms.SCHEMA)
        self.assertEqual(report['slice'], 'S4')
        self.assertEqual(report['evidence_kind'], 'linux_synthetic_control')
        self.assertEqual(report['classification'], 'SYNTHETIC_CONTROL')
        self.assertIs(report['original_sdk_oracle'], False)
        self.assertIs(report['never_reported_as_pass'], True)
        self.assertEqual(report['status'], 'COMPLETE')
        self.assertIs(report['complete'], True)
        self.assertIs(report['host_contended'], True)
        self.assertIs(report['vm_controlled'], False)
        self.assertEqual(report['band_valid_started_words'],
                         'not_measured_no_private_instrumented_copy')
        self.assertNotEqual(report['status'], 'PASS')
        self.assertEqual(len(report['arms']), 4)
        for arm in report['arms']:
            self.assertEqual(arm['evidence_kind'], 'linux_synthetic_control')
            self.assertIs(arm['host_contended'], True)
            self.assertIs(arm['vm_controlled'], False)
            self.assertEqual(arm['processes'], 1)
            self.assertEqual(arm['processes_clean'], 1)
            self.assertEqual(arm['timeouts'], 0)
            self.assertIs(arm['clean_exit'], True)
            entry = arm['process_metadata'][0]
            self.assertEqual(entry['exit_code'], 0)
            self.assertIs(entry['timed_out'], False)
            self.assertIs(entry['clean_exit'], True)
            self.assertIsNone(entry['error'])
            self.assertTrue((self.out / arm['arm'] / 'p00.jsonl').is_file())

        # The per-arm JSONL must be consumable by the sibling evidence builder.
        evidence_path = self.root / 'evidence.json'
        built = subprocess.run(
            [sys.executable, '-B', str(BUILDER), str(evidence_path),
             str(self.out)],
            capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, built.stderr)
        evidence = json.loads(evidence_path.read_text(encoding='utf-8'))
        self.assertEqual(len(evidence['cells']), 4)
        for cell in evidence['cells']:
            self.assertEqual(cell['decode_calls'], 1)
            self.assertEqual(cell['calls_per_process'], 1)
            self.assertEqual(cell['status_codes'], [0])
            self.assertEqual(cell['cpu_max_metadata'], cell['affinity_cpus'])
            self.assertEqual(cell['modal_frame_sha256'], 'a' * 64)


class NegativeControlTests(FakeProbeMixin, unittest.TestCase):
    def test_forced_timeout_sets_timeout_and_blocks(self):
        result = self.run_cli(
            '--probe', str(self.probe), '--out', str(self.out),
            '--lp', '1', '--processes', '1', '--timeout', '0.3',
            FAKE_SLEEP='5')
        self.assertEqual(result.returncode, 1)
        report = self.read_report()
        self.assertEqual(report['status'], 'BLOCKED_INCOMPLETE')
        self.assertIs(report['complete'], False)
        arm = report['arms'][0]
        self.assertEqual(arm['timeouts'], 1)
        self.assertIs(arm['clean_exit'], False)
        entry = arm['process_metadata'][0]
        self.assertIs(entry['timed_out'], True)
        self.assertIs(entry['clean_exit'], False)
        self.assertLess(entry['wall_seconds'], 3.0)
        self.assertNotEqual(entry['exit_code'], 0)
        self.assertIsNotNone(entry['error'])

    def test_unavailable_affinity_blocks_with_nonclean_exit(self):
        result = self.run_cli(
            '--probe', str(self.probe), '--out', str(self.out),
            '--lp', '1', '--processes', '1', '--timeout', '20',
            '--affinity-map', '1=99999')
        self.assertEqual(result.returncode, 1)
        report = self.read_report()
        self.assertEqual(report['status'], 'BLOCKED_INCOMPLETE')
        arm = report['arms'][0]
        self.assertIs(arm['clean_exit'], False)
        entry = arm['process_metadata'][0]
        self.assertIs(entry['clean_exit'], False)
        self.assertEqual(entry['exit_code'], 1)
        self.assertIs(entry['timed_out'], False)
        self.assertIsNotNone(entry['error'])

    def test_decode_failure_code_is_not_clean_exit(self):
        result = self.run_cli(
            '--probe', str(self.probe), '--out', str(self.out),
            '--lp', '1', '--processes', '1', FAKE_CALL_CODE='7')
        self.assertEqual(result.returncode, 1)
        report = self.read_report()
        arm = report['arms'][0]
        self.assertEqual(arm['status_codes'], [7])
        self.assertIs(arm['clean_exit'], False)
        entry = arm['process_metadata'][0]
        self.assertEqual(entry['exit_code'], 0)
        self.assertIs(entry['clean_exit'], False)
        self.assertIn('decode did not return ok/0', entry['error'])

    def test_nonzero_process_exit_is_not_clean_exit(self):
        result = self.run_cli(
            '--probe', str(self.probe), '--out', str(self.out),
            '--lp', '1', '--processes', '1', FAKE_EXIT='3')
        self.assertEqual(result.returncode, 1)
        report = self.read_report()
        arm = report['arms'][0]
        self.assertEqual(arm['exit_codes'], [3])
        self.assertIs(arm['clean_exit'], False)
        entry = arm['process_metadata'][0]
        self.assertEqual(entry['exit_code'], 3)
        self.assertIs(entry['timed_out'], False)
        self.assertIs(entry['clean_exit'], False)


class PrerequisiteSkipTests(FakeProbeMixin, unittest.TestCase):
    def test_prerequisite_probe_reports_missing_tool_and_small_cpu_set(self):
        with mock.patch.object(arms.os, 'sched_getaffinity',
                               return_value=set(range(4))):
            unmet = arms.probe_prerequisites('/nonexistent/taskset', [1, 2, 4, 8])
        self.assertTrue(any('taskset executable is not available' in item
                            for item in unmet))
        self.assertTrue(any('LP=8 needs 8 allowed CPUs, only 4 available' in item
                            for item in unmet))
        taskset = arms.shutil.which('taskset')
        if taskset:
            with mock.patch.object(arms.os, 'sched_getaffinity',
                                   return_value=set(range(8))):
                self.assertEqual(arms.probe_prerequisites(taskset, [1, 2, 4, 8]), [])

    def test_absent_taskset_skips_only_with_the_flag(self):
        metadata = ('--probe', str(self.probe), '--out', str(self.out),
                    '--lp', '1', '--processes', '1')
        skipped = self.run_cli(*metadata, '--skip-if-unavailable',
                               '--taskset', '/nonexistent/taskset')
        self.assertEqual(skipped.returncode, arms.PREREQUISITE_SKIP_EXIT,
                         skipped.stderr)
        report = self.read_report()
        self.assertEqual(report['status'], arms.STATUS_PREREQUISITE_SKIP)
        self.assertIs(report['complete'], False)
        self.assertIs(report['prerequisites_met'], False)
        self.assertEqual(report['arms'], [])
        self.assertTrue(any('taskset' in item
                            for item in report['unmet_prerequisites']))
        self.assertNotEqual(report['status'], 'PASS')
        self.assertNotEqual(report['classification'], 'PASS')
        self.assertFalse((self.out / 'lp1').exists())
        self.assertFalse((self.out / '.synthetic_packet.cfhd').exists())
        # Without the flag the same host must fail closed, not skip.
        strict = self.run_cli(*metadata, '--taskset', '/nonexistent/taskset')
        self.assertEqual(strict.returncode, 1, strict.stderr)
        report = self.read_report()
        self.assertEqual(report['status'], 'BLOCKED_INCOMPLETE')
        self.assertIs(report['complete'], False)

    def test_constrained_cpu_set_skips_before_the_first_arm(self):
        argv = ['--probe', str(self.probe), '--out', str(self.out),
                '--lp', '1', '2', '4', '8', '--processes', '1',
                '--skip-if-unavailable', '--date', '2026-12-25']
        with mock.patch.object(arms.os, 'sched_getaffinity',
                               return_value=set(range(4))):
            code = arms.main(argv)
        self.assertEqual(code, arms.PREREQUISITE_SKIP_EXIT)
        report = self.read_report()
        self.assertEqual(report['status'], arms.STATUS_PREREQUISITE_SKIP)
        self.assertEqual(report['plan']['requested_lps'], [1, 2, 4, 8])
        self.assertTrue(any('LP=8 needs 8 allowed CPUs, only 4 available' in item
                            for item in report['unmet_prerequisites']))
        self.assertEqual(report['arms'], [])
        self.assertFalse((self.out / 'lp1').exists())
        self.assertFalse((self.out / '.synthetic_packet.cfhd').exists())
        # The same constrained set without the flag is a usage error, never PASS.
        with mock.patch.object(arms.os, 'sched_getaffinity',
                               return_value=set(range(4))):
            self.assertEqual(arms.main(['--probe', str(self.probe),
                                        '--out', str(self.out), '--lp', '8']), 2)

    def test_started_matrix_still_fails_closed_with_the_flag(self):
        result = self.run_cli('--probe', str(self.probe), '--out', str(self.out),
                              '--lp', '1', '--processes', '1',
                              '--skip-if-unavailable', FAKE_EXIT='3')
        self.assertEqual(result.returncode, 1, result.stderr)
        report = self.read_report()
        self.assertEqual(report['status'], 'BLOCKED_INCOMPLETE')
        self.assertIs(report['complete'], False)
        self.assertNotIn('unmet_prerequisites', report)
        self.assertEqual(report['arms'][0]['exit_codes'], [3])


if __name__ == '__main__':
    unittest.main()
