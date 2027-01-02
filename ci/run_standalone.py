#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Run the complete standalone gate; missing or skipped tests are failures."""
import argparse
import ast
from collections import Counter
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
    # #381: losing this pair would leave the second host measurement unchecked
    # against the Linux record and the committed fixtures.
    'compat_qualification_windows_record',
    'compat_qualification_windows_record_optimized',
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
    # #48 S3: losing this registration would leave the real writer's sample
    # chunk measured nowhere, while the C0 model above still looked green.
    'filmscan3_writer_chunk_cap',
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
    # #17 S2: the synthetic p12 synthesis reference pins only hashes/lengths.
    'rgb444_p12_reference',
    # #17 S3: the p12 entropy frontend consumes every frozen sample payload.
    'rgb444_p12_entropy',
    # #17 S4: the negative and mutation controls prove the S2/S3 refusals and
    # single-rule mutants fail red instead of only passing on good inputs.
    'rgb444_p12_negative', 'rgb444_p12_mutants',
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
    # #18 S6: four-plane p12 source storage must keep its exact 16 MiB
    # acceptance and its over-budget refusal in the standalone gate.
    'rgba4444_frame_storage', 'rgba4444_frame_rejection',
    # #18 S4: the synthetic RGBA4444 p12 reference-model report must stay
    # byte-identical to its fixture regeneration and keep its exclusions named.
    'rgba4444_reference_report',
    # #36: the manifest schema must admit both exporter tiers and the
    # qualified-use ledger must stay relative and corpus-free.
    'format_manifest_schema',
    # #23 slice L2: the committed FilmScan3 manifests are checked as data with
    # 128x128 kept NOT_ORACLE; losing this registration drops that contract.
    'filmscan3_corpus_manifest',
    # #18/#36: the three-sample F1 hash binding. Losing it would drop the
    # only check that channel 3 stays present and the prescale word stays
    # unqualified on the bound original packets.
    'rgba4444_f1_alpha_binding',
    'reference_decode_contract',
    'reference_corpus_claim_binding_contract',
    'reference_corpus_claim_binding_contract_optimized',
    'quality_state_unit', 'standalone_gate_guardrails',
    'quality_state_corpus_contract', 'quality_state_corpus_contract_optimized',
    'optimized_standalone_acceptance',
    'filmscan3_backend_selection', 'entropy_bitexact', 'entropy_pack_oracle',
    'launch_guard_and_cg709_compose',
    'encoder_backend_selection_contract', 'encoder_backend_session_packets',
    'encoder_wire_request_normal', 'encoder_wire_request_optimized',
    # #259: dropping the native YUV422p10 source-domain registrations would let
    # a silent BGRA/CPU substitution for a GPU-native request stay green.
    'encoder_native_planes_normal', 'encoder_native_planes_optimized',
    'encoder_move_ownership',
    # #115: the telemetry contract must never silently leave the standalone
    # inventory. Both Python modes and the C++ sampler test are registered, so
    # dropping any of the three registrations fails this inventory instead of
    # leaving a green strict run with no telemetry coverage.
    'phase3a_telemetry', 'phase3a_telemetry_json',
    'phase3a_telemetry_json_optimized',
    # #168: bounded GPU diagnostic report schema; must not drop silently.
    'test_gpu_diagnostic_report',
    'encoder_profile_session_matrix', 'overbitrate_hysteresis_sdk_sequence',
    'wavelet_simd_exact', 'wavelet_simd_packets',
    'wavelet_cpu_bounds',
    # #47: losing the scalar CPU arithmetic witness would let a pair-sum
    # rewrite silently change the middle-level rounding.
    'cpu_inverse_arithmetic_discriminator',
    # #47: pin the actual-band p10 tail diagnostic so a conversion-path
    # change cannot silently hide the remaining plane difference.
    'cpu_inverse_plane_tail',
    # #542: the multilevel inverse composition is the reference the opt-in
    # backend stages compare against; losing this registration would leave
    # the gate green while the comparison target disappeared.
    'inverse_spatial_multilevel',
    'cpu_isa_selection', 'gop2_reference_inventory_integrity', 'gop2_original_stage_contract',
    'gop2_stage_seal_contract',
    'filmscan3_quantize_simd',
    'filmscan3_api', 'filmscan3_writer_overflow', 'filmscan3_fixture_integrity',
    'profile_enter_contract', 'p6_writer_trace_contract', 'p6_writer_trace_optimized',
    'p6_output_ownership_contract', 'p6_output_ownership_optimized',
    'p6_sdk_snapshot_contract', 'p6_sdk_snapshot_optimized',
    'filmscan3_output_safety', 'filmscan3_output_transaction',
    'p6_output_cli_integration',
    # #364: the six-profile measurement must keep reading its corpus artifacts
    # from the snapshots the transfer index pinned.
    'p6_profile_measure_contract', 'p6_profile_measure_optimized',
    'filmscan3_cli_4k_ffmpeg_gate',
    'filmscan3_geometry', 'filmscan3_geometry_external_decode',
    'filmscan3_geometry_validation', 'filmscan3_geometry_reference_p10',
    'filmscan3_geometry_bounds', 'filmscan3_geometry_bounds_optimized',
    'filmscan3_report_provenance', 'filmscan3_report_provenance_optimized',
    # #364: lose either bounded corpus read and the growth control would
    # disappear from the standalone gate without the inventory noticing.
    'filmscan3_bounded_corpus_read', 'filmscan3_bounded_corpus_read_optimized',
    # #364: lose either bounded archive scan and the growth probe would
    # disappear from the standalone gate without the inventory noticing.
    'upstream_off_archive_scan', 'upstream_off_archive_scan_optimized',
    'filmscan3_4k_gate_contract',
    # #383: losing the native planes entry would silently return the generation
    # measurement lane to an 8-bit BGRA re-entry.
    'filmscan3_planes_domain', 'filmscan3_cg709_simd',
    # #259: loss of the capability/budget/ISA gates must fail the CI inventory.
    'encoder_capability_contract', 'filmscan3_geometry_budget',
    'filmscan3_memory', 'filmscan3_memory_admission',
    'wavelet_isa_session_policy', 'wavelet_isa_parallel_sessions',
    'neon_wavelet_bitexact', 'neon_inverse_wavelet_bitexact', 'neon_concurrency_contract',
    'wavelet_neon_bounds',
    'filmscan3_cg709_neon',
    # #34: the executable capability matrix and its selection/refusal bindings
    # must not disappear from standalone CI without the gate turning red.
    'backend_capability_matrix', 'backend_capability_selection',
    'backend_capability_refusals',
    # #34 S4: the surface/ownership seam must stay in the standalone inventory.
    'media_surface_contract', 'media_surface_include_boundary_contract',
    'media_surface_include_boundary_contract_optimized',
    # #34 S6: losing the ASIC boundary contract would let a fixed-function
    # encoder reference enter the CFHD sample path unnoticed.
    'media_asic_boundary_contract', 'media_asic_boundary_contract_optimized',

    # #34 S7: the measured-performance selection seam and its schema verifier
    # must stay in the strict standalone inventory.
    'measured_backend_selection_contract',
    'media_measurement_schema_contract',
    'media_measurement_schema_contract_optimized',
    # #647: the CPU-only S23 diagnostic privacy controls must stay registered
    # in both Python modes, or deleting either entry would leave the strict
    # inventory green while the wrapper stopped being exercised.
    'vulkan_s23_diagnostic_privacy', 'vulkan_s23_diagnostic_privacy_optimized',
    # #34 S3: the CPU-only bit-exactness oracle gate (30-band FNV-64, fully
    # normalized CFHD SHA-256, committed Tier A/Tier C/six-profile evidence)
    # must stay in the strict standalone inventory in both Python modes, so no
    # GPU slice can bypass it by dropping its registration.
    'bitexact_oracle_gate', 'bitexact_oracle_gate_optimized',
    # #16 S1: losing the decoder facade's CPU/CUDA-off contract would let the
    # BackendUnavailable stub disappear without the gate noticing.
    'test_decoder_cpu', 'cpu_host_picture', 'cpu_host_picture_reduced',
    'cpu_host_encoder_packets',
    # SDK-free Python contracts shared with the regular test tree; they are
    # registered by hypercine_register_sdk_free_contracts(), so their absence
    # from this inventory would let a dropped registration stay green.
    'test_reference_release_inventory', 'test_compare_sdk_oracle',
    'test_compare_sdk_oracle_optimized',
    'test_generation_control', 'test_generation_control_optimized',
    # #383: the native CPU generation contract drives the probe binary, so
    # losing either Python-mode registration must leave the gate red.
    'cpu_generation_contract', 'cpu_generation_contract_optimized',
    'test_rca159_witness_contract', 'test_rca160_all_channel_contract',
    'test_rca160_ledger_audit',
    # #195 S4: lose the band-0 producer relation contract and a loosened
    # task-graph guard would stay green in the standalone gate.
    'test_rca195_band0_relation_contract',
    'qualification_report_contract', 'cuda_output_dir_platform_contract',
    # #789 HOLD: the portable output-dir contract never skips, so losing its
    # registration must not leave the strict inventory green; the live symlink
    # arm stays a separate platform-required skip (77).
    'cuda_filmscan3_output_dir_negative',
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
    # #364: losing the bounded corpus-artifact read would let read_bytes()
    # return without the inventory noticing.
    'windows_reference_bounds', 'windows_reference_bounds_optimized',
    'windows_reference_sdk_coefficients', 'filmscan3_autonomous_manifest',
    'filmscan3_sequence_manifest', 'filmscan3_external_decode',
    'standalone_external_decode', 'standalone_windows_oracle_replay',
    'standalone_oracle_replay_isolation',
} | {'standalone_' + stage for stage in
     ('color', 'wavelet', 'quantization', 'entropy', 'sample', 'geometry')}
REQUIRED |= {'standalone_external_' + size for size in
             ('256x256', '1920x1080', '128x24', '384x40', '4096x24', '128x4096', '2048x1024')}

REQUIRED |= {'scalar_inverse_arithmetic', 'scalar_inverse_rejection', 'scalar_inverse_vectors',
             'scalar_inverse_replay_contract', 'scalar_inverse_oracle_derivation_contract',
             'original_descale_review_contract'} | {'scalar_inverse_graph_workers_' + str(w) for w in (1, 2, 4, 16)}
# #782: losing the reduced-resolution geometry and CPU band-plan contract would
# let a reduced request silently fall back to full decode or mis-size its stages.
REQUIRED |= {'reduced_decode_reference'}

# Mandatory only for a Metal build; checked as commands, not just names.
METAL_WORKSPACE_COMMAND_SPECS = {
    'filmscan3_metal_workspace': (('{target:test_metal_filmscan3_workspace}',),
                                  ('metal', 'gpu-required', 'workspace', 'memory'), 1800),
    'filmscan3_metal_workspace_peak': (('{target:test_metal_filmscan3_workspace}', '--peak'),
                                       ('metal', 'gpu-required', 'workspace', 'memory'), 1800),
}
# #144 slice 2: the Descale2 unit and its graph callbacks. Losing any of these
# registrations would let a broken or dropped unit stay green in the inventory.
REQUIRED |= {'spatial_descale_arithmetic', 'spatial_descale_rejection',
             'spatial_descale_cancellation'} | {
    'spatial_descale_graph_workers_' + str(w) for w in (1, 2, 4, 16)}
# #144 slice 3: the temporal attachment over graph-owned plane publication.
# Losing any worker width would let an untested fourth edge stay green.
REQUIRED |= {'temporal_attachment_144_workers_' + str(w) for w in (1, 2, 4, 16)}
# #144 slice 4: the two-stage spatial->temporal generation budget. Losing a
# worker width would let the two-stage ceiling or the refusal stay green
# untested.
REQUIRED |= {'scheduler_generation_budget_144_workers_' + str(w) for w in (1, 2, 4, 16)}
# #144 slice 5: cancellation and first-error precedence across a two-stage
# chain. Losing a worker width would let a chain ordering stay green untested.
REQUIRED |= {'scheduler_t6_chain_144_workers_' + str(w) for w in (1, 2, 4, 16)}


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


# Backend-dependent registrations required only when their CMake cache option
# is enabled. Each entry is (option, command templates, label set, timeout
# seconds, skip return code). The two Vulkan parity tests can use software
# devices and may return 77 if no device is present. The strict completion
# check still rejects skips. Only explicit GPU-required runs establish
# native evidence, so the parity entries use the bare targets.
# 1800 s ceiling keeps software Vulkan (llvmpipe/lavapipe) bounded but viable.
# The Vulkan identity self-test is a separate CPU-only control bound to the
# same option; it has no skip escape and must use --identity-self-test.
# The OpenCL entries use skip=None: no SKIP_RETURN_CODE or other disable/skip
# escape is allowed, because the registered command already passes
# --gpu-required and must fail closed when no OpenCL GPU is usable.
CONDITIONAL_COMMAND_SPECS = {
    'vulkan_packet_parity': (
        'HYPERCINE_ENABLE_VULKAN', ('{target:test_vulkan_packet_parity}',),
        ('encoder', 'vulkan'), 1800, 77),
    'vulkan_filmscan3_identity_self_test': (
        'HYPERCINE_ENABLE_VULKAN',
        ('{target:test_vulkan_filmscan3}', '--identity-self-test'),
        ('vulkan', 'cpu-control'), 30, None),
    'opencl_filmscan3_gpu_parity': (
        'HYPERCINE_ENABLE_OPENCL',
        ('{target:test_opencl_filmscan3}', '--gpu-required'),
        ('opencl', 'gpu-required'), 1800, None),
    'opencl_sdk_free_contract': (
        'HYPERCINE_ENABLE_OPENCL',
        ('{python}', '-B', '{source}/tests/test_opencl_sdk_free.py',
         '--binary', '{target:test_opencl_filmscan3}',
         '--source-root', '{source}'),
        ('opencl', 'packaging'), 120, None),
    'vulkan_resident_parity': (
        'HYPERCINE_ENABLE_VULKAN', ('{target:test_vulkan_resident}',),
        ('encoder', 'vulkan'), 1800, 77),
}


def conditional_tests(cache):
    """Return the conditional CTest names enabled by the CMake cache."""
    return {name for name, (option, _templates, _labels, _timeout, _skip)
            in CONDITIONAL_COMMAND_SPECS.items()
            if cmake_enabled(cache.get(option, ''))}


def required_tests(cache):
    required = set(REQUIRED)
    if cache.get('HYPERCINE_REFERENCE_CORPUS_ROOT'):
        required |= {'windows_reference_binaries', 'filmscan3_actual_tier_a'}
    if cache.get('HYPERCINE_FS3_SEQUENCE_ROOT'):
        required.add('filmscan3_actual_sequence')
    required |= conditional_tests(cache)
    if cmake_enabled(cache.get('HYPERCINE_ENABLE_METAL', '')):
        required |= {'filmscan3_metal_required', 'filmscan3_metal_4k_ffmpeg_gate',
                     'filmscan3_metal_4k_encoder', 'filmscan3_metal_multisession',
                     'filmscan3_metal_geometry_matrix', 'encoder_metal_session_packets',
                     'encoder_metal_profile_matrix', 'metal_inverse26_scalar_parity'}
        required.update(METAL_WORKSPACE_COMMAND_SPECS)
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
    counts = Counter(test['name'] for test in document['tests'])
    names = set(counts)
    missing = (REQUIRED if required is None else required) - names
    duplicates = {name for name, count in counts.items() if count > 1}
    if missing or duplicates:
        raise ValueError('missing/duplicate CTest registrations: ' + str(sorted(missing | duplicates)))
    return names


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
    'test_vc5_synthetic_ledger': ('test_vc5_synthetic_ledger.py', False, 360),
    'test_vc5_synthetic_ledger_optimized': ('test_vc5_synthetic_ledger.py', True, 360),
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


def validate_metal_inverse26_registration(document, build, path_class=Path, enabled=True):
    """Bind the opt-in Metal inverse parity gate only on Metal-enabled lanes.

    The CTest exists only when HYPERCINE_ENABLE_METAL is on. It must invoke
    the dedicated target with the exact Metal-required labels, a 600 s
    timeout and skip code 77 so missing hardware stays visibly skipped.
    """
    if not enabled:
        return
    name = 'metal_inverse26_scalar_parity'
    matches = [test for test in document.get('tests', []) if test.get('name') == name]
    if len(matches) != 1:
        raise ValueError('missing/duplicate Metal inverse CTest registration: ' + name)
    test = matches[0]
    expected = [str(path_class(build) / 'test_metal_inverse26')]
    command = test.get('command')
    if (not isinstance(command, list) or len(command) != 1
            or not isinstance(command[0], str)
            or path_class(command[0]) != path_class(expected[0])):
        raise ValueError('invalid Metal inverse CTest command: ' + name)
    properties = {prop.get('name'): prop.get('value')
                  for prop in test.get('properties', [])}
    labels = properties.get('LABELS')
    if (not isinstance(labels, list) or len(labels) != 2
            or any(not isinstance(label, str) for label in labels)
            or set(labels) != {'metal', 'gpu-required'}):
        raise ValueError('invalid Metal inverse CTest labels: ' + name)
    timeout = properties.get('TIMEOUT')
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout != 600:
        raise ValueError('invalid Metal inverse CTest timeout: ' + name)
    skip = properties.get('SKIP_RETURN_CODE')
    if isinstance(skip, bool) or not isinstance(skip, (int, float)) or skip != 77:
        raise ValueError('invalid Metal inverse CTest skip code: ' + name)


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
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != 180:
        raise ValueError('invalid mandatory gate CTest timeout: ' + name)


# #303 S10: mandatory names outside the VC-5, compatibility and
# gate validators. Each entry is (command template, label set, timeout seconds).
# The map is explicit, not derived from REQUIRED: a new mandatory name must fail
# validation until its command and properties are bound here.
REQUIRED_COMMAND_SPECS = {
    'launch_guard_and_cg709_compose': (('{target:test_launch_guard}',),
                                       ('cpu', 'neon', 'concurrency'), 600),
    # #653: the capability gates run through the marker wrapper, so the bound
    # command is the wrapper invocation and not the bare test executable.
    'backend_capability_matrix': (('{cmake}',
        '-DTEST_EXECUTABLE={target:test_backend_capability_matrix}',
        '-DTEST_MARKER=CAPABILITY-MATRIX PASS',
        '-DTEST_NAME=backend_capability_matrix',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('cpu', 'capability', 'matrix'), 120),
    'backend_capability_selection': (('{cmake}',
        '-DTEST_EXECUTABLE={target:test_backend_capability_selection}',
        '-DTEST_MARKER=CAPABILITY-SELECTION PASS',
        '-DTEST_NAME=backend_capability_selection',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('cpu', 'capability', 'selection'), 120),
    'backend_capability_refusals': (('{cmake}',
        '-DTEST_EXECUTABLE={target:test_backend_capability_refusals}',
        '-DTEST_MARKER=CAPABILITY-REFUSALS PASS',
        '-DTEST_NAME=backend_capability_refusals',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('cpu', 'capability', 'refusals'), 120),
    # #34 S4: the surface seam uses the same exit-zero marker wrapper.
    'media_surface_contract': (('{cmake}',
        '-DTEST_EXECUTABLE={target:test_media_surface_contract}',
        '-DTEST_MARKER=MEDIA-SURFACE PASS',
        '-DTEST_NAME=media_surface_contract',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('cpu', 'capability', 'surface', 'ownership'), 120),
    'media_surface_include_boundary_contract': (('{python}', '-B', '{source}/tests/test_media_surface_include_boundary.py',), ('cpu', 'api', 'header', 'surface'), 120),
    'media_surface_include_boundary_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_media_surface_include_boundary.py',), ('cpu', 'api', 'header', 'surface'), 120),
    # #34 S7: the measured-performance selection seam and per-device
    # measurement schema verifier stay bound in the strict gate.
    'measured_backend_selection_contract': (('{cmake}',
        '-DTEST_EXECUTABLE={target:test_measured_backend_selection}',
        '-DTEST_MARKER=MEDIA-MEASUREMENT-SELECTION PASS',
        '-DTEST_NAME=measured_backend_selection_contract',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('cpu', 'measurement', 'selection'), 120),
    'media_measurement_schema_contract': (('{python}', '-B', '{source}/tests/test_measurement_artifact_contract.py',), ('cpu', 'measurement', 'schema'), 120),
    'media_measurement_schema_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_measurement_artifact_contract.py',), ('cpu', 'measurement', 'schema'), 120),
    # #647: bind the unconditional S23 diagnostic privacy controls to their
    # exact Python modes, source file, labels and 30 s ceiling.
    'vulkan_s23_diagnostic_privacy': (('{python}', '-B', '{source}/tests/test_vulkan_s23_diagnostic_privacy.py',), ('validation', 's23-diagnostic-privacy'), 30),
    'vulkan_s23_diagnostic_privacy_optimized': (('{python}', '-B', '-O', '{source}/tests/test_vulkan_s23_diagnostic_privacy.py',), ('validation', 's23-diagnostic-privacy'), 30),
    'cpu_isa_selection': (('{target:test_cpu_isa}',), ('cpu', 'isa',), 60),
    'cpu_host_picture': (('{target:test_cpu_host_picture}',), ('cpu', 'decoder',), 60),
    'cpu_host_picture_reduced': (('{target:test_cpu_host_picture}', 'reduced'), ('cpu', 'decoder',), 60),
    'cpu_host_encoder_packets': (('{target:test_cpu_host_encoder_packets}',), ('cpu', 'decoder',), 180),
    'test_decoder_cpu': (('{target:test_decoder_cpu}',), ('cpu', 'decoder',), 60),
    'cuda_output_dir_platform_contract': (('{python}', '-B', '{source}/tests/test_cuda_output_dir_platform.py',), ('cuda', 'no-gpu', 'output-dir', 'platform-required',), 120),
    'cuda_filmscan3_output_dir_negative': (('{python}', '-B', '{source}/tests/validate_cuda_filmscan3_output_dir.py', '--arm', 'portable'), ('cuda', 'output-dir', 'no-gpu'), 120),
    'dialect_capability_proof': (('{target:test_dialect_capability_proof}',), ('api', 'cpu',), 60),
    'encoder_backend_selection_contract': (('{target:test_encoder_backend_selection}', 'contract',), ('cpu', 'encoder', 'session',), 180),
    'encoder_backend_session_packets': (('{target:test_encoder_backend_selection}', 'packets',), ('cpu', 'encoder', 'session',), 180),
    'encoder_capability_contract': (('{target:test_encoder_capability}',), ('capability', 'cpu', 'external-decode',), 1800),
    'encoder_move_ownership': (('{target:test_encoder_ownership}',), ('cpu', 'encoder', 'ownership', 'session',), 120),
    'encoder_native_planes_normal': (('{target:test_encoder_native_planes_normal}',), ('capability', 'cpu', 'encoder', 'session',), 180),
    'encoder_native_planes_optimized': (('{target:test_encoder_native_planes_optimized}',), ('capability', 'cpu', 'encoder', 'session',), 180),
    'encoder_profile_session_matrix': (('{target:test_encoder_profile_sessions}',), ('cpu', 'encoder', 'profile', 'session',), 300),
    'encoder_wire_request_normal': (('{target:test_encoder_wire_request_normal}',), ('capability', 'cpu', 'encoder', 'session',), 180),
    'encoder_wire_request_optimized': (('{target:test_encoder_wire_request_optimized}',), ('capability', 'cpu', 'encoder', 'session',), 180),
    'entropy_bitexact': (('{target:test_entropy_bitexact}',), ('cpu', 'entropy',), 300),
    'entropy_pack_oracle': (('{target:test_entropy_pack_oracle}',), ('cpu', 'entropy'), 30),
    'extreme_geometry_c0_arithmetic': (('{python}', '-B', '{source}/tests/geometry_extreme/test_audit.py',), ('geometry', 'validation',), 60),
    'extreme_geometry_c0_report': (('{python}', '-B', '{source}/tests/geometry_extreme/audit.py', '--verify', '{source}/tests/geometry_extreme/../../docs/validation/extreme-geometry-c0.json',), ('geometry', 'validation',), 60),
    'ffmpeg_oracle_process_contract': (('{python}', '-B', '{source}/tests/test_ffmpeg_oracle_qualification.py',), ('reference-oracle', 'validation',), 120),
    'ffmpeg_oracle_process_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_ffmpeg_oracle_qualification.py',), ('reference-oracle', 'validation',), 120),
    'filmscan3_4k_gate_contract': (('{python}', '-O', '{source}/tests/test_filmscan3_4k_gate.py',), ('filmscan3', 'validation',), 120),
    'filmscan3_api': (('{target:test_filmscan3}',), ('cpu', 'filmscan3',), 300),
    'filmscan3_autonomous_manifest': (('{python}', '{source}/tests/validate_filmscan3.py', '--probe', '{target:hypercine_reference_probe}', '--encoder', '{target:hypercine_encode_filmscan3}',), ('filmscan3', 'reference-oracle', 'validation',), 300),
    'filmscan3_backend_selection': (('{target:test_filmscan3_backend}',), ('cpu', 'encoder', 'filmscan3',), 120),
    'filmscan3_cg709_simd': (('{target:test_cg709_simd}',), ('cpu', 'simd', 'filmscan3',), 180),
    # #364: the pinned FilmScan3 corpus read stays bounded in both Python modes.
    'filmscan3_bounded_corpus_read': (('{python}', '-B', '{source}/tests/test_validate_filmscan3_bounded.py',), ('bounded-read', 'validation',), 30),
    'filmscan3_bounded_corpus_read_optimized': (('{python}', '-B', '-O', '{source}/tests/test_validate_filmscan3_bounded.py',), ('bounded-read', 'validation',), 30),
    'filmscan3_cg709_neon': (('{target:test_neon_cg709}',), ('cpu', 'filmscan3', 'neon',), 120),
    'filmscan3_cli_4k_ffmpeg_gate': (('{python}', '{source}/tests/validate_filmscan3_4k_ffmpeg.py', '--encoder', '{target:hypercine_encode_filmscan3}', '--frames', '1', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}',), ('cli', 'cpu', 'external-decode', 'output-safety',), 180),
    'filmscan3_external_decode': (('{python}', '{source}/tests/validate_filmscan3.py', '--probe', '{target:hypercine_reference_probe}', '--encoder', '{target:hypercine_encode_filmscan3}', '--ffmpeg', '{ffmpeg}',), ('external-decode', 'filmscan3', 'validation',), 300),
    'filmscan3_fixture_integrity': (('{cmake}', '-DROOT={source}', '-P', '{source}/tests/verify_filmscan3_fixtures.cmake',), ('filmscan3', 'validation',), 60),
    'filmscan3_geometry': (('{target:test_filmscan3_geometry}',), ('cpu', 'filmscan3', 'geometry',), 300),
    'filmscan3_geometry_bounds': (('{python}', '-B', '{source}/tests/test_filmscan3_geometry_bounds.py',), ('bounded-read', 'cpu', 'validation',), 60),
    'filmscan3_geometry_bounds_optimized': (('{python}', '-B', '-O', '{source}/tests/test_filmscan3_geometry_bounds.py',), ('bounded-read', 'cpu', 'validation',), 60),
    'filmscan3_geometry_budget': (('{target:test_filmscan3_geometry_budget}',), ('cpu', 'filmscan3', 'geometry',), 120),
    'filmscan3_writer_chunk_cap': (('{target:test_filmscan3_writer_chunk_cap}',), ('chunk-cap', 'geometry',), 300),
    'filmscan3_geometry_external_decode': (('{python}', '{source}/tests/validate_filmscan3_geometry.py', '--encoder', '{target:test_filmscan3_geometry}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--output-dir', '{build}/geometry-p4',), ('external-decode', 'filmscan3', 'geometry', 'validation',), 600),
    'filmscan3_geometry_reference_p10': (('{python}', '-O', '{source}/tests/test_geometry_reference_p10.py',), ('filmscan3', 'geometry', 'reference-oracle', 'validation',), 120),
    'filmscan3_geometry_validation': (('{python}', '{source}/tests/test_filmscan3_geometry_validation.py',), ('filmscan3', 'geometry', 'validation',), 120),
    'filmscan3_memory': (('{target:test_filmscan3_memory}',), ('cpu', 'validation', 'memory'), 60),
    'filmscan3_memory_admission': (('{target:test_filmscan3_memory_admission}',), ('cpu', 'validation', 'memory'), 60),
    'filmscan3_output_safety': (('{python}', '{source}/tests/test_filmscan3_output_safety.py', '--encoder', '{target:hypercine_encode_filmscan3}',), ('negative-control', 'output-safety',), 180),
    'filmscan3_output_transaction': (('{target:test_filmscan3_output_transaction}',), ('negative-control', 'output-safety',), 180),
    'filmscan3_planes_domain': (('{target:test_filmscan3_planes}',), ('cpu', 'filmscan3', 'planes',), 300),
    'filmscan3_quantize_simd': (('{target:test_quantize_simd}',), ('cpu', 'filmscan3', 'simd',), 180),
    'filmscan3_report_provenance': (('{python}', '-B', '{source}/tests/test_filmscan3_report_provenance.py',), ('report-provenance', 'validation',), 120),
    'filmscan3_report_provenance_optimized': (('{python}', '-B', '-O', '{source}/tests/test_filmscan3_report_provenance.py',), ('report-provenance', 'validation',), 120),
    'filmscan3_sequence_manifest': (('{python}', '{source}/tests/validate_filmscan3.py', '--probe', '{target:hypercine_reference_probe}', '--encoder', '{target:hypercine_encode_filmscan3}', '--sequence',), ('filmscan3', 'reference-oracle', 'validation',), 300),
    'filmscan3_writer_overflow': (('{target:test_filmscan3_writer_overflow}',), ('geometry', 'chunk-cap'), 300),
    'gop2_original_stage_contract': (('{python}', '-B', '{source}/tests/test_gop2_stage_contract.py',), ('gop2', 'validation',), 60),
    'gop2_reference_inventory_integrity': (('{python}', '-B', '{source}/tests/test_gop2_reference_inventory.py',), ('gop2', 'validation',), 900),
    'gop2_stage_seal_contract': (('{python}', '-B', '{source}/tests/test_gop2_stage_seal.py',), ('gop2', 'validation',), 900),
    'independent_ffmpeg_1080_contract': (('{python}', '-B', '{source}/tests/test_observe_ffmpeg_1080.py',), ('external-decode', 'validation',), 120),
    'independent_ffmpeg_1080_optimized': (('{python}', '-B', '-O', '{source}/tests/test_observe_ffmpeg_1080.py',), ('external-decode', 'validation',), 120),
    'metal_packet_capture_contract': (('{python}', '-B', '{source}/tests/test_metal_packet_capture.py',), ('contract',), 120),
    'metal_packet_capture_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_metal_packet_capture.py',), ('contract',), 120),
    'media_asic_boundary_contract': (('{python}', '-B', '{source}/tests/test_media_asic_boundary.py',), ('architecture', 'contract', 'validation',), 120),
    'media_asic_boundary_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_media_asic_boundary.py',), ('architecture', 'contract', 'validation',), 120),
    'metal_packet_capture_evidence': (('{python}', '-B', '{source}/tools/metal_packet_capture.py', '--verify', '{source}/docs/validation/metal-packet-capture-381-20261118.json', '--packet', '{source}/tests/fixtures/macos-filmscan3/flat.cfhd', '--manifest', '{source}/tests/fixtures/macos-filmscan3/manifest.json',), ('contract',), 120),
    'neon_concurrency_contract': (('{target:test_neon_concurrency}',), ('concurrency', 'cpu', 'neon',), 900),
    'wavelet_neon_bounds': (('{target:test_wavelet_neon_bounds}',), ('api', 'cpu', 'memory-safety', 'neon'), 300),
    'neon_wavelet_bitexact': (('{target:test_neon_wavelet}',), ('cpu', 'neon',), 600),
    'neon_inverse_wavelet_bitexact': (('{target:test_neon_inverse_wavelet}',), ('cpu', 'neon',), 600),
    'optimized_standalone_acceptance': (('{python}', '-O', '{source}/tests/test_optimized_standalone_acceptance.py',), ('standalone', 'validation',), 120),
    'original_descale_review_contract': (('{python}', '-B', '{source}/tests/test_original_descale_review.py',), ('scheduler', 'validation',), 900),
    'overbitrate_hysteresis_sdk_sequence': (('{target:test_overbitrate_hysteresis}',), ('cpu', 'quality',), 120),
    'p6_output_cli_integration': (('{python}', '{source}/tests/validate_p6_output_integration.py', '--encoder', '{target:hypercine_encode_filmscan3}',), ('negative-control', 'output-safety',), 180),
    'p6_output_ownership_contract': (('{python}', '{source}/tests/test_p6_writer_parity.py',), ('negative-control', 'output-safety',), 180),
    'p6_sdk_snapshot_contract': (('{python}', '-B', '{source}/tests/test_p6_sdk_snapshot.py'),
                                 ('validation', 'reference-oracle', 'negative-control'), 120),
    'p6_sdk_snapshot_optimized': (('{python}', '-B', '-O', '{source}/tests/test_p6_sdk_snapshot.py'),
                                  ('validation', 'reference-oracle', 'negative-control'), 120),
    'p6_output_ownership_optimized': (('{python}', '-O', '{source}/tests/test_p6_writer_parity.py',), ('negative-control', 'output-safety',), 180),
    'p6_profile_measure_contract': (('{python}', '{source}/tests/test_p6_profile_measure.py'),
                                    ('quality', 'oracle-contract'), 180),
    'p6_profile_measure_optimized': (('{python}', '-O', '{source}/tests/test_p6_profile_measure.py'),
                                     ('quality', 'oracle-contract'), 180),
    'p6_writer_trace_contract': (('{python}', '{source}/tests/test_p6_writer_trace.py',), ('output-safety', 'validation',), 120),
    'p6_writer_trace_optimized': (('{python}', '-O', '{source}/tests/test_p6_writer_trace.py',), ('output-safety', 'validation',), 120),
    'p7_json_contract': (('{python}', '{source}/tests/macos_decode_portability/test_json_contract.py',), ('p7', 'validation',), 60),
    'p7_plane_contract': (('{python}', '{source}/tests/macos_decode_portability/test_baseline.py',), ('p7', 'validation',), 60),
    'p7_public_sdk_fixture': (('{python}', '{source}/tests/macos_decode_portability/baseline.py', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--verify', '{source}/tests/macos_decode_portability/../../docs/validation/macos-decode-p7/public-sdk-fixture.json',), ('external-decode', 'p7', 'validation',), 180),
    # #115: bind the three telemetry registrations to their actual commands so
    # the strict inventory cannot pass on a name without a matching CTest entry.
    'phase3a_telemetry': (('{target:test_phase3a_telemetry}',), ('cpu', 'diagnostics', 'telemetry'), 120),
    'phase3a_telemetry_json': (('{python}', '-B', '{source}/tests/test_phase3a_telemetry_json.py', '{target:test_phase3a_telemetry}'), ('cpu', 'diagnostics', 'telemetry'), 120),
    'phase3a_telemetry_json_optimized': (('{python}', '-B', '-O', '{source}/tests/test_phase3a_telemetry_json.py', '{target:test_phase3a_telemetry}'), ('cpu', 'diagnostics', 'telemetry'), 120),
    'test_gpu_diagnostic_report': (('{target:test_gpu_diagnostic_report}',), ('cpu', 'diagnostics'), 60),
    'profile_enter_contract': (('{target:test_profile_enter_contract}',), ('cpu', 'encoder', 'profile',), 120),
    'qualification_report_contract': (('{python}', '-B', '{source}/ci/test_summarize_qualification.py',), ('reference-oracle', 'validation',), 120),
    'quality_state_corpus_contract': (('{python}', '-B', '{source}/tests/test_quality_state_corpus.py',), ('oracle-contract', 'quality',), 30),
    'quality_state_corpus_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_quality_state_corpus.py',), ('oracle-contract', 'quality',), 30),
    'quality_state_unit': (('{target:test_quality_state}',), ('cpu', 'quality',), 60),
    'reference_decode_contract': (('{python}', '-B', '{source}/tests/reference_decode/test_contract.py',), ('reference-decoder-contract', 'synthetic',), 120),
    'reference_corpus_claim_binding_contract': (('{python}', '-B', '{source}/tests/test_reference_corpus_claims.py',), ('reference-oracle', 'validation',), 120),
    'reference_corpus_claim_binding_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_reference_corpus_claims.py',), ('reference-oracle', 'validation',), 120),
    # #782: first reduced-resolution geometry and CPU synthetic-band reference.
    'reduced_decode_reference': (('{target:tests/reduced_decode_reference/test_reduced_decode_reference}',), ('scheduler', 'validation',), 60),
    'rgb444_allocation_failure': (('{target:tests/rgb444_boundary/test_rgb444_allocation}',), ('cpu', 'negative-control', 'rgb444',), 20),
    'rgb444_frame_rejection': (('{target:test_rgb444_frame}', 'rejection',), ('cpu', 'negative-control', 'rgb444',), 60),
    'rgb444_frame_storage': (('{target:test_rgb444_frame}', 'storage',), ('cpu', 'rgb444',), 60),
    'rgb444_p12_quality_pin': (('{python}', '{source}/tests/reference_formats/test_rgb444_p12_quality.py',), ('p12', 'rgb444', 'validation',), 120),
    'rgb444_p12_quality_table': (('{target:test_rgb444_p12_quality}',), ('cpu', 'p12', 'quality', 'rgb444',), 30),
    'rgb444_p12_reference': (('{target:tests/rgb444_reference/test_rgb444_p12_reference}', '{source}/benchmarks/results/issue17_rgb444_p12_reference_model.json',), ('cpu', 'rgb444', 'reference',), 300),
    'rgb444_p12_entropy': (('{target:tests/rgb444_reference/test_rgb444_p12_entropy}', '{source}/upstream/Example/videos/CFHDsample444.AVI', '{source}/benchmarks/results/issue17_rgb444_p12_entropy_model.json',), ('cpu', 'entropy', 'rgb444', 'reference',), 300),
    'rgb444_p12_negative': (('{target:tests/rgb444_reference/test_rgb444_p12_negative}', '{source}/upstream/Example/videos/CFHDsample444.AVI',), ('cpu', 'negative-control', 'rgb444', 'reference',), 120),
    'rgb444_p12_mutants': (('{python}', '-B', '{source}/tests/reference_formats/run_rgb444_p12_mutants.py', '--build-dir', '{build}',), ('cpu', 'mutation-control', 'rgb444', 'reference',), 1800),
    'rgb444_p12_transform_contract': (('{target:test_rgb444_transform}',), ('cpu', 'rgb444', 'transform',), 300),
    'rgb444_packet_probe': (('{python}', '{source}/tests/reference_formats/test_rgb444_probe.py',), ('rgb444', 'validation',), 60),
    'rgb444_rg48_allocation_failure': (('{target:test_rgb444_rg48_allocation}',), ('cpu', 'negative-control', 'rgb444',), 20),
    'rgb444_rg48_import': (('{target:test_rgb444_rg48}', 'import',), ('cpu', 'rg48', 'rgb444',), 60),
    'rgb444_rg48_rejection': (('{target:test_rgb444_rg48}', 'rejection',), ('cpu', 'negative-control', 'rg48', 'rgb444',), 60),
    'rgb444_rg48_replay_contract': (('{python}', '{source}/tests/test_rgb444_rg48_replay.py', '--probe', '{target:test_rgb444_rg48}',), ('rg48', 'rgb444', 'validation',), 120),
    'bitexact_oracle_gate': (('{python}', '-B', '{source}/tests/test_bitexact_oracle_gate.py', '--probe', '{target:test_bitexact_oracle_probe}',), ('bit-exact', 'reference-oracle', 'validation',), 300),
    'bitexact_oracle_gate_optimized': (('{python}', '-B', '-O', '{source}/tests/test_bitexact_oracle_gate.py', '--probe', '{target:test_bitexact_oracle_probe}',), ('bit-exact', 'reference-oracle', 'validation',), 300),
    'rgba4444_family_identity': (('{python}', '{source}/tests/reference_formats/test_rgba4444_identity.py',), ('rgba4444', 'validation',), 60),
    'format_manifest_schema': (('{python}', '-B', '{source}/tests/reference_formats/test_manifest_schema.py',), ('reference-oracle', 'validation',), 60),
    'filmscan3_corpus_manifest': (('{python}', '-B', '{source}/tests/test_filmscan3_corpus_manifest.py',), ('validation', 'reference-oracle',), 120),
    'rgba4444_f1_alpha_binding': (('{python}', '{source}/tests/reference_formats/test_rgba4444_f1_alpha_binding.py',), ('rgba4444', 'validation',), 60),
    'rgba4444_frame_rejection': (('{target:test_rgba4444_frame}', 'rejection',), ('cpu', 'negative-control', 'rgba4444',), 60),
    'rgba4444_frame_storage': (('{target:test_rgba4444_frame}', 'storage',), ('cpu', 'rgba4444',), 60),
    'rgba4444_reference_report': (('{python}', '{source}/tests/reference_formats/test_rgba4444_reference.py',), ('rgba4444', 'validation',), 60),
    'scalar_inverse_arithmetic': (('{target:tests/scalar_inverse_research/test_decode_spatial_scalar}', 'arithmetic',), ('scheduler', 'validation',), 60),
    'scalar_inverse_graph_workers_1': (('{target:tests/scalar_inverse_research/test_decode_spatial_scalar}', '1',), ('scheduler', 'validation',), 30),
    'scalar_inverse_graph_workers_16': (('{target:tests/scalar_inverse_research/test_decode_spatial_scalar}', '16',), ('scheduler', 'validation',), 30),
    'scalar_inverse_graph_workers_2': (('{target:tests/scalar_inverse_research/test_decode_spatial_scalar}', '2',), ('scheduler', 'validation',), 30),
    'scalar_inverse_graph_workers_4': (('{target:tests/scalar_inverse_research/test_decode_spatial_scalar}', '4',), ('scheduler', 'validation',), 30),
    'scalar_inverse_oracle_derivation_contract': (('{python}', '-B', '{source}/tests/test_issue542_scalar_oracle_derivation.py',), ('scheduler', 'validation',), 120),
    'scalar_inverse_rejection': (('{target:tests/scalar_inverse_research/test_decode_spatial_scalar}', 'rejection',), ('scheduler', 'validation',), 60),
    'scalar_inverse_replay_contract': (('{python}', '{source}/tests/test_scalar_inverse_replay.py', '--probe', '{target:tests/scalar_inverse_research/test_decode_spatial_scalar}',), ('scheduler', 'validation',), 120),
    'scalar_inverse_vectors': (('{python}', '{source}/tests/reference_scalar_inverse/generate_vectors.py', '--check',), ('scheduler', 'validation',), 120),
    'scheduler_generation_budget_144_workers_1': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_generation_budget_144}',
        '-DTEST_ARGUMENTS=1',
        '-DTEST_MARKER=SCHEDULER-GENERATION-BUDGET PASS',
        '-DTEST_NAME=scheduler_generation_budget_144_workers_1',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 180),
    'scheduler_generation_budget_144_workers_16': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_generation_budget_144}',
        '-DTEST_ARGUMENTS=16',
        '-DTEST_MARKER=SCHEDULER-GENERATION-BUDGET PASS',
        '-DTEST_NAME=scheduler_generation_budget_144_workers_16',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 180),
    'scheduler_generation_budget_144_workers_2': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_generation_budget_144}',
        '-DTEST_ARGUMENTS=2',
        '-DTEST_MARKER=SCHEDULER-GENERATION-BUDGET PASS',
        '-DTEST_NAME=scheduler_generation_budget_144_workers_2',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 180),
    'scheduler_generation_budget_144_workers_4': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_generation_budget_144}',
        '-DTEST_ARGUMENTS=4',
        '-DTEST_MARKER=SCHEDULER-GENERATION-BUDGET PASS',
        '-DTEST_NAME=scheduler_generation_budget_144_workers_4',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 180),
    'scheduler_t6_chain_144_workers_1': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_t6_chain_144}',
        '-DTEST_ARGUMENTS=1',
        '-DTEST_MARKER=SCHEDULER-T6 PASS',
        '-DTEST_NAME=scheduler_t6_chain_144_workers_1',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 120),
    'scheduler_t6_chain_144_workers_16': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_t6_chain_144}',
        '-DTEST_ARGUMENTS=16',
        '-DTEST_MARKER=SCHEDULER-T6 PASS',
        '-DTEST_NAME=scheduler_t6_chain_144_workers_16',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 120),
    'scheduler_t6_chain_144_workers_2': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_t6_chain_144}',
        '-DTEST_ARGUMENTS=2',
        '-DTEST_MARKER=SCHEDULER-T6 PASS',
        '-DTEST_NAME=scheduler_t6_chain_144_workers_2',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 120),
    'scheduler_t6_chain_144_workers_4': (('{cmake}',
        '-DTEST_EXECUTABLE={target:tests/decode_task_graph/test_scheduler_t6_chain_144}',
        '-DTEST_ARGUMENTS=4',
        '-DTEST_MARKER=SCHEDULER-T6 PASS',
        '-DTEST_NAME=scheduler_t6_chain_144_workers_4',
        '-P', '{source}/cmake/require_success_marker.cmake'),
        ('scheduler', 'validation',), 120),
    'sdk_gap_corpus_snapshot_contract': (('{python}', '-B', '{source}/tests/test_sdk_gap_corpus_snapshot.py',), ('reference-oracle', 'validation',), 120),
    'sdk_gap_corpus_snapshot_optimized': (('{python}', '-B', '-O', '{source}/tests/test_sdk_gap_corpus_snapshot.py',), ('reference-oracle', 'validation',), 120),
    'spatial_descale_arithmetic': (('{target:tests/decode_task_graph/test_decode_spatial_descale}', 'arithmetic',), ('scheduler', 'validation',), 120),
    'spatial_descale_cancellation': (('{target:tests/decode_task_graph/test_decode_spatial_descale}', 'cancellation',), ('scheduler', 'validation',), 120),
    'spatial_descale_contract': (('{python}', '-B', '{source}/tests/test_spatial_descale_contract.py',), ('scheduler', 'validation',), 60),
    'spatial_descale_contract_mutations': (('{python}', '-B', '{source}/tests/test_spatial_descale_contract_mutations.py',), ('scheduler', 'validation',), 60),
    'spatial_descale_contract_mutations_optimized': (('{python}', '-B', '-O', '{source}/tests/test_spatial_descale_contract_mutations.py',), ('scheduler', 'validation',), 60),
    'spatial_descale_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_spatial_descale_contract.py',), ('scheduler', 'validation',), 60),
    'spatial_descale_graph_workers_1': (('{target:tests/decode_task_graph/test_decode_spatial_descale}', '1',), ('scheduler', 'validation',), 120),
    'spatial_descale_graph_workers_16': (('{target:tests/decode_task_graph/test_decode_spatial_descale}', '16',), ('scheduler', 'validation',), 120),
    'spatial_descale_graph_workers_2': (('{target:tests/decode_task_graph/test_decode_spatial_descale}', '2',), ('scheduler', 'validation',), 120),
    'spatial_descale_graph_workers_4': (('{target:tests/decode_task_graph/test_decode_spatial_descale}', '4',), ('scheduler', 'validation',), 120),
    'spatial_descale_rejection': (('{target:tests/decode_task_graph/test_decode_spatial_descale}', 'rejection',), ('scheduler', 'validation',), 120),
    'standalone_color': (('{target:test_standalone}', 'color',), ('cpu', 'standalone',), 60),
    'standalone_entropy': (('{target:test_standalone}', 'entropy',), ('cpu', 'standalone',), 60),
    'standalone_external_128x24': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--width', '128', '--height', '24', '--patterns', 'flat', 'canonical', '--output-dir', '{build}/samples-128x24',), ('external-decode', 'validation',), 300),
    'standalone_external_128x4096': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--width', '128', '--height', '4096', '--patterns', 'flat', 'canonical', '--output-dir', '{build}/samples-128x4096',), ('external-decode', 'validation',), 300),
    'standalone_external_1920x1080': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--width', '1920', '--height', '1080', '--patterns', 'flat', 'gradient', 'canonical', 'noise', 'checker', 'edges', 'impulse', '--output-dir', '{build}/samples-1920x1080',), ('external-decode', 'validation',), 300),
    'standalone_external_2048x1024': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--width', '2048', '--height', '1024', '--patterns', 'flat', 'canonical', '--output-dir', '{build}/samples-2048x1024',), ('external-decode', 'validation',), 300),
    'standalone_external_256x256': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--width', '256', '--height', '256', '--patterns', 'flat', 'gradient', 'canonical', 'noise', 'checker', 'edges', 'impulse', '--output-dir', '{build}/samples-256x256',), ('external-decode', 'validation',), 300),
    'standalone_external_384x40': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--width', '384', '--height', '40', '--patterns', 'flat', 'canonical', '--output-dir', '{build}/samples-384x40',), ('external-decode', 'validation',), 300),
    'standalone_external_4096x24': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--width', '4096', '--height', '24', '--patterns', 'flat', 'canonical', '--output-dir', '{build}/samples-4096x24',), ('external-decode', 'validation',), 300),
    'standalone_external_decode': (('{python}', '{source}/tests/validate_standalone.py', '--encoder', '{target:hypercine_encode_smoke}', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--output-dir', '{build}/samples',), ('external-decode', 'validation',), 300),
    'standalone_geometry': (('{target:test_standalone}', 'geometry',), ('cpu', 'standalone',), 60),
    'standalone_oracle_fixtures': (('{cmake}', '-DFIXTURES={source}/tests/fixtures/standalone', '-DENCODER={target:hypercine_encode_smoke}', '-DOUTPUT={build}/oracle-fixture-check', '-P', '{source}/tests/verify_oracle_fixtures.cmake',), ('fixtures', 'validation',), 120),
    'standalone_oracle_replay_isolation': (('{python}', '-B', '{source}/tests/test_isolated_oracle_replay.py',), ('negative-control', 'reference-oracle', 'validation',), 60),
    'standalone_quantization': (('{target:test_standalone}', 'quantization',), ('cpu', 'standalone',), 60),
    'standalone_sample': (('{target:test_standalone}', 'sample',), ('cpu', 'standalone',), 60),
    'standalone_wavelet': (('{target:test_standalone}', 'wavelet',), ('cpu', 'standalone',), 60),
    'standalone_windows_oracle_replay': (('{python}', '{source}/tests/run_isolated_oracle_replay.py', '--windows-fixtures', '{source}/tests/fixtures/windows-oracle', '--ffmpeg', '{ffmpeg}', '--ffprobe', '{ffprobe}', '--scratch-parent', '{build}/windows-oracle-replay',), ('external-decode', 'reference-oracle', 'validation',), 300),
    'temporal_attachment_144_workers_1': (('{target:tests/decode_task_graph/test_temporal_attachment_144}', '1',), ('scheduler', 's3',), 120),
    'temporal_attachment_144_workers_16': (('{target:tests/decode_task_graph/test_temporal_attachment_144}', '16',), ('scheduler', 's3',), 120),
    'temporal_attachment_144_workers_2': (('{target:tests/decode_task_graph/test_temporal_attachment_144}', '2',), ('scheduler', 's3',), 120),
    'temporal_attachment_144_workers_4': (('{target:tests/decode_task_graph/test_temporal_attachment_144}', '4',), ('scheduler', 's3',), 120),
    'test_compare_sdk_oracle': (('{python}', '{source}/tests/test_compare_sdk_oracle.py',), ('reference-oracle',), 120),
    'test_compare_sdk_oracle_optimized': (('{python}', '-B', '-O', '{source}/tests/test_compare_sdk_oracle.py',), ('reference-oracle',), 120),
    'test_cuda_host_compiler_contract': (('{python}', '-B', '{source}/tests/../ci/test_cuda_host_compiler.py',), ('toolchain', 'validation',), 900),
    # #383 S3: each generation-control run measured ~234 s on Windows; the
    # registered ceiling is now 900 s after a 281 s solo and >300 s loaded
    # observation on a contended 16-vCPU Windows guest (2026-12-30).
    'test_generation_control': (('{python}', '-B', '{source}/tests/test_generation_control.py',), ('quality-control', 'validation',), 900),
    'test_generation_control_optimized': (('{python}', '-B', '-O', '{source}/tests/test_generation_control.py',), ('quality-control', 'validation',), 900),
    # #383: the native CPU generation contract binds both Python modes to the
    # built probe executable; the registered ceiling is 120 s.
    'cpu_generation_contract': (('{python}', '-B', '{source}/tests/test_cpu_generation_control.py', '{target:cpu_generation_probe}',), ('cpu', 'quality-control',), 120),
    'cpu_generation_contract_optimized': (('{python}', '-B', '-O', '{source}/tests/test_cpu_generation_control.py', '{target:cpu_generation_probe}',), ('cpu', 'quality-control',), 120),
    'test_rca159_witness_contract': (('{python}', '{source}/tests/test_rca159_witness.py',), ('validation',), 60),
    'test_rca160_all_channel_contract': (('{python}', '-B', '{source}/tests/test_rca160_all_channel_contract.py',), ('validation',), 900),
    'test_rca160_ledger_audit': (('{python}', '-B', '{source}/tests/test_rca160_ledger_audit.py',), ('recorded-ledger', 'validation',), 60),
    'test_rca195_band0_relation_contract': (('{python}', '-B', '{source}/tests/test_rca195_band0_relation.py',), ('validation',), 60),
    'test_reference_release_inventory': (('{python}', '{source}/tests/test_reference_release.py',), ('reference-oracle',), 60),
    'upstream_immutable': (('{python}', '-B', '{source}/ci/check_upstream_immutable.py', '--repo', '{source}',), ('reference-oracle', 'validation',), 120),
    'upstream_immutable_guardrails': (('{python}', '-B', '{source}/ci/test_upstream_immutable.py',), ('reference-oracle', 'validation',), 120),
    'upstream_off_archive_scan': (('{python}', '-B', '{source}/tests/test_upstream_off_archive_scan.py',), ('bounded-read', 'validation',), 30),
    'upstream_off_archive_scan_optimized': (('{python}', '-B', '-O', '{source}/tests/test_upstream_off_archive_scan.py',), ('bounded-read', 'validation',), 30),
    'cpu_inverse_arithmetic_discriminator': (('{target:test_inverse_cpu_arithmetic}',), ('cpu', 'wavelet', 'arithmetic',), 60),
    'cpu_inverse_plane_tail': (('{target:test_inverse_plane_tail}',), ('cpu', 'wavelet', 'arithmetic',), 60),
    # #542: pin the multilevel inverse composition target and its 60 s ceiling.
    'inverse_spatial_multilevel': (('{target:test_inverse_spatial_multilevel}',), ('cpu', 'wavelet', 'contract'), 60),
    'wavelet_cpu_bounds': (('{target:test_wavelet_cpu_bounds}',), ('api', 'cpu', 'memory-safety',), 300),
    'wavelet_isa_parallel_sessions': (('{target:test_wavelet_isa_parallel_sessions}',), ('concurrency', 'cpu', 'neon',), 900),
    'wavelet_isa_session_policy': (('{target:test_wavelet_isa_policy}',), ('concurrency', 'cpu', 'neon',), 600),
    'wavelet_simd_exact': (('{target:test_wavelet_simd}',), ('cpu', 'simd', 'wavelet',), 300),
    'wavelet_simd_packets': (('{target:test_wavelet_simd_packets}', '{source}/tests/fixtures/macos-filmscan3/flat.cfhd',), ('cpu', 'simd', 'wavelet',), 300),
    'windows_reference_guardrails': (('{python}', '{source}/tests/test_windows_reference.py',), ('reference-oracle', 'validation',), 120),
    # #364: the bounded corpus-artifact read is registered in both Python modes.
    'windows_reference_bounds': (('{python}', '-B', '{source}/tests/test_windows_reference_bounds.py',), ('bounded-read', 'reference-oracle', 'validation'), 60),
    'windows_reference_bounds_optimized': (('{python}', '-B', '-O', '{source}/tests/test_windows_reference_bounds.py',), ('bounded-read', 'reference-oracle', 'validation'), 60),
    'windows_reference_inputs': (('{python}', '{source}/tests/validate_windows_reference.py', '--probe', '{target:hypercine_reference_probe}', '--inputs-only', '--output', '{build}/windows-reference-inputs-report.json',), ('reference-oracle', 'validation',), 120),
    'windows_reference_parser': (('{python}', '{source}/tests/test_reference_sample.py',), ('reference-oracle', 'validation',), 60),
    'windows_reference_process_contract': (('{python}', '-B', '{source}/tests/test_windows_reference_process.py',), ('reference-oracle', 'validation',), 120),
    'windows_reference_report_artifact': (('{python}', '-B', '{source}/tests/check_windows_report_artifact.py', '--report', '{build}/windows-reference-inputs-report.json', '--probe', '{target:hypercine_reference_probe}',), ('report-provenance', 'validation',), 30),
    'windows_reference_report_provenance': (('{python}', '-B', '{source}/tests/test_report_provenance.py',), ('report-provenance', 'validation',), 60),
    'windows_reference_sdk_coefficients': (('{python}', '{source}/tests/test_reference_sample.py', '--probe', '{target:hypercine_reference_probe}',), ('reference-oracle', 'validation',), 120),
    'windows_sdk_corpus_contract': (('{python}', '-B', '{source}/tests/test_windows_sdk_corpus.py',), ('reference-oracle', 'validation',), 120),
    'windows_sdk_snapshot_contract': (('{python}', '-B', '{source}/tests/test_windows_sdk_snapshots.py',), ('reference-oracle', 'validation',), 120),
    'windows_sdk_snapshot_optimized': (('{python}', '-B', '-O', '{source}/tests/test_windows_sdk_snapshots.py',), ('reference-oracle', 'validation',), 120),
}


COMPAT_COMMAND_PROPERTIES = {
    'compat_qualification_matrix': (('contract',), 300),
    'compat_qualification_matrix_optimized': (('contract',), 300),
    'compat_qualification_committed_matrix': (('contract',), 300),
    # #381: the Windows FFmpeg 9.0.2 record guards are registered beside the
    # Linux compat matrix; the pair must stay bound in the strict gate.
    'compat_qualification_windows_record': (('contract',), 120),
    'compat_qualification_windows_record_optimized': (('contract',), 120),
}


def _required_token(template, source, python, build, path_class, tools):
    source, build = path_class(source), path_class(build)
    windows = bool(path_class('C:/build').drive)

    def replace(match):
        key, argument = match.group(1), match.group(2)
        if key == 'python':
            return str(python)
        if key == 'source':
            return str(source)
        if key == 'build':
            return str(build)
        if key == 'target':
            return str(build / (argument + ('.exe' if windows else '')))
        if key in ('ffmpeg', 'ffprobe', 'cmake') and tools and key in tools:
            return str(path_class(tools[key]))
        raise ValueError('required CTest tool unavailable: ' + key)

    return re.sub(r'\{([a-z]+)(?::([^}]+))?\}', replace, template)


def required_expected_commands(source, python, build, path_class=Path, tools=None, *, metal=False):
    expected = {}
    specs = dict(REQUIRED_COMMAND_SPECS)
    if metal:
        specs.update(METAL_WORKSPACE_COMMAND_SPECS)
    for name, (templates, labels, timeout) in specs.items():
        command = []
        path_tokens = []
        for template in templates:
            command.append(_required_token(template, source, python, build, path_class, tools))
            path_tokens.append('{' in template)
        expected[name] = {'command': command, 'path_tokens': path_tokens,
                          'labels': labels, 'timeout': timeout}
    return expected


def _validate_required_properties(name, test, labels_expected, timeout_expected):
    properties = {prop.get('name'): prop.get('value')
                  for prop in test.get('properties', [])}
    labels = properties.get('LABELS')
    if (not isinstance(labels, list) or len(labels) != len(labels_expected)
            or any(not isinstance(label, str) for label in labels)
            or set(labels) != set(labels_expected)):
        raise ValueError('invalid required CTest labels: ' + name)
    value = properties.get('TIMEOUT')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != timeout_expected:
        raise ValueError('invalid required CTest timeout: ' + name)


def _backend_properties(name, test, build, path_class, extra):
    # A failing child can produce passing JUnit via WILL_FAIL or a
    # matching PASS_REGULAR_EXPRESSION. Bind the execution context too.
    properties = {}
    allowed = ('LABELS', 'TIMEOUT', 'WORKING_DIRECTORY') + extra
    entries = test.get('properties')
    if not isinstance(entries, list):
        raise ValueError('missing conditional CTest properties: ' + name)
    for prop in entries:
        key = prop.get('name') if isinstance(prop, dict) else None
        if key not in allowed or key in properties:
            raise ValueError('unexpected or duplicate conditional CTest property: ' + name)
        properties[key] = prop.get('value')
    if 'WORKING_DIRECTORY' in properties:
        directory = properties['WORKING_DIRECTORY']
        if not isinstance(directory, str) or path_class(directory) != build:
            raise ValueError('invalid conditional CTest working directory: ' + name)
    return properties


def validate_required_commands(document, source, python, build, path_class=Path, tools=None, *, metal=False):
    """Bind the remaining mandatory names to their CTest commands and properties."""
    source, build = path_class(source), path_class(build)
    expected = required_expected_commands(source, python, build, path_class, tools, metal=metal)
    compat = set(COMPAT_COMMAND_PROPERTIES)
    remaining = set(REQUIRED) - set(VC5_TEST_SPECS) - {'standalone_gate_guardrails'} - compat
    if metal:
        remaining.update(METAL_WORKSPACE_COMMAND_SPECS)
    extra = sorted(remaining - set(expected))
    if extra:
        raise ValueError('unbound REQUIRED CTest registration: ' + ', '.join(extra))
    stale = sorted(set(expected) - remaining)
    if stale:
        raise ValueError('unknown REQUIRED CTest command binding: ' + ', '.join(stale))
    for name, spec in expected.items():
        matches = [test for test in document['tests'] if test.get('name') == name]
        if len(matches) != 1:
            raise ValueError('missing/duplicate required CTest registration: ' + name)
        if name in ('cpu_generation_contract', 'cpu_generation_contract_optimized',
                    'bitexact_oracle_gate', 'bitexact_oracle_gate_optimized', 'entropy_pack_oracle',
                    'reference_corpus_claim_binding_contract',
                    'reference_corpus_claim_binding_contract_optimized'):
            # Trace, oracle and corpus checks must propagate failed assertions to CTest.
            _backend_properties(name, matches[0], build, path_class, ())
        if name in ('vulkan_s23_diagnostic_privacy',
                    'vulkan_s23_diagnostic_privacy_optimized'):
            # S23 diagnostic controls are CPU-only: reject disabled, skip,
            # inverted-exit or output-based exit overrides and stray properties.
            _backend_properties(name, matches[0], build, path_class, ())
        actual = matches[0].get('command')
        if not isinstance(actual, list) or len(actual) != len(spec['command']):
            raise ValueError('invalid required CTest command: ' + name)
        for got, want, path_token in zip(actual, spec['command'], spec['path_tokens']):
            if not isinstance(got, str) or (path_class(got) != path_class(want)
                                           if path_token else got != want):
                raise ValueError('invalid required CTest command: ' + name)
        if name == 'test_rca195_band0_relation_contract':
            # S4 is registered in the graph subdirectory. A failed contract
            # must propagate even when the script, labels and timeout match.
            directory = build / 'tests' / 'decode_task_graph'
            _backend_properties(name, matches[0], directory, path_class, ())
        if name == 'cpu_host_encoder_packets':
            # A pixel mismatch must fail even when the executable and labels are correct.
            _backend_properties(name, matches[0], build, path_class, ())
        if name in METAL_WORKSPACE_COMMAND_SPECS:
            # The peak probe measures shared device allocation in isolation.
            peak = name == 'filmscan3_metal_workspace_peak'
            props = _backend_properties(name, matches[0], build, path_class,
                                        ('RUN_SERIAL',) if peak else ())
            if peak and props.get('RUN_SERIAL') is not True:
                raise ValueError('Metal workspace peak must run serially: ' + name)
        if name in ('test_decoder_cpu', 'cpu_host_picture', 'cpu_host_picture_reduced',
                    'reduced_decode_reference'):
            # All four tests must propagate failures. The reference is
            # registered in its own build subdirectory beside its executable.
            directory = path_class(spec['command'][0]).parent
            _backend_properties(name, matches[0], directory, path_class, ())
        if name in ('p6_sdk_snapshot_contract', 'p6_sdk_snapshot_optimized',
                    'p6_profile_measure_contract', 'p6_profile_measure_optimized'):
            _backend_properties(name, matches[0], build, path_class, ())
        _validate_required_properties(name, matches[0], spec['labels'], spec['timeout'])
    for name, (labels, timeout) in COMPAT_COMMAND_PROPERTIES.items():
        matches = [test for test in document['tests'] if test.get('name') == name]
        if len(matches) != 1:
            raise ValueError('missing/duplicate required CTest registration: ' + name)
        _validate_required_properties(name, matches[0], labels, timeout)


def _validate_replay_compiler(name, properties, cache):
    # CMake supplies ID and version as text. Only the compiler path is in
    # CMakeCache. Report no path or environment value in the diagnostic.
    env = properties.get('ENVIRONMENT')
    compiler = cache.get('CMAKE_CXX_COMPILER')
    if (not isinstance(compiler, str) or not compiler or not isinstance(env, list)
            or len(env) != 1 or not isinstance(env[0], str)
            or not re.fullmatch(r'HYPERCINE_TEST_COMPILER=[\w+-]+ \d+(?:\.\d+)* \('
                                + re.escape(compiler) + r'\)', env[0])):
        raise ValueError('invalid report compiler environment: ' + name)


def _validate_cpu_replays(document, cache, source, python, build, path_class):
    """Match the optional original-data runs to the selected roots and CPU tools."""
    tier = cache.get('HYPERCINE_REFERENCE_CORPUS_ROOT')
    sequence = cache.get('HYPERCINE_FS3_SEQUENCE_ROOT')
    probe = _required_token('{target:hypercine_reference_probe}', source, python, build, path_class, None)
    encoder = _required_token('{target:hypercine_encode_filmscan3}', source, python, build, path_class, None)
    encode = [str(python), str(source / 'tests/validate_filmscan3.py'), '--probe', probe,
              '--encoder', encoder, '--corpus-root']
    for name, root, command in (
            ('windows_reference_binaries', tier,
             [str(python), str(source / 'tests/test_reference_sample.py'),
              '--corpus-root', tier, '--probe', probe]),
            ('filmscan3_actual_tier_a', tier, [*encode, tier, '--inject-metadata']),
            ('filmscan3_actual_sequence', sequence, [*encode, sequence, '--sequence', '--inject-metadata'])):
        matches = [t for t in document['tests'] if t.get('name') == name]
        if not root:
            if matches:
                raise ValueError('unexpected CPU replay registration: ' + name)
            continue
        if len(matches) != 1:
            raise ValueError('missing or duplicate CPU replay registration: ' + name)
        test = matches[0]
        actual = test.get('command')
        if not isinstance(root, str) or not isinstance(actual, list) or len(actual) != len(command):
            raise ValueError('invalid CPU replay command: ' + name)
        for got, want in zip(actual, command):
            if not isinstance(got, str) or (got != want if want.startswith('--')
                                            else path_class(got) != path_class(want)):
                raise ValueError('invalid CPU replay command: ' + name)
        extra = () if name == 'windows_reference_binaries' else ('ENVIRONMENT',)
        properties = _backend_properties(name, test, build, path_class, extra)
        if set(properties) != {'WORKING_DIRECTORY', *extra}:
            raise ValueError('invalid CPU replay properties: ' + name)
        if extra:
            _validate_replay_compiler(name, properties, cache)


def validate_conditional_commands(document, cache, source, python, build,
                                  path_class=Path):
    """Bind enabled conditional registrations to their canonical CTest entries."""
    source, build = path_class(source), path_class(build)
    _validate_cpu_replays(document, cache, source, python, build, path_class)
    for name, (option, templates, labels_expected, timeout_expected,
               skip_expected) in CONDITIONAL_COMMAND_SPECS.items():
        matches = [test for test in document['tests'] if test.get('name') == name]
        if not cmake_enabled(cache.get(option, '')):
            if matches:
                raise ValueError('disabled backend has a conditional CTest registration: ' + name)
            continue
        if len(matches) != 1:
            raise ValueError('missing/duplicate conditional CTest registration: ' + name)
        expected = []
        path_tokens = []
        for template in templates:
            expected.append(_required_token(template, source, python, build,
                                            path_class, None))
            path_tokens.append('{' in template)
        actual = matches[0].get('command')
        if not isinstance(actual, list) or len(actual) != len(expected):
            raise ValueError('invalid conditional CTest command: ' + name)
        for got, want, path_token in zip(actual, expected, path_tokens):
            if not isinstance(got, str) or (path_class(got) != path_class(want)
                                           if path_token else got != want):
                raise ValueError('invalid conditional CTest command: ' + name)
        extra = () if skip_expected is None else ('SKIP_RETURN_CODE',)
        properties = _backend_properties(name, matches[0], build, path_class, extra)
        labels = properties.get('LABELS')
        if (not isinstance(labels, list) or len(labels) != len(labels_expected)
                or any(not isinstance(label, str) for label in labels)
                or set(labels) != set(labels_expected)):
            raise ValueError('invalid conditional CTest labels: ' + name)
        value = properties.get('TIMEOUT')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != timeout_expected:
            raise ValueError('invalid conditional CTest timeout: ' + name)
        if skip_expected is None:
            if 'SKIP_RETURN_CODE' in properties:
                raise ValueError('unexpected conditional CTest skip return code: ' + name)
        else:
            value = properties.get('SKIP_RETURN_CODE')
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != skip_expected:
                raise ValueError('invalid conditional CTest skip return code: ' + name)


def validate_metal_encoder_commands(document, cache, source, build, path_class=Path):
    """Match the encoder tests to actual Metal binaries before trusting a passing JUnit."""
    source, build = path_class(source), path_class(build)
    required = required_tests(cache)
    python = cache.get('_Python3_EXECUTABLE')
    ffmpeg = cache.get('HYPERCINE_FFMPEG_EXECUTABLE')
    pair = ['--encoder', str(build / 'hypercine_encode_filmscan3_metal'),
            '--cpu-encoder', str(build / 'hypercine_encode_filmscan3')]

    def check(name, command, labels=(), timeout=None, *, serial=False, report=False):
        matches = [t for t in document['tests'] if t.get('name') == name]
        if name not in required:
            if matches:
                raise ValueError('unexpected Metal encoder registration: ' + name)
            return
        if len(matches) != 1:
            raise ValueError('missing or duplicate Metal encoder registration: ' + name)
        test = matches[0]
        if not all(isinstance(arg, str) and arg for arg in command) or test.get('command') != command:
            raise ValueError('invalid Metal encoder command: ' + name)
        extra = ('ENVIRONMENT',) if report else ('RUN_SERIAL',) if serial else ()
        props = _backend_properties(name, test, build, path_class, extra)
        if 'WORKING_DIRECTORY' not in props or (serial and props.get('RUN_SERIAL') is not True):
            raise ValueError('invalid Metal encoder execution context: ' + name)
        expected = ('metal', 'gpu-required', *labels)
        actual = props.get('LABELS')
        if (not isinstance(actual, list) or len(actual) != len(expected)
                or any(label not in actual for label in expected)):
            raise ValueError('invalid Metal encoder labels: ' + name)
        if (timeout is None and 'TIMEOUT' in props) or (timeout is not None and props.get('TIMEOUT') != timeout):
            raise ValueError('invalid Metal encoder timeout: ' + name)
        if report:
            _validate_replay_compiler(name, props, cache)

    check('encoder_metal_session_packets', [str(build / 'test_encoder_metal_session')],
          ('encoder', 'session'), 600, serial=True)
    check('encoder_metal_profile_matrix', [str(build / 'test_encoder_metal_profile_matrix')],
          ('encoder', 'profile-measurement'), 1800, serial=True)
    check('filmscan3_metal_required', [str(build / 'test_metal_filmscan3')])
    check('filmscan3_metal_multisession', [str(build / 'test_metal_multisession')], ('concurrency',), 3600)
    check('filmscan3_metal_geometry_matrix', [str(build / 'test_metal_filmscan3_geometry_matrix')], timeout=3600)
    check('filmscan3_metal_4k_encoder', [str(build / 'test_metal_filmscan3_4k')], timeout=1800)
    check('filmscan3_metal_4k_ffmpeg_gate',
          [python, str(source / 'tests/validate_filmscan3_4k_ffmpeg.py'), *pair, '--require-metal',
           '--frames', '16', '--ffmpeg', ffmpeg, '--ffprobe', cache.get('HYPERCINE_FFPROBE_EXECUTABLE')],
          ('external-decode',), 1800, serial=True)
    for gate, args in (
            ('autonomous_manifest', []),
            ('sequence_manifest', ['--sequence']),
            ('actual_tier_a', ['--corpus-root', cache.get('HYPERCINE_REFERENCE_CORPUS_ROOT'), '--inject-metadata']),
            ('actual_sequence', ['--sequence', '--corpus-root', cache.get('HYPERCINE_FS3_SEQUENCE_ROOT'),
                                 '--inject-metadata']),
            ('external_decode', ['--ffmpeg', ffmpeg])):
        check('filmscan3_metal_' + gate,
              [python, str(source / 'tests/validate_filmscan3.py'), '--probe', str(build / 'hypercine_reference_probe'),
               *pair, '--report', str(build / ('metal-' + gate + '.json')), *args], report=True)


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
    validate_metal_inverse26_registration(document, build,
                                         enabled=cmake_enabled(cache.get('HYPERCINE_ENABLE_METAL', '')))
    validate_required_commands(document, Path(__file__).resolve().parents[1],
                              cache['_Python3_EXECUTABLE'], build,
                              metal=cmake_enabled(cache.get('HYPERCINE_ENABLE_METAL', '')),
                              tools={'ffmpeg': cache['HYPERCINE_FFMPEG_EXECUTABLE'],
                                     'ffprobe': cache['HYPERCINE_FFPROBE_EXECUTABLE'],
                                     'cmake': cache.get('CMAKE_COMMAND', 'cmake')})
    validate_conditional_commands(document, cache, Path(__file__).resolve().parents[1],
                                  cache['_Python3_EXECUTABLE'], build)
    validate_metal_encoder_commands(document, cache, Path(__file__).resolve().parents[1], build)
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
