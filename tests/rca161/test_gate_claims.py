# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""The #161 decision board must record gate boundaries, never a passed gate.

No decoder, packet, GPU or private corpus is involved. The board carries
#120 = REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED, #195 = DESIGN_ONLY,
#187 as a separate merged track and #2/#13/#16 as open promotion gates;
forbidden claim tokens never appear, and #157-#160 stay separate lanes with
their own plans. Scratch-copy mutations must fail with the exact message.
"""
import copy
import json
import os
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import verify_board

EXPECTED_ISSUES = {
    120: "REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED",
    195: "DESIGN_ONLY",
    187: "SEPARATE_MERGED",
    2: "OPEN",
    13: "OPEN",
    16: "OPEN",
}
EXPECTED_LANES = {
    157: "issue 157 comment 7735941725",
    158: "issue 158 comment 7735729241",
    159: "issue 159 comment 7677997467",
    160: "issue 160 comment 7678101047",
}


class GateClaimsContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.board = json.loads(
            verify_board.BOARD_JSON.read_text(encoding="utf-8"))
        cls.markdown = verify_board.BOARD_MD.read_text(encoding="utf-8")

    def board_copy(self):
        return copy.deepcopy(self.board)

    def issues(self, board):
        return board["gate_claims"]["issues"]

    def issue_row(self, board, issue):
        return next(row for row in self.issues(board)
                    if row["issue"] == issue)

    def lanes(self, board):
        return board["gate_claims"]["lanes"]

    def test_rca161_gate_claims_contract(self):
        claims = verify_board.validate_gate_claims(self.board, self.markdown)
        self.assertEqual(claims["issues"], EXPECTED_ISSUES)
        self.assertEqual(claims["lanes"], EXPECTED_LANES)
        state = verify_board.validate_board(self.board, self.markdown)
        self.assertEqual(state["gate_claims"], claims)
        self.assertEqual(state["gate_120"], EXPECTED_ISSUES[120])

    def test_gate_120_resolved_in_board_copy_is_rejected(self):
        board = self.board_copy()
        self.issue_row(board, 120)["status"] = "#120 RESOLVED"
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^gate 120 must stay unresolved$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_release_gate_green_claim_is_rejected(self):
        board = self.board_copy()
        self.issue_row(board, 2)["status"] = "release gate green"
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^forbidden gate claim: gate green$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_release_ready_claim_is_rejected(self):
        board = self.board_copy()
        self.issue_row(board, 16)["status"] = "release ready"
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^forbidden gate claim: release ready$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_markdown_gate_120_resolved_is_rejected(self):
        changed = self.markdown.replace(
            "| #120 | reference gate | "
            "REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED |",
            "| #120 | reference gate | #120 RESOLVED |", 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^gate 120 must stay unresolved$"):
            verify_board.validate_gate_claims(self.board, changed)

    def test_markdown_release_gate_green_claim_is_rejected(self):
        changed = self.markdown.replace(
            "| #2 | promotion gate | OPEN |",
            "| #2 | promotion gate | release gate green |", 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^forbidden gate claim: gate green$"):
            verify_board.validate_gate_claims(self.board, changed)

    def test_design_only_195_marked_resolved_is_rejected(self):
        board = self.board_copy()
        self.issue_row(board, 195)["status"] = "RESOLVED"
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^gate claim status mismatch: 195$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_separate_merged_187_marked_open_is_rejected(self):
        board = self.board_copy()
        self.issue_row(board, 187)["status"] = "OPEN"
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^gate claim status mismatch: 187$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_open_promotion_gate_2_marked_closed_is_rejected(self):
        board = self.board_copy()
        self.issue_row(board, 2)["status"] = "CLOSED"
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^gate claim status mismatch: 2$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_missing_gate_claim_row_is_rejected(self):
        board = self.board_copy()
        rows = self.issues(board)
        rows[:] = [row for row in rows if row["issue"] != 13]
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^gate claim inventory$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_duplicate_gate_claim_row_is_rejected(self):
        board = self.board_copy()
        rows = self.issues(board)
        rows.append(copy.deepcopy(rows[0]))
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^gate claim inventory$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_missing_separate_lane_is_rejected(self):
        board = self.board_copy()
        rows = self.lanes(board)
        rows[:] = [row for row in rows if row["issue"] != 160]
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^separate lane inventory$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_changed_lane_plan_is_rejected(self):
        board = self.board_copy()
        lane = next(row for row in self.lanes(board) if row["issue"] == 159)
        lane["plan"] = "issue 159 comment 7677997400"
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^separate lane plan: 159$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_markdown_gate_claim_mismatch_is_rejected(self):
        changed = self.markdown.replace(
            "| #13 | promotion gate | OPEN |",
            "| #13 | promotion gate | CLOSED |", 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^gate claims markdown/json mismatch$"):
            verify_board.validate_gate_claims(self.board, changed)

    def test_missing_gate_claim_evidence_source_is_rejected(self):
        board = self.board_copy()
        self.issue_row(board, 120)["evidence"] = (
            "docs/validation/missing-gate-claim-161.md:1")
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^gate claim evidence: 120$"):
            verify_board.validate_gate_claims(board, self.markdown)

    def test_private_path_in_gate_claim_is_rejected(self):
        board = self.board_copy()
        private_path = os.sep.join(("C:", "private", "corpus"))
        self.issue_row(board, 195)["evidence"] = (
            "issue 161 body %s" % private_path)
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^private path in board$"):
            verify_board.validate_gate_claims(board, self.markdown)


if __name__ == "__main__":
    unittest.main()
