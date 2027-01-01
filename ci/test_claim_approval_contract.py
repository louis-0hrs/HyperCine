#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Docs contract for the #111 claim/approval boundary.

AGENTS.md section 13 requires an `IN_PROGRESS` claim for an unclaimed READY
issue without a maintainer approval request, and keeps separate owner
approval for merges into another owned branch, releases, force-push and
history rewrites. #111 was opened because agents read the claim rule as an
approval request although the landing wording already said the opposite, so
the sentence is checked instead of trusted.

Each rule below is proven by one in-memory mutation: the unmodified file is
clean, the mutation named for a rule makes that rule fire. The current text
is therefore never edited to obtain a control.

Run standalone:     python3 ci/test_claim_approval_contract.py
Under unittest:     python3 -m unittest ci.test_claim_approval_contract
Both also pass under `python3 -O`; no refusal depends on an `assert`.
"""

from __future__ import annotations

import dataclasses
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "AGENTS.md")

SECTION = re.compile(r"^## 13\.", re.M)
NEXT_SECTION = re.compile(r"^## ", re.M)
RETAINED = re.compile(
    r"^-\s+\*\*Retained approval boundary:\*\*(.*?)(?=^-\s|\Z)", re.M | re.S
)
SENTENCE = re.compile(r"(?<=[.;:])\s+")
APPROVAL = re.compile(r"\bapprov(?:al|e|ed|es|ing)\b", re.I)
CLAIM = re.compile(r"\bclaim\w*\b", re.I)
OWNER = re.compile(r"\b(?:maintainer|owner)\b", re.I)
SUPPLICANT = re.compile(r"\b(?:request|ask|wait|seek)\w*\b", re.I)
NEGATION = re.compile(r"\b(?:not|never|no|neither|without)\b", re.I)
# "Do not claim without approval" forbids the claim, not the request.
CLAIM_BARRIER = re.compile(
    r"\b(?:not|never)\s+claim\b.*?\b(?:without|until|before)\b", re.I
)

# The sentences that make the boundary load-bearing. Each entry is one rule
# named by this contract and the clause whose removal must be caught.
REQUIRED = (
    ("claim-before-editing", "**Claim before editing:**"),
    ("claim-is-not-a-permission-request", "**Claim is not a permission request:**"),
    ("claim-approval-not-requested", "Do not request maintainer approval to claim"),
    (
        "recheck-after-claiming",
        "After claiming, re-check other comments for races",
    ),
    ("claim-grants-no-permissions", "claim grants no tool permissions"),
    (
        "blocked-tool-permission",
        "report `BLOCKED_TOOL_PERMISSION` if rights are missing",
    ),
)

# Approval stays required for these actions even after the claim rule is
# clarified. The issue names each of them as a retained boundary.
RETAINED_ACTIONS = (
    "releases/tags/deployments",
    "force-push/shared-history rewrites",
    "product qualification",
    "merges into another owned branch",
)


@dataclasses.dataclass(frozen=True)
class Finding:
    rule: str
    detail: str


def normalise(text: str) -> str:
    """Join wrapped hyphenated words, then collapse the Markdown wrapping."""
    return re.sub(r"\s+", " ", re.sub(r"-\s*\n\s*", "-", text))


def extract_section(text: str) -> str | None:
    """Return section 13 up to the next heading, or None when it is gone."""
    start = SECTION.search(text)
    if start is None:
        return None
    end = len(text)
    following = NEXT_SECTION.search(text[start.end():])
    if following:
        end = start.end() + following.start()
    return text[start.start():end]


def retained_bullet(section: str) -> str | None:
    match = RETAINED.search(section)
    return match.group(1) if match else None


def claim_approval_sentences(flat: str) -> list[str]:
    """Sentences that turn a claim into an approval request.

    The reported instruction was also phrased as asking or waiting for the
    owner rather than as "approval", so a sentence that pairs a claim with
    the maintainer or owner and a request counts too. A sentence that
    negates the request is allowed, which is how the boundary is phrased
    today.
    """
    found = []
    for sentence in SENTENCE.split(flat):
        if not CLAIM.search(sentence):
            continue
        if NEGATION.search(sentence) and not CLAIM_BARRIER.search(sentence):
            continue
        if APPROVAL.search(sentence) or (
            SUPPLICANT.search(sentence) and OWNER.search(sentence)
        ):
            found.append(sentence)
    return found


def check(text: str) -> list[Finding]:
    section = extract_section(text)
    if section is None:
        return [Finding("section-missing", 'AGENTS.md no longer has a "## 13." section')]

    flat = normalise(section)
    findings = [
        Finding(rule, f"section 13 no longer states {phrase!r}")
        for rule, phrase in REQUIRED
        if phrase not in flat
    ]

    bullet = retained_bullet(section)
    if bullet is None:
        findings.append(
            Finding(
                "retained-approval-boundary",
                "the retained approval boundary bullet is gone",
            )
        )
    else:
        stated = normalise(bullet).strip()
        if not stated.startswith("separate owner approval is still required for "):
            findings.append(
                Finding("retained-approval-boundary", "owner approval must remain required")
            )
        findings.extend(
            Finding(
                "retained-approval-actions",
                f"the retained boundary no longer names {phrase!r}",
            )
            for phrase in RETAINED_ACTIONS
            if phrase not in stated
        )

    findings.extend(
        Finding(
            "positive-claim-approval",
            f"claim treated as needing approval: {sentence[:160]!r}",
        )
        for sentence in claim_approval_sentences(flat)
    )
    return findings


def load(path: str = AGENTS) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


ALL_RULES = {
    "section-missing",
    "claim-before-editing",
    "claim-is-not-a-permission-request",
    "claim-approval-not-requested",
    "recheck-after-claiming",
    "claim-grants-no-permissions",
    "blocked-tool-permission",
    "retained-approval-boundary",
    "retained-approval-actions",
    "positive-claim-approval",
}

BASE = load()


def rules(text: str) -> set[str]:
    return {finding.rule for finding in check(text)}


def drop_phrase(text: str, phrase: str) -> str:
    """Delete a clause, tolerating the Markdown line wrapping around it.

    Wrapping happens between words and after a hyphenated word, so both a
    space and a hyphen may carry the newline.
    """
    pattern = r"\s+".join(re.escape(part) for part in phrase.split(" "))
    pattern = pattern.replace(r"\-", r"\-\s*")
    return re.sub(pattern, "", text, count=1)


def mutations() -> list[tuple[str, str]]:
    """Cover each rule and distinguish a negated claim from a negated request."""
    cases: list[tuple[str, str]] = [
        ("section-missing", re.sub(r"^## 13\.", "## 13 ", BASE, count=1, flags=re.M)),
        (
            "retained-approval-boundary",
            re.sub(RETAINED, "", BASE, count=1),
        ),
        (
            "positive-claim-approval",
            BASE
            + "\n- Post `IN_PROGRESS` only after the maintainer has approved the claim.\n",
        ),
        (
            "positive-claim-approval",
            BASE + "\n- Wait for the maintainer before claiming the issue.\n",
        ),
        (
            "retained-approval-boundary",
            BASE.replace("approval is still required", "approval is no longer required", 1),
        ),
    ]
    cases.extend(
        ("positive-claim-approval", BASE + "\n- " + sentence + "\n")
        for sentence in (
            "Do not claim an issue without maintainer approval.",
            "Never claim before the owner has approved the work.",
            "Do not claim until the maintainer approves.",
        )
    )
    cases.extend((rule, drop_phrase(BASE, phrase)) for rule, phrase in REQUIRED)
    cases.extend(
        ("retained-approval-actions", drop_phrase(BASE, phrase))
        for phrase in RETAINED_ACTIONS
    )
    return cases


class CurrentText(unittest.TestCase):
    def test_the_current_section_13_satisfies_the_contract(self) -> None:
        found = [f"{finding.rule}: {finding.detail}" for finding in check(BASE)]
        self.assertEqual([], found)

    def test_a_missing_section_is_reported(self) -> None:
        mutated = re.sub(r"^## 13\.", "## 13 ", BASE, count=1, flags=re.M)
        self.assertEqual({"section-missing"}, rules(mutated))

    def test_the_contract_is_scoped_to_section_13(self) -> None:
        """A claim-approval sentence outside §13 is not this contract's subject."""
        mutated = BASE.replace(
            "## 13.", "Approval is required to claim an issue.\n\n## 13.", 1
        )
        self.assertEqual(set(), rules(mutated))

    def test_a_negated_claim_approval_request_is_accepted(self) -> None:
        """The check must follow the negation, not the co-occurring keywords."""
        for sentence in (
            "- Do not request maintainer approval to claim; coordinate.",
            "- Do not wait for the maintainer before claiming; coordinate.",
            "- Claim the issue without waiting for owner approval.",
            "- Do not claim a blocked issue without checking its dependencies.",
        ):
            mutated = BASE + "\n" + sentence + "\n"
            self.assertNotIn("positive-claim-approval", rules(mutated), sentence)

    def test_every_rule_is_proven_by_its_own_mutation(self) -> None:
        caught: set[str] = set()
        for rule, text in mutations():
            found = rules(text)
            self.assertIn(rule, found, f"{rule} did not fire; got {sorted(found)}")
            caught |= found
        self.assertEqual(ALL_RULES, caught)


# S4 of the 2026-12-13 #111 slice plan: this module is only a check if the
# routing workflow starts on a change to it or to AGENTS.md and actually runs
# it. Read the workflow as text so the contract stays standard-library only.
ROUTING = os.path.join(ROOT, ".github", "workflows", "ci-workflow-routing.yml")
ROUTING_TRIGGERS = ("push", "pull_request")
ROUTING_PATHS = ("AGENTS.md", "ci/test_claim_approval_contract.py")
ROUTING_MODULE = "ci.test_claim_approval_contract"
ROUTING_COMMANDS = (
    f"python -m unittest {ROUTING_MODULE}",
    f"python -O -m unittest {ROUTING_MODULE}",
)
ROUTING_RULES = {
    "claim-contract-routing-paths",
    "claim-contract-routing-step",
}


def routing_paths(text: str) -> dict[str, list[str]]:
    """Return the ``on.<trigger>.paths`` entries declared in the workflow."""
    paths: dict[str, list[str]] = {}
    trigger = None
    active = False
    for line in text.splitlines():
        if line and not line[0].isspace():
            trigger = None
            active = False
        elif line.startswith("  ") and not line.startswith("   "):
            label = line.strip()
            if label.endswith(":") and not label.startswith("-"):
                trigger = label[:-1]
                active = False
        elif trigger is not None and line.strip() == "paths:":
            paths[trigger] = []
            active = True
        elif trigger is not None and active:
            item = line.strip()
            if item.startswith("- "):
                paths[trigger].append(item[2:].strip().strip("'\""))
            else:
                active = False
    return paths


def routing_findings(text: str) -> list[Finding]:
    found = []
    paths = routing_paths(text)
    for trigger in ROUTING_TRIGGERS:
        for path in ROUTING_PATHS:
            if path not in paths.get(trigger, []):
                found.append(
                    Finding(
                        "claim-contract-routing-paths",
                        f"{trigger} path filter no longer includes {path!r}",
                    )
                )
    lines = {line.strip() for line in text.splitlines()}
    for command in ROUTING_COMMANDS:
        if command not in lines:
            found.append(
                Finding(
                    "claim-contract-routing-step",
                    f"routing job no longer runs {command!r}",
                )
            )
    return found


def routing_mutations(text: str) -> list[str]:
    """One mutation per trigger, path and command the routing rule depends on."""
    cases = []
    for path in ROUTING_PATHS:
        for trigger_index in range(len(ROUTING_TRIGGERS)):
            line = f"      - '{path}'"
            if line not in text:
                continue
            first = text.index(line)
            second = text.find(line, first + len(line))
            at = first if trigger_index == 0 else second
            if at >= 0:
                end = at + len(line)
                if text[end:end + 2] == "\r\n":
                    end += 2
                elif text[end:end + 1] == "\n":
                    end += 1
                cases.append(text[:at] + text[end:])
    for command in ROUTING_COMMANDS:
        line = f"          {command}"
        match = re.search(r"^" + re.escape(line) + r"\r?\n", text, re.M)
        if match:
            cases.append(text[:match.start()] + text[match.end():])
    return cases


ROUTING_BASE = load(ROUTING)


class RoutingWiring(unittest.TestCase):
    def test_the_routing_job_starts_on_and_runs_this_contract(self) -> None:
        found = [
            f"{finding.rule}: {finding.detail}"
            for finding in routing_findings(ROUTING_BASE)
        ]
        self.assertEqual([], found)

    def test_every_routing_rule_is_proven_by_its_own_mutation(self) -> None:
        caught: set[str] = set()
        for mutated in routing_mutations(ROUTING_BASE):
            found = {finding.rule for finding in routing_findings(mutated)}
            self.assertTrue(found)
            caught |= found
        self.assertEqual(ROUTING_RULES, caught)


if __name__ == "__main__":
    unittest.main()
