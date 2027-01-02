# Upstream CineForm SDK Reference

This document records the exact upstream provenance, licensing, integration rules, and known quirks of the GoPro CineForm SDK reference baseline incorporated into HyperCine.

---

## 1. Upstream Provenance

- **Repository:** [https://github.com/gopro/cineform-sdk](https://github.com/gopro/cineform-sdk)
- **Baseline Git Commit:** `11574d0295771edccadd17af14af74a539f924c7`
- **Upstream Release / Branch:** `master`
- **Local Directory:** `upstream/`

The upstream repository was incorporated into HyperCine via `git subtree` to maintain full historical integrity and traceability back to GoPro's original open-source release.

---

## 2. Licensing and Copyright

The upstream GoPro CineForm SDK is dual-licensed under:
1. **The MIT License** (`upstream/LICENSE-MIT` and `upstream/LICENSE.txt`)
2. **The Apache License, Version 2.0** (`upstream/LICENSE-APACHE` and `upstream/LICENSE.txt`)

### Upstream Copyright Notice
```
Copyright (c) 2017 GoPro, Inc.
```

### HyperCine Policy
- All original upstream copyright notices, license headers, and license files are preserved intact without modification.
- HyperCine itself is distributed under the same dual MIT / Apache-2.0 terms to ensure total downstream compatibility.
- Any new HyperCine code (residing outside `upstream/`) carries the dual MIT / Apache-2.0 license notice attributing contributions to the HyperCine project contributors.

---

## 3. Strict Upstream Immutability Rule

> [!IMPORTANT]
> The entire contents of `upstream/` are **immutable reference code**.
> No file under `upstream/` shall be modified, refactored, modernized, or reformatted.

### Rationales
1. **Pristine Reference Baseline:** We must always have an authoritative, unaltered reference implementation to verify mathematical correctness, bitstream compatibility, and regression behavior against modern MSVC and Clang toolchains.
2. **Upstream Drift & Rebasing:** Keeping `upstream/` untouched allows clean, conflict-free tracking or rebasing if any upstream patches or community fixes are ever merged.
3. **Clean Architecture:** Modern C++17 wrappers, high-level APIs, and GPU accelerators must sit in `include/hypercine/` and `src/`, consuming upstream via clean public headers and library links rather than inline code tampering.

---

## 4. Documented Upstream Quirks and Behaviors

During the Phase 0 baseline verification on modern Windows (Visual Studio 2022 / MSVC 19.44 x64), several upstream implementation quirks and behaviors were documented:

### 1. MSVC Compiler Warnings
The upstream C codebase was authored for older compilers (C99 / MSVC 2015). Under modern MSVC 19.44 with default flags, it emits several classes of benign warnings:
- **`C4996` (Deprecated CRT Functions):** Extensive use of `strcpy`, `sprintf`, `fopen`, and POSIX names (`stricmp`, `strnicmp`). Suppressed via `_CRT_SECURE_NO_WARNINGS` and `_CRT_NONSTDC_NO_WARNINGS` in the root `CMakeLists.txt`.
- **`C4244` / `C4267` (Type Truncation / Conversion):** Implicit conversions between `size_t` (64-bit on x64) and `int` / `short` (32-bit / 16-bit). Suppressed at compile time (`/wd4244 /wd4267`).
- **`C4101` (Unreferenced Local Variables):** Several legacy scratch variables. Suppressed (`/wd4101`).

### 2. Multi-Core Processor Detection (`GetProcessorCount`)
Processor detection is implemented in [`upstream/Codec/cpuid.c`](../upstream/Codec/cpuid.c), with platform-specific Windows, Linux and macOS branches. An older `CThreadLimiter::GetProcessorCount` helper is retained under `#if 0` in [`upstream/Common/ThreadPool.cpp`](../upstream/Common/ThreadPool.cpp). Worker counts and affinity are separate contracts; restricting process affinity does not itself prove a smaller decoder worker pool. See the decoder investigation below for measured limitations.

### 3. `ConvertRGBAtoRGB48` Inversion Hazard
In `upstream/Codec/encoder.c` (lines 2398–2402), handling of inverted RGB buffers (`COLOR_FORMAT_RGB32_INVERTED` / `CFHD_PIXEL_FORMAT_BGRa`) offsets the input pointer to the bottom row (`data += (display_height - 1) * pitch; pitch = -pitch;`). In `upstream/Codec/frame.c` (`ConvertRGBAtoRGB48`, line 6364), a secondary inversion calculation (`rgb_ptr += (display_height - 1 - row) * rgb_row_pitch;`) results in reading before the beginning of the buffer.
- *Mitigation:* In reference tests and benchmarks, `CFHD_PIXEL_FORMAT_YUY2` / `CFHD_PIXEL_FORMAT_BGRA` are used with correct stride and non-conflicting format paths. HyperCine's GPU color conversion pipeline bypasses this CPU routine entirely.

### 4. Strict 16-Byte Alignment Requirement for SSE2
The upstream decoder (`upstream/Codec/decoder.c` and `upstream/Convert/`) executes vectorized SSE2 instructions (`_mm_load_si128`). If input or output image buffers are not aligned to a 16-byte boundary, an unhandled exception or internal `catch` block occurs, causing frames to decode as black or empty buffers.
- *Mitigation:* All HyperCine buffers, test harnesses, and wrappers utilize `AlignedAllocator<T, 16>` or platform aligned allocations (`_aligned_malloc`).

### 5. Decoder Active Metadata Initialization (`TAG_PROCESS_PATH`)
The upstream sample decoder (`SampleDecoder.cpp`) requires explicit initialization of active metadata before decoding frames:
```cpp
CFHD_MetadataRef metadata;
CFHD_InitSampleMetadata(&metadata, ...);
CFHD_SetActiveMetadata(decoder, metadata, TAG_PROCESS_PATH, ...);
```
Without `TAG_PROCESS_PATH` set to `PROCESSING_ALL_ON (0xffff)`, decoder process flags remain uninitialized, leading to bypassed color stages. HyperCine test suites and wrappers always explicitly set this metadata.

### 6. CMake `string(STRIP ${ADDITIONAL_LIBS} ...)` Syntax Error When CUDA is Enabled
In `upstream/CMakeLists.txt` (line 35), `string(STRIP ${ADDITIONAL_LIBS} ADDITIONAL_LIBS)` is called without quotes. When CUDA is enabled as a project language in modern CMake, `find_package(OpenMP)` in upstream checks OpenMP for C, CXX, and CUDA. Because CUDA lacks OpenMP flags, `OpenMP_FOUND` evaluates to false, leaving `ADDITIONAL_LIBS` unset. An unquoted empty variable causes `string(STRIP)` to fail with "requires two arguments".
- *Mitigation:* The root `CMakeLists.txt` initializes `set(ADDITIONAL_LIBS " ")`, `set(OpenMP_CUDA_FOUND TRUE)`, and `set(OpenMP_CUDA_FLAGS "")` before `add_subdirectory(upstream)`, ensuring clean CMake configuration without modifying any upstream file.

### 7. `_THREADED_ENCODER` does not build

`upstream/Codec/config.h` defaults `_THREADED_ENCODER` to 0. The active encode path therefore calls `EncodeQuantizedGroup`, not `EncodeQuantizedGroupThreaded`.

Compiling the same pristine sources with `-D_THREADED_ENCODER=1` fails, so there is no functioning upstream threaded configuration on this tree:

- In C++, `encoder.h` uses the `ENCODER` typedef inside the threaded structs (around line 124) before the typedef at line 203. A forced forward declaration (`cmake/threaded_encoder_prefix.h`, `/FI`, no upstream edit) gets past that C++ rule.
- `encoder.c` then fails inside the threaded functions. Examples from the MSVC 19.44 build: `display_height` and `ChromaFullRes` are undeclared, `encoder` has no `display_height` or `metasize` members, and calls such as `SetEncoderFormat`, `QuantizationSetRate`, `PutVideoIntraFrameHeader`, and `EncodeQuantizedFrameTransform` do not match their current prototypes. `wavelet.c` has the same class of mismatch in `FilterSpatialYUVQuant16s`.

The optional `CFHDCodecThreaded` target is `EXCLUDE_FROM_ALL`. It reproduces this failure. The sources under `upstream/` were not modified. The stock encoder used for performance comparisons remains the default build (`_THREADED_ENCODER=0`).

### 8. 128×128 YUY2 roundtrip is not pixel-stable

`tests/test_codec_roundtrip` encodes a fixed 128×128 YUY2 corpus with the stock SDK and decodes it again. Across separate processes the encoded sample size stays constant and the wavelet payload stays constant, but the sample hash does not. The bytes that change are the fixed-width metadata written by `CSampleEncoder::HandleMetadata`:

- `TAG_CLIP_GUID` (`GUID`, 16 bytes) from `CoCreateGuid` on every fresh encoder
- `TAG_ENCODE_DATE` (`DATE`), `TAG_ENCODE_TIME` (`TIME`), and `TAG_TIMECODE` (`TIMC`) from `localtime`

`tests/test_yuy2_stability` zeroes those payloads and requires the remaining sample to match across two encoder opens in the same process, including across a one-second clock step. It also requires the two GUID payloads to differ. A second process can still differ by a few coded bytes (4 bytes on a flat black frame, repeated at the same sites in two channels). The regression therefore compares opens inside one process and does not freeze a cross-process hash.

Decoding the same sample twice does not reconstruct the same pixels. The stock library is built with `_THREADED_DECODER=1`, and `InvertHorizontalStrip16sToYUYV` adds `rand()` into the inverse rounding. Those calls share the process CRT state across decoder worker threads, so the dither assignment depends on scheduling. `srand` does not make two opens match. Pixel PSNR is therefore not a pass/fail gate for this test. Both tests still require `CFHD_DecodeSample` to return success and the output geometry to be 128×128 YUY2 with pitch 256. Upstream sources were not modified.

### 9. Multithreaded decoder: reproduced nondeterminism, root cause under investigation

> [!WARNING]
> An earlier version of this section treated a presumed eight-thread scratch-buffer overflow and a simple `BANDS_ALL_STARTED` → `BANDS_ALL_VALID` substitution as established explanations. **Neither is accepted here as a proven general root cause or a production fix.** The decoder investigation has since produced controlled, sometimes contradictory evidence. The upstream source remains frozen.

**Observed failure.** The original GoPro `CFHD_DecodeSample` can return `CFHD_ERROR_OKAY` with correct dimensions yet yield different decoded pixels from an *identical* CFHD packet. Reproductions exist without CUDA/GPU involvement, including fresh-process tests. Consequently, decoder pixel or PSNR regressions must be distinguished from encoder packet mismatches. See [Windows test-gating issue #120](https://github.com/louis-0hrs/HyperCine/issues/120) and the [cross-host decision board #161](https://github.com/louis-0hrs/HyperCine/issues/161).

**Worker topology matters in one measured Linux protocol.** The [#159 thread/affinity correction (PR #169)](https://github.com/louis-0hrs/HyperCine/pull/169) found that restricting a process's CPU affinity does not necessarily reduce the decoder's worker pool: `GetProcessorCount()` can still size the pool using online processors. Under that test's recorded Linux matrix, divergent calls occurred in oversubscribed cells (`decoder_threads > affinity_cpus`) and not in the non-oversubscribed cells. This is **evidence about a trigger in those test conditions**, not a verified cross-platform memory-race mechanism.

**Source hypotheses are still being tested.** Possible explanations include worker completion/publication order, lowpass producer-consumer lifetime, buffer indexing and dither/rounding state. In a bounded low-logical-processor [#160 A/B (PR #163)](https://github.com/louis-0hrs/HyperCine/pull/163), specific queue-discard and strict-validity-predicate interventions did **not** explain the observed divergence. Do not generalize an earlier 128/256 synthetic result into a proven 1080p root cause. Compare the actual checked-out SDK line/function names; old hardcoded line-number explanations may be wrong.

**Diagnostic containment is not a repair.** Some HyperCine verification code configures the reference decoder with `TAG_CPU_MAX = 1` and a matching one-worker limit after `CFHD_PrepareToDecode`. This changes the execution path and can avoid a reproduced concurrency-sensitive trigger in particular tests, but it is **not** evidence that all decoder race, memory-safety, format, or release gates have passed. Do not modify `upstream/` as part of a workaround.

### 10. Small-width horizontal highpass prefix reads (#21)

On Windows x64 with `_XMMOPT=1`, pristine `FilterHorizontalRow16s` skips
its SIMD loop for every row width below 18 (12/14/16 were the #21 cases) and
enters the scalar interior formula at column zero, reading `input[-2]` and
`input[-1]`. Controlled aligned prefix
experiments change exactly `highpass[0]`; a poisoned-prefix MSVC ASan run
reports the read in `upstream/Codec/spatial.c:540`. A flat width-16 row of 512s
produces 0, +128 or -128 solely from changing prefix values.

The 128px YUV422 deepest-chroma width-16 SDK coefficients are therefore
`UPSTREAM_ORACLE_UNDEFINED`. HyperCine must retain defined boundary handling
rather than mimic arbitrary memory content. Production code and upstream
remain unchanged. The test-only negative regression preserves this oracle
limitation and checks prefix independence at larger tested widths, without
granting new full-frame parity claims. See [diagnosis and reproduction](SMALL_CHROMA_ORACLE.md).

The same read explains the periodic Windows Phase 3B-0 regenerated fixture
length deviations in quirk 18. `post_column` is zero for every row width below
18, not only 12/14/16, so the scalar border loop starts at column zero and reads
`input[-2]` and `input[-1]` on the first row of each affected band. That is a
read four bytes before the aligned band allocation. Windows defaults to
`DEBUG_ALLOCS=1`, whose `_mm_malloc22` stores the heap base pointer twice
immediately before the returned aligned pointer; those four bytes, the first
highpass coefficient and the encoded length therefore depend on the
ASLR-selected heap address. The [source analysis and Linux
evidence](https://github.com/louis-0hrs/HyperCine/issues/16#issuecomment-8235460502)
report a two-byte ASan read at `spatial.c:537`, launch-dependent `DEBUG_ALLOCS`
lengths in fresh processes, and length changes when only the four prefix bytes
are varied.

A Windows x86_64 check at main `1d6ee115` (MSVC 19.44 Release, unmodified
`test_decode_phase3b0`) reproduced the effect in 150 fresh launches: 114 exited
0, 35 stopped at the separate `FAIL: isolated conversion` row (exit 4), and one
exited 1 on the fixture length gate; one early-exiting launch also printed the
same two size failures. In the 115 completed runs, every 64×64 FilmScan 1
row measuring the pinned 3284 or 3364 bytes split 114/1 between that length and
3280/3360. The failing launch's `fixture-delta` had `first_resized=14 channel=1
subband=4 chunk_bytes=48/52 payload_bytes=40/44`. The 48×48 and 32×32 YUV422
rows, also below width 18, produced 16–23 distinct lengths per row with
constant source hashes, while `yu64_yuv_prog_1920x1080_filmscan1_gradient`
stayed at one length (`190276`) in all 115 completed runs.
A private diagnostic build writing a chosen 32-bit word at `ptr-4` for every
aligned allocation reproduced that exact band-14 `48/52` delta for reachable
heap high-word values `0x2e5` and `0x2f3` (both gave 3280/3360); the build
leaks because `_mm_free22` no longer matches its stored pointer, and it was not
committed. No tracked repository source, fixture, pin, tolerance or gate
changed. Avoiding the read changes the pinned bytes (a 64×64 FilmScan 1
gradient became 3224 bytes on Linux), so any re-pin is a separate reviewed
change.

### 11. Position-dependent signed narrowing in inverse horizontal synthesis

Source review for [issue #144](https://github.com/louis-0hrs/HyperCine/issues/144)
found that `InvertHorizontalStrip16s.c`, with the default Pentium-4/SSE2 path,
uses different signed16 storage rules along a row. Interior SIMD operations
saturate after each add/subtract; the scalar tail uses wrapping `short`
assignments on the pinned x86/MSVC model. The first border's SSE insertion
retains low bits, while the last border stores a saturated result. These paths
can differ from a uniform wide-accumulator formula on signed extrema.

The [scalar-stage proposal](SCALAR_INVERSE_STAGE_144.md) pins the source,
operation order, border/tail positions and integer counterexamples. This is a
source-derived portability constraint, not an observed defect on the selected
real references or a claim about decoder nondeterminism. A future owned CPU
adapter must explicitly model the reviewed narrowing rules, or obtain separate
approval and oracle qualification for a changed arithmetic contract. No SDK or
production implementation is patched here; the proposed stage remains gated.


### 12. Asymmetric lower vertical endpoint in overflow-protected inverse

`InvertSpatialQuantOverflowProtected16s` in `Codec/spatial.c` leaves the LL
pointer at row n-2 after its scalar middle loop, while the three-row LH ring
contains rows n-3,n-2,n-1. Its final vertical lowpass filter therefore reads
LL rows n-2,n-3,n-4 and highpass row n-1; the horizontal-highpass pair reads
LH rows n-1,n-2,n-3 and HH row n-1. This is pointer progression, not a change
to the +4 rounding rule or a horizontal arithmetic difference.

The owned research stage preserves that asymmetry explicitly and requires at
least four input rows. Three rows would make the original LL endpoint read
before row zero. An independent synthetic ramp and pinned original replay
cover this behavior; frozen upstream remains unchanged. See
[the numerical diagnosis](validation/SCALAR_INVERSE_RESEARCH_144.md).

### 13. Sized-chunk overflow has no implemented huge-chunk path

Source audit for Issue #48 at main `2a5e94f` (no large-frame encode attempted):
`Codec/bitstream.c::SizeTagPop` encodes chunk content in four-byte units with
24 size bits for tags containing `0x2000`. Above `0xffffff` words, its branch
contains only commented-out huge-chunk code. The subsequent patch writes the
low 16 size bits without supplying the high size byte in that branch. It does
not report overflow. The huge flag and 256-byte-unit tags in `Codec/codec.h`
are also commented out. An SDK success return must not be treated as proof of
valid chunk extents for a large output.

HyperCine's standalone writer rejects this overflow and retains its smaller
allocation budget. Future test-only SDK probes must validate every actual
nested chunk extent. Do not enable a private huge-chunk extension or infer a
universal packet-size ceiling: other packet layouts require separate oracle
qualification. This is a source-model limit, not a claim that 12K or 17K
CineForm samples encode, decode, or fit on Metal/GPU. See
[C0 feasibility audit](EXTREME_RESOLUTION_17K_FEASIBILITY.md)
for exact limits, the build-dependent SDK geometry gate and pending tests.

## Windows fresh-process reference repeatability

The bounded Windows protocol and its limits are documented in
[WINDOWS_REFERENCE_PROCESS_PROTOCOL.md](validation/WINDOWS_REFERENCE_PROCESS_PROTOCOL.md).
Original-SDK API success and repeated pixel hashes are separate evidence.
Do not treat `TAG_CPU_MAX` as measured decoder worker telemetry or promote an
unstable reference into an encoder correctness gate. The frozen SDK remains
unchanged; the observation harness lives in `tests/`.

### 14. `CFHD_GetImagePitch` / `CFHD_GetImageSize` throw out of `extern "C"`

`upstream/DecoderSDK/SampleDecoder.cpp` reaches `default: throw CFHD_ERROR_BADFORMAT;` in `GetPixelSize` for any pixel format its switch does not list. That path is reachable from the public helpers `CFHD_GetImagePitch` and `CFHD_GetImageSize`, which `upstream/Common/CFHDDecoder.h` declares `extern "C"`.

MSVC's `/EHsc` — the CMake default, and the model the upstream library is built with — tells the compiler that `extern "C"` functions never throw. A caller compiled with `/EHsc` leaves out the unwind information for that call, so the throw is undefined behaviour rather than a catchable exception. Measured with MSVC 19.44 on Windows x64 Release: a caller that merely wraps the call in `try { ... } catch (CFHD_Error) { ... }` reproducibly terminates the process without entering the handler. The outcome is codegen-sensitive — in `tools/format_corpus_probe.cpp` an unrelated extra logging statement near the call was enough to change whether the same source survived.

- *Mitigation:* `tools/format_corpus_probe.cpp` is compiled with `/EHs`, which drops the `extern "C"`-never-throws assumption; the identical catch then works and the probe completes its full case matrix. MSVC reports D9025 because `/EHs` overrides the inherited `/EHsc`. Callers that never pass an unlisted pixel format are unaffected. `upstream/` is untouched.

### 15. Encoder `rand()` state is seeded from volatile metadata; Bayer payloads are run-dependent

`upstream/Codec/encoder.c` derives an uncompressed-frame decision seed from the first frame bytes
plus the CRCs of the global and local metadata blocks, then calls `srand(seed)` before testing
`rand()`. Because every encoded packet carries a fresh `GUID` and wall-clock `DATE`/`TIME`/`TIMC`
metadata (quirk 8), that seed changes between runs. The Bayer conversion path uses `rand()` for
7-bit dithering in `upstream/Codec/bayer.c` (`ConvertBayerToRGBA` and related helpers), so those
dither values — and therefore the compressed Bayer payload bytes — differ between runs.

Measured with `tools/format_corpus_export.cpp` on MSVC 19.44 Windows x64 at 128×128, FilmScan 1:

- `RGB_444` and `RGBA_4444`: the raw packet hash differs between runs (metadata), but the
  GUID/DATE/TIME/TIMC-normalized hash and the decoded-output hash reproduce.
- `BAYER` (`BYR4`): the normalized hash and the decoded-output hash also differ between runs.
  Both a flat frame and a high-detail frame differed in the final measurement.
  `OMP_NUM_THREADS=1` did not remove the difference.

- *Mitigation:* F1 Bayer hashes are recorded as per-run evidence, not as a cross-run byte gate.
  The export tool keeps the raw and normalized packets exactly as measured. Upstream remains
  untouched; a future deterministic corpus must either seed the CRT explicitly inside a wrapper
  harness or record the seed-to-payload relationship instead of assuming byte equality.

### 16. 8-bit `RG24` and `BGRA` sources are read bottom-up; `RG24` bytes are B,G,R

The public pixel-format comments call both formats "inverted", and the encoder path confirms it in
memory rather than in the four-character name. Measured with `tools/format_corpus_export.cpp` at
128×128 FilmScan 1 by encoding a known asymmetric scene and comparing the decoded `RG48`/`b64a`
output:

- `CFHD_PIXEL_FORMAT_RG24` (`COLOR_FORMAT_RGB24`): the SDK reads the row buffer bottom-up and
  interprets the three bytes as **B,G,R**. A top-down R,G,B buffer decodes with G at ~0 dB PSNR and
  the red/blue channels swapped; flipping the rows and writing B,G,R raises the same case to
  ~42–51 dB.
- `CFHD_PIXEL_FORMAT_BGRA` (`COLOR_FORMAT_BGRA`): the SDK reads the buffer bottom-up, with the
  expected B,G,R,A byte order. A top-down buffer decodes vertically flipped; flipping the rows
  raises the measured PSNR from ~5–11 dB to ~53 dB.

- *Mitigation:* the F1 exporter stores `RG24` and `BGRA` sources in the orientation and byte order
  the SDK expects, records that orientation in the manifest, and flips only those source rows in
  the same-layout comparison. `RG48`, `RG64` and `BYR4` are top-down. Upstream remains untouched.

### 17. Legacy GOP1 p10 YU64 lowpass width

For compressed pictures with raw 16-bit lowpass bands in [#16](https://github.com/louis-0hrs/HyperCine/issues/16),
`DecodeSampleLowPassBand` in the pinned `Codec/decoder.c` selects its read path
by the width of each deepest LL band. Even widths use signed 16-bit pairs and
a +4 DC correction. Odd widths use unsigned single words and +5. Both clamp
the resulting coefficient at 32767 before the inverse. The difference is
visible at 720 pixels wide, where the luma LL width is 90 and the two
chroma LL widths are 45.

`EncodeLowPassBand` in `Codec/encoder.c` aligns the whole band to the next
32-bit tag. An odd count of raw words therefore adds one zero word after
the last active sample. There is no per-row LL padding.

HyperCine applies this [bounded compatibility rule](validation/CPU_HOST_PICTURE.md#odd-width-lowpass-bands)
only to its explicit CPU legacy CFHD profile. The generic entropy descriptor
API keeps its caller-provided offset. Other output formats, temporal coding
and SMPTE VC-5 require separate evidence.

### 18. Windows Phase 3B-0 regenerated YUY2 fixture lengths

The Windows CPU Reference jobs for [#828](https://github.com/louis-0hrs/HyperCine/actions/runs/52643187630/job/162909815059)
and [#830](https://github.com/louis-0hrs/HyperCine/actions/runs/52647417237/job/162924057353)
passed the committed fixture check, then failed the regenerated size gate.
The 64×64 FilmScan 1 YUY2 gradient measured 3280 vs 3284 bytes progressive
and 3360 vs 3364 interlaced. Both jobs completed 297 requests. The logs
alone do not establish pixel equivalence; the cause is the width-below-18
prefix read in quirk 10. The [root-cause
analysis](https://github.com/louis-0hrs/HyperCine/issues/16#issuecomment-8235460502)
identifies the upstream out-of-bounds read and reports Linux evidence; it
includes no new Windows run (the AgentiVM invoke timed out). The Windows check
is the paragraph in quirk 10 above. The
[Windows capture](https://github.com/louis-0hrs/HyperCine/issues/16#issuecomment-8208310179)
found a shorter declared subband at zero-based index 14 in one local launch.

On a size mismatch, `test_decode_phase3b0` flushes a `fixture-delta` line
before the next request, even if a later row prevents the JSON report.
It includes the row ID, source, normalized sample, pinned sample and coefficient
hashes, and the reference output format and hash. These are diagnostics,
not pixel acceptance criteria. Paired counts are generated/pinned.
`prefix_bytes` is the offset of the first subband size tag. `first_changed`
locates the first difference in declared extent or enclosed bytes, while `first_resized`
locates the first change in extent alone. Both indices start at zero.
`chunk_bytes` excludes the size tag. For a highpass band, `payload_bytes`
also excludes the inner header and trailer. A missing or changed retained
sample, incomplete walk or incompatible band layout leaves the comparison
unavailable.

Issue #16 separated this nondeterministic original-encoder length evidence from
the deterministic decoder regression coverage on 2027-01-02. `test_decode_phase3b0`
still fails on any unexpected generated-fixture divergence and additionally
requires every regenerated fixture to keep the pinned band layout, encodings
and trailer structure. The regenerated length comparison is registered as a
second CTest, `test_decode_phase3b0_generation`: exact pinned lengths exit 0;
only the documented shape (one resized highpass band of width below 18 whose
chunk and payload shrink by one word, with the same walk signature, encodings
and trailers) exits 77, which CTest reports as skipped and which is explicitly
non-PASS, never pass; every other divergence exits 1. The probe emits a
`NON_PASS:` line with the `fixture-delta` line for that class and a `FAIL:`
line for anything else. The [seven fixture pins and matrix
checks](DECODE_PHASE3B0.md) remain in force; no pin or tolerance changed.

### 19. Regular CPU builds without the SDK on Apple Silicon

The legacy spatial wrapper includes `upstream/Codec/spatial.h`. Its
`image.h` and `allocator.h` include chain reaches x86 intrinsics that
AppleClang cannot compile for arm64. Even on x86_64, calling the wrapper
without the SDK archive leaves `FilterSpatialQuant16s` and
`ForwardSpatialBufferSize` unresolved at link time.

In the regular CPU build, `hypercine_wavelet` selects the real wrapper
only when the `CFHDCodecStatic` target exists. With the SDK disabled,
`HyperCine_ForwardSpatial2D_Upstream` returns
`HYPERCINE_STATUS_NOT_SUPPORTED` without touching any buffer.
`HyperCine_ForwardSpatial2D_CPU` remains available. The `wavelet_sdk_off`
test links both entry points and checks the refusal, scalar coefficients
and output padding. The standalone encoder has a separate build path.

```sh
cmake -S . -B build-sdk-off -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON
cmake --build build-sdk-off --config Release
ctest --test-dir build-sdk-off -C Release --no-tests=error \
  -R '^(wavelet_sdk_off|upstream_off_configure_contract)$' --output-on-failure
```
