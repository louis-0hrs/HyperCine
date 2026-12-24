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
   both representations agree. The contract executes no ASIC, makes no timing,
   quality, conformance or SDK claim, and cannot catch a symbol name computed at
   runtime; a match is a fail-closed review trigger. Frozen `upstream/` is
   exempt because it is the immutable reference SDK and is never scanned.

## Machine-readable block

The two blocks below are read by `tests/test_media_asic_boundary.py` and must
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

## Relation to the other slices

Slices S1–S2.5 bind the capability matrix to the CPU admission and selection
path. S6 is independent of the real-backend slice (S5) and adds no backend
code, no CUDA/Metal/Vulkan change, no kernel and no encoder path. Its evidence
is the contract test plus the existing compatibility and benchmark artifact
gates, not an ASIC run.
