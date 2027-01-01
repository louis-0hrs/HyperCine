#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bounded worker-cap / affinity arms for RCA #159 (slice S4).

Each arm pins the process to N logical processors (1, 2, 4, 8) with ``taskset``
and sets the decoder worker cap ``TAG_CPU_MAX`` to N. The repository probe
``tools/hypercine_decoder_thread_probe.cpp`` sets ``TAG_PROCESS_PATH`` to
``PROCESSING_ALL_ON``, decodes a synthetic gradient packet encoded once per run
(no private bytes), and emits JSONL in the existing probe vocabulary consumed by
``ci/build_rca159_evidence.py``.

Every fresh process has a 20 s deadline (``--timeout``) and is run in its own
session so a timeout kills the whole process group. The report records each
process's return code, timeout flag and clean-exit flag. Evidence kind is
``linux_synthetic_control``: it is a synthetic control, never an original-SDK
matched-input oracle and never reported as PASS.

This host is a shared 48-logical-CPU machine, so every arm is labelled
``host_contended`` and ``vm_controlled`` false. No private instrumented copy is
used, so band valid/started words are not measured here; that is recorded as an
explicit limit rather than inferred from frame digests.

Exit codes: 0 complete (still SYNTHETIC_CONTROL, never PASS), 1 blocked or
incomplete (timeout, non-clean exit, missing measurement), 2 usage/invalid plan,
77 explicit prerequisite skip with ``--skip-if-unavailable`` (unavailable
taskset or too few allowed CPUs before the first arm). A requested matrix that
starts and is then incomplete still fails closed with 1.
"""
import argparse
from collections import Counter
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import platform

SCHEMA = 'hypercine.rca159_worker_cap_affinity/1'
ISSUE = 'https://github.com/louis-0hrs/HyperCine/issues/159'
SLICE = 'S4'
LICENSE = 'MIT OR Apache-2.0'
EVIDENCE_KIND = 'linux_synthetic_control'
CLASSIFICATION = 'SYNTHETIC_CONTROL'
ORACLE_KIND = 'original_sdk_matched_input'
STATUS_COMPLETE = 'COMPLETE'
STATUS_BLOCKED = 'BLOCKED_INCOMPLETE'
STATUS_PREREQUISITE_SKIP = 'SKIP_PREREQUISITES'
PREREQUISITE_SKIP_EXIT = 77

DEFAULT_LPS = (1, 2, 4, 8)
VALID_LPS = frozenset(DEFAULT_LPS)
DEFAULT_PROCESSES_PER_ARM = 20
DEFAULT_CALLS_PER_PROCESS = 1
DEFAULT_CHILD_TIMEOUT_SECONDS = 20
MAX_JSONL_LINE_BYTES = 4096
MAX_CAPTURE_BYTES = 1 << 20
HEX64 = re.compile(r'^[0-9a-f]{64}$')
CPU_SPEC = re.compile(r'^[0-9]+(-[0-9]+)?(,[0-9]+(-[0-9]+)?)*$')

CALL_FIELDS = ('call', 'status', 'code', 'width', 'height', 'pitch',
               'frame_sha256', 'decoder_threads', 'worker_threads',
               'affinity_cpus', 'cpu_max')
HEADER_FIELDS = ('packet_bytes', 'packet_sha256', 'affinity_cpus', 'cpu_max')
PROCESS_ERROR_BOUND = 5


class UsageError(ValueError):
    """Invalid CLI input or plan; maps to exit code 2."""


def _is_positive_int(value):
    return type(value) is int and value > 0


def _compress_cpus(cpus):
    """Format sorted CPU ids as a taskset list, compressing consecutive ranges."""
    if not cpus:
        raise UsageError('no allowed CPUs available')
    ranges = []
    start = previous = cpus[0]
    for cpu in cpus[1:]:
        if cpu == previous + 1:
            previous = cpu
            continue
        ranges.append((start, previous))
        start = previous = cpu
    ranges.append((start, previous))
    return ','.join(str(a) if a == b else '%d-%d' % (a, b) for a, b in ranges)


def affinity_spec_for(lp, allowed_cpus):
    if not _is_positive_int(lp):
        raise UsageError('LP count must be a positive integer')
    allowed = sorted(set(int(cpu) for cpu in allowed_cpus))
    if lp > len(allowed):
        raise UsageError('LP=%d needs %d CPUs but only %d are allowed'
                         % (lp, lp, len(allowed)))
    return _compress_cpus(allowed[:lp])


def parse_affinity_map(items):
    """Parse repeated LP=SPEC overrides; used by negative controls."""
    result = {}
    for item in items or []:
        if '=' not in item:
            raise UsageError('affinity map entry must be LP=SPEC')
        key, value = item.split('=', 1)
        try:
            lp = int(key)
        except ValueError as error:
            raise UsageError('affinity map LP must be an integer') from error
        if lp in result:
            raise UsageError('duplicate affinity map entry for LP=%d' % lp)
        if not value or not CPU_SPEC.match(value):
            raise UsageError('invalid affinity CPU spec for LP=%d' % lp)
        result[lp] = value
    return result


def parse_bindings(items):
    result = {}
    for item in items or []:
        if '=' not in item:
            raise UsageError('binding must be KEY=VALUE')
        key, value = item.split('=', 1)
        if not key or key in result:
            raise UsageError('invalid or duplicate binding key')
        result[key] = value
    return result


def build_plan(lps, affinity_map=None, processes=DEFAULT_PROCESSES_PER_ARM,
               timeout=DEFAULT_CHILD_TIMEOUT_SECONDS, allowed_cpus=None,
               calls_per_process=DEFAULT_CALLS_PER_PROCESS):
    overrides = parse_affinity_map(affinity_map)
    if allowed_cpus is None:
        allowed_cpus = sorted(os.sched_getaffinity(0))
    arms = []
    for lp in lps:
        if lp not in VALID_LPS:
            raise UsageError('LP arm must be one of 1, 2, 4, 8 (got %r)' % (lp,))
        spec = overrides.get(lp, affinity_spec_for(lp, allowed_cpus))
        arms.append({
            'arm': 'lp%d' % lp,
            'lp': lp,
            'cpu_max': lp,
            'affinity_cpus': lp,
            'affinity_spec': spec,
            'metadata_tags': ['TAG_CPU_MAX', 'TAG_PROCESS_PATH'],
            'process_path': 'PROCESSING_ALL_ON',
        })
    unknown = sorted(set(overrides) - set(lps))
    if unknown:
        raise UsageError('affinity map covers LP not in the plan: %s' % unknown)
    return {
        'arms': arms,
        'processes_per_arm': processes,
        'calls_per_process': calls_per_process,
        'child_timeout_seconds': timeout,
    }


def validate_plan(plan):
    if not isinstance(plan, dict):
        raise UsageError('plan must be an object')
    for key in ('arms', 'processes_per_arm', 'calls_per_process',
                'child_timeout_seconds'):
        if key not in plan:
            raise UsageError('plan missing %s' % key)
    arms = plan['arms']
    if not isinstance(arms, list) or not arms:
        raise UsageError('plan must contain at least one arm')
    seen = set()
    for arm in arms:
        if not isinstance(arm, dict):
            raise UsageError('arm must be an object')
        for field in ('arm', 'lp', 'cpu_max', 'affinity_cpus', 'affinity_spec'):
            if field not in arm:
                raise UsageError('arm missing %s' % field)
        lp = arm['lp']
        if type(lp) is not int or lp not in VALID_LPS:
            raise UsageError('LP arm must be one of 1, 2, 4, 8 (got %r)' % (lp,))
        if lp in seen:
            raise UsageError('duplicate LP arm %d' % lp)
        seen.add(lp)
        if type(arm['cpu_max']) is not int or arm['cpu_max'] != lp:
            raise UsageError('arm lp%d must set cpu_max=%d' % (lp, lp))
        if type(arm['affinity_cpus']) is not int or arm['affinity_cpus'] != lp:
            raise UsageError('arm lp%d must expect affinity_cpus=%d' % (lp, lp))
        if (not isinstance(arm['affinity_spec'], str)
                or not CPU_SPEC.match(arm['affinity_spec'])):
            raise UsageError('arm lp%d has invalid affinity spec' % lp)
    if not _is_positive_int(plan['processes_per_arm']):
        raise UsageError('processes_per_arm must be a positive integer')
    if not _is_positive_int(plan['calls_per_process']):
        raise UsageError('calls_per_process must be a positive integer')
    timeout = plan['child_timeout_seconds']
    if (type(timeout) not in (int, float) or not math.isfinite(timeout)
            or timeout <= 0):
        raise UsageError('child_timeout_seconds must be a positive finite number')
    return plan


def probe_prerequisites(taskset, lps):
    """Return the unmet host prerequisites for the requested LP matrix.

    Checked before the first arm so an optional positive CTest run can report
    an explicit prerequisite skip. A matrix that passes this probe and then
    turns out incomplete still fails closed.
    """
    unmet = []
    executable = taskset if os.path.sep in taskset else shutil.which(taskset)
    if not executable or not (os.path.isfile(executable)
                              and os.access(executable, os.X_OK)):
        unmet.append('taskset executable is not available: %s' % taskset)
    try:
        allowed = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        allowed = []
        unmet.append('allowed CPU set is not available')
    if allowed:
        need = max(lps)
        if len(allowed) < need:
            unmet.append('requested LP=%d needs %d allowed CPUs, only %d available'
                         % (need, need, len(allowed)))
    return unmet


def prerequisite_skip_report(lps, processes, calls_per_process, timeout,
                             environment, measured_utc, unmet, bindings=None):
    """Explicit unavailable-host outcome; never COMPLETE and never PASS."""
    report = {
        'schema': SCHEMA,
        'issue': ISSUE,
        'slice': SLICE,
        'license': LICENSE,
        'measured_utc': measured_utc,
        'evidence_kind': EVIDENCE_KIND,
        'classification': CLASSIFICATION,
        'original_sdk_oracle': False,
        'oracle_kind': ORACLE_KIND,
        'never_reported_as_pass': True,
        'status': STATUS_PREREQUISITE_SKIP,
        'complete': False,
        'prerequisites_met': False,
        'unmet_prerequisites': list(unmet),
        'scope': ('Host prerequisites for the requested worker-cap / affinity '
                  'matrix are unavailable; no arm was started. Prerequisite '
                  'skip only, never COMPLETE and never PASS.'),
        'host_contended': True,
        'vm_controlled': False,
        'band_valid_started_words': 'not_measured_no_private_instrumented_copy',
        'plan': {
            'requested_lps': list(lps),
            'processes_per_arm': processes,
            'calls_per_process': calls_per_process,
            'child_timeout_seconds': timeout,
        },
        'synthetic_input': None,
        'environment': environment,
        'arms': [],
        'errors': list(unmet),
        'reproduce': (
            'python3 -B tests/rca159_worker_cap/worker_cap_affinity.py '
            '--probe <build-dir>/hypercine_decoder_thread_probe '
            '--out <out-dir> --lp 1 2 4 8 --processes 20 --timeout 20'),
    }
    if bindings:
        report['source_binding'] = dict(bindings)
    return report


def _parse_probe_jsonl(data, expected_affinity, expected_cpu_max,
                       expected_calls):
    """Parse one probe process's stdout; return (header, calls, errors)."""
    errors = []
    utext = data.decode('utf-8', errors='replace')
    lines = [line.strip() for line in utext.splitlines() if line.strip()]
    records = []
    if len(lines) > expected_calls + 2:
        errors.append('too many jsonl lines')
    for line in lines:
        if len(line.encode('utf-8')) > MAX_JSONL_LINE_BYTES:
            errors.append('jsonl line exceeds size bound')
            continue
        try:
            record = json.loads(line)
        except (ValueError, TypeError):
            errors.append('malformed jsonl line')
            continue
        if not isinstance(record, dict):
            errors.append('jsonl record is not an object')
            continue
        records.append(record)
    headers = [record for record in records if 'call' not in record]
    calls = [record for record in records if 'call' in record]
    if len(headers) != 1:
        errors.append('expected one header record, found %d' % len(headers))
    header = headers[0] if headers else {}
    if header:
        for field in HEADER_FIELDS:
            if field not in header:
                errors.append('header missing %s' % field)
        if ('packet_bytes' in header
                and (type(header['packet_bytes']) is not int
                     or header['packet_bytes'] <= 0)):
            errors.append('header packet_bytes invalid')
        if ('packet_sha256' in header
                and (not isinstance(header['packet_sha256'], str)
                     or not HEX64.match(header['packet_sha256']))):
            errors.append('header packet_sha256 invalid')
        if expected_cpu_max is not None and header.get('cpu_max') != expected_cpu_max:
            errors.append('header cpu_max mismatch')
        if expected_affinity is not None and header.get('affinity_cpus') != expected_affinity:
            errors.append('header affinity_cpus mismatch')
    if len(calls) != expected_calls:
        errors.append('expected %d call records, found %d'
                      % (expected_calls, len(calls)))
    ordinals = []
    for call in calls:
        for field in CALL_FIELDS:
            if field not in call:
                errors.append('call record missing %s' % field)
        if type(call.get('call')) is not int or type(call.get('code')) is not int:
            errors.append('call ordinal and code must be integers')
            continue
        ordinals.append(call['call'])
        if call.get('status') != 'ok' or call.get('code') != 0:
            errors.append('decode did not return ok/0')
        if (not isinstance(call.get('frame_sha256'), str)
                or not HEX64.match(call['frame_sha256'])):
            errors.append('invalid frame_sha256')
        for field in ('width', 'height', 'pitch', 'decoder_threads',
                      'worker_threads', 'affinity_cpus', 'cpu_max'):
            if type(call.get(field)) is not int:
                errors.append('%s must be an integer' % field)
        if (expected_cpu_max is not None
                and call.get('cpu_max') != expected_cpu_max):
            errors.append('call cpu_max mismatch')
        if (expected_affinity is not None
                and call.get('affinity_cpus') != expected_affinity):
            errors.append('call affinity_cpus mismatch')
    if sorted(ordinals) != list(range(expected_calls)):
        errors.append('call ordinals do not cover 0..%d' % (expected_calls - 1))
    return header, calls, errors


def run_command(command, timeout):
    """Run one child in its own session; kill the group on expiry."""
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True)
    except OSError as error:
        name = os.path.basename(command[0]) if command else 'command'
        return {
            'stdout': b'', 'stderr': b'', 'returncode': None,
            'timed_out': False, 'wall_seconds': 0.0,
            'error': '%s could not be executed' % name,
        }
    timed_out = False
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = process.communicate()
    elapsed = time.monotonic() - started
    return {
        'stdout': stdout[:MAX_CAPTURE_BYTES],
        'stderr': stderr[:MAX_CAPTURE_BYTES],
        'returncode': process.returncode,
        'timed_out': timed_out,
        'wall_seconds': round(elapsed, 3),
        'error': None,
    }


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        while True:
            block = handle.read(65536)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def generate_synthetic_packet(probe, packet_path, timeout):
    """Encode the deterministic gradient once; verify file size and digest."""
    outcome = run_command([str(probe), '0', '0', '1', str(packet_path)], timeout)
    errors = []
    if outcome['error']:
        errors.append(outcome['error'])
    if outcome['timed_out']:
        errors.append('synthetic packet generation timed out')
    if outcome['returncode'] != 0:
        errors.append('synthetic packet generation exit code %r'
                      % (outcome['returncode'],))
    header, _calls, parse_errors = _parse_probe_jsonl(
        outcome['stdout'], expected_affinity=None, expected_cpu_max=0,
        expected_calls=0)
    errors.extend(parse_errors)
    info = {
        'packet_bytes': None,
        'packet_sha256': None,
        'generated_once_per_run': True,
        'private_bytes_in_output': False,
    }
    if not os.path.isfile(packet_path):
        errors.append('synthetic packet file missing')
        return info, errors
    size = os.path.getsize(packet_path)
    digest = _sha256_file(packet_path)
    info['packet_bytes'] = size
    info['packet_sha256'] = digest
    if header.get('packet_bytes') != size:
        errors.append('synthetic packet size differs from header')
    if header.get('packet_sha256') != digest:
        errors.append('synthetic packet digest differs from header')
    return info, errors


def _arm_directory(out_root, arm_name):
    return os.path.join(out_root, arm_name)


def run_arm(arm, probe, taskset, packet_path, out_root, plan, date_label):
    lp = arm['lp']
    arm_dir = _arm_directory(out_root, arm['arm'])
    os.makedirs(arm_dir, exist_ok=True)
    for name in os.listdir(arm_dir):
        if re.fullmatch(r'p\d+\.(jsonl|err)', name):
            os.remove(os.path.join(arm_dir, name))
    processes = []
    calls = []
    header_records = []
    for index in range(plan['processes_per_arm']):
        command = [
            taskset, '-c', arm['affinity_spec'], str(probe),
            str(plan['calls_per_process']), str(arm['cpu_max']), '0',
            str(packet_path),
        ]
        outcome = run_command(command, plan['child_timeout_seconds'])
        jsonl_name = 'p%02d.jsonl' % index
        err_name = 'p%02d.err' % index
        with open(os.path.join(arm_dir, jsonl_name), 'wb') as handle:
            handle.write(outcome['stdout'])
        with open(os.path.join(arm_dir, err_name), 'wb') as handle:
            handle.write(outcome['stderr'])
        parse_errors = []
        if outcome['error']:
            parse_errors.append(outcome['error'])
        header, parsed_calls, parse_errors_2 = _parse_probe_jsonl(
            outcome['stdout'], expected_affinity=lp,
            expected_cpu_max=arm['cpu_max'],
            expected_calls=plan['calls_per_process'])
        parse_errors.extend(parse_errors_2)
        if header:
            header_records.append(header)
        calls.extend(parsed_calls)
        if outcome['timed_out']:
            parse_errors.append('timed out after %ss'
                                % plan['child_timeout_seconds'])
        clean_exit = (outcome['returncode'] == 0 and not outcome['timed_out']
                      and not parse_errors)
        processes.append({
            'process': index,
            'exit_code': outcome['returncode'],
            'timed_out': outcome['timed_out'],
            'clean_exit': clean_exit,
            'wall_seconds': outcome['wall_seconds'],
            'error': '; '.join(parse_errors[:PROCESS_ERROR_BOUND]) or None,
        })
    counts = Counter(call.get('frame_sha256') for call in calls
                     if isinstance(call.get('frame_sha256'), str)
                     and HEX64.match(call['frame_sha256']))
    modal = None
    modal_calls = 0
    if counts:
        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        modal, modal_calls = ordered[0]
    total_calls = len(calls)
    timeouts = sum(1 for entry in processes if entry['timed_out'])
    nonzero = sum(1 for entry in processes
                  if entry['exit_code'] not in (0, None))
    all_clean = (len(processes) == plan['processes_per_arm']
                 and all(entry['clean_exit'] for entry in processes)
                 and len(calls) == plan['processes_per_arm'] * plan['calls_per_process'])
    errors = []
    if not all_clean:
        errors.append('not all processes exited cleanly')
    for entry in processes:
        if entry['error']:
            errors.append('process %d: %s' % (entry['process'], entry['error']))
    return {
        'arm': arm['arm'],
        'lp': lp,
        'evidence_kind': EVIDENCE_KIND,
        'classification': CLASSIFICATION,
        'cpu_max': arm['cpu_max'],
        'affinity_spec': arm['affinity_spec'],
        'expected_affinity_cpus': arm['affinity_cpus'],
        'metadata_tags': list(arm.get('metadata_tags', [])),
        'process_path': arm.get('process_path'),
        'processes': plan['processes_per_arm'],
        'processes_clean': sum(1 for entry in processes if entry['clean_exit']),
        'timeouts': timeouts,
        'nonzero_exit_codes': nonzero,
        'exit_codes': sorted({entry['exit_code'] for entry in processes
                              if entry['exit_code'] is not None}),
        'clean_exit': all_clean,
        'status': STATUS_COMPLETE if all_clean else STATUS_BLOCKED,
        'process_metadata': processes,
        'decode_calls': total_calls,
        'status_codes': sorted({call.get('code') for call in calls
                                if type(call.get('code')) is int}),
        'geometry': sorted({(call.get('width'), call.get('height'),
                             call.get('pitch')) for call in calls}),
        'observed_affinity_cpus': sorted({call.get('affinity_cpus') for call in calls
                                          if type(call.get('affinity_cpus')) is int}),
        'decoder_threads': sorted({call.get('decoder_threads') for call in calls
                                   if type(call.get('decoder_threads')) is int}),
        'worker_threads': sorted({call.get('worker_threads') for call in calls
                                  if type(call.get('worker_threads')) is int}),
        'oversubscribed_calls': sum(
            1 for call in calls
            if type(call.get('worker_threads')) is int
            and type(call.get('affinity_cpus')) is int
            and call['worker_threads'] > call['affinity_cpus']),
        'oversubscribed': any(
            type(call.get('worker_threads')) is int
            and type(call.get('affinity_cpus')) is int
            and call['worker_threads'] > call['affinity_cpus']
            for call in calls),
        'modal_frame_sha256': modal,
        'modal_frame_calls': modal_calls,
        'divergent_calls': total_calls - modal_calls if modal else None,
        'distinct_frame_digests': len(counts),
        'band_valid_started_words': 'not_measured_no_private_instrumented_copy',
        'host_contended': True,
        'vm_controlled': False,
        'errors': errors[:PROCESS_ERROR_BOUND],
    }


def build_report(plan, arms, synthetic_input, environment, measured_utc,
                 bindings=None, global_errors=None):
    errors = list(global_errors or [])
    for arm in arms:
        errors.extend(arm.get('errors', []))
    complete = (all(arm.get('status') == STATUS_COMPLETE for arm in arms)
                and not errors and len(arms) == len(plan['arms']))
    report = {
        'schema': SCHEMA,
        'issue': ISSUE,
        'slice': SLICE,
        'license': LICENSE,
        'measured_utc': measured_utc,
        'evidence_kind': EVIDENCE_KIND,
        'classification': CLASSIFICATION,
        'original_sdk_oracle': False,
        'oracle_kind': ORACLE_KIND,
        'never_reported_as_pass': True,
        'status': STATUS_COMPLETE if complete else STATUS_BLOCKED,
        'complete': complete,
        'scope': ('Linux CPU-only worker-cap / affinity arms 1, 2, 4, 8 LP with '
                  'a synthetic gradient packet, bounded child timeout and clean '
                  'exit flags. Synthetic control only: no private packet, no '
                  'original-SDK matched-input oracle, never reported as PASS.'),
        'host_contended': True,
        'vm_controlled': False,
        'band_valid_started_words': 'not_measured_no_private_instrumented_copy',
        'limits': [
            ('Synthetic gradient packet generated by '
             'tools/hypercine_decoder_thread_probe.cpp; not the pinned '
             '900396-byte matched-input packet and not an oracle.'),
            ('Shared host: every arm is host-contended, not VM-controlled.'),
            ('No private instrumented copy was built for this slice, so band '
             'valid/started words at inverse acceptance were not captured.'),
            ('Worker threads are read from /proc/self/status after each decode; '
             'the synthetic packet saturates the entropy pool at 4 workers, so '
             'recorded worker_threads and oversubscription vary by arm.'),
        ],
        'plan': {
            'arms': [dict(arm) for arm in plan['arms']],
            'processes_per_arm': plan['processes_per_arm'],
            'calls_per_process': plan['calls_per_process'],
            'child_timeout_seconds': plan['child_timeout_seconds'],
        },
        'synthetic_input': synthetic_input,
        'environment': environment,
        'arms': arms,
        'errors': errors,
        'reproduce': (
            'python3 -B tests/rca159_worker_cap/worker_cap_affinity.py '
            '--probe <build-dir>/hypercine_decoder_thread_probe '
            '--out <out-dir> --lp 1 2 4 8 --processes 20 --timeout 20'),
    }
    if bindings:
        report['source_binding'] = dict(bindings)
    return report


def _environment():
    try:
        allowed = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        allowed = None
    return {
        'os': platform.system() + ' ' + platform.machine(),
        'kernel': platform.release(),
        'logical_cpus': os.cpu_count(),
        'allowed_cpus': allowed,
        'probe': 'tools/hypercine_decoder_thread_probe.cpp',
        'probe_basename': 'hypercine_decoder_thread_probe',
        'host_contended': True,
        'vm_controlled': False,
    }


def _write_report(path, report):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(report, handle, indent=2, sort_keys=False)
        handle.write('\n')


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='RCA #159 S4 bounded worker-cap / affinity arms')
    parser.add_argument('--probe', required=True,
                        help='path to hypercine_decoder_thread_probe')
    parser.add_argument('--out', required=True, help='output directory')
    parser.add_argument('--lp', nargs='+', type=int, default=list(DEFAULT_LPS),
                        help='LP arms to run (subset of 1 2 4 8)')
    parser.add_argument('--processes', type=int,
                        default=DEFAULT_PROCESSES_PER_ARM,
                        help='fresh processes per arm')
    parser.add_argument('--timeout', type=float,
                        default=DEFAULT_CHILD_TIMEOUT_SECONDS,
                        help='per-child timeout in seconds')
    parser.add_argument('--taskset', default='taskset',
                        help='taskset executable')
    parser.add_argument('--affinity-map', action='append', default=[],
                        metavar='LP=SPEC',
                        help='override the taskset CPU list for one LP arm')
    parser.add_argument('--date', default=None,
                        help='measured_utc date (default: today, UTC)')
    parser.add_argument('--binding', action='append', default=[],
                        metavar='KEY=VALUE',
                        help='optional source binding recorded in the report')
    parser.add_argument('--report', default=None,
                        help='report path (default: <out>/report.json)')
    parser.add_argument('--skip-if-unavailable', action='store_true',
                        help='exit 77 with an explicit prerequisite skip when '
                             'taskset or the requested CPU set is unavailable')
    args = parser.parse_args(argv)

    try:
        if not os.path.isfile(args.probe) or not os.access(args.probe, os.X_OK):
            raise UsageError('probe is not an executable file')
        if args.processes <= 0:
            raise UsageError('--processes must be positive')
        if any(lp not in VALID_LPS for lp in args.lp):
            raise UsageError('LP arm must be one of 1, 2, 4, 8')
        bindings = parse_bindings(args.binding)
    except UsageError as error:
        print('error: %s' % error, file=sys.stderr)
        return 2

    measured_utc = args.date or (
        datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    report_path = args.report or os.path.join(args.out, 'report.json')
    if args.skip_if_unavailable:
        unmet = probe_prerequisites(args.taskset, args.lp)
        if unmet:
            report = prerequisite_skip_report(
                args.lp, args.processes, DEFAULT_CALLS_PER_PROCESS, args.timeout,
                _environment(), measured_utc, unmet, bindings=bindings)
            _write_report(report_path, report)
            print('S4 worker-cap/affinity: status=%s unmet=%d'
                  % (report['status'], len(unmet)))
            return PREREQUISITE_SKIP_EXIT
    try:
        plan = build_plan(args.lp, args.affinity_map, args.processes,
                          args.timeout)
        validate_plan(plan)
    except UsageError as error:
        print('error: %s' % error, file=sys.stderr)
        return 2
    os.makedirs(args.out, exist_ok=True)

    packet_path = os.path.join(args.out, '.synthetic_packet.cfhd')
    if os.path.exists(packet_path):
        os.remove(packet_path)
    synthetic_input, packet_errors = generate_synthetic_packet(
        args.probe, packet_path, plan['child_timeout_seconds'])
    if packet_errors:
        report = build_report(
            plan, [], synthetic_input, _environment(), measured_utc,
            bindings=bindings, global_errors=packet_errors)
        _write_report(report_path, report)
        print('S4 worker-cap/affinity: status=%s arms=0 errors=%d'
              % (report['status'], len(report['errors'])))
        return 1

    arms = []
    for arm in plan['arms']:
        arms.append(run_arm(arm, args.probe, args.taskset, packet_path,
                            args.out, plan, measured_utc))
    try:
        os.remove(packet_path)
    except OSError:
        pass
    report = build_report(plan, arms, synthetic_input, _environment(),
                          measured_utc, bindings=bindings)
    _write_report(report_path, report)
    print('S4 worker-cap/affinity: status=%s arms=%d processes=%d timeouts=%d'
          % (report['status'], len(arms),
             sum(arm['processes_clean'] for arm in arms),
             sum(arm['timeouts'] for arm in arms)))
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    sys.exit(main())
