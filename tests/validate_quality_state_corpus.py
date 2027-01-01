#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fail-closed replay of the pinned Windows quality-state oracle manifests."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import verify_windows_sdk_corpus as verified
from validate_windows_reference import compiler_info
from validation_support import integer, require

TRANSFER_SHA256 = "2343a5efae40590de81cc87b275fce382cc59565f3ae4689f21cc83f48218205"
PROFILES = {"low": 1, "medium": 2, "high": 3, "filmscan1": 4, "filmscan2": 5, "filmscan3": 6}
PER_PROFILE_SUITES = ("1080p-16f", "3840x2160-1f", "7680x4320-1f")
SUITE_GEOMETRY = {
    "1080p-16f": (1920, 1080, 16),
    "3840x2160-1f": (3840, 2160, 1),
    "7680x4320-1f": (7680, 4320, 1),
    "sequence-120f": (1920, 1080, 120),
}
SIGNED_INT_MAX = 2**31 - 1
MAX_PROBE_OUTPUT = 65536
PROBE_TIMEOUT_SECONDS = 30


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def validate_tables(row):
    for key in ("quant", "scale"):
        table = row.get(key)
        require(type(table) is list and len(table) == 36, f"invalid {key} table")
        for value in table:
            integer(value, 1, 32768)


def validate_probe(result):
    require(type(result) is dict and set(result) == {"limiter", "overbitrate", "quant", "scale"},
            "invalid probe result fields")
    integer(result["limiter"], maximum=SIGNED_INT_MAX)
    integer(result["overbitrate"], maximum=SIGNED_INT_MAX)
    validate_tables(result)


def validate_frames(frames, suite):
    width, height, count = SUITE_GEOMETRY[suite]
    require(type(frames) is list and len(frames) == count,
            f"frame inventory mismatch: suite={suite}, expected={count}")
    for index, frame in enumerate(frames):
        require(type(frame) is dict, f"invalid frame object at index {index}")
        actual = tuple(integer(frame.get(key)) for key in ("frame_index", "frame_order", "width", "height"))
        require(actual == (index, index, width, height), f"frame order or geometry mismatch at index {index}")
        integer(frame.get("previous_sample_bytes"), maximum=SIGNED_INT_MAX)
        integer(frame.get("fs_rate_limiter"), maximum=SIGNED_INT_MAX)
        validate_tables(frame)


def read_manifest(root, profile, suite, records):
    name = f"{profile}/{suite}/manifest.json"
    data = verified.read_verified(root, name, records, verified.MAX_METADATA_BYTES)
    return json.loads(data.decode("utf-8"))


def probe_identity(path):
    """Hash the probe through one bounded snapshot; these bytes are what ran."""
    try:
        return verified._hash_artifact(path.parent, path.name, verified.MAX_ARTIFACT_BYTES)
    except ValueError:
        raise ValueError("probe missing or unsafe") from None


def require_unchanged_probe(path, expected):
    if probe_identity(path) != expected:
        raise ValueError("probe binary changed during the replay")


def run_probe(argv):
    """Bound retained stdout, discard stderr, and terminate a stuck probe."""
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    blocks = []
    def read_output():
        try:
            blocks.append(process.stdout.read(MAX_PROBE_OUTPUT + 1))
        finally:
            process.stdout.close()
    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        code = process.wait(timeout=PROBE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        reader.join(timeout=1)
        raise ValueError("probe timed out") from None
    reader.join(timeout=1)
    require(not reader.is_alive() and code == 0 and len(blocks) == 1 and len(blocks[0]) <= MAX_PROBE_OUTPUT,
            "probe failed or exceeded output limit")
    return blocks[0].decode("utf-8")


def replay_manifest(root, profile, enum_value, suite, records, probe):
    manifest = read_manifest(root, profile, suite, records)
    require(type(manifest) is dict, "invalid manifest root")
    require(integer(manifest.get("schema_version")) == 1, "unsupported manifest schema")
    settings = manifest.get("profile")
    require(type(settings) is dict, "invalid manifest profile")
    require(integer(settings.get("quality_sdk_enum")) == enum_value, "manifest profile enum mismatch")
    require(integer(settings.get("gop")) == 1 and integer(settings.get("precision")) == 10,
            "unsupported manifest encoding settings")
    artifacts = manifest.get("artifacts", [])
    require(type(artifacts) is list, "invalid manifest artifacts")
    for artifact in artifacts:
        require(type(artifact) is dict and isinstance(artifact.get("path"), str),
                "invalid manifest artifact")
        rel = f"{profile}/{suite}/{artifact['path']}"
        record = records.get(rel)
        require(record == (integer(artifact.get("byte_length")), artifact.get("sha256")),
                "manifest artifact reference disagrees with pinned transfer inventory")

    frames = manifest.get("frames")
    validate_frames(frames, suite)
    probe_path = str(probe.resolve())
    prev_limiter = 0
    prev_overbitrate = 0
    transitions = 0
    for frame in frames:
        idx, width, height = frame["frame_index"], frame["width"], frame["height"]
        prev_bytes = frame["previous_sample_bytes"]
        argv = [probe_path, str(enum_value), str(width), str(height), str(idx),
                str(prev_limiter), str(prev_bytes), str(prev_overbitrate)]
        output = run_probe(argv)
        try:
            actual = json.loads(output)
            validate_probe(actual)
        except ValueError as exc:
            raise ValueError(f"invalid probe result: profile={profile}, frame={idx}: {exc}") from exc
        for key, got in (("fs_rate_limiter", actual["limiter"]), ("quant", actual["quant"]), ("scale", actual["scale"])):
            want = frame[key]
            if want != got:
                if key in ("quant", "scale"):
                    band = next(i for i, (a, b) in enumerate(zip(want, got)) if a != b)
                    detail = f"{key} band={band} expected={want[band]} actual={got[band]}"
                else:
                    detail = f"expected={want} actual={got}"
                raise ValueError(f"first mismatch: profile={profile},frame={idx},limiter={frame['fs_rate_limiter']},previous bytes={prev_bytes},{detail}")
        if idx > 0 and frame["fs_rate_limiter"] != prev_limiter:
            transitions += 1
        prev_limiter = frame["fs_rate_limiter"]
        prev_overbitrate = actual["overbitrate"]
    return len(frames), transitions


def replay_corpus(root, selected, records, probe):
    """Replay every selected manifest; the probe identity is fixed before frame 1.

    The recorded `probe_sha256` is a snapshot hash of the resolved probe
    path taken before the first probe launch and re-derived after the last.
    A replacement that persists to the post-run re-check is refused instead
    of being reported under the digest of its replacement. The check is not
    an atomic execution binding: no descriptor is retained across frames, so
    a swap and restore between the two hashes is not detected.
    """
    probe_sha256 = probe_identity(probe)
    checked_frames = 0
    rate_state_transitions = {}
    for profile, enum_value, suite in selected:
        count, transitions = replay_manifest(root, profile, enum_value, suite, records, probe)
        checked_frames += count
        if suite == "sequence-120f":
            rate_state_transitions[profile] = transitions
    require_unchanged_probe(probe, probe_sha256)
    return checked_frames, rate_state_transitions, probe_sha256


class QuietArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        super().error("invalid quality-state arguments")


def read_transfer(root):
    data = verified._read_snapshot(root, "TRANSFER_SHA256.tsv", verified.MAX_INDEX_BYTES)
    transfer_sha = hashlib.sha256(data).hexdigest()
    require(transfer_sha == TRANSFER_SHA256, "transfer index SHA-256 mismatch")
    records = {}
    for line in data.decode("ascii").splitlines():
        parts = line.split("\t")
        require(len(parts) == 3, "invalid transfer record")
        rel, size_text, expected = parts
        verified._parts(rel)
        require(rel not in records and size_text.isascii() and size_text.isdigit() and
                1 <= len(size_text) <= 20, "invalid transfer record")
        records[rel] = (int(size_text), expected)
        verified._pin(records, rel, verified.MAX_ARTIFACT_BYTES)
    require(len(records) == 1760, "transfer inventory count mismatch")
    require(sum(size for size, _ in records.values()) == 5970674259,
            "transfer inventory byte count mismatch")
    return records, transfer_sha


def manifest_selection(records):
    selected = [(profile, enum_value, suite)
                for profile, enum_value in PROFILES.items() for suite in PER_PROFILE_SUITES]
    selected += [(profile, PROFILES[profile], "sequence-120f")
                 for profile in ("filmscan2", "filmscan3")]
    expected = {f"{profile}/{suite}/manifest.json" for profile, _, suite in selected}
    actual = {name for name in records if name.endswith("/manifest.json")}
    require(actual == expected, "manifest inventory mismatch")
    return selected


def main():
    parser = QuietArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--probe", required=True, type=Path)
    parser.add_argument("--corpus", required=True, type=Path)
    args = parser.parse_args()
    source_root = Path(__file__).resolve().parents[1]
    source_commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=source_root, text=True, stderr=subprocess.DEVNULL
    ).strip()
    root = args.corpus.resolve()
    probe = args.probe.resolve()
    records, transfer_sha = read_transfer(root)
    selected = manifest_selection(records)
    for index, (rel, (size, expected)) in enumerate(records.items(), 1):
        actual = verified._hash_artifact(root, rel, verified.MAX_ARTIFACT_BYTES, exact=size)
        require(actual == expected, "corpus artifact SHA-256 mismatch")
        if index % 200 == 0:
            print(f"verified corpus hashes {index}/{len(records)}", flush=True)

    compiler = compiler_info()
    source_paths = ["include/hypercine/quality_state.h", "src/core/quality_state.cpp",
                    "upstream/Codec/quantize.c", "upstream/Codec/quantize.h", "upstream/Codec/wavelet.c",
                    "tests/validate_quality_state_corpus.py", "tests/validation_support.py",
                    "tests/validate_windows_reference.py", "tools/verify_windows_sdk_corpus.py",
                    "tools/p6_output_paths.py"]
    source_hashes = {name: digest(source_root / name) for name in source_paths}
    checked_frames, rate_state_transitions, probe_sha256 = replay_corpus(
        root, selected, records, probe)

    print(json.dumps({"status": "PASS", "manifest_count": len(selected), "checked_frames": checked_frames,
                      "transfer_sha256": transfer_sha, "transfer_files": len(records),
                      "transfer_bytes": sum(size for size, _ in records.values()), "probe_sha256": probe_sha256, "compiler": compiler,
                      "source_commit": source_commit,
                      "rate_state_transitions_observed": rate_state_transitions,
                      "source_sha256": source_hashes}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, TypeError, RuntimeError, RecursionError, subprocess.SubprocessError):
        print("FAIL quality-state replay (missing, changed, or invalid evidence)", file=sys.stderr)
        raise SystemExit(1)
