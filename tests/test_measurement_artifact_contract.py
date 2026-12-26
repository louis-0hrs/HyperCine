#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Schema and selection verifier for the issue #34 S7 measurement artifact.

The artifact records real per-device timings produced by
benchmarks/benchmark_media_measurement.cpp. This verifier accepts none of it
on trust:

  - CPU and CUDA records live on declared, separate devices; a CPU record can
    never carry CUDA fields and a CUDA record can never borrow a CPU identity;
  - every CUDA byte count is recomputed from the geometry (H2D/D2H transfer
    bytes, slot-owned VRAM, band count), and pinned/pageable copy accounting
    must show zero or the exact implicit staging and sync count;
  - the selection entry is recomputed from the measured samples, so a faster
    unmeasured or mismatched claim, a CPU sample standing in for a GPU, or a
    tie broken by order is refused.

Each unittest case mutates exactly one property of a valid synthetic record,
so every rule is shown to fail on the condition it names. ``--verify PATH``
validates a produced artifact and prints the PASS marker on success.
"""
import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / 'docs' / 'validation' / 'ISSUE34_S7_MEDIA_MEASUREMENT_20261225.json'
SCHEMA = 'hypercine.media_measurement.v1'


def expected_transfer_shape(width, height):
    h2d = 0
    d2h = 0
    published = 0
    for channel in range(3):
        w = width if channel == 0 else width // 2
        h = height
        h2d += w * h * 2
        for level in range(3):
            bw, bh = w // 2, h // 2
            for band in range(4):
                if band != 0 or level == 2:
                    d2h += bw * bh * 2
                    published += 1
            w, h = bw, bh
    return h2d, d2h, published


def expected_slot_vram_bytes(width, height):
    total = width * height * 4
    total += 2 * (width // 2) * height * 2
    for channel in range(3):
        w = width if channel == 0 else width // 2
        h = height
        total += w * h * 2
        for level in range(3):
            bw, bh = w // 2, h // 2
            total += 4 * bw * bh * 2
            for band in range(4):
                total += 3 * 4
                if band != 0 or level == 2:
                    total += bw * bh
            w, h = bw, bh
    return total


def _number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _reject_constant(value):
    raise ValueError('non-finite JSON constant: ' + value)


def _gpu_record(width, height, mode, total_ms=0.75):
    h2d, d2h, bands = expected_transfer_shape(width, height)
    vram = expected_slot_vram_bytes(width, height)
    pageable = mode == 'pageable'
    return {
        'device_id': 'cuda0', 'kind': 'cuda', 'device_index': 0,
        'operation': 'wavelet_pyramid', 'precision': 'int16',
        'width': width, 'height': height, 'input_mode': mode,
        'classification': 'measured', 'runs': 3,
        'total_ms': total_ms, 'h2d_ms': 0.1, 'compute_ms': total_ms * 0.6,
        'd2h_ms': 0.05, 'wait_ms': total_ms * 0.8,
        'h2d_bytes': h2d, 'd2h_bytes': d2h,
        'h2d_staging_bytes': h2d if pageable else 0,
        'd2h_staging_bytes': 0,
        'implicit_sync_count': 3 if pageable else 0,
        'host_sync_count': 1, 'vram_bytes': vram, 'band_count': bands,
    }


def _cpu_record(width, height, total_ms=1.5):
    return {
        'device_id': 'cpu0', 'kind': 'cpu_scalar', 'device_index': 0,
        'operation': 'wavelet_pyramid', 'precision': 'int16',
        'width': width, 'height': height, 'input_mode': 'host',
        'classification': 'measured', 'runs': 3,
        'total_ms': total_ms, 'compute_ms': total_ms,
    }


def _selection(width, height, cpu_ms, cuda_ms):
    entry = {
        'operation': 'wavelet_pyramid', 'precision': 'int16',
        'width': width, 'height': height,
        'cpu_sample_ms': cpu_ms, 'cuda_sample_ms': cuda_ms,
    }
    if cpu_ms == cuda_ms:
        entry.update(status='refused', reason='ambiguous_tie',
                     kind=None, device_index=None, milliseconds=None)
    elif cuda_ms < cpu_ms:
        entry.update(status='selected', reason='none', kind='cuda',
                     device_index=0, milliseconds=cuda_ms)
    else:
        entry.update(status='selected', reason='none', kind='cpu_scalar',
                     device_index=0, milliseconds=cpu_ms)
    return entry


def valid_artifact(width=128, height=24, cpu_ms=1.5, cuda_ms=0.75):
    return {
        'tool': 'benchmark_media_measurement',
        'schema': SCHEMA,
        'scope': 'measured on this host in this process; CPU and CUDA records are separate devices and never converted into each other',
        'operation': 'wavelet_pyramid',
        'precision': 'int16',
        'configuration': {'pyramid_levels': 3, 'channels': 3},
        'system': {'cpu_model': 'Synthetic CPU', 'thread_count': 8,
                   'gpu_model': 'Synthetic GPU', 'compute_capability': '5.2',
                   'compiler': 'MSVC 1943', 'build_type': 'Release'},
        'devices': [
            {'device_id': 'cpu0', 'kind': 'cpu_scalar', 'device_index': 0,
             'name': 'Synthetic CPU', 'classification': 'measured'},
            {'device_id': 'cuda0', 'kind': 'cuda', 'device_index': 0,
             'name': 'Synthetic GPU', 'compute_capability': '5.2',
             'multiprocessor_count': 2, 'total_vram_bytes': 4026531840,
             'classification': 'measured'},
        ],
        'measurements': [
            _gpu_record(width, height, 'pinned', cuda_ms),
            _gpu_record(width, height, 'pageable', cuda_ms * 1.3),
            _cpu_record(width, height, cpu_ms),
        ],
        'selection': [_selection(width, height, cpu_ms, cuda_ms)],
    }


GPU_REQUIRED_FIELDS = (
    'h2d_ms', 'compute_ms', 'd2h_ms', 'wait_ms', 'h2d_bytes', 'd2h_bytes',
    'h2d_staging_bytes', 'd2h_staging_bytes', 'implicit_sync_count',
    'host_sync_count', 'vram_bytes', 'band_count',
)
# compute_ms is shared with the CPU record; every other field is CUDA-only.
GPU_ONLY_FIELDS = tuple(field for field in GPU_REQUIRED_FIELDS if field != 'compute_ms')


def validate_artifact(document):
    """Return a list of human-readable schema/violation messages."""
    errors = []
    if not isinstance(document, dict):
        return ['artifact must be a JSON object']
    if document.get('schema') != SCHEMA:
        errors.append('schema must be ' + SCHEMA)
    if document.get('tool') != 'benchmark_media_measurement':
        errors.append('tool must be benchmark_media_measurement')
    if document.get('operation') != 'wavelet_pyramid' or document.get('precision') != 'int16':
        errors.append('artifact operation/precision must be wavelet_pyramid/int16')

    devices = document.get('devices')
    declared = {}
    if not isinstance(devices, list) or not devices:
        errors.append('devices must be a non-empty list')
        devices = []
    for index, device in enumerate(devices):
        if not isinstance(device, dict):
            errors.append(f'devices[{index}] must be an object')
            continue
        device_id = device.get('device_id')
        kind = device.get('kind')
        ordinal = device.get('device_index')
        if not isinstance(device_id, str) or not device_id:
            errors.append(f'devices[{index}].device_id must be a non-empty string')
            continue
        if device_id in declared:
            errors.append(f'duplicate device_id {device_id}')
        if kind not in ('cpu_scalar', 'cuda'):
            errors.append(f'devices[{index}].kind must be cpu_scalar or cuda')
        if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 0:
            errors.append(f'devices[{index}].device_index must be a non-negative integer')
        if device.get('classification') != 'measured':
            errors.append(f'devices[{index}].classification must be measured')
        if kind == 'cuda':
            if not isinstance(device.get('name'), str) or not device.get('name'):
                errors.append(f'devices[{index}].name must identify the CUDA device')
            if not _number(device.get('total_vram_bytes')) or device['total_vram_bytes'] <= 0:
                errors.append(f'devices[{index}].total_vram_bytes must be positive')
            if not isinstance(device.get('multiprocessor_count'), int) or device.get('multiprocessor_count', 0) <= 0:
                errors.append(f'devices[{index}].multiprocessor_count must be positive')
        declared[device_id] = (kind, ordinal)

    kinds = {kind for kind, _ in declared.values()}
    if 'cpu_scalar' not in kinds:
        errors.append('a cpu_scalar device must be declared')
    if 'cuda' not in kinds:
        errors.append('a cuda device must be declared')

    measurements = document.get('measurements')
    samples = {}
    seen_records = set()
    if not isinstance(measurements, list) or not measurements:
        errors.append('measurements must be a non-empty list')
        measurements = []
    for index, record in enumerate(measurements):
        label = f'measurements[{index}]'
        if not isinstance(record, dict):
            errors.append(f'{label} must be an object')
            continue
        device_id = record.get('device_id')
        if device_id not in declared:
            errors.append(f'{label} references undeclared device {device_id}')
            continue
        kind, ordinal = declared[device_id]
        if record.get('kind') != kind or record.get('device_index') != ordinal:
            errors.append(f'{label} identity disagrees with declared device {device_id}')
        if record.get('classification') != 'measured':
            errors.append(f'{label} classification must be measured, never estimated or derived')
        if record.get('operation') != 'wavelet_pyramid' or record.get('precision') != 'int16':
            errors.append(f'{label} operation/precision must match the artifact')
        width = record.get('width')
        height = record.get('height')
        if (not isinstance(width, int) or isinstance(width, bool) or width < 16 or width % 8 != 0
                or not isinstance(height, int) or isinstance(height, bool) or height < 16 or height % 8 != 0):
            errors.append(f'{label} width/height must be positive multiples of 8')
            continue
        runs = record.get('runs')
        if not isinstance(runs, int) or isinstance(runs, bool) or runs < 1:
            errors.append(f'{label} runs must be a positive integer')
        total = record.get('total_ms')
        if not _number(total) or total <= 0:
            errors.append(f'{label} total_ms must be finite and positive')
        compute = record.get('compute_ms')
        if not _number(compute) or compute < 0:
            errors.append(f'{label} compute_ms must be finite and non-negative')

        mode = record.get('input_mode')
        key = (device_id, width, height, mode)
        if key in seen_records:
            errors.append(f'{label} duplicates device/geometry/mode {key}')
        seen_records.add(key)

        if kind == 'cpu_scalar':
            if mode != 'host':
                errors.append(f'{label} CPU record must use input_mode host')
            stray = [field for field in GPU_ONLY_FIELDS if field in record]
            if stray:
                errors.append(f'{label} CPU record carries CUDA-only fields: {stray}')
            if mode == 'host':
                samples.setdefault((width, height), {})['cpu_scalar'] = total
        else:
            if mode not in ('pinned', 'pageable'):
                errors.append(f'{label} CUDA record must use input_mode pinned or pageable')
                continue
            missing = [field for field in GPU_REQUIRED_FIELDS if field not in record]
            if missing:
                errors.append(f'{label} CUDA record misses required fields: {missing}')
                continue
            for field in ('h2d_ms', 'd2h_ms'):
                if not _number(record.get(field)) or record[field] < 0:
                    errors.append(f'{label} {field} must be finite and non-negative')
            # Sync is inside the measured launch-to-completion wall interval.
            # A zero after serialization cannot substantiate a wait measurement.
            wait = record['wait_ms']
            if not _number(wait) or wait <= 0:
                errors.append(f'{label} wait_ms must be finite and positive for verified timing')
            elif _number(total) and wait > total:
                errors.append(f'{label} wait_ms cannot exceed total_ms')
            if not _number(record.get('compute_ms')) or record['compute_ms'] <= 0:
                errors.append(f'{label} CUDA compute_ms must be positive')
            h2d, d2h, bands = expected_transfer_shape(width, height)
            vram = expected_slot_vram_bytes(width, height)
            if record.get('h2d_bytes') != h2d:
                errors.append(f'{label} h2d_bytes {record.get("h2d_bytes")} != {h2d}')
            if record.get('d2h_bytes') != d2h:
                errors.append(f'{label} d2h_bytes {record.get("d2h_bytes")} != {d2h}')
            if record.get('band_count') != bands:
                errors.append(f'{label} band_count {record.get("band_count")} != {bands}')
            if record.get('vram_bytes') != vram:
                errors.append(f'{label} vram_bytes {record.get("vram_bytes")} != {vram}')
            if record.get('host_sync_count') != 1:
                errors.append(f'{label} host_sync_count must be 1 per sync')
            if record.get('d2h_staging_bytes') != 0:
                errors.append(f'{label} d2h_staging_bytes must be 0 for slot-owned pinned bands')
            if mode == 'pinned':
                if record.get('h2d_staging_bytes') != 0:
                    errors.append(f'{label} pinned H2D must report 0 staging bytes')
                if record.get('implicit_sync_count') != 0:
                    errors.append(f'{label} pinned H2D must report 0 implicit syncs')
            else:
                if record.get('h2d_staging_bytes') != h2d:
                    errors.append(f'{label} pageable H2D staging bytes {record.get("h2d_staging_bytes")} != {h2d}')
                if record.get('implicit_sync_count') != 3:
                    errors.append(f'{label} pageable H2D must report 3 implicit syncs')
            if mode == 'pinned':
                samples.setdefault((width, height), {})['cuda'] = total

    selections = document.get('selection')
    if not isinstance(selections, list) or not selections:
        errors.append('selection must be a non-empty list')
        selections = []
    selection_geometries = {}
    for index, entry in enumerate(selections):
        label = f'selection[{index}]'
        if not isinstance(entry, dict):
            errors.append(f'{label} must be an object')
            continue
        if entry.get('operation') != 'wavelet_pyramid' or entry.get('precision') != 'int16':
            errors.append(f'{label} operation/precision must match the artifact')
        width = entry.get('width')
        height = entry.get('height')
        if not isinstance(width, int) or isinstance(width, bool) or not isinstance(height, int) or isinstance(height, bool):
            errors.append(f'{label} width/height must be integers')
            continue
        if (width, height) in selection_geometries:
            errors.append(f'{label} duplicates geometry {width}x{height}')
        selection_geometries[(width, height)] = entry

    for geometry, by_kind in sorted(samples.items()):
        width, height = geometry
        entry = selection_geometries.get(geometry)
        if entry is None:
            errors.append(f'geometry {width}x{height} has measurements but no selection entry')
            continue
        if 'cpu_scalar' not in by_kind or 'cuda' not in by_kind:
            errors.append(f'geometry {width}x{height} lacks a measured sample for one device')
            continue
        expected = _selection(width, height, by_kind['cpu_scalar'], by_kind['cuda'])
        for field in ('cpu_sample_ms', 'cuda_sample_ms', 'status', 'reason'):
            if entry.get(field) != expected[field]:
                errors.append(f'selection {width}x{height} {field}={entry.get(field)!r}, expected {expected[field]!r}')
        if expected['status'] == 'selected':
            for field in ('kind', 'device_index', 'milliseconds'):
                if entry.get(field) != expected[field]:
                    errors.append(f'selection {width}x{height} {field}={entry.get(field)!r}, expected {expected[field]!r}')
        else:
            for field in ('kind', 'device_index', 'milliseconds'):
                if entry.get(field) is not None:
                    errors.append(f'selection {width}x{height} refused tie must have null {field}')
    for geometry in sorted(selection_geometries):
        if geometry not in samples:
            errors.append(f'selection for {geometry[0]}x{geometry[1]} has no measured device records')
    return errors


class MeasurementArtifactContract(unittest.TestCase):
    def test_valid_synthetic_artifact_passes(self):
        self.assertEqual(validate_artifact(valid_artifact()), [])

    def test_valid_cpu_faster_record_passes(self):
        document = valid_artifact(cpu_ms=0.5, cuda_ms=2.0)
        self.assertEqual(validate_artifact(document), [])
        self.assertEqual(document['selection'][0]['kind'], 'cpu_scalar')

    def test_cpu_only_artifact_cannot_claim_cuda_selection(self):
        document = valid_artifact(cpu_ms=1.5, cuda_ms=0.75)
        document['measurements'] = [m for m in document['measurements'] if m['kind'] == 'cpu_scalar']
        errors = validate_artifact(document)
        self.assertTrue(any('lacks a measured sample' in error for error in errors), errors)

    def test_missing_implicit_copy_accounting_is_rejected(self):
        for field in ('h2d_staging_bytes', 'implicit_sync_count', 'wait_ms', 'vram_bytes'):
            with self.subTest(field=field):
                document = valid_artifact()
                del document['measurements'][1][field]
                self.assertTrue(validate_artifact(document))

    def test_pinned_record_must_report_zero_staging(self):
        document = valid_artifact()
        document['measurements'][0]['h2d_staging_bytes'] = 1024
        document['measurements'][0]['implicit_sync_count'] = 1
        self.assertTrue(validate_artifact(document))

    def test_pageable_record_must_report_exact_staging_and_syncs(self):
        document = valid_artifact()
        document['measurements'][1]['h2d_staging_bytes'] = 0
        self.assertTrue(validate_artifact(document))
        document = valid_artifact()
        document['measurements'][1]['implicit_sync_count'] = 0
        self.assertTrue(validate_artifact(document))

    def test_estimated_classification_is_rejected(self):
        document = valid_artifact()
        document['measurements'][2]['classification'] = 'estimated'
        self.assertTrue(validate_artifact(document))

    def test_device_identity_mixing_is_rejected(self):
        document = valid_artifact()
        record = document['measurements'][2]
        record['kind'] = 'cuda'
        record['device_index'] = 0
        self.assertTrue(any('identity disagrees' in error for error in validate_artifact(document)))

    def test_cpu_record_with_cuda_fields_is_rejected(self):
        document = valid_artifact()
        document['measurements'][2]['vram_bytes'] = 0
        self.assertTrue(any('CUDA-only' in error for error in validate_artifact(document)))

    def test_wrong_byte_accounting_is_rejected(self):
        mutations = (
            ('measurements', 0, 'h2d_bytes', 4),
            ('measurements', 0, 'd2h_bytes', 4),
            ('measurements', 0, 'band_count', 29),
            ('measurements', 0, 'vram_bytes', 4),
            ('measurements', 0, 'host_sync_count', -1),
        )
        for section, index, field, delta in mutations:
            with self.subTest(field=field):
                document = valid_artifact()
                document[section][index][field] += delta
                self.assertTrue(validate_artifact(document))

    def test_selection_must_match_measured_samples(self):
        document = valid_artifact(cpu_ms=1.5, cuda_ms=0.75)
        document['selection'][0]['kind'] = 'cpu_scalar'
        document['selection'][0]['milliseconds'] = 1.5
        self.assertTrue(any('selection 128x24' in error for error in validate_artifact(document)))
        document = valid_artifact(cpu_ms=1.5, cuda_ms=0.75)
        document['selection'][0]['milliseconds'] = 0.1
        self.assertTrue(validate_artifact(document))

    def test_tie_must_refuse_with_nulls(self):
        document = valid_artifact(cpu_ms=1.5, cuda_ms=1.5)
        self.assertEqual(validate_artifact(document), [])
        self.assertEqual(document['selection'][0]['status'], 'refused')
        broken = copy.deepcopy(document)
        broken['selection'][0].update(status='selected', reason='none', kind='cuda',
                                      device_index=0, milliseconds=1.5)
        self.assertTrue(validate_artifact(broken))

    def test_wait_must_be_observable_and_inside_wall_time(self):
        for index in (0, 1):
            for value in (0.0, 2.0):
                with self.subTest(index=index, wait_ms=value):
                    document = valid_artifact()
                    document['measurements'][index]['wait_ms'] = value
                    errors = validate_artifact(document)
                    self.assertTrue(any('wait_ms' in error for error in errors), errors)

    def test_rounded_near_tie_cannot_prove_a_winner(self):
        cpu_ms, cuda_ms = 1.0000004, 1.0000001
        decision = _selection(128, 24, cpu_ms, cuda_ms)
        self.assertEqual(decision['kind'], 'cuda')
        rounded = valid_artifact(cpu_ms=float(f'{cpu_ms:.6f}'),
                                 cuda_ms=float(f'{cuda_ms:.6f}'))
        rounded['selection'][0].update(status='selected', reason='none', kind='cuda',
                                       device_index=0, milliseconds=1.0)
        self.assertTrue(any('ambiguous_tie' in error for error in validate_artifact(rounded)))
        self.assertEqual(validate_artifact(valid_artifact(cpu_ms=cpu_ms, cuda_ms=cuda_ms)), [])

    def test_zero_or_nonfinite_timing_is_rejected(self):
        for value in (0.0, -1.0, float('nan'), float('inf')):
            with self.subTest(value=value):
                document = valid_artifact()
                document['measurements'][2]['total_ms'] = value
                self.assertTrue(validate_artifact(document))

    def test_duplicate_measurement_record_is_rejected(self):
        document = valid_artifact()
        document['measurements'].append(copy.deepcopy(document['measurements'][0]))
        self.assertTrue(any('duplicates' in error for error in validate_artifact(document)))

    def test_missing_device_declaration_is_rejected(self):
        document = valid_artifact()
        document['devices'] = [d for d in document['devices'] if d['kind'] == 'cpu_scalar']
        self.assertTrue(any('undeclared device' in error for error in validate_artifact(document)))

    def test_missing_geometry_selection_is_rejected(self):
        document = valid_artifact()
        document['selection'] = []
        self.assertTrue(validate_artifact(document))

    def test_malformed_documents_are_rejected(self):
        for document in ('text', [], {}, None, {'schema': SCHEMA}):
            with self.subTest(document=type(document).__name__):
                self.assertTrue(validate_artifact(document))

    def test_verifier_cli_rejects_tampered_file_and_accepts_valid_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            valid = Path(temporary) / 'valid.json'
            valid.write_text(json.dumps(valid_artifact()), encoding='utf-8')
            tampered = Path(temporary) / 'tampered.json'
            document = valid_artifact()
            document['measurements'][1]['h2d_staging_bytes'] = 0
            tampered.write_text(json.dumps(document), encoding='utf-8')
            malformed = Path(temporary) / 'malformed.json'
            malformed.write_text('{"schema":', encoding='utf-8')
            nan_file = Path(temporary) / 'nan.json'
            text = json.dumps(valid_artifact()).replace('"total_ms": 0.75', '"total_ms": NaN', 1)
            nan_file.write_text(text, encoding='utf-8')

            self.assertEqual(run_verify(valid), 0)
            self.assertEqual(run_verify(tampered), 1)
            self.assertEqual(run_verify(malformed), 1)
            self.assertEqual(run_verify(nan_file), 1)

    def test_committed_example_artifact_validates(self):
        self.assertTrue(EXAMPLE.is_file(), f'committed measurement artifact missing: {EXAMPLE}')
        document = json.loads(EXAMPLE.read_text(encoding='utf-8'),
                              parse_constant=_reject_constant)
        self.assertEqual(validate_artifact(document), [])
        self.assertEqual(document['devices'][1]['kind'], 'cuda')


def load_and_validate(path):
    text = Path(path).read_text(encoding='utf-8')
    document = json.loads(text, parse_constant=_reject_constant)
    return document, validate_artifact(document)


def run_verify(path):
    """Return 0/1 after printing the verifier marker or the failure detail."""
    try:
        document, errors = load_and_validate(path)
    except (OSError, ValueError) as error:
        print(f'MEDIA-MEASUREMENT-ARTIFACT FAIL: cannot read artifact: {error}', file=sys.stderr)
        return 1
    if errors:
        print('MEDIA-MEASUREMENT-ARTIFACT FAIL:', file=sys.stderr)
        for error in errors:
            print('  ' + error, file=sys.stderr)
        return 1
    print(f"MEDIA-MEASUREMENT-ARTIFACT PASS measurements={len(document['measurements'])} "
          f"selections={len(document['selection'])}")
    return 0


def main(argv):
    if len(argv) == 3 and argv[1] == '--verify':
        return run_verify(argv[2])
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        print('usage: test_measurement_artifact_contract.py [--verify PATH]', file=sys.stderr)
        return 2
    result = unittest.main(argv=[argv[0]], exit=False)
    return 0 if result.result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
