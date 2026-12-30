# Native FilmScan3 CPU integration — issue 23 follow-up

Copyright (c) 2026 HyperCine Contributors. MIT OR Apache-2.0.

## 1080p CPU evidence from 2026-12-28

The encoder at [59483d95](https://github.com/louis-0hrs/HyperCine/commit/59483d955c661ae38ab8c27debcce2a8a684b2fa)
reproduced every normalized Windows SDK sample in the two 1080p corpora.
It generated its own headers, tables and rate state from ordered BGRA8 input.
The source checkout was clean. The build used an Apple M2 Pro, macOS 26.5.2
arm64, AppleClang 21.0.0, CMake 3.31.5 and Ninja 1.13.2.

| Check | Tier A | Ordered sequence |
|---|---:|---:|
| Original artifact lengths and SHA-256 | 280/280 | 480/480 |
| Regenerated input SHA-256 | 16/16 | 120/120 |
| Rate limiter, previous packet length, zero overbitrate, quant[36] and scale[36] | 16/16 | 120/120 |
| Quantized coefficient FNV and independently framed band bytes | 480/480 | 3,600/3,600 |
| Packet length and complete normalized bytes | 16/16 | 120/120 |
| Raw bytes with explicit variable metadata, separate replay | Outside scope | 120/120 |

For each normalized comparison the parser zeroed 48 bytes in a copy of
the packet. The GUID, DATE, TIME and TIMC ranges span 16, 12, 8 and 12
bytes, including two padding bytes after DATE and one after TIMC. The
separate raw replay supplied only the 45 value bytes (16, 10, 8 and 11).
The encoder generated the padding. The 16 Tier A input hashes match
the first 16 in the sequence. The two normalized runs therefore cover 136
cases and 120 distinct input hashes. The limiter reached both 0 and 20.

The [aggregate](validation/macos_filmscan3_checks.json) binds the source tree,
binaries, test runs, archive hashes and three reports. See the [Tier A frames](validation/macos_filmscan3_tier_a.json),
[ordered frames](validation/macos_filmscan3_sequence.json) and
[raw metadata replay](validation/macos_filmscan3_sequence_injected.json).
A separate FFmpeg 7.0 compatibility run decoded Tier A frames 0, 3, 6 and 13
with YUV p10 PSNR from 56.64 to 75.53 dB. The aggregate records those values
and decoded hashes separately from the packet comparisons.

The current experiment covers FilmScan 3 progressive GOP1 at 1920×1080.
Windows unquantized conversion and filter intermediates remain **PENDING**.
The historical two-packet Windows decoder run below applies only to its
recorded fixtures. Other geometries, backends and product admission have
separate gates.

## Implementation and public boundary

`include/hypercine/filmscan3.h` exposes `FilmScan3Encoder`, immutable state
inspection, `Reset`, typed metadata, and separately callable conversion,
quantization and table generation. `ForwardLevel` remains independently usable
from `standalone.h`. CPU mathematics is in `src/cpu/filmscan3_frontend.cpp`;
quant/rate control and independent framing are in `src/core/filmscan3_encoder.cpp`.
There are no upstream includes or SDK/CUDA runtime/build dependencies in this
standalone target. Later backends can compare their buffers against these CPU
stages independently from entropy/framing; no Metal backend is added here.

The conversion promotes the validated CG709 arithmetic: per-product signed
multiply-high, saturation, explicit uint16 wrapping, inverted row traversal,
and even-pixel chroma selection. Quantization uses the default pre-emphasis
midpoint (`divisor/2-1`) and the integer reciprocal. Wavelet prescale is [0,2,0].
Common scalar wavelet divisions now spell out negative floor division in C++17;
the former arithmetic-shift results and all legacy Q2 packets are preserved.

The autonomous quantizer ports the applicable frozen `quantize.c` / `quantize.h`
FS3 progressive 10-bit GOP1 rules. It starts at limiter 4. Before each subsequent
frame it computes the compression ratio from **its own last completed sample
size**, applies the 4.5/5.5/6.5 and 3.0/2.5/2.0/1.5 thresholds, clamps state to
0..20 and the limiter used to scale the quant tables to 16. The low-frequency divisors and spatial
scales follow the upstream rules; the finer luma/chroma tables differ. Only
after a complete sample exists does the encoder commit its next state. Failed
storage validation or allocation does not advance the sequence.

Framing is independently written from the frozen CFHD tag grammar in `codec.c`:
raw three-channel size index, input/encoded format, version/quality/prescale,
size chunks, metadata records/free space, group extension, lowpass and highpass
headers, per-band quant/scale, trailers and patched channel/sample sizes. The
baseline-compatible version tag is 10.1.0. All size values are calculated from
actual newly generated data. No Windows header fragments are copied.

An encoder instance accepts 65,535 frames before a reset. This comparison
uses 1920×1080 BGRA8, CG709, progressive 4:2:2 p10 and quality 6. The older
FS3-Q2 fixtures retain their own byte checks. The 128-pixel SDK/CUDA output
is excluded from the Windows oracle. See [the six-profile report](P6_SIX_PROFILES_46.md)
for independent measurements of other qualities.

## API and commands

One encoder instance represents one serial sequence. It owns no external SDK
handles and uses aligned RAII plane storage. The returned sample is an owned
compressed byte vector. Callers of external SDKs must copy it into their aligned
input storage as demonstrated by the decoder test.

```cpp
#include <hypercine/filmscan3.h>
using namespace hypercine::standalone;
FilmScan3Encoder encoder;
// bgra points to complete 16-byte-aligned 1920x1080 BGRA storage.
auto first = encoder.Encode(bgra, bytes, stride);
auto next = encoder.Encode(next_bgra, next_bytes, stride);
// next.state.previous_sample_bytes == first.sample.size()
```

Default metadata is deterministic for reproducible fixtures, with a valid fixed
GUID/date/time and a progressing 30fps timecode. Applications may supply their
own typed `FilmScan3Metadata` (GUID 16, date 10, time 8, timecode 11 bytes). The
encoder constructs the records, padding and frame-unique UFRM itself. Tests that
inject the original Windows **variable values only** label this explicitly;
raw identity there is additional evidence, not a claim that the original Windows
file was generated by the Mac. No original NAS file is changed.

Use a clean checkout of the recorded source commit. Set `HYPERCINE_TIER_A`
and `HYPERCINE_SEQUENCE` to the two verified extraction roots outside Git.
Choose a new, empty `HYPERCINE_OUTPUT_DIR`. On this commit, point `TMPDIR`
at a temporary directory outside a Git checkout whose resolved name does
not contain the word `private`. [#799](https://github.com/louis-0hrs/HyperCine/pull/799)
covers the resulting test-only path collision.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DHYPERCINE_REFERENCE_CORPUS_ROOT="$HYPERCINE_TIER_A" \
  -DHYPERCINE_FS3_SEQUENCE_ROOT="$HYPERCINE_SEQUENCE"
cmake --build build --parallel 3
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64

# Use the version from the actual configured compiler.
export HYPERCINE_TEST_COMPILER='AppleClang 21.0.0'
verify_fs3() {
  report_name="$1"
  corpus="$2"
  shift 2
  python3 -B tests/validate_filmscan3.py \
    --probe build/hypercine_reference_probe --encoder build/hypercine_encode_filmscan3 \
    --corpus-root "$corpus" "$@" \
    --output-dir "$HYPERCINE_OUTPUT_DIR/run-$report_name" \
    --report "$HYPERCINE_OUTPUT_DIR/macos_filmscan3_$report_name.json"
}
verify_fs3 tier_a "$HYPERCINE_TIER_A"
verify_fs3 sequence "$HYPERCINE_SEQUENCE" --sequence
verify_fs3 sequence_injected "$HYPERCINE_SEQUENCE" --sequence --inject-metadata
verify_fs3 compatibility "$HYPERCINE_TIER_A" --ffmpeg "$(command -v ffmpeg)"
```

CMake reports an eight-digit fourth AppleClang field on this machine.
The pinned validator drops that field and returns `NOT_RECORDED` for the
whole label. The CLI runs used the verified compiler's three-field version.
The three linked reports record that shorter label. The separate
provenance fix is [#801](https://github.com/louis-0hrs/HyperCine/pull/801).
Each CLI run checked the encoder and probe file hashes before and after
execution. These are file identities, not executable snapshots.

The private Tier A ZIP contains 280 artifacts and is 86,987,753 bytes.
Its SHA-256 is `fdc9cd0e881db417e23423c8cd3f9f1e27161f2c946e40edfa2bcb8b56d58dcf`.
The 317,566,878-byte sequence ZIP has SHA-256
`9667d078ca54dccaf4f849f0136a5a8aae674c2c5e603e29b6cfc225aab21b06`.
All 482 listed checksums passed, including the 480 SDK/CUDA artifacts,
the original manifest and its schema. The archived sequence manifest
matches the initial import as parsed JSON. Its frame records match the
current manifest despite later changes to the quality metadata.
Keep source frames, packets, tool logs and archives outside Git.

Three controls used disposable copies. A missing artifact and a changed
manifest with stale provenance each failed before encoding. A changed
frame-0 quantizer with updated provenance failed after encoding. Each
exited 1 without a passing result or a published report.

## Regression tests and decoder boundary

The complete native Release run passed **256/256** tests in 340.21 s with zero
skips. A separate RelWithDebInfo build passed **15/15** focused CTests in
191.27 s. These included both original corpora and the external decode
checks. The aggregate lists the selected tests. Both builds reproduced
all 27 legacy Q2 packet lengths and SHA-256 values from
[the October baseline](validation/macos_variable_size_2026-10-15.json).

For the focused build, use the same options with `-B build-san`,
`-DCMAKE_BUILD_TYPE=RelWithDebInfo`,
`-DCMAKE_CXX_FLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer"` and
`-DCMAKE_EXE_LINKER_FLAGS=-fsanitize=address,undefined`. Build that directory
and run the tests below. Leak detection was disabled. The external tools
were outside the instrumentation.

```sh
ASAN_OPTIONS=detect_leaks=0:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
  ctest --test-dir build-san -C RelWithDebInfo --output-on-failure --no-tests=error \
  -R '^(windows_reference_inputs|filmscan3_(autonomous_manifest|sequence_manifest|actual_tier_a|actual_sequence|external_decode|planes_domain)|standalone_external_.*)$'
```

## Historical Windows comparison

Two small original Mac-produced samples (flat and gradient, 501,368 bytes total)
are committed under `tests/fixtures/macos-filmscan3/` with source/input/sample
provenance and SHA verification. These are generated by the autonomous API,
not the old reframe probe. Windows CPU CI builds
`test_filmscan3_windows_decoder` against the pristine GoPro SDK, sets actual
`TAG_CPU_MAX=1` through `CFHD_SetActiveMetadata`, and decodes each 1080p sample
into aligned YU64 twice with exact repeat equality. No packet bytes are patched
to force the worker setting. The SDK remains absent from Mac builds. A pending
or failed Windows run must not be relabeled as a decoder PASS.

The [October CPU receipt](https://github.com/louis-0hrs/HyperCine/blob/59483d955c661ae38ab8c27debcce2a8a684b2fa/docs/validation/macos_filmscan3_checks.json)
recorded 25/25 Release and 25/25 Debug sanitizer tests. Windows MSVC CI on
`a11fcdd548ef039d686489064c5719bc26582eb9` passed 6/6 tests including the
two-packet decoder check in [run 38696144395](https://github.com/louis-0hrs/HyperCine/actions/runs/38696144395/job/116293046294).
The [Windows receipt](validation/macos_filmscan3_windows_decoder.json)
remains unchanged. The December CPU runs did not execute a Windows decoder.
