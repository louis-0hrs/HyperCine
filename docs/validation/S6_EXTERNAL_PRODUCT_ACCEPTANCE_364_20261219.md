# External/product acceptance receipt — S6 (#364)

Status: **evidence and documentation only.** This is S6 of the 2026-12-17
follow-up plan for [#364](https://github.com/louis-0hrs/HyperCine/issues/364)
([comment 7801659123](https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7801659123)).
It adds this one receipt and changes no code, test, CMake, workflow, pin,
permission, corpus or frozen `upstream/` file. No merge, Ready transition,
release or external/product acceptance is claimed.

## Identities and host

- Plan pin: `main` `a27399c162774348c4df112108ef302018b1c179`, tree
  `31a66650aa8990728c24e53cf800b5ff417decb0`. It had moved when this slice
  ran, so per the plan's abort criterion the receipt binds the actual measured
  head instead of copying the old pin.
- Tested source: `origin/main` `58e43ae97ac3f168e5597d3d94f6f7ad3200918a`, tree
  `684dedf5eccb201166c7ac7595fbfd9d3316f98d` (`ci(cuda): add sm_52
  compile-only build job and cubin check (#116) (#672)`).
- Lane: isolated worktree and branch
  `docs/issue364-s6-external-product-acceptance-20261219`, created from that
  commit. `git status --porcelain` and `git status --porcelain upstream/` were
  empty before and after the measurements; `ci/check_upstream_immutable.py`
  returned `PASS` (exit 0). The frozen upstream identity is not quoted here;
  see `docs/UPSTREAM.md` and `ci/check_upstream_immutable.py`.
- Host: Windows 11 Pro `10.0.26100`, x86_64, AMD EPYC 7601 guest, 16 logical
  processors, CPU-only. No native GPU backend was built or run.
- Tools: Python `3.12.10`; CMake `3.31.12`; Ninja `1.13.2`; MSVC
  `19.44.35229.0`; Git `2.56.0.windows.2`; FFmpeg and ffprobe
  `9.0.2-essentials_build-www.gyan.dev`.
- `HYPERCINE_GOLDEN_DIR` is set in this host environment (value not
  published); none of the probes below read, copied or counted it.
  `HYPERCINE_WINDOWS_SDK_ROOT`, `HYPERCINE_SDK_GAP_CORPUS_ROOT`,
  `HYPERCINE_REFERENCE_CORPUS_ROOT` and `HYPERCINE_FS3_SEQUENCE_ROOT` are
  unset. No private corpus, SDK input or reference vector was accessed.

Each class below is separate; no result is promoted to another class.

## 1. Qualified-decoder pixel correctness — MEASURED_SYNTHETIC_3_FIXTURES

- `python -B tests/qualify_ffmpeg_oracle.py --ffmpeg <ffmpeg> --ffprobe
  <ffprobe> --repeats 5`: exit 0; `executable_identity=token-only`;
  `state=QUALIFIED decoder_build=9.0.2 packets=3 repeats=5`. `flat`,
  `gradient` and `canonical` each printed `reference_match=True distinct=1`
  with equal reference/output SHA-256. Built-in controls printed
  `control=cross_packet outcome=REJECTED` and
  `control=mutated_packet outcome=PIXELS_DIFFER`.
- `python -B tests/test_ffmpeg_oracle_qualification.py` and `-B -O`: exit 0;
  `Ran 35 tests`, `OK (skipped=6)` (55.18 s / 53.98 s).
- Limits: only the three committed 128x128 yuv422p10le fixtures, one build
  and one host, five fresh processes per fixture. `9.0.2` is admitted by its
  build-family prefix (no compiled executable digest is recorded for this
  prefix), so identity is token-only. No 1080p/4K, corpus, GoPro SDK,
  FIELDPLUS, VC-5, GPU or product acceptance. The CTest name
  `ffmpeg_oracle_qualification` is not registered on this head.

## 2. GoPro bidirectional compatibility — MEASURED_EVIDENCE_INTEGRITY_ONLY

- `python -B tools/compat_qualification.py --verify tests/compatibility/matrix.json
  --fixtures tests/fixtures`: exit 0; `schema:
  hypercine.compat-verification/1`. Five rows: rows 1–4 have
  `replay_status: PARTIAL` (row 1 has `historical_status` and
  `replay_qualification` `QUALIFIED_IDENTITY`; rows 2–4 have
  `MEASURED_DIFFERENCE`); row 5 (Metal, 1920x1080) has `replay_status:
  NOT_REPLAY_QUALIFIED` and `historical_status`/`replay_qualification`
  `NOT_OBSERVABLE`. No row has replay status `QUALIFIED`.
- Matrix (`tests/compatibility/matrix.json`): `schema:
  hypercine.compat-matrix/1`, five rows, eight backlog entries; admitted
  scope `128x128`, GOP 1, `yuv422p10le`, 10-bit, progressive, studio range;
  directions present are only `hypercine-packet-to-external-decoder` and
  `legacy-gopro-packet-to-gopro-sdk-decoder`. There is no
  `hypercine-packet-to-gopro-sdk-decoder`, no `gopro-packet-to-hypercine`
  and no HyperCine-decoder row; the Metal row is `1920x1080` and
  `NOT_OBSERVABLE`.
- `python -B tests/test_compat_qualification.py` and `-B -O`: exit 0;
  `Ran 133 tests`, `OK (skipped=18)` (104.75 s / 105.09 s). The plan's
  pinned head recorded 132 tests with 6 skipped; the numbers here are
  re-measured on the current head.
- Limit: exit 0 and the suite's matrix mutations prove evidence integrity,
  not codec correctness or bidirectional compatibility. The GoPro SDK
  decoder was not run here, and the reverse direction is absent from the
  admitted matrix.

## 3. Original retained-evidence provenance — MEASURED_CORPUS_FREE_CONTRACTS

- `ctest --test-dir <build> -C Release -R
  '^(issue321_provenance_contract|reference_decode_contract)$'
  --output-on-failure`: exit 0, **2/2 passed**
  (`issue321_provenance_contract` 4.00 s; `reference_decode_contract`
  5.13 s; total 9.18 s).
- Limit: both are corpus-free synthetic contract tests, not evidence about
  actual private retained files. Real retained-evidence provenance replay is
  `NOT_RUN` on this host; the historical provenance receipts remain bound to
  their own SHAs and are not re-counted here.

## 4. Long-sequence/timebase — MEASURED_MANIFEST_ONLY

- Fresh configure (`-G Ninja`, Release, standalone ON, upstream OFF, tests ON,
  CUDA/Metal/Vulkan OFF, external decode required, FFmpeg/ffprobe bound):
  exit 0; build 146/146 steps, exit 0.
- `ctest --test-dir <build> -N`: exit 0, `Total Tests: 193` (22 of them
  `_optimized` registrations). Label counts on this Windows, Vulkan-off
  configure: `vulkan` 0, `linux` 0, `software` 0, `gpu-required` 0,
  `capability-refusal` 0. `ffmpeg_oracle_qualification` and
  `filmscan3_actual_sequence` are not registered.
- `ctest --test-dir <build> -C Release -V -R '^filmscan3_sequence_manifest$'`:
  exit 0, Passed in 69.08 s (first run 69.83 s); output:
  `{"frames": 120, "autonomous_tables_and_state": "PASS",
  "full_normalized_samples": "PASS", "actual_windows_bytes": "PENDING",
  "explicit_metadata_raw_identity": false}`.
- Limit: this is autonomous manifest/hash evidence for 120 frames, not an
  external decoder or timebase qualification. `actual_windows_bytes` stays
  `PENDING`; `filmscan3_actual_sequence` is not registered without a
  verified 120-frame corpus root. There is no 65,535-frame golden, no
  external 65,535-frame decoder run, no `TIMB`/`TIMD`, and no 24/25/50/
  `60000/1001` timebase. No product acceptance follows.

## 5. Edition/part-specific VC-5 conformance — MEASURED_SYNTHETIC_STRUCTURE_ONLY

- `python -B tests/test_vc5_inspect.py` and `-B -O`: exit 0; `Ran 41 tests`,
  `OK` (6.53 s / 6.27 s).
- `python -B tests/test_vc5_inspect_mutations.py` and `-B -O`: exit 0;
  `Ran 7 tests`, `OK` (2.66 s / 2.61 s); 68 `CAUGHT` lines, 0 `MISSED`.
- `python -B tests/test_vc5_synthetic_ledger.py` and `-B -O`: exit 0;
  `Ran 10 tests`, `OK` (106.06 s / 105.29 s).
- Limit: `tools/vc5_inspect.py` self-declares “Partial syntax evidence
  only; never a VC-5 conformance oracle.” Parts are `(1, 3, 4, 5, 6, 7, 10)`
  with editions `(2017, 2015, 2015, 2015, 2015, 2022, 2017)`; only parts 1
  and 3 have partial syntax, the others are `NOT_IMPLEMENTED`, coverage is
  `MISSING_COVERAGE`, evidence is `UNQUALIFIED`/`INCOMPLETE_NORMATIVE_COVERAGE`,
  Part 7 metadata is missing and `errata` is `NOT_VERIFIED`. There are no
  official vectors, no complete vector inventory and no decoder reference
  file equality. No edition/part conformance is claimed.

## Mutations and negative controls

- Oracle: the built-in `cross_packet` (`REJECTED`) and `mutated_packet`
  (`PIXELS_DIFFER`) controls above are discriminating; a missing or
  non-red control would prevent a pixel pass.
- VC-5: the mutation suite reported all 68 mutants `CAUGHT`, 0 `MISSED`.
- Upstream carrier boundary: a staged throwaway markdown
  (`docs/validation/_s6_upstream_pin_negative_probe.md`) quoting the frozen
  upstream identity made
  `ci.test_upstream_immutable.DocumentedPinTests.test_a_new_carrier_must_be_registered`
  exit 1 with `register the new document or classify it as a receipt`. The
  probe was removed with `git rm --cached` and deleted; `git status
  --porcelain` and the index were empty afterwards and the test exited 0.
  This receipt quotes no upstream identity and required no change to
  `RECEIPT_DOCUMENTS` or any test file.
- Compatibility: `tests/test_compat_qualification.py` contains the matrix
  mutation checks; exit 0 of `--verify` alone is not compatibility
  acceptance.

## Explicit NOT_RUN / OPEN / BLOCKED and separation

- `NOT_RUN`: qualified-decoder pixel correctness at 1080p/4K; GoPro SDK
  decoder/application runs and the reverse `gopro`→`hypercine` direction;
  private retained-corpus replay; 65,535-frame/timebase and external
  long-sequence decode; VC-5 official vectors, complete vector inventory and
  decoder reference-file equality; native GPU/backend qualification; macOS.
- `OPEN`: maintainer review of any external/product acceptance. Hosted CI was
  not used as evidence and no hosted run was dispatched for this receipt.
- `BLOCKED`: the S6 index line in `docs/SAFETY_ACCEPTANCE_364.md` depends
  on #453 (open, head `8e6c7e2`); that file is absent on this tested head
  and is not created or edited here. S5 and S7 receipts already on main
  remain their own scopes and are not counted as S6 product acceptance;
  S1–S4 stay untouched.
- All measurements here were local to this Windows host and tested source.
  The fixtures and VC-5 inputs were committed synthetic data. The only
  external decode was the section 1 FFmpeg 9.0.2 check on three 128×128
  fixtures, with five fresh processes per fixture and two controls.
  Executable identity was token-only. No GoPro SDK, private corpus or
  official reference vectors were used. The long-sequence check covered
  the manifest alone. Product, codec, GoPro, VC-5 and release acceptance
  remain open.
