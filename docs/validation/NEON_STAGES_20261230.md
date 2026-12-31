<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->

# Signed FilmScan 3 stages on Apple Silicon

**Result for [#65](https://github.com/louis-0hrs/HyperCine/issues/65)**.
The Mac scalar and forced NEON encoders agreed on **2,185,574,400 signed
samples** before quantization, on all 4,080 coefficient fingerprints and
on **136 complete packets**. A separate integer calculation in the test
checked every intermediate sample. The inputs are the public 16-frame
and 120-frame orders at 1920×1080. Each order starts with fresh sessions.

**Independent Windows intermediate comparison remains pending.**
The Windows manifests identify the inputs, tables, feedback and quantized
results. They do not contain signed pre-quantization dumps. This Mac test
cannot close [#23 M2](https://github.com/louis-0hrs/HyperCine/issues/23).
The shared arm64 block quantizer and host writer are common to both paths.
This measures correctness only. No ISA selection, admission or product
change, no GPU use and no speed claim.

| Order | Planes | Signed values | Negative values | L2 sums that differ from adding rounded taps |
|---|---:|---:|---:|---:|
| 16 | 960 | 257,126,400 | 26,625,875 | 1,743,594 |
| 120 | 7,200 | 1,928,448,000 | 145,940,866 | 9,087,671 |
| Total | 8,160 | 2,185,574,400 | 172,566,741 | 10,831,265 |

Every one of the 408 channel images exercised the rounding distinction.
For example, the lowpass of inputs 1 and 2 at level 2 is
`ceil((1+2)/4) = 1`. Summing the two rounded taps gives 2.

## Run without a private archive

Use a clean checkout on little-endian Apple Silicon. Measured on an M2 Pro,
16 GiB, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101, CMake 3.31.5,
Ninja 1.13.2, Python 3.9.6, FFmpeg and ffprobe 7.0. The base was
`77a5c97ef2b53bf36c428ec861a9d431ec6ab7ad`. The following blocks share one
Bash or zsh session. The standalone tests and manual diagnostic are
separate. No private corpus variables are required.

```bash
set -e
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_OPENCL=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64
ctest --test-dir build -C Release -j1 -L '^neon$' --no-tests=error --output-on-failure
```

Recompile only the two caller translation units with local names for
the six sites. The [observer](../../tests/macos_neon_stages.cpp) calls
the original functions from the same CPU-only libraries. The macros
must stay confined to their respective commands. The ordinary driver
and library objects never see them. CommonCrypto provides SHA-256 on
macOS. All paths printed by the shell should remain local.

```bash
set -e
out=$(mktemp -d)
f=(-std=c++17 -arch arm64 -O3 -DNDEBUG -Iinclude -Isrc -Itests)
libs=(build/libhypercine_standalone.a build/libhypercine_cpu_isa.a build/libhypercine_quality_state.a)
clang++ "${f[@]}" -DHyperCine_ForwardHorizontal26_CPU=ObserveScalarH \
  -DHyperCine_ForwardVertical26_CPU=ObserveScalarV \
  -DHyperCine_ForwardHorizontal26_NEON=ObserveNeonH \
  -DHyperCine_ForwardVertical26_NEON=ObserveNeonV \
  -c src/cpu/standalone_frontend.cpp -o "$out/wavelet.o"
clang++ "${f[@]}" -DConvertFilmScan3Bgra=ObservedScalarColor \
  -DConvertFilmScan3BgraNeon=ObservedNeonColor \
  -c src/core/filmscan3_backend.cpp -o "$out/backend.o"
clang++ "${f[@]}" -Wall -Wextra -Werror -pedantic-errors -c tests/macos_neon_stages.cpp -o "$out/driver.o"
clang++ "${f[@]}" "$out/driver.o" "$out/wavelet.o" "$out/backend.o" "${libs[@]}" -o "$out/macos_neon_stages"
python3 -B tests/test_macos_neon_stages.py
python3 -B tests/check_macos_neon_stages.py --plan > "$out/plan"
"$out/macos_neon_stages" < "$out/plan" > "$out/trace.csv"
python3 -B tests/check_macos_neon_stages.py --check < "$out/trace.csv"
shasum -a 256 "$out/plan" "$out/trace.csv"
```

A useful negative control is to omit the two caller objects. Even
matching packet bytes cannot make a run without observations pass.

```bash
set -e
clang++ "${f[@]}" "$out/driver.o" "${libs[@]}" -o "$out/unobserved"
rc=0
"$out/unobserved" < "$out/plan" > "$out/invalid.csv" 2> "$out/invalid.log" || rc=$?
test "$rc" = 1
test ! -s "$out/invalid.csv"
grep -Fx 'FAIL missing or unexpected dispatch' "$out/invalid.log"
```

## What is compared

The [checker](../../tests/check_macos_neon_stages.py) pins both source
manifests and both existing Mac receipts. With Git `core.autocrlf=true`
the two unpinned receipt checkouts changed by 1,630 and 11,615 bytes
respectively. The two local [LF rules](.gitattributes) now keep the
original byte digests across checkouts. The checker still rejects full
or partial CRLF substitutions. The 4,488-byte plan contains
only a pattern ID and a 32-byte input SHA-256 for each picture. It cannot
provide pixels, metadata, quantizers, rate control or a packet. Generate
the pattern at its archetype index with seed `0x1337beef`, then stamp the
sequence index. Check each BGRA digest before encoding and after each ISA.

Both encoders use the default deterministic metadata. Each call must
observe its chosen converter and 27 wavelet dispatches on the requested
route, with zero dispatches on the other route. The observer copies the
horizontal results at the two vertical inputs. At L2 this captures the
**rewritten lowpass**, after the first horizontal call has returned.
In the observer, signed planes stay in memory, in top-down row order.

Each row contains 170 ASCII fields, comma-separated with one LF.

| Columns, one-based | Meaning |
|---|---|
| 1–8 | Order length, frame index, input digest, limiter, previous packet bytes, overbitrate, packet bytes and raw packet SHA-256 |
| 9–80 | 36 quantizers then 36 scales |
| 81–110 | 30 coefficient FNV64 values in encoder order |
| 111–170 | 20 SHA-256 values per channel, in Y, Cr, Cb order |

Each plane digest uses contiguous little-endian signed 16-bit values
without padding. The 20 slots per channel are color, six L1 outputs,
prescaled L2 taps, six L2 outputs, six L3 outputs. Each set of six is
horizontal low, horizontal high, then vertical bands 0, 1, 2 and 3.
Band 1 is the low vertical result of the horizontal high plane. Band 2
is the high vertical result of the horizontal low plane.

The first sample difference reports sequence, frame, plane, stage, x,
y, plane-relative byte offset, expected and actual signed values.
Packet failures report the first byte offset, with −1 for a missing
byte. Offsets and frame indices are zero-based. The report is buffered
until both orders finish. A successful check also needs the pinned
whole-trace digest, all prior Mac packet digests, the SDK and CUDA
coefficient records, table entries and state. No metadata is masked in
the Mac-to-Mac packet comparison.

## Check shared mistakes

The test also derives each slot from the **previously verified** slots.
The color check floors each weighted uint8 component divided by 512
separately, adds the scaled bias and divides by four. The bounded input
domain makes clipping unnecessary here. Chroma uses the even horizontal
pixel. The wavelet check uses pair sums and differences. For pair `j`,
let `S[j]` be its sum and `D[j]` its first sample minus its second.

- Interior correction numerator is `S[j+1] - S[j-1]`.
- First and last numerators are `4*S[1] - S[2] - 3*S[0]` and
  `3*S[j] - 4*S[j-1] + S[j-2]`.
- Highpass is `D[j] + floor((numerator + 4)/8)`, saturated to int16.
  Lowpass uses the saturated sum. Only L2 horizontal highpass uses
  individually rounded taps. Its lowpass rounds the original sum once.
  The model implements the signed divisions with quotient and remainder.

In an initial two-frame negative control I changed the second NEON
capture to −32768 at byte 1462 of the Cb L2 horizontal high plane.
The first error was x=11, y=3, expected 0. No result rows were emitted.

A further control changed the **same** middle sample in both captures,
one slot per trial. With only pairwise and L2 rounding checks, 51 of
60 changes escaped the direct comparison, three surfaced at a later
stage and six reported the changed value. The whole-file digest is a
separate check. With the integer model all 60 were localized correctly.

## Separate cross-checks

These local checks verified the measurement before pinning the trace.
The public run above is self-contained.

- An arithmetic program with no codec linkage or codec headers consumed
  one hash-checked BGRA frame at a time. It used exact binary fractions
  and explicit floor and ceiling with automatic vectorization disabled.
  The same declared color coefficients and wavelet rules were used.
  All 8,160 signed-plane digests matched, from −2,997 through 13,936.
  It also counted the negatives and different L2 roundings in the table.
  The 16 retained BGRA inputs matched the regenerated bytes. The other
  120 generated frames matched their recorded input digests.
- The separate archive run checked the selected artifacts in
  `HYPERCINE_REFERENCE_CORPUS_ROOT` and `HYPERCINE_FS3_SEQUENCE_ROOT`.
  Both original and separately normalized files were checked for both
  SDK and CUDA, including 30 framed payloads per packet. The existing
  `hypercine_reference_probe diagnose-sdk-replay` reproduced 5,304
  signed-plane hashes (color and 12 vertical bands per channel) and
  4,080 quantized fingerprints. The diagnostic used the manifest
  quantizers. Reframing its entropy with each parsed reference header
  reproduced all 4,080 band records for each origin. This checks payloads
  separately from the independently generated Mac headers.
- A temporary fault build rejected **283/283** cases at the expected
  checks with exit 1 and empty stdout. These included 180 one-sided
  signed differences, 66 shared differences, 25 state, packet, table,
  input, propagation, layout and dispatch defects, nine bad arguments or
  plans, and three missing observer bindings. Unchanged controls before
  and after the fault series each reproduced the full report. Substituted,
  shortened and extended packets all reported the first bad byte.
- [Portable controls](../../tests/test_macos_neon_stages.py) passed
  **7/7** on Python 3.9.6 and 3.12.16, normal and optimized. A further
  check with optimized Python 3.12 changed every actual intermediate
  digest independently, preserving valid hex, and rejected all 8,160
  changes plus 1,904 prefix changes and ten invalid CLI cases.
- A separate build with automatic loop and SLP vectorization disabled
  in the caller, observer, color and wavelet objects kept the explicit
  NEON intrinsics and reproduced the trace. An x86_64 observer compile
  failed at the intended architecture guard.

## Native runs and artifact identity

The strict CPU-only Release gate passed **266/266** in 347.90 s with
no skips. The eight `neon` tests passed separately in Release (6.42 s),
ASan + UBSan (28.97 s) and TSan (122.10 s). Replaying the three blocks
above included a second serial Release pass (8/8 in 4.23 s). The manual
observer produced the same 643,844 bytes in the original Release run,
the recipe replay and both sanitizer builds. The separate Release
`leaks -quiet --atExit` check reported zero leaked bytes.

For sanitizer reproductions use separate builds of the same libraries
and observer objects. For ASan and UBSan, add `-fsanitize=address,undefined`,
`-fno-omit-frame-pointer` and `-fno-sanitize-recover=all` to the CMake
C++ flags and to `f`. Use `ASAN_OPTIONS=detect_leaks=0:halt_on_error=1:quarantine_size_mb=32`
and `UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1`. In another build
use `-fsanitize=thread -fno-omit-frame-pointer` instead and
`TSAN_OPTIONS=halt_on_error=1:exitcode=66`. Update `libs` for each build.
Run the eight labeled tests and the observer under each configuration.

| Artifact | SHA-256 |
|---|---|
| Input plan | `0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777` |
| Release observer | `2679cad194da2bb66d8406367567fbab8e66aabb58f52d4db506995bbaca83bf` |
| Signed trace including packet records | `c49fb09e862ccd3146129dc591b46d1bae1bbc687f8217806346795b72fb3a94` |
| Separate arithmetic executable | `8f85aa2754986165514f665b9a31468e0b2706687cb616882aa5460329139423` |
| Existing diagnostic executable | `0889f742092cf579b2a892b31ffe9ed72325d0f8c179234197a6e8e6955341a2` |
| Arithmetic and diagnostic observations | `96ee6b5ead9b6df39d00803d34bc30dcf68473ad0ecea3a637ea7a75e97ce974` |
| 283 fault results | `3cc074dfbb7f45c2ff1e96534cea50cd55f17b552f989090d8fe16fd3f44234d` |
| Strict Release JUnit | `e5c118414107695c77bd64a94dd4910092b89a377fd0bf33a7d73932d628cf4a` |
| Serial Release JUnit | `a056f7862304cbab6078c3c95cd6a350feacb044f760b4f429db40629356f0ee` |
| ASan and UBSan JUnit | `011e9402a737081fa8fba78ecf8d22dfd2756fe2e62f8290ec8860781221250d` |
| TSan JUnit | `a6cb31dcc28be33136e6ef0edf4d51ee7782c15a4d2cdceaae5f8d582320a177` |
