# HyperCine-only CFHD generation experiment

**Product generation-quality gate: BLOCKED.** The product decoder has no
qualified native p10 pixel output on this tree. The following numbers are
experimental results for a mathematical model, not a product roundtrip.

This is a research control for [#383](https://github.com/louis-0hrs/HyperCine/issues/383).
The production decoder has no active CPU backend on the tested tree.
`Decoder::Initialize()` returns `BackendUnavailable` in the standalone CPU
build. The CPU refusal test passed. The experiment uses the standalone
HyperCine CPU encoder and a bounded scalar research decoder in
`tools/measure_hypercine_native_loop.py`. Neither FFmpeg nor the SDK
participates in the image loop.

## Pixel-only re-encode

The test starts with the five native 128×64 YUV 4:2:2 10-bit patterns from
the [six-quality control](ISSUE383_HYPERCINE_QUALITY_MATRIX_20261227.md).
Every generation starts a fresh encoder process with just the preceding
decoded pixels, with quality fixed and frame index zero. The decoder sees
only its current packet. The 30 chains were executed through generation 50,
then replayed. Each of the 1,500 packet and frame hashes matched the first
run. The first generation is the reference for additional loss.

The model reads the 30 bands with the existing packet framing parser,
expands table 17 magnitudes and applies the stored quantization divisors.
Each inverse split computes one pixel and obtains the other by subtraction
from the pair sum. The middle horizontal split scales by four before
division. The final samples are clamped to 0..1023. This is an experimental
choice for the inverse of the encoder's integer transform, with no change
to the production decoder or its compatibility contract.

**19 of 30 chains** were exactly stable after generation 1 in every plane
and every generation. Only six flat controls were exact against the original.
All six checker patterns stabilized after the first generation. Low and
Medium stabilized for all five inputs. High also stabilized for edges.
The remaining 11 chains changed in generation 2 and still differed from
generation 1 at generation 50.

| Quality | Pattern | Changed samples at generation 2, Y+U+V | Y PSNR at generation 50 vs generation 1, dB | Extra bytes per re-encode |
| --- | --- | ---: | ---: | ---: |
| High | Ramp | 135 | 47.00 | 353 |
| High | Noise | 346 | 42.90 | 601 |
| FilmScan 1 | Ramp | 2092 | 39.59 | 1895 |
| FilmScan 1 | Edges | 324 | 52.09 | 362 |
| FilmScan 1 | Noise | 10029 | 29.52 | 6010 |
| FilmScan 2 | Ramp | 1049 | 41.58 | 1250 |
| FilmScan 2 | Edges | 191 | 55.75 | 312 |
| FilmScan 2 | Noise | 4019 | 33.68 | 3596 |
| FilmScan 3 | Ramp | 1177 | 40.95 | 1392 |
| FilmScan 3 | Edges | 522 | 48.14 | 483 |
| FilmScan 3 | Noise | 5668 | 32.42 | 4800 |

## First divergence

The initial and second packets were regenerated and verified against the
measurement hashes. Comparing their expanded coefficients across the three
planes gives 2,297 changes. All deepest lowpass values were identical.
The middle diagonal highpass (subband 6) accounts for 1,728 changes.
The other changes were in subbands 4, 7 and 9.

The encoder's middle transform rounds each tap for the highpass but rounds
the pair sum separately for the lowpass. A reconstruction can therefore
preserve the sum while changing the highpass on the next encode. Quantization
and the inverse split also affect which coefficients cross a bin boundary.
The counts locate the first changing bands. They do not isolate one rounding
operation as the sole cause.

## Exact residual control

For each generation after the first, the encoder makes a new CFHD packet
from the preceding pixels. The experiment decodes that packet and computes
the signed pixel difference against the current input. Zero difference costs
zero bytes. Otherwise the experimental sidecar stores a compressed signed
16-bit residual, paired with the packet digest and the reconstructed image
digest. The decoder reconstructs from the current packet and sidecar, with
no access to earlier frames. It checks size, range, integrity and the exact
output. This is a separate research control, outside the legacy CFHD stream.

All **1,470 re-encodes** were byte-identical to generation 1 with this
control. All first-generation outputs matched the pixel-only run. The added
bytes in the table include the sidecar header and compressed residual. At
generation 2, 21,054 extra bytes for 306,096 CFHD bytes across the 30 cases
amounted to 6.88% in this small synthetic set. The per-case overhead ranged
from zero to 28.82%. This is evidence for an exact enhancement path, not a
compression estimate for footage. Plain CFHD decoding does not consume the
sidecar. An ordinary CFHD bitstream with universal pixel-only stability
remains an open question.

The next step is to qualify the native decoder under #16, then repeat the
pixel-only experiment on that exact backend. The experimental residual does
not satisfy the product gate or establish CFHD interoperability.

## Reproduction

Windows x64, MSVC 19.44.35230, CMake 4.4.4, Python 3.12.10. Source
`209bdc6026f0c6e21690896ae1f9dcb9aac66828`. The control uses the existing
`yuv422p10le` generator, seed `0x1337BEEF`, TV range and BT.709 with left
chroma siting. No conversion or adaptive multi-frame state is used.

```powershell
cmake -S . -B build -G "Visual Studio 17 2022" -A x64 -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --config Release --target hypercine_encode_filmscan3
$encoder = 'build/Release/hypercine_encode_filmscan3.exe'
$pin = '1e330930ad2833fc91ee5e52fa23f28296f7cbd60dcc04fc12074ef257d6a890'
foreach ($q in 'film3','film2','film1','high','medium','low') {
    foreach ($case in 'flat','checker','ramp','edges','noise') {
        python -B tools/measure_hypercine_native_loop.py --encoder $encoder --encoder-sha256 $pin --quality $q --case $case --output "build/base-$q-$case.json"
        if ($LASTEXITCODE -ne 0) { throw 'Pixel-only experiment failed' }
        python -B tools/measure_hypercine_native_loop.py --encoder $encoder --encoder-sha256 $pin --quality $q --case $case --residual --output "build/residual-$q-$case.json"
        if ($LASTEXITCODE -ne 0) { throw 'Residual experiment failed' }
    }
}
```

Record a new executable digest for another build. Reports retain the frame
and packet hashes, sizes and all per-plane comparisons for every step.
The full local CSV SHA-256 is
`f91e2bd3b59f32217d8f2b120679240e6d57c4663cbfa73cd214f1e901d49c9f`.
