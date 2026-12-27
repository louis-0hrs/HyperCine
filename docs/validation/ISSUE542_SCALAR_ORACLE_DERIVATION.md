<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Issue #542 scalar-oracle derivation — resolved with signed-narrowing/wrap steps

Status: **documentation, derivation contract and test only.** No production
source, codec, CMake build logic, workflow, Draft branch or frozen reference
tree is changed. This resolves the open item named by the 2026-12-20 review
([issue #542 comment 7886923073](https://github.com/louis-0hrs/HyperCine/issues/542#issuecomment-7886923073)):
the five samples on which an independent scalar reimplementation disagreed
with `tests/reference_scalar_inverse/synthetic_vectors.h`.

- `tools/issue542_scalar_oracle_derivation.py` re-derives the arithmetic of
  `src/cpu/decode_spatial_scalar.cpp` from its structural anchors
  (whitespace-normalised, comment-stripped), models it in Python and compares
  the model against all 896 samples of the three synthetic vectors. It derives
  each disputed cell's step trace and requires the reported independent values
  to be exactly the one-step `+4` rounding deviation. `--check` is the default
  and exits 1 on drift; `--self-test` proves each mutation is refused for its
  stated reason.
- `tests/test_issue542_scalar_oracle_derivation.py` holds the committed-record,
  refusal, drift and subprocess controls.
- CTest `scalar_inverse_oracle_derivation_contract` runs that file from
  `tests/scalar_inverse_research/CMakeLists.txt`; the standalone gate inventory
  lists it as mandatory.

## Source anchors

Only these three files are read; no path in the frozen reference tree is cited
and the vectors are not modified.

| File | LF SHA-256 | Lines |
| --- | --- | ---: |
| `src/cpu/decode_spatial_scalar.cpp` | `9c435223eb7cb5edff314b985e11c3ff3345435d07cc0fc373e11e7e436267d4` | 171 |
| `tests/reference_scalar_inverse/synthetic_vectors.h` | `37bd93da27183e8bed4a93d2cd66d04e524f121e615f6c269378c4d2966640ca` | 14 |

| Rule id | Function | Signature line | Anchor lines |
| --- | --- | ---: | --- |
| `narrowing-primitives` | `floor_shift` / `saturate` / `wrap` | 21 / 25 / 28 | floor 23, saturate 26, wrap 29 |
| `vertical-stage` | `vertical()` | 51 | `source_y` 57, pair 58, top branch 59, top E/O 61-62, endpoint branch 63, taps 64, E/O 65-66, interior 67-70, stores 72-73 |
| `horizontal-stage` | `horizontal()` | 76 | `post` 79, left branch 83, E/O 84-85, `wrap` store 87, right branch 88, E/O 89-90, `saturate` store 91, saturating branch 92, E/O 94-95, out 96-97, wrapping branch 98, E/O 100-101, out 102-103 |
| `stage-compose` | `InverseWavelet5To4()` | 134 | `vertical` LL 161, `vertical` LH 162, `horizontal` 165, padding 166-167 |

The vertical region contains no `wrap(`; the horizontal `x <= post` branch
contains no `wrap(` and the wrapping `else` branch contains no saturated-stage
pattern. The tool refuses any drift of these anchors, their order or their
membership.

## Model derived from the source anchors

The model is the documented scalar arithmetic, written with explicit wide
integers:

- `F(v,k) = floor(v / 2^k)`, `S(v) = clamp(v,-32768,32767)`,
  `W(v) = ((v + 32768) mod 65536) - 32768`.
- **Vertical** is wide int32 until the final `S`: border convolutions
  `11,-4,1` / `5,4,-1`, `+4`, `F` by 3, highpass correction, `F` by 1 and
  `S`. The LL pair `(band0,band2)` reads `source_y = y-1` at the last row
  (the original one-row pointer quirk); the LH pair `(band1,band3)` is
  symmetric.
- **Horizontal** is position-dependent at width `n`, `post = 8*floor((n-1)/8)`:
  `x=0` uses the wide border filter and `W` at the store (low 16 bits);
  `x=1..post` emulates the saturated SSE add/subtract chain; `x=post+1..n-2`
  uses the original `short` compound assignments, so **W after every
  assignment including `+4`**, then `F` by 3, `W` after the centre and the
  highpass correction, then `F` by 1; `x=n-1` uses the wide right border and
  `S` at the store.
- Output padding is zero-filled; the synthetic inputs are the checked-in
  fixture rows.

The model reproduces the checked-in vectors: **896 samples, 896 equal** to
the expected values (case 0: 256 of 256; case 1: 384 of 384; case 2: 256 of
256). The independent model with the wide-rounding step equals **891 of 896**
and differs at the **five** samples below.

## The five reported deviations

Each cell is an `odd` (second) output of a wrapping horizontal tail pair
(`x > post`). In case 1 the initial difference of -32770 wraps to 32766.
In case 2 the difference of 32767 fits in a signed 16-bit value. All five
outputs wrap at the subsequent `+4` rounding step. The source uses a
`short` compound assignment (`odd += 4; odd >>= 3;`). Its sum is
wrapped to signed 16 bits before the arithmetic shift, so the shift gives
**-4096**. Wide arithmetic would give **+4096**, a constant `+4096` shift of
the final sample.

| Case | Size | Output index | Row, col | `x`, lane | `L[x-1], L[x], L[x+1]` | `H[x]` | Expected | Independent |
| ---: | --- | ---: | --- | --- | --- | ---: | ---: | ---: |
| 1 | 24x4 | 327 | 6, 39 | 19, odd | 16385, -8186, -16385 | 10237 | -11260 | -7164 |
| 2 | 16x4 | 27 | 0, 27 | 13, odd | 0, -32768, 32767 | 32767 | -2048 | 2048 |
| 2 | 16x4 | 91 | 2, 27 | 13, odd | 0, -32768, 32767 | 32767 | -2048 | 2048 |
| 2 | 16x4 | 155 | 4, 27 | 13, odd | 0, -32768, 32767 | 32767 | -2048 | 2048 |
| 2 | 16x4 | 219 | 6, 27 | 13, odd | 0, -32768, 32767 | 32767 | -2048 | 2048 |

`post` is 16 for the 24-wide row and 8 for the 16-wide row; every listed
`x` is in the wrapping tail.

### Step trace — case 1, index 327

| Step | Source (`short`) | Wide rounding |
| --- | ---: | ---: |
| `wrap(-low[x-1])` | -16385 | -16385 |
| `wrap(v+low[x+1])` | 32766 | 32766 |
| `wrap(v+4)` | **-32766** | 32770 |
| `floor_shift(v,3)` | **-4096** | **4096** |
| `wrap(v+low[x])` | -12282 | -4090 |
| `wrap(v-high[x])` | -22519 | -14327 |
| `floor_shift(v,1)` | **-11260** | **-7164** |

### Step trace — case 2, index 27 (identical for 91, 155, 219)

| Step | Source (`short`) | Wide rounding |
| --- | ---: | ---: |
| `wrap(-low[x-1])` | 0 | 0 |
| `wrap(v+low[x+1])` | 32767 | 32767 |
| `wrap(v+4)` | **-32765** | 32771 |
| `floor_shift(v,3)` | **-4096** | **4096** |
| `wrap(v+low[x])` | 28672 | -28672 |
| `wrap(v-high[x])` | -4095 | 4097 |
| `floor_shift(v,1)` | **-2048** | **2048** |

The independent values are reproduced exactly by that one-step deviation:
`wrap(32766 + 4)` and `wrap(32767 + 4)` are the wrapping `short` assignments,
while the independent model rounds `+4` and shifts in wide arithmetic, so
`-4096` becomes `+4096` and the final result moves by `+4096`
(`-11260 + 4096 = -7164`, `-2048 + 4096 = 2048`). With that single rounding
step changed, the model differs from the checked-in vectors at **exactly**
these five indices and nowhere else.

## Resolution

The expected values are the source-faithful signed-narrowing/wrap values:
the `short` compound assignment wraps the `+4` overflow to `-32766`/`-32765`
and the following arithmetic shift yields `-4096`. The five reported
independent values are the same arithmetic pipeline with the odd tail `+4`
rounding computed wide (a one-step narrowing omission); they are not a defect
in `synthetic_vectors.h`. An independent scalar oracle used for the combined
`#544/#651` review should wrap that `+4` step as well. This derivation does
not resolve GPU emission, engine parity, the combined-candidate decision or
any product qualification.

## Mutations and self-test

`--self-test` copies the source, the vectors and this record into a scratch
tree, accepts the control, then applies one mutation per case and requires the
contract to refuse it for its stated reason. 18 cases: 13 source mutations
(`narrowing-primitives` 2, `vertical-stage` 2, `horizontal-stage` 6,
`stage-compose` 3), 1 vector mutation (one expected sample altered),
3 documentation-record mutations (reference-tree path, unsanitized host
path, required marker dropped) and 1 machine-record mutation (reference-tree
path). Each mutation runs in its own scratch tree; nothing is left modified.

## Evidence on the original derivation head (historical)

Measured on head `952e0e1c7df9620f38660b0b04c038c1871337f6` (tree
`4e459e5eba18a4515d7e7abd8c9808eef372caab`), Windows 11 Pro x86_64 CPU,
CPython 3.12.10, CMake 3.31.12, Ninja 1.13.2, MSVC 19.44; CUDA, Vulkan and
Metal off; base `main` `95191fed728afab17bc580e384092fdef4a0a345` (tree
`f3a3ef1ecec5e0ea05581a03fd8f79cacca75ca3`). This table records that head and
is not a measurement of later reconciliations.

| Command | Result |
| --- | --- |
| `python -B tools/issue542_scalar_oracle_derivation.py --check` | `CONTRACT_VALID` (896 samples, 896 derived equal; independent 891 equal / 5 differing; `scalar_inverse_oracle_derivation_contract`), exit 0 |
| `python -B tools/issue542_scalar_oracle_derivation.py --self-test` | `ISSUE542-SELFTEST: PASS (18 cases refused for their stated reason)`, exit 0 |
| `python -B -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 4.54 s, exit 0 |
| `python -B -O -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 5.71 s, exit 0 |
| `python -B ci/test_standalone_gate.py` | 65 tests OK, 28.93 s, exit 0 |
| `python -B -O ci/test_standalone_gate.py` | 65 tests OK, 26.27 s, exit 0 |
| `cmake -G Ninja -DCMAKE_BUILD_TYPE=Release ... -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=OFF` | exit 0 (65.2 s); `ctest -N` **200** tests, `scalar_inverse_oracle_derivation_contract` registered once as #196 |
| `cmake --build ... --target test_decode_spatial_scalar` | 6/6 steps, exit 0 |
| `ctest -R "^scalar_inverse" --output-on-failure` | **9/9 Passed** (13.78 s), exit 0; `scalar_inverse_arithmetic` and `scalar_inverse_rejection` pass at the same head |

The registration lives in `tests/scalar_inverse_research/CMakeLists.txt`, which
the regular and standalone configurations process, so the test is registered
exactly once in each. The graph-only configuration (`HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON`)
does not process that directory. On `952e0e1` the regular standalone gate and
the hosted workflows were not run; they stayed `NOT_RUN`.

## Evidence on the 2026-12-24 morning reconciliation head (historical)

Measured on head `4412e57343538c6ca10cda489285debca108a4f5` (tree
`817d6ecad2224fdee507dbca3932ac0cefd9b1bc`), base `main`
`5179ac72da776a35b9171cc4d56ea5d062d1294b`, forward-merged onto the existing
branch from the previous head `e725a213c08296daab9c0c3926d40d366b3d0f18`.
This table records that head and is not a measurement of later reconciliations. Windows 11 Pro x86_64 CPU,
CPython 3.12.10, CMake 3.31.12, Ninja 1.13.2, MSVC 19.44; CUDA, Vulkan and
Metal off; standalone ON, frozen reference tree not built, external decode
required. The merged tree has 141 `REQUIRED_COMMAND_SPECS` entries (140 on
`main` plus `scalar_inverse_oracle_derivation_contract`).

| Command | Result |
| --- | --- |
| `python -B -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 4.48 s, exit 0 |
| `python -B -O -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 5.16 s, exit 0 |
| `python -B tools/issue542_scalar_oracle_derivation.py --check` | `CONTRACT_VALID` (896 samples, 896 derived equal; independent 891 equal / 5 differing; `scalar_inverse_oracle_derivation_contract`), exit 0 |
| `python -B tools/issue542_scalar_oracle_derivation.py --self-test` | `ISSUE542-SELFTEST: PASS (18 cases refused for their stated reason)`, exit 0 |
| `python -B -m unittest ci.test_standalone_gate` | 71 tests, OK, 24.13 s, exit 0 |
| `python -B -O -m unittest ci.test_standalone_gate` | 71 tests, OK, 22.56 s, exit 0 |
| `cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` | exit 0; `ctest -N` **208** tests, `scalar_inverse_oracle_derivation_contract` registered once as #204 |
| `ctest --test-dir build -R "^scalar_inverse" --output-on-failure` | **9/9 Passed** (11.97 s), exit 0 |

Restoring the pre-fix assertion count 140 in `ci/test_standalone_gate.py` fails
`test_required_command_coverage_and_runner_order` with
`AssertionError: 141 != 140`; the restored merged tree passes. The full strict
standalone gate is reported separately in the PR #697 receipt.

## Evidence on the 2026-12-24 reconciled head (historical)

Measured on head `eeaf202e4b9ff3cd46c2f7ff4947a59df115bc68` (tree
`c3e2128728c819563028e81c519cf2f3bfc24c5e`), base `main`
`3ed13a2316d742259fdac11d161f25d972f02c13` (tree
`0299054acfb351e7b6e29ea587dc615019763347`), forward-merged onto the existing
branch from previous head `4412e57343538c6ca10cda489285debca108a4f5`.
Measured on Linux x86_64, CPython 3.13.5, CMake 3.31.12, Ninja 1.13.2;
standalone ON, upstream OFF, tests ON, CUDA/Metal/Vulkan OFF, external decode
required, `TMPDIR=/tmp`. The merged tree has 142 `REQUIRED_COMMAND_SPECS`
entries (141 on `main`, including `filmscan3_cg709_neon`, plus
`scalar_inverse_oracle_derivation_contract`) and 158 `REQUIRED` names.

| Command | Result |
| --- | --- |
| `python -B -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 1.31 s, exit 0 |
| `python -B -O -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 2.77 s, exit 0 |
| `python -B tools/issue542_scalar_oracle_derivation.py --check` | `CONTRACT_VALID` (896 samples, 896 derived equal; independent 891 equal / 5 differing; `scalar_inverse_oracle_derivation_contract`), exit 0 |
| `python -B tools/issue542_scalar_oracle_derivation.py --self-test` | `ISSUE542-SELFTEST: PASS (18 cases refused for their stated reason)`, exit 0 |
| `python -B -m unittest ci.test_standalone_gate` | 71 tests, OK, 7.11 s, exit 0 |
| `python -B -O -m unittest ci.test_standalone_gate` | 71 tests, OK, 6.57 s, exit 0 |
| `cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` | exit 0; `ctest -N` **209** tests, `scalar_inverse_oracle_derivation_contract` registered once as #205, `filmscan3_cg709_neon` as #55 |
| `cmake --build build --parallel` | exit 0, 158/158 steps |
| `ctest --test-dir build -R "^scalar_inverse" --output-on-failure` | **9/9 Passed** (1.37 s), exit 0 |
| `HYPERCINE_STANDALONE_CTEST_JOBS=2 python -B ci/run_standalone.py --build-dir build --system Linux --machine x86_64` | exit 0, **PASS**: 209 registered / 209 passed / 0 failed / 0 skipped, CTest real 477.24 s; `scalar_original_stage_replay: NOT_RUN` |

Restoring the pre-fix assertion count 141 in `ci/test_standalone_gate.py` fails
`RequiredCommandBindingTests.test_required_command_coverage_and_runner_order`
with `AssertionError: 142 != 141`; the restored merged tree passes.

## Evidence on the 2026-12-26 reconciled head

Base `main` `488fa42d66a8974ea0efe49e3f53976c356e77b5` (tree
`c7b8615e3caad6a53afa4257e546df71bc831660`), forward-merged onto the existing
branch from previous head `eeaf202e4b9ff3cd46c2f7ff4947a59df115bc68` (tree
`c3e2128728c819563028e81c519cf2f3bfc24c5e`). The merged tree has 150
`REQUIRED_COMMAND_SPECS` entries (149 on `main`, including the seven entries
from the merged #728/#741/#742 work, plus
`scalar_inverse_oracle_derivation_contract`), 166 `REQUIRED` names, 69 source
paths (64 `.py`, 5 `.json`), 108 path tokens across 110 source tokens and 75
unique paths. Every current-main entry and the PR's derivation command are
retained.

Measured on the merged working tree before committing this reconciliation
commit (exact committed identities are recorded in the PR #697 receipt),
Windows 11 Pro x86_64, CPython 3.12.10, CMake 3.31.12, Ninja 1.13.2,
MSVC 19.44; CUDA/Metal/Vulkan OFF, standalone ON, tests ON, external decode
required.

| Command | Result |
| --- | --- |
| `python -B -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 4.91 s, exit 0 |
| `python -B -O -m unittest tests.test_issue542_scalar_oracle_derivation` | 20 tests, OK, 5.08 s, exit 0 |
| `python -B tools/issue542_scalar_oracle_derivation.py --check` | `CONTRACT_VALID` (896 samples, 896 derived equal; independent 891 equal / 5 differing; `scalar_inverse_oracle_derivation_contract`), exit 0 |
| `python -B tools/issue542_scalar_oracle_derivation.py --self-test` | `ISSUE542-SELFTEST: PASS (18 cases refused for their stated reason)`, exit 0 |
| `python -B -m unittest ci.test_standalone_gate` | 141 tests, OK, 49.31 s, exit 0 |
| `python -B -O -m unittest ci.test_standalone_gate` | 141 tests, OK, 49.83 s, exit 0 |
| `cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` | exit 0 (60.1 s); configure reported 69 required command sources and 6 fixture sources; `ctest -N` **224** tests, `scalar_inverse_oracle_derivation_contract` registered once as #220 |
| `cmake --build build --target test_decode_spatial_scalar --parallel 12` | exit 0, 6/6 steps |
| `ctest --test-dir build -R "^scalar_inverse" --output-on-failure` | **9/9 Passed** (11.99 s), exit 0 |

Restoring the count literal 150 to 149 in `ci/test_standalone_gate.py` fails
`RequiredCommandBindingTests.test_required_command_coverage_and_runner_order`
with `AssertionError: 150 != 149`; restoring `specifications = 150` to 149
raises `Required standalone fixture derivation drift: specifications`; dropping
the `scalar_inverse_oracle_derivation_contract` spec from
`REQUIRED_COMMAND_SPECS` fails the same binding test with
`AssertionError: 149 != 150`. Each mutated file was restored byte-identically.

## Non-claims and NOT_RUN

No decoder, pixel, conformance, GoPro, GPU, Metal, CUDA, private corpus or
product/release result is claimed. The frozen reference tree is not modified
and the synthetic vectors are not changed. `NOT_RUN` in this receipt: the full
Windows-native strict standalone gate (the Windows run above is configure,
targeted build and focused CTest), hosted CI at the 2026-12-26 refreshed head,
macOS native runs, GPU/private-corpus results, SDK/FFmpeg replay, and the
combined `#544/#651` review candidate. The Linux full standalone gate on the
2026-12-24 head is recorded in that historical table above.
