#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Deterministic tests for the RGBA4444 family-identity rule.

The rule is corpus-free: it states which family the frozen decoder derives from
an encoded-format tag together with the channel count the index entry count and
the NUM_CHANNELS declaration share, in canonical encoder header order (index
before encoded format). The interesting case is the downgrade,
because the tag alone would label a three-plane packet RGBA_4444. Nothing here
measures original bytes, a transform or Alpha pixels.
"""
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rgb444_band_contract as contract
from test_rgb444_probe import build_sample


class FamilyIdentityTests(unittest.TestCase):
    def test_rgba_tag_with_four_channels_is_rgba4444(self):
        self.assertEqual(
            contract.identify_family(contract.ENCODED_FORMAT_RGBA_4444, 4),
            contract.FAMILY_RGBA_4444)

    def test_rgba_tag_with_three_channels_downgrades_to_rgb444(self):
        # upstream/Codec/decoder.c:2471 rewrites the tag when the sample
        # declares three channels. A rule that trusted the tag alone would
        # label a three-plane packet RGBA_4444.
        self.assertEqual(
            contract.identify_family(contract.ENCODED_FORMAT_RGBA_4444, 3),
            contract.FAMILY_RGB_444)

    def test_rgb_tag_with_three_channels_is_rgb444(self):
        self.assertEqual(
            contract.identify_family(contract.ENCODED_FORMAT_RGB_444, 3),
            contract.FAMILY_RGB_444)

    def test_rgba_tag_with_five_channels_is_refused(self):
        with self.assertRaisesRegex(contract.ContractError, 'RGBA_4444'):
            contract.identify_family(contract.ENCODED_FORMAT_RGBA_4444, 5)

    def test_rgb_tag_with_four_channels_is_refused(self):
        with self.assertRaisesRegex(contract.ContractError, 'RGB_444'):
            contract.identify_family(contract.ENCODED_FORMAT_RGB_444, 4)

    def test_other_families_are_refused_by_name(self):
        for encoded_format, num_channels in ((1, 3), (2, 1), (5, 4), (0, 3)):
            with self.subTest(encoded_format=encoded_format,
                              num_channels=num_channels), \
                 self.assertRaisesRegex(contract.ContractError,
                                        'is not RGB_444 or RGBA_4444'):
                contract.identify_family(encoded_format, num_channels)

    def test_non_integer_declarations_are_refused(self):
        for encoded_format, num_channels in (('4', 4), (4, '4'), (None, 4),
                                            (4, None), (True, 4), (4, False)):
            with self.subTest(encoded_format=encoded_format,
                              num_channels=num_channels), \
                 self.assertRaisesRegex(contract.ContractError, 'integers'):
                contract.identify_family(encoded_format, num_channels)

    def test_synthetic_packet_declaration_is_rgb444(self):
        measured = contract.measure_packet(build_sample())
        self.assertEqual(
            contract.identify_family(measured['encoded_format'],
                                     measured['index_channels']),
            contract.FAMILY_RGB_444)

    def test_matching_four_channel_fixture_is_band_contract_measurement_only(self):
        sample = build_sample(channels=4, encoded_format=4)
        self.assertEqual(struct.unpack_from('>hH', sample, 4), (2, 4))
        self.assertEqual(struct.unpack_from('>4I', sample, 8),
                         (1000, 1200, 1400, 1600))
        after_index = 8 + 4*4
        self.assertEqual(struct.unpack_from('>hH', sample, after_index + 8), (12, 4))
        self.assertEqual(struct.unpack_from('>hH', sample, after_index + 16), (84, 4))
        self.assertEqual(contract.identify_family(4, 4), contract.FAMILY_RGBA_4444)
        # Matching declarations let the band contract measure the four-plane
        # geometry; the fourth plane name stays unresolved and this is still
        # not a pixel or alpha-semantic claim.
        measured = contract.measure_packet(sample)
        self.assertEqual(measured['family'], contract.FAMILY_RGBA_4444)
        self.assertEqual(measured['measured_band_total'], 40)
        self.assertIsNone(measured['channels'][3]['plane'])
        self.assertEqual(measured['channels'][3]['plane_name_status'], 'unresolved')

    def test_rgb_measurement_refuses_both_count_mismatch_directions(self):
        # These fixtures carry the RGB tag: the measurement refuses mismatched
        # declarations within its own domain and never classifies RGBA packets.
        for index_count, declared in ((3, 4), (4, 3)):
            with self.subTest(index_channels=index_count, declared_channels=declared):
                # Keep the three-plane RGB body valid so a later geometry
                # refusal cannot substitute for the header mismatch control.
                sample = build_sample(channels=3, index_channels=index_count,
                                      declared_channels=declared)
                message = 'sample declares %d channel\\(s\\) but its index carries %d' \
                          % (declared, index_count)
                with self.assertRaisesRegex(contract.ContractError, message):
                    contract.measure_packet(sample)

    def test_yuva_tag_is_refused_by_its_frozen_name(self):
        # upstream/Codec/codec.h:467-472 names ENCODED_FORMAT_YUVA_4444 = 5;
        # the refusal must use that name rather than call it unknown.
        with self.assertRaisesRegex(contract.ContractError, 'YUVA_4444'):
            contract.identify_family(5, 4)


if __name__ == '__main__':
    unittest.main()
