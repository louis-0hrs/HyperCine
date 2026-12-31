#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""The #195 S4 band-0 producer relation contract must stay derived and fail closed.

These tests do not decode anything. They pin the source-level relation the
wrapper task graph admits on this tree, so a loosened guard shows up as a red
test instead of a stale handoff.
"""
from copy import deepcopy
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/rca195_band0_relation_contract.py"
CLI = [sys.executable, "-B"] + ["-O"] * sys.flags.optimize + [str(TOOL)]
spec = importlib.util.spec_from_file_location("rca195_band0_relation_contract", TOOL)
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)


def copy_tree(destination):
    for relative in contract.SOURCE_FILES + (contract.RECORD_FILE,):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    return destination


def write_lf(path, text):
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


class CommittedRecordTests(unittest.TestCase):
    def test_committed_records_validate(self):
        record = contract.validate()
        self.assertEqual(record["issue"], 195)
        self.assertEqual(record["slice"], "S4")
        self.assertEqual(record["schema"], contract.SCHEMA)

    def test_plane_key_bounds_are_derived_from_source(self):
        record = contract.validate()
        self.assertEqual(record["plane_key"], {
            "max_channel": 2, "max_band": 3, "transform": 0,
            "levels": [2, 4, 5], "lowpass_level": 2, "lowpass_band": 0})

    def test_plane_space_exhausts_the_derived_relation(self):
        record = contract.validate()
        space = record["plane_space"]
        self.assertEqual(space["examined"], 560)
        self.assertEqual(space["admitted"], 54)
        self.assertEqual(space["refused"], 506)
        self.assertTrue(all(space["examples"].values()))

    def test_band0_is_admitted_only_at_the_relation_bounds(self):
        bounds = contract.validate()["plane_key"]
        self.assertTrue(contract.plane_key_admitted(bounds, (0, 0, 5, 0, 0)))
        self.assertTrue(contract.plane_key_admitted(bounds, (2, 0, 4, 1, 0)))
        self.assertTrue(contract.plane_key_admitted(bounds, (2, 0, 2, 1, 0)))
        self.assertFalse(contract.plane_key_admitted(bounds, (3, 0, 5, 0, 0)))
        self.assertFalse(contract.plane_key_admitted(bounds, (0, 1, 5, 0, 0)))
        self.assertTrue(contract.plane_key_admitted(bounds, (0, 0, 4, 0, 1)))
        self.assertFalse(contract.plane_key_admitted(bounds, (0, 0, 2, 0, 1)))
        self.assertFalse(contract.plane_key_admitted(bounds, (0, 0, 6, 0, 0)))

    def test_producer_relation_and_joint_admission_models(self):
        record = contract.validate()
        relation = record["producer_relation"]
        self.assertEqual(relation["cases"], 9)
        self.assertEqual(relation["accepted"], 3)
        self.assertEqual(relation["rejected"], 6)
        joint = record["joint_admission"]
        self.assertEqual(joint["admitted"], 1)
        self.assertEqual(joint["refused"], 11)
        self.assertEqual(len(set(joint["refused_fields"])), 11)
        self.assertIn("same_bytes_different_owner", joint["refused_fields"])

    def test_only_the_shared_storage_with_matching_length_is_admitted(self):
        owned = bytes(bytearray(b"plane"))
        other = bytes(bytearray(b"plane"))
        self.assertEqual(owned, other)
        self.assertIsNot(owned, other)
        state = dict(generation=4, published_generation=4, version=1, stopped=False,
                     error=False, data=owned, bytes=5, owned_bytes=owned)
        self.assertTrue(contract.admitted_input_model(state))
        for change in (dict(data=other), dict(owned_bytes=other), dict(bytes=4), dict(bytes=6)):
            with self.subTest(change=change):
                self.assertFalse(contract.admitted_input_model(dict(state, **change)))

    def test_source_region_lines_match_the_documented_anchors(self):
        record = contract.validate()
        self.assertEqual(record["validate"]["signature_line"], 40)
        self.assertEqual(record["validate"]["producer_lookup_line"], 65)
        self.assertEqual(record["validate"]["missing_producer_line"], 67)
        self.assertEqual(record["validate"]["successor_line"], 68)
        self.assertEqual(record["producer_binding"]["validated_line"], 91)
        self.assertEqual(record["producer_binding"]["build_line"], 96)
        self.assertEqual(record["input_slots"], {"input_published": 382, "input": 387})
        self.assertEqual(record["publish_plane"]["key_line"], 254)
        self.assertEqual(record["input_plane"]["source_line"], 296)
        self.assertEqual(record["admitted_input"]["signature_line"], 351)
        self.assertEqual(record["admitted_input"]["joint_admission_line"], 371)
        self.assertEqual(record["publish_plane"]["signature_line"], 245)
        self.assertEqual(record["publish_plane"]["key_guard_line"], 258)
        self.assertEqual(record["input_plane"]["identity_line"], 299)
        self.assertEqual(record["task_key"]["equality_line"], 49)


class RecordRefusalTests(unittest.TestCase):
    def test_reference_tree_path_is_refused_in_the_documentation_record(self):
        text = (ROOT / contract.RECORD_FILE).read_text(encoding="utf-8")
        with self.assertRaisesRegex(contract.ContractError, "frozen reference-tree path"):
            contract.check_documentation_text(text + "\n`upstream/Codec/decoder.c`\n")

    def test_reference_tree_path_is_refused_in_the_machine_record(self):
        mutated = deepcopy(contract.validate())
        mutated["sources"][contract.SOURCE_CPP]["path"] = "upstream/Codec/decoder.c"
        with self.assertRaisesRegex(contract.ContractError, "frozen reference-tree path"):
            contract.check_machine_record(mutated)

    def test_unsanitized_host_path_is_refused_in_the_documentation_record(self):
        text = (ROOT / contract.RECORD_FILE).read_text(encoding="utf-8")
        hostile = "C:" + chr(92) + "Users" + chr(92) + "example" + chr(92) + "out"
        with self.assertRaisesRegex(contract.ContractError, "unsanitized host path"):
            contract.check_documentation_text(text + "\n" + hostile + "\n")

    def test_current_source_rows_must_match_each_derived_hash_and_line_count(self):
        record = contract.derive()
        text = (ROOT / contract.RECORD_FILE).read_text(encoding="utf-8")
        for path, source in record["sources"].items():
            for value in (source["sha256"], "| %d |" % source["lines"]):
                with self.subTest(source=path, value=value):
                    self.assertIn(value, text)
                    stale = text.replace(value, "0", 1)
                    # A second receipt outside the current section cannot repair it.
                    historical = text.split("## Source anchors")[1].split("## ")[0]
                    with self.assertRaisesRegex(contract.ContractError, "source receipt"):
                        contract.check_documentation_text(stale + "\n## History\n" + historical,
                                                          record)

    def test_enumerated_totals_must_describe_the_model(self):
        record = contract.derive()
        text = (ROOT / contract.RECORD_FILE).read_text(encoding="utf-8")
        for token in ("560 examined", "54 admitted", "506\nrefused", "9 cases",
                      "3 accepted", "6\nrejected", "1 admitted state", "11 refused"):
            with self.subTest(token=token):
                self.assertIn(token, text)
                with self.assertRaisesRegex(contract.ContractError, "enumeration receipt"):
                    contract.check_documentation_text(text.replace(token, "0", 1), record)

    def test_required_marker_is_enforced(self):
        text = (ROOT / contract.RECORD_FILE).read_text(encoding="utf-8")
        with self.assertRaisesRegex(contract.ContractError, "missing required marker"):
            contract.check_documentation_text(text.replace("publish_plane", "publish_gate"))


class ScratchDriftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rca195-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = copy_tree(Path(self.temp.name))

    def test_each_guard_mutation_is_rejected_for_its_rule(self):
        mutations = (
            (contract.SOURCE_CPP,
             "if (producer == tasks.end()) return GraphError::InvalidGraph;",
             "if (producer == tasks.end()) return GraphError::None;",
             "producer-existence"),
            (contract.SOURCE_CPP,
             "if (!(source.published_generation == generation_)) return view;",
             "if (false) return view;",
             "joint-admission"),
            (contract.SOURCE_CPP,
             "if (key.channel > 2 || key.band > 3 || key.transform != 0 ||",
             "if (key.channel > 3 || key.band > 3 || key.transform != 0 ||",
             "plane-key"),
            (contract.SOURCE_CPP,
             "if (check_signed_plane(claimed, true, key.level == 4 || key.level == 2) != PlaneStatus::Ok)\n        return false;",
             "if (false) return false;",
             "plane-publication"),
            (contract.SOURCE_CPP,
             "if (source.task.key.channel != expected.channel || source.task.key.band != expected.band ||",
             "if (source.task.key.channel != expected.channel ||",
             "typed-plane"),
            (contract.SOURCE_H,
             "frame == b.frame && band == b.band;", "frame == b.frame;",
             "producer-relation"),
            (contract.RECORD_FILE,
             "publish_plane", "publish_gate", "missing required marker"),
        )
        for relative, old, new, rule in mutations:
            with self.subTest(rule=rule):
                copy_tree(self.root)
                path = self.root / relative
                text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
                self.assertIn(old, text)
                write_lf(path, text.replace(old, new))
                with self.assertRaisesRegex(contract.ContractError, rule):
                    contract.validate(self.root)

    def test_lookup_and_operands_fail_before_receipt_validation(self):
        path = self.root / contract.SOURCE_CPP
        text = path.read_text(encoding="utf-8")
        changes = (
            ("std::find_if(tasks.", "std::find_if_not(tasks.", "producer-existence"),
            ("std::find_if(nodes_.", "std::find_if_not(nodes_.", "producer-binding"),
            ("nodes_[i].sources.push_back", "nodes_[0].sources.push_back", "producer-binding"),
            ("const TaskKey& key = target.task.key;", "const TaskKey key{};", "plane-key"),
            ("const Node& source = nodes_[nodes_[node].sources[input]];",
             "const Node& source = nodes_[nodes_[node].sources[0]];", "typed-plane"),
        )
        for before, after, rule in changes:
            with self.subTest(before=before):
                self.assertIn(before, text)
                write_lf(path, text.replace(before, after, 1))
                with self.assertRaisesRegex(contract.ContractError, rule):
                    contract.derive(self.root)

    def test_line_movement_preserves_structure_but_requires_a_fresh_receipt(self):
        path = self.root / contract.SOURCE_CPP
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        marker = "// Admission control (T1)."
        self.assertEqual(text.count(marker), 1)
        write_lf(path, text.replace(marker, "// extra note\n" + marker, 1))
        record = contract.derive(self.root)
        self.assertEqual(record["validate"]["signature_line"], 41)
        self.assertEqual(record["publish_plane"]["key_guard_line"], 259)
        with self.assertRaisesRegex(contract.ContractError, "source receipt"):
            contract.validate(self.root)
        doc = self.root / contract.RECORD_FILE
        old = contract.derive(ROOT)["sources"][contract.SOURCE_CPP]
        current = record["sources"][contract.SOURCE_CPP]
        replaced = doc.read_text(encoding="utf-8").replace(old["sha256"], current["sha256"])
        write_lf(doc, replaced.replace("| %d |" % old["lines"], "| %d |" % current["lines"]))
        self.assertEqual(contract.validate(self.root)["sources"], record["sources"])


class SelfTestTests(unittest.TestCase):
    def test_every_mutation_is_refused_for_its_stated_reason(self):
        result = subprocess.run(CLI + ["--self-test"],
                                capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("control accepted", result.stdout)
        self.assertIn("RCA195-SELFTEST: PASS (39 cases refused for their stated reason)",
                      result.stdout)
        self.assertNotIn("WRONG-REASON", result.stdout)
        self.assertNotIn("SURVIVED", result.stdout)

    def test_cli_fails_closed_on_source_drift(self):
        with tempfile.TemporaryDirectory(prefix="rca195-cli-") as directory:
            root = copy_tree(Path(directory))
            path = root / contract.SOURCE_CPP
            text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
            self.assertEqual(text.count("if (key.channel > 2"), 1)
            write_lf(path, text.replace("if (key.channel > 2", "if (key.channel > 3", 1))
            result = subprocess.run(
                CLI + ["--root", str(root)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("plane-key", result.stderr)


if __name__ == "__main__":
    unittest.main()
