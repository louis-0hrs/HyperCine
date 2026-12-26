#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Adversarial, corpus-free tests for the opt-in Group A SDK verifier."""
import importlib.util
import contextlib
import io
from pathlib import Path
import unittest
from unittest import mock
import hashlib
import json
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tools" / "verify_issue46_group_a.py"
SPEC = importlib.util.spec_from_file_location("verify_issue46_group_a", SOURCE)
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)


def frame(index=0, previous=0, size=100):
    return {
        "frame_index": index,
        "previous_sdk_sample_bytes": previous,
        "sdk_byte_length": size,
        "packet_band_quant_scale": [
            {"channel": channel, "subband": subband,
             "quant_53": 0, "scale_54": 0}
            for channel in range(3) for subband in range(1, 10)],
    }


def record(index=0):
    return {"frame_index": index, "quant": [0] * 36, "scale": [0] * 36}


def sequence():
    return [frame(i, 0 if i == 0 else 100) for i in range(120)]


class RejectedCase(unittest.TestCase):
    def assert_rejected(self, action):
        with self.assertRaises(SystemExit) as caught:
            action()
        self.assertIn("FAIL:", str(caught.exception))
        return caught.exception


class FailClosedGroupA(RejectedCase):

    def test_valid_sequence_and_tables(self):
        frames = sequence()
        verifier.validate_frames(frames, "low")
        result = verifier.compare([record(0)], [frames[0]])
        self.assertEqual(result["frames"], 0)
        self.assertEqual(result["frames_missing_tables"], 0)

    def test_first_absent_packet_normalizes_to_probe_zero(self):
        frames = sequence()
        frames[0]["previous_sdk_sample_bytes"] = None
        verifier.validate_frames(frames, "low")
        payload = '{"limiter":0,"overbitrate":0,"quant":' + str([0]*36) + ',"scale":' + str([0]*36) + '}'
        with mock.patch.object(verifier.subprocess, "check_output", return_value=payload) as call:
            result = verifier.replay(Path("probe"), frames[:2], 1, 1920, 1080, True)
        self.assertEqual(call.call_args_list[0].args[0][6], "0")
        self.assertEqual(call.call_args_list[1].args[0][6], "100")
        self.assertEqual(result[0]["previous_bytes"], 0)

    def test_invalid_first_or_later_previous_bytes(self):
        for index, value in ((0, 1), (0, False), (1, None), (1, 100.0)):
            with self.subTest(index=index, value=value):
                frames = sequence()
                frames[index]["previous_sdk_sample_bytes"] = value
                self.assert_rejected(lambda: verifier.validate_frames(frames, "low"))
        frames = sequence()
        del frames[0]["previous_sdk_sample_bytes"]
        self.assert_rejected(lambda: verifier.validate_frames(frames, "low"))

    def test_optional_lowpass_entries_accept_missing_tags(self):
        f = frame()
        for channel in range(3):
            f["packet_band_quant_scale"].append({"channel": channel, "subband": 0,
                                                "quant_53": None, "scale_54": None})
        self.assertEqual(verifier.compare([record()], [f])["frames"], 0)

    def test_duplicate_optional_lowpass_rejected(self):
        f = frame()
        f["packet_band_quant_scale"] += [{"channel": 0, "subband": 0}] * 2
        self.assert_rejected(lambda: verifier.compare([record()], [f]))

    def test_unexpected_or_noninteger_band_coordinates_rejected(self):
        for channel, subband in ((3, 0), (0, 10), (-1, 0), (True, 0), (0, 1.0)):
            with self.subTest(channel=channel, subband=subband):
                f = frame()
                f["packet_band_quant_scale"].append({"channel": channel, "subband": subband})
                self.assert_rejected(lambda: verifier.compare([record()], [f]))

    def test_untrusted_index_rejected_before_corpus_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("TRANSFER_SHA256.tsv", "manifest.json", "probe"):
                (root / name).write_text("{}")
            argv = ["verify", "--corpus", str(root), "--probe", str(root / "probe")]
            with mock.patch.object(sys, "argv", argv):
                self.assert_rejected(verifier.main)

    def test_incomplete_probe_tables_rejected(self):
        for field in ("quant", "scale"):
            payload = {"limiter": 0, "overbitrate": 0, "quant": [0]*36, "scale": [0]*36}
            payload[field].pop()
            with mock.patch.object(verifier.subprocess, "check_output", return_value=json.dumps(payload)):
                self.assert_rejected(lambda: verifier.replay(Path("probe"), [frame()], 1, 1920, 1080, True))

    def test_boolean_frame_index_rejected(self):
        frames = sequence()
        frames[0]["frame_index"] = False
        self.assert_rejected(lambda: verifier.validate_frames(frames, "low"))

    def test_truncated_replay_must_not_zip_pass(self):
        self.assert_rejected(lambda: verifier.compare([], [frame()]))

    def test_reordered_or_missing_indices(self):
        frames = sequence()
        frames[1]["frame_index"] = 2
        self.assert_rejected(lambda: verifier.validate_frames(frames, "low"))

    def test_broken_previous_packet_chain(self):
        frames = sequence()
        frames[1]["previous_sdk_sample_bytes"] = 0
        self.assert_rejected(lambda: verifier.validate_frames(frames, "low"))

    def test_missing_all_tables(self):
        f = frame()
        f["packet_band_quant_scale"] = []
        self.assert_rejected(lambda: verifier.compare([record()], [f]))

    def test_missing_one_highpass_subband(self):
        f = frame()
        f["packet_band_quant_scale"].pop()
        self.assert_rejected(lambda: verifier.compare([record()], [f]))

    def test_duplicate_highpass_subband(self):
        f = frame()
        f["packet_band_quant_scale"].append(dict(f["packet_band_quant_scale"][0]))
        self.assert_rejected(lambda: verifier.compare([record()], [f]))

    def test_missing_quant_and_scale_tags(self):
        for field in ("quant_53", "scale_54"):
            with self.subTest(field=field):
                f = frame()
                f["packet_band_quant_scale"][0][field] = None
                self.assert_rejected(lambda: verifier.compare([record()], [f]))

    def test_replay_frame_id_mismatch(self):
        self.assert_rejected(lambda: verifier.compare([record(1)], [frame(0)]))

    def test_invalid_packet_byte_size(self):
        frames = sequence()
        frames[1]["sdk_byte_length"] = 0
        self.assert_rejected(lambda: verifier.validate_frames(frames, "low"))


TRANSFER_PARSE = '        text = data.decode("ascii")\n'
VERIFY_THEN_READ = ('        text = read_snapshot(root, "TRANSFER_SHA256.tsv", '
                    'verified.MAX_INDEX_BYTES, "transfer index").decode("ascii")\n')
PINNED_HASH = ('        actual = verified._hash_artifact(root, rel, '
               'verified.MAX_ARTIFACT_BYTES, exact=size)\n')
FIRST_TRANSFER = b"low/sequence-120f/frame_000.cfhd\t1\t" + b"0" * 64 + b"\n"
SECOND_TRANSFER = b"medium/sequence-120f/frame_001.cfhd\t1\t" + b"1" * 64 + b"\n"


def transfer_records(module):
    """Read the index from a fixture whose second read would be a swap."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "TRANSFER_SHA256.tsv").write_bytes(FIRST_TRANSFER)
        with mock.patch.object(module.verified, "_read_snapshot",
                               side_effect=[FIRST_TRANSFER, SECOND_TRANSFER]), \
                mock.patch.object(module, "TRANSFER_SHA256",
                                  module.verified.sha(FIRST_TRANSFER)), \
                mock.patch.object(module, "EXPECTED_RECORDS", 1):
            return list(module.load_transfer(root))


class SnapshotIdentity(RejectedCase):
    """Every artifact is interpreted from the one read whose SHA-256 is checked."""

    def test_transfer_index_is_parsed_from_the_verified_bytes(self):
        self.assertEqual(transfer_records(verifier), ["low/sequence-120f/frame_000.cfhd"])

    def test_transfer_index_over_the_read_budget_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "TRANSFER_SHA256.tsv").write_bytes(
                b"x" * (verifier.verified.MAX_INDEX_BYTES + 1))
            error = self.assert_rejected(lambda: verifier.load_transfer(root))
        self.assertNotIn(directory, str(error))

    def test_directory_in_place_of_the_transfer_index_is_refused(self):
        # The regular-file check belongs to the opened descriptor; a separate
        # path observation can be swapped between that check and the read.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "TRANSFER_SHA256.tsv").mkdir()
            self.assert_rejected(lambda: verifier.load_transfer(root))

    def test_manifest_is_parsed_and_hashed_from_the_same_bytes(self):
        first = b'{"sessions": [{"profile": "filmscan1"}], "profile": {"width": 1920, "height": 1080}}'
        second = b'{"sessions": ["replaced"]}'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_bytes(first)
            replacements = mock.Mock(side_effect=[first, second])
            with mock.patch.object(verifier.verified, "_read_snapshot", replacements):
                records = {"manifest.json": (len(first), verifier.verified.sha(first))}
                manifest, manifest_sha256 = verifier.load_manifest(root, records)
        self.assertEqual(replacements.call_count, 1)
        self.assertEqual(manifest["sessions"], [{"profile": "filmscan1"}])
        self.assertEqual(manifest_sha256, verifier.verified.sha(first))

    def test_manifest_requires_its_matching_transfer_pin_before_parsing(self):
        data = b'{"sessions": []}'
        digest = verifier.verified.sha(data)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_bytes(data)
            records = {"manifest.json": (len(data), digest)}
            self.assertEqual(verifier.load_manifest(root, records),
                             ({"sessions": []}, digest))
            for pin in ((len(data), "0" * 64), (len(data) - 1, digest),
                        (len(data) + 1, digest), None):
                with self.subTest(pin=pin):
                    records = {} if pin is None else {"manifest.json": pin}
                    with mock.patch.object(verifier.json, "loads",
                                           wraps=verifier.json.loads) as parse:
                        error = self.assert_rejected(
                            lambda: verifier.load_manifest(root, records))
                    parse.assert_not_called()
                    self.assertNotIn(directory, str(error))

    def test_main_reports_the_verified_manifest_digest(self):
        manifest = {"profile": {"width": 1920, "height": 1080},
                    "sessions": [{"profile": profile, "sequence": "sequence-120f",
                                  "frames": [frame()]}
                                 for profile in verifier.PROFILES]}
        data = json.dumps(manifest).encode("utf-8")
        digest = verifier.verified.sha(data)
        transfer = f"manifest.json\t{len(data)}\t{digest}\n".encode("ascii")
        payload = json.dumps({"limiter": 0, "overbitrate": 0,
                              "quant": [0] * 36, "scale": [0] * 36})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_bytes(data)
            (root / "TRANSFER_SHA256.tsv").write_bytes(transfer)
            (root / "probe").write_bytes(b"")
            argv = ["verify", "--corpus", str(root), "--probe", str(root / "probe"), "--json"]
            output = io.StringIO()
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(verifier, "TRANSFER_SHA256", verifier.verified.sha(transfer)), \
                    mock.patch.object(verifier, "EXPECTED_RECORDS", 1), \
                    mock.patch.object(verifier, "FRAMES_PER_SEQUENCE", 1), \
                    mock.patch.object(verifier.subprocess, "check_output", return_value=payload) as probe, \
                    contextlib.redirect_stdout(output):
                self.assertEqual(verifier.main(), 0)
            report, _ = json.JSONDecoder().raw_decode(output.getvalue())
            self.assertEqual(report["manifest_sha256"], digest)
            self.assertEqual(report["totals"]["packets_compared"], len(verifier.PROFILES))
            self.assertEqual(probe.call_count, len(verifier.PROFILES))

    def test_artifact_must_match_its_pinned_length(self):
        data = b"ab"
        digest = verifier.verified.sha(data)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "frame_0000.cfhd").write_bytes(data)
            error = self.assert_rejected(
                lambda: verifier.verify_artifact(root, "frame_0000.cfhd", 1, digest))
            self.assertNotIn(directory, str(error))
            verifier.verify_artifact(root, "frame_0000.cfhd", len(data), digest)
            self.assert_rejected(
                lambda: verifier.verify_artifact(root, "frame_0000.cfhd", len(data), "0" * 64))

    def test_directory_in_place_of_an_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "frames").mkdir()
            self.assert_rejected(lambda: verifier.verify_artifact(root, "frames", 1, "0" * 64))


class MutationTests(RejectedCase):
    """Each mutation must lose exactly the control it removes."""

    def load(self, old, new):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertIn(old, text, "mutation target is not in the verifier")
        mutated = text.replace(old, new, 1)
        self.assertNotEqual(mutated, text, "mutation did not apply")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "mutated_verify_issue46_group_a.py"
        path.write_text(mutated, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("mutated_verify_issue46_group_a", path)
        module = importlib.util.module_from_spec(spec)
        self.addCleanup(sys.modules.pop, "mutated_verify_issue46_group_a", None)
        spec.loader.exec_module(module)
        return module

    def test_a_second_transfer_read_is_caught(self):
        # Verify one read and parse a second one: the parsed records then come
        # from bytes whose SHA-256 was never checked.
        module = self.load(TRANSFER_PARSE, VERIFY_THEN_READ)
        self.assertEqual(transfer_records(module), ["medium/sequence-120f/frame_001.cfhd"])

    def test_pinned_artifact_length_is_required(self):
        module = self.load(PINNED_HASH, PINNED_HASH.replace(", exact=size", ""))
        data = b"ab"
        digest = module.verified.sha(data)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "frame_0000.cfhd").write_bytes(data)
            # The control refuses the over-length artifact ...
            self.assert_rejected(
                lambda: verifier.verify_artifact(root, "frame_0000.cfhd", 1, digest))
            # ... while the mutant hashes the extra byte and accepts it.
            module.verify_artifact(root, "frame_0000.cfhd", 1, digest)


class SnapshotBoundCorpus(unittest.TestCase):
    """The bytes that were digested must be the bytes that are parsed."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_manifest_is_parsed_from_the_digested_snapshot(self):
        original = b'{"sessions": []}'
        target = self.write("manifest.json", original)
        records = {"manifest.json": (len(original), hashlib.sha256(original).hexdigest())}
        real_read = verifier.verified._read_snapshot

        def replaced_after_read(*args, **kwargs):
            data = real_read(*args, **kwargs)
            target.write_bytes(b'{"sessions": [{"profile": "changed"}]}')
            return data

        with mock.patch.object(verifier.verified, "_read_snapshot",
                               side_effect=replaced_after_read):
            manifest, digest = verifier.load_manifest(self.root, records)
        self.assertEqual(manifest, {"sessions": []})
        self.assertEqual(digest, hashlib.sha256(original).hexdigest())
        self.assertNotEqual(manifest, json.loads(target.read_bytes()))

    def test_transfer_index_is_parsed_from_the_digested_snapshot(self):
        original = "low/frame_0000.cfhd\t16\t" + "a" * 64 + "\n"
        data = original.encode("ascii")
        target = self.write("TRANSFER_SHA256.tsv", data)
        real_read = verifier.verified._read_snapshot

        def replaced_after_read(*args, **kwargs):
            snapshot = real_read(*args, **kwargs)
            target.write_bytes(b"evil/frame_0000.cfhd\t0\t" + b"b" * 64 + b"\n")
            return snapshot

        with mock.patch.object(verifier, "TRANSFER_SHA256",
                               hashlib.sha256(data).hexdigest()), \
                mock.patch.object(verifier, "EXPECTED_RECORDS", 1), \
                mock.patch.object(verifier.verified, "_read_snapshot",
                                  side_effect=replaced_after_read):
            records = verifier.load_transfer(self.root)
        self.assertEqual(records, {"low/frame_0000.cfhd": (16, "a" * 64)})

    def test_artifact_length_is_the_length_that_was_hashed(self):
        data = b"x" * 32
        self.write("low/frame_0000.cfhd", data)
        verifier.verify_artifact(self.root, "low/frame_0000.cfhd", len(data),
                                 hashlib.sha256(data).hexdigest())
        for size, digest in ((len(data) - 1, hashlib.sha256(data).hexdigest()),
                             (len(data) + 1, hashlib.sha256(data).hexdigest()),
                             (len(data), "a" * 64)):
            with self.subTest(size=size):
                with self.assertRaises(SystemExit) as caught:
                    verifier.verify_artifact(self.root, "low/frame_0000.cfhd", size, digest)
                self.assertIn("FAIL:", str(caught.exception))

    def test_missing_artifact_and_manifest_refused_without_a_local_path(self):
        with self.assertRaises(SystemExit) as caught:
            verifier.verify_artifact(self.root, "low/missing.cfhd", 1, "a" * 64)
        self.assertIn("FAIL:", str(caught.exception))
        self.assertNotIn(str(self.root), str(caught.exception))
        self.write("TRANSFER_SHA256.tsv", b"low/frame_0000.cfhd\t0\t" + b"a" * 64 + b"\n")
        with self.assertRaises(SystemExit) as caught:
            verifier.load_transfer(self.root)
        self.assertIn("FAIL:", str(caught.exception))
        self.assertNotIn(str(self.root), str(caught.exception))
        with self.assertRaises(SystemExit) as caught:
            verifier.load_manifest(self.root, {"manifest.json": (1, "a" * 64)})
        self.assertIn("FAIL:", str(caught.exception))
        self.assertNotIn(str(self.root), str(caught.exception))


if __name__ == "__main__":
    unittest.main()
