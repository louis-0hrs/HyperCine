#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Pinned Windows-reference corpus artifacts are read at admitted extents (#364).

Every artifact read from `--corpus-root` is admitted by the `byte_length` the
verified manifest pins, accumulated in bounded chunks, and refused before it is
hashed when it is missing, non-regular, larger or smaller than its pin. These
controls are synthetic; the private corpus is not required or claimed.
"""
import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_windows_reference as v  # noqa: E402

ARTIFACT_PATH = "frames/tier-a-1080/frame_0000/sdk.cfhd"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def manifest(entries):
    return {"artifacts": entries, "frames": []}


def entry(path, data):
    return {"path": path, "sha256": sha(data), "byte_length": len(data)}


class PinnedExtentControls(unittest.TestCase):
    def test_exact_pin_returns_the_artifact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sdk.cfhd"
            payload = bytes(range(256)) * 8
            path.write_bytes(payload)
            self.assertEqual(v.read_pinned(path, len(payload), "sdk.cfhd"), payload)

    def test_empty_pinned_artifact_reads_as_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sdk.cfhd"
            path.write_bytes(b"")
            self.assertEqual(v.read_pinned(path, 0, "sdk.cfhd"), b"")

    def test_short_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sdk.cfhd"
            path.write_bytes(b"12345")
            with self.assertRaisesRegex(ValueError, "size mismatch for sdk.cfhd"):
                v.read_pinned(path, 6, "sdk.cfhd")

    def test_grown_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sdk.cfhd"
            path.write_bytes(b"123456")
            with self.assertRaisesRegex(ValueError, "size mismatch for cuda.cfhd"):
                v.read_pinned(path, 5, "cuda.cfhd")

    def test_missing_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "missing sdk.cfhd"):
                v.read_pinned(Path(tmp) / "absent.cfhd", 5, "sdk.cfhd")

    def test_directory_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as caught:
                v.read_pinned(Path(tmp), 5, "sdk.cfhd")
            self.assertIn("sdk.cfhd", str(caught.exception))
            self.assertNotIn(tmp, str(caught.exception))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO is unavailable here")
    def test_writerless_fifo_is_refused_without_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sdk.cfhd"
            os.mkfifo(path)
            started = time.monotonic()
            with self.assertRaisesRegex(ValueError, "non-regular sdk.cfhd"):
                v.read_pinned(path, 5, "sdk.cfhd")
            self.assertLess(time.monotonic() - started, 5)

    def test_invalid_extents_are_refused_before_open(self):
        cases = (-1, v.MAX_ARTIFACT_BYTES + 1, 1.0, "5", True, None)
        for value in cases:
            with self.subTest(extent=value):
                with patch.object(v.os, "open", side_effect=AssertionError("opened")):
                    with self.assertRaisesRegex(ValueError, "invalid extent for sdk.cfhd"):
                        v.read_pinned(Path("never-opened"), value, "sdk.cfhd")

    def test_same_size_tamper_is_still_caught_by_the_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sdk.cfhd"
            payload = b"packet-bytes"
            path.write_bytes(payload)
            data = v.read_pinned(path, len(payload), "sdk.cfhd")
            with self.assertRaisesRegex(ValueError, "SHA/length mismatch"):
                v.verify_bytes(data, sha(b"other-bytes"), len(payload), "sdk.cfhd")

    def test_refusals_do_not_name_the_caller_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "private-corpus-artifact.cfhd"
            with self.assertRaises(ValueError) as caught:
                v.read_pinned(path, 5, "sdk.cfhd")
            self.assertNotIn(str(path), str(caught.exception))
            self.assertIn("sdk.cfhd", str(caught.exception))


class RecordingStream:
    """A stream that honours `block` bytes per read and records requests."""

    def __init__(self, data, block=3):
        self.data = data
        self.block = block
        self.requests = []

    def read(self, size):
        self.requests.append(size)
        take = min(size, self.block, len(self.data))
        block, self.data = self.data[:take], self.data[take:]
        return block


class AdmittedStreamControls(unittest.TestCase):
    def test_short_reads_accumulate_within_the_chunk_cap(self):
        payload = bytes(range(20))
        stream = RecordingStream(payload, block=3)
        self.assertEqual(v.read_admitted(stream, len(payload), "artifact", chunk=4), payload)
        self.assertLessEqual(max(stream.requests[:-1]), 4)
        self.assertEqual(stream.requests[-1], 1)

    def test_a_grown_stream_is_refused_after_the_extent(self):
        stream = RecordingStream(b"12345", block=5)
        with self.assertRaisesRegex(ValueError, "artifact grew beyond its admitted extent"):
            v.read_admitted(stream, 4, "artifact", chunk=4)

    def test_a_truncated_stream_is_refused(self):
        stream = RecordingStream(b"123", block=5)
        with self.assertRaisesRegex(ValueError, "truncated artifact"):
            v.read_admitted(stream, 4, "artifact", chunk=4)

    def test_a_stream_returning_more_than_requested_is_refused(self):
        class OverReader:
            def __init__(self):
                self.data = b"123456"

            def read(self, size):
                take, self.data = self.data[:size + 1], self.data[size + 1:]
                return take

        with self.assertRaisesRegex(ValueError, "grew beyond its admitted extent"):
            v.read_admitted(OverReader(), 4, "artifact", chunk=4)


class InventoryBoundControls(unittest.TestCase):
    def test_inspect_inventory_reads_each_artifact_at_its_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = b"PACKET" * 7
            artifact = root / ARTIFACT_PATH
            artifact.parent.mkdir(parents=True)
            artifact.write_bytes(payload)
            result = v.inspect_inventory(manifest([entry(ARTIFACT_PATH, payload)]), root)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["files_verified"], 1)

    def test_inspect_inventory_refuses_an_oversized_extent_before_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / ARTIFACT_PATH
            artifact.parent.mkdir(parents=True)
            artifact.write_bytes(b"")
            declared = {"path": ARTIFACT_PATH, "sha256": "0" * 64,
                        "byte_length": v.MAX_ARTIFACT_BYTES + 1}
            with patch.object(v.os, "open", side_effect=AssertionError("opened")):
                with self.assertRaisesRegex(ValueError, "invalid extent"):
                    v.inspect_inventory(manifest([declared]), root)

    def test_inspect_inventory_refuses_a_grown_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / ARTIFACT_PATH
            artifact.parent.mkdir(parents=True)
            artifact.write_bytes(b"123456")
            declared = {"path": ARTIFACT_PATH, "sha256": sha(b"12345"), "byte_length": 5}
            with self.assertRaisesRegex(ValueError, "size mismatch"):
                v.inspect_inventory(manifest([declared]), root)

    def test_verify_artifacts_refuses_a_grown_corpus_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frame = {"frame_index": 0}
            sdk = "frames/tier-a-1080/frame_0000/sdk.cfhd"
            cuda = "frames/tier-a-1080/frame_0000/cuda.cfhd"
            for relative in (sdk, cuda):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"12345")
            entries = [{"path": sdk, "sha256": sha(b"12345"), "byte_length": 4},
                       {"path": cuda, "sha256": sha(b"12345"), "byte_length": 5}]
            with self.assertRaisesRegex(ValueError, "size mismatch"):
                v.verify_artifacts(manifest(entries), frame, root)

    def test_both_binary_readers_use_the_pinned_extent(self):
        source = Path(v.__file__).read_text(encoding="utf-8")
        self.assertGreaterEqual(source.count("read_pinned("), 5)
        self.assertNotIn(".read_bytes(), artifact['sha256']", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
