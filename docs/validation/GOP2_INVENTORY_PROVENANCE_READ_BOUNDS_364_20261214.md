<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Bounded gop2 reference-inventory provenance reads (#364)

Lane: Windows x86_64 CPU/Python, 2026-12-14 scheduled `wochentags` run. Base
`main` `63004f4d5d1639350bb2104f5afc08ae381cd06d`, isolated worktree and
branch `fix/issue364-gop2-inventory-provenance-bounds-20261214`.

This continues audit #364 into the readers that the merged manifest-discovery
repair (#483, `docs/validation/GOP2_INVENTORY_READ_BOUNDS_483_20261210.md`)
left unchanged: `seal()`, `verify()`, `seal_comparison()` and
`verify_comparison()` in `tools/gop2_reference_inventory.py`. It is not a
CFHD, VC-5, original-SDK, GoPro or product qualification result, and it does
not close the `Related validator snapshot gaps` row in
`docs/SAFETY_CONTINUATION_20261112.md`, which names different files.

## What was wrong

`inventory()` already reads every manifest through one pinned, bounded
snapshot. The four provenance functions still parsed `observations.json`,
`manifest.json`, per-artifact `.json` sidecars, per-artifact `.sha256` and
`comparison_index.json` with `Path.read_text()`:

- No byte budget. A synthetic document above the discovery budget was copied
  whole and decoded before any digest, length or sidecar comparison could
  refuse it, so a grown or replaced corpus document could exhaust memory
  before the integrity rules ran.
- A fresh path resolution after admission. `under()` admitted the spelling and
  `read_text()` re-resolved it, so a document that was replaced after the
  admission check could substitute the bytes being verified.
- Hash and parse were separate opens. `digest(path)` and `read_text()` each
  opened the same document, so the bytes that were hashed and the bytes that
  were parsed could come from two different snapshots.

## What is now true

- `read_snapshot(root, relative, maximum)` opens one pinned no-follow
  `Directory` chain, refuses a leaf above `maximum` before reading, and then
  reads exactly the observed extent through that chain. Nested artifact IDs
  (`stages/<band>.i16le`) walk one admitted component at a time.
- One snapshot supplies both the recorded `byte_length`/`sha256` and the parsed
  value. `verify()` now records the manifest digest from the bytes it parsed,
  `seal_comparison()` records `comparison_report` from the report it parsed,
  and `verify_comparison()` compares the index, report and reference manifest
  against the snapshots it goes on to parse.
- `MAX_DOCUMENT_BYTES = 4 MiB` and `MAX_SHA256_BYTES = 64 KiB` are this
  tool's resource budgets, not CFHD or VC-5 format limits. Growth or
  truncation after the observation is refused (`grew beyond admitted byte
  length`, `file ended before declared byte length`) instead of being consumed
  silently.
- The decoded document keeps text-mode newline semantics: CRLF and CR are
  normalised to LF, because sidecars are written in text mode and a Windows
  checkout carries CRLF while the compared `.sha256` line is spelled with LF.
  This preserves the previous portable contract instead of making the digest
  depend on the host.
- Failure behaviour stays `ValueError` with the existing messages for the
  schema, digest, length, sidecar and mismatch rules; a missing, linked or
  non-regular document is refused as `missing or unsafe provenance document`
  rather than escaping as an `OSError` traceback. `inventory()` and the JSON
  schemas are unchanged, and `upstream/` is untouched.

## Controls

`tests/test_gop2_reference_inventory.py` adds fourteen synthetic controls; no
corpus, SDK build or codec invocation is involved. `ComparisonFixture` is the
existing comparison tree, extracted so the shape and read controls share one
fixture.

- Manifest and sidecar budgets: `test_oversized_manifest_refused_before_parsing`
  (valid JSON refused by the budget, `json.loads` never called),
  `test_actual_document_boundary_is_inclusive` (exactly 4 MiB is accepted),
  `test_oversized_artifact_sidecar_refused_before_parsing`,
  `test_oversized_artifact_sha256_refused_before_comparison`,
  `test_oversized_observations_refused_before_parsing`.
- Observation-then-read races: `test_growth_after_the_admission_check_refused_before_parsing`
  (growth after `fstat` refused, parser never reached) and
  `test_provenance_document_is_read_once_through_the_pinned_chain` (no
  path-based read, exactly one read through the pinned chain).
- Admission: `test_symlinked_provenance_document_is_rejected` (skipped on a
  host without symlink privilege), `test_nonregular_provenance_document_is_rejected`.
- Nested chains: `test_nested_artifact_sidecars_are_read_through_their_chain`
  (valid nested artifact, then an oversized nested `.sha256` refused).
- Comparison readers: `test_oversized_comparison_report_refused_before_parsing`
  (a marked report is never parsed), `test_oversized_comparison_index_refused_before_parsing`,
  `test_oversized_comparison_index_sha256_refused_before_comparison`,
  `test_oversized_comparison_sidecar_refused_before_parsing`.

## Mutation control

The fourteen controls were run against the unchanged `tools/` blob from
`main` and against the repaired tool:

| Tool blob | Result |
| --- | --- |
| `main` (`git stash` of the tool only) | **3 failures, 11 errors — RED** |
| repaired tool | **14/14 OK — GREEN** |

The complete module is 54 tests: **54 passed, one POSIX-only skip**, on this
Windows host with the repaired tool.

## Strict standalone gate

Configure and run on the same source as the commit:

```
cmake -S . -B build-strict -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
cmake --build build-strict --parallel
python -B ci/run_standalone.py --build-dir build-strict --system Windows --machine x86_64
```

| Gate | Result |
| --- | --- |
| Build | `141/141` targets, Ninja/Release, MSVC x64 |
| `ci/run_standalone.py` (serial, strict inventory) | **PASS: 184 registered, 184 passed, 0 failures/skips**, 2585.33 s |
| `gop2_reference_inventory_integrity` (inside that gate) | 54 tests, one POSIX-only skip |

The gate ran on the staged tree of this commit, with
`ctest_parallel_jobs = 1`. Its own report records
`scalar_original_stage_replay: NOT_RUN` and no Windows corpus replay; those
remain NOT_RUN here rather than PASS.

## Limitations

Synthetic fixtures only: no private corpus was read or written, no
`HYPERCINE_GOLDEN_DIR` value is published, and no original SDK, GoPro, CFHD,
VC-5, CUDA, Metal or Vulkan execution was performed. Native GPU, macOS, Linux
and hosted CI evidence remain separate and NOT_RUN here; this receipt is one
Windows x86_64 CPU/Python gate on one source tree.
