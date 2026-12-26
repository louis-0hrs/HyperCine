# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Guards for the host-scoped FFmpeg 9.0.2 Windows compatibility record.

The committed `tests/compatibility/matrix.json` is the Linux FFmpeg 7.1.5
measurement. `tests/compatibility/matrix-windows-ffmpeg-9.0.2.json` records the
same comparisons made with a different decoder build on a different host; this
suite re-verifies that record against the committed fixtures and against the
Linux record, so an edited verdict, an unbound executable or a silently
diverging cross-host number cannot survive.

Synthetic committed fixtures only: no decoder, no network and no media is
written. The measurement itself is historical; nothing here re-runs FFmpeg.
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import compat_qualification as cq  # noqa: E402

WINDOWS_RECORD = (ROOT / 'tests/compatibility/'
                  'matrix-windows-ffmpeg-9.0.2.json')
LINUX_RECORD = ROOT / 'tests/compatibility/matrix.json'
FIXTURES = ROOT / 'tests/fixtures'
FFMPEG_VERSION = 'ffmpeg version 9.0.2-essentials_build-www.gyan.dev'
ABSENT = re.compile(r'^[A-Za-z]:|\\|(?<![A-Za-z0-9])/(?:home|Users)/')


def check(condition, message='assertion failed'):
    """Explicit check: stays active under `python3 -O`, unlike a bare assert."""
    if not condition:
        raise AssertionError(message)


def expect_error(function, needle):
    try:
        function()
    except ValueError as error:
        check(needle in str(error), (needle, str(error)))
        return
    raise AssertionError('expected refusal containing: ' + needle)


def load(path=WINDOWS_RECORD):
    return json.loads(path.read_text(encoding='utf-8'))


def strings(payload):
    if isinstance(payload, str):
        yield payload
    elif isinstance(payload, dict):
        for key, value in payload.items():
            yield from strings(key)
            yield from strings(value)
    elif isinstance(payload, list):
        for value in payload:
            yield from strings(value)
    elif payload is not None:
        yield repr(payload)


def measured(matrix):
    """Map every comparison to its verdict and metrics; both sides must agree."""
    return {(row['id'], item['basis'], item['against']['artifact']):
            (item['verdict'], item['metrics'])
            for row in matrix['rows'] for item in row['comparisons']}


def local_comparisons(matrix):
    return [(row['id'], item) for row in matrix['rows']
            for item in row['comparisons'] if item['basis'] == 'local_decoder']


def cross_host_differences(windows, linux):
    """Name every comparison whose two independent measurements disagree."""
    left, right = measured(windows), measured(linux)
    differences = set(left) ^ set(right)
    differences |= {key for key in set(left) & set(right)
                    if left[key] != right[key]}
    return sorted(differences)


def test_recorded_output_names_the_file_not_the_host():
    check(cq.recorded_output(None) == '')
    check(cq.recorded_output('tests/compatibility/x.json') ==
          'tests/compatibility/x.json')
    check(cq.recorded_output(ROOT / 'tests/compatibility/x.json') == 'x.json')
    check(cq.recorded_output(ROOT / 'x.json') == 'x.json')


def test_generated_command_records_its_own_output():
    artifacts, payloads = cq.inventory(FIXTURES)
    matrix = cq.build_matrix(artifacts, payloads, {'absent': None},
                             'tests/compatibility/record.json')
    check(matrix['measurement_context']['command'] ==
          'tools/compat_qualification.py --ffmpeg FFMPEG --ffprobe FFPROBE '
          '--out tests/compatibility/record.json')
    stdout_only = cq.build_matrix(artifacts, payloads, {'absent': None})
    check('--out' not in stdout_only['measurement_context']['command'])


def test_committed_record_reverifies_against_the_fixtures():
    record = load()
    verification = cq.validate_matrix(record, FIXTURES)
    check(verification['schema'] == 'hypercine.compat-verification/1')
    rows = verification['verification']['rows']
    check([row['historical_status'] for row in rows] ==
          [row['status'] for row in record['rows']])
    check([row['replay_status'] for row in rows] ==
          ['PARTIAL', 'PARTIAL', 'PARTIAL', 'PARTIAL',
           'NOT_REPLAY_QUALIFIED', 'NOT_REPLAY_QUALIFIED'])
    check(rows[0]['replay_qualification'] == 'QUALIFIED_IDENTITY')


def test_record_names_its_own_file_and_host():
    record = load()
    context = record['measurement_context']
    check(set(context) == {'host', 'command'})
    check(context['host'].startswith('Windows-11-'), context['host'])
    check(context['command'].endswith(
        '--out tests/compatibility/matrix-windows-ffmpeg-9.0.2.json'),
        context['command'])


def test_every_local_comparison_binds_the_executable():
    pairs = local_comparisons(load())
    check(len(pairs) == 11, len(pairs))
    for row_id, item in pairs:
        decoder = item['decoder']
        check(decoder['id'] == 'ffmpeg-cfhd', row_id)
        check(decoder['version'] == FFMPEG_VERSION, decoder['version'])
        check(re.fullmatch(r'[0-9a-f]{64}', decoder['binary_sha256'] or ''),
              row_id)
    check(len({item['decoder']['binary_sha256'] for _, item in pairs}) == 1)


def test_only_the_flat_row_claims_identity():
    record = load()
    check({row['id']: row['status'] for row in record['rows']} == {
        'hypercine-packet-flat': 'QUALIFIED_IDENTITY',
        'hypercine-packet-canonical': 'MEASURED_DIFFERENCE',
        'hypercine-packet-gradient': 'MEASURED_DIFFERENCE',
        'legacy-gopro-packet-control': 'MEASURED_DIFFERENCE',
        'legacy-gopro-packet-ffmpeg-control': 'MEASURED_DIFFERENCE',
        'hypercine-metal-filmscan3-packets': 'NOT_OBSERVABLE'})
    for row in record['rows']:
        for item in row['comparisons']:
            if item['verdict'] == 'IDENTICAL':
                check(item['metrics']['mismatches'] == 0)
                check(item['metrics']['max_error'] == 0)
            else:
                check(item['metrics']['mismatches'] > 0)
                check(item['metrics']['max_error'] > 0)


def test_cross_host_measurements_agree():
    differences = cross_host_differences(load(), load(LINUX_RECORD))
    check(differences == [], differences)


def test_typed_status_contradicting_comparisons_is_refused():
    record = load()
    row = next(row for row in record['rows']
               if row['id'] == 'hypercine-packet-flat')
    row['status'] = 'MEASURED_DIFFERENCE'
    expect_error(lambda: cq.validate_matrix(record, FIXTURES),
                 'row status contradicts its comparisons')


def test_dropped_local_comparison_is_caught_by_the_cross_host_pairs():
    record = load()
    row = next(row for row in record['rows']
               if row['id'] == 'hypercine-packet-canonical')
    dropped = [item['against']['artifact'] for item in row['comparisons']
               if item['basis'] == 'local_decoder']
    row['comparisons'] = [item for item in row['comparisons']
                          if item['basis'] != 'local_decoder']
    differences = cross_host_differences(record, load(LINUX_RECORD))
    check(len(differences) == len(dropped), differences)


def test_unbound_local_decoder_is_refused():
    record = load()
    local_comparisons(record)[0][1]['decoder']['binary_sha256'] = None
    expect_error(lambda: cq.validate_matrix(record, FIXTURES),
                 'local measurement without a bound decoder executable')


def test_identity_claim_with_measured_error_is_refused():
    record = load()
    local_comparisons(record)[4][1]['verdict'] = 'IDENTICAL'
    expect_error(lambda: cq.validate_matrix(record, FIXTURES),
                 'IDENTICAL verdict contradicts the measured error')


def test_edited_local_metric_is_caught_by_the_cross_host_pairs():
    record = load()
    item = local_comparisons(record)[0][1]
    item['metrics']['mismatches'] += 1
    differences = cross_host_differences(record, load(LINUX_RECORD))
    check(len(differences) == 1, differences)
    check(differences[0][1] == 'local_decoder', differences)


def test_edited_linux_metric_is_caught_by_the_cross_host_pairs():
    reference = load(LINUX_RECORD)
    item = local_comparisons(reference)[0][1]
    item['metrics']['max_error'] += 1
    check(len(cross_host_differences(load(), reference)) == 1)


def test_committed_record_carries_no_host_path():
    record = load()
    allowed = {FFMPEG_VERSION, record['measurement_context']['host']}
    for value in strings(record):
        check(ABSENT.search(value) is None, 'host path in committed evidence')
        if value.startswith(('ffmpeg version', 'Windows-')):
            check(value in allowed, 'unexpected version or host token')


def test_frozen_fields_may_not_drift():
    record = load()
    check(record['schema'] == 'hypercine.compat-matrix/1')
    check(record['generated_by'] == 'tools/compat_qualification.py')
    check(record['admitted_scope'] == cq.ADMITTED_SCOPE)
    check([item['feature'] for item in record['backlog']] ==
          [item['feature'] for item in cq.backlog_rows()])
    check(all('status' not in item for item in record['backlog']))


def main():
    tests = [value for name, value in sorted(globals().items())
             if name.startswith('test_') and callable(value)]
    for test in tests:
        test()
        print('PASS ' + test.__name__)
    print('%d/%d compatibility record guards passed' % (len(tests), len(tests)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
