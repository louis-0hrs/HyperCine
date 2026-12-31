#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Deterministic gate for the RGBA4444 p12 reference-model report (#18 S4).

The report is a synthetic reference-model record, not an original-packet
measurement or an alpha image claim. These tests keep it reproducible: the
committed JSON must equal the canonical regeneration from the deterministic
four-plane fixture, the measurement block must equal the band-contract CLI's
own `--json` output for that fixture, and every synthetic-only limitation must
stay named in `not_claimed`.
"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rgb444_band_contract as contract
import rgba4444_reference as reference

ROOT = Path(__file__).resolve().parents[2]
REPORT_PATH = ROOT / 'docs' / 'validation' / 'rgba4444-p12' / 'report.json'
BAND_CONTRACT_CLI = ROOT / 'tests' / 'reference_formats' / 'rgb444_band_contract.py'
REFERENCE_CLI = ROOT / 'tests' / 'reference_formats' / 'rgba4444_reference.py'


def canonical(value):
    return json.dumps(value, indent=2, sort_keys=True) + '\n'


class ReferenceReportGateTests(unittest.TestCase):
    def test_committed_report_is_the_canonical_regeneration(self):
        text = REPORT_PATH.read_text(encoding='utf-8')
        self.assertEqual(text, canonical(reference.build_report()))
        self.assertEqual(json.loads(text), reference.build_report())

    def test_committed_report_passes_the_gate(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        self.assertIs(reference.validate_report(report), report)
        self.assertEqual(report['status'], 'SYNTHETIC_ONLY')
        self.assertEqual(report['profiles']['status'], 'NOT_MEASURED')
        joined = ' '.join(report['not_claimed']).lower()
        for needle in ('alpha semantics', 'pixel parity',
                       'production decoder or encoder acceptance',
                       'no original gopro rgba4444 p12 packet'):
            self.assertIn(needle, joined)

    def test_measurement_block_equals_the_band_contract_cli_output(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / 'synthetic_rgba4444_p12.cfhd'
            output = Path(tmp) / 'measurement.json'
            fixture.write_bytes(reference.build_reference_fixture())
            run = subprocess.run(
                [sys.executable, '-I', str(BAND_CONTRACT_CLI),
                 '--packet', str(fixture), '--json', str(output)],
                capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(run.stdout.startswith('1920x1080 '), run.stdout)
            self.assertIn('channels=4 subbands=10 bands=40', run.stdout)
            self.assertEqual(output.read_text(encoding='utf-8'),
                             canonical(report['measurement']))

    def test_cli_check_and_regeneration_accept_the_committed_report(self):
        committed = REPORT_PATH.read_text(encoding='utf-8')
        ok = subprocess.run(
            [sys.executable, '-I', str(REFERENCE_CLI), '--check',
             str(REPORT_PATH)],
            capture_output=True, text=True, check=False)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertTrue(ok.stdout.startswith('PASS '), ok.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'report.json'
            wrote = subprocess.run(
                [sys.executable, '-I', str(REFERENCE_CLI), '--json',
                 str(output)],
                capture_output=True, text=True, check=False)
            self.assertEqual(wrote.returncode, 0, wrote.stderr)
            self.assertTrue(wrote.stdout.startswith('WROTE '), wrote.stdout)
            self.assertEqual(output.read_text(encoding='utf-8'), committed)

    def test_cli_check_refuses_a_report_with_a_removed_exclusion(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        mutant = copy.deepcopy(report)
        mutant['not_claimed'] = [entry for entry in mutant['not_claimed']
                                 if 'pixel parity' not in entry.lower()]
        self.assertNotEqual(mutant, report)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'mutant.json'
            path.write_text(canonical(mutant), encoding='utf-8')
            bad = subprocess.run(
                [sys.executable, '-I', str(REFERENCE_CLI), '--check',
                 str(path)],
                capture_output=True, text=True, check=False)
            self.assertEqual(bad.returncode, 1)
            self.assertTrue(bad.stderr.startswith('FAIL '), bad.stderr)

    def test_removing_any_required_not_claimed_entry_fails_the_gate(self):
        report = reference.build_report()
        for requirement, needle in reference.REQUIRED_NOT_CLAIMED.items():
            with self.subTest(requirement=requirement):
                mutant = copy.deepcopy(report)
                before = len(mutant['not_claimed'])
                mutant['not_claimed'] = [entry for entry in mutant['not_claimed']
                                         if needle.lower() not in entry.lower()]
                self.assertEqual(len(mutant['not_claimed']), before - 1)
                with self.assertRaisesRegex(reference.ReferenceReportError,
                                            'not_claimed'):
                    reference.validate_report(mutant)

    def test_changed_fixture_band_geometry_changes_the_measurement(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        mutant = reference.measure_fixture_bytes(
            reference.build_reference_fixture(height=1088))
        self.assertNotEqual(canonical(mutant),
                            canonical(report['measurement']))
        self.assertNotEqual(mutant['packet_sha256'],
                            report['measurement']['packet_sha256'])
        mutant_report = copy.deepcopy(report)
        mutant_report['measurement'] = mutant
        with self.assertRaises(reference.ReferenceReportError):
            reference.validate_report(mutant_report)

    def test_edited_band_width_in_the_report_fails_the_gate(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        mutant = copy.deepcopy(report)
        mutant['measurement']['packet']['channels'][0]['bands'][0]['width'] += 1
        with self.assertRaisesRegex(reference.ReferenceReportError,
                                    'highpass geometry must stay'):
            reference.validate_report(mutant)

    def test_edited_payload_field_in_the_report_fails_the_gate(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        mutant = copy.deepcopy(report)
        mutant['measurement']['packet']['channels'][0]['bands'][0][
            'payload_bytes'] += 4
        with self.assertRaisesRegex(reference.ReferenceReportError,
                                    'fresh fixture measurement'):
            reference.validate_report(mutant)

    def test_mismatched_packet_sha256_in_the_report_fails_the_gate(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        mutant = copy.deepcopy(report)
        original = mutant['measurement']['packet_sha256']
        mutant['measurement']['packet_sha256'] = (
            '0' * 64 if original != '0' * 64 else '1' * 64)
        self.assertNotEqual(mutant['measurement']['packet_sha256'], original)
        self.assertEqual(mutant['measurement']['packet'],
                         report['measurement']['packet'])
        with self.assertRaisesRegex(reference.ReferenceReportError,
                                    'packet_sha256'):
            reference.validate_report(mutant)

    def test_cli_check_refuses_a_report_with_a_mismatched_packet_sha256(self):
        report = json.loads(REPORT_PATH.read_text(encoding='utf-8'))
        mutant = copy.deepcopy(report)
        original = mutant['measurement']['packet_sha256']
        mutant['measurement']['packet_sha256'] = (
            '0' * 64 if original != '0' * 64 else '1' * 64)
        self.assertNotEqual(mutant['measurement']['packet_sha256'], original)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'mutant_sha256.json'
            path.write_text(canonical(mutant), encoding='utf-8')
            bad = subprocess.run(
                [sys.executable, '-I', str(REFERENCE_CLI), '--check',
                 str(path)],
                capture_output=True, text=True, check=False)
            self.assertEqual(bad.returncode, 1)
            self.assertTrue(bad.stderr.startswith('FAIL '), bad.stderr)

    def test_fixture_is_deterministic_and_has_four_distinct_planes(self):
        first = reference.build_reference_fixture()
        second = reference.build_reference_fixture()
        self.assertEqual(first, second)
        packet = contract.measure_packet(first)
        self.assertEqual(packet['measured_band_total'], 40)
        self.assertEqual(len(packet['channels']), 4)
        digests = [c['lowpass']['payload_sha256'] for c in packet['channels']]
        self.assertEqual(len(set(digests)), 4)
        self.assertIsNone(packet['channels'][3]['plane'])
        self.assertEqual(packet['channels'][3]['plane_name_status'],
                         'unresolved')
        self.assertNotEqual(packet['channels'][3]['plane'], 'A')

    def test_report_contains_no_machine_paths(self):
        text = REPORT_PATH.read_text(encoding='utf-8')
        self.assertNotIn('/home/', text)
        self.assertNotIn('/Users/', text)
        self.assertNotRegex(text, r'(?i)\b[a-z]:[\\/]')


if __name__ == '__main__':
    unittest.main()
