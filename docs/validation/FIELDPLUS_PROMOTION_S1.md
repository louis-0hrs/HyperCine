<!-- SPDX-License-Identifier: MIT OR Apache-2.0 -->
# FIELDPLUS promotion S1: bind the historical Linux receipt

[S1 in Issue #2's slice plan](https://github.com/louis-0hrs/HyperCine/issues/2#issuecomment-7723657951)
comes before log cleanup and decoder integration. The first Linux sanitizer
receipt in [PR #12](https://github.com/louis-0hrs/HyperCine/pull/12) reports tests
on `b11b3da4c6be4cc7005cf634162e3bd1b662f387`, not its evidence commit
`c4a5e913054819d73dc40d15fde4ffd9f104b5a4`. Comparing the metadata SHA alone
would miss edits to reported results that leave `tested_head` intact.

`tools/verify_fieldplus_s1.py` checks the exact #12 evidence HEAD, its parent,
the whole-tree diff (not just selected source paths), the byte contents of all
eight changed receipt paths against their pinned Git blobs, the metadata
`tested_head`, and a clean evidence worktree. Exit 0 means **binding only**;
exit 1 means the binding cannot be verified. It does not validate the original
machine, built binaries, sanitizer results, or the rest of #12's historical
reports. It is deliberately not registered with CTest: the historical Git
objects are not present in ordinary source archives or shallow CI checkouts.

## Reproduce (Git and Python 3; no GPU or corpus)

From the checkout containing this tool, use an unused sibling path for the
historical evidence worktree:

```sh
git fetch --no-tags origin refs/pull/12/head
git worktree add --detach ../fieldplus-s1-evidence c4a5e913054819d73dc40d15fde4ffd9f104b5a4
w=../fieldplus-s1-evidence
python3 -B tools/verify_fieldplus_s1.py "$w"
```

Expected: exit 0; tested tree `0f977c9e94744f83914fcf40f3bc37b5eaa2f85a`,
evidence tree `5e421eefe78002559c0dd0e229c8927ac3f8324e`; eight evidence paths,
zero other changed paths, clean. On Windows use a byte-preserving checkout
(`git -c core.autocrlf=false worktree add ...`); the check intentionally does
not normalize line endings.

In the detached evidence worktree only, change one digit of `pass_rows`
without changing `tested_head`. The following subshell restores the receipt on
failure as well as success. It checks the verifier's specific failure reason
rather than treating any nonzero exit as a successful negative control.

```sh
(
  set -eu
  python3 -B tools/verify_fieldplus_s1.py "$w"
  p=benchmarks/results/decode_phase3b2a_head_b11b3da_linux_sanitizer/meta.json
  before=$(sha256sum "$w/$p")
  trap 'git -C "$w" restore --worktree -- "$p"' EXIT
  python3 -B - "$w/$p" <<'PY'
import json
from pathlib import Path
import sys

p = Path(sys.argv[1])
original = p.read_bytes()
assert original.count(b'"pass_rows": 4456') == 1
changed = original.replace(b'"pass_rows": 4456', b'"pass_rows": 4457')
assert sum(a != b for a, b in zip(original, changed)) == 1
assert json.loads(original)["tested_head"] == json.loads(changed)["tested_head"]
p.write_bytes(changed)
PY
  rc=0
  out=$(python3 -B tools/verify_fieldplus_s1.py "$w" 2>&1) || rc=$?
  printf '%s\nexit=%s\n' "$out" "$rc"
  test "$rc" -eq 1
  test "$out" = "S1 BINDING FAIL: evidence bytes differ from pinned blob: $p"
  git -C "$w" restore --worktree -- "$p"
  test "$(sha256sum "$w/$p")" = "$before"
  python3 -B tools/verify_fieldplus_s1.py "$w"
)
```

[#586](https://github.com/louis-0hrs/HyperCine/pull/586) adds separate Linux
`initcheck`/`synccheck` receipts for `b11b3da`; a later [#12 comment](https://github.com/louis-0hrs/HyperCine/pull/12#issuecomment-7983611780)
reports six more invocations at `c4a5e91`. Neither is the receipt checked
here, and neither qualifies an eventual current-main decoder. Do not pool
those runs with the older `7ed4a82` receipts. Review the historical log cleanup
and forward integration with #16 before qualifying a frozen candidate; original
SDK comparisons require access to the pinned private reference corpus.
