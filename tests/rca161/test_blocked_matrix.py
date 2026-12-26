# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""The #161 blocked matrix must not turn a missing corpus into a silent PASS.

No decoder, packet, GPU or private corpus is involved. With
``HYPERCINE_GOLDEN_DIR`` unset or empty the replay row is
``BLOCKED_MISSING_PRIVATE_CORPUS``; the three capabilities stay false; the
board carries the recorded arm rates as observed arm rates, not defect
frequencies, with no pooled significance and no private paths in the output.
"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import verify_board


class BlockedMatrixContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.board = json.loads(
            verify_board.BOARD_JSON.read_text(encoding="utf-8"))
        cls.markdown = verify_board.BOARD_MD.read_text(encoding="utf-8")

    def board_copy(self):
        return copy.deepcopy(self.board)

    def blocked(self, board):
        return board["blocked_matrix"]

    def arm_rows(self, board):
        return self.blocked(board)["arm_rates"]["rows"]

    def test_rca161_blocked_matrix_contract(self):
        state = verify_board.validate_board(self.board, self.markdown)
        self.assertEqual(state["status"], "BLOCKED_MISSING_PRIVATE_CORPUS")
        self.assertEqual(state["gate_120"],
                         "REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED")
        for name in verify_board.CAPABILITIES:
            self.assertIs(state["capabilities"][name], False)
        self.assertEqual(state["arm_rates"], {
            "windows_O": "4/120",
            "windows_B": "0/120",
            "windows_AP": "1/120",
            "linux_A": "25/120",
            "linux_B": "0/120",
            "linux_AP": "30/120",
        })

    def test_environment_never_turns_replay_into_pass(self):
        unset = verify_board.capabilities({})
        empty = verify_board.capabilities({"HYPERCINE_GOLDEN_DIR": ""})
        with tempfile.TemporaryDirectory() as directory:
            configured = verify_board.capabilities({
                "HYPERCINE_GOLDEN_DIR": directory,
                "RCA161_ALLOW_REPLAY": "1",
            })
        for state in (unset, empty, configured):
            self.assertEqual(state["status"],
                             "BLOCKED_MISSING_PRIVATE_CORPUS")
            for name in verify_board.CAPABILITIES:
                self.assertIs(state[name], False)
        self.assertIs(configured["private_corpus_configured"], True)
        self.assertIs(configured["replay_opt_in"], True)

    def test_cli_prints_blocked_status_without_private_path(self):
        script = HERE / "verify_board.py"
        env = dict(os.environ)
        env.pop("HYPERCINE_GOLDEN_DIR", None)
        env.pop("RCA161_ALLOW_REPLAY", None)
        first = subprocess.run(
            [sys.executable, "-B", str(script), "--capabilities"],
            capture_output=True, text=True, env=env,
            cwd=str(verify_board.REPO))
        self.assertEqual(first.returncode, 0, first.stderr)
        lines = first.stdout.splitlines()
        self.assertEqual(lines[0], "BLOCKED_MISSING_PRIVATE_CORPUS")
        for name in verify_board.CAPABILITIES:
            self.assertIn("%s=false" % name, lines)
        with tempfile.TemporaryDirectory() as directory:
            private = Path(directory) / "private-corpus-path-161"
            private.mkdir()
            env["HYPERCINE_GOLDEN_DIR"] = str(private)
            env["RCA161_ALLOW_REPLAY"] = "1"
            second = subprocess.run(
                [sys.executable, "-B", str(script), "--capabilities"],
                capture_output=True, text=True, env=env,
                cwd=str(verify_board.REPO))
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(second.stdout.splitlines()[0],
                             "BLOCKED_MISSING_PRIVATE_CORPUS")
            self.assertNotIn(str(private), second.stdout)
            self.assertNotIn(str(private), second.stderr)
            self.assertNotIn("private-corpus-path-161", second.stdout)

    def test_gate_120_resolved_in_board_copy_is_rejected(self):
        board = self.board_copy()
        self.blocked(board)["gate_120"]["status"] = "RESOLVED"
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^gate 120 must stay unresolved$"):
            verify_board.validate_board(board, self.markdown)

    def test_replay_pass_status_is_rejected(self):
        board = self.board_copy()
        self.blocked(board)["replay"]["status"] = "PASS"
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^replay must stay blocked$"):
            verify_board.validate_board(board, self.markdown)

    def test_capability_true_is_rejected(self):
        board = self.board_copy()
        self.blocked(board)["replay"]["capabilities"][
            "decoder_replayed"] = True
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^capability must stay false: decoder_replayed$"):
            verify_board.validate_board(board, self.markdown)

    def test_changed_arm_rate_is_rejected(self):
        board = self.board_copy()
        row = next(row for row in self.arm_rows(board)
                   if row["id"] == "linux_A")
        row["divergent"] = 26
        row["rate"] = "26/120"
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^arm rate mismatch: linux_A$"):
            verify_board.validate_board(board, self.markdown)

    def test_missing_arm_rate_row_is_rejected(self):
        board = self.board_copy()
        rows = self.arm_rows(board)
        rows[:] = [row for row in rows if row["id"] != "windows_AP"]
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^arm rate inventory$"):
            verify_board.validate_board(board, self.markdown)

    def test_pooled_significance_claim_is_rejected(self):
        board = self.board_copy()
        self.blocked(board)["arm_rates"]["meaning"] = (
            "defect frequencies with pooled significance")
        with self.assertRaisesRegex(
                verify_board.BlockedError,
                "^arm rates are not defect frequencies; "
                "no pooled significance$"):
            verify_board.validate_board(board, self.markdown)

    def test_pooled_claim_key_is_rejected(self):
        board = self.board_copy()
        self.arm_rows(board)[0]["p_value"] = 0.122
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^arm rate inventory$"):
            verify_board.validate_board(board, self.markdown)

    def test_arm_rate_evidence_mismatch_is_rejected(self):
        board = self.board_copy()
        row = next(row for row in self.arm_rows(board)
                   if row["id"] == "windows_B")
        row["evidence"] = "docs/validation/README.md:1"
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^arm rate evidence: windows_B$"):
            verify_board.validate_board(board, self.markdown)

    def test_private_path_in_board_copy_is_rejected(self):
        board = self.board_copy()
        private_path = os.sep.join(("C:", "private", "corpus"))
        self.blocked(board)["replay"]["reason"] = (
            "private corpus at %s" % private_path)
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^private path in board$"):
            verify_board.validate_board(board, self.markdown)

    def test_markdown_arm_rate_mismatch_is_rejected(self):
        changed = self.markdown.replace(
            "| linux | A | 25 | 120 | 25/120 |",
            "| linux | A | 25 | 120 | 26/120 |", 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^markdown/json mismatch$"):
            verify_board.validate_board(self.board, changed)

    def test_markdown_replay_status_pass_is_rejected(self):
        changed = self.markdown.replace(
            "| private_corpus_replay | BLOCKED_MISSING_PRIVATE_CORPUS |",
            "| private_corpus_replay | PASS |", 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^markdown/json mismatch$"):
            verify_board.validate_board(self.board, changed)

    def test_markdown_pooled_significance_claim_is_rejected(self):
        changed = self.markdown.replace(
            "Observed arm rates, not defect frequencies; "
            "no pooled significance.",
            "Observed defect frequencies; pooled significance supported.", 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(
                verify_board.BlockedError, "^markdown/json mismatch$"):
            verify_board.validate_board(self.board, changed)


if __name__ == "__main__":
    unittest.main()
