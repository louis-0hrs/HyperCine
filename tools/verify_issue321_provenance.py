# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Check retained Windows #321 artifacts; optionally replay 25 bounded frames.

Private paths and process diagnostics are never included in the report.
Matching artifacts/retained records do not authenticate historical execution.
"""
import argparse
import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys

from p6_output_paths import read_bounded
from verify_windows_sdk_corpus import (
    INDEXES, MAX_ARTIFACT_BYTES, MAX_METADATA_BYTES, MAX_PACKET_BYTES, WINDOWS,
    file_sha, parse_packet, read_verified, require, safe_file, verify_index,
)

# The seven-row session trace of a retained capture is small; this bounds the
# child-process output read, not a CFHD or SDK format maximum.
MAX_TRACE_BYTES = 4 * 1024 * 1024


def read_artifact(path, maximum, encoding=None):
    """One bounded read of a regular, non-linked artifact.

    The bytes returned here are the bytes that a caller must bind; a path that
    is hashed and then re-read can report an identity it never used.
    """
    path = Path(path)
    try:
        require(stat.S_ISREG(os.lstat(path).st_mode), 'missing or linked artifact')
        with path.open('rb') as stream:
            data = read_bounded(stream, maximum)
    except (OSError, RuntimeError):
        # Public helpers historically use ValueError; never leak private paths
        # or symlink-resolution diagnostics from OS errors.
        raise ValueError('missing or unsafe artifact') from None
    return data.decode(encoding) if encoding else data


def read_bound(path, expected, maximum):
    """Return exactly the bytes whose single snapshot is checked here."""
    require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected),
            'invalid artifact SHA-256')
    data = read_artifact(path, maximum)
    require(hashlib.sha256(data).hexdigest() == expected, 'artifact SHA-256 mismatch')
    return data


def bound_file(path, expected, maximum=None):
    """Report the identity of the bytes read, never a later path stat."""
    data = read_bound(path, expected,
                      MAX_ARTIFACT_BYTES if maximum is None else maximum)
    return {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}


def build_record(build, target, source=None, library=None):
    compilers = list((build / 'CMakeFiles').glob('*/CMakeCXXCompiler.cmake'))
    require(len(compilers) == 1, 'ambiguous compiler record')
    compiler = read_artifact(compilers[0], MAX_METADATA_BYTES, 'utf-8')
    version = re.search(r'set\(CMAKE_CXX_COMPILER_VERSION "([0-9.]+)"\)', compiler)
    require(version is not None and 'set(CMAKE_CXX_COMPILER_ID "MSVC")' in compiler,
            'unsupported compiler record')
    prefix = 'upstream/' if target == 'CFHDCodecStatic' else ''
    records = list(build.glob(prefix + target + '.dir/Release/*.tlog/CL.command.1.tlog'))
    require(len(records) == 1, 'ambiguous compile record')
    commands = read_artifact(records[0], MAX_METADATA_BYTES, 'utf-16')
    # Fixed tokens only: never emit command lines or paths from retained logs.
    candidates = ('/O2', '/Ob2', '/MD', '/MT', '/GL', '/Zi', '/std:c++17',
                  '/arch:AVX2', '/arch:AVX512')
    flags = [f for f in candidates if re.search(re.escape(f) + r'(?=\s|$)', commands)]
    link = records[0].with_name('link.command.1.tlog')
    if not link.is_file():
        link = records[0].with_name('Lib.command.1.tlog')
    require(link.is_file(), 'missing link/archive record')
    if source is not None:
        require(str(source.resolve()).replace('/', '\\').casefold() in
                commands.replace('/', '\\').casefold(), 'compile source record differs')
    if library is not None:
        linked = re.findall(r'"([^"]+)"',
                            read_artifact(link, MAX_METADATA_BYTES, 'utf-16'))
        # Compare Windows record spellings lexically on every host: fold case,
        # separators and parent components on both sides. Resolving only the
        # expected path can rewrite aliases/junctions absent from retained logs.
        # Full-path equality remains required; artifact bytes are bound separately.
        require(ntpath.normcase(ntpath.normpath(str(library))) in
                {ntpath.normcase(ntpath.normpath(p)) for p in linked},
                'link input record differs')
    return {'evidence_class': 'retained_local_records_not_attestation',
            'compiler_id': 'MSVC', 'compiler_version': version.group(1),
            'selected_compile_flags': flags,
            'compiler_record_sha256': file_sha(compilers[0]),
            'compile_record_sha256': file_sha(records[0]),
            'link_or_archive_record_sha256': file_sha(link)}


def compare_packet(actual, original):
    a, b = parse_packet(actual), parse_packet(original)
    require(a['normalized_sha256'] == b['normalized_sha256'], 'replay packet divergence')
    return {'bytes': len(actual), 'raw_equal': actual == original,
            'normalized_sha256': a['normalized_sha256'], 'normalized_equal': True}


def replay(binary, root, sessions, destination, state):
    observations = []
    for session in sessions:
        profile = session['profile']
        frames = session['frames'] if state else session['frames'][:1]
        inputs = [safe_file(root, f['input']) for f in frames]
        for frame, path in zip(frames, inputs):
            bound = bound_file(path, frame['input_sha256'])
            if 'input_byte_length' in frame:
                require(bound['bytes'] == frame['input_byte_length'],
                        'manifest input length mismatch')
        out = destination / profile
        result = subprocess.run([str(binary), str({'low': 1, 'medium': 2, 'high': 3,
                                 'filmscan1': 4}[profile]), str(out), *map(str, inputs)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        require(result.returncode == 0, 'capture replay failed')
        trace = read_artifact(out / 'trace.tsv', MAX_TRACE_BYTES, 'utf-8').splitlines()
        require(len(trace) == len(frames), 'replay trace count mismatch')
        for index, frame in enumerate(frames):
            packet = read_artifact(out / ('frame_%d.cfhd' % index), MAX_PACKET_BYTES)
            # Compare the same bytes whose snapshot is checked here; reading
            # the path again would accept a replacement after the check.
            original = read_bound(safe_file(root, frame['sdk_packet']),
                                  frame['sdk_sha256'], MAX_PACKET_BYTES)
            if 'sdk_byte_length' in frame:
                require(len(original) == frame['sdk_byte_length'],
                        'manifest packet length mismatch')
            row = dict(profile=profile, frame=index, **compare_packet(packet, original))
            fields = trace[index].split('\t')
            require(len(fields) == (6 if state else 3), 'invalid replay trace')
            require(fields[-1] == 'frame_%d.cfhd' % index and
                    int(fields[-3]) == index and int(fields[-2]) == len(packet),
                    'replay trace order/length mismatch')
            if state:
                values = list(map(int, fields[:3]))
                expected = [frame[k] for k in ('sdk_overbitrate_after_encode',
                            'sdk_rate_limiter_after_encode', 'sdk_lastgopbitcount_after_encode')]
                require(values == expected and values[2] == len(packet) * 8,
                        'replay SDK state differs')
                row['sdk_state'] = values
            observations.append(row)
    return observations


def outside_evidence(target, roots):
    """Refuse destinations inside private evidence trees, including path aliases."""
    candidate = Path(target).resolve()
    return all(candidate != root and root not in candidate.parents
               for root in (Path(root).resolve() for root in roots))


def manifest_snapshot(root, rows):
    """Parse only the index-pinned manifest snapshot."""
    data = read_verified(root, 'manifest.json', rows, MAX_METADATA_BYTES)
    try:
        result = json.loads(data.decode('utf-8'))
    except RecursionError:
        raise ValueError('unsupported metadata nesting') from None
    require(isinstance(result, dict), 'expected metadata object')
    return result


def repository_sdk_source():
    """Return the repository's frozen SDK source tree.

    This root is mandatory for every destination check, including a direct
    run() call; it cannot be replaced by --sdk-source-root.
    """
    return (Path(__file__).resolve().parents[1] / 'upstream').resolve()


def protected_sdk_sources(additional=None):
    """Mandatory repository upstream tree plus an optional retained source root."""
    roots = [repository_sdk_source()]
    if additional is not None:
        candidate = Path(additional).resolve()
        if candidate not in roots:
            roots.append(candidate)
    require(all(root.is_dir() for root in roots), 'missing SDK source tree')
    return tuple(roots)


def run(golden, historical, library, replay_dir=None, sdk_source=None):
    # Also enforce this when run() is called directly, not just through CLI.
    evidence = (golden, historical) + protected_sdk_sources(sdk_source)
    if replay_dir is not None:
        require(outside_evidence(replay_dir, evidence),
                'replay inside protected evidence')
    roots = {g: golden / WINDOWS / g for g in INDEXES if g != 'linux-sdk-gaps'}
    indexes = {g: verify_index(root, *INDEXES[g]) for g, root in roots.items()}
    # Interpret the manifest bytes the verified index pins. Re-opening the path
    # would parse a manifest written after inventory verification.
    manifests = {g: manifest_snapshot(root, indexes[g]) for g, root in roots.items()}
    lib_hashes = {m['sdk_static_library_sha256'] for m in manifests.values()}
    require(len(lib_hashes) == 1, 'conflicting library bindings')
    result = {'scope': 'retained Windows artifacts and bounded replay; no conformance claim',
              'indexed_files_verified': sum(map(len, indexes.values())),
              'sdk_library': bound_file(library, lib_hashes.pop()), 'captures': {},
              'limitations': [
                  'Retained records are not a historical build or execution attestation.',
                  'Archive-to-pristine-source reproduction remains NOT_ESTABLISHED.',
                  'Historical generator seed and actual playback cadence remain NOT_MEASURED.',
                  '30 fps is the inspected SDK quantizer fallback, not measured playback.',
                  'Replay covers four first frames and three seven-frame state sequences only.',
                  'No independent pixel decoder, GPU or product qualification.']}
    specs = [('api', 'group-a-sequences', 'sdk_packet_capture', historical / 'build', historical),
             ('state', 'group-c-sdk-state', 'sdk_capture_state',
              historical / 'instrumented/build', historical / 'instrumented')]
    binaries = {}
    for label, group, target, build, source_root in specs:
        source = source_root / (target + '.cpp')
        corpus_source = roots[group] / 'provenance' / source.name
        binary = build / 'Release' / (target + '.exe')
        row = {'binary': bound_file(binary, manifests[group]['capture_binary_sha256']),
               'source': bound_file(source, file_sha(corpus_source)),
               'cmake_recipe': bound_file(source_root / 'CMakeLists.txt',
                                        file_sha(roots[group] / 'provenance/CMakeLists.txt')),
               'build_record': build_record(build, target, source, library)}
        if label == 'api':
            require(manifests['group-b-hysteresis']['capture_binary_sha256'] ==
                    row['binary']['sha256'], 'A/B capture binding mismatch')
        result['captures'][label] = row
        binaries[label] = binary
    result['sdk_build_record'] = build_record(library.parents[2], 'CFHDCodecStatic')
    result['replay'] = {'status': 'NOT_RUN'}
    if replay_dir is not None:
        replay_dir.mkdir(parents=True, exist_ok=False)
        rows = {}
        for label, group in [('api', 'group-a-sequences'), ('state', 'group-c-sdk-state')]:
            rows[label] = replay(binaries[label], roots[group], manifests[group]['sessions'],
                                 replay_dir / label, label == 'state')
        result['replay'] = {'status': 'PASS', 'observations': rows,
                            'frames': sum(map(len, rows.values()))}
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--golden-root', default=os.environ.get('HYPERCINE_GOLDEN_DIR'))
    p.add_argument('--historical-root', required=True)
    p.add_argument('--sdk-library', required=True)
    p.add_argument('--replay-dir', help='new private scratch directory, outside corpus')
    p.add_argument('--sdk-source-root', type=Path, default=None,
                   help='additional read-only SDK source tree; the repository upstream/ '
                        'tree is always protected')
    p.add_argument('--output', required=True)
    a = p.parse_args()
    try:
        require(bool(a.golden_root), 'missing golden root')
        golden = Path(a.golden_root).resolve()
        historical = Path(a.historical_root).resolve()
        library = Path(a.sdk_library).resolve()
        sdk_sources = protected_sdk_sources(a.sdk_source_root)
        output = Path(a.output).resolve()
        replay_dir = Path(a.replay_dir).resolve() if a.replay_dir else None
        # A retained SDK checkout and its frozen source tree are evidence too:
        # never deposit fresh JSON or replay frames under any of these roots,
        # including symlink/relative-path aliases.
        evidence = (golden, historical) + sdk_sources
        require(outside_evidence(output, evidence) and
                (replay_dir is None or outside_evidence(replay_dir, evidence)),
                'output or replay destination overlaps retained evidence')
        require(not output.exists(), 'unsafe or existing report destination')
        report = run(golden, historical, library, replay_dir, a.sdk_source_root)
        with output.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, indent=2, sort_keys=True)
            stream.write('\n')
        print('PASS retained artifact bindings; replay=' + report['replay']['status'])
        return 0
    except (OSError, ValueError, KeyError, TypeError, struct.error, subprocess.SubprocessError):
        print('FAIL provenance audit; no report written', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
