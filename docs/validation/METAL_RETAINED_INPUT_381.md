<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Two retained Metal inputs and the CpuHost pictures (#381)

The original 1920×1080 BGRA8 inputs for both
[committed packets](../../tests/fixtures/macos-filmscan3/manifest.json)
were available in the private six-profile archive. The full-resolution
pictures have **measured differences** from those inputs. At Full, Half,
Quarter and Eighth, CpuHost agreed exactly with separate inverse arithmetic
on **11,016,000 active values** across the two packets.

The compatibility matrix requires committed comparison bytes. Its Metal
row stays `NOT_OBSERVABLE`. The two original inputs and the decoded images
remain private. The [November report](METAL_PACKET_CAPTURE_381.md) retains
its original provenance limitations. No general decoder, application,
SDK or VC-5 qualification follows from this check.

## Which bytes the hashes describe

Both the source and converted image occupy 8,294,400 bytes. The two
representations have different hashes. The fixture name `flat` does not
mean all samples are constant. Its converted luma spans 118 through 871.

| Frame | Bottom-up BGRA8 SHA-256 | Top-down p10 SHA-256 |
| --- | --- | --- |
| 0, flat | `760ea8d69feb7f0d9bc12a2ebcc0d4ed037deea9c85391e289021b4ce4bd74b9` | `41c87838f4ab6b932a8a25d626a24fc86bd37f24c21731880c538228f6d399f6` |
| 3, gradient | `b1a98238671a4911a493c980a7f42edd65ba2c1326e6afa64e6839759071ee57` | `d7ffaa4bc3309a5649c4ccf4cefdc961ba38b8a5e647d961aa9017da3ba18e06` |

The [driver](../../tests/compatibility/metal_picture.py) authenticates
the transfer index before selecting the two input rows, checks each
snapshot against its exact length and SHA-256, and converts it with
integer tables. CG709 uses the first pixel in each adjacent horizontal
pair for chroma and ignores alpha. This describes the source conversion.
It does not establish a chroma location from the packet. Picture order is
Y, Cb, Cr with 10-bit video code values in little-endian 16-bit words,
tight pitches of 3840/1920/1920 bytes at Full. The CPU request uses BT.709
VideoSystems. No display transform, color rescaling or external active metadata
was applied.

## Source comparisons

Each entry gives **differing values / maximum absolute error / sum of
squared errors**. There are 2,073,600 Y values and 1,036,800 per chroma
plane. Frame PSNR uses peak 1023 and all 4,147,200 samples. The native
check also requires more than 35 dB on every component. No source PSNR
is inferred for reduced pictures.

| Packet | Decoder | Y | Cb | Cr | PSNR, dB |
| --- | --- | ---: | ---: | ---: | ---: |
| flat | CpuHost | 20390 / 8 / 70021 | 6751 / 5 / 14891 | 7092 / 5 / 17478 | 76.272487 |
| gradient | CpuHost | 857602 / 6 / 893004 | 456497 / 5 / 572103 | 411997 / 4 / 445330 | 63.563735 |
| flat | FFmpeg 7.0 | 22412 / 9 / 80286 | 8001 / 6 / 19341 | 7913 / 6 / 21752 | 75.533627 |
| gradient | FFmpeg 7.0 | 981265 / 7 / 1201347 | 598095 / 5 / 971242 | 493441 / 4 / 561419 | 62.007065 |

The external compatibility check matched both
[historical macOS capture hashes](metal-filmscan3-ffmpeg.json) and
reproduced their PSNR from the original source bytes. Against the actual
CpuHost output, FFmpeg differed on 23,960 values for flat (maximum 3)
and 1,499,589 for gradient (maximum 2). The driver verifies these differences separately on each plane. FFmpeg serves only as an interoperability candidate.

## Derivation of the native regression values

Measurement base `77a5c97ef2b53bf36c428ec861a9d431ec6ab7ad`, tree
`b50e6ffdb552dfdbf7b8ecf4b5314a5e9c52c592`. Apple M2 Pro, macOS 26.5.2
arm64, AppleClang 21.0.0.21000101, CMake 3.31.5, Ninja 1.13.2.

- For the original-input experiment I used the FilmScan 3 16-frame HD
  group with transfer index SHA-256
  `2343a5efae40590de81cc87b275fce382cc59565f3ae4689f21cc83f48218205`.
  I replayed **frames 0 through 3 in sequence**. Inputs 1 and 2 preserve
  state before gradient. I supplied 45 bytes of GUID, date, time and timecode
  from each committed packet and the corresponding archive values for
  frames 1 and 2. CPU BGRA, audited Metal BGRA and audited Metal native
  p10 reproduced both committed packets and both intervening archive
  packets byte-for-byte, with identical traces. Each archived counterpart
  of frames 0 and 3 differs from its committed sample at 32 byte positions,
  all inside those metadata fields. No packet was edited.
- The [separate inverse](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8204584129)
  read **the two committed packets**. It used
  [bounded framing](../../tests/reference_sample.py), verified the wire
  quantizers and matched all 30 framed payload hashes per packet.
  The arithmetic used the independent `Symbols`, `ReadBand` and `Expand`
  functions from [the encoder-packet test](../../tests/test_cpu_host_encoder_packets.cpp),
  including exact binary fractions and floor rounding. The codebook data
  are shared. No production decoder object was linked to the arithmetic
  executable. Its SHA-256 was
  `d87d717dfc918045f01d276ff27490e45bd51e2c01c40dd1cdaf78a4430a793c`.
  These are regression expectations for this progressive legacy CFHD
  profile. They do not constitute an independent standards implementation.
- The full ordered Eighth, Quarter, Half, Full output for frame 0 then
  frame 3 had SHA-256
  `da08013d15f69715858b978348634f72e1fdfb3d905b4b72de26ba4839962813`.
  The public check uses eight individual hashes from this reconstruction.
  It reruns the native decoder without invoking the private reference
  program or an encoder. The [binary child](../../tests/compatibility/metal_packet_probe.cpp)
  receives only the two staged packets. Each of two processes requests
  one CPU worker and reuses a single decoder slot for two complete passes.
  It checks tickets, dimensions, alignment, pitches and release before
  returning tight samples. Only complete, identical passes are accepted.
- Private measurement SHA-256
  `e4d5a44630fc4771096ece8f54dc8d3085f146c02f650e3a25bd9ce5e0cf3184`.
  The [six-profile control](https://github.com/louis-0hrs/HyperCine/issues/46#issuecomment-8207892360)
  used the separate SDK metadata for all frames and matched the two
  reconstructions at Full. No Windows decoder was run here.

## Reproduce

The first check needs no private corpus. The commands below reproduce
the Apple Silicon build settings from the repository root. Configuration
requires FFmpeg and FFprobe. Metal can be disabled for the CPU replay.
Use the SHA-256 of your own trusted local build, which can vary with
compiler and flags.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DHYPERCINE_ENABLE_OPENCL=OFF
cmake --build build --parallel 3 --target hypercine_decoder
clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror -pedantic-errors -Iinclude \
  tests/compatibility/metal_packet_probe.cpp build/libhypercine_decoder.a \
  build/libhypercine_decode_core.a -o build/metal_packet_probe
probe=build/metal_packet_probe
pin=$(shasum -a 256 "$probe" | cut -c1-64)
audit=tests/compatibility/metal_picture.py
python3 -B tests/compatibility/test_metal_picture.py
python3 -B "$audit" --native "$probe" "$pin"
```

With the authorized original corpus in `HYPERCINE_QUALITY_ORACLE_ROOT`,
the following command additionally checks both BGRA inputs, the converted
p10 hashes, native component errors and PSNR floor.

```sh
python3 -B "$audit" --retained "$probe" "$pin"
```

For the additional historical interoperability comparison, use the
trusted FFmpeg 7.0 build below. The command also runs the retained check.
Each packet is wrapped in a one-frame CFHD AVI at 25/1, solely for transport.
The decoder receives thread requests 1 and 4 in separate processes, with
one rawvideo output thread. A single picture cannot establish concurrency.

```sh
ffpin=326895b16940f238d76e902fc71150f10c388c281985756f9850ff800a2f1499
python3 -B "$audit" --interop "$probe" "$pin" "$(command -v ffmpeg)" "$ffpin"
```

## Validation on Apple Silicon

- Release probe SHA-256 `8275100ada62f9b1cd532ec8774fbabe618c2d63428a32cb5c6452a2fba8b858`.
  ASan and UBSan probe SHA-256 `04294cdda54c1cd6c88d2bfedc90b671c206d0ebaa589f99eacd86a40e96a53e`.
  LeakSanitizer was disabled. A separate Release `leaks --atExit` check
  reported zero leaked bytes.
- The eleven focused CTests (compatibility matrix, Metal capture,
  CpuHost, Metal profile matrix and external Metal decode) passed in
  204.80 s. JUnit SHA-256
  `a0db41a5fdf53c6bb926e8a5dcc825a642efcceaace258d35f275e2e0d29aca2`.
- Python 3.9.6 and 3.12.16 passed the eight portable controls in both
  normal and optimized mode. All three replay modes passed in each
  configuration. The instrumented binary passed the complete interoperability
  check in all four configurations.
- A separate local series exercised **60/60** failure cases in each
  build. Cases included short, reordered and malformed packets, changes
  at both ends of all eight pictures, swapped chroma at every resolution,
  altered repeats, missing or linked retained inputs, changed index bytes,
  process errors and invalid invocations. Unchanged controls before and
  after produced the same bytes. Failure diagnostics contain no input paths.
