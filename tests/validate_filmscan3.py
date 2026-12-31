#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Test actual autonomous CPU FilmScan3 samples; no manifest tables enter encoder."""
import argparse
import math
import os
import struct
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import reference_sample as sample
import validate_windows_reference as gate
from validate_standalone import avi
from validation_support import parse_geometry, portable_command, p10_samples, require, integer, hex_digest


MAX_READ_CHUNK = 1 << 20


def read_extent(path, length, digest, label):
    """Read one pinned corpus sample within the extent its manifest declared.

    The path is opened once, so the length that is checked describes the bytes
    that are returned. Legitimate short reads are accumulated, and the only read
    beyond the admitted extent is a single probe byte that is never returned. A
    file shorter than its pin, a longer one and one that grew after the length
    check are refused before the bytes reach a parser or a hash comparison.
    """
    integer(length, 1)
    with path.open('rb') as stream:
        require(os.fstat(stream.fileno()).st_size == length, 'sample length mismatch: ' + label)
        data = bytearray()
        while len(data) < length:
            part = stream.read(min(MAX_READ_CHUNK, length - len(data)))
            if not part:
                break
            data += part
        require(len(data) == length, 'short sample read: ' + label)
        require(not stream.read(1), 'sample grew after its length was checked: ' + label)
    accepted = bytes(data)
    gate.verify_bytes(accepted, digest, length, label)
    return accepted


class GeometryNotValidated(ValueError):
    """The requested geometry has no frame in the selected manifest."""


def load_trace(text):
    """Reject ambiguous JSON and require the encoder's exact trace envelope."""
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate trace key')
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError('nonstandard trace constant')

    try:
        result = json.loads(text, object_pairs_hook=unique_pairs, parse_constant=reject_constant)
        require(type(result) is dict and set(result) == {'profile', 'frames'} and
                result['profile'] == 'filmscan3' and type(result['frames']) is list,
                'invalid trace envelope')
    except (ValueError, TypeError, RecursionError):
        raise ValueError('invalid encoder trace JSON') from None
    return result['frames']


def validate_trace(trace, expected):
    require(type(trace) is list and type(expected) is list and bool(expected),
            'empty or invalid encoder trace inventory')
    keys = {'frame_index', 'fs_rate_limiter', 'previous_sample_bytes',
            'fs_overbitrate', 'sample_bytes', 'quant', 'scale', 'coefficient_hash', 'coefficient_fnv64'}
    for row in trace:
        require(type(row) is dict and set(row) == keys, 'invalid encoder trace fields')
        for key in ('frame_index', 'fs_rate_limiter', 'previous_sample_bytes', 'fs_overbitrate'):
            integer(row[key])
        require(row['fs_overbitrate'] == 0, 'FilmScan3 overbitrate state must be zero')
        integer(row['sample_bytes'], 1)
        require(row['coefficient_hash'] == 'full', 'full coefficient hashes required')
        for key in ('quant', 'scale'):
            require(type(row[key]) is list and len(row[key]) == 36, 'invalid trace table')
            for value in row[key]:
                integer(value, 1, 32768)
        require(type(row['coefficient_fnv64']) is list and len(row['coefficient_fnv64']) == 30,
                'invalid trace coefficient inventory')
        for value in row['coefficient_fnv64']:
            hex_digest(value, 16)
    require(len(trace) == len(expected), 'missing encoder trace frames')
    for frame, actual in zip(expected, trace):
        for key in ('frame_index', 'fs_rate_limiter', 'previous_sample_bytes', 'quant', 'scale'):
            require(actual[key] == frame[key], 'encoder state/table mismatch')
        require(actual['coefficient_fnv64'] == [b['sdk_coeff_fnv64'] for b in frame['bands']],
                'production coefficient mismatch')


def run_quiet(arguments):
    subprocess.run(arguments, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cmake_version():
    lines = subprocess.check_output(['cmake', '--version'], text=True,
                                    stderr=subprocess.DEVNULL).splitlines()
    first = lines[0] if lines else ''
    return first if re.fullmatch(r'cmake version [0-9]+(?:\.[0-9]+){1,3}', first) else 'NOT_RECORDED'


PROVENANCE_TIMEOUT = 10
_GIT_OVERRIDE_ENVIRONMENT = frozenset({
    'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY',
    'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_COMMON_DIR', 'GIT_NAMESPACE',
    'GIT_CEILING_DIRECTORIES', 'GIT_DISCOVERY_ACROSS_FILESYSTEM',
    'GIT_REPLACE_REF_BASE', 'GIT_CONFIG', 'GIT_CONFIG_PARAMETERS',
    'GIT_CONFIG_COUNT', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM',
    'GIT_CONFIG_NOSYSTEM',
})


def git_environment():
    """Return the environment without inherited Git location or config overrides."""
    return {key: value for key, value in os.environ.items()
            if key not in _GIT_OVERRIDE_ENVIRONMENT
            and not key.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_'))}


def _same_checkout_root(reported, root):
    try:
        path = Path(reported)
        if not reported or not path.is_absolute():
            return False
        return os.path.normcase(str(path.resolve())) == os.path.normcase(str(root.resolve()))
    except (OSError, ValueError):
        return False


def source_provenance():
    """Record the validation checkout's commit and dirty state without git output.

    This identifies the checkout that contains gate.ROOT, not the build
    provenance of independently supplied probe or encoder binaries. Missing
    git, a nested export inside another repository, a mismatched top level,
    inherited Git overrides, a probe timeout, a decode failure or an
    unqualified commit yields the fixed NOT_RECORDED sentinel for both fields
    instead of raw command or exception text.
    """
    environment = git_environment()
    root = gate.ROOT

    def git(*arguments):
        return subprocess.check_output(['git', '-C', str(root), *arguments], text=True,
                                       encoding='utf-8', errors='replace', env=environment,
                                       stderr=subprocess.DEVNULL, timeout=PROVENANCE_TIMEOUT)

    try:
        top = git('rev-parse', '--show-toplevel').strip()
        if not _same_checkout_root(top, root):
            return 'NOT_RECORDED', 'NOT_RECORDED'
        commit = git('rev-parse', 'HEAD').strip()
        if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit):
            return 'NOT_RECORDED', 'NOT_RECORDED'
        status = git('status', '--porcelain', '--untracked-files=all')
    except (OSError, subprocess.SubprocessError, ValueError):
        return 'NOT_RECORDED', 'NOT_RECORDED'
    return commit, bool(status.strip())


def compare_run(probe, encoder, manifest, corpus, directory, ffmpeg=None, inject=False, cpu_encoder=None, geometry=(1920, 1080)):
    directory.mkdir(parents=True, exist_ok=True)
    # Keep retained inputs/explicit metadata outside the encoder's fresh output
    # transaction. A repeated caller must select a new run, never overwrite its
    # previous generated inputs merely to make another validation pass.
    input_directory = directory / 'inputs'
    input_directory.mkdir(exist_ok=False)
    inputs, metadata, expected = [], bytearray(), []
    run_name = 'tier-a-1080' if any('tier-a-1080/' in a['path'] for a in manifest['artifacts']) else 'sequence-1920x1080'
    for frame in manifest['frames']:
        if (frame['width'], frame['height']) != geometry:
            continue
        path = input_directory/('input_%04d.bgra' % frame['frame_index'])
        gate.checked_input(probe, frame, path, quiet=True)
        expected.append(frame); inputs.append(str(path))
        if inject:
            source = corpus/'frames'/run_name/('frame_%04d' % frame['frame_index'])/'sdk.cfhd'
            raw = read_extent(source, frame['sdk_byte_length'], frame['sdk_sha256'],
                              'SDK original before metadata injection')
            parsed = sample.parse_sample(raw)
            records = {v['tag']: raw[v['offset']:v['offset']+v['length']] for v in parsed['metadata_mask_ranges']}
            for key, size in [('TAG_CLIP_GUID', 16), ('TAG_ENCODE_DATE', 10), ('TAG_ENCODE_TIME', 8), ('TAG_TIMECODE', 11)]:
                metadata.extend(records[key][:size])
    if not expected:
        # A requested geometry with no matching manifest frames is an UNCHECKED
        # corpus, never a pass. Reporting success here would claim 4K coverage
        # that was never exercised.
        raise GeometryNotValidated('requested geometry is NOT validated')
    arguments = [str(encoder)]
    if geometry != (1920, 1080):
        arguments += ['--geometry', '%dx%d' % geometry]
    if ffmpeg:
        arguments += ['--reference-yuv']
    if inject:
        path = input_directory/'variable-metadata.raw';path.write_bytes(metadata)
        arguments += ['--metadata-binary', str(path)]
    cpu_options = arguments[1:]
    output = directory/'samples';arguments += [str(output)] + inputs
    run_quiet(arguments)
    trace = load_trace((output/'trace.json').read_text(encoding='utf-8'))
    validate_trace(trace, expected)
    cpu_output = directory/'cpu-samples'
    if cpu_encoder:
        # Identical input paths and explicit metadata; compare raw full packets,
        # independently from SDK-normalized hashes and the mandatory stage audit.
        run_quiet([str(cpu_encoder)] + cpu_options + [str(cpu_output)] + inputs)
        cpu_trace = load_trace((cpu_output/'trace.json').read_text(encoding='utf-8'))
        validate_trace(cpu_trace, expected)
        if cpu_trace != trace:
            raise ValueError('same-input comparison encoder state/tables/30 bands differ')
    results = []
    for frame, actual in zip(expected, trace):
        index = frame['frame_index']
        raw = (output/('frame_%04d.cfhd' % index)).read_bytes()
        if cpu_encoder:
            cpu_raw = (cpu_output/('frame_%04d.cfhd' % index)).read_bytes()
            if raw != cpu_raw:
                first = next((i for i, (a, b) in enumerate(zip(cpu_raw, raw)) if a != b), min(len(raw), len(cpu_raw)))
                raise ValueError('frame %d CPU/Metal full packet differs at byte %d' % (index, first))
        parsed = sample.parse_sample(raw)
        normalized = sample.normalized_sample(raw, parsed, frame['metadata_mask_ranges'])
        if len(raw) != frame['sdk_byte_length'] or actual['sample_bytes'] != len(raw):
            raise ValueError('frame %d actual encoded byte count mismatch' % index)
        row = {'frame_index': index, 'input_sha256': frame['input_sha256'],
               'fs_rate_limiter': actual['fs_rate_limiter'], 'previous_sample_bytes': actual['previous_sample_bytes'],
               'quant': actual['quant'], 'scale': actual['scale'], 'sample_bytes': len(raw),
               'raw_sha256': gate.sha(raw), 'normalized_sha256': gate.sha(normalized),
               'coefficient_hashes_equal': 30, 'framed_payload_hashes_equal': 30,
               'autonomous_state': 'PASS', 'full_normalized_sample': 'PASS'}
        if cpu_encoder:
            row['same_input_cpu_packet_sha256'] = gate.sha(cpu_raw)
            row['same_input_full_raw_packet_equal'] = True
        if corpus:
            original = read_extent(corpus/'frames'/run_name/('frame_%04d' % index)/'sdk.cfhd',
                                   frame['sdk_byte_length'], frame['sdk_sha256'], 'original SDK sample')
            reference, reference_normalized = sample.verify_sample(original, frame, 'sdk')
            if normalized != reference_normalized:
                first = next((i for i, (a, b) in enumerate(zip(normalized, reference_normalized)) if a != b), min(len(normalized), len(reference_normalized)))
                offset=first//4*4
                words=(struct.unpack_from('>hH', normalized, offset),struct.unpack_from('>hH', reference_normalized, offset)) if offset+4<=min(len(normalized),len(reference_normalized)) else None
                raise ValueError('frame %d normalized full-sample byte mismatch at %d; actual/expected tag words=%s' % (index, first, words))
            if any(a['framed'] != b['framed'] for a, b in zip(parsed['bands'], reference['bands'])):
                raise ValueError('frame %d actual framed band bytes differ' % index)
            row['actual_normalized_bytes_equal'] = True
            if inject:
                if raw != original:
                    raise ValueError('frame %d identical metadata but original sample bytes differ' % index)
                row['raw_sample_with_explicit_variable_metadata'] = 'PASS'
        sample.verify_sample(raw, frame, 'sdk')
        if ffmpeg and index in (0, 3, 6, 13):
            # 422 10-bit stores 4 bytes per pixel: 2 Y + 1 Cb + 1 Cr per pair? No --
            # yuv422p10le is 2 samples Y per 2 pixels plus 1 Cb + 1 Cr per pair,
            # which is exactly 2 samples (4 bytes) per pixel. Derive from the
            # geometry actually requested; hard-coding 1920x1080 here silently
            # checked a 4K frame against a 1080p size.
            packet = output/('frame_%04d.avi' % index);packet.write_bytes(avi(raw, geometry[0], geometry[1]))
            decoded = output/('frame_%04d.yuv' % index)
            run_quiet([str(ffmpeg), '-v', 'error', '-xerror', '-y', '-i', str(packet), '-frames:v', '1', '-pix_fmt', 'yuv422p10le', '-f', 'rawvideo', str(decoded)])
            expected_bytes = geometry[0] * geometry[1] * 4
            with decoded.open('rb') as stream:
                decoded_bytes = stream.read(expected_bytes + 1)
            with (output/('frame_%04d.reference.yuv' % index)).open('rb') as stream:
                reference_bytes = stream.read(expected_bytes + 1)
            actual_pixels = p10_samples(decoded_bytes, *geometry)
            reference_pixels = p10_samples(reference_bytes, *geometry)
            square=sum((int(a)-int(b))**2 for a,b in zip(actual_pixels, reference_pixels))
            psnr=10*math.log10(1023.0**2*len(actual_pixels)/square) if square else None
            if psnr is not None and psnr <= 35:
                raise ValueError('FS3 decoded p10 PSNR does not exceed 35 dB: '+str(psnr))
            row['external_ffmpeg'] = 'PASS';row['decoded_sha256'] = gate.sha(decoded_bytes)
            row['yuv_p10_psnr_db'] = psnr

        results.append(row)
    return {'profile': 'autonomous FilmScan3 CPU, BGRA8 -> YUV422 p10, GOP1',
            'tables_supplied_to_encoder': False, 'reference_headers_supplied_to_encoder': False,
            'variable_metadata_injected': inject, 'frames': results, 'status': 'PASS'}


class FilmScan3ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse may include an unrecognized argument's literal value.
        super().error('invalid FilmScan3 arguments')


def main():
    parser = FilmScan3ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--probe', required=True, type=Path)
    parser.add_argument('--encoder', required=True, type=Path)
    parser.add_argument('--cpu-encoder', type=Path, help='Also compare every full raw packet using exactly the same input bytes and metadata')
    parser.add_argument('--corpus-root', type=Path)
    parser.add_argument('--sequence', action='store_true')
    parser.add_argument('--ffmpeg', type=Path)
    parser.add_argument('--inject-metadata', action='store_true')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--geometry', metavar='WIDTHxHEIGHT', default='1920x1080',
                        help='Frame geometry to validate (default 1920x1080)')
    args = parser.parse_args()
    try:
        args.geometry = parse_geometry(args.geometry)
    except ValueError as error:
        parser.exit(2, f'{error}\n')
    if args.inject_metadata and not args.corpus_root:
        parser.exit(2, 'explicit metadata injection requires verified actual originals\n')
    source_commit, source_dirty = source_provenance()
    command_template = portable_command('validate_filmscan3.py', sys.argv[1:])
    name = 'phase3a_1080p_120_manifest.json' if args.sequence else 'manifest.json'
    manifest = gate.load_manifest(gate.CORPUS/name)
    if args.corpus_root:
        inventory = gate.inspect_inventory(manifest, args.corpus_root)
        if inventory['status'] != 'PASS':
            raise ValueError('required real binary corpus incomplete')
    else:
        inventory = {'status': 'PENDING', 'meaning': 'manifest hashes only; no actual Windows bytes supplied'}
    with tempfile.TemporaryDirectory(prefix='hypercine-fs3-production-') as tmp:
        directory = (args.output_dir or Path(tmp)).resolve()
        result = compare_run(args.probe, args.encoder, manifest, args.corpus_root, directory, args.ffmpeg, args.inject_metadata, args.cpu_encoder, args.geometry)
    result.update({'copyright': 'Copyright (c) 2026 HyperCine Contributors.', 'license': 'MIT OR Apache-2.0',
                   'source_commit': source_commit, 'source_dirty': source_dirty,
                   'manifest': name, 'inventory': inventory, 'machine': platform.platform(), 'architecture': platform.machine(),
                   'encoder_sha256': gate.sha(args.encoder.read_bytes()),
                   'probe_sha256': gate.sha(args.probe.read_bytes()),
                   'ffmpeg_sha256': gate.sha(args.ffmpeg.read_bytes()) if args.ffmpeg else 'NOT_USED',
                   'tool_identity_scope': 'post-run file hashes; executable snapshots are not bound',
                   'same_input_cpu_encoder_sha256': 'NOT_USED',
                   'compiler': gate.compiler_info(),
                   'cmake': cmake_version(),
                   'sources': [{'path': name, 'sha256': gate.sha((gate.ROOT/name).read_bytes())}for name in
                               ['include/hypercine/filmscan3.h','src/cpu/filmscan3_frontend.cpp','src/core/filmscan3_encoder.cpp',
                                'src/cpu/wavelet_cpu.cpp','src/cpu/standalone_frontend.cpp','src/core/standalone_encoder.cpp',
                                'src/core/standalone_codebook.h','tools/hypercine_encode_filmscan3.cpp','tests/validate_filmscan3.py',
                                'tests/validate_windows_reference.py','tests/validation_support.py']],
                   'command_template': command_template,
                   'windows_gopro_decoder': 'PENDING: actual one-worker Windows test required',
                   'unquantized_windows_intermediates': 'PENDING: Windows stage dumps not supplied'})
    if args.cpu_encoder:
        for name in ['src/core/filmscan3_backend.h', 'src/core/filmscan3_backend.cpp',
                     'src/metal/filmscan3.metal', 'src/metal/filmscan3_metal.mm',
                     'tests/metal_audit.h']:
            result['sources'].append({'path': name, 'sha256': gate.sha((gate.ROOT/name).read_bytes())})
        result['same_input_cpu_encoder_sha256'] = gate.sha(args.cpu_encoder.read_bytes())
        result['same_input_full_raw_packets_equal'] = len(result['frames'])
        result['profile'] = 'autonomous FilmScan3 with same-input CPU/Metal packet comparison'
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True);args.report.write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps({'frames': len(result['frames']), 'autonomous_tables_and_state': 'PASS',
                      'full_normalized_samples': 'PASS', 'actual_windows_bytes': inventory['status'],
                      'explicit_metadata_raw_identity': args.inject_metadata}))


if __name__ == '__main__':
    try:
        main()
    except GeometryNotValidated:
        print('FAIL: requested geometry is NOT validated', file=sys.stderr);raise SystemExit(1)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError):
        print('FAIL: FilmScan3 validation failed', file=sys.stderr);raise SystemExit(1)
