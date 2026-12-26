# Issue 383: HyperCine-encoder / FFmpeg-decoder CFHD generation control

**CONTROL ONLY** — not HyperCine-to-HyperCine, GoPro SDK or normative VC-5
qualification. The standalone HyperCine CPU encoder produces each packet and
the pinned FFmpeg decoder produces the next generation's input with native
`yuv422p10le` output. The report records the actual encoder quant/scale tables
and rate state from the encoder trace for every generation.

## Exact identities

| Item | Value |
| --- | --- |
| Source base | `main` `b4eb747584365663a016fdb3cae7d5f6428a757e`, tree `3f8135f6d5aa3ae46bc1ade15cc467a3016b1b88` |
| Branch | `feat/issue383-hypercine-generation-control-20261226` |
| New runner | `tools/measure_hypercine_generations.py`, 20,513 bytes, content SHA-256 `4bf2f48a62aeb2e17f348147dbfa6da60ae66a04d93388c00c3b7fb778376a2f` |
| Test module delta | `tests/test_generation_control.py`, content SHA-256 `71bcaba5b89e285c45dd962958f87c71d8738794833fd723b87c32f81101a237`, 143,605 bytes |
| Committed summary | `docs/validation/ISSUE383_HYPERCINE_GENERATION_CONTROL_20261226.json`, 875,427 bytes, SHA-256 `f2ac7cb17ae89c1c48cd6e9c115325d075d430c0a670faa9452205d036bd1298` |
| HyperCine encoder | standalone CPU Release build of `base` `b4eb7475`; executable SHA-256 `ebd945334c0161228c77251579f0ce1a3378423540055bd0e8ca1587fe0c4b4d`, 150,016 bytes |
| FFmpeg decoder | `9.0.2-essentials_build-www.gyan.dev`, executable SHA-256 `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec` |
| Host | Windows 11 Pro x86_64, 16 logical CPUs, CPython 3.12.10, MSVC 19.44.35229.0, CMake 3.31.12, Ninja 1.13.2; CUDA/Metal/Vulkan off |

Frozen `upstream/` is unchanged (`git diff origin/main..HEAD -- upstream/`
empty); no private corpus or camera media was used. The complete sanitized
per-generation data is committed in the summary JSON; the five larger raw
reports are retained locally and identified by hash below.

## Change under test

`tools/measure_hypercine_generations.py` adds a bounded HyperCine encoder /
FFmpeg decoder chain. It:

- runs the standalone encoder with `--geometry 128x64`, one admitted quality
  (`film3` -> `filmscan3`), `--coefficient-hash off`, `--input-yuv422p10le`,
  and a fresh output directory for every generation;
- checks and reads the expected `frame_0000.cfhd` and `trace.json` with
  bounded reads, rejects missing/extra/oversized output, and requires one
  `frame_index: 0` trace whose `profile`, `sample_bytes`, 36-entry quant/scale
  tables, rate state, `diagnostic_off` hash mode and null coefficient digest
  are well formed;
- wraps the packet in a minimal unindexed CFHD AVI and decodes it with a fresh
  pinned FFmpeg process (`+yuv422p10le`, `rawvideo`, one thread requested);
- pins both executables by SHA-256 and refuses a changed executable before
  publication;
- compares four extra fresh-process decodes and one two-instance same-process
  pair against the primary generation-1 decode, refusing an unstable decoder;
- keeps a fail-closed scratch budget of 59,383,964 bytes for 50 generations,
  with only the `inputs` directory and named `gNN-encode` directories admitted
  and no linked/unexpected entries accepted.

The existing FFmpeg-only control, its schema and its historical receipts are
unchanged. `docs/VALIDATION_CONTRACT.md` documents how to read the new control
and marks the decoder and multi-frame sequence state limits.

## Real protocol actually executed

Five synthetic 128x64 native `yuv422p10le` cases (`flat`, `ramp`, `edges`,
`checker`, `noise`, seed `0x1337BEEF`) at `film3`/`FILMSCAN3`. Every case ran
generations 1..50, feeding the immediately previous decoded frame into the next
fresh encoder process: **250 encode/decode steps**, five fresh-process and two
same-process decoder repeats per case. No RGB conversion was requested. The
TV-range counters and per-plane PSNR/max-error/signed-bias/changed-sample
metrics are recorded for every row in the summary JSON.

The encoder trace was identical across all 50 generations in every case:
one distinct quant/scale/state table, with state
`{"frame_index": 0, "fs_rate_limiter": 4, "previous_sample_bytes": 0, "fs_overbitrate": 0}`
and quant prefix `[1, 6, 6, 9, 1, 4, ...]`, scale prefix `[4, 2, 2, 1, 16, 8, ...]`
(full 36-entry tables under `cases.<case>.quant_prescale_state` in the JSON).
Fresh single-frame processes mean this is a fixed-table single-frame chain;
multi-frame adaptive sequence state is `NOT_RUN`.

## Measured results

Initial loss is generation 1 against the source; additional loss/drift is
generation 50 against generation 1. PSNR uses peak 1023 and native 10-bit
sample units. "Stable" means the output equals the previous generation; none
of the drifting cases reached a fixed point or an earlier-equal cycle within
50 generations.

| Case | Initial lossless | Gen 1 PSNR vs source Y/U/V (dB) | Gen 1 max err Y/U/V | Gen 1 changed Y/U/V | Stable after gen 1 | Gen 50 PSNR vs source Y/U/V (dB) | Gen 50 max err vs gen 1 Y/U/V | Final stable since |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flat | yes | Infinity / Infinity / Infinity | 0 / 0 / 0 | 0 / 0 / 0 | yes | Infinity / Infinity / Infinity | 0 / 0 / 0 | 0 |
| ramp | no | 59.2276 / 59.1253 / 59.5015 | 9 / 10 / 8 | 2380 / 1187 / 1297 | no | 32.3988 / 32.5769 / 32.5531 | 89 / 68 / 68 | None |
| edges | no | 67.1698 / 62.5226 / 62.5226 | 6 / 8 / 8 | 648 / 970 / 970 | no | 33.3545 / 32.9553 / 32.9553 | 64 / 55 / 55 | None |
| checker | no | 48.6594 / 48.1563 / 48.1563 | 4 / 4 / 4 | 8192 / 4096 / 4096 | yes | 48.6594 / 48.1563 / 48.1563 | 0 / 0 / 0 | 1 |
| noise | no | 51.4740 / 50.9360 / 51.0458 | 11 / 11 / 11 | 7072 / 3537 / 3493 | no | 31.2048 / 31.0046 / 30.8873 | 113 / 106 / 118 | None |

Checkpoints (generation: Y PSNR vs source / Y max absolute error vs generation 1):

| Case | 1 | 2 | 5 | 10 | 25 | 50 |
| --- | --- | --- | --- | --- | --- | --- |
| flat | Infinity / 0 | Infinity / 0 | Infinity / 0 | Infinity / 0 | Infinity / 0 | Infinity / 0 |
| ramp | 59.2276 / 0 | 57.7397 / 3 | 52.5819 / 10 | 46.9308 / 18 | 38.6012 / 47 | 32.3988 / 89 |
| edges | 67.1698 / 0 | 64.8816 / 4 | 58.2842 / 5 | 50.9331 / 10 | 40.3757 / 25 | 33.3545 / 64 |
| checker | 48.6594 / 0 | 48.6594 / 0 | 48.6594 / 0 | 48.6594 / 0 | 48.6594 / 0 | 48.6594 / 0 |
| noise | 51.4740 / 0 | 50.5449 / 10 | 47.2359 / 17 | 43.3056 / 38 | 36.6435 / 65 | 31.2048 / 113 |

So this bounded HyperCine encoder / FFmpeg decoder path is **not** universally
lossless and does **not** always reach a fixed point after generation 1:
`checker` does (`equals_first` true from generation 2, equal to generation 1),
`flat` is unchanged from generation 0, while `ramp`, `edges` and `noise` keep
drifting monotonically through generation 50 without a repeated frame. This is
not a normative quality finding and does not establish which encoder or decoder
stage causes the drift.

TV-range excursions are counted separately from PSNR and are not clamping
claims. For example, generation-50 Y has 146 samples below 64 and 4 above 940
for `ramp`, 4095 below 64 and 1 above 940 for `edges`, and 137 below 64 and 1
above 940 for `noise`; `flat` and `checker` stay inside TV range. Full
per-plane `component_extrema` values are in the summary JSON.

Decoder repeatability at generation 1: all five fresh-process decodes and both
same-process decoder instances returned one identical frame per case (the
generation-1 `output_sha256` in the JSON). This is repeatability on this host
and setting, not independent pixel correctness or an oracle qualification.

Scratch peaks and full report identities:

| Case | Scratch peak / budget (bytes) | Packet bytes min–max | Retained raw report SHA-256 |
| --- | --- | --- | --- |
| flat | 3,852,708 / 59,383,964 | 3484–3484 | `b7e614e5130c8056870c46c36e4aee579147054b579072bdf80bff6d1be74d7f` |
| ramp | 4,247,828 / 59,383,964 | 7416–7448 | `ce8c42018c938311a8c178b5349c77be4ebec84d4f32c544b27691adfe00d16c` |
| edges | 4,002,020 / 59,383,964 | 4928–5020 | `a55771b8e22cb0582bc2bdeac7eb6c48950d5ed1c3d045490e19201685b3dbd9` |
| checker | 5,129,558 / 59,383,964 | 16252–16252 | `58555b392df154d7afb411ff4c8339067af6ff7f9318b95e783dd38ae893970f` |
| noise | 7,012,566 / 59,383,964 | 34872–35304 | `3dec1936b5860d5f19833c62f8e9e171444da174dcb84decdda9edc45c6f2cc3` |

## Tests actually run

`tests/test_generation_control.py`: **104 tests, 103 PASS, one Windows-only
POSIX FIFO SKIP**, in normal and in `-O` Python (Python 3.12.10), zero failures
— **280.990 s** normal (log SHA-256
`ec073193fb5456374874ce687717ecce377892a0e767a599f9f8bce3e75293ee`) and
**276.649 s** optimized (log SHA-256
`dc6778df6db9617e0d41b3ee4aa1a3a0515326abad43cdb0471b67067d2a40d5`). The
new `HyperCineGenerationControls` class contributes 12 tests covering quality
mapping and exact encoder arguments, measured trace fields, 16 malformed/
oversized/missing/extra encoder-output cases, unstable fresh and same-process
decoder repeats, scratch ledger entries and budget, executable identity and
change detection, fixed command messages, real CLI identity refusals,
a 105-child synthetic 50-generation report, and two load-bearing source
mutants (removing the `sample_bytes` check accepts a mismatched trace; removing
the allowed-directory check accepts an unowned scratch directory).

## Strict standalone gate

Fresh ninja Release build with tests and standalone ON, upstream OFF,
CUDA/Metal/Vulkan OFF and external decode required (pinned FFmpeg/ffprobe),
then the serial strict runner
`HYPERCINE_STANDALONE_CTEST_JOBS=1 python -B ci/run_standalone.py --build-dir <build> --system Windows --machine x86_64`:
**exit 0**, `{"status": "PASS", "registered_tests": 223, "passed_tests": 223,
"ctest_parallel_jobs": 1, "system": "Windows", "architecture": "x86_64",
"scalar_original_stage_replay": "NOT_RUN", "windows_binaries": "NOT REQUIRED: versioned manifests/fixtures; optional NAS corpus is separate"}`,
`Total Test time (real) = 2857.25 sec`, gate log SHA-256
`23d394786dcd14ed514acd2cd0d6b0455f6aaad71f9d6bd2d3da16dcee8d2a14`.
The gate ran on the code/test tree before this receipt's final status line was
filled in; the subsequent receipt edit is docs-only. `test_generation_control`
and its optimized twin passed inside the gate (`quality-control` label,
516.66 s combined).

## Limits and not-claimed

- HyperCine **encoder** plus **FFmpeg decoder** only; not HyperCine-to-HyperCine,
  no production HyperCine decoder, no GoPro SDK, no VC-5 conformance.
- One host, one pixel format, 128x64 synthetic patterns, one quality option
  (`film3`); no 1080p/4K/8K, GPU, camera media or private corpus.
- Fresh single-frame processes; multi-frame adaptive rate/sequence state and
  decoder handle reuse are `NOT_RUN`.
- The encoder trace supplies actual tables and state, but no coefficient-domain
  or internal arithmetic instrumentation and no independent pixel oracle.
- Repeatability is not correctness; no quality threshold, release, merge or
  product qualification follows.
