#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Hash-bind three original F1 RGBA_4444 packets (issues #18 and #36).

The packets stay outside git. This module pins sizes, SHA-256 and the
structural metadata those three FilmScan1 RG64 128x128 samples actually
carry: alpha_zero, alpha_full and alpha_ramp. It does not copy corpus bytes,
does not name plane 3, and does not turn the sample-level prescale word into
an alpha-prescale contract.

Stage geometry and the header prescale word are checked separately. Geometry
is qualified only for these three samples. Tag 83 is recorded and left
`unqualified`. Alpha semantics stop at what these three patterns show.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rgb444_band_contract as contract
import rgb444_probe

ROOT = Path(__file__).resolve().parents[2]
PIN_PATH = ROOT / 'tests' / 'reference_formats' / 'rgba4444_f1_alpha_pins.json'
SCHEMA = 'hypercine.rgba4444.f1_alpha_binding.v1'
PATTERNS = ('alpha_zero', 'alpha_full', 'alpha_ramp')
ARTIFACTS = ('source.bin', 'sdk.cfhd', 'sdk.normalized.cfhd', 'decoded.bin')
TOP_KEYS = {
    'alpha', 'band_ids', 'controls', 'corpus', 'issue', 'not_claimed',
    'prescale', 'samples', 'schema', 'scope', 'slice', 'stage', 'status',
}
PACKET_KEYS = {
    'channel3_lh_payload_bytes', 'channel_payload_sha256', 'declared_band_total',
    'encoded_format', 'family', 'highpass_quantization', 'highpass_scale',
    'index_channels', 'index_sizes', 'input_format_raw', 'level_geometry',
    'lowpass_geometry', 'lowpass_quantization', 'measured_band_total',
    'num_channels', 'num_subbands', 'num_wavelets', 'planes', 'precision',
    'prescale_levels', 'prescale_status', 'prescale_table', 'quality_h_raw',
    'quality_l', 'transform_type',
}
DIFFERENCE_KEYS = (
    'alpha_full_vs_alpha_ramp',
    'alpha_zero_vs_alpha_full',
    'alpha_zero_vs_alpha_ramp',
)
NOT_CLAIMED_NEEDLES = (
    'not labelled a',
    'alpha prescale is not qualified',
    'straight versus premultiplied',
    'no alpha pixel oracle',
    'not a native pixel oracle',
    'other qualities',
    'f2',
    'raw',
    'production decoder or encoder acceptance',
)
FORBIDDEN_TEXT = ('/home/', '/Users/', 'nas-', 'Openclaw', '192.168.')


class BindingError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise BindingError(message)


def load_pin(path=None):
    pin_path = PIN_PATH if path is None else Path(path)
    return json.loads(pin_path.read_text(encoding='utf-8'))


def canonical_text(value):
    return json.dumps(value, indent=2, sort_keys=True) + '\n'


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _relative_artifact(root, record):
    relative = PurePosixPath(record['path'])
    if (relative.is_absolute() or '..' in relative.parts
            or '\\' in record['path'] or ':' in record['path']):
        raise BindingError('invalid relative artifact path')
    path = root.joinpath(*relative.parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise BindingError('artifact escapes the format-f1 root')
    return path


def _payload_matrix(packet):
    matrix = []
    for channel in packet['channels']:
        row = [channel['lowpass']['payload_sha256']]
        row.extend(band['payload_sha256'] for band in channel['bands'])
        matrix.append(row)
    return matrix


def _difference_ids(band_ids, left, right):
    found = []
    for channel in range(4):
        for index, band_id in enumerate(band_ids):
            if left[channel][index] != right[channel][index]:
                found.append('c%d:%s' % (channel, band_id))
    return found


def validate_pin(pin):
    """Fail closed unless the committed binding stays inside these three samples."""
    _require(isinstance(pin, dict), 'pin must be a JSON object')
    _require(set(pin) == TOP_KEYS, 'pin keys drifted: %s' % sorted(set(pin) ^ TOP_KEYS))
    _require(pin['schema'] == SCHEMA, 'schema drifted')
    _require(pin['issue'] == [18, 36], 'issue list drifted')
    _require(pin['slice'] == 'F1-hash-binding', 'slice drifted')
    _require(pin['status'] == 'THREE_SAMPLE_HASH_BINDING', 'status drifted')
    _require(isinstance(pin['scope'], str) and 'No corpus bytes' in pin['scope'],
             'scope must keep the no-corpus-bytes limit')

    text = canonical_text(pin)
    for needle in FORBIDDEN_TEXT:
        _require(needle not in text, 'pin contains a private location marker')
    _require('\\' not in text, 'pin contains a backslash path')

    corpus = pin['corpus']
    _require(corpus.get('paths_relative_to') == 'format-f1',
             'corpus paths must stay relative to format-f1')
    for key in ('manifest', 'transfer_list'):
        record = corpus[key]
        _require(isinstance(record.get('sha256'), str)
                 and len(record['sha256']) == 64
                 and all(ch in '0123456789abcdef' for ch in record['sha256']),
                 '%s sha256 is not a lowercase digest' % key)
        _require(isinstance(record.get('byte_length'), int) and record['byte_length'] > 0,
                 '%s byte_length drifted' % key)
        _require(record['path'].startswith('128/') and '..' not in record['path'],
                 '%s path is not a relative format-f1 path' % key)

    band_ids = pin['band_ids']
    _require(band_ids == ['low', '3:LH', '3:HL', '3:HH', '2:LH', '2:HL', '2:HH',
                          '1:LH', '1:HL', '1:HH'],
             'band id order drifted')

    samples = pin['samples']
    _require(isinstance(samples, list) and len(samples) == 3, 'exactly three samples')
    _require([sample['pattern'] for sample in samples] == list(PATTERNS),
             'sample order must stay alpha_zero, alpha_full, alpha_ramp')
    by_pattern = {}
    for sample in samples:
        _require(sample['quality'] == 'filmscan1', 'only FilmScan1 is bound')
        _require(sample['width'] == 128 and sample['height'] == 128,
                 'only 128x128 is bound')
        packet = sample['packet']
        _require(set(packet) == PACKET_KEYS,
                 'packet keys drifted: %s' % sorted(set(packet) ^ PACKET_KEYS))
        _require(packet['family'] == contract.FAMILY_RGBA_4444
                 and packet['encoded_format'] == contract.ENCODED_FORMAT_RGBA_4444,
                 'family must stay RGBA_4444')
        _require(packet['precision'] == 12, 'precision must stay p12')
        _require(packet['num_channels'] == 4 and packet['index_channels'] == 4,
                 'four channels are required')
        _require(packet['measured_band_total'] == 40
                 and packet['declared_band_total'] == 40
                 and packet['num_subbands'] == 10
                 and packet['num_wavelets'] == 3,
                 'band contract must stay 4 planes x 10 bands')
        _require(packet['quality_l'] == 4, 'quality_l must stay FilmScan1 (4)')
        _require(packet['transform_type'] == 0, 'transform must stay spatial')
        planes = packet['planes']
        _require([item['index'] for item in planes] == [0, 1, 2, 3],
                 'channel index 3 must be present')
        _require([item['plane'] for item in planes] == ['G', 'R', 'B', None],
                 'index 3 stays null; it is not labelled A')
        _require([item['plane_name_status'] for item in planes]
                 == ['source-derived', 'source-derived', 'source-derived',
                     'unresolved'],
                 'index 3 plane name stays unresolved')
        _require(packet['prescale_table'] == 10240, 'prescale word drifted')
        decoded = list(contract.decode_prescale_table(packet['prescale_table']))
        _require(decoded == packet['prescale_levels']
                 == list(contract.P12_SPATIAL_PRESCALE),
                 'prescale word does not decode to the RGB p12 spatial sequence')
        _require(packet['prescale_status'] == contract.PRESCALE_UNQUALIFIED,
                 'RGBA prescale_status must stay unqualified')
        _require(packet['lowpass_geometry'] == [16, 16], 'lowpass geometry drifted')
        _require(packet['level_geometry'] == {'1': [64, 64], '2': [32, 32], '3': [16, 16]},
                 'highpass stage geometry drifted')
        matrix = packet['channel_payload_sha256']
        _require(isinstance(matrix, list) and len(matrix) == 4, 'four payload rows')
        for row in matrix:
            _require(len(row) == 10, 'each channel has one lowpass and nine highpass hashes')
            for digest in row:
                _require(isinstance(digest, str) and len(digest) == 64, 'payload digest drifted')
        _require(len(packet['index_sizes']) == 4 and min(packet['index_sizes']) > 0,
                 'index sizes must cover four channels')
        artifacts = sample['artifacts']
        _require(set(artifacts) == set(ARTIFACTS), 'artifact set drifted')
        for name, record in artifacts.items():
            _require(record['path'].startswith('128/RGBA_4444/f1/128x128/RG64/filmscan1/'),
                     'artifact path is outside the bound relative tree')
            _require(record['path'].endswith('/' + sample['pattern'] + '/' + name),
                     'artifact path does not match its pattern')
            _require(record['byte_length'] > 0 and len(record['sha256']) == 64,
                     'artifact hash drifted')
        by_pattern[sample['pattern']] = sample

    _require([by_pattern[name]['artifacts']['sdk.cfhd']['byte_length']
              for name in PATTERNS] == [5976, 5976, 6304],
             'sdk.cfhd sizes must stay 5976/5976/6304')
    _require(by_pattern['alpha_zero']['packet']['index_sizes']
             == by_pattern['alpha_full']['packet']['index_sizes']
             == [1304, 1304, 1304, 1304],
             'constant-alpha index sizes drifted')
    _require(by_pattern['alpha_ramp']['packet']['index_sizes'] == [1304, 1304, 1304, 1632],
             'ramp channel-3 index size must stay 1632')
    _require(by_pattern['alpha_zero']['packet']['channel3_lh_payload_bytes']
             == by_pattern['alpha_full']['packet']['channel3_lh_payload_bytes']
             == {'1': 28, '2': 12, '3': 8},
             'constant-alpha LH payload lengths drifted')
    _require(by_pattern['alpha_ramp']['packet']['channel3_lh_payload_bytes']
             == {'1': 164, '2': 156, '3': 56},
             'ramp LH payload lengths drifted')

    controls = pin['controls']
    differences = controls['channel3_payload_differences']
    _require(set(differences) == set(DIFFERENCE_KEYS), 'pairwise keys drifted')
    matrices = {name: by_pattern[name]['packet']['channel_payload_sha256']
                for name in PATTERNS}
    for left, right, key in (
            ('alpha_zero', 'alpha_full', 'alpha_zero_vs_alpha_full'),
            ('alpha_zero', 'alpha_ramp', 'alpha_zero_vs_alpha_ramp'),
            ('alpha_full', 'alpha_ramp', 'alpha_full_vs_alpha_ramp')):
        found = _difference_ids(band_ids, matrices[left], matrices[right])
        _require(found == differences[key],
                 'payload differences for %s do not match the stored hashes' % key)
        _require(all(item.startswith('c3:') for item in found),
                 'a color-plane payload changed across alpha patterns')
    for name in PATTERNS:
        matrix = matrices[name]
        for color in range(3):
            _require(matrix[3] != matrix[color],
                     'channel 3 payload tuple copies channel %d in %s' % (color, name))
    _require(matrices['alpha_zero'][0] == matrices['alpha_full'][0]
             == matrices['alpha_ramp'][0],
             'coded G payloads are not identical')
    _require(matrices['alpha_zero'][1] == matrices['alpha_full'][1]
             == matrices['alpha_ramp'][1],
             'coded R payloads are not identical')
    _require(matrices['alpha_zero'][2] == matrices['alpha_full'][2]
             == matrices['alpha_ramp'][2],
             'coded B payloads are not identical')
    for name in ('alpha_zero', 'alpha_full'):
        matrix = matrices[name]
        _require(matrix[3][1:] == matrix[0][1:] == matrix[1][1:] == matrix[2][1:],
                 'constant-alpha highpass payloads do not match the color planes')
        _require(matrix[3][0] != matrix[0][0],
                 'constant-alpha lowpass unexpectedly copies G')
    _require(controls['coded_color_payloads_identical'] is True, 'color-payload flag drifted')
    _require(controls['channel3_is_not_a_copy_of_rgb'] is True, 'copy flag drifted')
    _require(controls['constant_alpha_highpass_matches_color_except_lowpass'] is True,
             'constant-alpha highpass flag drifted')
    _require(controls['source_rgb_identical'] is True
             and controls['source_rgb_unique_triples'] == 16384
             and controls['source_rgb_min'] == [0, 0, 0]
             and controls['source_rgb_max'] == [65535, 65535, 65023],
             'source RGB control drifted')
    _require(controls['source_alpha'] == {
        'alpha_zero': {'min': 0, 'max': 0, 'unique': 1},
        'alpha_full': {'min': 65535, 'max': 65535, 'unique': 1},
        'alpha_ramp': {'min': 0, 'max': 65535, 'unique': 128},
    }, 'source alpha control drifted')
    _require(controls['ramp_constant_per_column'] is True, 'ramp axis flag drifted')
    _require(controls['decoded_rgb_identical'] is True, 'decoded RGB flag drifted')
    _require(controls['sdk_b64a_alpha_exact_pixels'] == {
        'alpha_zero': 16384, 'alpha_full': 16384, 'alpha_ramp': 256,
    }, 'archived SDK alpha exact counts drifted')
    _require(controls['sdk_b64a_alpha_distinct_pairs'] == {
        'alpha_zero': 1, 'alpha_full': 1, 'alpha_ramp': 128,
    }, 'archived SDK alpha pair counts drifted')
    _require(controls['normalized_band_payloads_match_sdk_cfhd'] is True,
             'normalized payload flag drifted')
    for name in PATTERNS:
        original = by_pattern[name]['artifacts']['sdk.cfhd']['sha256']
        normalized = by_pattern[name]['artifacts']['sdk.normalized.cfhd']['sha256']
        _require(original != normalized, 'normalized packet hash copies sdk.cfhd')

    stage = pin['stage']
    _require(stage['status'] == 'qualified_for_these_three_samples_only',
             'stage qualification scope drifted')
    _require(stage['not_an_inverse_stage'] is True, 'stage must not claim the inverse')
    _require(stage['full_resolution_444'] is True
             and stage['same_across_planes_and_samples'] is True,
             'stage geometry scope drifted')
    _require(stage['lowpass'] == [16, 16]
             and stage['levels'] == {'1': [64, 64], '2': [32, 32], '3': [16, 16]},
             'stage geometry values drifted')
    _require('not an RGBA quality profile' in stage['quantization_note'],
             'quantization note must refuse a profile claim')

    prescale = pin['prescale']
    _require(prescale['status'] == 'header_observed_alpha_unqualified',
             'prescale qualification scope drifted')
    _require(prescale['table'] == 10240
             and prescale['levels'] == [0, 2, 2, 0, 0, 0, 0, 0]
             and prescale['matches_rgb_p12_spatial_sequence'] is True
             and prescale['measurement_status'] == 'unqualified'
             and prescale['alpha_prescale_qualified'] is False,
             'prescale must stay an unqualified header observation')

    alpha = pin['alpha']
    _require(alpha['channel_3_present'] is True
             and alpha['plane'] is None
             and alpha['plane_name_status'] == 'unresolved'
             and alpha['not_a_copy_of_g_r_b'] is True
             and alpha['limited_to_these_three_samples'] is True,
             'alpha block leaves the three-sample limit')
    _require('not a copy' in alpha['note'].lower(),
             'alpha note must say channel 3 is not a copy')

    not_claimed = pin['not_claimed']
    _require(isinstance(not_claimed, list) and len(set(not_claimed)) == len(not_claimed),
             'not_claimed must be a list of unique strings')
    lowered = [entry.lower() for entry in not_claimed]
    for needle in NOT_CLAIMED_NEEDLES:
        _require(any(needle in entry for entry in lowered),
                 'not_claimed is missing %s' % needle)
    return pin


def resolve_f1_root(environ=None):
    """Return the format-f1 directory, or None when it is not configured.

    `HYPERCINE_RGBA4444_F1_ROOT` wins. Otherwise a directory named format-f1
    under `HYPERCINE_GOLDEN_DIR` is used when its 128/manifest.json exists.
    No absolute default is built in.
    """
    env = os.environ if environ is None else environ
    explicit = env.get('HYPERCINE_RGBA4444_F1_ROOT', '').strip()
    if explicit:
        root = Path(explicit)
        if not root.is_dir():
            raise BindingError('HYPERCINE_RGBA4444_F1_ROOT is not a directory')
        return root
    golden = env.get('HYPERCINE_GOLDEN_DIR', '').strip()
    if not golden:
        return None
    base = Path(golden)
    for parts in (('format-f1',), ('windows', 'format-f1'),
                  ('golden', 'windows', 'format-f1')):
        candidate = base.joinpath(*parts)
        if (candidate / '128' / 'manifest.json').is_file():
            return candidate
    return None


def _read_checked(root, record):
    path = _relative_artifact(root, record)
    if not path.is_file():
        raise BindingError('missing artifact: ' + record['path'])
    data = path.read_bytes()
    if len(data) != record['byte_length'] or _sha256(data) != record['sha256']:
        raise BindingError('artifact SHA-256 mismatch: ' + record['path'])
    return data


def _source_pixels(data):
    if len(data) != 131072:
        raise BindingError('source extent is not 128x128 RG64')
    if sys.byteorder != 'little':
        raise BindingError('RG64 pixel control requires a little-endian host')
    pixels = []
    for index in range(16384):
        pixels.append(struct.unpack_from('<4H', data, index * 8))
    return pixels


def _decoded_pixels(data):
    if len(data) != 131072:
        raise BindingError('decoded extent is not 128x128 b64a')
    if sys.byteorder != 'little':
        raise BindingError('b64a pixel control requires a little-endian host')
    pixels = []
    for index in range(16384):
        pixels.append(struct.unpack_from('<4H', data, index * 8))
    return pixels


def _measured_fields(packet, band_ids):
    _require(packet['measured_band_total'] == 40, 'live packet is not 40 bands')
    _require(packet['channels'][3] is not None, 'channel 3 is missing')
    _require(packet['channels'][3]['plane'] is None, 'channel 3 plane was labelled')
    level_geometry = {}
    for band in packet['channels'][0]['bands']:
        level_geometry[str(band['level'])] = [band['width'], band['height']]
    lh_bytes = {}
    for band in packet['channels'][3]['bands']:
        if band['orientation'] == 'LH':
            lh_bytes[str(band['level'])] = band['payload_bytes']
    live_ids = ['low']
    live_ids.extend('%d:%s' % (band['level'], band['orientation'])
                    for band in packet['channels'][0]['bands'])
    _require(live_ids == band_ids, 'live band id order drifted')
    return {
        'encoded_format': packet['encoded_format'],
        'family': packet['family'],
        'precision': packet['precision'],
        'num_channels': packet['num_channels'],
        'index_channels': packet['index_channels'],
        'index_sizes': [channel['declared_index_bytes'] for channel in packet['channels']],
        'num_wavelets': packet['num_wavelets'],
        'num_subbands': packet['num_subbands'],
        'measured_band_total': packet['measured_band_total'],
        'declared_band_total': packet['declared_band_total'],
        'quality_l': packet['quality_l'],
        'quality_h_raw': packet['quality_h'],
        'transform_type': packet['transform_type'],
        'input_format_raw': packet['input_format'],
        'prescale_table': packet['prescale_table'],
        'prescale_levels': packet['prescale_levels'],
        'prescale_status': packet['prescale_status'],
        'planes': [{'index': channel['index'], 'plane': channel['plane'],
                    'plane_name_status': channel['plane_name_status']}
                   for channel in packet['channels']],
        'lowpass_geometry': [packet['channels'][0]['lowpass']['width'],
                             packet['channels'][0]['lowpass']['height']],
        'level_geometry': level_geometry,
        'lowpass_quantization': [channel['lowpass']['lowpass_quantization']
                                 for channel in packet['channels']],
        'highpass_quantization': [[band['band_quantization'] for band in channel['bands']]
                                  for channel in packet['channels']],
        'highpass_scale': [band['band_scale'] for band in packet['channels'][0]['bands']],
        'channel_payload_sha256': _payload_matrix(packet),
        'channel3_lh_payload_bytes': lh_bytes,
    }


def verify_corpus(root, pin=None):
    """Re-hash and re-parse the three packets. Raises BindingError on drift."""
    pin = validate_pin(load_pin() if pin is None else pin)
    root = Path(root)
    _require(root.is_dir(), 'format-f1 root is not a directory')
    _read_checked(root, pin['corpus']['manifest'])
    _read_checked(root, pin['corpus']['transfer_list'])
    live_sources = {}
    live_decoded = {}
    for sample in pin['samples']:
        blobs = {name: _read_checked(root, sample['artifacts'][name]) for name in ARTIFACTS}
        probed = rgb444_probe.parse_rgb444_sample(blobs['sdk.cfhd'])
        _require(probed['band_count'] == 40 and probed['num_channels'] == 4,
                 'probe did not accept four channels and 40 bands')
        _require(probed['channels'][3] is not None
                 and probed['channels'][3]['plane'] is None,
                 'probe lost channel 3 or labelled it')
        measured = contract.measure_packet(blobs['sdk.cfhd'])
        fields = _measured_fields(measured, pin['band_ids'])
        _require(fields == sample['packet'],
                 'live packet metadata drifted: ' + sample['pattern'])
        normalized = contract.measure_packet(blobs['sdk.normalized.cfhd'])
        _require(_payload_matrix(normalized) == fields['channel_payload_sha256'],
                 'normalized band payloads drifted: ' + sample['pattern'])
        live_sources[sample['pattern']] = _source_pixels(blobs['source.bin'])
        live_decoded[sample['pattern']] = _decoded_pixels(blobs['decoded.bin'])

    zero, full, ramp = (live_sources[name] for name in PATTERNS)
    _require(all(zero[i][:3] == full[i][:3] == ramp[i][:3] for i in range(16384)),
             'source RGB triples are not identical')
    _require(len({pixel[:3] for pixel in zero}) == 16384,
             'source RGB unique-triple count drifted')
    for pattern, pixels in live_sources.items():
        alphas = [pixel[3] for pixel in pixels]
        expected = pin['controls']['source_alpha'][pattern]
        _require({'min': min(alphas), 'max': max(alphas), 'unique': len(set(alphas))}
                 == expected,
                 'source alpha stats drifted: ' + pattern)
    ramp_pixels = live_sources['alpha_ramp']
    per_column = [len({ramp_pixels[y * 128 + x][3] for y in range(128)}) for x in range(128)]
    per_row = [len({ramp_pixels[y * 128 + x][3] for x in range(128)}) for y in range(128)]
    _require(max(per_column) == 1 and min(per_row) == 128,
             'ramp alpha is not constant per column')
    decoded_rows = [live_decoded[name] for name in PATTERNS]
    _require(all(decoded_rows[0][i][1:] == decoded_rows[1][i][1:] == decoded_rows[2][i][1:]
                 for i in range(16384)),
             'archived SDK decoded RGB is not identical across the three patterns')
    for pattern, source, decoded in zip(PATTERNS, (zero, full, ramp_pixels), decoded_rows):
        exact = sum(source[i][3] == decoded[i][0] for i in range(16384))
        pairs = len({(source[i][3], decoded[i][0]) for i in range(16384)})
        _require(exact == pin['controls']['sdk_b64a_alpha_exact_pixels'][pattern],
                 'archived SDK alpha exact count drifted: ' + pattern)
        _require(pairs == pin['controls']['sdk_b64a_alpha_distinct_pairs'][pattern],
                 'archived SDK alpha pair count drifted: ' + pattern)
    return pin


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true',
                        help='fail unless the committed pin stays inside its limits')
    parser.add_argument('--f1-root', type=Path,
                        help='optional format-f1 directory; re-hash the three packets')
    args = parser.parse_args(argv)
    try:
        pin = validate_pin(load_pin())
        if args.f1_root is not None:
            verify_corpus(args.f1_root, pin)
    except (BindingError, contract.ContractError, ValueError):
        print('FAIL RGBA4444 F1 alpha binding: pin or packet validation failed',
              file=sys.stderr)
        return 1
    except OSError:
        print('FAIL RGBA4444 F1 alpha binding: artifact could not be read',
              file=sys.stderr)
        return 1
    print('PASS RGBA4444 F1 alpha binding: 3 samples, 40 bands, '
          'channel 3 present, prescale unqualified')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
