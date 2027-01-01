# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Derive the bounded corpus-free #321 qualification ledger.

Rows are derived only from the eleven committed sanitized receipts
(docs/evidence/issue321-*.json).  No private corpus, packet, pixel capture or
local build directory is read.  SHA-256 binds artifact identity only; it does
not prove correctness, conformance or historical execution.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import stat
import sys

SCHEMA = 'hypercine.issue321.qualification_ledger.v1'
GENERATOR = 'tools/issue321_ledger.py'
HASH_IDENTITY_INVARIANT = (
    'SHA-256 proves artifact identity only; it never proves correctness, '
    'codec conformance, bitstream correctness or historical execution.')
STATUS_INVARIANT = (
    'NOT_MEASURED, NOT_ESTABLISHED, UNPROVEN, UNQUALIFIED, ASSERTION_ONLY '
    'and INFERRED_FROM_TRACE are preserved and never rewritten as PASS.')
MAX_RECEIPT_BYTES = 4 * 1024 * 1024
MAX_LEDGER_BYTES = 8 * 1024 * 1024

SEPARATIONS = {
    'record_origin': frozenset({
        'retained_record_assertion',
        'independently_hashed_current_artifact',
    }),
    'packet_semantics': frozenset({
        'encoded_packet_integrity_repeatability',
        'independent_bitstream_correctness',
    }),
    'pixel_semantics': frozenset({
        'sdk_decoded_pixel_capture',
        'independently_validated_pixel_expectation',
        'scheduler_unstable_unqualified',
    }),
    'state_evidence': frozenset({
        'measured_state',
        'inferred_or_unobservable_state',
    }),
    'temporal_scope': frozenset({
        'historical_evidence',
        'current_reproduction',
    }),
}

PASS_STATUSES = frozenset({
    'PASS',
    'PASS_FULL_SHA256_AND_LENGTH_READBACK',
})
NON_PASS_STATUSES = frozenset({
    'NOT_MEASURED',
    'NOT_ESTABLISHED',
    'UNPROVEN',
    'UNQUALIFIED',
    'ASSERTION_ONLY',
    'INFERRED_FROM_TRACE',
    'TOOLCHAIN_VERSION_DRIFT',
    'NOT_RUN',
    'SKIPPED',
    'FAIL',
})
ALLOWED_STATUSES = PASS_STATUSES | NON_PASS_STATUSES
TEST_RESULTS = frozenset({'PASS', 'FAIL', 'SKIPPED', 'UNQUALIFIED', 'NOT_RUN'})
NO_PASS_CLAIMS = frozenset({
    'retained_record_assertion',
    'historical_evidence',
    'inferred_or_unobservable_state',
    'scheduler_unstable_unqualified',
})

EXPECTED_RECEIPTS = (
    'issue321-independent-replay-20261031.json',
    'issue321-independent-validation-20261031.json',
    'issue321-native-validation-20261030.json',
    'issue321-origin-inspection-20261031.json',
    'issue321-path-normalization-20261031.json',
    'issue321-retained-archive-20261030.json',
    'issue321-retained-provenance-20261030.json',
    'issue321-retained-replay-20261102.json',
    'issue321-toolchain-drift-20261102.json',
    'issue321-toolchain-validation-20261102.json',
    'issue321-windows-corpus.json',
)

HEX64 = re.compile(r'[0-9a-f]{64}')
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
SAFE_NAME = re.compile(r'[A-Za-z0-9_.-]+')
PRIVATE_PATH = re.compile(r'[A-Za-z]:[\\/]|\\\\|HYPERCINE_GOLDEN_DIR|golden/')


class LedgerError(ValueError):
    """The receipt set or a derived classification is not admissible."""


def _require(condition, message):
    if not condition:
        raise LedgerError(message)


def _field(mapping, key, where):
    if not isinstance(mapping, dict) or key not in mapping:
        raise LedgerError('missing field ' + where + '.' + key)
    return mapping[key]


def _obj(value, where):
    if not isinstance(value, dict):
        raise LedgerError('expected object at ' + where)
    return value


def _list(value, where):
    if not isinstance(value, list):
        raise LedgerError('expected array at ' + where)
    return value


def _string(value, where):
    if not isinstance(value, str) or not value:
        raise LedgerError('expected nonempty string at ' + where)
    return value


def _integer(value, where):
    if not isinstance(value, int) or isinstance(value, bool):
        raise LedgerError('expected integer at ' + where)
    return value


def _boolean(value, where):
    if not isinstance(value, bool):
        raise LedgerError('expected boolean at ' + where)
    return value


def _hex64(value, where):
    if not isinstance(value, str) or HEX64.fullmatch(value) is None:
        raise LedgerError('invalid SHA-256 at ' + where)
    return value


def _status(value, where, allowed=ALLOWED_STATUSES):
    if not isinstance(value, str) or value not in allowed:
        raise LedgerError('unknown status ' + repr(value) + ' at ' + where)
    return value


def _non_pass_status(value, where, subject):
    if isinstance(value, str) and value in PASS_STATUSES:
        raise LedgerError(subject + ' cannot carry ' + value)
    return _status(value, where)


def _limitations(doc, where):
    limitations = _list(_field(doc, 'limitations', where), where + '.limitations')
    for index, text in enumerate(limitations):
        _string(text, where + '.limitations[' + str(index) + ']')
    return limitations


def _limitation_line(doc, prefix, where):
    for text in _limitations(doc, where):
        if text.startswith(prefix):
            return text
    raise LedgerError('missing limitation at ' + where + ': ' + prefix)


def _limitation_status(doc, prefix, token, where):
    line = _limitation_line(doc, prefix, where)
    _require(token in line, 'limitation lost status ' + token + ' at ' + where)
    return line


class _Builder:
    def __init__(self, source, sha):
        self.source = source
        self.sha = sha
        self.rows = []

    def add(self, row_id, separation, claim_class, subject, status, scope,
            measurement=None):
        _require(separation in SEPARATIONS,
                 'unknown separation ' + repr(separation))
        _require(claim_class in SEPARATIONS[separation],
                 'claim class ' + repr(claim_class) +
                 ' does not belong to ' + separation)
        _status(status, row_id + '.status')
        if claim_class in NO_PASS_CLAIMS and status in PASS_STATUSES:
            raise LedgerError('cannot promote ' + claim_class + ' to ' + status +
                              ' at ' + row_id)
        _string(subject, row_id + '.subject')
        _string(scope, row_id + '.scope')
        self.rows.append({
            'id': row_id,
            'source': self.source,
            'source_sha256': self.sha,
            'separation': separation,
            'claim_class': claim_class,
            'subject': subject,
            'status': status,
            'scope': scope,
            'measurement': {} if measurement is None else measurement,
        })


def _coverage_counts(observations, where):
    normalized = raw = total = 0
    for kind in ('api', 'state'):
        entries = _list(_field(observations, kind, where),
                        where + '.' + kind)
        total += len(entries)
        for index, entry in enumerate(entries):
            item_where = where + '.' + kind + '[' + str(index) + ']'
            entry = _obj(entry, item_where)
            if _boolean(_field(entry, 'normalized_equal', item_where),
                        item_where + '.normalized_equal'):
                normalized += 1
            if _boolean(_field(entry, 'raw_equal', item_where),
                        item_where + '.raw_equal'):
                raw += 1
    return total, normalized, raw


def _derive_replay_receipt(doc, builder, where):
    scope = _string(_field(doc, 'scope', where), where + '.scope')
    captures = _obj(_field(doc, 'captures', where), where + '.captures')
    classes = set()
    for kind in ('api', 'state'):
        capture = _obj(_field(captures, kind, where + '.captures'),
                       where + '.captures.' + kind)
        record = _obj(_field(capture, 'build_record',
                             where + '.captures.' + kind),
                      where + '.captures.' + kind + '.build_record')
        evidence_class = _string(
            _field(record, 'evidence_class',
                   where + '.captures.' + kind + '.build_record'),
            where + '.captures.' + kind + '.build_record.evidence_class')
        if evidence_class in PASS_STATUSES or evidence_class == 'PASS':
            raise LedgerError('retained build record cannot be promoted to PASS')
        _require(evidence_class == 'retained_local_records_not_attestation',
                 'unknown build record evidence class ' + repr(evidence_class))
        classes.add(evidence_class)
    builder.add(
        'retained-build-records', 'record_origin', 'retained_record_assertion',
        'retained_build_records', 'ASSERTION_ONLY', scope,
        {'evidence_class': sorted(classes)[0],
         'captures': len(captures)})

    library = _obj(_field(doc, 'sdk_library', where), where + '.sdk_library')
    library_bytes = _integer(_field(library, 'bytes', where + '.sdk_library'),
                             where + '.sdk_library.bytes')
    library_sha = _hex64(_field(library, 'sha256', where + '.sdk_library'),
                         where + '.sdk_library.sha256')
    builder.add(
        'retained-sdk-library-identity', 'record_origin',
        'retained_record_assertion', 'retained_sdk_library_identity',
        'ASSERTION_ONLY', scope,
        {'bytes': library_bytes, 'sha256': library_sha})

    replay = _obj(_field(doc, 'replay', where), where + '.replay')
    replay_status = _status(
        _field(replay, 'status', where + '.replay'),
        where + '.replay.status')
    frames = _integer(_field(replay, 'frames', where + '.replay'),
                      where + '.replay.frames')
    _require(frames > 0, 'invalid replay frame count at ' + where)
    observations = _obj(_field(replay, 'observations', where + '.replay'),
                        where + '.replay.observations')
    total, normalized, raw = _coverage_counts(
        observations, where + '.replay.observations')
    if replay_status in PASS_STATUSES and normalized != total:
        raise LedgerError('replay status disagrees with normalized observations')
    builder.add(
        'bounded-replay-normalized-equality', 'packet_semantics',
        'encoded_packet_integrity_repeatability',
        'bounded_replay_normalized_equality', replay_status, scope,
        {'frames': frames,
         'api_observations': len(observations.get('api', [])),
         'state_observations': len(observations.get('state', [])),
         'normalized_equal_observations': normalized,
         'raw_equal_observations': raw})
    execution = {'frames': frames}
    if 'executed_from_head' in doc:
        execution['executed_from_head'] = _string(
            _field(doc, 'executed_from_head', where),
            where + '.executed_from_head')
    builder.add(
        'bounded-replay-execution', 'temporal_scope', 'current_reproduction',
        'bounded_replay_execution', replay_status, scope, execution)

    _limitation_line(doc, 'Retained records are not a historical', where)
    builder.add(
        'historical-build-execution-attestation', 'temporal_scope',
        'historical_evidence', 'historical_build_execution_attestation',
        'NOT_ESTABLISHED', scope)
    _limitation_status(doc, 'Archive-to-pristine-source reproduction remains',
                       'NOT_ESTABLISHED', where)
    builder.add(
        'archive-to-pristine-source-reproduction', 'temporal_scope',
        'historical_evidence', 'archive_to_pristine_source_reproduction',
        'NOT_ESTABLISHED', scope)
    _limitation_status(
        doc, 'Historical generator seed and actual playback cadence remain',
        'NOT_MEASURED', where)
    builder.add(
        'historical-generator-seed-and-cadence', 'state_evidence',
        'inferred_or_unobservable_state',
        'historical_generator_seed_and_playback_cadence',
        'NOT_MEASURED', scope)
    line = _limitation_line(
        doc, '30 fps is the inspected SDK quantizer fallback', where)
    _require('not measured' in line,
             '30 fps limitation lost not measured status at ' + where)
    builder.add(
        'thirty-fps-cadence', 'state_evidence',
        'inferred_or_unobservable_state', 'playback_framerate_cadence',
        'NOT_MEASURED', scope)
    _limitation_line(doc, 'No independent pixel decoder', where)
    builder.add(
        'independent-pixel-decoder-qualification', 'pixel_semantics',
        'independently_validated_pixel_expectation',
        'independent_pixel_decoder_gpu_product_qualification',
        'UNQUALIFIED', scope)


def _derive_retained_archive(doc, builder, where):
    status = _status(_field(doc, 'status', where), where + '.status')
    indexed = _integer(_field(doc, 'indexed_files', where),
                       where + '.indexed_files')
    readback = _integer(_field(doc, 'readback_files_including_index', where),
                        where + '.readback_files_including_index')
    _require(readback == indexed + 1,
             'archive readback length disagrees with index at ' + where)
    index_sha = _hex64(_field(doc, 'index_sha256', where),
                       where + '.index_sha256')
    manifest_sha = _hex64(_field(doc, 'manifest_sha256', where),
                          where + '.manifest_sha256')
    builder.add(
        'retained-archive-readback', 'record_origin',
        'independently_hashed_current_artifact',
        'retained_archive_readback', status,
        'current retained archive SHA-256 and length readback; '
        'not historical attestation',
        {'indexed_files': indexed, 'readback_files_including_index': readback,
         'index_sha256': index_sha, 'manifest_sha256': manifest_sha})


def _derive_origin_inspection(doc, builder, where):
    scope = _string(_field(doc, 'scope', where), where + '.scope')
    historical = _non_pass_status(
        _field(doc, 'historical_source_to_binary', where),
        where + '.historical_source_to_binary',
        'historical source-to-binary claim')
    builder.add(
        'historical-source-to-binary', 'temporal_scope', 'historical_evidence',
        'historical_source_to_binary', historical, scope)

    members = _list(_field(doc, 'members', where), where + '.members')
    sources = _list(_field(doc, 'sources', where), where + '.sources')
    _require(len(members) > 0 and len(members) == len(sources),
             'origin member/source counts disagree at ' + where)
    member_equal = 0
    for index, member in enumerate(members):
        item_where = where + '.members[' + str(index) + ']'
        member = _obj(member, item_where)
        if _boolean(_field(member, 'retained_object_equal', item_where),
                    item_where + '.retained_object_equal'):
            member_equal += 1
    source_equal = 0
    source_raw = 0
    for index, source in enumerate(sources):
        item_where = where + '.sources[' + str(index) + ']'
        source = _obj(source, item_where)
        _hex64(_field(source, 'current_sha256', item_where),
               item_where + '.current_sha256')
        if _boolean(_field(source, 'lf_normalized_equal', item_where),
                    item_where + '.lf_normalized_equal'):
            source_equal += 1
        if _boolean(_field(source, 'raw_equal', item_where),
                    item_where + '.raw_equal'):
            source_raw += 1
    status = 'PASS' if (member_equal == len(members) and
                        source_equal == len(sources)) else 'UNQUALIFIED'
    builder.add(
        'current-retained-member-observations', 'record_origin',
        'independently_hashed_current_artifact',
        'current_retained_member_observations', status, scope,
        {'members': len(members), 'retained_object_equal': member_equal,
         'sources': len(sources), 'lf_normalized_equal': source_equal,
         'raw_equal_sources': source_raw})


def _derive_toolchain_drift(doc, builder, where):
    scope = _string(_field(doc, 'scope', where), where + '.scope')
    status = _non_pass_status(_field(doc, 'status', where),
                              where + '.status',
                              'toolchain drift receipt')
    historical = _non_pass_status(
        _field(doc, 'historical_compiler_identity', where),
        where + '.historical_compiler_identity',
        'historical compiler identity')
    recorded = _string(_field(doc, 'recorded_version', where),
                       where + '.recorded_version')
    observed = _string(_field(doc, 'observed_version', where),
                       where + '.observed_version')
    equal = _boolean(_field(doc, 'version_equal', where),
                     where + '.version_equal')
    if status == 'TOOLCHAIN_VERSION_DRIFT' and equal:
        raise LedgerError('toolchain drift status disagrees with version_equal')
    builder.add(
        'historical-compiler-identity', 'temporal_scope', 'historical_evidence',
        'historical_compiler_identity', historical, scope)
    builder.add(
        'current-compiler-probe', 'temporal_scope', 'current_reproduction',
        'current_compiler_probe_vs_retained_version', status, scope,
        {'recorded_version': recorded, 'observed_version': observed,
         'version_equal': equal})


def _derive_path_normalization(doc, builder, where):
    scope = _string(_field(doc, 'scope', where), where + '.scope')
    unit_result = _status(
        _field(doc, 'provenance_unit_result', where),
        where + '.provenance_unit_result')
    controls = _integer(_field(doc, 'provenance_unit_controls', where),
                        where + '.provenance_unit_controls')
    recheck = _obj(_field(doc, 'retained_record_recheck', where),
                   where + '.retained_record_recheck')
    sub_statuses = {}
    for key in ('exact_library_inputs', 'expected_parent_components',
                'wrong_directory_same_basename_rejected'):
        sub_statuses[key] = _status(
            _field(recheck, key, where + '.retained_record_recheck'),
            where + '.retained_record_recheck.' + key)
    if _boolean(_field(recheck, 'private_paths_published',
                       where + '.retained_record_recheck'),
                where + '.retained_record_recheck.private_paths_published'):
        raise LedgerError('private paths must not be published at ' + where)
    recheck_status = ('PASS' if all(value in PASS_STATUSES
                                   for value in sub_statuses.values())
                      else 'UNQUALIFIED')
    builder.add(
        'local_working_tree_correction', 'temporal_scope',
        'current_reproduction', 'local_working_tree_correction',
        unit_result, scope,
        {'provenance_unit_controls': controls,
         'archive_indexed_files_verified':
             _integer(_field(recheck, 'archive_indexed_files_verified',
                             where + '.retained_record_recheck'),
                      where + '.retained_record_recheck.'
                      'archive_indexed_files_verified'),
         'retained_link_records': _integer(
             _field(recheck, 'retained_link_records',
                    where + '.retained_record_recheck'),
             where + '.retained_record_recheck.retained_link_records'),
         'private_paths_published': False})
    builder.add(
        'retained-record-path-recheck', 'record_origin',
        'independently_hashed_current_artifact',
        'retained_record_path_recheck', recheck_status, scope,
        {'controls': len(sub_statuses)})

    _limitation_line(doc, 'No new packet replay or historical execution',
                     where)
    builder.add(
        'no-new-packet-replay-or-attestation', 'temporal_scope',
        'historical_evidence', 'historical_execution_attestation',
        'NOT_ESTABLISHED', scope)
    _limitation_line(
        doc, 'Hosted Windows/macOS/Linux CI has not been rerun', where)
    builder.add(
        'hosted-ci-not-rerun', 'temporal_scope', 'current_reproduction',
        'hosted_ci_rerun', 'NOT_RUN', scope)

    ctest = _obj(_field(doc, 'ctest', where), where + '.ctest')
    passed = _integer(_field(ctest, 'passed', where + '.ctest'),
                      where + '.ctest.passed')
    failed = _integer(_field(ctest, 'failed', where + '.ctest'),
                      where + '.ctest.failed')
    skipped = _integer(_field(ctest, 'skipped', where + '.ctest'),
                       where + '.ctest.skipped')
    if failed > 0:
        status = 'FAIL'
    elif skipped > 0:
        status = 'UNQUALIFIED'
    elif passed > 0:
        status = 'PASS'
    else:
        raise LedgerError('empty ctest receipt at ' + where)
    builder.add(
        'ctest-execution-20261031', 'temporal_scope', 'current_reproduction',
        'ctest_execution_local_correction', status, scope,
        {'passed': passed, 'failed': failed, 'skipped': skipped,
         'platform': _string(_field(ctest, 'platform', where + '.ctest'),
                             where + '.ctest.platform')})


def _derive_validation(doc, builder, where):
    date = _string(_field(doc, 'date', where), where + '.date')
    _require(DATE.fullmatch(date) is not None,
             'invalid receipt date at ' + where)
    tests = _list(_field(doc, 'tests', where), where + '.tests')
    results = Counter()
    for index, test in enumerate(tests):
        item_where = where + '.tests[' + str(index) + ']'
        test = _obj(test, item_where)
        _string(_field(test, 'name', item_where), item_where + '.name')
        results[_status(_field(test, 'result', item_where),
                        item_where + '.result', TEST_RESULTS)] += 1
    passed = _integer(_field(doc, 'passed', where), where + '.passed')
    failed = _integer(_field(doc, 'failed', where), where + '.failed')
    skipped = _integer(_field(doc, 'skipped', where), where + '.skipped')
    _require(len(tests) == passed + failed + skipped,
             'test count disagrees with totals at ' + where)
    _require(results['PASS'] == passed and results['FAIL'] == failed and
             results['SKIPPED'] == skipped,
             'test result status disagrees with totals at ' + where)
    if failed > 0:
        status = 'FAIL'
    elif skipped > 0:
        status = 'UNQUALIFIED'
    elif passed > 0:
        status = 'PASS'
    else:
        raise LedgerError('empty test receipt at ' + where)
    configuration = _field(doc, 'configuration', where)
    if isinstance(configuration, str):
        scope = _string(configuration, where + '.configuration')
    else:
        configuration = _obj(configuration, where + '.configuration')
        for key, value in configuration.items():
            _boolean(value, where + '.configuration.' + str(key))
        _require(configuration.get('HYPERCINE_BUILD_TESTS') is True,
                 'test configuration is not a test configuration at ' + where)
        scope = ('quality-state-only Release; tests ON; '
                 'upstream/benchmarks/CUDA OFF')
    measurement = {'passed': passed, 'failed': failed, 'skipped': skipped}
    for key in ('registered', 'unit_controls', 'provenance_unit_controls',
                'provenance_contract_controls'):
        if key in doc:
            measurement[key] = _integer(_field(doc, key, where),
                                        where + '.' + key)
    if 'base_head' in doc:
        measurement['base_head'] = _string(
            _field(doc, 'base_head', where), where + '.base_head')
    builder.add(
        'ctest-execution-' + date.replace('-', ''), 'temporal_scope',
        'current_reproduction', 'ctest_execution', status, scope,
        measurement)

    if 'file_sha256' in doc:
        digests = _obj(_field(doc, 'file_sha256', where),
                       where + '.file_sha256')
        for name, value in digests.items():
            _hex64(value, where + '.file_sha256.' + str(name))
        builder.add(
            'recorded-working-tree-digests', 'record_origin',
            'retained_record_assertion', 'recorded_working_tree_file_digests',
            'ASSERTION_ONLY', scope, {'files': len(digests)})


def _derive_windows_corpus(doc, builder, where):
    scope = _string(_field(doc, 'scope', where), where + '.scope')
    comparison = _obj(_field(doc, 'comparison', where),
                      where + '.comparison')
    profiles = ('filmscan1', 'high', 'low', 'medium')
    _require(sorted(comparison) == sorted(profiles),
             'unexpected corpus comparison profiles at ' + where)
    indices = _obj(_field(doc, 'codec_equal_indices', where),
                   where + '.codec_equal_indices')
    _require(sorted(indices) == sorted(profiles),
             'unexpected codec equal index profiles at ' + where)
    for profile in profiles:
        item_where = where + '.comparison.' + profile
        entry = _obj(_field(comparison, profile, where + '.comparison'),
                     item_where)
        frames = _integer(_field(entry, 'frames', item_where),
                          item_where + '.frames')
        _require(frames > 0, 'invalid corpus frame count at ' + item_where)
        values = {}
        for key in ('input_equal', 'normalized_packet_equal',
                    'quant_scale_equal', 'raw_packet_equal', 'size_equal'):
            values[key] = _integer(_field(entry, key, item_where),
                                   item_where + '.' + key)
            _require(0 <= values[key] <= frames,
                     'impossible corpus count at ' + item_where + '.' + key)
        profile_indices = _list(
            _field(indices, profile, where + '.codec_equal_indices'),
            where + '.codec_equal_indices.' + profile)
        for index, value in enumerate(profile_indices):
            _integer(value, where + '.codec_equal_indices.' + profile +
                     '[' + str(index) + ']')
        _require(len(profile_indices) == values['normalized_packet_equal'],
                 'equal-index count disagrees at ' + item_where)
        status = ('PASS' if values['normalized_packet_equal'] == frames and
                  values['input_equal'] == frames and
                  values['quant_scale_equal'] == frames and
                  values['size_equal'] == frames else 'UNQUALIFIED')
        builder.add(
            'corpus-' + profile + '-normalized-packet-equality',
            'packet_semantics', 'encoded_packet_integrity_repeatability',
            'normalized_packet_equality_' + profile, status, scope,
            {'frames': frames,
             'normalized_packet_equal': values['normalized_packet_equal'],
             'raw_packet_equal': values['raw_packet_equal'],
             'input_equal': values['input_equal'],
             'quant_scale_equal': values['quant_scale_equal'],
             'size_equal': values['size_equal']})

    differences = _list(_field(doc, 'differences', where),
                        where + '.differences')
    frmr = _list(_field(doc, 'packet_frmr_records', where),
                 where + '.packet_frmr_records')
    _require(len(frmr) == 0,
             'FRMR records contradict the NOT_MEASURED limitation at ' +
             where)
    builder.add(
        'corpus-independent-bitstream-correctness', 'packet_semantics',
        'independent_bitstream_correctness',
        'independent_bitstream_correctness', 'UNQUALIFIED', scope,
        {'differences': len(differences), 'packet_frmr_records': len(frmr)})
    builder.add(
        'corpus-independent-pixel-expectation', 'pixel_semantics',
        'independently_validated_pixel_expectation',
        'independent_pixel_expectation', 'UNQUALIFIED', scope,
        {'pixel_capture_fields': 0})

    state_trace = _list(_field(doc, 'state_trace', where),
                        where + '.state_trace')
    _require(len(state_trace) > 0, 'empty state trace at ' + where)
    trace_profiles = set()
    for index, record in enumerate(state_trace):
        item_where = where + '.state_trace[' + str(index) + ']'
        record = _obj(record, item_where)
        trace_profiles.add(_string(_field(record, 'profile', item_where),
                                   item_where + '.profile'))
        _integer(_field(record, 'frame', item_where), item_where + '.frame')
    builder.add(
        'corpus-trace-derived-rate-state', 'state_evidence',
        'inferred_or_unobservable_state', 'trace_derived_rate_state',
        'INFERRED_FROM_TRACE', scope,
        {'records': len(state_trace), 'profiles': sorted(trace_profiles)})

    _limitation_status(
        doc, 'No FRMR in parsed metadata: actual playback framerate',
        'NOT_MEASURED', where)
    builder.add(
        'corpus-playback-framerate', 'state_evidence',
        'inferred_or_unobservable_state', 'playback_framerate',
        'NOT_MEASURED', scope)
    line = _limitation_line(
        doc, '30 fps bitrate below is a source-fallback scenario', where)
    _require('not measured cadence' in line,
             '30 fps corpus limitation lost not measured at ' + where)
    builder.add(
        'corpus-thirty-fps-cadence', 'state_evidence',
        'inferred_or_unobservable_state', 'thirty_fps_cadence',
        'NOT_MEASURED', scope)
    line = _limitation_line(
        doc, 'overbitrate/FSratelimiter/lastgopbitcount come from', where)
    _require('NOT packets' in line,
             'trace-derived state lost NOT packets at ' + where)
    builder.add(
        'corpus-rate-limiter-state', 'state_evidence',
        'inferred_or_unobservable_state', 'rate_limiter_state_from_trace',
        'INFERRED_FROM_TRACE', scope,
        {'state_trace_records': len(state_trace)})
    _limitation_line(
        doc, 'Trace/source consistency does not authenticate', where)
    builder.add(
        'corpus-historic-process-execution', 'temporal_scope',
        'historical_evidence', 'historic_process_execution', 'NOT_ESTABLISHED',
        scope)
    _limitation_line(
        doc, 'Input bytes/order are bound by manifests', where)
    builder.add(
        'corpus-manifest-input-binding', 'record_origin',
        'retained_record_assertion', 'input_bytes_and_order_manifest_binding',
        'ASSERTION_ONLY', scope)
    builder.add(
        'corpus-input-to-packet-causality', 'temporal_scope',
        'historical_evidence', 'input_to_packet_causality', 'NOT_MEASURED',
        scope)
    _limitation_line(
        doc, 'Windows static library and capture executables absent', where)
    builder.add(
        'corpus-windows-artifact-identity', 'record_origin',
        'retained_record_assertion',
        'windows_static_library_and_capture_executables', 'ASSERTION_ONLY',
        scope)
    _limitation_line(
        doc, 'Compiler, flags, link inputs, pristine source used by historic',
        where)
    builder.add(
        'corpus-historic-build-inputs', 'temporal_scope', 'historical_evidence',
        'historic_build_compiler_flags_inputs', 'UNPROVEN', scope)
    _limitation_line(
        doc, 'Original generator seed, build timestamps and capture host', where)
    builder.add(
        'corpus-original-generator-metadata', 'temporal_scope',
        'historical_evidence', 'original_generator_seed_timestamps_host',
        'UNPROVEN', scope)
    _limitation_line(
        doc, 'Linux executable reproduction claim and generator hash', where)
    builder.add(
        'corpus-linux-reproduction', 'temporal_scope', 'current_reproduction',
        'linux_executable_reproduction_and_generator_hash', 'NOT_MEASURED',
        scope)

    indexes = _obj(_field(doc, 'indexes', where), where + '.indexes')
    _require(len(indexes) > 0, 'empty corpus indexes at ' + where)
    files_ok = bytes_ok = 0
    for name, entry in indexes.items():
        item_where = where + '.indexes.' + str(name)
        entry = _obj(entry, item_where)
        files_ok += _integer(_field(entry, 'files_ok', item_where),
                             item_where + '.files_ok')
        bytes_ok += _integer(_field(entry, 'bytes_ok', item_where),
                             item_where + '.bytes_ok')
        _hex64(_field(entry, 'index_sha256', item_where),
               item_where + '.index_sha256')
    builder.add(
        'corpus-manifest-indexes', 'record_origin', 'retained_record_assertion',
        'corpus_manifest_indexes', 'ASSERTION_ONLY', scope,
        {'indexes': len(indexes), 'files_ok': files_ok,
         'bytes_ok': bytes_ok})

    verified = _obj(_field(doc, 'provenance_verified', where),
                    where + '.provenance_verified')
    _string(_field(verified, 'capture_source_semantics', where),
            where + '.provenance_verified.capture_source_semantics')
    frozen = _obj(_field(verified, 'frozen_source_sha256', where),
                  where + '.provenance_verified.frozen_source_sha256')
    for name, value in frozen.items():
        _hex64(value, where + '.provenance_verified.frozen_source_sha256.' +
                str(name))
    builder.add(
        'corpus-capture-source-semantics', 'temporal_scope',
        'historical_evidence', 'capture_source_semantics', 'UNPROVEN', scope,
        {'frozen_source_hashes': len(frozen)})

    validation = _obj(_field(doc, 'validation', where),
                      where + '.validation')
    registered = _integer(_field(validation, 'ctest_registered',
                                 where + '.validation'),
                          where + '.validation.ctest_registered')
    passed = _integer(_field(validation, 'ctest_passed',
                             where + '.validation'),
                      where + '.validation.ctest_passed')
    failed = _integer(_field(validation, 'ctest_failed',
                             where + '.validation'),
                      where + '.validation.ctest_failed')
    skipped = _integer(_field(validation, 'ctest_skipped',
                              where + '.validation'),
                       where + '.validation.ctest_skipped')
    _require(registered == passed + failed + skipped,
             'corpus ctest totals disagree at ' + where)
    skipped_names = _list(_field(validation, 'skipped', where + '.validation'),
                          where + '.validation.skipped')
    for index, name in enumerate(skipped_names):
        _string(name, where + '.validation.skipped[' + str(index) + ']')
        _require(SAFE_NAME.fullmatch(name) is not None,
                 'unsafe test name at ' + where + '.validation.skipped')
    _require(skipped == len(skipped_names),
             'corpus ctest skip list disagrees at ' + where)
    if failed > 0:
        ctest_status = 'FAIL'
    elif skipped > 0:
        ctest_status = 'UNQUALIFIED'
    elif passed > 0:
        ctest_status = 'PASS'
    else:
        raise LedgerError('empty corpus ctest receipt at ' + where)
    builder.add(
        'corpus-ctest-execution', 'temporal_scope', 'current_reproduction',
        'ctest_execution_corpus_receipt', ctest_status, scope,
        {'registered': registered, 'passed': passed, 'failed': failed,
         'skipped': skipped, 'platform': _string(
             _field(validation, 'platform', where + '.validation'),
             where + '.validation.platform'),
         'synthetic_controls': _integer(
             _field(validation, 'synthetic_controls', where + '.validation'),
             where + '.validation.synthetic_controls')})
    for index, name in enumerate(skipped_names):
        builder.add(
            'corpus-skipped-' + name, 'pixel_semantics',
            'independently_validated_pixel_expectation', name,
            'UNQUALIFIED', scope, {'skipped_tests': [name]})


DERIVERS = {
    'issue321-independent-replay-20261031.json': _derive_replay_receipt,
    'issue321-independent-validation-20261031.json': _derive_validation,
    'issue321-native-validation-20261030.json': _derive_validation,
    'issue321-origin-inspection-20261031.json': _derive_origin_inspection,
    'issue321-path-normalization-20261031.json': _derive_path_normalization,
    'issue321-retained-archive-20261030.json': _derive_retained_archive,
    'issue321-retained-provenance-20261030.json': _derive_replay_receipt,
    'issue321-retained-replay-20261102.json': _derive_replay_receipt,
    'issue321-toolchain-drift-20261102.json': _derive_toolchain_drift,
    'issue321-toolchain-validation-20261102.json': _derive_validation,
    'issue321-windows-corpus.json': _derive_windows_corpus,
}

RECEIPTS = frozenset(EXPECTED_RECEIPTS)
ROW_KEYS = frozenset({
    'id', 'source', 'source_sha256', 'separation', 'claim_class', 'subject',
    'status', 'scope', 'measurement',
})


def _canonical_lf(data):
    # The committed receipts are LF; a CRLF checkout must hash identically.
    return data.replace(b'\r\n', b'\n')


def _read_receipt(evidence, name):
    path = evidence / name
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        raise LedgerError('missing evidence receipt: ' + name) from None
    if not stat.S_ISREG(mode):
        raise LedgerError('evidence receipt is not a regular file: ' + name)
    try:
        with path.open('rb') as stream:
            data = stream.read(MAX_RECEIPT_BYTES + 1)
    except OSError:
        raise LedgerError('unreadable evidence receipt: ' + name) from None
    if len(data) > MAX_RECEIPT_BYTES:
        raise LedgerError('evidence receipt exceeds size budget: ' + name)
    data = _canonical_lf(data)
    try:
        doc = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise LedgerError('invalid receipt JSON: ' + name) from None
    if not isinstance(doc, dict):
        raise LedgerError('receipt is not a JSON object: ' + name)
    return doc, hashlib.sha256(data).hexdigest()


def _source_label(evidence, name):
    root = Path(__file__).resolve().parents[1]
    try:
        relative = (evidence.resolve() / name).relative_to(root)
        label = relative.as_posix()
    except (OSError, ValueError):
        label = posixpath.join(evidence.name, name)
    _require(PRIVATE_PATH.search(label) is None and not label.startswith('/'),
             'unsafe source label for ' + name)
    return label


def validate_row(row, where):
    row = _obj(row, where)
    _require(set(row) == ROW_KEYS, 'row schema mismatch at ' + where)
    _string(row['id'], where + '.id')
    source = _string(row['source'], where + '.source')
    _require(posixpath.basename(source) in RECEIPTS,
             'row source is not a known receipt at ' + where)
    _hex64(row['source_sha256'], where + '.source_sha256')
    separation = _string(row['separation'], where + '.separation')
    _require(separation in SEPARATIONS,
             'unknown separation at ' + where)
    claim_class = _string(row['claim_class'], where + '.claim_class')
    _require(claim_class in SEPARATIONS[separation],
             'claim class does not belong to separation at ' + where)
    status = _status(row['status'], where + '.status')
    if claim_class in NO_PASS_CLAIMS and status in PASS_STATUSES:
        raise LedgerError('cannot promote ' + claim_class + ' to ' + status +
                          ' at ' + where)
    _string(row['subject'], where + '.subject')
    _string(row['scope'], where + '.scope')
    _obj(row['measurement'], where + '.measurement')
    return row


def validate_ledger(ledger):
    ledger = _obj(ledger, 'ledger')
    _require(ledger.get('schema') == SCHEMA, 'ledger schema mismatch')
    _require(ledger.get('generator') == GENERATOR, 'ledger generator mismatch')
    _require(ledger.get('hash_identity_invariant') == HASH_IDENTITY_INVARIANT,
             'ledger hash identity invariant mismatch')
    _require(ledger.get('status_invariant') == STATUS_INVARIANT,
             'ledger status invariant mismatch')
    _require(ledger.get('evidence_files') == len(EXPECTED_RECEIPTS),
             'ledger evidence file count mismatch')
    rows = _list(ledger.get('rows'), 'ledger.rows')
    _require(len(rows) > 0, 'empty ledger rows')
    seen = set()
    for index, row in enumerate(rows):
        row = validate_row(row, 'ledger.rows[' + str(index) + ']')
        _require(row['id'] not in seen, 'duplicate row id ' + row['id'])
        seen.add(row['id'])
    _require(seen == {row['id'] for row in rows},
             'duplicate row ids are not admissible')
    return ledger


def build_ledger(evidence):
    evidence = Path(evidence)
    if not evidence.is_dir():
        raise LedgerError('evidence directory is missing')
    rows = []
    for name in EXPECTED_RECEIPTS:
        doc, sha = _read_receipt(evidence, name)
        builder = _Builder(_source_label(evidence, name), sha)
        DERIVERS[name](doc, builder, name)
        tag = name[len('issue321-'):-len('.json')]
        for row in builder.rows:
            row['id'] = tag + '.' + row['id']
        rows.extend(builder.rows)
    rows.sort(key=lambda row: (row['source'], row['id']))
    ledger = {
        'schema': SCHEMA,
        'generator': GENERATOR,
        'hash_identity_invariant': HASH_IDENTITY_INVARIANT,
        'status_invariant': STATUS_INVARIANT,
        'separations': {key: sorted(value)
                        for key, value in sorted(SEPARATIONS.items())},
        'evidence_files': len(EXPECTED_RECEIPTS),
        'rows': rows,
    }
    validate_ledger(ledger)
    return ledger


def render_ledger(ledger):
    validate_ledger(ledger)
    text = json.dumps(ledger, indent=2, sort_keys=True, ensure_ascii=True) + '\n'
    if PRIVATE_PATH.search(text) is not None:
        raise LedgerError('private path pattern in ledger output')
    return text.encode('ascii')


def _check_ledger(evidence, output):
    try:
        mode = os.lstat(output).st_mode
    except OSError:
        raise LedgerError('ledger output is missing') from None
    if not stat.S_ISREG(mode):
        raise LedgerError('ledger output is not a regular file')
    try:
        with Path(output).open('rb') as stream:
            existing_bytes = stream.read(MAX_LEDGER_BYTES + 1)
    except OSError:
        raise LedgerError('unreadable ledger output') from None
    if len(existing_bytes) > MAX_LEDGER_BYTES:
        raise LedgerError('ledger output exceeds size budget')
    try:
        existing = json.loads(existing_bytes.decode('ascii'))
    except (UnicodeDecodeError, ValueError):
        raise LedgerError('ledger output is not valid JSON') from None
    existing = validate_ledger(existing)
    for index, row in enumerate(existing['rows']):
        name = posixpath.basename(row['source'])
        _, actual_sha = _read_receipt(Path(evidence), name)
        if actual_sha != row['source_sha256']:
            raise LedgerError('source SHA-256 mismatch: ' + name)
    expected = build_ledger(evidence)
    expected_bytes = render_ledger(expected)
    if _canonical_lf(existing_bytes) != expected_bytes:
        raise LedgerError('ledger output is not byte-identical to derived rows')


def _write_output(output, payload):
    output = Path(output)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('wb') as stream:
            stream.write(payload)
    except OSError:
        raise LedgerError('unable to write ledger output') from None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Derive the bounded corpus-free #321 qualification ledger.')
    parser.add_argument('--evidence', default='docs/evidence',
                        help='directory containing the eleven committed receipts')
    parser.add_argument('--output', required=True,
                        help='ledger JSON file to write or check')
    parser.add_argument('--check', action='store_true',
                        help='verify an existing output against the receipts')
    args = parser.parse_args(argv)
    try:
        if args.check:
            _check_ledger(args.evidence, args.output)
        else:
            _write_output(args.output, render_ledger(build_ledger(args.evidence)))
    except LedgerError as error:
        sys.stderr.write('issue321-ledger: ' + str(error) + '\n')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
