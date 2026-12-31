<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->
# Apple OpenCL encoder verification

On an Apple M2 Pro, the internal OpenCL frontend produced **96 of 96
byte-identical CFHD packets** against the CPU reference through UHD.
Both paths use the shared host writer and block quantizer, including its
arm64 NEON implementation. The CPU reference explicitly selects scalar
CG709 and wavelets. This [#421](https://github.com/louis-0hrs/HyperCine/issues/421)
test leaves the public session matrix unchanged.

## Reproduce the registered tests and UHD extension

Base `6bf75e2ba50d20efe3f81acffce8ffce4e281085` with the changes in this
PR. macOS 26.5.2 arm64, AppleClang 21.0.0.21000101, CMake 3.31.5,
Ninja, Python 3.9.6. Use a fresh build directory per configuration.

```sh
for flag in ON OFF
do
  dir="build-opencl-$flag"
  cmake -S . -B "$dir" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
    -DHYPERCINE_ENABLE_OPENCL="$flag" -DCMAKE_DISABLE_FIND_PACKAGE_OpenCL=TRUE \
    -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
    -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF \
    -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
  cmake --build "$dir" --parallel 3
  HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
    --build-dir "$dir" --system Darwin --machine arm64
done
ctest --test-dir build-opencl-ON -C Release -V -R '^opencl_' --no-tests=error
build-opencl-ON/test_opencl_filmscan3 --gpu-required --uhd
leaks --atExit -- build-opencl-ON/test_opencl_filmscan3 --gpu-required --uhd
```

The loader selected the Apple GPU with 16 compute units, OpenCL 1.2,
OpenCL C 1.2, driver `1.2 1.0`, build option `-cl-std=CL1.2`, global memory
12,713,115,648 bytes and maximum allocation 2,383,708,160 bytes. No CPU
OpenCL device was available. The CPU-only device policy refused the request.
The SDK-free contract checked source includes and the executable's Mach-O
dependencies. The kernel source is 2,218 bytes, FNV-1a 64 `3665d09fc088bc99`,
SHA-256 `d5250e0e6724ce3dd4e569f393b7e48c626c834b90c48dc92e07001b7be7de6b`.

Both strict Release suites passed with zero skips. Each test name matched
the corresponding baseline. Only the two OpenCL tests distinguished the
ON and OFF inventories. Raw local logs and binaries remain outside Git.

| Final build | CTest | Time | Local JUnit SHA-256 |
|---|---:|---:|---|
| ON | 261/261 | 328.60 s | `fc412190e9439bbf98e3f67eb6ca2024d976668db8480ccdefadf8f8390d84cf` |
| OFF | 259/259 | 321.39 s | `07d031b9b7d4aad390911027d672e3850a4f0a2a3b544d742192ba4d6f83cdef` |

Release parity executable SHA-256
`56f7176805daeb4086ac237c34116c9e29734f718189edbed8ffad8a6f250007`.
The suites ran concurrently, so wall time is diagnostic only.

## Stage and packet checks

The unmodified #820 baseline passed 261/261 with OpenCL and 259/259
without it in 385.24 s and 340.12 s respectively. The original stage
corpus passed again after the change with 344 dispatches, 744 reads,
1,088 buffer allocations, peak 16,711,680 bytes and zero live buffers.
The following counters belong to **separate** three-level instances.

| Geometry | Packets | Audited bands | Dispatches | Reads | Buffers created | Peak buffer bytes | Live at end |
|---|---:|---:|---:|---:|---:|---:|---:|
| 128×24 | 24 | 72 | 725 | 1,462 | 2,188 | 24,576 | 0 |
| 256×256 | 24 | 72 | 715 | 1,443 | 2,158 | 524,288 | 0 |
| 1920×1080 | 24 | 72 | 715 | 1,443 | 2,158 | 16,588,800 | 0 |
| 3840×2160 | 24 | 72 | 715 | 1,443 | 2,158 | 66,355,200 | 0 |

Each geometry has two audited transforms and six four-frame sessions
alternating BGRA and Y/Cr/Cb. The audit retains all LLs and compares
padding. The packet check compares all bytes, 36 quantizers, 36 scales,
30 full coefficient hashes and rate state before and after each commit.
All six initial quantizer tables differ. Low, Medium and High exercise
rate feedback at HD. FilmScan 2 and 3 change limiter state. UHD keeps
overbitrate at zero. The first row includes three signed prescale cases
and a failed read. Process peak RSS for the UHD command was 489,881,600
bytes, including the scalar reference and all test data.

Thirteen isolated changes each failed the GPU test. The changes affected
pair rounding, the last filter, negative rounding, missing prescale, band
order, chroma order, geometry binding, scalar substitution, the last
coefficient hash, the final packet byte, overbitrate, the last scale and
the failed-read injection. Unmodified focused tests also passed 2/2 under
ASan and UBSan with leak detection disabled.

## Readback lifetime

On this driver `leaks --atExit` traced a retained Metal copy pipeline to
`clEnqueueReadBuffer`. The unmodified four-queue test reported 3,712 bytes,
and the extended eight-queue test initially reported 7,424. Both reported
zero live frontend buffers, so the counters alone could not detect this.

A separate system OpenCL control used one context and a kernel writing
`3*i+1` to 1,024 unsigned words. It verified every result and released each
queue. One queue retained 928 bytes with either one or 100 reads. Eight
queues retained 7,424 bytes with ordinary or host-allocated buffers.
Read-only maps, copies, unmaps and finishes yielded zero leaks in both
allocation modes. This control used no HyperCine code.

With the mapped Apple path the complete command above reported **0 leaks,
0 bytes**, including three final-read and three pre-unmap injections.
Each injected error preserved caller sentinels. Retrying on that instance
failed before dispatch. The packet-level control also checked state rollback.
The injections simulate failures and do not establish recovery from real
device loss.

## Separate local packet replay

A local probe used the same internal adapter, default metadata and seed
`0x1337BEEF` with `GeneratePhase3AFrame`. For each size and quality it
sent a horizontal gradient at index 0 as BGRA with 32 bytes of row padding,
then the scalar CG709 planes of HighDetailPhotographicSynthetic at index 1.
Each pair began with a fresh encoder. Full and disabled diagnostic hashing
produced the same 60 packets as the CPU reference. All 60 also matched
the earlier blocking-read build byte for byte.

| Geometry | CpuHost Full result | Lowest FilmScan 3 component PSNR | FFmpeg smoke |
|---|---|---:|---:|
| 128×24 | 12 expected refusals | — | 12/12 |
| 128×64 | 12 repeated pairs equal | 57.22 dB | 12/12 |
| 256×256 | 12 repeated pairs equal | 58.86 dB | 12/12 |
| 1920×1080 | 12 repeated pairs equal | 58.91 dB | 12/12 |
| 3840×2160 | 12 expected refusals | — | 12/12 |

CpuHost used one worker and one slot, top-down BT.709 video systems
HostYUV422P10. For each accepted frame, compare active Y/Cb/Cr samples
after reversing the encoder's chroma order. Compute PSNR per plane against
the submitted scalar planes with peak 1023. All tested FilmScan 3 planes
exceeded 35 dB. The native parser requires at least 64 lines and limits
CpuHost to 1920×1088. Out-of-scope packets returned InvalidSample with
no published host output and the failed tickets were released.

FFmpeg 7.0 used the one-frame AVI wrapper in `tests/validate_standalone.py`.
FFprobe verified CFHD, the requested dimensions and yuv422p10le. Single-thread
decode with `-xerror` produced exactly four bytes per pixel. This is a
compatibility smoke check only. No FFmpeg pixels entered the quality metric.

For the packet digest sort numerically by width, height, quality 1–6
and frame index 0–1. Append these four values and the payload length as
little-endian unsigned 32-bit words followed by the packet bytes.
SHA-256 `dd87bd3242dc60e08c79d1d5be415e2c069764aba2416be083b71889c257dca5`.
The local probe is separate from the registered GPU gate.
Its executable SHA-256 was
`272c2708c051b83ecf260fe5109ea0f7a4c1e40d333ffc9a0efdc2749c86f254`.

Other drivers, GPU-resident input, 8K encoding, original SDK parity,
application interoperability and VC-5 conformance remain unqualified.
