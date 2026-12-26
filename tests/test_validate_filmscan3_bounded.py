#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bound the pinned FilmScan3 corpus read and its growth/short-read controls."""
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import validate_filmscan3 as filmscan3

SOURCE = Path(filmscan3.__file__).resolve()
SAMPLE = b'pinned FilmScan3 corpus sample'
SAMPLE_SHA = hashlib.sha256(SAMPLE).hexdigest()
GROWTH_PROBE = "        require(not stream.read(1), 'sample grew after its length was checked: ' + label)\n"
SHORT_CHECK = "        require(len(data) == length, 'short sample read: ' + label)\n"


class Reported:
    """Report the pinned extent for a file that grew after it was pinned."""

    st_size = len(SAMPLE)


class LimitedStream:
    """Deliver a file in reads shorter than the requested size."""

    def __init__(self, stream, limit):
        self.stream, self.limit = stream, limit

    def read(self, size=-1):
        if size < 0:
            size = self.limit
        return self.stream.read(min(size, self.limit))

    def fileno(self):
        return self.stream.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        self.stream.close()


class LimitedPath:
    """Stand in for a pinned path and return short reads from the same file."""

    def __init__(self, path, limit):
        self.path, self.limit = path, limit

    def open(self, mode):
        return LimitedStream(self.path.open(mode), self.limit)


class BoundedReadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / 'sdk.cfhd'
        self.path.write_bytes(SAMPLE)

    def read(self, length=len(SAMPLE), digest=SAMPLE_SHA, path=None):
        return filmscan3.read_extent(path or self.path, length, digest, 'synthetic sample')

    def test_exact_extent_is_accepted_and_hashed(self):
        self.assertEqual(self.read(), SAMPLE)

    def test_short_reads_are_accumulated(self):
        with patch.object(filmscan3, 'MAX_READ_CHUNK', 5):
            self.assertEqual(self.read(), SAMPLE)
        self.assertEqual(self.read(path=LimitedPath(self.path, 3)), SAMPLE)

    def test_file_shorter_than_its_pin_is_refused(self):
        self.path.write_bytes(SAMPLE[:-1])
        with self.assertRaisesRegex(ValueError, 'length mismatch'):
            self.read()

    def test_file_longer_than_its_pin_is_refused(self):
        for suffix in (b'\0', SAMPLE):
            with self.subTest(extra_bytes=len(suffix)):
                self.path.write_bytes(SAMPLE + suffix)
                with self.assertRaisesRegex(ValueError, 'length mismatch'):
                    self.read()

    def test_truncation_after_the_length_check_is_refused(self):
        self.path.write_bytes(SAMPLE)
        with patch.object(filmscan3.os, 'fstat', lambda descriptor: Reported):
            self.path.write_bytes(SAMPLE[:-1])
            with self.assertRaisesRegex(ValueError, 'short sample read'):
                self.read()

    def test_growth_after_the_length_check_is_refused(self):
        self.path.write_bytes(SAMPLE + b'\0')
        with patch.object(filmscan3.os, 'fstat', lambda descriptor: Reported):
            with self.assertRaisesRegex(ValueError, 'grew after its length'):
                self.read()

    def test_same_size_tamper_is_refused(self):
        self.path.write_bytes(b'Pinned FilmScan3 corpus sample')
        with self.assertRaisesRegex(ValueError, 'SHA/length mismatch'):
            self.read()

    def test_invalid_extent_is_refused_before_open(self):
        for length in (0, -1, 2**64):
            with self.subTest(length=length):
                with self.assertRaisesRegex(ValueError, 'invalid integer'):
                    self.read(length=length, path=self.path / 'absent.cfhd')


class MutationTests(unittest.TestCase):
    """Each mutation must lose exactly the control it removes."""

    def load(self, old, new):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn(old, text, 'mutation target is not in the reader')
        mutated = text.replace(old, new, 1)
        self.assertNotEqual(mutated, text, 'mutation did not apply')
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'mutated_filmscan3.py'
        path.write_text(mutated, encoding='utf-8')
        spec = importlib.util.spec_from_file_location('mutated_filmscan3', path)
        module = importlib.util.module_from_spec(spec)
        self.addCleanup(lambda: sys.modules.pop('mutated_filmscan3', None))
        spec.loader.exec_module(module)
        return module

    def test_growth_probe_is_required(self):
        module = self.load(GROWTH_PROBE, '')
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / 'sdk.cfhd'
            target.write_bytes(SAMPLE + b'\0')
            with patch.object(module.os, 'fstat', lambda descriptor: Reported):
                # Without the probe byte the grown sample is delivered unchanged.
                self.assertEqual(module.read_extent(target, len(SAMPLE), SAMPLE_SHA,
                                                   'mutated sample'), SAMPLE)

    def test_short_read_check_is_required(self):
        module = self.load(SHORT_CHECK, '')
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / 'sdk.cfhd'
            target.write_bytes(SAMPLE[:-1])
            with patch.object(module.os, 'fstat', lambda descriptor: Reported):
                with self.assertRaisesRegex(ValueError, 'SHA/length mismatch'):
                    module.read_extent(target, len(SAMPLE), SAMPLE_SHA, 'mutated sample')


if __name__ == '__main__':
    unittest.main()
