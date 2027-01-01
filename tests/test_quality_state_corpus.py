#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Exercise quality-state replay with synthetic manifests and controlled probe output."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

import validate_quality_state_corpus as corpus


SUITES = {
    "1080p-16f": (16, 1920, 1080),
    "sequence-120f": (120, 1920, 1080),
    "3840x2160-1f": (1, 3840, 2160),
    "7680x4320-1f": (1, 7680, 4320),
}
ARTIFACT_SHA256 = "a" * 64


def make_manifest(suite):
    frame_count, width, height = SUITES[suite]
    return {
        "schema_version": 1,
        "profile": {"quality_sdk_enum": 6, "gop": 1, "precision": 10},
        "artifacts": [{"path": "sample.cfhd", "byte_length": 80, "sha256": ARTIFACT_SHA256}],
        "frames": [
            {
                "frame_index": index,
                "frame_order": index,
                "width": width,
                "height": height,
                "previous_sample_bytes": 80 + index if index else 0,
                "fs_rate_limiter": (index // 4) % 3,
                "quant": [1 + (index + band) % 32 for band in range(36)],
                "scale": [1 << (band % 7) for band in range(36)],
            }
            for index in range(frame_count)
        ],
    }


def probe_state(frame):
    return {
        "limiter": frame["fs_rate_limiter"],
        "overbitrate": (frame["frame_index"] + 1) % 8,
        "quant": frame["quant"],
        "scale": frame["scale"],
    }


class QualityStateCorpusReplay(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.manifest_path = self.root / "filmscan3" / "1080p-16f" / "manifest.json"
        self.probe = self.root / "quality_state_probe"

    def replay(self, manifest, suite="1080p-16f"):
        self.manifest_path = self.root / "filmscan3" / suite / "manifest.json"
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(manifest).encode("utf-8")
        self.manifest_path.write_bytes(data)
        records = {f"filmscan3/{suite}/sample.cfhd": (80, ARTIFACT_SHA256),
                   f"filmscan3/{suite}/manifest.json": (len(data), hashlib.sha256(data).hexdigest())}
        return corpus.replay_manifest(self.root, "filmscan3", 6, suite, records, self.probe)

    def test_valid_suites_replay_with_ordered_probe_state(self):
        for suite, (count, width, height) in SUITES.items():
            with self.subTest(suite=suite):
                manifest = make_manifest(suite)
                states = [probe_state(frame) for frame in manifest["frames"]]
                with patch.object(corpus, "run_probe",
                                  side_effect=[json.dumps(state) for state in states]) as probe:
                    self.assertEqual(self.replay(manifest, suite), (count, (count - 1) // 4))

                expected_calls = []
                for index, frame in enumerate(manifest["frames"]):
                    previous_state = states[index - 1] if index else {"limiter": 0, "overbitrate": 0}
                    arguments = [6, width, height, index, previous_state["limiter"],
                                 frame["previous_sample_bytes"], previous_state["overbitrate"]]
                    expected_calls.append(call([str(self.probe), *map(str, arguments)]))
                self.assertEqual(probe.call_args_list, expected_calls)

    def test_malformed_manifest_shape_refused_before_probe(self):
        valid = make_manifest("1080p-16f")
        profiles = [
            None,
            [],
            {**valid["profile"], "quality_sdk_enum": 6.0},
            {**valid["profile"], "gop": True},
            {**valid["profile"], "precision": 10.0},
        ]
        manifests = [None, [], {**valid, "schema_version": True}, {**valid, "schema_version": 2}, {**valid, "frames": {}}, {**valid, "frames": "x" * 16},
                     {**valid, "frames": valid["frames"][:-1]}]
        manifests.extend({**valid, "profile": profile} for profile in profiles)
        artifact = valid["artifacts"][0]
        manifests.extend({**valid, "artifacts": artifacts} for artifacts in (
            {}, [None], [{**artifact, "byte_length": 80.0}], [{**artifact, "sha256": "b" * 64}],
        ))
        for index, manifest in enumerate(manifests):
            with self.subTest(case=index), patch.object(corpus, "run_probe") as probe:
                with self.assertRaises(ValueError):
                    self.replay(manifest)
                probe.assert_not_called()

    def assert_bad_frame_stops_replay(self, manifest, suite, valid_probe_outputs):
        with patch.object(corpus, "run_probe", side_effect=valid_probe_outputs) as probe:
            with self.assertRaises(ValueError):
                self.replay(manifest, suite)
            probe.assert_not_called()

    def test_entire_sequence_is_validated_before_first_probe(self):
        changes = [
            ("frame_order", 0),
            ("frame_order", True),
            ("frame_order", 1.0),
            ("frame_index", 0),
            ("frame_index", True),
            ("width", 1920.0),
            ("width", 3840),
            ("height", "1080"),
            ("height", 2160),
            ("previous_sample_bytes", True),
            ("previous_sample_bytes", -1),
            ("previous_sample_bytes", 2**31),
            ("fs_rate_limiter", 0.0),
            ("fs_rate_limiter", -1),
            ("quant", [1] * 35),
            ("scale", [True] * 36),
        ]
        for suite in ("1080p-16f", "sequence-120f"):
            valid = make_manifest(suite)
            frames = valid["frames"]
            probe_outputs = [json.dumps(probe_state(frame)) for frame in frames]
            for field, value in changes:
                with self.subTest(suite=suite, field=field, value=value):
                    last = {**frames[-1], field: value}
                    manifest = {**valid, "frames": [*frames[:-1], last]}
                    self.assert_bad_frame_stops_replay(manifest, suite, probe_outputs)

            for case, tail in (("non-object", [None]), ("transposed", [frames[-1], frames[-2]])):
                with self.subTest(suite=suite, case=case):
                    manifest = {**valid, "frames": frames[:-len(tail)] + tail}
                    self.assert_bad_frame_stops_replay(manifest, suite, probe_outputs)

    def test_singleton_and_missing_frame_order_rejected(self):
        for suite in ("1080p-16f", "sequence-120f", "3840x2160-1f", "7680x4320-1f"):
            for value in (None, True, 0.0, -1, 500):
                with self.subTest(suite=suite, value=value):
                    manifest = make_manifest(suite)
                    if value is None:
                        del manifest["frames"][-1]["frame_order"]
                    else:
                        manifest["frames"][-1]["frame_order"] = value
                    self.assert_bad_frame_stops_replay(manifest, suite, [])

    def test_manifest_must_be_exactly_named_and_bound_to_snapshot(self):
        manifest = make_manifest("1080p-16f")
        with patch.object(corpus, "run_probe", side_effect=[json.dumps(probe_state(frame)) for frame in manifest["frames"]]):
            self.replay(manifest)
        original = self.manifest_path.read_bytes()
        rel = "filmscan3/1080p-16f/manifest.json"
        records = {rel: (len(original), hashlib.sha256(original).hexdigest()),
                   "filmscan3/1080p-16f/sample.cfhd": (80, ARTIFACT_SHA256)}
        self.manifest_path.write_bytes(original + b" ")
        with patch.object(corpus, "run_probe", side_effect=[json.dumps(probe_state(frame)) for frame in manifest["frames"]]) as probe, self.assertRaises(ValueError):
            corpus.replay_manifest(self.root, "filmscan3", 6, "1080p-16f", records, self.probe)
        probe.assert_not_called()
        selection = [(p, n, s) for p, n in corpus.PROFILES.items() for s in corpus.PER_PROFILE_SUITES]
        selection += [(p, corpus.PROFILES[p], "sequence-120f") for p in ("filmscan2", "filmscan3")]
        index = {f"{p}/{s}/manifest.json": (1, "a" * 64) for p, _, s in selection}
        self.assertEqual(len(corpus.manifest_selection(index)), 20)
        del index[rel]
        index["alias/" + rel] = (1, "a" * 64)
        with self.assertRaises(ValueError):
            corpus.manifest_selection(index)

    def test_verified_manifest_is_parsed_from_the_checked_bytes(self):
        original = make_manifest("3840x2160-1f")
        data = json.dumps(original).encode()
        rel = "filmscan3/3840x2160-1f/manifest.json"
        target = self.root / rel
        target.parent.mkdir(parents=True)
        target.write_bytes(data)
        records = {rel: (len(data), hashlib.sha256(data).hexdigest())}
        real_read = corpus.verified.read_verified
        def changed_after_verified(*args):
            snapshot = real_read(*args)
            target.write_bytes(b'{}')
            return snapshot
        with patch.object(corpus.verified, "read_verified", side_effect=changed_after_verified):
            self.assertEqual(corpus.read_manifest(self.root, "filmscan3", "3840x2160-1f", records), original)

    def test_transfer_snapshot_is_hashed_and_parsed_once(self):
        rows = [f"safe/file{i}\t0\t{'a' * 64}" for i in range(1759)]
        rows.append(f"safe/file1759\t5970674259\t{'b' * 64}")
        data = ("\n".join(rows) + "\n").encode("ascii")
        # The synthetic index checks snapshot semantics, not the real corpus.
        with patch.object(corpus, "TRANSFER_SHA256", hashlib.sha256(data).hexdigest()), \
                patch.object(corpus.verified, "_read_snapshot", return_value=data) as read, \
                patch.object(corpus.verified, "MAX_ARTIFACT_BYTES", 5970674259):
            records, digest = corpus.read_transfer(self.root)
        self.assertEqual(len(records), 1760)
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        read.assert_called_once()

    def test_untrusted_artifact_name_is_not_returned_in_diagnostics(self):
        manifest = make_manifest("3840x2160-1f")
        manifest["artifacts"][0]["path"] = "SYNTHETIC_PRIVATE_VALUE"
        with patch.object(corpus, "run_probe") as probe, self.assertRaises(ValueError) as failure:
            self.replay(manifest, "3840x2160-1f")
        self.assertNotIn("SYNTHETIC_PRIVATE_VALUE", str(failure.exception))
        probe.assert_not_called()

    def test_probe_output_bounds_failures_and_privacy(self):
        command = [sys.executable, "-c", "import sys; sys.stdout.write('x'*70000)"]
        with self.assertRaisesRegex(ValueError, "probe"):
            corpus.run_probe(command)
        command = [sys.executable, "-c", "import sys; sys.stderr.write('SYNTHETIC_PRIVATE_VALUE'); sys.exit(7)"]
        with self.assertRaisesRegex(ValueError, "probe") as failure:
            corpus.run_probe(command)
        self.assertNotIn("SYNTHETIC_PRIVATE_VALUE", str(failure.exception))
        env = dict(os.environ, HYPERCINE_TEST_COMPILER="SYNTHETIC_PRIVATE_VALUE")
        run = subprocess.run([sys.executable, str(Path(corpus.__file__)), "--probe",
                              str(self.root / "SYNTHETIC_PRIVATE_VALUE"), "--corpus",
                              str(self.root / "SYNTHETIC_PRIVATE_VALUE")],
                             capture_output=True, text=True, env=env, timeout=15)
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn("SYNTHETIC_PRIVATE_VALUE", run.stdout + run.stderr)
        self.assertNotIn('"status": "PASS"', run.stdout)

    def test_probe_schema_refuses_malformed_state(self):
        manifest = make_manifest("1080p-16f")
        valid = probe_state(manifest["frames"][0])
        changes = [
            ("limiter", False),
            ("limiter", 0.0),
            ("limiter", -1),
            ("overbitrate", True),
            ("overbitrate", 1.0),
            ("overbitrate", -1),
            ("quant", valid["quant"][:-1]),
            ("quant", [True, *valid["quant"][1:]]),
            ("quant", [1.0, *valid["quant"][1:]]),
            ("scale", valid["scale"][:-1]),
            ("scale", [1.0, *valid["scale"][1:]]),
            ("scale", "1" * 36),
        ]
        responses = [None, [], {key: value for key, value in valid.items() if key != "overbitrate"}]
        responses.extend({**valid, field: value} for field, value in changes)
        tail = [json.dumps(probe_state(frame)) for frame in manifest["frames"][1:]]
        for index, response in enumerate(responses):
            with self.subTest(case=index):
                with patch.object(corpus, "run_probe",
                                  side_effect=[json.dumps(response), *tail]) as probe:
                    with self.assertRaisesRegex(ValueError, "probe"):
                        self.replay(manifest)
                    self.assertEqual(probe.call_count, 1)

    def test_well_formed_probe_mismatch_still_fails_replay(self):
        manifest = make_manifest("1080p-16f")
        valid = probe_state(manifest["frames"][0])
        changes = [
            ("limiter", (valid["limiter"] + 1) % 8),
            ("quant", [2, *valid["quant"][1:]]),
            ("scale", [2, *valid["scale"][1:]]),
        ]
        for field, value in changes:
            with self.subTest(field=field):
                result = dict(valid)
                result[field] = value
                with patch.object(corpus, "run_probe", return_value=json.dumps(result)) as probe:
                    with self.assertRaisesRegex(ValueError, "first mismatch"):
                        self.replay(manifest)
                    self.assertEqual(probe.call_count, 1)


class ProbeIdentity(unittest.TestCase):
    """The recorded probe digest must bind the bytes that produced the replay."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.probe = self.root / "quality_state_probe"

    def replay(self, selected, probe=None):
        with patch.object(corpus, "replay_manifest", side_effect=self.observed):
            return corpus.replay_corpus(self.root, selected, {}, probe or self.probe)

    def test_probe_identity_is_fixed_before_the_first_frame(self):
        self.probe.write_bytes(b"synthetic-probe-bytes")
        digest = hashlib.sha256(b"synthetic-probe-bytes").hexdigest()
        self.seen = []

        def observed(root, profile, enum_value, suite, records, probe):
            self.seen.append(corpus.probe_identity(probe))
            return 1, 0

        self.observed = observed
        selected = [("filmscan3", 6, "1080p-16f"), ("filmscan3", 6, "sequence-120f")]
        self.assertEqual(self.replay(selected), (2, {"filmscan3": 0}, digest))
        self.assertEqual(self.seen, [digest, digest])
        self.assertEqual(corpus.probe_identity(self.probe), digest)

    def test_missing_or_unreadable_probe_is_refused_before_any_frame(self):
        with patch.object(corpus, "replay_manifest") as replay:
            with self.assertRaisesRegex(ValueError, "probe"):
                corpus.replay_corpus(self.root, [("filmscan3", 6, "1080p-16f")], {},
                                     self.root / "missing-probe")
        replay.assert_not_called()
        self.probe.write_bytes(b"synthetic-probe-bytes")
        with patch.object(corpus.verified, "_hash_artifact",
                          side_effect=ValueError("unsafe")):
            with self.assertRaisesRegex(ValueError, "probe"):
                corpus.probe_identity(self.probe)

    def test_probe_swapped_during_replay_is_refused(self):
        self.probe.write_bytes(b"synthetic-probe-bytes")

        def replaced(root, profile, enum_value, suite, records, probe):
            self.probe.write_bytes(b"synthetic-probe-bytes!")
            return 1, 0

        self.observed = replaced
        with self.assertRaisesRegex(ValueError, "probe"):
            self.replay([("filmscan3", 6, "1080p-16f")])

    def test_swap_and_restore_between_the_two_checks_is_not_detected(self):
        self.probe.write_bytes(b"synthetic-probe-bytes")

        def swapped_and_restored(root, profile, enum_value, suite, records, probe):
            self.probe.write_bytes(b"synthetic-probe-bytes!")
            self.probe.write_bytes(b"synthetic-probe-bytes")
            return 1, 0

        self.observed = swapped_and_restored
        self.assertEqual(
            self.replay([("filmscan3", 6, "1080p-16f")]),
            (1, {}, hashlib.sha256(b"synthetic-probe-bytes").hexdigest()))

    def test_swap_control_depends_on_the_post_run_check(self):
        self.probe.write_bytes(b"synthetic-probe-bytes")

        def replaced(root, profile, enum_value, suite, records, probe):
            self.probe.write_bytes(b"synthetic-probe-bytes!")
            return 1, 0

        self.observed = replaced
        with patch.object(corpus, "require_unchanged_probe"):
            self.assertEqual(
                self.replay([("filmscan3", 6, "1080p-16f")])[2],
                hashlib.sha256(b"synthetic-probe-bytes").hexdigest())


if __name__ == "__main__":
    unittest.main()
