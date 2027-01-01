#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fail-closed stage-contract tests; no private corpus or native pass is inferred."""
import ast
import copy
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import gop2_stage_contract as contract
import prepare_gop2_stage_sdk as observer

TOOL = ROOT / 'tools/gop2_stage_contract.py'
VALIDATORS = ('validate_observations', 'validate_comparison', 'validate_binding')


class ObservedMismatch(AssertionError):
    """An assertion made by the mapped control, never a tool-side crash."""


class ContractCase(unittest.TestCase):
    failureException = ObservedMismatch


def binding_fixture(indices):
    index = copy.deepcopy(indices[0])
    observations = copy.deepcopy(index['observations'])
    report = {'schema': 'hypercine.gop2.stage_comparison/1', 'candidate_sha': contract.CANDIDATE,
              'width': 1920, 'height': 1080, 'compared': 90, 'mismatched': 0,
              'pre_inverse_band_comparisons': 84, 'signed_plane_comparisons': 6,
              'unique_pre_inverse_band_oracles': 51,
              'comparisons': [{k: v for k, v in item.items() if k not in ('actual', 'expected')}
                              for item in index['comparisons']]}
    return index, observations, report, {'geometry': [1920, 1080]}


def refusal_sites(source=None):
    """Literal refusals in the three validators, with their exact statement text.

    A removal control can only be registered for a one-line literal `raise`,
    so a statement split over several lines fails here instead of hiding.
    """
    if source is None:
        source = TOOL.read_text(encoding='utf-8')
    found = {}
    for node in ast.parse(source).body:
        if not isinstance(node, ast.FunctionDef) or node.name not in VALIDATORS:
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Raise) or not isinstance(child.exc, ast.Call):
                continue
            call = child.exc
            if not isinstance(call.func, ast.Name) or call.func.id != 'ValueError':
                continue
            message = call.args[0] if len(call.args) == 1 else None
            if not isinstance(message, ast.Constant) or type(message.value) is not str:
                raise AssertionError('a validator refusal is not a literal message')
            statement = ast.get_source_segment(source, child)
            if child.lineno != child.end_lineno or statement.strip() != (
                    'raise ValueError(%r)' % message.value):
                raise AssertionError('refusal statement must stay one literal line: '
                                     + message.value)
            if message.value in found:
                raise AssertionError('duplicate validator refusal message: ' + message.value)
            found[message.value] = statement
    return found


def mutated_source(message):
    """Remove exactly one registered check from an in-memory copy of the tool."""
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


def run_stage_contract_tests(name=None):
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    for cls in (StageContractTests, StageContractRefusalTests):
        if name is None:
            suite.addTest(loader.loadTestsFromTestCase(cls))
        elif hasattr(cls, name):
            suite.addTest(cls(name))
    return unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)


def require_observed_removal(result):
    """Only a real mapped assertion failure is evidence for a removal."""
    if result.testsRun != 1:
        raise AssertionError('mapped control did not run exactly once')
    if result.errors:
        raise AssertionError('unexpected test errors are not removal evidence')
    if result.skipped or result.expectedFailures or result.unexpectedSuccesses:
        raise AssertionError('skipped or expected outcomes are not removal evidence')
    if not result.failures:
        raise AssertionError('mapped control did not observe the removal')


def swap_mutant(message):
    """Execute one removal in memory and return the callables to restore."""
    source = mutated_source(message)
    namespace = {'__name__': 'gop2_stage_contract_mutant', '__file__': str(TOOL)}
    exec(compile(source, str(TOOL), 'exec'), namespace)
    saved = {}
    for name, value in namespace.items():
        if callable(value) and name in contract.__dict__:
            saved[name] = contract.__dict__[name]
            setattr(contract, name, value)
    return saved


class StageContractTests(ContractCase):
    @classmethod
    def setUpClass(cls):
        cls.indices = [json.loads((ROOT / 'docs/validation' /
            f'gop2_issue189_phaseb_{g}_2026-10-19.json').read_text())
            for g in ('1920x1080', '3840x2160')]

    def test_actual_index_observation_shapes(self):
        for index in self.indices:
            self.assertEqual(len(contract.validate_observations(index['observations'])), 57)

    def test_missing_or_duplicate_original_bands_fail(self):
        for mode in ('missing', 'duplicate'):
            report = copy.deepcopy(self.indices[0]['observations'])
            if mode == 'missing':
                report['pre_inverse_bands'].pop()
            else:
                report['pre_inverse_bands'][-1] = report['pre_inverse_bands'][0]
            with self.assertRaises(ValueError):
                contract.validate_observations(report)

    def test_missing_signed_plane_or_wrong_storage_fails(self):
        report = copy.deepcopy(self.indices[0]['observations'])
        report['signed_planes'].pop()
        with self.assertRaises(ValueError):
            contract.validate_observations(report)
        report = copy.deepcopy(self.indices[0]['observations'])
        report['signed_planes'][0]['pitch'] += 2
        with self.assertRaises(ValueError):
            contract.validate_observations(report)

    def test_alternate_sdk_path_must_have_default_output_control(self):
        for field, value in (('alternate_original_path_checks', 0), ('neutrality_frame_checks', 0),
                             ('neutrality_resident_checks', 197), ('instrumentation_neutrality', 'FAIL'),
                             ('stage_observations_per_band_or_row', 1), ('sample_reencoded', True),
                             ('signed_path', 'candidate_generated'), ('allowed_cpus', 8)):
            report = copy.deepcopy(self.indices[0]['observations'])
            report[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                contract.validate_observations(report)

    def test_comparison_matrix_cannot_drop_or_duplicate_cases(self):
        index = self.indices[0]
        report = {'schema': 'hypercine.gop2.stage_comparison/1', 'candidate_sha': contract.CANDIDATE,
                  'comparisons': index['comparisons'], 'compared': 90, 'pre_inverse_band_comparisons': 84,
                  'signed_plane_comparisons': 6, 'unique_pre_inverse_band_oracles': 51}
        contract.validate_comparison(report)
        report['comparisons'] = [report['comparisons'][0]] * 90
        with self.assertRaises(ValueError):
            contract.validate_comparison(report)

    def test_observer_anchor_drift_fails(self):
        for patcher in (observer.instrument_decoder, observer.instrument_wavelet):
            with self.assertRaises(ValueError):
                patcher(b'no frozen SDK anchors')

    def test_observer_cannot_write_tracked_upstream(self):
        with self.assertRaises(ValueError):
            observer.prepare(ROOT, ROOT / 'upstream/private-observer-forbidden')

    def binding_fixture(self):
        return binding_fixture(self.indices)

    def test_actual_stage_binding_control(self):
        contract.validate_binding(*self.binding_fixture())

    def test_reject_relabelled_candidate_or_geometry(self):
        for field, value in (('candidate_sha', '0'*40), ('geometry', [3840, 2160]),
                             ('geometry', [1920.0, 1080.0])):
            values = self.binding_fixture()
            values[0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                contract.validate_binding(*values)

    def test_reject_detached_observation_and_source_provenance(self):
        values = self.binding_fixture()
        values[0]['observations']['neutrality_frame_checks'] = 11
        with self.assertRaises(ValueError):
            contract.validate_binding(*values)
        values = self.binding_fixture()
        values[0]['original_stages'][0]['input_packet']['sha256'] = '0'*64
        with self.assertRaises(ValueError):
            contract.validate_binding(*values)

    def test_reject_resealed_false_equal_or_report_disagreement(self):
        values = self.binding_fixture()
        values[0]['comparisons'][0]['actual']['sha256'] = '0'*64
        with self.assertRaises(ValueError):
            contract.validate_binding(*values)
        values = self.binding_fixture()
        values[2]['comparisons'][0]['equal'] = False
        with self.assertRaises(ValueError):
            contract.validate_binding(*values)

    def test_reject_stage_length_detached_from_declared_rows(self):
        for family in ('pre_inverse_bands', 'signed_planes'):
            values = self.binding_fixture()
            stage = values[1][family][0]
            if family == 'signed_planes':
                # Keep valid full-plane geometry; change its measured length instead.
                item = next(i for i in values[0]['original_stages'] if i['id'] == stage['id'])
                item['byte_length'] -= 2
            else:
                stage['height'] += 1
                values[0]['observations'] = copy.deepcopy(values[1])
                item = next(i for i in values[0]['original_stages'] if i['id'] == stage['id'])
                item['stage'] = copy.deepcopy(stage)
            with self.subTest(family=family), self.assertRaises(ValueError):
                contract.validate_binding(*values)

    def test_reject_comparison_lengths_detached_from_reference_rows(self):
        for position in (0, 89):
            values = self.binding_fixture()
            item = values[0]['comparisons'][position]
            # Reseal both sides and the raw report consistently; equality is still true.
            for digest in ('actual', 'expected'):
                item[digest]['byte_length'] -= 2
            item['actual_bytes'] -= 2
            item['expected_bytes'] -= 2
            values[2]['comparisons'][position]['actual_bytes'] -= 2
            values[2]['comparisons'][position]['expected_bytes'] -= 2
            with self.subTest(position=position), self.assertRaises(ValueError):
                contract.validate_binding(*values)

    def test_actual_stage_binding_both_geometries(self):
        for source in self.indices:
            values = self.binding_fixture()
            values = (copy.deepcopy(source), copy.deepcopy(source['observations']),
                      values[2], {'geometry': source['geometry']})
            values[2]['width'], values[2]['height'] = source['geometry']
            values[2]['comparisons'] = [{k: v for k, v in i.items() if k not in ('actual', 'expected')}
                                       for i in source['comparisons']]
            contract.validate_binding(*values)

    def test_reject_relabelled_original_representation(self):
        for field, value in (('representation', 'unsigned_p10'), ('sdk_channel_order', ['Y', 'U', 'V']),
                             ('orientation', 'bottom_up'), ('matrix', 'BT601'), ('range', 'full'),
                             ('output_format_context', 'BGRA'), ('signed_path_if_applicable', 'default_unsigned')):
            values = self.binding_fixture()
            values[0]['original_stages'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                contract.validate_binding(*values)

    def test_reject_relabelled_observation_representation(self):
        for field, value in (('signed_plane_storage', 'unsigned_p10'),
                             ('signed_plane_channel_order', ['Y', 'U', 'V']),
                             ('signed_plane_orientation', 'bottom_up'),
                             ('native_signed16_saturation_retained', False),
                             ('matrix', 'BT601'), ('range', 'full')):
            values = self.binding_fixture()
            values[1][field] = value
            values[0]['observations'] = copy.deepcopy(values[1])
            with self.subTest(field=field), self.assertRaises(ValueError):
                contract.validate_binding(*values)

    def test_reject_relabelled_capture_points(self):
        for family in ('pre_inverse_bands', 'signed_planes'):
            values = self.binding_fixture()
            values[1][family][0]['capture_point'] = 'after_output_clipping'
            values[0]['observations'] = copy.deepcopy(values[1])
            identifier = values[1][family][0]['id']
            for item in values[0]['original_stages']:
                if item['id'] == identifier:
                    item['stage']['capture_point'] = 'after_output_clipping'
            with self.subTest(family=family), self.assertRaises(ValueError):
                contract.validate_binding(*values)


class BoundedDocumentTests(unittest.TestCase):
    """Admission of the Phase-B JSON inputs, not a codec or native claim."""

    def setUp(self):
        import tempfile
        self.addCleanup(self._cleanup)
        self.root = Path(tempfile.mkdtemp(prefix='hypercine-stage-admission-'))
        self.directories = [self.root]

    def _cleanup(self):
        import shutil
        for directory in reversed(self.directories):
            shutil.rmtree(directory, ignore_errors=True)

    def committed_index(self):
        return ROOT / 'docs/validation/gop2_issue189_phaseb_1920x1080_2026-10-19.json'

    def test_declared_document_reads_at_its_declared_extent(self):
        path = self.committed_index()
        self.assertEqual(contract.bound_document(path, 'phase-B index'),
                         json.loads(path.read_text(encoding='utf-8')))

    def test_grown_document_is_refused_before_it_is_buffered(self):
        path = self.root / 'grown.json'
        with path.open('wb') as stream:
            stream.truncate(contract.DOCUMENT_LIMIT + 1)
        import tracemalloc
        tracemalloc.start()
        try:
            with self.assertRaises(ValueError) as raised:
                contract.bound_document(path, 'phase-B index')
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(str(raised.exception),
                         'phase-B index exceeds its %d-byte extent' % contract.DOCUMENT_LIMIT)
        self.assertLess(peak, 8 << 20)

    def test_empty_and_truncated_documents_are_refused(self):
        empty = self.root / 'empty.json'
        empty.write_bytes(b'')
        with self.assertRaises(ValueError) as raised:
            contract.bound_document(empty, 'stage comparison')
        self.assertEqual(str(raised.exception),
                         'stage comparison is not valid JSON document text')
        truncated = self.root / 'truncated.json'
        truncated.write_bytes(b'{"schema": "hypercine.gop2.stage_comparison/1", ')
        with self.assertRaises(ValueError):
            contract.bound_document(truncated, 'stage comparison')

    def test_directory_and_missing_document_are_refused(self):
        directory = self.root / 'stages'
        directory.mkdir()
        with self.assertRaises(ValueError) as raised:
            contract.bound_document(directory, 'stage observations')
        self.assertEqual(str(raised.exception),
                         'stage observations is not a readable regular file')
        with self.assertRaises(ValueError):
            contract.bound_document(self.root / 'absent.json', 'stage observations')

    def test_symlinked_document_is_refused(self):
        target = self.root / 'target.json'
        target.write_bytes(b'{"schema": "hypercine.gop2.stage_comparison/1"}')
        link = self.root / 'linked.json'
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('host cannot create a symlink')
        with self.assertRaises(ValueError) as raised:
            contract.bound_document(link, 'stage comparison')
        self.assertEqual(str(raised.exception),
                         'stage comparison is not a readable regular file')

    def test_document_replaced_before_the_open_is_refused(self):
        # Deterministic fault injection for the window between the pre-open
        # stat and the descriptor open. O_NOFOLLOW does not exist on Windows,
        # so without an identity check a path replaced in that window is
        # followed and its bytes are admitted under the admitted name.
        import os
        path = self.root / 'admitted.json'
        path.write_bytes(b'{"schema": "hypercine.gop2.stage_comparison/1"}')
        replacement = self.root / 'replacement.json'
        replacement.write_bytes(
            b'{"schema": "hypercine.gop2.stage_comparison/1", "replaced": true}')
        real_open = os.open

        def swapping_open(target, flags, *args, **kwargs):
            os.unlink(target)
            with open(target, 'wb') as stream:
                stream.write(replacement.read_bytes())
            return real_open(target, flags, *args, **kwargs)

        os.open = swapping_open
        try:
            with self.assertRaises(ValueError) as raised:
                contract.bound_document(path, 'stage comparison')
        finally:
            os.open = real_open
        self.assertEqual(str(raised.exception),
                         'stage comparison changed while it was being admitted')

    @unittest.skipIf(sys.platform == 'win32', 'POSIX FIFO only')
    def test_fifo_is_refused_without_blocking(self):
        import os
        path = self.root / 'writerless.fifo'
        os.mkfifo(path)
        with self.assertRaises(ValueError) as raised:
            contract.bound_document(path, 'private observer index')
        self.assertEqual(str(raised.exception),
                         'private observer index is not a readable regular file')

    def test_sidecar_is_admitted_at_its_own_ceiling(self):
        sidecar = self.root / 'stage.json.sha256'
        sidecar.write_bytes(b'0' * 64 + b'  stage.json\n')
        self.assertEqual(contract.bound_sidecar(sidecar, 'SHA sidecar'),
                         '0' * 64 + '  stage.json\n')
        sidecar.write_bytes(b'0' * 64 + b'  stage.json\r\n')
        self.assertEqual(contract.bound_sidecar(sidecar, 'SHA sidecar'),
                         '0' * 64 + '  stage.json\n')
        cold = self.root / 'binary.sha256'
        cold.write_bytes(b'\xff' * 64)
        with self.assertRaises(ValueError) as raised:
            contract.bound_sidecar(cold, 'SHA sidecar')
        self.assertEqual(str(raised.exception), 'SHA sidecar is not a valid sidecar')
        with self.assertRaises(ValueError):
            contract.bound_sidecar(sidecar, 'SHA sidecar', 16)

    def test_sidecar_line_endings_and_digest_name_are_checked(self):
        path = self.root / 'artifact.bin'
        path.write_bytes(b'payload')
        sidecar = self.root / 'artifact.bin.sha256'
        digest = 'a' * 64
        for ending in (b'\n', b'\r\n', b'\r'):
            with self.subTest(ending=ending):
                sidecar.write_bytes(digest.encode('ascii') + b'  artifact.bin' + ending)
                contract.check_sha_sidecar(path, digest)
                sidecar.write_bytes(b'0' * 64 + b'  artifact.bin' + ending)
                with self.assertRaises(ValueError) as raised:
                    contract.check_sha_sidecar(path, digest)
                self.assertEqual(str(raised.exception), 'SHA sidecar differs')
                sidecar.write_bytes(digest.encode('ascii') + b'  other.bin' + ending)
                with self.assertRaises(ValueError) as raised:
                    contract.check_sha_sidecar(path, digest)
                self.assertEqual(str(raised.exception), 'SHA sidecar differs')

    def test_tool_has_no_unbounded_document_read(self):
        source = (ROOT / 'tools/gop2_stage_contract.py').read_text(encoding='utf-8')
        self.assertNotIn('json.loads((args.', source)
        self.assertNotIn("'.json').read_text()", source)
        self.assertIn('bound_document(', source)
        self.assertIn('bound_sidecar(', source)
class StageContractRefusalTests(ContractCase):
    """Exact refusal controls for checks a bare assertRaises(ValueError) cannot see.

    A wrong refusal raised for a different reason also satisfies assertRaises,
    so each control here pins the refusal message that must be produced.
    """

    @classmethod
    def setUpClass(cls):
        cls.indices = [json.loads((ROOT / 'docs/validation' /
            f'gop2_issue189_phaseb_{g}_2026-10-19.json').read_text())
            for g in ('1920x1080', '3840x2160')]

    def refused(self, message, function, *values):
        with self.assertRaises(ValueError) as caught:
            function(*values)
        self.assertEqual(str(caught.exception), message)

    def observations(self):
        return copy.deepcopy(self.indices[0]['observations'])

    def report(self):
        return copy.deepcopy(binding_fixture(self.indices)[2])

    def test_refuse_unknown_observer_contract(self):
        for field, value in (('schema', 'hypercine.gop2.original_stages/0'),
                             ('observer_version', 3), ('observer_version', True)):
            observations = self.observations()
            observations[field] = value
            with self.subTest(field=field, value=value):
                self.refused('unknown original stage observer',
                             contract.validate_observations, observations)

    def test_refuse_unsupported_geometry(self):
        for size in ((1920, 2160), (1920.0, 1080), (1920, 1080.0), (0, 0)):
            observations = self.observations()
            observations['width'], observations['height'] = size
            with self.subTest(size=size):
                self.refused('unsupported geometry', contract.validate_observations, observations)

    def test_refuse_non_integer_stage_identity(self):
        for family in ('pre_inverse_bands', 'signed_planes'):
            for field in ('width', 'height', 'pitch', 'channel'):
                observations = self.observations()
                observations[family][0][field] = float(observations[family][0][field])
                with self.subTest(family=family, field=field):
                    self.refused('stage numeric identity type invalid',
                                 contract.validate_observations, observations)

    def test_refuse_relabelled_signed_plane_identity(self):
        for identifier in ('signed_frame0_ch1.i16le', 'signed_frame1_ch0.i16le',
                           'signed_frame0_ch0.i16le '):
            observations = self.observations()
            observations['signed_planes'][0]['id'] = identifier
            with self.subTest(identifier=identifier):
                self.refused('signed-plane identity invalid',
                             contract.validate_observations, observations)

    def test_refuse_signed_plane_geometry(self):
        for field, value in (('width', 960), ('height', 540)):
            observations = self.observations()
            plane = observations['signed_planes'][0]
            plane[field] = value
            # Keep the pitch self-consistent; the geometry rule must be the one that fires.
            plane['pitch'] = plane['width'] * 2
            with self.subTest(field=field):
                self.refused('signed-plane geometry invalid',
                             contract.validate_observations, observations)

    def test_refuse_relabelled_pre_inverse_band_identity(self):
        for identifier in ('pre_ch0_band1.i16le', 'pre_ch0_band0.i16be', 'pre_ch1_band0.i16le'):
            observations = self.observations()
            observations['pre_inverse_bands'][0]['id'] = identifier
            with self.subTest(identifier=identifier):
                self.refused('pre-inverse band identity invalid',
                             contract.validate_observations, observations)

    def test_refuse_unknown_stage_candidate(self):
        for field, value in (('schema', 'hypercine.gop2.stage_comparison/0'),
                             ('candidate_sha', '0' * 40)):
            report = self.report()
            report[field] = value
            with self.subTest(field=field):
                self.refused('unknown stage candidate', contract.validate_comparison, report)

    def test_refuse_non_integer_comparison_identity(self):
        report = self.report()
        report['compared'] = 90.0
        with self.subTest(field='compared'):
            self.refused('comparison identity types invalid', contract.validate_comparison, report)
        for field, value in (('frame_index', 0.0), ('frame_index', True)):
            report = self.report()
            report['comparisons'][0][field] = value
            with self.subTest(field=field, value=value):
                self.refused('comparison identity types invalid',
                             contract.validate_comparison, report)

    def test_refuse_inconsistent_new_stage_totals(self):
        for field, value in (('pre_inverse_band_comparisons', 83), ('signed_plane_comparisons', 5),
                             ('unique_pre_inverse_band_oracles', 50)):
            report = self.report()
            report[field] = value
            with self.subTest(field=field):
                self.refused('new-stage totals invalid', contract.validate_comparison, report)

    def test_refuse_stage_report_index_total_disagreement(self):
        for value in (1, True, 0.0):
            index, observations, report, manifest = binding_fixture(self.indices)
            index['mismatched'] = value
            with self.subTest(value=value):
                self.refused('stage report/index totals differ',
                             contract.validate_binding, index, observations, report, manifest)

    def test_refuse_comparison_referencing_unknown_stage(self):
        index, observations, report, manifest = binding_fixture(self.indices)
        index['comparisons'][0]['reference_id'] = 'pre_ch0_band99.i16le'
        try:
            contract.validate_binding(index, observations, report, manifest)
        except ValueError as error:
            self.assertEqual(str(error), 'comparison references unknown stage')
        except TypeError as error:
            # Removing this guard immediately dereferences the missing stage.
            # Observe that exact successor boundary as an assertion; unrelated
            # TypeErrors must still escape and invalidate the mutation run.
            trace = error.__traceback__
            while trace.tb_next is not None:
                trace = trace.tb_next
            if (trace.tb_frame.f_code is contract.validate_binding.__code__ and
                    trace.tb_frame.f_locals.get('stage') is None and
                    trace.tb_frame.f_locals.get('item') is index['comparisons'][0]):
                line = TOOL.read_text(encoding='utf-8').splitlines()[trace.tb_lineno - 1].strip()
                if line == "required_bytes = stage['pitch'] * stage['height']":
                    self.fail('unknown-stage refusal missing before stage byte-length lookup')
            raise
        else:
            self.fail('comparison references unknown stage was not refused')


class StageContractRemovalTests(unittest.TestCase):
    """Every refusal in the three validators has a registered, observed removal."""

    REMOVALS = {
        'unknown original stage observer': 'test_refuse_unknown_observer_contract',
        'unsupported geometry': 'test_refuse_unsupported_geometry',
        'original SDK neutrality/stability/control incomplete':
            'test_alternate_sdk_path_must_have_default_output_control',
        'pre-inverse original matrix incomplete or duplicated':
            'test_missing_or_duplicate_original_bands_fail',
        'signed original matrix incomplete or duplicated':
            'test_missing_signed_plane_or_wrong_storage_fails',
        'stage numeric identity type invalid': 'test_refuse_non_integer_stage_identity',
        'stage dimensions/pitch invalid': 'test_missing_signed_plane_or_wrong_storage_fails',
        'signed-plane capture boundary invalid': 'test_reject_relabelled_capture_points',
        'signed-plane identity invalid': 'test_refuse_relabelled_signed_plane_identity',
        'signed-plane geometry invalid': 'test_refuse_signed_plane_geometry',
        'pre-inverse capture boundary invalid': 'test_reject_relabelled_capture_points',
        'pre-inverse band identity invalid': 'test_refuse_relabelled_pre_inverse_band_identity',
        'unknown stage candidate': 'test_refuse_unknown_stage_candidate',
        'comparison identity types invalid': 'test_refuse_non_integer_comparison_identity',
        'new-stage comparison matrix incomplete or duplicated':
            'test_comparison_matrix_cannot_drop_or_duplicate_cases',
        'new-stage totals invalid': 'test_refuse_inconsistent_new_stage_totals',
        'stage evidence producer/geometry/observation binding differs':
            'test_reject_relabelled_candidate_or_geometry',
        'stage report/index totals differ': 'test_refuse_stage_report_index_total_disagreement',
        'original stage byte length differs from declared rows':
            'test_reject_stage_length_detached_from_declared_rows',
        'original stage representation differs': 'test_reject_relabelled_original_representation',
        'original stage provenance differs':
            'test_reject_detached_observation_and_source_provenance',
        'comparison references unknown stage': 'test_refuse_comparison_referencing_unknown_stage',
        'comparison byte length differs from reference rows':
            'test_reject_comparison_lengths_detached_from_reference_rows',
        'comparison report/index fields disagree':
            'test_reject_resealed_false_equal_or_report_disagreement',
        'stage comparison equality/storage claims inconsistent':
            'test_reject_resealed_false_equal_or_report_disagreement',
    }

    def test_every_validator_refusal_is_registered(self):
        discovered = refusal_sites()
        self.assertEqual(sorted(discovered), sorted(self.REMOVALS))
        available = {name for cls in (StageContractTests, StageContractRefusalTests)
                     for name in dir(cls) if name.startswith('test_')}
        self.assertEqual(sorted(set(self.REMOVALS.values()) - available), [])

    def test_every_registered_removal_is_caught(self):
        baseline = run_stage_contract_tests()
        self.assertTrue(baseline.wasSuccessful(), 'unmutated stage-contract module is not green')
        self.assertGreater(baseline.testsRun, 0)
        self.assertFalse(baseline.skipped)
        for message, control in sorted(self.REMOVALS.items()):
            saved = swap_mutant(message)
            try:
                result = run_stage_contract_tests(control)
            finally:
                for name, value in saved.items():
                    setattr(contract, name, value)
            with self.subTest(refusal=message, control=control):
                require_observed_removal(result)
        restored = run_stage_contract_tests()
        self.assertTrue(restored.wasSuccessful(), 'mutants were not restored')
        self.assertEqual(restored.testsRun, baseline.testsRun)
        self.assertFalse(restored.skipped)

    def test_duplicate_refusal_message_is_rejected(self):
        source = TOOL.read_text(encoding='utf-8')
        addition = "    if False:\n        raise ValueError('comparison references unknown stage')\n"
        changed = source.replace('def validate_binding(index, observations, comparison, reference_manifest):\n',
            'def validate_binding(index, observations, comparison, reference_manifest):\n' + addition, 1)
        self.assertNotEqual(changed, source)
        with self.assertRaisesRegex(AssertionError, 'duplicate validator refusal message'):
            refusal_sites(changed)

    def test_unrelated_crash_is_not_removal_evidence(self):
        name = 'test_refuse_comparison_referencing_unknown_stage'
        for error in (RuntimeError('unrelated crash'),
                      TypeError("'NoneType' object is not subscriptable"),
                      AssertionError('tool assertion is not a mapped assertion')):
            def crash(*args, error=error):
                raise error
            with self.subTest(error=type(error).__name__), mock.patch.object(
                    contract, 'validate_binding', crash):
                result = run_stage_contract_tests(name)
                self.assertEqual(len(result.errors), 1)
                self.assertFalse(result.failures)
                with self.assertRaisesRegex(AssertionError, 'unexpected test errors'):
                    require_observed_removal(result)

    def test_empty_or_skipped_run_is_not_removal_evidence(self):
        with self.assertRaisesRegex(AssertionError, 'did not run exactly once'):
            require_observed_removal(run_stage_contract_tests('test_no_such_control'))
        name = 'test_refuse_comparison_referencing_unknown_stage'
        def skipped(test):
            test.skipTest('synthetic unavailable control')
        with mock.patch.object(StageContractRefusalTests, name, skipped):
            result = run_stage_contract_tests(name)
        self.assertEqual(len(result.skipped), 1)
        with self.assertRaisesRegex(AssertionError, 'skipped or expected outcomes'):
            require_observed_removal(result)


if __name__ == '__main__':
    unittest.main()
