<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Six profiles on the SDK-free writer (#46)

Status: **SIX_PROFILE_PACKET_PARITY_1080P** / **4K_PACKET_PARITY_1F** /
**8K_GEOMETRY_BLOCKED** / **120F_FS2_FS3_PASS**.

This closes the seam left by #315. That change routed the writer's tables
through the shared SDK-free calculator but admitted only FilmScan3, refusing
the other five with an explicit reason. The reason was honest at the time: no
one had shown what would come out. It has now been measured, and the answer is
that the bytes were already correct except for one header field.

## What was measured, not assumed

The figures in this section come from the pinned Windows corpus, hashed against its own
`TRANSFER_SHA256.tsv` (1760 entries, 5,970,674,259 bytes, SHA-256
`2343a5ef…8205`) before any packet was read.

1. **The calculator is right for all six profiles.** For each frame the
   packet's own quant tags (53) and scale tags (54) were extracted and compared
   against `CalculateQualityState`. All six profiles agree on the comparable
   high-pass slots of every frame at 1080p (96 frames), 4K frame 0 and 8K frame 0
   (12 more): **108 packets, zero mismatches**. The manifest tables agree independently, so this is a
   three-way statement (packet, manifest, calculator), not a self-check.
2. **The packet skeleton is profile-invariant.** All six profiles emit an
   identical sequence of tag ids — 463 tags at 1080p — and identical
   `scale`/level-scale values. What differs is the sample size (tag 1), the
   profile id (tag -80) and the tag-53 quant entries.
3. **The writer, once the header field follows the session, is byte-exact.**
   With tag -80 written from the session profile instead of a hard-coded 6,
   the SDK-free writer reproduces the original Windows packets
   **byte-for-byte after variable-metadata normalization only**:
   - 1080p, 16 frames × 6 profiles: 96/96 identical
   - 4K frame 0 × 6 profiles: 6/6 identical
   - `sequence-120f`, 120 frames × filmscan2/filmscan3: 240/240 identical
   Before the fix, exactly **one byte per frame** differed — offset 87, tag
   -80 — in all five previously refused profiles and in none of FilmScan3.

That last point is the whole finding. The writer was never writing the wrong
picture; it was writing the right picture under the wrong label.

## The change

- `src/core/filmscan3_encoder.cpp`: tag -80 carries the session quality enum
  (`1..6`), not a constant. The frozen FilmScan3 rate cross-check now applies to
  FilmScan3 only — comparing another profile against a formula that was never
  its law would fail on correct input.
- `src/core/quality_profile_bridge.cpp`: `IsQualifiedSessionProfile` accepts all
  six regular profiles. `RequireTablesMatchFrozen` stays as the FilmScan3 oracle
  and is invoked for FilmScan3 only; the other five are gated on real packets
  instead.
- `tools/hypercine_encode_filmscan3.cpp`: explicit `--quality PROFILE`.
- `tests/test_profile_enter_contract.cpp`: the five refusals are gone; the suite
  now proves six accepted profiles produce six **distinct** quant tables from
  identical input, and that tag -80 follows the session.
- `tools/p6_writer_parity.py` + `tools/p6_profile_measure.py`: the measurement
  harness. Registered as `p6_six_profile_packets` when
  `HYPERCINE_QUALITY_ORACLE_ROOT` is set; a missing corpus registers nothing
  rather than passing. The gate verifies every input and every SDK packet
  against the manifest's pinned length and SHA-256 *and* against the corpus
  transfer index before use, re-copies a cached work input whose hash no longer
  matches instead of trusting its size, discards stale output directories, and
  requires the encoder trace to describe exactly the requested frames in order
  rather than zipping short.
- `tests/test_p6_gate_negative.py`: negative controls for that gate, registered
  as `p6_gate_negative_controls`. It builds a same-length tampered SDK packet, a
  truncated trace, a reordered trace and a poisoned work cache, and requires the
  gate to reject or heal each one. Without these, a gate that always exits 0
  would look identical to a passing one — which is exactly what the first
  revision of `p6_writer_parity.py` did.
- `docs/MACOS_PROFILE_ENTRY_46.md` is superseded on the refusal paragraph by
  this file.

Note that the low-pass band carries no tag 53/54: it declares its quantization
implicitly (tag 34 = 1) and its scale through tag 45. The comparator therefore
checks the 27 high-pass slots positionally and states the low-pass separately,
instead of silently aligning mismatched indices.

## Guard liveness

`profile_enter_contract` was mutation-checked: reverting tag -80 to the constant
`6` makes it fail with *"header quality stamp did not follow the session
profile"*. A guard that cannot fail is not evidence.

## Scope of the original packet corpus

The SDK rows below refer to the original 1,760-file transfer. The
[later archives](validation/metal-logs/2026-12-28-encoder.md#original-packet-comparisons)
add 120-frame sequences for the other four profiles and a separate
seven-frame SDK state capture for Low, Medium and High.

| Claim | State |
| --- | --- |
| Six profiles byte-exact at 1080p vs original SDK | **PASS** (96/96) |
| 4K byte-exact, frame 0, six profiles | **PASS** (6/6) |
| 8K byte-exact | **NOT RUN — geometry budget rejects 8K** |
| 120-frame sequences, filmscan2/3 | **PASS** (240/240) |
| 120-frame sequences, low/medium/high/filmscan1 | **NOT AVAILABLE** in corpus |
| Overbitrate hysteresis, forced trajectory | **PASS** (`profile_enter_contract` 5c) |
| Overbitrate hysteresis, real packets | **NOT EXERCISED** by this corpus |
| Metal per-profile | **Measured against scalar** at 1080p and 4K. Only FilmScan3 is admitted by the Metal session. |
| macOS native execution | See the Apple silicon matrix below. The original SDK reference run above was on Linux x64. |
| Decode / PSNR / visual quality | **NOT CLAIMED** |

The 8K blocker is separate and named: `ValidateFilmScan3Geometry` caps the
pixel budget at 8,294,400 px, which is exactly 4K. Raising it is a memory and
allocation decision, not a quality-profile one, and is not part of this change.

## Native Metal profile comparison, 2026-12-28

On an Apple M2 Pro, the standalone Release test
`encoder_metal_profile_matrix` compared gradient and deterministic noise
sequences for Low, Medium, High and FilmScan 1, 2 and 3. Each sequence used
20 distinct inputs with 64 bytes of row padding. The CPU and Metal writers
agreed on complete packets, tag −80, all 36 quantizers and scales, 30
coefficient hashes and all four state fields.

| Geometry | Ordered frames | Wavelet dispatches | Distinct initial quantizer tables |
|---|---:|---:|---:|
| 1920×1080 | 240/240 | 6,480 | 6 |
| 3840×2160 | 240/240 | 6,480 | 6 |

Each ordered frame requires one color dispatch, 27 wavelet dispatches, one
command buffer and one wait. The totals exclude failure injection, reset,
hash-disabled replays, decay frames and the 96 small-geometry controls.

The [frozen limiter guard](../upstream/Codec/quantize.c#L3004-L3013)
disables the Low/Medium/High bitrate counter above 1920×1080. The test
therefore checks zero independently for **every** 4K frame. In the 1080p
noise sequences all three profiles reached 9 at frame 8 and 16 at frame
17, then decayed to zero on flat frames. The test requires values above 1
at both named frames and checks decay and exit on each profile.

```sh
ctest --test-dir build -C Release --no-tests=error -V -R '^encoder_metal_profile_matrix$'
```

The measurement uses an internal frontend for comparison. The five
non-FilmScan3 profiles still require a typed production refusal on Metal.
This test has no SDK comparison and grants no additional product admission.

## The rate-control hysteresis, and a correction

Low/Medium/High each choose between their own table and the midpoint table
between them and the profile below. Which one applies depends on a session
token: when the previous frame used the overrate table and the bitrate stayed
between 80 % and 100 % of the ceiling, the choice is *held*, not re-decided.
Passing a constant `previous_overbitrate = 0` makes that hold unreachable, so a
session that entered the overrate table would drop straight back out as soon as
the bitrate fell under the ceiling.

That token is now session state (`FilmScan3State::fs_overbitrate`), fed through
`ProfileTableRequest`, returned in `ProfileTables`, committed with the rest of
the rate state and cleared by `Reset()`.

It is worth being precise about what is and is not proven. This corpus **never
enters the 80–100 % hold band** — every overrate frame in the pinned packets is
above the ceiling, so the corpus alone cannot distinguish the two behaviours.
An earlier revision of this document described that as a gap while claiming the
six profiles were done; that was too weak a statement, and the measured rows
above did not support a claim either way.

What closes it is a forced trajectory in `profile_enter_contract` (5c):
enter → hold → leave, driven through the same seam the encoder calls, compared
against a control that passes 0. At `hold`, the shared table differs between the
two runs for medium and high; for low the midpoint table coincides with the
profile's own table, so the token is observable in the state but not in the
bytes, and the test asserts exactly that rather than pretending a difference
exists. Reverting the feed to `0` fails the suite with *"hysteresis did not hold
inside the 80..100% band"*.

The original corpus alone cannot establish packet parity inside the hold
band. The separate group C capture and native test below cover different
parts of that question.

## Native Metal hold and retry

`encoder_metal_profile_matrix` also drives seven HD frames for each
of Low, Medium and High with no private input. The CPU and Metal encoders
share the table calculator. A mistake there can give equal packets on
both paths. The test therefore checks the expected counter, selected
quantizers and transition rates independently of packet equality.

At 1920×1080 with 64 bytes of row padding, frames 0 and 1 use the matrix
noise pattern. Frames 2–4 keep only the first few noisy rows shown below.
Frames 5 and 6 keep 20. The rest of the active image is uniform gray.
Each frame has a different seed. At 30 fps the **previous** completed
packet determines the rate used on the current frame.

| Profile | Ceiling (Mbit/s) | Noisy rows on frames 2–4 | Luma quantizer, base → held | Diagonal chroma, base → held |
|---|---:|---:|---:|---:|
| Low | 110 | 112 | 128 → 128 | 192 → 192 |
| Medium | 130 | 128 | 64 → 96 | 128 → 160 |
| High | 150 | 120 | 32 → 48 | 64 → 96 |

Indices start at zero. The first two packets must each exceed 120% of
the ceiling. Packets 2–4 must each fall strictly between 85% and 95%,
away from the decision thresholds. Packet 5 must fall below 80%.
The expected counter is `0, 2, 3, 2, 1, 1, 0`. On frame 5 it stays at
one. On frame 6 it returns to zero. Frames 0 and 1 supply the complete
base and overrate tables for the later comparisons. The fixed entries
above come from the [seven-frame state test](../tests/test_overbitrate_hysteresis.cpp).

Each successful encode checks the full packet, tag −80, all 36 quantizers
and scales, the rate and frame state and 30 coefficient hashes against
scalar. On frames 3 and 5, a failure after GPU completion must preserve
all four state fields before the same input is retried. Each attempt requires
one color dispatch, 27 wavelet dispatches, one command buffer and one wait.
These 21 comparisons and six failed attempts are separate from the
480 ordered HD and UHD comparisons above.

On an M2 Pro (macOS 26.5.2 arm64, AppleClang 21 Release), all 21 packets
and six retries matched. The middle packets reached 90.89–90.99% of the
ceiling for Low, 90.38–90.42% for Medium and 88.62–88.72% for High.
Three separate local faults failed on frame 5. Dropping the carried
one failed on Low. Choosing the base table on a 1 → 1 transition failed
on Medium. Changing chroma slot 34 from 48 to 49 on that transition
failed on High, where the counter and the three fixed entries still agreed.
Test source SHA-256 on that run was
`d4b70352202a6a03bf99e383643b82627121280924f17ce783d9b8176a8fac88`.

To keep all 21 `HOLD` rows in JUnit, increase CTest's output limit for
passing cases on a Metal-enabled build.

```sh
result_dir="$(mktemp -d)"
ctest --test-dir build -C Release --no-tests=error -V \
  --test-output-size-passed 4194304 --output-junit "$result_dir/metal-profiles.xml" \
  -R '^encoder_metal_profile_matrix$'
```

The `HOLD` rows describe synthetic inputs. The [group C replay](validation/metal-logs/2026-12-28-encoder.md#original-packet-comparisons)
separately compares 21 archived packets and the directly recorded SDK
counter. The sequences share a counter trace. They use different images
and packet sizes. Neither expands the Metal session policy.
