#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Bounded deterministic artifact walk; partial evidence, never a conformance oracle.

The scanned root is a static, caller-owned directory: concurrent replacement of
the directory or same-length writes to admitted files during the walk are
outside this contract.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vc5_inspect

Refusal = vc5_inspect.Refusal
require = vc5_inspect.require
SafeArgumentParser = vc5_inspect.SafeArgumentParser

MAX_ARTIFACTS = 256
MAX_PATH_BYTES = 4096
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_CONTEXT_BYTES = 16384
MAX_REPORT = 32768
SCHEMA = 'hypercine.vc5-artifact-scan/1'
PRIORITY = ('FAIL', 'BLOCKED', 'UNQUALIFIED', 'NOT_APPLICABLE')
EXIT_CODES = {'FAIL': 1, 'BLOCKED': 2, 'UNQUALIFIED': 3, 'NOT_APPLICABLE': 3}


def require_regular(info):
    require(stat.S_ISREG(info.st_mode), 'NONREGULAR_ENTRY')


def build_report(rows):
    rows = list(rows)
    counts = {'artifacts': len(rows), 'dialect': {}, 'verdict': {}, 'reason': {}}
    for row in rows:
        for field in ('dialect', 'verdict', 'reason'):
            value = row[field]
            counts[field][value] = counts[field].get(value, 0) + 1
    if not rows:
        verdict, reason = 'BLOCKED', 'EMPTY_SCAN'
    else:
        verdict = next((x for x in PRIORITY
                        if any(row['verdict'] == x for row in rows)), None)
        if verdict is None:
            verdict, reason = 'BLOCKED', 'NO_QUALIFIED_EVIDENCE'
        else:
            reason = next(row['reason']
                          for row in sorted(rows, key=lambda row: row['ordinal'])
                          if row['verdict'] == verdict)
    report = {'schema': SCHEMA, 'artifacts': rows, 'counts': counts,
              'verdict': verdict, 'reason': reason}
    require(len(json.dumps(report, sort_keys=True, separators=(',', ':'))) <= MAX_REPORT,
            'OUTPUT_BUDGET')
    return report


def scan_artifacts(root, context):
    """Walk a static, caller-owned directory; concurrent replacement or
    same-length writes during the walk are outside this contract."""
    vc5_inspect.validate_context(context)
    try:
        root_info = os.lstat(root)
    except OSError:
        raise Refusal('ROOT_UNAVAILABLE')
    require(stat.S_ISDIR(root_info.st_mode), 'ROOT_UNAVAILABLE')
    try:
        with contextlib.closing(os.scandir(root)) as iterator:
            names = []
            for entry in iterator:
                names.append(entry.name)
                require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')
    except OSError:
        raise Refusal('ROOT_UNAVAILABLE')
    names.sort(key=os.fsencode)
    require(names, 'EMPTY_TREE')
    rows = []
    total = 0
    for ordinal, name in enumerate(names, 1):
        path = os.path.join(root, name)
        require(len(os.fsencode(path)) <= MAX_PATH_BYTES, 'PATH_BUDGET')
        try:
            entry_info = os.lstat(path)
        except OSError:
            raise Refusal('ENTRY_UNAVAILABLE')
        require(not stat.S_ISLNK(entry_info.st_mode), 'SYMLINK_ENTRY')
        require_regular(entry_info)
        flags = (os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) |
                 getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))
        try:
            descriptor = os.open(path, flags)
        except OSError:
            raise Refusal('ENTRY_UNAVAILABLE')
        try:
            info = os.fstat(descriptor)
            require_regular(info)
            require(info.st_size <= MAX_FILE_BYTES, 'INPUT_BUDGET')
            require(total + info.st_size <= MAX_TOTAL_BYTES, 'TOTAL_BUDGET')
            try:
                with os.fdopen(descriptor, 'rb', closefd=False) as stream:
                    data = stream.read(info.st_size + 1)
            except OSError:
                raise Refusal('ENTRY_UNAVAILABLE')
            require(len(data) == info.st_size, 'INPUT_CHANGED')
        finally:
            os.close(descriptor)
        total += len(data)
        evidence = vc5_inspect.evidence(data, context)
        rows.append({'ordinal': ordinal, 'bytes': len(data),
                     'sha256': hashlib.sha256(data).hexdigest(),
                     'dialect': evidence['syntax']['dialect'],
                     'claim': context['claim'],
                     'acceptance_claim': context['acceptance_claim'],
                     'syntax': {'status': evidence['syntax']['status'],
                                'reason': evidence['syntax']['reason']},
                     'verdict': evidence['verdict'], 'reason': evidence['reason']})
    return build_report(rows)


def main(argv=None):
    parser = SafeArgumentParser(prog='vc5_artifact_scan', description=__doc__, allow_abbrev=False)
    parser.add_argument('--root', required=True)
    parser.add_argument('--context', required=True)
    try:
        args = parser.parse_args(argv)
        context = json.loads(vc5_inspect.read_bounded(args.context, MAX_CONTEXT_BYTES),
                             object_pairs_hook=vc5_inspect.unique_object)
        report = scan_artifacts(args.root, context)
        print(json.dumps(report, sort_keys=True, separators=(',', ':')))
        return EXIT_CODES[report['verdict']]
    except (OSError, ValueError, TypeError, RecursionError):
        print('{"error":"SCAN_REFUSED"}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
