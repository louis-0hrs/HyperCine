# Issue 383: impulses/edges case on the six-level bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt adds one synthetic input case to the bounded FFmpeg control and
measures it at the six SDK quality levels on this host. It adds no gate, no
tolerance and no threshold.

## Exact identities

| Item | Value |
| --- | --- |
| Stacked on | Draft #491 head `db431fbe9d7e75d92aa378f6f39a13db85394247`, tree `c4c7ed25e2b1d9009c999329453c1c4915323f98` |
| Source base of #491 | `fb6dd6979186c95259c6d35dc3ed3acbd6793766` (`main`) |
| `tools/measure_cfhd_generations.py` | `2f6336258030b209c871df11cff49cc373b95adfd8da33eb5fc9dab0c5bb7eaa` |
| `tests/test_generation_control.py` | `421664fd1ab0d231f267f81242553b423bd394609b16bf2cd20d9f7a07e87b92` |
| FFmpeg executable | `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec`, 105,423,872 bytes |
| Frozen `upstream/` | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`, `git status --porcelain upstream/` empty |

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10, MSVC
19.44.35229.0 (Build Tools 17 2022), CMake/CTest 3.31.12.
FFmpeg: `9.0.2-essentials_build-www.gyan.dev`, built with GCC 16.2.0 (MSYS2).
CUDA, Vulkan and Metal are off; no GPU path is involved.

## Change under test

The issue's first executable slice lists "impulses/edges" among the small
synthetic inputs, but the runner admitted only `flat`, `ramp`, `checker` and
`noise`, so that case could not be measured at all. This change adds exactly
one deterministic case:

- `edges`: one hard step at half plane width, plus one isolated maximum
  sample three positions left of the step (row 5) and one isolated minimum
  sample three positions right of it (row 11). Both polarities of a lone-sample
  response therefore sit next to the edge, and the step is the only other
  structure.
- The positions are fixed for both luma (width 128) and chroma (width 64), so
  the case is identical in every run. The seeded noise case and its
  `0x1337BEEF` generator are untouched.
- `--case edges` is admitted; the four existing cases and the default `ramp`
  are unchanged. No other tool, test, CMake, workflow or corpus file changed.

The admitted quality option set and the report shape are exactly those of the
stacked #491 change; nothing about the encoder command, bounds, metrics or
publication path was touched here.

## What actually ran

One pattern (the new impulses/edges case), one admitted quality option per
report, generations 1..50 feeding the immediately previous decoded raw frame
into the next encoder. Across the six levels that is **300 complete
encode/decode steps**, plus **30 fresh-process first-generation decodes**
(five per level) that had to agree before the level counted. Two complete
passes of the same protocol were run into separate paths; their six reports
are byte-identical per level.

Synthetic 128x64 planar YUV422p10le, TV range, BT.709, left chroma position,
`+yuv422p10le`, one requested thread, fresh single-frame encoder and decoder
processes at every step. Report files were published into pre-existing
directories; none replaced an existing destination.

| Stage | Settings |
| --- | --- |
| Input | `rawvideo`, `yuv422p10le`, 128x64, 30 fps, `tv`, `bt709` matrix/primaries/trc, chroma `left` |
| Layout | planar Y / U / V, counts 8192 / 4096 / 4096 samples, little-endian 16-bit, 10-bit domain |
| Encoder | `cfhd`, `-quality <level>`, `+yuv422p10le`, `-threads 1`, AVI muxer, `-fs 1048576` |
| Decoder | `-threads 1`, `-frames:v 1`, `+yuv422p10le`, rawvideo, `-fs 32769` |

Each process ran with `-hide_banner -loglevel error -nostdin -n`, an
8-second per-invocation timeout and captured stderr that had to stay empty.

## Results

Initial loss and additional loss are reported separately. Gen-1 is the first
generation's loss against the source; gen-50 is measured against the original
source and against gen 1.

| Level | Y PSNR vs source, gen 1 | Y PSNR vs source, gen 50 | Max abs diff gen 50 vs gen 1: Y / U / V | Initially lossless | Stable after gen 1 | Cycle / fixed point ≤ 50 | AVI bytes gen 1 → gen 50 |
| --- | ---: | ---: | --- | --- | --- | --- | ---: |
| FILMSCAN3 | 67.101648 dB | 26.585539 dB | 97 / 91 / 91 | No | No | None observed | 9,782 → 12,658 |
| FILMSCAN2 | 68.404206 dB | 26.684715 dB | 83 / 97 / 97 | No | No | None observed | 9,722 → 12,574 |
| FILMSCAN1 | 62.278763 dB | 28.999848 dB | 69 / 68 / 68 | No | No | None observed | 9,482 → 9,970 |
| HIGH | 62.383606 dB | 29.274567 dB | 57 / 56 / 56 | No | No | None observed | 9,362 → 9,402 |
| MEDIUM | 59.695422 dB | 28.842511 dB | 62 / 56 / 56 | No | No | None observed | 9,258 → 9,278 |
| LOW | 50.886765 dB | 29.132619 dB | 54 / 57 / 57 | No | No | None observed | 9,198 → 9,198 |

Every level reports `initial_lossless = false`,
`no_extra_loss_in_measured_generations = false` and
`observed_final_stable_since_generation = null`; no row equals its
predecessor and no row revisits an earlier frame, so no cycle and no later
fixed point were observed inside 50 generations. All six levels therefore keep
drifting in this domain.

Gen-50 versus gen 1 per plane, all levels: every one of the 8,192 luma samples
differs (chroma 4,095 or 4,096 of 4,096); the signed mean error is negative
everywhere (Y −33.5 to −46.7 sample units, U/V −43.9 to −51.6). FILMSCAN3
reaches 0 in Y and 972 in U/V at gen 50 although the input chroma maximum was
960, so this pattern shows clamping and overshoot excursions; no clipping was
requested by the control.

What the numbers show, as measurements rather than a property of CFHD: the
first-generation loss (about 50.9 to 68.4 dB) is clearly separated from the
later drift, and the gen-50 Y PSNR of all six levels lies in a 26.6 to 29.3 dB
band. Neither end is ordered by the nominal level: FILMSCAN2 (68.40 dB) starts
better than FILMSCAN3 (67.10 dB), HIGH is marginally better than FILMSCAN1, and
at gen 50 FILMSCAN3 is the lowest (26.59 dB) while HIGH is the highest
(29.27 dB). The gen-50-versus-gen-1 maximum difference mostly falls as the
level gets lower but not monotonically: MEDIUM (62 Y) is above HIGH (57 Y), and
FILMSCAN2 chroma (97) is above FILMSCAN3 (91). Bitstream size does not track
pixel change: LOW stays at 9,198 bytes at both gen 1 and gen 50 while every
luma sample changes.

Across patterns, the merged ramp at FILMSCAN3 measured 59.32 dB at gen 1 and
25.43 dB at gen 50; this impulses/edges case at FILMSCAN3 measures 67.10 dB
and 26.59 dB. That is a different input on the same protocol, not a level
ranking or a CFHD property.

Sanitized full-receipt identities (per-generation JSON retained outside Git):

| Level | Receipt SHA-256 | Bytes |
| --- | --- | ---: |
| FILMSCAN3 | `3c5c7a19e44730c179da629407f26771a4550200bdee0a6ad0561b901ca3307d` | 169,809 |
| FILMSCAN2 | `0d9eb8aaa8ce4e5e8544ac104262d5357d014b075960882b51085b8c4ea399a1` | 169,731 |
| FILMSCAN1 | `833205c45f4c211371d26b1befe159e6fc13372b029ed8209aa4fb6b0c653350` | 169,575 |
| HIGH | `c2810370681f673b66ab5811398187c1f0af082bed1fa6bac05f71cfcf4c2076` | 169,327 |
| MEDIUM | `c03fe8a421520aa5d3c186d6c14cf5ef73b26521e665d6e5981ae07abca1a595` | 169,399 |
| LOW | `c36169444dc7e70a34789f0309b238894c288f688b85492f5ddaaa5be6896c21` | 169,259 |

Both passes produced these same six hashes and sizes. All six reports share the
same source frame
`1c371411daa62effd77055ad64de15dde0117ba24d6106dfe8f27703dfc15efb`, and
every report records the runner SHA-256 above.

Gen-1 and gen-50 output frame SHA-256:

| Level | Generation 1 | Generation 50 |
| --- | --- | --- |
| FILMSCAN3 | `1e4651b0b89ad71278b6cdd8b592f56f7fb146f32ec06d5fec408f4b25ad8de8` | `21e59b49e0e456c2a30d3fbc0802002afc166389435177bac9ed396365503f7e` |
| FILMSCAN2 | `c79165c1b6354790a5499b3fab6090569cd25680dfaac9676c91f8a365fd4cd5` | `0584868ab83b21fdd0325ea60276cd594553ab96bde2ac5c5a7653a6d64efa01` |
| FILMSCAN1 | `a92ed857ca98c9bf8b3d1dbb3cacd64e04e0cda24d97ede1574af14ce13bd35b` | `8356e9497e919ee440c6e5c3afc1ab92e50acd85948245d0de9fa42e793aac22` |
| HIGH | `d6b52ca8e1cd33072138fa5a94cd593b484c0891752c4452daa3b53c039b0228` | `0395efc591ae4f63930cc625cd886e92e4f857b2b2f26d9fa38727193930a8d4` |
| MEDIUM | `201579c021182e3bfe6a852e31ad05c4a90b3e26288425e2e3067b0674708244` | `a6b49d1f04390918484c30325fe98cf93db3d12383b9ea9867bc823c5376d996` |
| LOW | `355cdc7d1173f5d0db5540d08db94dce52f99a82b1f6176cf2939c17309247cb` | `1d85a2dc6696526baf7024b4dbfed731ee073c8273c79c7ee26fe9fcc9dcae15` |

## Controls exercised on this host

- `tests/test_generation_control.py` **44/44 OK** in normal Python and
  **44/44 OK** under `-O`; zero skips. 42 tests pre-existed, 2 are new: the
  structural step/impulse check and pattern determinism.
- Three causal mutants in isolated copies (originals untouched), each expected
  to fail and each restored to green afterwards:
  - step boundary `x >= half` → `x > half`: the structural test fails
    (`4032 != 4096` high samples);
  - the right-hand minimum impulse dropped: the structural test fails
    (`4097 != 4096`);
  - the left-hand maximum impulse moved one row: the positional check fails
    (`940 != 64`).
- Chain continuity was checked on all six levels: every row's input hash equals
  the previous output hash, no row equals its predecessor, and no row revisits
  an earlier frame.
- The second complete pass reproduced every field and every report hash of the
  first; that is determinism of this control on this host, not independent
  correctness.

## Repository gates on this head

- Fresh strict configure (`HYPERCINE_BUILD_STANDALONE=ON`,
  `HYPERCINE_BUILD_UPSTREAM=OFF`, CUDA/Metal/Vulkan OFF, tests ON,
  `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, benchmarks OFF) registers **179**
  tests.
- Complete serial `ctest -C Release --output-on-failure` (`-j1`): **179/179
  PASS, 0 failed, 0 skipped**, 1900.18 s; log SHA-256
  `75cc766c78072e70f6e2494ca04ba2ae6712c049ee52b629203b2872f3d85b0e`.
- Both generation-control tests are registered and passed inside that run
  (`test_generation_control`, `test_generation_control_optimized`).

## Limits

- FFmpeg encode/decode only. No HyperCine, GoPro SDK, VC-5 conformance,
  external-decoder pixel correctness or interoperability result.
- A quality name is not proof of fixed actual parameters:
  quant/prescale/adaptive state stays **NOT_MEASURED** at every level.
- One synthetic 128x64 impulses/edges pattern at six levels. At the time of
  this receipt, `ramp` and `edges` have six-level measurements; `flat`,
  `checker` and `noise` are measured only at `film3` in these records. No 1080p/4K imagery, no
  RGB(A)/Bayer or GPU backend, no persistent-session or adaptive-sequence
  mode.
- One requested thread per process, fresh single-frame sessions. The 8-second
  FFmpeg timeout is per invocation, not an end-to-end deadline.
- No performance, throughput or memory claim; no golden or pixel oracle.
  Nothing here sets a quality acceptance threshold, and no threshold was
  chosen from these results.

## Reproduce

Bind a trusted local executable through the existing variables; the hash above
identifies this run, not every installation. Use new output paths, and run the
loop twice into separate directories to repeat the determinism check.

```sh
python -B tests/test_generation_control.py
python -B -O tests/test_generation_control.py
for QUALITY in film3 film2 film1 high medium low; do
  python -B tools/measure_cfhd_generations.py \
    --ffmpeg "$HYPERCINE_FFMPEG" \
    --ffmpeg-sha256 "$HYPERCINE_FFMPEG_SHA256" \
    --case edges --quality "$QUALITY" \
    --output "issue383-edges-$QUALITY.json"
done
```
