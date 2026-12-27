<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Archived Windows CUDA packet replay (#33)

This opt-in test replays the pinned 1920×1080 BGRA8 / YUV422 p10 / GOP1
FilmScan3 fixture with the SDK-free writer and its existing internal CUDA
frontend. The CUDA audit executable is built only with standalone tests and
CUDA enabled. The ordinary CLI is unchanged. The audit requires a visible
device and six successful CUDA spatial dispatches per frame (three planes,
two levels each); the prescale-2 level remains CPU. It does not attempt CPU
fallback or write a completed result on error.

On Linux with CUDA 12.4 and a matching GNU 13 host compiler, check `nvidia-smi`
first and reserve an idle GPU window. Point `HYPERCINE_GOLDEN_DIR` privately at
the directory containing the pinned `TRANSFER_SHA256.tsv`.

```sh
CUDAHOSTCXX=g++-13 cmake -S . -B build-33 -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=gcc-13 \
  -DCMAKE_CXX_COMPILER=g++-13 -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=ON \
  -DCMAKE_CUDA_ARCHITECTURES=86 -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build-33 --target hypercine_encode_filmscan3_cuda_audit
python3 -B tools/p6_writer_parity.py --corpus "$HYPERCINE_GOLDEN_DIR" \
  --encoder build-33/hypercine_encode_filmscan3_cuda_audit \
  --geometry 1080p-16f --profiles filmscan3 --max-frames 16 \
  --require-windows-cuda --work build-33/a2-replay --report build-33/a2-replay/report.json
```

Use an absent `--work` directory per run. Success requires 16 ordered input
frames, verified BGRA and raw reference packet sizes and SHA-256s, full
three-way normalized packet equality, and quant/scale tables equal to the
archived manifest. The transfer index is pinned by SHA-256. Normalization uses
only the existing verified layout and manifest ranges for GUID, DATE, TIME
and timecode. No packet tolerances or archive bytes change. The Python gate
checks packets, not encoder identity; using the required-GPU audit executable
above is part of the qualification command.

For a missing-device negative control, repeat with `CUDA_VISIBLE_DEVICES=''`,
`--max-frames 1`, and fresh work/report paths. Expect nonzero, not SKIP or CPU
fallback, and no published `samples` directory or report. Do not check in any
input packets, generated traces, private paths, or logs.

The bounded pass does not establish Windows intermediate-plane parity (the
fixture has no such captures), raw metadata equality, 120-frame limiter
parity, other profiles/resolutions, sanitizer coverage, performance, or
public/backend product qualification.

## Hosted standalone CUDA compile-only gate

The audit executable is configured only when `HYPERCINE_BUILD_STANDALONE=ON`
and `HYPERCINE_ENABLE_CUDA=ON`. Both upstream-enabled hosted CUDA compile jobs
configure `HYPERCINE_BUILD_STANDALONE=OFF`, so without a dedicated job a
regression in this combination would leave hosted CUDA CI green while the new
executable compiled nowhere.

The `ci-cuda-build.yml` job `Linux GCC (CUDA-ON standalone compile-only)`
(`ubuntu-24.04`, pinned CUDA toolkit 12.8, no GPU, corpus or FFmpeg)
configures `HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_UPSTREAM=OFF`,
`HYPERCINE_ENABLE_CUDA=ON`, `CMAKE_CUDA_ARCHITECTURES=86`, builds only the
`hypercine_encode_filmscan3_cuda_audit` target, and runs:

```sh
python3 ci/check_cuda_build_inventory.py --standalone-cuda \
  --build-dir build-cuda-standalone --log build-standalone.log \
  --cuobjdump /usr/local/cuda-12.8/bin/cuobjdump
```

That profile asserts an explicit target inventory: the executable, its link
line, all 19 translation units in its compile closure (the three CUDA wavelet
kernels, the CUDA frontend, the standalone encoder and quality-state units,
and the audit entry point compiled with `-DHYPERCINE_CUDA_AUDIT=1`), and an
embedded CUDA ELF cubin in the executable. `ci/test_cuda_build_inventory.py`
holds the synthetic deletion/omission negative controls for this profile
(deleted executable, omitted CUDA source, unregistered source, missing audit
definition, missing link line, build error line, missing ELF cubin and a
cuobjdump failure). This gate is compile-only: it does not execute the audit
and is not a GPU, pixel or product qualification.

## Native receipt (2026-12-26)

Base `0212cedea51dd98b0049a1d8c3d1ebee6469cc15`, Debian GNU/Linux 13
x86-64, NVIDIA A2 SM 8.6, driver 550.163.01, runtime/driver API
12040/12040, nvcc 12.4.131, GNU 13.3.0, CMake 3.31.6 and FFmpeg 7.1.5.
The archived Windows-CUDA packets originated on RTX 4090 Laptop SM 8.9.
The index (`2343a5ef…8205`) and all 1,760 indexed file sizes and SHA-256s
were verified read-only (5,970,674,259 bytes, 20 manifests).

- The command above exited 0: **16/16** three-way normalized packets and
  matching lengths and tables, **34,655,884** bytes of A2 packet output.
  Frame 0: 185,648 bytes; normalized SHA-256
  `229dd7c474133b718808236b81796536e05a90d6babaa936e90226abca4313f3`.
- The matching Linux CPU replay also exited 0. The two Linux runs produced
  **16/16** identical raw packets and matching rate-state traces, **576/576**
  quant and scale entries each, and **480/480** matching coefficient hashes.
  This stage/hash comparison is Linux CPU vs Linux A2, not against the archive.
- Hidden-device control: exit 1, no `samples` directory or report. A valid
  transfer index with one row removed exited 1 on the index pin before
  creating a work directory. A one-byte mutation of a local CPU-produced
  packet (not an archive artifact) kept its length and tables but failed
  both normalized comparisons at offset 185,647 (0/1 equal, exit 1).
  The archive itself remained unchanged.
- On unmodified main, the native synthetic 1080p packet / three kernel
  mutation controls / FFmpeg CTest subset passed **5/5**, no skips; CPU/A2
  packet size 3,833,564 bytes, 30/30 pre-quant bands and coefficient hashes.
  This is separate from the real archived-input result above.

## Full archived 120-frame FilmScan3 sequence

On top of the bounded replay, use this strict mode with the same build and
pinned corpus. Check `nvidia-smi` before the run and use a fresh work path.

```sh
python3 -B tools/p6_writer_parity.py --corpus "$HYPERCINE_GOLDEN_DIR" \
  --encoder build-33/hypercine_encode_filmscan3_cuda_audit \
  --geometry sequence-120f --profiles filmscan3 --max-frames 120 \
  --require-windows-cuda --require-filmscan3-sequence \
  --work build-33/a2-seq120 --report build-33/a2-seq120/report.json
```

- All 120 ordered BGRA frames are fed to **one** encoder instance. Truncation,
  reordering, partial selection, and a CPU trace are not accepted. The gate
  requires the audit's SM86 marker and six successful spatial CUDA launches
  on every frame. The prescale-2 middle level remains CPU, not a fallback.
- The limiter must match the pinned Windows trace on **every** frame. That
  trace must start at 4, reach both 0 and 20, and exercise both directions.
  The prior completed packet size must start at zero and then equal both the
  previous local output length and the pinned Windows CUDA state. The
  FilmScan3 overbitrate field must be zero (a local profile invariant, not a
  field captured in this Windows manifest).
- The existing exact three-way normalized packet, packet length and table
  checks still apply. The 30 coded coefficient hashes per frame (lowpass and
  post-quantization highpass, in channel/subband order) must also match the
  pinned Windows CUDA and SDK hashes. These are not pre-quant plane captures.

For the rate-state negative control, use a local test wrapper as `--encoder`
which forwards its arguments to the real CUDA audit, then edits only the new
output `trace.json`: change `frames[11].fs_rate_limiter` from 20 to 19. Run
with fresh work/report paths. Expect exit 1, 119/120 limiter matches and a
`FAIL` report even though all 120 packet and band comparisons still match.

A malformed trace is not a completed comparison. The gate checks the entire
trace before comparing packets: rate fields must be JSON integers (not booleans
or floats) and quant/scale must each contain exactly 36 integers. Invalid or
missing required fields produce a fixed diagnostic without trace values, and
neither malformed traces nor encoder aborts publish a report. Raw encoder
outputs in the local work directory are not sanitized reports; do not publish
them. The synthetic CLI controls in `tests/test_p6_writer_trace.py` exercise
these boundaries with both `python3 -B` and `python3 -B -O`.
The wrapper must not edit the corpus. Repeat the unwrapped strict command
with `CUDA_VISIBLE_DEVICES=''` and new paths for the missing-device control:
expect exit 1 with no published samples or report. Unlike the 16-frame mode,
this strict mode does not allow a one-frame smoke selection.

This qualifies only the archived 1080p FilmScan3 case. It does not qualify
other profiles or geometries, pre-quant Windows stage parity, raw Windows
metadata, decoded pixel interoperability, sanitizer coverage, or performance.
