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
from pathlib import Path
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


def _job_lines(lines):
    start = None
    for index, line in enumerate(lines):
        if _indent(line) == 2 and line.strip() == f'{JOB}:':
            start = index
            break
    if start is None:
        raise LeakScopeError('L1', f'{JOB}: job is missing')
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if _significant(line) and _indent(line) <= 2:
            end = index
            break
    return lines[start:end]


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
    if not separator or not key or ' ' in key:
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
                if not separator or not key or ' ' in key:
                    raise LeakScopeError('L5', f'unmodelled env line at indent {indent}')
                env[key] = value.strip()
            continue
        key, separator, value = line.strip().partition(':')
        value = value.strip()
        if indent != KEY_INDENT or not separator or not key or ' ' in key:
            raise LeakScopeError('L5', f'unmodelled step line at indent {indent}')
        in_env = key == 'env'
        if in_env and value:
            raise LeakScopeError('L5', 'inline env mapping is not modelled')
        fields[key] = value
    fields['env'] = env
    return fields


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
    matrix = [line for line in job if line.strip().startswith('include:')]
    if len(matrix) != 1:
        raise LeakScopeError('L4', f'{len(matrix)} matrix includes')
    if SANITIZED_ENTRY not in matrix[0] or '"sanitize":"ON"' not in matrix[0]:
        raise LeakScopeError('L4', 'sanitizer matrix')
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
