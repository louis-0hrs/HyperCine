#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# SPDX-License-Identifier: MIT OR Apache-2.0
"""Verify the historical Issue #2 S1 receipt, not its test outcomes."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


TESTED = "b11b3da4c6be4cc7005cf634162e3bd1b662f387"
EVIDENCE = "c4a5e913054819d73dc40d15fde4ffd9f104b5a4"
RESULTS = "benchmarks/results/decode_phase3b2a_head_b11b3da_linux_sanitizer/"
META = RESULTS + "meta.json"
REPORT = "docs/DECODE_PHASE3B2A_LINUX_SANITIZER.md"


class BindingError(Exception):
    pass


def git(worktree, *args):
    result = subprocess.run(
        ["git", "--no-replace-objects", "-C", str(worktree), *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if result.returncode != 0:
        raise BindingError(f"git {args[0]} failed (exit {result.returncode})")
    return result.stdout


def verify(worktree):
    root = worktree.resolve()
    if git(root, "rev-parse", "--show-prefix").strip():
        raise BindingError("pass the root of the evidence worktree")
    head = git(root, "rev-parse", "--verify", "HEAD^{commit}").strip().decode("ascii")
    if head != EVIDENCE:
        raise BindingError("worktree HEAD is not the pinned #12 evidence commit")
    tested = git(root, "rev-parse", "--verify", f"{TESTED}^{{commit}}").strip().decode("ascii")
    parent = git(root, "rev-parse", "--verify", "HEAD^").strip().decode("ascii")
    if parent != tested:
        raise BindingError("evidence commit does not directly follow the tested commit")

    # Check the entire tree delta, not a pathspec that can omit build inputs.
    delta = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                "--name-only", "-z", tested, head, "--")
    paths = sorted(set(delta.decode().split("\0")) - {""})
    if META not in paths or REPORT not in paths:
        raise BindingError("required receipt paths are not in the evidence delta")
    if any(p != REPORT and not p.startswith(RESULTS) for p in paths):
        raise BindingError("tested and evidence trees differ outside the receipt scope")

    for path in paths:
        pinned = git(root, "cat-file", "blob", f"{head}:{path}")
        current = root / path
        if current.is_symlink() or not current.is_file() or current.read_bytes() != pinned:
            raise BindingError(f"evidence bytes differ from pinned blob: {path}")
        if path == META:
            receipt = json.loads(pinned)
            if not isinstance(receipt, dict) or receipt.get("tested_head") != tested:
                raise BindingError("metadata tested_head does not match the tested commit")

    if git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise BindingError("evidence worktree is not clean")

    tested_tree = git(root, "rev-parse", f"{tested}^{{tree}}").strip().decode("ascii")
    evidence_tree = git(root, "rev-parse", "HEAD^{tree}").strip().decode("ascii")
    print(f"tested_head={tested} tested_tree={tested_tree}")
    print(f"evidence_head={head} evidence_tree={evidence_tree}")
    print(f"S1 BINDING PASS: {len(paths)} evidence paths byte-identical, "
          "0 changed paths outside receipt scope, clean worktree")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_worktree", type=Path, help="root of a detached worktree at the pinned #12 head")
    args = parser.parse_args()
    try:
        verify(args.evidence_worktree)
    except BindingError as exc:
        print(f"S1 BINDING FAIL: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("S1 BINDING FAIL: unreadable worktree or malformed receipt", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
