#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fail-closed stage-contract tests; no private corpus or native pass is inferred."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import gop2_stage_contract as contract
import prepare_gop2_stage_sdk as observer


class StageContractTests(unittest.TestCase):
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
        index = copy.deepcopy(self.indices[0])
        observations = copy.deepcopy(index['observations'])
        report = {'schema': 'hypercine.gop2.stage_comparison/1', 'candidate_sha': contract.CANDIDATE,
                  'width': 1920, 'height': 1080, 'compared': 90, 'mismatched': 0,
                  'pre_inverse_band_comparisons': 84, 'signed_plane_comparisons': 6,
                  'unique_pre_inverse_band_oracles': 51,
                  'comparisons': [{k: v for k, v in item.items() if k not in ('actual', 'expected')}
                                  for item in index['comparisons']]}
        return index, observations, report, {'geometry': [1920, 1080]}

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
        cold = self.root / 'binary.sha256'
        cold.write_bytes(b'\xff' * 64)
        with self.assertRaises(ValueError) as raised:
            contract.bound_sidecar(cold, 'SHA sidecar')
        self.assertEqual(str(raised.exception), 'SHA sidecar is not a valid sidecar')
        with self.assertRaises(ValueError):
            contract.bound_sidecar(sidecar, 'SHA sidecar', 16)

    def test_tool_has_no_unbounded_document_read(self):
        source = (ROOT / 'tools/gop2_stage_contract.py').read_text(encoding='utf-8')
        self.assertNotIn('json.loads((args.', source)
        self.assertNotIn("'.json').read_text()", source)
        self.assertIn('bound_document(', source)
        self.assertIn('bound_sidecar(', source)


if __name__ == '__main__':
    unittest.main()
