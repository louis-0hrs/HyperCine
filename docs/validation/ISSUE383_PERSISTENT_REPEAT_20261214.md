# Issue 383: persistent-session decoder repeat on the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt extends the FFmpeg-only generation control with a same-process
decoder repeat and records the actual worker configuration. It adds no gate, no
tolerance and no threshold.

## Exact identities

| Item | Value |
| --- | --- |
| Branch | `fix/issue383-persistent-repeat-20261214` |
| Source base | `4334d3aca9701347be7648d871ff2659557349c8` (`main`), tree `e14598b0b9f7ace985a68aa1258f25ef7bf3940a` |
| `tools/measure_cfhd_generations.py` | `1d2fe1e5463283f68e5e9da859ff17b7208aa6e8fa582ab0af1668c9b36b018d`, 26,090 bytes |
| `tests/test_generation_control.py` | `da597dbcce88aaac28338de296b2646dc9e2a8405681979223239dd93014577b`, 73,730 bytes |
| `docs/VALIDATION_CONTRACT.md` | `c11e8ee38dd71e5d6f1f7fe9db73467f0bc0f95f8150b62c3f6156c1b3f41f30`, 18,093 bytes |
| FFmpeg executable | `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec`, 105,423,872 bytes |
| Frozen `upstream/` | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`, `git status --porcelain upstream/` empty |

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10, MSVC
19.44.35229.0 (Build Tools 17 2022), CMake/CTest 3.31.12.
FFmpeg: `9.0.2-essentials_build-www.gyan.dev`, built with GCC 16.2.0 (MSYS2).
CUDA, Vulkan and Metal are off; no GPU path is involved.

## Change under test

The issue's first executable slice requires decoder repeatability on the same
immutable packet through **fresh-process and persistent-session repeats**, with
the actual worker configuration recorded, and it says explicitly that neither a
one-worker setting nor a majority output qualifies an oracle. The existing
control checked repeatability only through four extra fresh-process decodes at
generation 1 and aborted on a mismatch, so a same-process repeat was not
measured at all and the worker setting was not in the receipt.

- `FFmpegControl.decode_pair` decodes the same immutable encoded packet twice
  inside **one** child process (two decoder instances, one process-global state),
  and both outputs are compared against the primary fresh-process frame before
  the generation counts.
- The two digests are recorded as
  `cases.<pattern>.persistent_session_decoder_repeat_sha256` next to the five
  `fresh_process_decoder_repeat_sha256` digests. A differing pair aborts with
  the same UNQUALIFIED refusal as a differing fresh repeat; no loss or PASS is
  derived from the pixels in that case.
- `worker_configuration` records one encode thread, one decode thread, four
  fresh-process repeats and two same-process decoder instances, at the report
  root and in each generation's `step_evidence`.
- The scratch plan for generation 1 grows from four to six extra decoder
  outputs (196,614 planned bytes at 128x64), so the admission and post-child
  accounting still cover every expected file. The 50-generation budget is
  55,902,314 bytes for this configure.
- `docs/VALIDATION_CONTRACT.md` gains a short section on reading the two digest
  lists separately from PSNR, and on treating a missing field as unmeasured.

A same-process pair is two decoder instances sharing process-global state. It is
not one decoder session fed two frames, not an adaptive sequence, and not an
independent correctness oracle.

## What actually ran

One pattern (`ramp`), one admitted quality option (`film3`), 128x64 planar
YUV422p10le, TV range, BT.709, left chroma position, generations 1..50 feeding
the immediately previous decoded frame into the next encoder: **50 encode/decode
steps**, **four fresh-process repeat decodes** and **two same-process decoder
instances in one child**, 105 children in total. Two complete passes of the same
protocol were run into separate paths and their reports are byte-identical
(SHA-256 `1d2e3b0016b5ffb657408965e7a2dd7fad4cc7d589e2ebbea49684bf4f3896aa`,
192,163 bytes; retained locally, not in Git). The scratch peak was 4,162,512 of
the 55,902,314 admitted bytes. Report publishing used pre-existing directories
and replaced no destination.

## Measured results

Decoder repeatability at generation 1: all **five fresh-process decodes** and
**both same-process decoder instances** returned
`c280f1dcf54e219898f2eb15cf7919cff6714721290e99a0a1c45f13be11bb61`, the same
frame from the same encoded packet (12,306-byte AVI). The rows are therefore
repeatable on this host and worker setting for this packet; that is not pixel
correctness and not a qualified oracle.

Generation chain (exact chained inputs, comparison against generation 1):

| Generation | Y PSNR (dB) vs gen 1 | Y max abs error | Equal to gen 1 |
| --- | --- | --- | --- |
| 1 | — (reference) | 0 | yes |
| 2 | 61.8963 | 5 | no |
| 5 | 50.0635 | 17 | no |
| 10 | 41.9643 | 41 | no |
| 25 | 32.2037 | 74 | no |
| 50 | 25.4843 | 137 | no |

First generation against the source: Y 59.3240 dB (max 10, 2,390 of 8,192
samples changed), U 59.1912 dB (max 9, 1,211 of 4,096), V 59.5441 dB (max 8,
1,257 of 4,096). `initial_lossless` is false, `no_extra_loss_in_measured_generations`
is false, no generation was found stable and no earlier-equal generation or
cycle was observed inside 50 generations. At generation 50 all 8,192 luma and
4,096/4,096 chroma samples differ from generation 1; the encoded AVI grows from
12,306 to 14,610 bytes.

The earlier receipts for this control published a FILMSCAN3 `ramp` row of
59.3240 dB at generation 1 and 25.4335 dB at generation 50. On this host the
unchanged `#491` source runner (`12c691b739d0787eee3cf7ae2482f809c119bac524139d28fe8e027925d6591d`)
gives 59.3240 dB and 25.4843 dB for the same protocol and executable, so this
change reproduces the earlier generation-50 value no more and no less than its
base does. No prior-receipt reproduction is claimed here.

## Refactor equivalence

The `#491` source runner at `db431fb` and this change were run on the same host
with the same FFmpeg executable and the same `ramp`/`film3` protocol. Every
chain value — source and per-generation frame digests, all PSNR/error/count
metrics, extrema, AVI sizes and hashes — is identical. The only differences are
the additive fields this change introduces (`worker_configuration`, the
persistent-session digest list, the extended budget) plus the separately
integrated per-plane TV-range counters that are already on `main`. The repeat
decodes therefore do not perturb the measured chain.

## Tests actually run

`tests/test_generation_control.py`: **67 tests, 66 PASS and one Windows-only
junction SKIP**, in normal and in `-O` Python (Python 3.12.10), zero failures.
Three tests are new: the fresh and same-process repeats keep their digests, a
differing same-process pair is refused as UNQUALIFIED, and a mutation that
removes the pair comparison accepts that same mismatch (causal control). The
scripted children now write every expected raw output, and the
removed-per-child-settle mutant removes both settle sites so its "overshoot runs
on" arm still runs all seven children.

Strict standalone CTest gate on this tree (`ci/run_standalone.py`, fresh Ninja
configure with `CMAKE_EXPORT_COMPILE_COMMANDS`, standalone on, tests on,
benchmarks off, upstream off, CUDA/Metal/Vulkan off, external decode required):
**184 registered, 184 PASS, 0 failed, 0 skipped**, 2,499.14 s serial, process
exit 0. The runner's own status object reports `PASS` for the 184 registered
tests and validates the inventory, compatibility arrays and JUnit report; it
records `scalar_original_stage_replay` as `NOT_RUN` for this configure. This is
a CPU-only Windows gate, not native GPU, macOS or private-corpus evidence.

## Not claimed

FFmpeg-only control: no HyperCine, GoPro, FFmpeg-as-VC-5-oracle or external
decoder pixel correctness; actual quant/prescale tables stay `NOT_MEASURED`; one
pattern, one quality option, one thread configuration, no 1080p/4K, RGB(A)/Bayer,
multi-frame adaptive-sequence or GPU results; no threshold or tolerance is taken
from these numbers. Hosted CI for this head is separate and is not claimed here.
