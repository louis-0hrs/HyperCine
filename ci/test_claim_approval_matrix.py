#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Docs contract for the #111 S6 claim/approval interpretation matrix.

`docs/validation/CLAIM_APPROVAL_MATRIX_111.json` is the machine-readable
matrix and `docs/validation/CLAIM_APPROVAL_MATRIX_111.md` is its rendered
table. The matrix is a synthetic text review; the only thing it claims is
that its own rows are internally consistent and point at files that exist.

This contract checks that claim instead of trusting it: JSON shape, required
fields, unique ids, allowed answers, approval flags, counts, Markdown/JSON
parity and the stable cross references (the AGENTS.md section 13 heading and
cited repository paths). Every rule is proven by an in-memory mutation; the
current repository files are never edited to obtain a control.

Recorded source hashes are checked for shape and for the existence of each
named file. Their content is a baseline pin, not a live assertion, so an
unrelated AGENTS.md edit does not turn into a red CTest here.

Run standalone:     python3 ci/test_claim_approval_matrix.py
Under unittest:     python3 -m unittest ci.test_claim_approval_matrix
Both also pass under `python3 -O`; no refusal depends on an `assert`.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JSON_PATH = os.path.join(ROOT, "docs", "validation", "CLAIM_APPROVAL_MATRIX_111.json")
MD_PATH = os.path.join(ROOT, "docs", "validation", "CLAIM_APPROVAL_MATRIX_111.md")
AGENTS_PATH = os.path.join(ROOT, "AGENTS.md")

EXPECTED_ANSWERS = ("claim", "continue", "coordinate", "blocked", "owner_approval")
APPROVAL_BY_ANSWER = {
    "claim": False,
    "continue": False,
    "coordinate": False,
    "blocked": False,
    "owner_approval": True,
}
REQUIRED_TOP = (
    "copyright",
    "license",
    "tracking_issue",
    "slice",
    "title",
    "created",
    "baseline_commit",
    "baseline_tree",
    "s3_head",
    "base_main",
    "source_sha256",
    "evidence_label",
    "native_execution",
    "scope_note",
    "answers",
    "rows",
    "counts",
    "not_claimed",
)
REQUIRED_ROW = (
    "id",
    "scenario",
    "situation",
    "answer",
    "approval_required",
    "next_step",
    "basis",
    "wrong_answer",
    "evidence",
    "native_execution",
)
EXPECTED_EVIDENCE_LABEL = "text_review"
EXPECTED_NATIVE_EXECUTION = "NOT_RUN"

HASH_RE = re.compile(r"^[0-9a-f]{64}$")
PATH_RE = re.compile(r"^[A-Za-z0-9_.+/-]+\.(?:md|py|json|ya?ml|txt)$")
SECTION_13 = re.compile(r"^## 13\.", re.M)

ALL_RULES = {
    "required-fields",
    "unique-ids",
    "answer-set",
    "allowed-answer",
    "approval-consistency",
    "row-labels",
    "counts",
    "md-json-parity",
    "cross-reference",
    "source-hash-format",
}


@dataclasses.dataclass(frozen=True)
class Finding:
    rule: str
    detail: str


def approval_label(value: object) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return str(value)


def parse_json(text: str) -> tuple[object | None, list[Finding]]:
    try:
        return json.loads(text), []
    except (TypeError, ValueError) as exc:
        return None, [Finding("json-parse", str(exc)[:200])]


def parse_md_rows(text: str) -> tuple[list[list[str]], list[str]]:
    """Parse the five-column Matrix table in the Markdown companion."""
    rows: list[list[str]] = []
    problems: list[str] = []
    in_matrix = False
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("## "):
            in_matrix = stripped == "## Matrix"
            continue
        if not in_matrix or not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 5:
            problems.append(f"markdown line {number}: expected 5 cells, got {len(cells)}")
            continue
        if cells[0].lower() == "id":
            continue
        if all(set(cell) <= set("-: ") for cell in cells):
            continue
        rows.append(cells)
    return rows, problems


def valid_relative_path(value: str) -> bool:
    return (
        bool(value)
        and not value.startswith("/")
        and ".." not in value.split("/")
        and "\\" not in value
    )


def check(
    doc: object,
    md_text: str,
    agents_text: str,
    root: str = ROOT,
) -> list[Finding]:
    findings: list[Finding] = []

    def add(rule: str, detail: str) -> None:
        findings.append(Finding(rule, detail))

    if not isinstance(doc, dict):
        add("required-fields", "matrix JSON must be an object")
        return findings

    for key in REQUIRED_TOP:
        if key not in doc:
            add("required-fields", f"missing top-level field {key!r}")

    rows = doc.get("rows")
    if not isinstance(rows, list) or not rows:
        add("required-fields", "'rows' must be a non-empty list")
        rows = []

    declared = doc.get("answers")
    allowed: set[str] = set()
    if not isinstance(declared, list) or not declared or not all(
        isinstance(item, str) for item in declared
    ):
        add("answer-set", "'answers' must be a non-empty list of strings")
    else:
        allowed = set(declared)
        if len(allowed) != len(declared):
            add("answer-set", "'answers' contains duplicates")
        if allowed != set(EXPECTED_ANSWERS):
            add(
                "answer-set",
                f"'answers' is {sorted(allowed)}, expected {sorted(EXPECTED_ANSWERS)}",
            )

    if doc.get("evidence_label") != EXPECTED_EVIDENCE_LABEL:
        add(
            "row-labels",
            f"evidence_label is {doc.get('evidence_label')!r}, "
            f"expected {EXPECTED_EVIDENCE_LABEL!r}",
        )
    if doc.get("native_execution") != EXPECTED_NATIVE_EXECUTION:
        add(
            "row-labels",
            f"native_execution is {doc.get('native_execution')!r}, "
            f"expected {EXPECTED_NATIVE_EXECUTION!r}",
        )

    seen_ids: set[str] = set()
    rowdicts = [row for row in rows if isinstance(row, dict)]
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            add("required-fields", f"row {index} is not an object")
            continue
        for key in REQUIRED_ROW:
            if key not in row:
                add("required-fields", f"row {index} is missing field {key!r}")

        row_id = row.get("id")
        label = row_id if isinstance(row_id, str) and row_id else f"#{index}"
        if not isinstance(row_id, str) or not row_id.strip():
            add("required-fields", f"row {index} has no usable id")
        else:
            if row_id in seen_ids:
                add("unique-ids", f"duplicate row id {row_id!r}")
            seen_ids.add(row_id)

        answer = row.get("answer")
        if not isinstance(answer, str) or answer not in allowed:
            add(
                "allowed-answer",
                f"row {label} answer {answer!r} is not in {sorted(allowed)}",
            )

        approval = row.get("approval_required")
        if not isinstance(approval, bool):
            add(
                "approval-consistency",
                f"row {label} approval_required is not a boolean",
            )
        elif isinstance(answer, str) and answer in APPROVAL_BY_ANSWER:
            if approval != APPROVAL_BY_ANSWER[answer]:
                add(
                    "approval-consistency",
                    f"row {label} answer {answer!r} has approval_required {approval}",
                )

        if row.get("evidence") != doc.get("evidence_label"):
            add(
                "row-labels",
                f"row {label} evidence {row.get('evidence')!r} != "
                f"matrix evidence_label {doc.get('evidence_label')!r}",
            )
        if row.get("native_execution") != doc.get("native_execution"):
            add(
                "row-labels",
                f"row {label} native_execution {row.get('native_execution')!r} != "
                f"matrix native_execution {doc.get('native_execution')!r}",
            )

    computed: dict[str, int] = {"rows": len(rows)}
    for answer in EXPECTED_ANSWERS:
        computed[answer] = sum(1 for row in rowdicts if row.get("answer") == answer)
    computed["approval_required_true"] = sum(
        1 for row in rowdicts if row.get("approval_required") is True
    )
    computed["evidence_text_review"] = sum(
        1 for row in rowdicts if row.get("evidence") == EXPECTED_EVIDENCE_LABEL
    )
    computed["native_execution_not_run"] = sum(
        1 for row in rowdicts if row.get("native_execution") == EXPECTED_NATIVE_EXECUTION
    )
    counts = doc.get("counts")
    if not isinstance(counts, dict):
        add("counts", "'counts' must be an object")
    else:
        if set(counts) != set(computed):
            add(
                "counts",
                f"counts keys are {sorted(counts)}, expected {sorted(computed)}",
            )
        for key, value in sorted(computed.items()):
            if counts.get(key) != value:
                add(
                    "counts",
                    f"counts[{key!r}] is {counts.get(key)!r}, computed {value}",
                )

    md_rows, md_problems = parse_md_rows(md_text)
    for problem in md_problems:
        add("md-json-parity", problem)
    # R8 is scoped to ordinary workers. Its yes/no answer by itself cannot
    # distinguish them from the designated integration maintainer.
    worker_scope = "Merge into protected main by a worker without standing integration approval"
    json_scope = [row.get("scenario") for row in rowdicts if row.get("id") == "R8"]
    md_scope = [cells[1].replace("`", "") for cells in md_rows if cells[0] == "R8"]
    if json_scope != [worker_scope] or md_scope != [worker_scope]:
        add("md-json-parity", "R8 must name the worker without standing integration approval")
    expected_rows = [
        (
            row.get("id"),
            row.get("answer"),
            approval_label(row.get("approval_required")),
        )
        for row in rows
        if isinstance(row, dict)
    ]
    actual_rows = [
        (cells[0], cells[2], cells[3].lower()) for cells in md_rows
    ]
    if len(expected_rows) != len(actual_rows):
        add(
            "md-json-parity",
            f"JSON has {len(expected_rows)} rows, Markdown table has {len(actual_rows)}",
        )
    for position, (want, got) in enumerate(
        zip(expected_rows, actual_rows), start=1
    ):
        if want != got:
            add(
                "md-json-parity",
                f"row {position}: JSON {want!r} != Markdown {got!r}",
            )

    sources = doc.get("source_sha256")
    if not isinstance(sources, dict) or not sources:
        add("cross-reference", "'source_sha256' must be a non-empty object")
    else:
        for relative, digest in sources.items():
            if not isinstance(relative, str) or not valid_relative_path(relative):
                add("cross-reference", f"source path {relative!r} is not repo-relative")
            elif not os.path.isfile(os.path.join(root, relative)):
                add("cross-reference", f"source path {relative!r} does not exist")
            if not isinstance(digest, str) or not HASH_RE.match(digest):
                add(
                    "source-hash-format",
                    f"source_sha256[{relative!r}] is not a 64-hex digest",
                )

    corpus = md_text + "\n" + json.dumps(doc, ensure_ascii=False)
    cited: set[str] = set()
    for token in re.findall(r"`([^`\n]+)`", corpus):
        token = token.strip()
        if not PATH_RE.match(token) or not valid_relative_path(token):
            continue
        if token in cited:
            continue
        cited.add(token)
        if not os.path.isfile(os.path.join(root, token)):
            add("cross-reference", f"cited path {token!r} does not exist")

    if not SECTION_13.search(agents_text):
        add("cross-reference", "AGENTS.md no longer has a '## 13.' heading")

    return findings


def load(path: str) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


BASE_JSON = load(JSON_PATH)
BASE_DOC, _ = parse_json(BASE_JSON)
BASE_MD = load(MD_PATH)
BASE_AGENTS = load(AGENTS_PATH)


def rules(doc: object, md_text: str = BASE_MD, agents_text: str = BASE_AGENTS,
          root: str = ROOT) -> set[str]:
    return {finding.rule for finding in check(doc, md_text, agents_text, root)}


def mutations() -> list[tuple[str, object, str, str]]:
    """One in-memory mutation per rule; the repository files stay untouched."""
    cases: list[tuple[str, object, str, str]] = []

    def doc_mutation(rule: str, mutate) -> None:
        doc = copy.deepcopy(BASE_DOC)
        mutate(doc)
        cases.append((rule, doc, BASE_MD, BASE_AGENTS))

    def md_mutation(rule: str, mutate) -> None:
        cases.append((rule, copy.deepcopy(BASE_DOC), mutate(BASE_MD), BASE_AGENTS))

    doc_mutation("required-fields", lambda doc: doc.pop("title"))
    doc_mutation(
        "unique-ids",
        lambda doc: doc["rows"][1].__setitem__("id", doc["rows"][0]["id"]),
    )
    doc_mutation(
        "answer-set", lambda doc: doc["answers"].append("approve")
    )
    doc_mutation(
        "allowed-answer",
        lambda doc: doc["rows"][0].__setitem__("answer", "approve"),
    )
    doc_mutation(
        "approval-consistency",
        lambda doc: doc["rows"][0].__setitem__("approval_required", True),
    )
    doc_mutation(
        "row-labels",
        lambda doc: doc["rows"][0].__setitem__("evidence", "measured"),
    )
    doc_mutation(
        "counts",
        lambda doc: doc["counts"].__setitem__(
            "claim", doc["counts"]["claim"] + 1
        ),
    )
    md_mutation(
        "md-json-parity",
        lambda md: md.replace("| claim | no |", "| continue | no |", 1),
    )
    md_mutation(
        "md-json-parity",
        lambda md: md.replace("worker without standing integration approval",
                              "worker with standing integration approval", 1),
    )
    doc_mutation(
        "md-json-parity",
        lambda doc: doc["rows"][7].__setitem__(
            "scenario", "Merge into protected main by any worker"
        ),
    )
    doc_mutation(
        "cross-reference",
        lambda doc: doc["source_sha256"].__setitem__(
            "docs/validation/DOES_NOT_EXIST_111.json", "0" * 64
        ),
    )
    doc_mutation(
        "source-hash-format",
        lambda doc: doc["source_sha256"].__setitem__("AGENTS.md", "not-a-digest"),
    )
    return cases


class CurrentMatrix(unittest.TestCase):
    def test_the_current_matrix_satisfies_its_own_contract(self) -> None:
        found = [f"{finding.rule}: {finding.detail}"
                 for finding in check(BASE_DOC, BASE_MD, BASE_AGENTS)]
        self.assertEqual([], found)

    def test_the_markdown_table_has_the_twelve_intended_rows(self) -> None:
        rows, problems = parse_md_rows(BASE_MD)
        self.assertEqual([], problems)
        self.assertEqual(12, len(rows))
        self.assertEqual("R1", rows[0][0])
        self.assertEqual("R12", rows[-1][0])

    def test_invalid_json_is_reported(self) -> None:
        doc, findings = parse_json(BASE_JSON.rstrip()[:-1])
        self.assertIsNone(doc)
        self.assertIn("json-parse", {finding.rule for finding in findings})

    def test_missing_source_file_is_reported(self) -> None:
        mutated = BASE_MD.replace(
            "`docs/validation/CLAIM_APPROVAL_MATRIX_111.json`",
            "`docs/validation/CLAIM_APPROVAL_MATRIX_111.json` plus "
            "`docs/validation/NOT_THERE_111.md`",
            1,
        )
        self.assertIn("cross-reference", rules(BASE_DOC, mutated))

    def test_missing_agents_section_is_reported(self) -> None:
        mutated = re.sub(r"^## 13\.", "## 13 ", BASE_AGENTS, count=1, flags=re.M)
        self.assertIn("cross-reference", rules(BASE_DOC, BASE_MD, mutated))

    def test_every_rule_is_proven_by_its_own_mutation(self) -> None:
        caught: set[str] = set()
        for rule, doc, md_text, agents_text in mutations():
            found = rules(doc, md_text, agents_text)
            self.assertIn(
                rule,
                found,
                f"{rule} did not fire; got {sorted(found)}",
            )
            caught |= found
        self.assertEqual(ALL_RULES, caught)


if __name__ == "__main__":
    unittest.main()
