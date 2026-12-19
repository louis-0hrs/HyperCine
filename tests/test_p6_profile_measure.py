# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Disposable corpus and report ownership controls for profile measurement."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "p6_profile_measure.py"
sys.path.insert(0, str(ROOT / "tools"))
import p6_output_paths as paths


class P6ProfileReportSafety(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.corpus = self.root / "corpus"
        self.corpus.mkdir()
        self.index = self.corpus / "TRANSFER_SHA256.tsv"
        self.index.write_bytes(b"")
        self.sentinel = self.corpus / "retained.bin"
        self.sentinel.write_bytes(b"retained corpus evidence")
        self.probe = self.root / "unused-probe"
        self.report = self.root / "report.json"

    def command(self, report):
        return ([sys.executable] + (["-O"] if sys.flags.optimize else []) +
                [str(TOOL), "--corpus", str(self.corpus), "--probe", str(self.probe),
                 "--report", str(report)])

    def invoke(self, report):
        return subprocess.run(self.command(report), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=30)

    def assert_corpus_untouched(self, expected_index=b""):
        self.assertEqual(self.index.read_bytes(), expected_index)
        self.assertEqual(self.sentinel.read_bytes(), b"retained corpus evidence")

    def symlink(self, link, target, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("symlink creation unavailable: " + type(exc).__name__)

    def test_new_external_report_is_complete(self):
        completed = self.invoke(self.report)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode(errors="replace"))
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(report["inventory"]["entries"], 0)
        self.assertEqual(len(report["profiles"]), 6)
        self.assert_corpus_untouched()

    def test_existing_index_and_nested_corpus_destination_refused(self):
        nested = self.corpus / "nested"
        nested.mkdir()
        for report in (self.index, nested / "new.json"):
            with self.subTest(report=report.name):
                self.assertNotEqual(self.invoke(report).returncode, 0)
                self.assert_corpus_untouched()
        self.assertFalse((nested / "new.json").exists())

    def test_corpus_directory_alias_is_refused(self):
        alias = self.root / "corpus-alias"
        self.symlink(alias, self.corpus, directory=True)
        report = alias / "new.json"
        self.assertNotEqual(self.invoke(report).returncode, 0)
        self.assertFalse(report.exists())
        self.assert_corpus_untouched()

    def test_existing_external_file_is_never_replaced(self):
        self.report.write_bytes(b"previous report")
        self.assertNotEqual(self.invoke(self.report).returncode, 0)
        self.assertEqual(self.report.read_bytes(), b"previous report")
        self.assert_corpus_untouched()

    def test_destination_symlink_and_dangling_symlink_are_refused(self):
        target = self.root / "target.bin"
        target.write_bytes(b"previous external evidence")
        for destination in (target, self.root / "missing-target"):
            link = self.root / ("link-" + destination.name)
            self.symlink(link, destination)
            with self.subTest(target=destination.name):
                self.assertNotEqual(self.invoke(link).returncode, 0)
                self.assertTrue(link.is_symlink())
                self.assertEqual(target.read_bytes(), b"previous external evidence")
                if destination != target:
                    self.assertFalse(destination.exists())
        self.assert_corpus_untouched()

    def test_simultaneous_writers_publish_exactly_one_report(self):
        children = [subprocess.Popen(self.command(self.report), stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE) for _ in range(2)]
        try:
            for child in children:
                child.communicate(timeout=30)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
        self.assertEqual(sum(child.returncode == 0 for child in children), 1)
        self.assertEqual(len(json.loads(self.report.read_text(encoding="utf-8"))["profiles"]), 6)
        self.assert_corpus_untouched()

    def test_failed_measurement_does_not_publish(self):
        self.index.write_bytes(b"invalid index\n")
        self.assertNotEqual(self.invoke(self.report).returncode, 0)
        self.assertFalse(self.report.exists())
        self.assert_corpus_untouched(b"invalid index\n")

    def test_partial_staging_write_failure_does_not_publish(self):
        spec = importlib.util.spec_from_file_location("p6_profile_measure_tested", TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        def failed_write(directory, name, data):
            with directory.file(name, create=True) as stream:
                stream.write(data[:8])
            raise OSError("synthetic write failure")

        argv = [str(TOOL), "--corpus", str(self.corpus), "--probe", str(self.probe),
                "--report", str(self.report)]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(paths.Directory, "write", side_effect=failed_write, autospec=True) as write, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(module.main(), 1)
        write.assert_called_once()
        self.assertFalse(self.report.exists())
        self.assert_corpus_untouched()


class P6ProfileSnapshotBinding(unittest.TestCase):
    """The measured tables come from the bytes the inventory pinned.

    Reading the path again after the check is a different object: a producer that
    replaces the index, a manifest or a packet between verification and use would
    reach the comparison while the report claims the pinned bytes. Each control
    names the single weakening it defends against.
    """

    MANIFEST = "low/1080p-16f/manifest.json"
    PACKET = "low/1080p-16f/frames/low-sequence-1920x1080/frame_0000/sdk.cfhd"

    def load(self):
        spec = importlib.util.spec_from_file_location("p6_profile_measure_binding", TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def corpus(self, packet=b"packet bytes"):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        for name, data in ((self.PACKET, packet),
                           (self.MANIFEST, json.dumps({"frames": [
                               {"frame_index": 0, "pattern": "low",
                                "width": 1920, "height": 1080}]}).encode("utf-8"))):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        index = []
        for name in (self.MANIFEST, self.PACKET):
            data = (root / name).read_bytes()
            index.append("%s\t%d\t%s" % (name, len(data), hashlib.sha256(data).hexdigest()))
        (root / "TRANSFER_SHA256.tsv").write_bytes(("\n".join(index) + "\n").encode("ascii"))
        return root

    def test_index_digest_covers_the_parsed_bytes(self):
        """The digest is taken from the bytes that are interpreted, once."""
        module = self.load()
        root = self.corpus()
        index = root / "TRANSFER_SHA256.tsv"
        original = index.read_bytes()
        real = module.verified._read_snapshot

        def racing(root_path, name, maximum, exact=None):
            data = real(root_path, name, maximum, exact=exact)
            if name == module.INDEX_NAME:
                index.write_bytes(b"")
            return data

        with mock.patch.object(module.verified, "_read_snapshot", side_effect=racing):
            digest, records = module.pinned_index(root)
        self.assertEqual(digest, hashlib.sha256(original).hexdigest())
        self.assertEqual(sorted(records), sorted([self.MANIFEST, self.PACKET]))

    def test_index_over_its_budget_is_refused(self):
        """A well-formed index larger than the budget is refused unparsed."""
        module = self.load()
        root = self.corpus()
        line = "f%06d.cfhd\t4\t%s\n"
        lines, size = [], 0
        while size <= module.verified.MAX_INDEX_BYTES:
            record = line % (len(lines), "a" * 64)
            lines.append(record)
            size += len(record)
        (root / "TRANSFER_SHA256.tsv").write_text("".join(lines), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "length"):
            module.pinned_index(root)

    def test_manifest_is_read_only_through_its_pin(self):
        module = self.load()
        root = self.corpus()
        _, records = module.pinned_index(root)
        manifest = root / self.MANIFEST
        replacement = manifest.read_bytes().replace(b'"frames"', b'"Frames"')
        self.assertEqual(len(replacement), len(manifest.read_bytes()))
        manifest.write_bytes(replacement)
        with self.assertRaisesRegex(ValueError, "SHA"):
            module.pinned_manifest(root, self.MANIFEST, records)

    def test_unindexed_manifest_is_refused(self):
        module = self.load()
        root = self.corpus()
        _, records = module.pinned_index(root)
        records.pop(self.MANIFEST)
        with self.assertRaisesRegex(ValueError, "unindexed"):
            module.pinned_manifest(root, self.MANIFEST, records)

    def test_packet_is_read_under_its_pinned_length(self):
        module = self.load()
        root = self.corpus()
        _, records = module.pinned_index(root)
        with mock.patch.object(module.verified, "read_verified", return_value=b"") as read:
            module.pinned_packet(root, self.PACKET, records)
        read.assert_called_once_with(root, self.PACKET, records,
                                     module.verified.MAX_PACKET_BYTES)

    def test_packet_with_a_replaced_digest_is_refused(self):
        module = self.load()
        root = self.corpus()
        _, records = module.pinned_index(root)
        packet = root / self.PACKET
        replacement = b"PACKET bytes"
        self.assertEqual(len(replacement), len(packet.read_bytes()))
        packet.write_bytes(replacement)
        with self.assertRaisesRegex(ValueError, "SHA"):
            module.pinned_packet(root, self.PACKET, records)

    def test_measure_reports_the_digest_of_the_parsed_index(self):
        """The replacement lands after the index was consumed, before the report."""
        module = self.load()
        root = self.corpus()
        index = root / "TRANSFER_SHA256.tsv"
        original = index.read_bytes()
        real = module.pinned_index

        def racing(root_path):
            digest, records = real(root_path)
            index.write_bytes(b"")
            return digest, records

        state = {"quant": [0] * 36, "scale": [0] * 36,
                 "limiter": 0, "overbitrate": 0}
        arguments = types.SimpleNamespace(geometry="1080p-16f", probe=Path("unused-probe"))
        output = io.StringIO()
        with mock.patch.object(module, "pinned_index", side_effect=racing), \
                mock.patch.object(module, "probe", return_value=state), \
                contextlib.redirect_stdout(output):
            module.measure(arguments, root, None)
        text = output.getvalue()
        report = json.loads(text[text.index("{"):])
        self.assertEqual(report["inventory"]["index_sha256"],
                         hashlib.sha256(original).hexdigest())
        self.assertEqual(report["inventory"]["entries"], 2)
        self.assertEqual(report["profiles"]["low"]["frames"][0]["sdk_bytes"],
                         len(b"packet bytes"))


if __name__ == "__main__":
    unittest.main()
