#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Static hardening verifier for the hosted workflow files (issue #460).

Why this exists
---------------
The audit in docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md (A11/A13/A14) recorded
three properties of `.github/workflows/` that nothing in the repository reads:

  * every `uses:` referenced a mutable major tag, so a re-pointed or retagged
    action silently executes new code with this repository's token;
  * `ci-cpu.yml` declared no token permissions, inheriting the repository
    default;
  * two jobs had no `timeout-minutes`, so a wedged step ran until the
    runner's own limit.

Pinning the tags to the commits they already resolve to changes no behaviour.
What changes is that the property becomes *checked*: this verifier re-derives
every audited pin, permission block and job budget from the real files and
refuses anything else. It is deliberately not a general Actions linter; any
syntax it does not model fails closed instead of passing.

Rules
-----
    H1  `uses:` is not `owner/repo@<40 lowercase hex>`
    H2  the pinned commit differs from the audited manifest in ci/action_pins.json
    H3  the trailing version comment is missing or differs from the manifest
    H4  a remote action is not listed in the manifest
    H5  a workflow has no explicit top-level `permissions:` mapping
    H6  a permission scope is not `read`
    H7  a job has no `timeout-minutes`
    H8  a `timeout-minutes` is not a plain integer inside the declared bound
    H9  a file could not be modelled (not a mapping, raw/YAML `uses:` disagree,
        manifest unreadable or malformed)

Exit status is 0 only when no rule fired. Unusable input exits 2 and never 0:
a missing PyYAML or an unreadable manifest is not a pass.

Usage
-----
    python3 ci/workflow_hardening.py                       # verify the repository
    python3 -m unittest ci.test_workflow_hardening         # mutation controls
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass

try:
    import yaml
except ImportError:  # pragma: no cover - the hosted routing job installs it
    yaml = None

WORKFLOW_DIR = os.path.join(".github", "workflows")
PINS_PATH = os.path.join("ci", "action_pins.json")

# A remote action reference: owner/repo@<40 hex>. Anything shorter is a branch,
# tag or abbreviated SHA and can be re-pointed after review.
REMOTE = re.compile(r"^(?P<action>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@(?P<sha>[0-9a-f]{40})$")
RAW_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(?P<value>[^#\n]*?)\s*(?:#\s*(?P<comment>.*?))?\s*$")
VERSION = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")


@dataclass
class Finding:
    rule: str
    detail: str

    def describe(self) -> str:
        return f"VIOLATION {self.rule} {self.detail}"


def load_pins(path: str = PINS_PATH) -> dict:
    """Read and validate the audited pin manifest. Never returns a partial one."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"action pin manifest unusable: {type(exc).__name__}")
    if not isinstance(document, dict) or document.get("schema") != 1:
        raise SystemExit("action pin manifest unusable: unsupported schema")
    actions = document.get("actions")
    timeouts = document.get("timeouts")
    if not isinstance(actions, dict) or not actions:
        raise SystemExit("action pin manifest unusable: no actions")
    if not isinstance(timeouts, dict):
        raise SystemExit("action pin manifest unusable: no timeout bound")
    low, high = timeouts.get("min_minutes"), timeouts.get("max_minutes")
    for value in (low, high):
        if type(value) is not int or value < 1:
            raise SystemExit("action pin manifest unusable: bad timeout bound")
    if low >= high:
        raise SystemExit("action pin manifest unusable: empty timeout bound")
    for name, entry in actions.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise SystemExit("action pin manifest unusable: bad action entry")
        sha, version = entry.get("sha"), entry.get("version")
        if not isinstance(sha, str) or not REMOTE.match(f"{name}@{sha}"):
            raise SystemExit("action pin manifest unusable: bad pinned commit")
        if not isinstance(version, str) or not VERSION.match(version):
            raise SystemExit("action pin manifest unusable: bad version")
    return document


def load_texts(directory: str = WORKFLOW_DIR) -> dict[str, str]:
    texts: dict[str, str] = {}
    for name in sorted(os.listdir(directory)):
        if name.endswith((".yml", ".yaml")):
            with open(os.path.join(directory, name), "r", encoding="utf-8") as handle:
                texts[name] = handle.read()
    return texts


def _raw_references(text: str) -> list[tuple[str, str]]:
    """Return every `uses:` line as (value, trailing comment) from the raw text."""
    rows: list[tuple[str, str]] = []
    for line in text.splitlines():
        match = RAW_USES.match(line)
        if match is not None:
            rows.append((match.group("value").strip(), (match.group("comment") or "").strip()))
    return rows


def _document_references(document: dict) -> list[str]:
    values: list[str] = []
    for job in (document.get("jobs") or {}).values():
        if not isinstance(job, dict):
            continue
        steps = job.get("steps")
        if steps is None:
            continue
        if not isinstance(steps, list):
            raise ValueError("steps is not a list")
        for step in steps:
            if isinstance(step, dict) and "uses" in step:
                values.append(str(step["uses"]).strip())
    return values


def _scopes(block) -> list[Finding]:
    """Every scope in one permissions mapping must be read."""
    if not isinstance(block, dict):
        return [Finding("H5", "permissions is not a mapping")]
    return [
        Finding("H6", f"permission {scope} is not read")
        for scope, level in sorted(block.items())
        if level != "read"
    ]


def _check_permissions(name: str, document: dict) -> list[Finding]:
    top = document.get("permissions")
    if not isinstance(top, dict):
        return [Finding("H5", f"{name}: no explicit top-level permissions mapping")]
    findings: list[Finding] = []
    if top.get("contents") != "read":
        findings.append(Finding("H5", f"{name}: top-level permissions omit contents: read"))
    for finding in _scopes(top):
        findings.append(Finding(finding.rule, f"{name}: {finding.detail}"))
    for job_id, job in sorted((document.get("jobs") or {}).items()):
        if not isinstance(job, dict) or "permissions" not in job:
            continue
        # A job-level block replaces the top-level one, so it can re-grant write.
        for finding in _scopes(job["permissions"]):
            findings.append(Finding(finding.rule, f"{name}:{job_id} {finding.detail}"))
    return findings


def _check_jobs(name: str, document: dict, low: int, high: int) -> list[Finding]:
    findings: list[Finding] = []
    for job_id, job in sorted((document.get("jobs") or {}).items()):
        if not isinstance(job, dict):
            raise ValueError(f"{job_id} is not a mapping")
        minutes = job.get("timeout-minutes")
        if minutes is None:
            findings.append(Finding("H7", f"{name}:{job_id} has no timeout-minutes"))
            continue
        if type(minutes) is not int or not low <= minutes <= high:
            findings.append(
                Finding("H8", f"{name}:{job_id} timeout-minutes is outside {low}..{high}")
            )
    return findings


def verify(texts: dict[str, str], pins: dict) -> list[Finding]:
    """Re-derive every audited property from the workflow texts. Fail closed."""
    if yaml is None:
        raise SystemExit("PyYAML is required to verify the workflows")
    audited = pins["actions"]
    low = pins["timeouts"]["min_minutes"]
    high = pins["timeouts"]["max_minutes"]
    findings: list[Finding] = []
    for name, text in sorted(texts.items()):
        try:
            document = yaml.safe_load(text)
            if not isinstance(document, dict):
                raise ValueError("not a mapping")
            parsed = _document_references(document)
            structure = _check_permissions(name, document) + _check_jobs(name, document, low, high)
        except (ValueError, AttributeError, yaml.YAMLError):
            findings.append(Finding("H9", f"{name}: workflow could not be modelled"))
            continue
        raw = _raw_references(text)
        if sorted(parsed) != sorted(value for value, _ in raw):
            findings.append(Finding("H9", f"{name}: raw and parsed uses: disagree"))
            continue
        for value, comment in raw:
            if value.startswith("./"):
                continue  # a local action executes this repository's own code
            match = REMOTE.match(value)
            if match is None:
                findings.append(Finding("H1", f"{name}: uses: is not a full commit SHA"))
                continue
            action, sha = match.group("action"), match.group("sha")
            entry = audited.get(action)
            if entry is None:
                findings.append(Finding("H4", f"{name}: {action} is not in the audited manifest"))
                continue
            if sha != entry["sha"]:
                findings.append(
                    Finding("H2", f"{name}: {action} is not at the audited {entry['version']}")
                )
                continue
            if comment != entry["version"]:
                findings.append(
                    Finding("H3", f"{name}: {action} lacks the {entry['version']} comment")
                )
        findings.extend(structure)
    return findings


def check_repository(workflow_dir: str = WORKFLOW_DIR, pins_path: str = PINS_PATH) -> list[Finding]:
    return verify(load_texts(workflow_dir), load_pins(pins_path))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow-dir", default=WORKFLOW_DIR)
    parser.add_argument("--pins", default=PINS_PATH)
    parser.add_argument("--json", action="store_true", help="machine-readable findings")
    args = parser.parse_args(argv)

    findings = check_repository(args.workflow_dir, args.pins)
    if args.json:
        print(json.dumps([finding.__dict__ for finding in findings], indent=2))
    for finding in findings:
        print(finding.describe())
    if findings:
        return 1
    print("workflow hardening contract holds")
    return 0


if __name__ == "__main__":
    sys.exit(main())
