# Issue 374: the documented inventory budget on the combined tree

**DOCUMENTATION CORRECTION ONLY** — this receipt records a prose fix in an
existing evidence document and the synthetic check that established it. It is
not a codec, encoder, GoPro-SDK, SMPTE VC-5 or conformance result, and it
changes no tool, test, CMake registration or packet.

## Exact identities

| Item | Value |
| --- | --- |
| Base (`#496` branch head) | `522dcb2e819b8e1479f8525dea5030cad3286b17` |
| Sibling slice (`#474` branch head) | `5f1f5c18ebe931175a6b374e25bedc9019cc1c65` |
| Integration merge / tree | `6fb7d194c3460b0a480cafe1d951920014fa85fe` / `353b0b536954f86a2fa9e91e9e3d4c2bebb572d6` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS on the combined tree, `git status --porcelain upstream/` empty) |

## The mismatch this corrects

Draft #496 makes the inventory pin, the inventory hash and every verified read
use the artifact class's consumer ceiling: a 4 MiB ceiling for an exact leaf
name `manifest.json` or `trace.tsv`, and 128 MiB for every other indexed leaf.

The older reader receipt `docs/SDK_EVIDENCE_SNAPSHOTS_374.md` still listed
`| Any inventory or provenance artifact hashed by this tool | 128 MiB |`
without that qualification. The row holds for every other artifact and is false
for an indexed metadata leaf, so the combined tree documented a budget that its
own verifier refuses before opening the file. The table row and its surrounding
text are corrected; the code is not.

## Synthetic check (this host)

On the combined tree, one synthetic temporary directory with two indexed
artifacts of exactly `MAX_METADATA_BYTES + 1` = 4,194,305 bytes shows which
path the two tools disagree about:

| Indexed path | Corpus verifier (`MAX_ARTIFACT_BYTES` caller) | P6 replay gate |
| --- | --- | --- |
| `packets/manifest.json` | REFUSED, `invalid artifact pin or byte budget` | ACCEPTED as a packet, 4,194,305 bytes |
| `packets/trace.tsv` | REFUSED, `invalid artifact pin or byte budget` | REFUSED as the SDK trace, `invalid pinned byte length for trace` |

So the leaf-name class caps a packet whose own path ends in `manifest.json` at
4 MiB even though the gate reads packets at their declared extent up to
`MAX_PACKET_BYTES` (128 MiB). The SDK trace path itself agrees at the 4 MiB
metadata ceiling, and the earlier wording that named `packets/trace.tsv` as the
disagreeing path was wrong. This is the recorded leaf-name/path-role limit in
integration form. No retained corpus artifact is claimed to be in that range,
and no corpus was read for this check.

## Independent review (2026-12-12)

Reviewed head `e519aaa8d0c7ad08dc5859ef910c3435f7651243`, tree
`58b51d1078674b3935fdc5fc927d0c83908f5624`, on Windows 11 Pro x86_64,
Python 3.12.10, Git 2.56.0.windows.2, CMake/CTest 3.31.12; CUDA, Vulkan and
Metal off. This is a documentation review, not a re-run of the integration
gate.

The disagreement in the table above was reproduced independently on the
combined tree `6fb7d194c3460b0a480cafe1d951920014fa85fe` with synthetic
bytes in one disposable temporary directory outside the repository; no corpus
was read. Two indexed artifacts of exactly `MAX_METADATA_BYTES + 1` =
4,194,305 bytes:

| Indexed path | `verify_index` (class pin) | `p6_sdk_gap_gate.snapshot` |
| --- | --- | --- |
| `packets/manifest.json` | REFUSED, `invalid artifact pin or byte budget` | ACCEPTED, 4,194,305 bytes |
| `packets/trace.tsv` | REFUSED, `invalid artifact pin or byte budget` | REFUSED, `invalid pinned byte length for trace` |

The constants read back on that tree are `MAX_METADATA_BYTES` =
`MAX_TRACE_BYTES` = 4,194,304 and `MAX_ARTIFACT_BYTES` =
`MAX_PACKET_BYTES` = 134,217,728, so the table row and both sentences hold.
The P6 gate reads the same path as a packet at its declared extent, which is
the recorded leaf-name/path-role limit and not a corpus defect.

The combined-tree gate behind this correction (`181/181` strict serial CTest,
`ctest-374int.log`) and the four cross-slice mutants are the integration
review's own record; this review read them back and did not re-execute them.

**Finding — the `#496` receipt's identity row was ambiguous.** That receipt
listed one `Commit / tree` row for the control commit `0776bb6` / tree
`77a062d4` while its next-action sentence pointed at "the tip that carries
this document", `522dcb2` / tree `5cd128b5`. The row is now labelled as the
control commit, the reviewed document tip is added as its own row, and the
next-action sentence names the document commits as separate from the code and
tests. Nothing else in the reviewed diff was disputed: the corrected row holds
for every artifact it names, the two artifact-ceiling rows are unchanged and
true, and no tool, test, CMake registration or packet is touched by either
commit.

**Boundaries.** No hosted run was dispatched for this review. No private
corpus replay, original-SDK capture, GPU, decoder, GoPro, SMPTE VC-5,
conformance, pixel or performance result is claimed.

**Next action (one).** Review this document-only commit together with the
labelled identity rows, then decide whether the gate below supports the Ready
transition for `#496` and `#474`.

## Gate for this document commit

Strict SDK-free Release configure and build in a fresh build tree on this
branch's tree (`HYPERCINE_BUILD_STANDALONE=ON`,
`HYPERCINE_BUILD_UPSTREAM=OFF`, CUDA, Vulkan and Metal off,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, benchmarks off) registers **181**
tests, the same number as the parent tree. Two serial runs are recorded, and
the failing one is not replaced.

1. `ctest-498doc.log`, `-j1`: **179/181 in 2057.80 s, exit 8**.
   `test_vc5_synthetic_ledger` (test 16) failed after 94.66 s and
   `test_vc5_synthetic_ledger_optimized` (test 17) timed out at 120.09 s.
   The failure is measurement state, not a code result: that test compares the
   ledger's `source.dirty` with a fresh `git status`
   (`tests/test_vc5_synthetic_ledger.py:135`), and this run started while the
   two Markdown documents in this commit were still uncommitted, so one side
   saw a clean tree and the other a dirty one
   (`AssertionError: False != True`). The
   timeout is the documented ledger cost in the #456 lane.
2. `ctest-498doc-clean.log`, `-j1`, same build tree, with the two documents
   stashed so the checkout was clean: **181/181 PASS, 0 failed, 0 skipped,
   1985.23 s, exit 0**; test 16 passed in 93.78 s and test 17 in 100.15 s.
   On the settled tree the ledger and `git status` agree (`dirty = True`, the
   two modified documents), so the first failure does not reproduce as a code
   defect.

Neither run is a hosted result. The first is not a PASS and is not quoted as
one; the second is the gate of record for this tree, and the only difference
between them is the uncommitted document state that the ledger test observes.

Focused suites at this tree, normal and `-O` Python: `InventoryClassBudget`
**8/8 PASS**; `tests.test_windows_sdk_snapshots` **33 tests / 27 PASS /
6 POSIX-gated skips**; the two focused modules together **59 tests / 6
POSIX-gated skips, OK**.

## Evidence context

The integration gate that this correction belongs with is recorded in the
#374 integration review: strict SDK-free Release standalone configure with
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, **181 registered** tests (the same
number as the #496 head; neither slice adds a registration), focused suites
green in normal and `-O` Python, joint five-module run 73 tests / 6 skips, four
cross-slice mutants each red only in their own slice's module, a joint
three-suite run of 73 tests / 6 skips, and one strict serial CTest run:
**181/181 PASS, 0 failed, 0 skipped**, 1967.34 s, exit 0,
log `ctest-374int.log`. The review commit that follows changes this Markdown
file and the identity row in
`docs/validation/INVENTORY_CLASS_BUDGET_374_20261211.md` only; it changes no
tool, test, registration or packet.

## Boundaries

No private corpus replay, original-SDK capture, decoder, GoPro, SMPTE VC-5,
conformance, pixel, GPU or performance result is claimed. No merge, Ready
transition, dispatch or release. Frozen `upstream/` is unchanged.
