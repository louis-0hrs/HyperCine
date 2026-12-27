# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Every #161 decision-board hash equality must carry one domain literal.

No decoder, packet, GPU or private corpus is involved. The two recorded digests
belong to different byte domains (image-only and image plus 64 sentinel bytes);
the board must not present either digest, or the pair, without its own domain.
"""
import copy
import json
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[2]
BOARD_JSON = REPO / "docs" / "validation" / "rca161_board_2026-12-15.json"
BOARD_MD = REPO / "docs" / "validation" / "RCA161_DECISION_BOARD_2026-12-15.md"
WITNESS_DOC = REPO / "docs" / "validation" / "RCA159_BAND0_WITNESS.md"
WITNESS_REL = "docs/validation/RCA159_BAND0_WITNESS.md"

DOMAINS = (
    "image-only",
    "image + 64 × 0xCD",
)
DIGESTS = {
    "image-only": "c5e0e052be84a807a899d0501fa73f93bbe9d67e0f1c9e5cfdef97a3ffee54a0",
    "image + 64 × 0xCD": "12ed7b2b8d1b06d87fa693db6ac72474ece13632c2d8ffe6981a52f52e1480fd",
}
WITNESS_LINES = {
    "image-only": 117,
    "image + 64 × 0xCD": 118,
}
WITNESS_PHRASES = {
    "image-only": "image only",
    "image + 64 × 0xCD": "image + 64 sentinel bytes `0xCD`",
}
EXPECTED_IDS = (
    "modal_frame_sha256_image_only",
    "modal_frame_sha256_image_plus_64_0xCD",
)
DOMAIN_MD_ROW = re.compile(
    r"^\|\s*([A-Za-z0-9_]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$")
EVIDENCE = re.compile(r"([^:]+):([1-9][0-9]*)")


class DomainError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DomainError(message)


def _digests_in(text):
    return [domain for domain in DOMAINS if DIGESTS[domain] in text]


def validate_witness(text):
    lines = text.splitlines()
    for domain in DOMAINS:
        number = WITNESS_LINES[domain]
        require(number <= len(lines), "digest without domain: %s" % domain)
        line = lines[number - 1]
        require(DIGESTS[domain] in line, "digest without domain: %s" % domain)
        require(WITNESS_PHRASES[domain] in line,
                "digest without domain: %s" % domain)
        require(len(_digests_in(line)) == 1,
                "cross-domain equality: %s" % domain)
        for other in DOMAINS:
            if other != domain:
                require(WITNESS_PHRASES[other] not in line,
                        "cross-domain equality: %s" % domain)


def validate_rows(board, witness_text):
    rows = board.get("hash_domains")
    require(isinstance(rows, list), "domain row inventory")
    ids = []
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get("id"), str),
                "domain row inventory")
        ids.append(row["id"])
    require(len(set(ids)) == len(ids) and set(ids) == set(EXPECTED_IDS),
            "domain row inventory")
    witness_lines = witness_text.splitlines()
    for row in board.get("rows", []):
        if isinstance(row, dict) and any(
                isinstance(value, str) and _digests_in(value)
                for value in row.values()):
            validate_claim(row, witness_lines)
    for row in rows:
        validate_claim(row, witness_lines)
    return {row["id"]: row for row in rows}


def validate_claim(row, witness_lines):
    row_id = row.get("id", "<unnamed>")
    value = row.get("value")
    require(isinstance(value, str), "digest without domain: %s" % row_id)
    present = _digests_in(value)
    require(len(present) == 1, "cross-domain equality: %s" % row_id)
    digest_domain = present[0]
    require(value == DIGESTS[digest_domain],
            "cross-domain equality: %s" % row_id)
    domain = row.get("domain")
    if not isinstance(domain, str) or domain not in DOMAINS:
        raise DomainError("digest without domain: %s" % row_id)
    require(domain == digest_domain, "cross-domain equality: %s" % row_id)
    evidence = row.get("evidence")
    match = EVIDENCE.fullmatch(evidence) if isinstance(evidence, str) else None
    require(match is not None and match.group(1) == WITNESS_REL,
            "evidence source missing: %s" % evidence)
    require(int(match.group(2)) == WITNESS_LINES[digest_domain],
            "cross-domain equality: %s" % row_id)
    line = witness_lines[WITNESS_LINES[digest_domain] - 1]
    require(DIGESTS[digest_domain] in line
            and WITNESS_PHRASES[digest_domain] in line,
            "digest without domain: %s" % row_id)


def parse_markdown_rows(text):
    rows = {}
    for line in text.splitlines():
        match = DOMAIN_MD_ROW.match(line)
        if match is None or match.group(1) not in EXPECTED_IDS:
            continue
        row_id, value, domain, evidence = match.groups()
        require(row_id not in rows, "markdown/json mismatch")
        rows[row_id] = (value.strip(), domain.strip(), evidence.strip())
    return rows


def validate_markdown(rows, text):
    markdown = parse_markdown_rows(text)
    require(set(markdown) == set(EXPECTED_IDS) and len(markdown) == len(rows),
            "markdown/json mismatch")
    for row_id, row in rows.items():
        expected = (row.get("value"), row.get("domain"), row.get("evidence"))
        require(markdown[row_id] == expected, "markdown/json mismatch")


class DomainLiteralContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.board = json.loads(BOARD_JSON.read_text(encoding="utf-8"))
        cls.markdown = BOARD_MD.read_text(encoding="utf-8")
        cls.witness = WITNESS_DOC.read_text(encoding="utf-8")

    def board_copy(self):
        return copy.deepcopy(self.board)

    def rows_by_id(self, board):
        return {row["id"]: row for row in board["hash_domains"]}

    def test_rca161_domain_literals_contract(self):
        validate_witness(self.witness)
        rows = validate_rows(self.board, self.witness)
        validate_markdown(rows, self.markdown)
        self.assertEqual(len(rows), len(EXPECTED_IDS))
        self.assertEqual(rows["modal_frame_sha256_image_only"]["domain"],
                         "image-only")
        self.assertEqual(rows["modal_frame_sha256_image_plus_64_0xCD"]["domain"],
                         "image + 64 × 0xCD")

    def test_missing_domain_literal_is_rejected(self):
        board = self.board_copy()
        del self.rows_by_id(board)["modal_frame_sha256_image_only"]["domain"]
        with self.assertRaisesRegex(
                DomainError,
                "^digest without domain: modal_frame_sha256_image_only$"):
            validate_rows(board, self.witness)

    def test_image_only_digest_bound_to_sentinel_domain_is_rejected(self):
        board = self.board_copy()
        self.rows_by_id(board)["modal_frame_sha256_image_only"]["domain"] = \
            "image + 64 × 0xCD"
        with self.assertRaisesRegex(
                DomainError,
                "^cross-domain equality: modal_frame_sha256_image_only$"):
            validate_rows(board, self.witness)

    def test_row_with_both_digests_is_rejected(self):
        board = self.board_copy()
        self.rows_by_id(board)["modal_frame_sha256_image_only"]["value"] = (
            "%s == %s" % (DIGESTS["image-only"], DIGESTS["image + 64 × 0xCD"]))
        with self.assertRaisesRegex(
                DomainError,
                "^cross-domain equality: modal_frame_sha256_image_only$"):
            validate_rows(board, self.witness)

    def test_missing_domain_row_is_rejected(self):
        board = self.board_copy()
        board["hash_domains"] = [
            row for row in board["hash_domains"]
            if row["id"] != "modal_frame_sha256_image_plus_64_0xCD"]
        with self.assertRaisesRegex(DomainError, "^domain row inventory$"):
            validate_rows(board, self.witness)

    def test_digest_in_audit_row_without_domain_is_rejected(self):
        board = self.board_copy()
        board["rows"].append({
            "id": "extra_digest_claim",
            "value": DIGESTS["image-only"],
            "evidence": "docs/validation/RCA159_BAND0_WITNESS.md:117",
        })
        with self.assertRaisesRegex(
                DomainError,
                "^digest without domain: extra_digest_claim$"):
            validate_rows(board, self.witness)

    def test_witness_domain_removed_is_rejected(self):
        witness = self.witness.replace(
            "image only, 1920×1080, pitch 7680", "1920×1080, pitch 7680", 1)
        self.assertNotEqual(witness, self.witness)
        with self.assertRaisesRegex(
                DomainError, "^digest without domain: image-only$"):
            validate_witness(witness)

    def test_markdown_domain_mismatch_is_rejected(self):
        rows = {row["id"]: row for row in self.board["hash_domains"]}
        current = "| %s | %s | %s |" % (
            "modal_frame_sha256_image_only", DIGESTS["image-only"], "image-only")
        changed = self.markdown.replace(
            current, current.rsplit("|", 2)[0] + "| image + 64 × 0xCD |", 1)
        self.assertNotEqual(changed, self.markdown)
        with self.assertRaisesRegex(DomainError, "^markdown/json mismatch$"):
            validate_markdown(rows, changed)


if __name__ == "__main__":
    unittest.main()
