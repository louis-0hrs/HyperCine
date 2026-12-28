#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Gate the three-sample RGBA4444 F1 hash binding (#18 / #36).

The committed pin is hashes, sizes and structural metadata only. These tests
keep that pin inside the three FilmScan1 samples: 40 bands, channel 3 present
and unnamed, stage geometry qualified for those samples, prescale left
unqualified. The private corpus is re-measured only when a format-f1 root is
configured; otherwise that one check is skipped.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rgba4444_f1_alpha_binding as binding
from test_rgb444_p12_quality import PINNED, PINNED_SCALE

ROOT = Path(__file__).resolve().parents[2]
PIN_PATH = ROOT / 'tests' / 'reference_formats' / 'rgba4444_f1_alpha_pins.json'
CLI = ROOT / 'tests' / 'reference_formats' / 'rgba4444_f1_alpha_binding.py'

# Test-only offline anchor for the three committed sdk.cfhd pin digests and
# sizes. validate_pin checks digest shape and cross-sample relations only;
# this map fails if a committed sdk.cfhd pin is silently altered.
EXPECTED_SDK_CFHD_PINS = {
    'alpha_zero': (
        5976,
        '89d1188c0163533bad164b8e4721409140da9e79ba1e0ed54099188a8d64769c',
    ),
    'alpha_full': (
        5976,
        'ef7e84780f9a9a6d93ea8de86fdcd9964700ae285f0c1772d80c834fabd54856',
    ),
    'alpha_ramp': (
        6304,
        '232031b2054ecaed41896d04a97c6cbe062885bcc6e1a4a30cb304f0217af0ad',
    ),
}


def canonical(value):
    return json.dumps(value, indent=2, sort_keys=True) + '\n'


class F1AlphaBindingTests(unittest.TestCase):
    def test_committed_pin_is_canonical_and_passes_the_gate(self):
        text = PIN_PATH.read_text(encoding='utf-8')
        pin = json.loads(text)
        self.assertEqual(text, canonical(pin))
        self.assertIs(binding.validate_pin(pin), pin)

    def test_three_packets_keep_40_bands_and_an_unnamed_channel_3(self):
        pin = binding.load_pin()
        self.assertEqual([sample['pattern'] for sample in pin['samples']],
                         ['alpha_zero', 'alpha_full', 'alpha_ramp'])
        self.assertEqual(
            [sample['artifacts']['sdk.cfhd']['byte_length'] for sample in pin['samples']],
            [5976, 5976, 6304])
        for sample in pin['samples']:
            packet = sample['packet']
            self.assertEqual(packet['measured_band_total'], 40)
            self.assertEqual(packet['num_channels'], 4)
            self.assertIsNotNone(packet['planes'][3])
            self.assertEqual(packet['planes'][3]['index'], 3)
            self.assertIsNone(packet['planes'][3]['plane'])
            self.assertEqual(packet['planes'][3]['plane_name_status'], 'unresolved')
            self.assertNotEqual(packet['planes'][3]['plane'], 'A')
            self.assertEqual(len(packet['channel_payload_sha256'][3]), 10)

    def test_committed_sdk_cfhd_pin_digests_and_sizes_are_anchored(self):
        pin = binding.load_pin()
        observed = {
            sample['pattern']: (
                sample['artifacts']['sdk.cfhd']['byte_length'],
                sample['artifacts']['sdk.cfhd']['sha256'],
            )
            for sample in pin['samples']
        }
        self.assertEqual(observed, EXPECTED_SDK_CFHD_PINS)

    def test_stage_geometry_and_prescale_are_qualified_separately(self):
        pin = binding.load_pin()
        stage = pin['stage']
        prescale = pin['prescale']
        self.assertEqual(stage['status'], 'qualified_for_these_three_samples_only')
        self.assertTrue(stage['not_an_inverse_stage'])
        self.assertEqual(stage['lowpass'], [16, 16])
        self.assertEqual(stage['levels'], {'1': [64, 64], '2': [32, 32], '3': [16, 16]})
        self.assertEqual(prescale['status'], 'header_observed_alpha_unqualified')
        self.assertEqual(prescale['table'], 10240)
        self.assertEqual(prescale['levels'], [0, 2, 2, 0, 0, 0, 0, 0])
        self.assertFalse(prescale['alpha_prescale_qualified'])
        self.assertEqual(prescale['measurement_status'], 'unqualified')
        self.assertNotEqual(stage['status'], prescale['status'])
        for sample in pin['samples']:
            packet = sample['packet']
            self.assertEqual(packet['lowpass_geometry'], stage['lowpass'])
            self.assertEqual(packet['level_geometry'], stage['levels'])
            self.assertEqual(packet['prescale_status'], 'unqualified')
            self.assertEqual(packet['highpass_quantization'][0], PINNED['filmscan1']['green'])
            for channel in (1, 2, 3):
                self.assertEqual(packet['highpass_quantization'][channel],
                                 PINNED['filmscan1']['chroma'])
            self.assertEqual(packet['highpass_scale'], PINNED_SCALE)

    def test_alpha_findings_stay_inside_the_three_samples(self):
        pin = binding.load_pin()
        controls = pin['controls']
        self.assertEqual(controls['channel3_payload_differences']['alpha_zero_vs_alpha_full'],
                         ['c3:low'])
        self.assertEqual(
            controls['channel3_payload_differences']['alpha_zero_vs_alpha_ramp'],
            ['c3:low', 'c3:3:LH', 'c3:2:LH', 'c3:1:LH'])
        self.assertEqual(controls['sdk_b64a_alpha_exact_pixels'],
                         {'alpha_zero': 16384, 'alpha_full': 16384, 'alpha_ramp': 256})
        self.assertTrue(controls['source_rgb_identical'])
        self.assertEqual(controls['source_rgb_unique_triples'], 16384)
        self.assertTrue(pin['alpha']['limited_to_these_three_samples'])
        self.assertIsNone(pin['alpha']['plane'])
        joined = ' '.join(pin['not_claimed']).lower()
        for needle in ('not labelled a', 'alpha prescale is not qualified',
                       'straight versus premultiplied', 'no alpha pixel oracle',
                       'other qualities', 'f2', 'raw',
                       'production decoder or encoder acceptance'):
            self.assertIn(needle, joined)

    def test_pin_contains_no_machine_paths(self):
        text = PIN_PATH.read_text(encoding='utf-8')
        self.assertNotIn('/home/', text)
        self.assertNotIn('/Users/', text)
        self.assertNotIn('nas-', text)
        self.assertNotRegex(text, r'(?i)\b[a-z]:[\\/]')

    def test_removing_a_required_exclusion_fails_the_gate(self):
        pin = binding.load_pin()
        for needle in binding.NOT_CLAIMED_NEEDLES:
            with self.subTest(needle=needle):
                mutant = copy.deepcopy(pin)
                before = len(mutant['not_claimed'])
                mutant['not_claimed'] = [entry for entry in mutant['not_claimed']
                                         if needle not in entry.lower()]
                self.assertLess(len(mutant['not_claimed']), before)
                with self.assertRaisesRegex(binding.BindingError, 'not_claimed'):
                    binding.validate_pin(mutant)

    def test_labelling_plane_3_or_qualifying_prescale_fails_the_gate(self):
        pin = binding.load_pin()
        labelled = copy.deepcopy(pin)
        labelled['samples'][0]['packet']['planes'][3]['plane'] = 'A'
        with self.assertRaisesRegex(binding.BindingError, 'not labelled A'):
            binding.validate_pin(labelled)
        qualified = copy.deepcopy(pin)
        qualified['samples'][0]['packet']['prescale_status'] = 'qualified'
        qualified['prescale']['measurement_status'] = 'qualified'
        qualified['prescale']['alpha_prescale_qualified'] = True
        with self.assertRaisesRegex(binding.BindingError, 'unqualified'):
            binding.validate_pin(qualified)

    def test_a_color_payload_change_fails_the_gate(self):
        pin = binding.load_pin()
        mutant = copy.deepcopy(pin)
        digest = mutant['samples'][0]['packet']['channel_payload_sha256'][0][0]
        mutant['samples'][0]['packet']['channel_payload_sha256'][0][0] = '0' * 64
        self.assertNotEqual(digest, '0' * 64)
        with self.assertRaisesRegex(binding.BindingError, 'payload differences'):
            binding.validate_pin(mutant)

    def test_missing_or_wrong_artifact_bytes_are_refused(self):
        pin = binding.load_pin()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(binding.BindingError, 'missing artifact'):
                binding.verify_corpus(root, pin)
            record = pin['corpus']['manifest']
            target = root.joinpath(*record['path'].split('/'))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'\x00' * record['byte_length'])
            with self.assertRaisesRegex(binding.BindingError, 'SHA-256 mismatch'):
                binding.verify_corpus(root, pin)

    def test_cli_check_accepts_the_committed_pin(self):
        run = subprocess.run(
            [sys.executable, '-I', str(CLI), '--check'],
            capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(run.stdout.startswith('PASS '), run.stdout)
        self.assertIn('prescale unqualified', run.stdout)

    def test_configured_corpus_reproduces_the_pin_or_is_skipped(self):
        root = binding.resolve_f1_root()
        if root is None:
            self.skipTest('no HYPERCINE_RGBA4444_F1_ROOT or format-f1 directory '
                          'under HYPERCINE_GOLDEN_DIR')
        pin = binding.load_pin()
        self.assertIs(binding.verify_corpus(root, pin), pin)

    def test_explicit_missing_root_is_an_error_not_a_skip(self):
        with self.assertRaisesRegex(binding.BindingError, 'not a directory'):
            binding.resolve_f1_root({'HYPERCINE_RGBA4444_F1_ROOT': os.devnull})


if __name__ == '__main__':
    unittest.main()
