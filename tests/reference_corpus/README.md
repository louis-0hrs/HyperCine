# Windows/CUDA Reference Corpus

The exporter uses the existing Phase 3A sequence path, so GoPro's pristine `CFHD_EncodeSample` and HyperCine's CUDA encoder receive copies of the exact same deterministic BGRA frame bytes. It writes untouched input, SDK and CUDA samples, normalized sample copies, and `manifest.json` with raw/normalized SHA-256, quant/scale tables, 30 coefficient/payload hashes, and metadata mask offsets.

## Build and export (Windows, MSVC, CUDA)

```powershell
cmake -S . -B build-corpus -A x64 -DHYPERCINE_ENABLE_CUDA=ON -DHYPERCINE_BUILD_TESTS=ON
cmake --build build-corpus --config Release --target hypercine_reference_export
.\build-corpus\tests\Release\hypercine_reference_export.exe --tier-a --out-dir .\build-corpus\reference-corpus
.\build-corpus\tests\Release\hypercine_reference_export.exe --verify .\build-corpus\reference-corpus
.\build-corpus\tests\Release\hypercine_reference_export.exe --sequence 1920 1080 120 --out-dir .\build-corpus\sequence-1080 --omit-input-files
.\build-corpus\tests\Release\hypercine_reference_export.exe --verify .\build-corpus\sequence-1080
```

Tier A attempts the 11-pattern Phase 3A sequence at 128x128 (40 frames, covering the sequence's patterns) and exports 16 representative 1920x1080 frames (including noise, high-frequency, checker, edge, and photographic patterns). The 128x128 case is currently a measured mismatch and does not satisfy the SDK/CUDA equivalence gate; Canonical, Impulse, and explicit full-range color-bar fixtures are still pending. A 128x128 encode is retained, but the measured sequence did not match after metadata normalization (first differing byte 15); the run is marked `mismatch`, never as a pass. CUDA/SDK errors are recorded in the run manifest. `--verify` checks every listed file length and SHA-256 using Windows CNG.

## File and sample conventions

`input.bgra` is tightly packed top-down BGRA8 (`pitch = width * 4`). `sdk.cfhd` and `cuda.cfhd` are the untouched SDK/CUDA sample bytes. The separate `*.normalized.cfhd` files are copies where only the value bytes of explicitly parsed `TAG_CLIP_GUID`, `TAG_ENCODE_DATE`, `TAG_ENCODE_TIME`, and `TAG_TIMECODE` fields are zeroed by the existing parser; offsets and lengths are recorded per frame. Original files are never modified. Each sample records all 30 subband dimensions, quant/scale values, FNV-64 coefficient hashes, and SHA-256 payload hashes.

The encoder profile is BGRA8 to YUV 4:2:2, FilmScan 3 by default, 10-bit, intra GOP. Generate another regular SDK quality with `hypercine_reference_export --quality low|medium|high|filmscan1|filmscan2|filmscan3 --sequence 1920 1080 16 --out-dir DIR`; omitting `--quality` preserves the historical FilmScan 3 output. The manifest records the profile name and exact SDK enum value. Generator seed is fixed at `0x1337BEEF`; each frame records its pattern/index. Exact GPU, CUDA runtime/driver, source commit, compiler, byte lengths, and raw/normalized hashes are stored in the manifest.

`manifest.schema.json` defines schema version 1. The exporter does not upload data. Keep large generated corpus bundles outside Git; commit only explicitly selected small fixtures and the manifest. Historical hash-only claims in Phase 2C/3A docs are not treated as archived files. 4K/8K exports remain pending. Tier C was run at 1920x1080 for 120 frames: all 120 normalized samples and 3,600/3,600 subband coefficient/payload pairs matched. Its 480 raw/normalized CFHD files (784,605,872 bytes) and per-frame SHA-256 input index are in the ignored local `build-corpus/sequence-1080` folder; `tests/reference_corpus/phase3a_1080p_120_manifest.json` records the full run. Input BGRA files were omitted because the generator is deterministic. Recreate and verify the run with `--sequence`; `--omit-input-files` keeps the same input hashes without a second large copy of regenerable BGRA frames.
## Claim binding (issue #10 scheibe 1, 2026-12-23)

Every numeric claim above is bound to a committed metadata field or explicitly marked `PENDING` when the raw corpus bytes are not in Git. Run:

```sh
python3 -B tools/verify_reference_corpus_claims.py --root .
```

The runner-free, standard-library check prints the current SHA-256 next to each committed metadata file and exits 1 on any divergence. It binds:

- `manifest.json` and `phase3a_1080p_120_manifest.json` to their pins in `import_provenance.json` (`REPRODUCED`; a byte flip breaks the pin).
- `tests/reference_frame_generator.h` to its `portable_generator` pin (`REPRODUCED`).
- `manifest.schema.json` to its current committed schema-version-1 bytes; the `import_provenance.json` schema pin records the earlier import and is not re-checked because the schema evolved for the quality exporter (`PR #27`).
- The Tier A and Tier C frame, artifact, byte-total and band-match counts above to the committed `runs`, `frames`, `artifacts` and `bands` records (`REPRODUCED` metadata).
- The Tier A archive length/hash and the "verified Tier A + Tier C files" statements to `manifest.json` / `phase3a_1080p_120_manifest.json`; the archive and raw files are absent from Git, so their bytes remain `PENDING` until a readable archive is supplied (`--archive` verifies the Tier A archive).
- The corpus directory boundary: `tests/reference_corpus/` must contain exactly the five metadata files; an unexpected unindexed file or a missing file exits 1.

Manifest-controlled routes (`portable_generator`, `archive_path` and `import_provenance.json` file rows) must be relative routes confined to the root; absolute, parent, symlink or junction escapes are rejected. The JSON report and failure messages stay root-relative (no host path), a schema version must be an exact integer, absent band hashes are not matches, and archive bytes are hashed by streaming.

No private corpus root, Windows/CUDA export, codec, pixel or hardware qualification is claimed by this metadata gate.

## Captured local bundle (2026-10-14)

The real Tier A run is indexed by `tests/reference_corpus/manifest.json`. Its 280 raw/normalized/input files are in the local ignored archive `build-corpus/reference-corpus-tier-a-20261014.zip` (86,987,753 bytes; SHA-256 `fdc9cd0e881db417e23423c8cd3f9f1e27161f2c946e40edfa2bcb8b56d58dcf`). The archive stays out of Git because it contains full raw frames. To restore and verify it, extract the ZIP so the `frames/` directory is at the restore root, copy the committed manifest there as `manifest.json`, then run the `--verify` command above. The separate `bundle.sha256` sidecar is in the local export directory.
## Verification performed

- `cmake --build build-corpus --config Release` completed on Windows/MSVC/CUDA 12.8.
- `ctest --test-dir build-corpus -C Release --output-on-failure`: **14/14 passed**.
- Tier A export: 40/40 frames wrote real files at 128x128 but normalized SDK/CUDA samples mismatch from byte 15 (1,040/1,200 bands match); that run is explicitly `mismatch`. At 1920x1080, all 16 frames and 480/480 bands match after metadata normalization.
- Tier C 120-frame run: 120/120 samples and 3,600/3,600 bands match. The exporter verified 280 Tier A files from the restored ZIP and 480 Tier C files from the local sequence folder against SHA-256 and byte length.
