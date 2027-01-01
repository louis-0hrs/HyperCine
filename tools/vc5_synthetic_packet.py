# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Deterministic synthetic VC-5-like packet; never a conformance oracle.

``--packet`` writes the raw packet and ``--verify <ledger>`` re-derives a
receipt's claims and refuses a mismatch; neither is a conformance result.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "hypercine.vc5-synthetic-ledger/1"
SOURCE_FILES = (
    "CMakeLists.txt",
    "cmake/vc5_contract_inventory.cmake",
    "ci/run_standalone.py",
    "tests/test_vc5_synthetic_ledger.py",
    "tools/vc5_inspect.py",
    "tools/vc5_synthetic_packet.py",
)
COMMAND = ["python3", "-B", "tools/vc5_inspect.py", "--input", "<packet>", "--context", "<context>"]
# One aggregate wall-clock bound for both read-only Git probes, not a semantic
# gate: a hung git fails closed instead of stalling the ledger. The two probes
# together measured at most 0.78 s (rev-parse) + 1.89 s (cold no-optional-locks
# status) on an 8-vCPU host, so the former 3 s per-probe bound sat below a
# single cold probe. A valid emission can still exceed 8 s because of a slow
# probe, so callers must allow this aggregate deadline plus startup and
# hashing rather than a shorter fixed cap.
IDENTITY_TIMEOUT_S = 12

def segment(tag, value):
    return tag.to_bytes(2, "big") + value.to_bytes(2, "big")

def packet():
    """Assemble tags and payload independently of the inspector implementation."""
    return b"VC-5" + b"".join((
        segment(12, 3),       # synthetic ChannelCount
        segment(20, 48),      # synthetic Width
        segment(21, 48),      # synthetic Height
        segment(109, 0x2800), # ambiguity sentinel
        segment(0x6000, 1), bytes((0xA5, 0x5A, 0xC3, 0x3C)),
    ))

def working_manifest(root=ROOT):
    """Hash exact source bytes, independent of Git index/staging state."""
    manifest = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                for name in SOURCE_FILES}
    encoded = json.dumps({"command": COMMAND, "files": manifest}, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return manifest, hashlib.sha256(encoded).hexdigest()

def repository_identity(root=ROOT, timeout=IDENTITY_TIMEOUT_S):
    """Read commit, tree and dirty with one aggregate deadline for both probes."""
    deadline = time.monotonic() + timeout
    def git(*args):
        command = ["git", "-C", str(root), *args]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, timeout)
        # A regular-file stdout keeps the timeout bounded: a child that
        # inherits the handle (for example an fsmonitor hook) cannot hold a
        # pipe open and delay the kill past the aggregate deadline.
        with tempfile.TemporaryFile() as output:
            try:
                completed = subprocess.run(command, stdout=output, timeout=remaining)
            except subprocess.TimeoutExpired:
                raise subprocess.TimeoutExpired(command, timeout) from None
            output.seek(0)
            text = output.read().decode("utf-8")
        if completed.returncode != 0:
            raise subprocess.CalledProcessError(completed.returncode, command,
                                                output=text)
        return text.strip()
    commit, tree = git("rev-parse", "HEAD", "HEAD^{tree}").splitlines()
    # Include non-ignored untracked files even if local status output hides them.
    # Skip the optional index write: after a fresh clone it costs seconds and
    # leaves the porcelain lines unchanged.
    dirty = bool(git("--no-optional-locks", "status", "--porcelain",
                     "--untracked-files=normal"))
    return commit, tree, dirty

def claims(root=ROOT):
    """Recomputable receipt claims; no repository identity probe.

    Emitter and verifier share this one source of truth, so a receipt and its
    re-derivation cannot drift apart.
    """
    data = packet()
    files, manifest_digest = working_manifest(root)
    return {
        "schema": SCHEMA,
        "scope": "synthetic_partial_structure_only",
        "standard": {"edition": "ST 2073-1:2017", "part": 1,
                     "feature_set": "elementary header/chunk framing subset"},
        "source": {"files": files, "manifest_sha256": manifest_digest},
        "build": {"command": COMMAND, "manifest_sha256": manifest_digest},
        "packet": {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                   "hex": data.hex()},
        "expectations": [
            {"field": "framing", "tag": None, "expected": "VC-5"},
            {"field": "ChannelCount", "tag": 12, "expected": 3},
            {"field": "Width", "tag": 20, "expected": 48},
            {"field": "Height", "tag": 21, "expected": 48},
            {"field": "PrescaleShift", "tag": 109, "raw": 0x2800,
             "table_b1": [0, 0, 8], "reference_layout": [0, 2, 2],
             "status": "UNQUALIFIED",
             "reason": "UNRESOLVED_PACKING_INTERPRETATION"},
            {"field": "chunk", "tag": "0x6000", "payload_bytes": 4},
        ],
        "conformance": "BLOCKED_REFERENCE",
        "limits": ["No normative bitstream claim", "No external SMPTE material",
                   "No decoder or pixel conformance claim"],
    }

def ledger(root=ROOT):
    """The emitted receipt: recomputable claims plus recorded identity."""
    commit, tree, dirty = repository_identity(root)
    document = claims(root)
    document["source"].update({"commit": commit, "committed_tree": tree, "dirty": dirty})
    document["build"].update({
        "python_version": sys.version.split()[0],
        "python_executable_sha256": hashlib.sha256(
            Path(sys.executable).read_bytes()).hexdigest()})
    return document

VERIFICATION_SCHEMA = "hypercine.vc5-ledger-verification/1"
MAX_LEDGER_BYTES = 1024 * 1024
RECORDED_SOURCE = ("commit", "committed_tree", "dirty")
RECORDED_BUILD = ("python_executable_sha256", "python_version")
DERIVED_CLAIMS = ("schema", "scope", "standard", "conformance", "limits",
                  "packet", "expectations")

class Refused(ValueError):
    """Safe fixed-code refusal; never carries a path or a receipt value."""

def identity(value, length):
    return type(value) is str and re.fullmatch("[0-9a-f]{%d}" % length, value) is not None

def field(value, name):
    return value.get(name) if type(value) is dict else None

def object_keys(value):
    if type(value) is not dict or any(type(key) is not str for key in value):
        return None
    return sorted(value)

def strict_json_equal(left, right):
    """Compare JSON values with exact types: true != 1 and 1 != 1.0 anywhere.

    The comparison is iterative and admits only JSON types, so non-JSON Python
    values, non-finite floats and deeply nested documents can neither pass nor
    exhaust the stack.
    """
    stack = [(left, right)]
    while stack:
        a, b = stack.pop()
        if type(a) is not type(b):
            return False
        if type(a) is dict:
            if object_keys(a) is None or a.keys() != b.keys():
                return False
            stack.extend((a[key], b[key]) for key in a)
        elif type(a) is list:
            if len(a) != len(b):
                return False
            stack.extend(zip(a, b))
        elif type(a) is float:
            if not (math.isfinite(a) and math.isfinite(b) and a == b):
                return False
        elif type(a) is str or type(a) is bool or type(a) is int or a is None:
            if a != b:
                return False
        else:
            return False
    return True

def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Refused("LEDGER_JSON")
        result[key] = value
    return result

def reject_constant(text):
    raise Refused("LEDGER_JSON")

def read_ledger(path):
    """Bounded strict JSON read of a regular file; a refusal never echoes a path."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        raise Refused("LEDGER_UNREADABLE") from None
    try:
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise Refused("LEDGER_UNREADABLE")
            raw = stream.read(MAX_LEDGER_BYTES + 1)
    except OSError:
        raise Refused("LEDGER_UNREADABLE") from None
    if len(raw) > MAX_LEDGER_BYTES:
        raise Refused("LEDGER_BUDGET")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                          parse_constant=reject_constant)
    except Refused:
        raise
    except (ValueError, RecursionError):
        raise Refused("LEDGER_JSON") from None

def verification(rows):
    refused = [row["claim"] for row in rows if row["status"] == "REFUSED"]
    return {"schema": VERIFICATION_SCHEMA,
            "status": "REFUSED" if refused else "VERIFIED",
            "reason": refused[0] if refused else "CLAIMS_REDERIVED",
            "claims": rows}

def verify(document, root=ROOT):
    """Refuse a receipt that does not re-derive from this tree.

    Derived claims are re-derived from this tree and must match with exact JSON
    types. Recorded commit/tree/dirty and interpreter identity are historical
    facts: only their shape is checked and their row status is SHAPE_ONLY,
    never VERIFIED identity. Equality proves identity only, never conformance,
    pixels or decoder correctness.
    """
    try:
        expected = claims(root)
    except OSError:
        return verification([{"claim": "tree", "status": "REFUSED"}])
    rows = []
    def row(name, status):
        rows.append({"claim": name, "status": status})
    def same(name, value, reference):
        row(name, "VERIFIED" if strict_json_equal(value, reference) else "REFUSED")
    def recorded(name, shape_ok):
        row(name, "SHAPE_ONLY" if shape_ok else "REFUSED")
    row("document", "VERIFIED" if type(document) is dict else "REFUSED")
    if type(document) is not dict:
        return verification(rows)
    same("fields", object_keys(document), sorted(expected))
    for name in DERIVED_CLAIMS:
        same(name, document.get(name), expected[name])
    source = field(document, "source")
    same("source_fields", object_keys(source),
         sorted(list(expected["source"]) + list(RECORDED_SOURCE)))
    same("source_files", field(source, "files"), expected["source"]["files"])
    same("source_manifest", field(source, "manifest_sha256"),
         expected["source"]["manifest_sha256"])
    recorded("source_identity",
             identity(field(source, "commit"), 40)
             and identity(field(source, "committed_tree"), 40)
             and type(field(source, "dirty")) is bool)
    build = field(document, "build")
    same("build_fields", object_keys(build),
         sorted(list(expected["build"]) + list(RECORDED_BUILD)))
    same("build_command", field(build, "command"), expected["build"]["command"])
    same("build_manifest", field(build, "manifest_sha256"),
         expected["build"]["manifest_sha256"])
    recorded("build_identity",
             identity(field(build, "python_executable_sha256"), 64)
             and type(field(build, "python_version")) is str
             and re.fullmatch("[0-9][A-Za-z0-9.+_-]{0,31}",
                              field(build, "python_version")) is not None)
    return verification(rows)

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Dispatch exact forms before reading a receipt. Parsing a malformed
    # command with argparse can echo its path or accept a stray --help.
    if argv in (["--help"], ["-h"]):
        parser = argparse.ArgumentParser(description=__doc__)
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument("--packet", action="store_true",
                           help="write the raw synthetic packet to stdout")
        modes.add_argument("--verify", metavar="LEDGER", help="check a synthetic ledger")
        parser.print_help()
        return 0
    if argv == ["--packet"]:
        sys.stdout.buffer.write(packet())
        return 0
    if argv:
        if (len(argv) != 2 or argv[0] != "--verify" or
                not argv[1] or argv[1].startswith("-")):
            print(json.dumps({"schema": VERIFICATION_SCHEMA, "status": "REFUSED",
                              "reason": "VERIFY_ARGUMENTS"}, sort_keys=True))
            return 1
        try:
            result = verify(read_ledger(argv[1]))
        except Refused as refusal:
            print(json.dumps({"schema": VERIFICATION_SCHEMA, "status": "REFUSED",
                              "reason": str(refusal)}, sort_keys=True))
            return 1
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
        return 0 if result["status"] == "VERIFIED" else 1
    try:
        document = ledger()
    except subprocess.TimeoutExpired:
        print(json.dumps({"error": "LEDGER_REFUSED",
                          "reason": "GIT_IDENTITY_TIMEOUT"}, sort_keys=True))
        return 1
    print(json.dumps(document, sort_keys=True, separators=(",", ":")))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
