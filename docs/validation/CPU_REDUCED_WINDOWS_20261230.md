<!-- Copyright (c) 2026 HyperCine Contributors. SPDX-License-Identifier: MIT OR Apache-2.0 -->

# Windows CPU decode of six public HD packets at four resolutions

[Issue #782](https://github.com/louis-0hrs/HyperCine/issues/782) · 2026-12-30 ·
codec at `0de15280a603d27e7987fb63f53da252ab6977cb`.
The manual probe, driver, summary tests and this receipt are the only changes.

For each of six progressive 1920×1080 CFHD packets and four rounds, each
smaller wavelet level took less total warm view time than the preceding
level. All three comparisons held in **24 of 24 pairs** in each of two
separate runs. Every level matched its own expected picture. The packet
set is the synthetic ramp from [#846](https://github.com/louis-0hrs/HyperCine/pull/846).
The [Mac timings](CPU_REDUCED_MAC_20261230.md) used different, archived
inputs. These runs give no cross-platform ranking, codec optimization
claim, UHD rate, GPU result or external qualification.

## Reproduce

From the repository root in an x64 MSVC developer PowerShell with the
Windows SDK, Ninja, CMake, Python and FFmpeg available, use a fresh build
directory. Stop on any nonzero exit. The probe keeps its historical file
name so both platforms share the timing loop. It links only to the project
libraries and system APIs. No private inputs are needed.

```powershell
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release `
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_STANDALONE=ON `
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=OFF `
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_ENABLE_METAL=OFF `
  -DHYPERCINE_ENABLE_OPENCL=OFF -DHYPERCINE_BUILD_TESTS=ON `
  -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
cl.exe /nologo /std:c++17 /EHsc /O2 /DNDEBUG /MD /W4 /WX /Iinclude `
  /Fobuild/macos_cpu_reduced.obj /Febuild/macos_cpu_reduced.exe `
  benchmarks/macos_cpu_reduced.cpp build/hypercine_decoder.lib `
  build/hypercine_decode_core.lib bcrypt.lib psapi.lib /link /INCREMENTAL:NO
ctest --test-dir build -C Release --output-on-failure --no-tests=error `
  -R '^(cpu_inverse_plane_tail|test_decoder_cpu|cpu_host_picture|cpu_host_picture_reduced|cpu_host_encoder_packets|reduced_decode_reference)$'
python -B tests/test_cpu_reduced_measurement.py
python -B benchmarks/verify_macos_cpu_reduced.py build
python -B benchmarks/measure_cpu_reduced.py build --rows
python -BO tests/test_cpu_reduced_measurement.py
python -BO benchmarks/verify_macos_cpu_reduced.py build
python -BO benchmarks/measure_cpu_reduced.py build --rows
$env:HYPERCINE_STANDALONE_CTEST_JOBS = '2'
python -B ci/run_standalone.py --build-dir build --system Windows --machine x86_64
```

The two measurement commands print separate JSON reports. Omit `--rows`
for just the summary. Keep the individual reports outside the checkout.
The focused CTest filter ran all six named tests. The new manual summary
suite passed six tests in each Python mode, including changing just the
High Eighth digest in any one round. The existing public checker passed
six packet and 24 picture identities in both modes. Its
[original derivation](CPU_REDUCED_MAC_20261230.md#reproduce-the-public-check)
explains the independent inverse comparison and its limits.

## What was measured

* AMD Ryzen 9 5950X, 16 cores / 32 logical processors, 47.9 GiB visible
  memory, Windows 11 Pro x64 build 26300. MSVC 19.44.35230, CMake 4.4.4,
  Ninja 1.13.0.git.kitware.jobserver-pipe-1, Python 3.12.10. Release, CPU only, one `CpuHost` slot and
  one worker requested. System scheduling and clocks. No concurrent
  project build or test suite during measurement.
* Each run regenerates all six packets and checks their quality tags and
  ordered identities before timing. Each packet gets a fresh probe process
  for each level and round. Add the zero-based profile and round indices
  modulo four to the order `[0, 1, 3, 2]`, with Full through Eighth as
  levels 0 through 3. Each occupies each position once per packet.
* There are 96 invocations per run. In each, time the first view on a
  fresh decoder, retain but exclude the next three warmups, then time
  twelve warm views. Per level this gives 24 first views and 288 warm
  views. Compare the twelve-view sums within the same packet and round.
  No cache flush, outlier filtering or timing threshold.
* View time covers `QueueDecode`, `WaitForDecode` and `GetHostOutput`.
  Reading the aligned packet, initialization, checking and hashing the
  active planes, and releasing the ticket are outside the view time.
  Checks between requests can affect caches. Process time includes
  supervision, launch, file I/O, initialization, all 16 requests and
  releases, checks, an extra public replay and direct worker comparison,
  JSON output and teardown. It excludes encoding and the parent's row
  verification. Never divide that process time by 16 to infer latency.

## View latency and throughput

Milliseconds. The first run used `-B`. The two repeat columns come from
the separate `-BO` run with the same native binaries. P95 uses one-based
rank `ceil(0.95 * n)`. Even-count medians average both central samples.

| Level | First median | First p95 | Warm min | Warm median | Warm mean | Warm p95 | Warm max | Repeat warm median | Repeat warm max |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Full | 42.16840 | 53.48360 | 36.64390 | 41.12240 | 43.65364 | 53.46060 | 55.38580 | 41.34295 | 54.32260 |
| Half | 12.85335 | 16.13310 | 10.64650 | 13.21535 | 13.26350 | 16.12060 | 16.94750 | 13.19050 | 18.44880 |
| Quarter | 2.98085 | 3.57310 | 2.36700 | 2.96680 | 2.91270 | 3.34870 | 3.47180 | 3.09905 | 5.42560 |
| Eighth | 0.25675 | 0.30900 | 0.21820 | 0.23500 | 0.23667 | 0.26290 | 0.36440 | 0.23680 | 0.30540 |

First run, warm FPS equals 288 divided by total warm view seconds.
Input MPix/s uses coded luma dimensions. Output MPix/s uses returned
luma dimensions. Initialization and process times are medians. Release
uses only the 288 warm calls. The Half release median is lower than the
Quarter and Eighth medians in both runs. The cause was not measured.

| Level | FPS | Input MPix/s | Output MPix/s | Init µs | Release median µs | Release p95 µs | Release max µs | Process ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Full | 22.908 | 47.501 | 47.501 | 5.95 | 287.95 | 378.20 | 1035.70 | 835.67780 |
| Half | 75.395 | 156.339 | 39.085 | 5.90 | 0.70 | 2.80 | 10.30 | 272.77350 |
| Quarter | 343.324 | 711.917 | 44.495 | 6.15 | 31.85 | 51.00 | 100.60 | 77.97455 |
| Eighth | 4225.334 | 8761.652 | 136.901 | 5.95 | 13.30 | 16.30 | 23.80 | 20.99350 |

First-run warm view medians by packet in milliseconds, 48 views per cell.

| Quality | Packet bytes | Full | Half | Quarter | Eighth |
|---|---:|---:|---:|---:|---:|
| Low | 329412 | 37.08065 | 10.86630 | 2.41865 | 0.22485 |
| Medium | 400152 | 38.07385 | 11.42085 | 2.59430 | 0.23410 |
| High | 470028 | 39.22420 | 11.79050 | 2.66950 | 0.22580 |
| FilmScan 1 | 600088 | 41.80155 | 13.39220 | 3.14070 | 0.23210 |
| FilmScan 2 | 1280696 | 51.59610 | 15.74455 | 3.27525 | 0.24115 |
| FilmScan 3 | 1343244 | 52.97165 | 15.88190 | 3.28905 | 0.24280 |

## Working set, held output and reconstruction

All sizes below are bytes. Windows `GetProcessMemoryInfo` reports
`PeakWorkingSetSize`, stored in the shared `rss_*` fields. The columns
give the maximum process high-water mark after packet hashing, at the
first returned view and after the sixteenth release, before the extra
worker check. Each maximum can come from a different invocation. These
values include the runtime, input and checks. They cannot isolate decoder
scratch allocations. See the [earlier Windows allocation observation](https://github.com/louis-0hrs/HyperCine/issues/782#issuecomment-8189731434).

| Level | Output | Entropy / inverse per plane | Held above base | Input peak | First peak | Through warm | Repeat through warm |
|---|---|---:|---:|---:|---:|---:|---:|
| Full | 1920×1080 | 0x3ff / 7 | 8294400 | 6967296 | 18960384 | 18960384 | 18948096 |
| Half | 960×540 | 0x07f / 6 | 2073600 | 6946816 | 9609216 | 9617408 | 9617408 |
| Quarter | 480×270 | 0x00f / 4 | 518400 | 6946816 | 7647232 | 7647232 | 7651328 |
| Eighth | 240×135 | 0x001 / 0 | 129600 | 6946816 | 7143424 | 7143424 | 7151616 |

In both runs the decoder's pageable capacity returned to 4,608 bytes
after every release. Each released ticket stopped returning a view.
The decoder reported zero device, immutable device and pinned host bytes
and zero CUDA allocation calls. The final untimed worker call checked all
three planes against the public replay and measured the per-plane masks
above. Masks establish which bits were set. They do not count repeated
work or instrument the timed calls. No UHD request was timed. The
[current coded-size limit](CPU_REDUCED_MAC_20261230.md#memory-and-work-performed)
applies even when requesting smaller output.

## Verification and identity

Each picture digest covers top-down active Y, Cb then Cr in tight
little-endian 16-bit words, `HostYUV422P10`, BT.709 video range.
Every sample was at most 1023. The aggregate SHA-256 values use binary
digests in quality order, with pictures in Full-to-Eighth order within
each quality. The four extra rows below group the six pictures at a
single level. Both runs agreed at every level in all four rounds.

| Ordered set | SHA-256 |
|---|---|
| Six packets | `1e2ae14d241516c2d918df03d123b1c9a4d348c5580b3668020213447bf425fb` |
| All 24 pictures | `a83eb28222b3cafe4e11e99b533bdd228f943f8cd9df122d27c7e64287e03eb4` |
| Full | `71adc6da933b455d30c896ba9dd9d7a40a6519d3139017d62a5c12c3bb300899` |
| Half | `d82605ccb828483bf51e6e7c5c23e8428b103187cb8f44d90a6190c216f1e667` |
| Quarter | `6a6aba2dae7b5cbe3b6c5ad78ac67ad598f114ca3f93de803fa8371eeada4791` |
| Eighth | `370e024ad308b63c0eca5bb92d564ac0597b9f6978ac98d5b3d6df0ffaa18267` |

A separate local calculation checked all 192 rows, counts, order,
per-round identities, paired sums, capacities and summary statistics in
both Python modes. The row checker rejected 27 modified reports per row
covering schema, duplicates, geometry, masks, packet identity, memory
and time arrays. Changing one binary picture digest in each position
also failed the ordered comparison. That gives 5,376 negative cases per
mode. Seven invalid probe invocations, including missing and empty input,
returned the expected failure and no report.

The hashes identify this build and these measurements. Timing and memory
vary. Source hashes use repository LF bytes. The JSON hashes include
the final Windows line ending from the captured standard output.

| Item | SHA-256 |
|---|---|
| Manual C++ probe | `7ff23c0b4b82fe62408984707d99145ed08156a70fb96b41d3c701ef41b6d81f` |
| Measurement driver | `20a2db0ef5b157d9bf232e6e7bc9e3412feef20d6bfae64f269a6d5f8e294dd8` |
| MSVC x64 probe | `dc1674403ec81ff32daf5c7f913b368b47f3aa10107947cd0a8ec7de8dd86388` |
| MSVC x64 encoder | `94b8a7c108e21bb8ea0c1f8728440ca06134fe5d1fa6fc50fe4818f468c85784` |
| First JSON with rows | `910eb1870a61e07db9ffae82281f20304edcaae9a7c826aa7eb10b53406e923d` |
| Repeat JSON with rows | `9893fa1e7079c28274fb5248ddeb27f922b9c04dd0699a5e11e3250604140690` |
