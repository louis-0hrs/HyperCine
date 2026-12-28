# Native CPU reduced pictures (#782)

## Request and result

Set `DecoderConfig::backend = DecodeBackend::CpuHost`, and request
`HostYUV422P10`, `TopDown`, `BT709`, `VideoSystems`, and the default
`Automatic` strategy. Set `DecodeRequest::resolution` to `Half`, `Quarter`,
or `Eighth`; it defaults to `Full`. `GetHostOutput` reports the resolution
and the actual plane dimensions. The borrowed output is top-down native-endian
unsigned p10 in Y/Cb/Cr order, with a separate 4:2:2 chroma grid and 16-byte
row alignment. No matrix conversion, range remapping, or image resize runs.
`host_reduced_resolution` is only advertised by `CpuHost`; the device backend
still accepts Full only. Unknown resolution values are `InvalidRequest`.

The scope is the same bounded, wavelet-aligned progressive spatial GOP1
three-channel p10 legacy CFHD profile as [the Full CPU path](CPU_HOST_PICTURE.md).
The configured maximum dimensions and the hard 1920×1088 and 32 MiB bounds
apply to the coded frame, not the smaller output. There is no SDK or FFmpeg
decoder in this path and no fallback to Full, an external decoder or a device.
All 30 band descriptors and their payload framing still pass through the same
strict CPU parser. Skipped entropy payloads are **not** decoded, so their VLC
symbols, padding bits and dequantized values are not qualified by a successful
reduced decode. This work does not change or qualify the inherited parser.

## Execution and scale

`src/core/decode_spatial_geometry.h` is shared by the native CPU worker and the
[#792 test reference](../DECODE_REDUCED_RESOLUTION_REFERENCE.md). The reference
retains its synthetic-band runner, independent geometry expectations and
allocation/work model. The production worker uses the plan without allocating
plan vectors: decode only the required per-channel prefix; run only its inverse
stages; verify the final plane extents; publish all three planes transactionally.
The work counts below are entropy/LL calls and inverse stages, not parsing or
runtime measurements.

| Request | Luma extent (128×128 input) | Subbands per channel | Inverse levels (deepest first) | Band / inverse calls per packet |
| --- | --- | --- | --- | --- |
| Full | 128×128 | 0–9 | 2, 1, 0 | 30 / 9 |
| Half | 64×64 | 0–6 | 2, 1 | 21 / 6 |
| Quarter | 32×32 | 0–3 | 2 | 12 / 3 |
| Eighth | 16×16 | 0 | none | 3 / 0 |

The signed stop buffers are not yet in p10 code-value scale. An ordinary
2D inverse divides DC by 4 (vertical and horizontal floor division by 2).
The middle prescale-2 stage substitutes horizontal multiplication by 2, so
it is DC-neutral apart from integer rounding. Half skips the finest ordinary
inverse; Quarter also skips the middle stage. In both cases floor-divide the
selected signed buffer by 4. Eighth skips both ordinary stages: floor-divide
the deepest signed LL by 16, after the inherited saturating +4 LL bias. Finally
clamp to 0–1023. A constant picture retains its Full p10 code values. This
representation step is distinct from the test-only driver's signed stage
outputs. It does not claim parity with a third-party preview API or equivalence
to downsampling the reconstructed Full picture.

## Verification

`cpu_host_picture_reduced` decodes four existing 128×128 fixture packets through
public `QueueDecode` / `GetHostOutput`, at all three reduced levels. It compares
every active sample (43,008 primary and 43,008 replay) without tolerance against
the decoded band and Full-chain intermediates independently pinned by the
[existing Full-path observer](CPU_HOST_PICTURE.md). The constant fixture also
pins the public p10 scale at every level to the committed Full p10 capture. No
SDK or FFmpeg runs in this test; the checked-in Full oracle and stage hashes are
comparison evidence, not decoder inputs. The native worker test checks actual
per-channel band and inverse masks and makes skipped payloads unavailable to the
worker (Full must refuse those same descriptors). The public test also checks
truncation refusal, no partial or device view, coded-size caps, replay, caller
buffer reuse, and retained output across failures. `cpu_host_picture` continues
to compare all 131,072 primary Full samples directly to the committed captures.

```sh
export TMPDIR=/tmp
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 6
ctest --test-dir build -C Release --output-on-failure \
  -R '^(test_decoder_cpu|cpu_host_picture(_reduced)?|reduced_decode_reference)$'
```

The strict standalone suite separately requires existing external interoperability
checks; that is not a reconstruction dependency. No claim is made for GPU,
SIMD, other profiles, fractional/cropped geometry, production readiness, legacy
preview API equivalence, or a wall-clock speedup.
