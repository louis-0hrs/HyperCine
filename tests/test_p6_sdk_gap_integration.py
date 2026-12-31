#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Optional gap controls at the packet comparison site."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

import p6_comparison_fixture as fixture
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import p6_sdk_gap_gate as gate
import p6_windows_sdk_gate as windows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--corpus', type=Path, required=True)
    parser.add_argument('--index-sha256', default=windows.GAP_PIN)
    args = parser.parse_args()
    root = args.corpus.resolve()
    index = gate.pinned_index(root, args.index_sha256)
    manifest = json.loads(gate.verified_bytes(root, 'low/sequence-120f/manifest.json', index))
    gate.validate_manifest(manifest, 'low', 'sequence-120f', 120)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        fixture.prepare(work, root, index, manifest['frames'])

        def compare(runner, output):
            return gate.measure(root, index, runner, output, 'low', 'sequence-120f', 120)

        fixture.controls(work, compare, 120)


if __name__ == '__main__':
    main()
