# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Deterministic snapshot-identity controls for the SDK gap corpus generator.

No private corpus, no SDK binary and no encoder: every fixture is written by
this test. The generator must consume the manifest and every archetype from the
one bounded read whose SHA-256 it checks. These controls replace the file at
that boundary, oversize an artifact and disagree with the index, and each
mutation must lose exactly its own control.
"""
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
import p6_output_paths as paths
import verify_windows_sdk_corpus as verified

SOURCE = TOOLS / 'sdk_gap_corpus.py'
SPEC = importlib.util.spec_from_file_location('sdk_gap_corpus_snapshot', SOURCE)
corpus = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = corpus
SPEC.loader.exec_module(corpus)

MANIFEST = 'low/1080p-16f/manifest.json'
ARCHETYPE = 'low/1080p-16f/frames/%d/frame_%04d/input.bgra'
INPUT = b'BGRA'


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.base = self.root / 'low' / '1080p-16f'
        self.frames = [{'frame_index': i, 'input_byte_length': len(INPUT),
                        'input_sha256': digest(INPUT)} for i in range(16)]
        self.write(MANIFEST, json.dumps({'frames': self.frames,
                                         'note': 'original'}).encode('utf-8'))
        for frame in self.frames:
            self.write(ARCHETYPE % (frame['frame_index'], frame['frame_index']), INPUT)
        self.index = self.rebuild_index()

    def write(self, name, data):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def rebuild_index(self):
        rows = []
        for target in sorted(self.root.rglob('*')):
            if target.is_file() and target.name != 'TRANSFER_SHA256.tsv':
                data = target.read_bytes()
                rows.append('%s\t%d\t%s\n' % (target.relative_to(self.root).as_posix(),
                                             len(data), digest(data)))
        self.write('TRANSFER_SHA256.tsv', ''.join(rows).encode('ascii'))
        return corpus.load_transfer_index(self.root)

    @contextlib.contextmanager
    def probe_reads(self, leaf, before_first=None):
        """Wrap the real opened descriptor and record every requested extent."""
        original = paths.Directory.file
        state = {'requests': [], 'returned': 0}

        @contextlib.contextmanager
        def controlled(directory, name, create=False):
            with original(directory, name, create=create) as stream:
                if create or name != leaf:
                    yield stream
                    return

                class Reader:
                    first = True

                    def fileno(inner):
                        return stream.fileno()

                    def read(inner, size=-1):
                        state['requests'].append(size)
                        if inner.first:
                            inner.first = False
                            if before_first:
                                before_first()
                        data = stream.read(size)
                        state['returned'] += len(data)
                        return data

                yield Reader()

        with patch.object(paths.Directory, 'file', controlled):
            yield state


class SnapshotIdentity(Fixture):
    """The consumed bytes are the bytes whose pinned SHA-256 is checked."""

    def test_manifest_is_parsed_from_the_verified_read(self):
        original = (self.root / MANIFEST).read_bytes()
        replacement = original.replace(b'"note": "original"', b'"note": "replaced"')
        self.assertEqual(len(replacement), len(original))
        with patch.object(verified, '_read_snapshot',
                          side_effect=[original, replacement]) as reads:
            manifest = corpus.load_source_manifest(self.root, self.index)
        self.assertEqual(reads.call_count, 1)
        self.assertEqual(manifest['note'], 'original')

    def test_same_size_replacement_is_refused_before_parsing(self):
        target = self.root / MANIFEST
        original = target.read_bytes()
        replacement = original.replace(b'"note": "original"', b'"note": "replaced"')
        target.write_bytes(replacement)
        with patch.object(corpus.json, 'loads', wraps=corpus.json.loads) as loads:
            with self.assertRaises(SystemExit):
                corpus.load_source_manifest(self.root, self.index)
        loads.assert_not_called()
        self.assertEqual(target.read_bytes(), replacement)

    def test_archetype_growth_after_the_descriptor_stat_is_refused(self):
        target = self.root / (ARCHETYPE % (0, 0))

        def grow():
            with target.open('ab') as stream:
                stream.write(b'!')

        with self.probe_reads('input.bgra', before_first=grow) as state:
            with self.assertRaises(SystemExit):
                corpus.load_archetype(self.root, self.base, self.index, self.frames[0])
        self.assertEqual(state['requests'], [len(INPUT), 1])
        self.assertEqual(state['returned'], len(INPUT) + 1)

    def test_archetype_over_its_pinned_length_is_refused_without_reading(self):
        (self.root / (ARCHETYPE % (0, 0))).write_bytes(INPUT + b'!')
        with self.probe_reads('input.bgra') as state:
            with self.assertRaises(SystemExit):
                corpus.load_archetype(self.root, self.base, self.index, self.frames[0])
        self.assertEqual(state['requests'], [])
        self.assertEqual(state['returned'], 0)

    def test_directory_in_place_of_an_archetype_is_refused(self):
        target = self.root / (ARCHETYPE % (0, 0))
        target.unlink()
        target.mkdir()
        with self.assertRaises(SystemExit):
            corpus.load_archetype(self.root, self.base, self.index, self.frames[0])

    def test_manifest_pin_that_disagrees_with_the_index_is_not_read(self):
        frame = dict(self.frames[0], input_sha256='0' * 64)
        with patch.object(verified, '_read_snapshot',
                          wraps=verified._read_snapshot) as reads:
            with self.assertRaises(SystemExit):
                corpus.load_archetype(self.root, self.base, self.index, frame)
        reads.assert_not_called()


READ_VERIFIED = '        return verified.read_verified(root, rel, index, maximum)\n'
VERIFY_THEN_READ = (
    '        verified._hash_artifact(root, rel, maximum, exact=index[rel][0])\n'
    '        return verified._read_snapshot(root, rel, maximum, exact=index[rel][0])\n')
PIN_CHECK = (
    "    if index.get(rel) != (frame['input_byte_length'], frame['input_sha256']):\n"
    "        raise SystemExit('archetype disagrees with the transfer index')\n")


class MutationTests(Fixture):
    """Each mutation must lose exactly the control it removes."""

    def mutated(self, old, new):
        text = SOURCE.read_text(encoding='utf-8').replace('\r\n', '\n')
        self.assertIn(old, text, 'mutation target is not in the generator')
        changed = text.replace(old, new, 1)
        self.assertNotEqual(changed, text, 'mutation did not apply')
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'mutated_sdk_gap_corpus.py'
        path.write_text(changed, encoding='utf-8')
        spec = importlib.util.spec_from_file_location('mutated_sdk_gap_corpus', path)
        module = importlib.util.module_from_spec(spec)
        self.addCleanup(sys.modules.pop, 'mutated_sdk_gap_corpus', None)
        spec.loader.exec_module(module)
        return module

    def test_a_verify_then_read_mutation_parses_the_replacement(self):
        original = (self.root / MANIFEST).read_bytes()
        replacement = original.replace(b'"note": "original"', b'"note": "replaced"')
        with patch.object(verified, '_read_snapshot', return_value=original) as reads:
            manifest = corpus.load_source_manifest(self.root, self.index)
        self.assertEqual(reads.call_count, 1)
        self.assertEqual(manifest['note'], 'original')
        module = self.mutated(READ_VERIFIED, VERIFY_THEN_READ)
        with patch.object(module.verified, '_read_snapshot', return_value=replacement) as reads:
            manifest = module.load_source_manifest(self.root, self.index)
        # The mutation hashes one open and then consumes a second one, from
        # which the same-size replacement is parsed.
        self.assertEqual(reads.call_count, 1)
        self.assertEqual(manifest['note'], 'replaced')

    def test_dropping_the_manifest_pin_check_accepts_a_disagreement(self):
        frame = dict(self.frames[0], input_sha256='0' * 64)
        with self.assertRaises(SystemExit):
            corpus.load_archetype(self.root, self.base, self.index, frame)
        module = self.mutated(PIN_CHECK, '')
        self.assertEqual(module.load_archetype(self.root, self.base, self.index, frame), INPUT)


if __name__ == '__main__':
    unittest.main()
