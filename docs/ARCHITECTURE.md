# HyperCine Architecture

HyperCine has an SDK-backed CUDA encoder, a separate SDK-free encoder with experimental GPU frontends, and an opt-in CPU decoder for a subset of legacy CFHD. The GoPro SDK stays frozen for scoped compatibility checks.

This document distinguishes the general CineForm algorithm from features actually implemented and validated in HyperCine. For tested formats and host limitations, read [Compatibility](COMPATIBILITY.md).

## Target architecture: shared core, explicit wire dialects

[Direction #382](https://github.com/louis-0hrs/HyperCine/issues/382) and the
[validation contract](VALIDATION_CONTRACT.md) supersede a universal GoPro
encoder-byte-identity objective. The architecture must support standard-correct
VC-5 encoding and decoding while preserving bidirectional legacy CFHD
interoperability. This section defines a target, **not new runtime capabilities**.

The session/capability work in [#259](https://github.com/louis-0hrs/HyperCine/issues/259)
must distinguish wire dialect, standard edition/parts, media representation,
interoperability target, backend/resource admission and qualification status.
A supported geometry or available GPU is not proof of a supported bitstream mode.
No silent dialect fallback or immediate unreviewed public ABI change is implied.

Share transforms, quantization, scheduling and resources where the semantic
contract agrees. Use explicit serializers/parsers where legacy CFHD and VC-5
framing, fields or representation differ; do not create per-resolution or
per-GPU codec forks. Prefer standard-permitted encodings that retain measured
GoPro/other-decoder interoperability, without restricting full VC-5 coverage to
an older decoder's feature set. Container wrapping and active-metadata rendering
remain separate from elementary-bitstream and native-component correctness.

The existing [Phase A audit](research/vc5/PHASE_A_REFERENCE_AUDIT.md) records
framing and PrescaleShift interpretation findings. Resolve the affected
normative/reference disagreement before qualifying those rows; choosing whichever
interpretation makes one sample pass is not an acceptance procedure.

## Implementation status and ownership

| Component | Current boundary | Evidence |
| :--- | :--- | :--- |
| Phase 3A.2c CUDA encoder | Windows / NVIDIA; BGRA8 → CFHD YUV422 FilmScan 3, GOP 1 | [Canonical reference record](../benchmarks/phase3a2c_release_candidate.json) |
| Frozen GoPro SDK | CPU encode/decode reference with known decoder reproducibility concerns | [Upstream policy and investigation](UPSTREAM.md) |
| SDK-free CPU encoder | Six stateful scalar qualities and a separate fixed FS3-Q2 path | [Session policy](ENCODER_PROFILE_SESSIONS.md) · [Packet tests](P6_SIX_PROFILES_46.md) |
| Experimental SDK-free GPU frontends | CUDA and Metal sessions admit BGRA8 FilmScan 3 on selected geometries. OpenCL and Vulkan have separate stage tests. | [Backend scope](COMPATIBILITY.md) · [Metal native-plane audit](validation/metal-logs/2026-12-30-native-planes.md) |
| Native CPU decoder | Explicit `CpuHost` output at four scales | [Full](validation/CPU_HOST_PICTURE.md) · [Half, Quarter and Eighth](validation/CPU_HOST_REDUCED.md) |
| Portable decode scheduling | Synthetic dependency graph; **not yet a CFHD decoder** | [Task graph](DECODE_TASK_GRAPH_147.md) |
| Complete GPU decode | No qualified device picture path | [Compatibility](COMPATIBILITY.md) |

**Key distinction:** The encoder's bitstream-equivalence benchmark and a decoder's pixel/release-safety gate answer different questions. An identical compressed sample can still trigger a reference-decoder failure; see [#120](https://github.com/louis-0hrs/HyperCine/issues/120).

## 1. CineForm algorithm (conceptual)

CineForm is an intra-frame wavelet codec used for intermediates and high-fidelity media workflows. The following diagrams explain the **format's general algorithm**, not a claim that each listed stage or input format is accelerated on every backend.

---

### General encoding pipeline

```
  [Input Video Frame] (RGBA, BGRA, YUY2, RGB48, Bayer RAW)
           │
           ▼
  ┌─────────────────────────┐
  │ Color Space Conversion  │  Convert to internal working format
  │ (RGB -> YUV, Pedestal)  │  (YUV 4:2:2, YUV 4:4:4, or Bayer subbands)
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ Multi-Level Wavelet     │  Hierarchical 2-6 Biorthogonal Wavelet Transform
  │ Decomposition           │  Separable Horizontal & Vertical filtering
  │ (Spatial Subbands)      │  Yields LL, LH, HL, HH bands across 2-4 levels
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ Dead-Zone Uniform       │  Scalar quantization per subband
  │ Quantization            │  Scaling factors determined by quality level & bitrate
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ Run-Length & VLC        │  Finite State Machine (FSM) / Huffman variable-length
  │ Entropy Coding          │  entropy coding of zero runs and quantized coefficients
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ Bitstream Container &   │  Explicit dialect-specific framing,
  │ Metadata Packaging      │  subband indices, slice headers, color tags
  └─────────────┬───────────┘
                │
                ▼
  [Output CineForm Bitstream]
```

### General decoding pipeline (not an implemented GPU decoder)

```
  [Input CineForm Bitstream]
           │
           ▼
  ┌─────────────────────────┐
  │ Bitstream Unpacking &   │  Parse container chunks, extract metadata,
  │ Header Parsing          │  locate subband slice bitstreams
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ VLC Entropy Decoding    │  Variable-length decoding to reconstruct
  │ & Run-Length Expansion  │  quantized coefficient matrices
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ Inverse Quantization    │  Subband coefficient de-quantization
  │ (Dequant)               │  with center-deadband reconstruction
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ Multi-Level Inverse     │  Hierarchical 2-6 Biorthogonal Wavelet Synthesis
  │ Wavelet Reconstruction  │  Separable Vertical & Horizontal synthesis
  │ (Spatial Synthesis)     │  Reconstructs lowpass planes from subbands
  └─────────────┬───────────┘
                │
                ▼
  ┌─────────────────────────┐
  │ Color Space Conversion  │  Convert from internal YUV/Bayer to target display
  │ (YUV -> RGB, Gamma)     │  format (BGRA, RGBA, YUY2, RGB48)
  └─────────────┬───────────┘
                │
                ▼
  [Output Decoded Frame]
```

---

## 2. Mathematical background: the 2-6 biorthogonal wavelet

CineForm uses a **2-6 biorthogonal wavelet** with integer filtering and specific edge handling. The simplified expressions below are an orientation aid, not a normative implementation. Rounding, saturation, prescale and boundary behavior must follow the selected dialect's verified contract. Use the applicable normative requirements and independently qualified vectors; SDK agreement alone does not establish correctness.

### Forward Decomposition Filter Coefficients
For an input sequence $x[n]$:
1. **Lowpass Filter (2-tap averaging):**
   $$L[n] = \left\lfloor \frac{x[2n] + x[2n+1]}{2} \right\rfloor$$
2. **Highpass Filter (6-tap analysis):**
   $$H[n] = x[2n+1] - x[2n] + \left\lfloor \frac{-x[2n-2] - x[2n-1] + x[2n+2] + x[2n+3] + 8}{16} \right\rfloor$$
   In the upstream implementation (`spatial.c`, `H26Wavelet`), this is structured symmetrically with coefficients $[-1, 9, 9, -1]$ over difference taps.

### Inverse Synthesis Filter Coefficients
To reconstruct $x[2n]$ and $x[2n+1]$ from lowpass $L$ and highpass $H$:
1. The lowpass signal provides the coarse average.
2. The highpass signal provides detail adjustments filtered across neighboring taps.
3. Exact integer recovery must be demonstrated for any claimed lossless mode. Lossy reconstruction and repeated encode/decode drift require measurement; this overview makes no minimum-error or lossless-recompression guarantee.

### Separable 2D Transform
The 2D transform is strictly separable:
1. Horizontal pass: Every row is filtered into $L$ (left half) and $H$ (right half).
2. Vertical pass: Every column of the intermediate result is filtered into $LL$ (top-left), $HL$ (bottom-left), $LH$ (top-right), and $HH$ (bottom-right).
3. Hierarchical decomposition: The $LL$ subband is recursively decomposed for $N$ levels (typically 2 to 4 levels depending on frame resolution).

---

## 3. Upstream Codebase Organization

The upstream reference code (`upstream/`) is organized as follows:

| Directory | Responsibilities | Key Source Files |
|-----------|------------------|------------------|
| [`upstream/Codec/`](../upstream/Codec/) | Core encode/decode, wavelets, quantization, color conversion and C thread primitives | `encoder.c`, `decoder.c`, `spatial.c`, `wavelet.c`, `quantize.c`, `RGB2YUV.c`, `convert.c`, `bayer.c`, `thread.c` |
| [`upstream/Common/`](../upstream/Common/) | Public SDK types, allocator contracts and C++ synchronization helpers | `CFHDTypes.h`, `IAllocator.h`, `ThreadPool.cpp`, `MessageQueue.cpp`, `Lock.h` |
| [`upstream/ConvertLib/`](../upstream/ConvertLib/) | C++ pixel conversion, scaling and DPX helpers | `ImageConverter.cpp`, `ConvertYUV8.cpp`, `ColorMatrix.cpp`, `ImageScaler.cpp`, `DPXConverter.cpp` |
| [`upstream/EncoderSDK/`](../upstream/EncoderSDK/) | Public encoder API, sample encoding and asynchronous queues | `CFHDEncoder.cpp`, `SampleEncoder.cpp`, `EncoderPool.cpp` |
| [`upstream/DecoderSDK/`](../upstream/DecoderSDK/) | Public decoder API, sample decoding, metadata and output conversion | `CFHDDecoder.cpp`, `SampleDecoder.cpp`, `CFHDMetadata.cpp`, `Conversion.cpp` |
| [`upstream/Example/`](../upstream/Example/) | Sample CLI and reference AVI | `TestCFHD.cpp`, `videos/CFHDsample422.AVI` |

---

## 4. Concurrency and Threading Model

### Upstream CPU Model
- **Thread Pools:** Uses platform worker abstractions in `Codec/thread.c` and C++ helpers in `Common/ThreadPool.cpp`; codec worker orchestration also lives in `Codec/entropy_threading.c`.
- **Slice / Band Parallelism:** Video frames are vertically partitioned into horizontal bands or slices. Each worker thread processes a set of slices independently through the wavelet decomposition and quantization stages.
- **Entropy Coding Serialization:** Entropy coding of subband bitstreams is performed per-slice or per-subband, then concatenated into the master bitstream sequentially.

### HyperCine's implemented encoder execution models

**CUDA Phase 3A.2c (`src/core/phase3a_encoder.cpp`, `src/core/phase2d_encoder.cpp`):** The host handles the reference encoder state, pageable/pinned staging where applicable, scheduling, and final CFHD sample assembly. CUDA kernels perform color conversion, forward 2-6 wavelet decomposition with per-frame quantization, and highpass entropy encoding. Frontend work for frame `k+1` can overlap later stages for frame `k` across frame slots. The entropy stage uses a cached CUDA Graph; rate-control updates occur outside the captured entropy graph.

**SDK-free encoder.** The stateful writer in `src/core/filmscan3_encoder.cpp` serves all six qualities. Experimental GPU frontends can supply wavelet coefficients. Quantization, rate control, entropy coding and packet assembly remain on the host. The [session policy](ENCODER_PROFILE_SESSIONS.md) controls which combinations callers may select.

### HyperCine decoder: opt-in native CPU host output

The in-tree [`HyperCine::Decoder` facade](../include/hypercine/decoder.h) is
available in SDK and standalone builds. Select `DecoderConfig::backend =
DecodeBackend::CpuHost` and request `HostYUV422P10`, `TopDown`, `BT709`,
`VideoSystems`, and the default `Automatic` strategy. `QueueDecode()` then
completes synchronously. A `Ready` ticket borrows three aligned native-endian
unsigned-word planes via `GetHostOutput()`: Y, Cb, Cr, with p10 in bits 0..9
and top-down rows. Width is in samples; pitch is in bytes. No matrix, range,
chroma resampling or active-metadata conversion is performed. Release the
ticket after reading the planes, including failed tickets that own no planes.

The [Full picture path](validation/CPU_HOST_PICTURE.md) accepts progressive
spatial GOP1 legacy CFHD YUV422 p10 within the checked table-17/raw-LL profile.
`DecodeRequest::resolution` defaults to `Full`. [Half, Quarter and Eighth](validation/CPU_HOST_REDUCED.md)
stop reconstruction at the requested wavelet level. The coded limits of
1920×1088 and 32 MiB still apply. The parser checks framing for all 30 bands,
but skipped payloads receive no entropy validation. Across the three
channels, Full runs nine inverse stages, Half runs six, Quarter runs three
and Eighth runs none.
VC-5, interlaced/FIELDPLUS, RGB/RGBA and other codebooks remain
outside this profile.

The default device path remains the [S1 foundation](https://github.com/louis-0hrs/HyperCine/pull/758):
its CUDA stubs do not reconstruct a picture, and CUDA-encoder availability
does not change this wiring. Without the device backend, the unchanged
default `Initialize()` returns `BackendUnavailable`; no implicit CPU, GoPro
SDK, or FFmpeg fallback runs. The portable [decode DAG](DECODE_TASK_GRAPH_147.md)
is a separate producer/consumer model, not the synchronous CPU picture path.

### Concurrency and safety distinction

The GoPro SDK decoder has reproducible success-status / pixel-output divergence on certain hosts and worker topologies. The closed [Windows investigation #120](https://github.com/louis-0hrs/HyperCine/issues/120) records the quarantine decision, not a decoder fix or qualification. The closed [Linux investigation #159](https://github.com/louis-0hrs/HyperCine/issues/159) records bounded diagnostics, not pixel qualification. The [wavelet dependency investigation #160](https://github.com/louis-0hrs/HyperCine/issues/160) remains open, independently of GPU encoder parity. Limiting workers may change whether the bug manifests but is not a causal fix. Code-level explanations remain hypotheses unless reproduced by controlled diagnostics.


---

## 5. SIMD and Memory Alignment Requirements

1. **16-Byte Alignment for SSE2:**
   The upstream CPU implementation contains hand-tuned x86-64 SSE2 intrinsics (`_mm_load_si128`, `_mm_store_si128`, `_mm_adds_epi16`, `_mm_subs_epi16`). If image rows or temporal coefficient buffers are not aligned to 16-byte boundaries (e.g. standard `malloc` or unaligned `std::vector`), instructions fault or trigger internal fallback exceptions.
2. **Buffer Strides (Pitch):**
   All image pitches must be padded to multiples of 16 or 32 bytes to ensure aligned vector loads across every scanline.
3. **HyperCine Aligned Allocators:**
   HyperCine introduces `AlignedAllocator<T, 16>` and `AlignedVector<T>` in `tests/test_vectors.h` and core wrappers to guarantee cross-platform memory alignment safety.
