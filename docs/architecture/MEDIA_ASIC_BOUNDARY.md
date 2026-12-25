<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Fixed-function video-ASIC boundary — issue #34, slice S6

Status: **current implementation boundary**, 2026-12-23. Slice S6 of the
[issue #34](https://github.com/louis-0hrs/HyperCine/issues/34) slice plan. The
machine-readable record is `tests/compatibility/asic-boundary.json`; the
executable contract is the `media_asic_boundary_contract` and
`media_asic_boundary_contract_optimized` CTests
(`tests/test_media_asic_boundary.py`). This page states a negative boundary —
what the CFHD sample path does not call. It is not a capability claim for any
ASIC and not a product qualification.

## Two planes

**Programmable compute** is where HyperCine kernels live or may live: CPU
scalar/SIMD (`src/cpu/`), CUDA compute (`src/cuda/`), Metal compute
(`src/metal/`) and Vulkan compute (`src/vulkan/`). Whether a particular path is
admitted is decided by the capability contract in
`docs/architecture/BACKEND_CAPABILITY_MATRIX.md`, not by this page.

**Fixed-function video ASICs** are dedicated encode blocks that emit their own
H.264, HEVC or AV1 bitstreams: NVENC (NVIDIA), VCN/AMF (AMD), oneVPL/Quick Sync
(Intel) and VideoToolbox (Apple). They do not implement the CineForm wavelet
transform or its entropy coder and cannot emit a CFHD packet. They are not a
CFHD session backend.

Current tree anchors:

- `SessionBackend` in `src/core/encoder_session_config.h` enumerates only
  `CpuScalar`, `CpuSimd`, `Metal`, `Cuda` and `Vulkan`. There is no ASIC backend
  value and no selection path to one.
- The HyperCine CFHD sample path is the standalone FilmScan3 encoder: frontend,
  wavelet, quantization, entropy and the CineForm writer. Its packet bytes come
  only from that writer path; the frozen `upstream/` reference SDK is exempt
  from the scan and is never modified by this slice.
- `tests/compatibility/matrix.json` records CFHD decoder interoperability
  verdicts. It has no ASIC row and cannot gain one through this slice.

## Boundary rules

1. **No ASIC factory on the CFHD sample path.** No file under `src/`,
   `include/`, `tools/` or `benchmarks/` may reference an identifier declared
   below. The contract scans those roots and fails closed on a match. The
   contract test additionally pins a minimum mandatory identifier inventory per
   family in test code, independent of the two editable representations below.
   The scan is not narrowed by file type or directory: production and compiled
   inputs, executable benchmark and tool sources, and build wiring beneath the
   four roots are all protected. The single allowance is an exact-text list of
   harmless documentation and renderer mentions (the `asic-prose` block and
   `documentation_mentions` in the record): each row names one path, one
   declared family and identifier, and the exact case-sensitive string. Only
   that exact string in that exact file is masked, and only for the identifier
   it contains; the row must still be present in the file (a stale mention
   fails closed), may not contain another declared identifier, and must sit
   under a scanned root. Any other occurrence — including a new mention in an
   allowlisted file, or an ASIC API use in a benchmark, tool or Python source —
   is still a finding.
2. **No CFHD routing.** CFHD wavelet and entropy coefficients are never handed
   to NVENC, VCN/AMF, oneVPL/Quick Sync or VideoToolbox. Their bitstream formats
   are different products, not a substitute for CFHD.
3. **ASICs stay a separate optional adapter surface.** Any future ASIC use is
   outside the CFHD codec: its own capability probe, its own explicit opt-in and
   its own acceptance matrix. It must not become a silent fallback or enter a
   CFHD session.
4. **No cross-vendor bitstream identity claim.** Fixed-function encoders differ
   across vendors, drivers and sessions. No claim is made that two ASIC outputs
   are bit-identical, or that an ASIC output matches a CFHD packet. Decoder
   verdicts in `tests/compatibility/matrix.json` remain CFHD interoperability
   evidence only.
5. **What the contract proves and does not prove.** The repository scan is a
   bounded static read of exactly the Git-tracked files under the four roots
   (`git ls-files -z -- src include tools benchmarks`), scanned as raw bytes
   with no extension or text filter, so a tracked compiled or binary input is
   scanned too; untracked working-tree files are outside this policy. Synthetic
   fixtures use the same raw-byte scan over every regular file under explicitly
   required fixture roots. Both modes fail closed: an absent scanned root, a
   scanned root that is not a directory, or any symbolic link at a scanned root
   or beneath one raises instead of being skipped. The doc and record must both
   carry every mandatory identifier pinned in
   `tests/test_media_asic_boundary.py`; additive identifiers are allowed when
   both representations agree. The exact-text mention allowance is bound to the
   tracked file that carries it: the repository scan fails closed when a listed
   path is not a scanned tracked file, and both modes fail when a listed string
   is missing from its file. The existing evidence wording of the public
   benchmark tables and the leaderboard renderer is preserved as-is; the scan
   was not satisfied by rewriting it. The contract executes no ASIC, makes no
   timing, quality, conformance or SDK claim, and cannot catch a symbol name
   computed at runtime; a match is a fail-closed review trigger. Frozen
   `upstream/` is exempt because it is the immutable reference SDK and is never
   scanned.

## Machine-readable block

The three blocks below are read by `tests/test_media_asic_boundary.py` and must
equal `tests/compatibility/asic-boundary.json`; editing one side alone fails the
contract, and removing a mandatory identifier from both sides fails the
independent inventory pin in the contract test. The `asic-boundary` columns are
`family vendor adapter comma-separated-identifiers`.

```asic-boundary
# family vendor adapter identifiers
nvenc NVIDIA NVENC NV_ENC_,NVENCAPI,nvEncodeAPI,h264_nvenc,hevc_nvenc,av1_nvenc
amf AMD VCN/AMF AMFCreateComponent,AMFContext,amfrt_factory,AMF_SURFACE,h264_amf,hevc_amf,av1_amf
vpl Intel oneVPL/QuickSync MFXCreateSession,MFXVideoENCODE,mfxSession,mfxFrameSurface1,mfxLoader,h264_qsv,hevc_qsv,av1_qsv
videotoolbox Apple VideoToolbox VideoToolbox,VTCompressionSession,VTDecompressionSession,VTSessionCreate,VTRegisterProfessionalVideoWorkflowVideoEncoders
```

The `asic-scope` lines are `scanned_root <dir>`, `frozen_root <dir>` and
`verdict <key> <value>`.

```asic-scope
# scanned roots, frozen exemption roots and verdicts
scanned_root src
scanned_root include
scanned_root tools
scanned_root benchmarks
frozen_root upstream
verdict cfhd_wavelet_entropy_path programmable-compute-only
verdict fixed_function_asic_cfhd_routing prohibited
verdict cross_vendor_asic_bitstream_identity not-claimed
```

```asic-prose
# path family identifier exact harmless text
benchmarks/public/README.md videotoolbox VideoToolbox VideoToolbox ProRes encode and decode
benchmarks/public/README.md videotoolbox VideoToolbox Apple M2 Pro CPU / VideoToolbox
benchmarks/public/RESEARCH.md videotoolbox VideoToolbox VideoToolbox ProRes hardware encode
benchmarks/public/RESEARCH.md videotoolbox VideoToolbox native VideoToolbox which uses four
benchmarks/public/generate_leaderboard.py videotoolbox VideoToolbox VT denotes VideoToolbox hardware. CLI includes file I/O and verification.
benchmarks/public/m2-speed.md videotoolbox VideoToolbox VT denotes VideoToolbox hardware. CLI includes file I/O and verification.
```

The `asic-prose` rows are `path family identifier exact harmless text` and spell
out every exact documentation or renderer mention that the scan masks. The text
is case-sensitive, must still be present in the named file, must contain its
listed identifier and no other declared identifier, and masks only that
identifier in that file. All other scanned files and all other occurrences stay
subject to the guard. The scanner pins these six path, family, identifier and
text combinations independently of the two editable inventories. Each snippet
must occur exactly once. A repeated renderer label or a paired expansion of
the document and record fails the contract.

## Relation to the other slices

Slices S1–S2.5 bind the capability matrix to the CPU admission and selection
path. S6 is independent of the real-backend slice (S5) and adds no backend
code, no CUDA/Metal/Vulkan change, no kernel and no encoder path. Its evidence
is the contract test plus the existing compatibility and benchmark artifact
gates, not an ASIC run.
