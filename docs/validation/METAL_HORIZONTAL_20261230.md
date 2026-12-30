<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Apple Metal horizontal wavelet checks on 2026-12-30

**All 2,177,457,408 signed horizontal samples matched the CPU** on an
Apple M2 Pro, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101, Release.
The [#7 check](https://github.com/louis-0hrs/HyperCine/issues/7#issuecomment-8212976347)
uses the legacy CFHD FilmScan 3 path from
`8f87ebc7a047b185d6c86bbc0e34ae637b6a909e` and the test changes in this PR.
Both the ordinary audit and the observed build produced 326 matching
packets. The one defect found was a false rejection in the **test adapter**
for a valid p10 input with extra storage. The production library,
Objective-C++ caller, shader and public API are unchanged.

## Why take an extra copy?

The existing audit checks three color surfaces and 36 unquantized bands.
The two horizontal buffers are reused before the command buffer completes.
Reading them only at the end would miss the earlier levels.

[The preparer](../../tests/check_macos_metal_scratch.py) verifies the
caller, shader and generated shader header, including the exact CMake
substitution. It inserts one call into a temporary copy of the caller.
Each of nine invocations records a blit of both buffers **after both
vertical dispatches, before reuse**, within the same command buffer.
[The probe](../../tests/macos_metal_scratch.mm) retains the input of
each level. It reads shared storage only after successful completion.
It checks command order, geometry, pitch, byte extents and two 16-byte
guards per copy. At UHD the 18 copies hold 43,545,600 active bytes plus
576 guard bytes. All added work is confined to this manual test.

Each encode still reports one command buffer, one wait, 27 wavelet
dispatches and 39 readbacks. BGRA has one color dispatch. The supplied
p10 route skips it and checks three uploads, 41 allocations and one
workspace generation. The probe compares the entire signed low and high
arrays against `HyperCine_ForwardHorizontal26_CPU` using previously
audited color or LL input. The CPU packet reference explicitly selects
scalar color and wavelet kernels.

At level 2, the high filter uses taps rounded individually toward
positive infinity after division by four. Low rounds the **sum** of
the original pair once. Adding two rounded taps would change 17,697,270
low values across 473 of 489 channel frames per route. A separate GPU
pipeline runs the same inlined `tap` function over the retained level-1
LL arrays and once over all 65,536 signed inputs. Those 978 helper maps
cover another 414,753,792 values. They are separate dispatches and
provide no observation of registers inside the encoder.

## Inputs and comparison

Each row below runs once per input route, with a new session per row.
The two authenticated HD orders start independently. They share the
first 16 inputs, giving 147 distinct pictures among 163 per route.

| Input order per route | Frames | Horizontal planes | Signed words | Minimum | Maximum |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1920×1080 Tier A | 16 | 288 | 87,091,200 | −1,548 | 6,968 |
| 1920×1080 sequence | 120 | 2,160 | 653,184,000 | −1,676 | 6,968 |
| 3840×2160 synthetic | 16 | 288 | 348,364,800 | −1,548 | 6,968 |
| 128×24 synthetic | 11 | 198 | 88,704 | −1,534 | 6,968 |
| **One route** | **163** | **2,934** | **1,088,728,704** | **−1,676** | **6,968** |

The test regenerates stamped BGRA with seed `0x1337beef`. It authenticates
all HD input hashes against the repository manifests. UHD follows the
Tier A pattern order at the larger size. The small case visits all eleven
patterns. The second route converts each BGRA picture to top-down Y, Cr,
Cb on CPU and adds 8, 16 and 24 signed words per row filled with −12345.
UHD luma is already at the storage limit and stays tight. Caller bytes
are checked after each encode.

CPU and GPU agreed on every packet byte with default metadata, all 30
full coefficient hashes, both 36-entry tables and the rate state before
and after each frame. Each route encoded 369,630,620 bytes per build.
Both builds produced the same first 11 fields per row. The two routes
also agreed on all 21 observed hashes per picture. The 136 HD rows per
route matched the corresponding [scalar and NEON results](https://github.com/louis-0hrs/HyperCine/pull/848).
The Mac CPU comparison leaves the independent Windows unquantized
stage evidence in [#23](https://github.com/louis-0hrs/HyperCine/issues/23)
open. Neither synthetic size is an original SDK reference.

A separate local integer implementation linked without the codec
recomputed all 21 hashes per picture and counted 114,740,489 negative
horizontal samples per route. Its binary SHA-256 was
`cd3f2fec565ab9941131d27f54d9f7bd801f3252c527b92557007f304f717edb`,
with report `f20a9546f921eea0a055e3029a4f58db33b28566d4a7d60979282782efc6e237`.
These are supplemental checks. The public reproduction below uses the
in-tree CPU filter and pinned observed results.

## Padded inputs and fault controls

The old `NativeAudit` failed with `Metal plane layout differs` on frame 2
after two packed inputs. CPU color planes retained caller pitches and
tail bytes while Metal uploaded only the active rows. The adapter now
packs just those CPU color copies when needed. It still compares exact
width, height, stride, storage extent and every sample on all 39 GPU
surfaces. `encoder_metal_session_packets` covers two packed frames,
independent padding, spare tail storage and both together, in one
five-frame order. Its CPU packet control always uses packed input.

Disposable test binaries rejected 522 deliberate changes, with six
unchanged controls before and after the sweep.

| Change | Detected / tried |
| --- | ---: |
| First, middle or last sample on each of 39 reported surfaces | 117 / 117 |
| Width, height, stride or one extra or missing word on each surface | 195 / 195 |
| Three signed positions per observed surface on both routes | 126 / 126 |
| Leading and trailing guard changes on both routes | 84 / 84 |

The fault report SHA-256 is
`f90ef68ca009717494874b1ffc37080e23d63b130482c3a3b78f245a7639de12`.
The checker also rejected all 6,846 single digest changes, 3,423
matching changes across both routes, 3,586 single prefix changes, 16
shared input or packet digest changes, 14 invalid CLI/report cases
and four source changes in a local optimized Python 3.12.16 sweep.
Python 3.9.6 and 3.12.16 reproduced the plan, caller and report check
in normal and optimized mode. With `core.autocrlf=true` Git originally
changed all three pinned Metal files on checkout. Scoped attributes
now preserve the original bytes with `true`, `false` and `input`.

## Additional verification on the same Mac

The adapter is also compiled into the mandatory Metal audit CLI.
The accelerated executable SHA-256 became
`cf174d6e417d64bdc19eb24cbe21e62f4014fac3d797169a3f125e368c87baf0`.
The CPU executable stayed at
`31415397546cd7e90a6e4644065ae50586fad801f72f4d755ec2ddcb6c1ffeaa`.

* The short CLI control reproduced 36 full/off packets and seven
  expected refusals. The [original SDK replay](https://github.com/louis-0hrs/HyperCine/issues/46#issuecomment-8206483969)
  matched 342/342 whole packets on each of CPU BGRA, Metal BGRA and
  Metal p10. The 14 independent orders include six UHD singles,
  six HD orders of 16 and two HD orders of 120. Each path checked
  10,260 coefficient hashes. Only the 45 variable metadata bytes were
  synchronized with the original inputs. The ordered comparison digest
  remained `68d5a4c10a0d448f04bd35b84affa9911c5f8410692a30a1b55125b0c2553a8a`.
* A separate CLI replay with **default** metadata checked both HD
  orders and the 16-picture UHD order from this probe. All 152 input
  and packet hashes, lengths and limiter histories matched the capture.
  ffprobe checked each demuxed packet SHA. FFmpeg 7.0 decoded these same
  packets to matching Y, Cb, Cr p10 samples with one and four requested
  decoder threads. The source conversion was checked independently.
  Worst per-frame aggregate PSNR was 52.312784 dB. The per-component
  minima were 52.243509, 50.002363 and 52.405399 dB, respectively,
  using peak 1023 and active samples. This is a legacy CFHD
  interoperability check. It conveys no normative pixel, application
  or SMPTE VC-5 qualification. Local report SHA-256
  `13492c35b27fadf56fa8b72d5bb84e3b7187206c6743633eebcc244f5386e1fb`.
* All four focused GPU tests passed with ASan + UBSan and separately
  with the Debug Metal API and shader validators. The four tests cover
  the session, required device, UHD encoder and UHD FFmpeg gate.
  Both configurations reproduced both CSVs byte for byte and localized
  the injected fault. Release peak process RSS was 587,481,088 bytes
  for the control and 645,398,528 bytes for capture. The additional
  copies and CPU recomputation preclude a performance comparison.

The strict mixed Release suite included six optional fixture roots and
passed **300/300** tests. A serial second run of all 19 GPU-required tests
also passed. The five SDK comparison reports were byte-identical to
the [earlier integrated run](https://github.com/louis-0hrs/HyperCine/issues/7#issuecomment-8207079193).
All five Metal reports matched after verifying the changed source
revision, dirty flag, test-adapter identity and Metal executable hash.
Apple `leaks --atExit` reported zero leaks on the observed Release run.
Its 326 data rows were byte-identical to the ordinary capture.

| Test receipt | JUnit SHA-256 |
| --- | --- |
| Full Release, both GPU backends, optional inputs | `c54e688a1652bc7b1d8f45026f5b7aab8352b2b01cb25f750d48585d5cb9959f` |
| GPU-required serial replay | `3d7fb4a2e8fd0e61cb74f3ec08e7f31e55800062e6417ff160da8620b92538a4` |
| Four ASan + UBSan tests | `eb4b4a395e58f88189a93263dd5cb5a6f689be43786a3fce794987b4101410be` |
| Four Debug Metal API and shader validation tests | `797742f63202935c7dae9983dbc535c027cb1a36341bd5a2bdee58fefa04f562` |

## Reproduce the public check

Use one Bash session in a fresh checkout on Apple Silicon with CMake
3.25+, Ninja, Python 3, FFmpeg and ffprobe. The recipe uses a Release
build in `build` with Metal and OpenCL enabled. Leave optional private
corpora unset for this run. Keep other GPU jobs idle.

```bash
set -euo pipefail
export LC_ALL=C
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_OPENCL=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 2
HYPERCINE_STANDALONE_CTEST_JOBS=2 python3 -B ci/run_standalone.py \
  --build-dir build --system Darwin --machine arm64
```

Build both probes. The plain one uses the library caller. The observed
one compiles the temporary caller with the same embedded shader. Both
fail if the requested GPU path is missing. The first 11 CSV fields are
width, height, order length, native flag, index, input SHA-256, packet
length, packet SHA-256, limiter, previous packet length and overrate
token. The observed rows append seven SHA-256 values for each of Y,
Cr and Cb, in order L1 low/high, L2 tap, L2 low/high, L3 low/high.
Each hash covers signed 16-bit little-endian words in row-major order.

```bash
out=$(mktemp -d)
f=(-std=gnu++17 -arch arm64 -O3 -DNDEBUG -fobjc-arc
   -DHYPERCINE_METAL_AVAILABLE=1 -DHYPERCINE_OPENCL_AVAILABLE=1
   -Iinclude -Isrc/metal -Itests -Ibuild/generated -I"$out")
link=(build/libhypercine_standalone.a build/libhypercine_cpu_isa.a
      build/libhypercine_quality_state.a -framework Foundation
      -framework Metal -framework OpenCL)
python3 -B tests/check_macos_metal_scratch.py --caller > "$out/observed_metal.inc"
python3 -B tests/check_macos_metal_scratch.py --plan > "$out/plan"
clang++ "${f[@]}" -Wall -Wextra -Werror tests/macos_metal_scratch.mm \
  "${link[@]}" -o "$out/plain"
clang++ "${f[@]}" -DOBSERVE_PYRAMID=1 -Wall -Wextra -Werror \
  tests/macos_metal_scratch.mm "${link[@]}" -o "$out/observe"
"$out/plain" plain < "$out/plan" > "$out/plain.csv"
"$out/observe" capture < "$out/plan" > "$out/capture.csv"
cat "$out/plain.csv" "$out/capture.csv" |
  python3 -B tests/check_macos_metal_scratch.py --check
shasum -a 256 "$out"/{plan,observed_metal.inc,plain,observe,plain.csv,capture.csv}
```

Require exit 1, an empty report and the expected reason on each negative
control. The last case changes a completed copy after the packet and
vertical comparisons have passed. It must identify the second frame,
Cb, level 2, high, coordinate (11,3), byte 1462 in that plane.

```bash
check_scratch_failure() {
  local rc=0
  "$out/$1" "$2" < "$out/plan" > "$out/rejected.csv" 2> "$out/error" || rc=$?
  test "$rc" = 1
  test ! -s "$out/rejected.csv"
  grep -Fx "$3" "$out/error"
}
check_scratch_failure plain capture 'FAIL missing scratch capture'
check_scratch_failure observe plain 'FAIL control captured scratch'
check_scratch_failure observe fault 'FAIL signed sample'
grep -Fx 'channel=2 level=2 plane=high x=11 y=3 byte=1462 expected=0 actual=-32768' "$out/error"
grep -Fx 'width=1920 frames=16 native=0 frame=1' "$out/error"
```

| Public artifact | SHA-256 in this run |
| --- | --- |
| Input plan (4,488 bytes) | `0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777` |
| Temporary caller | `973e6d9d829d3e55408ccccd95d3cc1e82c401dae27c12801d37cc384c54eba0` |
| Plain executable | `e16281138e08a128c3373ef9a35da7411aff914fa10709c464b2e240cde03f7b` |
| Observed executable | `fc92902756ea6e6e448d604591a7896307e4435bdefc8663be88270c49442c27` |
| Plain CSV (54,546 bytes) | `73141c3a44fc1ddcb08c5a03d6a6182f0ce70997239377c1afbb3faaad42ae25` |
| Observed CSV (499,536 bytes) | `630806ae6a9d85b06aefbe5fe8d5f38b9f55d28cea23a71add669f42506bf9ef` |

Executable digests identify the tested build and may depend on the
toolchain. The report checker enforces the input and both result digests.
Neither CSV contains timings, device names, build locations or user data.
