# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Check the #161 blocked matrix and print the replay status.

No decoder, packet, GPU or private corpus is involved. The recorded replay is
blocked without the private corpus and instrumentation, and no environment
variable or opt-in turns it into ``PASS``. The arm rates are observed rates,
not defect frequencies, and carry no pooled significance. Private paths are
never printed.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[2]
BOARD_JSON = REPO / "docs" / "validation" / "rca161_board_2026-12-15.json"
BOARD_MD = REPO / "docs" / "validation" / "RCA161_DECISION_BOARD_2026-12-15.md"
WINDOWS_DOC = (
    REPO / "docs" / "validation"
    / "GOP2_PHASEB_MACOS_REPRESENTATION_REVIEW.md")
WINDOWS_EVIDENCE = (
    "docs/validation/GOP2_PHASEB_MACOS_REPRESENTATION_REVIEW.md:43")
LINUX_EVIDENCE = "issue 161 body: 2026-10-19 authoritative decision"
BLOCKED_STATUS = "BLOCKED_MISSING_PRIVATE_CORPUS"
GATE_120_STATUS = "REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED"
MEANING = (
    "observed arm rates, not defect frequencies; no pooled significance")
CAPABILITIES = (
    "decoder_replayed",
    "raw_coefficient_differences_recomputed",
    "original_sdk_fixed",
)
EXPECTED_RATES = {
    ("windows", "O"): (4, "4/120"),
    ("windows", "B"): (0, "0/120"),
    ("windows", "A′"): (1, "1/120"),
    ("linux", "A"): (25, "25/120"),
    ("linux", "B"): (0, "0/120"),
    ("linux", "A′"): (30, "30/120"),
}
ROW_FIELDS = ("id", "platform", "arm", "divergent", "processes", "rate",
              "evidence")
CLAIM_KEYS = ("pooled", "p_value", "significance", "defect_frequency")
BLOCKED_MD_ROW = re.compile(
    r"^\|\s*(private_corpus_replay|gate_120)\s*\|\s*([^|]+?)\s*\|\s*$")
CAPABILITY_MD_ROW = re.compile(
    r"^\|\s*([a-z_]+)\s*\|\s*(true|false)\s*\|\s*$")
ARM_MD_ROW = re.compile(
    r"^\|\s*(windows|linux)\s*\|\s*([^|]+?)\s*\|\s*([0-9]+)\s*\|\s*([0-9]+)"
    r"\s*\|\s*([0-9]+)/([0-9]+)\s*\|\s*([^|]+?)\s*\|\s*$")
EVIDENCE = re.compile(r"([^:]+):([1-9][0-9]*)")
PRIVATE_PATH = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\[A-Za-z0-9]"
    r"|/(?:home|Users|mnt|private|var|tmp)/")
GATE_ISSUE_CLAIMS = {
    120: ("reference gate",
          "REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED"),
    195: ("reference gate", "DESIGN_ONLY"),
    187: ("decoder track", "SEPARATE_MERGED"),
    2: ("promotion gate", "OPEN"),
    13: ("promotion gate", "OPEN"),
    16: ("promotion gate", "OPEN"),
}
SEPARATE_LANES = {
    157: ("windows-ryzen", "issue 157 comment 7735941725"),
    158: ("epyc-m4-vm", "issue 158 comment 7735729241"),
    159: ("linux-vm", "issue 159 comment 7677997467"),
    160: ("inverse-wavelet-race", "issue 160 comment 7678101047"),
}
GATE_CLAIM_ROW_FIELDS = ("issue", "claim", "status", "evidence")
LANE_ROW_FIELDS = ("issue", "lane", "plan")
GATE_CLAIM_MD_ROW = re.compile(
    r"^\|\s*#([0-9]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$")
LANE_MD_ROW = re.compile(
    r"^\|\s*#([0-9]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$")
FORBIDDEN_CLAIMS = ("gate green", "release ready")
RESOLVED_120 = re.compile(r"#120\b[^\n]*(?<![A-Z])RESOLVED\b")
ISSUE_REF = re.compile(r"issue ([1-9][0-9]*) (?:body|comment [1-9][0-9]*)")


class BlockedError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BlockedError(message)


def _forbidden_claim(row):
    return any(key in row for key in CLAIM_KEYS)


def _check_no_private_paths(text, environ):
    require(PRIVATE_PATH.search(text) is None, "private path in board")
    golden = (environ or {}).get("HYPERCINE_GOLDEN_DIR")
    if isinstance(golden, str) and golden.strip():
        require(golden not in text and golden.strip() not in text,
                "private path in board")


def validate_windows_evidence():
    lines = WINDOWS_DOC.read_text(encoding="utf-8").splitlines()
    relative, number = EVIDENCE.fullmatch(WINDOWS_EVIDENCE).groups()
    require(
        not Path(relative).is_absolute() and ".." not in Path(relative).parts
        and relative == "docs/validation/"
        "GOP2_PHASEB_MACOS_REPRESENTATION_REVIEW.md",
        "arm rate evidence: windows")
    require(1 <= int(number) <= len(lines), "arm rate evidence: windows")
    line = lines[int(number) - 1]
    counts = re.search(r"O=([0-9]+), B=([0-9]+), AP=([0-9]+)", line)
    require("120 unique calls per arm" in line and counts is not None,
            "arm rate evidence: windows")
    require(tuple(int(value) for value in counts.groups()) == (4, 0, 1),
            "arm rate evidence: windows")


def validate_arm_rates(blocked):
    rates = blocked.get("arm_rates")
    require(isinstance(rates, dict), "arm rate inventory")
    require(rates.get("meaning") == MEANING,
            "arm rates are not defect frequencies; no pooled significance")
    require(set(rates) == {"meaning", "rows"}, "arm rate inventory")
    rows = rates.get("rows")
    require(isinstance(rows, list), "arm rate inventory")
    ids = []
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get("id"), str)
                and all(field in row for field in ROW_FIELDS)
                and not _forbidden_claim(row), "arm rate inventory")
        ids.append(row["id"])
        key = (row["platform"], row["arm"])
        require(key in EXPECTED_RATES and key not in seen,
                "arm rate inventory")
        seen.add(key)
        row_id = row["id"]
        divergent = row["divergent"]
        processes = row["processes"]
        require(isinstance(divergent, int) and not isinstance(divergent, bool)
                and isinstance(processes, int)
                and not isinstance(processes, bool), "arm rate mismatch: %s" % row_id)
        expected_divergent, expected_rate = EXPECTED_RATES[key]
        require(processes == 120 and divergent == expected_divergent
                and row["rate"] == expected_rate
                and row["rate"] == "%d/%d" % (divergent, processes),
                "arm rate mismatch: %s" % row_id)
        evidence = row["evidence"]
        require(isinstance(evidence, str), "arm rate evidence: %s" % row_id)
        if row["platform"] == "windows":
            require(evidence == WINDOWS_EVIDENCE,
                    "arm rate evidence: %s" % row_id)
        else:
            require(evidence == LINUX_EVIDENCE,
                    "arm rate evidence: %s" % row_id)
    require(len(set(ids)) == len(ids)
            and len(ids) == len(EXPECTED_RATES), "arm rate inventory")
    validate_windows_evidence()
    return rows


def validate_replay(blocked):
    replay = blocked.get("replay")
    require(isinstance(replay, dict)
            and replay.get("id") == "private_corpus_replay",
            "replay row inventory")
    status = replay.get("status")
    require(isinstance(status, str) and status == BLOCKED_STATUS,
            "replay must stay blocked")
    capabilities = replay.get("capabilities")
    require(isinstance(capabilities, dict)
            and set(capabilities) == set(CAPABILITIES),
            "capability inventory")
    for name in CAPABILITIES:
        require(capabilities[name] is False,
                "capability must stay false: %s" % name)
    return replay


def validate_gate(blocked):
    gate = blocked.get("gate_120")
    require(isinstance(gate, dict) and gate.get("issue") == 120,
            "gate 120 inventory")
    status = gate.get("status")
    require(isinstance(status, str) and status == GATE_120_STATUS,
            "gate 120 must stay unresolved")
    return gate


def parse_markdown(markdown):
    blocked = {}
    capability = {}
    arms = {}
    for line in markdown.splitlines():
        match = BLOCKED_MD_ROW.match(line)
        if match is not None:
            require(match.group(1) not in blocked, "markdown/json mismatch")
            blocked[match.group(1)] = match.group(2).strip()
            continue
        match = CAPABILITY_MD_ROW.match(line)
        if match is not None:
            require(match.group(1) not in capability,
                    "markdown/json mismatch")
            capability[match.group(1)] = match.group(2)
            continue
        match = ARM_MD_ROW.match(line)
        if match is not None:
            platform, arm = match.group(1), match.group(2).strip()
            key = (platform, arm)
            require(key not in arms, "markdown/json mismatch")
            divergent, processes, numerator, denominator, source = (
                match.groups()[2:])
            arms[key] = (divergent, processes,
                         "%s/%s" % (numerator, denominator), source.strip())
    return blocked, capability, arms


def validate_markdown(markdown, rows, replay, gate):
    blocked, capability, arms = parse_markdown(markdown)
    require(set(blocked) == {"private_corpus_replay", "gate_120"}
            and blocked["private_corpus_replay"] == replay["status"]
            and blocked["gate_120"] == gate["status"],
            "markdown/json mismatch")
    require(set(capability) == set(CAPABILITIES)
            and all(capability[name] == "false" for name in CAPABILITIES),
            "markdown/json mismatch")
    require(MEANING in markdown.lower(), "markdown/json mismatch")
    expected = {}
    for row in rows:
        key = (row["platform"], row["arm"])
        expected[key] = (str(row["divergent"]), str(row["processes"]),
                         row["rate"], row["evidence"])
    require(arms == expected, "markdown/json mismatch")


def _check_no_forbidden_claims(text):
    lowered = text.lower()
    for token in FORBIDDEN_CLAIMS:
        require(token not in lowered,
                "forbidden gate claim: %s" % token)
    require(RESOLVED_120.search(text) is None,
            "gate 120 must stay unresolved")


def _validate_file_evidence(evidence, message):
    match = EVIDENCE.fullmatch(evidence) if isinstance(evidence, str) else None
    if match is None:
        return False
    relative, number = match.groups()
    path = REPO / relative
    require(not Path(relative).is_absolute()
            and ".." not in Path(relative).parts and path.is_file()
            and 1 <= int(number) <= len(
                path.read_text(encoding="utf-8", errors="replace").splitlines()),
            message)
    return True


def _is_issue_reference(evidence):
    return isinstance(evidence, str) and ISSUE_REF.fullmatch(evidence) is not None


def parse_gate_markdown(markdown):
    issues = {}
    lanes = {}
    for line in markdown.splitlines():
        match = GATE_CLAIM_MD_ROW.match(line)
        if match is not None:
            issue, claim, status, evidence = (
                group.strip() for group in match.groups())
            key = int(issue)
            require(key not in issues, "gate claims inventory")
            issues[key] = (claim, status, evidence)
            continue
        match = LANE_MD_ROW.match(line)
        if match is not None:
            issue, lane, plan = (group.strip() for group in match.groups())
            key = int(issue)
            require(key not in lanes, "separate lane inventory")
            lanes[key] = (lane, plan)
    return issues, lanes


def validate_gate_claims(board, markdown=None, environ=None):
    claims = board.get("gate_claims")
    require(isinstance(claims, dict)
            and set(claims) == {"issues", "lanes"},
            "gate claims inventory")
    issues = claims.get("issues")
    lanes = claims.get("lanes")
    require(isinstance(issues, list) and isinstance(lanes, list),
            "gate claims inventory")
    text = BOARD_MD.read_text(encoding="utf-8") if markdown is None else markdown
    claims_text = json.dumps(claims, ensure_ascii=False)
    _check_no_private_paths(claims_text, environ)
    _check_no_private_paths(text, environ)
    _check_no_forbidden_claims(claims_text)
    _check_no_forbidden_claims(text)
    issue_rows = {}
    for row in issues:
        require(isinstance(row, dict)
                and set(row) == set(GATE_CLAIM_ROW_FIELDS),
                "gate claim inventory")
        issue = row.get("issue")
        require(isinstance(issue, int) and not isinstance(issue, bool)
                and issue in GATE_ISSUE_CLAIMS and issue not in issue_rows,
                "gate claim inventory")
        claim, status = GATE_ISSUE_CLAIMS[issue]
        require(row.get("claim") == claim, "gate claim inventory")
        require(row.get("status") == status,
                "gate claim status mismatch: %s" % issue)
        evidence = row.get("evidence")
        message = "gate claim evidence: %s" % issue
        require(_validate_file_evidence(evidence, message)
                or _is_issue_reference(evidence), message)
        issue_rows[issue] = status
    require(set(issue_rows) == set(GATE_ISSUE_CLAIMS),
            "gate claim inventory")
    lane_rows = {}
    for row in lanes:
        require(isinstance(row, dict) and set(row) == set(LANE_ROW_FIELDS),
                "separate lane inventory")
        issue = row.get("issue")
        require(isinstance(issue, int) and not isinstance(issue, bool)
                and issue in SEPARATE_LANES and issue not in lane_rows,
                "separate lane inventory")
        lane, plan = SEPARATE_LANES[issue]
        require(row.get("lane") == lane, "separate lane inventory")
        require(row.get("plan") == plan, "separate lane plan: %s" % issue)
        lane_rows[issue] = plan
    require(set(lane_rows) == set(SEPARATE_LANES),
            "separate lane inventory")
    markdown_issues, markdown_lanes = parse_gate_markdown(text)
    require(set(markdown_issues) == set(issue_rows)
            and len(markdown_issues) == len(issue_rows),
            "gate claims markdown/json mismatch")
    for issue, (claim, status) in GATE_ISSUE_CLAIMS.items():
        row = next(row for row in issues if row["issue"] == issue)
        require(markdown_issues[issue] == (claim, status, row["evidence"]),
                "gate claims markdown/json mismatch")
    require(set(markdown_lanes) == set(lane_rows)
            and len(markdown_lanes) == len(lane_rows),
            "separate lanes markdown/json mismatch")
    for issue, expected in SEPARATE_LANES.items():
        require(markdown_lanes[issue] == expected,
                "separate lanes markdown/json mismatch")
    return {"issues": issue_rows, "lanes": lane_rows}


def validate_board(board, markdown=None, environ=None):
    require(isinstance(board, dict)
            and isinstance(board.get("blocked_matrix"), dict),
            "blocked matrix inventory")
    blocked = board["blocked_matrix"]
    require(set(blocked) == {"replay", "gate_120", "arm_rates"},
            "blocked matrix inventory")
    replay = validate_replay(blocked)
    gate = validate_gate(blocked)
    rows = validate_arm_rates(blocked)
    text = BOARD_MD.read_text(encoding="utf-8") if markdown is None else markdown
    json_text = json.dumps(board, ensure_ascii=False)
    _check_no_private_paths(json_text, environ)
    _check_no_private_paths(text, environ)
    validate_markdown(text, rows, replay, gate)
    claims = validate_gate_claims(board, text, environ)
    return {
        "status": replay["status"],
        "capabilities": dict(replay["capabilities"]),
        "gate_120": gate["status"],
        "arm_rates": {row["id"]: row["rate"] for row in rows},
        "gate_claims": claims,
    }


def capabilities(environ=None):
    env = os.environ if environ is None else environ
    golden = env.get("HYPERCINE_GOLDEN_DIR")
    opt_in = env.get("RCA161_ALLOW_REPLAY")
    configured = isinstance(golden, str) and bool(golden.strip())
    requested = isinstance(opt_in, str) and bool(opt_in.strip())
    return {
        "status": BLOCKED_STATUS,
        "private_corpus_configured": configured,
        "replay_opt_in": requested,
        "decoder_replayed": False,
        "raw_coefficient_differences_recomputed": False,
        "original_sdk_fixed": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check the #161 blocked matrix and replay status.")
    parser.add_argument("--capabilities", action="store_true",
                        help="print the replay status and capabilities")
    args = parser.parse_args(argv)
    try:
        board = json.loads(BOARD_JSON.read_text(encoding="utf-8"))
        markdown = BOARD_MD.read_text(encoding="utf-8")
        validate_board(board, markdown, os.environ)
    except (BlockedError, KeyError, TypeError, OSError, ValueError) as error:
        print("BLOCKED_MATRIX_CONTRACT_FAIL: %s" % error, file=sys.stderr)
        return 1
    state = capabilities()
    if args.capabilities:
        print(state["status"])
        for name in CAPABILITIES:
            print("%s=%s" % (name, "true" if state[name] else "false"))
    else:
        print(json.dumps({
            "status": state["status"],
            "capabilities": {name: state[name] for name in CAPABILITIES},
        }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
