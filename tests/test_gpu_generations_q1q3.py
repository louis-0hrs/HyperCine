# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Corpus-free unit tests for tools/measure_gpu_generations_q1q3.py (#383)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import measure_gpu_generations_q1q3 as q


def sample_row(series='fixed', width=128, height=64, quality=6, gens=50):
    fpg = 2 if series == 'adaptive' else 1
    return {
        'series': series, 'pattern': 'edges', 'width': width, 'height': height,
        'quality': quality, 'gens': gens, 'gpu': 'Test GPU',
        'checkpoints': [{'g': g, 'frames': []} for g in (1, 2, 5, 10, 25, 50) if g <= gens],
        'total_frames': gens * fpg, 'cuda_dispatches': gens * fpg * 6,
        'min_bytes': 1000, 'max_bytes': 2000,
        'cpu_gpu_mismatches': 0, 'packet_mismatches': 0,
        'coeff_mismatches': 0, 'state_mismatches': 0,
        'first_repeat_from': -1, 'first_repeat_at': -1, 'period': 0,
        'min_fs3_psnr': 42.5, 'chain_fnv64': '0123456789abcdef', 'first_mismatch': '',
    }


class GpuGenerationValidatorTests(unittest.TestCase):
    def test_valid_fixed_and_adaptive(self):
        self.assertEqual(q.validate_row(sample_row(), 'fixed', 128, 64, 6, 50)['cuda_dispatches'], 300)
        self.assertEqual(q.validate_row(sample_row('adaptive', 384, 216, 3, 50),
                                        'adaptive', 384, 216, 3, 50)['cuda_dispatches'], 600)

    def test_rejects_any_cpu_gpu_divergence(self):
        for field in ('cpu_gpu_mismatches', 'packet_mismatches', 'coeff_mismatches', 'state_mismatches'):
            row = sample_row()
            row[field] = 1
            row['first_mismatch'] = 'g=25 f=0 p=1 x=4 y=4 cpu=500 gpu=501'
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'divergence'):
                q.validate_row(row, 'fixed', 128, 64, 6, 50)

    def test_rejects_dispatch_shortfall_and_psnr_drop(self):
        row = sample_row()
        row['cuda_dispatches'] -= 6
        with self.assertRaisesRegex(ValueError, 'dispatch'):
            q.validate_row(row, 'fixed', 128, 64, 6, 50)
        row = sample_row(quality=6)
        row['min_fs3_psnr'] = 34.9
        with self.assertRaisesRegex(ValueError, 'PSNR'):
            q.validate_row(row, 'fixed', 128, 64, 6, 50)

    def test_recurrence_consistency(self):
        row = sample_row()
        row.update(first_repeat_from=3, first_repeat_at=7, period=4)
        self.assertEqual(q.validate_row(row, 'fixed', 128, 64, 6, 50)['period'], 4)
        row['period'] = 5
        with self.assertRaisesRegex(ValueError, 'period'):
            q.validate_row(row, 'fixed', 128, 64, 6, 50)
        row.update(first_repeat_from=-1, first_repeat_at=-1, period=2)
        with self.assertRaisesRegex(ValueError, 'non-recurrence'):
            q.validate_row(row, 'fixed', 128, 64, 6, 50)


if __name__ == '__main__':
    unittest.main()
