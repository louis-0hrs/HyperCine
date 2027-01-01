<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# P7.A · Native CPU results for the public SDK AVI

> **Superseded on 31 December 2026.** The CpuHost profile now admits the
> public AVI (#898); the [admission observation](public-native-admission-20261231.md)
> replaces this refusal with a pixel comparison. The 30 December rows
> below remain the record of the pre-admission parser on Apple M2 Pro.

[Issue #47](https://github.com/louis-0hrs/HyperCine/issues/47) · 30 December 2026 · Apple M2 Pro, macOS 26.5.2 arm64

**Native AVI output remains BLOCKED.** The opt-in CpuHost decoder produced
**0 of 24 pictures at each resolution**. The success exit of this optional
audit means the refusal and the separate recovery check reproduced. If a
new decoder accepts these packets, review its outputs and replace this
observation with a pixel comparison against an independently qualified
reference. Do not retain a refusal as a product requirement.

| Input and stage | Result per run |
|---|---|
| Unchanged `upstream/Example/videos/CFHDsample422.AVI` | 6,869,096 bytes, 24 distinct video packets, 6,864,404 bytes of payload |
| FFprobe 7.0 packet identity | 24/24 sizes, hashes, timestamps, durations and flags matched the [public fixture](public-sdk-fixture.json) |
| FFmpeg 7.0 `cfhd` | 24/24 ordered 1920×1080 YUV422p10LE outputs matched the same fixture, 23 distinct frames |
| `ParseCineFormSampleValidated` with offset 24 | 24/24 accepted, 30 band descriptors each |
| `ParseCineFormCpuHostSample` | 24/24 returned `InvalidSample` |
| CpuHost Full, Half, Quarter, Eighth | 96 failed tickets, no output |
| Independent 128×128 Windows control, Full | 97 recoveries on the same slot, 3,178,496 exact p10 comparisons |

## First observed boundary

At offset 32 of **every packet payload**, the big-endian tag and value
are `00 47 00 78`, input format **+71, 120**. The current [CPU profile
check](../../../src/core/decode_parser.cpp) only skips tag 71 as
optional-signed metadata before the channels. The positive form enters the
`invalid CPU advisory tag` rejection. An isolated diagnostic using the same
`ParseSample` checks with the optional error string enabled returned that
first diagnostic on all 24 originals. The committed probe uses the regular
parser entry points, verifies the bytes at that offset and checks the public
API independently.

The accepted [Windows control](../../../tests/fixtures/windows-oracle/control.cfhd)
has `ff b9 00 0c` at offset 32, **−71, 12**. Changing only that tag to
`00 47` in memory reproduced `InvalidSample`. Restoring the original
control gave the exact [SDK p10 picture](../../../tests/fixtures/windows-oracle/control.sdk-p10).
No AVI packet was altered to try to obtain a picture. The tag observation
does not establish that ignoring the field would be safe or sufficient.
The [subsequent inventory](https://github.com/louis-0hrs/HyperCine/issues/47#issuecomment-8216226608)
also found **−93, 0** (encoded channel number) at offset 96 in all 24
originals. The parser stops at +71 before it reaches that field.
[Separate control copies](https://github.com/louis-0hrs/HyperCine/pull/839#issuecomment-8216204672)
with −93, 0 inserted before the sample-size tag returned
`UnsupportedEncodingMode`. The same insertion with −80, 0 succeeded.
Both fields need profile review. Other limits may follow.

## Isolating the input format and video channel fields

The separate `--verify-fields` experiment uses **only the accepted 128×128
Windows control** and its saved Full SDK picture. The verifier stages
74,720 bytes. No AVI data enters this mode. This is a measurement of the
current parser. The original AVI still has **0/24** native pictures at
each resolution.

The [frozen header writer](../../../upstream/Codec/codec.c#L1410-L1429)
uses the positive input-format tag for formats at or above the
[threshold of 100](../../../upstream/Codec/color.h#L119-L132). Value 120
names RGB48. The coded representation has its own field, +84, which is
1 (YUV 4:2:2) in the control and the public AVI.
The [encoder](../../../upstream/Codec/encoder.c#L7548-L7556) can emit
an encoded channel number without a count. In particular, the
`ignore_overrides` branch can emit index zero. Neither zero nor the
absence of a count proves the source was mono. These observations
explain why the fields need separate review.

The manual probe varies the tag and value at byte 32 in memory copies
of the control. It then inserts zero, one or two whole words at byte 96,
before the sample-size word. The counted suffix and all channel data
remain intact. The repeated −80 quality hints control for the extra
length. The channel fields −92 and −93 denote count and index.
The probe checks the strict parser and requests Full, Half, Quarter
and Eighth from the public CpuHost decoder on each combination.

| Words inserted as signed tag/value | Cases per input format | −71/12 and −71/120 | +71/12 and +71/120 |
| --- | ---: | --- | --- |
| None, one −80/0, two −80/0 | 3 | Ready | InvalidSample |
| −93/0 or −93/1 | 2 | UnsupportedEncodingMode | InvalidSample |
| −92/1 or −92/2 | 2 | UnsupportedEncodingMode | InvalidSample |
| −92/1 with −93/0, or −92/2 with either index | 3 | UnsupportedEncodingMode | InvalidSample |

Across 40 combinations and 160 requests per process, 24 decoded, 80
returned `InvalidSample` and 56 returned `UnsupportedEncodingMode`.
All six accepted Full results match the SDK control. The 18 reduced
results match the original control decoded at the corresponding stop
in the same process. These are local repeatability comparisons.

Each failed ticket must give the same error on poll and wait, expose no
host or device picture and hold the single slot until release. A second
release must fail. All 136 immediate Full recoveries matched the original
SDK picture, **4,456,448** active values. The released ticket stayed
unreadable during reuse. No header edit to an AVI sample, policy change
or new SDK decode was needed.

Use the Apple build below and its verified `P7_SHA`. The two commands
are independent. Each checks both the executable and the staged input,
runs twice in fresh processes and requires an exact bounded report.
Review the individual field rows before changing the expectation.

```sh
set -eu
suite=tests/macos_decode_portability
for opt in -B -BO; do
  python3 "$opt" "$suite/test_native_boundary.py"
  python3 "$opt" "$suite/check_native_boundary.py" --verify-fields build/p7_public_boundary "$P7_SHA"
  python3 "$opt" "$suite/check_native_boundary.py" --verify-refusal build/p7_public_boundary "$P7_SHA"
done
```

The field report has 1,551 bytes with LF endings and SHA-256
`53d8299f9710264763f1d95334fe655682c575dcf113f7b9371509cc0ac9f081`.
Measured on M2 Pro, macOS 26.5.2, AppleClang 21, using the CPU libraries at
`f65855deb359397cc5fcb328e7540f54d7922df6`. The eight manual
tests passed with CPython 3.9.6 and 3.12.16 in ordinary and optimized
mode. Arm64 Release, arm64 ASan/UBSan and x86_64 Release under Rosetta
gave identical field reports and retained the original AVI result.
Additional local controls caught all 25 altered or incomplete staged
inputs and a one-bit change at every report byte. These observations
add no automated CI requirement.

## Matched Full reference

The [Windows SDK observation](https://github.com/louis-0hrs/HyperCine/issues/47#issuecomment-8215937066)
covers these exact 24 packets. Two fresh-process passes and two persistent
sessions agreed on every active byte after converting Full YU64 to tight
top-down Y/Cb/Cr p10LE. The [separate calculation](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8215707090)
shares the literal codebook and matched all **99,532,800 active values**.
The [Apple calculation](https://github.com/louis-0hrs/HyperCine/issues/47#issuecomment-8216226608)
matched the Windows SHA-256 over 199,065,600 bytes. This cross-host
comparison used digests. CpuHost produced no native AVI pictures to
compare. The Full observation supplies no reduced-resolution reference.

The [CpuHost picture study](../CPU_HOST_PICTURE.md) and the [separate
Mac replay](https://github.com/louis-0hrs/HyperCine/pull/829#issuecomment-8205323697)
cover different packets. The replay measured 336 HD inputs at four
resolutions, with six UHD inputs outside that profile. FFmpeg remains
a separate interoperability observation. The implementation and safety
decisions in #13, #14 and #16 remain separate.

## What the optional audit checks

The [driver](../../../tests/macos_decode_portability/check_native_boundary.py)
pins the manifest, original media and both control files. It checks the
24 adjacent `00dc` chunks between `movi` and `idx1` in this one file
against the ordered FFprobe sizes and hashes. The native input is the
original control, its SDK p10 pixels and 24 little-endian uint32 lengths
each followed by the corresponding original payload. Two fresh processes
receive separate temporary copies. Each has a 30 s bound, a 256 byte
stdout limit and zero allowed stderr bytes. The executable digest is
checked before starting and after each run.

The [native probe](../../../tests/macos_decode_portability/native_public_boundary.cpp)
requests one worker and one slot, planar top-down 10-bit Y/Cb/Cr, BT.709
VideoSystems. Each refusal must return a ticket with `Failed` and
`InvalidSample` on both poll and wait. Resubmission must be busy until
release, and release must succeed exactly once. After each of the 96
refusals and the changed control, the original control must get a fresh
ticket on that decoder.
The old ticket must have no output. All 32,768 active values per recovery,
including the last chroma sample, must equal the fixed SDK control.
The count covers repeated checks of **one** positive picture.

For a failed ticket, after release, during reuse by another ticket and
after releasing the recovered picture, each output getter must return
false and replace the entire object with its defaults. The audit seeds
both parts of the ticket, counts, dimensions, precision, all three plane
addresses and layouts, host resolution, device number, format, orientation,
matrix, range and readiness event. The pointer sentinels refer to aligned
local storage. No device handle is created or used.

## Windows byte checks

On MSVC x64 Release the [original checkout and probe](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8215495942)
exposed two independent line-ending conversions. With Git
`core.autocrlf=true`, the JSON expanded from 25,825 to 26,701 bytes.
The [directory rule](.gitattributes) now preserves this one index exactly.
The Windows C runtime also expanded two LF bytes on stdout to CRLF.
The probe now selects binary stdout on Windows. The driver still requires
the same **93 bytes** and the same JSON digest.

Use a fresh checkout, x64 MSVC developer PowerShell and the CPU-only
standalone Release configuration below, omitting the macOS architecture.
With the `hypercine_decoder` target built in `build`, run from the root.

```powershell
$test = 'tests/macos_decode_portability'
cl.exe /nologo /std:c++17 /O2 /DNDEBUG /EHsc /MD /W4 /Iinclude `
    /Fobuild/p7.obj /Febuild/p7.exe "$test/native_public_boundary.cpp" `
    build/hypercine_decoder.lib build/hypercine_decode_core.lib
if ($LASTEXITCODE) { throw 'probe build failed' }
$pin = (Get-FileHash build/p7.exe -Algorithm SHA256).Hash.ToLowerInvariant()
foreach ($opt in '-B','-BO') {
    python $opt "$test/test_native_boundary.py"
    if ($LASTEXITCODE) { throw 'portable controls failed' }
    python $opt "$test/check_native_boundary.py" --verify-refusal build/p7.exe $pin
    if ($LASTEXITCODE) { throw 'native observation changed' }
}
```

## Reproduce

Codec base `d0f57f3581c2762df200f836e0822917f93ad7e3`, tree
`f298cf377c1c3bc46d3c355614b6e9a72c60820a`. Use the audit sources next
to this report. Native AppleClang 21.0.0.21000101, CMake 3.31.5, Ninja
1.13.2, CPU-only Release with required external decode. The eight focused
tests include the existing P7 fixture, host picture and reduced reference
checks. The refusal probe runs separately and adds no CTest gate.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_OPENCL=OFF \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
ctest --test-dir build -C Release --no-tests=error --output-on-failure \
  -R '^(cpu_host_picture|cpu_host_picture_reduced|cpu_host_encoder_packets|test_decoder_cpu|reduced_decode_reference|p7_.*)$'
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py --build-dir build --system Darwin --machine arm64
clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror -pedantic-errors -Iinclude \
  tests/macos_decode_portability/native_public_boundary.cpp \
  build/libhypercine_decoder.a build/libhypercine_decode_core.a \
  build/libhypercine_cpu_isa.a build/libhypercine_quality_state.a -o build/p7_public_boundary
shasum -a 256 build/p7_public_boundary
```

Verify the build and set `P7_SHA` to its SHA-256. A changed input,
executable or observation should stop the audit.

```sh
for opt in -B -BO; do
  python3 "$opt" tests/macos_decode_portability/test_native_boundary.py || exit 1
  python3 "$opt" tests/macos_decode_portability/check_native_boundary.py \
    --verify-refusal build/p7_public_boundary "$P7_SHA" || exit 1
done
```

## Local checks and identities

- Release **8/8** focused in 4.10 s and **266/266** strict in 345.16 s,
  no skips. Python 3.9.6 and 3.12.16 passed **4/4** portable controls in
  both modes. The observed
  refusal reproduced in both native processes in all four invocations.
- Release and ASan/UBSan each rejected nine changed input streams. Cases
  covered the control tag, first and last control pixel bytes, excessive
  size, first and last AVI packet tags, missing packets, final truncation
  and a trailing byte. Clean input succeeded before and after each set.
  Four malformed CLI invocations gave a fixed diagnostic without paths.
  LeakSanitizer was disabled. A separate Release `leaks --atExit` run
  reported zero leaks.
- A local test double retained one field at a time in each output or
  reset just the plane count. Across four ticket states this gives
  (19 host fields + 24 device fields + two count-only variants) × 4
  = 180 substitutions. The first audit detected 8. The revised audit
  detected **180/180**. Unmodified controls passed before and after each
  series. The decoder sources in the checkout stayed unchanged.
- A separate Linux GCC 14.2.0 Release build produced the probe. Focused
  CTest passed **8/8** and the full suite **267/267** with `TMPDIR=/tmp`
  (`-j8`, 158.45 s); Python 3.13.5 and 3.12.13 passed **4/4** portable
  controls in both modes and verified the two-process refusal. Resetting
  only `plane_count` and returning false in either getter, one at a time,
  made the probe exit 1; restoring the source reproduced probe SHA-256
  `0a078d6c2c58d384660788316a762f84335a536644d9fc3b8c0289b3de2ad8d7`.

| Artifact | SHA-256 |
|---|---|
| Public AVI | `18baa60e401a9ebddddb5691d1c23c48ab1e26bc6f6cbc1aaa5b00869a2ccb44` |
| Public JSON index | `9779aad17186a11ed3a9c54b275687453367c38a36c28f3389be27dc32e5f902` |
| Windows control | `2d9d57e3bd9334eca6e9a2e26b27df8a05555ee910bc673cdf0bd44a2671e411` |
| Windows SDK p10 | `816499be6629179393e20af57e066a295c909a03d3dcc9326ab9568dfce48d75` |
| Temporary native input, 6,939,220 bytes | `a192c3c71e78cecab52a878890150c1c2d81765e20371253ec2ad462061ca2dc` |
| Release probe | `838a055b8e707dd3535029845d6284eb196097bf69bfbf4bdca83d82bb0a46f6` |
| ASan and UBSan probe | `aa557c242c2f1d0a519df0f20f7452dcdef7529c9b5d9f0420cea2105b120127` |
| Focused JUnit | `356f35c0c06e6aab4194706d20f76b681dcaaf5d63b3e84ccd6480d3ff9f346a` |
| Strict JUnit | `b65465c636ec26adf7f8b7e41190c1b6e62ed2db44ea70599015d7fabb4db5a4` |
