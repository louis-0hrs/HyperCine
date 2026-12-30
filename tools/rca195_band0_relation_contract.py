#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Re-derive the RCA-195 band-0 producer relation from the task-graph source.

The #195 S4 slice publishes the relation that ``DecodeTaskGraph::validate()``,
``admitted_input()``, ``publish_plane()`` and ``input_plane()`` enforce in
``src/core/decode_task_graph.*`` as a fail-closed contract. Every guard is
matched structurally (whitespace-normalised, comment-stripped), so a rebase that
only moves lines still passes and a loosened guard fails. The derived guards are
also modelled in Python and enumerated; the tests compare the derived bounds with
fixed values. Both the documentation record and the machine record are refused if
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
EXPECTED_PLANE_SPACE = {"examined": 560, "admitted": 30, "refused": 530}
EXPECTED_PRODUCER_RELATION = {"cases": 9, "accepted": 3, "rejected": 6}
EXPECTED_JOINT_ADMISSION = {"admitted": 1, "refused": 11}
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


def check_cpp(lines, record):
    rule = "producer-existence"
    line = find_signature(
        lines, "GraphError DecodeTaskGraph::validate(const std::vector<TaskSpec>& tasks", rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
    edge_inputs = require_anchor(
        joined, starts, rule, "const auto& inputs = tasks[i].inputs;",
        note="the edge list must come from the consuming task")
    lookup = require_anchor(
        joined, starts, rule,
        "const auto producer = std::find_if(tasks.begin(), tasks.end(), "
        "[&](const TaskSpec& t) { return t.key == inputs[k]; });",
        note="the producer lookup must compare the complete TaskKey")
    successor_edge = require_anchor(
        joined, starts, rule,
        "successors[static_cast<std::size_t>(producer - tasks.begin())].push_back(i);",
        note="the producer lookup must select the declared edge's producer")
    duplicate_key = require_anchor(
        joined, starts, rule,
        "if (tasks[i].key == tasks[j].key) return GraphError::InvalidGraph;")
    duplicate_edge = require_anchor(
        joined, starts, rule,
        "if (inputs[j] == inputs[k]) return GraphError::InvalidGraph;")
    missing_producer = require_anchor(
        joined, starts, rule,
        "if (producer == tasks.end()) return GraphError::InvalidGraph;")
    cycle = require_anchor(
        joined, starts, rule,
        "if (queue.size() != tasks.size()) return GraphError::InvalidGraph;")
    require_before(rule, duplicate_edge, missing_producer,
                   "duplicate edge rejection must precede the producer lookup")
    require_before(rule, lookup, missing_producer,
                   "producer lookup must precede the missing-producer rejection")
    require_before(rule, edge_inputs, duplicate_edge,
                   "the consuming task's inputs must precede the edge checks")
    require_before(rule, lookup, successor_edge,
                   "the producer lookup must precede the successor edge registration")
    record["validate"] = {
        "signature_line": line,
        "region": [first, last],
        "edge_inputs_line": edge_inputs[0],
        "duplicate_key_line": duplicate_key[0],
        "duplicate_edge_line": duplicate_edge[0],
        "producer_lookup_line": lookup[0],
        "successor_edge_line": successor_edge[0],
        "missing_producer_line": missing_producer[0],
        "cycle_line": cycle[0],
    }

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
        "const void* data = source.payload.load(std::memory_order_relaxed);",
        note="the admitted address must be loaded from the source")
    payload_bytes = require_anchor(
        joined, starts, rule,
        "const auto bytes = source.payload_bytes.load(std::memory_order_relaxed);",
        note="the admitted length must be loaded from the source")
    joint = require_anchor(
        joined, starts, rule,
        "if (data == nullptr || bytes == 0 || source.owned_bytes.empty() || "
        "data != source.owned_bytes.data() || bytes != source.owned_bytes.size()) return view;")
    require_before(rule, precedence, acquire,
                   "the stop/error precedence must precede the acquire-load")
    require_before(rule, acquire, zero, "the acquire-load must precede the zero-version refusal")
    require_before(rule, zero, generation, "the zero-version refusal must precede the generation check")
    require_before(rule, generation, joint, "the generation check must precede the joint admission")
    require_before(rule, generation, payload,
                   "the generation check must precede the payload loads")
    require_before(rule, payload, joint,
                   "the payload address load must precede the joint admission")
    require_before(rule, payload_bytes, joint,
                   "the payload length load must precede the joint admission")
    record["admitted_input"] = {
        "signature_line": line,
        "region": [first, last],
        "precedence_line": precedence[0],
        "acquire_line": acquire[0],
        "zero_version_line": zero[0],
        "generation_line": generation[0],
        "payload_line": payload[0],
        "payload_bytes_line": payload_bytes[0],
        "joint_admission_line": joint[0],
    }

    rule = "plane-key"
    line = find_signature(
        lines, "bool DecodeTaskGraph::publish_plane(std::size_t node, const void* data", rule)
    first, last = block_region(lines, line, SOURCE_CPP)
    joined, starts = region_text(lines, first, last)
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
        "if (check_signed_plane(claimed, true, key.level == 4) != PlaneStatus::Ok) return false;")
    budget = require_anchor(
        joined, starts, "plane-publication",
        "if (bytes > generation_budget_ || owned_budget_ > generation_budget_ - bytes) return false;")
    commit = require_anchor(
        joined, starts, "plane-publication", "if (!commit_copy_locked(target, data, bytes)) {")
    key_source = require_anchor(
        joined, starts, rule, "const TaskKey& key = target.task.key;",
        note="the plane key must come from the publication target")
    key_guard = require_anchor(
        joined, starts, rule,
        "if (key.channel > 2 || key.band > 3 || key.transform != 0 || "
        "(key.level != 4 && key.level != 5) || (key.level == 4 && key.band != 0)) return false;",
        note="the plane key guard changed")
    require_before("plane-publication", state, version,
                   "the running/stop/error check must precede the version guard")
    require_before("plane-publication", version, key_guard,
                   "the version guard must precede the plane key guard")
    require_before("plane-publication", state, key_source,
                   "the running/stop/error check must precede the plane key binding")
    require_before("plane-key", key_source, key_guard,
                   "the plane key binding must precede the plane key guard")
    require_before("plane-key", key_guard, extent,
                   "the plane key guard must precede the extent guard")
    require_before("plane-key", extent, commit,
                   "the extent guard must precede the copy commit")
    require_before("plane-key", budget, commit,
                   "the budget guard must precede the copy commit")
    bounds_pattern = re.compile(
        r"key\.channel > (\d+) \|\| key\.band > (\d+) \|\| key\.transform != (\d+) \|\| "
        r"\(key\.level != (\d+) && key\.level != (\d+)\) \|\| "
        r"\(key\.level == (\d+) && key\.band != (\d+)\)")
    match = bounds_pattern.search(joined)
    require(match is not None, "%s: cannot parse the plane key bounds" % rule)
    record["publish_plane"] = {
        "signature_line": line,
        "region": [first, last],
        "state_line": state[0],
        "version_line": version[0],
        "fields_line": fields[0],
        "key_source_line": key_source[0],
        "key_guard_line": key_guard[0],
        "extent_line": extent[0],
        "budget_line": budget[0],
        "commit_line": commit[0],
    }
    record["plane_key"] = {
        "max_channel": int(match.group(1)),
        "max_band": int(match.group(2)),
        "transform": int(match.group(3)),
        "levels": sorted({int(match.group(4)), int(match.group(5))}),
        "lowpass_level": int(match.group(6)),
        "lowpass_band": int(match.group(7)),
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
    bounds = require_anchor(
        joined, starts, rule,
        "if (node >= nodes_.size() || input >= nodes_[node].sources.size()) return empty;",
        note="the typed read must bound the selected input")
    selected_node = require_anchor(
        joined, starts, rule,
        "const Node& source = nodes_[nodes_[node].sources[input]];",
        note="the typed read must select the source named by this edge's input index")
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
    require_before(rule, generation, admitted,
                   "the stale-generation guard must precede admitted_input()")
    require_before(rule, bounds, selected_node,
                   "the input bound must precede the source selection")
    require_before(rule, selected_node, identity,
                   "the source selection must precede the key comparison")
    require_before(rule, identity, admitted,
                   "the key comparison must precede admitted_input()")
    require_before(rule, admitted, extent,
                   "the admitted_input() call must precede the extent guard")
    record["input_plane"] = {
        "signature_line": line,
        "region": [first, last],
        "generation_line": generation[0],
        "stopped_line": stopped[0],
        "bounds_line": bounds[0],
        "selected_node_line": selected_node[0],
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
    space = dict(examined=len(admitted) + len(refused), admitted=len(admitted),
                 refused=len(refused), examples=examples)
    require(space["examined"] == EXPECTED_PLANE_SPACE["examined"]
            and space["admitted"] == EXPECTED_PLANE_SPACE["admitted"]
            and space["refused"] == EXPECTED_PLANE_SPACE["refused"],
            "plane-key: derived enumeration totals changed: got %d examined/%d admitted/"
            "%d refused, documented %d/%d/%d"
            % (space["examined"], space["admitted"], space["refused"],
               EXPECTED_PLANE_SPACE["examined"], EXPECTED_PLANE_SPACE["admitted"],
               EXPECTED_PLANE_SPACE["refused"]))
    return space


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
    relation = dict(cases=len(rows),
                    accepted=sum(1 for value in rows.values() if value),
                    rejected=sum(1 for value in rows.values() if not value), results=rows)
    require(relation["cases"] == EXPECTED_PRODUCER_RELATION["cases"]
            and relation["accepted"] == EXPECTED_PRODUCER_RELATION["accepted"]
            and relation["rejected"] == EXPECTED_PRODUCER_RELATION["rejected"],
            "producer-existence: derived enumeration totals changed: got %d cases/"
            "%d accepted/%d rejected, documented %d/%d/%d"
            % (relation["cases"], relation["accepted"], relation["rejected"],
               EXPECTED_PRODUCER_RELATION["cases"], EXPECTED_PRODUCER_RELATION["accepted"],
               EXPECTED_PRODUCER_RELATION["rejected"]))
    return relation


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
    if data is None or size == 0 or owned is None or len(owned) == 0:
        return False
    # Address identity, not byte-content equality: C++ admits only the graph-owned
    # copy (data == owned_bytes.data()), so an equal buffer from another owner is
    # a foreign address and must be refused.
    if data is not owned or size != len(owned):
        return False
    return True


def describe_joint_admission():
    owned = bytearray(b"owned")
    base = {
        "generation": 7, "published_generation": 7, "version": 2,
        "data": owned, "bytes": 5, "owned_bytes": owned,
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
        ("foreign_address", {"data": bytearray(b"other")}),
        ("same_content_foreign_address", {"data": bytearray(b"owned")}),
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
    joint = dict(admitted=1, refused=len(refused), refused_fields=refused)
    require(joint["refused"] == EXPECTED_JOINT_ADMISSION["refused"],
            "joint-admission: derived enumeration totals changed: got %d refused "
            "single-field variants, documented %d"
            % (joint["refused"], EXPECTED_JOINT_ADMISSION["refused"]))
    return joint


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


def check_documentation_text(text, record, check_receipt=True):
    refuse_record_text(text, "documentation record")
    for marker in REQUIRED_RECORD_STRINGS:
        require(marker in text,
                "documentation record: missing required marker %r" % marker)
    flat = norm(text)
    space = record["plane_space"]
    require("**%d examined, %d admitted, %d refused.**"
            % (space["examined"], space["admitted"], space["refused"]) in flat,
            "documentation record: stale enumeration totals for the plane-key space")
    relation = record["producer_relation"]
    require("%d cases): **%d accepted, %d rejected**"
            % (relation["cases"], relation["accepted"], relation["rejected"]) in flat,
            "documentation record: stale enumeration totals for the producer relation")
    joint = record["joint_admission"]
    require("**%d admitted state, %d refused single-field variants**"
            % (joint["admitted"], joint["refused"]) in flat,
            "documentation record: stale enumeration totals for joint admission")
    if check_receipt:
        for relative in SOURCE_FILES:
            source = record["sources"][relative]
            row = "| `%s` | `%s` | %d |" % (
                source["path"], source["sha256"], source["lines"])
            require(row in text,
                    "documentation record: stale source receipt for %s "
                    "(derived sha256 %s, %d lines)"
                    % (relative, source["sha256"], source["lines"]))


def check_machine_record(record):
    require(isinstance(record, dict) and record.get("schema") == SCHEMA,
            "machine record: unknown schema")
    refuse_record_text(json.dumps(record, sort_keys=True), "machine record")


def resolve_tree(root):
    if root is not None:
        return Path(root).resolve()
    return Path(os.environ.get("RCA195_ROOT", str(REPO))).resolve()


def validate(root=None, check_receipt=True):
    tree = resolve_tree(root)
    cpp_text = load_source(tree, SOURCE_CPP)
    header_text = load_source(tree, SOURCE_H)
    refuse_reference_path(RECORD_FILE, "documentation record")
    record_path = tree / RECORD_FILE
    require(record_path.is_file(), "%s: missing documentation record" % RECORD_FILE)
    document_text = read_lf(record_path)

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
    record["document"] = {
        "path": RECORD_FILE,
        "sha256": hashlib.sha256(document_text.encode("utf-8")).hexdigest(),
        "lines": len(document_text.splitlines()),
    }
    check_documentation_text(document_text, record, check_receipt)
    check_machine_record(record)
    return record


def mutation_cases(record_data=None):
    cpp, header, record = SOURCE_CPP, SOURCE_H, RECORD_FILE
    cases = [
        ("producer-existence: unknown producer accepted", cpp,
         "if (producer == tasks.end()) return GraphError::InvalidGraph;",
         "if (producer == tasks.end()) return GraphError::None;", "producer-existence"),
        ("producer-existence: producer lookup inverted", cpp,
         "const auto producer = std::find_if(tasks.begin(), tasks.end(),",
         "const auto producer = std::find_if_not(tasks.begin(), tasks.end(),",
         "producer-existence"),
        ("producer-existence: lookup compares only channel", cpp,
         "[&](const TaskSpec& t) { return t.key == inputs[k]; });",
         "[&](const TaskSpec& t) { return t.key.channel == inputs[k].channel; });",
         "producer-existence"),
        ("producer-existence: successor edge uses a constant producer", cpp,
         "successors[static_cast<std::size_t>(producer - tasks.begin())].push_back(i);",
         "successors[0].push_back(i);", "producer-existence"),
        ("producer-existence: edge list taken from the first task", cpp,
         "const auto& inputs = tasks[i].inputs;",
         "const auto& inputs = tasks[0].inputs;", "producer-existence"),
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
        ("plane-key: level-4 highpass admitted", cpp,
         "(key.level != 4 && key.level != 5) || (key.level == 4 && key.band != 0))",
         "(key.level != 4 && key.level != 5) || (key.level == 4 && key.band != 3))",
         "plane-key"),
        ("plane-key: band bound loosened", cpp,
         "key.band > 3 || key.transform != 0",
         "key.band > 4 || key.transform != 0", "plane-key"),
        ("plane-key: publication key taken from another node", cpp,
         "const TaskKey& key = target.task.key;",
         "const TaskKey& key = nodes_[0].task.key;", "plane-key"),
        ("plane-publication: version guard removed", cpp,
         "if (target.version.load(std::memory_order_relaxed) != 0) return false;\n"
         "    if (data == nullptr || bytes == 0 || width == 0 || height == 0 || pitch == 0) return false;",
         "if (false) return false;\n"
         "    if (data == nullptr || bytes == 0 || width == 0 || height == 0 || pitch == 0) return false;",
         "plane-publication"),
        ("plane-publication: extent guard removed", cpp,
         "if (check_signed_plane(claimed, true, key.level == 4) != PlaneStatus::Ok) return false;",
         "if (false) return false;", "plane-publication"),
        ("typed-plane: band check removed", cpp,
         "if (source.task.key.channel != expected.channel || source.task.key.band != expected.band ||",
         "if (source.task.key.channel != expected.channel ||", "typed-plane"),
        ("typed-plane: source index is constant", cpp,
         "const Node& source = nodes_[nodes_[node].sources[input]];\n"
         "    // Guard (T4-IDENTITY)",
         "const Node& source = nodes_[nodes_[node].sources[0]];\n"
         "    // Guard (T4-IDENTITY)", "typed-plane"),
        ("documentation record: reference-tree path quoted", record, None,
         "\nReference path: `upstream/Codec/decoder.c`\n", "frozen reference-tree path"),
        ("documentation record: unsanitized host path",
         record, None,
         "\nLocal output: `" + "C:" + chr(92) + "work" + chr(92) + "golden`\n",
         "unsanitized host path"),
        ("documentation record: required marker dropped", record,
         "publish_plane", "publish_gate", "missing required marker"),
        ("documentation record: enumeration totals changed", record,
         "560 examined, 30 admitted, 530", "560 examined, 31 admitted, 529",
         "stale enumeration totals"),
    ]
    if record_data is not None:
        cases.append(
            ("documentation record: source receipt is stale", record,
             record_data["sources"][cpp]["sha256"], "0" * 64, "stale source receipt"))
    return tuple(cases)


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
            derived = validate(control)
        except (OSError, ContractError) as error:
            print("RCA195-SELFTEST: FAIL control rejected: %s" % error)
            return 1
        print("RCA195-SELFTEST: control accepted")
    cases = mutation_cases(derived)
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
    record = validate(tree)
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
