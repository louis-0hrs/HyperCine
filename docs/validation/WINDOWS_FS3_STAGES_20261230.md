<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->

# Windows FilmScan 3 signed stages at 1920×1080

[Issue #23, M2](https://github.com/louis-0hrs/HyperCine/issues/23#issuecomment-8214609515)
tracks intermediate values that can differ even when the final quantized
coefficients match. On Windows x86_64 the HyperCine scalar path agreed with
the comparison below at **2,185,574,400 signed samples** across 136 frames.
[Three retained Apple scalar/NEON runs](https://github.com/louis-0hrs/HyperCine/issues/23#issuecomment-8214891625)
independently gave the same SHA-256 for the 136 input identities and 8,160
plane digests alone. This is a digest comparison across hosts. The exact
signed sample comparisons ran locally on Windows.

## Scope of the measurement

The [native test](../../tests/windows_fs3_stages.cpp) generates the public
16-frame Tier A HD order and the 120-frame sequence separately. It checks
the entire 4,488-byte plan before generation. Each record contains one
pattern byte and 32 input digest bytes. The generator uses seed
`0x1337beef` and the pattern index, then stamps the frame index. BGRA bytes
are checked before either conversion and after each conversion. Input pitch
is 7,680 bytes. No encoder table, prior packet or rate state enters the test.

The HyperCine side calls `ConvertFilmScan3Bgra` and `ForwardLevel` with
explicit scalar dispatch. Test observers at the horizontal and vertical
inputs of the HyperCine caller record the actual L2 taps and the lowpass
after its rewrite. They forward the original arguments to the real CPU
kernels. Every level takes the preceding verified reference LL as input,
so a mismatch stops at that level. All observations precede quantization.

The Windows comparison side uses the frozen CFHD routines independently
of the scalar kernels. It follows the spatial call pattern in
[`phase3a_encoder.cpp`](../../src/core/phase3a_encoder.cpp), with prescales
0, 2, 0 and four unit divisors at each level. It does not encode a packet.
The following counts refer to the **comparison side**.

| Reference source | Planes per channel and frame | Total |
|---|---:|---:|
| CG709 `ConvertRGB32to10bitYUVFrame` | 1 | 408 |
| L1 and L3 `FilterHorizontalRow16s` outputs | 4 | 1,632 |
| Three `TransformForwardSpatial` results, four bands each | 12 | 4,896 |
| L2 highpass via the row filter on derived taps | 1 | 408 |
| Derived L2 taps and horizontal lowpass | 2 | 816 |

L2 highpass taps use `ceil(x / 4)` for each input. The L2 horizontal
lowpass uses `ceil((a + b) / 4)` once per original pair. None of those
calculated buffers feed the reference spatial calls. Direct observations
therefore cover **6,936** planes. Observing the remaining internal values
of a historical SDK or CUDA encoder remains outside this result. The
128×128 exclusion, other qualities and production gates are unchanged.

## Reproduce

Use an x64 MSVC developer PowerShell with CMake, Ninja, Git and Python,
starting at the repository root with fresh build directories. The two
libraries are built separately. Only this manual test links both.

```powershell
$cfg = @('-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', '-DHYPERCINE_ENABLE_CUDA=OFF',
         '-DHYPERCINE_BUILD_TESTS=ON', '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON')
cmake -S . -B build @cfg -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_BUILD_STANDALONE=OFF
cmake --build build --parallel 2 --target CFHDCodecStatic
cmake -S . -B build-host @cfg -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON `
    -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=OFF
cmake --build build-host --parallel 2 --target hypercine_reference_probe

$cc = @('/nologo', '/std:c++17', '/O2', '/MD', '/EHsc', '/DNDEBUG', '/DWIN32', '/D_WINDOWS', '/Iinclude')
cl.exe @cc /c /DHyperCine_ForwardHorizontal26_CPU=ObserveInput `
    /DHyperCine_ForwardVertical26_CPU=ObserveHorizontal /Fobuild/observe.obj src/cpu/standalone_frontend.cpp
cl.exe @cc /D_ALLOCATOR=1 /Itests /Iupstream/Common /Iupstream/Codec /Iupstream/EncoderSDK `
    /Iupstream/DecoderSDK /Iupstream/ConvertLib /Iupstream/WarpLib /Fobuild/stages.obj `
    /Febuild/stages.exe tests/windows_fs3_stages.cpp build/observe.obj `
    build-host/hypercine_standalone.lib build-host/hypercine_cpu_isa.lib `
    build-host/hypercine_quality_state.lib build/upstream/CFHDCodecStatic.lib `
    bcrypt.lib psapi.lib user32.lib advapi32.lib ole32.lib
python -B tests/check_windows_fs3_stages.py --probe build/stages.exe
python -B tests/windows_fs3_stage_controls.py --probe build/stages.exe
python -B -O tests/windows_fs3_stage_controls.py --probe build/stages.exe
```

The [Python checker](../../tests/check_windows_fs3_stages.py) also accepts
`--windows` with a saved 63-column Windows CSV or `--mac` with the original
170-column [Apple trace](https://github.com/louis-0hrs/HyperCine/blob/1fbf5f70938bac5485b028a10dafb9a16317e223/docs/validation/NEON_STAGES_20261230.md).
On either host it checks both projections. The Windows CSV consists of
order length, zero-based frame index, BGRA digest and 60 plane digests,
ASCII with LF. For the other projection, columns 1–110 come from the public
manifests and existing Mac receipts at their pinned Git blob bytes. They
are historical fields. The Windows-only fingerprint excludes packet,
coefficient, table and rate-state fields.

For private byte comparison, add `--export` with a new directory outside the
checkout to `--probe`. It writes `windows.csv`, two signed dumps and a JSON
manifest with offsets, dimensions, roles and digests. To verify the two
binary files independently, pass their directory to
`--check-dumps` with either trace. Use `tier-a-0003.i16le` and
`tier-a-0006.i16le`. This checks lengths, all 120 plane digests and both
whole-file digests. Each dump contains Y, Cr, Cb in that order. Each plane is signed 16-bit little-endian, tight
top-down rows, with no headers, gaps or separators. Each channel starts
with the color plane (1920×1080 luma, 960×1080 chroma). Horizontal filtering
halves width, vertical filtering halves height. L2 taps retain the L1 LL
dimensions. The first mismatch gives the order, frame, zero-based channel,
stage, x, y, plane-relative byte offset and signed values.

| Stage indices per channel | Contents |
|---|---|
| 0 | Color |
| 1–6 | L1 horizontal low, high, then LL, LH, HL, HH |
| 7 | L2 rounded taps |
| 8–13 | L2 horizontal low, high, then LL, LH, HL, HH |
| 14–19 | L3 horizontal low, high, then LL, LH, HL, HH |

LH is the vertical low result of the horizontal high plane. HL is the
vertical high result of the horizontal low plane.

## Windows receipt and controls

Windows 11 x86_64, MSVC 19.44.35230 Release, CMake 4.4.4, Ninja,
Python 3.12.10, CPU only. The initial comparison used
`8f87ebc7a047b185d6c86bbc0e34ae637b6a909e` with the manual test added.
The [#850](https://github.com/louis-0hrs/HyperCine/pull/850) parent only
changes an unrelated Python test fixture. The frozen tree is
`837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`. Executable hashes below
identify this run. Rebuilt binaries may contain different linker timestamps.

| Item | SHA-256 |
|---|---|
| Input plan | `0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777` |
| Windows CSV, 540,176 bytes | `19a36a9a128d450e7380371aebbab3fce4d8c5386b1a31ac4ca444b0f8741d67` |
| With archived Apple prefix | `c49fb09e862ccd3146129dc591b46d1bae1bbc687f8217806346795b72fb3a94` |
| Tier A frame 3, horizontal gradient | `c1750a7dc2fb7f9d0857e97048caaa6269cf5462fff56daa9738dd409b6b190b` |
| Tier A frame 6, deterministic noise | `eebf4d15ee669a6043ab0d775fc325976dae235ba93570c5e9412e03b1bd6186` |
| Windows probe | `3b8069e25c59103cd03e7c568320f2ed4cf66d4f7ea62cf5691dcd01a1dce926` |
| Frozen reference library | `71f432937b34240cb58378c7c6e684246e158b52bc932b4fedc37b2eb96c73f1` |
| HyperCine standalone library | `3c1805e7b4dfe816ea79b676c0cf28dfa2337c30a3fd669c1e4661670a5f3646` |

Both 32,140,800-byte dumps matched their separate pilot runs and all 120
plane digests after readback. A local control copy changed sample (2,1) of
one plane at a time on Tier A frame 6. All 60 changes were located at the
correct channel, stage, coordinates, byte and signed pair. Replacing the
reference ceiling with truncation first failed at Y stage 7, (0,0), byte 0,
with 482 against the CPU value 483.

Normal and optimized Python each rejected 295 altered cases in the
[manual control suite](../../tests/windows_fs3_stage_controls.py). These covered 18 trace framing/order changes, 120 individual
digest changes, 16 header bindings, 120 signed plane changes, four dump
lengths, two swapped frame bindings, seven input plans and eight invalid
native argument lists. The Apple-format control used the projected 170
fields. The independent Apple readback above used the actual retained
Mac traces. No signed buffers, private logs or tool binaries are included.
