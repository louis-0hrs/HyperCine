<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->
# Interleaved FilmScan 2 and 3 sequences on Apple silicon

The [#46](https://github.com/louis-0hrs/HyperCine/issues/46) stress test
compared **2,002 complete 1080p packets** on an Apple M2 Pro. Each profile
kept its own CPU and Metal encoder for 1,001 frames. Every packet,
36 quantizers, 36 scales, 30 coefficient fingerprints, frame index,
preceding packet length and rate state matched. Both encoders committed
the expected state after each success.

| Profile | Limiter range | Rises / falls | Failed index (zero-based) | GPU commands | Wavelet dispatches |
|---|---:|---:|---:|---:|---:|
| FilmScan 2 | 0–20 | 95 / 155 | 500 | 1,002 | 27,054 |
| FilmScan 3 | 0–20 | 128 / 155 | 1,000 | 1,002 | 27,054 |

Each failed attempt completed real GPU work before the test injected an
exception. State stayed unchanged. Retrying the same input produced the
CPU packet. Counts include those attempts. Each Metal encoder retained
one workspace with 42 buffer allocations and a peak of 31,691,456 buffer
bytes. The process reached 214,532,096 bytes peak RSS. The test discards
each packet pair before processing the next one.

The input uses a 7,744-byte BGRA pitch. Each 32-frame period starts with
20 deterministic noise frames and ends with 12 mid-gray frames. The
generator stamps the index in active pixels and uses seed `0x1337BEEF`.
The CPU reference explicitly selects scalar CG709 and wavelet kernels.
Both paths use the same host writer and block quantizer. On arm64,
`SelectQuantizer(CpuIsa::Scalar)` binds `QuantizeFilmScan3Block`, which
uses NEON for groups of eight. The separate `neon_wavelet_bitexact` test
compares that block operation against per-sample `QuantizeFilmScan3`.
The sequence test leaves public profile admission unchanged.
It supplies no Windows SDK, application, decoder or VC-5 qualification.

## Reproduce

Base `6bf75e2ba50d20efe3f81acffce8ffce4e281085` with the test change in
this PR. macOS 26.5.2 arm64, AppleClang 21.0.0.21000101, CMake 3.31.5,
Ninja. A functioning Metal device is required.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 3
ctest --test-dir build -C Release --no-tests=error -V -R '^filmscan3_metal_multisession$'
ctest --test-dir build -C Release --no-tests=error -V -R '^neon_wavelet_bitexact$'
/usr/bin/time -l build/test_metal_multisession --profile-stress
```

The registered test includes a short 640×360 sequence of 32 frames per
profile followed by the existing concurrency tests. It passed in Release,
Debug with `MTL_DEBUG_LAYER=1 MTL_SHADER_VALIDATION=1`, and RelWithDebInfo
with ASan and UBSan on C++ and Objective-C++ (leak detection disabled).
A separate `leaks --atExit -- build/test_metal_multisession` reported zero
leaks. The long sequence ran separately in Release.

Six isolated changes each triggered failure in the short test. They reset
one session, flipped the last hash, substituted a scalar frame without
dispatch, changed the last packet byte, removed the failure injection or
replaced the quiet interval with more noise.

| Local evidence | SHA-256 |
|---|---|
| Test source | `9919876b42dc9e99cdda15a25cee02bf59532bfead412dfc267b759e36cfdb6c` |
| Release test binary | `d8629e48de62c56888c88e8d0dd31363e2d395c029cfddf6eb287be5639b3d9b` |
| Long run with process statistics | `3a14a7b51d082856c58974525229fb07c8d1751a7dd15c2ddcb99ae7958c8170` |
