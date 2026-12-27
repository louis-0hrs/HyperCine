# CFHD generation drift and decoder-specific lowpass feedback

Windows x64 CPU experiment for [#383](https://github.com/louis-0hrs/HyperCine/issues/383).
This extends the [six-quality control](ISSUE383_HYPERCINE_QUALITY_MATRIX_20261227.md)
with a matched-packet decoder check, a reconstruction audit and a bounded
feedback experiment. The encoder and both decoders are unchanged.

## Where the mean error arises

The 30 baseline chains reproduced all 1,500 packet hashes and 1,500 decoded
frame hashes from the Windows control. A scalar diagnostic reconstructed all
1,500 FFmpeg frames identically at every sample, including the three planes
and the 10-bit clipping boundaries. The same packets were decoded with the
frozen GoPro SDK using the YU64 to planar p10 adapter. Two 50-frame SDK
sessions and three fresh-process decodes at each of generations 1, 2, 5,
10, 25 and 50 agreed within each chain. This is a repeatability check for
these packets.

For the 18 drifting chains, the table averages 2,646 plane observations
equally across three patterns, six presets, generations 2 through 50, and
Y, U and V. Each value is in final 10-bit sample units per encode/decode
step. The flat and checker controls have zero additional loss and are
reported separately.

| Contribution | Mean signed change |
| --- | ---: |
| Encoder middle-level prescale | +0.121483 |
| Inverse predictor rounding, all levels | +0.124739 |
| Inverse floor division by two, all levels | −0.720897 |
| Final clipping | +0.000225 |
| Total HyperCine → FFmpeg | −0.474450 |
| Matched packet, HyperCine → GoPro SDK | −0.069220 |

The encoder uses prescale 0, 2, 0. For every 8×8 tile, the deepest lowpass
is the sum of eight 4×2 block sums, each rounded up after division by four.
The audit checked every stored lowpass against that formula. Its quantizer
is one, and its contribution to the reconstructed mean is the mean of the
stored lowpass divided by 16. Highpass quantization and companding change
detail and influence the parity of the inverse filter inputs. The signed
highpass terms cancel within each pair before rounding.

Each inverse pass splits a low sample into two predicted values, adds and
subtracts the detail, then floors each half independently. An odd numerator
loses half a unit. The middle level multiplies by four after its two passes.
The table reports each pass weighted by the remaining reconstruction stages.
The largest individual contribution is the horizontal middle pass.

| Inverse pass | Predictor | Floor |
| --- | ---: | ---: |
| Deepest vertical | +0.003973 | −0.029442 |
| Deepest horizontal | +0.007843 | −0.062523 |
| Middle vertical | +0.012786 | −0.128965 |
| Middle horizontal | +0.022148 | −0.243626 |
| Finest vertical | +0.052722 | −0.092876 |
| Finest horizontal | +0.025266 | −0.163466 |

For the model, see [FFmpeg 9.1 inverse filters](https://github.com/FFmpeg/FFmpeg/blob/n9.1/libavcodec/cfhddsp.c#L26-L64)
and [level ordering and scaling](https://github.com/FFmpeg/FFmpeg/blob/n9.1/libavcodec/cfhd.c#L991-L1100).
The encoder's prescale is in `src/cpu/standalone_frontend.cpp`, with the
lowpass written in `src/core/filmscan3_encoder.cpp`. The stage attribution
describes the measured FFmpeg route. It does not infer a GoPro internal
stage from the GoPro output.

## Feedback experiment

Keep generation 1 as the reference. In generations 2 through 50 encode the
previous decoded frame, decode the candidate, then compare its mean to
generation 1 in each plane. For a difference below −0.5 add 16 to each
deepest lowpass coefficient of that plane. For a difference above +0.5
subtract 16. Otherwise leave the plane alone. This is an experimental
packet copy with a range check. The packet size and highpass data do not
change during the adjustment. Use the resulting FFmpeg output as the next
input.

A 16-unit change shifts the unbounded reconstruction by one sample. The
test verifies that response before clipping and compares the clipped
prediction with the actual decoder output. A zero in the decoded image
can conceal a negative pre-clipping value. This mattered for FilmScan 1,
where checking the shift on already clipped pixels rejected valid results.

Generation 1 was identical in all 30 cases. The flat and checker control
packets and pixels remained identical to their baseline at every generation.
On the 18 drifting cases, all 54 plane MSEs against generation 1 improved
at generation 50. The equal-weight mean MSE fell from 683.895 to 144.234
(78.91%). The absolute plane mean error versus generation 1 stayed below
0.5 sample for all 49 re-encodes, compared with a mean absolute error of
23.248 at generation 50 in the baseline.

### Generation 50 Y PSNR in dB against the source

| Quality | Ramp, baseline → feedback | Edges, baseline → feedback | Noise, baseline → feedback |
| --- | ---: | ---: | ---: |
| Low | 32.44 → 45.04 | 33.42 → 49.15 | 30.32 → 34.42 |
| Medium | 32.63 → 48.73 | 33.57 → 51.77 | 31.72 → 40.15 |
| High | 32.70 → 51.31 | 33.35 → 53.10 | 32.16 → 44.85 |
| FilmScan 1 | 31.47 → 37.02 | 33.39 → 48.57 | 26.62 → 27.83 |
| FilmScan 2 | 32.52 → 45.28 | 33.42 → 53.79 | 31.15 → 36.89 |
| FilmScan 3 | 32.40 → 43.98 | 33.35 → 53.02 | 31.20 → 36.92 |

There are two important limits. First, the largest Y error against
generation 1 on FilmScan 3 noise rose from 113 to 133 despite the lower MSE.
A mean correction cannot restore fine detail. Second, on the same corrected
packets the SDK's mean signed error relative to each encoder input rose
from −0.069 to +0.405 samples. Its mean per-step MSE rose from 0.396 to
0.806. That comparison uses the FFmpeg chain's actual inputs for each
packet. It is not a GoPro re-encode chain. The correction targets a specific
decoder and needs access to a reference mean and a candidate decode. It is
unsuitable as a global encoder default on this evidence.

## Reproduction

Source `798608a1b9b9cd43319fa85287ecd741883a25be`, Windows x64, MSVC
19.44.35230, CMake 4.4.4, Python 3.12.10 and FFmpeg 9.1. The input is
native planar 128×64 `yuv422p10le`, seed `0x1337BEEF`, TV range, BT.709,
left chroma siting, no RGB conversion, fresh process and frame index zero.
The experiment does not cover adaptive multi-frame state or certify any
codec implementation. Build the CPU standalone encoder and the SDK test
adapter in separate trees. Run from the repository root in a fresh directory.

```powershell
cmake -S . -B build -G "Visual Studio 17 2022" -A x64 -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --config Release --target hypercine_encode_filmscan3
cmake -S . -B sdk -G "Visual Studio 17 2022" -A x64 -DHYPERCINE_BUILD_STANDALONE=OFF -DHYPERCINE_BUILD_UPSTREAM=ON -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF
cmake --build sdk --config Release --target decoder_sdk_dump
$ff = (Get-Command ffmpeg.exe).Source
$tools = @('--encoder','build/Release/hypercine_encode_filmscan3.exe',
    '--encoder-sha256','7ec9c01d8532ca1c8ae721167623d1f0b57f2ced29d155874106af97aebd67c4',
    '--ffmpeg',$ff,'--ffmpeg-sha256','3ab4a9c404504ebff6662d6a48661db952f88ee7fb7d5949a711cad7a763b2cf',
    '--sdk','sdk/tests/Release/decoder_sdk_dump.exe',
    '--sdk-sha256','df38551ed2c8e79285f5decf3255fa1f518dbba34b83392aa4e4d0313b857eb2')
foreach ($q in 'film3','film2','film1','high','medium','low') {
    foreach ($case in 'flat','checker','ramp','edges','noise') {
        python -B tools/measure_cfhd_dc_drift.py @tools --quality $q --case $case --output "build/base-$q-$case.json"
        if ($LASTEXITCODE -ne 0) { throw 'Baseline failed' }
        python -B tools/measure_cfhd_dc_drift.py @tools --quality $q --case $case --feedback --output "build/feedback-$q-$case.json"
        if ($LASTEXITCODE -ne 0) { throw 'Feedback failed' }
    }
}
```

Record new executable digests for a different build. The baseline reports
include per-generation signed terms in vertical/horizontal order from
deepest to finest, along with the packet and decoded frame hashes, SDK
comparison, and three pixel-error comparisons. The full reports are retained
locally. No camera footage or private reference corpus was used.
