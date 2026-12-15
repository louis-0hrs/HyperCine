#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Corpus-free checks for the issue #36 manifest stage schema and ledger.

The exporter writes stage F1 for --tier f1 and stage F2 for --tier f2. The
schema previously pinned stage to the single value F1, so an F2 manifest could
not validate. These checks pin both admitted stages and the documentation
cross-references. They read no private corpus and make no native decode claim.
"""
from pathlib import Path
import json
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "tests" / "reference_formats" / "manifest.schema.json"
MATRIX = ROOT / "docs" / "REFERENCE_CINEFORM_FORMAT_MATRIX.md"
F1 = ROOT / "docs" / "REFERENCE_CINEFORM_FORMAT_F1.md"
F2 = ROOT / "docs" / "REFERENCE_CINEFORM_FORMAT_F2.md"
LEDGER = ROOT / "docs" / "validation" / "FORMAT_CORPUS_LEDGER_20261215.md"


def load_schema():
    return json.loads(SCHEMA.read_text(encoding="utf-8"))


class ManifestStageSchemaTests(unittest.TestCase):
    def test_stage_admits_exactly_f1_and_f2(self):
        stage = load_schema()["properties"]["stage"]
        self.assertNotIn("const", stage)
        self.assertEqual(stage.get("enum"), ["F1", "F2"])

    def test_stage_accepts_f1_and_f2_and_rejects_others(self):
        allowed = load_schema()["properties"]["stage"]["enum"]
        for value in ("F1", "F2"):
            with self.subTest(value=value):
                self.assertIn(value, allowed)
        for value in ("F3", "f1", "f2", "", None):
            with self.subTest(value=value):
                self.assertNotIn(value, allowed)

    def test_schema_documentation_names_both_stages(self):
        schema = load_schema()
        text = schema.get("title", "") + " " + schema.get("description", "")
        self.assertIn("F1", text)
        self.assertIn("F2", text)


class QualifiedUseLedgerTests(unittest.TestCase):
    def test_matrix_no_longer_claims_f1_1080p_is_owed(self):
        text = MATRIX.read_text(encoding="utf-8")
        self.assertNotIn("F1 still owes", text)
        self.assertIn("1920×1080", text)

    def test_documents_link_the_ledger(self):
        for path in (MATRIX, F1, F2):
            with self.subTest(path=path.name):
                self.assertIn("FORMAT_CORPUS_LEDGER_20261215.md",
                              path.read_text(encoding="utf-8"))

    def test_ledger_names_only_relative_ids_and_the_variable(self):
        text = LEDGER.read_text(encoding="utf-8")
        self.assertIn("HYPERCINE_GOLDEN_DIR", text)
        self.assertIsNone(re.search(r"[A-Za-z]:[\\/]", text))
        self.assertNotIn("\\\\", text)
        for relative_id in ("format-f1/128", "format-f1/1080p-RGB_444",
                            "format-f1/1080p-RGBA_4444", "format-f1/1080p-BAYER",
                            "format-f2/2160p/RGB_444", "format-f2/2160p/RGBA_4444",
                            "format-f2/2160p/BAYER"):
            with self.subTest(relative_id=relative_id):
                self.assertIn(relative_id, text)

    def test_ledger_keeps_exclusions_and_open_f2_status(self):
        text = LEDGER.read_text(encoding="utf-8")
        for excluded in ("YUVA_4444", "BYR5", "BYR2", "b48r", "WP13", "W13A",
                         "yuyv", "F2_CORPUS_NOT_LOCATED"):
            with self.subTest(excluded=excluded):
                self.assertIn(excluded, text)
        self.assertIn("1,145,792,576", text)
        self.assertIn("5,970,674,259", text)


if __name__ == "__main__":
    unittest.main()
