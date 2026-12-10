#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Corpus-free controls for the SDK-gap capture's own snapshot reads.

These do not run the original SDK capture. They check the property the capture
needs in order to report anything: the bytes it pins are the bytes it parses,
and a recorded length is the number of bytes that were hashed.
"""
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
SPEC = importlib.util.spec_from_file_location(
    "sdk_gap_corpus", ROOT / "tools" / "sdk_gap_corpus.py")
corpus = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(corpus)


class PinnedSourceReads(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def symlink(self, target, link, directory=False):
        # Creating a link needs a privilege a Windows host may not grant; no
        # control can run there, and an error would misreport that as a defect.
        try:
            os.symlink(target, link, target_is_directory=directory)
        except OSError as error:
            if os.name == "nt" and getattr(error, "winerror", None) == 1314:
                self.skipTest("Windows symlink privilege is unavailable")
            raise

    def test_pinned_source_bytes_are_the_bytes_that_are_used(self):
        original = b'{"frames": []}'
        target = self.write("low/1080p-16f/manifest.json", original)
        pin = (len(original), hashlib.sha256(original).hexdigest())
        index = {"low/1080p-16f/manifest.json": pin}
        real_read = corpus._read_snapshot

        def replaced_after_read(*args, **kwargs):
            snapshot = real_read(*args, **kwargs)
            target.write_bytes(b'{"frames": [1]}')
            return snapshot

        with mock.patch.object(corpus, "_read_snapshot", side_effect=replaced_after_read):
            data = corpus.pinned_bytes(target, pin[0], pin[1], index, self.root, "source manifest")
        self.assertEqual(data, original)

    def test_index_length_or_hash_disagreement_is_refused(self):
        data = b"source"
        target = self.write("low/1080p-16f/manifest.json", data)
        digest = hashlib.sha256(data).hexdigest()
        rel = "low/1080p-16f/manifest.json"
        cases = [
            ({}, len(data), digest),
            ({rel: (len(data), "a" * 64)}, len(data), digest),
            ({rel: (len(data), digest)}, len(data) + 1, digest),
            ({rel: (len(data), digest)}, len(data), "b" * 64),
        ]
        for index, size, expected in cases:
            with self.subTest(size=size):
                with self.assertRaises(SystemExit):
                    corpus.pinned_bytes(target, size, expected, index, self.root, "source manifest")

    def test_source_outside_the_corpus_is_refused(self):
        with tempfile.TemporaryDirectory() as other:
            target = Path(other).resolve() / "manifest.json"
            target.write_bytes(b"{}")
            pin = (2, hashlib.sha256(b"{}").hexdigest())
            with self.assertRaises(SystemExit):
                corpus.pinned_bytes(target, pin[0], pin[1], {target.name: pin},
                                    self.root, "source manifest")

    def test_artifact_resolving_through_a_symlink_is_refused(self):
        """The pinned bytes come from the snapshot read, not from the path.

        `pinned_bytes` documents that path components are opened without
        following a symlink. Reading the path directly would accept this
        artifact, because its bytes and length do match the index entries.
        """
        data = b'{"frames": []}'
        (self.root / "real").mkdir()
        (self.root / "real" / "manifest.json").write_bytes(data)
        self.symlink(self.root / "real" / "manifest.json", self.root / "manifest.json")
        pin = (len(data), hashlib.sha256(data).hexdigest())
        with self.assertRaises(SystemExit) as caught:
            corpus.pinned_bytes(self.root / "manifest.json", pin[0], pin[1],
                                {"manifest.json": pin}, self.root, "source manifest")
        self.assertNotIn(str(self.root), str(caught.exception))

    def test_artifact_under_a_linked_parent_directory_is_refused(self):
        """A linked parent directory is path syntax, not a retained artifact.

        `pinned_bytes` opens every path component without following a link.
        Resolving only the parent and refusing the final component would accept
        this artifact, because its bytes and length do match the index entries.
        """
        data = b'{"frames": []}'
        parent = self.root / "real" / "low"
        parent.mkdir(parents=True)
        (parent / "manifest.json").write_bytes(data)
        self.symlink(parent, self.root / "linked", directory=True)
        pin = (len(data), hashlib.sha256(data).hexdigest())
        with self.assertRaises(SystemExit) as caught:
            corpus.pinned_bytes(self.root / "linked" / "manifest.json", pin[0], pin[1],
                                {"linked/manifest.json": pin}, self.root, "source manifest")
        self.assertNotIn(str(self.root), str(caught.exception))

    @unittest.skipUnless(os.name == "nt", "Windows symlink-privilege semantics")
    def test_only_a_missing_link_privilege_is_skipped(self):
        """A denied privilege is an environment limit; any other error is not."""
        target = self.root / "real"
        target.mkdir()
        denial = OSError(13, "symlink", str(target), 1314)
        with mock.patch.object(os, "symlink", side_effect=denial):
            with self.assertRaises(unittest.SkipTest):
                self.symlink(target, self.root / "link")
        with mock.patch.object(os, "symlink", side_effect=OSError(2, "symlink")):
            try:
                with self.assertRaises(OSError):
                    self.symlink(target, self.root / "link")
            except unittest.SkipTest:
                self.fail("only a missing symlink privilege may be skipped")

    def test_index_is_parsed_from_the_bytes_that_were_digested(self):
        rows = ["safe/frame_0000.cfhd\t16\t" + "a" * 64]
        data = ("\n".join(rows) + "\n").encode("ascii")
        target = self.write("TRANSFER_SHA256.tsv", data)
        index, digest = corpus.load_source_index(self.root)
        self.assertEqual(index, {"safe/frame_0000.cfhd": (16, "a" * 64)})
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        real_read = corpus.bounded_file

        def replaced_after_read(path, maximum):
            snapshot = real_read(path, maximum)
            target.write_bytes(b"evil/frame_0000.cfhd\t0\t" + b"b" * 64 + b"\n")
            return snapshot

        with mock.patch.object(corpus, "bounded_file", side_effect=replaced_after_read):
            self.assertEqual(corpus.load_source_index(self.root), (index, digest))


class MeasuredOutputReads(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def test_recorded_length_is_the_length_that_was_hashed(self):
        target = self.root / "frame_0000.cfhd"
        target.write_bytes(b"x" * 32)
        real_read = corpus.bounded_chunks

        def short_blocks(stream, maximum, exact=None):
            for block in real_read(stream, maximum, exact):
                yield block[:8]

        with mock.patch.object(corpus, "bounded_chunks", side_effect=short_blocks):
            size, digest = corpus.measure_output(target, 1024)
        # A stat-based length would report 32 and would not describe this digest.
        self.assertEqual(size, 8)
        self.assertEqual(digest, hashlib.sha256(b"x" * 8).hexdigest())

    def test_oversized_missing_or_unreadable_files_are_refused(self):
        target = self.root / "frame_0000.cfhd"
        target.write_bytes(b"x" * 64)
        for path, maximum in ((target, 32), (self.root / "missing.cfhd", 32)):
            with self.subTest(path=path.name):
                with self.assertRaises(SystemExit):
                    corpus.bounded_file(path, maximum)
                with self.assertRaises(SystemExit) as caught:
                    corpus.measure_output(path, maximum)
                self.assertNotIn(str(self.root), str(caught.exception))


if __name__ == "__main__":
    unittest.main()
