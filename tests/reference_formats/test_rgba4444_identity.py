#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Deterministic tests for the RGBA4444 family-identity rule.

The rule is corpus-free: it states which family the frozen decoder derives from
an encoded-format tag together with the declared channel count. The interesting
case is the downgrade, because the tag alone would label a three-plane packet
RGBA_4444. Nothing here measures original bytes, a transform or Alpha pixels.
"""
from pathlib import Path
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
                                     measured['num_channels']),
            contract.FAMILY_RGB_444)


if __name__ == '__main__':
    unittest.main()
