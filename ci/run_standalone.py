#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Run the complete standalone gate; missing or skipped tests are failures."""
import argparse
import ast
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
if __package__:
    from .check_upstream_immutable import verify_upstream
else:
    from check_upstream_immutable import verify_upstream

REQUIRED = {
    # Public P7 audit must actually execute on each standalone lane.
    'p7_plane_contract', 'p7_json_contract', 'p7_public_sdk_fixture',
    'upstream_immutable', 'upstream_immutable_guardrails',
    'dialect_capability_proof',
    # #364: lose either 1080p reader registration and the growth control would
    # disappear without the standalone gate noticing.
    'independent_ffmpeg_1080_contract', 'independent_ffmpeg_1080_optimized',
    'compat_qualification_matrix', 'compat_qualification_matrix_optimized',
    'compat_qualification_committed_matrix',
    'ffmpeg_oracle_process_contract', 'ffmpeg_oracle_process_contract_optimized',
    # #381: bounded decoded-pixel capture; both Python modes plus evidence.
    'metal_packet_capture_contract', 'metal_packet_capture_contract_optimized',
    'metal_packet_capture_evidence',
    'test_vc5_inspect', 'test_vc5_inspect_optimized',
    'test_vc5_inspect_mutations', 'test_vc5_inspect_mutations_optimized',
    'test_vc5_synthetic_ledger', 'test_vc5_synthetic_ledger_optimized',
    'test_vc5_artifact_scan', 'test_vc5_artifact_scan_optimized',
    'test_vc5_artifact_scan_mutations', 'test_vc5_artifact_scan_mutations_optimized',
    'test_vc5_artifact_scan_encoder', 'test_vc5_artifact_scan_encoder_optimized',
    # Fail closed if the C0 geometry arithmetic or recorded-report gate disappears.
    'extreme_geometry_c0_arithmetic', 'extreme_geometry_c0_report',
    # P0 RGB444 frame and RG48 importer must never disappear from standalone CI.
    'rgb444_frame_storage', 'rgb444_frame_rejection',
    'rgb444_rg48_import', 'rgb444_rg48_rejection',
    'rgb444_rg48_replay_contract', 'rgb444_rg48_allocation_failure',
    'rgb444_allocation_failure',
    'rgb444_packet_probe',
    # #37: the measured p12 band table must never disappear from the gate.
    'rgb444_p12_quality_table', 'rgb444_p12_quality_pin',
    # #37: neither may the p12 transformation stage. It is the level the family
    # was missing; losing its registration would silently return the family to a
    # p10-shaped transform with a p12 table on top.
    'rgb444_p12_transform_contract',
    # #144: the descale contract oracle and its rule-removal harness. The
    # second is what proves the first is not a same-author comparison: losing
    # either registration returns slice 2 to grading itself.
    'spatial_descale_contract', 'spatial_descale_contract_optimized',
    'spatial_descale_contract_mutations',
    'spatial_descale_contract_mutations_optimized',
    # #18: the RGBA4444 family identity. Losing it would let a three-plane
    # packet be labelled RGBA_4444 from the tag alone, with the decoder's
    # downgrade untested.
    'rgba4444_family_identity',
    'reference_decode_contract',
    'quality_state_unit', 'standalone_gate_guardrails',
    'quality_state_corpus_contract', 'quality_state_corpus_contract_optimized',
    'optimized_standalone_acceptance',
    'filmscan3_backend_selection', 'entropy_bitexact',
    'encoder_backend_selection_contract', 'encoder_backend_session_packets',
    'encoder_wire_request_normal', 'encoder_wire_request_optimized',
    # #259: dropping the native YUV422p10 source-domain registrations would let
    # a silent BGRA/CPU substitution for a GPU-native request stay green.
    'encoder_native_planes_normal', 'encoder_native_planes_optimized',
    'encoder_move_ownership',
    'encoder_profile_session_matrix', 'overbitrate_hysteresis_sdk_sequence',
    'wavelet_simd_exact', 'wavelet_simd_packets',
    'wavelet_cpu_bounds',
    'cpu_isa_selection', 'gop2_reference_inventory_integrity', 'gop2_original_stage_contract',
    'gop2_stage_seal_contract',
    'filmscan3_api', 'filmscan3_fixture_integrity',
    'profile_enter_contract', 'p6_writer_trace_contract', 'p6_writer_trace_optimized',
    'p6_output_ownership_contract', 'p6_output_ownership_optimized',
    'filmscan3_output_safety', 'filmscan3_output_transaction',
    'p6_output_cli_integration',
    'filmscan3_cli_4k_ffmpeg_gate',
    'filmscan3_geometry', 'filmscan3_geometry_external_decode',
    'filmscan3_geometry_validation', 'filmscan3_geometry_reference_p10',
    'filmscan3_geometry_bounds', 'filmscan3_geometry_bounds_optimized',
    'filmscan3_report_provenance', 'filmscan3_report_provenance_optimized',
    # #364: lose either bounded archive scan and the growth probe would
    # disappear from the standalone gate without the inventory noticing.
    'upstream_off_archive_scan', 'upstream_off_archive_scan_optimized',
    'filmscan3_4k_gate_contract',
    # #383: losing the native planes entry would silently return the generation
    # measurement lane to an 8-bit BGRA re-entry.
    'filmscan3_planes_domain',
    # #259: loss of the capability/budget/ISA gates must fail the CI inventory.
    'encoder_capability_contract', 'filmscan3_geometry_budget',
    'wavelet_isa_session_policy', 'wavelet_isa_parallel_sessions',
    'neon_wavelet_bitexact', 'neon_concurrency_contract',
    # SDK-free Python contracts shared with the regular test tree; they are
    # registered by hypercine_register_sdk_free_contracts(), so their absence
    # from this inventory would let a dropped registration stay green.
    'test_reference_release_inventory', 'test_compare_sdk_oracle',
    'test_compare_sdk_oracle_optimized',
    'test_generation_control', 'test_generation_control_optimized',
    'test_rca159_witness_contract', 'test_rca160_all_channel_contract',
    'test_rca160_ledger_audit',
    'qualification_report_contract', 'cuda_output_dir_platform_contract',
    'windows_reference_process_contract',
    'windows_sdk_corpus_contract', 'windows_sdk_snapshot_contract',
    'windows_sdk_snapshot_optimized',
    # #364: the SDK gap generator must consume from the snapshot it verified.
    'sdk_gap_corpus_snapshot_contract', 'sdk_gap_corpus_snapshot_optimized',
    # Toolchain contract: the CUDA host-compiler guard must stay registered, or
    # the split-toolchain refusal can be dropped without any gate noticing.
    'test_cuda_host_compiler_contract',
    'standalone_oracle_fixtures', 'windows_reference_inputs',
    'windows_reference_report_artifact', 'windows_reference_report_provenance',
    'windows_reference_guardrails', 'windows_reference_parser',
    'windows_reference_sdk_coefficients', 'filmscan3_autonomous_manifest',
    'filmscan3_sequence_manifest', 'filmscan3_external_decode',
    'standalone_external_decode', 'standalone_windows_oracle_replay',
    'standalone_oracle_replay_isolation',
} | {'standalone_' + stage for stage in
     ('color', 'wavelet', 'quantization', 'entropy', 'sample', 'geometry')}
REQUIRED |= {'standalone_external_' + size for size in
             ('256x256', '1920x1080', '128x24', '384x40', '4096x24', '128x4096', '2048x1024')}

REQUIRED |= {'scalar_inverse_arithmetic', 'scalar_inverse_rejection', 'scalar_inverse_vectors',
             'scalar_inverse_replay_contract', 'original_descale_review_contract'} | {'scalar_inverse_graph_workers_' + str(w) for w in (1, 2, 4, 16)}


def ctest_parallel_jobs(value):
    """Conservative CI opt-in: one test normally, two only on the sanitizer lane."""
    if value not in ('1', '2'):
        raise ValueError('invalid standalone CTest parallelism; expected 1 or 2')
    return int(value)


def ctest_execution_command(base, jobs, junit):
    """Keep all fail-closed inventory/JUnit requirements under parallel CTest."""
    return base + ['--parallel', str(jobs), '--output-on-failure',
                   '--no-tests=error', '--output-junit', str(junit)]


def cmake_enabled(value):
    # Match if(<variable>): false constants are case-insensitive, but the
    # -NOTFOUND suffix is case-sensitive. Cache BOOL values need not be ON/OFF.
    return (value.upper() not in {'', '0', 'OFF', 'NO', 'FALSE', 'N',
                                 'IGNORE', 'NOTFOUND'}
            and not value.endswith('-NOTFOUND'))


def required_tests(cache):
    required = set(REQUIRED)
    if cache.get('HYPERCINE_REFERENCE_CORPUS_ROOT'):
        required |= {'windows_reference_binaries', 'filmscan3_actual_tier_a'}
    if cache.get('HYPERCINE_FS3_SEQUENCE_ROOT'):
        required.add('filmscan3_actual_sequence')
    if cmake_enabled(cache.get('HYPERCINE_ENABLE_METAL', '')):
        required |= {'filmscan3_metal_required', 'filmscan3_metal_4k_ffmpeg_gate',
                     'filmscan3_metal_4k_encoder', 'filmscan3_metal_multisession',
                     'filmscan3_metal_geometry_matrix', 'encoder_metal_session_packets',
                     'encoder_metal_profile_matrix'}
        for gate in ('autonomous_manifest', 'sequence_manifest', 'external_decode',
                     'actual_tier_a', 'actual_sequence'):
            if 'filmscan3_' + gate in required:
                required.add('filmscan3_metal_' + gate)
    return required


def validate_architecture(cache, system, machine):
    # The interpreter architecture alone says nothing about the CMake target.
    # Require one explicit native Apple target; universal builds are a separate gate.
    if system == 'Darwin' and cache.get('CMAKE_OSX_ARCHITECTURES') != machine:
        raise ValueError('CMake Apple target architecture differs from the declared job')


def invalidate_results(build):
    # A failed preflight must never leave an earlier PASS available to upload.
    for name in ('standalone-gate.json', 'standalone-results.xml', 'registered-tests.json'):
        (build / name).unlink(missing_ok=True)


def registered_tests(document, required=None):
    names = [test['name'] for test in document['tests']]
    missing = (REQUIRED if required is None else required) - set(names)
    if missing or len(names) != len(set(names)):
        raise ValueError('missing/duplicate CTest registrations: ' + str(sorted(missing)))
    return set(names)


def validate_compat_commands(document, source, python, path_class=Path):
    """Bind the compatibility names to their actual CTest command arrays."""
    source = path_class(source)
    python = str(python)
    expected = {
        'compat_qualification_matrix': [python, '-B', str(source / 'tests/test_compat_qualification.py')],
        'compat_qualification_matrix_optimized': [python, '-B', '-O', str(source / 'tests/test_compat_qualification.py')],
        'compat_qualification_committed_matrix': [python, '-B', str(source / 'tools/compat_qualification.py'),
            '--verify', str(source / 'tests/compatibility/matrix.json'), '--fixtures', str(source / 'tests/fixtures')],
    }
    for name, command in expected.items():
        matches = [test for test in document['tests'] if test['name'] == name]
        actual = matches[0].get('command') if len(matches) == 1 else None
        path_positions = {0, len(command) - 1}
        if name == 'compat_qualification_committed_matrix':
            path_positions = {0, 2, 4, 6}
        if (not isinstance(actual, list) or len(actual) != len(command)
                or any(not isinstance(got, str) or
                       (path_class(got) != path_class(want) if i in path_positions else got != want)
                       for i, (got, want) in enumerate(zip(actual, command)))):
            raise ValueError('invalid compatibility CTest command: ' + name)


VC5_TEST_SPECS = {
    'test_vc5_inspect': ('test_vc5_inspect.py', False, 30),
    'test_vc5_inspect_optimized': ('test_vc5_inspect.py', True, 30),
    'test_vc5_inspect_mutations': ('test_vc5_inspect_mutations.py', False, 30),
    'test_vc5_inspect_mutations_optimized': ('test_vc5_inspect_mutations.py', True, 30),
    'test_vc5_synthetic_ledger': ('test_vc5_synthetic_ledger.py', False, 120),
    'test_vc5_synthetic_ledger_optimized': ('test_vc5_synthetic_ledger.py', True, 120),
    'test_vc5_artifact_scan': ('test_vc5_artifact_scan.py', False, 30),
    'test_vc5_artifact_scan_optimized': ('test_vc5_artifact_scan.py', True, 30),
    'test_vc5_artifact_scan_mutations': ('test_vc5_artifact_scan_mutations.py', False, 45),
    'test_vc5_artifact_scan_mutations_optimized': ('test_vc5_artifact_scan_mutations.py', True, 45),
    'test_vc5_artifact_scan_encoder': ('test_vc5_artifact_scan_encoder.py', False, 30),
    'test_vc5_artifact_scan_encoder_optimized': ('test_vc5_artifact_scan_encoder.py', True, 30),
}
VC5_CONTRACT_REFERENCE = re.compile(r'^(?:tests|tools)/[A-Za-z0-9_.-]+\.py$')


def vc5_expected_commands(source, python, build, path_class=Path):
    """Build the 12 mandatory VC-5 CTest commands from one shared definition."""
    source, build = path_class(source), path_class(build)
    python = str(python)
    # Only Windows path classes carry a drive letter; the smoke target then has .exe.
    windows = bool(path_class('C:/build').drive)
    encoder = str(build / ('hypercine_encode_smoke.exe' if windows else 'hypercine_encode_smoke'))
    expected = {}
    for name, (filename, optimized, timeout) in VC5_TEST_SPECS.items():
        command = [python, '-B'] + (['-O'] if optimized else []) + [str(source / 'tests' / filename)]
        path_positions = {0, len(command) - 1}
        if name.startswith('test_vc5_artifact_scan_encoder'):
            command.append(encoder)
            path_positions |= {len(command) - 2, len(command) - 1}
        expected[name] = {'command': command, 'path_positions': path_positions,
                          'labels': ['validation', 'vc5-structure'], 'timeout': timeout}
    return expected


def validate_vc5_commands(document, source, python, build, path_class=Path):
    """Bind the 12 mandatory VC-5 names to their CTest commands and properties."""
    expected_commands = vc5_expected_commands(source, python, build, path_class)
    for name, expected in expected_commands.items():
        command = expected['command']
        path_positions = expected['path_positions']
        matches = [test for test in document['tests'] if test.get('name') == name]
        if len(matches) != 1:
            raise ValueError('missing/duplicate VC-5 CTest registration: ' + name)
        actual = matches[0].get('command')
        if (not isinstance(actual, list) or len(actual) != len(command)
                or any(not isinstance(got, str) or
                       (path_class(got) != path_class(want) if i in path_positions else got != want)
                       for i, (got, want) in enumerate(zip(actual, command)))):
            raise ValueError('invalid VC-5 CTest command: ' + name)
        properties = {prop.get('name'): prop.get('value')
                      for prop in matches[0].get('properties', [])}
        labels = properties.get('LABELS')
        if (not isinstance(labels, list) or len(labels) != 2
                or any(not isinstance(label, str) for label in labels)
                or set(labels) != set(expected['labels'])):
            raise ValueError('invalid VC-5 CTest labels: ' + name)
        value = properties.get('TIMEOUT')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != expected['timeout']:
            raise ValueError('invalid VC-5 CTest timeout: ' + name)
    registered_vc5 = {test['name'] for test in document['tests']
                      if test['name'].startswith('test_vc5')}
    unexpected = sorted(registered_vc5 - set(expected_commands))
    if unexpected:
        raise ValueError('unexpected VC-5 CTest registration: ' + ', '.join(unexpected))


def vc5_inventory_entries(source, cmake, path_class=Path):
    """Read the single nine-file VC-5 contract list from its CMake module."""
    source = path_class(source)
    guard = source / 'cmake' / 'vc5_contract_inventory.cmake'
    driver = ('include("' + guard.as_posix() + '")\n'
              'foreach(entry IN LISTS HYPERCINE_VC5_CONTRACT_FILES)\n'
              '    message("${entry}")\n'
              'endforeach()\n')
    with tempfile.TemporaryDirectory() as temp:
        script = Path(temp) / 'vc5_contract_inventory.cmake'
        script.write_text(driver, encoding='utf-8')
        try:
            result = subprocess.run([str(cmake), '-P', str(script)],
                                    capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError('VC-5 contract inventory unavailable') from error
    entries = [line.strip() for line in (result.stdout + '\n' + result.stderr).splitlines()
               if line.strip()]
    if result.returncode != 0 or not entries:
        raise ValueError('VC-5 contract inventory unavailable')
    paths = [path_class(source / entry) for entry in entries]
    if len(set(paths)) != len(paths):
        raise ValueError('VC-5 contract inventory unavailable')
    return paths


def vc5_relative_reference(text):
    if not isinstance(text, str):
        return None
    text = text.replace('\\', '/')
    return text if VC5_CONTRACT_REFERENCE.match(text) else None


def vc5_path_references(text, current, path_class=Path):
    """Collect tests/ and tools/ references from one Python source file."""
    references = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            reference = vc5_relative_reference(node.value)
            if reference:
                references.add(reference)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr == 'with_name' and node.args
              and isinstance(node.args[0], ast.Constant)
              and isinstance(node.args[0].value, str)):
            reference = vc5_relative_reference(
                (path_class(current).parent / node.args[0].value).as_posix())
            if reference:
                references.add(reference)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            parts = []
            tail = node
            while isinstance(tail, ast.BinOp) and isinstance(tail.op, ast.Div):
                right = tail.right
                if isinstance(right, ast.Constant) and isinstance(right.value, str):
                    parts.insert(0, right.value.replace('\\', '/'))
                    tail = tail.left
                else:
                    break
            if parts:
                reference = vc5_relative_reference('/'.join(parts))
                if reference:
                    references.add(reference)
    return references


def vc5_command_test_files(document, source, path_class=Path):
    """Derive the unique test files named by the 12 mandatory VC-5 commands."""
    source = path_class(source)
    tests = source / 'tests'
    files = set()
    for test in document.get('tests', []):
        if test.get('name') not in VC5_TEST_SPECS:
            continue
        command = test.get('command')
        if not isinstance(command, list):
            continue
        for argument in command:
            if not isinstance(argument, str):
                continue
            try:
                relative = path_class(argument).relative_to(tests)
            except ValueError:
                continue
            if len(relative.parts) == 1 and relative.suffix == '.py':
                files.add(path_class(tests / relative))
    return files


def vc5_contract_closure(test_files, source, path_class=Path):
    """Transitive tests/ and tools/ closure of the derived VC-5 test files."""
    source = path_class(source)
    root = Path(str(source))
    pending = []
    closure = set()
    for target in test_files:
        try:
            relative = path_class(target).relative_to(source).as_posix()
        except ValueError:
            continue
        if vc5_relative_reference(relative):
            pending.append(relative)
    while pending:
        relative = pending.pop(0)
        absolute = path_class(source / relative)
        if absolute in closure:
            continue
        closure.add(absolute)
        try:
            text = (root / relative).read_text(encoding='utf-8')
            references = vc5_path_references(text, relative, path_class)
        except OSError as error:
            raise ValueError('VC-5 contract inventory mismatch: ' + relative) from error
        except (SyntaxError, UnicodeError) as error:
            raise ValueError('VC-5 contract inventory unavailable') from error
        for reference in sorted(references):
            if path_class(source / reference) not in closure:
                pending.append(reference)
    return closure


def validate_vc5_inventory(document, source, cmake, path_class=Path):
    """Bind the single VC-5 file inventory to the closure of the mandatory commands."""
    source = path_class(source)
    test_files = vc5_command_test_files(document, source, path_class)
    closure = vc5_contract_closure(test_files, source, path_class)
    try:
        inventory = {path_class(entry).relative_to(source).as_posix()
                     for entry in vc5_inventory_entries(source, cmake, path_class)}
    except ValueError:
        raise ValueError('VC-5 contract inventory unavailable') from None
    closure_names = {path_class(path).relative_to(source).as_posix() for path in closure}
    difference = sorted(closure_names ^ inventory)
    if difference:
        raise ValueError('VC-5 contract inventory mismatch: ' + ', '.join(difference))


def validate_gate_guardrails(document, source, python, path_class=Path):
    """Bind the mandatory gate registration to its own runner and test file."""
    source = path_class(source)
    python = str(python)
    name = 'standalone_gate_guardrails'
    command = [python, '-B', str(source / 'ci' / 'test_standalone_gate.py')]
    matches = [test for test in document['tests'] if test.get('name') == name]
    if len(matches) != 1:
        raise ValueError('missing/duplicate mandatory gate CTest registration: ' + name)
    actual = matches[0].get('command')
    path_positions = {0, len(command) - 1}
    if (not isinstance(actual, list) or len(actual) != len(command)
            or any(not isinstance(got, str) or
                   (path_class(got) != path_class(want) if i in path_positions else got != want)
                   for i, (got, want) in enumerate(zip(actual, command)))):
        raise ValueError('invalid mandatory gate CTest command: ' + name)
    properties = {prop.get('name'): prop.get('value')
                  for prop in matches[0].get('properties', [])}
    labels = properties.get('LABELS')
    if (not isinstance(labels, list) or len(labels) != 2
            or any(not isinstance(label, str) for label in labels)
            or set(labels) != {'validation', 'gate-integrity'}):
        raise ValueError('invalid mandatory gate CTest labels: ' + name)
    value = properties.get('TIMEOUT')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != 60:
        raise ValueError('invalid mandatory gate CTest timeout: ' + name)


def completed_tests(path, registered):
    root = ET.parse(path).getroot()
    cases = list(root.iter('testcase'))
    names = [case.attrib['name'] for case in cases]
    if len(names) != len(set(names)) or set(names) != registered:
        raise ValueError('executed test inventory differs from registration')
    for case in cases:
        if (case.find('skipped') is not None or case.find('failure') is not None
                or case.find('error') is not None or case.get('status') != 'run'):
            raise ValueError('CTest did not pass: ' + case.attrib['name'])
    return len(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-dir', type=Path, default=Path('build'))
    parser.add_argument('--system', choices=['Darwin', 'Windows', 'Linux'], required=True)
    parser.add_argument('--machine', choices=['arm64', 'x86_64'], required=True)
    args = parser.parse_args()
    build = args.build_dir.resolve()
    invalidate_results(build)
    machine = {'aarch64': 'arm64', 'amd64': 'x86_64'}.get(platform.machine().lower(), platform.machine().lower())
    print(json.dumps({'system': platform.system(), 'platform': platform.platform(),
                      'architecture': machine, 'python': sys.version}), flush=True)
    if (platform.system(), machine) != (args.system, args.machine):
        raise ValueError('runner OS/architecture does not match the declared job')
    cache = {}
    for line in (build / 'CMakeCache.txt').read_text().splitlines():
        if line and not line.startswith(('#', '//')) and '=' in line:
            key, value = line.split('=', 1)
            cache[key.split(':')[0]] = value
    for key, expected in {'HYPERCINE_BUILD_STANDALONE': 'ON', 'HYPERCINE_BUILD_UPSTREAM': 'OFF',
                          'HYPERCINE_ENABLE_CUDA': 'OFF', 'HYPERCINE_BUILD_TESTS': 'ON',
                          'HYPERCINE_REQUIRE_EXTERNAL_DECODE': 'ON'}.items():
        if cache.get(key) != expected:
            raise ValueError('invalid standalone gate configuration: ' + key)
    validate_architecture(cache, args.system, args.machine)
    commands = json.loads((build / 'compile_commands.json').read_text())
    if not commands:
        raise ValueError('empty compile database')
    for command in commands:
        if any(part in json.dumps(command).replace('\\\\', '/').replace('\\', '/')
               for part in ('/upstream/', '/src/cuda/')):
            raise ValueError('standalone build depends on upstream/CUDA')
    for key in ('HYPERCINE_FFMPEG_EXECUTABLE', 'HYPERCINE_FFPROBE_EXECUTABLE'):
        subprocess.run([cache[key], '-version'], check=True)
    subprocess.run(['cmake', '--version'], check=True)
    verify_upstream(Path(__file__).resolve().parents[1])
    parallel_jobs = ctest_parallel_jobs(os.environ.get('HYPERCINE_STANDALONE_CTEST_JOBS', '1'))
    ctest = ['ctest', '--test-dir', str(build), '-C', 'Release']
    document = json.loads(subprocess.check_output(ctest + ['--show-only=json-v1'], text=True))
    registered = registered_tests(document, required_tests(cache))
    validate_compat_commands(document, Path(__file__).resolve().parents[1], cache['_Python3_EXECUTABLE'])
    validate_vc5_commands(document, Path(__file__).resolve().parents[1], cache['_Python3_EXECUTABLE'], build)
    validate_vc5_inventory(document, Path(__file__).resolve().parents[1],
                           cache.get('CMAKE_COMMAND', 'cmake'))
    validate_gate_guardrails(document, Path(__file__).resolve().parents[1], cache['_Python3_EXECUTABLE'])
    if cache.get('HYPERCINE_SCALAR_ORACLE_ROOT') and 'scalar_inverse_original_six_pairs' not in registered:
        raise ValueError('requested original scalar replay not registered')
    (build / 'registered-tests.json').write_text(json.dumps(document, indent=2) + '\n')
    print('Registered full standalone tests:', len(registered), flush=True)
    junit = build / 'standalone-results.xml'
    if junit.exists():
        junit.unlink()  # Never accept a stale result from an earlier run.
    subprocess.run(ctest_execution_command(ctest, parallel_jobs, junit), check=True)
    count = completed_tests(junit, registered)
    result = {'status': 'PASS', 'registered_tests': len(registered), 'passed_tests': count,
              'ctest_parallel_jobs': parallel_jobs,
              'system': platform.system(), 'architecture': machine,
              'scalar_original_stage_replay': ('SIX_PAIRS_EQUAL' if 'scalar_inverse_original_six_pairs' in registered else 'NOT_RUN'),
              'windows_binaries': 'NOT REQUIRED: versioned manifests/fixtures; optional NAS corpus is separate'}
    (build / 'standalone-gate.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as error:
        print('FAIL:', error, file=sys.stderr)
        raise SystemExit(1)
