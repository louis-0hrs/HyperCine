<!-- Copyright (c) 2026 HyperCine Contributors. -->
<!-- Dual-licensed under the MIT License or Apache License, Version 2.0. -->
<!-- See LICENSE-MIT and LICENSE-APACHE for details. -->

# Issue 374: the recorded trace limit on the combined tree

**DOCUMENTATION CORRECTION ONLY** — this receipt records a prose fix in an
existing receipt document and the synthetic two-tool check that established it.
It is not a codec, encoder, GoPro-SDK, SMPTE VC-5 or conformance result, and it
changes no tool, test, CMake registration or packet.

**CONSOLIDATED** — published as Draft `#499`, the second of the
`#498`→`#499`→`#500` documentation stack, and consolidated into the single
`#496` documentation branch on 2026-12-12. The three former Drafts are
superseded and their history is preserved. Every combined-tree identity and
measurement here is **historical** evidence on the `#496`+`#474` integration
merge `6fb7d19`: it is not this branch's own-base result, and it does not
accept `#474`. The own-base gate is in
`INVENTORY_CLASS_BUDGET_374_20261211.md` at `0776bb6`.

## Exact identities

| Item | Value |
| --- | --- |
| Base (`#498` branch head) | `e519aaa8d0c7ad08dc5859ef910c3435f7651243`, tree `58b51d10` |
| Sibling slice (`#474` branch head) | `5f1f5c18ebe931175a6b374e25bedc9019cc1c65`, tree `54899dd444ea2b650eddf3cf87a6fb06fed69fb7` |
| Integration merge / tree | `6fb7d194c3460b0a480cafe1d951920014fa85fe` / `353b0b536954f86a2fa9e91e9e3d4c2bebb572d6` |
| `tools/verify_windows_sdk_corpus.py` | `72805fcba2a0525b4a5171b4593335838d7b6944` (unchanged since the code head) |
| `tools/p6_sdk_gap_gate.py` | `6dffc40bfa449e0a2db6b9689e630ac55934bf70` on the combined tree; `d8fa0062c646daa000cb0d0f8598128799fbaa4e` on this base |
| `tools/p6_windows_sdk_gate.py` | `1d65fa6fc69bc0854eeb5c43673f7bbb7d257430` on the combined tree; `77c07e637de5d427c8254af1eee05ae455d327d6` on this base |
| `tools/p6_writer_parity.py` / `tools/p6_output_paths.py` | `601fce4f40176f487bbf94636758039a29adfe1b` / `b26ae989f1c9cf17fd6dfa8792cb4634c0286457` |
| `tests/test_windows_sdk_snapshots.py` | `d50d0ac1c77874bd9136c80d9870dde2e200e18b` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS on the combined tree, `git status --porcelain upstream/` empty) |

## The sentence this corrects

`docs/validation/INVENTORY_CLASS_BUDGET_374_20261211.md` recorded the
leaf-name/path-role limit of the #496 change, including this clause:

> an entry whose leaf *is* `trace.tsv` is admitted at the metadata ceiling
> wherever it lives, so a `packets/trace.tsv` entry would be capped at
> `MAX_METADATA_BYTES` here although the tool that reads that path,
> `p6_sdk_gap_gate.py`, bounds it only at its declared extent and has no
> class budget

That clause is accurate for this branch's own base, where `p6_sdk_gap_gate.py`
is `d8fa0062`: it verified a pin and then read the trace path unbounded, with
no trace budget at all. It is false on the combined #496+#474 tree. There
`p6_sdk_gap_gate.py` is `6dffc40b` and reads the SDK trace through
`snapshot(..., MAX_TRACE_BYTES, 'trace')`, and `p6_windows_sdk_gate.py` does
the same for its `trace.tsv`; `MAX_TRACE_BYTES` is 4 MiB. The trace path
therefore agrees at the 4 MiB metadata ceiling in both tools on the combined
tree, and the disagreement that remains is the packet whose own path ends in
`manifest.json` (`#498`). Since both #374 drafts are meant to land on one
tree, the sentence is corrected for that tree and its own-base reading kept.

## Synthetic check (this host)

On the combined tree, one temporary directory outside the repository with
4,194,305-byte (`MAX_METADATA_BYTES + 1`) files. Each row calls the tool's own
public or module-level entry point with the file's exact transfer-index pin:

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

So the trace path is capped at 4 MiB by the gate exactly as by the verifier,
the gate still hashes metadata bytes at their declared extent in its inventory
hash, and a packet whose own path ends in `manifest.json` is still read up to
128 MiB there. The first check of the inventory pin and hash additionally used
`verify_index` with a one-entry index: `manifest.json` at exactly 4,194,304
bytes was ACCEPTED and at 4,194,305 bytes REFUSED with
`invalid artifact pin or byte budget`. No retained corpus artifact is claimed
to be in that range, and no corpus was read for these checks.

## Tests actually run

Docs only: no tool, test, CMake registration or packet byte changes. The four
blobs that `#498`'s measured tree `e519aaa` also carries —
`verify_windows_sdk_corpus.py`, `test_windows_sdk_snapshots.py`,
`p6_writer_parity.py` and `p6_output_paths.py` — are byte-identical to it;
its later commit `6d62125` changes only documentation and leaves them
unchanged. The two P6 replay tools are not: `p6_sdk_gap_gate.py` and
`p6_windows_sdk_gate.py` differ by `#474`'s change, and the table above gives
their base values separately.

- `tests.test_windows_sdk_snapshots` **33 tests, 27 PASS, 6 POSIX-gated
  skips**, in normal and `-O` Python on this host.
- Strict SDK-free Release standalone configure registers **181** tests, the
  same number as the `#496` head; neither slice adds or renames one.
- Serial `ctest -C Release --output-on-failure -j1` on this head, in two
  consecutive segments because the host terminated the first invocation:
  **104 tests PASS** before the termination (the log ends at `Start 105`, exit
  127, no test failed, `build-498c-ctest.log`, 1,011.82 s of recorded test
  time), then `-I 105,181` **77/77 PASS, 0 failed, 0 skipped**, 963.21 s,
  exit 0, `build-498c-ctest-b.log`. Each of the 181 registered tests ran
  exactly once, with no exclusion and no rerun; this is not one uninterrupted
  181-test invocation, and no 2,050 s single-run figure is claimed here.
- Staged, commit and outgoing privacy guards passed; author and committer are
  pseudonymous; `git status --porcelain upstream/` is empty.

## Boundaries

No private corpus replay (`--golden-root` not reachable), original-SDK
capture, decoder, GoPro, SMPTE VC-5, conformance, pixel, GPU or performance
result is claimed. Hosted CI was not dispatched for this correction. No merge,
Ready transition or release. Frozen `upstream/` is unchanged.

## Next action

Independent review of the consolidated `#496` documentation tip. The owner's
Ready decision for `#496` and `#474` stays separate; this combined-tree
evidence does not accept `#474`, and #470 remains the nominated bounded replay
target. The superseded `#498`/`#499`/`#500` Drafts remain for their owner to
close with their history preserved, and the trace limit stays recorded rather
than reclassified as a corpus defect.

Refs #374
