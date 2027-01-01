# HyperCine compatibility and verification

HyperCine tests each implementation within a defined scope. A passing test for one does not certify every codec profile, operating system, GPU, decoder, or editing application. This page describes the checked-in `main` source and preserves the Phase 3A.2c CUDA benchmark scope rather than combining results from unrelated development branches.

> [!IMPORTANT]
> **Bitstream equivalence is not decoder correctness.** Phase 3A.2c demonstrates upstream-encoder equivalence for specified inputs and states. The frozen GoPro decoder has produced different pixels from identical packets. [#120](https://github.com/louis-0hrs/HyperCine/issues/120) records the quarantine decision. The Linux investigation [#159](https://github.com/louis-0hrs/HyperCine/issues/159) is closed without qualifying the reference pixels; the wavelet dependency investigation [#160](https://github.com/louis-0hrs/HyperCine/issues/160) remains open. Neither successful API return nor a shared CFHD FourCC establishes application-wide interoperability.

## New acceptance contract, unchanged measured history

The [validation contract](VALIDATION_CONTRACT.md) implements
[direction #382](https://github.com/louis-0hrs/HyperCine/issues/382).
The existing measurements below keep their original scope; they do not become
VC-5 results by renaming the project goal. No conformance, decoder, GPU or
application status is upgraded by this documentation change.

| Required direction | Acceptance target | Current qualification boundary |
| :--- | :--- | :--- |
| GoPro CFHD -> HyperCine | Correct native reconstruction for each declared supported format | [#381](https://github.com/louis-0hrs/HyperCine/issues/381); partial reference/decoder evidence is not a complete independent decoder |
| HyperCine CFHD -> GoPro / applications | Correct decoded components plus separately tested container, metadata and application behavior | FFmpeg is a separate smoke and compatibility check. The broader version/format matrix remains open in #381. |
| HyperCine VC-5 -> qualified VC-5 decoder | Applicable edition/part-specific bitstream conformance | [#303](https://github.com/louis-0hrs/HyperCine/issues/303); partial inspection is not full conformance |
| Official applicable VC-5 vectors -> HyperCine | Exact prescribed decoded-reference image equality | #303; complete inventory and qualified reference material remain required |
| HyperCine encode → HyperCine decode | Measure initial loss and subsequent drift separately | [50-generation CPU study](validation/ISSUE383_CPU_HOST_GENERATIONS_20261229.md) on 128×64 pictures across six qualities. Wider qualification remains open in [#383](https://github.com/louis-0hrs/HyperCine/issues/383). |

Legacy CFHD and standardized VC-5 are distinct wire dialects. Test GoPro support
for standard-permitted choices rather than assuming it; where syntax cannot be
shared, the planned explicit CFHD/VC-5 modes must not be disguised as a universal
stream. FilmScan/Low/Medium/High names are SDK-inspired quality settings, not by
themselves normative VC-5 conformance profiles. See the integrated
[format audit](research/vc5/PHASE_A_REFERENCE_AUDIT.md).

Existing exact-parity gates remain active. A reviewed migration must identify
replacement correctness/interoperability/quality coverage before changing them.
Missing, skipped, unstable or unqualified results cannot turn into a PASS.

## Status at a glance

| Path | Implemented scope | Evidence / boundary |
| :--- | :--- | :--- |
| **CUDA Phase 3A.2c encoder** | Windows x64 + NVIDIA CUDA; progressive BGRA8 → CFHD YUV 4:2:2, FilmScan 3, GOP 1 | Historical canonical upstream **encode-byte** equivalence at 1080p, 4K UHD and 8K UHD on an RTX 4090 Laptop. [Benchmark artifact](../benchmarks/phase3a2c_release_candidate.json). |
| **GoPro SDK CPU reference** | Frozen upstream encoder and decoder built in the reference configuration | Reference implementation, **not** a HyperCine-accelerated decoder. Multithreaded decode reproducibility remains a known investigation. |
| **SDK-free standalone CPU encoder** | Six stateful scalar qualities from Low through FilmScan 3, plus a separate fixed FS3-Q2 path | [Session admission](ENCODER_PROFILE_SESSIONS.md) and [packet tests](P6_SIX_PROFILES_46.md) have distinct geometry and sequence limits. |
| **SDK-free CUDA and Metal frontends** | Experimental BGRA8 FilmScan 3 sessions on selected geometries for [CUDA](ENCODER_CUDA_SESSIONS.md) and [Metal](ENCODER_METAL_SESSIONS.md) | [Six-quality Metal plane tests through UHD](validation/metal-logs/2026-12-30-native-planes.md) exercise an internal path. Metal sessions still reject native planes. |
| **OpenCL and Vulkan frontends** | Experimental SDK-free stages with host packet writing | [Apple OpenCL packet comparisons](validation/OPENCL_APPLE_20261229.md) use the shared writer. Vulkan [S23 diagnostic tests](../tests/test_vulkan_s23_diagnostic_privacy.py) are separate from physical A2 qualification, which requires `HYPERCINE_ENABLE_VULKAN_S23_QUALIFICATION=ON` and `HYPERCINE_S23_QUALIFIED_ENV=device=22`. |
| **HyperCine decoder facade (S1)** | In-tree `HyperCine::Decoder` target in the SDK and SDK-free builds; CFHD parser, host worker pool and backend stubs | In the CPU-only build, `test_decoder_cpu` verifies that the default device backend reports `BackendUnavailable`. No automatic CPU or GoPro SDK fallback is selected; explicitly selected backends and their scoped pixel coverage are documented separately. [Decoder architecture](ARCHITECTURE.md). |
| **Native Full CPU host decode** | Opt-in `DecodeBackend::CpuHost` with `HostYUV422P10` output; top-down Y, Cb, Cr for progressive spatial GOP1 legacy CFHD in the table-17/raw-LL profile | SDK-free `cpu_host_picture` checks active pixels against pinned captures and exercises refusal and output lifetime. The separate Windows SDK-lane `cpu_host_geometry` checks the tested same-packet geometries against the GoPro peer. This row is Full only; it makes no reduced-resolution, GPU, VC-5 or application claim. [Scope and pixel evidence](validation/CPU_HOST_PICTURE.md). |
| **Native reduced CPU host decode** | Half, Quarter and Eighth within the same coded bounds as Full | [`cpu_host_picture_reduced` and `cpu_host_encoder_packets`](validation/CPU_HOST_REDUCED.md) cover reduced reconstruction. The latter checks 36 new packets at all four scales. Skipped entropy data remains unverified. |
| **Phase 3B-0 capability baseline (S2)** | Windows SDK-lane test for legacy CFHD fixtures, parser and reference observations | `test_decode_phase3b0` is separate from the SDK-free suite. Its forward-port is test-only and does not qualify a HyperCine pixel backend. [Baseline and mainline scope](DECODE_PHASE3B0.md). |
| **Portable decode task graph** | Synthetic scheduler and dependency tests | **No production CFHD decoding** from this module; entropy, inverse wavelet and output implementation require separate integration. [Task-graph record](DECODE_TASK_GRAPH_147.md). |
| **NVIDIA Tesla M4 (SM 5.2) legacy lane** | Pinned CUDA 12.x `sm_52` build and diagnostic Phase 2 runs on a 4 GiB-class device | Clean build, strict encode-equivalence and capacity diagnostics only. Decoded-pixel acceptance and release status remain **blocked** without a qualified independent pixel oracle; [#120](https://github.com/louis-0hrs/HyperCine/issues/120) quarantined the original SDK pixel gate. 8K 3-slot × 4-stream is a measured capacity failure. [Support policy](TESLA_M4_SM52_SUPPORT_POLICY.md). |
| **Complete GPU decoder** | Pending | Encoder stages and synthetic scheduler tests do not establish device pixel output. |

## What the CUDA encoder actually supports

The **historical Phase 3A.2c benchmark** covers progressive `CFHD_PIXEL_FORMAT_BGRA` input, `CFHD_ENCODED_FORMAT_YUV_422`, `CFHD_ENCODING_QUALITY_FILMSCAN3` and `GOP = 1`. The [six-quality CUDA API tests](CUDA_QUALITY_PROFILES.md) separately cover 16 frames per quality at 1080p and one frame each at 4K and 8K.

| Input / encoded family | Frozen CPU SDK | Phase 3A.2c CUDA acceleration |
| :--- | :--- | :--- |
| BGRA8 → YUV 4:2:2, FilmScan 3 | Reference supported | **Implemented; canonical byte-equivalence measurements** at 1920×1080, 3840×2160, 7680×4320 |
| YUY2 or 2vuy → YUV 4:2:2 | Existing SDK paths | No corresponding release-candidate CUDA qualification |
| RGB / RGBA → RGB 4:4:4 or RGBA 4:4:4:4 | Existing SDK paths | No corresponding release-candidate CUDA qualification |
| RGB48 / B64A high-bit-depth inputs | Existing SDK paths | No corresponding release-candidate CUDA qualification |
| BYR2 / BYR4 Bayer formats | Existing SDK paths | No corresponding release-candidate CUDA qualification |
| FilmScan 1/2 and Low/Medium/High quality settings | SDK supports additional settings | Not qualified under the Phase 3A.2c CUDA benchmark gate |
| Interlaced and multi-frame GOP profiles | Depends on SDK format/profile | Not implemented in the Phase 3A.2c CUDA path |

These are **CUDA release-candidate** assertions, not an exhaustive inventory of prototype work. For independently measured additional families, inspect the corresponding issue, branch, tests, and platform evidence before upgrading a status.

**Precision terminology:** BGRA8 is the *source pixel layout*. The GoPro encoder prepared by `src/core/phase3a_encoder.cpp` uses **10-bit codec precision**; the CUDA pipeline can hold intermediate values in wider integer buffers. Do not interpret an internal intermediate width as proof of 12-bit *encoded* YUV output. The SDK-free FilmScan 3 evidence expressly uses `YUV422 p10`. See [Architecture](ARCHITECTURE.md) for stage boundaries.

## How compatibility is measured

**CUDA ↔ frozen GoPro encoder.** The Phase 3A.2c `ProductionEndToEnd_v2` gate aligns frame sequence and prior-bitcount/`FSratelimiter` state, verifies quantization and masked CFHD sample hashes, and uses **five-trial medians** for performance claims. Four volatile metadata fields (clip GUID, encode date/time and timecode) are masked in cross-session byte comparisons. Reference sample identity does not mean the external decoder is free of races. See [benchmark methodology](PHASE3A1_BENCHMARK_HARDENING.md) and [upstream limitations](UPSTREAM.md).

**External compatibility.** The [standalone workflow](../.github/workflows/ci-standalone.yml) requires FFmpeg smoke checks when `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`. The [CI contract](../ci/STANDALONE.md) and the pinned GoPro legacy fixture checks remain separate from independent same-packet pixel validation and native generation measurements.

**Third-party editors.** Adobe Premiere Pro, After Effects, DaVinci Resolve and Final Cut Pro require separate import and playback tests, including AVI/MOV muxing and metadata handling. Application certification remains open.

## Reference-decoder reproducibility and release gate

The original upstream `CFHD_DecodeSample` can return `CFHD_ERROR_OKAY` and expected geometry while decoded pixels differ for identical input on some CPU/thread configurations. Closed issues [#120](https://github.com/louis-0hrs/HyperCine/issues/120) and [#159](https://github.com/louis-0hrs/HyperCine/issues/159) record the Windows quarantine and bounded Linux findings, respectively. Neither supplies a qualified pixel oracle. The causal investigation continues in [#160](https://github.com/louis-0hrs/HyperCine/issues/160). A one-worker decoder configuration is **a diagnostic constraint, not a general repair or release certification**. The actual root cause is not declared solved here.

## Reference artifact qualification

Keep old source frames, encoded SDK packets, SDK state traces, decoded-pixel
captures and indexes immutable. Add a separate use/qualification ledger instead
of overwriting, renaming or bulk-regenerating them. Encoded sample integrity,
decode repeatability and independent pixel correctness are different findings.
A decoder scheduler race does not prove that every encoded sample is bad; a
stable hash does not prove that a decoded capture is correct. Known-bad captures
remain useful diagnostic fixtures, not pixel ground truth.

[#321](https://github.com/louis-0hrs/HyperCine/issues/321) retains historical
provenance limits. Its old-compiler search is withdrawn and is not a universal
product blocker. Small new SDK builds or samples must answer a named compatibility
question under #381 and must not replace historical evidence. Independently
qualify the reference build and account for shared code ancestry when comparing
decoders; two agreeing related implementations are not independent proof.

## What to read next

[Validation contract](VALIDATION_CONTRACT.md) · [Architecture and component ownership](ARCHITECTURE.md) · [SDK-free FilmScan 3 limits](MACOS_FILMSCAN3_CPU.md) · [Experimental Metal](MACOS_METAL_BACKEND.md) · [Frozen upstream](UPSTREAM.md) · [Current CUDA benchmark artifact](../benchmarks/phase3a2c_release_candidate.json) · [Contribution and test expectations](../CONTRIBUTING.md)
