#!/usr/bin/env bash
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
# Run from a disposable clean worktree on native ARM64, with a configured
# standalone Release build in that worktree. No concurrent builds or edits.
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "usage: bash tests/run_neon_cg709_mutation.sh BUILD_DIR" >&2
    exit 2
fi
build=$1
src=src/cpu/filmscan3_frontend.cpp
git diff --exit-code HEAD -- "$src"
checksum() { cmake -E sha256sum "$1" | cut -d ' ' -f 1; }
run_gate() { ctest --test-dir "$build" -C Release -V -R '^filmscan3_cg709_neon$'; }

cmake --build "$build" --config Release --target test_neon_cg709
clean_output=$(run_gate)
grep -F 'NEON CG709: PASS (' <<<"$clean_output"

before=$(checksum "$src")
backup=$(mktemp)
cp "$src" "$backup"
restore() {
    cat "$backup" > "$src"
    local after
    after=$(checksum "$src")
    [[ "$after" == "$before" ]] || { echo "Restore hash mismatch; backup retained" >&2; return 1; }
    rm -f -- "$backup"
    printf 'source_sha256_before=%s\nsource_sha256_restored=%s\n' "$before" "$after"
}
trap 'restore || exit 1' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

python3 - "$src" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
data = path.read_bytes()
old = b'vqdmulhq_n_s16(g, Cg)'
new = b'vqrdmulhq_n_s16(g, Cg)'
if data.count(old) != 1:
    raise SystemExit('expected exactly one unrounded NEON green product')
path.write_bytes(data.replace(old, new))
PY
cmake --build "$build" --config Release --target test_neon_cg709
status=0
mutant_output=$(run_gate 2>&1) || status=$?
printf 'mutant_ctest_exit=%s\n' "$status"
[[ "$status" != 0 ]]
# Require a real frame-frontend mismatch, not just a build error, crash or a
# direct row-kernel failure after a silently skipped frontend dispatch.
grep -E '(stripes / frontend|1080p / NEON) plane=.*expected .* got ' <<<"$mutant_output"
grep -F 'NEON CG709: FAIL: CG709 sample mismatch' <<<"$mutant_output"

trap - EXIT
restore
cmake --build "$build" --config Release --target test_neon_cg709
restored_output=$(run_gate)
grep -F 'NEON CG709: PASS (' <<<"$restored_output"
