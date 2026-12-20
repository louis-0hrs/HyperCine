#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Resolve the five #542 independent scalar-oracle deviations from the wrap steps.

The scalar CFHD 5-to-4 inversion in ``src/cpu/decode_spatial_scalar.cpp`` is
modelled from its documented arithmetic: the vertical stage is wide int32 until
the final S16, and the horizontal stage is position-dependent -- wrap at x=0,
saturating (SSE) at 1..post, wrapping short compound assignments at
post+1..n-2 and saturating at x=n-1. The model reproduces all 896 samples of
the three synthetic cases in ``tests/reference_scalar_inverse/synthetic_vectors.h``.

The five samples the independent reimplementation reported as deviations are
odd (second) outputs of a wrapping horizontal tail pair whose rounding step
``+4`` overflows signed 16 bits. The source's ``short`` compound assignment
wraps the sum (``wrap(32766 + 4) = -32766``, ``wrap(32767 + 4) = -32765``;
``floor >> 3`` gives -4096), while wide arithmetic gives +4096 and shifts the
result by +4096. The tool derives every cell's step trace, requires the
reported independent values to be exactly that one-step deviation, and fails
closed on source, vector or record drift.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
SOURCE_CPP = "src/cpu/decode_spatial_scalar.cpp"
VECTORS_HEADER = "tests/reference_scalar_inverse/synthetic_vectors.h"
RECORD_FILE = "docs/validation/ISSUE542_SCALAR_ORACLE_DERIVATION.md"
SCHEMA = "hypercine.issue542_scalar_oracle_derivation/1"
REQUIRED_RECORD_STRINGS = (
    "Issue #542 scalar-oracle derivation",
    "signed-narrowing/wrap",
    "decode_spatial_scalar.cpp",
    "synthetic_vectors.h",
    "wrap(32766 + 4)",
    "wrap(32767 + 4)",
    "scalar_inverse_oracle_derivation_contract",
    "ISSUE542-SELFTEST: PASS",
)
UNSANITIZED = (
    re.compile(r"(?:^|[^A-Za-z0-9_])[A-Za-z]:[\\/]"),
    re.compile(r"\\\\[A-Za-z0-9_.$-]+[\\/]"),
    re.compile(r"(?:^|[\s\"'=(:,])/(?:home|Users|mnt|media|Volumes|root|opt|srv|tmp)/"),
)
REFERENCE_PATH = re.compile(r"(?:^|[^A-Za-z0-9_.-])(?:\./)?upstream(?:/|\\)")

# The five samples the independent scalar reimplementation reported as
# deviations: (case index, output index) -> its value.
REPORTED_DEVIATIONS = {
    (1, 327): -7164,
    (2, 27): 2048,
    (2, 91): 2048,
    (2, 155): 2048,
    (2, 219): 2048,
}
EXPECTED_COUNTS = {
    "cases": 3, "samples": 896, "derived_equal": 896,
    "independent_equal": 891, "independent_differing": 5,
}


class ContractError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ContractError(message)


def refuse_reference_path(relative, label):
    match = REFERENCE_PATH.search(relative)
    require(match is None,
            "%s: frozen reference-tree path is refused (%r)" % (label, relative))


def read_lf(path):
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return handle.read().replace("\r\n", "\n").replace("\r", "\n")


def load_source(tree, relative):
    refuse_reference_path(relative, "source file")
    path = tree / relative
    require(path.is_file(), "%s: missing source file" % relative)
    return read_lf(path)


def strip_comment(line):
    stripped = line.strip()
    if stripped.startswith("//") or stripped.startswith("*") or stripped.startswith("/*"):
        return ""
    for marker in ("//", "/*"):
        index = line.find(marker)
        if index >= 0:
            line = line[:index]
    return line


def norm(text):
    return re.sub(r"\s+", " ", text).strip()


def find_signature(lines, marker, rule):
    hits = []
    for number, raw in enumerate(lines, start=1):
        if marker in norm(strip_comment(raw)):
            hits.append(number)
    require(len(hits) == 1,
            "%s: expected one definition containing %r, found %d at %s"
            % (rule, marker, len(hits), hits))
    return hits[0]


def block_region(lines, start_line, label):
    depth = 0
    opened = False
    for number in range(start_line, len(lines) + 1):
        raw = strip_comment(lines[number - 1])
        depth += raw.count("{") - raw.count("}")
        if "{" in raw:
            opened = True
        if opened and depth <= 0:
            return start_line, number
    raise ContractError("%s: unbalanced braces after line %d" % (label, start_line))


def region_text(lines, start_line, end_line):
    parts, starts = [], []
    position = 0
    for number in range(start_line, end_line + 1):
        piece = norm(strip_comment(lines[number - 1]))
        if not piece:
            continue
        starts.append((position, number))
        parts.append(piece)
        position += len(piece) + 1
    return " ".join(parts), starts


def offset_line(starts, offset):
    line = starts[0][1]
    for position, number in starts:
        if position > offset:
            break
        line = number
    return line


def anchor_matches(joined, starts, anchor):
    wanted = norm(anchor)
    hits, start = [], 0
    while True:
        index = joined.find(wanted, start)
        if index < 0:
            break
        hits.append((offset_line(starts, index), index))
        start = index + 1
    return hits


def require_anchor(joined, starts, rule, anchor, expected=1, note=""):
    hits = anchor_matches(joined, starts, anchor)
    suffix = ("; " + note) if note else ""
    require(len(hits) == expected,
            "%s: anchor %r matched %d times, expected %d%s"
            % (rule, norm(anchor)[:96], len(hits), expected, suffix))
    return hits[0] if hits else (None, None)


def require_before(rule, first, second, label):
    require(first[1] < second[1],
            "%s: order drifted: %s" % (rule, label))


# --- the documented scalar model (wide Python integers) --------------------

def floor_shift(value, shift):
    """F(v,k): floor division, Python // is floor for negative ints."""
    return value // (1 << shift)


def saturate(value):
    """S(v): clamp to signed 16 bits."""
    return max(-32768, min(32767, value))


def wrap(value):
    """W(v): signed low16 bits, nonnegative modulo."""
    return ((value + 32768) % 65536) - 32768


def vertical_stage(low, high, ll_endpoint):
    """Wide-int32 vertical inverse; ll_endpoint is the band0/band2 pair quirk."""
    height = len(low)
    width = len(low[0])
    out = [[0] * width for _ in range(2 * height)]
    for y in range(height):
        source_y = y - 1 if ll_endpoint and y + 1 == height else y
        for x in range(width):
            l = low[source_y][x]
            h = high[y][x]
            if y == 0:
                b, c = low[1][x], low[2][x]
                e = floor_shift(11 * l - 4 * b + c + 4, 3)
                o = floor_shift(5 * l + 4 * b - c + 4, 3)
            elif y + 1 == height:
                b, c = low[source_y - 1][x], low[source_y - 2][x]
                e = floor_shift(5 * l + 4 * b - c + 4, 3)
                o = floor_shift(11 * l - 4 * b + c + 4, 3)
            else:
                a, c = low[y - 1][x], low[y + 1][x]
                e = l + floor_shift(a - c + 4, 3)
                o = l + floor_shift(c - a + 4, 3)
            out[2 * y][x] = saturate(floor_shift(e + h, 1))
            out[2 * y + 1][x] = saturate(floor_shift(o - h, 1))
    return out


def horizontal_row(low, high, wide_tail_odd=False):
    """Position-dependent horizontal inverse on one vertical-output row pair.

    ``wide_tail_odd`` models the one-step deviation the independent scalar
    reimplementation reports: the odd tail pair rounds ``+4`` in wide
    arithmetic instead of wrapping the ``short`` compound assignment.
    """
    n = len(low)
    post = 8 * ((n - 1) // 8)
    result = []
    for x in range(n):
        l, h = low[x], high[x]
        if x == 0:
            e = floor_shift(floor_shift(11 * l - 4 * low[1] + low[2] + 4, 3) + h, 1)
            o = floor_shift(floor_shift(5 * l + 4 * low[1] - low[2] + 4, 3) - h, 1)
            result.append(wrap(e))
            result.append(wrap(o))
        elif x == n - 1:
            e = floor_shift(floor_shift(5 * l + 4 * low[x - 1] - low[x - 2] + 4, 3) + h, 1)
            o = floor_shift(floor_shift(11 * l - 4 * low[x - 1] + low[x - 2] + 4, 3) - h, 1)
            result.append(saturate(e))
            result.append(saturate(o))
        elif x <= post:
            for sign in (1, -1):
                if sign == 1:
                    v = saturate(low[x - 1] - low[x + 1])
                else:
                    v = saturate(low[x + 1] - low[x - 1])
                v = floor_shift(saturate(v + 4), 3)
                v = saturate(v + l)
                v = saturate(v + sign * h)
                result.append(saturate(floor_shift(v, 1)))
        else:
            for sign in (1, -1):
                if sign == 1:
                    v = wrap(low[x - 1] - low[x + 1])
                else:
                    v = wrap(wrap(-low[x - 1]) + low[x + 1])
                if sign == -1 and wide_tail_odd:
                    v = floor_shift(v + 4, 3)
                else:
                    v = floor_shift(wrap(v + 4), 3)
                v = wrap(v + l)
                v = wrap(v + sign * h)
                result.append(saturate(floor_shift(v, 1)))
    return result


def derive_case(inputs, width, height, wide_tail_odd=False):
    """Return (strips, output) for one fixture; strips[0]/[1] feed horizontal."""
    planes = []
    for band in range(4):
        values = inputs[band]
        require(len(values) == width * height,
                "vector input length mismatch for band %d" % band)
        planes.append([values[y * width:(y + 1) * width] for y in range(height)])
    strips = [
        vertical_stage(planes[0], planes[2], True),
        vertical_stage(planes[1], planes[3], False),
    ]
    output = []
    for row in range(2 * height):
        output.extend(horizontal_row(strips[0][row], strips[1][row], wide_tail_odd))
    return strips, output


def tail_trace(low, high, x, lane):
    """Step-by-step trace of one wrapping horizontal tail cell (x > post)."""
    n = len(low)
    post = 8 * ((n - 1) // 8)
    require(post < x < n - 1, "cell is not a wrapping tail interior")
    l, h = low[x], high[x]
    sign = 1 if lane == "even" else -1
    steps = []
    if sign == 1:
        v = wrap(low[x - 1] - low[x + 1])
        steps.append({"op": "wrap(low[x-1]-low[x+1])", "value": v})
    else:
        negated = wrap(-low[x - 1])
        steps.append({"op": "wrap(-low[x-1])", "value": negated})
        v = wrap(negated + low[x + 1])
        steps.append({"op": "wrap(v+low[x+1])", "value": v})
    wide_round = v + 4
    wrapped_round = wrap(wide_round)
    steps.append({"op": "wrap(v+4)", "value": wrapped_round})
    shifted = floor_shift(wrapped_round, 3)
    steps.append({"op": "floor_shift(v,3)", "value": shifted})
    added = wrap(shifted + l)
    steps.append({"op": "wrap(v+low[x])", "value": added})
    corrected = wrap(added + sign * h)
    steps.append({"op": "wrap(v%+d*high[x])" % sign, "value": corrected})
    halved = floor_shift(corrected, 1)
    steps.append({"op": "floor_shift(v,1)", "value": halved})
    result = saturate(halved)
    steps.append({"op": "saturate(v)", "value": result})
    wide_shifted = floor_shift(wide_round, 3)
    wide_result = saturate(floor_shift(
        wrap(wrap(wide_shifted + l) + sign * h), 1))
    return {
        "horizontal_x": x,
        "post": post,
        "branch": "wrap_tail",
        "lane": lane,
        "low_prev": low[x - 1],
        "low": l,
        "low_next": low[x + 1],
        "high": h,
        "steps": steps,
        "wide_plus4": wide_round,
        "wrapped_plus4": wrapped_round,
        "wrapped_shift": shifted,
        "wide_shift": wide_shifted,
        "expected": result,
        "wide_rounding_value": wide_result,
        "difference": wide_result - result,
    }


# --- source and header checks ---------------------------------------------

def check_primitives(lines, record):
    rule = "narrowing-primitives"
    joined, starts = region_text(lines, 1, len(lines))
    floor_line = require_anchor(
        joined, starts, rule,
        "return static_cast<std::int32_t>(v >= 0 ? v / d : -((-std::int64_t(v) + d - 1) / d));",
        note="floor_shift must floor negative values explicitly")
    saturate_line = require_anchor(
        joined, starts, rule,
        "return static_cast<std::int16_t>(std::max(-32768, std::min(32767, v)));",
        note="saturate must clamp to signed 16 bits")
    wrap_line = require_anchor(
        joined, starts, rule,
        "auto r = v % 65536; if (r < 0) r += 65536; return "
        "static_cast<std::int16_t>(r >= 32768 ? r - 65536 : r);",
        note="wrap must take the signed low 16 bits")
    record["primitives"] = {
        "floor_shift_line": floor_line[0],
        "saturate_line": saturate_line[0],
        "wrap_line": wrap_line[0],
    }


def check_vertical(lines, record):
    rule = "vertical-stage"
    line = find_signature(
        lines, "void vertical(SignedPlaneView low, SignedPlaneView high, std::uint32_t y,",
        rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    source_y = require_anchor(
        joined, starts, rule,
        "const auto source_y = original_ll_endpoint && y+1 == low.height ? y-1 : y;",
        note="the LL endpoint one-row shift must remain explicit")
    pair = require_anchor(
        joined, starts, rule, "const auto l = at(low, x, source_y), h = at(high, x, y);")
    top_branch = require_anchor(joined, starts, rule, "if (y == 0) {")
    top_even = require_anchor(joined, starts, rule, "e = floor_shift(11*l - 4*b + c + 4, 3);")
    top_odd = require_anchor(joined, starts, rule, "o = floor_shift(5*l + 4*b - c + 4, 3);")
    bottom_branch = require_anchor(joined, starts, rule, "} else if (y + 1 == low.height) {")
    bottom_taps = require_anchor(
        joined, starts, rule,
        "const auto b = at(low, x, source_y-1), c = at(low, x, source_y-2);")
    bottom_even = require_anchor(joined, starts, rule, "e = floor_shift(5*l + 4*b - c + 4, 3);")
    bottom_odd = require_anchor(joined, starts, rule, "o = floor_shift(11*l - 4*b + c + 4, 3);")
    interior_branch = require_anchor(joined, starts, rule, "} else {")
    interior_even = require_anchor(joined, starts, rule, "e = l + floor_shift(a-c+4, 3);")
    interior_odd = require_anchor(joined, starts, rule, "o = l + floor_shift(c-a+4, 3);")
    store_even = require_anchor(joined, starts, rule, "even[x] = saturate(floor_shift(e+h, 1));")
    store_odd = require_anchor(joined, starts, rule, "odd[x] = saturate(floor_shift(o-h, 1));")
    require("wrap(" not in joined,
            "%s: the vertical stage must stay wide int32 until the final S16" % rule)
    require_before(rule, source_y, bottom_branch, "source_y must precede the endpoint branch")
    require_before(rule, bottom_branch, bottom_taps, "endpoint taps must follow the branch")
    require_before(rule, top_odd, bottom_branch, "the top border must precede the interior")
    require_before(rule, interior_odd, store_even, "the interior must precede the stores")
    record["vertical"] = {
        "signature_line": line,
        "region": [first, last],
        "source_y_line": source_y[0],
        "pair_line": pair[0],
        "top_branch_line": top_branch[0],
        "top_even_line": top_even[0],
        "top_odd_line": top_odd[0],
        "bottom_branch_line": bottom_branch[0],
        "bottom_taps_line": bottom_taps[0],
        "bottom_even_line": bottom_even[0],
        "bottom_odd_line": bottom_odd[0],
        "interior_branch_line": interior_branch[0],
        "interior_even_line": interior_even[0],
        "interior_odd_line": interior_odd[0],
        "store_even_line": store_even[0],
        "store_odd_line": store_odd[0],
        "contains_wrap": False,
    }


def check_horizontal(lines, record):
    rule = "horizontal-stage"
    line = find_signature(
        lines, "void horizontal(const std::int16_t* low, const std::int16_t* high,",
        rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    post = require_anchor(joined, starts, rule, "const auto post = (last / 8) * 8;")
    left_branch = require_anchor(joined, starts, rule, "if (x == 0) {")
    left_even = require_anchor(
        joined, starts, rule,
        "e = floor_shift(floor_shift(11*l - 4*low[1] + low[2] + 4, 3)+h, 1);")
    left_odd = require_anchor(
        joined, starts, rule,
        "o = floor_shift(floor_shift(5*l + 4*low[1] - low[2] + 4, 3)-h, 1);")
    left_store = require_anchor(joined, starts, rule, "out[0] = wrap(e); out[1] = wrap(o);")
    last_branch = require_anchor(joined, starts, rule, "} else if (x == last) {")
    last_even = require_anchor(
        joined, starts, rule,
        "e = floor_shift(floor_shift(5*l + 4*low[x-1] - low[x-2] + 4, 3)+h, 1);")
    last_odd = require_anchor(
        joined, starts, rule,
        "o = floor_shift(floor_shift(11*l - 4*low[x-1] + low[x-2] + 4, 3)-h, 1);")
    last_store = require_anchor(
        joined, starts, rule, "out[2*x] = saturate(e); out[2*x+1] = saturate(o);")
    saturate_branch = require_anchor(joined, starts, rule, "} else if (x <= post) {")
    saturate_even = require_anchor(
        joined, starts, rule,
        "e = floor_shift(saturate(std::int32_t(saturate(low[x-1]-low[x+1]))+4), 3);")
    saturate_odd = require_anchor(
        joined, starts, rule,
        "o = floor_shift(saturate(std::int32_t(saturate(low[x+1]-low[x-1]))+4), 3);")
    saturate_out_even = require_anchor(
        joined, starts, rule,
        "out[2*x] = static_cast<std::int16_t>(floor_shift(saturate(std::int32_t(saturate(e+l))+h), 1));")
    saturate_out_odd = require_anchor(
        joined, starts, rule,
        "out[2*x+1] = static_cast<std::int16_t>(floor_shift(saturate(std::int32_t(saturate(o+l))-h), 1));")
    wrap_branch = require_anchor(joined, starts, rule, "} else {")
    wrap_even = require_anchor(
        joined, starts, rule,
        "e = floor_shift(wrap(std::int32_t(wrap(low[x-1]-low[x+1]))+4), 3);")
    wrap_odd = require_anchor(
        joined, starts, rule,
        "o = floor_shift(wrap(std::int32_t(wrap(std::int32_t(wrap(-std::int32_t(low[x-1])))+low[x+1]))+4), 3);")
    wrap_out_even = require_anchor(
        joined, starts, rule,
        "out[2*x] = static_cast<std::int16_t>(floor_shift(wrap(std::int32_t(wrap(e+l))+h), 1));")
    wrap_out_odd = require_anchor(
        joined, starts, rule,
        "out[2*x+1] = static_cast<std::int16_t>(floor_shift(wrap(std::int32_t(wrap(o+l))-h), 1));")
    require_before(rule, post, saturate_branch, "post must precede the saturating branch")
    require_before(rule, left_store, last_branch, "left border must precede the right border")
    require_before(rule, last_store, saturate_branch, "right border must precede the tail split")
    require_before(rule, saturate_branch, saturate_even, "saturating branch anchor order")
    require_before(rule, saturate_out_odd, wrap_branch, "saturating branch must precede the wrap branch")
    require_before(rule, wrap_branch, wrap_even, "wrap branch anchor order")
    require_before(rule, wrap_branch, wrap_out_odd, "wrap branch anchor order")
    # The saturating branch must not wrap and the wrapping branch must not saturate
    # its rounding step: each written form is one of four distinct anchors.
    saturate_region = joined[saturate_branch[1]:wrap_branch[1]]
    require("wrap(" not in saturate_region,
            "%s: the saturating branch must not wrap" % rule)
    require("wrap(v+4)" not in saturate_region, "%s: wrap in saturating branch" % rule)
    wrap_region = joined[wrap_branch[1]:]
    require("saturate(std::int32_t(saturate(" not in wrap_region,
            "%s: the wrapping branch must not saturate its stages" % rule)
    record["horizontal"] = {
        "signature_line": line,
        "region": [first, last],
        "post_line": post[0],
        "left_branch_line": left_branch[0],
        "left_even_line": left_even[0],
        "left_odd_line": left_odd[0],
        "left_store_line": left_store[0],
        "last_branch_line": last_branch[0],
        "last_even_line": last_even[0],
        "last_odd_line": last_odd[0],
        "last_store_line": last_store[0],
        "saturate_branch_line": saturate_branch[0],
        "saturate_even_line": saturate_even[0],
        "saturate_odd_line": saturate_odd[0],
        "saturate_out_even_line": saturate_out_even[0],
        "saturate_out_odd_line": saturate_out_odd[0],
        "wrap_branch_line": wrap_branch[0],
        "wrap_even_line": wrap_even[0],
        "wrap_odd_line": wrap_odd[0],
        "wrap_out_even_line": wrap_out_even[0],
        "wrap_out_odd_line": wrap_out_odd[0],
    }


def check_compose(lines, record):
    rule = "stage-compose"
    line = find_signature(
        lines, "SpatialStageResult InverseWavelet5To4(const std::array<SpatialBandInput, 4>& input,",
        rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    ll_call = require_anchor(
        joined, starts, rule, "vertical(input[0].plane, input[2].plane, y, le, lo, true);")
    lh_call = require_anchor(
        joined, starts, rule, "vertical(input[1].plane, input[3].plane, y, he, ho, false);")
    horizontal_call = require_anchor(
        joined, starts, rule, "horizontal(le, he, even, w); horizontal(lo, ho, odd, w);")
    padding_even = require_anchor(
        joined, starts, rule,
        "std::fill(even+2*w, even+output.plane.pitch/2, std::int16_t{0});")
    padding_odd = require_anchor(
        joined, starts, rule,
        "std::fill(odd+2*w, odd+output.plane.pitch/2, std::int16_t{0});")
    require_before(rule, ll_call, lh_call, "the LL pair must precede the LH pair")
    require_before(rule, lh_call, horizontal_call, "vertical calls must precede horizontal")
    require_before(rule, horizontal_call, padding_even, "horizontal must precede the padding zero-fill")
    record["compose"] = {
        "signature_line": line,
        "region": [first, last],
        "vertical_ll_line": ll_call[0],
        "vertical_lh_line": lh_call[0],
        "horizontal_line": horizontal_call[0],
        "padding_even_line": padding_even[0],
        "padding_odd_line": padding_odd[0],
    }


def split_top_level(text):
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def strip_braces(text):
    text = text.strip()
    require(text.startswith("{") and text.endswith("}"),
            "vector records must be brace initialisers")
    return text[1:-1]


def parse_vectors(text):
    """Parse the three ScalarSynthetic cases from the checked-in header."""
    marker = "inline const std::vector<Case> cases{"
    index = text.find(marker)
    require(index >= 0, "synthetic_vectors.h: cases initialiser missing")
    start = index + len(marker) - 1
    depth = 0
    end = None
    for position in range(start, len(text)):
        if text[position] == "{":
            depth += 1
        elif text[position] == "}":
            depth -= 1
            if depth == 0:
                end = position
                break
    require(end is not None, "synthetic_vectors.h: unbalanced cases initialiser")
    entries = split_top_level(text[start + 1:end])
    cases = []
    for entry in entries:
        fields = split_top_level(strip_braces(entry))
        require(len(fields) == 4, "synthetic_vectors.h: malformed case record")
        width, height = int(fields[0]), int(fields[1])
        bands = [part.strip() for part in split_top_level(strip_braces(fields[2]))]
        require(len(bands) == 4, "synthetic_vectors.h: expected four input bands")
        inputs = []
        for band in bands:
            values = [int(v) for v in strip_braces(band).split(",") if v.strip()]
            require(len(values) == width * height,
                    "synthetic_vectors.h: input band length differs from geometry")
            inputs.append(values)
        expected = [int(v) for v in strip_braces(fields[3]).split(",") if v.strip()]
        require(len(expected) == 4 * width * height,
                "synthetic_vectors.h: expected length differs from geometry")
        cases.append({"width": width, "height": height,
                      "inputs": inputs, "expected": expected})
    return cases


def derive_record(tree):
    cpp_text = load_source(tree, SOURCE_CPP)
    vectors_text = load_source(tree, VECTORS_HEADER)
    refuse_reference_path(RECORD_FILE, "documentation record")
    record_path = tree / RECORD_FILE
    require(record_path.is_file(), "%s: missing documentation record" % RECORD_FILE)
    document_text = read_lf(record_path)

    record = {
        "schema": SCHEMA,
        "issue": 542,
        "sources": {
            SOURCE_CPP: {
                "path": SOURCE_CPP,
                "sha256": hashlib.sha256(cpp_text.encode("utf-8")).hexdigest(),
                "lines": len(cpp_text.splitlines()),
            },
            VECTORS_HEADER: {
                "path": VECTORS_HEADER,
                "sha256": hashlib.sha256(vectors_text.encode("utf-8")).hexdigest(),
                "lines": len(vectors_text.splitlines()),
            },
            RECORD_FILE: {
                "path": RECORD_FILE,
                "sha256": hashlib.sha256(document_text.encode("utf-8")).hexdigest(),
                "lines": len(document_text.splitlines()),
            },
        },
    }
    lines = cpp_text.split("\n")
    check_primitives(lines, record)
    check_vertical(lines, record)
    check_horizontal(lines, record)
    check_compose(lines, record)
    check_documentation_text(document_text)

    cases = parse_vectors(vectors_text)
    require(len(cases) == 3, "synthetic_vectors.h: expected three cases")
    case_records = []
    deviations = []
    for case_index, case in enumerate(cases):
        width, height = case["width"], case["height"]
        strips, derived = derive_case(case["inputs"], width, height)
        expected = case["expected"]
        require(len(derived) == len(expected),
                "synthetic vector: derived output length differs")
        differing = [index for index, (a, b) in enumerate(zip(derived, expected)) if a != b]
        require(not differing,
                "synthetic vector: derived model differs at case %d indices %s"
                % (case_index, differing[:8]))
        _strips, independent = derive_case(case["inputs"], width, height,
                                            wide_tail_odd=True)
        independent_diffs = {
            index: value for index, value in enumerate(independent)
            if value != expected[index]
        }
        reported = {index: value for (ci, index), value in REPORTED_DEVIATIONS.items()
                    if ci == case_index}
        require(independent_diffs == reported,
                "independent model: case %d differs at %s, reported %s"
                % (case_index, sorted(independent_diffs.items()), sorted(reported.items())))
        case_records.append({
            "case": case_index,
            "width": width,
            "height": height,
            "samples": len(expected),
            "derived_equal": len(expected) - len(differing),
            "derived_differing": len(differing),
            "independent_equal": len(expected) - len(independent_diffs),
            "independent_differing": len(independent_diffs),
        })
        for index in sorted(independent_diffs):
            output_row, output_column = divmod(index, 2 * width)
            x, lane_index = divmod(output_column, 2)
            lane = "even" if lane_index == 0 else "odd"
            trace = tail_trace(strips[0][output_row], strips[1][output_row], x, lane)
            require(trace["expected"] == expected[index],
                    "derivation trace: cell %d differs from the expected vector" % index)
            require(trace["wide_rounding_value"] == independent_diffs[index],
                    "derivation trace: wide rounding does not reproduce the independent value")
            record_deviation = {
                "case": case_index,
                "width": width,
                "height": height,
                "index": index,
                "output_row": output_row,
                "output_column": output_column,
                "expected": expected[index],
                "independent": independent_diffs[index],
                "difference": independent_diffs[index] - expected[index],
            }
            record_deviation.update(trace)
            deviations.append(record_deviation)

    require(len(case_records) == EXPECTED_COUNTS["cases"],
            "synthetic vectors: unexpected case count")
    total = sum(item["samples"] for item in case_records)
    derived_equal = sum(item["derived_equal"] for item in case_records)
    independent_equal = sum(item["independent_equal"] for item in case_records)
    independent_differing = sum(item["independent_differing"] for item in case_records)
    require(total == EXPECTED_COUNTS["samples"]
            and derived_equal == EXPECTED_COUNTS["derived_equal"]
            and independent_equal == EXPECTED_COUNTS["independent_equal"]
            and independent_differing == EXPECTED_COUNTS["independent_differing"],
            "synthetic vectors: sample counts drifted")
    require(len(deviations) == EXPECTED_COUNTS["independent_differing"],
            "derivation: expected exactly five reported deviations")
    require(all(item["difference"] == 4096 for item in deviations),
            "derivation: every deviation must shift the result by exactly +4096")
    require(all(item["wrapped_shift"] == -4096 and item["wide_shift"] == 4096
                for item in deviations),
            "derivation: the rounding step must wrap -4096 versus wide +4096")
    record["model"] = {
        "cases": case_records,
        "samples": total,
        "derived_equal": derived_equal,
        "independent_equal": independent_equal,
        "independent_differing": independent_differing,
    }
    record["deviations"] = deviations
    record["independent_model"] = {
        "rule": "odd wrapping tail pair rounds +4 in wide arithmetic instead of short wrap",
        "differs_at": sorted(REPORTED_DEVIATIONS),
        "matches_reported": True,
        "difference": 4096,
    }
    record["resolution"] = (
        "expected values follow the signed 16-bit short compound assignment; "
        "the five independent values are the same pipeline with the odd tail "
        "+4 rounding computed wide (time saved: 0; a one-step narrowing omission)")
    check_machine_record(record)
    return record


def check_documentation_text(text):
    refuse_record_text(text, "documentation record")
    for marker in REQUIRED_RECORD_STRINGS:
        require(marker in text,
                "documentation record: missing required marker %r" % marker)


def refuse_record_text(text, label):
    for pattern in UNSANITIZED:
        match = pattern.search(text)
        require(match is None,
                "%s: unsanitized host path in %r"
                % (label, match.group(0) if match else ""))
    match = REFERENCE_PATH.search(text)
    require(match is None,
            "%s: frozen reference-tree path is refused in %r"
            % (label, match.group(0) if match else ""))


def check_machine_record(record):
    require(isinstance(record, dict) and record.get("schema") == SCHEMA,
            "machine record: unknown schema")
    refuse_record_text(json.dumps(record, sort_keys=True), "machine record")


def resolve_tree(root):
    if root is not None:
        return Path(root).resolve()
    return Path(os.environ.get("ISSUE542_ROOT", str(REPO))).resolve()


def validate(root=None):
    return derive_record(resolve_tree(root))


def mutation_cases():
    cpp, header, record = SOURCE_CPP, VECTORS_HEADER, RECORD_FILE
    return (
        ("narrowing-primitives: wrap changed to saturate", cpp,
         "return static_cast<std::int16_t>(r >= 32768 ? r - 65536 : r);",
         "return static_cast<std::int16_t>(std::max(-32768, std::min(32767, r)));",
         "narrowing-primitives"),
        ("narrowing-primitives: floor_shift truncates negatives", cpp,
         "return static_cast<std::int32_t>(v >= 0 ? v / d : -((-std::int64_t(v) + d - 1) / d));",
         "return static_cast<std::int32_t>(v / d);", "narrowing-primitives"),
        ("vertical-stage: LL endpoint shift removed", cpp,
         "const auto source_y = original_ll_endpoint && y+1 == low.height ? y-1 : y;",
         "const auto source_y = y;", "vertical-stage"),
        ("vertical-stage: wrap sneaks into the vertical stage", cpp,
         "even[x] = saturate(floor_shift(e+h, 1));",
         "even[x] = wrap(floor_shift(e+h, 1));", "vertical-stage"),
        ("horizontal-stage: wrap branch +4 unwrapped", cpp,
         "e = floor_shift(wrap(std::int32_t(wrap(low[x-1]-low[x+1]))+4), 3);",
         "e = floor_shift(std::int32_t(wrap(low[x-1]-low[x+1]))+4, 3);",
         "horizontal-stage"),
        ("horizontal-stage: odd wrap branch +4 unwrapped", cpp,
         "o = floor_shift(wrap(std::int32_t(wrap(std::int32_t(wrap(-std::int32_t(low[x-1])))+low[x+1]))+4), 3);",
         "o = floor_shift(std::int32_t(wrap(std::int32_t(wrap(-std::int32_t(low[x-1])))+low[x+1]))+4, 3);",
         "horizontal-stage"),
        ("horizontal-stage: saturating branch made wrapping", cpp,
         "e = floor_shift(saturate(std::int32_t(saturate(low[x-1]-low[x+1]))+4), 3);",
         "e = floor_shift(wrap(std::int32_t(wrap(low[x-1]-low[x+1]))+4), 3);",
         "horizontal-stage"),
        ("horizontal-stage: left border wrap dropped", cpp,
         "out[0] = wrap(e); out[1] = wrap(o);",
         "out[0] = saturate(e); out[1] = saturate(o);", "horizontal-stage"),
        ("horizontal-stage: right border saturate dropped", cpp,
         "out[2*x] = saturate(e); out[2*x+1] = saturate(o);",
         "out[2*x] = wrap(e); out[2*x+1] = wrap(o);", "horizontal-stage"),
        ("horizontal-stage: post boundary shifted", cpp,
         "const auto post = (last / 8) * 8;",
         "const auto post = (last / 8) * 8 + 8;", "horizontal-stage"),
        ("stage-compose: LL endpoint call made symmetric", cpp,
         "vertical(input[0].plane, input[2].plane, y, le, lo, true);",
         "vertical(input[0].plane, input[2].plane, y, le, lo, false);",
         "stage-compose"),
        ("stage-compose: horizontal lanes swapped", cpp,
         "horizontal(le, he, even, w); horizontal(lo, ho, odd, w);",
         "horizontal(lo, ho, even, w); horizontal(le, he, odd, w);",
         "stage-compose"),
        ("stage-compose: output padding zero-fill removed", cpp,
         "std::fill(even+2*w, even+output.plane.pitch/2, std::int16_t{0});",
         "std::fill(even+2*w, even+output.plane.pitch/2, std::int16_t{1});",
         "stage-compose"),
        ("synthetic vectors: one expected sample altered", header,
         "-11260", "-11259", "synthetic vector"),
        ("documentation record: reference-tree path quoted", record, None,
         "\nReference path: `upstream/Codec/InvertHorizontalStrip16s.c`\n",
         "frozen reference-tree path"),
        ("documentation record: unsanitized host path", record, None,
         "\nLocal output: `" + "C:" + chr(92) + "work" + chr(92) + "golden`\n",
         "unsanitized host path"),
        ("documentation record: required marker dropped", record,
         "signed-narrowing/wrap", "signed narrowing and wrap",
         "missing required marker"),
    )


def apply_file_mutation(case_root, case):
    name, relative, old, new, _expected = case
    path = case_root / relative
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if old is None:
        text = text + new
    else:
        count = text.count(old)
        if relative == RECORD_FILE and name.endswith("required marker dropped"):
            require(count >= 1, "self-test: mutation anchor missing in %s" % relative)
            text = text.replace(old, new)
        else:
            require(count == 1,
                    "self-test: mutation anchor matched %d times in %s" % (count, relative))
            text = text.replace(old, new, 1)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def self_test(root=None):
    tree = resolve_tree(root)
    files = (SOURCE_CPP, VECTORS_HEADER, RECORD_FILE)
    for relative in files:
        refuse_reference_path(relative, "self-test source")
        require((tree / relative).is_file(), "self-test: missing %s" % relative)
    failures = 0
    cases = mutation_cases()
    with tempfile.TemporaryDirectory(prefix="issue542-selftest-control-") as directory:
        control = Path(directory)
        for relative in files:
            destination = control / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tree / relative, destination)
        try:
            derive_record(control)
        except (OSError, ContractError) as error:
            print("ISSUE542-SELFTEST: FAIL control rejected: %s" % error)
            return 1
        print("ISSUE542-SELFTEST: control accepted")
    for index, case in enumerate(cases, start=1):
        name, _relative, _old, _new, expected = case
        with tempfile.TemporaryDirectory(prefix="issue542-selftest-%02d-" % index) as directory:
            case_root = Path(directory)
            for relative in files:
                destination = case_root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(tree / relative, destination)
            try:
                apply_file_mutation(case_root, case)
                derive_record(case_root)
            except ContractError as error:
                if expected in str(error):
                    print("ISSUE542-SELFTEST: case %02d %r refused: %s"
                          % (index, name, str(error)[:160]))
                else:
                    failures += 1
                    print("ISSUE542-SELFTEST: WRONG-REASON case %02d %r: got %r, expected %r"
                          % (index, name, str(error)[:160], expected))
            except OSError as error:
                failures += 1
                print("ISSUE542-SELFTEST: WRONG-REASON case %02d %r: %s"
                      % (index, name, error))
            else:
                failures += 1
                print("ISSUE542-SELFTEST: SURVIVED case %02d %r" % (index, name))
    machine = ("machine record: reference-tree path quoted",
               "frozen reference-tree path")
    record = derive_record(tree)
    mutated = json.loads(json.dumps(record))
    mutated["sources"][SOURCE_CPP]["path"] = "upstream/Codec/spatial.c"
    try:
        check_machine_record(mutated)
    except ContractError as error:
        if machine[1] in str(error):
            print("ISSUE542-SELFTEST: case %02d %r refused: %s"
                  % (len(cases) + 1, machine[0], str(error)[:160]))
        else:
            failures += 1
            print("ISSUE542-SELFTEST: WRONG-REASON case %02d %r: got %r, expected %r"
                  % (len(cases) + 1, machine[0], str(error)[:160], machine[1]))
    else:
        failures += 1
        print("ISSUE542-SELFTEST: SURVIVED case %02d %r" % (len(cases) + 1, machine[0]))
    total = len(cases) + 1
    if failures:
        print("ISSUE542-SELFTEST: FAIL (%d of %d cases not refused for their stated reason)"
              % (failures, total))
        return 1
    print("ISSUE542-SELFTEST: PASS (%d cases refused for their stated reason)" % total)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=None,
                        help="tree root (default: ISSUE542_ROOT or this repository)")
    parser.add_argument("--check", action="store_true",
                        help="validate the tree and its records (default)")
    parser.add_argument("--self-test", action="store_true",
                        help="prove every mutation is refused, one at a time")
    args = parser.parse_args(argv)
    if args.self_test:
        try:
            return self_test(args.root)
        except (OSError, ContractError) as error:
            print("ISSUE542-SELFTEST: FAIL %s" % error)
            return 1
    try:
        record = validate(args.root)
    except (OSError, ContractError, KeyError, TypeError) as error:
        print("Issue #542 scalar-oracle derivation invalid: %s" % error, file=sys.stderr)
        return 1
    print(json.dumps(dict(status="CONTRACT_VALID", **record), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
