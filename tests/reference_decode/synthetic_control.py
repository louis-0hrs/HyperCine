#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Bounded Linux synthetic control probe for RCA #159 (slice S3).

This probe measures a divergent-frame rate and the digest population on a
Linux CPU-only host **without** the private pinned packet. It is a synthetic
control: its evidence kind is ``linux_synthetic_control`` and it is never an
original-SDK matched-input oracle and never ``PASS``.

Design (pre-registered before any run; see PREREGISTRATION and
docs/RCA159_THREAD_OVERSUBSCRIPTION.md):

* ``within_process`` arm: 10 fresh processes x 10 decode calls = 100 calls.
* ``fresh_process`` arm: 60 fresh processes x 1 decode call = 60 calls.
* Both arms use the same deterministic 1920x1080 BGRA gradient encoded in
  process by ``hypercine_decoder_thread_probe`` (encode mode, no packet file),
  the same ``TAG_CPU_MAX`` metadata cap (8) and the same single-CPU affinity.
* Every child process has a 20 s deadline; on expiry the child process group
  is killed. Child stdout is read through one fixed-size buffer and the total
  per-process output is bounded.
* The output is one ``*.jsonl`` per fresh process inside one subdirectory per
  arm, in the existing probe vocabulary consumed by
  ``ci/build_rca159_evidence.py``. A sanitized ``synthetic_control_summary.json``
  holds the evidence label, the pre-registered n, and Wilson 95% intervals.

Fail-closed: a missing arm, missing/truncated process file, missing measurement
field, non-zero decode code, skipped call ordinal, timeout, or a run whose
sample sizes differ from the pre-registered n yields ``BLOCKED_INCOMPLETE``
(exit 1); it never reports a bare point estimate as success.

Exit codes: 0 complete measurement (still SYNTHETIC_CONTROL, never PASS),
1 blocked/incomplete, 2 usage or invalid input.
"""
import argparse
from collections import Counter
import datetime
import glob
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import sys
import time

SCHEMA = 'hypercine.rca159_synthetic_control/1'
EVIDENCE_KIND = 'linux_synthetic_control'
CLASSIFICATION = 'SYNTHETIC_CONTROL'
ORACLE_KIND = 'original_sdk_matched_input'
STATUS_COMPLETE = 'COMPLETE'
STATUS_BLOCKED = 'BLOCKED_INCOMPLETE'

ARM_WITHIN = 'within_process'
ARM_FRESH = 'fresh_process'
ARM_NAMES = (ARM_WITHIN, ARM_FRESH)

# Pre-registered sample sizes and arm configuration. These are committed
# before the measured receipt is produced; changing them changes n and must be
# accompanied by a new pre-registration note in the documentation.
PREREGISTRATION = {
    'arms': {
        ARM_WITHIN: {'processes': 10, 'calls_per_process': 10, 'decode_calls': 100},
        ARM_FRESH: {'processes': 60, 'calls_per_process': 1, 'decode_calls': 60},
    },
    'child_timeout_seconds': 20,
    'cpu_max': 8,
    'affinity_cpus': 1,
    'read_buffer_bytes': 65536,
    'interval': {'method': 'wilson', 'confidence': 0.95, 'z': 1.959963984540054},
    'divergence_definition': ('calls whose frame_sha256 differs from the modal '
                              'digest for the same call ordinal within the arm'),
    'input': ('deterministic 1920x1080 BGRA gradient encoded once per run and '
              'decoded from the same synthetic packet bytes on every call; no '
              'private packet'),
    'probe_tool': 'tests/reference_decode/rca159_synthetic_probe.cpp',
    'evidence_kind': EVIDENCE_KIND,
}

# A completed run must match all of these fields. Bound fields are validated
# separately so a bad plan fails closed instead of silently using no timeout.
PREREGISTERED_KEYS = ('arms', 'child_timeout_seconds', 'cpu_max', 'affinity_cpus',
                      'read_buffer_bytes', 'interval', 'divergence_definition')

READ_BUFFER_DEFAULT = PREREGISTRATION['read_buffer_bytes']
MAX_CHILD_OUTPUT_BYTES = 1 << 20
MAX_PROCESS_FILE_BYTES = 1 << 20
MAX_SYNTHETIC_PACKET_BYTES = 16 << 20
PACKET_TEMP_NAME = '.synthetic_packet.cfhd'
HEX64 = re.compile(r'^[0-9a-f]{64}$')
HEADER_FIELDS = ('packet_bytes', 'packet_sha256', 'affinity_cpus', 'cpu_max')
CALL_FIELDS = ('call', 'status', 'code', 'width', 'height', 'pitch',
               'frame_sha256', 'decoder_threads', 'worker_threads',
               'affinity_cpus', 'cpu_max')


class ProbeError(ValueError):
    """A fail-closed probe input or measurement error."""


def preregistered_plan():
    """Return a deep-ish copy of the pre-registered plan (lists/dicts fresh)."""
    arms = {name: dict(spec) for name, spec in PREREGISTRATION['arms'].items()}
    plan = dict(PREREGISTRATION)
    plan['arms'] = arms
    plan['interval'] = dict(PREREGISTRATION['interval'])
    return plan


def validate_plan(plan):
    """Reject an incomplete plan, especially a removed or non-positive timeout."""
    if not isinstance(plan, dict):
        raise ProbeError('plan must be an object')
    for key in PREREGISTERED_KEYS:
        if key not in plan:
            raise ProbeError('plan missing %s' % key)
    arms = plan['arms']
    if not isinstance(arms, dict) or set(arms) != set(ARM_NAMES):
        raise ProbeError('plan must register exactly the two arms')
    for name in ARM_NAMES:
        spec = arms[name]
        if not isinstance(spec, dict):
            raise ProbeError('%s arm spec must be an object' % name)
        for field in ('processes', 'calls_per_process', 'decode_calls'):
            value = spec.get(field)
            if type(value) is not int or value <= 0:
                raise ProbeError('%s.%s must be a positive integer' % (name, field))
        if spec['processes'] * spec['calls_per_process'] != spec['decode_calls']:
            raise ProbeError('%s arm counts do not close' % name)
    timeout = plan['child_timeout_seconds']
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ProbeError('child_timeout_seconds must be a positive finite number')
    for field in ('cpu_max', 'affinity_cpus'):
        value = plan[field]
        if type(value) is not int or value <= 0:
            raise ProbeError('%s must be a positive integer' % field)
    buffer_bytes = plan['read_buffer_bytes']
    if type(buffer_bytes) is not int or not (1 <= buffer_bytes <= MAX_CHILD_OUTPUT_BYTES):
        raise ProbeError('read_buffer_bytes out of bounds')
    interval = plan['interval']
    if (not isinstance(interval, dict) or interval.get('method') != 'wilson'
            or interval.get('confidence') != 0.95):
        raise ProbeError('interval must be Wilson 95%')
    return plan


def plan_matches_preregistration(plan):
    """True only when sample sizes and arm configuration equal the registration."""
    try:
        validate_plan(plan)
    except ProbeError:
        return False
    return all(plan.get(key) == PREREGISTRATION[key] for key in PREREGISTERED_KEYS)


def wilson_interval(divergent, calls, z=PREREGISTRATION['interval']['z']):
    """Wilson score interval for a binomial proportion, clipped to [0, 1]."""
    if type(divergent) is not int or type(calls) is not int:
        raise ValueError('counts must be integers')
    if calls <= 0 or divergent < 0 or divergent > calls:
        raise ValueError('need 0 <= divergent <= calls and calls > 0')
    if not math.isfinite(z) or z <= 0:
        raise ValueError('z must be positive and finite')
    proportion = divergent / calls
    z2 = z * z
    denominator = 1.0 + z2 / calls
    centre = (proportion + z2 / (2.0 * calls)) / denominator
    margin = (z * math.sqrt((proportion * (1.0 - proportion) + z2 / (4.0 * calls))
                            / calls) / denominator)
    lower = 0.0 if divergent == 0 else max(0.0, centre - margin)
    upper = 1.0 if divergent == calls else min(1.0, centre + margin)
    return lower, upper


def summarise_calls(calls):
    """Per-ordinal divergent count, digest population and Wilson interval.

    Repeated decodes in one process advance a deterministic per-call phase in
    the frozen SDK (dither/state), so two ordinals can differ by construction.
    Divergence is therefore counted against the modal digest *for the same call
    ordinal* within the arm. The fresh-process arm only has ordinal 0, where
    this is identical to the global modal digest.
    """
    if not calls:
        raise ValueError('no calls to summarise')
    groups = {}
    all_digests = []
    for call in calls:
        if not isinstance(call, dict):
            raise ValueError('call must be an object')
        ordinal = call.get('call')
        if type(ordinal) is not int or ordinal < 0:
            raise ValueError('call record needs a non-negative integer ordinal')
        digest = call.get('frame_sha256')
        if not isinstance(digest, str) or not HEX64.match(digest):
            raise ValueError('call is missing a valid frame_sha256')
        groups.setdefault(ordinal, []).append(digest)
        all_digests.append(digest)
    modal_by_ordinal = []
    divergent_total = 0
    modal_total = 0
    for ordinal in sorted(groups):
        counts = Counter(groups[ordinal])
        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        modal, modal_calls = ordered[0]
        group_calls = len(groups[ordinal])
        divergent = group_calls - modal_calls
        divergent_total += divergent
        modal_total += modal_calls
        modal_by_ordinal.append({
            'call': ordinal,
            'decode_calls': group_calls,
            'modal_frame_sha256': modal,
            'modal_frame_calls': modal_calls,
            'divergent_calls': divergent,
            'distinct_frame_digests': len(counts),
        })
    counts = Counter(all_digests)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    total = len(all_digests)
    divergent = divergent_total
    lower, upper = wilson_interval(divergent, total)
    return {
        'decode_calls': total,
        'modal_definition': ('per call ordinal within the arm; the fresh-process '
                             'arm has only ordinal 0'),
        'modal_frame_sha256': (modal_by_ordinal[0]['modal_frame_sha256']
                               if len(modal_by_ordinal) == 1 else None),
        'modal_frame_calls': modal_total,
        'divergent_calls': divergent,
        'divergence_rate': round(divergent / total, 6),
        'divergence_rate_pct': round(100.0 * divergent / total, 4),
        'wilson_95pct': {
            'method': 'wilson',
            'confidence': 0.95,
            'lower': round(lower, 6),
            'upper': round(upper, 6),
            'lower_pct': round(100.0 * lower, 4),
            'upper_pct': round(100.0 * upper, 4),
        },
        'distinct_frame_digests': len(counts),
        'modal_by_ordinal': modal_by_ordinal,
        'digest_population': [
            {'frame_sha256': digest, 'calls': count} for digest, count in ordered
        ],
    }


def _read_bounded(path, limit, chunk_bytes):
    """Read at most ``limit`` bytes using one fixed-size buffer at a time."""
    if type(chunk_bytes) is not int or chunk_bytes <= 0:
        raise ValueError('chunk_bytes must be positive')
    chunks = []
    total = 0
    with open(path, 'rb') as handle:
        while True:
            block = handle.read(chunk_bytes)
            if not block:
                break
            total += len(block)
            if total > limit:
                raise ProbeError('process file exceeds bounded size')
            chunks.append(block)
    return b''.join(chunks)


def _parse_child_bytes(data, expected_calls, expected_cpu_max, expected_affinity,
                       expected_packet=None):
    """Parse and validate one process's JSONL bytes; return (header, calls)."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as error:
        raise ProbeError('non-utf-8 output') from error
    records = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if len(line) > 4096:
            raise ProbeError('jsonl line exceeds bound')
        try:
            record = json.loads(line)
        except (ValueError, TypeError) as error:
            raise ProbeError('malformed jsonl line') from error
        if not isinstance(record, dict):
            raise ProbeError('jsonl line is not an object')
        records.append(record)
    headers = [record for record in records if 'call' not in record]
    calls = [record for record in records if 'call' in record]
    if len(headers) != 1:
        raise ProbeError('expected one header record, found %d' % len(headers))
    header = headers[0]
    for field in HEADER_FIELDS:
        if field not in header:
            raise ProbeError('header missing %s' % field)
    if (type(header['packet_bytes']) is not int or header['packet_bytes'] <= 0
            or not isinstance(header['packet_sha256'], str)
            or not HEX64.match(header['packet_sha256'])):
        raise ProbeError('header packet fields invalid')
    if expected_packet is not None:
        if (header['packet_bytes'] != expected_packet['packet_bytes']
                or header['packet_sha256'] != expected_packet['packet_sha256']):
            raise ProbeError('header packet does not match the generated synthetic packet')
    if header['cpu_max'] != expected_cpu_max:
        raise ProbeError('cpu_max mismatch: expected %d, found %r'
                         % (expected_cpu_max, header['cpu_max']))
    if header['affinity_cpus'] != expected_affinity:
        raise ProbeError('affinity_cpus mismatch: expected %d, found %r'
                         % (expected_affinity, header['affinity_cpus']))
    if len(calls) != expected_calls:
        raise ProbeError('expected %d call records, found %d'
                         % (expected_calls, len(calls)))
    ordinals = []
    for call in calls:
        for field in CALL_FIELDS:
            if field not in call:
                raise ProbeError('call record missing %s' % field)
        if type(call['call']) is not int or type(call['code']) is not int:
            raise ProbeError('call ordinal and code must be integers')
        ordinals.append(call['call'])
        if call['status'] != 'ok' or call['code'] != 0:
            raise ProbeError('decode did not return ok/0')
        if not isinstance(call['frame_sha256'], str) or not HEX64.match(call['frame_sha256']):
            raise ProbeError('invalid frame_sha256')
        for field in ('width', 'height', 'pitch', 'decoder_threads',
                      'worker_threads', 'affinity_cpus', 'cpu_max'):
            if type(call[field]) is not int:
                raise ProbeError('%s must be an integer' % field)
        if call['cpu_max'] != expected_cpu_max:
            raise ProbeError('call cpu_max mismatch')
        if call['affinity_cpus'] != expected_affinity:
            raise ProbeError('call affinity_cpus mismatch')
    if sorted(ordinals) != list(range(expected_calls)):
        raise ProbeError('call ordinals do not cover 0..%d' % (expected_calls - 1))
    return header, calls


def _empty_arm_summary(arm_name, spec, error):
    return {
        'arm': arm_name,
        'pre_registered': dict(spec),
        'complete': False,
        'processes': 0,
        'processes_ok': 0,
        'failed_processes': [],
        'timeouts': 0,
        'decode_calls': 0,
        'affinity_cpus': [],
        'cpu_max': [],
        'decoder_threads': [],
        'worker_threads': [],
        'oversubscribed': None,
        'status_codes': [],
        'geometry': [],
        'packet_bytes': [],
        'packet_sha256': [],
        'summary': None,
        'errors': [error],
    }


def _summarise_arm(arm_name, spec, header_list, calls, errors, process_info):
    """Build one arm's summary from validated call records plus run metadata."""
    errors = list(errors)
    for entry in process_info:
        if entry.get('timed_out'):
            errors.append('%s: process %d timed out after %ss'
                          % (arm_name, entry['process'], entry['timeout_seconds']))
        elif entry.get('error'):
            errors.append('%s: process %d %s'
                          % (arm_name, entry['process'], entry['error']))
    complete = not errors and len(calls) == spec['decode_calls']
    summary = {
        'arm': arm_name,
        'pre_registered': dict(spec),
        'complete': complete,
        'processes': spec['processes'],
        'processes_ok': sum(1 for entry in process_info
                            if entry.get('ok', True)
                            and not entry.get('error') and not entry.get('timed_out')),
        'failed_processes': sorted({entry['process'] for entry in process_info
                                    if entry.get('error') or entry.get('timed_out')
                                    or entry.get('ok', True) is False}),
        'timeouts': sum(1 for entry in process_info if entry.get('timed_out')),
        'decode_calls': len(calls),
        'calls_per_process': (spec['calls_per_process'] if len(calls) == spec['decode_calls']
                              else None),
        'affinity_cpus': sorted({call['affinity_cpus'] for call in calls}),
        'cpu_max': sorted({call['cpu_max'] for call in calls}),
        'decoder_threads': sorted({call['decoder_threads'] for call in calls}),
        'worker_threads': sorted({call['worker_threads'] for call in calls}),
        'oversubscribed': (all(call['worker_threads'] > call['affinity_cpus']
                               for call in calls) if calls else None),
        'status_codes': sorted({call['code'] for call in calls}),
        'geometry': sorted({(call['width'], call['height'], call['pitch'])
                            for call in calls}),
        'packet_bytes': sorted({header['packet_bytes'] for header in header_list}),
        'packet_sha256': sorted({header['packet_sha256'] for header in header_list}),
        'summary': None,
        'errors': errors,
    }
    if calls:
        valid = [call for call in calls if isinstance(call.get('frame_sha256'), str)
                 and HEX64.match(call['frame_sha256'])]
        if len(valid) == len(calls):
            summary['summary'] = summarise_calls(calls)
    return summary


def _evaluate_arm(arm_name, spec, cell_dir, plan, expected_packet=None):
    """Read one arm directory from disk (bounded); return (summary, calls)."""
    errors = []
    header_list = []
    calls = []
    process_info = [{'process': index, 'error': None, 'timed_out': False, 'ok': True}
                    for index in range(spec['processes'])]
    if not os.path.isdir(cell_dir):
        summary = _empty_arm_summary(arm_name, spec,
                                     '%s: arm directory missing' % arm_name)
        return summary, calls
    names = sorted(os.path.basename(path) for path in glob.glob(os.path.join(cell_dir, '*.jsonl')))
    expected = ['p%02d.jsonl' % index for index in range(spec['processes'])]
    if names != expected:
        missing = [name for name in expected if name not in names]
        extra = [name for name in names if name not in expected]
        errors.append('%s: process files do not match pre-registered count '
                      '(missing %d, extra %d)' % (arm_name, len(missing), len(extra)))
    for index, name in enumerate(expected):
        path = os.path.join(cell_dir, name)
        if not os.path.isfile(path):
            process_info[index]['ok'] = False
            continue
        try:
            data = _read_bounded(path, MAX_PROCESS_FILE_BYTES, plan['read_buffer_bytes'])
            header, parsed_calls = _parse_child_bytes(
                data, spec['calls_per_process'], plan['cpu_max'], plan['affinity_cpus'],
                expected_packet)
            header_list.append(header)
            calls.extend(parsed_calls)
        except (OSError, ProbeError) as error:
            errors.append('%s: %s: %s' % (arm_name, name, error))
            process_info[index]['ok'] = False
    if header_list:
        if len({header['packet_sha256'] for header in header_list}) != 1 or \
                len({header['packet_bytes'] for header in header_list}) != 1:
            errors.append('%s: synthetic packet differs across processes' % arm_name)
    summary = _summarise_arm(arm_name, spec, header_list, calls, errors, process_info)
    return summary, calls


def _build_report(plan, arms, all_calls, extra_errors, measured_utc, environment,
                  synthetic_input=None):
    errors = list(extra_errors)
    for name in ARM_NAMES:
        arm = arms.get(name)
        if arm is None:
            errors.append('%s: arm missing from report' % name)
            continue
        errors.extend(arm.get('errors', []))
    prereg_match = plan_matches_preregistration(plan)
    if not prereg_match:
        errors.append('run plan does not match the pre-registered n / configuration')
    all_complete = all(arms.get(name, {}).get('complete') for name in ARM_NAMES)
    complete = all_complete and not errors and prereg_match
    total_summary = summarise_calls(all_calls) if complete and all_calls else None
    if synthetic_input is None and complete:
        first = arms[ARM_WITHIN]
        if first['packet_bytes'] and first['packet_sha256']:
            synthetic_input = {
                'packet_bytes': first['packet_bytes'][0],
                'packet_sha256': first['packet_sha256'][0],
                'generated_once_per_run': True,
                'raw_packet_bytes_in_output': False,
            }
    report = {
        'schema': SCHEMA,
        'issue': 'https://github.com/louis-0hrs/HyperCine/issues/159',
        'slice': 'S3',
        'license': 'MIT OR Apache-2.0',
        'measured_utc': measured_utc,
        'evidence_kind': EVIDENCE_KIND,
        'classification': CLASSIFICATION,
        'original_sdk_oracle': False,
        'oracle_kind': ORACLE_KIND,
        'never_reported_as_pass': True,
        'status': STATUS_COMPLETE if complete else STATUS_BLOCKED,
        'complete': complete,
        'scope': ('Linux CPU-only synthetic control arm; deterministic synthetic '
                  'input, no private packet, no original-SDK matched-input oracle, '
                  'never PASS. Host-specific rate; not a substitute oracle.'),
        'pre_registration': {
            'registered_before_run': True,
            'registered_in': ['tests/reference_decode/synthetic_control.py',
                              'docs/RCA159_THREAD_OVERSUBSCRIPTION.md'],
            'n': {name: dict(PREREGISTRATION['arms'][name]) for name in ARM_NAMES},
            'child_timeout_seconds': PREREGISTRATION['child_timeout_seconds'],
            'cpu_max': PREREGISTRATION['cpu_max'],
            'affinity_cpus': PREREGISTRATION['affinity_cpus'],
            'read_buffer_bytes': PREREGISTRATION['read_buffer_bytes'],
            'interval': dict(PREREGISTRATION['interval']),
            'divergence_definition': PREREGISTRATION['divergence_definition'],
            'input': PREREGISTRATION['input'],
        },
        'plan': {
            'arms': {name: dict(plan['arms'][name]) for name in ARM_NAMES},
            'child_timeout_seconds': plan['child_timeout_seconds'],
            'cpu_max': plan['cpu_max'],
            'affinity_cpus': plan['affinity_cpus'],
            'read_buffer_bytes': plan['read_buffer_bytes'],
            'interval': dict(plan['interval']),
            'divergence_definition': plan['divergence_definition'],
        },
        'preregistration_match': prereg_match,
        'environment': environment,
        'synthetic_input': synthetic_input,
        'arms': {name: arms.get(name) for name in ARM_NAMES},
        'total': total_summary,
        'fail_closed': {
            'complete': complete,
            'blocked': not complete,
            'status': STATUS_COMPLETE if complete else STATUS_BLOCKED,
            'errors': errors,
        },
    }
    return report


def _environment(cpu_index=None):
    cpu_model = 'unknown'
    try:
        with open('/proc/cpuinfo', 'rb') as handle:
            text = handle.read(65536).decode('utf-8', 'replace')
        match = re.search(r'^model name\s*:\s*(.+)$', text, re.MULTILINE)
        if match:
            cpu_model = match.group(1).strip()
    except OSError:
        pass
    try:
        available = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        available = os.cpu_count()
    return {
        'os': 'Linux x86-64' if sys.platform.startswith('linux') else sys.platform,
        'cpu_model': cpu_model,
        'logical_cpus': os.cpu_count(),
        'available_cpus': available,
        'affinity_cpu_index': cpu_index,
    }


def _today_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d')


def _kill_process_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass


def run_child(argv, cpu_index, plan, env=None):
    """Run one bounded child process; never hangs past the plan deadline."""
    timeout = float(plan['child_timeout_seconds'])
    if not math.isfinite(timeout) or timeout <= 0:
        raise ProbeError('child_timeout_seconds must be positive')
    buffer_bytes = plan['read_buffer_bytes']

    def pin_affinity():
        if cpu_index is not None and hasattr(os, 'sched_setaffinity'):
            os.sched_setaffinity(0, {cpu_index})

    started = time.monotonic()
    try:
        process = subprocess.Popen(
            [str(part) for part in argv],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            preexec_fn=(pin_affinity if (cpu_index is not None
                                         and hasattr(os, 'sched_setaffinity')) else None),
            start_new_session=True, close_fds=True, env=env)
    except OSError:
        return {'data': b'', 'exit_code': None, 'timed_out': False,
                'error': 'spawn failed', 'elapsed_seconds': 0.0, 'output_bytes': 0}
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    chunks = []
    total_bytes = 0
    deadline = started + timeout
    timed_out = False
    exceeded = False
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        try:
            ready, _, _ = select.select([descriptor], [], [], min(remaining, 0.25))
        except OSError:
            break
        if ready:
            try:
                chunk = os.read(descriptor, buffer_bytes)
            except BlockingIOError:
                continue
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > MAX_CHILD_OUTPUT_BYTES:
                exceeded = True
                break
            chunks.append(chunk)
        elif process.poll() is not None:
            continue
    if timed_out or exceeded:
        _kill_process_group(process)
    try:
        exit_code = process.wait(timeout=max(0.0, deadline - time.monotonic()) if not (
            timed_out or exceeded) else 1.0)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_group(process)
        exit_code = process.wait()
    try:
        process.stdout.close()
    except OSError:
        pass
    error = None
    if exceeded:
        error = 'output exceeds bounded size'
    elif not timed_out and exit_code != 0:
        error = 'exited with code %s' % exit_code
    return {'data': b''.join(chunks), 'exit_code': exit_code, 'timed_out': timed_out,
            'error': error, 'elapsed_seconds': round(time.monotonic() - started, 3),
            'output_bytes': total_bytes}


def _hash_file_bounded(path, limit, chunk_bytes):
    """Hash one synthetic packet file with a fixed-size buffer."""
    digest = hashlib.sha256()
    size = 0
    with open(path, 'rb') as handle:
        while True:
            block = handle.read(chunk_bytes)
            if not block:
                break
            size += len(block)
            if size > limit:
                raise ProbeError('synthetic packet exceeds bounded size')
            digest.update(block)
    return size, digest.hexdigest()


def _generate_packet(probe, packet_path, plan, env):
    """Encode the synthetic packet once and verify the file against the header."""
    result = run_child([probe, '--encode', packet_path], None, plan, env=env)
    if result['timed_out']:
        return None, 'packet encode timed out after %ss' % plan['child_timeout_seconds']
    if result['error']:
        return None, 'packet encode failed: %s' % result['error']
    lines = [line.strip() for line in result['data'].decode('utf-8', 'replace').splitlines()
             if line.strip()]
    if len(lines) != 1:
        return None, 'packet encode emitted %d records' % len(lines)
    try:
        header = json.loads(lines[0])
    except ValueError:
        return None, 'packet encode emitted invalid json'
    if (not isinstance(header, dict) or type(header.get('packet_bytes')) is not int
            or header['packet_bytes'] <= 0
            or not isinstance(header.get('packet_sha256'), str)
            or not HEX64.match(header['packet_sha256'])):
        return None, 'packet encode header invalid'
    try:
        size, digest = _hash_file_bounded(packet_path, MAX_SYNTHETIC_PACKET_BYTES,
                                          plan['read_buffer_bytes'])
    except (OSError, ProbeError) as error:
        return None, 'packet file verification failed: %s' % error
    if size != header['packet_bytes'] or digest != header['packet_sha256']:
        return None, 'packet file does not match encode header'
    return {
        'packet_bytes': size,
        'packet_sha256': digest,
        'generated_once_per_run': True,
        'raw_packet_bytes_in_output': False,
        'encode_elapsed_seconds': result['elapsed_seconds'],
    }, None


def run_arm(probe, arm_name, spec, plan, out_dir, cpu_index, env=None,
            packet_path=None, expected_packet=None):
    """Run every fresh process of one arm, then validate its on-disk output."""
    cell_dir = os.path.join(str(out_dir), arm_name)
    os.makedirs(cell_dir, exist_ok=True)
    process_info = []
    for index in range(spec['processes']):
        environment = dict(env) if env is not None else None
        result = run_child([probe, str(spec['calls_per_process']), str(plan['cpu_max']),
                            str(packet_path)], cpu_index, plan, env=environment)
        index_name = os.path.join(cell_dir, 'p%02d.jsonl' % index)
        with open(index_name, 'wb') as handle:
            handle.write(result['data'])
        entry = {
            'process': index,
            'exit_code': result['exit_code'],
            'timed_out': result['timed_out'],
            'timeout_seconds': plan['child_timeout_seconds'],
            'error': result['error'],
            'elapsed_seconds': result['elapsed_seconds'],
            'output_bytes': result['output_bytes'],
        }
        process_info.append(entry)
    # Re-evaluate the arm from disk with the same fail-closed rules used by
    # --evaluate, then merge the per-process run metadata (timeouts/exit codes).
    summary, calls = _evaluate_arm(arm_name, spec, cell_dir, plan, expected_packet)
    errors = list(summary.get('errors', []))
    for entry in process_info:
        if entry.get('timed_out'):
            errors.append('%s: process %d timed out after %ss'
                          % (arm_name, entry['process'], entry['timeout_seconds']))
        elif entry.get('error'):
            errors.append('%s: process %d %s'
                          % (arm_name, entry['process'], entry['error']))
    failed = set(summary.get('failed_processes', []))
    failed.update(entry['process'] for entry in process_info
                  if entry.get('error') or entry.get('timed_out'))
    summary['errors'] = sorted(set(errors))
    summary['timeouts'] = sum(1 for entry in process_info if entry.get('timed_out'))
    summary['failed_processes'] = sorted(failed)
    summary['processes_ok'] = max(0, spec['processes'] - len(summary['failed_processes']))
    summary['complete'] = (not summary['errors'] and summary['summary'] is not None
                           and summary['decode_calls'] == spec['decode_calls'])
    return summary, calls


def evaluate_sweep(root, plan=None, measured_utc=None):
    """Evaluate an existing sweep directory fail-closed, without decoding."""
    plan = validate_plan(plan if plan is not None else preregistered_plan())
    environment = _environment()
    arms = {}
    all_calls = []
    extra_errors = []
    for name in ARM_NAMES:
        summary, calls = _evaluate_arm(name, plan['arms'][name],
                                       os.path.join(str(root), name), plan)
        arms[name] = summary
        all_calls.extend(calls)
    return _build_report(plan, arms, all_calls, extra_errors,
                         measured_utc or _today_utc(), environment)


def run_probe(probe, out_dir, plan=None, measured_utc=None, env=None):
    """Run both pre-registered arms and return (report, summary_path)."""
    plan = validate_plan(plan if plan is not None else preregistered_plan())
    if not sys.platform.startswith('linux'):
        raise ProbeError('synthetic control probe requires Linux affinity support')
    try:
        available = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError) as error:
        raise ProbeError('sched_getaffinity unavailable') from error
    if not available:
        raise ProbeError('no CPUs available')
    cpu_index = available[0]
    if len(available) < plan['affinity_cpus']:
        raise ProbeError('not enough CPUs for requested affinity')
    os.makedirs(str(out_dir), exist_ok=True)
    packet_path = os.path.join(str(out_dir), PACKET_TEMP_NAME)
    packet_info, encode_error = _generate_packet(probe, packet_path, plan, env)
    arms = {}
    all_calls = []
    extra_errors = []
    try:
        if encode_error:
            extra_errors.append(encode_error)
            for name in ARM_NAMES:
                arms[name] = _empty_arm_summary(
                    name, plan['arms'][name], '%s: not run: %s' % (name, encode_error))
        else:
            for name in ARM_NAMES:
                summary, calls = run_arm(probe, name, plan['arms'][name], plan,
                                         out_dir, cpu_index, env=env,
                                         packet_path=packet_path,
                                         expected_packet=packet_info)
                arms[name] = summary
                all_calls.extend(calls)
    finally:
        try:
            os.unlink(packet_path)
        except OSError:
            pass
    report = _build_report(plan, arms, all_calls, extra_errors,
                           measured_utc or _today_utc(), _environment(cpu_index),
                           synthetic_input=packet_info)
    summary_path = os.path.join(str(out_dir), 'synthetic_control_summary.json')
    with open(summary_path, 'w', encoding='utf-8') as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write('\n')
    return report, summary_path


def _print_report(report):
    print(json.dumps(report, sort_keys=True, allow_nan=False))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--probe', help='path to hypercine_decoder_thread_probe')
    parser.add_argument('--out', help='sweep directory to write JSONL and summary')
    parser.add_argument('--evaluate', metavar='DIR',
                        help='evaluate an existing sweep directory without running')
    parser.add_argument('--summary', help='optional summary JSON path for --evaluate')
    parser.add_argument('--date', default=_today_utc(),
                        help='measured_utc date string (default: today UTC)')
    args = parser.parse_args(argv)
    try:
        if args.evaluate:
            if args.probe:
                raise ProbeError('--evaluate cannot be combined with --probe')
            report = evaluate_sweep(args.evaluate, measured_utc=args.date)
            if args.summary:
                with open(args.summary, 'w', encoding='utf-8') as handle:
                    json.dump(report, handle, indent=2, sort_keys=True)
                    handle.write('\n')
            _print_report(report)
            return 0 if report['complete'] else 1
        if not args.probe or not args.out:
            parser.error('either --probe and --out, or --evaluate DIR, are required')
        if not os.path.isfile(args.probe) or not os.access(args.probe, os.X_OK):
            raise ProbeError('probe is not an executable file')
        report, _ = run_probe(args.probe, args.out, measured_utc=args.date)
        _print_report(report)
        return 0 if report['complete'] else 1
    except (ProbeError, OSError, ValueError) as error:
        print(json.dumps({'schema': SCHEMA, 'evidence_kind': EVIDENCE_KIND,
                          'status': 'INVALID_INPUT', 'complete': False,
                          'error': str(error)}, sort_keys=True))
        return 2


if __name__ == '__main__':
    sys.exit(main())
