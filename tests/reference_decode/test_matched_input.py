# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Synthetic and absent-input controls for the #159 matched-input gate.

No private artifact bytes are required here. The positive arm that needs the
real pinned bytes is registered separately (CTest SKIP on lanes without them).
"""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import matched_input as gate


def make_pin(role, data):
    return {'role': role, 'sha256': hashlib.sha256(data).hexdigest(),
            'byte_length': len(data)}


class TrackingStream:
    """Fails if the helper performs an unbounded read or exceeds its chunk."""

    def __init__(self, data, chunk_bytes):
        self._stream = io.BytesIO(data)
        self._chunk_bytes = chunk_bytes
        self.requests = []

    def read(self, size=-1):
        if size is None or size < 0:
            raise AssertionError('unbounded read')
        if size > self._chunk_bytes:
            raise AssertionError('chunk bound exceeded')
        self.requests.append(size)
        return self._stream.read(size)


class MatchedInputContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.packet_data = b'p' * 130
        self.source_data = b's' * 257
        self.packet = self.root / gate.DEFAULT_PACKET_NAME
        self.source = self.root / gate.DEFAULT_SOURCE_NAME
        self.packet.write_bytes(self.packet_data)
        self.source.write_bytes(self.source_data)
        self.pins = (make_pin('packet', self.packet_data),
                     make_pin('source_bgra', self.source_data))

    def clean_environment(self, **extra):
        environment = {key: value for key, value in os.environ.items()
                       if key not in ('HYPERCINE_GOLDEN_DIR',
                                      'HYPERCINE_MATCHED_INPUT_PACKET',
                                      'HYPERCINE_MATCHED_INPUT_SOURCE')}
        environment.update(extra)
        return environment

    def run_cli(self, *arguments, **environment):
        return subprocess.run(
            [sys.executable, '-B', str(Path(gate.__file__)), *arguments],
            capture_output=True, text=True,
            env=self.clean_environment(**environment))

    def test_pinned_digests_are_exact_full_sha256(self):
        self.assertEqual(gate.PACKET['role'], 'packet')
        self.assertEqual(gate.PACKET['sha256'],
                         '2b9a28dec5b015bf76a1ba3bce5a458167bd07bd061dbb59a97c00eece4fec52')
        self.assertEqual(gate.PACKET['byte_length'], 900396)
        self.assertEqual(gate.SOURCE_BGRA['role'], 'source_bgra')
        self.assertEqual(gate.SOURCE_BGRA['sha256'],
                         '45c166c3d6a3710d620ff5d738980224edf53cf9ce1bceb87267e474294afff1')
        self.assertEqual(gate.SOURCE_BGRA['byte_length'], 8294400)
        self.assertEqual(gate.PINS, (gate.PACKET, gate.SOURCE_BGRA))
        for pin in gate.PINS:
            self.assertRegex(pin['sha256'], r'\A[0-9a-f]{64}\Z')

    def test_stream_hash_uses_bounded_chunks_only(self):
        data = bytes(range(100))
        stream = TrackingStream(data, 7)
        length, digest = gate.stream_sha256(stream, len(data), 7)
        self.assertEqual(length, len(data))
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        self.assertGreater(len(stream.requests), 1)
        self.assertTrue(all(0 < request <= 7 for request in stream.requests))

    def test_stream_hash_stops_one_byte_past_pin(self):
        data = b'abcdefghij'
        stream = TrackingStream(data, 3)
        length, digest = gate.stream_sha256(stream, 4, 3)
        self.assertEqual(length, 5)
        self.assertEqual(digest, hashlib.sha256(data[:5]).hexdigest())
        self.assertLessEqual(sum(stream.requests), 5)
        # Short and exact inputs still hash all available bytes.
        self.assertEqual(gate.stream_sha256(io.BytesIO(b'abc'), 10, 2)[0], 3)
        self.assertEqual(gate.stream_sha256(io.BytesIO(b'abcdef'), 6, 2)[0], 6)

    def test_invalid_hash_parameters_are_rejected(self):
        for chunk in (0, -1, True, 1.5):
            with self.subTest(chunk=chunk), self.assertRaises(ValueError):
                gate.stream_sha256(io.BytesIO(b'x'), 4, chunk)
        with self.assertRaises(ValueError):
            gate.stream_sha256(io.BytesIO(b'x'), -1, 1)

    def test_both_artifacts_must_match_before_verified(self):
        result = gate.gate(self.packet, self.source, self.pins, chunk_bytes=16)
        self.assertEqual(result['gate_status'], gate.GATE_VERIFIED)
        self.assertTrue(result['both_artifacts_verified'])
        self.assertEqual(result['read_buffer_bytes'], 16)
        self.assertEqual({artifact['role'] for artifact in result['artifacts']},
                         {'packet', 'source_bgra'})
        self.assertEqual([artifact['status'] for artifact in result['artifacts']],
                         ['VERIFIED', 'VERIFIED'])
        self.assertEqual(result['artifacts'][0]['observed']['sha256'],
                         self.pins[0]['sha256'])
        self.assertEqual(result['artifacts'][1]['observed']['byte_length'], len(self.source_data))
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_missing_artifact_is_blocked_not_pass(self):
        for packet, source in ((None, None), (self.packet, None), (None, self.source),
                               (self.root / 'absent.cfhd', self.source)):
            with self.subTest(packet=packet is not None, source=source is not None):
                result = gate.gate(packet, source, self.pins, chunk_bytes=16)
                self.assertEqual(result['gate_status'], gate.GATE_BLOCKED)
                self.assertFalse(result['both_artifacts_verified'])
                missing = [artifact for artifact in result['artifacts']
                           if artifact['status'] == gate.ARTIFACT_MISSING]
                self.assertTrue(missing)
                self.assertIsNone(missing[0]['observed'])

    def test_blank_environment_reports_blocked(self):
        result = self.run_cli('--evidence-kind', gate.EVIDENCE_ORACLE)
        self.assertEqual(result.returncode, 77)
        document = json.loads(result.stdout)
        self.assertEqual(document['gate_status'], gate.GATE_BLOCKED)
        self.assertEqual(document['claim_classification'], gate.GATE_BLOCKED)
        self.assertEqual(result.stderr, '')

    def test_unbound_golden_directory_is_blocked(self):
        result = self.run_cli('--evidence-kind', gate.EVIDENCE_SYNTHETIC,
                              HYPERCINE_GOLDEN_DIR=str(self.root / 'empty'))
        self.assertEqual(result.returncode, 77)
        document = json.loads(result.stdout)
        self.assertEqual(document['gate_status'], gate.GATE_BLOCKED)
        self.assertEqual(document['claim_classification'], gate.GATE_BLOCKED)
        self.assertNotEqual(document['claim_classification'], 'PASS')

    def test_changed_digest_or_size_is_mismatch(self):
        changed = bytearray(self.packet_data)
        changed[0] ^= 1
        self.packet.write_bytes(bytes(changed))
        result = gate.gate(self.packet, self.source, self.pins, chunk_bytes=16)
        self.assertEqual(result['gate_status'], gate.GATE_MISMATCH)
        self.assertEqual(result['artifacts'][0]['status'], gate.ARTIFACT_DIGEST_MISMATCH)
        self.assertEqual(result['artifacts'][1]['status'], gate.ARTIFACT_VERIFIED)

        self.packet.write_bytes(self.packet_data + b'x')
        result = gate.gate(self.packet, self.source, self.pins, chunk_bytes=16)
        self.assertEqual(result['gate_status'], gate.GATE_MISMATCH)
        self.assertEqual(result['artifacts'][0]['status'], gate.ARTIFACT_SIZE_MISMATCH)

        self.packet.write_bytes(self.packet_data[:-1])
        result = gate.gate(self.packet, self.source, self.pins, chunk_bytes=16)
        self.assertEqual(result['gate_status'], gate.GATE_MISMATCH)
        self.assertEqual(result['artifacts'][0]['status'], gate.ARTIFACT_SIZE_MISMATCH)

    def test_mismatch_takes_precedence_over_missing(self):
        self.source.write_bytes(b'changed')
        result = gate.gate(self.root / 'absent.cfhd', self.source, self.pins, chunk_bytes=16)
        self.assertEqual(result['gate_status'], gate.GATE_MISMATCH)

    def test_non_regular_artifact_is_mismatch(self):
        directory = self.root / 'directory'
        directory.mkdir()
        result = gate.gate(directory, self.source, self.pins, chunk_bytes=16)
        self.assertEqual(result['gate_status'], gate.GATE_MISMATCH)
        self.assertEqual(result['artifacts'][0]['status'], gate.ARTIFACT_NOT_REGULAR)

    def test_invalid_pins_are_rejected(self):
        with self.assertRaises(ValueError):
            gate.verify_artifact(self.packet, {'role': 'packet', 'sha256': 'abc',
                                               'byte_length': 1})
        with self.assertRaises(ValueError):
            gate.gate(self.packet, self.source, self.pins[:1])
        swapped = (make_pin('source_bgra', self.source_data),
                   make_pin('packet', self.packet_data))
        with self.assertRaises(ValueError):
            gate.gate(self.packet, self.source, swapped)
        # Strict schema: an extra key is not silently ignored.
        with self.assertRaises(ValueError):
            gate.verify_artifact(self.packet, dict(self.pins[0], extra=1))

    def test_synthetic_control_can_never_be_pass(self):
        verified = gate.gate(self.packet, self.source, self.pins, chunk_bytes=16)
        self.assertEqual(verified['gate_status'], gate.GATE_VERIFIED)
        for status in gate.GATE_STATUSES:
            claim = gate.classify_claim(gate.EVIDENCE_SYNTHETIC, status, 'PASS')
            self.assertNotEqual(claim, 'PASS')
            self.assertNotEqual(
                gate.classify_claim(gate.EVIDENCE_SYNTHETIC, status), 'PASS')
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_SYNTHETIC, gate.GATE_VERIFIED, 'PASS'),
            gate.SYNTHETIC_CLASSIFICATION)
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_SYNTHETIC, gate.GATE_VERIFIED),
            gate.SYNTHETIC_CLASSIFICATION)
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_SYNTHETIC, gate.GATE_BLOCKED, 'PASS'),
            gate.GATE_BLOCKED)
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_SYNTHETIC, gate.GATE_MISMATCH, 'PASS'),
            gate.GATE_MISMATCH)

    def test_oracle_claim_requires_verified_gate_and_observation(self):
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_VERIFIED, 'PASS'), 'PASS')
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_VERIFIED,
                                'REFERENCE_DECODER_NONDETERMINISTIC'),
            'REFERENCE_DECODER_NONDETERMINISTIC')
        # Input-only default: verified bytes, no decode observation claimed.
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_VERIFIED),
            gate.INPUT_ONLY_CLASSIFICATION)
        self.assertNotEqual(gate.INPUT_ONLY_CLASSIFICATION, 'PASS')
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_BLOCKED, 'PASS'),
            gate.GATE_BLOCKED)
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_MISMATCH, 'PASS'),
            gate.GATE_MISMATCH)
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_BLOCKED),
            gate.GATE_BLOCKED)
        self.assertEqual(
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_MISMATCH),
            gate.GATE_MISMATCH)
        with self.assertRaises(ValueError):
            gate.classify_claim('unknown_kind', gate.GATE_VERIFIED, 'PASS')
        with self.assertRaises(ValueError):
            gate.classify_claim(gate.EVIDENCE_ORACLE, 'UNKNOWN', 'PASS')
        with self.assertRaises(ValueError):
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_VERIFIED, '')
        with self.assertRaises(ValueError):
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_VERIFIED, 'ACCEPTED')
        with self.assertRaises(ValueError):
            gate.classify_claim(gate.EVIDENCE_ORACLE, gate.GATE_VERIFIED, 0)
        with self.assertRaises(ValueError):
            gate.classify_claim(gate.EVIDENCE_SYNTHETIC, gate.GATE_VERIFIED, 'ACCEPTED')

    def test_verified_input_defaults_to_input_only_verdict(self):
        # CLI path with verified bytes but no observation must not report PASS.
        original_gate = gate.gate
        patched = lambda packet, source: original_gate(packet, source, self.pins, 16)
        with mock.patch.object(gate, 'gate', patched):
            with mock.patch('sys.stdout', new_callable=io.StringIO) as out:
                code = gate.main(['--packet', str(self.packet),
                                  '--source', str(self.source),
                                  '--evidence-kind', gate.EVIDENCE_ORACLE])
        self.assertEqual(code, 0)
        document = json.loads(out.getvalue())
        self.assertEqual(document['gate_status'], gate.GATE_VERIFIED)
        self.assertEqual(document['claim_classification'],
                         gate.INPUT_ONLY_CLASSIFICATION)
        self.assertNotEqual(document['claim_classification'], 'PASS')

    def test_cli_requires_supported_observation_label(self):
        original_gate = gate.gate
        patched = lambda packet, source: original_gate(packet, source, self.pins, 16)
        with mock.patch.object(gate, 'gate', patched):
            with mock.patch('sys.stdout', new_callable=io.StringIO) as out:
                code = gate.main(['--packet', str(self.packet),
                                  '--source', str(self.source),
                                  '--evidence-kind', gate.EVIDENCE_ORACLE,
                                  '--observation', 'PASS'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())['claim_classification'], 'PASS')
        for bad in ('ACCEPTED', '', 'pass'):
            with mock.patch.object(gate, 'gate', patched):
                with mock.patch('sys.stdout', new_callable=io.StringIO) as out:
                    code = gate.main(['--packet', str(self.packet),
                                      '--source', str(self.source),
                                      '--evidence-kind', gate.EVIDENCE_ORACLE,
                                      '--observation', bad])
            self.assertEqual(code, 2, bad)
            document = json.loads(out.getvalue())
            self.assertEqual(document['gate_status'], 'INVALID_INPUT')
            self.assertNotIn(str(self.root), out.getvalue())

    def test_cli_reports_blocked_without_echoing_paths(self):
        missing_packet = self.root / 'private-location-packet.cfhd'
        missing_source = self.root / 'private-location-source.bgra'
        result = self.run_cli('--packet', str(missing_packet),
                              '--source', str(missing_source),
                              '--evidence-kind', gate.EVIDENCE_ORACLE)
        self.assertEqual(result.returncode, 77)
        self.assertEqual(result.stderr, '')
        document = json.loads(result.stdout)
        self.assertEqual(document['gate_status'], gate.GATE_BLOCKED)
        self.assertEqual(document['claim_classification'], gate.GATE_BLOCKED)
        self.assertNotIn('private-location', result.stdout + result.stderr)
        self.assertNotIn(str(self.root), result.stdout + result.stderr)

    def test_cli_reports_mismatch_for_wrong_bytes(self):
        result = self.run_cli('--packet', str(self.packet), '--source', str(self.source),
                              '--evidence-kind', gate.EVIDENCE_SYNTHETIC)
        # Tiny synthetic files do not match the pinned 900396-byte digest.
        self.assertEqual(result.returncode, 1)
        document = json.loads(result.stdout)
        self.assertEqual(document['gate_status'], gate.GATE_MISMATCH)
        self.assertEqual(document['claim_classification'], gate.GATE_MISMATCH)
        self.assertEqual(result.stderr, '')

    def test_golden_directory_default_names_are_used(self):
        # The fixture uses the canonical basenames; gate must verify both files.
        # Pins are small stand-ins, so exercise path resolution through gate().
        environment = self.clean_environment(HYPERCINE_GOLDEN_DIR=str(self.root))
        with mock.patch.dict(os.environ, environment, clear=True):
            packet, source = gate._paths_from_arguments(
                type('Args', (), {'packet': None, 'source': None,
                                  'packet_name': None, 'source_name': None})(),
                os.environ)
        self.assertEqual(Path(packet), self.packet)
        self.assertEqual(Path(source), self.source)


if __name__ == '__main__':
    unittest.main()
