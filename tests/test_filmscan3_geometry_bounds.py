#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bound the file reads of the 4K p10 geometry gate instead of trusting a stat.

`validate_filmscan3_geometry.py` used to compare `decoded.stat().st_size` with
3840*2160*4 and then call `decoded.read_bytes()`, and read the sample packet,
the metadata row and the reference frame with unbounded `read_bytes()` /
`read_text()` as well. The stat is not a read bound: a file that grew or was
replaced between the observation and the read was loaded in full, so the length
that had just been checked did not belong to the bytes that were hashed.

These controls are synthetic and need no encoder, ffmpeg, ffprobe or corpus.
They address one reader at a time, so a regression in any single rule fails here
rather than being masked by another.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from validate_filmscan3_geometry import (MAX_DECODED_BYTES, MAX_INPUT_BYTES,
                                         MAX_METADATA_BYTES, MAX_SAMPLE_BYTES,
                                         READ_CHUNK, open_regular,
                                         read_admitted, read_extent, sha,
                                         verify_sequence, verify_sequence_stream)


class FakeStream:
    """An opened extent whose reported size and produced bytes can disagree."""

    def __init__(self, data, size=None, chunk=None):
        self.data = data
        self.position = 0
        self.size = len(data) if size is None else size
        self.chunk = chunk

    def read(self, count):
        if self.chunk is not None:
            count = min(count, self.chunk)
        block = self.data[self.position:self.position + count]
        self.position += len(block)
        return block


def legacy_shape(path, budget):
    """The shape this change replaces: observe a length, then read it all."""
    if path.stat().st_size > budget:
        raise ValueError('oversized')
    return path.read_bytes()


class TempFiles(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.directory = Path(self._directory.name)
        self.addCleanup(self._directory.cleanup)

    def write(self, name, data):
        path = self.directory / name
        path.write_bytes(data)
        return path


class ReadExtentTests(TempFiles):
    def test_exact_extent_is_returned(self):
        data = b'cfhd packet'
        self.assertEqual(read_extent(self.write('a.cfhd', data), MAX_SAMPLE_BYTES, 'sample'), data)

    def test_empty_extent_is_returned(self):
        self.assertEqual(read_extent(self.write('empty.cfhd', b''), MAX_SAMPLE_BYTES, 'sample'), b'')

    def test_extent_at_the_budget_is_returned(self):
        data = b'x' * 4096
        self.assertEqual(read_extent(self.write('edge.bin', data), 4096, 'edge'), data)

    def test_over_budget_is_refused_before_reading(self):
        path = self.write('big.bin', b'x' * 4097)
        with self.assertRaisesRegex(ValueError, 'oversized edge'):
            read_extent(path, 4096, 'edge')

    def test_directory_is_refused_as_non_regular(self):
        # Windows can refuse the directory at open; POSIX refuses its type.
        # Either route must stop before wrapping or reading the descriptor.
        with patch('validate_filmscan3_geometry.os.fdopen',
                   side_effect=AssertionError('directory descriptor was wrapped')), \
                self.assertRaisesRegex(ValueError, r'^(?:non-regular|missing or unsafe) sample$'):
            read_extent(self.directory, MAX_SAMPLE_BYTES, 'sample')

    def test_missing_file_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'missing or unsafe sample'):
            read_extent(self.directory / 'absent.cfhd', MAX_SAMPLE_BYTES, 'sample')

    @unittest.skipUnless(hasattr(os, 'O_NOFOLLOW'), 'host cannot refuse a symlink at open')
    def test_symlink_is_refused(self):
        target = self.write('target.cfhd', b'sample')
        link = self.directory / 'link.cfhd'
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest('host has no symlink privilege')
        with self.assertRaisesRegex(ValueError, 'missing or unsafe sample'):
            read_extent(link, MAX_SAMPLE_BYTES, 'sample')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'host has no FIFO support')
    def test_fifo_is_refused_without_blocking(self):
        path = self.directory / 'pipe.cfhd'
        os.mkfifo(path)
        with self.assertRaisesRegex(ValueError, 'non-regular sample'):
            read_extent(path, MAX_SAMPLE_BYTES, 'sample')

    def test_budget_constants_match_the_gate(self):
        # A budget below one 4K p10 frame would refuse the frame the gate
        # requires; a metadata budget above the sample budget would let a JSON
        # row be read at packet size.
        self.assertEqual(MAX_DECODED_BYTES, 3840 * 2160 * 4)
        self.assertEqual(MAX_INPUT_BYTES, 3840 * 2160 * 4)
        self.assertGreaterEqual(MAX_SAMPLE_BYTES, 3840 * 2160 * 4)
        self.assertLessEqual(MAX_METADATA_BYTES, MAX_SAMPLE_BYTES)
        self.assertEqual(READ_CHUNK, 64 * 1024)


class ReadAdmittedTests(unittest.TestCase):
    def test_short_reads_are_accumulated(self):
        stream = FakeStream(b'abcdef', chunk=1)
        self.assertEqual(read_admitted(stream, 6, 6, 'row'), b'abcdef')

    def test_partial_final_read_is_accumulated(self):
        stream = FakeStream(b'abcdefghij')
        self.assertEqual(read_admitted(stream, 10, 10, 'row'), b'abcdefghij')

    def test_premature_end_is_refused(self):
        stream = FakeStream(b'abc', size=6)
        with self.assertRaisesRegex(ValueError, 'truncated row'):
            read_admitted(stream, 6, 6, 'row')

    def test_growth_after_the_extent_is_refused(self):
        # The descriptor said 4 bytes; six are there. A read bounded only by
        # the reported size would keep the two extra bytes.
        stream = FakeStream(b'abcdef', size=4)
        with self.assertRaisesRegex(ValueError, 'row grew beyond its admitted extent'):
            read_admitted(stream, 4, 64, 'row')

    def test_over_budget_is_refused(self):
        stream = FakeStream(b'abcdef')
        with self.assertRaisesRegex(ValueError, 'oversized row'):
            read_admitted(stream, 6, 5, 'row')

    def test_control_without_the_growth_probe_accepts_the_growth(self):
        # Non-vacuity: dropping only the one-byte probe makes the same grown
        # stream acceptable, so the probe is what refuses it.
        def without_probe(stream, size, maximum):
            data = stream.read(size)
            return data

        grown = FakeStream(b'abcdef', size=4)
        self.assertEqual(without_probe(grown, 4, 64), b'abcd')
        grown = FakeStream(b'abcdef', size=4)
        with self.assertRaises(ValueError):
            read_admitted(grown, 4, 64, 'row')


class HashTests(TempFiles):
    def test_sha_reads_one_regular_file(self):
        import hashlib
        data = b'input frame bytes'
        self.assertEqual(sha(self.write('a.bgra', data), 'input frame', MAX_INPUT_BYTES),
                         hashlib.sha256(data).hexdigest())

    def test_sha_refuses_an_oversized_input(self):
        path = self.write('big.bgra', b'x' * 4097)
        with self.assertRaisesRegex(ValueError, 'oversized input frame'):
            sha(path, 'input frame', 4096)

    def test_sha_matches_the_replaced_legacy_shape_on_an_unchanged_file(self):
        import hashlib
        path = self.write('same.bgra', b'stable bytes')
        self.assertEqual(sha(path, 'input frame', MAX_INPUT_BYTES),
                         hashlib.sha256(legacy_shape(path, MAX_INPUT_BYTES)).hexdigest())


class SequenceTests(TempFiles):
    frames = (b'first frame!', b'next frame!!', b'last frame!!')

    def hashes(self):
        import hashlib
        return [hashlib.sha256(frame).hexdigest() for frame in self.frames]

    def test_exact_sequence_is_accepted(self):
        path = self.write('sequence.yuv', b''.join(self.frames))
        self.assertEqual(verify_sequence(path, self.hashes(), len(self.frames[0])), self.hashes())

    def test_stream_and_path_agree(self):
        data = b''.join(self.frames)
        path = self.write('sequence.yuv', data)
        with open_regular(path, 'decoded sequence') as (stream, size):
            self.assertEqual(verify_sequence_stream(stream, size, self.hashes(), len(self.frames[0])),
                             verify_sequence(path, self.hashes(), len(self.frames[0])))

    def test_trailing_sequence_data_is_refused(self):
        path = self.write('sequence.yuv', b''.join(self.frames) + b'\0')
        with self.assertRaisesRegex(ValueError, 'trailing decoded sequence data'):
            verify_sequence(path, self.hashes(), len(self.frames[0]))

    def test_short_sequence_is_refused(self):
        path = self.write('sequence.yuv', b''.join(self.frames)[:-1])
        with self.assertRaisesRegex(ValueError, 'truncated sequence frame 2'):
            verify_sequence(path, self.hashes(), len(self.frames[0]))

    def test_admitted_sequence_extent_is_required_before_reading(self):
        data = b''.join(self.frames)
        for size, message in ((len(data) - 1, 'truncated sequence frame 2'),
                              (len(data) + 1, 'trailing decoded sequence data')):
            with self.subTest(size=size):
                stream = FakeStream(data, size=size)
                with self.assertRaisesRegex(ValueError, message):
                    verify_sequence_stream(stream, stream.size, self.hashes(), len(self.frames[0]))
                self.assertEqual(stream.position, 0)

    def test_growth_after_sequence_extent_is_refused(self):
        data = b''.join(self.frames)
        stream = FakeStream(data + b'\0', size=len(data))
        with self.assertRaisesRegex(ValueError, 'trailing decoded sequence data'):
            verify_sequence_stream(stream, stream.size, self.hashes(), len(self.frames[0]))
        self.assertEqual(stream.position, len(data) + 1)

    def test_directory_is_refused(self):
        with patch('validate_filmscan3_geometry.os.fdopen',
                   side_effect=AssertionError('directory descriptor was wrapped')), \
                self.assertRaisesRegex(ValueError,
                                       r'^(?:non-regular|missing or unsafe) decoded sequence$'):
            verify_sequence(self.directory, self.hashes(), len(self.frames[0]))


class SourceGuardTests(unittest.TestCase):
    """The gate itself must not go back to an unbounded read."""

    def setUp(self):
        self.source = Path(__file__).with_name('validate_filmscan3_geometry.py').read_text(encoding='utf-8')

    def test_no_unbounded_read_bytes_or_read_text(self):
        for shape in ('.read_bytes()', '.read_text()'):
            self.assertNotIn(shape, self.source,
                             'unbounded ' + shape + ' returned to the geometry gate')

    def test_no_stat_then_read_extent(self):
        self.assertNotIn("decoded.stat().st_size", self.source)
        self.assertNotIn("sequence_yuv.stat().st_size", self.source)


if __name__ == '__main__':
    unittest.main()
