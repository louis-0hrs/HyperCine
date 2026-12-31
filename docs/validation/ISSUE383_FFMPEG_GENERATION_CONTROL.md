# Issue 383: bounded FFmpeg CFHD multigeneration control

**CONTROL ONLY**, not HyperCine, GoPro SDK or normative VC-5 qualification.
The experiment and test receipts below are historical (2026-11-13); the
reproduction and resource notes describe the maintained runner.

## Actual experiment

FFmpeg `7.1.5-0+deb13u1`, Linux x86-64, same FFmpeg executable for encode/decode.
Executable SHA-256:
`e8a8d46f5225f3062cec7c07fb145d58ae73c603cb740dcd5bad34bfb54e455a`.
Runner SHA-256:
`43a0d82a7454f5cfdb67c40393bbd2f1b4de3017400bb4535a18a85fd49e7b12`.
Unit test SHA-256:
`e5c2e587900e5150334a0e2cc27f378c3046c0497ceecc23f9b2e90001ac70c2`.

Four synthetic 128x64 planar YUV422p10le inputs: flat, boundary-crossing ramp,
checkerboard and seeded noise (`0x1337BEEF`). Input and output descriptors are
both TV range / BT.709 / left chroma position. No RGB conversion or chroma
resampling is requested; `+yuv422p10le` disables automatic format conversion.
This does not instrument internal codec arithmetic or prove the absence of all
internal rounding. FFmpeg quality option `film3`, one requested thread, new
single-frame encoder and decoder processes for every step. A preset name is not
proof of fixed actual quantization; quant/prescale/state remain **NOT_MEASURED**.

Every case executed all generations 1..50, genuinely feeding the immediately
previous decoded raw frame into the next encoder. **200 complete encode/decode
steps.** Every output and next input hash was checked for chain continuity.
Five fresh-process decodes of each identical first-generation AVI agreed
(20/20 decoded outputs). Persistent-session, cross-host and independent pixel
correctness were NOT tested. One requested thread is not a general oracle fix.

## Results

PSNR uses peak 1023, not TV-range width. Max error is in native 10-bit sample
units. AVI hashes/byte lengths in the full receipts are container identities,
not isolated elementary-packet hashes. No volatile fields were normalized.

| Pattern | Y PSNR vs original, gen 1 | Y PSNR vs original, gen 50 | Max absolute difference gen 50 vs gen 1: Y / U / V | Stable after gen 1? |
| --- | ---: | ---: | --- | --- |
| Flat | Infinity | Infinity | 0 / 0 / 0 | Yes, all measured generations; initially lossless too |
| Ramp | 59.3240 dB | 25.4335 dB | 137 / 126 / 106 | No |
| Checkerboard | 48.6594 dB | 26.3241 dB | 49 / 0 / 0 | No |
| Noise | 51.9100 dB | 24.8851 dB | 109 / 163 / 99 | No |

These results falsify zero additional loss for these particular **FFmpeg**
pipelines. They do not falsify a normative requirement, diagnose a GoPro defect,
measure HyperCine quality, or establish the source of drift. The same preset
name across generations does not isolate adaptive behavior, quantization,
companding, prescale, clipping or transform rounding. Next investigate those
separately, and compare actual GoPro/HyperCine paths at matched domains and
first-generation quality/bitrate. Do not copy FFmpeg pixels as new golden truth.

## Measurement controls actually run

Eight unit tests passed both normally and with Python `-O`: identity, lossy
idempotent quantizer, chained drift, cycle-not-fixed-point, signed error metrics,
invalid output length/range, channel swap and insufficient-generation/bounds.
Three independent mutations were detected: reusing the original input instead
of the predecessor, fabricating finite perfect PSNR, and checking only final
rather than all intermediate equality. Original source bytes restored and
SHA-256 verified before retaining the real receipts.

Normal test log SHA-256:
`60f683c7fc7c5db6fcacd6f5bcb6b014b903e14be96b9f5cd4f24a97c0e3f810`.
Optimized test log:
`d15a578fa45dcb3c9fe60de730a4aa8b28bb304a4b9f86165a2bdd2a91104a17`.
Mutation log hashes, in the order above:
`d952f619c9001fccddb3b99e0734deb86347e928920ed370bb8f3820d8de600d`,
`530df7ecbc957d3d9c4d8b942ca5ebe04fa730050a31d04301def3afadfdf79a`,
`63d26f67995e7cf6d1d2a4ce1dcc46fea25ecbb268e453b907bc06a6c36282bf`.

Full per-generation JSON receipt SHA-256 (retained outside the Git tree):
- flat: `a5d353a099fb7bb111472e63edeb2a86ce5796007ef710f4e96a7fd456921f48`
- ramp: `911baa4b349b13c805238c6606c50e14757db427f4cc248f7ef931850d86f332`
- checker: `59f9aa2763c4b5ec315091446431defc35d9dc6eb42f9af5fc9575b7dc7c37d9`
- noise: `dc312696a6b0d28bef90c977dce6ec6ae0540d98333b67e1303cebffbbafb1be`

## Reproduce

Run from the repository root with a trusted local FFmpeg. Bind the path and its
independently verified executable digest locally; the recorded digest above
identifies this experiment, not every installation. Use a new output path.

```sh
python -B -m unittest discover -s tests -p test_generation_control.py -v
python -O -B -m unittest discover -s tests -p test_generation_control.py -v
python -B tools/measure_cfhd_generations.py \
  --ffmpeg "$HYPERCINE_FFMPEG" \
  --ffmpeg-sha256 "$HYPERCINE_FFMPEG_SHA256" \
  --case ramp --output issue383-ramp-new.json
```

Repeat the last invocation separately with `flat`, `checker` and `noise`, each
with a new output filename in an existing, trusted directory. Use a
**trusted local executable** and writable locations with adequate free space
for both scratch and report staging. The runner has no core codec dependency
and is not a sandbox for arbitrary binaries or process trees. The 8-second
FFmpeg timeout is per invocation, not an end-to-end deadline.

## Resource limits and report staging

Each CLI invocation runs one 128x64 case for 50 generations. Each successful
raw frame is `128 × 64 × 4 = 32,768` bytes (16-bit storage for each active
YUV 4:2:2 sample). A completed case has 50 raw inputs, 50 decoded outputs,
4 additional first-generation repeat files, and 50 AVI files. At the end of a
successful chain their combined logical lengths are at most
`104 × 32,768 + 50 × 1,048,576 = 55,836,672 bytes (53.25 MiB)`.

That accounting is enforced as an admission plan rather than only described.
For each bounded output read, the plan conservatively reserves one extra byte
to detect an oversized output. The plan is
`50 × (2 × 32,768 + 2 + 1,048,576) + 4 × (32,768 + 1) = 55,836,776 bytes`,
i.e. the logical figure plus 104 bytes of conservative headroom. That 104 is
planned accounting headroom for the bounded *read* sentinel; it is **not** a
byte a child can legitimately add to an accepted output. The individual size
checks still refuse even one byte over the respective accepted limit, and
FFmpeg's `-fs` is not a hard write limit.

Before the scratch directory is used, `require_scratch_space` refuses to start
the control when the volume reports less free space than the plan. Before each
generation the ledger refuses the generation when the observed peak plus that
generation's plan would exceed the budget, so no input file is created and no
child starts. After **every** successful child — the encoder, the initial
decoder and each repeat decoder — the scratch directory is walked and the chain
aborts as soon as the observed bytes exceed the budget, so no further child
starts. Each case report records `scratch_budget_bytes` and
`scratch_peak_bytes`, where the peak is the observed logical bytes at a
checkpoint, not a continuous sampled peak.

The walk accepts only plain regular files. A subdirectory, symlink, junction or
other special entry is a refusal and is never followed or measured
recursively, because this fixed experiment creates only flat regular files.

These checks are still **not** a filesystem quota and not a minimum free-space
recommendation. FFmpeg's `-fs` can overshoot, and the bounded read and size
check happen only after the external write, so a single child can write more
than its plan before the next accounting step observes it; the guarantee is
that the chain does not continue and no further child starts. Allocated-block
overhead, directory metadata, failed or in-progress writes and the separately
located report stay outside the plan. The AVI read requests at most 1 MiB plus
one byte; the raw output read requests at most one frame plus one byte.
Successful raw output must have exactly the expected size.

The 64 MiB retained-history preflight budgets raw frame payloads, not total
Python allocations or process RSS. For the fixed case, the 51 input and
generation snapshots account for at most `51 × 32,768 = 1,671,168` payload bytes.
This does not cover temporary unpacking and metric buffers, diagnostics,
serialized report data or FFmpeg memory.

The per-case scratch directory is removed on normal completion and ordinary
exception unwinding. The report is serialized after that scratch directory is
closed, then staged in a private `.p6-report-*` directory beside the requested
output. Publication does not replace an existing report. The staging directory
is intentionally retained, including after a failure once staging has begun.
On successful POSIX publication the staged file and final report are hard links
to the same bytes; on Windows the staged file is renamed to the final name.
Allow separately for the report and retained staging entries across runs. Do
not assume that a missing final report means there are no staging leftovers.

## Failed attempts and limits

The first real invocation omitted explicit INPUT color descriptors while
prohibiting implicit conversion. FFmpeg correctly refused filter negotiation;
no result from that attempt is counted. Matching native input/output descriptors
fixed the setup without enabling automatic conversion. A combined four-case
invocation exceeded the execution environment's total call timeout; no partial
result was claimed. The retained results are four separate completed runs.

This runner does not yet measure actual quant/prescale tables, persistent sequence
state, isolated elementary packet bytes, alpha/Bayer/RGB modes, GPU behavior,
application interoperability, linked-library hashes, peak memory or timing.
Fresh-process repeatability is not an independent pixel oracle. No full
repository CTest/build or hardware suite was run: local GitHub DNS prevented a
complete checkout; this standalone source and its tests were executed locally.
These historical results do not describe the maintained runner's current test
inventory or qualify a wider geometry.
