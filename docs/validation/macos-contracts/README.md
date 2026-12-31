<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Five macOS contract follow-ups

The [updated Metal estimates](#metal-memory-model-for-45-2026-12-30) supersede the October memory model.

## Historical contracts from 2026-10-17

The original audit used `e87ef0258ba37f5c78f1557c59d9c7331df5521c`. Native ARM64, macOS 26.5.2, AppleClang 21.0.0,
CMake 3.31.5, Python 3.9.6. This extends #134 with new negative tests and
arithmetic coverage; it does not repeat its qualification claims.

| Issue | New completed subtask | Remaining dependency |
| --- | --- | --- |
| [#44](https://github.com/louis-0hrs/HyperCine/issues/44) | Three accepted geometry probes, thirteen invalid/budget geometry cases, six malformed mutable Plane descriptors, invalid prescale and preserved original storage. Invalid frame dimensions are checked without frame allocation. | Existing main limits remain binding. P4 API acceptance and original SDK 4K packet parity remain separate. |
| [#45](https://github.com/louis-0hrs/HyperCine/issues/45) | Source-backed resident 42-buffer model for 1080p/4K/8K/12K/17K, padded input and overlapping workspace replacement. No allocation or shader change. | P4 acceptance, measured Metal limits, RAM budget, shader/padding correctness and real 4K GPU execution. |
| [#46](https://github.com/louis-0hrs/HyperCine/issues/46) | Six 120-call shared QualityState sequences compared isolated versus interleaved/reordered, injecting invalid profile calls between valid calls. All semantic fields, quant/scale and limiter/overbitrate state must match. | Synthetic completed-byte trajectories test isolation; no new SDK oracle comparison or CPU/Metal profile adapter. P4/P5 gates unchanged. |
| [#47](https://github.com/louis-0hrs/HyperCine/issues/47) | Fault-inject existing P7.A oracle: each plane's unsigned p10 range, byte swap, every short-frame length, extra frame, changed/missing verified report fields, absent executable, timeout and subprocess failure. Valid control must pass. | SDK pixel parity and native decoder remain pending; #13/#16 safety/mainline gates unchanged. |
| [#70](https://github.com/louis-0hrs/HyperCine/issues/70) | Independent int64 2D scalar oracle, prescale 0/2, saturation, six patterns, tails and poisoned input padding at ten widths and three heights. A deliberate rounding mutation is rejected. | No NEON code, hardware dispatch or speedup qualification. P4 acceptance still required. |

### Original measurements

Independent contract project: **5/5 CTest PASS** in Release and **5/5 PASS**
with ASan/UBSan. Sanitizers instrument the C++ tests, not Python or Metal;
leak detection disabled. C++ outputs: geometry **21 checks**, quality **2,880**,
wavelet **1,698,720**. P7 negative suite contains **4 test methods**.

Wavelet coverage comprises 360 planes: widths 6, 8, 10, 14, 16, 18, 30, 34,
128 and 3840; heights 6, 10 and 18; prescale 0/2; zero, signed minimum,
signed maximum, checker, last-pixel impulse and seeded signed noise.
The 3840-wide probes are not full 3840x2160 frames. Horizontal/vertical
reference equations use widened quotient/remainder floor division and final
int16 clamping. Prescale lowpass rounds the original pair sum; highpass rounds
individual taps. Padding poisoning proves output independence for the tested
values; it does not prove absence of all logical padding reads.

Mutation control: compile a temporary copy of `standalone_frontend.cpp` with
prescale pair-sum rounding changed from +3 to +4; the new oracle exits 1 with
`independent 2D coefficient mismatch`. Production sources remain untouched.

P7 source is existing PR #83 head
`fd844fd058e0d79d4eabd39769e453c65ea78ba3`, baseline.py SHA-256
`d1fe9f8b6e6c913b3d506125032c14590da0fe9b47e78f65af82cef95db65492`.
Its report verification is tested with injected captures; this run does not
re-decode the public AVI or invent original SDK pixel comparisons.

Existing full native standalone Release suite: **31/31 CTest PASS**, no skips,
96.83 seconds, including privately configured real SDK Tier A/120-frame
sequence packet replay and required external FFmpeg decode. Existing CI Python
unit suites: **19/19 PASS**. Corpus locations and raw logs stay outside Git.

## Metal memory model for #45, 2026-12-30

**3840×2160 passes the geometry checks and has a [native Metal
test](../metal-4k-decode-gate.md).** 8K, 12K and 17K remain blocked.
[Issue #48](https://github.com/louis-0hrs/HyperCine/issues/48) is still
open. No large picture is allocated by this analysis. The S4 device and
container decision remains pending.

[The updated estimates](metal-budget.json) correspond to the production
sources at [`0de15280`](https://github.com/louis-0hrs/HyperCine/commit/0de15280a603d27e7987fb63f53da252ab6977cb).
Schema 2 pins the seven source files by SHA-256 after CRLF-to-LF
conversion. The [October snapshot](https://github.com/louis-0hrs/HyperCine/blob/0de15280a603d27e7987fb63f53da252ab6977cb/docs/validation/macos-contracts/metal-budget.json)
remains available as schema 1 with its original 4K restriction.

The [S1 workspace model](https://github.com/louis-0hrs/HyperCine/pull/571)
and the [integrated S2 admission and S3 device checks](https://github.com/louis-0hrs/HyperCine/issues/45#issuecomment-8128231402)
precede [two-slot overlap](https://github.com/louis-0hrs/HyperCine/pull/737)
and [native planes](https://github.com/louis-0hrs/HyperCine/commit/fc6e1fb7723305a41d1c8f787806548dd72ae55f).
The Metal source digest in the [original plan](https://github.com/louis-0hrs/HyperCine/issues/45#issuecomment-7730036108)
matches [the earlier implementation](https://github.com/louis-0hrs/HyperCine/blob/fc27689c3044f683010adc6cd784ac3760ceaa3b/src/metal/filmscan3_metal.mm).
The updated `source_sha256` binds the later implementation to
`836c72115c1167bd6e336756fbdd4d89c6ee73c812b965fc7a2d589c7bdae650`.

One [Metal workspace](../../../src/metal/filmscan3_metal.mm) contains three
color planes, 36 band buffers and two horizontal scratch buffers.
Each 16-bit surface has a row pitch rounded up to 16 bytes. BGRA adds
one input buffer with no padding after its last active row. Native p10
uploads directly into the three color planes. Its index bound is the
largest surface in **elements**. BGRA checks stride times height in
**bytes**, including the final padding for that check only.

| Geometry | Tight BGRA, 42 buffers (B) | Native p10, 41 buffers (B) | Geometric packet capacity (B) | Shape and size |
| --- | ---: | ---: | ---: | --- |
| 1920×1080 | 31,622,400 | 23,328,000 | 16,605,184 | Within limits |
| 3840×2160 | 126,489,600 | 93,312,000 | 66,371,584 | At the pixel limit |
| 7680×4320 | 505,958,400 | 373,248,000 | 265,437,184 | Pixel and writer bounds exceeded |
| 12288×8040 | 1,506,631,680 | 1,111,449,600 | 790,380,544 | Pixel and writer bounds exceeded |
| 17520×8040 | 2,148,545,280 | 1,585,102,080 | 1,126,902,784 | Width fails first |

The [host check](../../../src/core/filmscan3_backend.cpp) stops on a
shape error. The model still shows the arithmetic for 17520×8040.
All five input index products fit uint32. The 8,294,400-pixel limit and
the geometric capacity (`8 × pixels + 16384`) are independent. The
[writer](../../../src/core/filmscan3_writer.h) limits one chunk payload to
16,777,215 four-byte words. The capacity check against 67,108,860 bytes
does not measure an actual compressed packet or decoder support.

### Which allocations are live

For one tight BGRA slot, replacing 1080p with 4K needs 158,112,000
payload bytes until the swap completes. If another slot is resident,
admission adds that slot too. The next table starts with two tight
slots at the same geometry and replaces one with +16 bytes of row padding.

| Geometry | Two tight (B) | New padded (B) | Replaced slot plus new (B) | All three during allocation (B) |
| --- | ---: | ---: | ---: | ---: |
| 1920×1080 | 63,244,800 | 31,639,664 | 63,262,064 | 94,884,464 |
| 3840×2160 | 252,979,200 | 126,524,144 | 253,013,744 | 379,503,344 |

`peak_buffer_bytes` tracks the largest single workspace.
`replacement_overlap_bytes` covers the old and new occupants of the
replaced slot. The aggregate check counts all live slots plus the new
occupant, even while the other slot is borrowed. The caller ceiling,
device working set, maximum individual allocation and available memory
can all limit preparation. The physical memory fallback is a coarse
guard. The model excludes host copies, packets and driver overhead.
Device allocation readings and process RSS are separate observations.
A compatible warm slot needs no replacement.

### macOS check on the pinned sources

On an Apple M2 Pro, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101,
the Release memory tests passed 88 and 56 checks. The two Metal
workspace tests passed 2,363 and 103 checks. The latter pair ran
serially on the device. A separate local comparison with the C++
model matched 15,721 deterministic queries, including 3,776 arithmetic,
alignment or empty-input refusals. It also checked memory admission
for 11,769 cases. No query allocated a picture.

An additional hardware check used 1920×1080 and 3840×2160 in
the [native plane test](../../../tests/test_encoder_metal_session.cpp)
and the [stride retry test](../../../tests/test_metal_filmscan3_workspace.cpp).
These were local variations of the registered cases. The native
workspace used 41 buffers at each size. The largest was 4,147,200
and 16,588,800 bytes, respectively. Injecting a limit one byte short
for that buffer or for the whole workspace stopped the call before
allocation, upload or submission. The exact limits admitted the call.

For the padded replacement, both an immediate refusal and a refusal
after one committed frame occurred at one byte below the aggregate
in the table. Both retries at the exact cap matched the scalar packets
and state. Device allocation readings at replacement were 95,813,632
and 380,780,544 bytes, respectively. They include other device costs
and can vary between runs. The model uses payload bytes for the budget.

### Verify or refresh the report

Run from the repository root. Check the [C++ inventory](../../../src/core/filmscan3_memory.cpp),
Metal allocation path and admission logic before refreshing any digest.

```sh
python3 -B tests/macos_contracts/metal_budget.py --check
python3 -BO tests/macos_contracts/test_metal_model.py
python3 -BO tests/macos_pr_review/review_contracts.py 45 .
python3 -BO tests/geometry_extreme/test_audit.py
```

With a matching standalone Release build, run the host memory tests.
On a physical Mac with Metal enabled, run the separate workspace tests
serially. Require the registered tests and zero skips in each group.

```sh
ctest --test-dir build -C Release --no-tests=error --output-on-failure \
  -R '^filmscan3_memory(_admission)?$'
ctest --test-dir build -C Release --no-tests=error --output-on-failure -j1 \
  -R '^filmscan3_metal_workspace(_peak)?$'
```

For a reviewed change, running `metal_budget.py` without arguments emits
the replacement JSON on stdout. Compare it to the tracked report and
verify the differences before updating it. Rerun the checks above.

## Run the independent contract project

From this branch with CMake 3.25+, a C++17 compiler and Python 3.8+:

```sh
# Use the reviewed P7.A helper from this checkout.
P7_AUDIT_ROOT="$PWD"
cmake -S tests/macos_contracts -B build/contracts -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_P7_AUDIT_ROOT="$P7_AUDIT_ROOT"
cmake --build build/contracts --parallel 4
ctest --test-dir build/contracts -C Release --output-on-failure

cmake -S tests/macos_contracts -B build/contracts-asan \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DHYPERCINE_P7_AUDIT_ROOT="$P7_AUDIT_ROOT" \
  '-DCMAKE_CXX_FLAGS=-fsanitize=address,undefined -fno-omit-frame-pointer' \
  '-DCMAKE_EXE_LINKER_FLAGS=-fsanitize=address,undefined'
cmake --build build/contracts-asan --parallel 4
ASAN_OPTIONS=detect_leaks=0 ctest --test-dir build/contracts-asan \
  -C Release --output-on-failure
```

The current contract project registers six tests with the P7 helper and
five without it. The optional helper is present on the audited revision.
An invalid configured checkout fails configuration. This small project
is separate from the complete standalone CTest suite.
