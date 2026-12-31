<!-- Copyright (c) 2026 HyperCine Contributors. SPDX-License-Identifier: MIT OR Apache-2.0 -->

# CPU Host decode at four wavelet resolutions on Apple M2 Pro

[Issue #782](https://github.com/louis-0hrs/HyperCine/issues/782) · 2026-12-30 ·
decoder from `77a5c97ef2b53bf36c428ec861a9d431ec6ab7ad`, tree
`b50e6ffdb552dfdbf7b8ecf4b5314a5e9c52c592`. Only the manual probe, its
synthetic check and this report are added. No change to the codec, public
API, backend selection, registered tests or admission limits.

All three reductions lowered the total warm time for **384 of 384** paired
observations each, comparing adjacent levels for the same packet and round.
The sample covers progressive 1920×1080 4:2:2 p10 from six SDK quality
settings. UHD requests still fail at the coded-size limit. The rates below
cover a synchronous CPU call with input already resident. They do not predict
file playback, GPU performance or product compatibility.

## Reproduce the public check

Run from the repository root on Apple Silicon with CMake, Ninja, Apple Clang,
Python 3 and FFmpeg available. The program uses the macOS SDK's CommonCrypto
digest and process memory APIs. It is built separately from the benchmark
targets. For the full suite, also build the remaining targets and run CTest
without the filter.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_OPENCL=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 3 --target hypercine_encode_filmscan3 \
  test_inverse_plane_tail test_decoder_cpu test_cpu_host_picture \
  test_cpu_host_encoder_packets test_reduced_decode_reference
ctest --test-dir build -C Release --output-on-failure --no-tests=error \
  -R '^(cpu_inverse_plane_tail|test_decoder_cpu|cpu_host_picture|cpu_host_picture_reduced|cpu_host_encoder_packets|reduced_decode_reference)$'
clang++ -std=c++17 -arch arm64 -O3 -DNDEBUG -Wall -Wextra -Werror -pedantic-errors \
  -Iinclude benchmarks/macos_cpu_reduced.cpp build/libhypercine_decoder.a \
  build/libhypercine_decode_core.a -o build/macos_cpu_reduced
python3 -B benchmarks/verify_macos_cpu_reduced.py build
```

The Python check creates a deterministic BGRA ramp with channel-specific
edges, encodes it at Low through FilmScan 3 and checks the quality stamps,
six packet hashes and 24 picture hashes. Its expected aggregates use the
binary SHA-256 digests in profile order, then Full through Eighth within
each profile for pictures. There is no timing threshold. It requires no
archived media. Each picture covers active Y, Cb and Cr in that order, top
down, little-endian 16-bit words. Chroma has half as many columns as luma.

The original derivation compared all 24 outputs byte for byte with the
[separate entropy reader and inverse](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8204584129)
using the Python packet descriptors. The implementations share codebook
constants. FilmScan 3 Full PSNR against the pre-transform p10 planes was
57.9960, 56.7519 and 57.3180 dB for Y, Cb and Cr respectively, with peak 1023.
Reduced references come from the corresponding inverse stage. These are
mathematical checks, without a claim of independent SDK pixel conformance.

To collect one JSON record per level, set `PACKET` to an independently
verified 1920×1080 packet for this dialect. Keep the same file for all runs.

```sh
for level in full half quarter eighth
do
  build/macos_cpu_reduced "$level" "$PACKET" || exit 1
done
```

## Timing design

* Apple M2 Pro, six performance and four efficiency cores, 16 GiB,
  macOS 26.5.2 arm64, Apple Clang 21.0.0.21000101, CMake 3.31.5,
  Ninja 1.13.2, Release. System-managed scheduling and clocks.
  One `CpuHost` slot, one worker requested, BT.709 video range,
  top-down planar `HostYUV422P10`. No GPU build or fallback.
* The private run used the 16 original HD packets per profile from the
  [verified SDK set](https://github.com/louis-0hrs/HyperCine/issues/381#issuecomment-8204584129).
  The 96 packets total 141,160,100 bytes. The separately generated public
  ramp is excluded. Four rounds, 1,536 fresh processes. For each round,
  profile and frame in ascending zero-based order, add their three indices
  modulo four to each of `[0, 1, 3, 2]` modulo four. Levels 0–3 run from
  Full to Eighth. Every level takes each position once per packet.
* One aligned input read per process, followed by SHA-256, decoder construction
  and initialization. Cold means the first request in that process. There
  is no OS cache flush. Each cold request is followed by three warmups and
  twelve timed warm requests on that packet. Per level there are 384 cold
  calls and 4,608 warm calls. The three intervening samples remain in the
  JSON arrays and are excluded from both groups.
* `view_ns` starts before `QueueDecode` and ends after `WaitForDecode` and
  `GetHostOutput`. Every result is checked for its ticket, shape, tight
  aligned pitches, range and active digest. Release is timed separately.
  The probe checks capacity while held and after each release. Checks,
  hashing and input I/O fall outside the view interval. Checks between calls
  can affect caches. The untimed final replay compares all planes with a
  direct worker call and checks that worker's entropy and inverse masks.
* The parent measures a complete child process with a monotonic clock.
  This includes launch, I/O, initialization, all 16 requests and releases,
  checks, the final replay, direct worker, JSON and teardown. It excludes
  preparation of the input file. Process time is per invocation. It cannot
  be divided by 16 to recover view latency.

### Latency and throughput

Pooled view times in milliseconds. Medians use the middle pair for even
counts. P95 uses the item at one-based rank `ceil(0.95 × count)`.

| Level | Cold median | Cold p95 | Warm min | Warm median | Warm mean | Warm p95 | Warm max |
|---|---:|---:|---:|---:|---:|---:|---:|
| Full | 28.4882 | 113.9176 | 16.0938 | 27.7488 | 38.7300 | 113.1751 | 142.8638 |
| Half | 7.4348 | 33.1771 | 3.6141 | 7.4304 | 11.0251 | 32.9259 | 60.0486 |
| Quarter | 1.3374 | 5.8311 | 0.8495 | 1.2663 | 2.1412 | 5.7720 | 16.5869 |
| Eighth | 0.0882 | 0.1016 | 0.0635 | 0.0675 | 0.0691 | 0.0774 | 0.3111 |

Warm FPS divides count by summed view seconds. MPix/s uses coded luma
dimensions for input equivalence and returned luma dimensions for output.
Relative FPS divides by the Full rate. Release, initialization and whole
process columns show separate medians. Release uses warm calls only.

| Level | FPS | Input MPix/s | Output MPix/s | Relative FPS | Release µs | Init µs | Process ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| Full | 25.8198 | 53.5399 | 53.5399 | 1.0000 | 0.9170 | 5.2090 | 576.9017 |
| Half | 90.7023 | 188.0804 | 47.0201 | 3.5129 | 0.2080 | 5.1670 | 158.8122 |
| Quarter | 467.0200 | 968.4127 | 60.5258 | 18.0877 | 0.2090 | 5.1670 | 34.1041 |
| Eighth | 14466.4102 | 29997.5482 | 468.7117 | 560.2844 | 0.1660 | 5.2915 | 7.3123 |

Warm view medians by quality in milliseconds, 768 observations per cell.

| Profile | Full | Half | Quarter | Eighth |
|---|---:|---:|---:|---:|
| filmscan1 | 35.4040 | 7.8581 | 1.2415 | 0.0673 |
| filmscan2 | 41.4200 | 8.7524 | 1.3055 | 0.0674 |
| filmscan3 | 41.5292 | 8.7771 | 1.3113 | 0.0676 |
| high | 30.9405 | 6.8931 | 1.1476 | 0.0673 |
| low | 25.2211 | 6.5184 | 1.1015 | 0.0677 |
| medium | 26.3384 | 6.7292 | 1.1179 | 0.0675 |

All maxima are retained. The longest Full call was FilmScan 3 frame 6,
whose four round maxima ranged from 138.33 to 142.86 ms. Half peaked on
FilmScan 3 frame 8 at 60.05 ms, versus 33.17–33.68 ms in the other rounds.
Quarter and Eighth peaked on FilmScan 1 frame 8 in the last round, at
16.59 and 0.311 ms respectively. The other three maxima for that frame
were at most 5.55 and 0.071 ms. The cause of the last-round spikes is
unresolved. No outlier filtering or change to a dispatch policy follows.

## Memory and work performed

Bytes below show the one-slot increase in pageable capacity above an
observed 4,592 bytes, and the maximum process high-water marks reported
by macOS `getrusage` across invocations of each level. The checkpoints are
after reading and hashing the input, at the first returned view, and after
the sixteenth release, before the extra witness. RSS includes the process,
input, allocator and checks. Maxima may come from different processes.

| Level | Held bytes | Input peak | First view peak | Peak through warm calls |
|---|---:|---:|---:|---:|
| Full | 8294400 | 6995968 | 27623424 | 37617664 |
| Half | 2073600 | 6995968 | 12730368 | 16089088 |
| Quarter | 518400 | 6995968 | 8060928 | 8650752 |
| Eighth | 129600 | 6995968 | 7290880 | 7307264 |

A separate untimed run observed the public requests on **all 336** original HD
packets, including the two 120-frame sequences. The observer redirected the
worker symbol only in a separate build of the decoder call site. It passed
a trace to the unchanged Release worker and counted calling-thread 32-byte
aligned C++ allocations from submission through release. Ordinary heap,
stack, allocator overhead and any unrelated threads are outside that count.
All **1,344** successful requests visited the worker once, matched the
reference picture digests and had the following allocation and trace values.

| Level | Output | Bands | Inverse stages | Requests | Requested bytes | Peak live bytes | Largest block |
|---|---|---:|---:|---:|---:|---:|---:|
| Full | 1920×1080 | 30 | 9 | 51 | 27502080 | 10371840 | 4147200 |
| Half | 960×540 | 21 | 6 | 36 | 6750720 | 2593920 | 1036800 |
| Quarter | 480×270 | 12 | 3 | 21 | 1559040 | 648960 | 259200 |
| Eighth | 240×135 | 3 | 0 | 6 | 259200 | 162000 | 64800 |

Bands and stages count distinct successful trace bits across three planes.
Each plane's entropy masks were 0x3ff, 0x07f, 0x00f and 0x001. Inverse
masks were 7, 6, 4 and 0. Bitsets alone cannot detect repeated execution
of an individual band. The 1080p allocation rows also match the earlier
[Windows observation](https://github.com/louis-0hrs/HyperCine/issues/782#issuecomment-8189731434).
The decoder reported zero device bytes, pinned bytes and CUDA allocations.
No device transfers were measured.

For the first HD packet of each profile, the observer made each tracked
allocation fail once. All **684** trials returned `OutOfMemory` with no
public view or live tracked blocks, restored base capacity, released the
failed ticket exactly once and then decoded the same packet correctly.
The six original UHD packets were also tried at every resolution with
3840×2160 configured maxima. All **24** returned `InvalidSample` before
a reconstruction call or tracked allocation. The worker's current coded
limit is 1920×1088 regardless of the requested output. There is no UHD
timing, change to [P7.B](https://github.com/louis-0hrs/HyperCine/issues/47)
or extrapolation to other profiles.

## Verification and identity

* Each of arm64 Release, arm64 ASan/UBSan and x86-64 Release under Rosetta
  passed the six focused tests, the synthetic six-packet check and a
  separate 24-invocation SDK pilot. Instrumented and translated results
  are excluded from the time tables. Apple `leaks` reported zero leaks at
  exit for each level on the generated FilmScan 3 packet.
* Each build rejected 38 invalid invocations or inputs. The checker plus
  the expected picture comparison rejected 519 modified result rows and
  accepted the four original controls. A second calculation using exact
  integer totals and rational arithmetic checked 1,876 aggregate metrics.
  Recomputations on Python 3.9 and 3.12 with and without optimization
  agreed. Thirty changes to paired records or memory accounting were rejected.
* A fresh run of the public recipe reproduced the encoder and measurement
  binaries byte for byte. Timings and process memory vary on each run.
  The hashes below identify this run. The private evidence includes the
  original measurement rows, analysis scripts and allocation observer.
  Raw media and machine paths stay out of Git.

| Item | SHA-256 |
|---|---|
| Measurement source | `a6d6dfd4aadfcfb8bf88ddc1bd44ae643010d1972391380c65cbd4bd59dd643e` |
| arm64 measurement binary | `7d82dd736a0dc9d786ee1f62fe34f50293e8e86cc3c8a90038d54a0bff2ec1c1` |
| arm64 scalar encoder | `0d6409e67d28f7ffb38069d5530921feba77454218613126e2249f96b6c720da` |
| Original HD reference records | `5473493213caa5e399b6cefcfa3295a2804ab3b6a048b2e4fc09dd6ed0dcf2db` |
| Round 0 | `cc7d684ccca2e86c703ae202400694b85bd6ee614efc623861d343a3c2da2e05` |
| Round 1 | `e3ce7ceed15e9d5e69b670cde29a3ba895836319986aaad7c75b646c4369d37c` |
| Round 2 | `32d80f9c62bdce742b5dc49671ed0008a459d6a5379d9f2da416e0cf502acf23` |
| Round 3 | `29a4bba45f595a426dd7acb1e405f92129da4d6dbdcdfc10415141289b177117` |
| Memory and refusal records | `00665fd2908139e0dbff1297e0ba28c152f9cda27a4568f41bdb773d2daa2da8` |
| Aggregate report | `69555aa6cf4a036b3c6b154fcec095309a69f2ba139f863db6ee635bd51efedd` |
