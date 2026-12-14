# Submissions

One file per benchmark record, named `<record_id>.json`. The file name must equal the record's
`record_id`; `validate.py` refuses a mismatch (`SEM_RECORD_ID_NAME`) rather than guessing which of the
two names is intended.

```
python benchmarks/public/validate.py benchmarks/public/submissions/<record_id>.json
```

Add a record only for a result that actually exists:

- a run you executed yourself sets `provenance.derivation: "remeasured"`;
- a record derived from an artifact already committed under `benchmarks/` sets
  `"committed-artifact"` and names the artifact, its schema version, its source commit and the
  SHA-256 of its LF-normalized bytes — the timings stay the artifact's own, not re-measured;
- a row in one class is not a row in another; there is no cross-class table here, and
  `comparison_class` names exactly one class;
- an unmeasured environment field is `null` and listed in `unknown_fields`, never `0` or `""`.

Records present:

| File | Source | What it is |
| --- | --- | --- |
| `windows-ryzen9-7940hs-rtx4090-cpu-baseline.json` | `benchmarks/phase3a2c_release_candidate.json` (schema `3.0`, source commit `57ca3f37`) | Upstream CPU baseline, 1080p, FilmScan3, 5 trials of 1000 timed frames. |

Known gap, not an omission of this directory: no fixture export exists yet. `benchmarks/public/fixtures/`
does not exist, the frame generator runs inside the process, and the artifact stores no digest of its
source frames. A synthetic dataset is therefore identified by its generator and definition, and
`content_sha256` stays `null` instead of being filled with a digest of encoded output.

When slice 2 exports fixtures, records gain `kind: "file"` datasets with `content_sha256` and `bytes`;
until then a file dataset without a digest is refused by the validator, so the gap cannot be filled by
omitting the field.
