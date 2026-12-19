# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Deterministic synthetic VC-5-like packet; never a conformance oracle.

``--packet`` writes the raw packet and ``--verify <ledger>`` re-derives a
receipt's claims and refuses a mismatch; neither is a conformance result.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys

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

def repository_identity(root=ROOT):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args],
                                       text=True, timeout=3).strip()
    commit = git("rev-parse", "HEAD")
    tree = git("rev-parse", "HEAD^{tree}")
    # Include non-ignored untracked files even if local status output hides them.
    dirty = bool(git("status", "--porcelain", "--untracked-files=normal"))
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

class Refused(ValueError):
    """Safe fixed-code refusal; never carries a path or a receipt value."""

def identity(value, length):
    return type(value) is str and re.fullmatch("[0-9a-f]{%d}" % length, value) is not None

def field(value, name):
    return value.get(name) if type(value) is dict else None

def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Refused("LEDGER_JSON")
        result[key] = value
    return result

def read_ledger(path):
    """Bounded strict JSON read; a refusal never echoes the path or a value."""
    try:
        with open(path, "rb") as stream:
            raw = stream.read(MAX_LEDGER_BYTES + 1)
    except OSError:
        raise Refused("LEDGER_UNREADABLE")
    if len(raw) > MAX_LEDGER_BYTES:
        raise Refused("LEDGER_BUDGET")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise Refused("LEDGER_JSON")

def verification(rows):
    refused = [row["claim"] for row in rows if row["status"] == "REFUSED"]
    return {"schema": VERIFICATION_SCHEMA,
            "status": "REFUSED" if refused else "VERIFIED",
            "reason": refused[0] if refused else "CLAIMS_REDERIVED",
            "claims": rows}

def verify(document, root=ROOT):
    """Refuse a receipt that does not re-derive from this tree.

    Equality proves identity only, never conformance, pixels or decoder
    correctness; the blocked-reference claim is re-derived too, so a receipt
    that overclaims is refused instead of accepted as written. Recorded
    commit/tree/dirty and interpreter identity are shape-checked only, so a
    receipt that misstates them is not detected here.
    """
    try:
        expected = claims(root)
    except OSError:
        return verification([{"claim": "tree", "status": "REFUSED"}])
    rows = []
    def row(name, ok):
        rows.append({"claim": name, "status": "VERIFIED" if ok else "REFUSED"})
    def same(name, value, reference):
        row(name, type(value) is type(reference) and value == reference)
    row("document", type(document) is dict)
    if type(document) is not dict:
        return verification(rows)
    same("fields", sorted(document), sorted(expected))
    for name in ("schema", "scope", "standard", "conformance", "limits",
                 "packet", "expectations"):
        same(name, document.get(name), expected[name])
    source = field(document, "source")
    same("source_fields", sorted(source) if type(source) is dict else None,
         sorted(list(expected["source"]) + list(RECORDED_SOURCE)))
    same("source_files", field(source, "files"), expected["source"]["files"])
    same("source_manifest", field(source, "manifest_sha256"),
         expected["source"]["manifest_sha256"])
    row("source_identity", identity(field(source, "commit"), 40)
        and identity(field(source, "committed_tree"), 40)
        and type(field(source, "dirty")) is bool)
    build = field(document, "build")
    same("build_fields", sorted(build) if type(build) is dict else None,
         sorted(list(expected["build"]) + list(RECORDED_BUILD)))
    same("build_command", field(build, "command"), expected["build"]["command"])
    same("build_manifest", field(build, "manifest_sha256"),
         expected["build"]["manifest_sha256"])
    row("build_identity", identity(field(build, "python_executable_sha256"), 64)
        and type(field(build, "python_version")) is str
        and re.fullmatch("[0-9][A-Za-z0-9.+_-]{0,31}",
                         field(build, "python_version")) is not None)
    return verification(rows)

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--verify"]:
        # argparse would echo argv in an error; a refusal must never do that.
        if len(argv) != 2:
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", action="store_true",
                        help="write the raw synthetic packet to stdout")
    args = parser.parse_args(argv)
    if args.packet:
        sys.stdout.buffer.write(packet())
    else:
        print(json.dumps(ledger(), sort_keys=True, separators=(",", ":")))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
