<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# FilmScan3 CPU packing interval and byte controls

Windows x64, 2026-12-30. This is the current-source follow-up to the
[#689 review](https://github.com/louis-0hrs/HyperCine/pull/689#pullrequestreview-6553352547)
for [#257 S2](https://github.com/louis-0hrs/HyperCine/issues/257#issuecomment-7737828434).
The earlier study remains tied to its own encoder. The integrated base here is
`a990379dd077346491017411a59445e32bd5f543`, with no production changes.

**The earlier 48% figure cannot be reproduced as an isolated writer share
with this instrument.** For 3840x2160 noise, the packing interval occupied
6.2093% of the complete encode and 82.1318% of its host stage, taking the
median of the five per-frame ratios in each case.

## What the clocks measure

- Wall time wraps the synchronous CPU `Encode` call. It includes the frontend,
  including color conversion and wavelets. Frame generation and session
  construction are outside this interval.
- The [encoder](../../src/core/filmscan3_encoder.cpp) accumulates
  `HostTiming.entropy_ms` around serial packing, three concurrent jobs for
  large sparse bands and the dense worker group. Parallel intervals include
  quantization, coefficient hashing, launch and synchronization. Dense work
  also includes job sorting. Each elapsed interval is counted once.
- Quant and Hash below are dedicated spans only. Quant may be zero if the
  work ran on packing workers. Remainder is the encoder's residual
  `framing_ms`, which also covers other host bookkeeping.
- Host time for each frame is the sum of its packing interval, dedicated
  quantization, dedicated hashing and remainder. Dividing the same frame's
  packing interval by its wall and host time gives the two shares. The table
  reports medians of those totals and ratios. Four separately reduced spans
  give a different sum in every row, shown only for comparison. Never add
  separate worker time or add the host total to the enclosing wall time.

## Run and results

Windows 11 x64, Ryzen 9 5950X, MSVC 19.44.35230, CMake 4.4.4, Ninja,
CPython 3.12.10, CPU Release. Use an x64 developer shell with the existing
external smoke tools available.

```powershell
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_ENABLE_OPENCL=OFF
cmake --build build --parallel 2
ctest --test-dir build -C Release -R '^(entropy_bitexact|entropy_pack_oracle)$' --output-on-failure
build/benchmark_entropy_pack.exe --geometry 3840x2160,1920x1080 --patterns flat,gradient,noise,checker --repeat 5 --warmups 3
python -B ci/test_standalone_gate.py
python -BO ci/test_standalone_gate.py
$env:HYPERCINE_STANDALONE_CTEST_JOBS='1'
python -B ci/run_standalone.py --build-dir build --system Windows --machine x86_64
```

Each cell used identical seeded BGRA input (`0x1337beef`), fresh default
FilmScan3 sessions and full coefficient diagnostics. All 64 packets were
nonempty and each matched the first in its own cell, including the three
warmups. Only the subsequent five trials per cell contribute to timings.
One run took 9.187 s and exited 0 with empty stderr. Times in ms and percentages
are rounded to four decimal places.

Size | Pattern | Bytes | Wall | Packing | Quant | Hash | Remainder | Host | Sum of four medians | Packing / wall % | Packing / host %
---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:
3840x2160 | flat | 636548 | 211.9229 | 17.6002 | 0.9138 | 1.7544 | 0.2480 | 20.5019 | 20.5164 | 8.4140 | 85.7789
3840x2160 | gradient | 777284 | 204.8760 | 13.2926 | 0.0000 | 0.4385 | 0.2848 | 14.0043 | 14.0159 | 6.4713 | 94.8279
3840x2160 | noise | 19829252 | 267.8942 | 16.6132 | 0.0000 | 0.4359 | 3.1459 | 20.2342 | 20.1950 | 6.2093 | 82.1318
3840x2160 | checker | 14219332 | 204.2341 | 9.5907 | 0.0000 | 0.4355 | 2.3586 | 12.3838 | 12.3848 | 4.6631 | 77.4455
1920x1080 | flat | 185592 | 54.8198 | 4.1556 | 1.1340 | 1.7363 | 0.1017 | 7.1387 | 7.1276 | 7.5294 | 58.1097
1920x1080 | gradient | 236456 | 51.7672 | 2.4048 | 0.2316 | 0.4340 | 0.1186 | 3.2030 | 3.1890 | 4.6454 | 75.2410
1920x1080 | noise | 4899768 | 69.4438 | 4.9476 | 0.6377 | 0.4358 | 0.8672 | 6.9632 | 6.8883 | 7.1152 | 71.8999
1920x1080 | checker | 3521376 | 52.9613 | 3.0562 | 0.2392 | 0.4371 | 0.5878 | 4.3165 | 4.3203 | 5.7813 | 70.7680

Schema 2 is JSON Lines. Its first record gives the trial column order.
Each subsequent record includes raw trials and the reductions. A single
encode without warmups reports null packet equality because there is no
second packet. Packet equality uses a direct byte comparison. The
diagnostic field `sample_fnv1a64` uses the full 64-bit FNV-1a offset basis,
unlike the shorter constant in the historical proposal. Compare bytes
independently of historical digest fields.

The independent reader checked the expected grid, packet sizes, finite
durations, the five recorded trials per cell and all eight reductions per
row. No speed, affinity stability, external decoder qualification or
bitstream conformance inference follows from these host timings.

## Writer and measurement controls

The [oracle](../../tests/test_entropy_pack_oracle.cpp) preserves the 1,008
bytes of the nine constants from `92705a4250849fca0f9a674b2bdd16e5975c3492`.
Seven distinct band pins cover eight cases since the strided padding case
reuses the empty pin. Two further pins cover the primitive bit writer.
The test-only legacy implementation and production writer share table
data. For every band case both must match the pin at exact and full encoder
capacity, then reject both one byte short and zero with the exact capacity
error. That gives 32 successful byte comparisons and 32 expected refusals.

A private test adapter returning an empty vector for legacy capacity zero
passed the original check. Both that adapter and its production-side
counterpart now fail at the first band. Omitting the padding case and
changing a byte in either a band or a primitive were also rejected. The
fixed host totals 15, 13 and 24 yield medians 14 for the first two and
15 for all three. The old benchmark reported 24 for both. Six accepted
controls and 25 deliberate refusals passed their expected outcome checks
across compiled adapters and CLI arguments.

The untimed test runs even with benchmarks disabled. Its standalone command
is `test_entropy_pack_oracle` with no arguments, labels `cpu` and `entropy`,
and timeout 30 s. The timed benchmark is opt-in. The Windows configuration
registered 269 tests and the runner binds 176 required command specifications
on this base. The focused CTest pair passed 2/2.
Python normal and optimized runs each passed 174 gate tests and rejected
21 changes to the real registration for the expected reasons. These cover
missing and duplicate tests, the selected executable and arguments, labels,
timeout, working directory and properties that could mask a failure.

### Receipt identities

SHA-256 values for this run, with local logs retained privately.

| Artifact | SHA-256 |
| --- | --- |
| Frozen constants in declaration order, hex decoded | `667724385b5c5b9ea3cd962deb66832a4f85f4c56f55197387c4358d86a62d0c` |
| Benchmark executable | `4c78a215e19db27776dad14ecfda7ebafbc3acfb51d5217442b5eeddda5beea7` |
| Raw JSON Lines | `045a7cd37c1c9f421127e3afaa4ac89bb00cefecf1480588c1d8acb6f736511f` |
| Independent reduction | `4aa569ad29300eb7f50f024dfdd440d3b620d9368bbb557e8cd65ec236a2b423` |
| Focused JUnit | `52b030ceda0da21fb2d4fe7340572d48ea3863a7f6a9753806d244a6c55cc2fe` |
| Corrected controls | `404ef2284b590b557f5098e57fa7d872735bb8b3b6a94273b8af6eac13ab6c67` |
