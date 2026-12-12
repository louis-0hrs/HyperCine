<!-- Copyright (c) 2026 HyperCine Contributors. -->
<!-- Dual-licensed under the MIT License or Apache License, Version 2.0. -->
<!-- See LICENSE-MIT and LICENSE-APACHE for details. -->

# Issue 374: the recorded blob identity on the combined tree

**DOCUMENTATION CORRECTION ONLY** — this receipt records a prose fix in the
`#499` receipt and the identity check that established it. It is not a codec,
encoder, GoPro-SDK, SMPTE VC-5 or conformance result, and it changes no tool,
test, CMake registration or packet.

## Exact identities

| Item | Value |
| --- | --- |
| Base (`#499` branch head) | `57d10cad2607b6edc105646db4c1318d417f5fa8`, tree `74a5325b46e84f10abc7fee10cf7f009fd3e43d0` |
| Sibling slice (`#474` branch head) | `5f1f5c18ebe931175a6b374e25bedc9019cc1c65`, tree `54899dd444ea2b650eddf3cf87a6fb06fed69fb7` |
| Combined tree used for this check | merge of the `#499` and `#474` heads, `60ba49e4ec4dc2331b66b76e7972b8a8463f8a96`, tree `09fd9b3f745c16e1b6d9154121d41c2011f673ab` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS on the combined tree, `git status --porcelain upstream/` empty) |

The two heads merge cleanly, and the docs commits on the `#499` branch do not
touch a tool, test or CMake file, so the combined tree differs from the
`#499` head only by `#474`'s changes, which are seven files:
`docs/SAFETY_CONTINUATION_20261112.md`, `docs/SDK_EVIDENCE_SNAPSHOTS_374.md`,
`docs/validation/P6_REPLAY_GATES_374_20261210.md`, `tools/p6_sdk_gap_gate.py`,
`tools/p6_windows_sdk_gate.py`, `tests/test_p6_sdk_gap_gate.py` and
`tests/test_p6_windows_sdk_gate.py`. That merge does not carry this receipt:
`git cat-file -e 09fd9b3f:docs/validation/INVENTORY_CLASS_BLOB_IDENTITY_374_20261212.md`
exits 128.

## The sentence this corrects

The `#499` receipt `docs/validation/INVENTORY_CLASS_TRACE_374_20261212.md`
recorded the trace limit and then stated:

> Docs only: no tool, test, CMake registration or packet byte changes, and the
> tool and test blobs above are byte-identical to `#498`'s head.

The first clause holds. The second contradicts the receipt's own identity
table, which lists two tools with a different blob on the combined tree and on
this base:

| Path | Combined tree | `#498`'s head |
| --- | --- | --- |
| `tools/p6_sdk_gap_gate.py` | `6dffc40bfa449e0a2db6b9689e630ac55934bf70` | `d8fa0062c646daa000cb0d0f8598128799fbaa4e` |
| `tools/p6_windows_sdk_gate.py` | `1d65fa6fc69bc0854eeb5c43673f7bbb7d257430` | `77c07e637de5d427c8254af1eee05ae455d327d6` |

Those are exactly the `#474` change that the receipt is describing, so the
sentence as written denies the difference the table exists to record. Four of
the six listed blobs are identical to `#498`'s head:
`tools/verify_windows_sdk_corpus.py` `72805fcb`, `tests/test_windows_sdk_snapshots.py`
`d50d0ac1`, `tools/p6_writer_parity.py` `601fce4f` and
`tools/p6_output_paths.py` `b26ae989`. The sentence now names those four and
says that the two P6 replay tools differ, without changing any other claim.

## Identity check (this host)

`git rev-parse <tree>:<path>` for the six paths above at the combined tree
`60ba49e` and at `#498`'s head `e519aaa` returned four equal and two differing
blob IDs, matching the values printed above and in the `#499` table.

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

## Evidence context

Strict SDK-free Release standalone configure on the combined tree registers
**181** tests, the same number as the `#496` head; neither slice adds or renames
one. The focused suites are green on this host in normal and `-O` Python, and
the frozen `upstream/` tree is unchanged. The `#499` hosted jobs remain its own
receipt; none were dispatched for this correction.

One strict serial `ctest -C Release --output-on-failure -j1` invocation on the
combined tree finished **180 of 181 PASS**, 2038.60 s, log
`build-499-ctest.log`; CTest counts the single non-pass, a host timeout, as a
failed test, and that run's exit code is not measured here:
`test_vc5_synthetic_ledger_optimized` hit the 120 s limit at 120.07 s while its
non-optimized sibling passed in 110.97 s in the same run, and it passed
standalone immediately afterwards in 96.49 s. That rerun is reported as a
rerun, not folded into the serial result.

## Boundaries

No private corpus replay (`--golden-root` not reachable), original-SDK capture,
decoder, GoPro, SMPTE VC-5, conformance, pixel, GPU or performance result is
claimed. No merge, Ready transition, dispatch or release. Frozen `upstream/` is
unchanged.

## Next action

Independent review of this docs correction, then the owner's Ready decision for
`#496` and `#474`; `#499` remains with its owner, and the trace limit stays
recorded rather than reclassified as a corpus defect.

Refs #374
