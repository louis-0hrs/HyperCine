# Decoder differential audit (#11)

Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0; see LICENSE-MIT and LICENSE-APACHE.

This audit sends the **same packet bytes** to the frozen GoPro SDK and FFmpeg.
It does not change decoder arithmetic or establish which decoder is correct.
Python uses only the standard library; FFmpeg is an external executable.

## Build and run the corpus-free checks

Use a fresh build directory. On **Windows** (Visual Studio x64), build the CPU SDK
configuration and run its complete suite:

```powershell
cmake -S . -B build -A x64 -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF
cmake --build build --config Release --parallel
ctest --test-dir build -C Release --output-on-failure
```

On **Linux** (Ninja, C/C++ toolchain and Python 3), build the frozen SDK
archive and dump tool with the GPU backends and standalone encoder disabled.
Run CTest with a writable temporary directory outside any Git working tree.
If the system default or an inherited `TMPDIR` is inside a checkout, export
`TMPDIR` pointing to an absolute, writable directory outside all checkouts
before running CTest. The full suite includes an upstream-immutability check
that needs temporary directories Git does not recognize as repositories.

```sh
cmake -S . -B build/decoder-sdk -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_STANDALONE=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF
cmake --build build/decoder-sdk --parallel 2
ctest --test-dir build/decoder-sdk -R '^decoder_differential_(metrics|yu64_unpack)$' --output-on-failure --no-tests=error
ctest --test-dir build/decoder-sdk --output-on-failure
```

Expect two tests in the filtered run **with the SDK-enabled build above**:
`decoder_differential_metrics` requires Python 3 and checks the comparison
logic; `decoder_differential_yu64_unpack` requires the SDK archive and checks
the dump tool on synthetic planes. Neither needs FFmpeg or a corpus. An SDK-free
build can run the metrics test, but does not provide `decoder_sdk_dump` or the
YU64 unpack test.
The Linux CUDA-ON inventory job builds the tool and checks its registration;
that inventory check is not execution of the self-test.

## Compare decoded output using the private corpus

Set `HYPERCINE_GOLDEN_DIR` locally to the six-quality corpus root from #24 and
set `FFMPEG` and `FFPROBE` to their executable paths. On Windows (PowerShell):

```powershell
python tests/decoder_differential/compare.py --corpus "$env:HYPERCINE_GOLDEN_DIR" --sdk-dump build/tests/Release/decoder_sdk_dump.exe --ffmpeg "$env:FFMPEG" --ffprobe "$env:FFPROBE" --work build/decoder-differential --output build/decoder-differential-report.json
```

On Linux (using the Ninja build above), check that all three variables are
non-empty before calling the comparison tool:

```sh
(
  : "${HYPERCINE_GOLDEN_DIR:?set the private corpus root}"
  : "${FFMPEG:?set the FFmpeg executable path}"
  : "${FFPROBE:?set the FFprobe executable path}"
  python3 tests/decoder_differential/compare.py \
    --corpus "$HYPERCINE_GOLDEN_DIR" --sdk-dump build/decoder-sdk/tests/decoder_sdk_dump \
    --ffmpeg "$FFMPEG" --ffprobe "$FFPROBE" \
    --work build/decoder-sdk/decoder-differential --output build/decoder-sdk/decoder-differential-report.json
)
```

The corpus may use either the current tiered layout
(`<quality>/<tier>/manifest.json`, for example `low/1080p-16f/manifest.json`)
or the legacy `<quality>/manifest.json`. The requested tier's manifest takes
precedence when both exist; the legacy layout is only a fallback when that
manifest is absent. Every packet is checked against both its frame record and
artifact hash before decoding. Missing files, geometry or
hash mismatches, decoder failures, unexpected formats and invalid p10 values
are errors. No substitution or inferred PASS.

## Fixed inventory

Omit `--only` to run the default inventory (`--skip-sequence` disables the
stateful arm). To select cases, pass comma-separated, case-sensitive label
substrings, for example `--only 'low-3, historical-gradient'`. Surrounding
whitespace is ignored. A supplied blank value or any empty list entry is a
usage error before the audit starts; a valid selector that matches no enabled
case is also a usage error. Selection does not change inventory order.

The stateful arm compares the frames selected by `--sequence-indices`, a
comma-separated list of unique non-negative frame indices (default
`0,17,34,51,68,85,102,119`). Surrounding whitespace is ignored. A supplied
blank value, empty list entry, non-integer, negative index or duplicate is a
usage error before the audit starts, even when `--skip-sequence` or `--only`
skips the sequence arm. Selected frames are decoded in manifest order and
reported in decode order. The arm refuses an index outside the manifest
(including an empty manifest) before reading or hashing any sequence packet.

- **1080p, full detail:** Low/FilmScan2/FilmScan3, frame indices 0/3/6
  (FlatBlack/HorizontalGradient/DeterministicNoise).
- **4K geometry probe:** Low and FilmScan3, frame 0.
- **8K geometry probe:** Low and FilmScan3, frame 0.
- **Stateful sequence:** FilmScan3 `sequence-120f`, one decoder instance across
  all 120 archived packets; frames 0/17/34/51/68/85/102/119 are compared.
- **Historical 128px:** standalone flat/gradient/canonical and the original
  GoPro-encoded control.

Each inventory packet is decoded three times by each decoder in fresh processes.
The stateful sequence arm runs twice; each sampled frame is also decoded
independently in a fresh process as a control.

## Measurement contract

FFmpeg receives a single-frame AVI (or the full multi-frame AVI for the sequence
arm) made by the existing `tests/validate_standalone.py` chunk wrapper. FFprobe
must identify the source as `cfhd`, expected dimensions and native
`yuv422p10le`; missing matrix/range/chroma tags remain missing. No color
conversion is requested in the baseline. Decoder settings are recorded.

GoPro YU64 output uses aligned storage and the SDK pitch. YU64 is interpreted as
top-down LE Y0/Cr/Y1/Cb, each unsigned sample shifted right six bits, without
rounding or orientation selection. The measured format is tightly packed
Y/Cb/Cr p10 in LE 16-bit containers. GoPro metadata: PRCS=65535, CLSY=2,
CLSR=1, CLSF=0, CPU_MAX=1. The self-test covers padded rows, orientation,
channel order, p16 extrema and padded BGRA tightening. Python tests cover byte
order, invalid lengths, upper bits, signed deltas, PSNR, percentile rank,
coordinates, group accounting, tier discovery, multi-frame AVI headers and the
FFmpeg select expression.

Delta means **GoPro minus FFmpeg**. Every sample is included, including borders.
PSNR uses peak 1023 for p10 and peak 255 for BGRA; `null` means zero MSE
(exact), not an unmeasured result. p95 is the nearest-rank 95th percentile over
all absolute errors, including zeros. The first 32 differences are in plane row
order. Histograms contain all observed signed values, with explicit zero-count
bins for -3 through +3. Each grouping partitions a complete plane: eight-luma-pixel
border (four chroma columns), x/y parity, FFmpeg code bins of 64 and a normalized
8x8 spatial grid. Grid cells are **not codec tiles**, and brightness bins are
code values, not inferred luminance.

Planes above 8,000,000 samples (4K/8K luma and 4K/8K chroma) keep exhaustive
overall, border/interior and parity statistics plus first differences, but omit
the per-sample code-bin and spatial groups. The omission is recorded in
`groups_omitted`; it is never silently inferred or labeled complete.

## Explicit range controls

On selected p10 cases the tool additionally decodes FFmpeg output with
`scale=in_range=full:out_range=full` and
`scale=in_range=limited:out_range=full`. It records each arm's SHA-256 and
whether it equals the baseline. This tests the measurement pipeline's range
handling; it is not a decoder-parity claim.

## BGRA common-conversion arm

The SDK is also asked for `CFHD_PIXEL_FORMAT_BGRA` (same metadata). FFmpeg
converts the p10 output with explicit BT.709 matrix, range and chroma-upsampling
variants (neighbor versus default). Each channel B/G/R/A is measured over the
full frame and the alpha channel is included because it is a real output byte.
This is a **conversion-path comparison**, not decoder parity: the SDK's cgRGB
policy and FFmpeg's swscale policy are not assumed identical. Results are
reported without choosing a "correct" converter. Orientation and channel
statistics use the first repeat from each decoder/conversion arm.

## Stateful sequence arm

`sdk_dump --sequence` opens one decoder, calls `PrepareToDecode` on frame 0, and
calls `DecodeSample` for every archived packet in order, writing only the sampled
frames. FFmpeg decodes the same multi-frame AVI and a `select` filter emits the
same frame indices. The report records stateful and independent SDK hashes,
FFmpeg hashes, reproducibility, and per-frame p10 statistics. Every sampled frame
from every repeat and each independent SDK control must have the expected p10
byte length and zero upper six bits in every sample before its hash is recorded.
Malformed output aborts without writing a new report; valid but differing
repeats are reported as unstable. Rate-control state that the sequence manifest
does not model is not claimed.

Under the sequence work directory, `ffmpeg-selected-<repeat>.p10` retains the
complete selected-frame stream from each repeat in decode order. Extracted
frames from the first repeat are written separately as
`ffmpeg-frame-<frame_index:04d>.p10` using their manifest indices. This exact
filename format is reserved for generated frames under `--work/sequence`:
reusing `--work` replaces those regular files so a successful run leaves only
its current extracted frames. The cleanup does not follow links, recurse into
subdirectories, or touch files with other names. Use a dedicated `--work`
directory and copy any evidence you want to keep before reusing it.

## Output and failure behavior

Binary buffers and AVI files stay in the ignored working directory. The public
JSON contains hashes, settings and statistics, without corpus paths. A completed
comparison with unstable repeats writes its report then exits nonzero. This
includes the SDK BGRA output and each FFmpeg BGRA conversion arm; the error
identifies the case and unstable arm. Pixel differences alone are observations,
not test failures or proof of a codec defect.

See `docs/FFMPEG_VS_GOPRO_DECODER.md` for the measured scope and remaining controls.
