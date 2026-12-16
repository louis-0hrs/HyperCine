<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# #161 RCA decision board — 2026-12-15 (slice N2)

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
