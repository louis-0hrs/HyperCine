# Issue 321: index-pinned evidence snapshots in the retained-artifact verifier

**TOOL BOUNDING ONLY.** This is not a corpus read, not an original-SDK build or
execution attestation, not a VC-5 conformance, pixel or performance result. No
private corpus value, path or host absolute path appears in this document.

## Defect reported against current `main`

`tools/verify_issue321_provenance.py` verified the transfer index and then
re-opened paths:

- `manifest.json` was parsed from a fresh `(root / 'manifest.json').read_text()`
  *after* `verify_index()` returned, so a manifest written after inventory
  verification was parsed although its pin had been checked against the old bytes.
- Retained SDK packets were read with `safe_file(...).read_bytes()` and then
  hashed through a *second* open, so the compared bytes were not necessarily the
  checked bytes.
- Inputs, compiler and CL/link records, the child `trace.tsv` and the child
  `frame_*.cfhd` were read without any byte budget.
- `bound_file()` hashed a path and then re-`stat()`-ed it, so the published
  length was not the length of the hashed bytes.

This is the defect class that `docs/SDK_EVIDENCE_SNAPSHOTS_374.md` repaired in
the sibling verifier and that #374's handoff left to this issue. It is a
reader/snapshot repair, not a reopening of the completed source hardening.

## Correction

| Read | Before | After |
| --- | --- | --- |
| group manifests | `read_text()` after `verify_index` | `read_verified(root, 'manifest.json', rows, MAX_METADATA_BYTES)` |
| retained SDK packet | `read_bytes()` + second open for the hash | `read_bound(...)`: one snapshot, hashed and used |
| inputs | hash only | hash plus the optional declared `input_byte_length` |
| compiler, CL/link records | `read_text()` | `read_artifact(..., MAX_METADATA_BYTES, encoding)` |
| child `trace.tsv` | `read_text()` | `read_artifact(..., MAX_TRACE_BYTES, 'utf-8')` |
| child `frame_*.cfhd` | `read_bytes()` | `read_artifact(..., MAX_PACKET_BYTES)` |
| `bound_file()` | hash, then `path.stat()` | identity and length of the bytes read once |

Budgets are the existing verifier budgets reused from
`verify_windows_sdk_corpus` (index 8 MiB, metadata 4 MiB, packet 128 MiB,
artifact 128 MiB) plus a 4 MiB trace budget for the child-process output. They
are research-tool resource bounds, not CFHD or SDK format maxima.

Public helper names (`bound_file`, `build_record`, `compare_packet`, `replay`,
`run`), `ValueError` behaviour with suppressed private diagnostics, CLI options
and exit codes are unchanged. `bound_file` gained an optional `maximum`
argument. No budget value, corpus, `upstream/`, codec, CI or CMake file is
modified.

## Synthetic controls

`tests/test_issue321_provenance.py` gained five corpus-free controls over a
synthetic retained tree (index pins, group manifests, an SDK library, capture
binaries, provenance sources and a synthetic capture process):

1. a manifest replaced after `verify_index()` returned is rejected and the JSON
   parser is never called with it;
2. a structurally valid but oversized indexed manifest is refused before the
   parser (budget, not a missing key);
3. a retained packet whose length disagrees with its manifest pin is rejected by
   `replay`;
4. an input whose length disagrees with its manifest pin is rejected by `replay`;
5. the same frames with correct declared lengths are still accepted.

## Evidence (native Windows x86_64 guest)

Platform: Windows 11 Pro x86_64 QEMU guest, 16 logical CPUs, Python 3.12.10,
MSVC 19.44 / VS 17 2022, CMake 3.31.12, FFmpeg 9.0.2.

| Selection | Actual result |
| --- | --- |
| `python -B tests/test_issue321_provenance.py` | **45/45 OK** |
| `python -B -O tests/test_issue321_provenance.py` | **45/45 OK** |
| the same file against `origin/main`'s verifier | controls 1-4 **FAIL**, control 5 OK |
| `python -B tests/test_windows_sdk_snapshots.py` | 25 OK, 6 registered skips |
| `python -B tests/test_windows_sdk_corpus.py` | 24 OK |
| full strict standalone CTest, serial | **173 registered: 171 passed, 2 failed, 0 skipped**, 1952.56 s |
| `issue321_provenance_contract` in that run | **PASS**, 3.58 s |

Controls 1-4 fail on the unmodified verifier and pass on this head, so they
distinguish the defect from the repair. The RED run used a copy of the changed
test file against the `origin/main` copy of `tools/`, with no dummy controls.

### The two suite failures are not this change

`test_vc5_synthetic_ledger` (**Timeout 120.06 s**) and
`test_vc5_synthetic_ledger_optimized` (**Failed**, 119.40 s) are the known #303
cost centre on this slow guest: that suite re-emitted a full ledger per case and
was already over its registered `TIMEOUT 120` here, which Draft #451 addresses
and which this branch does not contain. The single error inside the optimized run
is `git status --porcelain` exceeding a 3 s deadline at
`tools/vc5_synthetic_packet.py:47`. Both files are byte-identical to
`origin/main` on this branch (`git diff origin/main -- tests/test_vc5_synthetic_ledger.py
tools/vc5_synthetic_packet.py` is empty), so the failure is pre-existing on the
base, not introduced or repaired here. No budget, deadline or test was changed to
hide it.

## Reproduction

```sh
python -B tests/test_issue321_provenance.py
python -B -O tests/test_issue321_provenance.py
```

```sh
cmake -S . -B build -D HYPERCINE_BUILD_STANDALONE=ON -D HYPERCINE_BUILD_UPSTREAM=OFF \
  -D HYPERCINE_ENABLE_CUDA=OFF -D HYPERCINE_ENABLE_METAL=OFF \
  -D HYPERCINE_BUILD_TESTS=ON -D HYPERCINE_BUILD_BENCHMARKS=OFF \
  -D HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
ctest --test-dir build -C Release --output-on-failure
```

The registered `issue321_provenance_contract` CTest target runs the same file.

## Limits

- These are synthetic controls. No private retained corpus was read, copied,
  regenerated or published, and no corpus-path behaviour is claimed.
- A child process still receives input *paths* after verification, as recorded
  in `docs/SDK_EVIDENCE_SNAPSHOTS_374.md`; a complete repair must hand over
  exclusively owned copies. That remains open and is not claimed here.
- Intermediate-directory (parent component) replacement is not pinned; a final
  component symlink is still refused, and every accepted byte is still checked
  against its declared SHA-256 before use.
- No original-SDK compiler, historical build/execution attestation, decoder,
  GPU, macOS/Linux-native or conformance qualification is established or
  changed by this repair.

## Acceptance follow-up: permanent replay digest control

The source-only acceptance candidate combines the reviewed #452 source head
`26877d3010240ce91936e60b5fea40df9613e20e` with protected main
`1b2d4f63c34bb66bf32145598465923db7da08ab`. The verifier remains byte-identical
to #452. The historical results above retain their original scope, including
the two failed native CTest cases.

`test_replay_checks_packet_digest_before_comparison` now supplies the missing
permanent replay binding control. It reuses the existing six-byte synthetic
packet and capture helper, keeps both declared lengths valid, and supplies a
different packet digest. Replay must report exactly `artifact SHA-256 mismatch`
and must not call `compare_packet`. The existing correct-length positive case
still succeeds. The test uses no external capture executable or private corpus.

Focused execution on Linux x86_64, CPython 3.12.16:

- The complete provenance module passes **46/46** in normal Python and **46/46**
  with `-O`, with no failures, errors or skips.
- In a temporary in-memory copy, replacing only the replay packet binding with
  an extent-only read makes the new test fail with **one assertion failure,
  zero errors and zero skips** in each Python mode. The normal and restored
  implementations each pass the same control. The production file is unchanged.
- Full CTest and hosted acceptance for the combined candidate are **NOT_RUN**
  at this focused handoff. Historical hosted results are not reassigned to it.

This adds a regression for the declared digest at the replay comparison boundary.
It does not qualify packet syntax, a codec, retained historical execution, parent
directory pinning or the separately recorded child-input path handoff.
