# Issue #34 S3 — CPU-only bit-exactness oracle gate

Date: 2026-12-29. Lane: Windows x86_64 CPU/Python (scheduled `wochentags`
run). Scope: only **S3** from the 2026-12-13 slice plan on
[issue #34](https://github.com/louis-0hrs/HyperCine/issues/34)
([comment 7679452842](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-7679452842)):
one CPU-only, SDK/CUDA-free gate over the committed bit-exactness evidence.
This document records the gate, its negative controls and the measured
receipt; it adds no codec rule, GPU result or conformance claim.

## What the gate binds

`tests/test_bitexact_oracle_gate.py` is the gate. It reads only committed
files and the built probe executable; no private corpus root
(`HYPERCINE_GOLDEN_DIR`), no GPU and no original SDK are required.

1. **30-band FNV-64 through `FilmScan3FullCoefficientHashesEqual`.** The probe
   encodes the deterministic Phase 3A inputs with the SDK-free CPU
   `FilmScan3Encoder` and reports, per frame, its 30 FNV-64 words and whether
   `FilmScan3FullCoefficientHashesEqual(frame, frame)` declared `Full`. The
   gate requires `status=full`, `full=1`, 30 words, the exact 30 values
   recorded by the manifest (both `sdk_coeff_fnv64` and `cuda_coeff_fnv64`
   must agree there) and every word nonzero. `Absent`, `DiagnosticOff`, an
   unknown status and two equal zero arrays are not a pass; the probe
   `--self-test` exercises each of those refusal cases through the real
   predicate and a live pair of independent sessions.
2. **Fully normalized CFHD SHA-256.** The probe normalizes its own packet by
   repeating `MaskCfhdVolatileMetadata` byte for byte (zero the aligned value
   bytes of `TAG_CLIP_GUID`, `TAG_ENCODE_DATE`, `TAG_ENCODE_TIME` and
   `TAG_TIMECODE` in a copy), prints the SHA-256 and the four mask ranges, and
   the gate requires both to equal what the manifest recorded for the SDK and
   CUDA packets. The generated input SHA-256 and the sample byte length are
   compared as well, so the regenerated inputs are the corpus inputs.
3. **Tier A 16f and Tier C 120f.** Every 1920x1080 frame of
   `tests/reference_corpus/manifest.json` (16) and
   `tests/reference_corpus/phase3a_1080p_120_manifest.json` (120) is compared.
   The recorded 128x128 run in the Tier A manifest is classified `mismatch`:
   its 40 frames must be `normalized_equal: false` with a recorded unmasked
   difference and are never counted as a pass. A frame outside the complete
   run that claims `normalized_equal: true` fails the gate.
4. **Six-profile corpus evidence.** The gate cross-checks the six profiles in
   `docs/validation/cuda_quality_matrix_2026-10-15.json` against the
   `docs/validation/windows-qualification-20261026/shared-quality-integrity.json`
   corpora (1080p-16f, 4K-1f and 8K-1f pins for every profile, plus the
   filmscan2/filmscan3 120-frame pins) and runs the probe over the 16-frame
   1080p sequence for all six profiles. Every profile must be `Full`, the six
   normalized packet SHA-256 values must be pairwise distinct on every frame,
   and the filmscan3 rows must equal the Tier A expectations. On the committed
   frames the filmscan2/filmscan3 30-band FNV-64 sets coincide while their
   normalized packet SHA-256 differs, which is why the gate binds both halves.

## Files

- `tests/test_bitexact_oracle_probe.cpp` (new): CPU-only probe executable
  linked against `hypercine_standalone`. Modes: `--self-test`,
  `--sequence WIDTH HEIGHT FRAMES QUALITY`, `--profiles WIDTH HEIGHT FRAMES`.
  It regenerates the inputs the way the committed corpus exporter did (the 11
  pre-generated archetypes, then per-frame identity stamping).
- `tests/test_bitexact_oracle_gate.py` (new): the gate and its manifest
  validators, comparator and mutation controls.
- `CMakeLists.txt`: standalone probe target plus `bitexact_oracle_gate` and
  `bitexact_oracle_gate_optimized` registrations (labels
  `bit-exact;reference-oracle;validation`, `TIMEOUT 300`).
- `ci/run_standalone.py` and `ci/test_standalone_gate.py`: both gate names are
  in the mandatory `REQUIRED` inventory and `REQUIRED_COMMAND_SPECS`, with
  guard tests that fail when a registration, the `--probe` binding, the labels
  or the timeout drifts.

No production source, public header, workflow or frozen `upstream/` file is
changed. This check compares the CPU writer with recorded corpus evidence.
GPU, SDK, pixel-correctness and VC-5 conformance need separate qualification.

## Integration controls added on 2026-12-30

The probe uses default CPU dispatch, which can select NEON on ARM. Both
sequence modes validate geometry before pitch calculations or allocation,
accept 1 to 120 frames and use aligned input buffers. The self-test now checks
the reverse DiagnosticOff/Full pair as well (49 checks). The Python suite
includes invalid arguments, malformed packets, inconsistent runs, reused
manifest digests and substitutions in each of the six input sequences.

The gate compares every 1080p profile with the Tier A input digest, pattern
and metadata mask locations for each frame. It checks full coefficient and
normalized packet equality against the recorded outputs for FilmScan 3 only.
For the other five qualities it checks input identity, valid Full results and
distinct normalized packets. The 20 recorded corpus digests must agree across
the two reports and be distinct. This consistency check cannot authenticate
coordinated replacements of both reports. Private replay remains separate.

## Historical Windows measurement on 2026-12-29

Windows x86_64, MSVC Release, SDK-free standalone build (CUDA/Metal/Vulkan
OFF), CPython 3.12.10, isolated worktree and build directory outside the
repository.

- `bitexact_oracle_gate` CTest: 1/1 pass, 69.35 s.
- `bitexact_oracle_gate_optimized` CTest: 1/1 pass, 70.35 s.
- The gate runs 9 tests; the probe `--self-test` reports 48 checks; duration
  of the gate script itself was 67.4 s in normal mode.
- `ci/test_standalone_gate.py` self-tests: 156/156 in normal and `-O` mode.
- RED/GREEN controls on the real sources:
  - Removing the `Full` requirement from `FilmScan3FullCoefficientHashesEqual`
    and rebuilding the probe makes `--self-test` exit 1 with four named
    failures ("two zero arrays fail", "Absent with equal words fails",
    "Full vs Absent with equal words fails", "unknown status fails"); restoring
    the header returns `selftest checks=48 status=PASS`.
  - Changing the FNV prime in `src/core/filmscan3_encoder.cpp` and rebuilding
    makes the gate fail on Tier A frame 0 with `30-band FNV-64 mismatch`
    (all 16 Tier A frames differ); restoring the source and rebuilding returns
    the self-test to PASS.
  - The gate's own unittest suite mutates the manifests, the probe rows and
    the six-profile pins (zeroed FNV word, one-sided FNV, dropped band,
    `normalized_equal: false`, absent/diagnostic_off status, truncated and
    duplicated rows, one changed mask range, changed pins) and requires a
    `ValueError` for each.

## Strict standalone gate and hosted receipt

- Tested code commit: `78ac7480851b52b567cecc902f0f64e44948d94f`, tree
  `7de9bb9feb72a5ab285349afa34c81b1a0d36e4d`; base `main`
  `9714ea8d2947422561dd3d2769c112b2f2b282ed`. Working tree clean, frozen
  `upstream/` unchanged.
- Local strict standalone gate (`ci/run_standalone.py`, Windows x86_64,
  `ctest_parallel_jobs` 1): **PASS, 258 registered / 258 passed, 0 failed,
  0 skipped, exit 0, Total Test time 3340.21 s**; `scalar_original_stage_replay`
  NOT_RUN; `windows_binaries` NOT REQUIRED. New gate registrations:
  `bitexact_oracle_gate` passed in 68.06 s and `bitexact_oracle_gate_optimized`
  in 69.61 s (both labels `bit-exact;reference-oracle;validation`, TIMEOUT 300).
- The S3-listed oracle gates passed in the same run: `reference_decode_contract`
  4.51 s, `dialect_capability_proof` 0.23 s,
  `test_rca160_all_channel_contract` 103.49 s, `test_rca160_ledger_audit`
  9.96 s, `filmscan3_api` 20.62 s, `gop2_original_stage_contract` 3.41 s,
  `gop2_reference_inventory_integrity` 103.17 s.
- Hosted checks on the same head: 15 pass, 1 expected push-privacy skip, 0
  fail; the standalone workflow tested tree `7de9bb9f` (identical to the head
  tree, parent `9714ea8d`). This receipt is a docs-only follow-up commit.

## Scope of the historical result

The recorded Windows result covers the code commit above. The additional
integration controls need their own run. Other #34 slices remain separate.
