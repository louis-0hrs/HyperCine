# Decoder differential: Unix registration of the SDK dump (#11, slice 3)

2026-12-13, Windows x86_64 CPU/Python lane, scheduled `wochentags` run.
Base: protected `main` `1b2d4f63c34bb66bf32145598465923db7da08ab`.
Scope: build/test registration only. No codec arithmetic, decoder, pixel,
corpus, VC-5, GoPro or performance result is claimed.

## What changed

- `tests/CMakeLists.txt`: `decoder_sdk_dump` and its
  `decoder_differential_yu64_unpack` self-test moved from the Windows-only
  guard to `(WIN32 OR UNIX)`, still gated on `TARGET CFHDCodecStatic`. The
  tool uses only the frozen SDK decoder entry points; the self-test unpacks
  synthetic YU64/BGRA planes and needs no corpus.
- `ci/check_cuda_build_inventory.py`: the Linux upstream-enabled build (the
  CUDA-ON job) must build `tests/decoder_sdk_dump` and register its test, so
  re-narrowing the registration cannot leave that build green with the tool
  gone. The registered-test floor was re-measured on the hosted Linux build
  from the stale 31 to **108**.
- `ci/test_cuda_build_inventory.py`: synthetic baseline updated to 108
  registered tests, with separate negative controls for a missing executable
  and a missing registration.
- `tests/decoder_differential/README.md`: documents the Unix registration,
  the corpus-free self-test and the remaining corpus requirement.

## Measured on this host

- Configure (VS 2022 x64 generator, `HYPERCINE_ENABLE_CUDA=OFF`,
  `HYPERCINE_BUILD_UPSTREAM=ON`, tests ON, benchmarks OFF): ok.
- `decoder_sdk_dump` target build (Release): ok; `--self-test` exit 0.
- `ctest -N`: 104 registered tests; `decoder_differential_yu64_unpack` is #83.
- Focused CTest (`-R decoder_differential_yu64_unpack`, Release):
  1/1 Passed, 0.31 s.
- Full serial CTest (`-j1`, MSVC environment, Release): **104 registered,
  103 passed, 0 failed, 1 host-gated skip** (`standalone_sdk_decode_3_packets`,
  reference-oracle; the private corpus is not configured), 1321.92 s, exit 0.
- `python -B tests/decoder_differential/test_compare.py`: 12 tests OK.
- `python -B ci/test_cuda_build_inventory.py`: 10 tests OK; the same suite
  under `-O`: 10 tests OK.
- `git diff --check`: clean.

## Hosted Linux evidence (run 49177904620)

The job logged `source_sha=2634cf91e31b37134fc0539ea1a6e8dd69bdbc21`,
GitHub's `pull_request` test merge at this branch head. It compiled and linked
the new target:

```
[136/214] Building CXX object tests/CMakeFiles/decoder_sdk_dump.dir/decoder_differential/sdk_dump.cpp.o
[185/214] Linking CXX executable tests/decoder_sdk_dump
PASS: CUDA-ON build inventory complete (11 benchmark executables, 8 test
executables, 156 objects compiled, 149 translation units registered,
108 CTest tests registered, 0 error lines)
```

The two jobs, `Linux GCC (CUDA-ON full build, no GPU)` and
`CUDA-ON inventory gate (negative controls)`, completed with conclusion
`success`. That is Linux compile/link plus the gate's registration check, not
a Linux CTest execution. The earlier run 49175285760 at the first push's test
merge `53186913` measured the same 108 and is historical.

## Negative controls (synthetic build tree)

- Complete synthetic tree (108 registered tests): gate exits 0.
- Remove `tests/decoder_sdk_dump` while its registration remains: gate exits
  1, naming `tests/decoder_sdk_dump` and `never built`.
- Remove only the `decoder_differential_yu64_unpack` registration while the
  executable remains and the total stays at the floor: gate exits 1 naming the
  missing upstream registration, with no count failure.
- `test_deregistered_test_fails_even_when_executable_exists` still fails on
  the removed CUDA test and the raised floor.

## Not measured, and limits

- Linux compile/link: measured in the hosted CUDA-ON job above. Native Linux
  CTest execution of the new registration is still **NOT_RUN**: the CUDA-ON
  job lists the tests but does not execute CTest, and no Linux host ran
  `decoder_differential_yu64_unpack` in this slice.
- CMake's `UNIX` is also true on macOS; no macOS build was run.
- The differential comparison still needs `HYPERCINE_GOLDEN_DIR` and a real
  dump executable on the audit host. This registration does not produce a
  pixel, PSNR, FFmpeg-vs-GoPro, VC-5, conformance or performance result.
- A `-j8` run on this host timed out at the 120 s CTest limit in
  `test_vc5_synthetic_ledger`, `test_vc5_synthetic_ledger_optimized` and
  `upstream_immutable_guardrails`, and failed both
  `compat_qualification_matrix` arms in the known scheduler-sensitive class
  (#429). All five pass with `-j1` (450.41 s total), and the full serial run
  above is green, so those results are load effects, not codec failures.
