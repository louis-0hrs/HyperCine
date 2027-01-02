# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Synthetic only: no reference materials or external decoder execution."""
import importlib.util
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOL = Path(__file__).resolve().parents[1] / 'tools' / 'vc5_inspect.py'
spec = importlib.util.spec_from_file_location('vc5_inspect', TOOL)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


def pair(tag, value):
    return struct.pack('>HH', tag & 65535, value)


def stream(extra=b'', chunk=None):
    return b'VC-5' + pair(12, 3) + pair(20, 48) + pair(21, 48) + extra + (pair(0x6000, 1) + b'abcd' if chunk is None else chunk)


def context():
    return {'claim': 'vc5', 'acceptance_claim': 'encoder', 'parts': [1, 3], 'build_parts': [1, 3], 'runtime_parts': [1, 3],
            'source': {'commit': 'a'*40, 'tree': 'b'*40, 'dirty': True, 'build_sha256': 'c'*64, 'executable_sha256': 'd'*64},
            'decoder': {'state': 'completed', 'qualified': True, 'executable_sha256': 'e'*64, 'version_id': 'synthetic-1', 'configuration_sha256': 'f'*64, 'warnings': 0, 'errors': 0, 'exit_code': 0, 'pixel_format': 'rg48', 'output_sha256': '1'*64, 'materials_available': True, 'inventory_complete': True, 'pixels_equal': True}}


class InspectorTests(unittest.TestCase):
    def refusal(self, data, reason, parts=(1, 3)):
        with self.assertRaisesRegex(v.Refusal, '^'+reason+'$'):
            v.inspect_bytes(data, parts)

    def test_synthetic_structure(self):
        r = v.inspect_bytes(stream(), [1])
        self.assertEqual((r['status'], r['segments'], r['chunks']), ('PASS', 4, 1))
        self.assertEqual(v.evidence(stream(), context())['verdict'], 'UNQUALIFIED')

    def test_pattern_width_context(self):
        r = v.evidence(stream(pair(106, 1)+pair(107, 1)+pair(108, 3)+pair(84, 1)+pair(102, 12)), context())
        self.assertEqual((r['syntax']['status'], r['syntax']['reason'], r['syntax']['chunks']),
                         ('PASS', 'PARTIAL_STRUCTURE_ONLY', 1))
        self.refusal(stream(pair(106, 1)), 'HEADER_TAG', [1])

    def test_prescale_dual_unresolved(self):
        r = v.evidence(stream(pair(109, 0x2800)), context())
        self.assertEqual(r['syntax']['prescale']['table_b1'], [0, 0, 8])
        self.assertEqual(r['syntax']['prescale']['reference_layout'], [0, 2, 2])
        self.assertEqual(r['verdict'], 'UNQUALIFIED')
        self.assertIn('prescale', [x['claim'] for x in r['checks']])

    def test_framing(self):
        self.refusal(b'VC-', 'TRUNCATED_FRAMING')
        self.refusal(b'NOPE', 'UNKNOWN_FRAMING')
        self.refusal(stream()+b'x', 'TRUNCATED_SEGMENT')

    def test_header_completeness(self):
        self.refusal(b'VC-5'+pair(20, 1)+pair(0x6000, 0), 'MISSING_HEADER')
        self.refusal(b'VC-5', 'MISSING_HEADER')
        self.refusal(stream(chunk=b''), 'MISSING_BODY')

    def test_header_checked_before_chunk_structure(self):
        # An incomplete header must be reported before an unparseable chunk.
        self.refusal(b'VC-5'+pair(20, 1)+pair(0x6000, 2)+b'abcd', 'MISSING_HEADER')

    def test_header_legality(self):
        self.refusal(stream(pair(999, 1)), 'HEADER_TAG')
        self.refusal(stream(pair(20, 1)), 'DUPLICATE_HEADER')
        self.refusal(stream(pair(101, 0)), 'HEADER_RANGE')
        self.refusal(stream(pair(101, 17)), 'PRECISION_RANGE')
        self.refusal(stream(pair(84, 5)), 'IMAGE_FORMAT_RANGE')
        self.refusal(b'VC-5'+pair(12, 5)+pair(20, 1)+pair(21, 1)+pair(0x6000, 0), 'CHANNEL_RANGE')

    def test_state_bounds(self):
        self.refusal(stream(pair(62, 3)), 'CHANNEL_STATE')
        self.refusal(stream(pair(48, 0)), 'SUBBAND_STATE')
        self.refusal(stream(pair(14, 2)+pair(48, 2)), 'SUBBAND_STATE')
        self.assertEqual(v.inspect_bytes(stream(pair(14, 2)+pair(48, 1)+pair(62, 2)), [1])['status'], 'PASS')

    def test_chunk_bounds(self):
        self.refusal(stream(chunk=pair(0x6000, 2)+b'abcd'), 'CHUNK_BOUNDS')
        self.refusal(stream(chunk=pair(0x6100, 0)), 'RESERVED_LARGE_CHUNK')
        self.refusal(stream()+pair(20, 1), 'BODY_TAG_UNSUPPORTED')
        self.assertEqual(v.inspect_bytes(stream(chunk=pair(-0x4004, 1)+b'abcd'), [1])['chunks'], 1)
        self.assertEqual(v.inspect_bytes(stream(chunk=pair(0x6001, 0)+bytes(65536*4)), [1])['chunks'], 1)

    def test_legacy_claim(self):
        c = context()
        data = bytes.fromhex('00010009')
        self.assertEqual(v.evidence(data, c)['verdict'], 'FAIL')
        for claim in ('legacy-cfhd', 'identify'):
            c['claim'] = claim
            self.assertEqual(v.evidence(data, c)['verdict'], 'NOT_APPLICABLE')
        c['claim'] = 'legacy-cfhd'
        self.assertEqual(v.evidence(stream(), c)['verdict'], 'FAIL')

    def test_legacy_unaligned_and_embedded_vc5(self):
        prefix = bytes.fromhex('00010009')
        # Pin the prefix-only legacy shortcut explicitly: non-4-byte trailing
        # fragments and an embedded VC-5 stream remain legacy-cfhd and must
        # never yield VC-5 PASS or UNQUALIFIED conformance claims.
        for tail in (b'\xff', b'\x00\x01', b'\x00\x01\x02', stream()):
            data = prefix + tail
            with self.subTest(tail_len=len(tail)):
                vc5_report = v.evidence(data, context())
                syntax = vc5_report['syntax']
                self.assertEqual(syntax['dialect'], 'legacy-cfhd')
                self.assertEqual(syntax['status'], 'FAIL')
                self.assertEqual(syntax['reason'], 'DIALECT_CLAIM_MISMATCH')
                self.assertEqual(syntax['chunks'], 0)
                self.assertIsNone(syntax['prescale'])
                self.assertEqual(vc5_report['verdict'], 'FAIL')
                self.assertEqual(vc5_report['reason'], 'DIALECT_CLAIM_MISMATCH')
                self.assertEqual(vc5_report['claim_classes'][0]['status'], 'FAIL')
                for claim in ('legacy-cfhd', 'identify'):
                    c = context()
                    c['claim'] = claim
                    rep = v.evidence(data, c)
                    self.assertEqual(rep['syntax']['status'], 'NOT_APPLICABLE')
                    self.assertEqual(rep['syntax']['reason'], 'LEGACY_FRAMING_ONLY')
                    self.assertEqual(rep['verdict'], 'NOT_APPLICABLE')
                    self.assertEqual(rep['reason'], 'LEGACY_DIALECT_NO_VC5_CLAIM')
        # Contrast: VC-5 strictly enforces 4-byte segment alignment.
        for tail in (b'\xff', b'\x00\x01', b'\x00\x01\x02'):
            with self.subTest(vc5_tail_len=len(tail)):
                self.refusal(stream() + tail, 'TRUNCATED_SEGMENT')
                rep = v.evidence(stream() + tail, context())
                self.assertEqual((rep['syntax']['dialect'], rep['verdict'], rep['reason']),
                                 ('vc5', 'FAIL', 'TRUNCATED_SEGMENT'))

    def test_signed_required_tag_folding_documented(self):
        # Document current behavior without asserting an unverified normative
        # rule: inspect_bytes folds negated optional 16-bit tag numbers into
        # their positive magnitude (tag < 32768 else 65536 - tag), so negated
        # -12/-20/-21 satisfy REQUIRED={12,20,21} in partial syntax inspection,
        # collide with positive counterparts as DUPLICATE_HEADER, and evidence()
        # still refuses to emit PASS (remains UNQUALIFIED).
        neg_variants = [
            b'VC-5' + pair(-12, 3) + pair(20, 48) + pair(21, 48) + pair(0x6000, 1) + b'abcd',
            b'VC-5' + pair(12, 3) + pair(-20, 48) + pair(21, 48) + pair(0x6000, 1) + b'abcd',
            b'VC-5' + pair(12, 3) + pair(20, 48) + pair(-21, 48) + pair(0x6000, 1) + b'abcd',
            b'VC-5' + pair(-12, 3) + pair(-20, 48) + pair(-21, 48) + pair(0x6000, 1) + b'abcd',
        ]
        for data in neg_variants:
            rep = v.evidence(data, context())
            r = rep['syntax']
            self.assertEqual((r['dialect'], r['status'], r['chunks']), ('vc5', 'PASS', 1))
            self.assertEqual(rep['verdict'], 'UNQUALIFIED')
            self.assertNotEqual(rep['claim_classes'][0]['status'], 'PASS')
        self.refusal(stream(pair(-12, 3)), 'DUPLICATE_HEADER')
        self.refusal(stream(pair(-20, 48)), 'DUPLICATE_HEADER')
        self.refusal(stream(pair(-21, 48)), 'DUPLICATE_HEADER')

    def test_missing_enabled_parts(self):
        for key in ('build_parts', 'runtime_parts'):
            c = context(); c[key] = [1]
            self.assertEqual(v.evidence(stream(), c)['verdict'], 'BLOCKED')

    def test_reference_missing(self):
        for key in ('materials_available', 'inventory_complete'):
            c = context(); c['decoder'][key] = False
            self.assertEqual(v.evidence(stream(), c)['verdict'], 'BLOCKED')
        for state in ('not_run', 'unavailable'):
            c = context(); c['decoder']['state'] = state
            self.assertEqual(v.evidence(stream(), c)['verdict'], 'BLOCKED')

    def test_warning_error_success_false_pass(self):
        for key, value in (('warnings', 1), ('errors', 1), ('exit_code', 1), ('pixels_equal', False)):
            c = context(); c['decoder'][key] = value
            self.assertEqual(v.evidence(stream(), c)['verdict'], 'FAIL')
        c = context(); c['decoder']['qualified'] = False
        self.assertEqual(v.evidence(stream(), c)['verdict'], 'UNQUALIFIED')
        self.assertEqual(next(x['reason'] for x in v.evidence(stream(), c)['checks'] if x['claim'] == 'reference_decode'), 'UNQUALIFIED_REFERENCE')

    def test_coverage_and_claims(self):
        c = context(); c['parts'] = list(v.PARTS); c['build_parts'] = c['parts']; c['runtime_parts'] = c['parts']
        for claim in ('encoder', 'decoder'):
            c['acceptance_claim'] = claim
            r = v.evidence(stream(), c)
            self.assertEqual(next(x['status'] for x in r['checks'] if x['claim'] == 'coverage'), 'UNQUALIFIED')
            self.assertEqual(len(r['coverage']), 7)
            self.assertTrue(all(x['status'] == 'MISSING_COVERAGE' for x in r['coverage']))
            self.assertEqual(r['procedure']['metadata'], 'MISSING_COVERAGE')
            self.assertEqual(r['procedure']['section'], '9.2' if claim == 'encoder' else '9.3')
            self.assertEqual(r['verdict'], 'UNQUALIFIED')

    def test_strict_context_types(self):
        changes = [('parts', [True]), ('parts', [1, 1]), ('parts', [3]), ('source', {}), ('acceptance_claim', 'both')]
        for key, value in changes:
            c = context(); c[key] = value
            with self.assertRaises(v.Refusal): v.evidence(stream(), c)
        for key, value in (('warnings', True), ('qualified', 1), ('exit_code', False), ('output_sha256', 'bad'), ('pixel_format', 'arbitrary')):
            c = context(); c['decoder'][key] = value
            with self.assertRaises(v.Refusal): v.evidence(stream(), c)

    def test_strict_context_contract(self):
        def expect(code, mutate):
            c = context()
            mutate(c)
            with self.assertRaisesRegex(v.Refusal, '^'+code+'$'):
                v.evidence(stream(), c)

        def put(field, value):
            return lambda c: c.__setitem__(field, value)

        def local(field, value):
            return lambda c: c['decoder'].__setitem__(field, value)

        def source(field, value):
            return lambda c: c['source'].__setitem__(field, value)

        expect('CONTEXT_FIELDS', put('unexpected', True))
        for field in ('claim', 'acceptance_claim', 'parts', 'source', 'decoder'):
            expect('CONTEXT_FIELDS', lambda c, f=field: c.pop(f))
        expect('CLAIM', put('claim', 'VC-5'))
        expect('ACCEPTANCE_CLAIM', put('acceptance_claim', 'both'))
        expect('DECODER_FIELDS', local('unexpected', 1))
        expect('DECODER_FIELDS', lambda c: c['decoder'].pop('pixels_equal'))
        for field, value in (('commit', 'a'*39), ('commit', 'g'*40), ('tree', 'B'*40), ('dirty', 1),
                             ('build_sha256', 'c'*63), ('executable_sha256', 'd'*63)):
            expect('SOURCE_IDENTITY', source(field, value))
        for field in ('materials_available', 'inventory_complete', 'pixels_equal'):
            expect('DECODER_BOOLEAN', local(field, 1))
            expect('DECODER_BOOLEAN', local(field, 0))
        for value in ('has space', 'x'*65, ''):
            expect('DECODER_VERSION', local('version_id', value))
        for field in ('exit_code', 'executable_sha256', 'configuration_sha256', 'output_sha256', 'version_id'):
            expect('COMPLETED_IDENTITY', local(field, None))
        expect('COMPLETED_IDENTITY', local('pixel_format', 'unknown'))

    def test_source_field_set_is_exact(self):
        # Keep every required value valid: deleting SOURCE_FIELDS must reach
        # the named missing-refusal assertion, not an unrelated KeyError.
        c = context()
        c['source']['unexpected'] = True
        with self.assertRaisesRegex(v.Refusal, '^SOURCE_FIELDS$'):
            v.evidence(stream(), c)

    def test_budgets(self):
        self.refusal(bytes(v.MAX_BYTES+1), 'INPUT_BUDGET')
        self.refusal(stream(chunk=pair(0x4000, 0)*v.MAX_SEGMENTS), 'SEGMENT_BUDGET')
        original = v.MAX_OUTPUT
        try:
            v.MAX_OUTPUT = 1
            with self.assertRaisesRegex(v.Refusal, 'OUTPUT_BUDGET'): v.evidence(stream(), context())
        finally: v.MAX_OUTPUT = original

    def cli(self, data, c):
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; b = Path(directory)/'context'
            a.write_bytes(data); b.write_text(json.dumps(c) if not isinstance(c, str) else c)
            return subprocess.run([sys.executable, str(TOOL), '--input', str(a), '--context', str(b)], capture_output=True, timeout=5)

    def test_cli_exit_and_finite_output(self):
        for c, expected in ((context(), 3), (dict(context(), runtime_parts=[]), 2)):
            r = self.cli(stream(), c)
            self.assertEqual(r.returncode, expected)
            self.assertLess(len(r.stdout), v.MAX_OUTPUT)
            self.assertFalse(r.stderr)
        self.assertEqual(self.cli(b'bad!', context()).returncode, 1)
        self.assertEqual(self.cli(stream(), '{"claim":1,"claim":2}').returncode, 2)
        self.assertEqual(self.cli(stream(), '['*1000).returncode, 2)

    def test_duplicate_context_key(self):
        # A duplicated key in an otherwise valid context must be refused, not
        # resolved last-wins into an accepted report. In process, because the
        # mutation harness replaces the parsing hook rather than the tool file.
        duplicated = json.dumps(context())[:-1] + ', "claim": "identify"}'
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; b = Path(directory)/'context'
            a.write_bytes(stream()); b.write_text(duplicated)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = v.main(['--input', str(a), '--context', str(b)])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())['error'], 'INSPECTION_REFUSED')

    def test_privacy(self):
        sentinel = 'DO_NOT_ECHO_PRIVATE_SENTINEL'
        r = self.cli(sentinel.encode(), dict(context(), claim=sentinel))
        self.assertNotIn(sentinel.encode(), r.stdout+r.stderr)
        self.assertNotIn(str(TOOL.parent).encode(), r.stdout+r.stderr)
        self.assertEqual(r.returncode, 2)

    def test_refusal_classification(self):
        cases = [(stream()+pair(62, 1), 'UNQUALIFIED', 'BODY_TAG_UNSUPPORTED'),
                 (stream(pair(999, 1)), 'UNQUALIFIED', 'HEADER_TAG'),
                 (stream(pair(101, 17)), 'UNQUALIFIED', 'PRECISION_RANGE'),
                 (stream(pair(84, 5)), 'UNQUALIFIED', 'IMAGE_FORMAT_RANGE'),
                 (b'VC-5'+pair(12, 5), 'UNQUALIFIED', 'CHANNEL_RANGE'),
                 (b'VC-5'+bytes(v.MAX_BYTES), 'BLOCKED', 'INPUT_BUDGET'),
                 (stream(chunk=pair(0x4000, 0)*v.MAX_SEGMENTS), 'BLOCKED', 'SEGMENT_BUDGET')]
        for data, status, reason in cases:
            with self.subTest(reason=reason):
                r = v.evidence(data, context())
                self.assertEqual(r['syntax']['dialect'], 'vc5')
                self.assertEqual(r['syntax']['status'], status)
                self.assertEqual(r['verdict'], status)
                self.assertEqual(r['reason'], reason)
                self.assertEqual(r['claim_classes'][0]['status'], status)

    def test_known_dialect_failure(self):
        for data, reason in ((stream()+b'x', 'TRUNCATED_SEGMENT'),
                             (stream(chunk=pair(0x6000, 2)), 'CHUNK_BOUNDS'),
                             (stream(pair(20, 1)), 'DUPLICATE_HEADER')):
            r = v.evidence(data, context())
            self.assertEqual(r['syntax']['dialect'], 'vc5')
            self.assertEqual((r['verdict'], r['reason']), ('FAIL', reason))

    def test_unknown_dialect_is_not_a_claim_failure(self):
        # Unrecognised framing refused for its size stays BLOCKED: an unknown
        # dialect under a concrete claim is not a demonstrated claim failure.
        r = v.evidence(b'NOPE' + bytes(v.MAX_BYTES), context())
        self.assertEqual((r['syntax']['dialect'], r['verdict'], r['reason']),
                         ('unknown', 'BLOCKED', 'INPUT_BUDGET'))

    def test_claim_mismatch_keeps_demonstrated_reason(self):
        # A claim mismatch must not overwrite the reason of a syntax failure
        # that was already demonstrated.
        c = context(); c['claim'] = 'legacy-cfhd'
        r = v.evidence(stream(pair(20, 1)), c)
        self.assertEqual((r['verdict'], r['reason']), ('FAIL', 'DUPLICATE_HEADER'))

    def test_legacy_dialect_named_on_refusal_path(self):
        # Legacy framing refused for its size still reports its own dialect
        # instead of an invented unknown one.
        c = context(); c['claim'] = 'identify'
        r = v.evidence(bytes.fromhex('00010009') + bytes(v.MAX_BYTES), c)
        self.assertEqual((r['syntax']['dialect'], r['verdict'], r['reason']),
                         ('legacy-cfhd', 'BLOCKED', 'INPUT_BUDGET'))

    def test_edition_ledger_matches_inventory(self):
        r = v.evidence(stream(), context())
        self.assertEqual({x['part']: x['edition'] for x in r['coverage']},
                         {1: '2017', 3: '2015', 4: '2015', 5: '2015', 6: '2015', 7: '2022', 10: '2017'})

    def test_acceptance_class_names_claim(self):
        for claim, expected in (('encoder', 'VC5_BITSTREAM_CONFORMANCE'),
                                ('decoder', 'VC5_DECODER_CONFORMANCE')):
            c = context(); c['acceptance_claim'] = claim
            r = v.evidence(stream(), c)
            self.assertEqual([x['class'] for x in r['claim_classes']], [expected])

    def test_coverage_reason_distinguishes_implemented_parts(self):
        r = v.evidence(stream(), context())
        reasons = {x['part']: x['reason'] for x in r['coverage']}
        self.assertEqual((reasons[1], reasons[3], reasons[7]),
                         ('PARTIAL_SYNTAX_ONLY', 'PARTIAL_SYNTAX_ONLY', 'NOT_IMPLEMENTED'))

    def test_exit_code_matches_verdict(self):
        # In process: the mutation harness cannot mutate the file that a CLI
        # subprocess would load, so only this test can notice the mapping.
        cases = [(stream(pair(20, 1)), context(), 1),
                 (stream(), dict(context(), runtime_parts=[]), 2),
                 (stream()+pair(62, 1), context(), 3)]
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; b = Path(directory)/'context'
            for data, c, expected in cases:
                a.write_bytes(data); b.write_text(json.dumps(c))
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = v.main(['--input', str(a), '--context', str(b)])
                self.assertEqual(code, expected)

    def test_refusal_report_verdict_is_blocked(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = v.main(['--input', 'sample', '--context', 'context', '--PRIVATE_ARGUMENT_SENTINEL'])
        self.assertEqual(code, 2)
        report = json.loads(output.getvalue())
        self.assertEqual((report['error'], report['verdict']), ('INSPECTION_REFUSED', 'BLOCKED'))

    def test_deeply_nested_context_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; b = Path(directory)/'context'
            a.write_bytes(stream()); b.write_text('['*10000)
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                try:
                    code = v.main(['--input', str(a), '--context', str(b)])
                except RecursionError:
                    self.fail('deep context escaped instead of returning INSPECTION_REFUSED')
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue())['error'], 'INSPECTION_REFUSED')
            self.assertEqual(errors.getvalue(), '')

    def test_cli_refusal_classification(self):
        r = self.cli(stream()+pair(62, 1), context())
        self.assertEqual(r.returncode, 3)
        report = json.loads(r.stdout)
        self.assertEqual(report['syntax']['dialect'], 'vc5')
        self.assertEqual(report['verdict'], 'UNQUALIFIED')
        r = self.cli(stream(chunk=pair(0x4000, 0)*v.MAX_SEGMENTS), context())
        self.assertEqual(r.returncode, 2)
        self.assertEqual(json.loads(r.stdout)['verdict'], 'BLOCKED')

    def test_cli_private_arguments(self):
        sentinel = 'PRIVATE_ARGUMENT_SENTINEL'
        private = '/private/'+sentinel+'/credential'
        arguments = [['--'+sentinel], ['--input'], ['--input', '--'+sentinel],
                     ['--input='+private], ['--input', 'sample', '--context', 'context', '--'+sentinel+'='+private],
                     ['--input', 'sample', '--context', 'context', '--'+sentinel+'='+('X'*16384)],
                     ['--inp='+private, '--context=context']]
        for args in arguments:
            r = subprocess.run([sys.executable, str(TOOL)]+args, capture_output=True, timeout=5)
            self.assertEqual(r.returncode, 2)
            self.assertNotIn(sentinel.encode(), r.stdout+r.stderr)
            self.assertNotIn(private.encode(), r.stdout+r.stderr)
            self.assertLess(len(r.stdout+r.stderr), 256)
            self.assertEqual(json.loads(r.stdout)['error'], 'INSPECTION_REFUSED')

    def test_sanitized_parser_in_process(self):
        sentinel = '--PRIVATE_ARGUMENT_SENTINEL'
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                code = v.main(['--input', 'sample', '--context', 'context', sentinel])
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, 2)
        self.assertNotIn(sentinel, output.getvalue()+errors.getvalue())
        self.assertEqual(json.loads(output.getvalue())['error'], 'INSPECTION_REFUSED')
        self.assertLess(len(output.getvalue()+errors.getvalue()), 256)

    def test_argument_error_refusal_code(self):
        parser = v.SafeArgumentParser(prog='vc5_inspect', allow_abbrev=False)
        with self.assertRaisesRegex(v.Refusal, '^CLI_ARGUMENTS$'):
            parser.error('--PRIVATE_ARGUMENT_SENTINEL')

    def test_cli_arguments_refused_with_existing_files(self):
        # The other CLI cases pass missing files, so a parser that silently
        # accepts an invalid argument still exits 2 through a later file error;
        # real inputs leave the argument refusal as the only refusal.
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; b = Path(directory)/'context'
            a.write_bytes(stream()); b.write_text(json.dumps(context()))
            real = ['--input', str(a), '--context', str(b)]
            for extra in (['--PRIVATE_ARGUMENT_SENTINEL'], ['extra']):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = v.main(real + extra)
                self.assertEqual(code, 2, extra)
                self.assertEqual(json.loads(output.getvalue())['error'], 'INSPECTION_REFUSED')
                self.assertNotIn('PRIVATE_ARGUMENT_SENTINEL', output.getvalue())

    def test_cli_help(self):
        r = subprocess.run([sys.executable, str(TOOL), '--help'], capture_output=True, timeout=5)
        self.assertEqual(r.returncode, 0)
        self.assertIn(b'--input', r.stdout)
        self.assertIn(b'--context', r.stdout)
        self.assertFalse(r.stderr)
        self.assertLess(len(r.stdout), 2048)

    def test_bounded_read_request(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'input'; p.write_bytes(b'abc')
            real = os.fdopen
            requests = []
            class Spy:
                def __init__(self, fd, mode, **kwargs): self.file = real(fd, mode, **kwargs)
                def __enter__(self): return self
                def __exit__(self, *args): self.file.close()
                def fileno(self): return self.file.fileno()
                def read(self, size=-1):
                    requests.append(size)
                    if size != 4: raise AssertionError('unbounded read')
                    return self.file.read(size)
            with mock.patch.object(v.os, 'fdopen', Spy):
                self.assertEqual(v.read_bounded(p, 3), b'abc')
            self.assertEqual(requests, [4])

    def test_nonregular_and_bounded_file(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'input'; p.write_bytes(b'abc')
            with self.assertRaises(v.Refusal): v.read_bounded(p, 2)
            self.assertEqual(v.read_bounded(p, 3), b'abc')
            if hasattr(os, 'mkfifo'):
                fifo = Path(directory)/'fifo'; os.mkfifo(fifo)
                with self.assertRaises(v.Refusal): v.read_bounded(fifo, 3)

    def test_directory_admission_is_portable(self):
        def refused(path):
            try:
                v.read_bounded(path, 3)
            except Exception as exc:
                self.assertIsInstance(exc, v.Refusal)
                self.assertEqual(str(exc), 'REGULAR_FILE_REQUIRED')
            else:
                self.fail('directory accepted')

        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'input'; p.write_bytes(b'abc')
            refused(Path(directory))
            # Windows can report either error before fstat sees the directory.
            for path, error in ((directory, PermissionError(13, 'denied')),
                                (directory + os.sep, FileNotFoundError(2, 'missing'))):
                with self.subTest(error=type(error).__name__), mock.patch.object(v.os, 'open', side_effect=error):
                    refused(path)
                    for other in (p, p.with_name('absent')):
                        with self.assertRaises(type(error)) as raised:
                            v.read_bounded(other, 3)
                        self.assertIs(raised.exception, error)

    def test_character_device_and_symlink_admission(self):
        with self.assertRaisesRegex(v.Refusal, '^REGULAR_FILE_REQUIRED$'):
            v.read_bounded(os.devnull, 3)
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; a.write_bytes(stream())
            b = Path(directory)/'context'; b.write_text(json.dumps(context()))
            link = Path(directory)/'link'
            try:
                os.symlink(a, link)
            except (OSError, NotImplementedError):
                link = None
            r = subprocess.run([sys.executable, str(TOOL), '--input', os.devnull, '--context', str(b)],
                               capture_output=True, timeout=5)
            self.assertEqual((r.returncode, json.loads(r.stdout)['error']), (2, 'INSPECTION_REFUSED'))
            if link is not None:
                self.assertEqual(v.read_bounded(link, v.MAX_BYTES), stream())
                r = subprocess.run([sys.executable, str(TOOL), '--input', str(link), '--context', str(b)],
                                   capture_output=True, timeout=5)
                self.assertEqual((r.returncode, json.loads(r.stdout)['verdict']), (3, 'UNQUALIFIED'))

    def test_directory_paths_are_refused_consistently(self):
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; a.write_bytes(stream())
            b = Path(directory)/'context'; b.write_text(json.dumps(context()))
            report = Path(directory)/'report'; report.mkdir()

            def invoke(sample, context_path, *extra):
                args = [sys.executable, '-B' if __debug__ else '-BO', str(TOOL),
                        '--input', str(sample), '--context', str(context_path)]
                r = subprocess.run([*args, *extra], capture_output=True, timeout=5)
                self.assertEqual(r.stderr, b'')
                self.assertNotIn(directory.encode(), r.stdout)
                return r.returncode, json.loads(r.stdout)

            rejected = (1, {'error': 'REPORT_REJECTED', 'reason': 'REGULAR_FILE_REQUIRED'})
            blocked = (2, {'error': 'INSPECTION_REFUSED', 'verdict': 'BLOCKED'})
            # Pass the original CLI spelling. Path would strip the final separator.
            for suffix in ('', os.sep, os.sep * 2):
                with self.subTest(suffix=len(suffix)):
                    path = str(report) + suffix
                    self.assertEqual(invoke(a, b, '--verify-report', path), rejected)
                    self.assertEqual(invoke(path, b), blocked)
                    self.assertEqual(invoke(a, path), blocked)
            self.assertEqual(invoke(a, b, '--verify-report', str(report/'absent') + os.sep), blocked)


    def test_nonregular_descriptor_rejected_before_read(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'input'; p.write_bytes(b'abc')
            real_fdopen = os.fdopen
            opens, reads = [], []
            class Spy:
                def __init__(self, fd, mode, **kwargs):
                    opens.append(fd)
                    self.file = real_fdopen(fd, mode, **kwargs)
                def __enter__(self): return self
                def __exit__(self, *args): self.file.close()
                def fileno(self): return self.file.fileno()
                def read(self, size=-1):
                    reads.append(size)
                    return self.file.read(size)
            with mock.patch.object(v.os, 'fdopen', Spy), mock.patch.object(v.os, 'fstat') as fstat:
                fstat.return_value.st_mode = stat.S_IFDIR
                with self.assertRaisesRegex(v.Refusal, '^REGULAR_FILE_REQUIRED$'):
                    v.read_bounded(p, 3)
                fstat.assert_called_once()
            self.assertEqual(opens, [])
            self.assertEqual(reads, [])

    def test_descriptor_lifetime(self):
        for stage in ('fstat', 'directory', 'fdopen', 'read', 'success'):
            with self.subTest(stage=stage), \
                    mock.patch.object(v.os, 'open', return_value=123), \
                    mock.patch.object(v.os, 'fstat') as fstat, \
                    mock.patch.object(v.os, 'fdopen') as fdopen, \
                    mock.patch.object(v.os, 'close') as close:
                fstat.return_value.st_mode = stat.S_IFREG
                read = fdopen.return_value.__enter__.return_value.read
                if stage == 'directory':
                    fstat.return_value.st_mode = stat.S_IFDIR
                    with self.assertRaisesRegex(v.Refusal, '^REGULAR_FILE_REQUIRED$'):
                        v.read_bounded('sample', 3)
                elif stage == 'success':
                    read.return_value = b'abc'
                    self.assertEqual(v.read_bounded('sample', 3), b'abc')
                else:
                    error = OSError(stage)
                    {'fstat': fstat, 'fdopen': fdopen, 'read': read}[stage].side_effect = error
                    with self.assertRaises(OSError) as raised:
                        v.read_bounded('sample', 3)
                    self.assertIs(raised.exception, error)
                self.assertEqual(close.call_args_list, [mock.call(123)])
                self.assertEqual(fstat.call_args_list, [mock.call(123)])
                expected = [] if stage in ('fstat', 'directory') else [mock.call(123, 'rb', closefd=False)]
                self.assertEqual(fdopen.call_args_list, expected)

    def test_cli_arguments_refused_before_file_access(self):
        calls = []
        def record(path, limit):
            calls.append(path)
            return stream()
        output = io.StringIO()
        with mock.patch.object(v, 'read_bounded', side_effect=record), \
                contextlib.redirect_stdout(output):
            code = v.main([])
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertEqual(json.loads(output.getvalue())['error'], 'INSPECTION_REFUSED')

    def emitted(self):
        return json.loads(json.dumps(v.evidence(stream(), context())))

    def test_report_rederivation_accepts_the_emitted_report(self):
        r = v.verify_report(self.emitted(), stream(), context())
        self.assertEqual(r, {'status': 'VERIFIED', 'reason': 'REPORT_REDERIVED'})

    def test_report_rederivation_refuses_doctored_claims(self):
        base = self.emitted()
        def changed(path, value):
            document = json.loads(json.dumps(base))
            target = document
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            return document
        cases = [changed(('verdict',), 'PASS'),
                 changed(('claim_classes', 0, 'status'), 'PASS'),
                 changed(('checks', 0, 'status'), 'PASS'),
                 changed(('coverage', 0, 'status'), 'PASS'),
                 changed(('procedure', 'metadata'), 'COMPLETE'),
                 changed(('decoder', 'qualified'), False),
                 changed(('input', 'sha256'), '0'*64),
                 changed(('inspector_sha256',), '0'*64),
                 changed(('syntax', 'status'), 'BLOCKED'),
                 dict(base, added=True),
                 {key: value for key, value in base.items() if key != 'reason'}]
        for document in cases:
            with self.subTest(document=document):
                with self.assertRaisesRegex(v.Refusal, '^REPORT_REDERIVATION_MISMATCH$'):
                    v.verify_report(document, stream(), context())
        for document in ([], 'report', None):
            with self.subTest(document=document):
                with self.assertRaisesRegex(v.Refusal, '^REPORT_OBJECT$'):
                    v.verify_report(document, stream(), context())
        with self.assertRaisesRegex(v.Refusal, '^REPORT_BUDGET$'):
            v.verify_report({'x': 'y'*v.MAX_OUTPUT}, stream(), context())

    def test_report_rederivation_rejects_nested_type_substitutions(self):
        base = self.emitted()
        expected = v.evidence(stream(), context())
        def changed(path, value):
            document = json.loads(json.dumps(base))
            target = document
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            return document
        cases = [
            ('source.dirty true to integer', ('source', 'dirty'), 1),
            ('decoder.qualified true to integer', ('decoder', 'qualified'), 1),
            ('decoder.warnings zero to false', ('decoder', 'warnings'), False),
            ('input.bytes integer to float', ('input', 'bytes'), float(base['input']['bytes'])),
            ('coverage part one to true', ('coverage', 0, 'part'), True),
            ('coverage requested true to one', ('coverage', 0, 'requested'), 1),
        ]
        for label, path, value in cases:
            with self.subTest(case=label):
                document = changed(path, value)
                with self.assertRaisesRegex(v.Refusal, '^REPORT_REDERIVATION_MISMATCH$'):
                    v.verify_report(document, stream(), context())
                self.assertTrue(document == expected,
                                label + ': Python equality would accept this substitution')
        with self.assertRaisesRegex(v.Refusal, '^REPORT_BUDGET$'):
            v.verify_report(dict(base, input=dict(base['input'], bytes=float('nan'))),
                            stream(), context())

    def verify_cli(self, document, data, c):
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; b = Path(directory)/'context'; r = Path(directory)/'report'
            a.write_bytes(data); b.write_text(json.dumps(c))
            r.write_text(document if isinstance(document, str) else json.dumps(document))
            result = subprocess.run([sys.executable, str(TOOL), '--input', str(a), '--context', str(b),
                                     '--verify-report', str(r)], capture_output=True, timeout=5)
        return result, directory.encode()

    def test_report_serialization_failure_is_a_budget_refusal(self):
        try:
            v.verify_report({'unserializable': {1, 2}}, stream(), context())
        except Exception as exc:
            self.assertEqual((type(exc), str(exc)), (v.Refusal, 'REPORT_BUDGET'))
        else:
            self.fail('expected REPORT_BUDGET')

    def test_report_json_refusals_in_process(self):
        # In process: the mutation harness compiles report parsing in memory,
        # so a subprocess would only load the unmutated tool file.
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; b = Path(directory)/'context'
            a.write_bytes(stream()); b.write_text(json.dumps(context()))
            text = json.dumps(self.emitted(), sort_keys=True, separators=(',', ':'))
            for label, content in (('nonfinite', text[:-1]+', "extra": NaN}'),
                                   ('malformed', '{"verdict": ')):
                with self.subTest(case=label):
                    r = Path(directory)/(label + '.json')
                    r.write_text(content)
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        code = v.main(['--input', str(a), '--context', str(b),
                                       '--verify-report', str(r)])
                    self.assertEqual(code, 1)
                    self.assertEqual(json.loads(output.getvalue()),
                                     {'error': 'REPORT_REJECTED', 'reason': 'REPORT_JSON'})
                    self.assertNotIn(directory, output.getvalue())

    def test_report_verification_cli(self):
        r, directory = self.verify_cli(self.emitted(), stream(), context())
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (0, {'status': 'VERIFIED', 'reason': 'REPORT_REDERIVED'}))
        self.assertFalse(r.stderr)
        r, directory = self.verify_cli(dict(self.emitted(), verdict='PASS'), stream(), context())
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (1, {'error': 'REPORT_REJECTED', 'reason': 'REPORT_REDERIVATION_MISMATCH'}))
        self.assertNotIn(directory, r.stdout+r.stderr)
        doctored = self.emitted()
        doctored['input']['bytes'] = float(doctored['input']['bytes'])
        r, directory = self.verify_cli(doctored, stream(), context())
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (1, {'error': 'REPORT_REJECTED', 'reason': 'REPORT_REDERIVATION_MISMATCH'}))
        self.assertNotIn(directory, r.stdout+r.stderr)
        text = json.dumps(self.emitted(), sort_keys=True, separators=(',', ':'))
        r, directory = self.verify_cli(text[:-1]+',"schema":"hypercine.vc5-evidence/1"}', stream(), context())
        self.assertEqual((r.returncode, json.loads(r.stdout)['reason']), (1, 'DUPLICATE_JSON_KEY'))
        self.assertNotIn(directory, r.stdout+r.stderr)
        r, directory = self.verify_cli(text[:-1]+', "extra": NaN}', stream(), context())
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (1, {'error': 'REPORT_REJECTED', 'reason': 'REPORT_JSON'}))
        self.assertNotIn(directory, r.stdout+r.stderr)
        r, directory = self.verify_cli('{"verdict": ', stream(), context())
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (1, {'error': 'REPORT_REJECTED', 'reason': 'REPORT_JSON'}))
        self.assertNotIn(directory, r.stdout+r.stderr)
        r, directory = self.verify_cli(json.dumps({'x': 'y'*(v.MAX_OUTPUT+1)}), stream(), context())
        self.assertEqual((r.returncode, json.loads(r.stdout)['reason']), (1, 'INPUT_BUDGET'))
        self.assertNotIn(directory, r.stdout+r.stderr)
        with tempfile.TemporaryDirectory() as directory:
            a = Path(directory)/'sample'; a.write_bytes(stream())
            b = Path(directory)/'context'; b.write_text(json.dumps(context()))
            missing = str(Path(directory)/'missing-report')
            r = subprocess.run([sys.executable, str(TOOL), '--input', str(a), '--context', str(b),
                                '--verify-report', missing], capture_output=True, timeout=5)
            self.assertEqual((r.returncode, json.loads(r.stdout)['error']), (2, 'INSPECTION_REFUSED'))
            self.assertNotIn(directory.encode(), r.stdout+r.stderr)
            r = subprocess.run([sys.executable, str(TOOL), '--verify-report', missing],
                               capture_output=True, timeout=5)
            self.assertEqual((r.returncode, json.loads(r.stdout)['error']), (2, 'INSPECTION_REFUSED'))


if __name__ == '__main__':
    unittest.main()
