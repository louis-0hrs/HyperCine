# Issue #321 — bounded corpus-free qualification ledger schema

**Date:** 2026-12-15 (slice S2 of the 2026-12-14 slice plan)
**Status:** Draft / review — no merge, no release, no historical PASS.

## Scope

`tools/issue321_ledger.py` turns the eleven committed sanitized receipts in
`docs/evidence/issue321-*.json` into a deterministic JSON ledger. It reads no
private corpus, packet, pixel capture or build directory. It never repairs,
regenerates or reclassifies a historical artifact.

## Invariants

1. **Hashes prove identity, not correctness.** Every row carries its source
   `docs/evidence/issue321-*.json` and the SHA-256 of the committed receipt
   bytes parsed after CRLF-to-LF normalization, so an LF and a CRLF checkout
   derive the same digest. That digest binds the receipt's identity; it does
   not prove codec conformance, bitstream correctness or historical execution.
2. **Explicit non-PASS states are preserved.** `NOT_MEASURED`,
   `NOT_ESTABLISHED`, `UNPROVEN`, `UNQUALIFIED`, `ASSERTION_ONLY`,
   `INFERRED_FROM_TRACE`, `TOOLCHAIN_VERSION_DRIFT` and `NOT_RUN` never become
   `PASS`. A row whose claim class is `historical_evidence`,
   `retained_record_assertion`, `inferred_or_unobservable_state` or
   `scheduler_unstable_unqualified` is rejected if it carries a PASS status.
3. **Fail-closed derivation.** Missing receipts, malformed JSON, unknown
   statuses, changed test counts, removed limitation statements and a promoted
   historical field are rejected with exit code 1. `--check` re-hashes each
   source receipt and requires the output, after the same CRLF-to-LF
   normalization, to be byte-identical to a fresh derivation.

## Five enforced separations

| Separation | Claim classes |
| --- | --- |
| `record_origin` | `retained_record_assertion`, `independently_hashed_current_artifact` |
| `packet_semantics` | `encoded_packet_integrity_repeatability`, `independent_bitstream_correctness` |
| `pixel_semantics` | `sdk_decoded_pixel_capture`, `independently_validated_pixel_expectation`, `scheduler_unstable_unqualified` |
| `state_evidence` | `measured_state`, `inferred_or_unobservable_state` |
| `temporal_scope` | `historical_evidence`, `current_reproduction` |

The schema accepts a claim class only in its own separation. Rows derived from
the receipts include, for example:

- retained build records are `retained_record_assertion` / `ASSERTION_ONLY`;
- bounded replay normalized equality is `encoded_packet_integrity_repeatability`
  / `PASS`, while independent bitstream correctness stays `UNQUALIFIED`;
- independent pixel decoder/product qualification and the skipped
  `ffmpeg_oracle_qualification` test stay `UNQUALIFIED`;
- trace-derived rate-limiter state is `inferred_or_unobservable_state` /
  `INFERRED_FROM_TRACE`, playback framerate stays `NOT_MEASURED`;
- historical source-to-binary and compiler identity stay `NOT_ESTABLISHED`;
- historic build inputs and original generator metadata stay `UNPROVEN`;
- the local path-normalization correction records hosted CI as `NOT_RUN`.

## Usage

```sh
python3 -B tools/issue321_ledger.py --evidence docs/evidence --output /tmp/issue321-ledger.json
python3 -B tools/issue321_ledger.py --evidence docs/evidence --output /tmp/issue321-ledger.json --check
python3 -B tests/test_issue321_ledger.py
python3 -B -O tests/test_issue321_ledger.py
```

`--check` verifies the existing output against a fresh derivation and rejects a
changed source receipt, an edited source SHA, a status upgrade and any
byte-level drift. No private path or value is written to the output.

## Not claimed

No classification of private original packets, no pixel ground truth, no real SDK
decode repetition, no bitstream correctness as such, no Windows/macOS
qualification and no historical attestation. The ledger records what the
committed receipts say and preserves their explicit limits.
