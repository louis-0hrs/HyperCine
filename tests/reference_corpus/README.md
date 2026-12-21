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
## Captured local bundle (2026-10-14)

The real Tier A run is indexed by `tests/reference_corpus/manifest.json`. Its 280 raw/normalized/input files are in the local ignored archive `build-corpus/reference-corpus-tier-a-20261014.zip` (86,987,753 bytes; SHA-256 `fdc9cd0e881db417e23423c8cd3f9f1e27161f2c946e40edfa2bcb8b56d58dcf`). The archive stays out of Git because it contains full raw frames. To restore and verify it, extract the ZIP so the `frames/` directory is at the restore root, copy the committed manifest there as `manifest.json`, then run the `--verify` command above. The separate `bundle.sha256` sidecar is in the local export directory.
## Verification performed

- `cmake --build build-corpus --config Release` completed on Windows/MSVC/CUDA 12.8.
- `ctest --test-dir build-corpus -C Release --output-on-failure`: **14/14 passed**.
- Tier A export: 40/40 frames wrote real files at 128x128 but normalized SDK/CUDA samples mismatch from byte 15 (1,040/1,200 bands match); that run is explicitly `mismatch`. At 1920x1080, all 16 frames and 480/480 bands match after metadata normalization.
- Tier C 120-frame run: 120/120 samples and 3,600/3,600 bands match. The exporter verified 280 Tier A files from the restored ZIP and 480 Tier C files from the local sequence folder against SHA-256 and byte length.

## Input-frame hash boundary: portable vs. Windows generator (#10 Scheibe 3, 2026-12-21)

The committed 1920x1080 `input_sha256` values are not produced by a single `GeneratePhase3AFrame(width, height, frame_index, pattern)` call. `VerifyPhase3ASequence120` and `tools/hypercine_reference_probe.cpp generate` (used by the `windows_reference_inputs` test) use two steps:

1. Pre-generate the 11 archetypes with `GeneratePhase3AFrame(width, height, p, Phase3APattern(p), ...)`: the generator's frame index is the pattern enum id `p`, not the sequence index.
2. Copy the archetype for the frame's pattern and call `StampFrameIdentityBlocks(frame, width, height, pitch, frame_index, pattern)` to write the identity blocks and the frame-unique detail band for the sequence index.

Measured on Windows x86_64, MSVC 19.44.35229.0 (x64 Release), portable header `tests/reference_frame_generator.h` SHA-256 `14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672` (the `import_provenance.json` pin):

| Input manifest | Frames | Matched `input_sha256` |
| --- | --- | --- |
| `manifest.json` (`tier-a-1080`) | 16 | **16/16** |
| `phase3a_1080p_120_manifest.json` (`sequence-1920x1080`) | 120 | **120/120** |

Per-frame result for the 16 `manifest.json` 1920x1080 frames under the documented two-step procedure:

| Frame | Pattern | Archived `input_sha256` | Result |
| --- | --- | --- | --- |
| 0 | `FlatBlack` | `760ea8d69feb7f0d9bc12a2ebcc0d4ed037deea9c85391e289021b4ce4bd74b9` | match |
| 1 | `FlatMidGray` | `72bd977203155e3f2bae4fe9849ae3531a1f63ea914d1d295b2773bb975dbc80` | match |
| 2 | `FlatWhite` | `22835c812c4fa1abb7fff5e3d8a108cfc1efebcf48e810cf99d74f06636cdf0c` | match |
| 3 | `HorizontalGradient` | `b1a98238671a4911a493c980a7f42edd65ba2c1326e6afa64e6839759071ee57` | match |
| 4 | `VerticalGradient` | `7d76bb77e5b0b9b453267c1c833d720868a93ad118748af5b810a93ef7a96030` | match |
| 5 | `LowDetailPhotographicSynthetic` | `a287368b73d7e093ed8a197bb9e784436844e3fe8bc1f431d1a316b9a5c8a799` | match |
| 6 | `DeterministicNoise` | `9bd7cc9db72c7424eea3cdb423f9582fef24c42baf089b6441197e0b9581fe53` | match |
| 7 | `HighFrequencyPattern` | `825b36833e483c8b1c31ce4cc09c9dad5c26dd68fd72a4f7739df6975e5ec889` | match |
| 8 | `DeterministicNoise` | `8593c3a17ed54702df6dca9678620744acbf4aa357757a134ee6ffa078a5634a` | match |
| 9 | `HighFrequencyPattern` | `06d0ada5b683f944fdf609806fad5aab09770bb9d59a435633d949d0d30e4132` | match |
| 10 | `DeterministicNoise` | `abf31d2bde84d87070f80bfd7945375351b2d38c6033d1378daaa8ce8ff5630d` | match |
| 11 | `HighFrequencyPattern` | `bc7d47985249a1d173a3f8d0d3232b4f5746673a1130251c36569a56a827a8e2` | match |
| 12 | `Checkerboard` | `e8a96a6baaa6d3694b04573e81427d66508b2251de1d395405f5e589a1376ba9` | match |
| 13 | `HardEdges` | `217671c82b8fcb89a3586dc8bab1fedd46798d49dffb41e082e643691c833878` | match |
| 14 | `HighDetailPhotographicSynthetic` | `f28da5114161487e25e08dbb61cd59d337194d0d931bf896ce5cc4835c93c821` | match |
| 15 | `Checkerboard` | `23625baa230e1cfacd541b35db625da798600a0d0a1f07b9fcf198087858c4c5` | match |

### Procedure and index-dependence controls (same host and header)

| Procedure | Matched 16 frames | Cause |
| --- | --- | --- |
| Archetype at index=pattern, then restamp sequence index (documented) | 16/16 | matches the exporter |
| Single-step `GeneratePhase3AFrame(W, H, frame_index, pattern)` | 5/16 (frames 0-4 only) | index equals pattern only for frames 0-4; frames 5-15 regenerate the pattern body at the sequence index |
| Archetype copied without restamping | 5/16 (frames 0-4 only) | the identity stamp is missing when `frame_index != pattern` |
| Archetype restamped with `frame_index + 16` | 0/16 | every input hash changes with the restamped index |

The slice plan's 5/16 figure is reproduced exactly by the single-step call: it is the caller procedure, not a compiler or platform difference. Linux/GCC execution of the two-step procedure was **NOT_RUN** in this measurement and is not claimed here.

Pure pattern bodies, without the identity stamp: `StampFrameIdentityBlocks` returns immediately when `width < 512`, so `GeneratePhase3AFrame(256, height, index, pattern)` exposes the unstamped body. Frames generated with index 0 and index 5 are identical only for the three flat patterns (`FlatBlack`, `FlatMidGray`, `FlatWhite`); the other eight patterns (both gradients, `Checkerboard`, `HardEdges`, `DeterministicNoise`, `HighFrequencyPattern`, `LowDetailPhotographicSynthetic`, `HighDetailPhotographicSynthetic`) differ. At 1920x1080 the stamp is applied, so all 16 frames are index-dependent. At 128x128 the width is below the `width < 512` stamp guard, so the committed 128x128 `input_sha256` values depend only on the pattern (for example frames 0 and 16 `FlatBlack`, 3 and 18 `HorizontalGradient`, and 6, 8, 10 and 32 `DeterministicNoise` share a hash) and are not per-frame identities.

Limits: only the 16 Tier A 1080p and 120 sequence 1080p `input_sha256` values were recomputed against the committed manifests; no raw corpus bytes were read, no 128x128 frame was regenerated in this measurement, and no SDK/CUDA/encoder/decoder or Linux result is claimed. The durable binding remains the `windows_reference_inputs` probe gate, which checks all 1920x1080 frames of both manifests.
