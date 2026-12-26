<!-- Copyright (c) 2026 HyperCine Contributors. Dual-licensed under the MIT License or Apache License, Version 2.0. -->
# Safety acceptance index — issue #364

This index reconciles the [original findings](FUNDAMENTAL_SAFETY_AUDIT_20261111.md)
and [continuation](SAFETY_CONTINUATION_20261112.md) against main
`b5c8f528dc3102dd486602e108dbfc0ea2a97070` (9 December 2026). It does not
replace source-bound receipts, expand admission, or close the finding owners'
issues. **Landed** means the implementation is present; **historical PASS**
means a named execution passed at its own source revision. **Open** means the
required acceptance evidence is missing or incomplete, not that no related
check has ever run.

## What landed and what the evidence covers

GitHub marks [#365][pr365], [#366][pr366], [#368][pr368] and [#378][pr378]
merged at integration commit `40ac1e9a7d36d91ba41a0c7f3aec39c6f074a580`.
The earlier #373, #375 and #376 candidates are closed, not separate landings.
The frozen `upstream/` tree remains `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`.

| Findings | Implementation / strongest scoped evidence | Acceptance limit |
| --- | --- | --- |
| A01–A03: CPU C API | [CPU bounds test](../tests/test_wavelet_cpu_bounds.cpp) and [#366][pr366]: direct wavelet bounds, allocation-failure return, C11/C++17 unoptimized header smoke and focused ASan/UBSan. | Neither direct NEON nor Linux leak detection follows from this historical receipt. #362 owns follow-ups. |
| A04: geometry | [Geometry binding contract](ENCODER_GEOMETRY_BINDING.md) and [#365][pr365]: immutable geometry and drift rejection, including standalone frontend controls. | Does not establish admission for every mutable backend, profile, or geometry. #259 stays separate. |
| A05–A06: frozen source / CUDA routing | [Frozen-reference guard](../ci/check_upstream_immutable.py) and [#363 receipt](validation/frozen_reference_gates_363.md): tree and CMake-only event controls. | A CUDA compile route is not native CUDA execution. |
| A07: output ownership | [Contract](OUTPUT_OWNERSHIP_367.md), [#367 receipt](validation/OUTPUT_OWNERSHIP_367_20261112.json), and [#378][pr378] native Windows transaction repair. | Scope is the named CLI/parity flows and tested filesystems; no general private-corpus or live UNC qualification. #367 owns follow-ups. |
| A08: SDK entropy | [SDK array-bound contract](SDK_ENTROPY_BOUNDS_ISSUE372.md) and [actual SDK wrapper negatives](validation/SDK_ENTROPY_BOUNDS_372_20261112.json). | Not a qualification of the SDK as an oracle, nor a sanitizer pass of all frozen SDK code. |
| A09: session ownership | [Ownership contract](ENCODER_SESSION_OWNERSHIP.md) and [move/state receipt](validation/ENCODER_OWNERSHIP_371_20261112.json): noncopyable wrapper, continuity across moves, and inactive source. | No same-object concurrency guarantee; native device/thread ownership is a separate question. #371 owns follow-ups. |
| A12: oracle and corpus evidence | [Bounded log reader](../tests/compare_sdk_oracle.py), [verified Windows SDK snapshots](SDK_EVIDENCE_SNAPSHOTS_374.md) and [#378][pr378] hosted oracle regression coverage. | The Windows verifier's snapshot contract does not automatically cover all reader call sites. Current `sdk_gap_corpus.py` still verifies an archetype then separately reads it; audit that caller and other residual fixture reads with their owners. No new oracle qualification or exploitability claim. |

**Do not combine receipts.** The [#378 native candidate][pr378] `0010cc52`
reported Linux and Windows CPU 140/140 each, macOS CPU 140/140 and Metal
150/150. The separate SDK suites had a measured-decoder skip on Linux and on
Windows; macOS SDK qualification was blocked. Final PR head `fcd68c6b` changed
one canonical-path test and had seven successful hosted workflows, not a
fresh native macOS run. Neither head is the December main revision above.

## Open gates and evidence required to close them

| Gate | Current observation | Close only with |
| --- | --- | --- |
| A10 — selected CUDA device and lifecycle | The [CUDA frontend](../src/cuda/filmscan3_cuda_frontend.cpp) and [transfer probe](../src/cuda/phase2a_transfer.cu) still contain literal device-zero queries. No matching lifecycle qualification was found. | Native selection/create/encode/destroy evidence that distinguishes the selected device from caller state. Check supported thread policy and caller-device restoration; use two different devices where available, otherwise retain that limit. Coordinate with #259 and the #371 owner. |
| A11 — enforceable aggregate | The live `rules/branches/main` response showed only `Publication privacy (all new commits)` under required status checks. [#440][pr440] documents routing; that is not a new required aggregate. | Review the stable job and its fail-closed routing for skipped/missing/failed constituents; a subsequent branch-rule decision is external to this PR. |
| A13 — Linux leak detection | The [standalone workflow](../.github/workflows/ci-standalone.yml) sets `detect_leaks=0` in the step which excludes macOS. Historical ASan/UBSan passes do not show LeakSanitizer ran. | Scoped native Linux success with leak checking enabled and a distinct intentional-leak control that fails for the expected reason. |
| A14 — reproducible CI | Standalone has explicit read permission and a timeout, but still uses Action version tags. This is partial, not repository-wide closure. | Review action pins, least privilege and finite job bounds per workflow; prove unchanged intended routing and retain owner-controlled compute policy. |
| Native CPU / GPU | Historical native Windows/macOS CPU and Metal execution exists. Selected-device CUDA, scoped native Vulkan and direct NEON evidence must be tied to the precise candidate and contract. | Platform, backend and tested source identity; distinguish toolkit build, actual hardware execution and CPU fallback; keep per-case skips visible. This index does not supersede #362/#367/#371 owner receipts. |
| A15 — external/product | Public synthetic evidence, regular FFmpeg decode, private-corpus provenance, and normative conformance answer different questions. | Separate verdicts for qualified-decoder pixel correctness, GoPro bidirectional compatibility, original retained-evidence provenance, long-sequence/timebase behavior, native backend capability and edition/part-specific VC-5 conformance; follow the [validation contract](VALIDATION_CONTRACT.md). |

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

[pr365]: https://github.com/louis-0hrs/HyperCine/pull/365
[pr366]: https://github.com/louis-0hrs/HyperCine/pull/366
[pr368]: https://github.com/louis-0hrs/HyperCine/pull/368
[pr378]: https://github.com/louis-0hrs/HyperCine/pull/378
[pr440]: https://github.com/louis-0hrs/HyperCine/pull/440
[plan]: https://github.com/louis-0hrs/HyperCine/issues/364#issuecomment-7551069716
