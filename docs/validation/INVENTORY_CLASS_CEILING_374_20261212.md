# Issue 374: the documented inventory budget on the combined tree

**DOCUMENTATION CORRECTION ONLY** — this receipt records a prose fix in an
existing evidence document and the synthetic check that established it. It is
not a codec, encoder, GoPro-SDK, SMPTE VC-5 or conformance result, and it
changes no tool, test, CMake registration or packet.

**CONSOLIDATED** — published as Draft `#498`, the first of the
`#498`→`#499`→`#500` documentation stack, and consolidated into the single
`#496` documentation branch on 2026-12-12. The three former Drafts are
superseded and their history is preserved. Everything here that names the
combined tree is **historical** evidence on the `#496`+`#474` integration
merge `6fb7d19`: it is not this branch's own-base result, and it does not
accept `#474`. The own-base gate is in
`INVENTORY_CLASS_BUDGET_374_20261211.md` at `0776bb6`.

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

## Evidence context (historical combined tree)

The integration gate that this correction belongs with is recorded in the
#374 integration review: strict SDK-free Release standalone configure with
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, **181 registered** tests (the same
number as the #496 head; neither slice adds a registration), focused suites
green in normal and `-O` Python, joint five-module run 73 tests / 6 skips, four
cross-slice mutants each red only in their own slice's module, a joint
three-suite run of 73 tests / 6 skips, and one strict serial CTest run:
**181/181 PASS, 0 failed, 0 skipped**, 1967.34 s, exit 0,
log `ctest-374int.log`. Only this Markdown file changed at this head. These
are combined-tree results; the own-base gate of record is the `0776bb6` run in
`INVENTORY_CLASS_BUDGET_374_20261211.md`.

## Boundaries

No private corpus replay, original-SDK capture, decoder, GoPro, SMPTE VC-5,
conformance, pixel, GPU or performance result is claimed. No merge, Ready
transition, dispatch or release. Frozen `upstream/` is unchanged.
