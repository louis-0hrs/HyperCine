#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Validate one HyperCine benchmark record against schema-v1.json.

The schema is the single source of truth for structure: required keys, types,
enums and patterns are read from it, so this file cannot drift away from the
published schema. Rules a JSON Schema cannot express are implemented here as
named semantic rules, and every one of them reports the JSON pointer of the
field it refused.

Exit codes: 0 valid, 1 refused, 2 usage or missing record.

    python benchmarks/public/validate.py benchmarks/public/submissions/<id>.json
"""

import argparse
import hashlib
import json
import math
import os
import stat
import re
import sys
from pathlib import Path

import phase3a2c

SCHEMA_PATH = Path(__file__).resolve().with_name("schema-v1.json")
REPO_ROOT = Path(__file__).resolve().parents[2]

RESERVED_CLASS_NAMES = frozenset({"all", "any", "global", "mixed", "combined"})

SKIPPED_UNKNOWN_FIELDS = {
    "cpu": lambda value: value is None,
    "logical_processors": lambda value: value is None,
    "ram_bytes": lambda value: value is None,
    "gpu_model": lambda value: value is None,
    "os": lambda value: value is None,
    "ac_online": lambda value: value == -1,
}

PLACEHOLDER_NAMES = frozenset({"unknown", "n/a", "none", "unavailable"})


def _is_observed_name(value):
    return isinstance(value, str) and value.strip().lower() not in PLACEHOLDER_NAMES and value.strip() != ""


KNOWN_FIELDS = {
    "cpu": _is_observed_name,
    "logical_processors": lambda value: _is_int(value) and value >= 1,
    "ram_bytes": lambda value: _is_int(value) and value >= 1,
    "gpu_model": _is_observed_name,
    "os": _is_observed_name,
    "ac_online": lambda value: value in (0, 1),
}

MEASUREMENT_NUMBERS = (
    "median_fps",
    "mean_fps",
    "min_fps",
    "max_fps",
    "mean_latency_ms",
    "median_latency_ms",
    "p95_latency_ms",
    "p99_latency_ms",
)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def pointer(path, key):
    if _is_int(key):
        return "%s/%d" % (path, key) if path else "/%d" % key
    escaped = str(key).replace("~", "~0").replace("/", "~1")
    return "%s/%s" % (path, escaped) if path else "/" + escaped


class Report:
    def __init__(self):
        self.errors = []
        self.record = None

    def fail(self, rule, path, message):
        self.errors.append((rule, path or "/", message))

    def sorted_errors(self):
        return sorted(set(self.errors))


MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
MAX_RECORD_BYTES = 256 * 1024


class NonFinite(ValueError):
    pass


def parse_json(raw, *, strict=True):
    """Reject non-JSON constants and floating-point overflow at any depth."""
    duplicates = []

    def pairs_hook(pairs):
        seen = {}
        for key, value in pairs:
            if key in seen:
                duplicates.append(key)
            seen[key] = value
        return seen

    def finite(text):
        value = float(text)
        if not math.isfinite(value):
            raise NonFinite("non-finite JSON number")
        return value

    options = dict(parse_constant=finite, parse_float=finite) if strict else {}
    document = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs_hook, **options)
    return document, duplicates


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _inspect(path, directory=False):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("links and reparse points are not allowed")
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise ValueError("expected a regular file or directory")
    return _identity(info)


def snapshot(path, limit, parents=()):
    """Read one bounded regular file, failing closed on replacement or growth."""
    before = [_inspect(parent, directory=True) for parent in parents]
    expected = _inspect(path)
    if expected[3] > limit:
        raise ValueError("file exceeds size limit")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = _identity(os.fstat(stream.fileno()))
        # On Windows fstat and lstat may expose different creation timestamps.
        # Compare file IDs, type, size and mtime across APIs, and compare the
        # full descriptor and path metadata separately before and after reading.
        if opened[:-1] != expected[:-1]:
            raise ValueError("file changed before open")
        data = stream.read(limit + 1)
        if (len(data) != expected[3] or len(data) > limit or
                _identity(os.fstat(stream.fileno())) != opened or
                _inspect(path) != expected or
                [_inspect(parent, directory=True) for parent in parents] != before):
            raise ValueError("file or parent changed during read")
    return data


def load_json(path):
    return parse_json(snapshot(path, MAX_RECORD_BYTES), strict=False)


def artifact_snapshot(repo_root, relative):
    if not isinstance(relative, str) or not re.fullmatch(
            r"benchmarks/(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*\.json",
            relative):
        raise ValueError("expected a repository-relative JSON path below benchmarks/")
    root = Path(repo_root).resolve(strict=True)
    parts = relative.split("/")
    parents = [root.joinpath(*parts[:i]) for i in range(1, len(parts))]
    raw = snapshot(root.joinpath(*parts), MAX_ARTIFACT_BYTES, parents)
    normalized = raw.replace(b"\r\n", b"\n")
    artifact, duplicates = parse_json(normalized)
    if duplicates or not isinstance(artifact, dict):
        raise ValueError("expected an object without duplicate keys")
    return artifact, hashlib.sha256(normalized).hexdigest()


def schema_type_matches(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return _is_int(value)
    if expected == "number":
        return _is_number(value)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    raise ValueError("schema type not supported by this validator: %r" % (expected,))


def check_schema(node, schema, path, report):
    if not isinstance(schema, dict):
        return

    if "const" in schema:
        if node != schema["const"]:
            report.fail(
                "SCHEMA_CONST",
                path,
                "expected %r, found %r" % (schema["const"], node),
            )
        return

    if "enum" in schema:
        if not any(type(node) is type(value) and node == value for value in schema["enum"]):
            report.fail(
                "SCHEMA_ENUM",
                path,
                "expected one of %r, found %r" % (schema["enum"], node),
            )
        return

    if "type" in schema:
        expected = schema["type"]
        allowed = expected if isinstance(expected, list) else [expected]
        if not any(schema_type_matches(node, kind) for kind in allowed):
            report.fail(
                "SCHEMA_TYPE",
                path,
                "expected %s, found %s" % (" or ".join(allowed), type(node).__name__),
            )
            return

    if isinstance(node, dict):
        for key in schema.get("required", []):
            if key not in node:
                report.fail("SCHEMA_REQUIRED", pointer(path, key), "missing required field")
        properties = schema.get("properties", {})
        for key, value in node.items():
            if key in properties:
                check_schema(value, properties[key], pointer(path, key), report)
            elif schema.get("additionalProperties", True) is False:
                report.fail("SCHEMA_ADDITIONAL", pointer(path, key), "field is not part of schema-v1")

    if isinstance(node, list):
        if "minItems" in schema and len(node) < schema["minItems"]:
            report.fail("SCHEMA_MIN_ITEMS", path, "expected at least %d items" % schema["minItems"])
        if schema.get("uniqueItems") and len(node) != len({json.dumps(item, sort_keys=True) for item in node}):
            report.fail("SCHEMA_UNIQUE", path, "items must be unique")
        if "items" in schema:
            for index, item in enumerate(node):
                check_schema(item, schema["items"], pointer(path, index), report)

    if isinstance(node, str):
        if "minLength" in schema and len(node) < schema["minLength"]:
            report.fail("SCHEMA_MIN_LENGTH", path, "expected at least %d characters" % schema["minLength"])
        if "maxLength" in schema and len(node) > schema["maxLength"]:
            report.fail("SCHEMA_MAX_LENGTH", path, "expected at most %d characters" % schema["maxLength"])
        if "pattern" in schema and not re.search(schema["pattern"], node):
            report.fail("SCHEMA_PATTERN", path, "value %r does not match %s" % (node, schema["pattern"]))

    if isinstance(node, float) and not math.isfinite(node):
        report.fail("SCHEMA_NONFINITE", path, "expected a finite number")

    if _is_number(node) and "minimum" in schema:
        if node < schema["minimum"]:
            report.fail("SCHEMA_MINIMUM", path, "expected >= %r, found %r" % (schema["minimum"], node))


def get(document, *keys):
    node = document
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def check_dataset_identity(record, report):
    kind = get(record, "dataset", "kind")
    sha = get(record, "dataset", "content_sha256")
    size = get(record, "dataset", "bytes")
    generator = get(record, "dataset", "generator")
    definition = get(record, "dataset", "definition")

    if kind == "file":
        if sha is None:
            report.fail(
                "SEM_DATASET_IDENTITY",
                "/dataset/content_sha256",
                "a file dataset needs the SHA-256 of its bytes",
            )
        if size is None:
            report.fail(
                "SEM_DATASET_IDENTITY",
                "/dataset/bytes",
                "a file dataset needs its byte length",
            )
    elif kind == "synthetic-in-ram":
        if sha is not None or size is not None:
            report.fail(
                "SEM_DATASET_IDENTITY",
                "/dataset/content_sha256",
                "a dataset generated in memory has no file bytes; content_sha256 and bytes must be null",
            )
        if generator is None:
            report.fail(
                "SEM_DATASET_IDENTITY",
                "/dataset/generator",
                "a dataset generated in memory needs the generator that produced it",
            )
        if definition is None:
            report.fail(
                "SEM_DATASET_IDENTITY",
                "/dataset/definition",
                "a dataset generated in memory needs the definition that reproduces it",
            )


def check_measurement_numbers(record, report):
    for key in MEASUREMENT_NUMBERS:
        value = get(record, "measurement", key)
        if isinstance(value, float) and not math.isfinite(value):
            report.fail(
                "SEM_MEASUREMENT_FINITE",
                pointer("/measurement", key),
                "value %r is not a finite number" % (value,),
            )


def check_measurement_order(record, report):
    low = get(record, "measurement", "min_fps")
    median = get(record, "measurement", "median_fps")
    mean = get(record, "measurement", "mean_fps")
    high = get(record, "measurement", "max_fps")
    p95 = get(record, "measurement", "p95_latency_ms")
    p99 = get(record, "measurement", "p99_latency_ms")

    if all(_is_number(value) for value in (low, median, high)):
        if not low <= median <= high:
            report.fail(
                "SEM_MEASUREMENT_ORDER",
                "/measurement/median_fps",
                "min_fps <= median_fps <= max_fps does not hold: %r, %r, %r" % (low, median, high),
            )
    if all(_is_number(value) for value in (low, mean, high)):
        if not low <= mean <= high:
            report.fail(
                "SEM_MEASUREMENT_ORDER",
                "/measurement/mean_fps",
                "mean_fps %r is outside [min_fps, max_fps] = [%r, %r]" % (mean, low, high),
            )
    if all(_is_number(value) for value in (p95, p99)):
        if p99 < p95:
            report.fail(
                "SEM_MEASUREMENT_ORDER",
                "/measurement/p99_latency_ms",
                "p99_latency_ms %r is below p95_latency_ms %r" % (p99, p95),
            )

    small = get(record, "measurement", "min_sample_bytes")
    average = get(record, "measurement", "mean_sample_bytes")
    large = get(record, "measurement", "max_sample_bytes")
    if all(_is_int(value) for value in (small, average, large)):
        if not small <= average <= large:
            report.fail(
                "SEM_MEASUREMENT_ORDER",
                "/measurement/mean_sample_bytes",
                "min <= mean <= max does not hold: %r, %r, %r" % (small, average, large),
            )


def check_measurement_frames(record, report):
    dataset_frames = get(record, "dataset", "measured_frames")
    measured = get(record, "measurement", "measured_frames")
    if _is_int(dataset_frames) and _is_int(measured) and dataset_frames != measured:
        report.fail(
            "SEM_MEASUREMENT_FRAMES",
            "/measurement/measured_frames",
            "measured_frames %d is not the dataset's timed window of %d frames" % (measured, dataset_frames),
        )


def check_environment_completeness(record, report):
    unknown = get(record, "environment", "unknown_fields") or []
    if not isinstance(unknown, list) or not all(isinstance(item, str) for item in unknown):
        return
    complete = get(record, "environment", "environment_complete")
    if isinstance(complete, bool) and complete != (len(unknown) == 0):
        report.fail(
            "SEM_ENVIRONMENT_COMPLETENESS",
            "/environment/environment_complete",
            "environment_complete is %r but %d field(s) are declared unknown" % (complete, len(unknown)),
        )
    for name in unknown:
        if name in SKIPPED_UNKNOWN_FIELDS and not SKIPPED_UNKNOWN_FIELDS[name](get(record, "environment", name)):
            report.fail(
                "SEM_ENVIRONMENT_COMPLETENESS",
                pointer("/environment", name),
                "field is declared unknown, so value %r is not an observation" % (get(record, "environment", name),),
            )
    for name, known in KNOWN_FIELDS.items():
        if name in unknown:
            continue
        value = get(record, "environment", name)
        if not known(value):
            report.fail(
                "SEM_ENVIRONMENT_COMPLETENESS",
                pointer("/environment", name),
                "field is not declared unknown, so %r cannot stand for an unobserved value" % (value,),
            )


def check_comparison_class(record, report):
    comparison_class = get(record, "environment", "comparison_class")
    if isinstance(comparison_class, str):
        if comparison_class in RESERVED_CLASS_NAMES:
            report.fail(
                "SEM_COMPARISON_CLASS",
                "/environment/comparison_class",
                "%r names a group of classes, not one comparison class" % (comparison_class,),
            )


def check_record_id_name(path, record, report):
    record_id = get(record, "record_id") if isinstance(record, dict) else None
    if isinstance(record_id, str) and path.stem != record_id:
        report.fail(
            "SEM_RECORD_ID_NAME",
            "/record_id",
            "record_id %r does not match the submission file name %r" % (record_id, path.stem),
        )


def check_artifact_identity(record, repo_root, report):
    provenance = record.get("provenance")
    if not isinstance(provenance, dict):
        return
    relative = provenance.get("artifact_path")
    try:
        artifact, digest = artifact_snapshot(repo_root, relative)
    except (OSError, ValueError, RecursionError) as error:
        report.fail("SEM_ARTIFACT_IDENTITY", "/provenance/artifact_path",
                    "invalid or unsafe artifact: %s" % error)
        return
    if digest != provenance.get("artifact_sha256"):
        report.fail("SEM_ARTIFACT_IDENTITY", "/provenance/artifact_sha256",
                    "LF-normalized artifact hash mismatch")
    if relative != phase3a2c.ARTIFACT or digest != phase3a2c.DIGEST:
        report.fail("SEM_ARTIFACT_IDENTITY", "/provenance/artifact_sha256",
                    "artifact is not the reviewed phase 3A.2c source")
    try:
        expected = phase3a2c.derive(artifact, get(record, "dataset", "resolution"),
                                   get(record, "measurement", "input_mode"), digest)
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
        report.fail("SEM_SOURCE_ROW", "/measurement", "invalid source row: %s" % error)
        return
    for group in ("codec", "dataset", "environment", "build", "measurement", "provenance"):
        for key, value in expected[group].items():
            actual = get(record, group, key)
            if type(actual) is not type(value) or actual != value:
                rule = "SEM_ARTIFACT_IDENTITY" if group == "provenance" else "SEM_SOURCE_ROW"
                report.fail(rule, pointer("/" + group, key), "differs from the audited source row")


def check_verification_gating(record, report):
    if get(record, "measurement", "verification_performed") is not True:
        report.fail(
            "SEM_VERIFICATION_GATING",
            "/measurement/verification_performed",
            "a record whose verification did not run is not a qualified result",
        )
    if get(record, "measurement", "verified_quality") == "PASS" and \
            get(record, "provenance", "benchmark_equivalence_verified") is not True:
        report.fail(
            "SEM_VERIFICATION_GATING",
            "/measurement/verified_quality",
            "PASS needs a verified equivalence, not a claim",
        )


def validate(path, schema_path=SCHEMA_PATH, repo_root=REPO_ROOT):
    report = Report()
    try:
        record, duplicates = load_json(path)
    except NonFinite as error:
        report.fail("SEM_MEASUREMENT_FINITE", "/", str(error))
        return report
    except (OSError, ValueError, RecursionError) as error:
        report.fail("INPUT_UNREADABLE", "/", "invalid record: %s" % error)
        return report
    for key in sorted(set(duplicates)):
        report.fail("SEM_DUPLICATE_KEY", pointer("", key), "field appears more than once; the last value would win")
    if not isinstance(record, dict):
        report.fail("SCHEMA_TYPE", "/", "a record is an object, found %s" % type(record).__name__)
        return report

    try:
        schema, schema_duplicates = load_json(Path(schema_path))
        if schema_duplicates or not isinstance(schema, dict):
            raise ValueError("invalid or duplicate schema keys")
    except (OSError, ValueError, RecursionError) as error:
        report.fail("INPUT_UNREADABLE", "/", "cannot read %s: %s" % (schema_path, error))
        return report

    report.record = record
    check_schema(record, schema, "", report)
    check_record_id_name(path, record, report)
    check_dataset_identity(record, report)
    check_measurement_numbers(record, report)
    check_measurement_order(record, report)
    check_measurement_frames(record, report)
    check_environment_completeness(record, report)
    check_comparison_class(record, report)
    check_verification_gating(record, report)
    check_artifact_identity(record, repo_root, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate one HyperCine benchmark record.")
    parser.add_argument("record", type=Path, help="submission JSON file")
    parser.add_argument("--schema", type=Path, default=SCHEMA_PATH, help="schema-v1.json path")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="root the artifact path is relative to")
    arguments = parser.parse_args(argv)

    if not arguments.record.exists() and not arguments.record.is_symlink():
        print("INPUT_UNREADABLE /: no record at %s" % arguments.record, file=sys.stderr)
        return 2

    report = validate(arguments.record, arguments.schema, arguments.repo_root)
    if report.errors:
        for rule, field, message in report.sorted_errors():
            print("%-28s %s: %s" % (rule, field, message))
        print("INVALID %s: %d error(s)" % (arguments.record.name, len(report.errors)))
        return 1

    record = report.record
    print(
        "VALID %s: %s, %s, comparison_class=%s, trials=%s"
        % (
            record["record_id"],
            record["codec"]["operation"],
            record["codec"]["quality"],
            record["environment"]["comparison_class"],
            record["measurement"]["trials"],
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
