<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# Full p10 comparison for the public 24-packet AVI

> **Later status · 31 December 2026.** The "zero pictures" sentence below
> describes the pre-admission parser; see the [admission observation](macos-decode-p7/public-native-admission-20261231.md).

[Issue #381](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8215707090)
needed a matched expectation for the [P7.A refusal](https://github.com/louis-0hrs/HyperCine/pull/839).
The original Windows Full YU64 observation agrees with a separate arithmetic
reconstruction at **99,532,800 active values across 24 pictures**. The
[CpuHost check](https://github.com/louis-0hrs/HyperCine/issues/47#issuecomment-8215937066)
still produces **zero** pictures at each of its four resolutions. No parser
change or eligibility decision follows from this result.

## What was measured

- Unmodified `upstream/Example/videos/CFHDsample422.AVI`, 6,869,096 bytes.
  All 24 packets have distinct SHA-256 values, sum to 6,864,404 bytes and
  carry input format +71 with value 120 at packet offset 32. The
  [checker](../../tests/decoder_differential/check_avi_p10.py) uses the
  [original packet index](macos-decode-p7/public-sdk-fixture.json) at its
  pinned Git bytes. It uses no earlier decoded frame as an expected picture.
- [Windows observation](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8215621623)
  at `16347621a8c88fe94fb69df13f4d16b7f27a80f4`. Two passes in fresh
  processes (one per packet) and two persistent sessions gave identical
  active bytes at each index. Indices 15 and 18 coincide, leaving 23 distinct
  pictures. A separate 128×128 control matched all 65,536 retained bytes.
- The [existing dumper](../../tests/decoder_differential/sdk_dump.cpp)
  requests Full YU64 and no decoding flags. It uses original metadata,
  CPU maximum 1, process path 0xffff, YUV 2, RGB 1 and filter 0. Actual
  internal worker count is unobserved. It configures the first packet of
  each session. Fresh outputs reported 7680-byte pitch. The conversion reads
  Y0, Cr, Y1, Cb words, shifts right six and stores tight top-down planes in
  Y, Cb, Cr order. Each file contains 1920×1080 luma and two 960×1080 chroma
  planes, unsigned 10-bit values in little-endian 16-bit words, 8,294,400
  bytes in total. No resampling, display conversion or range remapping.
- The [reference reader](../../tests/reference_sample.py) locates the
  720 bands. Each record carries the original packet followed by 30 sets
  of six little-endian 32-bit fields for subband, width, height, quantizer,
  payload offset and byte count. The packet length is a 32-bit prefix.
  The checked record digest binds the exact geometry and tag values.
- The [separate comparison](../../tests/decoder_differential/avi_p10_arithmetic.cpp)
  uses the same 4,301-byte block from `Symbols` through `Expand` as the
  [336 HD calculation](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8204584129).
  Preparation extracts that exact block from the Git blob of
  [the encoder-packet test](../../tests/test_cpu_host_encoder_packets.cpp).
  A changed block stops preparation. The calculation reads a prefix
  dictionary, restores the signed lowpass with the existing +4 adjustment,
  reconstructs nonzero details with the packet quantizer and computes
  inverse stages using exact binary fractions in double precision. It
  clips the Full result to 0 through 1023. The literal codebook is shared.
  No product decoder or SDK library is linked into this executable.

The comparison covers 3,523,451 nonzero details and all 72 active planes.
It does not qualify host color interpretation, chroma siting, reduced
resolutions, arbitrary metadata, other decoder versions, GPU paths or
SMPTE VC-5. A matching file alone cannot prove which program produced it.

## Two separate profile constraints

On all 24 packets the general parser returns 30 bands. The [CpuHost
rules](../../src/core/decode_parser.cpp) stop first at the positive
input-format tag. The [independent parser controls](https://github.com/louis-0hrs/HyperCine/pull/839#issuecomment-8216204672)
also isolate a second constraint. The offsets below are zero-based from
the start of each original packet.

| Byte | Signed tag and value | Legacy declaration |
|---:|---|---|
| 32 | +71, 120 | [Input format](../../upstream/Codec/color.h#L119-L131), RGB48 |
| 36 | +84, 1 | [Encoded format](../../upstream/Codec/codec.h#L466-L469), YUV 4:2:2 |
| 96 | −93, 0 | [Encoded channel number](../../upstream/Codec/codec.h#L350-L354), index 0 |

Input and encoded formats are separate fields. The packet header before
the first lowpass contains no tag 92. [HyperCine's encoder wrapper](../../src/core/phase3a_encoder.cpp#L643-L647)
also has paths that write a channel number without a channel count.
Neither the number zero nor the absence of a count proves the source
was mono. The observations describe these packets only.

On memory copies of the separate accepted Windows control, changing the
value of −71 to 120 preserved acceptance. Using +71 with that value
returned `InvalidSample`. Inserting −93, 0 immediately before the sample
size tag on either accepted variant returned `UnsupportedEncodingMode`.
A same-length −80, 0 insertion on the original control preserved acceptance.
These controls used the unmodified parsers. The decoder owner still needs
to assess both fields and metadata semantics. No assertion is made that
ignoring either field would be sufficient.

## Reproduce on Windows

Use x64 MSVC developer PowerShell at the repository root with Git, Python,
CMake and Ninja. Set `$private` to an existing approved private working
directory outside the checkout. Use new build, input and picture
directories. Verify each command's exit code. Keep the generated files and
raw logs private.

```powershell
$fixture = Join-Path $private 'avi-input'
$pictures = Join-Path $private 'avi-full'
$suite = 'tests/decoder_differential'
python -B "$suite/check_avi_p10.py" prepare "$fixture"
cl.exe /nologo /std:c++17 /O2 /MD /EHsc /DNDEBUG /W4 /WX /Iinclude /Isrc/core `
    "/I$fixture" "/Fo$private/avi_p10.obj" "/Fe$private/avi_p10.exe" "$suite/avi_p10_arithmetic.cpp"
$probe = Join-Path $private 'avi_p10.exe'
$pin = (Get-FileHash $probe -Algorithm SHA256).Hash.ToLowerInvariant()
```

Use a directory containing exactly `frame_0000.p10` through
`frame_0023.p10` from the matched capture. To create one new comparison
with the frozen SDK, use this optional step. The list paths are relative
to the prepared input directory.

```powershell
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DHYPERCINE_BUILD_UPSTREAM=ON `
    -DHYPERCINE_BUILD_STANDALONE=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_ENABLE_CUDA=OFF
cmake --build build --parallel 1 --target decoder_sdk_dump
$dump = (Resolve-Path build/tests/decoder_sdk_dump.exe).Path
& $dump --self-test
New-Item -ItemType Directory -Path $pictures | Out-Null
Push-Location -LiteralPath $fixture
try {
    & $dump --sequence inputs.txt $pictures 1920 1080 yuv422p10le
} finally {
    Pop-Location
}
```

For a fresh-process comparison, use a separate empty output directory.
Call `decoder_sdk_dump` on each `in_0000.cfhd` through `in_0023.cfhd`
with the corresponding output name followed by `1920 1080 yuv422p10le`.
Verify every set individually using the same prepared inputs.

```powershell
$argsCheck = @($fixture, '--probe', $probe, '--sha256', $pin, '--pictures', $pictures)
python -B "$suite/check_avi_p10.py" check @argsCheck
python -B "$suite/avi_p10_controls.py" @argsCheck
python -BO "$suite/avi_p10_controls.py" @argsCheck
```

## Receipt

Windows 11 x86_64 CPU Release, MSVC 19.44.35230, CMake 4.4.4, Python
3.12.10. On [#850](https://github.com/louis-0hrs/HyperCine/pull/850)
`d9a1460db773ce577b9b18d3e7e671181d953dcd` with these manual tests,
the executable verified all four retained sets and one newly prepared
sequence. SHA-256 identities below describe the measured build. Linker
timestamps may vary between builds. The ordered digests use concatenated
raw 32-byte hashes, without separators.

| Object | SHA-256 |
|---|---|
| AVI | `18baa60e401a9ebddddb5691d1c23c48ab1e26bc6f6cbc1aaa5b00869a2ccb44` |
| Ordered packet digests | `33dcc0ffb2bd5258770437652cf5a885e8a8aed669bd51f1affbead05c47e445` |
| Prepared records | `11245fdcefad5b28ecb548a7e33701348dfe910250c038290a58592cee3da1de` |
| Test arithmetic block | `c3dd90d6790f9c7a5e9d3bb6867ab201cfa8ec5a17c80a92f39ef6574bceb80c` |
| Comparison executable | `4018cd74f7285d2fe0f67b7d329891d287bef78852874453c5e768892926585e` |
| New sequence dumper | `97be8ac4de9192393a9d1259d0dba94ef0d23030f580a913a288fa7866700f69` |
| All active picture bytes | `cb5f9387c161b042a430c0c14c05b60d63889366da54777579a14e3742590f7b` |
| Ordered picture digests | `04ca94759696141a07b6639e755a9dbced8a7677bb54a87e476eee87df910571` |

The [control runner](../../tests/decoder_differential/avi_p10_controls.py)
passed 9 Python and 16 native negative cases per mode. It checks a wrong
executable pin, missing frames, altered summaries, changed image binding,
short and long files, swapped chroma, a wrong frame and the first and last
sample of each plane on frames 0 and 23. The 12 sample changes must report
the exact location and values. All changes are confined to temporary copies.

## Follow-up control checks

Use only the pinned comparison executable built above. For each expected
refusal, the existing bounded process runner supervises a short Python
relay and the probe together for at most 90 seconds of execution. The
relay forwards the two streams on swapped handles. This lets the runner
reject any native stdout and limit native stderr to 128 bytes without
buffering either stream in the relay. Only native exit 1 can succeed.
The byte check requires the complete diagnostic, including the final
platform line ending. The chroma swap and wrong-frame cases now also
check the exact first mismatch against the pinned pictures.

The following manual process checks need no pictures or SDK.

```powershell
python -B tests/decoder_differential/test_avi_p10_controls.py
python -BO tests/decoder_differential/test_avi_p10_controls.py
```

On Windows x64, Python 3.12.10 passed all six checks in both modes.
They cover exact refusals, incorrect statuses, missing or surplus bytes,
an extra line between the location and reason, forbidden stdout and
the 128-byte boundary. The original picture set and comparison executable
also passed the 9 Python and 16 native negative controls in each mode.
The saved picture hashes and the decoder's admission rules are unchanged.
