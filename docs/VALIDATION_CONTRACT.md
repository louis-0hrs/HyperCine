# HyperCine validation contract

**Decision:** [#382](https://github.com/louis-0hrs/HyperCine/issues/382),
2026-11-13. **Dispatch:** [#62](https://github.com/louis-0hrs/HyperCine/issues/62).
This is an engineering acceptance policy and implementation roadmap, not a new
codec qualification or an executable CI migration. Historical evidence remains
valid only for its measured scope.

## Product goals and dialects

Build a standards-correct VC-5 encoder **and** decoder and preserve
bidirectional CineForm compatibility. Use pinned GoPro evidence for declared
legacy CFHD compatibility. HyperCine must read valid GoPro CFHD in its declared
supported domain and emit CFHD that correctly decodes in the corresponding GoPro
and independent decoder builds. Application, container and active-metadata
behavior need their own tests.

Prefer VC-5 choices that also interoperate wherever the standard permits and
measure that interoperability. Do not assume that every legal VC-5 feature is
implemented by an older GoPro decoder. If wire syntax cannot be shared, provide
explicit CFHD-compatible and standardized VC-5 modes, not an undocumented hybrid.
Share arithmetic and resources where semantics agree; do not fork the codec per
resolution or GPU. These are target constraints, not currently available modes.

Full VC-5 essence coverage is the objective. First implement and qualify
ST 2073-1/-3/-4; retain -5/-6/-7 as explicit unfinished requirements. Record
editions, enabled features and unmet coverage. ST 2073-10 MXF wrapping is a
separate container milestone. A limited milestone must not be marketed as full
VC-5 support. The [SMPTE suite listing](https://www.smpte.org/standards/st2073-landing-page)
and [integrated Phase A audit](research/vc5/PHASE_A_REFERENCE_AUDIT.md) are starting
points, not substitutes for current evidence.

## Six independent acceptance classes

| Class | Required evidence | Not a substitute |
| :--- | :--- | :--- |
| `VC5_BITSTREAM_CONFORMANCE` | Applicable normative syntax/semantics and RP 2073-2 procedure, exact edition/parts and qualified reference build | GoPro encoder hash equality or a header-only inspector |
| `VC5_DECODER_CONFORMANCE` | Complete applicable official-vector inventory, prescribed output format and exact decoded-reference file equality | PSNR, visual similarity, or matching a related decoder |
| `CFHD_INTEROPERABILITY` | GoPro -> HyperCine and HyperCine -> GoPro/independent decoders, exact format/settings/versions and correct output | Successful open, FourCC, or an SDK success code alone |
| `PIXEL_AND_GENERATION_QUALITY` | First-generation quality and additional drift, native pixel domain and reviewed limits | A fresh encode of the original at every checkpoint |
| `INTERNAL_DETERMINISM_AND_SAFETY` | Own CPU/GPU arithmetic contract, state/session independence, resource bounds, fault/sanitizer/negative controls | Reproducing an SDK bug or a CPU fallback in a GPU-required test |
| `GOPRO_ENCODER_PARITY` | Targeted normalized/raw packet and state comparisons with a qualified, pinned SDK run | Universal proof of standard correctness or correct decoded pixels |

Universal GoPro encoder-byte identity is not the product objective. It remains
valuable for existing regression contracts and differential diagnosis. No current
test is removed, renamed, skipped or weakened by this document. Normative decoder
exactness and internal determinism remain strict.

Keep exact same-packet pixel comparisons against independently qualified
expectations in the declared domain. Use the applicable normative outputs or
independently validated mathematical or reference evidence for pixel correctness.
FFmpeg serves as a smoke test or separately labeled compatibility candidate. Its
output alone cannot establish pixel correctness or conformance. Nondeterministic
reference output is `UNQUALIFIED`.

For the standards lane, [RP 2073-2:2022, sections 9.1-9.4](https://pub.smpte.org/latest/rp2073-2/rp2073-2-2022.pdf)
distinguishes bitstream, decoder and metadata checks. The bitstream procedure
requires the specified parts in the reference build and runtime and completed
decoding without reported warnings/errors. Decoder tests cover every applicable
reference stream and compare the prescribed image-file lengths and bytes exactly.
Track Part 7 metadata separately when claimed. Independent structural and safety
checks complement, rather than replace, that procedure.

## Evidence and verdict rules

Each row binds source commit/tree, build configuration and executable identities,
wire dialect, standard edition/parts, input/output hashes, actual pixel layout,
precision/range/chroma policy, encoder/decoder settings, backend, platform and
reference provenance. Record return code, warnings, completed work, counts and
cleaned-log SHA-256. Do not recycle historical tests onto changed source.

`PASS` requires all requirements of the declared row. `FAIL` records a demonstrated
violation. `BLOCKED` records an unavailable prerequisite; `UNQUALIFIED` records
insufficient or unreliable evidence. `SKIP` is an execution outcome, not success.
`NOT_APPLICABLE` needs a reason tied to the declared scope; missing full-roadmap
coverage cannot be hidden with that label. Keep counts and verdicts separate.

No decoder success code alone is enough. Unresolved normative/reference conflicts,
unstable reference output or unqualified local reference patches remain visible.
The Phase A PrescaleShift interpretation finding must not be resolved by selecting
whichever reading makes the existing samples pass. External reference source,
tables and media stay outside HyperCine unless rights permit their inclusion;
record permitted access, exact revision and shared implementation ancestry.

## Corpus policy

Preserve all old inputs, SDK packets, state traces, decoded captures and indexes
without deletion, relocation, renaming, overwriting or blanket regeneration.
Keep private data as loose files under the already authorized local binding of
`HYPERCINE_GOLDEN_DIR`; never publish its value. A separate ledger classifies each
artifact's permissible use: identity verified, repeatability measured,
independently qualified expectation, known-bad diagnostic, or unqualified.

Hash agreement proves identity, not semantic correctness. A demonstrated SDK
decoder race invalidates affected pixel-oracle uses, not automatically every
encoded packet. Majority-vote decoding and a one-worker setting are not universal
correctness proofs. Preserve bad captures for diagnostics without comparing
production pixels against them as ground truth.

Historical compiler recovery is withdrawn. #321 records the remaining historical
limitations; #381 owns live compatibility. A bounded new SDK build/export is
justified by a named missing test, not by a wish to relabel old goldens. Use
pristine sources, pinned current tools, isolated staging and new identities;
never rewrite old records or claim retrospective attestation.

## Multigeneration quality

Product generation quality under [#383](https://github.com/louis-0hrs/HyperCine/issues/383)
requires `x[n+1] = HyperCineDecode(HyperCineEncode(x[n]))` with pinned native mode,
format, precision and state. Execute every intervening generation. Start CPU-first
with synthetic fields, ramps, edges and seeded noise, then admitted real cases.
If a qualified HyperCine decoder is unavailable for the domain, report product
quality as `BLOCKED` and prioritize the native decoder. Historical FFmpeg-only
and HyperCine-encode/FFmpeg-decode reports remain diagnostic records. Do not run
new FFmpeg generation-loss campaigns or compensate for FFmpeg rounding in
HyperCine. Existing required regressions run in their declared scope.

Distinguish initial losslessness (`x[1] == x[0]`), no additional measured loss
(`x[n] == x[1]` for all tested n >= 2), later stabilization, and continuing drift
or cycles. Finite tests establish only their measured domain, not a mathematical
guarantee for all pictures. Bitstream-copy passthrough is a separate control.
GoPro's [WaveletDemo guidance](https://gopro.github.io/cineform-sdk/) motivates
small multigeneration loss; it is not a universal zero-loss standard requirement.

Run generations 1 through 50 with checkpoints 1, 2, 5, 10, 25 and 50. Record
intermediate hashes and compare active component samples to the original,
generation 1 and the predecessor: changed-sample count, maximum error, signed
bias, MSE/PSNR, clipping and alpha behavior. Preserve exact equality rather than
rounding a small error into 'lossless'. Predeclare and review thresholds, then
qualify on a separate held-out set.

First isolate native-domain arithmetic at fixed quantization/prescale/companding.
Then test adaptive quality and sequence state, and separately the RGB/YUV,
chroma-resampling, precision, metadata and color-management operations of a real
workflow. A BGRA8 loop is not proof of a native 10-/12-bit property. Reset sequence
state per whole generation according to the declared contract, not per frame
merely to improve results. Qualify decoder stability before interpreting drift.

Harness controls include identity, an idempotent quantizer, deliberately drifting
and cycling transforms, wrong channels/range, missing or unstable decoders, and
the accidental reuse of `x[0]`. Test the actual chained inputs, not just the final
score. Confine any external attribution to a reproducible HyperCine acceptance
blocker under [AGENTS.md §1](../AGENTS.md#1-upstream-immutability-absolute-rule).
Preserve the independent same-packet pixel and interoperability tests above.

The remaining examples in this section document historical FFmpeg-based controls
and existing regression commands. They do not direct new quality measurements.

### Read TV-range excursions separately from PSNR

The [bounded FFmpeg control](validation/ISSUE383_FFMPEG_GENERATION_CONTROL.md)
reports `cases.<pattern>.rows[].component_extrema` separately for Y, U and V.
`below_tv_min` and `above_tv_max` count samples strictly outside the declared
10-bit TV interval: 64–940 for Y and 64–960 for U/V, inclusive. `at_zero` and
`at_1023` count the storage rails, not the TV limits. The counters neither clamp
samples nor prove that clipping occurred. PSNR uses a peak of 1023 and cannot
indicate which side of a range limit the samples landed on. If an older report
lacks these fields, treat them as unmeasured, not zero.

### Read 12-bit GBR(A) separately from the YUV path

The bounded FFmpeg control accepts `--pixel-format` with the unchanged default
`yuv422p10le` and the native 12-bit `gbrp12le` / `gbrap12le` layouts. Those two
are admitted only by their exact names; `gbrp`, `gbrap`, 8-bit or other
spellings are refused before any encoder or decoder process starts.

For `gbrp12le` the report names its three components in stored order as
`G`, `B`, `R`; `gbrap12le` adds `A` as a fourth component. They are never
reported as `Y`, `U`, `V`. Alpha is measured as its own component at every
generation and quality level; no claim is made that alpha is lossless. The
12-bit sample domain is `0..4095`, enforced on the source and on every decoded
frame, and PSNR uses a peak of 4095. `component_extrema` for a GBR(A) report
contains `min`, `max`, `at_zero` and `at_4095`; TV-range counters such as
`below_tv_min` and `above_tv_max` are YUV-only and are absent from an RGB
report.

No color flags are passed for a GBR(A) frame. The control records the actual
metadata state reported by `ffprobe` for the measured AVIs (`color_range`,
`color_space`, `color_primaries`, `color_transfer` as `unknown`;
`chroma_location` as `unspecified`) rather than claiming requested flags.
Scratch plans, scratch budgets, frame byte sizes and `-fs` bounds use the
format-specific plane counts: 49,152 bytes per `gbrp12le` frame and 65,536
bytes per `gbrap12le` frame.

### Read 12-bit GBR(A) checker and edges separately from the other patterns

For `gbrp12le` and `gbrap12le`, the `checker` and `edges` patterns are
admitted with the same full 12-bit `0..4095` domain. `checker` sets every
sample of every plane — `G`, `B`, `R` and, for `gbrap12le`, the separate `A` —
to `0` or `4095` on an even `(x + y)` grid. `edges` is a half-width step at
`x == width / 2`: the low half holds `0` except one isolated `4095` sample at
`(width / 2 - 3, 5)`, and the high half holds `4095` except one isolated `0`
sample at `(width / 2 + 3, 11)`. For `gbrap12le` the fourth plane carries
the same pattern; it is not a flat `2048` component. A `4095` sample is the
storage rail, not a TV-range limit: `below_tv_min` and `above_tv_max` remain
absent from every GBR(A) report. `gbrp`, `gbrap` and other 8-bit aliases still
admit neither pattern.

The `gbrp12le` `checker` and `edges` patterns are measured across all six
quality options as a 12-report matrix (2 patterns x 6 levels). The
`gbrap12le` `checker` and `edges` patterns are measured across all six
quality options as a separate 12-report matrix (2 patterns x 6 levels), with
the fourth `A` plane reported as its own component in every row. Those
reports are measurements, not a quality threshold, pass/fail bound or claim
that alpha is lossless.

This remains an FFmpeg-only control; the measured host and pinned FFmpeg build
are recorded in each receipt. No Bayer format is listed by the
pinned `cfhd` encoder and none is admitted; GPU/CUDA/Metal/Vulkan, 1080p/4K,
private corpus, HyperCine/GoPro results and normative VC-5
qualification stay out of scope and unmeasured.

### Read decoder repeatability separately from PSNR

The bounded FFmpeg control records
`cases.<pattern>.fresh_process_decoder_repeat_sha256` (the primary decode plus
four fresh-process decodes of the same immutable encoded packet) and
`cases.<pattern>.same_process_decoder_repeat_sha256` (two decoder
instances in one FFmpeg process). Both checks use generation 1 only.
The root `worker_configuration` gives totals for the run. Each row reports
the extra work in that generation, with both counts zero after generation 1.
Thread counts record requested settings. The runner compares decoded bytes
before recording hashes. A mismatch disqualifies the control.

The earlier draft called the second list
`persistent_session_decoder_repeat_sha256`. That name also referred to two
separate instances. Reusing an SDK decoder handle remains untested
(`sdk_session_reuse` is `NOT_RUN`). Treat absent evidence as unmeasured.
Repeat agreement alone cannot establish pixel correctness.

The historical FFmpeg-only reproduction command binds `HYPERCINE_FFMPEG`
to a trusted local executable and `HYPERCINE_FFMPEG_SHA256` to its independently
verified digest. It used the checkout root and scratch space outside the checkout:

```sh
(
  set -eu
  scratch=$(mktemp -d)
  for quality in film1 film2; do
    python3 -B tools/measure_cfhd_generations.py \
      --ffmpeg "$HYPERCINE_FFMPEG" --ffmpeg-sha256 "$HYPERCINE_FFMPEG_SHA256" \
      --case checker --quality "$quality" --output "$scratch/$quality.json"
  done
  python3 -B - "$scratch" <<'PY'
import json
from pathlib import Path
import sys

for quality in ("film1", "film2"):
    report = json.loads((Path(sys.argv[1]) / (quality + ".json")).read_bytes())
    first = report["cases"]["checker"]["rows"][0]
    print(quality, "generation 1 luma PSNR:", first["versus_original"]["Y"]["psnr_db"])
    for component in ("Y", "U", "V"):
        fields = first["component_extrema"][component]
        print(component, {key: fields[key] for key in (
            "below_tv_min", "above_tv_max", "at_zero", "at_1023",
        )})
PY
)
```

Each invocation runs all 50 generations; the example prints only the first
row. In the [#501 control](https://github.com/louis-0hrs/HyperCine/pull/501),
both first-generation luma PSNR values rounded to 50.6551 dB and neither had
luma rail hits, but `film1` had 4,096 luma samples below 64 and 4,096 above
940, while `film2` had none. Treat those counts as build- and case-specific,
not universal presets or acceptance thresholds. This measures a synthetic
FFmpeg chain, not HyperCine quality, GoPro interoperability or VC-5 conformance.

### Read the HyperCine-encoder / FFmpeg-decoder control separately

`tools/measure_hypercine_generations.py` drives the standalone HyperCine CPU
encoder (`--input-yuv422p10le`) and a pinned FFmpeg decoder for one 128x64
native yuv422p10le chain. It is **not** a HyperCine-to-HyperCine, GoPro or
VC-5 qualification: the decoder remains FFmpeg. Each generation is a fresh
single-frame encoder and decoder process. The report records the actual
`quant` and `scale` arrays and rate `state` read from the encoder trace for
every generation, plus packet and AVI hashes. Multi-frame adaptive sequence
state, a HyperCine production decoder and coefficient-domain instrumentation
remain `NOT_RUN` or `NOT_MEASURED` unless a report explicitly records them.

Both executables are bound by SHA-256; a wrong digest, missing or oversized
encoder output, malformed trace, missing or extra output file, unstable
decoder repeat or scratch escape refuses before a result is published. The
bounded control's receipt is
[ISSUE383_HYPERCINE_GENERATION_CONTROL_20261226.md](validation/ISSUE383_HYPERCINE_GENERATION_CONTROL_20261226.md).
The historical reproduction command used the checkout root, a trusted local
FFmpeg, the built standalone encoder, and scratch space outside the checkout:

```sh
python3 -B tools/measure_hypercine_generations.py \
  --hypercine-encoder "$HYPERCINE_ENCODER" \
  --hypercine-encoder-sha256 "$HYPERCINE_ENCODER_SHA256" \
  --ffmpeg "$HYPERCINE_FFMPEG" --ffmpeg-sha256 "$HYPERCINE_FFMPEG_SHA256" \
  --case ramp --quality film3 --output "$HYPERCINE_REPORT_OUTPUT"
```

This receipt records a mixed-path control in the declared pixel domain. It
establishes neither a product-quality threshold nor a GoPro interoperability
or normative VC-5 conformance verdict.

## Run the synthetic VC-5 evidence check

The [partial inspector and synthetic packet guide](validation/VC5_INSPECTOR_303.md)
shows how to save the generated packet and its ledger. To check the whole
synthetic path without an SDK, corpus or configured CMake build, run these
existing tests from the Git checkout root (Git and Python 3 required):

```sh
check_synthetic_vc5() {
  python3 -B "$@" tests/test_vc5_synthetic_ledger.py -v \
    SyntheticLedgerTests.test_cli_ledger_packet_and_field_expectations \
    SyntheticLedgerTests.test_real_inspector_source_and_packet_identity
}
check_synthetic_vc5 && check_synthetic_vc5 -O
```

The generator emits a packet and a ledger of expected fields and hashes. The
ledger is not an inspector context: the tests construct a separate context with
no reference decoder run and invoke the real inspector CLI. They compare the
packet hash and source identifiers across the ledger and the report, and require
`syntax.status = PASS` but top-level `BLOCKED` (inspector exit 2). The test
command succeeds precisely because it observes that blocked verdict. This checks
synthetic structure and evidence consistency, not normative VC-5 conformance,
CFHD interoperability or decoded-pixel equality. It does not replace full CTest.

The [partial artifact-scan guide](validation/VC5_INSPECTOR_303.md#artifact-scan)
describes a bounded deterministic directory scan that reuses the inspector's
evidence. It is partial and non-oracle: it does not decode, does not validate
legacy CFHD payload structure, does not compare pixels and does not run a
qualified reference decoder. A scan result is not a conformance PASS and does
not replace the synthetic check, a decoder or full CTest.

### Save the inspector report for review

The tests discard their temporary files. To keep the packet, ledger, context and
report for inspection, run this POSIX shell example from the checkout root with
`TMPDIR` unset or pointing outside the checkout. It reuses the ledger test's
synthetic context factory rather than hand-copying the inspector schema.

```sh
scratch=$(mktemp -d) && python3 -B - "$scratch" <<'PY'
import json
from pathlib import Path
import runpy
import subprocess
import sys

scratch = Path(sys.argv[1])
generator = [sys.executable, "-B", "tools/vc5_synthetic_packet.py"]
packet, ledger_file, context_file, report_file = (
    scratch / name for name in ("packet.bin", "ledger.json", "context.json", "report.json")
)
for path, args in ((packet, ["--packet"]), (ledger_file, [])):
    with path.open("xb") as output:
        subprocess.run(generator + args, stdout=output, check=True, timeout=15)
ledger = json.loads(ledger_file.read_bytes())
context_for = runpy.run_path("tests/test_vc5_synthetic_ledger.py")["context_for"]
context_file.write_text(json.dumps(context_for(ledger)), encoding="utf-8")
result = subprocess.run(
    [sys.executable, "-B", "tools/vc5_inspect.py", "--input", str(packet),
     "--context", str(context_file)], capture_output=True, timeout=10,
)
report = json.loads(result.stdout)
packet_identity = {key: ledger["packet"][key] for key in ("bytes", "sha256")}
if (result.returncode != 2 or report.get("verdict") != "BLOCKED"
        or report["syntax"]["status"] != "PASS" or report["input"] != packet_identity):
    raise SystemExit("Unexpected synthetic inspector result")
report_file.write_bytes(result.stdout)
print("Saved report:", report_file)
PY
```

The example exits successfully only after checking the inspector's expected exit
2, the structured verdict and the reported packet identity. `context.json` is
synthetic and records no decoder run. Keep these exploratory files in scratch;
they are not conformance evidence or a substitute for the tests above.

### Interpret the inspector exit and JSON together

For inspection (`--input` and `--context`), exit 2 has two forms. A report
with `schema: "hypercine.vc5-evidence/1"` and `verdict: "BLOCKED"` contains
inspection evidence. For the recipe above, `syntax.status` is `PASS`; the
`checks` rows say which prerequisites are missing. A refusal such as an
unreadable context also exits 2, but returns only
`{"error":"INSPECTION_REFUSED","verdict":"BLOCKED"}`. It produced no evidence
report, and callers must not try to read `syntax`, `input` or `checks` from it.

| Exit | Interpretation for an inspection caller |
| :--- | :--- |
| 1 | A report with `verdict: "FAIL"`; read `reason` and `checks` for the demonstrated failure. |
| 2 | A `BLOCKED` report or a refusal without a report; distinguish them by the JSON form above. |
| 3 | A report with `verdict: "UNQUALIFIED"` or `"NOT_APPLICABLE"`; preserve the distinction. Legacy framing under `identify` is not a VC-5 failure or a CFHD validation. |

Keep a finite process deadline and treat a timeout, missing JSON or an
unexpected exit/JSON combination as an execution error, not an acceptance
verdict. `--help` exits 0 with help text, not an evidence report. No exit or
report from this partial inspector establishes conformance.

## Migration and executable milestones

| Owner / task | Next concrete result |
| :--- | :--- |
| Standards / [#303](https://github.com/louis-0hrs/HyperCine/issues/303) | Bounded independently authored dialect/header inspector and evidence schema, with positive, malformed-input and false-PASS controls; partial validator only |
| Compatibility / [#381](https://github.com/louis-0hrs/HyperCine/issues/381) | Bidirectional matched-format runner and use-qualified inventory of existing references |
| Architecture / [#259](https://github.com/louis-0hrs/HyperCine/issues/259) | Design-level dialect/part/interoperability capability distinctions without an unreviewed ABI rewrite |
| Quality / [#383](https://github.com/louis-0hrs/HyperCine/issues/383) | Small actual generation loop with verified measurement controls and explicit unavailable paths |
| Native profiles / [#46](https://github.com/louis-0hrs/HyperCine/issues/46) | Shared quality/state and real CPU/CUDA/Metal qualification; no duplicate profile mathematics |

A test-migration PR must inventory the old tests, identify each changed assertion,
show its replacement coverage and negative controls, and preserve all remaining
safety/native/privacy gates. Explain every reduction; no blanket parity deletion
or skip-as-pass. Existing narrow fixes #379/#380 and P7 #360 continue separately.

No scheduled CI churn, new bulk corpus or hardware sweep is required by this
policy. Start small local tests and use native devices only for the relevant
claims. Public reports contain safe relative IDs, versions, hashes and results;
no private corpus, original protected media, credentials or infrastructure details.
`upstream/` remains frozen. Merges, releases, tool permissions and CI budget gates
are unchanged. Issues and documentation do not start local agents by themselves.
