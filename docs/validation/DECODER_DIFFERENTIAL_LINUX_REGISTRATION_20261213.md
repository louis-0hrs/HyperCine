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
  gone. The original registration change raised the floor from 31 to 32;
  the follow-up uses the hosted Linux measurement to raise it to **108**.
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

## Hosted Linux evidence (run 49175285760)

The job logged `source_sha=53186913205d5647b0363483ccc5b6914c90aef3`,
GitHub's `pull_request` test merge. It compiled and linked the new target:

```
[136/214] Building CXX object tests/CMakeFiles/decoder_sdk_dump.dir/decoder_differential/sdk_dump.cpp.o
[185/214] Linking CXX executable tests/decoder_sdk_dump
PASS: CUDA-ON build inventory complete (11 benchmark executables, 8 test
executables, 156 objects compiled, 149 translation units registered,
108 CTest tests registered, 0 error lines)
```

The two jobs, `Linux GCC (CUDA-ON full build, no GPU)` and
`CUDA-ON inventory gate (negative controls)`, completed with conclusion
`success`. That is Linux compile/link plus the gate's registration check,
without Linux CTest execution.

This run used the earlier registered-test floor of **32**. Its observed
**108** registrations are the measurement source for raising the floor;
the run did not execute the changed 108-floor checker. That checker needs
its own controls and fresh CI on the composed source tree.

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

- Linux compile/link: measured for the test merge in the hosted job above.
  Native Linux CTest execution was **NOT_RUN** in the historical Windows
  worker receipt; the CUDA-ON job only listed the tests. Integration-side
  native executions require their own source-bound records.
- CMake's `UNIX` is also true on macOS; no macOS build was run.
- The differential comparison still needs `HYPERCINE_GOLDEN_DIR` and a real
  dump executable on the audit host. This registration does not produce a
  pixel, PSNR, FFmpeg-vs-GoPro, VC-5, conformance or performance result.
- A `-j8` run on this host timed out at the 120 s CTest limit in
  `test_vc5_synthetic_ledger`, `test_vc5_synthetic_ledger_optimized` and
  `upstream_immutable_guardrails`, and failed both
  `compat_qualification_matrix` arms in the known scheduler-sensitive class
  (#429). All five pass with `-j1` (450.41 s total), and the full serial run
  above is green. This is consistent with scheduler/load sensitivity, but
  the cause of the earlier failures was not independently established.
