#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""The #542 scalar-oracle derivation contract must stay derived and fail closed.

These tests do not decode anything. They pin the signed-narrowing/wrap
derivation of the five reported independent scalar-oracle deviations, so a
loosened source anchor, a changed synthetic vector or a stale record shows up
as a red test instead of a re-asserted claim.
"""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/issue542_scalar_oracle_derivation.py"
spec = importlib.util.spec_from_file_location("issue542_scalar_oracle_derivation", TOOL)
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)

FILES = (contract.SOURCE_CPP, contract.VECTORS_HEADER, contract.RECORD_FILE)
REPORTED = {
    (1, 327): -7164,
    (2, 27): 2048,
    (2, 91): 2048,
    (2, 155): 2048,
    (2, 219): 2048,
}


def copy_tree(destination):
    for relative in FILES:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    return destination


def write_lf(path, text):
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def read_lf(path):
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read().replace("\r\n", "\n")


class CommittedRecordTests(unittest.TestCase):
    def test_committed_records_validate(self):
        record = contract.validate()
        self.assertEqual(record["issue"], 542)
        self.assertEqual(record["schema"], contract.SCHEMA)
        self.assertEqual(record["model"]["derived_equal"], 896)

    def test_model_reproduces_and_explains_the_counts(self):
        model = contract.validate()["model"]
        self.assertEqual(model["cases"], [
            {"case": 0, "width": 16, "height": 4, "samples": 256,
             "derived_equal": 256, "derived_differing": 0,
             "independent_equal": 256, "independent_differing": 0},
            {"case": 1, "width": 24, "height": 4, "samples": 384,
             "derived_equal": 384, "derived_differing": 0,
             "independent_equal": 383, "independent_differing": 1},
            {"case": 2, "width": 16, "height": 4, "samples": 256,
             "derived_equal": 256, "derived_differing": 0,
             "independent_equal": 252, "independent_differing": 4},
        ])
        self.assertEqual(model["samples"], 896)
        self.assertEqual(model["derived_equal"], 896)
        self.assertEqual(model["independent_equal"], 891)
        self.assertEqual(model["independent_differing"], 5)

    def test_five_reported_deviations_are_the_wrap_step(self):
        deviations = contract.validate()["deviations"]
        self.assertEqual(len(deviations), 5)
        cells = {(item["case"], item["index"]): item for item in deviations}
        self.assertEqual(set(cells), set(REPORTED))
        for key, independent in REPORTED.items():
            item = cells[key]
            self.assertEqual(item["independent"], independent)
            self.assertEqual(item["difference"], 4096)
            self.assertEqual(item["wrapped_shift"], -4096)
            self.assertEqual(item["wide_shift"], 4096)
            self.assertEqual(item["branch"], "wrap_tail")
            self.assertEqual(item["lane"], "odd")
            self.assertGreater(item["horizontal_x"], item["post"])
            self.assertEqual(item["expected"], item["steps"][-1]["value"])
        self.assertEqual(cells[(1, 327)]["expected"], -11260)
        self.assertEqual(cells[(1, 327)]["wrapped_plus4"], -32766)
        self.assertEqual(cells[(1, 327)]["wide_plus4"], 32770)
        self.assertEqual(cells[(1, 327)]["low"], -8186)
        for index in (27, 91, 155, 219):
            item = cells[(2, index)]
            self.assertEqual(item["expected"], -2048)
            self.assertEqual(item["wrapped_plus4"], -32765)
            self.assertEqual(item["wide_plus4"], 32771)
            self.assertEqual(item["low"], -32768)
            self.assertEqual(item["high"], 32767)

    def test_source_anchors_bound_the_wrap_and_saturate_branches(self):
        record = contract.validate()
        vertical = record["vertical"]
        horizontal = record["horizontal"]
        self.assertFalse(vertical["contains_wrap"])
        self.assertLess(vertical["source_y_line"], vertical["bottom_branch_line"])
        self.assertLess(vertical["bottom_branch_line"], vertical["bottom_taps_line"])
        self.assertLess(vertical["interior_odd_line"], vertical["store_even_line"])
        self.assertLess(horizontal["post_line"], horizontal["saturate_branch_line"])
        self.assertLess(horizontal["left_store_line"], horizontal["last_branch_line"])
        self.assertLess(horizontal["saturate_out_odd_line"], horizontal["wrap_branch_line"])
        self.assertLess(horizontal["wrap_even_line"], horizontal["wrap_out_odd_line"])
        self.assertLess(record["compose"]["vertical_lh_line"],
                        record["compose"]["horizontal_line"])
        self.assertLess(record["compose"]["horizontal_line"],
                        record["compose"]["padding_even_line"])

    def test_direct_model_matches_the_parsed_header(self):
        vectors = contract.parse_vectors(read_lf(ROOT / contract.VECTORS_HEADER))
        self.assertEqual(len(vectors), 3)
        for case in vectors:
            _strips, derived = contract.derive_case(
                case["inputs"], case["width"], case["height"])
            self.assertEqual(derived, case["expected"])

    def test_wide_rounding_odd_tail_is_the_reported_model(self):
        vectors = contract.parse_vectors(read_lf(ROOT / contract.VECTORS_HEADER))
        for case_index, case in enumerate(vectors):
            _strips, independent = contract.derive_case(
                case["inputs"], case["width"], case["height"], wide_tail_odd=True)
            diffs = {(case_index, index): value for index, value in
                     enumerate(independent) if value != case["expected"][index]}
            reported = {k: v for k, v in REPORTED.items() if k[0] == case_index}
            self.assertEqual(diffs, reported)

    def test_raw_inputs_are_not_the_expected_output(self):
        vectors = contract.parse_vectors(read_lf(ROOT / contract.VECTORS_HEADER))
        for case in vectors:
            self.assertNotEqual(case["expected"], case["inputs"][0])


class RecordRefusalTests(unittest.TestCase):
    def test_reference_tree_path_is_refused_in_the_documentation_record(self):
        text = read_lf(ROOT / contract.RECORD_FILE)
        with self.assertRaisesRegex(contract.ContractError, "frozen reference-tree path"):
            contract.check_documentation_text(text + "\n`upstream/Codec/spatial.c`\n")

    def test_reference_tree_path_is_refused_in_the_machine_record(self):
        mutated = copy.deepcopy(contract.validate())
        mutated["sources"][contract.SOURCE_CPP]["path"] = "upstream/Codec/spatial.c"
        with self.assertRaisesRegex(contract.ContractError, "frozen reference-tree path"):
            contract.check_machine_record(mutated)

    def test_unsanitized_host_path_is_refused_in_the_documentation_record(self):
        text = read_lf(ROOT / contract.RECORD_FILE)
        hostile = "C:" + chr(92) + "Users" + chr(92) + "example" + chr(92) + "out"
        with self.assertRaisesRegex(contract.ContractError, "unsanitized host path"):
            contract.check_documentation_text(text + "\n" + hostile + "\n")

    def test_required_marker_is_enforced(self):
        text = read_lf(ROOT / contract.RECORD_FILE)
        with self.assertRaisesRegex(contract.ContractError, "missing required marker"):
            contract.check_documentation_text(text.replace("signed-narrowing/wrap", "wrap"))


class ScratchDriftTests(unittest.TestCase):
    def test_scratch_copy_validates_without_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = copy_tree(Path(directory))
            record = contract.validate(tree)
            self.assertEqual(record["model"]["independent_differing"], 5)

    def test_changed_expected_sample_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = copy_tree(Path(directory))
            path = tree / contract.VECTORS_HEADER
            text = read_lf(path)
            self.assertEqual(text.count("-11260"), 1)
            write_lf(path, text.replace("-11260", "-11259"))
            with self.assertRaisesRegex(contract.ContractError, "synthetic vector"):
                contract.validate(tree)

    def test_dropped_wrap_anchor_in_source_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = copy_tree(Path(directory))
            path = tree / contract.SOURCE_CPP
            text = read_lf(path)
            anchor = "e = floor_shift(wrap(std::int32_t(wrap(low[x-1]-low[x+1]))+4), 3);"
            self.assertEqual(text.count(anchor), 1)
            write_lf(path, text.replace(
                anchor, "e = floor_shift(std::int32_t(wrap(low[x-1]-low[x+1]))+4, 3);"))
            with self.assertRaisesRegex(contract.ContractError, "horizontal-stage"):
                contract.validate(tree)

    def test_dropped_vertical_endpoint_anchor_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = copy_tree(Path(directory))
            path = tree / contract.SOURCE_CPP
            text = read_lf(path)
            anchor = "const auto source_y = original_ll_endpoint && y+1 == low.height ? y-1 : y;"
            self.assertEqual(text.count(anchor), 1)
            write_lf(path, text.replace(anchor, "const auto source_y = y;"))
            with self.assertRaisesRegex(contract.ContractError, "vertical-stage"):
                contract.validate(tree)

    def test_wrap_in_vertical_stage_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = copy_tree(Path(directory))
            path = tree / contract.SOURCE_CPP
            text = read_lf(path)
            anchor = "even[x] = saturate(floor_shift(e+h, 1));"
            self.assertEqual(text.count(anchor), 1)
            write_lf(path, text.replace(anchor, "even[x] = wrap(floor_shift(e+h, 1));"))
            with self.assertRaisesRegex(contract.ContractError, "vertical-stage"):
                contract.validate(tree)

    def test_reference_path_in_scratch_record_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = copy_tree(Path(directory))
            path = tree / contract.RECORD_FILE
            write_lf(path, read_lf(path) + "\n`upstream/Codec/spatial.c`\n")
            with self.assertRaisesRegex(contract.ContractError, "frozen reference-tree path"):
                contract.validate(tree)


class SubprocessTests(unittest.TestCase):
    def run_tool(self, *arguments):
        return subprocess.run(
            [sys.executable, "-B", str(TOOL), *arguments],
            capture_output=True, text=True, timeout=120)

    def test_check_command_reports_contract_valid(self):
        result = self.run_tool("--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "CONTRACT_VALID")
        self.assertEqual(payload["model"]["samples"], 896)
        self.assertEqual(payload["model"]["derived_equal"], 896)
        self.assertEqual(payload["model"]["independent_differing"], 5)
        self.assertEqual(len(payload["deviations"]), 5)

    def test_optimized_check_has_the_same_verdict(self):
        result = subprocess.run(
            [sys.executable, "-B", "-O", str(TOOL), "--check"],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "CONTRACT_VALID")

    def test_self_test_proves_every_mutation_refused(self):
        result = self.run_tool("--self-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("control accepted", result.stdout)
        self.assertIn("ISSUE542-SELFTEST: PASS (18 cases", result.stdout)


if __name__ == "__main__":
    unittest.main()
