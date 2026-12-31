#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Re-derive the RCA-195 band-0 producer relation from the task-graph source.

The #195 S4 slice publishes the relation that ``DecodeTaskGraph::validate()``,
``admitted_input()``, ``publish_plane()`` and ``input_plane()`` enforce in
``src/core/decode_task_graph.*`` as a fail-closed contract. Every guard is
matched structurally (whitespace-normalised, comment-stripped). Source derivation
tolerates line movement. Committed validation also requires the current LF hashes,
line counts and model totals in the documented receipt. Both the documentation record and the machine record are refused if
they cite a path in the frozen reference tree. A contract failure exits 1.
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
SOURCE_CPP = "src/core/decode_task_graph.cpp"
SOURCE_H = "src/core/decode_task_graph.h"
SOURCE_FILES = (SOURCE_CPP, SOURCE_H)
RECORD_FILE = "docs/validation/RCA195_BAND0_PRODUCER_RELATION.md"
SCHEMA = "hypercine.rca195_band0_producer_relation/1"
REQUIRED_RECORD_STRINGS = (
    "RCA-195 band-0 producer relation",
    "DecodeTaskGraph::validate",
    "admitted_input",
    "publish_plane",
    "input_plane",
    "TaskKey",
    "test_rca195_band0_relation_contract",
    "RCA195-SELFTEST: PASS",
)
UNSANITIZED = (
    re.compile(r"[A-Za-z]:[\\/]"),
    re.compile(r"\\\\[A-Za-z0-9_.$-]+[\\/]"),
    re.compile(r"(?:^|[\s\"'=(:,])/(?:home|Users|mnt|media|Volumes|root|opt|srv|tmp)/"),
)
REFERENCE_PATH = re.compile(r"(?:^|[^A-Za-z0-9_.-])(?:\./)?upstream(?:/|\\)")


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
            % (rule, norm(anchor)[:72], len(hits), expected, suffix))
    return hits[0] if hits else (None, None)


def require_before(rule, first, second, label):
    require(first[1] < second[1],
            "%s: order drifted: %s" % (rule, label))


def check_producer_binding(lines, record):
    """The constructor must store the same key-to-slot relation as validate()."""
    rule = "producer-binding"
    line = find_signature(lines, "DecodeTaskGraph::DecodeTaskGraph(Generation generation", rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    validated = require_anchor(
        joined, starts, rule,
        'if (validate(tasks, profile, generation, limits) != GraphError::None) '
        'throw std::invalid_argument("Invalid task graph");')
    binding = require_anchor(
        joined, starts, rule,
        "for (auto& task : tasks) { nodes_.emplace_back(); "
        "nodes_.back().task = std::move(task); } "
        "for (std::size_t i = 0; i < nodes_.size(); ++i) { "
        "const auto& inputs = nodes_[i].task.inputs; nodes_[i].remaining = inputs.size(); "
        "nodes_[i].sources.reserve(inputs.size()); "
        "for (std::size_t k = 0; k < inputs.size(); ++k) { "
        "const auto producer = std::find_if(nodes_.begin(), nodes_.end(), "
        "[&](const Node& n) { return n.task.key == inputs[k]; }); "
        'if (producer == nodes_.end()) throw std::invalid_argument("Invalid task graph"); '
        "producer->successors.push_back(i); "
        "nodes_[i].sources.push_back(static_cast<std::size_t>(producer - nodes_.begin())); } }",
        note="bind every declared input to its producer in input order")
    require_before(rule, validated, binding, "validate before building source slots")
    record["producer_binding"] = {
        "signature_line": line,
        "validated_line": validated[0],
        "build_line": binding[0],
    }


def check_input_slots(lines, record):
    rule = "input-slot"
    positions = {}
    for method, result, empty, suffix in (
            ("input", "BufferVersion", "{}", ""),
            ("input_published", "bool", "false", ".valid()")):
        signature = f"{result} DecodeTaskGraph::{method}(std::size_t node, std::size_t input) const"
        line = find_signature(lines, signature, rule)
        first, last = block_region(lines, line, SOURCE_CPP)
        joined, starts = region_text(lines, first, last)
        selected = require_anchor(
            joined, starts, rule,
            f"if (node >= nodes_.size() || input >= nodes_[node].sources.size()) return {empty}; "
            f"return admitted_input(nodes_[nodes_[node].sources[input]]){suffix};")
        positions[method] = selected[0]
    record["input_slots"] = positions


def check_cpp(lines, record):
    rule = "producer-existence"
    line = find_signature(
        lines, "GraphError DecodeTaskGraph::validate(const std::vector<TaskSpec>& tasks", rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    inputs = require_anchor(
        joined, starts, rule,
        "for (std::size_t i = 0; i < tasks.size(); ++i) { "
        "const auto& inputs = tasks[i].inputs; remaining[i] = inputs.size(); "
        "for (std::size_t k = 0; k < inputs.size(); ++k) { "
        "for (std::size_t j = 0; j < k; ++j)")
    lookup = require_anchor(
        joined, starts, rule,
        "const auto producer = std::find_if(tasks.begin(), tasks.end(), "
        "[&](const TaskSpec& t) { return t.key == inputs[k]; });",
        note="find the declared key in the complete task range")
    duplicate_key = require_anchor(
        joined, starts, rule,
        "if (tasks[i].key == tasks[j].key) return GraphError::InvalidGraph;")
    duplicate_edge = require_anchor(
        joined, starts, rule,
        "if (inputs[j] == inputs[k]) return GraphError::InvalidGraph;")
    missing_producer = require_anchor(
        joined, starts, rule,
        "if (producer == tasks.end()) return GraphError::InvalidGraph;")
    successor = require_anchor(
        joined, starts, rule,
        "successors[static_cast<std::size_t>(producer - tasks.begin())].push_back(i); } }")
    cycle = require_anchor(
        joined, starts, rule,
        "if (queue.size() != tasks.size()) return GraphError::InvalidGraph;")
    require_before(rule, inputs, duplicate_edge, "check every declared edge")
    require_before(rule, duplicate_edge, lookup,
                   "duplicate edge rejection must precede the producer lookup")
    require_before(rule, lookup, missing_producer,
                   "producer lookup must precede the missing-producer rejection")
    require_before(rule, missing_producer, successor, "reject a missing producer before wiring")
    require_before(rule, successor, cycle, "check cycles on the declared edges")
    record["validate"] = {
        "signature_line": line,
        "region": [first, last],
        "duplicate_key_line": duplicate_key[0],
        "duplicate_edge_line": duplicate_edge[0],
        "producer_lookup_line": lookup[0],
        "missing_producer_line": missing_producer[0],
        "successor_line": successor[0],
        "cycle_line": cycle[0],
    }

    check_producer_binding(lines, record)
    check_input_slots(lines, record)

    rule = "joint-admission"
    line = find_signature(
        lines, "BufferVersion DecodeTaskGraph::admitted_input(const Node& source) const", rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    precedence = require_anchor(
        joined, starts, rule, "if (stop_ || error_ != GraphError::None) return view;")
    acquire = require_anchor(
        joined, starts, rule,
        "const auto version = source.version.load(std::memory_order_acquire);")
    zero = require_anchor(joined, starts, rule, "if (version == 0) return view;")
    generation = require_anchor(
        joined, starts, rule,
        "if (!(source.published_generation == generation_)) return view;")
    payload = require_anchor(
        joined, starts, rule,
        "const void* data = source.payload.load(std::memory_order_relaxed); "
        "const auto bytes = source.payload_bytes.load(std::memory_order_relaxed);")
    joint = require_anchor(
        joined, starts, rule,
        "if (data == nullptr || bytes == 0 || source.owned_bytes.empty() || "
        "data != source.owned_bytes.data() || bytes != source.owned_bytes.size()) return view;")
    require_before(rule, precedence, acquire,
                   "the stop/error precedence must precede the acquire-load")
    require_before(rule, acquire, zero, "the acquire-load must precede the zero-version refusal")
    require_before(rule, zero, generation, "the zero-version refusal must precede the generation check")
    require_before(rule, generation, payload, "check the generation before reading the payload")
    require_before(rule, payload, joint, "compare the acquired address and length")
    record["admitted_input"] = {
        "signature_line": line,
        "region": [first, last],
        "precedence_line": precedence[0],
        "acquire_line": acquire[0],
        "zero_version_line": zero[0],
        "generation_line": generation[0],
        "joint_admission_line": joint[0],
    }

    rule = "plane-key"
    line = find_signature(
        lines, "bool DecodeTaskGraph::publish_plane(std::size_t node, const void* data", rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    target = require_anchor(
        joined, starts, "plane-publication",
        "if (node >= nodes_.size()) return false; Node& target = nodes_[node];")
    key = require_anchor(joined, starts, rule, "const TaskKey& key = target.task.key;")
    state = require_anchor(
        joined, starts, "plane-publication",
        "if (target.state != TaskState::Running || stop_ || error_ != GraphError::None) return false;")
    version = require_anchor(
        joined, starts, "plane-publication",
        "if (target.version.load(std::memory_order_relaxed) != 0) return false;")
    fields = require_anchor(
        joined, starts, "plane-publication",
        "if (data == nullptr || bytes == 0 || width == 0 || height == 0 || pitch == 0) return false;")
    extent = require_anchor(
        joined, starts, "plane-publication",
        "if (check_signed_plane(claimed, true, key.level == 4 || key.level == 2) "
        "!= PlaneStatus::Ok) return false;")
    budget = require_anchor(
        joined, starts, "plane-publication",
        "if (bytes > generation_budget_ || owned_budget_ > generation_budget_ - bytes) return false;")
    commit = require_anchor(
        joined, starts, "plane-publication", "if (!commit_copy_locked(target, data, bytes)) {")
    key_guard = require_anchor(
        joined, starts, rule,
        "if (key.channel > 2 || key.band > 3 || key.transform != 0 || "
        "(key.level != 2 && key.level != 4 && key.level != 5) || "
        "(key.level == 2 && key.band != 0)) return false;",
        note="the plane key guard changed")
    require_before("plane-publication", target, state, "check the selected publication target")
    require_before("plane-publication", state, version,
                   "the running/stop/error check must precede the version guard")
    require_before("plane-publication", version, fields, "check version before geometry")
    require_before(rule, fields, key, "check fields before reading the target key")
    require_before(rule, key, key_guard, "guard the selected task key")
    require_before("plane-key", key_guard, extent,
                   "the plane key guard must precede the extent guard")
    require_before("plane-key", extent, commit,
                   "the extent guard must precede the copy commit")
    require_before("plane-key", budget, commit,
                   "the budget guard must precede the copy commit")
    bounds_pattern = re.compile(
        r"key\.channel > (\d+) \|\| key\.band > (\d+) \|\| key\.transform != (\d+) \|\| "
        r"\(key\.level != (\d+) && key\.level != (\d+) && key\.level != (\d+)\) \|\| "
        r"\(key\.level == (\d+) && key\.band != (\d+)\)")
    match = bounds_pattern.search(joined)
    require(match is not None, "%s: cannot parse the plane key bounds" % rule)
    record["publish_plane"] = {
        "signature_line": line,
        "region": [first, last],
        "state_line": state[0],
        "version_line": version[0],
        "fields_line": fields[0],
        "key_line": key[0],
        "key_guard_line": key_guard[0],
        "extent_line": extent[0],
        "budget_line": budget[0],
        "commit_line": commit[0],
    }
    record["plane_key"] = {
        "max_channel": int(match.group(1)),
        "max_band": int(match.group(2)),
        "transform": int(match.group(3)),
        "levels": sorted({int(match.group(4)), int(match.group(5)),
                          int(match.group(6))}),
        "lowpass_level": int(match.group(7)),
        "lowpass_band": int(match.group(8)),
    }

    rule = "typed-plane"
    line = find_signature(
        lines, "PlaneView DecodeTaskGraph::input_plane(std::size_t node", rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    generation = require_anchor(
        joined, starts, rule, "if (!(expected.generation == generation_)) return empty;")
    stopped = require_anchor(
        joined, starts, rule, "if (stop_ || error_ != GraphError::None) return empty;")
    slot = require_anchor(
        joined, starts, rule,
        "if (node >= nodes_.size() || input >= nodes_[node].sources.size()) return empty;")
    source = require_anchor(
        joined, starts, rule, "const Node& source = nodes_[nodes_[node].sources[input]];")
    identity = require_anchor(
        joined, starts, rule,
        "if (source.task.key.channel != expected.channel || source.task.key.band != expected.band || "
        "source.task.key.level != expected.wavelet || source.task.key.transform != expected.transform || "
        "source.task.key.frame != expected.frame) return empty;",
        note="the typed read must bind the full TaskKey")
    admitted = require_anchor(
        joined, starts, rule, "const BufferVersion view = admitted_input(source);")
    extent = require_anchor(
        joined, starts, rule,
        "if (source.plane_width != expected.width || source.plane_height != expected.height || "
        "source.plane_pitch != expected.pitch || expected.width == 0 || expected.pitch == 0) return empty;")
    require_before(rule, slot, generation, "check node and input bounds first")
    require_before(rule, generation, stopped, "check generation before stop and error")
    require_before(rule, stopped, source, "check stop and error before selecting the source")
    require_before(rule, source, identity, "check the producer at the requested input")
    require_before(rule, identity, admitted,
                   "the key comparison must precede admitted_input()")
    require_before(rule, admitted, extent,
                   "the admitted_input() call must precede the extent guard")
    record["input_plane"] = {
        "signature_line": line,
        "region": [first, last],
        "generation_line": generation[0],
        "stopped_line": stopped[0],
        "source_line": source[0],
        "identity_line": identity[0],
        "admitted_input_line": admitted[0],
        "extent_line": extent[0],
    }


def check_header(lines, record):
    rule = "producer-relation"
    joined, starts = region_text(lines, 1, len(lines))
    equality = require_anchor(
        joined, starts, rule,
        "bool operator==(const TaskKey& b) const noexcept { return channel == b.channel && "
        "transform == b.transform && level == b.level && frame == b.frame && band == b.band; }",
        note="TaskKey equality must compare all five fields")
    untyped = require_anchor(
        joined, starts, rule, "BufferVersion input(std::size_t index) const;")
    typed_plane = require_anchor(
        joined, starts, rule,
        "PlaneView input_plane(std::size_t index, const PlaneIdentity& expected) const;")
    record["task_key"] = {
        "equality_line": equality[0],
        "untyped_input_declaration_line": untyped[0],
        "typed_plane_declaration_line": typed_plane[0],
    }


def plane_key_admitted(bounds, key):
    channel, transform, level, frame, band = key
    return (channel <= bounds["max_channel"]
            and band <= bounds["max_band"]
            and transform == bounds["transform"]
            and level in bounds["levels"]
            and not (level == bounds["lowpass_level"] and band != bounds["lowpass_band"]))


def describe_plane_space(bounds):
    admitted, refused = [], []
    for channel in range(bounds["max_channel"] + 2):
        for transform in range(bounds["transform"] + 2):
            for level in range(0, max(bounds["levels"]) + 2):
                for frame in range(2):
                    for band in range(bounds["max_band"] + 2):
                        key = (channel, transform, level, frame, band)
                        (admitted if plane_key_admitted(bounds, key) else refused).append(key)
    high_level = bounds["levels"][-1]
    examples = {
        "high_level_band0_admitted": plane_key_admitted(
            bounds, (0, 0, high_level, 0, 0)),
        "lowpass_level_band0_admitted": plane_key_admitted(
            bounds, (0, 0, bounds["lowpass_level"], 0, bounds["lowpass_band"])),
        "lowpass_level_highpass_refused": not plane_key_admitted(
            bounds, (0, 0, bounds["lowpass_level"], 0, bounds["lowpass_band"] + 1)),
        "foreign_channel_refused": not plane_key_admitted(
            bounds, (bounds["max_channel"] + 1, 0, high_level, 0, 0)),
        "foreign_transform_refused": not plane_key_admitted(
            bounds, (0, bounds["transform"] + 1, high_level, 0, 0)),
        "band_above_bound_refused": not plane_key_admitted(
            bounds, (0, 0, high_level, 0, bounds["max_band"] + 1)),
    }
    require(all(examples.values()),
            "plane-key: derived relation contradicts the expected band-0 examples")
    return dict(examined=len(admitted) + len(refused), admitted=len(admitted),
                refused=len(refused), examples=examples)


def validate_topology(keys, inputs):
    """Governed model of validate()'s key and edge relation."""
    if not keys or len(inputs) != len(keys):
        return False
    if len(set(keys)) != len(keys):
        return False
    index = {key: position for position, key in enumerate(keys)}
    for edges in inputs:
        if len(set(edges)) != len(edges):
            return False
        for key in edges:
            if key not in index:
                return False
    remaining = [len(edges) for edges in inputs]
    successors = [[] for _ in keys]
    for position, edges in enumerate(inputs):
        for key in edges:
            successors[index[key]].append(position)
    queue = [position for position, count in enumerate(remaining) if count == 0]
    for node in queue:
        for successor in successors[node]:
            remaining[successor] -= 1
            if remaining[successor] == 0:
                queue.append(successor)
    return len(queue) == len(keys)


def describe_producer_relation():
    band0 = (0, 0, 5, 0, 0)
    band1 = (0, 0, 5, 0, 1)
    lowpass = (0, 0, 4, 0, 0)
    other_channel = (1, 0, 5, 0, 0)
    cases = (
        ("single_producer_no_edges", [band0], [[]], True),
        ("consumer_names_declared_band0_producer", [band0, lowpass], [[], [band0]], True),
        ("consumer_names_undeclared_band0_producer", [band1, lowpass], [[], [band0]], False),
        ("consumer_names_another_channels_band0", [other_channel, lowpass], [[], [band0]], False),
        ("consumer_repeats_a_band0_input", [band0, lowpass], [[], [band0, band0]], False),
        ("duplicate_task_keys", [band0, band0], [[], []], False),
        ("cycle_between_band0_and_lowpass", [band0, lowpass], [[lowpass], [band0]], False),
        ("consumer_declares_lowpass_before_band0_by_key_still_valid",
         [band0, lowpass, other_channel], [[], [], [lowpass, band0]], True),
        ("empty_graph", [], [], False),
    )
    rows = {}
    for name, keys, inputs, expected in cases:
        actual = validate_topology(keys, inputs)
        require(actual == expected,
                "producer-existence: model disagrees on %s (expected %r, got %r)"
                % (name, expected, actual))
        rows[name] = actual
    return dict(cases=len(rows), accepted=sum(1 for value in rows.values() if value),
                rejected=sum(1 for value in rows.values() if not value), results=rows)


def admitted_input_model(state):
    if state["stopped"] or state["error"]:
        return False
    if state["version"] == 0:
        return False
    if state["published_generation"] != state["generation"]:
        return False
    data = state["data"]
    size = state["bytes"]
    owned = state["owned_bytes"]
    if data is None or size == 0 or not owned:
        return False
    if data is not owned or size != len(owned):
        return False
    return True


def describe_joint_admission():
    # A byte-for-byte copy has a different storage identity. Avoid literal interning.
    owned = bytes(bytearray(b"owned"))
    copy = bytes(bytearray(owned))
    require(copy == owned and copy is not owned, "joint-admission: invalid ownership control")
    base = {
        "generation": 7, "published_generation": 7, "version": 2,
        "data": owned, "bytes": len(owned), "owned_bytes": owned,
        "stopped": False, "error": False,
    }
    require(admitted_input_model(base), "joint-admission: the complete state must be admitted")
    variants = (
        ("stopped", {"stopped": True}),
        ("error", {"error": True}),
        ("zero_version", {"version": 0}),
        ("foreign_generation", {"published_generation": 8}),
        ("null_address", {"data": None}),
        ("zero_bytes", {"bytes": 0}),
        ("empty_owned", {"owned_bytes": b""}),
        ("foreign_address", {"data": b"other"}),
        ("same_bytes_different_owner", {"data": copy}),
        ("length_mismatch", {"bytes": 6}),
        ("missing_owned", {"owned_bytes": None}),
    )
    refused = []
    for name, change in variants:
        state = dict(base)
        state.update(change)
        require(not admitted_input_model(state),
                "joint-admission: incomplete state %s must be refused" % name)
        refused.append(name)
    return dict(admitted=1, refused=len(refused), refused_fields=refused)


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


def receipt_section(text, heading, rule):
    sections = re.split(r"^## ", text, flags=re.MULTILINE)
    matches = [part.partition("\n")[2] for part in sections[1:]
               if part.partition("\n")[0].strip() == heading]
    require(len(matches) == 1, f"{rule}: expected one {heading} section")
    return matches[0]


def check_documentation_text(text, record=None):
    refuse_record_text(text, "documentation record")
    for marker in REQUIRED_RECORD_STRINGS:
        require(marker in text,
                "documentation record: missing required marker %r" % marker)
    if record is None:
        record = derive()

    anchors = receipt_section(text, "Source anchors", "source receipt")
    rows = [line.strip() for line in anchors.splitlines() if line.lstrip().startswith("|")]
    expected = ["| File | LF SHA-256 | Lines |", "| --- | --- | ---: |"]
    for path in SOURCE_FILES:
        source = record["sources"][path]
        expected.append(f'| `{path}` | `{source["sha256"]}` | {source["lines"]} |')
    require(rows == expected, "source receipt: file, LF SHA-256 or line count drifted")

    summary = norm(receipt_section(text, "Enumerated relation", "enumeration receipt"))
    plane = record["plane_space"]
    producer = record["producer_relation"]
    joint = record["joint_admission"]
    counts = [
        "{examined} examined, {admitted} admitted, {refused} refused.".format(**plane),
        "{accepted} accepted, {rejected} rejected".format(**producer),
        "{admitted} admitted state, {refused} refused single-field variants".format(**joint),
    ]
    require(re.findall(r"\*\*([^*]+)\*\*", summary) == counts and
            re.findall(r"\(`validate_topology`, (\d+) cases\)", summary) == [str(producer["cases"])],
            "enumeration receipt: plane, producer or joint-admission totals drifted")


def check_machine_record(record):
    require(isinstance(record, dict) and record.get("schema") == SCHEMA,
            "machine record: unknown schema")
    refuse_record_text(json.dumps(record, sort_keys=True), "machine record")


def resolve_tree(root):
    if root is not None:
        return Path(root).resolve()
    return Path(os.environ.get("RCA195_ROOT", str(REPO))).resolve()


def derive(root=None):
    """Derive structural guards and model totals independently of a receipt."""
    tree = resolve_tree(root)
    cpp_text = load_source(tree, SOURCE_CPP)
    header_text = load_source(tree, SOURCE_H)

    record = {
        "schema": SCHEMA,
        "issue": 195,
        "slice": "S4",
        "sources": {
            SOURCE_CPP: {
                "path": SOURCE_CPP,
                "sha256": hashlib.sha256(cpp_text.encode("utf-8")).hexdigest(),
                "lines": len(cpp_text.splitlines()),
            },
            SOURCE_H: {
                "path": SOURCE_H,
                "sha256": hashlib.sha256(header_text.encode("utf-8")).hexdigest(),
                "lines": len(header_text.splitlines()),
            },
        },
    }
    check_cpp(cpp_text.split("\n"), record)
    check_header(header_text.split("\n"), record)
    record["plane_space"] = describe_plane_space(record["plane_key"])
    record["producer_relation"] = describe_producer_relation()
    record["joint_admission"] = describe_joint_admission()
    return record


def validate(root=None):
    tree = resolve_tree(root)
    record = derive(tree)
    refuse_reference_path(RECORD_FILE, "documentation record")
    record_path = tree / RECORD_FILE
    require(record_path.is_file(), "%s: missing documentation record" % RECORD_FILE)
    document_text = read_lf(record_path)
    record["document"] = {
        "path": RECORD_FILE,
        "sha256": hashlib.sha256(document_text.encode("utf-8")).hexdigest(),
        "lines": len(document_text.splitlines()),
    }
    check_documentation_text(document_text, record)
    check_machine_record(record)
    return record


def mutation_cases():
    cpp, header, record = SOURCE_CPP, SOURCE_H, RECORD_FILE
    return (
        ("producer-existence: inverted producer lookup", cpp,
         "std::find_if(tasks.begin(), tasks.end(),",
         "std::find_if_not(tasks.begin(), tasks.end(),", "producer-existence"),
        ("producer-existence: consumer reads first task inputs", cpp,
         "const auto& inputs = tasks[i].inputs;",
         "const auto& inputs = tasks[0].inputs;", "producer-existence"),
        ("producer-existence: edge sent to first consumer", cpp,
         "(producer - tasks.begin())].push_back(i);",
         "(producer - tasks.begin())].push_back(0);", "producer-existence"),
        ("producer-binding: inverted node lookup", cpp,
         "std::find_if(nodes_.begin(), nodes_.end(),",
         "std::find_if_not(nodes_.begin(), nodes_.end(),", "producer-binding"),
        ("producer-binding: node lookup uses first declared key", cpp,
         "return n.task.key == inputs[k];",
         "return n.task.key == inputs[0];", "producer-binding"),
        ("producer-binding: wrong successor", cpp,
         "producer->successors.push_back(i);",
         "producer->successors.push_back(0);", "producer-binding"),
        ("producer-binding: constant producer slot", cpp,
         "nodes_[i].sources.push_back(static_cast<std::size_t>(producer - nodes_.begin()));",
         "nodes_[i].sources.push_back(0);", "producer-binding"),
        ("plane-key: foreign publication key", cpp,
         "const TaskKey& key = target.task.key;",
         "const TaskKey& key = nodes_[0].task.key;", "plane-key"),
        ("typed-plane: constant source index", cpp,
         "if (stop_ || error_ != GraphError::None) return empty;\n"
         "    const Node& source = nodes_[nodes_[node].sources[input]];",
         "if (stop_ || error_ != GraphError::None) return empty;\n"
         "    const Node& source = nodes_[nodes_[node].sources[0]];", "typed-plane"),
        ("joint-admission: substituted payload", cpp,
         "const void* data = source.payload.load(std::memory_order_relaxed);",
         "const void* data = source.owned_bytes.data();", "joint-admission"),
        ("joint-admission: substituted length", cpp,
         "const auto bytes = source.payload_bytes.load(std::memory_order_relaxed);",
         "const auto bytes = source.owned_bytes.size();", "joint-admission"),
        ("input-slot: constant positional input", cpp,
         "return admitted_input(nodes_[nodes_[node].sources[input]]);",
         "return admitted_input(nodes_[nodes_[node].sources[0]]);", "input-slot"),
        ("input-slot: constant positional publication", cpp,
         "return admitted_input(nodes_[nodes_[node].sources[input]]).valid();",
         "return admitted_input(nodes_[nodes_[node].sources[0]]).valid();", "input-slot"),
        ("producer-existence: unknown producer accepted", cpp,
         "if (producer == tasks.end()) return GraphError::InvalidGraph;",
         "if (producer == tasks.end()) return GraphError::None;", "producer-existence"),
        ("producer-existence: lookup compares only channel", cpp,
         "[&](const TaskSpec& t) { return t.key == inputs[k]; });",
         "[&](const TaskSpec& t) { return t.key.channel == inputs[k].channel; });",
         "producer-existence"),
        ("producer-existence: duplicate edge allowed", cpp,
         "if (inputs[j] == inputs[k]) return GraphError::InvalidGraph;",
         "if (inputs[j] == inputs[k]) continue;", "producer-existence"),
        ("producer-existence: cycle check removed", cpp,
         "if (queue.size() != tasks.size()) return GraphError::InvalidGraph;",
         "if (queue.size() != tasks.size()) return GraphError::None;", "producer-existence"),
        ("producer-relation: TaskKey equality drops band", header,
         "frame == b.frame && band == b.band;", "frame == b.frame;", "producer-relation"),
        ("joint-admission: null address admitted", cpp,
         "if (data == nullptr || bytes == 0 || source.owned_bytes.empty() ||",
         "if (bytes == 0 || source.owned_bytes.empty() ||", "joint-admission"),
        ("joint-admission: foreign generation admitted", cpp,
         "if (!(source.published_generation == generation_)) return view;",
         "if (false) return view;", "joint-admission"),
        ("joint-admission: stop/error precedence removed", cpp,
         "if (stop_ || error_ != GraphError::None) return view;",
         "if (false) return view;", "joint-admission"),
        ("joint-admission: zero version admitted", cpp,
         "if (version == 0) return view;", "if (false) return view;", "joint-admission"),
        ("plane-key: channel bound loosened", cpp,
         "if (key.channel > 2 || key.band > 3 || key.transform != 0 ||",
         "if (key.channel > 3 || key.band > 3 || key.transform != 0 ||", "plane-key"),
        ("plane-key: level-2 highpass admitted", cpp,
         "(key.level == 2 && key.band != 0))",
         "(key.level == 2 && key.band != 3))",
         "plane-key"),
        ("plane-key: band bound loosened", cpp,
         "key.band > 3 || key.transform != 0",
         "key.band > 4 || key.transform != 0", "plane-key"),
        ("plane-publication: version guard removed", cpp,
         "if (target.version.load(std::memory_order_relaxed) != 0) return false;\n"
         "    if (data == nullptr || bytes == 0 || width == 0 || height == 0 || pitch == 0) return false;",
         "if (false) return false;\n"
         "    if (data == nullptr || bytes == 0 || width == 0 || height == 0 || pitch == 0) return false;",
         "plane-publication"),
        ("plane-publication: extent guard removed", cpp,
         "if (check_signed_plane(claimed, true, key.level == 4 || key.level == 2) != PlaneStatus::Ok)\n"
         "        return false;",
         "if (false) return false;", "plane-publication"),
        ("typed-plane: band check removed", cpp,
         "if (source.task.key.channel != expected.channel || source.task.key.band != expected.band ||",
         "if (source.task.key.channel != expected.channel ||", "typed-plane"),
        ("documentation record: reference-tree path quoted", record, None,
         "\nReference path: `upstream/Codec/decoder.c`\n", "frozen reference-tree path"),
        ("documentation record: unsanitized host path",
         record, None,
         "\nLocal output: `" + "C:" + chr(92) + "work" + chr(92) + "golden`\n",
         "unsanitized host path"),
        ("documentation record: required marker dropped", record,
         "publish_plane", "publish_gate", "missing required marker"),
    )


def receipt_cases(derived):
    for path in SOURCE_FILES:
        source = derived["sources"][path]
        row = "| `%s` | `%s` | %d |" % (path, source["sha256"], source["lines"])
        for field, altered in (
                ("hash", row.replace(source["sha256"], "0" * 64)),
                ("lines", row.replace("| %d |" % source["lines"], "| 0 |"))):
            yield ("stale %s %s" % (path, field), RECORD_FILE, row, altered, "source receipt")
    for old, new in (("54 admitted, 506", "55 admitted, 505"),
                     ("3 accepted, 6", "4 accepted, 5"),
                     ("1 admitted state, 11", "1 admitted state, 10")):
        yield ("stale totals " + old, RECORD_FILE, old, new, "enumeration receipt")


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
    for relative in SOURCE_FILES + (RECORD_FILE,):
        refuse_reference_path(relative, "self-test source")
        require((tree / relative).is_file(), "self-test: missing %s" % relative)
    failures = 0
    with tempfile.TemporaryDirectory(prefix="rca195-selftest-control-") as directory:
        control = Path(directory)
        for relative in SOURCE_FILES + (RECORD_FILE,):
            destination = control / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tree / relative, destination)
        try:
            record = validate(control)
        except (OSError, ContractError) as error:
            print("RCA195-SELFTEST: FAIL control rejected: %s" % error)
            return 1
        print("RCA195-SELFTEST: control accepted")
    cases = mutation_cases() + tuple(receipt_cases(record))
    for index, case in enumerate(cases, start=1):
        name, _relative, _old, _new, expected = case
        with tempfile.TemporaryDirectory(prefix="rca195-selftest-%02d-" % index) as directory:
            case_root = Path(directory)
            for relative in SOURCE_FILES + (RECORD_FILE,):
                destination = case_root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(tree / relative, destination)
            try:
                apply_file_mutation(case_root, case)
                validate(case_root)
            except ContractError as error:
                if expected in str(error):
                    print("RCA195-SELFTEST: case %02d %r refused: %s"
                          % (index, name, str(error)[:160]))
                else:
                    failures += 1
                    print("RCA195-SELFTEST: WRONG-REASON case %02d %r: got %r, expected %r"
                          % (index, name, str(error)[:160], expected))
            except OSError as error:
                failures += 1
                print("RCA195-SELFTEST: WRONG-REASON case %02d %r: %s"
                      % (index, name, error))
            else:
                failures += 1
                print("RCA195-SELFTEST: SURVIVED case %02d %r" % (index, name))
    machine = ("machine record: reference-tree path quoted",
               "frozen reference-tree path")
    mutated = json.loads(json.dumps(record))
    mutated["sources"][SOURCE_CPP]["path"] = "upstream/Codec/decoder.c"
    try:
        check_machine_record(mutated)
    except ContractError as error:
        if machine[1] in str(error):
            print("RCA195-SELFTEST: case %02d %r refused: %s"
                  % (len(cases) + 1, machine[0], str(error)[:160]))
        else:
            failures += 1
            print("RCA195-SELFTEST: WRONG-REASON case %02d %r: got %r, expected %r"
                  % (len(cases) + 1, machine[0], str(error)[:160], machine[1]))
    else:
        failures += 1
        print("RCA195-SELFTEST: SURVIVED case %02d %r" % (len(cases) + 1, machine[0]))
    total = len(cases) + 1
    if failures:
        print("RCA195-SELFTEST: FAIL (%d of %d cases not refused for their stated reason)"
              % (failures, total))
        return 1
    print("RCA195-SELFTEST: PASS (%d cases refused for their stated reason)" % total)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=None,
                        help="tree root (default: RCA195_ROOT or this repository)")
    parser.add_argument("--check", action="store_true",
                        help="validate the tree and its records (default)")
    parser.add_argument("--self-test", action="store_true",
                        help="prove every mutation is refused, one at a time")
    args = parser.parse_args(argv)
    if args.self_test:
        try:
            return self_test(args.root)
        except (OSError, ContractError) as error:
            print("RCA195-SELFTEST: FAIL %s" % error)
            return 1
    try:
        record = validate(args.root)
    except (OSError, ContractError, KeyError, TypeError) as error:
        print("RCA-195 relation contract invalid: %s" % error, file=sys.stderr)
        return 1
    print(json.dumps(dict(status="CONTRACT_VALID", **record), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
