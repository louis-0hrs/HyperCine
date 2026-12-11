# Issue 383: six SDK quality levels on the bounded FFmpeg CFHD control

**CONTROL ONLY** — not HyperCine, GoPro SDK or normative VC-5 qualification.
This receipt extends the merged Windows control
(`ISSUE383_WINDOWS_NATIVE_20261211.md`), which measured one fixed quality
option, to the six SDK quality levels the issue asks for. It adds no new gate
and no tolerance.

## Exact identities

| Item | Value |
| --- | --- |
| Source base | `fb6dd6979186c95259c6d35dc3ed3acbd6793766` (`main`) |
| `tools/measure_cfhd_generations.py` | `12c691b739d0787eee3cf7ae2482f809c119bac524139d28fe8e027925d6591d` |
| `tests/test_generation_control.py` | `2333e84bdba82e975d0ed9e4746609f4f38a238e2de98f3aca5596daa88451a1` |
| FFmpeg executable | `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec`, 105,423,872 bytes |
| Frozen `upstream/` | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`, `git status --porcelain upstream/` empty |

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10, MSVC
19.44.35229.0 (Build Tools 17 2022), CMake/CTest 3.31.12.
FFmpeg: `9.0.2-essentials_build-www.gyan.dev`, built with GCC 16.2.0 (MSYS2).
CUDA, Vulkan and Metal are off; no GPU path is involved.

## Change under test

`tools/measure_cfhd_generations.py` previously hardcoded `-quality film3` and
recorded that literal name. It now admits exactly the six SDK levels and
records the option it actually passed:

| FFmpeg option | SDK level |
| --- | --- |
| `film3` | `CFHD_ENCODING_QUALITY_FILMSCAN3` |
| `film2` | `CFHD_ENCODING_QUALITY_FILMSCAN2` |
| `film1` | `CFHD_ENCODING_QUALITY_FILMSCAN1` |
| `high` | `CFHD_ENCODING_QUALITY_HIGH` |
| `medium` | `CFHD_ENCODING_QUALITY_MEDIUM` |
| `low` | `CFHD_ENCODING_QUALITY_LOW` |

An unadmitted option — the `+`/`film1.5` variants, a different case, a
non-string — is refused with `ValueError` before any encoder/decoder process
starts. `film3` remains the CLI default, so the merged control stays
reproducible. Five new tests cover the admitted set, the default, the
pre-process refusal and the option actually reaching both the encoder command
and the record, plus a real CLI invocation that refuses an unadmitted option;
two mutation controls are recorded below. No other tool, test, CMake, workflow
or corpus file changed.

## What actually ran

One pattern (the boundary-crossing ramp), one admitted quality option per
report, generations 1..50 feeding the immediately previous decoded raw frame
into the next encoder. That is **300 complete encode/decode steps** across the
six levels, plus **30 fresh-process first-generation decodes** (five per level)
that had to agree before the level counted.

Synthetic 128x64 planar YUV422p10le, TV range, BT.709, left chroma position,
`+yuv422p10le`, one requested thread, fresh single-frame encoder and decoder
processes at every step. Report files were published into one pre-existing
directory; none replaced an existing destination.

Actual settings and layout, unchanged from the merged receipt apart from the
quality option:

| Stage | Settings |
| --- | --- |
| Input | `rawvideo`, `yuv422p10le`, 128x64, 30 fps, `tv`, `bt709` matrix/primaries/trc, chroma `left` |
| Layout | planar Y / U / V, counts 8192 / 4096 / 4096 samples, little-endian 16-bit, 10-bit domain |
| Encoder | `cfhd`, `-quality <level>`, `+yuv422p10le`, `-threads 1`, AVI muxer, `-fs 1048576` |
| Decoder | `-threads 1`, `-frames:v 1`, `+yuv422p10le`, rawvideo, `-fs 32769` |

Each process ran with `-hide_banner -loglevel error -nostdin -n`, an 8-second
per-invocation timeout and captured stderr that had to stay empty.

## Results

Initial loss and additional loss are reported separately. Gen-1 is the first
generation's loss against the source; gen-50 is measured against the original
source and against gen 1.

| Level | Y PSNR vs source, gen 1 | Y PSNR vs source, gen 50 | Max abs diff gen 50 vs gen 1: Y / U / V | Initially lossless | Stable after gen 1 | Cycle / fixed point ≤ 50 | AVI bytes gen 1 → gen 50 |
| --- | ---: | ---: | --- | --- | --- | --- | --- |
| FILMSCAN3 | 59.324035 dB | 25.433501 dB | 137 / 126 / 106 | No | No | None observed | 12,306 → 14,610 |
| FILMSCAN2 | 60.302684 dB | 25.425339 dB | 102 / 113 / 101 | No | No | None observed | 12,162 → 14,454 |
| FILMSCAN1 | 56.400218 dB | 26.784657 dB | 88 / 82 / 69 | No | No | None observed | 11,450 → 11,850 |
| HIGH | 55.333983 dB | 26.880727 dB | 69 / 58 / 57 | No | No | None observed | 11,098 → 11,130 |
| MEDIUM | 50.806978 dB | 26.915841 dB | 67 / 58 / 54 | No | No | None observed | 10,754 → 10,762 |
| LOW | 45.757877 dB | 26.897217 dB | 62 / 63 / 70 | No | No | None observed | 10,414 → 10,414 |

Every level reports `initial_lossless = false`,
`no_extra_loss_in_measured_generations = false` and
`observed_final_stable_since_generation = null`; no row revisits an earlier
state, so no cycle and no later fixed point were observed inside 50
generations. All six levels therefore keep drifting in this domain.

What the numbers show, stated as measurements rather than as a property of
CFHD: first-generation loss is clearly separated from the later drift and
depends strongly on the level (about 45.8 to 60.3 dB), while the measured
gen-50 Y PSNR of all six levels lands in a narrow 25.4 to 26.9 dB band. The
gen-50-versus-gen-1 absolute difference generally falls as the level gets
lower, but not monotonically: LOW rises again in U/V (63 / 70) versus MEDIUM
(58 / 54). Those are observations on one synthetic ramp at one bitrate
family, not a ranking of the levels for real footage and not a threshold
decision.

Sanitized full-receipt identities (per-generation JSON retained outside Git):

| Level | Receipt SHA-256 | Bytes |
| --- | --- | ---: |
| FILMSCAN3 | `83f5cc0ef90bba8c978b8d48228e92b3197246345eaedb996c8b7ab25b7a32ba` | 169,868 |
| FILMSCAN2 | `fc556d1d9eee6ba6765112ca0dee2bf1e8401437a972d2c4b30c917a09fe6c1f` | 169,855 |
| FILMSCAN1 | `ffcb639a7122d5c450781299b6d6cf82957eeca52454f663ca5bbeb72e11b8a0` | 169,793 |
| HIGH | `c8c4562b22ddfedff1a0be773e89d9f0ec1aa547e35b7cde2279c3dfcd7a5a79` | 169,417 |
| MEDIUM | `f081585c7bd8bb337dddef23af91740438da46c4871d01027c804b146c436379` | 169,653 |
| LOW | `a31d712cd65dc8306173cc8114cd9879d0c79c447915d15523f41c5d6c8dfea9` | 169,350 |

All six reports share the same source frame
`8a489a79c02ce954bd8f8d60d3d1c9ad7854d4779fe78dd55b000dc8eb0f68b6`, which
is also the ramp source of the merged one-quality receipt.

Gen-1 and gen-50 output frame SHA-256:

| Level | Generation 1 | Generation 50 |
| --- | --- | --- |
| FILMSCAN3 | `c280f1dcf54e219898f2eb15cf7919cff6714721290e99a0a1c45f13be11bb61` | `39748e6410777d545922a20309e3c23263365b3362cd77e1c3fecf5c27781b43` |
| FILMSCAN2 | `05baa8d5e73a87f367c83d3433be44ad9694d0fd33240a98198d521c861e04a4` | `6f9c3d153e27cf2609ea296993013835dd1c86a90a7701c6cabfc75cf48b28a4` |
| FILMSCAN1 | `aa0928af9c688883d551f68e985b3dd06efd3515f2870f8f0f94628e6c9a4b08` | `3d0dd7f9339030fd9a68341ac3fab89df219ca95b4531e94bfa463af5a7b2865` |
| HIGH | `bb5e3d3d31be1ac7ae1e4d1fcdb2f576c7d40cc23b21a5a1ca99137e5c4ffabb` | `f90c805f6010847b3dfdd38154cd859b2f39d454ee087aac40fbad68bf6416aa` |
| MEDIUM | `a50c418f008f32b8e7e5f728689eb7a69b5872dcdd9db6e679f286cfaf7bdc46` | `89175309a6901fb7162b35c57e91da6d92d4cac943c42f807238461482a72243` |
| LOW | `a286ebc8e3b2c63367b427e048afa1b4492c63c4aba230f1495b0401b59e78fc` | `1dd70a4f38b71d17e1d3d14f82797c9df938bc21c6b03a6568dcbb771403d563` |

The FILMSCAN3 row is an executed cross-check: it reproduces the merged
one-quality Windows receipt exactly — Y PSNR 59.3240 dB at gen 1 and
25.4335 dB at gen 50, max absolute difference 137 / 126 / 106, identical
gen-1 and gen-50 frame digests — while the runner now derives the option from
its argument instead of a literal. That checks the refactor against prior
evidence on the same host; it is not a second, independent experiment.

## Repeatability of the whole run

The six reports here come from the final runner bytes above. An earlier
complete run of the same protocol used an intermediate runner revision; its six
documents are identical to these in every field except the recorded
`runner_sha256` — same source, same per-generation input/output digests, same
metrics, same byte sizes. That earlier run is a repeatability control only: its
report hashes are not reused, and this receipt cites only the final run.
Agreement between two runs on one host is determinism of this control, not
independent correctness.

## Native controls exercised on this host

- `tests/test_generation_control.py` **42/42 OK** in normal Python and
  **42/42 OK** under `-O`; zero skips. 37 tests pre-existed, 5 are new.
- Mutation A (admission guard removed, isolated copy): the unadmitted-option
  test fails 12/12, one per input; the CLI test still passes, because argparse
  rejects the same value independently of that guard, so the guard is what the
  API-level test proves. The restored copy is 42/42 green.
- Mutation B (`self.quality` replaced by the literal `film3` in the encoder
  command, isolated copy): the option-reaches-the-encoder test fails; the
  restored copy is 42/42 green.
- All six reports were published into an existing directory and none replaced
  a destination. Sanitized receipts contain no host path, user name or tool
  location.

## Repository gates on this head

- Fresh strict configure (`STANDALONE=ON`, `UPSTREAM=OFF`, CUDA/Metal/Vulkan
  OFF, tests ON, `REQUIRE_EXTERNAL_DECODE=ON`, benchmarks OFF) registers
  **179** tests.
- Complete serial `ctest -C Release --output-on-failure` (`-j1`): **179/179
  PASS, 0 failed, 0 skipped**, 1880.38 s; log SHA-256
  `c8c8c8795ce33f8a9b05320c81883265dc4b501d0ee6b9f21d951e118d9db31e`.
- Both generation-control tests are registered and passed inside that run
  (`test_generation_control`, `test_generation_control_optimized`).

## Limits

- FFmpeg encode/decode only. No HyperCine, GoPro SDK, VC-5 conformance,
  external-decoder pixel correctness or interoperability result.
- A quality name is not proof of fixed actual parameters:
  quant/prescale/adaptive state stays **NOT_MEASURED** at every level.
- One synthetic 128x64 ramp; no 1080p/4K imagery, no RGB(A)/Bayer or GPU
  backend, no persistent-session or adaptive-sequence mode. No second pattern
  at all six levels was measured here.
- One requested thread per process, fresh single-frame sessions. The 8-second
  FFmpeg timeout is per invocation, not an end-to-end deadline.
- No performance, throughput or memory claim; no golden or pixel oracle.
  Nothing here sets a quality acceptance threshold, and no threshold was
  chosen from these results.

## Reproduce

Bind a trusted local executable through the existing variables; the hash above
identifies this run, not every installation. Use new output paths.

```sh
python -B tests/test_generation_control.py
python -B -O tests/test_generation_control.py
for QUALITY in film3 film2 film1 high medium low; do
  python -B tools/measure_cfhd_generations.py \
    --ffmpeg "$HYPERCINE_FFMPEG" \
    --ffmpeg-sha256 "$HYPERCINE_FFMPEG_SHA256" \
    --case ramp --quality "$QUALITY" \
    --output "issue383-ramp-$QUALITY.json"
done
```
