# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Reviewed projection of the Windows Ryzen 9 5950X / RTX 4060 Ti extract."""
from decimal import Decimal
import hashlib
from pathlib import Path
import re

from phase3a2c import require
from studies import class_id
from validate import REPO_ROOT, snapshot

PATH = "benchmarks/results/windows_rtx4060ti_5950x_20270102.csv"
DIGEST = "ce515f3420e1e534767b51d626b138c92193e0722caae7e44529cfcc4bc2fd01"
HEADER = (
    "study,scope,pr,source_commit,operation,width,height,input_mode,"
    "coefficient_hash,pairs,base_median_ms,opt_median_ms,paired_delta_ms,"
    "pct_change,faster_pairs,fps_from_base_median,fps_from_opt_median,notes"
)
SCOPES = frozenset(("sdk_free_standalone", "scratch_experiment", "sdk_backed_separate"))
HASH_POLICIES = frozenset(("full", "diagnostic_off", "not_applicable"))
STUDIES = frozenset((
    "X3_cpu_prescale2", "C3_cuda_workspace", "C6_cuda_c2c3_vs_hybrid",
    "O3_opencl_staging", "D3_cpu_reduced_decode", "C6_sdk_phase3a_ref",
))
ROW_COUNT = 30
DECIMAL_6 = re.compile(r"[0-9]{1,6}\.[0-9]{6}")
SIGNED_6 = re.compile(r"-?[0-9]{1,6}\.[0-9]{6}")
SIGNED_4 = re.compile(r"-?[0-9]{1,4}\.[0-9]{4}")
RATE_4 = re.compile(r"[0-9]{1,6}\.[0-9]{4}")
HEX_40 = re.compile(r"[0-9a-f]{40}")
PR_RE = re.compile(r"(?:[0-9]+(?:\+[0-9]+)?|none)")
SAFE_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _check_rate(ms_text, fps_text, label):
    require(DECIMAL_6.fullmatch(ms_text) is not None, label + " invalid latency")
    require(RATE_4.fullmatch(fps_text) is not None, label + " invalid fps")
    ms = Decimal(ms_text)
    fps = Decimal(fps_text)
    require(ms > 0 and fps > 0, label + " must be positive")
    expected = Decimal(1000) / ms
    require(abs(fps - expected) <= Decimal("0.001"), label + " fps disagrees with median latency")


def _class(study, scope, operation, width, height, input_mode, hash_policy, pairs):
    # Hardware names, PR numbers and measured values never enter a class ID.
    return class_id("win-session", dict(
        study=study, scope=scope, operation=operation,
        width=int(width), height=int(height),
        input_mode=input_mode, coefficient_hash=hash_policy,
        pairs=int(pairs),
    ))


def rows(raw):
    lines = raw.decode("ascii").split("\n")
    require(len(lines) == ROW_COUNT + 2 and lines[0] == HEADER and lines[-1] == "",
            "windows session header or row count")
    result = []
    seen = set()
    for line in lines[1:-1]:
        fields = line.split(",")
        require(len(fields) == 18, "windows session field count")
        (study, scope, pr, commit, operation, width, height, input_mode,
         hash_policy, pairs_text, base_ms, opt_ms, delta_ms, pct_text,
         wins_text, fps_base, fps_opt, notes) = fields
        require(study in STUDIES, "unknown windows study")
        require(scope in SCOPES, "unknown windows scope")
        require(PR_RE.fullmatch(pr) is not None, "invalid pr reference")
        require(HEX_40.fullmatch(commit) is not None, "invalid source commit")
        require(SAFE_TOKEN.fullmatch(operation) is not None, "invalid operation")
        require(re.fullmatch(r"[1-9][0-9]{0,4}", width) is not None and
                re.fullmatch(r"[1-9][0-9]{0,4}", height) is not None, "invalid geometry")
        require(SAFE_TOKEN.fullmatch(input_mode) is not None, "invalid input mode")
        require(hash_policy in HASH_POLICIES, "invalid coefficient hash policy")
        require(re.fullmatch(r"[1-9][0-9]{0,3}", pairs_text) is not None, "invalid pairs")
        require(re.fullmatch(r"[0-9]{1,4}", wins_text) is not None, "invalid faster_pairs")
        pairs = int(pairs_text)
        wins = int(wins_text)
        require(0 <= wins <= pairs, "faster_pairs exceeds pairs")
        _check_rate(base_ms, fps_base, "base")
        _check_rate(opt_ms, fps_opt, "opt")
        require(SIGNED_6.fullmatch(delta_ms) is not None, "invalid paired_delta_ms")
        require(SIGNED_4.fullmatch(pct_text) is not None, "invalid pct_change")
        require(SAFE_TOKEN.fullmatch(notes) is not None, "invalid notes token")
        if study == "C6_sdk_phase3a_ref" or scope == "sdk_backed_separate":
            require(study == "C6_sdk_phase3a_ref" and scope == "sdk_backed_separate"
                    and "separate_sdk_scope" in notes,
                    "sdk-backed row must stay separately scoped")
        if study == "C6_cuda_c2c3_vs_hybrid" or scope == "scratch_experiment":
            require(study == "C6_cuda_c2c3_vs_hybrid" and scope == "scratch_experiment",
                    "scratch row must stay explicitly scoped")
        label = _class(study, scope, operation, width, height, input_mode, hash_policy, pairs)
        require(label not in seen, "duplicate windows comparison class")
        seen.add(label)
        result.append((label, *fields))
    return result


def table(repo_root=REPO_ROOT):
    root = Path(repo_root).resolve(strict=True)
    path = root / PATH
    raw = snapshot(path, 65536, [path.parent.parent, path.parent]).replace(b"\r\n", b"\n")
    require(hashlib.sha256(raw).hexdigest() == DIGEST, "unreviewed windows session evidence")
    return rows(raw)
