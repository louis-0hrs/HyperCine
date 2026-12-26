<!-- Copyright (c) 2026 HyperCine Contributors. -->
<!-- Dual-licensed under the MIT License or Apache License, Version 2.0. -->
<!-- See LICENSE-MIT and LICENSE-APACHE for details. -->

# Issue 374: independent review addendum, 2026-12-13

This addendum preserves the later evidence requested in
[#500 comment 7657077950](https://github.com/louis-0hrs/HyperCine/pull/500#issuecomment-7657077950).
The documentation stack was consolidated in [#496](https://github.com/louis-0hrs/HyperCine/pull/496)
and merged at `6a3924844fa2455bc271f6e6ddffca64faf7b366`. Its five documents
are unchanged at the base of this addendum,
`1b2d4f63c34bb66bf32145598465923db7da08ab`.
The later reviews below supply historical evidence on their named trees;
they do not replace the original receipts or establish current-tree test results.

## Sources and identities

| Source | Reviewed commit | Reviewed tree |
| --- | --- | --- |
| #498 Windows documentation review | `6d621257a477072b224d41b203247bd254e442c8` | `ba55b485e4428582f2b1fe9990f57d5d33aa93c9` |
| #499 independent Linux review | `57d10cad2607b6edc105646db4c1318d417f5fa8` | `74a5325b46e84f10abc7fee10cf7f009fd3e43d0` |
| #500 corrected documentation head | `89e7f1d57f46f7d46673bd2131433da8b1a46ca0` | `75e7fc158d18d23e90b78ad514ae318f9a48289f` |

The two historical combinations remain distinct: the #496+#474 record uses
tree `353b0b536954f86a2fa9e91e9e3d4c2bebb572d6`, while the #499+#474
comparison uses tree `09fd9b3f745c16e1b6d9154121d41c2011f673ab`.
The latter can be reconstructed from the named source heads; the independent
review did not have the recorded merge commit `60ba49e4ec4dc2331b66b76e7972b8a8463f8a96`
or the original CTest log. Reproducing the tree does not recover that run.

These are Git object identities. The raw SHA-256 values in
`INVENTORY_CLASS_BUDGET_374_20261211.md` retain their explicitly documented
Windows CRLF checkout basis; its committed blobs use LF. This addendum does
not replace either representation's hashes with the other.

## #498: keep the failed and clean runs separate

The [Windows review](https://github.com/louis-0hrs/HyperCine/pull/498#issuecomment-7648147827)
records two serial CTest invocations using the same build tree:

| Recorded invocation | Result |
| --- | --- |
| Two documentation files uncommitted | **179 PASS / 2 failed** out of 181, 2057.80 s, exit 8. The ordinary synthetic-ledger test asserted `False != True`; its optimized sibling timed out at 120.09 s. |
| Documentation files stashed, checkout clean | **181 PASS / 0 failed / 0 skipped**, 1985.23 s, exit 0. |

The second invocation is a separate clean-state run, not a replacement for the
first result. These are the Windows reviewer's recorded executions; this
addendum did not reproduce them. That review separately records
`InventoryClassBudget` 8/8 and the snapshot module **27 PASS / 6 POSIX-gated
skips** out of 33 in normal and optimized Python. Its earlier combined-tree
181/181 receipt was read back rather than re-executed by that review.

## #499: independent Linux trace and identity check

The [Linux review](https://github.com/louis-0hrs/HyperCine/pull/499#issuecomment-7655898590)
reproduced the historical combined tree and all nine synthetic table rows.
At 4 MiB + 1, the verifier rejected the exact metadata leaves; the combined
P6 gate rejected a trace in its trace role and accepted the same-sized bytes
in a packet role. It also checked the exact 4 MiB accepted / +1 refused pair
and executed the snapshot module **33/33, zero skips**, in normal and
optimized Python. The review did not rerun the documented full gate segments.

The retained trace receipt therefore still reports its original Windows
**27 PASS / 6 skips**, and its interrupted serial invocation remains
**104 PASS before termination, exit 127**, followed by a separate
`-I 105,181` invocation of **77/77 PASS, exit 0**. Those segments are not one
uninterrupted 181-test invocation, and the Linux module result is a separate
platform receipt.

## #500: distinguish execution, collection and unavailable logs

The [correction author's report](https://github.com/louis-0hrs/HyperCine/pull/500#issuecomment-7656097859)
records execution of the two P6 modules: **32 tests (26 + 6)** on the
documentation branch and **40 (32 + 8)** on tree `09fd9b3f`. The
[independent countercheck](https://github.com/louis-0hrs/HyperCine/pull/500#issuecomment-7656979928)
verified those counts by **collection only**; its `--collect-only` results
are not independent execution evidence for those P6 modules. It did execute
the snapshot module on Linux: **33 PASS / 0 skips**, normal and optimized.

The [initial Linux identity review](https://github.com/louis-0hrs/HyperCine/pull/500#issuecomment-7655731790)
and [later numerical check](https://github.com/louis-0hrs/HyperCine/pull/500#issuecomment-7664894072)
confirm four unchanged blobs and two P6 tool blobs changed by #474. The combined
#499+#474 tree does not contain the later #500 receipt. The later check also
reproduced the synthetic table, while recording that the merge commit object
and the original full CTest execution were unavailable.

The original combined-tree CTest receipt remains **180 PASS / 1 TIMEOUT
(failed)**, 2038.60 s, with the exit code **UNKNOWN**. Its optimized ledger
test timed out at 120.07 s; the subsequent standalone pass in 96.49 s remains
a separate rerun. The independent reviews established timeout semantics but
did not possess the log needed to independently confirm those original times
or convert that failed invocation into 181/181.

## Scope of this addendum

This is a documentation reconciliation using the linked, author-recorded
receipts. It adds no new native suite, hosted result or private-corpus replay.
The existing 4 MiB metadata / 128 MiB artifact distinction and its
leaf-name/path-role limitation remain unchanged. The #474 combinations are
historical comparisons; they do not accept #474, and #470 remains the
nominated replay implementation. The superseded #498/#499/#500 branches and
their review histories remain preserved.
