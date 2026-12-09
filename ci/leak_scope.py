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

This verifier reads the real workflow and refuses a step that is missing or
duplicated, that could also run on macOS, whose ASan options do not enable leak
detection for the sanitized matrix entry, or whose matrix no longer contains that
entry. Unmodelled syntax fails closed. Only fixed reason codes are reported.
"""
import argparse
import os
from pathlib import Path
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - fail closed, never guess
    yaml = None

WORKFLOW = 'ci-standalone.yml'
STEP_NAME = 'Full CTest, architecture and external decode gate'
STEP_CONDITION = "runner.os != 'macOS'"
SANITIZED_ENTRY = 'Linux x64 ASan UBSan'
SANITIZED_OPTIONS = ("${{ matrix.sanitize == 'ON' && 'detect_leaks=1:halt_on_error=1'"
                     " || 'detect_leaks=0:halt_on_error=1' }}")


class LeakScopeError(ValueError):
    """A refused hosted leak-check contract, with a fixed reason code."""

    def __init__(self, code, detail):
        self.code = code
        self.detail = detail
        super().__init__(f'{code} {detail}')


def load_workflows(directory):
    """Parse the real workflow directory; a missing parser fails closed."""
    if yaml is None:
        raise LeakScopeError('L0', 'PyYAML is unavailable')
    workflows = {}
    for name in sorted(os.listdir(directory)):
        if not name.endswith(('.yml', '.yaml')):
            continue
        with open(os.path.join(directory, name), encoding='utf-8') as handle:
            document = yaml.safe_load(handle) or {}
        # PyYAML resolves the bare `on:` key to boolean True.
        if True in document and 'on' not in document:
            document['on'] = document.pop(True)
        workflows[name] = document
    return workflows


def _gate_steps(workflows):
    found = []
    for name in sorted(workflows):
        jobs = (workflows.get(name) or {}).get('jobs') or {}
        for job_id in sorted(jobs):
            steps = (jobs.get(job_id) or {}).get('steps') or ()
            for step in steps:
                if isinstance(step, dict) and step.get('name') == STEP_NAME:
                    found.append((name, job_id, jobs[job_id], step))
    return found


def _sanitizer_entries(job):
    matrix = (job.get('strategy') or {}).get('matrix') or {}
    include = matrix.get('include') if isinstance(matrix, dict) else matrix
    return str(include or '')


def verify(workflows):
    """Return None when the contract holds; raise LeakScopeError otherwise."""
    matches = _gate_steps(workflows)
    if len(matches) != 1:
        raise LeakScopeError('L1', f'{len(matches)} {STEP_NAME} steps')
    name, job_id, job, step = matches[0]
    if name != WORKFLOW:
        raise LeakScopeError('L1', f'gate step in {name}:{job_id}')
    if step.get('if') != STEP_CONDITION:
        raise LeakScopeError('L3', f'{name}:{job_id} step condition')
    options = (step.get('env') or {}).get('ASAN_OPTIONS')
    if options != SANITIZED_OPTIONS:
        raise LeakScopeError('L2', f'{name}:{job_id} ASAN_OPTIONS')
    entries = _sanitizer_entries(job)
    if SANITIZED_ENTRY not in entries or '"sanitize":"ON"' not in entries:
        raise LeakScopeError('L4', f'{name}:{job_id} sanitizer matrix')
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflows', type=Path,
                        default=Path(__file__).resolve().parents[1] / '.github' / 'workflows')
    args = parser.parse_args(argv)
    try:
        verify(load_workflows(str(args.workflows)))
    except LeakScopeError as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return 1
    except (OSError, ValueError):
        # Parser failures can quote local paths and file contents.
        print('FAIL: L0 workflow parsing unavailable', file=sys.stderr)
        return 1
    print(f'Hosted leak scope contract: PASS ({WORKFLOW} {STEP_NAME})')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
