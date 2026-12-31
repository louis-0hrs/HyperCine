# CFHD generation drift across six HyperCine quality settings

Windows x64 CPU control for [#383](https://github.com/louis-0hrs/HyperCine/issues/383).
The encoder is HyperCine standalone and the decoder is FFmpeg. Each chain
starts with one synthetic 128×64 YUV 4:2:2 10-bit frame. Every generation
encodes the immediately preceding decoded frame with a fresh process. The
result applies to this pair of implementations and these inputs.

## Results

All 30 chains completed 50 generations. The flat field was exact at every
quality. The checkerboard changed on the first encode/decode and remained
bit-identical to generation 1 thereafter at all six qualities. The ramp,
edges and seeded noise kept changing in all 18 remaining chains. Each had
50 distinct decoded frames, no return to the source and no cycle. For those
18 chains the MSE against the source increased at every step on all three
planes. The measured quantization, scale and rate state were constant within
each chain.

For noise, FilmScan 3 had the highest initial luma PSNR. High had the highest
luma PSNR at generation 50. FilmScan 1 had the largest additional error,
including a maximum U deviation of 294 sample levels from generation 1.
The packet sizes differ across settings. These are measurements at the
actual presets, without matching the bitrates.

### Noise, Y PSNR in dB against the original

| Quality | 1 | 2 | 5 | 10 | 25 | 50 | Packet 1, bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Low | 34.44 | 34.43 | 34.37 | 34.18 | 33.00 | 30.32 | 15360 |
| Medium | 40.21 | 40.17 | 39.96 | 39.27 | 36.20 | 31.72 | 18480 |
| High | 45.22 | 45.12 | 44.45 | 42.71 | 37.58 | 32.16 | 22052 |
| FilmScan 1 | 46.71 | 46.00 | 42.84 | 38.39 | 31.56 | 26.62 | 24824 |
| FilmScan 2 | 51.44 | 50.61 | 47.59 | 43.45 | 36.72 | 31.15 | 33032 |
| FilmScan 3 | 51.47 | 50.54 | 47.24 | 43.31 | 36.64 | 31.20 | 35304 |

### Initial and additional loss

Initial PSNR compares generation 1 with the source. Additional PSNR and
maximum error compare generation 50 directly with generation 1. PSNR uses
peak 1023. A zero MSE is recorded as `Infinity`. The table excludes the flat
field, which was exact in all six settings, and the checkerboard, which had
zero additional error. Its initial Y PSNR was 44.63 dB for Low, Medium and
High, 50.66 dB for FilmScan 1 and 2, and 48.66 dB for FilmScan 3.

| Pattern | Quality | Initial Y dB | Additional Y dB | Additional max error Y / U / V |
| --- | --- | ---: | ---: | --- |
| Ramp | Low | 45.73 | 32.76 | 35 / 30 / 37 |
| Ramp | Medium | 50.80 | 32.82 | 38 / 32 / 32 |
| Ramp | High | 55.22 | 32.83 | 36 / 32 / 32 |
| Ramp | FilmScan 1 | 56.38 | 31.60 | 138 / 131 / 126 |
| Ramp | FilmScan 2 | 59.77 | 32.63 | 88 / 78 / 53 |
| Ramp | FilmScan 3 | 59.23 | 32.52 | 89 / 68 / 68 |
| Edges | Low | 50.89 | 33.54 | 30 / 33 / 33 |
| Edges | Medium | 59.70 | 33.62 | 31 / 34 / 34 |
| Edges | High | 62.41 | 33.39 | 29 / 34 / 34 |
| Edges | FilmScan 1 | 62.43 | 33.43 | 82 / 80 / 80 |
| Edges | FilmScan 2 | 68.47 | 33.46 | 38 / 41 / 41 |
| Edges | FilmScan 3 | 67.17 | 33.39 | 64 / 55 / 55 |
| Noise | Low | 34.44 | 32.62 | 31 / 33 / 32 |
| Noise | Medium | 40.21 | 32.56 | 31 / 30 / 30 |
| Noise | High | 45.22 | 32.57 | 54 / 30 / 30 |
| Noise | FilmScan 1 | 46.71 | 26.82 | 223 / 294 / 216 |
| Noise | FilmScan 2 | 51.44 | 31.38 | 141 / 147 / 158 |
| Noise | FilmScan 3 | 51.47 | 31.46 | 113 / 106 / 118 |

## Evidence

The [matrix](ISSUE383_HYPERCINE_QUALITY_MATRIX_20261227.json) includes the source digest,
measured 36-entry quantization and scale tables, encoder state, and the
ordered frame hash, packet hash and packet byte count for all 1,500 steps.
At generations 1, 2, 5, 10, 25 and 50 it records per-plane PSNR, MSE, signed
bias, absolute maximum error, changed samples, range excursions and rail
counts. `versus_original`, `versus_first` and `versus_previous` use the
source, generation 1 and the preceding frame respectively. The 30 full
reports are retained locally under their individual SHA-256 values.

All five fresh-process decodes and both same-process instances agreed on
the first packet of each chain. This tests repeatability at generation 1.
All 250 FilmScan 3 packet hashes and all 250 decoded-frame hashes also match
the [earlier control](ISSUE383_HYPERCINE_GENERATION_CONTROL_20261226.json).
The other profiles were measured independently.

The native layout is packed planar `yuv422p10le`, with 128, 64 and 64
samples per row, 16-bit little-endian storage, TV-range synthetic inputs
and seed `0x1337BEEF`. The control declares BT.709 and left chroma siting.
No RGB conversion is requested. Each step uses frame index 0, coefficient
hashing off, one requested FFmpeg decode thread and a fresh encoder. The
prior packet size and overbitrate are zero. The measured rate limiter was
4 for FilmScan 3, 8 for FilmScan 2 and zero for the other four settings.
The scratch budget was 59,383,964 bytes per chain, with a maximum observed
ledger peak of 7,012,566 bytes.

The experiment cannot attribute the drift to an individual encoder or decoder
stage. Multi-frame adaptive state, camera footage, other decoders, GoPro
interoperability and VC-5 conformance are outside this control.

## Reproduction

The encoder was built from `501704cfe2953b648f330ad751b3da2ca8eb5025` on
Windows x64 build 26300, MSVC 19.44.35230, CMake 4.4.4, Python 3.12.10 and
FFmpeg 9.1 full build. The measured runner SHA-256 is
`6911cc8b58639e1dccbc78c515a277a95cd4941ece0d706f3a50e27194dafe68`.
The measurement ran three independent chains at a time. The commands below
run the same cases serially from the repository root using a fresh directory.
On other builds, record new executable digests and compare the frame and
packet hashes separately from the report hashes.

```powershell
cmake -S . -B build -G "Visual Studio 17 2022" -A x64 -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF
cmake --build build --config Release --target hypercine_encode_filmscan3
$encoder = (Resolve-Path build/Release/hypercine_encode_filmscan3.exe).Path
$decoder = (Get-Command ffmpeg.exe).Source
$encoderPin = 'c8fd5ec2efe2c26ae42e9447c1000b2871fa513963f5a0f8c332d5ae054c3a1a'
$decoderPin = '3ab4a9c404504ebff6662d6a48661db952f88ee7fb7d5949a711cad7a763b2cf'
New-Item -ItemType Directory -Path build/reports -ErrorAction Stop
foreach ($quality in 'film3','film2','film1','high','medium','low') {
    foreach ($pattern in 'flat','ramp','edges','checker','noise') {
        python -B tools/measure_hypercine_generations.py --ffmpeg $decoder --ffmpeg-sha256 $decoderPin --hypercine-encoder $encoder --hypercine-encoder-sha256 $encoderPin --quality $quality --case $pattern --output "build/reports/$quality-$pattern.json"
        if ($LASTEXITCODE -ne 0) { throw 'Measurement failed' }
    }
}
python -B tools/summarize_hypercine_generations.py --reports build/reports --output build/matrix.json
```
