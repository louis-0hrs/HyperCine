<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Bounded gop2 reference-inventory manifest reads (#483)

Lane: Windows x86_64 CPU/Python, 2026-12-10. Base `main`
`a627ca3fef5210912a7fbc59add5f9ecbb9a27ea`, then forward-integrated
`main` `7131fb16f328c559b1d6a7cac81180604bbc4db0`.

This is a bounded reader repair for the `Related unbounded readers` audit
category in `docs/SAFETY_CONTINUATION_20261112.md`.
`tools/gop2_reference_inventory.py::inventory` was the one discovery reader in
that category whose manifests were still copied whole from a re-resolved path.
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
- The `hypercine.gop2.inventory/1` schema, extension counts, byte totals,
  ordering and `ValueError` failure behavior are unchanged. A manifest whose
  parse fails, including a nesting `RecursionError`, keeps its per-file
  `INVALID_JSON` status instead of aborting the inventory.
- Because every traversal step goes through the shared path-spelling rules, a
  reserved or ambiguous component name (for example `NUL` or a trailing dot) is
  now refused on every host instead of only being unusable on Windows. That is a
  fail-closed spelling check, not a corpus content change.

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

## Boundaries

A successful inventory remains metadata discovery with
`release_gate: BLOCKED`; it does not qualify an original-SDK oracle, a
GoPro/CFHD interoperability claim or any VC-5 conformance row. Frozen
`upstream/`, the codec packet format, private corpora, native GPU paths and
CI/release policy are unchanged.
