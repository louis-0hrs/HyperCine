# Native CPU reduced pictures (#782)

## Request and result

Set `DecoderConfig::backend = DecodeBackend::CpuHost`, and request
`HostYUV422P10`, `TopDown`, `BT709`, `VideoSystems`, and the default
`Automatic` strategy. Set `DecodeRequest::resolution` to `Half`, `Quarter`,
or `Eighth`. The default is `Full`. `GetHostOutput` reports the resolution
and the actual plane dimensions. The borrowed output is top-down native-endian
unsigned p10 in Y/Cb/Cr order, with a separate 4:2:2 chroma grid and 16-byte
row alignment. No matrix conversion, range remapping, or image resize runs.
`host_reduced_resolution` is advertised only by `CpuHost`. The device backend
still accepts Full only. Unknown resolution values are `InvalidRequest`.

The scope is the same bounded, wavelet-aligned progressive spatial GOP1
three-channel p10 legacy CFHD profile as [the Full CPU path](CPU_HOST_PICTURE.md).
The configured maximum dimensions and the hard 1920×1088 and 32 MiB bounds
always apply to the coded frame. There is no SDK or FFmpeg
decoder in this path and no fallback to Full, an external decoder or a device.
All 30 band descriptors and their payload framing still pass through the same
strict CPU parser. Skipped entropy payloads are **not** decoded, so their VLC
symbols, padding bits and dequantized values are not qualified by a successful
reduced decode. This work does not change or qualify the inherited parser.

## Execution and scale

`src/core/decode_spatial_geometry.h` is shared by the native CPU worker and the
[#792 test reference](../DECODE_REDUCED_RESOLUTION_REFERENCE.md). The reference
retains its synthetic-band runner, independent geometry expectations and
allocation/work model. The production worker computes its plan without allocating vectors. It decodes
only the required prefix per channel, runs the selected inverse stages and
verifies the final plane extents before publishing all three planes together.
The counts below refer to entropy/LL calls and inverse stages. They exclude
parsing and carry no timing claim.

| Request | Luma extent (128×128 input) | Subbands per channel | Inverse levels (deepest first) | Band / inverse calls per packet |
| --- | --- | --- | --- | --- |
| Full | 128×128 | 0–9 | 2, 1, 0 | 30 / 9 |
| Half | 64×64 | 0–6 | 2, 1 | 21 / 6 |
| Quarter | 32×32 | 0–3 | 2 | 12 / 3 |
| Eighth | 16×16 | 0 | none | 3 / 0 |

Raw LL stores tightly packed big-endian active words. The #798 reader
interprets even-width LL as signed pairs with a +4 bias and odd-width LL
as unsigned single words with a +5 bias. Both paths saturate at 32767.
Width selects the rule even when height is even. Only an odd total word
count requires a single 16-bit zero fill before the trailer. Highpass
streams instead include the zero positions up to each row's aligned pitch.

An ordinary 2D inverse divides DC by 4, using floor division by 2 vertically
and horizontally. The middle prescale-2 stage substitutes multiplication by
2 in the horizontal pass, preserving the DC scale apart from integer rounding.
Half skips the finest ordinary inverse. Quarter also skips the middle stage.
For both, floor-divide the selected signed buffer by 4. Eighth skips both
ordinary stages, so floor-divide the biased LL by 16. Finally clamp to
0–1023. A constant picture retains its Full p10 code values. The test-only
reference exposes signed intermediate results separately. Preview API parity
and equivalence to downsampling a reconstructed Full picture remain untested.

## Verification

`cpu_host_picture_reduced` decodes four existing 128×128 fixture packets through
public `QueueDecode` / `GetHostOutput`, at all three reduced levels. It compares
every active sample (43,008 primary and 43,008 replay) without tolerance against
the decoded band and Full-chain intermediates independently pinned by the
[existing Full-path observer](CPU_HOST_PICTURE.md). The constant fixture also
pins the public p10 scale at every level to the committed Full p10 capture. No
SDK or FFmpeg runs in this test. Only the test reads the checked-in Full
oracle and stage hashes for comparison. The native worker test checks actual
per-channel band and inverse masks and makes skipped payloads unavailable to the
worker (Full must refuse those same descriptors). The public test also checks
truncation refusal, no partial or device view, coded-size caps, replay, caller
buffer reuse, and retained output across failures. `cpu_host_picture` continues
to compare all 131,072 primary Full samples directly to the committed captures.

### Padded and odd geometry

The same test constructs 12 constant packets in memory with literal zero
highpass codes. The sizes are 80×64, 80×72, 96×64, 96×72, 320×192,
336×192, 336×200, 352×192, 704×488, 720×480, 720×488 and 720×576.
For example, Eighth at 720×488 gives 90×61 luma and 45×61 chroma
with 192 and 96 bytes per row. The 45×60 and 45×72 cases use the
same odd-width bias but need no fill. For both chroma planes of all three
odd-count cases, corrupting either fill byte or the trailer at each level
gives 54 required refusals. The held ticket must still return exact pixels.

A separate 336×200 packet has raw LL words `16B - 5 + 64x + 128y`,
with public Y/Cb/Cr bases `B = 384/297/670`. Its zero-detail affine
prediction samples a quarter step on either side of each centre, including
the boundaries. With `e = 1` for even LL width and `0` for odd, the
independent p10 expectations below use coordinates in each output plane.

| Output | Expected affine value | Constant samples | Affine samples |
| --- | --- | ---: | ---: |
| Half | `B + x + 2y - 5` | 869,952 | 33,600 |
| Quarter | `B + 2x + 4y - 3 - e` | 217,488 | 8,400 |
| Eighth | `B + 4x + 8y - e` | 54,372 | 2,100 |

All 13 packets check exact dimensions, 16-byte aligned pitches, active
samples and band/stage masks. For each reduced level the test removes
the VLC end code of the first omitted Cb band. The requested output must
remain exact and the next finer level must fail. Damaging that band's
trailer must fail even at the reduced level. Counts exclude these repeated
reads. No external image files are needed for the synthetic controls.

### Active detail in pitched bands

The scalar packet writer admits widths divisible by 128. Its active bands
therefore cannot expose a reader that uses active width as the row stride.
Three separate in-memory 80×72 packets exercise that distinction through
the public output. Their deepest Y band is 10×9 with stride 16 and each
chroma band is 5×9 with stride 8, including an odd raw LL word count.
Every packet uses the flat LL construction above.

Each packet activates exactly one level. Its LH, HL and HH bands carry
the literal table-17 codes for +1, −1 and +1 respectively, followed on
each row by zero bits up to the aligned pitch. Quantizers 16, 32 and 64
give constant signed detail planes. The remaining levels have zero detail.
A constant predictor has zero slope, so the active result alternates by
`(16 sx − 32 sy + 64 sx sy) / divisor` around Y/Cb/Cr = 383/297/670.
Here `sx` and `sy` are +1 at even coordinates and −1 at odd coordinates.
The divisor is 4 for Full and Half and 16 for Quarter. The next coarser
request must omit all three active bands and match the flat result exactly.

| Active stage | Active output | Coarser control | Combined active samples |
|---|---|---|---:|
| Finest | Full | Half | 14,400 |
| Middle | Half | Quarter | 3,600 |
| Deepest | Quarter | Eighth | 900 |

The six pictures add 18,900 exact component checks to
`cpu_host_picture_reduced`. These checks are separate from the 36 native
encoder packets and the earlier flat, affine and skipped-payload cases.

### Fresh native packets

The standalone test `cpu_host_encoder_packets` feeds padded, asymmetric
Y/Cr/Cb ramps and edges to a fresh scalar encoder session at each of Low,
Medium, High, FilmScan 1, 2 and 3. It covers 128×72, 128×128, 384×216,
1280×720, 1920×1080 and 1920×1088. All 36 packets must contain nonzero
detail at every inverse level. The public single-slot decoder supplies
144 pictures in Y/Cb/Cr order.

For this particular writer, the test also requires exactly one quality
stamp (tag −80) and first-frame ordinal (tag −69, value 1). It compares
all 27 highpass quantizers in each parsed packet with the requested
frame-zero profile from the shared quality calculator. It checks the
writer's use of the calculator. The calculator has separate tests. Other
decoder inputs retain their original admission rules.

The test shares the strict packet parser and codebook literals with the
implementation. It reads the VLC bits separately, reconstructs the signed
coefficients and gathers each inverse sample with a floating-point
calculation on exact binary fractions. It compares all active p10 values
at the corresponding wavelet level. Full, Half, Quarter and Eighth cover
62,312,448, 15,578,112, 3,894,528 and 973,632 values respectively.
The FilmScan 3 Full pictures also have to exceed 35 dB against the source
on each of 18 planes. That separate lossy comparison uses a peak of 1023.

These encoder sizes have aligned band widths. The synthetic packets above
cover odd LL widths and row gaps. This test needs no SDK or private media
and provides no independent parser or external compatibility qualification.

### Reproduce

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
ctest --test-dir build -C Release --output-on-failure \
  -R '^(test_decoder_cpu|cpu_host_picture(_reduced)?|cpu_host_encoder_packets|reduced_decode_reference)$'
```

The strict standalone suite separately runs external interoperability
checks. The reconstruction has no external decoder dependency. No claim is made for GPU,
SIMD, other profiles, fractional/cropped geometry, production readiness, legacy
preview API equivalence, or a wall-clock speedup.
