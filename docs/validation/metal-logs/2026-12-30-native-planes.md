<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->
# Native Metal encoder planes at six qualities

Apple M2 Pro, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101, CMake
3.31.5, Ninja, Python 3.9.6, FFmpeg 7.0. Tested the changes here over
`4a559601a40a33d899b0f5d7e9d614da3d1bbd69`. The unmodified standalone
library and ordinary CLI retained their Release hashes. The change to the
CLI source is confined to the `HYPERCINE_METAL_AUDIT` build.

## What ran

The private Metal frontend takes top-down Y/Cr/Cb without a color dispatch.
The file interface takes little-endian 16-bit words in Y/Cb/Cr order.
The test includes the internal upper endpoint 1024. The comparison uses
explicit scalar wavelets, the shared host quantizer (including its arm64
SIMD path) and the existing packet writer. The session capability query
still refuses native Metal input for all six qualities before allocation.

`encoder_metal_session_packets` exercises both full coefficient hashing and
diagnostics off. Each sequence uses three different frames. Before each
encode, a separate audit compares the active samples in all three input
planes and 36 wavelet bands with packed CPU results. A forced error after
actual GPU completion on frame index 1 must preserve state and the
diagnostic serial. The same frame then retries successfully.

| Geometry | Profiles | Sequences | Packets | Surface audits | Retries | Peak Metal buffer bytes per frontend |
|---|---|---:|---:|---:|---:|---:|
| 128×24 | FilmScan 3 | 2 | 6 | 6 | 2 | 34,560 |
| 256×256 | FilmScan 3 | 2 | 6 | 6 | 2 | 737,280 |
| 1920×1080 | All six | 12 | 36 | 36 | 12 | 23,328,000 |
| 3840×2160 | All six | 12 | 36 | 36 | 12 | 93,312,000 |

Each sequence used 7 command buffers and waits, 21 uploads, 189 wavelet
dispatches and 117 audit readbacks. Writer calls and the failed attempt
added zero readbacks. Each frontend held 41 buffers in one workspace
generation. The table excludes the separate file-audit wrapper check,
boundary cases and existing BGRA tests. The wrapper checks every stored
word of the 39 packed results and requires actual Metal counters.

The test checks complete CFHD bytes, tag −80 in the writer prefix, all
quantization and scale entries, frame index, carried size, rate state,
and all 30 hashes when enabled. The first quantizer tables must distinguish
all six profiles. A profile change after the first packet must fail.
Invalid shape, stride, extent and codes −1 and 1025 are refused cold
and warm. At UHD the 3840×2160 luma plane fills the element budget.
A backed 3848-word pitch is therefore a refusal. Both chroma pitches
vary independently within the budget. At HD the luma pitch varies too.

Twelve isolated substitutions failed as expected. They covered missing
profile selection on the GPU side or on both sides, a different backend, loss of
the failure injection, a state reset, an altered hash, duplicate profiles,
a valid plane substituted for the over-budget control, CPU substitution
in the audit, one color or band error, and skipping the comparison.

## Original packet replay

The [machine-readable receipt](2026-12-30-native-planes.json) covers
14 ordered sessions against existing Windows SDK originals. Verified the
1,760-entry transfer index and all 5,970,674,259 bytes before the replay.
Each of CPU BGRA, audited Metal BGRA and audited Metal planes matched
all **342 complete packets and 10,260 coefficient hashes**. All three
trace files agreed byte for byte within each session. The four ordered
normalized digests also matched the [earlier receipt](2026-12-28-encoder.json).

- Six 16-frame 1080p sessions, one per quality.
- Two 120-frame 1080p sessions, FilmScan 2 and 3.
- Six single UHD frames, one per quality.

The CPU command wrote the native inputs with `--reference-yuv`.
For each packet the four variable fields came from the original, exactly
16 GUID, 10 date, 8 time and 11 timecode bytes. No padding or compressed
payload was supplied. Flipping one GUID bit in the UHD FilmScan 3 control
changed exactly that bit in each Metal output. Normalized bytes stayed
equal. To reproduce the ordered digest, hash the UTF-8 encoding of
`json.dumps(receipt["rows"], sort_keys=True, separators=(",", ":"))`.
Each packet group hashes the concatenated binary SHA-256 digests in
frame order, including for a one-frame group.

## Checks and boundaries

| Run | Result | Seconds |
|---|---:|---:|
| Strict Release with Metal, OpenCL and six archive settings | 291/291 | 516.88 |
| Release 4K contract, mandatory Metal audit and CPU-only gate | 3/3 | 38.28 |
| Release session, memory, admission, mandatory Metal stages | 4/4 | 14.38 |
| Debug session, memory and admission with Metal API and shader validation | 3/3 | 137.24 |
| ASan and UBSan on C++ and Objective-C++, same three tests | 3/3 | 76.33 |

LeakSanitizer was disabled. A separate Release `leaks --atExit` session
reported zero leaks. Debug and sanitizer builds also reproduced the
small native CLI packet and trace. Across both hash modes and six profiles the Release file checks matched
36 packets and 12 traces. Seven malformed
cases failed without publishing output. An invalid sample on the second
frame retained only the complete first packet in the private incomplete
stage, consistent with the output transaction contract.

The mandatory 4K test now exercises the CLI selection itself. CPU BGRA,
audited Metal BGRA and audited Metal native all ran the same ordered
16-frame synthetic FilmScan 3 session. All packets and traces agreed.
FFmpeg decoded all 48 samples, with ffprobe confirming 3840×2160 and
yuv422p10le, 33,177,600 bytes per frame. The native input files add up
to 530,841,600 temporary bytes. A separate CPU-only one-frame invocation
keeps the existing behavior. The portable contract passed 18/18 with
Python 3.9.6 and 3.12.16, both normal and optimized.

The gate checks that every reference file is regular, has the expected
size and can be read to the exact end before starting the native encoder.
A missing file, stat error or read error stops the test after the two
BGRA calls. A rejected or timed-out native encoder stops it after three.
All five cases exit with status 1 and a fixed diagnostic, without printing
paths or starting ffprobe or FFmpeg. The four Release artifacts below
are byte-identical to the first run at `3df94d84`. The updated JUnit
digests cover the additional failure controls.

The 16 UHD frames are synthetic. The original SDK evidence at UHD is
one frame per quality. FFmpeg verifies interoperability here. These
checks do not qualify decoder pixels, production admission, throughput,
8K, normative VC-5 or editor support.

## Reproduction

A standalone build with tests, Metal and required external decode enabled
is sufficient for these checks. Use a fresh build directory. The full
archive inventory additionally uses the [existing corpus settings](2026-12-28-encoder.md#reproduce-the-checks),
OpenCL and benchmarks enabled, and the two SDK archive settings below.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_OPENCL=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=ON
cmake --build build --parallel 2
ctest --test-dir build -C Release -V --no-tests=error \
  -R '^(encoder_metal_session_packets|filmscan3_(4k_gate_contract|metal_4k_ffmpeg_gate|cli_4k_ffmpeg_gate))$'
```

For the recorded full inventory, also pass these options at configure
time with private directories already set in the environment. The test
count is specific to this revision.

```sh
cmake -S . -B build \
  -DHYPERCINE_REFERENCE_CORPUS_ROOT="$HYPERCINE_REFERENCE_CORPUS_ROOT" \
  -DHYPERCINE_FS3_SEQUENCE_ROOT="$HYPERCINE_FS3_SEQUENCE_ROOT" \
  -DHYPERCINE_QUALITY_ORACLE_ROOT="$HYPERCINE_QUALITY_ORACLE_ROOT" \
  -DHYPERCINE_ISSUE46_GROUP_A_CORPUS="$HYPERCINE_ISSUE46_GROUP_A_CORPUS" \
  -DHYPERCINE_WINDOWS_SDK_ROOT="$HYPERCINE_WINDOWS_SDK_ROOT" \
  -DHYPERCINE_SDK_GAP_CORPUS_ROOT="$HYPERCINE_SDK_GAP_CORPUS_ROOT" \
  -DHYPERCINE_SDK_GAP_INDEX_SHA256=dfb7cace17a73b7bfd1871be545d07acf14692adaafda25907370edec5b6dffb
cmake --build build --parallel 2
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64
```

The following file check needs no private corpus. It leaves the outputs
in a fresh temporary directory. Each Metal row must show 3 uploads,
27 wavelets, 39 readbacks, one command and 41 buffers. FilmScan 3
packet SHA-256 was `6010c40008fb249b824d09145ca1ddc053d96201c9be89c3d5bf7c259a7ee581`.

```sh
set -eu
d=$(mktemp -d)
mkdir "$d/input"
python3 - "$d/input/sample.yuv" <<'PY'
import struct, sys
from pathlib import Path
Path(sys.argv[1]).write_bytes(b"".join(
    struct.pack("<H", (7*x + 13*y + 101*c + x*y) % 1025)
    for c in (0, 2, 1) for y in range(24)
    for x in range(64 if c else 128)))
PY
for q in low medium high filmscan1 filmscan2 filmscan3
do
  for backend in cpu metal
  do
    exe=build/hypercine_encode_filmscan3
    if [ "$backend" = metal ]; then exe=${exe}_metal; fi
    "$exe" --geometry 128x24 --quality "$q" --input-yuv422p10le \
      "$d/$backend-$q" "$d/input/sample.yuv"
  done
  for f in frame_0000.cfhd trace.json
  do
    cmp "$d/cpu-$q/$f" "$d/metal-$q/$f"
  done
done
shasum -a 256 "$d/metal-filmscan3/frame_0000.cfhd" | cut -c1-64
```

To repeat the raw SDK comparison with the native input files, use the
[unmasked replay](2026-12-28-encoder.md#unmasked-originals) with assertions
enabled. Replace its block from `traces = []` through
`assert traces[0] == traces[1]` with the following code inside the
temporary directory context. Keep the original metadata and input checks.

```python
            cpu = scratch / "cpu"
            native = scratch / "native"
            args = ["--geometry", geometry, "--quality", profile, "--metadata-binary", meta]
            subprocess.run(["build/hypercine_encode_filmscan3", *args,
                            "--reference-yuv", cpu, *inputs], check=True, capture_output=True)
            planes = [cpu / f"frame_{i:04d}.reference.yuv" for i in range(n)]
            run = subprocess.run(["build/hypercine_encode_filmscan3_metal", *args,
                                  "--input-yuv422p10le", native, *planes],
                                 check=True, capture_output=True, text=True)
            expected = (f"Native Metal uploads={3*n} wavelets={27*n} "
                        f"readbacks={39*n} commands={n} buffers=41")
            assert run.stdout.splitlines().count(expected) == 1
            assert f"audited frames={n} levels={9*n}" in run.stdout
            assert (cpu / "trace.json").read_bytes() == (native / "trace.json").read_bytes()
            for i, original in enumerate(sdk):
                name = f"frame_{i:04d}.cfhd"
                assert (cpu / name).read_bytes() == (native / name).read_bytes() == read(original)
```

| Release artifact | SHA-256 |
|---|---|
| Session test | `6eea09594c9323ceb4a5391bad5678f589add0064be6df03faf08b8dd309f0a1` |
| Ordinary CLI | `31415397546cd7e90a6e4644065ae50586fad801f72f4d755ec2ddcb6c1ffeaa` |
| Metal audit CLI | `de515ca61fc84c581c0b2cd237bcf26ea9e803a4f08083a7ef778fd7a8e40996` |
| Standalone archive | `548ec5e48ec1e086cd4b1a213308edd14b24fe30e2675c056bc6512f18a718b4` |
| Strict JUnit | `d3ac661c9431ac36c9a7ade914ad9708434cc59b08ef0582a020634d93789cab` |
| 4K JUnit | `d3f5f0dcf6d3ca48319d83fb06b25b3c8ba4c5b2c7bcef6362c7dca3e6adb967` |
| Original packet receipt | `31b0b7948af7f1814998f577c0bffe3d3cfed80495afeb960b4ffed16434fbc2` |
