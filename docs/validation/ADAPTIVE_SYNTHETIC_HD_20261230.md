<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
     The same terms cover the companion adaptive_synthetic_hd_20261230.csv data. -->
# Adaptive CFHD on four reproducible native HD pictures

For [#383](https://github.com/louis-0hrs/HyperCine/issues/383), all six
qualities changed after the first generation. **Every transition between
generations 1 and 50 changed at least one active value** in the complete
four-picture order. No complete order repeated, including the input.
This experiment uses the current HyperCine CPU encoder and Full CpuHost
decoder. Independent pixel qualification remains open. These data set no
preset tolerance and establish no SDK, GPU, VC-5 or product qualification.

## How much changed

The [108 component rows](adaptive_synthetic_hd_20261230.csv) pool each
component across the four pictures at generations 1, 2, 5, 10, 25 and 50.
Here each column counts unequal 10-bit values out of 16,588,800.
`a vs b` compares the decoded generation `a` with reference `b`. Generation
0 is the synthetic input.

| Quality | 1 vs 0 | 2 vs 1 | 50 vs 0 | 50 vs 1 | 50 vs 49 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Low | 8,455,380 | 872,968 | 8,616,492 | 1,925,282 | 60,249 |
| Medium | 8,173,886 | 898,936 | 8,360,870 | 1,936,424 | 67,905 |
| High | 8,113,198 | 974,131 | 8,280,760 | 2,325,029 | 45,127 |
| FilmScan 1 | 7,839,829 | 4,116,428 | 8,580,384 | 7,863,537 | 981,075 |
| FilmScan 2 | 6,961,674 | 2,404,895 | 8,101,941 | 7,184,997 | 623,697 |
| FilmScan 3 | 6,824,028 | 2,452,524 | 8,133,664 | 7,233,149 | 739,778 |

Black stayed equal to the input. The ramp image became constant from
generation 2 through 50. The checker image repeated at a spacing of four
from 37 through 50 in Low and six from 32 through 50 in Medium. No other
checker repeats occurred. Noise never repeated at the same position.
The rate state of a later image depends on earlier packet lengths. An
individual recurrence therefore cannot establish a cycle for the order.

The lowest finite FilmScan 3 source PSNR over 600 individual component
comparisons was **44.230704 dB** on the noise luma at generation 50.
Every comparison passed the existing strict 35 dB bound. Infinite PSNR
means exactly zero squared error. The bound applies to FilmScan 3 only.

## Experiment

The [generator](../../tools/measure_synthetic_adaptive.py) starts in the
native domain. Each 1920×1080 image consists of top-down Y, Cb and Cr
planes in unsigned 10-bit little-endian 16-bit words. Horizontal 4:2:2
pairs use even luma positions as the chroma origin. Pitches are 3,840,
1,920 and 1,920 bytes, without padding. Use the existing progressive
legacy CFHD path at 30/1, GOP 1, VideoSystems range and BT.709 matrix.
There is no conversion, resampling, display transform, alpha or dither.

| Position | Picture | Definition |
| ---: | --- | --- |
| 0 | Black | Y 64, Cb and Cr 512 |
| 1 | Noise | Seed `0x1337BEEF`, one unsigned 32-bit stream in plane order. Update `s = 1664525*s + 1013904223` modulo 2³² before each value. Emit `384 + (s >> 24)`. |
| 2 | Checker | Tiles 17 samples wide by 13 lines, alternating 64 and 940 in Y, 64 and 960 in chroma. Top left is low for Y and Cr, high for Cb. |
| 3 | Ramp | Repeat the same horizontal ramp on each line. Floor the linear interpolation between the checker endpoints, including both ends. Reverse Cr after rounding. |

The four inputs together occupy 33,177,600 bytes with SHA-256
`09012a56beb771b6eb948f07814249e5fa4335f076ff77ac4082226da8158bfc`.
The generator also checks all four individual digests.

The [probe](../../tests/macos_adaptive.cpp) and
[shared checks](../../tools/measure_macos_adaptive.py) follow the
[adaptive feedback protocol](ADAPTIVE_HD_20261230.md#feedback-and-repeatability).
The [camera experiment](ADAPTIVE_HD_20261230.md) keeps its separate
input, pilot and Apple device requirements.

1. Recreate the encoder once per full order with frame index 0, limiter
   4, prior bytes 0 and overrate 0. Carry state through all four positions.
   Use the scalar CPU wavelet, production host quantizer and packing
   policy, and full coefficient hashing. Keep the default GUID, date,
   time, frame number, timecode and fill. No metadata normalization.
2. Check packet framing, channel extents, metadata, subbands and signalled
   tables against the observations. Predict every rate adjustment from
   the prior state. Keep the 36 quantizers, 36 scales, 30 coefficient
   hashes and the `0x2000` prescale word in the check.
3. Decode each packet twice with one persistent decoder, one slot and
   one configured host worker. Compare both results with a third decode
   in a fresh process. Only after a byte match does the persistent
   output feed the same position of the next generation. A disagreement
   fails the experiment.
4. Save all 51 orders in memory for exact repeat detection. Each plane
   is compressed losslessly and immediately round-tripped. A different
   checksum can rule out equality. A match also requires equal compressed
   or expanded bytes. Only this history is compressed. The codec always
   receives the complete uncompressed samples.

Each per-call JSON row stores the input, output and packet SHA-256, packet
length, rate states before, during and after the call, tables, band hashes,
timing, decoder capacity and peak working set. The three error references
are `source` = x[0], `first` = x[1] and `previous` = x[n-1].
Subtract reference from current. Sum changes, signed errors and squared
errors across active samples. Divide the latter two sums by the count for
bias and MSE. PSNR is `10 log10(1023² / MSE)`. Take the largest absolute
error. Count newly reached 0 and 1023 separately. These are endpoint
observations after decoding, with no visibility into pre-clamp values.
Packet sizes are summed once per order and repeated on its three CSV
rows. Limiter and overrate are the four values actually used.

## Reproduce on Windows

Use a fresh checkout, x64 Visual Studio developer PowerShell, CMake,
Ninja and Python 3.12. The existing controls create temporary symbolic
links. Use an environment where that operation is available. The tested
standalone configuration has the repository's external smoke tools
available. Neither the probe nor the synthetic runner uses external
decoders, private pictures or the GoPro SDK.

```powershell
cmake -S . -B build-standalone -G Ninja -DCMAKE_BUILD_TYPE=Release `
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_UPSTREAM=OFF `
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_ENABLE_CUDA=OFF `
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_OPENCL=OFF `
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF `
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON -DHYPERCINE_BUILD_TESTS=ON
if ($LASTEXITCODE) { throw 'configure' }
cmake --build build-standalone --config Release --parallel 2 --target `
  hypercine_decoder hypercine_standalone hypercine_decode_core `
  hypercine_cpu_isa hypercine_quality_state
if ($LASTEXITCODE) { throw 'libraries' }
cl.exe /nologo /std:c++17 /EHsc /utf-8 /MD /W4 /WX /O2 /DNDEBUG /Iinclude `
  tests/macos_adaptive.cpp /Fobuild-standalone/adaptive.obj `
  /Febuild-standalone/adaptive.exe build-standalone/hypercine_cpu_isa.lib `
  build-standalone/hypercine_decode_core.lib build-standalone/hypercine_decoder.lib `
  build-standalone/hypercine_quality_state.lib build-standalone/hypercine_standalone.lib `
  bcrypt.lib psapi.lib /link /INCREMENTAL:NO
if ($LASTEXITCODE) { throw 'probe' }
$env:HYPERCINE_ADAPTIVE_PROBE = (Resolve-Path build-standalone/adaptive.exe).Path
Get-FileHash -LiteralPath $env:HYPERCINE_ADAPTIVE_PROBE
foreach ($opt in '-B','-BO') {
  python $opt tests/test_macos_adaptive.py
  if ($LASTEXITCODE) { throw 'protocol controls' }
  python $opt tests/test_synthetic_adaptive.py
  if ($LASTEXITCODE) { throw 'synthetic controls' }
}
```

Run the following Python from the checkout root. Direct binary capture
keeps stdout independent of shell encoding. Keep reports outside Git.
Run one profile at a time as the driver does. Each child has a 900 s
limit. The runner emits a complete report only after checking all six
profiles. On failure inspect the local diagnostics before drawing any
conclusions.

```python
from pathlib import Path
import os
import subprocess
import sys
import tempfile

out = Path(tempfile.mkdtemp(prefix="adaptive-hd-"))
tool = "tools/measure_synthetic_adaptive.py"
result = out / "run.json"
exe = os.environ["HYPERCINE_ADAPTIVE_PROBE"]
with result.open("xb") as f:
    subprocess.run([sys.executable, "-B", tool, "run", exe], stdout=f, check=True)
expected = Path("docs/validation/adaptive_synthetic_hd_20261230.csv")
for opt in ("-B", "-BO"):
    data = subprocess.check_output([sys.executable, opt, tool, "csv", result])
    with (out / (opt[1:] + ".csv")).open("xb") as f:
        f.write(data)
    if data != expected.read_bytes().replace(b"\r\n", b"\n"):
        raise ValueError("checkpoint mismatch")
```

## Windows measurement record

Windows 11 x64, Ryzen 9 5950X, MSVC 19.44.35230 Release, CMake 4.4.4,
Ninja 1.13, CPython 3.12.10. The five CPU libraries are from
`a990379dd077346491017411a59445e32bd5f543`. The measurement added only
manual test, driver and documentation changes.

| Quality | First order bytes | Last order bytes | Encode s | Decode s | Total s | Peak bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Low | 3,697,268 | 3,697,268 | 6.395 | 9.846 | 64.375 | 179,367,936 |
| Medium | 4,361,948 | 4,361,944 | 6.453 | 10.566 | 67.031 | 180,195,328 |
| High | 5,342,356 | 5,340,616 | 6.511 | 11.156 | 69.422 | 180,146,176 |
| FilmScan 1 | 6,327,420 | 5,889,200 | 6.430 | 11.558 | 70.469 | 184,213,504 |
| FilmScan 2 | 8,771,244 | 8,675,604 | 6.487 | 13.068 | 74.734 | 183,304,192 |
| FilmScan 3 | 9,604,996 | 9,478,004 | 6.975 | 14.193 | 80.484 | 184,033,280 |

Time in seconds for 200 calls per row. Encode and first decode are sums
of synchronous call durations, including the decoder's host copy and
ticket release. Total also includes process creation, the additional
decodes, transfer, comparisons, hashing and history. Peak is the largest
reported Windows working set of the persistent child in bytes. Decoder
capacity was 8,299,008 bytes throughout. The separate Python driver's
observed peak working set was 537,632,768 bytes. These observations serve
reproduction only. No throughput comparison or optimization claim.

The [first eight FilmScan 3 observations](https://github.com/louis-0hrs/HyperCine/issues/383#issuecomment-8225508024)
preceded a 1,200-packet pilot. A second local reader used little-endian
octets and accumulated squared error via `a² + b² - 2ab`. It agreed on
all 10,800 six-integer plane comparisons. The public runner then generated
1,200 new packets. Its 36,000 band hashes, all packet and output digests,
states, errors, tables, rates, capacities and repeat pairs matched the
pilot. A separate 60-digit decimal reduction of the pilot reproduced all
108 CSV rows byte for byte, as did normal and optimized Python on the
second run. All 12 shared controls and five synthetic tests passed in
each mode with the probe present.

| Artifact | SHA-256 |
| --- | --- |
| `tests/macos_adaptive.cpp` (LF) | `52685d204090eb2de148c26e3a1a01c785f0f912e182cf75f8ce4db9500f9832` |
| `tools/measure_macos_adaptive.py` (LF) | `1dd7aebe6491b1e5d671bdd6f27660cedb61ed7cb8c65557f4863b2bf1b2c57b` |
| `tests/test_macos_adaptive.py` (LF) | `6bc7bcd13f3dc01266d2da48b6165a7d4e133729f7056a09237090a67b3ddfac` |
| `tests/test_synthetic_adaptive.py` (LF) | `c3601a189fc1588fa0d1d6195870c2bc8d0e2d8f9f462da8957d4eb655ad5c41` |
| `tools/measure_synthetic_adaptive.py` (LF) | `1717fb2b53330050199699e174cf056c720a18d3d486e2d00b0793e15f22e215` |
| MSVC probe | `8f843a62b8bab1400d415a14e80ed360b5ebb7cbc6da9e4a7dec81178d702f02` |
| Six-profile report | `8504371a695e21ae9213a8a221337ef7dad0093b19cdea6930bb1b2cc127a391` |
| Stable rows | `c67508ac2229484cc94f7a6d71eac40c60f22ff58526eada1dec0ae4825371fe` |
| Component CSV (LF) | `c5341e4f89634f598af179bfbeff7d79cd05a574a0b0b6b5d76f8e5f0e57bc28` |

The driver pins the first eight FilmScan 3 packets and reconstructions
as well as one SHA-256 per profile. Stable rows use compact sorted-key
ASCII JSON, one LF per row, excluding only `ns`, `rss` and `capacity`.
The combined digest uses profile order Low through FilmScan 3. Raw report
and executable digests identify this run. Rebuilds and measured times
may differ. Offline CSV validation checks the report, row pins and
history. It cannot certify who ran a particular executable. No frames,
packets, private paths or binaries are included.

## Reproduce the synthetic order on Apple Silicon

Use the [Apple build steps](ADAPTIVE_HD_20261230.md#reproduce-on-apple-silicon)
through the export of `HYPERCINE_ADAPTIVE_PROBE`. Keep the fresh temporary
directory `out` from that block. Skip the camera setup and the camera
commands. The four input pictures are generated in memory. The paired
run requires both Metal and a GPU OpenCL device on this Mac.

```sh
set -eu
tool=tools/measure_synthetic_adaptive.py
table=docs/validation/adaptive_synthetic_hd_20261230.csv
for opt in -B -BO; do
  python3 "$opt" tests/test_macos_adaptive.py
  python3 "$opt" tests/test_synthetic_adaptive.py
done
python3 -B "$tool" run "$HYPERCINE_ADAPTIVE_PROBE" > "$out/synthetic-cpu.json"
python3 -B "$tool" run-apple "$HYPERCINE_ADAPTIVE_PROBE" > "$out/synthetic-apple.json"
for opt in -B -BO; do
  python3 "$opt" "$tool" csv "$out/synthetic-cpu.json" > "$out/synthetic-cpu.csv"
  python3 "$opt" "$tool" csv-apple "$out/synthetic-apple.json" > "$out/synthetic-apple.csv"
  cmp "$out/synthetic-cpu.csv" "$table"
  cmp "$out/synthetic-apple.csv" "$table"
done
```

`run-apple` encodes the same native planes with scalar CPU wavelets,
Metal and GPU-only OpenCL in the same child. For every position the
probe compares complete packet bytes, 30 Full coefficient fingerprints,
quantizers, scales, rate state and input preservation. It decodes the
one common packet on CpuHost. All three encoders therefore share one
checked feedback history. A device failure ends the run.

`csv-apple` requires `synthetic-hd-apple` records. The CPU `csv` command
requires `synthetic-hd-cpu`. Both validate all 200 rows per profile before
emitting any CSV. In Apple mode the shared reader checks positive device
durations and exact cumulative Metal and OpenCL counters, including
27 wavelet dispatches per device per picture. Only after these checks
does the driver exclude the two device arrays for comparison with the
unchanged Windows CPU row pins. Offline checks establish consistency of
a report. Device execution requires a live run.

## Apple measurement record

M2 Pro, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101 Release.
The probe and libraries are unchanged from
[`c55c6dcc`](https://github.com/louis-0hrs/HyperCine/commit/c55c6dcc2c317fbfc41db2b59c4a948ee09cb79e).
The two modified Python files in this measurement follow the original
Windows revision identified above. Both CPython 3.9.6 and 3.12.16 passed
the 12 shared and eight synthetic controls, normally and with `-O`.

The fresh CPU-only run and the paired device run each covered **1,200**
positions. All three paired paths emitted the same **1,885,793,336**
packet bytes per path and agreed on 36,000 band fingerprints. The reader
reproduced the six Windows row digests and all 108 component rows for
both reports, including the 44.230704 dB FilmScan 3 minimum. No complete
four-picture order repeated. Device parity does not establish an
independent reference for the shared decoder.

The Mac decoder reported 8,298,992 bytes of capacity throughout, 16
bytes less than the Windows observation. Capacity is checked locally
and excluded from the cross-platform digest as described above. An
additional local reader compared the two Mac runs with the prior
[Apple experiment](https://github.com/louis-0hrs/HyperCine/issues/383#issuecomment-8227125329).
Only times and peak memory were omitted from each like-for-like
comparison. It also recomputed the component table using 60-digit decimal
arithmetic. Supplemental negative checks rejected 262 changed reports
and nine command or input errors in each Python mode.

| Apple artifact | SHA-256 |
| --- | --- |
| `tests/test_synthetic_adaptive.py` (LF) | `148f1b6df0e43f2cbfbc17d1ad697b7ec6e95a299f083acf61bc0e713430dc1f` |
| `tools/measure_synthetic_adaptive.py` (LF) | `ee692bcbd572be5822f2fab85b492f3c8c30af350866e14fde53d136e39b8f73` |
| ARM64 probe | `3231af8ff0132bcb777d2c3a553845cd50b45f2bd1ebbfe54c5046ab8df8733d` |
| CPU report | `d3d45ccc243abd64551222f1119516d83d841ee9d69b6c76d459db26fd77a611` |
| Paired Apple report | `c9e8ec718f2d94d8c310ad02d8db7b17fcd13eb0bb497c7c0975b492b7a1b502` |
| Independent summary | `698e56592d77c66f764a19c026920ffb2187d192b72b6b204bf9cabf06dff4c7` |

Report and binary hashes identify these runs. Use the row digests and
the existing component CSV for comparison after rebuilding. No speed or
product qualification follows from the measurements.
