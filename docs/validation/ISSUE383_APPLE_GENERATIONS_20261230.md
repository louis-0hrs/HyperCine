<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# CPU, Metal and OpenCL over 50 generations on Apple Silicon

[Issue #383](https://github.com/louis-0hrs/HyperCine/issues/383) · 30 December 2026 · [Compact receipt](ISSUE383_APPLE_GENERATIONS_20261230.json)

All three encoders produced the same **1,500 packets and 24,576,000 active
decoded values** per pass. Switching the wavelet backend preserved the
measured drift. Six flat cases retained every original value. Six checkerboards
changed on the first pass only. Eleven other chains entered cycles of length
2–12. Seven had no repeated picture through generation 50.

The initial pass changed 229,315 samples across 30 pictures. Generation 50
differed from generation 1 at 89,982 positions. The minimum FilmScan 3 plane
PSNR against the source was 48.156313 dB at generation 1 and 38.137454 dB
across the entire run (noise Cr at generation 50). Peak code is 1023.
The [original table](ISSUE383_CPU_HOST_GENERATIONS_20261229.md) separates
initial loss, additional loss and recurrence by pattern and quality. The new
driver reproduces the [pinned records](ISSUE383_CPU_HOST_GENERATIONS_20261229.json)
including the five source hashes, six profiles, 36 quantizers and scales per
profile, all packet size ranges, checkpoints and 30 trace digests.

## Measured contract

- Legacy progressive GOP1 CFHD. Flat, ramp, edges, checker and noise
  (seed `0x1337BEEF`) at all six qualities. Top-down unsigned 10-bit Y/Cb/Cr
  on the native 4:2:2 grid, 128×64 luma, 64×64 chroma, little-endian words,
  256/128/128 byte pitches. BT.709 VideoSystems request. No conversion,
  resampling, active metadata rendering, clipping outside codec operations
  or dither. No alpha or residual sidecar.
- Each entire sequence has one frame. A fresh encoder uses default metadata,
  prescale word `0x2000`, frame index 0, previous bytes 0 and overbitrate 0.
  Initial limiters in increasing quality order are 0, 0, 0, 0, 8 and 4.
  Each lane submits its own previous decoded picture. Only the device
  frontend persists across encoder instances in a GPU process. Scalar refers
  to CPU wavelets. All paths share the host quantizer (including arm64 NEON)
  and packet writer. These are internal plane frontends.
- CpuHost Full, one requested worker, one slot. Every packet is decoded
  twice in that session. Each complete chain runs in two fresh processes per
  backend. The test compares the actual submitted planes, full packet,
  output, before/after state, all tables, 30 coefficient fingerprints and
  host capacity for **each** generation, without masking bytes. Device
  counters must match independently before comparison. Exact active bytes
  determine recurrence. A common metrics pass checks the source, first and
  preceding pictures, giving 13,500 plane comparisons.
- The raw digest concatenates, in pattern, quality and generation order,
  a little-endian uint32 packet length, packet bytes and decoded p10 bytes.
  It is `cfb2e3c500fa38cc6e345cd50e1bfef78ce17021cad9eade515cfc7320bcf793`
  on every lane. A separate capture checked each packet and output against
  the [earlier Mac run](https://github.com/louis-0hrs/HyperCine/pull/829#issuecomment-8205323697).
  All 30 full records including the metrics matched after removing timings.
  Packets ranged from 3,484 to 35,304 bytes. Decoder pageable capacity
  reported by the probe was 37,360 bytes.

| Device, per 50-picture process | Dispatches | Transfers | Allocation checks at every step |
|---|---:|---|---|
| Metal planes | 1,350 wavelet, 0 color | 150 uploads, 1,638,400 active bytes, 50 commands and waits. No staged readback or upload overlap | One workspace, 41 buffers, peak 92,160 bytes |
| OpenCL GPU only | 1,350 | 2,700 reads | 4,050 buffers created, zero live bytes and buffers at each boundary, peak 32,768 bytes |

These counters measure different allocation policies. The Metal writer
borrows shared buffers. OpenCL returns stage results to host memory.
This experiment covers synthetic single-picture chains only. Adaptive
multi-frame feedback, other sizes, public GPU admission, the external SDK,
editor support, VC-5 and product qualification remain outside its scope.

## Reproduce

Apple M2 Pro, 16 GiB, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101,
CMake 3.31.5, Ninja 1.13.2. Codec sources match base
`7278ad8918d481e88a4a6ab6808c55995d379c8f`. Use the test sources beside
this receipt. No new CTest registration or build switch is required.
`CMAKE_EXPORT_COMPILE_COMMANDS=ON` produces `build/compile_commands.json`,
which the strict runner always reads; without it a fresh configure leaves
no database. FFmpeg 7.0 served existing interoperability tests only. It never
produced a feedback frame.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_OPENCL=ON \
  -DCMAKE_DISABLE_FIND_PACKAGE_OpenCL=TRUE
cmake --build build --parallel 2
for api in METAL OPENCL; do
  name=$(printf '%s' "$api" | tr '[:upper:]' '[:lower:]')
  clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -pedantic-errors -Iinclude -Itests \
    -DHYPERCINE_TEST_${api}_GENERATIONS=1 tests/cpu_generation_probe.cpp \
    build/libhypercine_decoder.a build/libhypercine_standalone.a \
    build/libhypercine_decode_core.a build/libhypercine_cpu_isa.a build/libhypercine_quality_state.a \
    -framework Metal -framework Foundation -o "build/${name}_generation_probe"
done
python3 -B tests/test_apple_generation_parity.py build/cpu_generation_probe
python3 -BO tests/test_apple_generation_parity.py build/cpu_generation_probe
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py --build-dir build --system Darwin --machine arm64
shasum -a 256 build/*_generation_probe
```

Verify the executables and keep their three digests as `CPU_SHA`,
`METAL_SHA` and `OPENCL_SHA`. The receipt pins the measured builds.
Use fresh outputs outside the repository. Add `--details` for the local
per-generation metrics, component extrema, step evidence and process times.

```sh
results=$(mktemp -d)
for stage in preflight complete; do
  flag=
  if [ "$stage" = preflight ]; then flag=--preflight; fi
  python3 -B tools/measure_apple_generations.py $flag \
    --cpu build/cpu_generation_probe --cpu-sha256 "$CPU_SHA" \
    --metal build/metal_generation_probe --metal-sha256 "$METAL_SHA" \
    --opencl build/opencl_generation_probe --opencl-sha256 "$OPENCL_SHA" \
    --output "$results/$stage.json" || exit 1
done
```

## Check the Mac decoder capacity

The compact receipt omits per-generation counters. For the operating
system and compiler above, all 1,500 shared steps reported 37,360 bytes
of pageable capacity. This is the decoder's reported capacity for this
build. Allocation sizes can differ on other platforms. Each probe checks
the second decode against the first and the driver checks both processes
on every backend before retaining a shared step.

Use the three digests and fresh output directory from the preceding block.
This repeats the complete measurement with step evidence. The following
check hashes ASCII rows in pattern, quality and generation order. Each
line has four space-separated fields and ends with LF. Process times
play no part in this digest.

```sh
python3 -B tools/measure_apple_generations.py --details \
  --cpu build/cpu_generation_probe --cpu-sha256 "$CPU_SHA" \
  --metal build/metal_generation_probe --metal-sha256 "$METAL_SHA" \
  --opencl build/opencl_generation_probe --opencl-sha256 "$OPENCL_SHA" \
  --output "$results/details.json" || exit 1
python3 -B - "$results/details.json" <<'PY'
from collections import Counter
import hashlib
import itertools
import json
from pathlib import Path
import sys

data = json.loads(Path(sys.argv[1]).read_bytes())
if not data["full_reference_match"] or data["generations_per_case"] != 50:
    raise ValueError("use a complete run with --details")
expected = itertools.product(
    "flat ramp edges checker noise".split(),
    "low medium high filmscan1 filmscan2 filmscan3".split(),
    range(1, 51),
)
values = []
for case in data["records"]:
    for row in case["rows"]:
        key = case["pattern"], case["quality"], row["generation"]
        size = row["step_evidence"]["host_pageable_capacity_bytes"]
        if next(expected, None) != key or type(size) is not int or size < 32768:
            raise ValueError("invalid generation or host capacity")
        values.append((*key, size))
if len(values) != 1500:
    raise ValueError("incomplete matrix")
payload = "".join(f"{p} {q} {g} {v}\n" for p, q, g, v in values)
print(Counter(v for _, _, _, v in values))
print(hashlib.sha256(payload.encode("ascii")).hexdigest())
PY
```

The measured output was `Counter({37360: 1500})` and
`2011db373ae0dae7a5e59b94f4eb5245d9d7b77b2344299d36ed9dbfe873202f`.

## Checks on the measured run

The original measurement used the code at
`74ea277e255c21d057a0c0f869a1cf1b246663ad`. Its build already exported
the compilation database. The first published command omitted that option.
The [fresh Ninja check](https://github.com/louis-0hrs/HyperCine/pull/838#issuecomment-8207541764)
at `7b404d97f77abbfdd2a63757c79e83ca64291b5a` explicitly enabled it with
no inherited setting. This produced 147 compilation entries, the same
three probe binaries and **282/282** in 427.28 s. The clarification at
`482c1d5ab349fc3e1523d03f75c4071908dad5de` only added explanatory text.
The two strict JUnit files below identify the runs separately.

A three-generation FilmScan 3 ramp and all 30 first pictures passed before
the full run. Python 3.9.6 with details and optimized 3.12.16 gave the same
compact result. Wall times were 85.41 s and 72.45 s. The detailed run's
reported peak RSS was 588,103,680 bytes. These include process launch,
trace parsing and checking. They are unsuitable for throughput comparisons.

- Strict Release **282/282** in 423.31 s. A separate serial pass of all
  GPU-required cases passed **17/17** in 107.61 s. The ordinary CPU probe
  stayed byte-identical across the guarded source changes. The CPU-only
  configuration passed **264/264** in 324.15 s with both GPU options off.
- The portable tests passed **7/7** and the existing CPU controls **8/8**
  in both interpreter versions, normal and optimized. The CPU trace reader
  now rejects duplicate fields, including nested counters.
- Two temporary builds with the frontend binding removed failed their
  dispatch checks. The command refused both, a CPU substitution, swapped
  backends, a missing executable and a wrong digest, in both modes. All 12
  calls returned 1 without publishing a report. Defining both flags fails
  compilation.
- ASan and UBSan repeated the preflight and all 30 complete chains.
  Only executable hashes changed in the compact output. LeakSanitizer was
  off. Separate Release `leaks --atExit` checks on 50 generations of
  FilmScan 3 noise reported zero leaks for each GPU probe.

| Artifact | SHA-256 |
|---|---|
| Compact receipt | `f4572c3cd4f6c71d73ef77f78f0d73ce9076052bb0ad48469bf4ec0142a1c8f6` |
| Local detailed receipt | `0aa0c0b8c15b2039918d87192b58625fe7190bba30ebd0f1e8b0c9c0bd58f5b0` |
| ASan and UBSan compact receipt | `2b177bde4271685edd94d725e14cc9049afd717ec3e39bcc3df052b37a9cb6ba` |
| Original strict JUnit (423.31 s) | `bbb324a7e17cb57ada417270dc7d38aafd84cb729d84ea3d842602a1d6bc6189` |
| Fresh Ninja strict JUnit (427.28 s) | `67afc51458abc03d409c5d1a200c08ba5b23d82cefa55a7153ffc18f99b803ad` |
| CPU-only JUnit | `f629b33ef1cca8a617aca985ea2a24b4749b5c8b4892c82025bc0c538f569631` |
| Serial GPU JUnit | `f5b017bb6b9d15424bb660e9d4c255dabd3748bcb72e09fa4ccd9ad94b259633` |
