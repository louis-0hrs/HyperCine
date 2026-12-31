#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Build and gate the RGBA4444 p12 reference-model artifact (issue #18 S4).

This is a reference-model record, not a decoder, an encoder or an alpha image
path. It measures one deterministic synthetic four-plane RGBA_4444 p12 fixture
with `rgb444_band_contract.measure_packet` and pins the result in
docs/validation/rgba4444-p12/report.json.

No original RGBA4444 p12 packet exists in the frozen tree (issue #36), so
nothing here is a measurement of original SDK output. The report says so in
`status`, `profiles` and `not_claimed`: alpha plane name and ownership, alpha
prescale, alpha semantics, quality profiles, pixel parity and production
acceptance all stay unclaimed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rgb444_band_contract as contract
from test_rgb444_probe import build_sample

ROOT = Path(__file__).resolve().parents[2]
REPORT_PATH = ROOT / 'docs' / 'validation' / 'rgba4444-p12' / 'report.json'
SCHEMA = 'hypercine.rgba4444.p12_reference.v1'
STATUS = 'SYNTHETIC_ONLY'

FIXTURE_CHANNELS = 4
FIXTURE_ENCODED_FORMAT = contract.ENCODED_FORMAT_RGBA_4444
FIXTURE_LEVELS = 3
FIXTURE_WIDTH = 1920
FIXTURE_HEIGHT = 1080
FIXTURE_PRECISION = 12
FIXTURE_PRESCALE_TABLE = None

REGENERATE_COMMAND = ('python -I tests/reference_formats/rgba4444_reference.py '
                      '--json docs/validation/rgba4444-p12/report.json')
CHECK_COMMAND = ('python -I tests/reference_formats/rgba4444_reference.py '
                 '--check docs/validation/rgba4444-p12/report.json')

NOT_CLAIMED = [
    'alpha plane name, ownership or stream position beyond index 3 '
    '(reported as plane null, plane_name_status unresolved, not labelled A)',
    'alpha prescale sequence; the RGB p12 spatial table is not copied onto the '
    'fourth plane',
    'alpha semantics (premultiplied versus straight) and any alpha pixel value',
    'entropy decode, inverse transform and transform/prescale arithmetic',
    'no original GoPro RGBA4444 p12 packet is measured; the fixture is '
    'synthetic (#36)',
    'no quality profile table is measured; profiles are NOT_MEASURED',
    'pixel parity, PSNR and alpha preservation against any decoder are not '
    'claimed',
    'production decoder or encoder acceptance; RGBA4444 stays rejected by '
    'production',
]

# Each requirement must stay excluded by name. Removing or rewording an entry
# past these needles turns the report gate red.
REQUIRED_NOT_CLAIMED = {
    'alpha semantics': 'alpha semantics',
    'pixel parity': 'pixel parity',
    'production acceptance': 'production decoder or encoder acceptance',
    'original packet': 'no original GoPro RGBA4444 p12 packet',
}

FINDINGS = {
    'band_total': '4 planes x (1 lowpass + 9 highpass) = 40 bands per synthetic frame',
    'family': 'RGBA_4444 requires the tag-4 header and four declared channels; '
              'the tag-4/three-channel decoder downgrade is an identity rule and '
              'is not applied by this measurement',
    'fourth_plane': 'index 3 is reported as plane null with plane_name_status '
                    'unresolved; it is not labelled A',
    'geometry': 'every plane is full-resolution 4:4:4 at 1920x1080: lowpass '
                '240x135; highpass level 1 960x540, level 2 480x270, level 3 240x135',
    'prescale': 'the synthetic fixture declares no tag 83; absence is reported as '
                'prescale_status absent and is neither p10 nor an alpha prescale claim',
    'profiles': 'no original RGBA4444 p12 packet exists in the frozen tree (#36); '
                'no profile table is measured',
    'payloads': 'payload SHA-256 digests come from the deterministic synthetic '
                'fixture, not from original SDK output',
}

EXPECTED_KEYS = {
    'schema', 'issue', 'slice', 'status', 'scope', 'regenerate', 'check',
    'fixture', 'not_claimed', 'findings', 'profiles', 'measurement',
}


class ReferenceReportError(ValueError):
    pass


def build_reference_fixture(**overrides):
    """Return the deterministic synthetic four-plane RGBA_4444 p12 sample."""
    options = dict(channels=FIXTURE_CHANNELS,
                   encoded_format=FIXTURE_ENCODED_FORMAT,
                   wavelets=FIXTURE_LEVELS,
                   width=FIXTURE_WIDTH,
                   height=FIXTURE_HEIGHT,
                   precision=FIXTURE_PRECISION,
                   num_frames=1)
    options.update(overrides)
    return build_sample(**options)


def canonical_text(value):
    return json.dumps(value, indent=2, sort_keys=True) + '\n'


def measure_fixture_bytes(data):
    return {
        'packet_bytes': len(data),
        'packet_sha256': hashlib.sha256(data).hexdigest(),
        'packet': contract.measure_packet(data),
    }


def build_report():
    data = build_reference_fixture()
    report = {
        'schema': SCHEMA,
        'issue': 18,
        'slice': 'S4',
        'status': STATUS,
        'scope': 'declared structure and band contract of a deterministic '
                 'synthetic four-plane RGBA_4444 p12 fixture; no original packet, '
                 'alpha semantics, pixel or production claim',
        'regenerate': REGENERATE_COMMAND,
        'check': CHECK_COMMAND,
        'fixture': {
            'kind': 'synthetic',
            'builder': 'tests/reference_formats/rgba4444_reference.py:'
                       'build_reference_fixture',
            'channels': FIXTURE_CHANNELS,
            'encoded_format': FIXTURE_ENCODED_FORMAT,
            'width': FIXTURE_WIDTH,
            'height': FIXTURE_HEIGHT,
            'precision': FIXTURE_PRECISION,
            'num_wavelets': FIXTURE_LEVELS,
            'prescale_table': FIXTURE_PRESCALE_TABLE,
        },
        'not_claimed': NOT_CLAIMED,
        'findings': FINDINGS,
        'profiles': {
            'status': 'NOT_MEASURED',
            'reason': 'no original RGBA4444 p12 packet exists in the frozen tree (#36)',
        },
        'measurement': measure_fixture_bytes(data),
    }
    validate_report(report)
    return report


def _require(condition, message):
    if not condition:
        raise ReferenceReportError(message)


def validate_report(report):
    """Fail closed unless the report keeps every synthetic-only boundary."""
    _require(isinstance(report, dict), 'report must be a JSON object')
    _require(set(report) == EXPECTED_KEYS,
             'report keys drifted: %s' % sorted(set(report) ^ EXPECTED_KEYS))
    _require(report['schema'] == SCHEMA, 'schema drifted')
    _require(report['issue'] == 18 and report['slice'] == 'S4',
             'issue/slice drifted')
    _require(report['status'] == STATUS, 'status must stay SYNTHETIC_ONLY')

    not_claimed = report['not_claimed']
    _require(isinstance(not_claimed, list)
             and all(isinstance(entry, str) and entry for entry in not_claimed),
             'not_claimed must be a list of non-empty strings')
    _require(len(set(not_claimed)) == len(not_claimed),
             'not_claimed contains duplicates')
    lowered = [entry.lower() for entry in not_claimed]
    for requirement, needle in REQUIRED_NOT_CLAIMED.items():
        _require(any(needle.lower() in entry for entry in lowered),
                 'not_claimed is missing the %s exclusion' % requirement)

    findings = report['findings']
    _require(isinstance(findings, dict), 'findings must be an object')
    for key in ('band_total', 'family', 'fourth_plane', 'geometry', 'prescale',
                'profiles', 'payloads'):
        _require(isinstance(findings.get(key), str) and findings[key],
                 'findings is missing %s' % key)
    profiles = report['profiles']
    _require(isinstance(profiles, dict)
             and profiles.get('status') == 'NOT_MEASURED',
             'profiles must stay NOT_MEASURED')
    _require('original' in str(profiles.get('reason', '')).lower(),
             'profiles reason must name the missing original packet')

    fixture = report['fixture']
    _require(isinstance(fixture, dict) and fixture.get('kind') == 'synthetic',
             'fixture kind must be synthetic')
    measurement = report['measurement']
    _require(isinstance(measurement, dict), 'measurement must be an object')
    _require(set(measurement) == {'packet_bytes', 'packet_sha256', 'packet'},
             'measurement keys drifted')
    packet = measurement['packet']
    _require(isinstance(packet, dict), 'measurement.packet must be an object')
    _require(packet.get('family') == contract.FAMILY_RGBA_4444,
             'fixture must measure as RGBA_4444')
    _require(packet.get('encoded_format') == contract.ENCODED_FORMAT_RGBA_4444,
             'fixture encoded_format must be RGBA_4444')
    _require(packet.get('num_channels') == 4 and packet.get('index_channels') == 4,
             'fixture must declare four channels')
    _require(packet.get('precision') == FIXTURE_PRECISION,
             'fixture precision drifted')
    _require(packet.get('num_wavelets') == FIXTURE_LEVELS
             and packet.get('num_subbands') == 10,
             'fixture subband layout drifted')
    channels = packet.get('channels')
    _require(isinstance(channels, list) and len(channels) == 4,
             'fixture must measure four channel groups')
    _require(packet.get('measured_band_total') == 40
             and packet.get('declared_band_total') == 40,
             'fixture must declare and measure 40 bands')
    _require([c.get('plane') for c in channels] == ['G', 'R', 'B', None],
             'only planes G/R/B are source-derived; index 3 must stay null')
    _require([c.get('plane_name_status') for c in channels]
             == ['source-derived', 'source-derived', 'source-derived',
                 'unresolved'],
             'index 3 plane name must stay unresolved')
    _require(all(len(c.get('bands', [])) == 9 for c in channels),
             'every channel must carry nine highpass bands')
    _require(packet.get('prescale_table') is None
             and packet.get('prescale_levels') is None
             and packet.get('prescale_status') == 'absent',
             'synthetic fixture must declare no prescale table')
    lowpass = {(c['lowpass']['width'], c['lowpass']['height']) for c in channels}
    _require(lowpass == {(240, 135)},
             'every plane must keep the full-resolution 240x135 lowpass')
    levels = {}
    for channel in channels:
        for band in channel['bands']:
            levels.setdefault(band['level'], set()).add(
                (band['width'], band['height']))
    _require(levels == {1: {(960, 540)}, 2: {(480, 270)}, 3: {(240, 135)}},
             'highpass geometry must stay full-resolution 4:4:4')

    data = build_reference_fixture()
    _require(measurement['packet_bytes'] == len(data),
             'measurement packet_bytes does not match the fixture')
    _require(measurement['packet_sha256'] == hashlib.sha256(data).hexdigest(),
             'measurement packet_sha256 does not match the fixture')
    _require(measurement['packet'] == contract.measure_packet(data),
             'measurement packet does not match a fresh fixture measurement')
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', type=Path,
                        help='write the regenerated reference report here')
    output.add_argument('--check', type=Path,
                        help='fail unless this file equals the regenerated report')
    args = parser.parse_args(argv)
    try:
        report = build_report()
    except (ReferenceReportError, contract.ContractError) as error:
        print('FAIL RGBA4444 reference report: %s' % error, file=sys.stderr)
        return 1
    text = canonical_text(report)
    if args.json:
        args.json.write_text(text, encoding='utf-8')
        print('WROTE %s' % args.json)
        return 0
    if args.check:
        try:
            existing = args.check.read_text(encoding='utf-8')
        except OSError as error:
            print('FAIL RGBA4444 reference report: %s' % error, file=sys.stderr)
            return 1
        if existing != text:
            print('FAIL RGBA4444 reference report: %s differs from the '
                  'regenerated report' % args.check, file=sys.stderr)
            return 1
        print('PASS RGBA4444 reference report: %s matches the synthetic '
              'fixture' % args.check)
        return 0
    packet = report['measurement']['packet']
    print('RGBA4444 p12 reference report: family=%s channels=%d bands=%d '
          'fourth_plane=%s prescale=%s' % (
              packet['family'], packet['num_channels'],
              packet['measured_band_total'],
              packet['channels'][3]['plane_name_status'],
              packet['prescale_status']))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
