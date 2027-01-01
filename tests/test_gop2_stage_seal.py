#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fail-closed seal/verify controls on a synthetic phase-B tree.

No private corpus, SDK, GPU or external decoder is used: the reference manifest,
the 57 stage artifacts and the 90 comparison artifacts are written from
deterministic synthetic bytes, and every digest is measured by the tool itself.
"""
import argparse
import ast
import contextlib
import copy
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import gop2_stage_contract as contract
import gop2_reference_inventory as base

TOOL = ROOT / 'tools/gop2_stage_contract.py'
INDEX = ROOT / 'docs/validation/gop2_issue189_phaseb_1920x1080_2026-10-19.json'
FUNCTIONS = ('sha_sidecar', 'check_sha_sidecar', 'seal', 'verify', 'main')


def write_bytes(path, length, seed):
    path.parent.mkdir(parents=True, exist_ok=True)
    block = bytes((position + seed) % 256 for position in range(4096))
    with path.open('xb') as stream:
        remaining = length
        while remaining > 0:
            count = min(remaining, len(block))
            stream.write(block[:count])
            remaining -= count
    return base.digest(path)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write('\n')


def rewrite_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + '\n',
                    encoding='utf-8')


def rewrite_sidecar(path):
    path.with_name(path.name + '.sha256').write_text(
        base.digest(path)['sha256'] + '  ' + path.name + '\n', encoding='ascii')


def populate(root):
    """Write one synthetic phase-B tree: reference, stage and candidate bytes."""
    frozen = json.loads(INDEX.read_text())
    geometry = frozen['geometry']
    for directory in ('reference', 'stages', 'candidate', 'src', 'bin', 'cand/bin', 'cand/src/Release',
                      'build/upstream/Release'):
        (root / directory).mkdir(parents=True)

    write_bytes(root / 'reference/original_sdk.cfhd', 4096, 3)
    write_json(root / 'reference/manifest.json',
               {'schema': 'hypercine.gop2.manifest/1', 'issue': 189, 'sdk_revision': base.SDK,
                'geometry': geometry, 'reference_status': 'AVAILABLE', 'artifacts': []})
    rewrite_sidecar(root / 'reference/manifest.json')

    observations = copy.deepcopy(frozen['observations'])
    write_json(root / 'stages/stage_observations.json', observations)

    sizes, widths, seeds = {}, {}, {}
    for stage in observations['pre_inverse_bands'] + observations['signed_planes']:
        sizes[stage['id']] = stage['pitch'] * stage['height']
        widths[stage['id']] = stage['width']
        seeds[stage['id']] = len(sizes)
        write_bytes(root / 'stages' / stage['id'], sizes[stage['id']], seeds[stage['id']])

    comparisons = []
    for record in frozen['comparisons']:
        length = sizes[record['reference_id']]
        # Equal bytes: seal hashes both sides, so an equal claim needs a real match.
        write_bytes(root / 'candidate' / record['artifact'], length, seeds[record['reference_id']])
        comparisons.append({'artifact': record['artifact'], 'frame_index': record['frame_index'],
                            'reference_id': record['reference_id'], 'equal': True,
                            'actual_bytes': length, 'expected_bytes': length,
                            'width': widths[record['reference_id']]})
    write_json(root / 'candidate/stage_comparison.json',
               {'schema': 'hypercine.gop2.stage_comparison/1', 'candidate_sha': contract.CANDIDATE,
                'width': geometry[0], 'height': geometry[1], 'compared': 90, 'mismatched': 0,
                'pre_inverse_band_comparisons': 84, 'signed_plane_comparisons': 6,
                'unique_pre_inverse_band_oracles': 51, 'comparisons': comparisons})

    source = root / 'src/decoder_impl.cpp'
    write_bytes(source, 128, 11)
    write_bytes(root / 'src/gop2_reference_export.cpp', 96, 12)
    write_bytes(root / 'bin/exporter.exe', 256, 13)
    write_bytes(root / 'build/upstream/Release/CFHDCodecStatic.lib', 512, 14)
    write_bytes(root / 'cand/bin/candidate.exe', 384, 15)
    write_bytes(root / 'cand/src/candidate_contract.cpp', 160, 16)
    write_bytes(root / 'cand/src/Release/hypercine_decoder.lib', 320, 17)
    write_bytes(root / 'cand/src/Release/hypercine_wavelet.lib', 288, 18)
    measured = base.digest(source)
    write_json(root / 'observer.json',
               {'version': 2, 'sdk_revision': base.SDK, 'tracked_upstream_modified': False,
                'sources': [{'id': source.relative_to(root).as_posix(),
                             'instrumented_sha256': measured['sha256'],
                             'instrumented_byte_length': measured['byte_length']}]})


def arguments(root, mode):
    return argparse.Namespace(mode=mode, stages=root / 'stages', reference=root / 'reference',
                              candidate=root / 'candidate', observer=root / 'observer.json',
                              binary=root / 'bin/exporter.exe', source=root / 'src/decoder_impl.cpp',
                              candidate_binary=root / 'cand/bin/candidate.exe',
                              candidate_source=root / 'cand/src/candidate_contract.cpp', out=None)


class RefusalMismatch(AssertionError):
    """The named control observed an absent or different refusal."""

    def __init__(self, expected, observed):
        super().__init__('expected refusal %r, observed %r' % (expected, observed))
        self.expected = expected
        self.observed = observed


def expect_refusal(message, function, *values):
    try:
        function(*values)
    except ValueError as error:
        if str(error) != message:
            raise RefusalMismatch(message, str(error)) from None
        return
    raise RefusalMismatch(message, None)


def sealed(tool, root):
    """Seal the synthetic tree, then return the arguments verify needs."""
    tool.seal(arguments(root, 'seal'))
    return arguments(root, 'verify')


def index_of(root):
    return json.loads((root / 'stages/phaseb_index.json').read_text())


def set_index(root, change):
    index = index_of(root)
    change(index)
    rewrite_json(root / 'stages/phaseb_index.json', index)
    rewrite_sidecar(root / 'stages/phaseb_index.json')


def control_reference_unqualified(tool, root):
    manifest = json.loads((root / 'reference/manifest.json').read_text())
    manifest['reference_status'] = 'UNSTABLE_REFERENCE'
    rewrite_json(root / 'reference/manifest.json', manifest)
    rewrite_sidecar(root / 'reference/manifest.json')
    expect_refusal('original Phase-A reference unqualified', tool.seal, arguments(root, 'seal'))


def control_cross_geometry(tool, root):
    report = json.loads((root / 'candidate/stage_comparison.json').read_text())
    report['width'], report['height'] = 3840, 2160
    rewrite_json(root / 'candidate/stage_comparison.json', report)
    expect_refusal('cross-geometry comparison', tool.seal, arguments(root, 'seal'))


def control_private_provenance(tool, root):
    observer = json.loads((root / 'observer.json').read_text())
    observer['tracked_upstream_modified'] = True
    rewrite_json(root / 'observer.json', observer)
    expect_refusal('private SDK provenance invalid', tool.seal, arguments(root, 'seal'))


def control_compiled_source(tool, root):
    with (root / 'src/decoder_impl.cpp').open('ab') as stream:
        stream.write(b'\0')
    expect_refusal('compiled private SDK source changed', tool.seal, arguments(root, 'seal'))


def control_stage_length(tool, root):
    observations = json.loads((root / 'stages/stage_observations.json').read_text())
    stage = observations['pre_inverse_bands'][0]['id']
    with (root / 'stages' / stage).open('ab') as stream:
        stream.write(b'\0')
    expect_refusal('original stage length invalid', tool.seal, arguments(root, 'seal'))


def control_comparison_claims(tool, root):
    report = json.loads((root / 'candidate/stage_comparison.json').read_text())
    report['comparisons'][0]['equal'] = False
    rewrite_json(root / 'candidate/stage_comparison.json', report)
    expect_refusal('comparison claims do not match file hashes/lengths', tool.seal,
                   arguments(root, 'seal'))


def control_comparison_mismatch_total(tool, root):
    report = json.loads((root / 'candidate/stage_comparison.json').read_text())
    report['mismatched'] = 1
    rewrite_json(root / 'candidate/stage_comparison.json', report)
    expect_refusal('comparison mismatch total invalid', tool.seal, arguments(root, 'seal'))


class Reached(Exception):
    """Sentinel proving that main() continued past the sealing-provenance gate."""


def control_sealing_provenance(tool, root):
    original = tool.seal

    def forbidden(args):
        raise Reached('seal reached without provenance')
    tool.seal = forbidden
    argv = sys.argv
    sys.argv = ['gop2_stage_contract.py', 'seal', '--stages', str(root / 'stages'),
                '--reference', str(root / 'reference'), '--candidate', str(root / 'candidate')]
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            status = tool.main()
    finally:
        tool.seal = original
        sys.argv = argv
    if status != 1:
        raise AssertionError('main did not refuse a seal without provenance: %r' % status)


def control_sha_sidecar(tool, root):
    args = sealed(tool, root)
    path = root / 'stages/stage_observations.json.sha256'
    digest = base.digest(root / 'stages/stage_observations.json')['sha256']
    # Wrong digest with a literal LF ending, then the valid digest under a
    # different file name with a literal CRLF ending: both must still refuse.
    path.write_bytes(b'0' * 64 + b'  stage_observations.json\n')
    expect_refusal('SHA sidecar differs', tool.verify, args)
    path.write_bytes(digest.encode('ascii') + b'  other_observations.json\r\n')
    expect_refusal('SHA sidecar differs', tool.verify, args)


def control_reference_untrustworthy(tool, root):
    args = sealed(tool, root)
    manifest = json.loads((root / 'reference/manifest.json').read_text())
    manifest['reference_status'] = 'UNSTABLE_REFERENCE'
    rewrite_json(root / 'reference/manifest.json', manifest)
    rewrite_sidecar(root / 'reference/manifest.json')
    expect_refusal('Phase-A reference untrustworthy', tool.verify, args)


def control_unknown_phaseb_index(tool, root):
    args = sealed(tool, root)
    set_index(root, lambda index: index.__setitem__('schema', 'hypercine.gop2.phaseb_index/2'))
    expect_refusal('unknown Phase-B index', tool.verify, args)


def control_observation_identity(tool, root):
    args = sealed(tool, root)
    # Byte-level reformat: parse-equal, digest-different, so the identity check,
    # not validate_binding, is the rule that must fire.
    path = root / 'stages/stage_observations.json'
    path.write_text(path.read_text() + '\n', encoding='utf-8')
    expect_refusal('Phase-B input/observation identity differs', tool.verify, args)


def control_index_matrix_incomplete(tool, root):
    args = sealed(tool, root)
    set_index(root, lambda index: (index['original_stages'].pop(), index['comparisons'].pop()))
    expect_refusal('Phase-B index matrix incomplete', tool.verify, args)


def control_index_matrix_duplicate(tool, root):
    args = sealed(tool, root)

    def duplicate(index):
        # Same entry count, one identifier counted twice.
        index['original_stages'][-1] = copy.deepcopy(index['original_stages'][0])
    set_index(root, duplicate)
    expect_refusal('Phase-B original index matrix incomplete or duplicated', tool.verify, args)


def control_stage_bytes(tool, root):
    args = sealed(tool, root)
    with (root / 'stages' / index_of(root)['original_stages'][0]['id']).open('ab') as stream:
        stream.write(b'\0')
    expect_refusal('original stage bytes changed', tool.verify, args)


def control_stage_sidecar(tool, root):
    args = sealed(tool, root)
    artifact = root / 'stages' / index_of(root)['original_stages'][0]['id']
    sidecar = json.loads(artifact.with_name(artifact.name + '.json').read_text())
    sidecar['qualification'] = 'relabelled'
    rewrite_json(artifact.with_name(artifact.name + '.json'), sidecar)
    expect_refusal('original stage sidecar changed', tool.verify, args)


def control_candidate_bytes(tool, root):
    args = sealed(tool, root)
    artifact = root / 'candidate' / index_of(root)['comparisons'][0]['artifact']
    with artifact.open('ab') as stream:
        stream.write(b'\0')
    expect_refusal('candidate/new-reference bytes changed', tool.verify, args)


def control_comparison_sidecar(tool, root):
    args = sealed(tool, root)
    artifact = root / 'candidate' / index_of(root)['comparisons'][0]['artifact']
    sidecar = json.loads(artifact.with_name(artifact.name + '.json').read_text())
    sidecar['equal'] = False
    rewrite_json(artifact.with_name(artifact.name + '.json'), sidecar)
    expect_refusal('comparison sidecar changed', tool.verify, args)


def control_verified_mismatch_total(tool, root):
    args = sealed(tool, root)
    report_path = root / 'candidate/stage_comparison.json'
    report = json.loads(report_path.read_text())
    report['mismatched'] = 1
    rewrite_json(report_path, report)
    rewrite_sidecar(report_path)
    index = index_of(root)
    index['mismatched'] = 1
    index['comparison_file'] = base.digest(report_path)
    rewrite_json(root / 'stages/phaseb_index.json', index)
    rewrite_sidecar(root / 'stages/phaseb_index.json')
    expect_refusal('verified mismatch total invalid', tool.verify, args)


def control_gate_claims(tool, root):
    args = sealed(tool, root)
    set_index(root, lambda index: index.__setitem__('reference_result', 'MISMATCH'))
    expect_refusal('stage gate claims inconsistent', tool.verify, args)


CONTROLS = {
    'original Phase-A reference unqualified': control_reference_unqualified,
    'cross-geometry comparison': control_cross_geometry,
    'private SDK provenance invalid': control_private_provenance,
    'compiled private SDK source changed': control_compiled_source,
    'original stage length invalid': control_stage_length,
    'comparison claims do not match file hashes/lengths': control_comparison_claims,
    'comparison mismatch total invalid': control_comparison_mismatch_total,
    'sealing provenance required': control_sealing_provenance,
    'SHA sidecar differs': control_sha_sidecar,
    'Phase-A reference untrustworthy': control_reference_untrustworthy,
    'unknown Phase-B index': control_unknown_phaseb_index,
    'Phase-B input/observation identity differs': control_observation_identity,
    'Phase-B index matrix incomplete': control_index_matrix_incomplete,
    'Phase-B original index matrix incomplete or duplicated': control_index_matrix_duplicate,
    'original stage bytes changed': control_stage_bytes,
    'original stage sidecar changed': control_stage_sidecar,
    'candidate/new-reference bytes changed': control_candidate_bytes,
    'comparison sidecar changed': control_comparison_sidecar,
    'verified mismatch total invalid': control_verified_mismatch_total,
    'stage gate claims inconsistent': control_gate_claims,
}


# These five removals reach another known refusal. The provenance control
# reaches its own sentinel; the other fourteen must observe no refusal.
FOLLOW_ON_REFUSALS = {
    'original stage length invalid': 'comparison claims do not match file hashes/lengths',
    'Phase-A reference untrustworthy': 'Phase-B input/observation identity differs',
    'Phase-B index matrix incomplete': 'Phase-B original index matrix incomplete or duplicated',
    'original stage bytes changed': 'candidate/new-reference bytes changed',
    'candidate/new-reference bytes changed': 'verified mismatch total invalid',
}


def require_control_observation(message, control, tool, root):
    """Accept only the mapped assertion/sentinel, never an arbitrary crash."""
    try:
        control(tool, root)
    except RefusalMismatch as mismatch:
        if (mismatch.expected != message or message == 'sealing provenance required' or
                mismatch.observed != FOLLOW_ON_REFUSALS.get(message)):
            raise AssertionError('unexpected refusal is not removal evidence') from mismatch
        return
    except Reached as reached:
        if message != 'sealing provenance required' or str(reached) != 'seal reached without provenance':
            raise AssertionError('unrelated sentinel is not removal evidence') from reached
        return
    except Exception as error:
        raise AssertionError('unexpected exception is not removal evidence') from error
    raise AssertionError('removal is unobserved: ' + message)


def discover(source):
    """Literal one-line ValueError refusals in the seal/verify family."""
    found = {}
    for node in ast.parse(source).body:
        if not isinstance(node, ast.FunctionDef) or node.name not in FUNCTIONS:
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Raise) or not isinstance(child.exc, ast.Call):
                continue
            call = child.exc
            if not isinstance(call.func, ast.Name) or call.func.id != 'ValueError':
                continue
            message = call.args[0] if len(call.args) == 1 else None
            if not isinstance(message, ast.Constant) or type(message.value) is not str:
                raise AssertionError('a seal/verify refusal is not a literal message')
            statement = ast.get_source_segment(source, child)
            if child.lineno != child.end_lineno or statement.strip() != (
                    'raise ValueError(%r)' % message.value):
                raise AssertionError('refusal statement must stay one literal line: '
                                     + message.value)
            if message.value in found:
                raise AssertionError('duplicate seal/verify refusal message: ' + message.value)
            found[message.value] = statement
    return found


def mutated_source(message):
    """Remove exactly one registered refusal from an in-memory copy of the tool."""
    source = TOOL.read_text(encoding='utf-8')
    statement = 'raise ValueError(%r)' % message
    if source.count(statement) != 1:
        raise AssertionError('refusal is not unique: ' + message)
    lines = source.splitlines(keepends=True)
    for number, line in enumerate(lines, 1):
        if line.strip() == statement:
            lines[number - 1] = line[:len(line) - len(line.lstrip())] + 'pass\n'
            break
    else:
        raise AssertionError('refusal statement not found: ' + message)
    return ''.join(lines)


def load_mutated(message):
    module = types.ModuleType('gop2_stage_contract_mutant')
    module.__file__ = str(TOOL)
    exec(compile(mutated_source(message), str(TOOL), 'exec'), module.__dict__)
    return module


class StageSealTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pristine = tempfile.TemporaryDirectory(prefix='hypercine-phaseb-pristine-')
        cls.pristine_root = Path(cls.pristine.name) / 'tree'
        populate(cls.pristine_root)

    @classmethod
    def tearDownClass(cls):
        cls.pristine.cleanup()

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='hypercine-phaseb-case-')
        self.addCleanup(self.scratch.cleanup)

    def fresh_tree(self):
        root = Path(self.scratch.name) / 'tree'
        if root.exists():
            shutil.rmtree(root)
        shutil.copytree(self.pristine_root, root)
        return root

    def test_seal_then_verify_round_trip(self):
        root = self.fresh_tree()
        index = contract.seal(arguments(root, 'seal'))
        self.assertEqual(len(index['original_stages']), 57)
        self.assertEqual(index['mismatched'], 0)
        result = contract.verify(arguments(root, 'verify'))
        self.assertEqual(result['reference_result'], 'PASS')
        self.assertEqual(result['release_gate'], 'OWNER_REVIEW_REQUIRED')

    def test_literal_lf_and_crlf_sidecars_verify(self):
        for ending in (b'\n', b'\r\n'):
            with self.subTest(ending=ending):
                root = self.fresh_tree()
                args = sealed(contract, root)
                sidecars = sorted(root.rglob('*.sha256'))
                self.assertTrue(sidecars)
                for sidecar in sidecars:
                    line = sidecar.read_bytes().rstrip(b'\r\n')
                    sidecar.write_bytes(line + ending)
                self.assertEqual(contract.verify(args)['reference_result'], 'PASS')

    def test_every_registered_control_passes(self):
        for message, control in CONTROLS.items():
            with self.subTest(refusal=message):
                control(contract, self.fresh_tree())

    def test_every_registered_removal_is_caught(self):
        for message, control in CONTROLS.items():
            with self.subTest(refusal=message):
                mutated = load_mutated(message)
                require_control_observation(message, control, mutated, self.fresh_tree())

    def test_unrelated_exceptions_are_not_removal_evidence(self):
        for error in (RuntimeError('unrelated crash'), ValueError('unrelated refusal'),
                      AssertionError('unrelated assertion'), unittest.SkipTest('unavailable')):
            def crash(tool, root, error=error):
                raise error
            with self.subTest(error=type(error).__name__), self.assertRaisesRegex(
                    AssertionError, 'unexpected exception'):
                require_control_observation('cross-geometry comparison', crash, None, None)

    def test_wrong_rule_or_sentinel_is_not_removal_evidence(self):
        for error in (RefusalMismatch('another rule', None),
                      RefusalMismatch('cross-geometry comparison', 'unrelated refusal'),
                      Reached('seal reached without provenance')):
            def wrong(tool, root, error=error):
                raise error
            with self.subTest(error=str(error)), self.assertRaisesRegex(
                    AssertionError, 'not removal evidence'):
                require_control_observation('cross-geometry comparison', wrong, None, None)

    def test_unmutated_control_is_not_a_caught_removal(self):
        message = 'cross-geometry comparison'
        with self.assertRaisesRegex(AssertionError, 'removal is unobserved'):
            require_control_observation(message, CONTROLS[message], contract, self.fresh_tree())

    def test_new_refusal_is_unregistered(self):
        source = TOOL.read_text(encoding='utf-8')
        addition = "    if args.stages is None:\n        raise ValueError('new unregistered refusal')\n"
        changed = source.replace('def verify(args):\n', 'def verify(args):\n' + addition, 1)
        self.assertNotEqual(changed, source)
        self.assertNotIn('new unregistered refusal', discover(source))
        self.assertIn('new unregistered refusal', discover(changed))

    def test_multiline_refusal_is_rejected(self):
        source = TOOL.read_text(encoding='utf-8')
        split = source.replace(
            "        raise ValueError('unknown Phase-B index')\n",
            "        raise ValueError(\n            'unknown Phase-B index')\n", 1)
        self.assertNotEqual(split, source)
        with self.assertRaises(AssertionError):
            discover(split)

    def test_duplicate_refusal_message_is_rejected(self):
        source = TOOL.read_text(encoding='utf-8')
        addition = "    if False:\n        raise ValueError('unknown Phase-B index')\n"
        changed = source.replace('def verify(args):\n', 'def verify(args):\n' + addition, 1)
        self.assertNotEqual(changed, source)
        with self.assertRaisesRegex(AssertionError, 'duplicate seal/verify refusal message'):
            discover(changed)

    def test_registry_matches_the_tool(self):
        self.assertEqual(sorted(discover(TOOL.read_text(encoding='utf-8'))), sorted(CONTROLS))
        self.assertEqual(len(CONTROLS), 20)


if __name__ == '__main__':
    unittest.main()
