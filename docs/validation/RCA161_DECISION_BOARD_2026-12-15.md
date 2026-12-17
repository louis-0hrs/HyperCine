<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# #161 RCA decision board — 2026-12-15 (slices N2–N5)

The recorded-ledger audit remains the single source of truth. The JSON board
(`rca161_board_2026-12-15.json`) carries only metadata and the rows below; the
contract test re-derives every value from `audit()` and rejects drift, an
unresolvable evidence line, or a markdown/JSON disagreement.

| id | value | evidence |
|---|---|---|
| calls | 124 | tests/rca160/verify_evidence.py:123 |
| status | RECORDED_LEDGER_AUDIT_PASS | tests/rca160/verify_evidence.py:123 |
| historical_verdict | ROOT_CAUSE_CONFIRMED | docs/SDK_RCA_ALL_CHANNELS_2026-10-28.md:9 |
| decoder_replayed | false | tests/rca160/verify_evidence.py:124 |
| raw_coefficient_differences_recomputed | false | tests/rca160/verify_evidence.py:125 |
| original_sdk_fixed | false | tests/rca160/verify_evidence.py:125 |

## Hash domains

Each hash equality carries exactly one domain literal. The image-only and
sentinel-extended digests are different byte domains and are never equal.

| id | value | domain | evidence |
|---|---|---|---|
| modal_frame_sha256_image_only | c5e0e052be84a807a899d0501fa73f93bbe9d67e0f1c9e5cfdef97a3ffee54a0 | image-only | docs/validation/RCA159_BAND0_WITNESS.md:117 |
| modal_frame_sha256_image_plus_64_0xCD | 12ed7b2b8d1b06d87fa693db6ac72474ece13632c2d8ffe6981a52f52e1480fd | image + 64 × 0xCD | docs/validation/RCA159_BAND0_WITNESS.md:118 |

## Blocked matrix

The private replay is **not** authorized. With `HYPERCINE_GOLDEN_DIR` unset or
empty the replay row is `BLOCKED_MISSING_PRIVATE_CORPUS`; an empty directory,
a set variable or `RCA161_ALLOW_REPLAY=1` never turns that row into `PASS`.
Issue #120 stays `REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED`.

| blocked item | status |
|---|---|
| private_corpus_replay | BLOCKED_MISSING_PRIVATE_CORPUS |
| gate_120 | REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED |

| capability | value |
|---|---|
| decoder_replayed | false |
| raw_coefficient_differences_recomputed | false |
| original_sdk_fixed | false |

## Arm rates

Observed arm rates, not defect frequencies; no pooled significance. The counts
are transcribed from the recorded #161 record (2026-10-19 authoritative
decision) and `docs/validation/GOP2_PHASEB_MACOS_REPRESENTATION_REVIEW.md:43`;
they are not new measurements and no defect frequency is claimed.

| platform | arm | divergent | processes | rate | source |
|---|---|---:|---:|---|---|
| windows | O | 4 | 120 | 4/120 | docs/validation/GOP2_PHASEB_MACOS_REPRESENTATION_REVIEW.md:43 |
| windows | B | 0 | 120 | 0/120 | docs/validation/GOP2_PHASEB_MACOS_REPRESENTATION_REVIEW.md:43 |
| windows | A′ | 1 | 120 | 1/120 | docs/validation/GOP2_PHASEB_MACOS_REPRESENTATION_REVIEW.md:43 |
| linux | A | 25 | 120 | 25/120 | issue 161 body: 2026-10-19 authoritative decision |
| linux | B | 0 | 120 | 0/120 | issue 161 body: 2026-10-19 authoritative decision |
| linux | A′ | 30 | 120 | 30/120 | issue 161 body: 2026-10-19 authoritative decision |

## Gate boundaries

The board records gate status, not a passed gate. Issue #120 stays
`REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED`, #195 is `DESIGN_ONLY`,
#187 is a separate merged track, and #2/#13/#16 stay open promotion gates.
Forbidden claim tokens never appear in this board.

| issue | claim | status | evidence |
|---|---|---|---|
| #120 | reference gate | REFERENCE_DECODER_NONDETERMINISTIC / UNRESOLVED | docs/validation/RCA161_DECISION_BOARD_2026-12-15.md:34 |
| #195 | reference gate | DESIGN_ONLY | issue 161 body |
| #187 | decoder track | SEPARATE_MERGED | docs/validation/ISSUE120_187_RELEASE_GATE_20261020.md:147 |
| #2 | promotion gate | OPEN | issue 161 body |
| #13 | promotion gate | OPEN | issue 161 body |
| #16 | promotion gate | OPEN | issue 161 body |

## Separate lanes

#157, #158, #159 and #160 stay separate lanes with their own plans; they are
not gate results, and no lane's plan makes another lane a gate.

| #issue | lane | plan |
|---|---|---|
| #157 | windows-ryzen | issue 157 comment 7735941725 |
| #158 | epyc-m4-vm | issue 158 comment 7735729241 |
| #159 | linux-vm | issue 159 comment 7677997467 |
| #160 | inverse-wavelet-race | issue 160 comment 7678101047 |
