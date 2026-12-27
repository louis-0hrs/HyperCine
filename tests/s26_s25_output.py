#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S26 shared strict parser for the S25 4K host-cached copy-out rows. The S25
# binary is not modified; both the opt-in llvmpipe wrapper and the parser
# negative controls read its console output through this single implementation.
# Every required row must be complete, finite and positive, every count must
# agree across rows, and the device identity must agree everywhere and name
# llvmpipe. The #660 measured rows are required too: the per-phase check
# counters must be complete (8/8), the compared-sample totals must agree with
# the cases line, and the poison word must be the fixed 0x5A5A value, so an
# unchecked or no-op measured repetition cannot pass as a complete row. The
# #660 negative-control rows are required as well: each named mechanism/parity
# control must report its exact held/rejected result exactly once, and the
# cases checks count must include all twelve controls. The timed S25 run must
# also print the S26 llvmpipe qualification row exactly once; a missing,
# duplicate or non-llvmpipe qualification row is rejected.
# Any missing, duplicate, malformed or contradictory value raises
# OutputError; there is no lenient or partial success path.

import math
import re
from dataclasses import dataclass

EXPECTED_CASES = 3
EXPECTED_SAMPLES = 33177600
EXPECTED_WALL_CHECKS = 3
EXPECTED_NEGATIVE_CONTROLS = 12
EXPECTED_CHECKS = EXPECTED_CASES + EXPECTED_WALL_CHECKS + EXPECTED_NEGATIVE_CONTROLS
WALL_PHASES = ("color", "wavelet_h", "wavelet_v")
EXPECTED_CEILINGS = (260.0, 150.0, 170.0)
EXPECTED_CEILINGS_TEXT = "260.0/150.0/170.0"
EXPECTED_QUALIFICATION_LINE = (
    "S25 LLVMPIPE_QUALIFICATION: PASS (software llvmpipe identity; "
    "3/3 timed calls within ceilings 260.0/150.0/170.0)"
)
EXPECTED_DEVICE_PREFIX = "llvmpipe"
# Canonical llvmpipe device text: exact "llvmpipe" or the recognized Mesa
# suffix "llvmpipe (LLVM <version>, <bits> bits)". Path, control and arbitrary
# suffix characters are rejected; the accepted text is the canonical device.
LLVMPIPE_DEVICE_RE = re.compile(
    r"\Allvmpipe(?: \(LLVM [0-9]+(?:\.[0-9]+)*, [1-9][0-9]* bits\))?\Z"
)
EXPECTED_MEASURED_CHECKS = 8
EXPECTED_POISON = 0x5A5A
EXPECTED_POISON_TEXT = "0x5A5A"
MEASURED_SAMPLE_FACTORS = {"color": 4, "wavelet_h": 2, "wavelet_v": 2}
EXPECTED_NEGATIVE_LINES = (
    "S25 NEGATIVE: held color poison+input change",
    "S25 NEGATIVE: held wavelet_h poison+input change",
    "S25 NEGATIVE: held wavelet_v poison+input change",
    "S25 NEGATIVE: rejected color partial planes (only Y written)",
    "S25 NEGATIVE: rejected color one sample changed",
    "S25 NEGATIVE: rejected color post-warmup no-op",
    "S25 NEGATIVE: rejected wavelet_h partial planes (only low written)",
    "S25 NEGATIVE: rejected wavelet_h one sample changed",
    "S25 NEGATIVE: rejected wavelet_h post-warmup no-op",
    "S25 NEGATIVE: rejected wavelet_v partial planes (only low written)",
    "S25 NEGATIVE: rejected wavelet_v one sample changed",
    "S25 NEGATIVE: rejected wavelet_v post-warmup no-op",
)

_CASES_RE = re.compile(
    r"\AS25 cases=(?P<cases>[0-9]+) samples=(?P<samples>[0-9]+) "
    r"wall_checks=(?P<wall_checks>[0-9]+) checks=(?P<checks>[0-9]+)\Z"
)
_RESULT_RE = re.compile(
    r"\AS25 RESULT: PASS \((?P<cases>[0-9]+) parity cases, "
    r"(?P<samples>[0-9]+) samples, (?P<wall_checks>[0-9]+) "
    r"host-cached 4K wall ceilings, (?P<negative_controls>[0-9]+) "
    r"negative controls; host-specific (?P<device>.+)\)\Z"
)
_S26_DEVICE_RE = re.compile(
    r'\AS26 device="(?P<device>[^"]*)" cases=(?P<cases>[0-9]+) '
    r"samples=(?P<samples>[0-9]+) wall_checks=(?P<wall_checks>[0-9]+)\Z"
)
_NUMBER_RE = re.compile(
    r"\A[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z"
)
_COUNT_RE = re.compile(r"\A[0-9]+\Z")
_POISON_RE = re.compile(r"\A0x[0-9A-Fa-f]{4}\Z")


class OutputError(ValueError):
    """The S25 output is absent, incomplete, malformed or contradictory."""


@dataclass(frozen=True)
class WallRow:
    phase: str
    wall_ms: float
    ceiling_ms: float


@dataclass(frozen=True)
class S25Output:
    cases: int
    samples: int
    wall_checks: int
    checks: int
    measured_checks: tuple
    measured_samples: tuple
    poison: int
    walls: tuple
    device: str
    cases_line: str
    wall_lines: tuple
    measured_checks_line: str
    measured_samples_line: str
    qualification_line: str
    result_line: str
    negative_lines: tuple
    lines: tuple


def _positive_number(token, what):
    if not _NUMBER_RE.fullmatch(token):
        raise OutputError("%s is not a finite number: %r" % (what, token))
    value = float(token)
    if not math.isfinite(value):
        raise OutputError("%s is not finite: %r" % (what, token))
    if value <= 0.0:
        raise OutputError("%s is not positive: %r" % (what, token))
    return value


def _positive_int(token, what):
    if not _COUNT_RE.fullmatch(token):
        raise OutputError("%s is not an integer: %r" % (what, token))
    value = int(token)
    if value <= 0:
        raise OutputError("%s is not positive: %r" % (what, token))
    return value


def _parse_fields(body, allowed, what):
    if not body:
        raise OutputError("incomplete %s: missing fields" % what)
    tokens = body.split(" ")
    if any(not token for token in tokens):
        raise OutputError("incomplete %s: empty field" % what)
    fields = {}
    for token in tokens:
        if "=" not in token:
            raise OutputError("malformed %s field: %r" % (what, token))
        key, value = token.split("=", 1)
        if not key or not value:
            raise OutputError("incomplete %s field: %r" % (what, token))
        if key not in allowed:
            raise OutputError("unknown %s field %r" % (what, key))
        if key in fields:
            raise OutputError("duplicate %s field %s" % (what, key))
        fields[key] = value
    missing = [key for key in allowed if key not in fields]
    if missing:
        raise OutputError(
            "incomplete %s: missing field(s) %s" % (what, ", ".join(missing))
        )
    return fields


def _ceilings(token):
    parts = token.split("/")
    if len(parts) != len(WALL_PHASES):
        raise OutputError(
            "ceilings must list exactly %d values: %r" % (len(WALL_PHASES), token)
        )
    values = tuple(
        _positive_number(part, "ceiling %s" % WALL_PHASES[index])
        for index, part in enumerate(parts)
    )
    if values != EXPECTED_CEILINGS:
        raise OutputError(
            "unexpected ceilings %r, expected %s" % (token, EXPECTED_CEILINGS_TEXT)
        )
    return values


def _parse_wall_line(line, seen_phases):
    if not line.startswith("S25 wall_ms "):
        raise OutputError("malformed S25 wall_ms line: %r" % line)
    body = line[len("S25 wall_ms "):]
    if not body:
        raise OutputError("incomplete S25 wall_ms line: missing phases")
    tokens = body.split(" ")
    if any(not token for token in tokens):
        raise OutputError("incomplete S25 wall_ms line: empty field")
    values = {}
    ceilings_raw = None
    for token in tokens:
        if "=" not in token:
            raise OutputError("malformed S25 wall_ms field: %r" % token)
        key, value = token.split("=", 1)
        if not key or not value:
            raise OutputError("incomplete S25 wall_ms field: %r" % token)
        if key == "ceilings":
            if ceilings_raw is not None:
                raise OutputError("duplicate S25 wall_ms field ceilings")
            ceilings_raw = value
        elif key in WALL_PHASES:
            if key in seen_phases:
                raise OutputError("duplicate S25 wall_ms phase %s" % key)
            seen_phases.add(key)
            values[key] = _positive_number(value, "wall_ms %s" % key)
        else:
            raise OutputError("unknown S25 wall_ms field %r" % key)
    missing = [phase for phase in WALL_PHASES if phase not in values]
    if missing:
        raise OutputError(
            "incomplete S25 wall_ms line: missing phase(s) %s" % ", ".join(missing)
        )
    if ceilings_raw is None:
        raise OutputError("incomplete S25 wall_ms line: missing ceilings")
    ceilings = _ceilings(ceilings_raw)
    return tuple(
        WallRow(phase, values[phase], ceilings[index])
        for index, phase in enumerate(WALL_PHASES)
    )


def _parse_measured_checks_line(line):
    prefix = "S25 measured_checks "
    if not line.startswith(prefix):
        raise OutputError("malformed S25 measured_checks line: %r" % line)
    fields = _parse_fields(
        line[len(prefix):], WALL_PHASES, "S25 measured_checks"
    )
    rows = []
    for phase in WALL_PHASES:
        token = fields[phase]
        parts = token.split("/")
        if len(parts) != 2:
            raise OutputError(
                "malformed S25 measured_checks %s: %r" % (phase, token)
            )
        checked = _positive_int(parts[0], "measured_checks %s checked" % phase)
        total = _positive_int(parts[1], "measured_checks %s total" % phase)
        if checked != total:
            raise OutputError(
                "S25 measured_checks %s=%d/%d is incomplete"
                % (phase, checked, total)
            )
        if total != EXPECTED_MEASURED_CHECKS:
            raise OutputError(
                "unexpected S25 measured_checks %s=%d/%d, expected %d/%d"
                % (
                    phase,
                    checked,
                    total,
                    EXPECTED_MEASURED_CHECKS,
                    EXPECTED_MEASURED_CHECKS,
                )
            )
        rows.append((phase, checked, total))
    return tuple(rows)


def _parse_measured_samples_line(line, cases_samples):
    prefix = "S25 measured_samples "
    if not line.startswith(prefix):
        raise OutputError("malformed S25 measured_samples line: %r" % line)
    fields = _parse_fields(
        line[len(prefix):],
        WALL_PHASES + ("poison",),
        "S25 measured_samples",
    )
    rows = []
    total = 0
    for phase in WALL_PHASES:
        value = _positive_int(fields[phase], "measured_samples %s" % phase)
        expected = MEASURED_SAMPLE_FACTORS[phase] * cases_samples
        if value != expected:
            raise OutputError(
                "measured_samples %s=%d does not match samples=%d (factor %d)"
                % (phase, value, cases_samples, MEASURED_SAMPLE_FACTORS[phase])
            )
        total += value
        rows.append((phase, value))
    if total != EXPECTED_MEASURED_CHECKS * cases_samples:
        raise OutputError(
            "measured samples total %d does not match %d measured checks x %d samples"
            % (total, EXPECTED_MEASURED_CHECKS, cases_samples)
        )
    poison_raw = fields["poison"]
    if not _POISON_RE.fullmatch(poison_raw):
        raise OutputError("malformed measured_samples poison: %r" % poison_raw)
    poison = int(poison_raw, 16)
    if poison != EXPECTED_POISON:
        raise OutputError(
            "unexpected measured_samples poison %s, expected %s"
            % (poison_raw, EXPECTED_POISON_TEXT)
        )
    return tuple(rows), poison


def _device_after_host_specific(line):
    marker = "host-specific "
    at = line.find(marker)
    if at < 0:
        return None
    device = line[at + len(marker):]
    if device.endswith(")"):
        device = device[:-1]
    return device


def parse_s25_output(text, expected_device=None):
    """Parse and fully qualify the S25 console rows or raise OutputError."""
    lines = text.splitlines()
    cases_matches = []
    result_matches = []
    wall_lines = []
    measured_checks_lines = []
    measured_samples_lines = []
    qualification_lines = []
    negative_lines = []
    devices = set()

    for index, line in enumerate(lines):
        if not line:
            continue
        if "MISMATCH" in line:
            raise OutputError("S25 reported MISMATCH")
        if line.startswith("S25 NEGATIVE FAIL") or line.startswith(
            "S25 NEGATIVE PRECONDITION FAIL"
        ):
            raise OutputError("S25 reported negative-control failure: %r" % line)
        if line.startswith("S25 NEGATIVE: "):
            negative_lines.append(line)
        if line.startswith("S25 RESULT: FAIL"):
            raise OutputError("S25 reported FAIL")
        if line.startswith("S25 RESULT: PASS"):
            match = _RESULT_RE.fullmatch(line)
            if match is None:
                raise OutputError("malformed S25 RESULT: PASS line: %r" % line)
            result_matches.append((index, line, match))
        elif line.startswith("S25 cases="):
            match = _CASES_RE.fullmatch(line)
            if match is None:
                raise OutputError("malformed S25 cases line: %r" % line)
            cases_matches.append((index, line, match))
        elif line.startswith("S25 wall_ms "):
            wall_lines.append((index, line))
        elif line.startswith("S25 measured_checks "):
            measured_checks_lines.append((index, line))
        elif line.startswith("S25 measured_samples "):
            measured_samples_lines.append((index, line))
        elif line.startswith("S25 LLVMPIPE_QUALIFICATION: "):
            qualification_lines.append((index, line))
        elif line.startswith("S25 NEGATIVE: "):
            pass
        elif line.startswith("S25 "):
            raise OutputError("unrecognized S25 line: %r" % line)
        else:
            raise OutputError("unexpected output line: %r" % line)
        device = _device_after_host_specific(line)
        if device is not None:
            devices.add(device)

    if not cases_matches:
        raise OutputError("missing S25 cases line")
    if len(cases_matches) != 1:
        raise OutputError("duplicate S25 cases line")
    if not wall_lines:
        raise OutputError("missing S25 wall_ms line")
    if not result_matches:
        raise OutputError("missing S25 RESULT: PASS line")
    if len(result_matches) != 1:
        raise OutputError("duplicate S25 RESULT: PASS line")
    if not measured_checks_lines:
        raise OutputError("missing S25 measured_checks line")
    if len(measured_checks_lines) != 1:
        raise OutputError("duplicate S25 measured_checks line")
    if not measured_samples_lines:
        raise OutputError("missing S25 measured_samples line")
    if len(measured_samples_lines) != 1:
        raise OutputError("duplicate S25 measured_samples line")
    seen_negative = set()
    for line in negative_lines:
        if line in seen_negative:
            raise OutputError("duplicate S25 NEGATIVE line: %r" % line)
        seen_negative.add(line)
        if line not in EXPECTED_NEGATIVE_LINES:
            raise OutputError("unexpected S25 NEGATIVE line: %r" % line)
    missing_negative = [
        line for line in EXPECTED_NEGATIVE_LINES if line not in seen_negative
    ]
    if missing_negative:
        raise OutputError(
            "missing S25 NEGATIVE line(s): %s"
            % ", ".join(repr(line) for line in missing_negative)
        )
    if len(negative_lines) != EXPECTED_NEGATIVE_CONTROLS:
        raise OutputError(
            "expected %d S25 NEGATIVE lines, got %d"
            % (EXPECTED_NEGATIVE_CONTROLS, len(negative_lines))
        )

    cases_line = cases_matches[0][1]
    cases_match = cases_matches[0][2]
    cases = int(cases_match.group("cases"))
    samples = int(cases_match.group("samples"))
    wall_checks = int(cases_match.group("wall_checks"))
    checks = int(cases_match.group("checks"))

    if cases != EXPECTED_CASES:
        raise OutputError("unexpected cases=%d, expected %d" % (cases, EXPECTED_CASES))
    if samples != EXPECTED_SAMPLES:
        raise OutputError(
            "unexpected samples=%d, expected %d" % (samples, EXPECTED_SAMPLES)
        )
    if wall_checks != EXPECTED_WALL_CHECKS:
        raise OutputError(
            "unexpected wall_checks=%d, expected %d"
            % (wall_checks, EXPECTED_WALL_CHECKS)
        )
    if checks != EXPECTED_CHECKS:
        raise OutputError(
            "unexpected checks=%d, expected %d" % (checks, EXPECTED_CHECKS)
        )
    if checks != cases + wall_checks + EXPECTED_NEGATIVE_CONTROLS:
        raise OutputError(
            "checks=%d does not match cases=%d + wall_checks=%d + negative_controls=%d"
            % (checks, cases, wall_checks, EXPECTED_NEGATIVE_CONTROLS)
        )

    seen_phases = set()
    walls = []
    for _, line in wall_lines:
        walls.extend(_parse_wall_line(line, seen_phases))
    if len(wall_lines) != 1:
        raise OutputError(
            "expected exactly one S25 wall_ms line, got %d" % len(wall_lines)
        )
    if len(walls) != wall_checks:
        raise OutputError(
            "wall rows %d do not match wall_checks=%d" % (len(walls), wall_checks)
        )
    for row in walls:
        if row.wall_ms > row.ceiling_ms:
            raise OutputError(
                "%s wall %.1f ms over ceiling %.1f ms"
                % (row.phase, row.wall_ms, row.ceiling_ms)
            )

    measured_checks = _parse_measured_checks_line(measured_checks_lines[0][1])
    measured_samples, poison = _parse_measured_samples_line(
        measured_samples_lines[0][1], samples
    )

    result_line = result_matches[0][1]
    result_match = result_matches[0][2]
    r_cases = int(result_match.group("cases"))
    r_samples = int(result_match.group("samples"))
    r_wall_checks = int(result_match.group("wall_checks"))
    r_negative_controls = int(result_match.group("negative_controls"))
    device = result_match.group("device")
    if not device:
        raise OutputError("S25 PASS line has no device name")
    if LLVMPIPE_DEVICE_RE.fullmatch(device) is None:
        raise OutputError("device is not llvmpipe: %r" % device)
    if r_cases != cases:
        raise OutputError(
            "RESULT cases=%d does not match cases line %d" % (r_cases, cases)
        )
    if r_samples != samples:
        raise OutputError(
            "RESULT samples=%d does not match cases line %d" % (r_samples, samples)
        )
    if r_wall_checks != wall_checks:
        raise OutputError(
            "RESULT wall_checks=%d does not match cases line %d"
            % (r_wall_checks, wall_checks)
        )
    if r_negative_controls != EXPECTED_NEGATIVE_CONTROLS:
        raise OutputError(
            "unexpected RESULT negative controls=%d, expected %d"
            % (r_negative_controls, EXPECTED_NEGATIVE_CONTROLS)
        )
    if len(devices) != 1 or device not in devices:
        raise OutputError("mismatched device identity across lines: %r" % sorted(devices))
    if expected_device is not None and device != expected_device:
        raise OutputError(
            "mismatched device identity: expected %r, got %r"
            % (expected_device, device)
        )
    if not qualification_lines:
        raise OutputError("missing S25 LLVMPIPE_QUALIFICATION line")
    if len(qualification_lines) != 1:
        raise OutputError("duplicate S25 LLVMPIPE_QUALIFICATION line")
    qualification_line = qualification_lines[0][1]
    if qualification_line != EXPECTED_QUALIFICATION_LINE:
        raise OutputError(
            "unexpected S25 LLVMPIPE_QUALIFICATION line: %r" % qualification_line
        )

    return S25Output(
        cases=cases,
        samples=samples,
        wall_checks=wall_checks,
        checks=checks,
        measured_checks=measured_checks,
        measured_samples=measured_samples,
        poison=poison,
        walls=tuple(walls),
        device=device,
        cases_line=cases_line,
        wall_lines=tuple(line for _, line in wall_lines),
        measured_checks_line=measured_checks_lines[0][1],
        measured_samples_line=measured_samples_lines[0][1],
        qualification_line=qualification_line,
        result_line=result_line,
        negative_lines=tuple(negative_lines),
        lines=tuple(lines),
    )


def s26_device_line(parsed):
    return 'S26 device="%s" cases=%d samples=%d wall_checks=%d' % (
        parsed.device,
        parsed.cases,
        parsed.samples,
        parsed.wall_checks,
    )


def verify_s26_device_line(line, parsed):
    """Require the S26 device row to repeat the exact S25 identity and counts."""
    match = _S26_DEVICE_RE.fullmatch(line)
    if match is None:
        raise OutputError("malformed S26 device line: %r" % line)
    device = match.group("device")
    if LLVMPIPE_DEVICE_RE.fullmatch(device) is None:
        raise OutputError("device is not llvmpipe: %r" % device)
    if device != parsed.device:
        raise OutputError(
            "mismatched device identity: S25 %r, S26 %r" % (parsed.device, device)
        )
    if int(match.group("cases")) != parsed.cases:
        raise OutputError("S26 cases do not match the S25 cases line")
    if int(match.group("samples")) != parsed.samples:
        raise OutputError("S26 samples do not match the S25 cases line")
    if int(match.group("wall_checks")) != parsed.wall_checks:
        raise OutputError("S26 wall_checks do not match the S25 cases line")
    return device
