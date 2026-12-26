#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Verify that the hosted sanitizer gate measures Linux leaks.

AppleClang AddressSanitizer on arm64 rejects LeakSanitizer, so that runtime needs
`detect_leaks=0`; `ci/STANDALONE.md` records the matching macOS measurement. The
hosted sanitizer step runs only where `runner.os != 'macOS'`, so carrying that
workaround there silently disabled leak detection for the Linux x64 entry instead
of measuring it (fundamental-safety finding A13).

The verifier reads the real workflow as text, because the job that runs it has no
YAML parser installed, and refuses a step that is missing or duplicated, that
could also run on macOS, whose ASan options do not enable leak detection with a
failing exit, whose matrix no longer contains the sanitized entry, or that spells
its environment as an inline mapping this reader does not model. Nothing is
guessed: an unrecognized shape fails closed with a fixed reason code.
"""
import argparse
import json
from pathlib import Path
import re
import sys

WORKFLOW = 'ci-standalone.yml'
JOB = 'standalone'
STEP_NAME = 'Full CTest, architecture and external decode gate'
STEP_CONDITION = "runner.os != 'macOS'"
SANITIZED_ENTRY = 'Linux x64 ASan UBSan'
SANITIZED_OPTIONS = ("${{ matrix.sanitize == 'ON' && 'detect_leaks=1:halt_on_error=1'"
                     " || 'detect_leaks=0:halt_on_error=1' }}")
STEP_INDENT = 6
KEY_INDENT = STEP_INDENT + 2
ENV_INDENT = KEY_INDENT + 2
PLAIN_KEY = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')


class LeakScopeError(ValueError):
    """A refused hosted leak-check contract, with a fixed reason code."""

    def __init__(self, code, detail):
        self.code = code
        self.detail = detail
        super().__init__(f'{code} {detail}')


def _indent(line):
    return len(line) - len(line.lstrip(' '))


def _significant(line):
    return bool(line.strip()) and not line.lstrip().startswith('#')


def _mapping_keys(lines, indent, code):
    keys = set()
    for line in lines:
        if not _significant(line) or _indent(line) != indent:
            continue
        key, separator, _ = line.strip().partition(':')
        if not separator or not PLAIN_KEY.fullmatch(key) or key in keys:
            raise LeakScopeError(code, 'unmodelled or duplicate mapping key')
        keys.add(key)


def _job_lines(lines):
    _mapping_keys(lines, 0, 'L1')
    lines = _unique_block(lines, 'jobs', 0)
    _mapping_keys(lines, 2, 'L1')
    starts = [index for index, line in enumerate(lines)
              if _indent(line) == 2 and line.strip() == f'{JOB}:']
    if len(starts) != 1:
        raise LeakScopeError('L1', f'{JOB}: job is missing or duplicated')
    start = starts[0]
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if _significant(line) and _indent(line) <= 2:
            end = index
            break
    job = lines[start:end]
    _mapping_keys(job, 4, 'L5')
    return job


def _step_blocks(job):
    starts = [index for index, line in enumerate(job)
              if _indent(line) == STEP_INDENT and line.lstrip().startswith('- ')]
    blocks = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(job)
        blocks.append(job[start:end])
    return blocks


def _fields(block):
    header = block[0].lstrip()[len('- '):].strip()
    key, separator, value = header.partition(':')
    if not separator or not PLAIN_KEY.fullmatch(key):
        raise LeakScopeError('L5', 'step header is not a key')
    fields = {key: value.strip()}
    env = {}
    in_env = False
    for line in block[1:]:
        if not _significant(line):
            continue
        indent = _indent(line)
        if indent > KEY_INDENT:
            # Nested content of a key this reader does not model.
            if in_env and indent == ENV_INDENT:
                key, separator, value = line.strip().partition(':')
                if not separator or not PLAIN_KEY.fullmatch(key):
                    raise LeakScopeError('L5', f'unmodelled env line at indent {indent}')
                if key in env:
                    raise LeakScopeError('L5', 'duplicate environment key')
                env[key] = value.strip()
            continue
        key, separator, value = line.strip().partition(':')
        value = value.strip()
        if indent != KEY_INDENT or not separator or not PLAIN_KEY.fullmatch(key):
            raise LeakScopeError('L5', f'unmodelled step line at indent {indent}')
        if key in fields:
            raise LeakScopeError('L5', 'duplicate step key')
        in_env = key == 'env'
        if in_env and value:
            raise LeakScopeError('L5', 'inline env mapping is not modelled')
        fields[key] = value
    fields['env'] = env
    return fields


def _unique_block(lines, key, indent):
    starts = [i for i, line in enumerate(lines)
              if _indent(line) == indent and line.strip() == key + ':']
    if len(starts) != 1:
        raise LeakScopeError('L4', 'missing or duplicated matrix structure')
    start = starts[0] + 1
    end = next((i for i in range(start, len(lines))
                if _significant(lines[i]) and _indent(lines[i]) <= indent), len(lines))
    return lines[start:end]


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise LeakScopeError('L4', 'duplicate matrix row key')
        result[key] = value
    return result


def _verify_matrix(job):
    strategy = _unique_block(job, 'strategy', 4)
    _mapping_keys(strategy, 6, 'L4')
    matrix = _unique_block(strategy, 'matrix', 6)
    _mapping_keys(matrix, 8, 'L4')
    entries = [line for line in matrix if _significant(line)]
    if (len(entries) != 1 or _indent(entries[0]) != 8
            or not entries[0].strip().startswith('include:')):
        raise LeakScopeError('L4', 'unmodelled matrix include')
    expression = entries[0].strip().partition(':')[2].strip()
    match = re.fullmatch(
        r"\$\{\{\s*fromJSON\((.*?)\s*&&\s*'(\[[^']*\])'\s*\|\|\s*'(\[[^']*\])'\)\s*\}\}",
        expression)
    if (match is None or any(token in match[1] for token in ('[', ']', 'fromJSON'))):
        raise LeakScopeError('L4', 'unmodelled fromJSON branches')
    expected = {
        'Linux x64 Release': ('ubuntu-24.04', 'hc-linux-x64-cpu', 'Linux',
                              'x86_64', 'Release', 'OFF'),
        SANITIZED_ENTRY: ('ubuntu-24.04', 'hc-linux-x64-cpu', 'Linux',
                          'x86_64', 'RelWithDebInfo', 'ON'),
    }
    keys = ('runner', 'capability', 'system', 'machine', 'config', 'sanitize')
    # Judge both actual fromJSON results independently. An ON in the optional
    # Mac branch or on the Release entry is no evidence for the normal job.
    for encoded in match.group(2, 3):
        try:
            rows = json.loads(encoded, object_pairs_hook=_unique_pairs)
        except (ValueError, RecursionError):
            raise LeakScopeError('L4', 'unreadable matrix rows') from None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise LeakScopeError('L4', 'unmodelled matrix rows')
        names = [row.get('name') for row in rows]
        if not all(isinstance(name, str) for name in names) or len(set(names)) != len(names):
            raise LeakScopeError('L4', 'missing or duplicated matrix name')
        linux = [row for row in rows if row.get('system') == 'Linux'
                 or row.get('name') in expected]
        if len(linux) != len(expected):
            raise LeakScopeError('L4', 'missing or additional Linux matrix entry')
        for name, values in expected.items():
            found = [row for row in linux if row.get('name') == name]
            if len(found) != 1 or tuple(found[0].get(key) for key in keys) != values:
                raise LeakScopeError('L4', 'Linux matrix tuple differs')


def verify(text):
    """Return None when the contract holds; raise LeakScopeError otherwise."""
    lines = [line.rstrip('\r') for line in text.split('\n')]
    job = _job_lines(lines)
    steps = [_fields(block) for block in _step_blocks(job)]
    gate = [step for step in steps if step.get('name') == STEP_NAME]
    if len(gate) != 1:
        raise LeakScopeError('L1', f'{len(gate)} {STEP_NAME} steps')
    step = gate[0]
    if step.get('if') != STEP_CONDITION:
        raise LeakScopeError('L3', 'gate step condition')
    if (step.get('env') or {}).get('ASAN_OPTIONS') != SANITIZED_OPTIONS:
        raise LeakScopeError('L2', 'ASAN_OPTIONS')
    _verify_matrix(job)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflows', type=Path,
                        default=Path(__file__).resolve().parents[1] / '.github' / 'workflows')
    args = parser.parse_args(argv)
    try:
        verify((args.workflows / WORKFLOW).read_text(encoding='utf-8'))
    except LeakScopeError as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return 1
    except OSError:
        # Filesystem errors can quote local paths.
        print(f'FAIL: L0 {WORKFLOW} is unavailable', file=sys.stderr)
        return 1
    print(f'Hosted leak scope contract: PASS ({WORKFLOW} {STEP_NAME})')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
