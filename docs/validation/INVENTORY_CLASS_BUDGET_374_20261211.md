# Issue 374: indexed artifacts are admitted at their class's consumer ceiling

**TOOL-SAFETY RECEIPT ONLY** — not a codec, encoder, GoPro-SDK, SMPTE VC-5 or
conformance result. It records one bounded-budget change in a validation tool and
the controls that were actually executed on this host. No packet, table, pixel,
corpus content or workflow changed.

## Exact identities

| Item | Value |
| --- | --- |
| Source base | `275957cfc5bbd2c0037dbb1c0cb8fed88c1630f3` (`main`) |
| Code head | `df86183ea8121097c51b6827cbb99e0727608fc1` |
| Commit / tree | `df86183ea8121097c51b6827cbb99e0727608fc1` / `ce78bbccacf1099421a04e29370ce890b425e839` |
| `tools/verify_windows_sdk_corpus.py` (`git show HEAD:`) | `72805fcba2a0525b4a5171b4593335838d7b6944` |
| `tests/test_windows_sdk_snapshots.py` (`git show HEAD:`) | `4112852396651e529ee43514efe06ecca280ae14` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS, `git status --porcelain upstream/` empty) |

This clone has `core.autocrlf=true`, so both worktrees are CRLF and hash raw as
`63e29fa62083b285372545ac5f796433dafc98ebfe941137c51297d3b05ff829` (tool) and
`70a0d343266b00560ee84679d19bb592c75d0e0a43f589b32bc03d79b4298ab2` (test
module). `git hash-object` applies the clean filter and returns the committed LF
blobs above, and Python's universal newlines make worktree and blob identical
program text. The hashes in the table are read back from the commit.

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
depth; because the pin already refused a larger declaration, a mutant that
bypasses only one of those two sites changes no result, which is stated as a
limitation below rather than claimed as independent coverage.

Packets and inputs keep the 128 MiB ceiling; their accepted set is unchanged.
No public helper name or signature changed. `file_sha()` and the callers in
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
| larger caller budget | `read_verified()` with `MAX_ARTIFACT_BYTES` still refuses a metadata declaration above its ceiling and accepts the same bytes at it | PASS |
| routing | the tool's source contains exactly four `class_budget(` occurrences: the definition and the pin, the inventory hash and the read | PASS |

The routing row is the only source-shape control; it exists because the hash and
read sites are behaviourally redundant under the pin, so their routing is
otherwise unpinned. Six controls ran and passed in normal Python and in `-O`;
the module's six POSIX-gated arms were skipped on this host and are not PASS.

Focused suites at this tree:

- `tests.test_windows_sdk_snapshots` **31 tests, 25 PASS, 6 skipped**, normal and
  `-O`.
- `tests.test_windows_sdk_snapshots.InventoryClassBudget` **6/6 PASS**, normal
  and `-O`.
- `tests.test_windows_sdk_snapshots`, `test_windows_sdk_corpus`,
  `test_sdk_gap_corpus_snapshot`, `test_p6_sdk_gap_gate` and
  `test_p6_windows_sdk_gate` together: **95 tests, 89 PASS, 6 skipped**, normal
  and `-O`.
- `tests.test_p6_writer_parity` + `tests.test_p6_writer_trace`: **63 PASS, 1
  pre-existing skip**.

## Mutation controls

All mutations were applied in a disposable copy of `tools/` and `tests/` outside
the repository, and the same module was run there. The unmutated copy was green.

| Mutant | Intended result | Observed |
| --- | --- | --- |
| the pin keeps the caller's budget (`maximum = maximum`) | the two refusal controls RED; the routing control sees one `class_budget(` fewer | RED: manifest and trace refusal, plus routing |
| `class_budget` ignores the class ceiling (`return maximum`) | the refusal controls and the larger-budget control RED | RED: both refusals and the larger-budget control |
| the pin rejects the ceiling itself (`<` instead of `<=`) | the at-ceiling and class-specific controls RED | RED: at-ceiling, class-specific and larger-budget controls |
| the read site bypasses the helper | the routing control RED, nothing else | RED: routing only |
| the inventory hash bypasses the helper | the routing control RED, nothing else | RED: routing only |
| the pin site bypasses the helper | the routing control and both refusals RED | RED: routing and both refusals |

The restored copy was green in normal and `-O` Python.

## Test gate

Strict SDK-free Release configure in a dedicated build directory:
`HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_UPSTREAM=OFF`, CUDA, Vulkan
and Metal off, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, benchmarks off. It
registers **181** tests, the same number as current `main`; this change adds no
registration and renames none.

One serial run, `-j1`, no reruns and no exclusions: **181/181 PASS, 0 failed,
0 skipped**, 1900.36 s, exit 0. `windows_sdk_snapshot_contract` passed in 2.69 s
and `windows_sdk_snapshot_optimized` in 2.38 s inside the unchanged
`TIMEOUT 120`; `windows_sdk_corpus_contract` passed in 1.32 s,
`sdk_gap_corpus_snapshot_contract` in 2.26 s and its optimized variant in
2.31 s. These `*_corpus_contract` registrations are synthetic-fixture
contracts, not a replay of the private corpus.

## Hosted execution

NOT_RUN at the time of writing; no hosted result is claimed here. Hosted CI is
expected only after the push, and its outcome is not part of this receipt.

## Limits, plainly

This is a validation-tool resource and ordering change. It does not qualify a
codec, an encoder, a decoder, a pixel comparison or any interoperability claim,
and it says nothing about the retained corpus's content. The private corpus
replay was **not** run: `tests/validate_quality_state_corpus.py` and
`verify_windows_sdk_corpus.py --golden-root` were not executed, so the real
manifest sizes are not measured here and no corpus replay is claimed. The
`*_corpus_contract` CTest registrations in the gate are synthetic-fixture
contracts and are not that replay.

The accepted metadata set cannot widen: every consumer already refused metadata
above `MAX_METADATA_BYTES`, so the only change is that a declaration between
`MAX_METADATA_BYTES` and `MAX_ARTIFACT_BYTES` now fails at the pin before any
artifact is opened instead of after a full hash. That is an argument about the
code, not evidence about the retained corpus.

The helper decides the class by leaf name only (`manifest.json`, `trace.tsv`).
A metadata-bearing file with another name is treated as a general artifact, as
before; this change does not introduce a content-based classification. The
inventory hash and the read-site ceiling are redundant under the pin, and the
mutants above record that: only the routing control and the pin's refusal arms
catch their removal.

## Next action

Independent review of this branch at its exact head, then the integration review
of the owned #374 slices on one combined tree. No merge, Ready transition,
release or conformance claim is made here. #259/#46 and external SDK, native GPU
and SMPTE VC-5 qualification remain separate; the frozen `upstream/` is untouched.
