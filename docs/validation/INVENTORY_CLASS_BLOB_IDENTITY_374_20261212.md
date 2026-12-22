<!-- Copyright (c) 2026 HyperCine Contributors. -->
<!-- Dual-licensed under the MIT License or Apache License, Version 2.0. -->
<!-- See LICENSE-MIT and LICENSE-APACHE for details. -->

# Issue 374: the recorded blob identity on the combined tree

**DOCUMENTATION CORRECTION ONLY** — this receipt records a prose fix in the
`#499` receipt and the identity check that established it. It is not a codec,
encoder, GoPro-SDK, SMPTE VC-5 or conformance result, and it changes no tool,
test, CMake registration or packet.

**CONSOLIDATED** — published as Draft `#500`, the top of the
`#498`→`#499`→`#500` documentation stack, and consolidated into the single
`#496` documentation branch on 2026-12-12. The three former Drafts are
superseded and their history is preserved. Every combined-tree identity and
measurement below is historical evidence on the `#499` and `#474` heads: it is
not this branch's own-base result, and it does not accept `#474`. The
own-base results are the control gate in
`INVENTORY_CLASS_BUDGET_374_20261211.md` at `0776bb6`.

## Exact identities

| Item | Value |
| --- | --- |
| Base (`#499` branch head) | `57d10cad2607b6edc105646db4c1318d417f5fa8`, tree `74a5325b46e84f10abc7fee10cf7f009fd3e43d0` |
| Sibling slice (`#474` branch head) | `5f1f5c18ebe931175a6b374e25bedc9019cc1c65`, tree `54899dd444ea2b650eddf3cf87a6fb06fed69fb7` |
| Combined tree used for this check | merge of the `#499` and `#474` heads, `60ba49e4ec4dc2331b66b76e7972b8a8463f8a96`, tree `09fd9b3f745c16e1b6d9154121d41c2011f673ab` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS on the combined tree, `git status --porcelain upstream/` empty) |

The two heads merge cleanly, and the docs commits on the `#499` branch do not
touch a tool, test or CMake file. `60ba49e` is the merge of the two heads, so
the combined tree differs from the `#499` head only by `#474`'s changes; this
receipt is not part of that tree, and the values above are read from it.

## The sentence this corrects

The `#499` receipt `docs/validation/INVENTORY_CLASS_TRACE_374_20261212.md`
recorded the trace limit and then stated:

> Docs only: no tool, test, CMake registration or packet byte changes, and the
> tool and test blobs above are byte-identical to `#498`'s head.

The first clause holds. The second contradicts the receipt's own identity
table, which lists two tools with a different blob on the combined tree and on
this base:

| Path | Combined tree | `#498` measured tree (`e519aaa`) |
| --- | --- | --- |
| `tools/p6_sdk_gap_gate.py` | `6dffc40bfa449e0a2db6b9689e630ac55934bf70` | `d8fa0062c646daa000cb0d0f8598128799fbaa4e` |
| `tools/p6_windows_sdk_gate.py` | `1d65fa6fc69bc0854eeb5c43673f7bbb7d257430` | `77c07e637de5d427c8254af1eee05ae455d327d6` |

Those are exactly the `#474` change that the receipt is describing, so the
sentence as written denies the difference the table exists to record. Four of
the six listed blobs are identical to that `#498` tree:
`tools/verify_windows_sdk_corpus.py` `72805fcb`, `tests/test_windows_sdk_snapshots.py`
`d50d0ac1`, `tools/p6_writer_parity.py` `601fce4f` and
`tools/p6_output_paths.py` `b26ae989`. The sentence now names those four and
says that the two P6 replay tools differ, without changing any other claim.
`#498` has since added the documentation commit `6d62125`, which changes only
this documentation stack; `git rev-parse` reads the same six blobs there as at
`e519aaa`, so both columns hold for its current tip as well.

## Identity check (this host)

`git rev-parse <tree>:<path>` for the six paths above at the combined tree
`60ba49e` and at `#498`'s documentation tree `e519aaa` returned four equal
and two differing blob IDs, matching the values printed above and in the
`#499` table. The same command at `#498`'s current head `6d62125` returned the
same six values as at `e519aaa`.

## Synthetic check (this host)

The `#499` table reproduced exactly on the combined tree, with `MAX_METADATA_BYTES
+ 1` = 4,194,305-byte files in one temporary directory outside the repository
and each call bound to the file's exact transfer-index pin:

| Call | Result |
| --- | --- |
| `verify_windows_sdk_corpus.read_verified` `packets/manifest.json` | REFUSED, `invalid artifact pin or byte budget` |
| `verify_windows_sdk_corpus.read_verified` `packets/trace.tsv` | REFUSED, `invalid artifact pin or byte budget` |
| `verify_windows_sdk_corpus.read_verified` `packets/frame.cfhd` | ACCEPTED, 4,194,305 bytes |
| `verify_windows_sdk_corpus._pin` `packets/trace.tsv` at `MAX_ARTIFACT_BYTES` | REFUSED, `invalid artifact pin or byte budget` |
| `p6_sdk_gap_gate.verified` (inventory hash) `packets/manifest.json` | ACCEPTED |
| `p6_sdk_gap_gate.snapshot` `packets/manifest.json` as a packet | ACCEPTED, 4,194,305 bytes |
| `p6_sdk_gap_gate.snapshot` `packets/trace.tsv` as the trace | REFUSED, `invalid pinned byte length for trace` |
| `p6_sdk_gap_gate.snapshot` `low/trace.tsv` as the direct SDK trace | REFUSED, `invalid pinned byte length for direct SDK trace` |
| `p6_sdk_gap_gate.snapshot` `packets/trace.tsv` as a packet | ACCEPTED, 4,194,305 bytes |
| `verify_index` `manifest.json` at exactly 4,194,304 bytes | ACCEPTED |
| `verify_index` `manifest.json` at 4,194,305 bytes | REFUSED, `invalid artifact pin or byte budget` |

The `low/trace.tsv` row is correctly attributed to the gap-gate module:
`p6_windows_sdk_gate.py` imports `snapshot` from `p6_sdk_gap_gate.py`, so the
row is that function object called with the Windows gate's path and label. No
retained corpus artifact is claimed to be in this range, and no corpus was read
for these checks.

## Evidence context (historical combined tree)

Strict SDK-free Release standalone configure on the combined tree registers
**181** tests, the same number as the `#496` head; neither slice adds or renames
one. The focused suites are green on this host in normal and `-O` Python, and
the frozen `upstream/` tree is unchanged. The `#499` hosted jobs remain its own
receipt; none were dispatched for this correction.

One strict serial `ctest -C Release --output-on-failure -j1` invocation on the
combined tree, log `build-499-ctest.log`, 2038.60 s, ran all 181 registered
tests exactly once with no exclusion and no rerun, and its own summary reads
`99% tests passed, 1 tests failed out of 181`. So the result is **180 PASS and
1 TIMEOUT (failed)**, and CTest counts a timeout as a failed test; the
invocation's exit code was not retained and is therefore UNKNOWN here, not 0.
The timeout is `test_vc5_synthetic_ledger_optimized`, which reached the 120 s
per-test limit at 120.07 s while its non-optimized sibling passed at 110.97 s
in the same run. That test then passed a separate standalone rerun in 96.49 s;
the rerun is one restored test, not a serial pass, and folding it in would
turn a failed serial gate into a false 181/181. This combined-tree gate is
**not** a clean run and is not this branch's own-base result.

## Boundaries

No private corpus replay (`--golden-root` not reachable), original-SDK capture,
decoder, GoPro, SMPTE VC-5, conformance, pixel, GPU or performance result is
claimed. No merge, Ready transition, dispatch or release. Frozen `upstream/` is
unchanged.

## Next action

Independent review of the consolidated `#496` documentation tip. The owner's
Ready decision for `#496` and `#474` stays separate, `#474` is not accepted by
this evidence, and #470 remains the nominated bounded replay target. The
superseded `#498`/`#499`/`#500` Drafts remain for their owner to close with
their history preserved. The trace limit stays recorded rather than reclassified as a
corpus defect.

Refs #374
