#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bind README reference-corpus claims to committed metadata and pins.

Read-only and standard-library only. Raw corpus artifacts are never read,
extracted or executed. The JSON metadata is hashed in canonical LF form so a
Windows autocrlf checkout gives the same digest as the committed LF blobs.
The schema pin in import_provenance.json records the earlier import; the schema
evolved afterwards, so its current bytes are hashed and reported separately
instead of being rejected against that historical pin.

Reported and manifest-controlled routes stay root-relative: absolute paths,
parent segments and symlink/junction escapes are rejected, the host root is not
emitted, and archive bytes are hashed by streaming.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path, PureWindowsPath

CORPUS_REL = 'tests/reference_corpus'
CORPUS_FILES = frozenset({
    'README.md',
    'import_provenance.json',
    'manifest.json',
    'manifest.schema.json',
    'phase3a_1080p_120_manifest.json',
})
IMPORTED_MANIFESTS = (
    'tests/reference_corpus/manifest.json',
    'tests/reference_corpus/phase3a_1080p_120_manifest.json',
)
SCHEMA_REL = 'tests/reference_corpus/manifest.schema.json'
CLAIM_BINDING_HEADING = '## Claim binding (issue #10 scheibe 1, 2026-12-23)'
ARCHIVE_CHUNK_SIZE = 1 << 20
DIGEST_RE = re.compile(r'[0-9a-f]{64}\Z')


class ClaimError(ValueError):
    pass


def canonical_lf(data):
    return data.replace(b'\r\n', b'\n')


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_meta(path):
    try:
        return sha256_bytes(canonical_lf(path.read_bytes()))
    except OSError as exc:
        raise ClaimError('metadata file cannot be read: %s (%s)'
                         % (path.name, error_detail(exc))) from None


def error_detail(exc):
    if isinstance(exc, json.JSONDecodeError):
        return str(exc)
    if isinstance(exc, OSError):
        return exc.strerror or type(exc).__name__
    return type(exc).__name__


def load_json(path, label=None):
    label = label or path.name
    try:
        text = canonical_lf(path.read_bytes()).decode('utf-8')
        return json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ClaimError('invalid JSON metadata: %s (%s)'
                         % (label, error_detail(exc))) from None


def is_digest(value):
    return isinstance(value, str) and DIGEST_RE.fullmatch(value) is not None


def is_link(path):
    if path.is_symlink():
        return True
    checker = getattr(path, 'is_junction', None)
    return bool(checker is not None and checker())


def safe_route(value, label):
    if not isinstance(value, str) or not value:
        raise ClaimError('%s must be a non-empty relative route' % label)
    if ('\\' in value or '\0' in value or ':' in value or value.startswith('/')
            or PureWindowsPath(value).drive):
        raise ClaimError('%s must be a relative route without a drive, colon or backslash'
                         % label)
    parts = value.split('/')
    if any(part in ('', '.', '..') for part in parts):
        raise ClaimError('%s must not contain empty, dot or parent segments' % label)
    return parts


def confined_path(root, value, label):
    parts = safe_route(value, label)
    root_path = Path(root)
    candidate = root_path.joinpath(*parts)
    current = root_path
    try:
        for part in parts:
            current = current / part
            if is_link(current):
                raise ClaimError('%s traverses a symbolic link: %s' % (label, value))
        exists = candidate.exists()
    except OSError:
        raise ClaimError('%s cannot be inspected' % label) from None
    if exists:
        try:
            candidate.resolve().relative_to(root_path.resolve())
        except (OSError, ValueError):
            raise ClaimError('%s escapes the root directory: %s'
                             % (label, value)) from None
    return candidate


def parse_count(text):
    return int(text.replace(',', ''))


def present_text(value):
    return isinstance(value, str) and bool(value)


def band_equal(band):
    if not isinstance(band, dict):
        return False
    pairs = (
        (band.get('sdk_coeff_fnv64'), band.get('cuda_coeff_fnv64')),
        (band.get('sdk_payload_sha256'), band.get('cuda_payload_sha256')),
    )
    for left, right in pairs:
        if not present_text(left) or not present_text(right) or left != right:
            return False
    return True


def strict_int_matches(value, expected):
    return type(value) is int and value == expected


def manifest_int(row, key, label):
    value = row.get(key) if isinstance(row, dict) else None
    if type(value) is not int or value < 0:
        raise ClaimError('%s %s must be a non-negative integer' % (label, key))
    return value


def check_corpus_boundary(corpus):
    if not corpus.is_dir():
        raise ClaimError('missing corpus directory: ' + CORPUS_REL)
    try:
        entries = {entry.name: entry for entry in corpus.iterdir()}
    except OSError as exc:
        raise ClaimError('corpus directory cannot be read (%s)'
                         % error_detail(exc)) from None
    actual = set(entries)
    unexpected = sorted(actual - CORPUS_FILES)
    missing = sorted(CORPUS_FILES - actual)
    if unexpected:
        raise ClaimError('unexpected unindexed corpus file: ' + ', '.join(unexpected))
    if missing:
        raise ClaimError('missing corpus metadata file: ' + ', '.join(missing))
    for name in sorted(actual):
        if is_link(entries[name]):
            raise ClaimError('corpus metadata must not be a symbolic link: ' + name)
        if not entries[name].is_file():
            raise ClaimError('corpus metadata is not a regular file: ' + name)
    return sorted(actual)


def summarize(manifest):
    if not isinstance(manifest, dict):
        raise ClaimError('manifest metadata must be a JSON object')
    frames = manifest.get('frames')
    artifacts = manifest.get('artifacts')
    if not isinstance(frames, list) or not isinstance(artifacts, list):
        raise ClaimError('manifest frames/artifacts must be arrays')
    runs = manifest.get('runs', [])
    if not isinstance(runs, list) or any(not isinstance(run, dict) for run in runs):
        raise ClaimError('manifest runs must be an array of objects')
    by_size = {}
    for frame in frames:
        if not isinstance(frame, dict):
            raise ClaimError('manifest frame rows must be objects')
        size = (manifest_int(frame, 'width', 'manifest frame'),
                manifest_int(frame, 'height', 'manifest frame'))
        row = by_size.setdefault(size, {
            'frames': 0, 'normalized_equal': 0, 'bands': 0, 'band_matches': 0,
            'first_differences': [],
        })
        row['frames'] += 1
        normalized_equal = frame.get('normalized_equal', False)
        if not isinstance(normalized_equal, bool):
            raise ClaimError('manifest frame normalized_equal must be a boolean')
        if normalized_equal:
            row['normalized_equal'] += 1
        row['first_differences'].append(frame.get('first_unmasked_difference'))
        bands = frame.get('bands', [])
        if (not isinstance(bands, list)
                or any(not isinstance(band, dict) for band in bands)):
            raise ClaimError('manifest frame bands must be an array of objects')
        row['bands'] += len(bands)
        row['band_matches'] += sum(1 for band in bands if band_equal(band))
    artifact_bytes = 0
    for row in artifacts:
        if not isinstance(row, dict):
            raise ClaimError('manifest artifact rows must be objects')
        artifact_bytes += manifest_int(row, 'byte_length',
                                       'manifest artifact')
    return {
        'frames': len(frames),
        'artifacts': len(artifacts),
        'normalized_equal': sum(row['normalized_equal'] for row in by_size.values()),
        'bands': sum(row['bands'] for row in by_size.values()),
        'band_matches': sum(row['band_matches'] for row in by_size.values()),
        'artifact_bytes': artifact_bytes,
        'runs': runs,
        'by_size': by_size,
    }


def stream_sha256(path, chunk_size=None):
    if chunk_size is None:
        chunk_size = ARCHIVE_CHUNK_SIZE
    digest = hashlib.sha256()
    length = 0
    with path.open('rb') as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            length += len(chunk)
            digest.update(chunk)
    return length, digest.hexdigest()


def parse_provenance(root, provenance):
    if not isinstance(provenance, dict):
        raise ClaimError('import_provenance.json must be a JSON object')
    rows = provenance.get('files')
    if not isinstance(rows, list):
        raise ClaimError('import_provenance.json files must be an array')
    pins = {}
    for row in rows:
        if (not isinstance(row, dict) or 'path' not in row
                or 'sha256' not in row):
            raise ClaimError('invalid import_provenance file row')
        confined_path(root, row['path'], 'import_provenance file path')
        if not is_digest(row['sha256']):
            raise ClaimError('invalid import_provenance sha256')
        if row['path'] in pins:
            raise ClaimError('duplicate import_provenance file row: ' + row['path'])
        pins[row['path']] = row['sha256']
    generator = provenance.get('portable_generator')
    if (not isinstance(generator, dict) or 'path' not in generator
            or 'sha256' not in generator):
        raise ClaimError('missing portable_generator provenance')
    if not is_digest(generator['sha256']):
        raise ClaimError('invalid portable_generator sha256')
    adaptations = generator.get('adaptations')
    if adaptations is not None and (
            not isinstance(adaptations, list)
            or any(not isinstance(item, str) for item in adaptations)):
        raise ClaimError('invalid portable_generator adaptations')
    return pins, generator


def expect(pattern, text, label):
    match = re.search(pattern, text)
    if not match:
        raise ClaimError('README claim not found: ' + label)
    return match.groups()


def verify_claims(root, archive=None):
    root = Path(root)
    corpus = confined_path(root, CORPUS_REL, 'corpus directory')
    corpus_files = check_corpus_boundary(corpus)
    readme_path = confined_path(root, CORPUS_REL + '/README.md', 'README metadata')
    try:
        readme = readme_path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        raise ClaimError('invalid corpus README (%s)' % error_detail(exc)) from None
    if CLAIM_BINDING_HEADING not in readme:
        raise ClaimError('README claim-binding section missing')

    provenance_path = confined_path(root, CORPUS_REL + '/import_provenance.json',
                                    'provenance metadata')
    provenance = load_json(provenance_path)
    pins, generator = parse_provenance(root, provenance)

    report = {
        'schema_version': 1,
        # Host-independent: every reported route is relative to the inspected root.
        'root': '.',
        'corpus_files': corpus_files,
        'files': [],
        'claims': [],
        'archive': {},
    }

    for rel in IMPORTED_MANIFESTS:
        path = confined_path(root, rel, 'metadata file')
        if not path.is_file():
            raise ClaimError('missing metadata file: ' + rel)
        actual = sha256_meta(path)
        pin = pins.get(rel)
        if not pin:
            raise ClaimError('missing provenance pin: ' + rel)
        if actual != pin:
            raise ClaimError('imported manifest provenance mismatch: %s (expected %s, got %s)'
                             % (rel, pin, actual))
        report['files'].append({'path': rel, 'sha256': actual, 'pin': pin,
                                'status': 'REPRODUCED'})

    generator_path = confined_path(root, generator['path'], 'portable_generator.path')
    if not generator_path.is_file():
        raise ClaimError('missing portable generator: ' + generator['path'])
    generator_actual = sha256_meta(generator_path)
    if generator_actual != generator['sha256']:
        raise ClaimError('portable generator provenance mismatch: %s (expected %s, got %s)'
                         % (generator['path'], generator['sha256'], generator_actual))
    report['files'].append({'path': generator['path'], 'sha256': generator_actual,
                            'pin': generator['sha256'], 'status': 'REPRODUCED'})

    schema_path = confined_path(root, SCHEMA_REL, 'metadata file')
    if not schema_path.is_file():
        raise ClaimError('missing metadata file: ' + SCHEMA_REL)
    schema_actual = sha256_meta(schema_path)
    schema_pin = pins.get(SCHEMA_REL)
    if not schema_pin:
        raise ClaimError('missing historical schema pin: ' + SCHEMA_REL)
    schema = load_json(schema_path)
    if not isinstance(schema, dict):
        raise ClaimError('manifest.schema.json must be a JSON object')
    properties = schema.get('properties')
    version_schema = (properties.get('schema_version')
                      if isinstance(properties, dict) else None)
    version_const = (version_schema.get('const')
                     if isinstance(version_schema, dict) else None)
    if type(version_const) is not int or version_const != 1:
        raise ClaimError('manifest.schema.json does not declare schema version 1')
    schema_status = 'REPRODUCED' if schema_actual == schema_pin else 'REPRODUCED_HISTORICAL_PIN'
    report['files'].append({
        'path': SCHEMA_REL, 'sha256': schema_actual, 'pin': schema_pin,
        'status': schema_status,
        'note': ('current schema bytes; historical import pin not re-checked'
                 if schema_actual != schema_pin else 'current schema bytes'),
    })

    tier_a_path = confined_path(root, IMPORTED_MANIFESTS[0], 'metadata file')
    sequence_path = confined_path(root, IMPORTED_MANIFESTS[1], 'metadata file')
    tier_a = load_json(tier_a_path)
    sequence = load_json(sequence_path)
    if not isinstance(tier_a, dict) or not isinstance(sequence, dict):
        raise ClaimError('manifest metadata must be a JSON object')
    for manifest in (tier_a, sequence):
        version = manifest.get('schema_version')
        if type(version) is not int or version != 1:
            raise ClaimError('manifest schema_version is not 1')
    tier_a_summary = summarize(tier_a)
    sequence_summary = summarize(sequence)

    runs = tier_a_summary['runs']
    if not isinstance(runs, list) or len(runs) != 2:
        raise ClaimError('Tier A runs count mismatch: expected 2, got %r'
                         % (len(runs) if isinstance(runs, list) else runs))
    for run in runs:
        if not isinstance(run, dict):
            raise ClaimError('manifest runs must be JSON objects')
        manifest_int(run, 'width', 'manifest run')
        manifest_int(run, 'height', 'manifest run')
    by_size_run = {(run['width'], run['height']): run for run in runs}
    mismatch_run = by_size_run.get((128, 128))
    complete_run = by_size_run.get((1920, 1080))
    if not mismatch_run or mismatch_run.get('status') != 'mismatch':
        raise ClaimError('Tier A 128x128 run is not marked mismatch')
    if not complete_run or complete_run.get('status') != 'complete':
        raise ClaimError('Tier A 1920x1080 run is not marked complete')

    tier_a_export = expect(
        r'Tier A export: (\d+)/(\d+) frames wrote real files at 128x128[^\n]*?'
        r'mismatch from byte (\d+) \((\d[\d,]*)/(\d[\d,]*) bands match\); '
        r'that run is explicitly `mismatch`\. At 1920x1080, all (\d+) frames '
        r'and (\d+)/(\d+) bands match', readme, 'Tier A export counts')
    (m_req, m_exp, first_byte, m_equal_bands, m_all_bands,
     c_frames, c_equal_bands, c_all_bands) = tier_a_export
    small = tier_a_summary['by_size'].get((128, 128))
    large = tier_a_summary['by_size'].get((1920, 1080))
    if not small or not large:
        raise ClaimError('Tier A manifest lacks 128x128 or 1920x1080 frames')
    if (not strict_int_matches(mismatch_run.get('requested_frames'), int(m_req)) or
            not strict_int_matches(mismatch_run.get('exported_frames'), int(m_exp))):
        raise ClaimError('Tier A 128x128 frame claim mismatch')
    if small['frames'] != int(m_req) or small['band_matches'] != parse_count(m_equal_bands) or small['bands'] != parse_count(m_all_bands):
        raise ClaimError('Tier A 128x128 band claim mismatch')
    first_frames = [frame for frame in tier_a['frames']
                    if (frame['width'], frame['height']) == (128, 128)]
    if (not first_frames
            or not strict_int_matches(first_frames[0].get('first_unmasked_difference'),
                                      int(first_byte))):
        raise ClaimError('Tier A first differing byte claim mismatch')
    if (not strict_int_matches(complete_run.get('requested_frames'), int(c_frames)) or
            not strict_int_matches(complete_run.get('matched_frames'), int(c_frames)) or
            not strict_int_matches(complete_run.get('exported_frames'), int(c_frames))):
        raise ClaimError('Tier A 1920x1080 run claim mismatch')
    if (large['frames'] != int(c_frames) or large['normalized_equal'] != int(c_frames) or
            large['band_matches'] != parse_count(c_equal_bands) or
            large['bands'] != parse_count(c_all_bands)):
        raise ClaimError('Tier A 1920x1080 band claim mismatch')
    report['claims'].append({
        'claim': 'tier-a-export-counts',
        'observed': {'128_frames': small['frames'], '128_band_matches': small['band_matches'],
                     '128_bands': small['bands'], '1920_frames': large['frames'],
                     '1920_band_matches': large['band_matches'], '1920_bands': large['bands']},
        'status': 'REPRODUCED',
    })

    sequence_claim = expect(
        r'Tier C was run at 1920x1080 for (\d+) frames: all (\d+) normalized '
        r'samples and (\d[\d,]*)/(\d[\d,]*) subband coefficient/payload pairs '
        r'matched\. Its (\d+) raw/normalized CFHD files \((\d[\d,]*) bytes\)',
        readme, 'Tier C sequence counts')
    (s_frames, s_normalized, s_pairs, s_all_pairs,
     s_artifacts, s_bytes) = sequence_claim
    seq_run = sequence_summary['runs'][0] if sequence_summary['runs'] else {}
    if (sequence_summary['frames'] != int(s_frames) or
            sequence_summary['normalized_equal'] != int(s_normalized) or
            sequence_summary['band_matches'] != parse_count(s_pairs) or
            sequence_summary['bands'] != parse_count(s_all_pairs) or
            sequence_summary['artifacts'] != int(s_artifacts) or
            sequence_summary['artifact_bytes'] != parse_count(s_bytes)):
        raise ClaimError('Tier C sequence claim mismatch')
    if (seq_run.get('status') != 'complete'
            or not strict_int_matches(seq_run.get('matched_frames'), int(s_frames))):
        raise ClaimError('Tier C sequence run claim mismatch')
    report['claims'].append({
        'claim': 'tier-c-sequence-counts',
        'observed': {'frames': sequence_summary['frames'],
                     'normalized_equal': sequence_summary['normalized_equal'],
                     'band_matches': sequence_summary['band_matches'],
                     'bands': sequence_summary['bands'],
                     'artifacts': sequence_summary['artifacts'],
                     'artifact_bytes': sequence_summary['artifact_bytes']},
        'status': 'REPRODUCED',
    })

    archive_claim = expect(
        r'Its (\d+) raw/normalized/input files are in the local ignored '
        r'archive `([^`]+)` \(([\d,]+) bytes; SHA-256 `([0-9a-f]{64})`\)',
        readme, 'Tier A archive claim')
    a_files, archive_path, archive_bytes, archive_sha = archive_claim
    bundle = tier_a.get('artifact_bundle')
    if not isinstance(bundle, dict):
        raise ClaimError('Tier A manifest lacks artifact_bundle')
    if tier_a_summary['artifacts'] != int(a_files):
        raise ClaimError('Tier A artifact file count claim mismatch')
    if bundle.get('archive_path') != archive_path:
        raise ClaimError('Tier A archive path claim mismatch')
    if not strict_int_matches(bundle.get('byte_length'), parse_count(archive_bytes)):
        raise ClaimError('Tier A archive byte length claim mismatch')
    if bundle.get('archive_sha256') != archive_sha:
        raise ClaimError('Tier A archive SHA-256 claim mismatch')
    manifest_archive = confined_path(root, bundle['archive_path'], 'archive_path')

    archive_result = {
        'path': archive_path,
        'declared_byte_length': parse_count(archive_bytes),
        'declared_sha256': archive_sha,
    }
    candidate = Path(archive) if archive is not None else manifest_archive
    try:
        available = candidate.is_file()
    except OSError:
        raise ClaimError('archive cannot be inspected') from None
    # Only the implicit archive may remain PENDING. Once selected,
    # a file that disappears must fail the read, even on a removable volume.
    if archive is not None and not available:
        raise ClaimError('supplied archive not found: '
                         + (candidate.name or '<archive>'))
    if available:
        try:
            actual_length, actual_digest = stream_sha256(candidate)
        except OSError as exc:
            raise ClaimError('archive cannot be read (%s)'
                             % error_detail(exc)) from None
        if actual_length != parse_count(archive_bytes):
            raise ClaimError('archive byte length mismatch: expected %s, got %d'
                             % (archive_bytes, actual_length))
        if actual_digest != archive_sha:
            raise ClaimError('archive SHA-256 mismatch: expected %s, got %s'
                             % (archive_sha, actual_digest))
        archive_result.update({'actual_byte_length': actual_length,
                               'actual_sha256': actual_digest,
                               'status': 'REPRODUCED'})
    else:
        archive_result['status'] = 'PENDING'
        archive_result['note'] = 'archive is not in Git; metadata bound, bytes not verified'
    report['archive'] = archive_result
    report['claims'].append({
        'claim': 'tier-a-archive-bytes',
        'observed': {'byte_length': parse_count(archive_bytes), 'sha256': archive_sha},
        'status': archive_result['status'],
    })

    verified_claim = expect(
        r'Tier C 120-frame run: (\d+)/(\d+) samples and (\d[\d,]*)/(\d[\d,]*) '
        r'bands match\. The exporter verified (\d+) Tier A files from the '
        r'restored ZIP and (\d+) Tier C files from the local sequence folder '
        r'against SHA-256 and byte length\.', readme, 'raw-file verification claim')
    v_samples, v_all_samples, v_bands, v_all_bands, v_tier_a, v_tier_c = verified_claim
    if (sequence_summary['normalized_equal'] != int(v_samples) or
            sequence_summary['frames'] != int(v_all_samples) or
            sequence_summary['band_matches'] != parse_count(v_bands) or
            sequence_summary['bands'] != parse_count(v_all_bands) or
            tier_a_summary['artifacts'] != int(v_tier_a) or
            sequence_summary['artifacts'] != int(v_tier_c)):
        raise ClaimError('Tier C/raw-file count claim mismatch')
    report['claims'].append({
        'claim': 'raw-artifact-byte-verification',
        'observed': {'tier_a_files': tier_a_summary['artifacts'],
                     'tier_c_files': sequence_summary['artifacts']},
        'status': 'PENDING',
        'note': 'counts reproduced from manifests; archive and sequence raw bytes are absent',
    })
    return report


def format_report(report):
    lines = []
    for row in report['files']:
        lines.append('%s %s sha256=%s pin=%s' % (
            row['status'], row['path'], row['sha256'], row['pin']))
    for claim in report['claims']:
        lines.append('%s claim %s observed=%s' % (
            claim['status'], claim['claim'], json.dumps(claim['observed'], sort_keys=True)))
    archive = report['archive']
    lines.append('%s archive %s declared_bytes=%d declared_sha256=%s' % (
        archive.get('status'), archive.get('path'),
        archive.get('declared_byte_length', 0), archive.get('declared_sha256')))
    lines.append('PASS reference corpus claim binding (%d metadata files)'
                 % len(report['corpus_files']))
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        report = verify_claims(args.root, args.archive)
    except ClaimError as exc:
        print('FAIL: %s' % exc, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
