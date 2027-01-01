<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# Internal CPU reconstruction of the public AVI

> **Later status · 31 December 2026.** Public CpuHost admission is now
> 24/24 at each stop ([admission observation](macos-decode-p7/public-native-admission-20261231.md));
> the internal diagnostic below is unchanged and still describes its own
> 30 December run.

**Public CpuHost admission remains 0/24 per resolution.** This manual
[#381 diagnostic](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8226886870)
checks how far the existing code can go when the strict profile check and
the reconstruction are observed separately. No production path calls this
test. Do not feed it other inputs.

## Results on Windows x64

The [24 pinned packets](WINDOWS_AVI_P10_20261230.md) are unchanged.
The strict parser rejected each one with `InvalidSample` and no bands.
The first stop is +71 with value 120 at byte 32. The separate −93 with
value 0 at byte 96 still needs its own assessment. The test also checks
+68 with value 1 at byte 780. See the [earlier public call and recovery
results](macos-decode-p7/public-native-boundary-20261230.md) for the API
verdict. No metadata, syntax or sign was changed to obtain these results.

1. For each packet the [test program](../../tests/decoder_differential/avi_cpu_layers.cpp)
   calls the existing general descriptor parser separately with offsets
   24 and 4. Both return 30 bands. It compares geometry, methods, bounds,
   quantizers and payload positions against the independent record and the
   fixed expectations. No descriptor is rewritten.
2. The BGRA offset 24 is wrong for this native p10 experiment. Full
   reconstruction rejects it with no entropy or inverse success bit.
   Here the deepest luma and chroma widths are 240 and 120, both even.
   The [native bias rule](../../src/core/decode_cpu.h) therefore gives 4.
3. With that input the unmodified internal `ReconstructCpuHostFrame`
   agrees at **132,192,000 active values** with a separate VLC walk and
   inverse using the pinned [test arithmetic](../../tests/test_cpu_host_encoder_packets.cpp).
   Both paths share the literal codebook. The test reader restores
   3,523,451 nonzero details and compares the coarse plane and each
   expansion directly. Divide the signed value by the stated divisor,
   truncate toward zero and clamp to 0 through 1023.
4. Full also matches **all 99,532,800 retained Windows values** from the
   [prior YU64 observation](WINDOWS_AVI_P10_20261230.md). The three smaller
   outputs have no external reference in this experiment. No new SDK call,
   GPU result, application, color interpretation, VC-5 or product claim.

Masks are per packet channel. Counts include 24 pictures, each with Y and
two half-width chroma planes. Plane order on output is Y, Cb, Cr with a
tight top-down stride and little-endian 16-bit words.

| Stop | Luma | Active values | Divisor | Entropy mask | Inverse mask |
|---|---|---:|---:|---:|---:|
| Full | 1920×1080 | 99,532,800 | 1 | 1023 | 7 |
| Half | 960×540 | 24,883,200 | 4 | 127 | 6 |
| Quarter | 480×270 | 6,220,800 | 4 | 15 | 4 |
| Eighth | 240×135 | 1,555,200 | 16 | 1 | 0 |

## Reproduce

Use x64 MSVC developer PowerShell at the repository root with Git, CMake,
Ninja and Python. Choose a new build directory. Set `$private` to an
approved private directory outside the checkout. Use a fresh destination
for preparation, or reuse the verified output of the earlier Full test.
Check each command's exit status. Keep all generated inputs and binaries
private. Only the Python driver should launch the binary.

```powershell
$suite = 'tests/decoder_differential'
$fixture = Join-Path $private 'avi-input'
$probe = Join-Path $private 'avi-layers.exe'
python -B "$suite/check_avi_p10.py" prepare "$fixture"
cmake -S . -B build-standalone -G Ninja -DCMAKE_BUILD_TYPE=Release `
    -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON `
    -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF `
    -DHYPERCINE_ENABLE_OPENCL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF `
    -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_BUILD_TESTS=ON `
    -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build-standalone --config Release --parallel 2 --target `
    hypercine_decoder hypercine_standalone hypercine_decode_core `
    hypercine_cpu_isa hypercine_quality_state
cl.exe /nologo /std:c++17 /EHsc /utf-8 /MD /W4 /WX /O2 /DNDEBUG `
    /Iinclude /Isrc/core "/I$fixture" "$suite/avi_cpu_layers.cpp" `
    "/Fo$private/avi-layers.obj" "/Fe$probe" `
    build-standalone/hypercine_cpu_isa.lib build-standalone/hypercine_decode_core.lib `
    build-standalone/hypercine_decoder.lib build-standalone/hypercine_quality_state.lib `
    build-standalone/hypercine_standalone.lib /link /INCREMENTAL:NO
$pin = (Get-FileHash -LiteralPath $probe -Algorithm SHA256).Hash.ToLowerInvariant()
python -B "$suite/test_avi_cpu_layers.py"
python -BO "$suite/test_avi_cpu_layers.py"
python -B "$suite/check_avi_cpu_layers.py" "$fixture" --probe "$probe" --sha256 $pin
python -BO "$suite/check_avi_cpu_layers.py" "$fixture" --probe "$probe" --sha256 $pin
```

For a direct Full comparison also pass `--pictures "$pictures"` to both
driver runs. Use only a separately verified saved Full directory as
described in the prior observation. Without this option, comparison to
retained files is `NOT_RUN`. A digest alone cannot establish provenance.

## Receipts and limits

Windows 11 x64, MSVC 19.44.35230, CMake 4.4.4, Python 3.12.10, CPU Release
on `f65855deb359397cc5fcb328e7540f54d7922df6` plus the manual tests here.
The [driver](../../tests/decoder_differential/check_avi_cpu_layers.py)
verifies the probe pin, prepared input bytes and any supplied pictures
before and after. Each picture has a separate process with a 30-second
timeout, no stderr and an exact stdout cap. It echoes one checked record
followed by a four-byte nonzero count and 11,016,000 image bytes. The
driver prints summaries only. The ordered hash uses the raw 32-byte
SHA-256 digests in picture order.

| Stop | Active SHA-256 | Ordered SHA-256 |
|---|---|---|
| Full | `cb5f9387c161b042a430c0c14c05b60d63889366da54777579a14e3742590f7b` | `04ca94759696141a07b6639e755a9dbced8a7677bb54a87e476eee87df910571` |
| Half | `2a944b5a0d9022ff81f512c34e487297fe9e8bc8ea1aa39ccb8759c6ca316add` | `397936cbafb7c6959920d99d1694cf39f938f5fea18d96046e1f0a2c6e93475f` |
| Quarter | `ff597283e507f1bf5627d2907df22a8a8bed9d7367689bef714a1eb7bfd010c5` | `27163229af399a74a47ecfe37d85d8fb8b54b07f22246de8ef08055cdb29a871` |
| Eighth | `0e3586bb5b3da4e9a99bc123d3133e4bd530ed629b931721334b96345055fa76` | `4856db8543d2f28dad02583bfebe771d076bba93f6512e5b3351241c16fb0d45` |

- Prepared records, 6,881,780 bytes, SHA-256
  `11245fdcefad5b28ecb548a7e33701348dfe910250c038290a58592cee3da1de`.
  Measured executable SHA-256
  `aef625d3a85d2e967e757c396dcceb200b8efa5e4ebe7687dd904ef76265e69e`.
  Pin your own verified build since linker timestamps can differ.
- Both Python modes passed all 10 [synthetic controls](../../tests/decoder_differential/test_avi_cpu_layers.py).
  Both produced identical output in each mode of comparison. All 96
  individual active hashes matched the initial Windows check on
  `a990379dd077346491017411a59445e32bd5f543` before #872, where the
  test arithmetic ran in a separate executable with no decoder linked.
- Additional local checks used an instrumented copy of the test only.
  Its unchanged case matched the first result exactly. It rejected a
  displaced descriptor, an incorrect inverse mask, a changed final Cr
  sample at each of four stops and an incorrect native offset. All seven
  exited 1 with empty stdout and the expected reason. The driver also
  rejected 22 in-memory changes to actual observations, covering first and
  last values at each resolution on frames 0 and 23, a changed echo,
  picture substitution, chroma swap, short and excess output and count
  drift. These additional local controls are separate from CTest.

The decoder owner still needs a decision on the two header fields and
the associated metadata policy. Preserve the refusal test until that
decision and its replacement coverage have been reviewed.
