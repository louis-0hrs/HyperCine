#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Check the three SDK-free CUDA encoder build targets without running them.

The legacy CUDA build uses standalone=OFF. Its successful full build therefore
does not compile these targets. This companion consumes the separate build's
cache, compile database, binaries and actual CTest JSON inventory. It makes no
GPU execution or native qualification claim.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import sys

MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
MAX_EXECUTABLE_BYTES = 64 * 1024 * 1024
SOURCE_ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    'encoder_cuda_session_packets': ('test_encoder_cuda_session', 1800),
    'encoder_cuda_native_planes': ('test_encoder_cuda_native_planes', 300),
    'encoder_cuda_profile_matrix': ('test_encoder_cuda_profile_matrix', 1800),
}
CUDA_SOURCES = (
    'src/cuda/filmscan3_cuda_frontend.cpp',
    'src/cuda/wavelet_cuda_reference.cu',
    'src/cuda/wavelet_cuda_optimized.cu',
    'src/cuda/wavelet_cuda_api.cu',
)
REQUIRED_CACHE = {
    'CMAKE_BUILD_TYPE': 'Release',
    'CMAKE_EXPORT_COMPILE_COMMANDS': 'ON',
    'HYPERCINE_BUILD_STANDALONE': 'ON',
    'HYPERCINE_BUILD_UPSTREAM': 'OFF',
    'HYPERCINE_ENABLE_CUDA': 'ON',
    'HYPERCINE_BUILD_TESTS': 'ON',
    'HYPERCINE_BUILD_BENCHMARKS': 'OFF',
}
FORBIDDEN_PROPERTIES = {
    'SKIP_RETURN_CODE', 'SKIP_REGULAR_EXPRESSION', 'PASS_REGULAR_EXPRESSION',
    'WILL_FAIL', 'DISABLED',
}


def read_document(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_DOCUMENT_BYTES + 1)
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise ValueError('inventory document exceeds its byte budget')
    return raw.decode('utf-8')


def executable_digest(path):
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('expected CUDA standalone executable was not built')
    digest = hashlib.sha256()
    remaining = MAX_EXECUTABLE_BYTES
    with path.open('rb') as stream:
        while remaining:
            data = stream.read(min(65536, remaining))
            if not data:
                break
            digest.update(data)
            remaining -= len(data)
        if stream.read(1):
            raise ValueError('CUDA standalone executable exceeds its byte budget')
    if remaining == MAX_EXECUTABLE_BYTES:
        raise ValueError('empty CUDA standalone executable')
    return digest.hexdigest()


def configured_cache(build, source):
    cache = {}
    for line in read_document(build / 'CMakeCache.txt').splitlines():
        if not line or line.startswith(('#', '//')) or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.split(':', 1)[0]
        if key in cache:
            raise ValueError('duplicate CMake cache key')
        cache[key] = value
    for key, expected in REQUIRED_CACHE.items():
        if cache.get(key) != expected:
            raise ValueError('wrong standalone CUDA configuration: ' + key)
    home = cache.get('CMAKE_HOME_DIRECTORY')
    if not home or Path(home).resolve() != source.resolve():
        raise ValueError('standalone CUDA build uses a different source tree')


def command_arguments(entry):
    if 'arguments' in entry:
        args = entry['arguments']
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise ValueError('invalid compile arguments')
        return args
    command = entry.get('command')
    if not isinstance(command, str):
        raise ValueError('missing compile command')
    # This gate belongs to the hosted Linux CUDA build, not a Windows shell.
    return shlex.split(command)


def compile_bindings(build, source):
    entries = json.loads(read_document(build / 'compile_commands.json'))
    if not isinstance(entries, list) or not entries:
        raise ValueError('empty or invalid compile database')
    required = {'tests/' + target + '.cpp': target for target, _ in EXPECTED.values()}
    required.update({name: 'hypercine_standalone' for name in CUDA_SOURCES})
    found = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get('file'), str):
            raise ValueError('invalid compile database entry')
        directory = Path(entry.get('directory', str(build)))
        filename = Path(entry['file'])
        filename = filename if filename.is_absolute() else directory / filename
        filename = filename.resolve()
        if source.resolve() / 'upstream' in filename.parents:
            raise ValueError('SDK-free CUDA build compiles a frozen SDK source')
        args = command_arguments(entry)
        if any('/upstream/' in arg.replace('\\', '/') for arg in args):
            raise ValueError('SDK-free CUDA build depends on frozen SDK paths')
        for relative_source, target in required.items():
            if filename != (source / relative_source).resolve():
                continue
            if args.count('-o') != 1 or args.index('-o') + 1 >= len(args):
                raise ValueError('missing standalone CUDA target output binding')
            output = Path(args[args.index('-o') + 1])
            output = output if output.is_absolute() else directory / output
            target_dir = (build / 'CMakeFiles' / (target + '.dir')).resolve()
            if target_dir not in output.resolve().parents:
                raise ValueError('standalone CUDA source is assigned to another target')
            if relative_source in found:
                raise ValueError('duplicate standalone CUDA target source')
            found.add(relative_source)
    if found != set(required):
        raise ValueError('standalone CUDA target source is absent from compile database')


def check_inventory(build, inventory, source=SOURCE_ROOT):
    build = Path(build).resolve()
    source = Path(source).resolve()
    configured_cache(build, source)
    compile_bindings(build, source)
    document = json.loads(read_document(Path(inventory)))
    if (not isinstance(document, dict) or document.get('kind') != 'ctestInfo'
            or document.get('version') != {'major': 1, 'minor': 0}
            or not isinstance(document.get('tests'), list)):
        raise ValueError('invalid CTest JSON inventory')
    rows = {}
    for row in document['tests']:
        if not isinstance(row, dict) or not isinstance(row.get('name'), str):
            raise ValueError('invalid CTest test row')
        if row['name'] in rows:
            raise ValueError('duplicate CTest registration')
        rows[row['name']] = row
    receipts = []
    for name, (target, timeout_limit) in EXPECTED.items():
        if name not in rows:
            raise ValueError('missing standalone CUDA CTest registration: ' + name)
        row = rows[name]
        binary = build / target
        if row.get('command') != [str(binary)]:
            raise ValueError('CTest command does not name its built CUDA target: ' + name)
        properties = row.get('properties')
        if not isinstance(properties, list):
            raise ValueError('missing standalone CUDA execution properties')
        props = {}
        for prop in properties:
            if not isinstance(prop, dict) or not isinstance(prop.get('name'), str):
                raise ValueError('invalid CTest property')
            if prop['name'] in props:
                raise ValueError('duplicate CTest property')
            props[prop['name']] = prop.get('value')
        labels = props.get('LABELS')
        if (not isinstance(labels, list) or not all(isinstance(x, str) for x in labels)
                or not {'cuda', 'encoder', 'gpu-required'}.issubset(labels)):
            raise ValueError('CUDA test is not GPU-required: ' + name)
        if props.get('RUN_SERIAL') is not True:
            raise ValueError('CUDA test is not serial: ' + name)
        if FORBIDDEN_PROPERTIES.intersection(props):
            raise ValueError('CUDA test permits skipping or changes its exit verdict: ' + name)
        timeout = props.get('TIMEOUT')
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or not 0 < timeout <= timeout_limit):
            raise ValueError('CUDA test has no bounded runtime: ' + name)
        receipts.append({'test': name, 'target': target,
                         'source': 'tests/' + target + '.cpp',
                         'binary_sha256': executable_digest(binary),
                         'gpu_required': True, 'run_serial': True,
                         'timeout_seconds': timeout})
    return {'schema': 'hypercine-cuda-standalone-inventory/v1',
            'status': 'COMPILE_INVENTORY_PASS', 'gpu_execution': 'NOT_RUN',
            'cuda_sources': list(CUDA_SOURCES),
            'targets': receipts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-dir', required=True)
    parser.add_argument('--inventory', required=True,
                        help='actual ctest --show-only=json-v1 output')
    args = parser.parse_args(argv)
    try:
        report = check_inventory(args.build_dir, args.inventory)
    except (OSError, ValueError, TypeError) as error:
        # Never echo parser/file exception text: it can contain local paths.
        print('FAIL: CUDA standalone compile/inventory gate (' + type(error).__name__ + ')',
              file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
