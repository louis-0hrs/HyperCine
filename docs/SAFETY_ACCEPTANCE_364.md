<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Safety acceptance index — issue #364

This index reconciles the [original findings](FUNDAMENTAL_SAFETY_AUDIT_20261111.md)
and [continuation](SAFETY_CONTINUATION_20261112.md) against main
`78800abc60046c57ae32f591c5059d5fecbf9778` (tree
`84c71c77dfc7c95434ad6982d414dbe1d2a28772`, 31 December 2026). It does not
replace source-bound receipts, expand admission, or close the finding owners'
issues. **Landed** means the implementation is present; **historical PASS**
means a named execution passed at its own source revision. **Open** means the
required acceptance evidence is missing or incomplete, not that no related
check has ever run. This refresh supersedes the earlier `b5c8f528`
(9 December 2026) revision of this index; receipts linked below remain bound to
their own source and tree, not to this main revision.

## What landed and what the evidence covers

GitHub marks [#365][pr365], [#366][pr366], [#368][pr368] and [#378][pr378]
merged at integration commit `40ac1e9a7d36d91ba41a0c7f3aec39c6f074a580`.
The earlier #373, #375 and #376 candidates are closed, not separate landings.
The frozen `upstream/` tree remains `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`.
The separate documentation receipts [S4](#s4-receipt), [S5](#s5-receipt),
[S6](#s6-receipt) and [S7](#s7-receipt) are present on this revision; each
records only its own measured source and scope.

| Findings | Implementation / strongest scoped evidence | Acceptance limit |
| --- | --- | --- |
| A01–A03: CPU C API | [CPU bounds test](../tests/test_wavelet_cpu_bounds.cpp) and [#366][pr366]: direct wavelet bounds, allocation-failure return, C11/C++17 unoptimized header smoke and focused ASan/UBSan. | Neither direct NEON nor Linux leak detection follows from this historical receipt. #362 owns follow-ups. |
| A04: geometry | [Geometry binding contract](ENCODER_GEOMETRY_BINDING.md) and [#365][pr365]: immutable geometry and drift rejection, including standalone frontend controls. | Does not establish admission for every mutable backend, profile, or geometry. #259 stays separate. |
| A05–A06: frozen source / CUDA routing | [Frozen-reference guard](../ci/check_upstream_immutable.py) and [#363 receipt](validation/frozen_reference_gates_363.md): tree and CMake-only event controls. | A CUDA compile route is not native CUDA execution. |
| A07: output ownership | [Contract](OUTPUT_OWNERSHIP_367.md), [#367 receipt](validation/OUTPUT_OWNERSHIP_367_20261112.json), and [#378][pr378] native Windows transaction repair. | Scope is the named CLI/parity flows and tested filesystems; no general private-corpus or live UNC qualification. #367 owns follow-ups. |
| A08: SDK entropy | [SDK array-bound contract](SDK_ENTROPY_BOUNDS_ISSUE372.md) and [actual SDK wrapper negatives](validation/SDK_ENTROPY_BOUNDS_372_20261112.json). | Not a qualification of the SDK as an oracle, nor a sanitizer pass of all frozen SDK code. |
| A09: session ownership | [Ownership contract](ENCODER_SESSION_OWNERSHIP.md) and [move/state receipt](validation/ENCODER_OWNERSHIP_371_20261112.json): noncopyable wrapper, continuity across moves, and inactive source. | No same-object concurrency guarantee; native device/thread ownership is a separate question. #371 owns follow-ups. |
| A12: oracle and corpus evidence | [Bounded log reader](../tests/compare_sdk_oracle.py), [verified Windows SDK snapshots](SDK_EVIDENCE_SNAPSHOTS_374.md) and [#378][pr378] hosted oracle regression coverage. | The Windows verifier's snapshot contract does not automatically cover all reader call sites. `tools/sdk_gap_corpus.py` now consumes retained artifacts through its verified single-read helper, but residual fixture reads must still be audited with their owners. No new oracle qualification or exploitability claim. |

**Do not combine receipts.** The [#378 native candidate][pr378] `0010cc52`
reported Linux and Windows CPU 140/140 each, macOS CPU 140/140 and Metal
150/150. The separate SDK suites had a measured-decoder skip on Linux and on
Windows; macOS SDK qualification was blocked. Final PR head `fcd68c6b` changed
one canonical-path test and had seven successful hosted workflows, not a
fresh native macOS run. Neither head is the December main revision above.
The [S5 receipt](validation/S5_NATIVE_QUALIFICATION_364_20261216.md) records
native Windows/Linux counts only at `5778a97d`; the [S6 receipt](validation/S6_EXTERNAL_PRODUCT_ACCEPTANCE_364_20261219.md)
records separate external/product classes only at `58e43ae9`. They are
historical receipts at their own source revisions and are not re-counted here.

<a id="s6-receipt"></a>
## S6 external/product acceptance — [#687][pr687]

[#687][pr687] (`f0a4d5ca80a0be812b6ba29251db95c0e7127cac`, tree
`cc92b933d06ea225cbe492b4779e7cb2ec581956`, merged as
`91d2beb9c5cabd35c38d548fc02b7de55c2f63c8`) added the
[S6 receipt](validation/S6_EXTERNAL_PRODUCT_ACCEPTANCE_364_20261219.md). It
was measured locally on Windows x86_64 CPU at tested source
`58e43ae97ac3f168e5597d3d94f6f7ad3200918a` (tree
`684dedf5eccb201166c7ac7595fbfd9d3316f98d`) and records each class separately:

| Class | Recorded result at that source | Acceptance limit |
| --- | --- | --- |
| Qualified-decoder pixel correctness | `MEASURED_SYNTHETIC_3_FIXTURES`: FFmpeg/ffprobe `9.0.2` oracle exit 0, three fixtures each `reference_match=True`, built-in `cross_packet` and `mutated_packet` controls discriminated; oracle suite 35 tests OK, 6 skipped, normal and `-O`. | **Only external-decode exception in this receipt:** three committed 128x128 yuv422p10le synthetic fixtures, one build and one host, five fresh processes per fixture, executable identity token-only (admitted by build-family prefix, no compiled digest). No 1080p/4K, corpus, GoPro SDK, FIELDPLUS, VC-5, GPU or product acceptance. |
| GoPro bidirectional compatibility | `MEASURED_EVIDENCE_INTEGRITY_ONLY`: `compat_qualification.py --verify` exit 0; five rows, rows 1–4 `PARTIAL`, row 5 `NOT_REPLAY_QUALIFIED`/`NOT_OBSERVABLE`; suite 133 tests OK, 18 skipped, normal and `-O`. | Evidence integrity only; no row `QUALIFIED`, no bidirectional verdict, no GoPro SDK decoder run, reverse direction absent. |
| Original retained-evidence provenance | `MEASURED_CORPUS_FREE_CONTRACTS`: two synthetic contract tests passed. | Not evidence about actual private retained files; real retained replay `NOT_RUN`; the host's `HYPERCINE_GOLDEN_DIR` was not read or copied. |
| Long-sequence/timebase | `MEASURED_MANIFEST_ONLY`: fresh standalone build 146/146, 193 registered; `filmscan3_sequence_manifest` passed for 120 frames (`autonomous_tables_and_state=PASS`, `full_normalized_samples=PASS`, `actual_windows_bytes=PENDING`). | **Manifest alone**; no external decode or timebase qualification, no 65,535-frame run, `filmscan3_actual_sequence` not registered. |
| Edition/part-specific VC-5 | `MEASURED_SYNTHETIC_STRUCTURE_ONLY`: inspector 41 tests, mutations 7 tests with 68 `CAUGHT`/0 `MISSED`, synthetic ledger 10 tests, all normal and `-O`. | Partial syntax evidence only; parts 1 and 3 partial, others `NOT_IMPLEMENTED`, coverage `MISSING_COVERAGE`; no official vectors, complete inventory or reference-file equality; `UNQUALIFIED`. |

Inputs were committed synthetic data; no GoPro SDK, private corpus or official
reference vectors were used, and hosted CI was not used as evidence. Apart
from the three-fixture FFmpeg 9.0.2 exception in the qualified-decoder class,
the measurements were local synthetic checks with no external decode.
**Product, codec, GoPro, VC-5 and release acceptance remain OPEN**, as does
maintainer review of any such acceptance.

<a id="s4-receipt"></a>
<a id="s5-receipt"></a>
<a id="s7-receipt"></a>
## Other receipts on this revision

- **S4 — leak/CI controls:** [S4 receipt](validation/S4_LEAK_CI_QUALIFICATION_364_20261216.md),
  merged as [#602][pr602] (`c3ab59cb`), qualifies the standalone Linux
  ASan/UBSan lane at `a3f633f6` (tree `ad460d294f4cb809acb056e7f7aaafd070fe1830`):
  hosted `190/190`, `detect_leaks=1`, deliberate leak diagnostic `PASS`,
  pinned `uses`, read-only permissions and job timeout. Historical result at
  that SHA only; no fresh run at this revision; local Linux arms remain
  `NOT_RUN` in that receipt.
- **S5 — native qualification:** [S5 receipt](validation/S5_NATIVE_QUALIFICATION_364_20261216.md)
  combines the Linux (#610/#628) and Windows (#611) receipts. Counts of 190
  (Windows, Linux CPU) and 191 (Linux Vulkan on an A2) apply only to
  `5778a97d` (tree `d8be04fdbe7b318da1f1816975020c08b98be541`). C++/gate
  files changed after those runs; this is not current-head qualification.
  macOS/Metal, NEON, Vulkan lifecycle and CUDA remain `NOT_RUN`.
- **S7 — required aggregate:** [S7 receipt](validation/S7_REQUIRED_AGGREGATE_364_20261217.md),
  merged as [#631][pr631] (`ff37cba3`), records the live `Protect main`
  ruleset and a proposed aggregate only; it changes no workflow or rule.

## Open gates and evidence required to close them

| Gate | Current observation | Close only with |
| --- | --- | --- |
| A10 — selected CUDA device and lifecycle | At this revision [the CUDA frontend](../src/cuda/filmscan3_cuda_frontend.cpp) probes the current device with `cudaGetDevice`, while [phase2a_transfer.cu](../src/cuda/phase2a_transfer.cu) still initialises a local `device = 0` before asking `HyperCineCudaActiveDevice`. No matching lifecycle qualification was found. | Native selection/create/encode/destroy evidence that distinguishes the selected device from caller state. Check supported thread policy and caller-device restoration; use two different devices where available, otherwise retain that limit. Coordinate with #259 and the #371 owner. |
| A11 — enforceable aggregate | The live `rules/branches/main` response at this refresh still showed only `Publication privacy (all new commits)` under required status checks. [#440][pr440] documents routing and [S7](#s7-receipt) records a proposal; neither adds a required aggregate. | Review the stable job and its fail-closed routing for skipped/missing/failed constituents; a subsequent branch-rule decision is external to this PR. |
| A13 — Linux leak detection | [S4](#s4-receipt) records a historical hosted Linux ASan/UBSan success at `a3f633f6` with `detect_leaks=1` and a distinct intentional-leak control (`leak_bytes: 37`, `leak_diagnostic_observed: true`, `status: PASS`). The current [standalone workflow](../.github/workflows/ci-standalone.yml) still enables `detect_leaks=1` for sanitizer builds and runs `ci/check_leak_runtime.py` on Linux. | Do not extend the S4 result to other Linux configurations or to this revision without a fresh run; any broader closure needs scoped current-source evidence with the same intentional-leak control. |
| A14 — reproducible CI | [S4](#s4-receipt) qualifies the standalone workflow's full-SHA action pins, `permissions: contents: read` and job timeout at `a3f633f6`; the current workflow still pins its actions by SHA. Repository-wide hardening across every workflow is not established here. | Review action pins, least privilege and finite job bounds per remaining workflow; prove unchanged intended routing and retain owner-controlled compute policy. |
| Native CPU / GPU | Historical native Windows/macOS CPU and Metal execution exists; [S5](#s5-receipt) adds native Windows/Linux counts at `5778a97d` only. Selected-device CUDA, scoped native Vulkan and direct NEON evidence must be tied to the precise candidate and contract. | Platform, backend and tested source identity; distinguish toolkit build, actual hardware execution and CPU fallback; keep per-case skips visible. This index does not supersede #362/#367/#371 owner receipts. |
| A15 — external/product | [S6](#s6-receipt) records separate `NOT_RUN`/synthetic scopes at `58e43ae9`: only the three-fixture FFmpeg 9.0.2 exception is an external decode; long-sequence is manifest-only; no SDK, private corpus or vectors were used. Product and release acceptance stay open. | Separate verdicts for qualified-decoder pixel correctness beyond the three 128x128 fixtures, GoPro bidirectional compatibility, original retained-evidence provenance, long-sequence/timebase behavior, native backend capability and edition/part-specific VC-5 conformance; follow the [validation contract](VALIDATION_CONTRACT.md). |

## How to maintain the index

1. Start with the [issue's slice plan][plan]. Use one independent change per
   Draft and confirm the paths with current owners before editing. If shared
   #362/#367/#371 paths are needed, stop the slice and name the dependency.
2. For each new receipt, record the exact tested source and tree, platform,
   configuration, command/exit, registered/pass/fail/skip counts, and the
   observed assertion or negative control. Link prior evidence rather than
   counting it again. Keep raw logs private.
3. Keep SDK-enabled, SDK-free, sanitizer, native GPU, and external qualification
   receipts separate. A Linux SDK-free suite establishes none of the other
   classes merely by passing. Record the next owner and action for each gap.
4. Refresh this index only by re-reading the current tree, live rules and
   receipt files. State external-decoder exceptions and their exact fixtures,
   identity mode and limits explicitly; do not turn a synthetic or manifest-only
   result into product, codec or release qualification.

[pr365]: https://github.com/louis-0hrs/HyperCine/pull/365
[pr366]: https://github.com/louis-0hrs/HyperCine/pull/366
[pr368]: https://github.com/louis-0hrs/HyperCine/pull/368
[pr378]: https://github.com/louis-0hrs/HyperCine/pull/378
[pr440]: https://github.com/louis-0hrs/HyperCine/pull/440
[pr602]: https://github.com/louis-0hrs/HyperCine/pull/602
[pr611]: https://github.com/louis-0hrs/HyperCine/pull/611
[pr628]: https://github.com/louis-0hrs/HyperCine/pull/628
[pr631]: https://github.com/louis-0hrs/HyperCine/pull/631
[pr687]: https://github.com/louis-0hrs/HyperCine/pull/687
[plan]: https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7551069716
