# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""The #161 decision board must stay bound to the recorded-ledger audit.

No decoder, packet, GPU or private corpus is involved. The board is a view of
``tests/rca160/verify_evidence.py::audit()``: every value is re-derived from
that audit, every evidence reference must resolve to a file and line, and
scratch-copy mutations must fail with the exact contract message.
"""
import copy
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[2]
BOARD_JSON = REPO / "docs" / "validation" / "rca161_board_2026-12-15.json"
BOARD_MD = REPO / "docs" / "validation" / "RCA161_DECISION_BOARD_2026-12-15.md"

# verify_evidence.py imports legacy_96 and all_channels_28 from its own directory.
sys.path.insert(0, str(REPO / "tests" / "rca160"))
_spec = importlib.util.spec_from_file_location(
    "rca160_verify_evidence", REPO / "tests" / "rca160" / "verify_evidence.py")
verify = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify)

REQUIRED_ROWS = (
    "calls",
    "status",
    "historical_verdict",
    "decoder_replayed",
    "raw_coefficient_differences_recomputed",
    "original_sdk_fixed",
)
CAPABILITIES = (
    "decoder_replayed",
    "raw_coefficient_differences_recomputed",
    "original_sdk_fixed",
)
EVIDENCE = re.compile(r"([^:]+):([1-9][0-9]*)")
MARKDOWN_ROW = re.compile(r"^\|\s*([a-z_]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$")


class BoardError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BoardError(message)


def _display(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def validate_rows(board, audited):
    rows = board.get("rows")
    require(isinstance(rows, list), "row inventory")
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get("id"), str),
                "row inventory")
    ids = [row["id"] for row in rows]
    require(len(set(ids)) == len(ids) and set(ids) == set(REQUIRED_ROWS),
            "row inventory")
    by_id = {row["id"]: row for row in rows}

    calls = by_id["calls"].get("value")
    require(calls == audited["calls"],
            "board calls %s != audited %s" % (calls, audited["calls"]))

    for name in ("status", "historical_verdict"):
        value = by_id[name].get("value")
        require(value == audited[name],
                "board %s %r != audited %r" % (name, value, audited[name]))

    for name in CAPABILITIES:
        value = by_id[name].get("value")
        require(value is False and audited[name] is False,
                "capability must stay false")
        require(value == audited[name],
                "board %s %r != audited %r" % (name, value, audited[name]))

    return by_id


def validate_evidence(rows, repo):
    repo = Path(repo)
    for row in rows.values():
        evidence = row.get("evidence")
        match = EVIDENCE.fullmatch(evidence) if isinstance(evidence, str) else None
        require(match is not None, "evidence source missing: %s" % evidence)
        relative, number = match.groups()
        path = repo / relative
        require(not Path(relative).is_absolute()
                and ".." not in Path(relative).parts and path.is_file(),
                "evidence source missing: %s" % evidence)
        count = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        require(1 <= int(number) <= count,
                "evidence source missing: %s" % evidence)


def parse_markdown_rows(text):
    rows = {}
    for line in text.splitlines():
        match = MARKDOWN_ROW.match(line)
        if match is None or match.group(1) == "id":
            continue
        row_id, value, evidence = match.groups()
        require(row_id not in rows, "markdown/json mismatch")
        rows[row_id] = (value, evidence)
    return rows


def validate_markdown(rows, text):
    markdown = parse_markdown_rows(text)
    require(set(markdown) == set(rows) and len(markdown) == len(rows),
            "markdown/json mismatch")
    for row_id, row in rows.items():
        expected = (_display(row.get("value")), row.get("evidence"))
        require(markdown[row_id] == expected, "markdown/json mismatch")


def validate(board=None, markdown=None, audited=None, repo=REPO):
    board = json.loads(BOARD_JSON.read_text(encoding="utf-8")) if board is None else board
    audited = verify.audit() if audited is None else audited
    rows = validate_rows(board, audited)
    validate_evidence(rows, repo)
    text = BOARD_MD.read_text(encoding="utf-8") if markdown is None else markdown
    validate_markdown(rows, text)
    return rows


class DecisionBoardContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audited = verify.audit()
        cls.board = json.loads(BOARD_JSON.read_text(encoding="utf-8"))
        cls.markdown = BOARD_MD.read_text(encoding="utf-8")

    def board_copy(self):
        return copy.deepcopy(self.board)

    def test_board_values_match_audit(self):
        rows = validate_rows(self.board, self.audited)
        self.assertEqual(rows["calls"]["value"], self.audited["calls"])
        self.assertEqual(rows["status"]["value"], self.audited["status"])
        self.assertEqual(rows["historical_verdict"]["value"],
                         self.audited["historical_verdict"])
        for name in CAPABILITIES:
            self.assertIs(rows[name]["value"], False)
            self.assertIs(self.audited[name], False)

    def test_every_row_has_verified_evidence_source(self):
        rows = {row["id"]: row for row in self.board["rows"]}
        validate_evidence(rows, REPO)

    def test_markdown_and_json_rows_agree(self):
        rows = {row["id"]: row for row in self.board["rows"]}
        validate_markdown(rows, self.markdown)

    def test_tampered_calls_is_rejected(self):
        board = self.board_copy()
        rows = {row["id"]: row for row in board["rows"]}
        board_calls = self.audited["calls"] + 1
        rows["calls"]["value"] = board_calls
        with self.assertRaisesRegex(
                BoardError,
                "^board calls %d != audited %d$" % (board_calls, self.audited["calls"])):
            validate_rows(board, self.audited)

    def test_decoder_replayed_true_is_rejected(self):
        board = self.board_copy()
        rows = {row["id"]: row for row in board["rows"]}
        rows["decoder_replayed"]["value"] = True
        with self.assertRaisesRegex(BoardError, "^capability must stay false$"):
            validate_rows(board, self.audited)

    def test_missing_row_is_rejected(self):
        board = self.board_copy()
        board["rows"] = [row for row in board["rows"] if row["id"] != "decoder_replayed"]
        with self.assertRaisesRegex(BoardError, "^row inventory$"):
            validate_rows(board, self.audited)

    def test_markdown_value_mismatch_is_rejected(self):
        rows = {row["id"]: row for row in self.board["rows"]}
        current = "| calls | %d |" % self.audited["calls"]
        changed = self.markdown.replace(
            current, "| calls | %d |" % (self.audited["calls"] + 1), 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(BoardError, "^markdown/json mismatch$"):
            validate_markdown(rows, changed)

    def test_missing_evidence_source_is_rejected(self):
        rows = copy.deepcopy({row["id"]: row for row in self.board["rows"]})
        missing = "docs/validation/missing-evidence-161.md:1"
        rows["status"]["evidence"] = missing
        with self.assertRaisesRegex(
                BoardError,
                "^evidence source missing: %s$" % re.escape(missing)):
            validate_evidence(rows, REPO)


if __name__ == "__main__":
    unittest.main()
