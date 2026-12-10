#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bound the generated-build-tree archive scan and its read controls.

The scan is a test helper, so these controls stay independent of any CMake
configure: a synthetic directory tree is enough to show that the extent is a
read bound and that a file beyond it is not interpreted from a prefix.
"""
import importlib.util
import io
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_upstream_off_contract as contract

SOURCE = Path(contract.__file__).resolve()
LINK_RULE = 'build.ninja: build hypercine_standalone: link -lCFHDCodecStatic\n'
METADATA = 'CMakeFiles/project.txt: target name CFHDCodecStatic in project metadata\n'
SAMPLE = b'0123456789'
EXTENT = 256
GROWTH_PROBE = ("    if not remaining and stream.read(1):\n"
                "        raise ValueError('generated build file exceeds the search extent')\n")
REGULAR_CHECK = ("    if not stat.S_ISREG(os.fstat(descriptor).st_mode):\n"
                 "        os.close(descriptor)\n"
                 "        return None\n")
BUDGETED_READ = "        block = stream.read(min(ARCHIVE_READ_CHUNK, remaining))\n"


class Directory:
    """Report a non-regular descriptor where a regular file was expected."""

    st_mode = stat.S_IFDIR


class LimitedStream:
    """Deliver a file in reads shorter than the requested size."""

    def __init__(self, data, limit):
        self.stream, self.limit = io.BytesIO(data), limit

    def read(self, size=-1):
        if size < 0:
            size = self.limit
        return self.stream.read(min(size, self.limit))


class ExtentReadTests(unittest.TestCase):
    def read(self, data=SAMPLE, maximum=len(SAMPLE), limit=3):
        return contract._read_extent(LimitedStream(data, limit), maximum)

    def test_exact_extent_is_returned(self):
        self.assertEqual(self.read(), SAMPLE)
        with patch.object(contract, 'ARCHIVE_READ_CHUNK', 4):
            self.assertEqual(self.read(), SAMPLE)

    def test_short_reads_are_accumulated(self):
        self.assertEqual(self.read(data=SAMPLE * 8, maximum=len(SAMPLE) * 8, limit=1),
                         SAMPLE * 8)

    def test_input_shorter_than_the_extent_is_returned(self):
        self.assertEqual(self.read(maximum=len(SAMPLE) + 1), SAMPLE)

    def test_input_beyond_the_extent_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'exceeds the search extent'):
            self.read(maximum=len(SAMPLE) - 1)

    def test_invalid_extent_is_refused(self):
        for maximum in (0, -1, contract.ARCHIVE_READ_LIMIT + 1, 2**64, True):
            with self.subTest(maximum=maximum):
                with self.assertRaisesRegex(ValueError, 'invalid build-file read extent'):
                    self.read(maximum=maximum)


class ArchiveScanTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write(self, relative, text):
        path = self.root / Path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_link_rule_is_reported(self):
        self.write('build.ninja', LINK_RULE)
        self.assertEqual(contract._archive_references(self.root),
                         ['{}: {}'.format('build.ninja', LINK_RULE.strip())])

    def test_hit_keeps_a_relative_path(self):
        self.write('sub/build.ninja', LINK_RULE)
        expected = str(Path('sub', 'build.ninja'))
        self.assertEqual([hit.split(': ')[0] for hit in
                          contract._archive_references(self.root)], [expected])

    def test_named_configure_files_are_not_searched(self):
        self.write('CMakeCache.txt', LINK_RULE)
        self.write('pre/ConfigureLog.txt', LINK_RULE)
        self.assertEqual(contract._archive_references(self.root), [])

    def test_project_metadata_is_not_a_link_rule(self):
        self.write('project.txt', METADATA)
        self.assertEqual(contract._archive_references(self.root), [])

    def test_directory_is_not_searched(self):
        (self.root / 'sub').mkdir()
        self.assertEqual(contract._archive_references(self.root), [])

    def test_unopenable_path_is_skipped(self):
        self.assertIsNone(contract._searchable_text(self.root / 'absent'))

    def test_non_regular_descriptor_is_not_read(self):
        path = self.write('build.ninja', LINK_RULE)
        with patch.object(contract.os, 'fstat', lambda descriptor: Directory):
            self.assertIsNone(contract._searchable_text(path))

    def test_non_regular_descriptor_is_not_wrapped(self):
        # POSIX opens a directory successfully and only fdopen refuses it, so
        # a Windows-only check would pass here and fail on Linux. This control
        # fails on every host if the descriptor check moves after the wrap.
        path = self.write('build.ninja', LINK_RULE)
        with patch.object(contract.os, 'fstat', lambda descriptor: Directory), \
                patch.object(contract.os, 'fdopen',
                             side_effect=AssertionError('descriptor was wrapped')):
            self.assertIsNone(contract._searchable_text(path))

    def test_non_regular_descriptor_is_closed(self):
        path = self.write('build.ninja', LINK_RULE)
        closed = []
        real_close = contract.os.close

        def recording_close(descriptor):
            closed.append(descriptor)
            real_close(descriptor)

        with patch.object(contract.os, 'fstat', lambda descriptor: Directory), \
                patch.object(contract.os, 'close', recording_close):
            self.assertIsNone(contract._searchable_text(path))
        self.assertEqual(len(closed), 1)

    def test_file_beyond_the_extent_is_not_interpreted(self):
        padding = b'-' * 64
        rule = LINK_RULE.encode()
        with patch.object(contract, 'ARCHIVE_READ_LIMIT', EXTENT):
            # The link rule lies inside the admitted extent, so only the read
            # bound decides whether this prefix is interpreted.
            self.write('build.ninja', (padding + rule).decode())
            self.assertEqual(len(padding + rule), 64 + len(rule))
            self.assertTrue(len(padding + rule) <= EXTENT)
            self.assertEqual(len(contract._archive_references(self.root)), 1)
            self.write('build.ninja', (padding + rule + b'-' * EXTENT).decode())
            self.assertEqual(contract._archive_references(self.root), [])

    def test_repeated_scans_are_deterministic(self):
        self.write('build.ninja', LINK_RULE)
        first = contract._archive_references(self.root)
        self.assertEqual(first, contract._archive_references(self.root))


class MutationTests(unittest.TestCase):
    """Each mutation must lose exactly the control it removes."""

    def load(self, old, new):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn(old, text, 'mutation target is not in the reader')
        mutated = text.replace(old, new, 1)
        self.assertNotEqual(mutated, text, 'mutation did not apply')
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'mutated_upstream_off_contract.py'
        path.write_text(mutated, encoding='utf-8')
        spec = importlib.util.spec_from_file_location('mutated_upstream_off_contract', path)
        module = importlib.util.module_from_spec(spec)
        self.addCleanup(lambda: sys.modules.pop('mutated_upstream_off_contract', None))
        spec.loader.exec_module(module)
        return module

    def grown_tree(self, module):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / 'build.ninja').write_text('-' * 64 + LINK_RULE + '-' * EXTENT)
        with patch.object(module, 'ARCHIVE_READ_LIMIT', EXTENT):
            return module._archive_references(root)

    def test_growth_probe_is_required(self):
        module = self.load(GROWTH_PROBE, '')
        # Without the probe byte the grown file's prefix is interpreted and
        # the rule inside it is reported as if the whole file had been read.
        self.assertEqual(len(self.grown_tree(module)), 1)

    def test_extent_budget_is_required(self):
        module = self.load(BUDGETED_READ, '        block = stream.read()\n')
        self.assertEqual(len(self.grown_tree(module)), 1)

    def test_regular_file_check_is_required(self):
        module = self.load(REGULAR_CHECK, '    if False:\n        pass\n')
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'build.ninja'
            path.write_text(LINK_RULE)
            with patch.object(module.os, 'fstat', lambda descriptor: Directory):
                self.assertIn('CFHDCodecStatic', module._searchable_text(path))


if __name__ == '__main__':
    unittest.main()
