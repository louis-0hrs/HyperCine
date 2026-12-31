#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fail-closed matched-input gate for the #159 pinned reference artifacts.

A lane may make a matched-input claim only after BOTH pinned artifacts match
their full SHA-256 digest and byte length. The gate reads files in bounded
chunks (one fixed-size buffer, never a whole-file read), so multi-megabyte
inputs do not dictate process memory.

A lane without the artifacts reports ``BLOCKED_MATCHED_INPUT``; a present
artifact with different bytes reports ``MATCHED_INPUT_MISMATCH``. A synthetic
control is never ``PASS``, even when the pinned artifacts happen to be
verified: it is a separate evidence kind and is labelled as such.

This module authenticates bytes only. It does not run a decoder, certify
provenance beyond the pinned digests, or promote a synthetic control to an
oracle. Private paths and raw bytes are never included in the JSON output.

Because no decoder runs here, the default verdict for verified input with an
``original_sdk_matched_input`` evidence kind is ``MATCHED_INPUT_ONLY``: it
reports that the pinned bytes are present, not that any observation was made.
An observation label is reported only when explicitly supplied through a
supported ``contract`` classification; missing or unsupported labels are
rejected instead of silently becoming ``PASS``.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

SHA256 = re.compile(r'[0-9a-f]{64}\Z')

# Full-file pins from issue #159 / #161 (public values, not artifact bytes).
PACKET = {
    'role': 'packet',
    'sha256': '2b9a28dec5b015bf76a1ba3bce5a458167bd07bd061dbb59a97c00eece4fec52',
    'byte_length': 900396,
}
SOURCE_BGRA = {
    'role': 'source_bgra',
    'sha256': '45c166c3d6a3710d620ff5d738980224edf53cf9ce1bceb87267e474294afff1',
    'byte_length': 8294400,
}
PINS = (PACKET, SOURCE_BGRA)

# Fixed buffer: hashing streams through this many bytes at a time.
CHUNK_BYTES = 1 << 20

DEFAULT_PACKET_NAME = 'reference.cfhd'
DEFAULT_SOURCE_NAME = 'source.bgra'

GATE_VERIFIED = 'MATCHED_INPUT_VERIFIED'
GATE_BLOCKED = 'BLOCKED_MATCHED_INPUT'
GATE_MISMATCH = 'MATCHED_INPUT_MISMATCH'
GATE_STATUSES = (GATE_VERIFIED, GATE_BLOCKED, GATE_MISMATCH)

ARTIFACT_VERIFIED = 'VERIFIED'
ARTIFACT_MISSING = 'MISSING'
ARTIFACT_UNREADABLE = 'UNREADABLE'
ARTIFACT_NOT_REGULAR = 'NOT_REGULAR'
ARTIFACT_SIZE_MISMATCH = 'SIZE_MISMATCH'
ARTIFACT_DIGEST_MISMATCH = 'DIGEST_MISMATCH'
ARTIFACT_FAILURES = (ARTIFACT_NOT_REGULAR, ARTIFACT_SIZE_MISMATCH,
                     ARTIFACT_DIGEST_MISMATCH)

EVIDENCE_ORACLE = 'original_sdk_matched_input'
EVIDENCE_SYNTHETIC = 'linux_synthetic_control'
EVIDENCE_KINDS = (EVIDENCE_ORACLE, EVIDENCE_SYNTHETIC)
SYNTHETIC_CLASSIFICATION = 'SYNTHETIC_CONTROL'
# Input-only default: verified bytes, no decode observation yet.
INPUT_ONLY_CLASSIFICATION = 'MATCHED_INPUT_ONLY'
# Observation labels this gate may forward; mirrors contract.classify().
OBSERVATION_CLASSIFICATIONS = (
    'PASS',
    'ENCODE_BITSTREAM_MISMATCH',
    'REFERENCE_EVIDENCE_INCOMPLETE',
    'REFERENCE_DECODE_ERROR',
    'REFERENCE_DECODER_NONDETERMINISTIC',
    'DECODE_QUALITY_FAILURE_STABLE',
)


def _check_pin(pin):
    if (not isinstance(pin, dict) or
            set(pin) != {'role', 'sha256', 'byte_length'} or
            not isinstance(pin['role'], str) or not pin['role'] or
            not isinstance(pin['sha256'], str) or not SHA256.fullmatch(pin['sha256']) or
            type(pin['byte_length']) is not int or pin['byte_length'] <= 0):
        raise ValueError('invalid artifact pin')
    return pin


def _check_chunk(chunk_bytes):
    if type(chunk_bytes) is not int or chunk_bytes <= 0:
        raise ValueError('chunk_bytes must be a positive integer')
    return chunk_bytes


def stream_sha256(stream, expected_bytes, chunk_bytes=CHUNK_BYTES):
    """Hash at most ``expected_bytes + 1`` bytes, one bounded chunk at a time.

    Reading stops one byte past the pinned length: that is enough to classify
    an exact, short or oversized file without ever loading the whole file.
    Returns ``(observed_byte_length, sha256_hex)``.
    """
    _check_chunk(chunk_bytes)
    if type(expected_bytes) is not int or expected_bytes < 0:
        raise ValueError('expected_bytes must be a non-negative integer')
    digest = hashlib.sha256()
    length = 0
    remaining = expected_bytes + 1
    while remaining > 0:
        block = stream.read(min(chunk_bytes, remaining))
        if not block:
            break
        length += len(block)
        digest.update(block)
        remaining -= len(block)
    return length, digest.hexdigest()


def hash_file(path, expected_bytes, chunk_bytes=CHUNK_BYTES):
    """Bound-read helper for large files; never calls ``read()`` without a size."""
    with Path(path).open('rb') as stream:
        return stream_sha256(stream, expected_bytes, chunk_bytes)


def verify_artifact(path, pin, chunk_bytes=CHUNK_BYTES):
    """Verify one artifact against its full SHA-256 and byte-length pin."""
    pin = _check_pin(pin)
    _check_chunk(chunk_bytes)
    result = {
        'role': pin['role'],
        'expected': {'byte_length': pin['byte_length'], 'sha256': pin['sha256']},
        'observed': None,
        'status': ARTIFACT_MISSING,
    }
    if path is None or str(path) == '':
        return result
    artifact = Path(path)
    try:
        if not artifact.exists():
            return result
        mode = artifact.stat().st_mode
        if not stat.S_ISREG(mode):
            result['status'] = ARTIFACT_NOT_REGULAR
            return result
        with artifact.open('rb') as stream:
            length, digest = stream_sha256(stream, pin['byte_length'], chunk_bytes)
    except OSError:
        result['status'] = ARTIFACT_UNREADABLE
        return result
    result['observed'] = {'byte_length': length, 'sha256': digest}
    if length != pin['byte_length']:
        result['status'] = ARTIFACT_SIZE_MISMATCH
    elif digest != pin['sha256']:
        result['status'] = ARTIFACT_DIGEST_MISMATCH
    else:
        result['status'] = ARTIFACT_VERIFIED
    return result


def gate(packet_path, source_path, pins=PINS, chunk_bytes=CHUNK_BYTES):
    """Verify both artifacts; any failure is fail-closed and never PASS."""
    if not isinstance(pins, (list, tuple)) or len(pins) != 2:
        raise ValueError('exactly two artifact pins are required')
    packet_pin, source_pin = (_check_pin(pin) for pin in pins)
    if (packet_pin['role'], source_pin['role']) != ('packet', 'source_bgra'):
        raise ValueError('pins must cover packet and source_bgra')
    artifacts = [
        verify_artifact(packet_path, packet_pin, chunk_bytes),
        verify_artifact(source_path, source_pin, chunk_bytes),
    ]
    statuses = {artifact['status'] for artifact in artifacts}
    if statuses & set(ARTIFACT_FAILURES):
        gate_status = GATE_MISMATCH
    elif statuses == {ARTIFACT_VERIFIED}:
        gate_status = GATE_VERIFIED
    else:
        # Missing or unreadable input is blocked, not silently skipped/passed.
        gate_status = GATE_BLOCKED
    return {
        'schema_version': 1,
        'gate_status': gate_status,
        'both_artifacts_verified': gate_status == GATE_VERIFIED,
        'artifacts': artifacts,
        'read_buffer_bytes': chunk_bytes,
    }


def classify_claim(evidence_kind, gate_status, observation_classification=None):
    """Combine the matched-input gate with an evidence class.

    Only an original-SDK matched-input arm with verified artifacts and an
    explicit supported observation can carry an observation label. Without an
    observation the verdict is input-only (MATCHED_INPUT_ONLY): this gate
    verifies bytes and never decodes, so the default cannot be PASS. A
    synthetic control stays labelled SYNTHETIC_CONTROL, and an unverified lane
    is BLOCKED_MATCHED_INPUT or MATCHED_INPUT_MISMATCH.
    """
    if evidence_kind not in EVIDENCE_KINDS:
        raise ValueError('unsupported evidence kind')
    if gate_status not in GATE_STATUSES:
        raise ValueError('unsupported gate status')
    if observation_classification is not None:
        if (not isinstance(observation_classification, str) or
                observation_classification not in OBSERVATION_CLASSIFICATIONS):
            raise ValueError('unsupported observation classification')
    if gate_status == GATE_MISMATCH:
        return GATE_MISMATCH
    if gate_status == GATE_BLOCKED:
        return GATE_BLOCKED
    if evidence_kind == EVIDENCE_SYNTHETIC:
        return SYNTHETIC_CLASSIFICATION
    if observation_classification is None:
        return INPUT_ONLY_CLASSIFICATION
    return observation_classification


def _paths_from_arguments(args, environ):
    packet = args.packet or environ.get('HYPERCINE_MATCHED_INPUT_PACKET')
    source = args.source or environ.get('HYPERCINE_MATCHED_INPUT_SOURCE')
    golden = environ.get('HYPERCINE_GOLDEN_DIR')
    if golden:
        root = Path(golden)
        if packet is None:
            packet = root / (args.packet_name or DEFAULT_PACKET_NAME)
        if source is None:
            source = root / (args.source_name or DEFAULT_SOURCE_NAME)
    return packet, source


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--packet', help='path to the pinned CFHD packet')
    parser.add_argument('--source', help='path to the pinned source BGRA')
    parser.add_argument('--packet-name', help='relative packet name under HYPERCINE_GOLDEN_DIR')
    parser.add_argument('--source-name', help='relative source name under HYPERCINE_GOLDEN_DIR')
    parser.add_argument('--evidence-kind', choices=EVIDENCE_KINDS)
    parser.add_argument('--observation', default=None,
                        help='explicit observation classification to gate; '
                             'omitted reports the input-only verdict')
    args = parser.parse_args(argv)
    try:
        packet, source = _paths_from_arguments(args, os.environ)
        result = gate(packet, source)
        if args.evidence_kind:
            result['claim_classification'] = classify_claim(
                args.evidence_kind, result['gate_status'], args.observation)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
    except (OSError, TypeError, ValueError):
        # Never echo untrusted paths or evidence into publishable diagnostics.
        print(json.dumps({'schema_version': 1, 'gate_status': 'INVALID_INPUT',
                          'both_artifacts_verified': False}, sort_keys=True))
        return 2
    if result['gate_status'] == GATE_VERIFIED:
        return 0
    if result['gate_status'] == GATE_BLOCKED:
        return 77  # CTest SKIP: blocked, never PASS.
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
