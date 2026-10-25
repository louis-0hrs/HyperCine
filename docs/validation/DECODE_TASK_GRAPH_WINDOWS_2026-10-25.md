<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Decode task graph: native Windows qualification at current main

Issue [#147](https://github.com/louis-0hrs/HyperCine/issues/147), scheduler
contract [#195](https://github.com/louis-0hrs/HyperCine/issues/195). Base head
`471da206e02c9373b9a30cd2cc2d77af87c7b93c`. No source, build or test file was
modified; this report only records measurements.

`docs/DECODE_TASK_GRAPH_147.md` lists "Corrected-head native Windows/Linux" as
PENDING and notes that its Windows ASan result refers to the original four-test
implementation, not the S2 contract added by #219. After the #219 merge, the
corrected head registers eight tests. This run measures that corrected head on
native Windows.

## Host and toolchain

- Windows 11 x64 CPU-only QEMU guest, AMD EPYC 7601, 8 logical processors, no SMT.
- MSVC 19.44.35207 toolset (14.44.35207), Visual Studio 17 2022 Build Tools,
  x64 Release.
- CMake 3.31.12, Python 3.12.10. No CUDA, Vulkan or Metal; no GPU execution.
- Frozen `upstream/` byte-identical to the base commit; no private corpus was
  read or needed.

## Results

| Gate | Configuration | Result |
| --- | --- | --- |
| Graph-only Release | `HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON`, tests ON | **8/8 PASS**, zero skips, 1.29 s |
| Graph-only MSVC AddressSanitizer | same plus `/fsanitize=address /Zi`, `ASAN_OPTIONS=halt_on_error=1` | **8/8 PASS**, zero skips, 3.95 s, no diagnostics |
| Regular SDK/CPU Release | `HYPERCINE_BUILD_UPSTREAM=ON`, benchmarks OFF, CUDA OFF | **22/22 PASS**, zero skips, 114.71 s |
| Repeated execution, 16 workers | `test_decode_task_graph 16` and `test_scheduler_contract_195 16`, 200 pairs | **400/400 exit 0**, 0 failures |

The eight registered tests are `decode_task_graph_workers_{1,2,4,16}` and
`scheduler_contract_195_workers_{1,2,4,16}`; the worker count is a real
argument in each case. The regular run additionally executed the existing
SDK/oracle gates unchanged, including `test_filmscan3_windows_decoder`,
`test_yuy2_stability` and the 107 s `gop2_reference_inventory_integrity`.

The ASan executable was confirmed instrumented, not merely linked with an
ignored flag: `ASAN_OPTIONS=verbosity=1` prints the shadow-memory layout and
`libc interceptors initialized`, and the project files carry
`/fsanitize=address`. The runtime directory of the toolchain was placed on
`PATH` for CTest.

## Commands

```sh
cmake -S . -B build-graph -G "Visual Studio 17 2022" -A x64 \
  -DHYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON
cmake --build build-graph --config Release --parallel
ctest --test-dir build-graph -C Release --output-on-failure
```

```sh
cmake -S . -B build-asan -G "Visual Studio 17 2022" -A x64 \
  -DHYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON \
  "-DCMAKE_CXX_FLAGS=/DWIN32 /D_WINDOWS /W3 /GR /EHsc /fsanitize=address /Zi" \
  "-DCMAKE_EXE_LINKER_FLAGS=/INCREMENTAL:NO /DEBUG"
cmake --build build-asan --config Release --parallel
ctest --test-dir build-asan -C Release --output-on-failure
```

```sh
cmake -S . -B build-full -G "Visual Studio 17 2022" -A x64 \
  -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_ENABLE_CUDA=OFF
cmake --build build-full --config Release --parallel
ctest --test-dir build-full -C Release --output-on-failure
```

## Boundaries

- This is a synthetic scheduler measurement. It is not a CFHD decode, pixel,
  oracle, GPU or performance qualification, and it does not close #120/#144.
- MSVC provides no ThreadSanitizer and this host has no Linux or WSL
  installation, so the TSan/UBSan matrix and the native Linux item stay
  PENDING. The 400 repeated executions are interleaving coverage, not proof of
  race freedom; no timing or scheduling claim is made.
- No defect was found in the graph or its contract tests at this head, so no
  source change accompanies this report.
