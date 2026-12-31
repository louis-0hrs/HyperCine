# Issue 374: indexed artifacts are admitted at their class's consumer ceiling

**TOOL-SAFETY RECEIPT ONLY** — not a codec, encoder, GoPro-SDK, SMPTE VC-5 or
conformance result. It records one bounded-budget change in a validation tool and
the controls that were actually executed on this host. No packet, table, pixel,
corpus content or workflow changed.

**CONSOLIDATED** — the documentation corrections formerly published as Drafts
`#498`, `#499` and `#500` are folded into this `#496` branch on 2026-12-12;
those Drafts are superseded and their history is preserved. Each result below
is labelled where it applies. The controls, mutants and the `0776bb6` gate are
this branch's **own-base** results and ran on this branch alone. A statement
that names the combined `#496`+`#474` tree is **historical** evidence from
that integration tree; it is not an own-base result and it does not accept
`#474`. The combined-tree measurements are set out in
`INVENTORY_CLASS_CEILING_374_20261212.md`,
`INVENTORY_CLASS_TRACE_374_20261212.md` and
`INVENTORY_CLASS_BLOB_IDENTITY_374_20261212.md`.

Later independent reviews are linked, with their original platform and run
boundaries, in [the dated review addendum](INVENTORY_CLASS_REVIEW_ADDENDUM_374_20261213.md).

## Exact identities

| Item | Value |
| --- | --- |
| Source base | `275957cfc5bbd2c0037dbb1c0cb8fed88c1630f3` (`main`) |
| Code head | `df86183ea8121097c51b6827cbb99e0727608fc1` |
| Control commit / tree (code and test commit) | `0776bb6dea4b944185612a1d35364c4954723f01` / `77a062d4a2766b421d7580e7d8f9e73dc5750aed` |
| `tools/verify_windows_sdk_corpus.py` (`git show HEAD:`) | `72805fcba2a0525b4a5171b4593335838d7b6944` |
| `tests/test_windows_sdk_snapshots.py` (`git show HEAD:`) | `d50d0ac1c77874bd9136c80d9870dde2e200e18b` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS, `git status --porcelain upstream/` empty) |

The first commit `df86183ea8121097c51b6827cbb99e0727608fc1`
(`ce78bbccacf1099421a04e29370ce890b425e839`) is the code head; the second,
`0776bb6dea4b944185612a1d35364c4954723f01`, adds the two controls below to
the test module and leaves the tool blob unchanged.

This clone has `core.autocrlf=true`, so both worktrees are CRLF and hash raw as
`63e29fa62083b285372545ac5f796433dafc98ebfe941137c51297d3b05ff829` (tool) and
`d1d3418c485b18032d30e058cd49985f2f64da8722cd4b8fd475b4bdf0b75e02` (test
module). `git hash-object` applies the clean filter and returns the committed LF
blobs above, and Python's universal newlines make worktree and blob identical
program text. The hashes in the table are read back from the commit. The row is
labelled for the commit that carries the code and tests: a later documentation
commit on this branch changes the tip tree but not those two blobs, so the next
action below points at the tip rather than at the tree in this table.

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10,
CMake/CTest 3.31.12, MSVC 19.44.35207, FFmpeg 9.0.2. CUDA, Vulkan and Metal are
off; no GPU path is involved.

## The defect this closes

`_verify_index_snapshot` runs before any consumer opens an indexed artifact. It
pinned every transfer row and hashed every indexed file with
`MAX_ARTIFACT_BYTES` (128 MiB):

```python
rows[name] = pin
_pin(rows, name, MAX_ARTIFACT_BYTES)
...
require(_hash_artifact(directory, name, MAX_ARTIFACT_BYTES, exact=size) == expected, ...)
```

Every consumer of the metadata class refuses those artifacts above
`MAX_METADATA_BYTES` (4 MiB): `_json_verified`, the group-c `trace.tsv` read and
`sdk_gap_corpus.load_source_manifest`. The declared pin, not the consumer
ceiling, therefore decided what the integrity gate read.

An index entry named `manifest.json` or `trace.tsv` declaring, say, 100 MiB was
pinned at 100 MiB, hashed in full in the pre-pass, and only then refused by the
metadata parser. The gate spent a hash over bytes that no consumer of that class
can accept, and the refusal arrived after the read instead of before any open.
This is a resource and ordering defect in the verifier, not a corpus defect: no
retained artifact is known to be in that range.

## The change

One helper, `class_budget(name, maximum)`, returns the admitted ceiling for the
artifact's class: `MAX_METADATA_BYTES` for the metadata leaves `manifest.json`
and `trace.tsv`, `MAX_ARTIFACT_BYTES` for every other indexed artifact, and it
never widens the caller's own budget:

```python
def class_budget(name, maximum):
    ceiling = MAX_METADATA_BYTES if name.rsplit('/', 1)[-1] in METADATA_LEAVES else MAX_ARTIFACT_BYTES
    return min(maximum, ceiling)
```

It is applied at all three places that decide how many bytes are touched:

| Site | Before | Now |
| --- | --- | --- |
| the inventory pin `_pin()` | caller's budget | `class_budget(name, maximum)` |
| the inventory hash in `_verify_index_snapshot()` | `MAX_ARTIFACT_BYTES` | `class_budget(name, MAX_ARTIFACT_BYTES)` |
| `read_verified()` | caller's budget | `class_budget(name, maximum)` |

The pin is the deciding gate: the transfer rows are pinned before the hash loop
and before `_check_inventory` opens anything, so a metadata declaration above
its ceiling is refused after `TRANSFER_SHA256.tsv` was read and before any
artifact is opened. The hash and the read carry the same ceiling as defence in
depth. Bypassing the hash site changes the refusal reason from the hash's own
`file exceeds read limit` to a declared-length mismatch, so one control
observes that site; the read site changes no result under the pin, which is
stated as a limitation below rather than claimed as independent coverage.

Index entries with leaves other than the two metadata names keep the 128 MiB
ceiling and their accepted set is unchanged; the class is keyed on the leaf
name, not on the path's role, which the limits below state. No public helper
name or signature changed. `file_sha()` and the callers in
`sdk_gap_corpus.py`, `verify_issue46_group_a.py` and
`tests/validate_quality_state_corpus.py` are untouched; the last one's own
`_hash_artifact(..., MAX_ARTIFACT_BYTES, exact=size)` loop stays a named open
reader in its own lane.

## Controls

`tests/test_windows_sdk_snapshots.py`, synthetic files only, in the existing
`windows_sdk_snapshot_contract` and `windows_sdk_snapshot_optimized`
registrations; no CMake registration was added or changed:

| Control | What it checks | Result |
| --- | --- | --- |
| manifest above its ceiling | a `manifest.json` declaration above a patched `MAX_METADATA_BYTES` raises `ValueError`, exactly `TRANSFER_SHA256.tsv` was opened, and the refusal names no corpus path | PASS |
| trace above its ceiling | the same for `low/trace.tsv` | PASS |
| metadata at the ceiling | metadata at exactly the patched ceiling is pinned, hashed and read back | PASS |
| class-specific, not blanket | with `MAX_METADATA_BYTES` patched to 1 a packet and an input still verify and read; the metadata ceiling is not a blanket limit | PASS |
| non-metadata leaves | with `MAX_METADATA_BYTES` patched to 1, `frames.json` and `old-trace.tsv` — a `.json` leaf, and a leaf that only *ends* with `trace.tsv` — still verify and read at the artifact ceiling | PASS |
| declaration at the ceiling, larger file | an index declaration at the patched ceiling whose file grew is refused with the hash site's own `file exceeds read limit` | PASS |
| larger caller budget | `read_verified()` with `MAX_ARTIFACT_BYTES` still refuses a metadata declaration above its ceiling and accepts the same bytes at it | PASS |
| routing | the tool's source contains exactly four `class_budget(` occurrences: the definition and the pin, the inventory hash and the read | PASS |

The non-metadata row pins the other side of the boundary: the earlier controls
proved a non-metadata artifact is not capped, not that a `.json`/`.tsv` leaf is
kept out of the metadata class or matched exactly, so a broadened leaf rule
survived them. The routing row remains the only source-shape control; it exists
because the read site is behaviourally redundant under the pin, so its routing
is otherwise unpinned. The inventory hash is no longer in that position: the
larger-file row observes its own refusal reason, so bypassing it changes the
failure to a length mismatch. Eight controls ran and passed in normal Python
and in `-O`; the module's six POSIX-gated arms were skipped on this host and
are not PASS.

Focused suites at this tree:

- `tests.test_windows_sdk_snapshots` **33 tests, 27 PASS, 6 skipped**, normal and
  `-O`.
- `tests.test_windows_sdk_snapshots.InventoryClassBudget` **8/8 PASS**, normal
  and `-O`.
- `tests.test_windows_sdk_snapshots`, `test_windows_sdk_corpus`,
  `test_sdk_gap_corpus_snapshot`, `test_p6_sdk_gap_gate` and
  `test_p6_windows_sdk_gate` together: **97 tests, 91 PASS, 6 skipped**, normal
  and `-O`.
- `tests.test_p6_writer_parity` + `tests.test_p6_writer_trace`: **63 PASS, 1
  pre-existing skip**, normal and `-O`.

## Mutation controls

Seven distinct single-rule mutants — five that narrow or bypass a budget and
two that broaden the leaf rule — were applied one at a time in a disposable
copy of `tools/` and `tests/` outside the repository, and the same module was
run there in normal and `-O` Python. Deleting the pin's `class_budget()` call
and rebinding `maximum = maximum` are the same mutation, so they are one row.
The unmutated copy was green in both modes.

| Mutant | Intended result | Observed in both modes |
| --- | --- | --- |
| the pin keeps the caller's budget (`maximum = maximum`, equivalently no helper call in the pin) | both refusals and routing RED | RED: routing, manifest and trace refusal |
| `class_budget` ignores the class ceiling (`return maximum`) | both refusals, larger-budget and hash-site RED | RED: both refusals, larger-budget, hash-site |
| the pin rejects the ceiling itself (`<` instead of `<=`) | at-ceiling, class-specific and larger-budget RED | ERROR: at-ceiling, class-specific, non-metadata, larger-budget; FAIL: hash-site |
| the read site bypasses the helper | routing RED, nothing else | RED: routing only |
| the inventory hash bypasses the helper | routing and hash-site RED | RED: routing and hash-site |
| the leaf rule broadens to file extensions (`leaf.endswith(('.json', '.tsv'))`) | non-metadata RED, nothing else | RED: non-metadata only |
| the leaf rule broadens to a substring and suffix (`'manifest.json' in name or name.endswith('trace.tsv')`) | non-metadata RED, nothing else | RED: non-metadata only |

Both broadening rules survived every earlier control and the combined focused
suite; the non-metadata control is what turns them red. The restored copy was
green in normal and `-O` Python.

## Test gate (own base)

Strict SDK-free Release configure at the control commit `0776bb6` in
`build-374cl`: `HYPERCINE_BUILD_STANDALONE=ON`,
`HYPERCINE_BUILD_UPSTREAM=OFF`, CUDA, Vulkan and Metal off,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, benchmarks off. It registers **181**
tests, the same number as current `main`; this change adds no registration and
renames none.

Two earlier runs are recorded rather than replaced. At the code head `df86183`,
`build-374ib-ctest.log` is an interrupted attempt: serial `-j1`, stopped by the
host at 00:35:28 +01:00 after 43 passed tests, last
`test_rca160_all_channel_contract` at 59.72 s, at `Start 44:
test_rca160_ledger_audit`; `build-374ib/Testing/Temporary/CTestCheckpoint.txt`
lists tests 1–43 and its `LastTest.log` holds only the 00:23 invocation, so that
attempt is INCOMPLETE, not PASS. An earlier version of this receipt quoted
1900.36 s for a completed run that no retained log carries; that figure is
withdrawn. The completed gate at `ed0e8f3` was the independent review's own
strict configure in its `build-496rev`, `build-496rev-ctest.log`: 181/181 PASS,
1981.93 s, exit 0 — review evidence, not re-claimed here.

The gate of record for this receipt is the new run at `0776bb6`, log
`build-374cl-ctest.log`: one serial run, `-j1`, no reruns and no exclusions,
**181/181 PASS, 0 failed, 0 skipped**, 2050.02 s, exit 0. In it
`windows_sdk_snapshot_contract` passed in 2.93 s and
`windows_sdk_snapshot_optimized` in 2.51 s inside the unchanged
`TIMEOUT 120`; `windows_sdk_corpus_contract` passed in 1.31 s,
`sdk_gap_corpus_snapshot_contract` in 2.27 s and
`sdk_gap_corpus_snapshot_optimized` in 2.38 s. These `*_corpus_contract`
registrations are synthetic-fixture contracts, not a replay of the private
corpus. The gate ran at the control commit; the receipt commit that follows
adds this document only and changes no registration, test or tool.

## Hosted execution

At the control head `522dcb2`'s PR test merge
`6441ae82a3fd474a7a9ce1a1eb4bd24faae8ee29` (tree `2fc2a938`, parents main
`58ff4ac` and head `522dcb2`), `#496`'s PR description records Windows MSVC
x64 Release **181/181**, Linux x64 Release **181/181**, Linux x64 ASan+UBSan
**181/181**, a CUDA-ON build/gate and both privacy jobs passing, with no open
inline threads. Those are merge-commit results relayed from that description;
the maintainer also reports reading the six job logs.

For the consolidated documentation tip `cbe70f9` (`b107d473`), the
`pull_request` workflows ran at that head and tested the PR test merge
`08cbd87e4a3460b9a409ae9592e1263cf7b45557` (head `cbe70f9` into main
`c5d465a`), not the head tree; the jobs' own summaries read Windows MSVC x64
Release **181/181** in 248.96 s, Linux x64 Release **181/181** in 186.33 s,
Linux x64 ASan+UBSan **181/181** in 394.54 s, Windows MSVC CPU-only **105
registered / 100 % passed** with `skipped_count` 2 and `command_exit_code` 0
(wall 274.94 s, CTest's own total 274.50 s), and the CUDA-ON inventory gate
plus compile-only build SUCCESS with GPU execution **NOT_RUN**.
`scalar_original_stage_replay` is **NOT_RUN** in those job summaries.

The `push` event at `cbe70f9` ran the privacy workflow only and checked out
the pushed head commit itself: publication privacy passed and the
installed-hooks job was skipped by the workflow's own guard. The test
workflows' `push` trigger is limited to `main`, so their absence on a
documentation push to this branch is the workflows' own routing, not a missing
or failed result. The `pull_request` privacy workflow ran both jobs,
publication privacy and installed Windows hooks, and both passed.

These are merge-commit and event-specific results. Hosted execution of the
head tree itself is **NOT_RUN**: no job tests that tree, and no head-tree
result is claimed here. No native GPU, macOS, decoder, corpus or conformance
result is claimed.

## Limits, plainly

This is a validation-tool resource and ordering change. It does not qualify a
codec, an encoder, a decoder, a pixel comparison or any interoperability claim,
and it says nothing about the retained corpus's content. The private corpus
replay was **not** run: `tests/validate_quality_state_corpus.py` and
`verify_windows_sdk_corpus.py --golden-root` were not executed, so the real
manifest sizes are not measured here and no corpus replay is claimed. The
`*_corpus_contract` CTest registrations in the gate are synthetic-fixture
contracts and are not that replay.

The accepted metadata set cannot widen: every metadata consumer that parses
`manifest.json` or `trace.tsv` already refused those artifacts above
`MAX_METADATA_BYTES`, so the only change is that a declaration between
`MAX_METADATA_BYTES` and `MAX_ARTIFACT_BYTES` now fails at the pin before any
artifact is opened instead of after a full hash. That is an argument about the
code, not evidence about the retained corpus.

The helper decides the class by exact leaf name (`manifest.json`, `trace.tsv`)
only. An index entry with any other leaf keeps the 128 MiB artifact ceiling,
including a `.json` or `.tsv` leaf and one that merely ends with `trace.tsv`.
This holds per path name, not per role: an entry whose leaf *is* `trace.tsv`
is admitted at the metadata ceiling wherever it lives, so a `packets/trace.tsv`
entry is capped at `MAX_METADATA_BYTES` here. The neighbouring tools bound
that path differently, and which one applies depends on the tree: on this
branch's own base `p6_sdk_gap_gate.py` bounds it only at its declared extent,
but on the historical combined #496+#474 tree the same tool reads the SDK trace through
its bounded snapshot at `MAX_TRACE_BYTES` (4 MiB), so that path then agrees at
4 MiB in both tools. On that combined tree the gate still hashes the same
bytes at their declared extent in its inventory hash and reads a packet whose
own path ends in `manifest.json` at up to `MAX_PACKET_BYTES`, which is the
recorded #474/#498 disagreement. No retained index is known to carry such an entry —
the `packets/trace.tsv` that `p6_sdk_gap_gate.py` reads is a small text trace
— so nothing in this tree narrows; the limit is recorded rather than fixed.
A metadata-bearing file with another name is still treated as a general
artifact; this change does not introduce a content-based classification.

The read-site ceiling remains redundant under the pin, and the mutants above
record that: only the routing control catches its removal. The inventory hash
is observed by its own control, because bypassing it changes the refusal from
`file exceeds read limit` to a declared-length mismatch.

## Next action

Independent review of this consolidated branch tip, which carries the code
and tests of the control commit
`0776bb6dea4b944185612a1d35364c4954723f01` plus the documentation only. The
combined-tree receipts are historical evidence and do not accept `#474`; #470
remains the nominated bounded replay target, and `#474` keeps its own owner.
Then a separate integration review of the owned #374 slices on one combined
tree. No merge, Ready transition, release or conformance claim is made here.
#259/#46 and external SDK, native GPU and SMPTE VC-5 qualification remain
separate; the frozen `upstream/` is untouched.
