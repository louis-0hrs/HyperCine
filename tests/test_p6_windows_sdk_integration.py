#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Optional Windows state controls at the packet comparison site."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

import p6_comparison_fixture as fixture
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import p6_windows_sdk_gate as gate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--corpus', type=Path, required=True)
    args = parser.parse_args()
    root = (args.corpus / 'group-c-sdk-state').resolve()
    index = gate.inventory(root, gate.PINS['group-c-sdk-state'])
    manifest = json.loads(gate.verified_bytes(root, 'manifest.json', index))
    session = gate.validate_sessions(manifest, 'group-c-sdk-state')[0]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        inputs = fixture.prepare(work, root, index, session['frames'], state=True)

        def compare(runner, output):
            return gate.compare(root, index, session, runner, output, True, inputs)

        fixture.controls(work, compare, len(session['frames']), state=True)


if __name__ == '__main__':
    main()
