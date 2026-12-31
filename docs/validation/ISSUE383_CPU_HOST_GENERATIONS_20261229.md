# Native CPU generation drift on 128×64 CFHD packets

Windows x64 measurement for [#383](https://github.com/louis-0hrs/HyperCine/issues/383),
2026-12-29. Both stages ran HyperCine code. Each generation encoded the
preceding decoded pixels and decoded a newly generated packet at Full resolution.
The [compact results](ISSUE383_CPU_HOST_GENERATIONS_20261229.json) contain all
30 cases and their ordered trace digests.

## What repeated

Six flat fields survived all 50 generations exactly. Six checkerboards lost
information on the first pass and then reproduced **generation 1** exactly.
All other 18 cases changed again at generation 2. Eleven entered a cycle with
period greater than one. The remaining seven produced 50 distinct decoded
pictures and never returned to the input during the measurement.

Each cell below gives the **first equal pair** of generation indices followed
by the period in parentheses. A dash means no recurrence through generation
50. All pairs and every subsequent period were checked on the complete active
component bytes. Each repetition of an encoder input also reproduced the exact
packet and the 30 diagnostic coefficient hashes.

| Pattern | Low | Medium | High | FilmScan 1 | FilmScan 2 | FilmScan 3 |
|---|---|---|---|---|---|---|
| Flat | 0=1 (1) | 0=1 (1) | 0=1 (1) | 0=1 (1) | 0=1 (1) | 0=1 (1) |
| Ramp | 14=20 (6) | 17=19 (2) | 17=27 (10) | — | — | — |
| Step and impulses | 3=7 (4) | 13=15 (2) | 9=15 (6) | 28=30 (2) | 28=30 (2) | — |
| Checkerboard | 1=2 (1) | 1=2 (1) | 1=2 (1) | 1=2 (1) | 1=2 (1) | 1=2 (1) |
| Seeded noise | 15=21 (6) | 14=26 (12) | 16=22 (6) | — | — | — |

The Low edges case is a short reproducible example. Generation 7 equals
generation 3, generation 8 equals generation 4, and so on. The CTest control
runs through generation 11 and rejects an altered last output even when both
process transcripts agree on the alteration.

## Separating the first pass from additional drift

For each case with 50 distinct decoded pictures, the first two PSNR columns
compare Y with the source. The third compares the final Y with the first
decoded Y. The last column gives absolute code differences between those two
decoded pictures. The PSNR peak is 1023. Exact equality has zero MSE and
`"Infinity"` dB in JSON.

| Pattern | Quality | Y₁ vs Y₀ dB | Y₅₀ vs Y₀ dB | Y₅₀ vs Y₁ dB | Max change Y / Cb / Cr |
|---|---|---:|---:|---:|---|
| Ramp | FilmScan 1 | 56.71 | 38.44 | 38.72 | 100 / 113 / 99 |
| Ramp | FilmScan 2 | 60.55 | 49.24 | 50.15 | 47 / 36 / 42 |
| Ramp | FilmScan 3 | 59.91 | 46.97 | 47.72 | 79 / 39 / 36 |
| Step and impulses | FilmScan 3 | 67.77 | 60.04 | 61.38 | 13 / 65 / 65 |
| Seeded noise | FilmScan 1 | 46.76 | 28.97 | 29.22 | 235 / 235 / 196 |
| Seeded noise | FilmScan 2 | 51.66 | 40.85 | 41.50 | 91 / 88 / 84 |
| Seeded noise | FilmScan 3 | 51.70 | 38.91 | 39.51 | 103 / 73 / 69 |

Across all 30 cases, 229,315 of 491,520 active values changed on the first
pass. Generation 50 differed from generation 1 at 89,982 positions. The
lowest FilmScan 3 plane PSNR against the source was 48.1563 dB at the first
pass and 38.1375 dB across all 50 passes (noise Cr at generation 50).
Preset bitrates differ. These results set no new quality tolerance.

There were 6,149 changes in the 44,100 adjacent coefficient-hash comparisons.
For High and all three FilmScan checkerboards, two or three of the diagnostic
band hashes changed between the first two encodes even though the packets
were byte-identical. Coefficient fingerprints, packet bytes and decoded
component equality answer different questions.

## Domain and checks

* Legacy progressive GOP1 CFHD, 128×64 Y and 64×64 Cb and Cr. Top-down
  native 4:2:2 sampling with no chroma shift or resampling. Unsigned 10-bit
  words stored little-endian, low ten bits, Y/Cb/Cr pitches 256/128/128 bytes.
  Encoder planes are Y/Cr/Cb. The probe serializes the actual submitted planes
  back to public order and checks the chain against the previous output.
* The existing `yuv422p10le` patterns use nominal TV levels, seed
  `0x1337BEEF` for noise. The decoder request specifies BT.709 and
  VideoSystems. There is no range remap, color conversion, active metadata
  rendering, dither, alpha channel, residual sidecar or packet passthrough.
* Each generation is an entire one-frame sequence. A fresh scalar
  `FilmScan3Encoder` uses the selected quality and default deterministic
  metadata. The 36 quantizers and 36 scales stayed fixed within each profile.
  The driver checks the quality and prescale word `0x2000`, band order,
  three stored LL quantizers, 27 highpass quantizers and all scales against
  the packet. It also checks the intermediate LL defaults. State starts at
  frame 0, previous bytes 0 and overbitrate 0. The limiter by quality is
  0, 0, 0, 0, 8, 4. Completion records frame 1 and the actual packet size.
* The Full `CpuHost` decoder runs synchronously with a single slot and
  one host worker requested. Every packet is decoded twice in the same
  session. The driver requires two fresh processes to agree on the entire
  chain, including raw bytes and state, before using that chain for metrics.
  Any refusal, incomplete run or disagreement fails the measurement.
* This bounded result leaves adaptive multi-frame sequences, other geometries,
  GPU backends, application interoperability, standardized VC-5 and product
  qualification open. It provides no general lossless recompression guarantee.

## Independent checks on the measured run

A separate native checker used the [arithmetic from #823](https://github.com/louis-0hrs/HyperCine/blob/cca5d4295added106f88b4c2e216f311e7f71d54/tests/test_cpu_host_encoder_packets.cpp)
on the captured packets. It shared the strict packet descriptors and codebook
literals. It independently read symbols and zero runs, reconstructed all three
inverse levels with explicit floor rounding, and compared the clamped Full
values. The preflight covered all 30 initial packets and 491,520 samples.
Flipping one bit in the last sample of the last picture failed at that exact
coordinate. A fresh capture matched the recorded packet and output digests
for all 1,500 generations. The checker read 6,531,741 nonzero detail
coefficients and matched all **24,576,000** active output samples.

Before clamping, 59 reconstructed values fell below zero and 47 exceeded
1023. Another 13 were exactly on a rail. Counting rail hits alone would thus
overstate clipping. A second calculation from the stored raw planes matched
all 13,500 per-plane error records against the source, first and preceding
frames. The local reports and raw captures stay outside version control.

## Reproduce

The measurement used Windows 11 x64, MSVC 19.44 Release, Ninja and CPython
3.12.10. The encoder and decoder came from
[`7831a1e8`](https://github.com/louis-0hrs/HyperCine/commit/7831a1e8c2b32f492a3984a42d6b96a35bcac8c5).
Use this PR's sources in an x64 developer shell. Pick a fresh output directory
outside the checkout and set `HYPERCINE_RESULT_DIR` to it. The driver accepts
the hash of the locally reviewed executable. Rebuilding can change that hash.

```powershell
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release `
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF `
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF `
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF
cmake --build build --parallel 2 --target cpu_generation_probe
ctest --test-dir build -C Release --no-tests=error --output-on-failure -R '^cpu_generation_contract(_optimized)?$'
$exe = 'build/cpu_generation_probe.exe'
$digest = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLowerInvariant()
$driver = 'tools/measure_cpu_host_generations.py'
$out = $env:HYPERCINE_RESULT_DIR
python -B $driver --probe $exe --probe-sha256 $digest --preflight --output "$out/preflight.json"
python -B $driver --probe $exe --probe-sha256 $digest --output "$out/full.json"
python -B -O $driver --probe $exe --probe-sha256 $digest --compact --output "$out/summary.json"
```

Check each exit code. For a short run, add `--case edges --quality low`.
Existing reports are preserved. Preflight measures only generation 1 and
reports additional loss as unknown. Compare the summary records, sources and
profile tables between builds. The ordered trace digest covers compact JSON
arrays of input, packet and output SHA-256 digests and 30 hexadecimal band
fingerprints per generation. Displayed PSNR is rounded to six decimals in the
summary. The Y checkpoints are 1, 2, 5, 10, 25 and 50. The full report
retains every intervening per-plane metric, extremum, packet size, state,
table, host capacity and two-process duration.

The measured packets ranged from 3,484 to 35,304 bytes. The decoder reported
37,376 bytes of pageable capacity per slot, zero device and pinned storage.
The sum of the 30 two-process capture times was 20.051 s, including probe
startup, repeated decode, serialization and transfer. It excludes Python
metric computation. This is a measurement of the harness.

| Local evidence | SHA-256 |
|---|---|
| Probe source, LF | `a329feb097819ae467a8bb1b4dd94352066b3c451c89a4a82683ff0c1ca18fe7` |
| Driver source, LF | `1670a1ae7482c0f91d6e1299b883c1d8afd409bc73131f88581d2a8884432f64` |
| Windows probe | `a62f31018cab2d5df7ea00b03e33efec331c495d5537a8d3fda94a72d8a2a0d8` |
| Full report with timings | `9beac7ddd45d241b4e613d5b9c0ab3bc02e8db4494ff8a05741ca05ed219403e` |
| Summary, LF | `49353d24fb69a29335f8dbe2e08f81c10b65420af9616822f43fcdcde017bc48` |
| Ordered capture of packet lengths, packets and Full samples | `cfb2e3c500fa38cc6e345cd50e1bfef78ce17021cad9eade515cfc7320bcf793` |
