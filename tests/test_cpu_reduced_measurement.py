# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""CPU-only checks of the #782 manual timing summary. No executable needed."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
import measure_cpu_reduced as measure


def fixture():
    # Expectations are spelled out independently of the collection loop.
    profiles = ('low', 'medium', 'high', 'filmscan1', 'filmscan2', 'filmscan3')
    levels = ('full', 'half', 'quarter', 'eighth')
    orders = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
    rows = []
    for turn in range(4):
        for i, profile in enumerate(profiles):
            for level in orders[(turn + i) % 4]:
                warm = (4 - level) * 100
                report = dict(level=levels[level], view_ns=[1000 + warm, 1, 2, 3] + [warm] * 12,
                              release_ns=[1, 2, 3, 4] + [10] * 12, rss_warm=32768,
                              base_bytes=1000, retained_bytes=8294400 >> (2 * level), init_ns=7)
                rows.append(dict(profile=profile, turn=turn, process_ns=23000, report=report))
    return rows


class ReducedMeasurementTests(unittest.TestCase):
    def test_warmups_excluded_and_levels_separate(self):
        result = measure.summarize(fixture())
        self.assertEqual(result['lower_adjacent_warm_sums'], [24, 24, 24])
        for i, name in enumerate(('full', 'half', 'quarter', 'eighth')):
            group = result['levels'][name]
            value = (4 - i) * 100
            self.assertEqual(group['warm_ns'], dict(n=288, min=value, max=value, mean=value,
                                                    median=value, p95=value))
            self.assertEqual(group['cold_ns']['n'], 24)
            self.assertEqual(group['cold_ns']['median'], 1000 + value)
            self.assertEqual(group['release_ns']['mean'], 10)
            self.assertEqual(group['held_bytes'], 8294400 >> (2 * i))

    def test_nearest_rank_and_median(self):
        self.assertEqual(measure.metrics(list(range(100, 0, -1))),
                         dict(n=100, min=1, max=100, mean=50.5, median=50.5, p95=95))
        self.assertEqual(measure.metrics(list(range(1, 25)))['p95'], 23)

    def test_equal_and_slower_pairs_stay_in_the_table(self):
        rows = fixture()
        rows[1]['report']['view_ns'][4:] = rows[0]['report']['view_ns'][4:]
        rows[3]['report']['view_ns'][4:] = [1000] * 12
        summary = measure.summarize(rows)
        self.assertEqual(summary['lower_adjacent_warm_sums'], [23, 23, 24])
        self.assertEqual(summary['levels']['quarter']['warm_ns']['max'], 1000)

    def test_missing_extra_and_replaced_observations(self):
        rows = fixture()
        for changed in (rows[:-1], rows + rows[:1]):
            with self.assertRaisesRegex(ValueError, 'run count'):
                measure.summarize(changed)
        for i in range(len(rows)):
            changed = rows.copy()
            changed[i] = rows[(i + 1) % len(rows)]
            with self.subTest(i=i), self.assertRaisesRegex(ValueError, 'measurement order'):
                measure.summarize(changed)

    def test_eighth_only_change_fails_in_every_round(self):
        # Stand in for the executables only. Exercise the real row parser,
        # ordering and per-round digest with distinct synthetic pictures.
        packets = [(i, bytes([i])) for i in range(6)]
        expected = hashlib.sha256(b''.join(bytes([i]) * 32 for i in range(24))).hexdigest()

        def run(probe, name, profile):
            index = ('full', 'half', 'quarter', 'eighth').index(name)
            width, height = 1920 >> index, 1080 >> index
            image = 4 * profile + index
            if image == 11:  # High, Eighth
                seen.append(name)
                if len(seen) == corrupt_round:
                    image = 255
            packet = packets[profile][1]
            return json.dumps(dict(
                level=name, width=width, height=height, y_pitch=2 * width, c_pitch=width,
                packet_bytes=len(packet), packet_sha256=hashlib.sha256(packet).hexdigest(),
                active_sha256=(bytes([image]) * 32).hex(), entropy_mask=(1023, 127, 15, 1)[index],
                inverse_mask=(7, 6, 4, 0)[index], base_bytes=1000, retained_bytes=4 * width * height,
                rss_input=1, rss_cold=2, rss_warm=3, init_ns=50,
                view_ns=[1000] * 16, release_ns=[5] * 16)).encode()

        with patch.object(measure, 'packets', return_value=packets), \
                patch.object(measure, 'run', run), patch.object(measure.public, 'PICTURES', expected):
            seen, corrupt_round = [], None
            self.assertEqual(len(measure.collect(Path('.'))), 96)
            for corrupt_round in range(1, 5):
                with self.subTest(turn=corrupt_round):
                    seen = []
                    with self.assertRaisesRegex(ValueError, 'picture identity'):
                        measure.collect(Path('.'))
                    self.assertEqual(len(seen), corrupt_round)

    def test_order_clock_and_capacity(self):
        for key, value in (('turn', 2), ('profile', 'other'), ('process_ns', 0)):
            rows = fixture()
            rows[0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'measurement order'):
                measure.summarize(rows)
        for key in ('retained_bytes', 'base_bytes'):
            rows = fixture()
            rows[0]['report'][key] += 1
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'capacity'):
                measure.summarize(rows)


if __name__ == '__main__':
    unittest.main()
