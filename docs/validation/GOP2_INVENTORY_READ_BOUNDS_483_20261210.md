<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Bounded gop2 reference-inventory manifest reads (#483)

Lane: Windows x86_64 CPU/Python, 2026-12-10. Base `main`
`a627ca3fef5210912a7fbc59add5f9ecbb9a27ea`, then forward-integrated
`main` `7131fb16f328c559b1d6a7cac81180604bbc4db0`.

This is a bounded reader repair identified during the continuation of audit
#364. `tools/gop2_reference_inventory.py::inventory` copied manifests whole
from a re-resolved path. The earlier `Related unbounded readers` table in
`docs/SAFETY_CONTINUATION_20261112.md` names other readers; this receipt does
not claim exclusive membership in that table.
It is not a CFHD, VC-5 or original-SDK qualification result.

## What was wrong

`inventory()` classified every corpus entry from an `os.scandir` listing
(`DirEntry.stat(follow_symlinks=False)` plus symlink/junction refusal) and then
reopened the same name with `path.read_bytes()`, interpreting those bytes with
`json.loads(data)` and `data.decode('utf-8')`. Two consequences were
source-confirmed:

- No byte budget: every `.json` manifest was copied whole into memory and then
  decoded to a `str` for the discovery regex. A synthetic 5 MiB `manifest.json`
  was accepted and recorded at its full length.
- Fresh path resolution after classification: the bytes that were hashed and
  parsed were not the entry whose type and size had just been checked, and the
  walked directory chain was re-resolved instead of being pinned.

## What is now true

- The walk uses the reviewed `tools/p6_output_paths.py` primitives: one pinned
  no-follow `Directory` chain, reparse-point/junction refusal at each level and
  `Directory.read(name, MAX_MANIFEST_BYTES, exact=size)` for each `.json` entry.
- `MAX_MANIFEST_BYTES = 4 MiB` is this tool's discovery budget, not a CFHD or
  VC-5 format maximum. An entry above it is refused before `json.loads`.
- The recorded `byte_length` and `sha256` and the parsed/discovered values all
  come from that one snapshot. A producer that grows or truncates the manifest
  after the size check is refused, not re-read.
- A growth, truncation or read-budget failure aborts the entire inventory.
  Only a JSON parsing failure produces the per-file `INVALID_JSON` result.
- The `hypercine.gop2.inventory/1` schema, extension counts, byte totals,
  ordering and `ValueError` failure behavior are unchanged. A manifest whose
  parse fails, including a nesting `RecursionError`, keeps its per-file
  `INVALID_JSON` status instead of aborting the inventory.
- Because every traversal step goes through the shared path-spelling rules, a
  reserved or ambiguous component name (for example `NUL` or a trailing dot) is
  now refused on every host instead of only being unusable on Windows. That is a
  fail-closed spelling check, not a corpus content change.

## Pinned-directory lifetime

The first pinned walk kept every `Directory.child()` alive until the whole
traversal ended. That is a per-directory descriptor or Windows handle for the
whole corpus, so a wide corpus exhausts the process limit even when every
manifest is tiny. The walk is now a frame stack over the current path only:

- A directory's names are classified once; its own records are kept and its
  child directories are remembered by name, still in sorted order.
- Child directories are then opened one at a time in reverse sorted order and
  visited depth-first, which is the record order of the previous traversal.
- A completed child is closed before its next sibling is opened, so the live
  pinned count is one per level of the current path, not one per corpus entry.
- `MAX_INVENTORY_DEPTH = 64` is this tool's nesting budget, not a format limit;
  a deeper tree is refused with `ValueError` before the frame stack can grow
  without bound.
- Every remaining frame is closed on the error paths, including a refused
  oversized leaf.

Integration review also transfers each newly opened directory to the cleanup
frame stack before enumerating its names. If enumeration fails for the root or
a child, that directory and the retained ancestors are therefore closed too.
The focused Linux x86_64 review ran 35 tests in each Python mode: 34 passed and
the Windows handle-count test was skipped. The POSIX descriptor-limit arm and
both enumeration-failure cleanup controls executed successfully.

A child is opened no-follow through its still-pinned parent, so an ancestor
cannot be replaced under the walk. Between a child's classification and its
descent the entry itself could in principle be swapped for a different real
directory on Windows; that window exists in the previous walk as well, no link
or junction is followed, and POSIX resolves the child through the pinned parent
descriptor.

`Directory.open` canonicalizes the initial root selection before the walk is
pinned. The snapshot guarantee binds hashing and parsing to one bounded read;
it does not assert leaf identity against the earlier size/type classification
if a different regular file of the same size replaces that name before open.
POSIX opens use the pinned directory descriptor. Windows opens use paths under
the retained directory handles, with reparse-point refusal and sharing modes
that prevent the pinned ancestors from being renamed or deleted; they are not
handle-relative file opens.

## Historical enumeration cost

The independent Windows review of `c5392f7` measured median times of **626.9 ms**
on base `7131fb1` and **1,409.2 ms** on that pinned-walk head over the same
3,000-file synthetic tree (five runs, identical inventory output). This records
the observed roughly **2.2x** cost of the earlier implementation. Pinning and
per-entry metadata checks intentionally add work to keep discovery bounded;
the result is not a codec-throughput measurement. The later depth-first and
cleanup corrections have not been benchmarked on that Windows or network
fixture. No current network-performance result or speedup is claimed.

Source: [independent review](https://github.com/louis-0hrs/HyperCine/pull/487#issuecomment-7620021909).

## Executed controls

Synthetic temporary trees only; no private corpus, SDK, GPU or network access.

| Control | Result |
| --- | --- |
| `ManifestSnapshotTests` (budget, within-budget, growth, one snapshot, per-file parse failure, no pathname reopen) | 6/6 PASS in normal and optimized Python |
| Full `test_gop2_reference_inventory.py` module | 26/26 PASS, 126.88 s normal and 124.72 s optimized |
| Mutant `entry.read_bytes()` instead of the pinned read | RED on growth, snapshot and pathname controls |
| Mutant digest from a second read of the name | RED on the one-snapshot control |
| Mutant without the manifest budget check | RED on the oversized-manifest control |
| Mutant without `RecursionError` classification | RED on the per-file status control |
| Full strict serial CTest, external decode required, base `a627ca3` | **173/173 PASS**, 0 failed, 1946.67 s |
| Same strict CTest after forward-integrating `main` `7131fb1` | **179/179 PASS**, 0 failed, 1920.24 s |
| Synthetic CLI runs | clean inventory exit 2; 5 MiB manifest and a junction each exit 1 with the generic message and no stdout |

## Pinned-directory lifetime controls

Lane: Windows x86_64 CPU/Python, 2026-12-13, on Draft #487's head, synthetic
temporary trees only.

| Control | Result |
| --- | --- |
| `InventoryLifetimeTests` (flat 256 siblings, nested chain, record order, refused leaf, depth budget, Windows handle count, POSIX descriptor limit) | 6 PASS and 1 POSIX-only SKIP, in normal and optimized Python |
| Full `test_gop2_reference_inventory.py` module with the new walk | **33 run: 32 PASS + 1 POSIX-only SKIP**, 146.48 s normal and 144.49 s optimized; consumer `test_gop2_stage_contract.py` 17/17 |
| Live pinned directories on 256 sibling directories | **2** (root plus the current child); the retained-all mutant measures **257** and fails that assertion |
| Live Windows handles above the pre-walk count on the same corpus | **8** (the root chain plus one child); the retained-all mutant measures **263** and fails the 32-handle bound |
| Live pinned directories on a five-level chain | **6**, so the ancestors of the current path stay pinned |
| Live pinned directories after a refused oversized leaf | **0**, on every frame stack |
| Record set and order, previous walk versus this walk on one mixed tree | identical JSON, including the empty directory and `b/deep/d.json` |
| `MAX_INVENTORY_DEPTH = 1` against a two-level tree | `ValueError` depth budget; no live directory afterwards |
| POSIX `RLIMIT_NOFILE` of 64 over 256 siblings | **SKIP on this Windows host**, so the descriptor arm has no execution here and is not a pass |
| Synthetic CLI runs with the new walk | clean inventory exit 2; oversized manifest exit 1 with the generic message and no stdout |
| Deep-tree CLI run above 64 levels | not executable here: the Windows path length limit refuses the tree before the walk, so the depth budget is covered only by the patched in-process control |

## Boundaries

A successful inventory remains metadata discovery with
`release_gate: BLOCKED`; it does not qualify an original-SDK oracle, a
GoPro/CFHD interoperability claim or any VC-5 conformance row. Frozen
`upstream/`, the codec packet format, private corpora, native GPU paths and
CI/release policy are unchanged.
The bounded-read changes here apply to `inventory()` only. The separate
`seal()` and `digest()` paths in the same module are outside this repair.

## Retained #508 controls and classification contract

This test-only follow-up uses integration snapshot
`a4650920cce0760e6144b15db3155c944c02694b` as its baseline. Its tree
`74edfd8359e827afc200525faf7d72354c96216e` is also published in
[#530](https://github.com/louis-0hrs/HyperCine/pull/530) at source head
`43c081860947156946ce46914abd7aeefcbd8abf`.
It preserves four useful controls from [#508](https://github.com/louis-0hrs/HyperCine/pull/508),
source head `d594229caf8c0d199b85a64283234ae6785161ca`, adapted to the shared
`ReadProbe` helper. It imports no history or runtime implementation from that
Draft; the pinned traversal, lifetime and enumeration-cleanup repair is unchanged.

- An actual **4,194,304-byte** JSON manifest is admitted, with the exact returned
  length, SHA-256 and discovery classification. The policy constant is not patched.
- Truncation after descriptor size inspection is refused with the exact short-read
  reason before JSON parsing. The existing growth control remains unchanged.
- An empty manifest retains its zero-byte digest and `INVALID_JSON` record.
- During one deterministic read callback, POSIX permits renaming the temporary
  root while the open descriptor still supplies its original bytes. Windows must
  refuse that rename while pinned and permit the identical rename after inventory
  returns. Both branches retain the original digest and discovery result.

The [submitted review](https://github.com/louis-0hrs/HyperCine/pull/508#pullrequestreview-6316068746)
also requires a control for the documented leaf-identity boundary. A fifth test
supplies classification metadata from a distinct, same-size ordinary fixture.
The inventory record must describe the bytes actually consumed, including their
digest and discovery classification; it does not claim that those bytes identify
the previously classified leaf. This uses a static metadata stub. The existing
256-sibling controls now also verify each two-byte manifest digest, including in
the subprocess with a 64-descriptor limit, as requested by the same review.

Focused Linux x86_64 / CPython 3.12.16 result: **40 tests run, 39 passed and one
Windows handle-count skip** in both modes (1.323 s normal, 1.100 s optimized).
All five added tests, the POSIX rename branch, the descriptor-limit arm and both
enumeration-cleanup controls executed. The Windows rename/refusal/release branch
and actual Windows handle measurement are **NOT_RUN** on this host. Full combined
CTest and current hosted acceptance for this follow-up remain pending; historical
results above are not reassigned to the changed test tree.
