<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# #362 scalar CPU wavelet extent baseline receipt — S1, 2026-12-15

Baseline receipt for [issue #362](https://github.com/louis-0hrs/HyperCine/issues/362),
slice S1 of the
[2026-12-15 slice plan](https://github.com/louis-0hrs/HyperCine/issues/362#issuecomment-7749222517).
This change adds **only this document**. No product code, test, build file,
frozen `upstream/` file or existing receipt is changed; nothing is merged and
no Ready transition is requested.

Scope is Linux x86_64 only. Windows, macOS, upstream SDK, ARM64 NEON and GPU
rows are `NOT_RUN` below and nothing is claimed for them. The C/C++ header
build is a compile/link smoke against the frozen headers, not upstream SDK
runtime qualification.

## Identity of the reviewed tree

Measured in the lane clone `/home/louis/work/HyperCine-362-s1-20261216`
(a full `gh repo clone louis-0hrs/HyperCine`, detached at the commit below),
with a clean `git status --porcelain` (empty) before this document was added.

| Object | `git rev-parse` identity |
| --- | --- |
| Base `origin/main` HEAD | `660c3761bb5ba746badc1dcadd8ff8badc6f5577` (merge #560, 2026-12-15 18:22:10 +0100) |
| Tree at that HEAD | `0748a6375d5dedc23496d6a7c91f80cb87df454f` |
| `src/cpu/wavelet_cpu.cpp` blob | `a38d36e8e70729eea25ee1b9189fb48abb181a55` |
| `tests/test_wavelet_cpu_bounds.cpp` blob | `ccf8658bd7cc9575a1c8dd147460041af1667273` |
| `src/cpu/wavelet_simd.cpp` blob | `42620e9b6c44c04640d27ae7b49d33f7f5e42b86` |
| `include/hypercine/wavelet.h` blob | `66df2511db31dcd13404c4224e96b2361a634384` |
| `CMakeLists.txt` blob | `1f546d2933367a6087bc6a9482d08eae336e6323` |

All five blobs and the tree were read from the lane clone and matched the
slice-plan list before any measurement. The receipt is tied to this
`HEAD`/tree/blob set; a different head or changed scalar source is not
comparable with it.

Host and tools: `Linux 6.12.107+deb13-amd64 x86_64`, 48 logical CPUs,
`g++ (Debian 14.2.0-19) 14.2.0`, `cmake version 3.31.6`, Ninja
`1.13.0.git.kitware.jobserver-pipe-1`, `git version 2.47.3`. Build
directories live outside the lane clone (`../hc362-base`,
`../hc362-base-asan`, `../hc362-header`).

## Scalar baseline commands and results

All commands below were run from the lane clone root unless a `--test-dir`
is given. Exit codes are the shell exit status of the command shown.

| Step | Command | Result |
| --- | --- | --- |
| Configure standalone | `cmake -S . -B ../hc362-base -G Ninja -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_BUILD_TESTS=ON -DCMAKE_BUILD_TYPE=Release` | exit 0 |
| Build | `cmake --build ../hc362-base -j8` | exit 0, `[137/137]` Ninja steps |
| Focused binary | `../hc362-base/test_wavelet_cpu_bounds` | exit 0 |
| Focused CTest | `ctest --test-dir ../hc362-base -R '^wavelet_cpu_bounds$' --output-on-failure` | exit 0, **1/1 passed**, 0 failed (0.01 s) |
| Wavelet group | `ctest --test-dir ../hc362-base -R wavelet --output-on-failure` | exit 0, **7/7 passed**, 0 failed (17.50 s) |
| Registered test count | `ctest --test-dir ../hc362-base -N` | `Total Tests: 188` |
| Full standalone CTest | `TMPDIR=/tmp ctest --test-dir ../hc362-base -j8 --output-on-failure` | exit 0, **188/188 passed**, 0 failed (229.79 s) |
| ASan/UBSan configure | `cmake -S . -B ../hc362-base-asan -G Ninja -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_BUILD_TESTS=ON -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS='-fsanitize=address,undefined -fno-sanitize-recover=undefined -g -O1' -DCMAKE_EXE_LINKER_FLAGS='-fsanitize=address,undefined'` | exit 0 |
| ASan/UBSan target build | `cmake --build ../hc362-base-asan --target test_wavelet_cpu_bounds -j8` | exit 0 |
| ASan/UBSan focus, LSan off | `ASAN_OPTIONS=detect_leaks=0 UBSAN_OPTIONS=halt_on_error=1 ../hc362-base-asan/test_wavelet_cpu_bounds` | exit 0 |
| ASan/UBSan focus, LSan on | `ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 ../hc362-base-asan/test_wavelet_cpu_bounds` | exit 0 |
| Header smoke configure | `cmake -S . -B ../hc362-header -G Ninja -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_BUILD_STANDALONE=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_BUILD_TESTS=ON -DCMAKE_BUILD_TYPE=Release` | exit 0 |
| Header smoke build | `cmake --build ../hc362-header --target test_public_header_c test_public_header_cpp -j8` | exit 0 |
| Header smoke test | `ctest --test-dir ../hc362-header -R '^public_header_(c\|cpp)$' --output-on-failure` | exit 0, **2/2 passed**, 0 failed |

Exact focused-binary line, emitted on stdout with exit 0 for the Release
binary and for both ASan/UBSan focus runs (including `detect_leaks=1`):

```text
PASS: 116 rejected calls before allocation/stores, six valid padded transforms, four scratch allocation failures with cleanup and retry
```

`ctest --test-dir ../hc362-base -R wavelet --output-on-failure` reported
`100% tests passed, 0 tests failed out of 7` in 17.50 s (the same 7 tests as
the plan's 7/7 row). The full run printed
`100% tests passed, 0 tests failed out of 188` in 229.79 s with
`TMPDIR=/tmp`; no test was skipped or excluded.

### Environment note: full clone, `/tmp` and the guardrail

The lane clone is a full clone (`git rev-parse --is-shallow-repository` is
`false`). This matters for the two VC5 ledger tests because they create
temporary fixtures with `git clone --shared` from the lane clone; a shallow
clone makes that command exit 128. During setup a first, discarded shallow
attempt (`--filter=blob:none --no-checkout` plus a depth-1 fetch) produced
186/188 on the full run, with only `test_vc5_synthetic_ledger` and
`test_vc5_synthetic_ledger_optimized` failing on that `git clone --shared`
exit 128. That lane was deleted, a plain `gh repo clone louis-0hrs/HyperCine`
was made at the same HEAD/tree/blobs, and all rows above were then measured
again from scratch; the 186/188 run is **not** the accepted baseline and is
recorded here only as a harness note.

As in the plan, the full standalone run pins `TMPDIR=/tmp`: the session
`TMPDIR` can live inside a Git worktree, where `upstream_immutable_guardrails`
cannot create its temporary non-repository fixture. With `TMPDIR=/tmp` the
guardrail is part of the 188/188.

## Mutation controls (disposable copies, lane clone clean)

Each mutant was made in a separate disposable copy outside the lane clone
and outside its build directories; the lane clone was never edited for these
controls. The focused target was built with the same Release and ASan/UBSan
configure flags listed above.

| Disposable mutant | Change at the scalar guard | Release focused binary | ASan/UBSan focused binary |
| --- | --- | --- | --- |
| Vertical guard removed | In `HyperCine_InverseVertical26_CPU` (`src/cpu/wavelet_cpu.cpp:481`), `if (width <= 0 \|\| height < 3 \|\| height > (std::numeric_limits<int>::max)() / 2)` becomes `if (width <= 0 \|\| height < 3)` (mutant blob `9e57631d6222cadee419aab5be05686b7bc16585`). | exit **0**, same `PASS:` line as above | exit **0**, same `PASS:` line (`detect_leaks=0` exit 0; `detect_leaks=1` exit 0) |
| Horizontal guard removed | In `HyperCine_InverseHorizontal26_CPU` (`src/cpu/wavelet_cpu.cpp:553`), `if (width < 3 \|\| width > (std::numeric_limits<int>::max)() / 2 \|\| height <= 0)` becomes `if (width < 3 \|\| height <= 0)` (mutant blob `d9f55275b9ce23565690ddd5413bd326bc563e8e`). | exit **139** (SIGSEGV) | exit **1**, `src/cpu/wavelet_cpu.cpp:557:28: runtime error: signed integer overflow: 2147483647 * 2 cannot be represented in type 'int'` |

Expected plan result, recorded before running and matched by the measured
rows: vertical mutation stays green in both configurations because the
existing `height=INT_MAX` call is rejected earlier by the low-stride extent
check; horizontal mutation is red (139 in Release, 1 with signed-integer
overflow under ASan/UBSan). Therefore the current scalar test set
distinguishes the horizontal guard but **does not** distinguish the vertical
guard; the exact-cap/discriminating cases remain with #559 and #457 and are
not added here.

## Not run — no claim

| Platform / surface | Status |
| --- | --- |
| Windows x64 / MSVC | `NOT_RUN` |
| macOS x64 | `NOT_RUN` |
| macOS arm64 | `NOT_RUN` |
| ARM64 NEON runtime | `NOT_RUN` |
| Upstream SDK build/runtime | `NOT_RUN` (header smoke above only compiles/links against frozen headers) |
| CUDA / Metal / Vulkan | `NOT_RUN` |
| Private corpora, external decode, hosted CI | `NOT_RUN` |
| #559 / #457 head receipts and their `wavelet_cpu_bounds.h` helper | `NOT_RUN` (not selected, not edited; no merge decision) |

## Out of scope

No edits to `src/cpu/wavelet_cpu.cpp`, `tests/test_wavelet_cpu_bounds.cpp`,
`src/cpu/wavelet_simd.cpp`, `include/hypercine/wavelet.h` or `CMakeLists.txt`;
no new bounds header, no exact-cap test, no NEON change, no merge, no Ready
transition, no tag or release. This document is the only added file.
