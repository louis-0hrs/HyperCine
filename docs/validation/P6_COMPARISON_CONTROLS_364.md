<!-- Copyright (c) 2026 HyperCine Contributors. MIT OR Apache-2.0. -->
# P6 comparison controls on verified snapshots

On 2026-12-30 the two opt-in comparison tests stopped before their positive
case on `374bedf120820b5d74d33a8fdd36332837fba9a0` (#470). The gap caller
referenced a removed index loader. The Windows caller omitted the input list.
The five real encoder tests passed on that same commit.

## Reproduce without a private corpus

Run the two registered snapshot tests in a standalone test build, or run the
public caller tests directly.

```sh
python3 -B tests/test_p6_sdk_snapshot.py ComparisonCallers
python3 -B -O tests/test_p6_sdk_snapshot.py ComparisonCallers
```

These controls exercise both callers, real child processes, verified reads,
staging, trace checks and comparison loops. Only the packet syntax helpers
are substituted for synthetic packet data. Each child runs while its
synthetic source directory is offline. The test restores the directory
before the parent resumes. The separate fault check requires the intended
difference even when another mismatch would also make the verdict fail.

## Reproduce with the retained inputs

Use read-only local roots and an independently recorded transfer pin. The
ordinary gap caller accepts the same configured pin as the two encoder tests.
The direct one-argument form uses the known gap pin from the Windows gate.
Use a fresh build directory. Keep both inputs and generated reports private.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF \
  -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DHYPERCINE_WINDOWS_SDK_ROOT="$HYPERCINE_WINDOWS_SDK_ROOT" \
  -DHYPERCINE_SDK_GAP_CORPUS_ROOT="$HYPERCINE_SDK_GAP_CORPUS_ROOT" \
  -DHYPERCINE_SDK_GAP_INDEX_SHA256="$HYPERCINE_SDK_GAP_INDEX_SHA256"
cmake --build build --parallel 4
ctest --test-dir build -C Release --output-on-failure --no-tests=error -j1 \
  -R '^p6_(windows_sdk_(group-.*|comparison_negatives)|sdk_gap_(comparison_negatives|negative_ramp|sequences))$'
```

The test child copies pinned reference packets into fresh outputs. It receives
only run-owned copies of the inputs and checks their order, lengths and
digests. The gap gate stages its inputs. The Windows comparison fixture
stages the seven Group C Low inputs directly from its verified inventory.
Independent input derivation remains in the real Windows encoder tests.

| Comparison fixture | Expected controls |
| --- | --- |
| Low, 120 frames | One accepted baseline, truncated and reordered traces refused, one same-size change localized to byte 87 of frame 0 |
| Group C Low, seven frames | The four checks above, plus isolated changes to overbitrate, limiter and previous size, a missing packet and ten invalid state shapes |

A trace or schema error must have the expected cause. A packet or state
change must affect only its intended row and column. The missing-packet
case also checks the remaining file names. These 22 controls do not
establish encoder parity.

## Apple CPU measurement

Apple M2 Pro, macOS 26.5.2 arm64, AppleClang 21, CMake 3.31.5, Release.
The public snapshot module passed all 40 tests with CPython 3.9.6 and
3.12.16, both normal and optimized. The seven optional tests ran serially.

| Real encoder test | Packet comparisons | Separate observation |
| --- | ---: | --- |
| Windows Group A | 480/480 | Four 120-frame sessions |
| Windows Group B | 145/145 | Three 43-frame ramps and 16 calibration frames |
| Windows Group C | 21/21 | Three observed SDK state traces, including hold at frames 3 and 4 |
| Independent gap sequences | 480/480 | Same ordered normalized packets and writer state as Group A |
| Historical gap ramp | 120/120 | Correctly rejected as `NON_QUALIFYING_NO_HOLD` |

The rows count executions. Group A and the gap sequences share inputs.
All five reports were byte-identical to the parent reports. The separate
reader compared 1,407,659,436 bytes per side with only 45 variable metadata
bytes per packet excluded. It kept the three padding bytes, checked all
37,380 framed bands and read 33,642 explicit quantization and scale pairs.
The writer ran with coefficient hashing disabled. These measurements do
not establish decoded-pixel equivalence, GPU behavior or a new profile
qualification. No original SDK executable ran.
