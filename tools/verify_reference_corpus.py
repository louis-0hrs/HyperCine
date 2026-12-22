#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Portable, read-only verifier for extracted HyperCine reference corpora.

Reuses the bounded path and snapshot/hash primitives of
verify_windows_sdk_corpus.py instead of the Windows CNG path in
reference_corpus_export.cpp. Only the Python standard library is used and no
corpus-supplied code is imported or executed.

Exit 0 with a readable corpus root means every manifest-listed artifact matched
its byte length and SHA-256 and the directory held no unindexed entries. Without
a readable corpus root only manifest/import-provenance and optional SHA256SUMS
consistency is checked; artifact bytes are then explicitly PENDING, never passed.
This is integrity evidence only, not a codec, pixel or VC-5 conformance check.
"""
import argparse
import contextlib
import json
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_windows_sdk_corpus as verified  # noqa: E402

MANIFEST_NAMES = ('manifest.json', 'phase3a_1080p_120_manifest.json')
ROOT_MANIFEST = 'manifest.json'
SUMS_NAME = 'SHA256SUMS'
PROVENANCE_NAME = 'import_provenance.json'
RESERVED_NAMES = (ROOT_MANIFEST, SUMS_NAME, 'TRANSFER_SHA256.tsv')
HEX64 = re.compile('[0-9a-f]{64}')


def require(ok, reason):
    verified.require(ok, reason)


def _inventory_tree(names, extra=()):
    tree = {}
    for name in [*extra, *names]:
        parts = verified._parts(name)
        node = tree
        for part in parts[:-1]:
            child = node.setdefault(part, {})
            require(isinstance(child, dict), 'conflicting inventory path')
            node = child
        require(parts[-1] not in node, 'conflicting inventory path')
        node[parts[-1]] = None
    return tree


def manifest_rows(manifest):
    """Validate one manifest's artifact table and return {path: (size, sha256)}."""
    require(isinstance(manifest, dict), 'expected manifest object')
    require(manifest.get('schema_version') == 1, 'unsupported manifest schema_version')
    artifacts = manifest.get('artifacts')
    require(isinstance(artifacts, list) and artifacts, 'manifest has no artifacts')
    rows = {}
    for artifact in artifacts:
        require(isinstance(artifact, dict), 'invalid artifact entry')
        name = artifact.get('path')
        digest = artifact.get('sha256')
        size = artifact.get('byte_length')
        verified._parts(name)
        require(name not in rows, 'duplicate artifact path')
        require(name not in RESERVED_NAMES, 'reserved manifest artifact path')
        require(type(size) is int and 0 <= size <= verified.MAX_ARTIFACT_BYTES,
                'invalid artifact byte length')
        require(isinstance(digest, str) and HEX64.fullmatch(digest) is not None,
                'invalid artifact SHA-256')
        rows[name] = (size, digest)
    _inventory_tree(rows)
    return rows


def parse_sha256sums(data):
    """Parse GNU SHA256SUMS rows as {relative path: sha256}."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('malformed SHA256SUMS encoding') from None
    rows = {}
    for line in text.splitlines():
        require(len(line) > 66 and line[64:66] in ('  ', ' *'), 'malformed SHA256SUMS row')
        digest, name = line[:64], line[66:]
        require(HEX64.fullmatch(digest) is not None, 'invalid SHA256SUMS digest')
        verified._parts(name)
        require(name not in rows, 'duplicate SHA256SUMS entry')
        require(name not in RESERVED_NAMES, 'reserved SHA256SUMS path')
        rows[name] = digest
    require(bool(rows), 'empty SHA256SUMS')
    return rows


def check_sha256sums(data, rows):
    """Require SHA256SUMS to name exactly the manifest artifacts with their hashes."""
    sums = parse_sha256sums(data)
    require(set(sums) == set(rows), 'SHA256SUMS path set differs from manifest')
    for name, digest in sums.items():
        require(rows[name][1] == digest, 'SHA256SUMS hash differs from manifest')
    return sums


def _optional_snapshot(directory, name, maximum):
    try:
        info = directory.info(name)
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode), 'linked or unexpected corpus entry')
    return verified._read_snapshot(directory, name, maximum)


def _read_external(value, maximum):
    path = verified.absolute_path(value)
    verified.component(path.name)
    with verified.Directory.open(path.parent) as parent:
        return verified._read_snapshot(parent, path.name, maximum)


def _decode_manifest(data, label):
    try:
        manifest = json.loads(data.decode('utf-8'))
    except RecursionError:
        raise ValueError('unsupported metadata nesting: ' + label) from None
    manifest_rows(manifest)
    return manifest


def committed_manifests(manifest_dir, names=MANIFEST_NAMES):
    """Load committed manifests and enforce the import_provenance pins."""
    loaded = {}
    with contextlib.ExitStack() as stack:
        directory = verified._root_directory(manifest_dir, stack)
        provenance_data = _optional_snapshot(directory, PROVENANCE_NAME,
                                             verified.MAX_METADATA_BYTES)
        pins = {}
        if provenance_data is not None:
            try:
                provenance = json.loads(provenance_data.decode('utf-8'))
            except RecursionError:
                raise ValueError('unsupported provenance nesting') from None
            require(isinstance(provenance, dict) and isinstance(provenance.get('files'), list),
                    'invalid import provenance')
            for item in provenance['files']:
                require(isinstance(item, dict), 'invalid import provenance entry')
                rel, digest = item.get('path'), item.get('sha256')
                require(isinstance(rel, str) and rel and
                        isinstance(digest, str) and HEX64.fullmatch(digest) is not None,
                        'invalid import provenance pin')
                pins[rel.rsplit('/', 1)[-1]] = digest
        for name in names:
            verified._parts(name)
            require('/' not in name, 'manifest name must not contain a directory')
            data = verified._read_snapshot(directory, name, verified.MAX_METADATA_BYTES)
            digest = verified.sha(data)
            if provenance_data is not None:
                require(pins.get(name) == digest, 'imported manifest changed: ' + name)
            manifest = _decode_manifest(data, name)
            loaded[name] = {'sha256': digest, 'bytes': data, 'manifest': manifest,
                            'rows': manifest_rows(manifest)}
    return loaded


def match_root_manifest(root, loaded):
    """Select the committed manifest byte-identical to <root>/manifest.json."""
    with contextlib.ExitStack() as stack:
        directory = verified._root_directory(root, stack)
        data = verified._read_snapshot(directory, ROOT_MANIFEST, verified.MAX_METADATA_BYTES)
    matches = [name for name, item in loaded.items() if item['bytes'] == data]
    require(len(matches) == 1, 'root manifest does not match a committed manifest')
    return matches[0]


def verify_artifacts(root, manifest, root_manifest=False, check_sums=True):
    """Verify artifact bytes and the directory inventory below one corpus root."""
    rows = manifest_rows(manifest)
    with contextlib.ExitStack() as stack:
        directory = verified._root_directory(root, stack)
        extras = []
        if root_manifest:
            verified._read_snapshot(directory, ROOT_MANIFEST, verified.MAX_METADATA_BYTES)
            extras.append(ROOT_MANIFEST)
        sums_status = 'NOT_PRESENT'
        if check_sums:
            sums_data = _optional_snapshot(directory, SUMS_NAME, verified.MAX_INDEX_BYTES)
            if sums_data is not None:
                check_sha256sums(sums_data, rows)
                extras.append(SUMS_NAME)
                sums_status = 'VERIFIED'
        for name, (size, digest) in rows.items():
            actual = verified._hash_artifact(
                directory, name,
                verified.class_budget(name, verified.MAX_ARTIFACT_BYTES), exact=size)
            require(actual == digest, 'indexed SHA-256 mismatch')
        verified._check_inventory(directory, _inventory_tree(rows, extras))
        return {'files_expected': len(rows), 'files_verified': len(rows),
                'bytes_verified': sum(size for size, _ in rows.values()),
                'sha256sums': sums_status,
                'root_manifest': ROOT_MANIFEST if root_manifest else None}


def _entry(name, item):
    return {'name': name, 'sha256': item['sha256'], 'artifacts': len(item['rows']),
            'bytes': sum(size for size, _ in item['rows'].values())}


def run(manifest_dir, root=None, names=None, sha256sums=None):
    """Return a JSON-safe report; never include a local corpus path."""
    loaded = committed_manifests(manifest_dir, MANIFEST_NAMES if not names else names)
    limitations = [
        'File lengths and SHA-256 only; decoded pixels, build provenance and encoder identity are not verified.',
        'No Windows CNG, CUDA runtime, encoder binary or private corpus value was used.',
        'Integrity evidence against the committed manifest; not a VC-5 conformance or GoPro compatibility claim.',
    ]
    if root is not None:
        if sha256sums is not None:
            raise ValueError('use root/SHA256SUMS or --sha256sums, not both')
        root_name = match_root_manifest(root, loaded)
        verified_bytes = verify_artifacts(root, loaded[root_name]['manifest'], root_manifest=True)
        return {'scope': 'portable integrity verification of extracted reference corpus artifacts; not codec conformance',
                'mode': 'bytes', 'bytes_status': 'VERIFIED',
                'bytes_verified': verified_bytes['bytes_verified'],
                'files_verified': verified_bytes['files_verified'],
                'files_expected': verified_bytes['files_expected'],
                'manifests': [_entry(root_name, loaded[root_name])],
                'root': verified_bytes, 'limitations': limitations}
    if sha256sums is not None:
        require(len(loaded) == 1, '--sha256sums requires one manifest without a corpus root')
        data = _read_external(sha256sums, verified.MAX_INDEX_BYTES)
        for item in loaded.values():
            check_sha256sums(data, item['rows'])
    return {'scope': 'committed manifest consistency only; artifact bytes are PENDING',
            'mode': 'manifest-only', 'bytes_status': 'PENDING', 'bytes_verified': 0,
            'files_verified': 0,
            'files_expected': sum(len(item['rows']) for item in loaded.values()),
            'manifests': [_entry(name, item) for name, item in loaded.items()],
            'sha256sums': 'VERIFIED' if sha256sums is not None else 'NOT_PROVIDED',
            'limitations': ['No readable corpus root supplied: artifact bytes are PENDING and NOT verified.',
                            'Only manifest, import_provenance and optional SHA256SUMS consistency was checked.'] + limitations}


def _write_report(value, report):
    output = verified.absolute_path(value)
    verified.component(output.name)
    encoded = (json.dumps(report, indent=2, sort_keys=True) + chr(10)).encode('utf-8')
    with verified.Directory.open(output.parent) as parent:
        parent.require_absent(output.name)
        parent.publish(output.name, encoded)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', help='extracted corpus root containing manifest.json and frames/')
    parser.add_argument('--manifest', action='append', choices=MANIFEST_NAMES,
                        help='committed manifest name to use (repeatable; default: all)')
    parser.add_argument('--manifest-dir',
                        default=str(Path(__file__).resolve().parents[1] / 'tests' / 'reference_corpus'),
                        help='directory holding the committed manifests')
    parser.add_argument('--sha256sums', help='SHA256SUMS sidecar to check against the manifest')
    parser.add_argument('--output', help='optional JSON report destination (must not exist)')
    args = parser.parse_args(argv)
    try:
        report = run(args.manifest_dir, args.root, args.manifest, args.sha256sums)
        if args.output is not None:
            _write_report(args.output, report)
        if report['mode'] == 'bytes':
            print('PASS portable corpus verification: %d/%d files, %d bytes; SHA256SUMS %s; manifest %s %s' %
                  (report['files_verified'], report['files_expected'], report['bytes_verified'],
                   report['root']['sha256sums'], report['manifests'][0]['name'],
                   report['manifests'][0]['sha256']))
        else:
            print('PASS manifest consistency: %d manifest(s), %d artifacts; SHA256SUMS %s; bytes PENDING' %
                  (len(report['manifests']), report['files_expected'], report['sha256sums']))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        # Deliberately do not echo exceptions: OS diagnostics may contain private paths.
        print('FAIL portable corpus verification (missing/changed/unsupported evidence); no report written',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
