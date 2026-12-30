# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Contract controls for the #159 S3 bounded synthetic control probe.

No decoder is built or required here: a small fake probe emits the existing
probe-vocabulary JSONL so every fail-closed rule can be exercised cheaply.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synthetic_control as probe  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
MODAL_DIGEST = 'a' * 64
ALT_DIGEST = 'b' * 64

FAKE_PROBE = r'''#!/bin/sh
if [ "$1" = "--encode" ]; then
  if [ -n "$FAKE_PROBE_ENCODE_FAIL" ]; then exit 4; fi
  printf 'synthetic-fake-packet' > "$2"
  bytes=$(wc -c < "$2" | tr -d ' ')
  sha=$(sha256sum "$2" | cut -d' ' -f1)
  echo "{\"packet_bytes\":$bytes,\"packet_sha256\":\"$sha\",\"affinity_cpus\":1,\"cpu_max\":0}"
  exit 0
fi
calls=${1:-1}
cpu_max=${2:-0}
packet=$3
if [ -n "$FAKE_PROBE_HANG" ]; then sleep 60; fi
if [ -n "$FAKE_PROBE_FAIL" ] && [ "$calls" = "1" ]; then exit 3; fi
bytes=$(wc -c < "$packet" | tr -d ' ')
sha=$(sha256sum "$packet" | cut -d' ' -f1)
echo "{\"packet_bytes\":$bytes,\"packet_sha256\":\"$sha\",\"affinity_cpus\":1,\"cpu_max\":$cpu_max}"
if [ -n "$FAKE_PROBE_DROP_CALLS" ] && [ "$calls" -gt 1 ]; then calls=$((calls - 1)); fi
i=0
while [ "$i" -lt "$calls" ]; do
  digest=''' + ('a' * 64) + r'''
  if [ -n "$FAKE_PROBE_DIVERGE" ] && [ "$i" = "1" ] && [ "$calls" -gt 1 ]; then
    if [ -n "$FAKE_PROBE_COUNTER" ]; then
      n=$(cat "$FAKE_PROBE_COUNTER" 2>/dev/null || echo 0)
      n=$((n + 1))
      echo "$n" > "$FAKE_PROBE_COUNTER"
      if [ $((n % 2)) -eq 1 ]; then digest=''' + ('b' * 64) + r'''; fi
    else
      digest=''' + ('b' * 64) + r'''
    fi
  fi
  if [ -n "$FAKE_PROBE_BAD_CPU_MAX" ]; then
    used=$((cpu_max + 1))
  else
    used=$cpu_max
  fi
  echo "{\"call\":$i,\"status\":\"ok\",\"code\":0,\"width\":1920,\"height\":1080,\"pitch\":7680,\"frame_sha256\":\"$digest\",\"elapsed_ms\":1.0,\"decoder_threads\":13,\"worker_threads\":12,\"affinity_cpus\":1,\"cpu_max\":$used,\"oversubscribed\":true}"
  i=$((i + 1))
done
'''


def make_fake_probe(directory):
    path = Path(directory) / 'fake_probe.sh'
    path.write_text(FAKE_PROBE, encoding='utf-8')
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class SyntheticControlContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fake = make_fake_probe(self.root)

    def run_cli(self, *arguments, **environment):
        env = dict(os.environ)
        env.update(environment)
        return subprocess.run(
            [sys.executable, '-B', str(Path(probe.__file__)), *arguments],
            capture_output=True, text=True, env=env, timeout=120)

    def complete_run(self, **environment):
        out = self.root / ('run-%d' % len(list(self.root.glob('run-*'))))
        env = dict(os.environ, **environment) if environment else None
        report, _ = probe.run_probe(self.fake, out, env=env)
        return out, report

    def test_preregistered_n_and_config_are_fixed(self):
        plan = probe.preregistered_plan()
        self.assertEqual(plan['arms'][probe.ARM_WITHIN],
                         {'processes': 10, 'calls_per_process': 10, 'decode_calls': 100})
        self.assertEqual(plan['arms'][probe.ARM_FRESH],
                         {'processes': 60, 'calls_per_process': 1, 'decode_calls': 60})
        self.assertEqual(plan['child_timeout_seconds'], 20)
        self.assertEqual(plan['cpu_max'], 8)
        self.assertEqual(plan['affinity_cpus'], 1)
        self.assertEqual(plan['interval']['method'], 'wilson')
        self.assertEqual(plan['interval']['confidence'], 0.95)
        probe.validate_plan(plan)
        self.assertTrue(probe.plan_matches_preregistration(plan))
        for mutate in ({'child_timeout_seconds': None},
                       {'child_timeout_seconds': 0},
                       {'child_timeout_seconds': -1},
                       {'cpu_max': 0},
                       {'affinity_cpus': 0},
                       {'read_buffer_bytes': 0}):
            broken = copy.deepcopy(plan)
            broken.update(mutate)
            with self.subTest(mutate=mutate), self.assertRaises(probe.ProbeError):
                probe.validate_plan(broken)

    def test_wilson_interval_bounds_and_width(self):
        lower, upper = probe.wilson_interval(0, 60)
        self.assertEqual(lower, 0.0)
        self.assertGreater(upper, 0.0)
        self.assertLess(upper, 0.07)
        lower, upper = probe.wilson_interval(60, 60)
        self.assertEqual(upper, 1.0)
        self.assertLess(lower, 1.0)
        tight = probe.wilson_interval(10, 100)
        wide = probe.wilson_interval(10, 40)
        self.assertLess(tight[1] - tight[0], wide[1] - wide[0])
        self.assertLessEqual(tight[0], 0.1)
        self.assertGreaterEqual(tight[1], 0.1)
        for bad in ((-1, 10), (11, 10), (1, 0)):
            with self.assertRaises(ValueError):
                probe.wilson_interval(*bad)

    def test_call_summary_counts_population_and_interval(self):
        calls = ([{'call': 0, 'frame_sha256': MODAL_DIGEST}] * 90
                 + [{'call': 0, 'frame_sha256': ALT_DIGEST}] * 10)
        summary = probe.summarise_calls(calls)
        self.assertEqual(summary['decode_calls'], 100)
        self.assertEqual(summary['modal_frame_sha256'], MODAL_DIGEST)
        self.assertEqual(summary['modal_frame_calls'], 90)
        self.assertEqual(summary['divergent_calls'], 10)
        self.assertEqual(summary['distinct_frame_digests'], 2)
        self.assertEqual(sum(item['calls'] for item in summary['digest_population']), 100)
        self.assertEqual(summary['digest_population'][0],
                         {'frame_sha256': MODAL_DIGEST, 'calls': 90})
        lower, upper = probe.wilson_interval(10, 100)
        self.assertAlmostEqual(summary['wilson_95pct']['lower'], round(lower, 6), places=6)
        self.assertAlmostEqual(summary['wilson_95pct']['upper'], round(upper, 6), places=6)
        self.assertEqual(summary['wilson_95pct']['method'], 'wilson')
        self.assertEqual(summary['modal_by_ordinal'][0]['call'], 0)
        self.assertIsNotNone(summary['modal_definition'])
        with self.assertRaises(ValueError):
            probe.summarise_calls([])
        with self.assertRaises(ValueError):
            probe.summarise_calls([{'call': 0, 'frame_sha256': 'not-a-digest'}])
        with self.assertRaises(ValueError):
            probe.summarise_calls([{'frame_sha256': MODAL_DIGEST}])

    def test_divergence_is_counted_per_call_ordinal(self):
        # A deterministic per-ordinal phase (different digest for each ordinal,
        # repeated across processes) is not divergence.
        deterministic = ([{'call': 0, 'frame_sha256': MODAL_DIGEST}] * 10
                         + [{'call': 1, 'frame_sha256': ALT_DIGEST}] * 10)
        summary = probe.summarise_calls(deterministic)
        self.assertEqual(summary['decode_calls'], 20)
        self.assertEqual(summary['divergent_calls'], 0)
        self.assertEqual(summary['distinct_frame_digests'], 2)
        self.assertEqual(len(summary['modal_by_ordinal']), 2)
        self.assertIsNone(summary['modal_frame_sha256'])
        # Scatter at one ordinal is counted; the clean ordinal is not.
        mixed = ([{'call': 0, 'frame_sha256': MODAL_DIGEST}] * 10
                 + [{'call': 1, 'frame_sha256': MODAL_DIGEST}] * 5
                 + [{'call': 1, 'frame_sha256': ALT_DIGEST}] * 5)
        summary = probe.summarise_calls(mixed)
        self.assertEqual(summary['divergent_calls'], 5)
        self.assertEqual(summary['modal_frame_calls'], 15)
        by_ordinal = {entry['call']: entry for entry in summary['modal_by_ordinal']}
        self.assertEqual(by_ordinal[0]['divergent_calls'], 0)
        self.assertEqual(by_ordinal[1]['divergent_calls'], 5)

    def test_complete_fake_run_is_labelled_synthetic_control_not_pass(self):
        out, report = self.complete_run()
        self.assertTrue(report['complete'])
        self.assertEqual(report['status'], probe.STATUS_COMPLETE)
        self.assertEqual(report['evidence_kind'], 'linux_synthetic_control')
        self.assertEqual(report['classification'], 'SYNTHETIC_CONTROL')
        self.assertFalse(report['original_sdk_oracle'])
        self.assertNotEqual(report['classification'], 'PASS')
        self.assertNotEqual(report['evidence_kind'], 'original_sdk_matched_input')
        self.assertTrue(report['never_reported_as_pass'])
        self.assertTrue(report['preregistration_match'])
        self.assertEqual(report['pre_registration']['n'][probe.ARM_WITHIN]['decode_calls'], 100)
        self.assertEqual(report['pre_registration']['n'][probe.ARM_FRESH]['decode_calls'], 60)
        self.assertEqual(report['pre_registration']['child_timeout_seconds'], 20)
        for name, calls, processes in ((probe.ARM_WITHIN, 100, 10),
                                       (probe.ARM_FRESH, 60, 60)):
            arm = report['arms'][name]
            self.assertTrue(arm['complete'])
            self.assertEqual(arm['processes'], processes)
            self.assertEqual(arm['decode_calls'], calls)
            self.assertEqual(arm['calls_per_process'], calls // processes)
            self.assertEqual(arm['cpu_max'], [8])
            self.assertEqual(arm['affinity_cpus'], [1])
            self.assertEqual(arm['packet_sha256'],
                             [hashlib.sha256(b'synthetic-fake-packet').hexdigest()])
            self.assertTrue(arm['oversubscribed'])
            self.assertEqual(arm['summary']['divergent_calls'], 0)
            self.assertEqual(arm['summary']['distinct_frame_digests'], 1)
            self.assertIn('wilson_95pct', arm['summary'])
            self.assertIsNotNone(arm['summary']['wilson_95pct']['upper'])
        self.assertIsNotNone(report['total'])
        self.assertEqual(report['total']['decode_calls'], 160)
        self.assertEqual(sorted(report['fail_closed'].keys()),
                         ['blocked', 'complete', 'errors', 'status'])
        self.assertEqual(report['fail_closed']['errors'], [])
        # No host paths from the temporary directory leak into the report.
        text = json.dumps(report)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(str(self.fake), text)
        self.assertFalse(re.search(r'/(?:home|Users|mnt|tmp|var)/', text))
        # Output layout is one arm directory with one jsonl per fresh process.
        for name, processes in ((probe.ARM_WITHIN, 10), (probe.ARM_FRESH, 60)):
            files = sorted((out / name).glob('*.jsonl'))
            self.assertEqual(len(files), processes)
        self.assertFalse((out / probe.PACKET_TEMP_NAME).exists())
        self.assertEqual(report['synthetic_input']['packet_sha256'],
                         hashlib.sha256(b'synthetic-fake-packet').hexdigest())

    def test_fake_run_divergent_population_is_counted(self):
        out, report = self.complete_run(
            FAKE_PROBE_DIVERGE='1',
            FAKE_PROBE_COUNTER=str(self.root / 'probe-counter'))
        within = report['arms'][probe.ARM_WITHIN]
        fresh = report['arms'][probe.ARM_FRESH]
        self.assertEqual(within['summary']['divergent_calls'], 5)
        self.assertEqual(within['summary']['modal_frame_calls'], 95)
        self.assertEqual(within['summary']['distinct_frame_digests'], 2)
        self.assertEqual(fresh['summary']['divergent_calls'], 0)
        self.assertEqual(report['total']['divergent_calls'], 5)
        self.assertEqual(report['total']['decode_calls'], 160)

    def test_output_is_consumed_by_existing_evidence_builder(self):
        out, report = self.complete_run()
        self.assertTrue(report['complete'])
        destination = self.root / 'builder.json'
        run = subprocess.run(
            [sys.executable, '-B', str(REPO / 'ci/build_rca159_evidence.py'),
             str(destination), str(out)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        document = json.loads(destination.read_text(encoding='utf-8'))
        self.assertEqual(len(document['cells']), 2)
        cells = {cell['cell']: cell for cell in document['cells']}
        self.assertEqual(cells[probe.ARM_WITHIN]['decode_calls'], 100)
        self.assertEqual(cells[probe.ARM_FRESH]['decode_calls'], 60)
        self.assertEqual(cells[probe.ARM_WITHIN]['calls_per_process'], 10)
        self.assertEqual(cells[probe.ARM_FRESH]['calls_per_process'], 1)
        self.assertEqual(cells[probe.ARM_WITHIN]['divergent_calls'], 0)
        self.assertIsNone(cells[probe.ARM_WITHIN]['modal_frame_sha256'])
        self.assertEqual(len(cells[probe.ARM_WITHIN]['modal_by_ordinal']), 10)
        # The generated report itself must not inherit the legacy October
        # receipt claims for a multi-call synthetic run.
        self.assertEqual(document['evidence_kind'], 'linux_synthetic_control')
        self.assertEqual(document['classification'], 'SYNTHETIC_CONTROL')
        self.assertIs(document['original_sdk_oracle'], False)
        self.assertIs(document['matched_input_evidence'], False)
        self.assertIsNone(document['measured_utc'])
        self.assertIn('measured_utc_note', document)
        self.assertEqual(document['environment']['packet_bytes'],
                         len(b'synthetic-fake-packet'))
        self.assertEqual(document['environment']['packet_sha256'],
                         hashlib.sha256(b'synthetic-fake-packet').hexdigest())
        self.assertNotEqual(document['environment']['packet_bytes'], 900396)
        self.assertNotIn('calls_per_process', document['method'])
        self.assertEqual(document['method']['calls_per_process_by_cell'],
                         {probe.ARM_WITHIN: 10, probe.ARM_FRESH: 1})
        text = destination.read_text(encoding='utf-8')
        self.assertNotIn('2026-10-18', text)
        self.assertNotIn(
            '2b9a28dec5b015bf76a1ba3bce5a458167bd07bd061dbb59a97c00eece4fec52', text)
        # A mixed cell keeps the per-ordinal rate: 5 divergent of 100, not 95.
        out2, report2 = self.complete_run(
            FAKE_PROBE_DIVERGE='1',
            FAKE_PROBE_COUNTER=str(self.root / 'builder-counter'))
        self.assertTrue(report2['complete'])
        destination2 = self.root / 'builder-divergent.json'
        run2 = subprocess.run(
            [sys.executable, '-B', str(REPO / 'ci/build_rca159_evidence.py'),
             str(destination2), str(out2)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(run2.returncode, 0, run2.stderr)
        cells2 = {cell['cell']: cell
                  for cell in json.loads(destination2.read_text(encoding='utf-8'))['cells']}
        self.assertEqual(cells2[probe.ARM_WITHIN]['divergent_calls'], 5)
        self.assertEqual(cells2[probe.ARM_FRESH]['divergent_calls'], 0)

    def test_legacy_single_call_sweep_keeps_receipt_unchanged(self):
        sweep = self.root / 'legacy' / 'cellA'
        sweep.mkdir(parents=True)
        header = {'packet_bytes': 900396,
                  'packet_sha256': '2b9a28dec5b015bf76a1ba3bce5a458167bd07bd061dbb59a97c00eece4fec52',
                  'affinity_cpus': 48, 'cpu_max': 8}
        call = {'call': 0, 'status': 'ok', 'code': 0, 'width': 1920,
                'height': 1080, 'pitch': 7680, 'frame_sha256': MODAL_DIGEST,
                'decoder_threads': 5, 'affinity_cpus': 48, 'cpu_max': 8}
        for index in range(2):
            (sweep / ('p%02d.jsonl' % index)).write_text(
                json.dumps(header) + '\n' + json.dumps(call) + '\n',
                encoding='utf-8')
        destination = self.root / 'legacy-builder.json'
        run = subprocess.run(
            [sys.executable, '-B', str(REPO / 'ci/build_rca159_evidence.py'),
             str(destination), str(sweep.parent)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        document = json.loads(destination.read_text(encoding='utf-8'))
        self.assertEqual(document['measured_utc'], '2026-10-18')
        self.assertEqual(document['environment']['packet_bytes'], 900396)
        self.assertEqual(document['method']['calls_per_process'], 1)
        self.assertIn('One decode call per fresh process', document['method']['note'])
        self.assertNotIn('evidence_kind', document)
        self.assertEqual([cell['calls_per_process'] for cell in document['cells']], [1])

    def test_multicall_sweep_without_single_packet_pin_is_rejected(self):
        out, report = self.complete_run()
        self.assertTrue(report['complete'])
        # Two different packet pins in one multi-call sweep: fail closed.
        for name in sorted((out / probe.ARM_FRESH).glob('*.jsonl'))[:1]:
            lines = name.read_text(encoding='utf-8').splitlines()
            header = json.loads(lines[0])
            header['packet_sha256'] = ALT_DIGEST
            lines[0] = json.dumps(header)
            name.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        destination = self.root / 'builder-pin-conflict.json'
        run = subprocess.run(
            [sys.executable, '-B', str(REPO / 'ci/build_rca159_evidence.py'),
             str(destination), str(out)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 3)
        self.assertIn('exactly one packet pin', run.stderr)
        self.assertFalse(destination.exists())

    def test_missing_arm_blocks_never_passes(self):
        out, report = self.complete_run()
        shutil.rmtree(out / probe.ARM_FRESH)
        evaluated = probe.evaluate_sweep(out)
        self.assertFalse(evaluated['complete'])
        self.assertEqual(evaluated['status'], probe.STATUS_BLOCKED)
        self.assertTrue(any('fresh_process' in error and 'missing' in error
                            for error in evaluated['fail_closed']['errors']))
        self.assertEqual(evaluated['classification'], 'SYNTHETIC_CONTROL')
        run = self.run_cli('--evaluate', str(out))
        self.assertEqual(run.returncode, 1)
        parsed = json.loads(run.stdout)
        self.assertEqual(parsed['status'], probe.STATUS_BLOCKED)
        self.assertNotEqual(parsed['classification'], 'PASS')

    def test_truncated_arm_blocks(self):
        out, report = self.complete_run(FAKE_PROBE_DROP_CALLS='1')
        self.assertFalse(report['complete'])
        self.assertEqual(report['status'], probe.STATUS_BLOCKED)
        within = report['arms'][probe.ARM_WITHIN]
        self.assertFalse(within['complete'])
        self.assertLess(within['decode_calls'], 100)
        self.assertTrue(any('expected 10 call records' in error
                            for error in within['errors']))
        self.assertTrue(report['fail_closed']['blocked'])
        # A whole missing process file also blocks.
        out2, complete = self.complete_run()
        self.assertTrue(complete['complete'])
        (out2 / probe.ARM_WITHIN / 'p07.jsonl').unlink()
        evaluated = probe.evaluate_sweep(out2)
        self.assertFalse(evaluated['complete'])
        self.assertTrue(any('do not match pre-registered count' in error
                            for error in evaluated['arms'][probe.ARM_WITHIN]['errors']))

    def test_failed_process_blocks(self):
        out, report = self.complete_run(FAKE_PROBE_FAIL='1')
        self.assertFalse(report['complete'])
        self.assertEqual(report['status'], probe.STATUS_BLOCKED)
        fresh = report['arms'][probe.ARM_FRESH]
        self.assertFalse(fresh['complete'])
        self.assertEqual(fresh['timeouts'], 0)
        self.assertTrue(fresh['failed_processes'])
        self.assertTrue(any('exit' in error.lower() or 'found 0' in error
                            for error in fresh['errors']))

    def test_wrong_cpu_max_is_rejected_fail_closed(self):
        out, report = self.complete_run(FAKE_PROBE_BAD_CPU_MAX='1')
        self.assertFalse(report['complete'])
        self.assertEqual(report['status'], probe.STATUS_BLOCKED)
        self.assertTrue(any('cpu_max mismatch' in error
                            for error in report['arms'][probe.ARM_WITHIN]['errors']))

    def test_packet_difference_across_processes_blocks(self):
        out, report = self.complete_run()
        self.assertTrue(report['complete'])
        original = report['synthetic_input']['packet_sha256']
        path = out / probe.ARM_WITHIN / 'p00.jsonl'
        path.write_text(path.read_text(encoding='utf-8').replace(original, 'd' * 64),
                        encoding='utf-8')
        evaluated = probe.evaluate_sweep(out)
        self.assertFalse(evaluated['complete'])
        self.assertTrue(any('differs across processes' in error
                            for error in evaluated['arms'][probe.ARM_WITHIN]['errors']))

    def test_encode_failure_blocks_all_arms(self):
        out = self.root / 'encode-fail'
        report, _ = probe.run_probe(self.fake, out,
                                    env=dict(os.environ, FAKE_PROBE_ENCODE_FAIL='1'))
        self.assertFalse(report['complete'])
        self.assertEqual(report['status'], probe.STATUS_BLOCKED)
        self.assertEqual(report['classification'], 'SYNTHETIC_CONTROL')
        self.assertTrue(any('packet encode' in error
                            for error in report['fail_closed']['errors']))
        for name in probe.ARM_NAMES:
            self.assertFalse(report['arms'][name]['complete'])

    def test_timeout_kills_child_and_blocks(self):
        out = self.root / 'timeout-run'
        plan = probe.preregistered_plan()
        plan['child_timeout_seconds'] = 0.1
        started = time.monotonic()
        # Only the within arm is needed to prove the child deadline; stop after
        # the first arm's processes by running the full plan on the hang fake.
        report, _ = probe.run_probe(self.fake, out, plan=plan,
                                    env=dict(os.environ, FAKE_PROBE_HANG='1'))
        elapsed = time.monotonic() - started
        # 70 hanging processes x 0.1 s is bounded; without a deadline each
        # would sleep 60 s (4200 s total).
        self.assertLess(elapsed, 30.0)
        self.assertFalse(report['complete'])
        self.assertEqual(report['status'], probe.STATUS_BLOCKED)
        for name in probe.ARM_NAMES:
            arm = report['arms'][name]
            self.assertFalse(arm['complete'])
            self.assertEqual(arm['timeouts'], arm['processes'])
            self.assertEqual(arm['processes_ok'], 0)
            self.assertTrue(any('timed out after' in error for error in arm['errors']))
        # The timeout is part of the pre-registration; overriding it is also
        # reported as a pre-registration mismatch, never silently accepted.
        self.assertFalse(report['preregistration_match'])

    def test_removed_timeout_fails_closed(self):
        plan = probe.preregistered_plan()
        plan['child_timeout_seconds'] = None
        with self.assertRaises(probe.ProbeError):
            probe.validate_plan(plan)
        with self.assertRaises(probe.ProbeError):
            probe.run_probe(self.fake, self.root / 'no-timeout', plan=plan)

    def test_evaluate_cli_and_summary_output(self):
        out, _ = self.complete_run()
        summary = self.root / 'evaluated.json'
        run = self.run_cli('--evaluate', str(out), '--summary', str(summary),
                           '--date', '2026-12-25')
        self.assertEqual(run.returncode, 0)
        parsed = json.loads(run.stdout)
        self.assertEqual(parsed['measured_utc'], '2026-12-25')
        self.assertTrue(parsed['complete'])
        self.assertEqual(json.loads(summary.read_text(encoding='utf-8'))['status'],
                         probe.STATUS_COMPLETE)

    def test_cli_rejects_missing_probe_and_missing_arguments(self):
        run = self.run_cli('--probe', str(self.root / 'absent'), '--out', str(self.root / 'o'))
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)['status'], 'INVALID_INPUT')
        self.assertNotIn(str(self.root), run.stdout)
        run = self.run_cli()
        self.assertEqual(run.returncode, 2)


if __name__ == '__main__':
    unittest.main()
