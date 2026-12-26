#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Runner-free bundle and repository-boundary gate for the reference corpus.

Only the Python standard library is used and no corpus-supplied code is imported
or executed. This checks archive/SHA256SUMS/manifest/import-provenance
consistency, optional deterministic ZIP creation from an already verified root,
and which files are tracked under tests/reference_corpus/.

Without a readable archive or corpus root, artifact bytes are reported PENDING;
the gate never upgrades metadata consistency into byte verification. This is not
decoded-pixel, GoPro/CineForm interoperability or VC-5 conformance evidence.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_windows_sdk_corpus as verified  # noqa: E402

MANIFEST_NAMES = ('manifest.json', 'phase3a_1080p_120_manifest.json')
DEFAULT_MANIFEST = 'manifest.json'
PROVENANCE_NAME = 'import_provenance.json'
SUMS_NAME = 'SHA256SUMS'
SIDECAR_NAME = 'bundle.sha256'
RESERVED_NAMES = ('manifest.json', SUMS_NAME, SIDECAR_NAME)
HEX64 = re.compile('[0-9a-f]{64}')
ALLOWED_TRACKED = ('README.md', 'import_provenance.json', 'manifest.json',
                   'manifest.schema.json', 'phase3a_1080p_120_manifest.json')
CORPUS_DIR = 'tests/reference_corpus'
GENERATOR_PATH = 'tests/reference_frame_generator.h'
MAX_TRACKED_FILE_BYTES = 4 * 1024 * 1024
MAX_TRACKED_TOTAL_BYTES = 8 * 1024 * 1024
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 4096
MAX_GIT_OUTPUT_BYTES = 1024 * 1024
GIT_TIMEOUT_SECONDS = 60
IGNORED_SAMPLES = (CORPUS_DIR + '/' + SUMS_NAME,
                   CORPUS_DIR + '/' + SIDECAR_NAME,
                   CORPUS_DIR + '/frames/frame_0000/sdk.cfhd',
                   CORPUS_DIR + '/reference-corpus.zip')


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


def bundle_info(manifest):
    """Validate optional artifact_bundle metadata; absent means NOT_DECLARED."""
    bundle = manifest.get('artifact_bundle') if isinstance(manifest, dict) else None
    if bundle is None:
        return {'status': 'NOT_DECLARED'}
    require(isinstance(bundle, dict), 'invalid artifact_bundle')
    path = bundle.get('archive_path')
    digest = bundle.get('archive_sha256')
    size = bundle.get('byte_length')
    require(isinstance(path, str) and 0 < len(path) <= 1024, 'invalid archive_path')
    parts = verified._parts(path)
    require(parts[-1].lower().endswith('.zip'), 'unsupported archive type')
    require(path not in RESERVED_NAMES, 'reserved archive path')
    require('@' not in path, 'credentials in archive path')
    require(type(size) is int and 0 < size <= MAX_ARCHIVE_BYTES,
            'invalid archive byte length')
    require(isinstance(digest, str) and HEX64.fullmatch(digest) is not None,
            'invalid archive SHA-256')
    return {'status': 'DECLARED', 'archive_path': path,
            'archive_sha256': digest, 'byte_length': size}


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


def emit_sha256sums(rows):
    """Return deterministic GNU SHA256SUMS bytes for the manifest artifact table."""
    return ''.join('%s  %s\n' % (rows[name][1], name) for name in sorted(rows)).encode('utf-8')


def _external_read(value, maximum, exact=None):
    path = verified.absolute_path(value)
    verified.component(path.name)
    with verified.Directory.open(path.parent) as parent:
        return verified._read_snapshot(parent, path.name, maximum, exact=exact)


def _json_bytes(data, label):
    try:
        return json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, RecursionError):
        raise ValueError('unsupported metadata encoding or nesting: ' + label) from None


def _validate_member(entry, rows):
    name = entry.filename
    verified._parts(name)
    require(name not in RESERVED_NAMES, 'reserved archive member path')
    require(name in rows, 'unindexed archive member')
    require(not entry.is_dir(), 'directory archive member')
    require(entry.flag_bits & 0x1 == 0, 'encrypted archive member')
    require(entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
            'unsupported archive compression')
    mode = (entry.external_attr >> 16) & 0o170000
    require(mode in (0, stat.S_IFREG), 'linked or special archive member')
    require(entry.file_size == rows[name][0], 'archive member size differs from manifest')


def _verify_zip_stream(stream, rows):
    with zipfile.ZipFile(stream) as archive:
        entries = archive.infolist()
        require(0 < len(entries) <= MAX_ARCHIVE_MEMBERS, 'invalid archive member count')
        members = {}
        folded = set()
        for entry in entries:
            _validate_member(entry, rows)
            name = entry.filename
            require(name not in members, 'duplicate archive member')
            require(name.lower() not in folded, 'case-colliding archive member')
            members[name] = entry
            folded.add(name.lower())
        require(set(members) == set(rows), 'archive member set differs from manifest')
        for name in sorted(members):
            expected_size, expected_hash = rows[name]
            ceiling = verified.class_budget(name, verified.MAX_ARTIFACT_BYTES)
            require(expected_size <= ceiling, 'artifact exceeds class byte budget')
            digest = hashlib.sha256()
            total = 0
            with archive.open(members[name]) as data:
                while True:
                    chunk = data.read(min(64 * 1024, expected_size - total + 1))
                    if not chunk:
                        break
                    total += len(chunk)
                    require(total <= expected_size, 'archive member exceeds declared length')
                    digest.update(chunk)
            require(total == expected_size, 'archive member shorter than declared')
            require(digest.hexdigest() == expected_hash, 'archive member SHA-256 mismatch')
    return len(members)


def verify_archive(archive_value, manifest, declared=None):
    """Verify a ZIP bundle's bytes and members against one manifest."""
    rows = manifest_rows(manifest)
    info = declared if declared is not None else bundle_info(manifest)
    path = verified.absolute_path(archive_value)
    verified.component(path.name)
    try:
        with verified.Directory.open(path.parent) as parent:
            with parent.file(path.name) as stream:
                file_size = os.fstat(stream.fileno()).st_size
                require(0 < file_size <= MAX_ARCHIVE_BYTES, 'invalid archive byte length')
                exact = None
                if info['status'] == 'DECLARED':
                    require(file_size == info['byte_length'],
                            'archive byte length differs from manifest')
                    exact = info['byte_length']
                digest = hashlib.sha256()
                consumed = 0
                for block in verified.bounded_chunks(stream, MAX_ARCHIVE_BYTES, exact=exact):
                    digest.update(block)
                    consumed += len(block)
                archive_digest = digest.hexdigest()
                if info['status'] == 'DECLARED':
                    require(archive_digest == info['archive_sha256'],
                            'archive SHA-256 differs from manifest')
                stream.seek(0)
                _verify_zip_stream(stream, rows)
    except ValueError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile,
            RuntimeError, EOFError, zlib.error):
        raise ValueError('missing or unsafe reference bundle archive') from None
    return {'archive_sha256': archive_digest, 'byte_length': consumed,
            'files_expected': len(rows), 'files_verified': len(rows),
            'bytes_verified': sum(size for size, _ in rows.values()),
            'artifact_bundle': info['status']}


def parse_sidecar(data):
    """Parse one `<sha256>  <name>` sidecar row."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('malformed sidecar encoding') from None
    lines = [line for line in text.splitlines() if line]
    require(len(lines) == 1, 'sidecar must have exactly one row')
    line = lines[0]
    require(len(line) > 66 and line[64:66] in ('  ', ' *'), 'malformed sidecar row')
    digest, name = line[:64], line[66:]
    require(HEX64.fullmatch(digest) is not None, 'invalid sidecar digest')
    verified._parts(name)
    require('@' not in name, 'credentials in sidecar path')
    return digest, name


def check_sidecar(data, declared):
    """Match a bundle.sha256 sidecar to the declared archive."""
    require(declared['status'] == 'DECLARED', 'no declared artifact_bundle for sidecar')
    digest, name = parse_sidecar(data)
    require(digest == declared['archive_sha256'], 'sidecar SHA-256 differs from manifest')
    require(name.rsplit('/', 1)[-1] == declared['archive_path'].rsplit('/', 1)[-1],
            'sidecar name differs from archive basename')
    return {'sidecar': 'VERIFIED'}


def verify_root(root, rows):
    """Require a root directory to hold exactly the manifest artifacts, byte-exact."""
    try:
        with verified.Directory.open(root) as directory:
            verified._check_inventory(directory, _inventory_tree(rows))
            total = 0
            for name, (size, digest) in rows.items():
                actual = verified._hash_artifact(
                    directory, name,
                    verified.class_budget(name, verified.MAX_ARTIFACT_BYTES), exact=size)
                require(actual == digest, 'root artifact SHA-256 mismatch')
                total += size
    except ValueError:
        raise
    except (OSError, RuntimeError):
        raise ValueError('missing or unsafe corpus root') from None
    return {'files_verified': len(rows), 'bytes_verified': total}


def build_bundle(root, manifest, archive_out, sidecar_out=None, sums_out=None):
    """Build a deterministic ZIP bundle from an already verified artifact root."""
    rows = manifest_rows(manifest)
    verified_root = verify_root(root, rows)
    output = verified.absolute_path(archive_out)
    verified.component(output.name)
    destinations = [output]
    for extra in (sidecar_out, sums_out):
        if extra is not None:
            path = verified.absolute_path(extra)
            verified.component(path.name)
            destinations.append(path)
    keys = [os.path.normcase(os.path.abspath(path)) for path in destinations]
    require(len(set(keys)) == len(keys), 'bundle outputs must be distinct')
    try:
        for path in destinations:
            with verified.Directory.open(path.parent) as parent:
                parent.require_absent(path.name)
        with verified.Directory.open(output.parent) as parent:
            with parent.file(output.name, create=True) as raw:
                with zipfile.ZipFile(raw, 'w', compression=zipfile.ZIP_DEFLATED,
                                     allowZip64=True) as archive:
                    with verified.Directory.open(root) as directory:
                        for name in sorted(rows):
                            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                            info.compress_type = zipfile.ZIP_DEFLATED
                            info.create_system = 3
                            info.external_attr = 0o100644 << 16
                            size = rows[name][0]
                            with archive.open(info, 'w') as target:
                                with verified._open_artifact(directory, name) as source:
                                    for block in verified.bounded_chunks(
                                            source,
                                            verified.class_budget(
                                                name, verified.MAX_ARTIFACT_BYTES),
                                            exact=size):
                                        target.write(block)
                raw.flush()
                os.fsync(raw.fileno())
            with verified.Directory.open(output.parent) as reader:
                with reader.file(output.name) as stream:
                    archive_size = os.fstat(stream.fileno()).st_size
                require(0 < archive_size <= MAX_ARCHIVE_BYTES,
                        'invalid archive byte length')
                archive_sha = verified._hash_artifact(
                    reader, output.name, MAX_ARCHIVE_BYTES, exact=archive_size)
            if sidecar_out is not None:
                side = verified.absolute_path(sidecar_out)
                verified.component(side.name)
                with verified.Directory.open(side.parent) as side_parent:
                    side_parent.publish(
                        side.name,
                        ('%s  %s\n' % (archive_sha, output.name)).encode('utf-8'))
            if sums_out is not None:
                sums_path = verified.absolute_path(sums_out)
                verified.component(sums_path.name)
                with verified.Directory.open(sums_path.parent) as sums_parent:
                    sums_parent.publish(sums_path.name, emit_sha256sums(rows))
    except ValueError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile,
            RuntimeError, EOFError, zlib.error):
        raise ValueError('cannot build reference bundle archive') from None
    return {'files_built': verified_root['files_verified'],
            'bytes_built': verified_root['bytes_verified'],
            'archive_sha256': archive_sha,
            'byte_length': archive_size,
            'sidecar': 'WRITTEN' if sidecar_out is not None else 'NOT_REQUESTED',
            'sha256sums': 'WRITTEN' if sums_out is not None else 'NOT_REQUESTED'}


def _git(root, arguments):
    try:
        result = subprocess.run(['git', '-C', str(root), *arguments],
                                check=False, capture_output=True,
                                timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('git query failed') from None
    require(result.returncode == 0, 'git query failed')
    require(len(result.stdout) <= MAX_GIT_OUTPUT_BYTES, 'git query output exceeds bound')
    return result.stdout


def _git_ignored(root, relative):
    verified._parts(relative)
    try:
        result = subprocess.run(
            ['git', '-C', str(root), 'check-ignore', '-q', '--', relative],
            check=False, capture_output=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('git query failed') from None
    require(result.returncode in (0, 1), 'git query failed')
    return result.returncode == 0


def check_repo(repo_root):
    """Require only the five small metadata files under tests/reference_corpus/."""
    root = verified.absolute_path(repo_root)
    raw = _git(root, ['ls-files', '-z', '--', CORPUS_DIR])
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('malformed git tracked-file list') from None
    require(text == '' or text.endswith('\0'), 'malformed git tracked-file list')
    tracked = sorted(item for item in text.split('\0') if item)
    expected = sorted(CORPUS_DIR + '/' + name for name in ALLOWED_TRACKED)
    require(tracked == expected,
            'tracked corpus files differ from the small-file allowlist')
    files = {}
    total = 0
    with verified.Directory.open(root) as directory:
        for name in ALLOWED_TRACKED:
            data = verified._read_snapshot(
                directory, CORPUS_DIR + '/' + name, MAX_TRACKED_FILE_BYTES)
            require(len(data) <= MAX_TRACKED_FILE_BYTES,
                    'tracked metadata exceeds per-file budget')
            total += len(data)
            require(total <= MAX_TRACKED_TOTAL_BYTES,
                    'tracked metadata exceeds total budget')
            files[name] = {'bytes': len(data), 'sha256': verified.sha(data)}
        manifests = {}
        for name in MANIFEST_NAMES:
            data = verified._read_snapshot(
                directory, CORPUS_DIR + '/' + name, verified.MAX_METADATA_BYTES)
            manifest = _json_bytes(data, name)
            manifests[name] = {'rows': manifest_rows(manifest),
                               'bundle': bundle_info(manifest),
                               'sha256': verified.sha(data)}
            require(files[name]['sha256'] == manifests[name]['sha256'],
                    'tracked manifest hash changed')
        provenance_data = verified._read_snapshot(
            directory, CORPUS_DIR + '/' + PROVENANCE_NAME, verified.MAX_METADATA_BYTES)
        provenance = _json_bytes(provenance_data, PROVENANCE_NAME)
        require(isinstance(provenance, dict) and isinstance(provenance.get('files'), list),
                'invalid import provenance')
        pins = {}
        for item in provenance['files']:
            require(isinstance(item, dict), 'invalid import provenance entry')
            rel, digest = item.get('path'), item.get('sha256')
            verified._parts(rel)
            require(rel.startswith(CORPUS_DIR + '/'),
                    'import provenance path outside corpus directory')
            require('@' not in rel, 'credentials in import provenance path')
            require(isinstance(digest, str) and HEX64.fullmatch(digest) is not None,
                    'invalid import provenance pin')
            require(rel not in pins, 'duplicate import provenance pin')
            pins[rel] = digest
        for name in MANIFEST_NAMES:
            rel = CORPUS_DIR + '/' + name
            require(pins.get(rel) == manifests[name]['sha256'],
                    'imported manifest pin changed: ' + name)
        require(CORPUS_DIR + '/manifest.schema.json' in pins,
                'schema import pin missing')
        generator = provenance.get('portable_generator')
        require(isinstance(generator, dict) and generator.get('path') == GENERATOR_PATH,
                'invalid portable generator provenance')
        gen_digest = generator.get('sha256')
        require(isinstance(gen_digest, str) and HEX64.fullmatch(gen_digest) is not None,
                'invalid portable generator pin')
        actual_generator = verified._hash_artifact(
            directory, GENERATOR_PATH, verified.MAX_METADATA_BYTES)
        require(actual_generator == gen_digest, 'portable generator pin changed')
        for rel in IGNORED_SAMPLES:
            require(_git_ignored(root, rel), 'local bundle path is not ignored: ' + rel)
        artifacts = sum(len(item['rows']) for item in manifests.values())
        manifested_bytes = sum(size for item in manifests.values()
                              for size, _ in item['rows'].values())
        for name, item in manifests.items():
            if item['bundle']['status'] == 'DECLARED':
                require(_git_ignored(root, item['bundle']['archive_path']),
                        'declared archive path is not ignored: ' + name)
        require(artifacts > 0, 'no manifested artifacts')
        require(total * 100 <= manifested_bytes,
                'tracked metadata exceeds 1% of manifested artifact bytes')
    return {'tracked_files': list(ALLOWED_TRACKED),
            'tracked_bytes': total,
            'tracked_sha256': {name: files[name]['sha256'] for name in ALLOWED_TRACKED},
            'manifested_artifacts': artifacts,
            'manifested_bytes': manifested_bytes,
            'tracked_parts_per_million': (total * 1_000_000) // manifested_bytes,
            'import_provenance': 'VERIFIED',
            'ignored_local_paths': list(IGNORED_SAMPLES)}


def load_committed(manifest_dir, names=MANIFEST_NAMES):
    """Load committed manifests and validate artifacts plus bundle metadata."""
    loaded = {}
    with verified.Directory.open(manifest_dir) as directory:
        for name in names:
            verified._parts(name)
            require('/' not in name, 'manifest name must not contain a directory')
            data = verified._read_snapshot(directory, name, verified.MAX_METADATA_BYTES)
            manifest = _json_bytes(data, name)
            loaded[name] = {'sha256': verified.sha(data), 'manifest': manifest,
                            'rows': manifest_rows(manifest),
                            'bundle': bundle_info(manifest)}
    return loaded


def _entry(name, item):
    return {'name': name, 'sha256': item['sha256'],
            'artifacts': len(item['rows']),
            'bytes': sum(size for size, _ in item['rows'].values()),
            'artifact_bundle': item['bundle']['status']}


def run(manifest_dir, repo_root=None, manifest_name=None, archive=None,
        sums=None, sidecar=None, emit_sums=None, build_root=None,
        archive_out=None, sidecar_out=None, sums_out=None):
    """Return a JSON-safe report; never include a local filesystem path."""
    limitations = [
        'File lengths and SHA-256 only; decoded pixels, build provenance and encoder identity are not verified.',
        'No Windows CNG, CUDA runtime, encoder binary or private corpus value was used.',
        'Integrity evidence against the committed manifest; not a VC-5 conformance or GoPro compatibility claim.',
    ]
    selected = manifest_name or DEFAULT_MANIFEST
    require(selected in MANIFEST_NAMES, 'unknown manifest name')
    operations = (archive, sums, sidecar, emit_sums, build_root)
    require(sum(value is not None for value in operations) <= 1,
            'select one bundle operation')
    require((archive_out is not None) == (build_root is not None),
            '--build-root and --archive-out are required together')
    require(sidecar_out is None or build_root is not None,
            '--sidecar-out requires --build-root')
    require(sums_out is None or build_root is not None,
            '--sums-out requires --build-root')
    single = archive is not None or sums is not None or sidecar is not None or \
        emit_sums is not None or build_root is not None
    names = (selected,) if single else MANIFEST_NAMES
    loaded = load_committed(manifest_dir, names)
    repo = check_repo(repo_root) if repo_root is not None else None
    report = {'scope': 'reference-corpus bundle and repository-boundary consistency; not codec conformance',
              'manifests': [_entry(name, loaded[name]) for name in names]}
    artifact_bytes = sum(_entry(name, loaded[name])['bytes'] for name in names)
    report['manifests_total_artifacts'] = sum(len(loaded[name]['rows']) for name in names)
    report['manifests_total_bytes'] = artifact_bytes
    if repo is not None:
        report['repo'] = repo
    if build_root is not None:
        report['mode'] = 'build'
        report['bundle_build'] = build_bundle(build_root, loaded[selected]['manifest'],
                                              archive_out, sidecar_out, sums_out)
        report['bytes_status'] = 'VERIFIED'
        report['limitations'] = ['Built from an already verified root: only the manifest artifact set was packaged.',
                                 'The built archive was not hashed against a pre-existing declared artifact_bundle.'] + limitations
    elif archive is not None:
        report['mode'] = 'archive'
        report['archive'] = verify_archive(archive, loaded[selected]['manifest'],
                                           loaded[selected]['bundle'])
        report['bytes_status'] = 'VERIFIED'
        report['limitations'] = limitations
    elif sums is not None:
        report['mode'] = 'sums'
        data = _external_read(sums, verified.MAX_INDEX_BYTES)
        report['sha256sums'] = 'VERIFIED'
        report['sha256sums_rows'] = len(check_sha256sums(data, loaded[selected]['rows']))
        report['bytes_status'] = 'PENDING'
        report['limitations'] = ['SHA256SUMS consistency only; extracted artifact bytes were not read.'] + limitations
    elif emit_sums is not None:
        report['mode'] = 'emit-sums'
        data = emit_sha256sums(loaded[selected]['rows'])
        output = verified.absolute_path(emit_sums)
        verified.component(output.name)
        with verified.Directory.open(output.parent) as parent:
            parent.publish(output.name, data)
        report['sha256sums'] = 'WRITTEN'
        report['sha256sums_rows'] = len(loaded[selected]['rows'])
        report['sha256sums_sha256'] = verified.sha(data)
        report['bytes_status'] = 'PENDING'
        report['limitations'] = ['SHA256SUMS emitted for a restore root; artifact bytes were not read.'] + limitations
    elif sidecar is not None:
        report['mode'] = 'sidecar'
        data = _external_read(sidecar, verified.MAX_INDEX_BYTES)
        report['sidecar'] = check_sidecar(data, loaded[selected]['bundle'])
        report['bytes_status'] = 'PENDING'
        report['limitations'] = ['Sidecar consistency only; archive bytes were not read.'] + limitations
    else:
        report['mode'] = 'metadata-only'
        report['bytes_status'] = 'PENDING'
        if repo is None:
            report['limitations'] = ['No readable archive or corpus root supplied: artifact bytes are PENDING and NOT verified.',
                                     'Only committed manifest and optional repository-boundary consistency was checked.'] + limitations
        else:
            report['limitations'] = ['Repository boundary checked without a readable archive or corpus root: artifact bytes are PENDING.',
                                     'Tracked metadata size and provenance pins were checked; raw corpus bytes were not read.'] + limitations
    return report


def _write_report(value, report):
    output = verified.absolute_path(value)
    verified.component(output.name)
    encoded = (json.dumps(report, indent=2, sort_keys=True) + chr(10)).encode('utf-8')
    with verified.Directory.open(output.parent) as parent:
        parent.require_absent(output.name)
        parent.publish(output.name, encoded)


def _print_pass(report):
    manifests = report['manifests']
    prefix = 'PASS reference bundle metadata: %d manifest(s), %d artifacts; archive bytes %s' % (
        len(manifests), report['manifests_total_artifacts'], report['bytes_status'])
    print(prefix)
    if 'repo' in report:
        repo = report['repo']
        print('PASS repository boundary: %d tracked files, %d bytes vs %d manifested bytes; %d parts per million; provenance %s' % (
            len(repo['tracked_files']), repo['tracked_bytes'], repo['manifested_bytes'],
            repo['tracked_parts_per_million'], repo['import_provenance']))
    if report['mode'] == 'archive':
        value = report['archive']
        print('PASS reference bundle archive: %d/%d files, %d bytes; archive SHA-256 %s; artifact_bundle %s' % (
            value['files_verified'], value['files_expected'], value['bytes_verified'],
            value['archive_sha256'], value['artifact_bundle']))
    elif report['mode'] == 'sums':
        print('PASS SHA256SUMS verification: %d rows' % report['sha256sums_rows'])
    elif report['mode'] == 'emit-sums':
        print('PASS SHA256SUMS written: %d rows; SHA-256 %s' % (
            report['sha256sums_rows'], report['sha256sums_sha256']))
    elif report['mode'] == 'sidecar':
        print('PASS bundle sidecar: %s' % report['sidecar']['sidecar'])
    elif report['mode'] == 'build':
        value = report['bundle_build']
        print('PASS reference bundle built: %d files, %d bytes; archive SHA-256 %s; sidecar %s; SHA256SUMS %s' % (
            value['files_built'], value['bytes_built'], value['archive_sha256'],
            value['sidecar'], value['sha256sums']))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest-dir', default=str(
        Path(__file__).resolve().parents[1] / 'tests' / 'reference_corpus'),
        help='directory holding the committed manifests')
    parser.add_argument('--manifest', choices=MANIFEST_NAMES,
                        help='manifest for a single-bundle operation (default: manifest.json)')
    parser.add_argument('--repo-root', help='repository root for tracked-file boundary checks')
    parser.add_argument('--archive', help='ZIP bundle to verify against the manifest')
    parser.add_argument('--sums', help='GNU SHA256SUMS file to check against the manifest')
    parser.add_argument('--emit-sums', help='write GNU SHA256SUMS for the manifest (must not exist)')
    parser.add_argument('--sidecar', help='bundle.sha256 sidecar to check against the manifest')
    parser.add_argument('--build-root', help='verified artifact root to pack deterministically')
    parser.add_argument('--archive-out', help='destination ZIP for --build-root (must not exist)')
    parser.add_argument('--sidecar-out', help='optional bundle.sha256 output for --build-root')
    parser.add_argument('--sums-out', help='optional SHA256SUMS output for --build-root')
    parser.add_argument('--output', help='optional JSON report destination (must not exist)')
    args = parser.parse_args(argv)
    try:
        report = run(args.manifest_dir, args.repo_root, args.manifest, args.archive,
                     args.sums, args.sidecar, args.emit_sums, args.build_root,
                     args.archive_out, args.sidecar_out, args.sums_out)
        if args.output is not None:
            _write_report(args.output, report)
        _print_pass(report)
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError,
            zipfile.BadZipFile, zlib.error):
        # Deliberately do not echo exceptions: OS diagnostics may contain private paths.
        print('FAIL reference bundle check (missing/changed/unsupported evidence); no report written',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
