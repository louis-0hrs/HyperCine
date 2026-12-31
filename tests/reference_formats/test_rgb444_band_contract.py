#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Deterministic tests for the RGB444 p12 band-contract measurement.

The suite separates two things a naive probe conflates: accepting a
source-shaped synthetic sample (a parser test), and the measured contract of an
original packet (a corpus test). Nothing here encodes, transforms or decodes.
"""
import os
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rgb444_band_contract as contract
from test_rgb444_probe import build_sample, tag, chunk


def encode_prescale(levels):
    """Pack a spatial prescale sequence into a raw tag-83 value."""
    value = 0
    for index, level in enumerate(levels):
        value |= (level & 0x3) << (14 - 2*index)
    return value


def build_orientation_geometry_sample(overrides):
    """Build a three-plane p12 sample with per-orientation band geometry.

    `overrides` maps (channel, level, orientation) to (width, height); every
    other band keeps the full-resolution geometry for its level. Only the
    geometry tags differ from `build_sample`, so the packet stays a valid
    synthetic RGB_444/p12 sample apart from the geometry under test.
    """
    channels, wavelets = 3, 3
    width, height = 1920, 1080
    low_w, low_h = 240, 135

    def level_size(level):
        w, h = width, height
        for _ in range(level):
            w, h = (w + 1) // 2, (h + 1) // 2
        return w, h

    body = bytearray()
    for channel in range(channels):
        if channel:
            body += tag(62, channel)
        payload = bytes([0x10 + channel]) * (low_w * low_h * 2)
        body += tag(4, 0x1a4a) + tag(25, 0) + tag(26, wavelets)
        body += tag(27, low_w) + tag(28, low_h)
        body += chunk(0x2000, tag(4, 0x0f0f) + payload + tag(4, 0x1b4b))
        for level in range(wavelets, 0, -1):
            for band in (1, 2, 3):
                high_w, high_h = overrides.get((channel, level, band),
                                               level_size(level))
                subband = band + 3 * (wavelets - level)
                body += tag(4, 0x0e0e)
                body += tag(37, 3) + tag(38, band) + tag(39, level) + tag(40, 4)
                body += tag(41, high_w) + tag(42, high_h)
                body += tag(48, band) + tag(49, high_w) + tag(50, high_h)
                body += tag(51, subband)
                body += tag(52, 3) + tag(53, 48) + tag(54, 32) + tag(72, 0)
                payload = struct.pack('>I',
                                      0x01020304 + channel*16 + level*4 + band)
                body += chunk(0x2000, tag(55, 0) + payload + tag(56, 0))
    index_entries = b''.join(struct.pack('>I', 1000 + 200*channel)
                             for channel in range(channels))
    header = tag(1, 9) + tag(2, channels) + index_entries
    header += tag(10, 0) + tag(11, 1) + tag(12, channels)
    header += tag(71, 120) + tag(84, contract.ENCODED_FORMAT_RGB_444)
    header += tag(13, wavelets) + tag(14, 1 + 3*wavelets)
    header += tag(15, 2) + tag(16, 3)
    header += tag(20, width) + tag(21, height) + tag(70, contract.PRECISION_P12)
    return header + chunk(0x2200, bytes(body))


class BandContractTests(unittest.TestCase):
    def test_synthetic_sample_is_measured_not_rejected(self):
        measured = contract.measure_packet(build_sample())
        self.assertEqual(measured['encoded_format'], contract.ENCODED_FORMAT_RGB_444)
        self.assertEqual(measured['num_channels'], 3)
        self.assertEqual(measured['num_subbands'], 10)
        self.assertEqual(measured['measured_band_total'], 30)
        self.assertEqual(measured['declared_band_total'], 30)
        for channel in measured['channels']:
            self.assertEqual(len(channel['bands']), 9)
            self.assertEqual({b['orientation'] for b in channel['bands']},
                             {'LH', 'HL', 'HH'})
            self.assertEqual({b['level'] for b in channel['bands']}, {1, 2, 3})

    def test_channel_planes_are_green_red_blue(self):
        measured = contract.measure_packet(build_sample())
        self.assertEqual([c['plane'] for c in measured['channels']], ['G', 'R', 'B'])

    def test_lowpass_does_not_inherit_highpass_band_tags(self):
        # Regression: the first channel's lowpass must not report the highpass
        # quantization/scale of a band that appeared earlier in the stream. That
        # would silently attribute one channel's values to another's lowpass.
        measured = contract.measure_packet(build_sample())
        for channel in measured['channels']:
            self.assertIsNone(channel['lowpass']['lowpass_quantization'],
                              'synthetic lowpass carries no QUANTIZATION tag')
            self.assertIsNone(channel['lowpass']['pixel_depth'])
            for band in channel['bands']:
                self.assertIsNotNone(band['band_quantization'])

    def test_quant_table_places_highpass_at_channel_major_slots(self):
        measured = contract.measure_packet(build_sample())
        table = contract.quant_table_from_contract(measured)
        self.assertEqual(len(table), 36)
        # Slot 0 of each channel block is the lowpass, which declares no
        # highpass quantization.
        for channel in range(3):
            self.assertIsNone(table[channel * 12])
            for level in range(3):
                for band in range(1, 4):
                    self.assertIsNotNone(table[channel * 12 + level * 4 + band])

    def test_wrong_encoded_format_is_rejected(self):
        for encoded_format in (1, 2, 4):
            with self.subTest(encoded_format=encoded_format):
                with self.assertRaises(contract.ContractError):
                    contract.measure_packet(build_sample(encoded_format=encoded_format))

    def test_wrong_precision_and_gop_are_rejected(self):
        with self.assertRaises(contract.ContractError):
            contract.measure_packet(build_sample(precision=10))
        with self.assertRaises(contract.ContractError):
            contract.measure_packet(build_sample(num_frames=2))

    def test_channel_count_must_be_three(self):
        with self.assertRaises(contract.ContractError):
            contract.measure_packet(build_sample(channels=2))

    def test_missing_band_must_not_be_silently_accepted(self):
        # A declared subband count that the bytes do not carry is a rejection,
        # never a partial PASS with fewer bands. Two distinct corruptions are
        # checked because they fail at different validation layers: a duplicated
        # subband breaks the 1..n-1 sequence, a dropped lowpass breaks the
        # one-lowpass-per-channel rule.
        with self.assertRaises(contract.ContractError):
            contract.measure_packet(build_sample(duplicate_subband=True))
        with self.assertRaises(contract.ContractError):
            contract.measure_packet(build_sample(wavelets=3, omit_lowpass_channel=1))

    def test_non_word_aligned_packet_is_rejected(self):
        with self.assertRaises(contract.ContractError):
            contract.measure_packet(b'not a cfhd sample at all')

    def test_original_corpus_contract_when_available(self):
        # Optional: only runs where a private F1 corpus is configured. The real
        # measured values are pinned in docs/validation/rgb444-band-contract/.
        root = os.environ.get('HYPERCINE_RGB444_F1_ROOT')
        if not root:
            self.skipTest('no HYPERCINE_RGB444_F1_ROOT configured')
        packet = Path(root) / 'RGB_444/f1/1920x1080/RG48/filmscan1/flat/sdk.cfhd'
        if not packet.is_file():
            self.skipTest('pinned F1 packet not present')
        measured = contract.measure_packet(packet.read_bytes())
        self.assertEqual(measured['encoded_format_name'], 'RGB_444')
        self.assertEqual((measured['width'], measured['height']), (1920, 1080))
        self.assertEqual(measured['num_subbands'], 10)
        self.assertEqual(measured['measured_band_total'], 30)
        # One lowpass per channel plus nine highpass bands, not a 40-band scheme.
        for channel in measured['channels']:
            self.assertEqual(len(channel['bands']), 9)


class RGBA4444BandContractTests(unittest.TestCase):
    def _rgba_sample(self, **overrides):
        options = dict(channels=4, encoded_format=contract.ENCODED_FORMAT_RGBA_4444)
        options.update(overrides)
        return build_sample(**options)

    def test_synthetic_rgba4444_is_four_full_resolution_planes(self):
        # Tag 4 + four channels. Not an original GoPro packet and not a pixel
        # decode: each of the four planes carries the same 10-band geometry,
        # which is 4 * 10 = 40 bands at three wavelet levels.
        measured = contract.measure_packet(self._rgba_sample())
        self.assertEqual(measured['encoded_format'],
                         contract.ENCODED_FORMAT_RGBA_4444)
        self.assertEqual(measured['encoded_format_name'], 'RGBA_4444')
        self.assertEqual(measured['family'], contract.FAMILY_RGBA_4444)
        self.assertEqual(measured['num_channels'], 4)
        self.assertEqual(measured['index_channels'], 4)
        self.assertEqual(measured['num_subbands'], 10)
        self.assertEqual(measured['measured_band_total'], 40)
        self.assertEqual(measured['declared_band_total'], 40)
        self.assertEqual([c['plane'] for c in measured['channels']],
                         ['G', 'R', 'B', None])
        self.assertEqual([c['plane_name_status'] for c in measured['channels']],
                         ['source-derived', 'source-derived', 'source-derived',
                          'unresolved'])
        self.assertNotEqual(measured['channels'][3]['plane'], 'A')
        for channel in measured['channels']:
            self.assertEqual(len(channel['bands']), 9)
            self.assertEqual({b['orientation'] for b in channel['bands']},
                             {'LH', 'HL', 'HH'})
            self.assertEqual({b['level'] for b in channel['bands']},
                             {1, 2, 3})
        table = contract.quant_table_from_contract(measured)
        self.assertEqual(len(table), 48)
        for channel in range(4):
            self.assertIsNone(table[channel * 12])
            for level in range(3):
                for band in range(1, 4):
                    self.assertIsNotNone(table[channel * 12 + level * 4 + band])

    def test_header_four_channels_with_three_index_entries_is_refused(self):
        # Header says four channels, index carries three sizes. The parser must
        # refuse with the named declaration-mismatch error rather than index
        # past the missing channel size or label the packet a family it is not.
        sample = self._rgba_sample(index_channels=3)
        with self.assertRaisesRegex(
                contract.ContractError,
                r'sample declares 4 channel\(s\) but its index carries 3'):
            contract.measure_packet(sample)

    def test_channel_group_beyond_header_declaration_is_refused(self):
        # Three declared channels, but the stream carries a fourth channel
        # group (index 3). The refusal is bound to the header declaration, not
        # to a hardcoded three-plane domain, and it names both counts.
        sample = build_sample(channels=4, declared_channels=3, index_channels=3)
        with self.assertRaisesRegex(
                contract.ContractError,
                r'sample declares channel 3; header declares 3 channel\(s\)'):
            contract.measure_packet(sample)

    def test_rgba_tag_with_three_channels_is_refused_until_downgrade(self):
        # The decoder's tag-4/three-channel downgrade belongs to the separate
        # identity boundary; this four-plane measurement refuses the mismatch
        # by name.
        with self.assertRaisesRegex(
                contract.ContractError,
                r'RGBA_4444 requires exactly four channels, sample declares 3'):
            contract.measure_packet(build_sample(encoded_format=4))


class AlphaBoundaryTests(unittest.TestCase):
    """S5 negative boundaries: named refusals, never an IndexError."""

    def _rgba_sample(self, **overrides):
        options = dict(channels=4, encoded_format=contract.ENCODED_FORMAT_RGBA_4444)
        options.update(overrides)
        return build_sample(**options)

    def test_colour_plane_geometry_mismatch_is_refused(self):
        # The full-resolution geometry invariant is family-wide, not only a
        # four-channel rule: a differing RGB plane is refused by name too.
        sample = build_sample(channel_geometry={
            1: {'lowpass': (240, 135), 'levels': {
                1: (960, 540), 2: (480, 270), 3: (120, 68)}}})
        with self.assertRaisesRegex(
                contract.ContractError,
                r'channel 1 level 3 highpass geometry differs'):
            contract.measure_packet(sample)

    def test_highpass_geometry_mismatch_between_orientations_is_refused(self):
        # Within one channel and level, HL is half-resolution while LH/HH stay
        # full-resolution. The orientations must agree, and the refusal names
        # the channel and level instead of accepting the level's first band.
        sample = build_orientation_geometry_sample({
            (0, 1, contract.BAND_HL): (480, 270),
        })
        with self.assertRaisesRegex(
                contract.ContractError,
                r'channel 0 level 1 highpass geometry differs between '
                r'orientations'):
            contract.measure_packet(sample)

    def test_fourth_plane_lowpass_geometry_mismatch_is_refused(self):
        # Four channels, but the fourth plane's lowpass is half resolution.
        # The stream is not a full-resolution RGBA_4444 layout.
        sample = self._rgba_sample(channel_geometry={
            3: {'lowpass': (120, 68), 'levels': {
                1: (960, 540), 2: (480, 270), 3: (240, 135)}}})
        with self.assertRaisesRegex(
                contract.ContractError,
                r'channel 3 lowpass geometry differs \(not full-resolution 4:4:4\)'):
            contract.measure_packet(sample)

    def test_fourth_plane_highpass_geometry_mismatch_is_refused(self):
        # Fourth plane keeps the full-resolution lowpass but level 3 differs.
        sample = self._rgba_sample(channel_geometry={
            3: {'lowpass': (240, 135), 'levels': {
                1: (960, 540), 2: (480, 270), 3: (120, 68)}}})
        with self.assertRaisesRegex(
                contract.ContractError,
                r'channel 3 level 3 highpass geometry differs '
                r'\(not full-resolution 4:4:4\)'):
            contract.measure_packet(sample)

    def test_p12_header_with_p10_prescale_table_is_refused(self):
        # The p10 spatial table is [0, 2, 0, ...]; a p12 header carrying it
        # would prescale only one level. Accepted only as the p12 sequence.
        p10 = encode_prescale((0, 2, 0, 0, 0, 0, 0, 0))
        self.assertEqual(contract.decode_prescale_table(p10),
                         (0, 2, 0, 0, 0, 0, 0, 0))
        with self.assertRaisesRegex(
                contract.ContractError,
                r'p12 header prescale table .* does not match the p12 spatial sequence'):
            contract.measure_packet(build_sample(prescale_table=p10))

    def test_p12_header_with_p12_prescale_table_is_accepted(self):
        p12 = encode_prescale(contract.P12_SPATIAL_PRESCALE)
        self.assertEqual(p12, 0x2800)
        measured = contract.measure_packet(build_sample(prescale_table=p12))
        self.assertEqual(measured['family'], contract.FAMILY_RGB_444)
        self.assertEqual(measured['prescale_table'], p12)
        self.assertEqual(measured['prescale_levels'],
                         list(contract.P12_SPATIAL_PRESCALE))
        self.assertEqual(measured['prescale_status'], contract.PRESCALE_QUALIFIED)
        self.assertEqual(contract.decode_prescale_table(p12),
                         contract.P12_SPATIAL_PRESCALE)

    def test_p12_header_with_nonstandard_prescale_table_is_refused(self):
        # Exact-sequence binding: an extra nonzero trailing entry is not the
        # measured p12 table even though its first three entries agree.
        wrong = encode_prescale((0, 2, 2, 2, 0, 0, 0, 0))
        with self.assertRaisesRegex(
                contract.ContractError,
                r'p12 header prescale table .* does not match the p12 spatial sequence'):
            contract.measure_packet(build_sample(prescale_table=wrong))

    def test_p12_header_without_prescale_table_is_not_treated_as_p10(self):
        # Absence is not a p10 declaration: the synthetic sample carries no
        # tag 83 and is still measured; this claims nothing about a real
        # packet that omits the table.
        measured = contract.measure_packet(build_sample())
        self.assertIsNone(measured['prescale_table'])
        self.assertIsNone(measured['prescale_levels'])
        self.assertEqual(measured['prescale_status'], contract.PRESCALE_ABSENT)

    def test_tag_four_three_channels_boundary_downgrades_in_identity_only(self):
        # The decoder downgrade is the identity rule's answer; the four-plane
        # measurement refuses the same declaration by name. The two layers
        # stay separate instead of one silently masking the other.
        self.assertEqual(contract.identify_family(4, 3), contract.FAMILY_RGB_444)
        with self.assertRaisesRegex(
                contract.ContractError,
                r'RGBA_4444 requires exactly four channels, sample declares 3'):
            contract.measure_packet(build_sample(encoded_format=4))

    def test_rgba_prescale_different_from_rgb_is_unqualified_not_refused(self):
        # The p10 table is refused on the RGB control above. The same raw tag
        # on a matching four-plane header is a declaration, not the RGB
        # contract: no original RGBA sample exists to qualify it.
        declared = (0, 2, 0, 0, 0, 0, 0, 0)
        raw = encode_prescale(declared)
        measured = contract.measure_packet(self._rgba_sample(prescale_table=raw))
        self.assertEqual(measured['family'], contract.FAMILY_RGBA_4444)
        self.assertEqual(measured['measured_band_total'], 40)
        self.assertEqual(measured['prescale_table'], raw)
        self.assertEqual(measured['prescale_levels'], list(declared))
        self.assertNotEqual(measured['prescale_levels'],
                            list(contract.P12_SPATIAL_PRESCALE))
        self.assertEqual(measured['prescale_status'],
                         contract.PRESCALE_UNQUALIFIED)
        self.assertIsNone(measured['channels'][3]['plane'])
        self.assertEqual(measured['channels'][3]['plane_name_status'],
                         'unresolved')

    def test_rgba_prescale_matching_rgb_sequence_stays_unqualified(self):
        # A tag 83 that happens to equal the RGB p12 sequence is still not an
        # alpha prescale measurement.
        raw = encode_prescale(contract.P12_SPATIAL_PRESCALE)
        measured = contract.measure_packet(self._rgba_sample(prescale_table=raw))
        self.assertEqual(measured['family'], contract.FAMILY_RGBA_4444)
        self.assertEqual(measured['prescale_levels'],
                         list(contract.P12_SPATIAL_PRESCALE))
        self.assertEqual(measured['prescale_status'],
                         contract.PRESCALE_UNQUALIFIED)
        self.assertNotEqual(measured['prescale_status'],
                            contract.PRESCALE_QUALIFIED)

    def test_rgba_without_prescale_table_does_not_inherit_the_rgb_sequence(self):
        measured = contract.measure_packet(self._rgba_sample())
        self.assertEqual(measured['measured_band_total'], 40)
        self.assertIsNone(measured['prescale_table'])
        self.assertIsNone(measured['prescale_levels'])
        self.assertEqual(measured['prescale_status'], contract.PRESCALE_ABSENT)
        self.assertIsNone(measured['channels'][3]['plane'])


if __name__ == '__main__':
    unittest.main()
