# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
import math
import struct
import unittest
from unittest import mock
from validate_filmscan3_geometry import decoded_psnr

class ReferencePixels(unittest.TestCase):
    def test_reference_range_is_binding(self):
        valid=struct.pack('<8H',*([1023]*8))
        invalid=struct.pack('<8H',*([1024]*8))
        with self.assertRaises(ValueError):
            decoded_psnr(valid,invalid)

    def test_both_planes_and_storage(self):
        valid=bytes(16)
        for actual, reference in [(b'',b''),(valid,valid[:-2]),(valid,valid+b'xx')]:
            with self.subTest(length=len(reference)), self.assertRaises(ValueError):
                decoded_psnr(actual,reference)

    def test_exact_signed_error_and_high_byte_boundary(self):
        actual = struct.pack('<4H', 0, 1023, 512, 700)
        reference = struct.pack('<4H', 3, 1019, 512, 695)
        expected = 10 * math.log10(1023.0 ** 2 * 4 / (9 + 16 + 25))
        self.assertEqual(decoded_psnr(actual, reference), expected)
        self.assertEqual(decoded_psnr(reference, actual), expected)
        self.assertEqual(decoded_psnr(actual, actual), math.inf)

    def test_invalid_le_words_in_either_input(self):
        for value in (1024, 32768, 65535):
            for index in (0, 3):
                valid = [0] * 4
                invalid = valid.copy()
                invalid[index] = value
                good = struct.pack('<4H', *valid)
                bad = struct.pack('<4H', *invalid)
                for actual, reference in ((bad, good), (good, bad), (bad, bad)):
                    with self.subTest(value=value, index=index), self.assertRaisesRegex(
                            ValueError, 'invalid decoded p10 values/length'):
                        decoded_psnr(actual, reference)

    def test_odd_storage_in_either_input(self):
        for actual, reference in ((b'\x00', b'\x00\x00'), (b'\x00\x00', b'\x00')):
            with self.assertRaisesRegex(ValueError, 'empty or odd p10 storage'):
                decoded_psnr(actual, reference)

    def test_psnr_threshold_is_strict(self):
        actual = struct.pack('<2H', 0, 1023)
        self.assertGreater(decoded_psnr(actual, struct.pack('<2H', 18, 1005)), 35)
        with self.assertRaisesRegex(ValueError, 'PSNR <=35'):
            decoded_psnr(actual, struct.pack('<2H', 19, 1004))
        with mock.patch('validate_filmscan3_geometry.math.log10', return_value=3.5):
            with self.assertRaisesRegex(ValueError, 'PSNR <=35'):
                decoded_psnr(actual, struct.pack('<2H', 18, 1005))


if __name__ == '__main__':
    unittest.main()
