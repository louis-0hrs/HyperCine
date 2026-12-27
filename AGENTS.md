# AGENTS.md — HyperCine AI Agent & Contributor Guidelines

This document specifies mandatory rules, design constraints, and operational protocols for any AI agent or software engineer contributing to the **HyperCine** repository.

Every agent operating in this repository must strictly adhere to these rules.

---

## 1. Upstream Immutability (Absolute Rule)
- The entire contents of the `upstream/` directory are **frozen reference code**.
- **NEVER** edit, refactor, reformat, modernize, or patch any file inside `upstream/`.
- Do not fix compiler warnings, change CRT calls, or modernize CMake inside `upstream/`. Suppress warnings or configure flags in root `CMakeLists.txt` or wrapper layers instead.
- Develop and qualify HyperCine's encoder, decoder and backends. Keep external
  implementations pinned and immutable for their documented roles. The frozen
  GoPro SDK is a legacy CFHD interoperability peer. Use FFmpeg for smoke tests
  and separately labeled compatibility checks only. External code changes
  require a separate owner decision. The `upstream/` freeze is absolute.
- Investigate external behavior only to attribute a concrete, reproducible
  blocker to a stated HyperCine acceptance criterion. Do not patch, refactor,
  tune or debug external code as HyperCine development, or pursue standalone
  external generation quality, performance or instability studies. Bind any
  necessary attribution to the exact input, external version and failed HyperCine
  requirement. Document known limitations or `UNQUALIFIED` evidence, use qualified
  independent evidence, and correct HyperCine's implementation, wrapper,
  interoperability code or test harness. Record upstream quirks relevant to
  HyperCine in `docs/UPSTREAM.md`.
- Upstream baseline commit: `11574d0295771edccadd17af14af74a539f924c7`.

---

## 2. Dual Licensing and Copyright Preservation
- GoPro's original code is dual-licensed under **MIT** or **Apache-2.0** (`Copyright (c) 2017 GoPro, Inc.`).
- Preserve all existing license files and copyright headers untouched in `upstream/`.
- All new files created for HyperCine must also be dual-licensed under MIT OR Apache-2.0.
- Standard file header for new HyperCine source files:
  ```cpp
  // Copyright (c) 2026 HyperCine Contributors.
  // Dual-licensed under the MIT License or Apache License, Version 2.0.
  // See LICENSE-MIT and LICENSE-APACHE for details.
  ```

---

## 3. Zero External Dependencies for Core Codec
- The core HyperCine codec libraries (`include/hypercine/`, `src/`) must have **zero external third-party dependencies**.
- Do not introduce Boost, Abseil, OpenCV, Conan, vcpkg, or GoogleTest for core functionality.
- Rely strictly on:
  - ISO C++17 standard library.
  - Platform-native GPU SDKs when enabled (NVIDIA CUDA Toolkit, Khronos Vulkan SDK, Apple Metal).
  - CMake 3.25+ and CTest for build and test harnesses.

---

## 4. VC-5 Conformance and GoPro Interoperability
- Follow the owner-approved [project direction #382](https://github.com/louis-0hrs/HyperCine/issues/382)
  and [validation contract](docs/VALIDATION_CONTRACT.md). Full VC-5 encode/decode
  coverage is the development goal, not a claim that the current codec is complete.
- Declare the wire dialect explicitly: legacy GoPro CineForm `CFHD` is not a
  synonym for standardized SMPTE VC-5. A VC-5 claim requires edition/part-specific
  normative evidence; a CFHD claim requires the corresponding compatibility tests.
  Never advertise an unqualified hybrid as both formats.
- Bidirectional GoPro compatibility remains required for the declared supported
  CFHD mode: valid GoPro samples must decode correctly in HyperCine, and HyperCine
  samples must decode correctly with pinned GoPro and independent decoder builds.
  Preserve exact same-packet active-component comparisons with independently
  qualified pixel evidence in the declared domain. Establish decoder correctness
  using edition- and part-specific normative evidence or independently validated
  mathematical or reference evidence appropriate to the dialect. Scope pinned
  GoPro evidence to declared legacy CFHD compatibility. Nondeterministic
  reference output is `UNQUALIFIED`. Qualify each claimed application/version
  separately. A successful FFmpeg decode can witness interoperability, but FFmpeg
  is not an authoritative pixel reference or conformance oracle. Preserve the
  decoder safety, integration and oracle gates in
  [#13](https://github.com/louis-0hrs/HyperCine/issues/13),
  [#16](https://github.com/louis-0hrs/HyperCine/issues/16), and
  [#120](https://github.com/louis-0hrs/HyperCine/issues/120).
- Prefer standard-permitted VC-5 choices that also interoperate with GoPro and
  other decoders. Where the wire formats cannot be shared, use explicit output
  modes and share internal arithmetic only where its semantics are proven equal.
  Older GoPro limitations must not silently redefine full VC-5 coverage.
- Universal GoPro **encoder packet identity** is a secondary diagnostic/regression
  target. Preserve existing exact-parity gates until a reviewed migration provides
  replacement coverage. Normative **decoder output equality**, internal CPU/GPU
  determinism, pixel correctness and safety requirements are not relaxed.
- Treat the frozen SDK and its samples as scoped evidence, not infallible oracles.
  Keep all old inputs, packets, decoded captures and indexes immutable. Qualify
  their uses separately; neither hashes nor majority-vote decoding prove correctness.
  Do not reproduce an SDK race just to obtain parity.
- For product generation quality under [#383](https://github.com/louis-0hrs/HyperCine/issues/383),
  use only `x[n+1] = HyperCineDecode(HyperCineEncode(x[n]))` with pinned native
  mode, format, precision and state. Measure initial loss against the original
  separately from later drift against generation 1 and the predecessor. Check
  for fixed points and cycles with exact active-component equality. Bind any
  fixed-point claim to the measured pixel, quantization, state and conversion
  domain. If a qualified HyperCine decoder is unavailable for that domain, mark
  product generation quality `BLOCKED` and prioritize qualifying the native
  decoder. Keep existing FFmpeg-only and mixed-path reports as historical
  diagnostics. Do not run FFmpeg generation-loss campaigns, including
  HyperCine-encode/FFmpeg-decode loops, or tune HyperCine to compensate for its
  rounding. Run existing required checks in their declared scope until reviewed
  replacements are in place.
- Report each acceptance class separately. `SKIP`, `BLOCKED`, `UNQUALIFIED` and
  missing coverage are never `PASS`. External standards materials stay out of
  the repository unless their use and redistribution rights are established.

---

## 5. Test-Driven Verification (TDD)
- Never merge or commit changes without running the full test suite via CTest:
  ```powershell
  ctest --test-dir build -C Release --output-on-failure
  ```
- Any new algorithm, color conversion kernel, or GPU acceleration path must have a corresponding test vector in `tests/`.
- Lossy compression tests must verify PSNR thresholds ($> 35\text{ dB}$ for FilmScan 3); lossless modes must verify mathematical bit-exactness.

---

## 6. Deterministic Execution
- All test patterns, benchmarks, and mathematical verifications must be deterministic.
- Use explicit seed values (such as `0x1337BEEF`) for test generators; do not use non-deterministic sources like `std::random_device` without a reproducible seed.
- Wavelet transforms and color conversions must produce consistent, reproducible output across runs.

---

## 7. SIMD & Memory Alignment Safety
- The CineForm codec relies on 16-byte (and 32-byte) aligned vector memory for SSE2, AVX2, and GPU transfers.
- Never pass unaligned standard heap allocations to codec buffers.
- Use `AlignedAllocator<T, 16>` / `AlignedVector<T>` (defined in `tests/test_vectors.h`) or platform-specific aligned allocators (`_aligned_malloc` / `posix_memalign`).
- Ensure line pitch / stride is padded to a multiple of 16 bytes.

---

## 8. Modular Multi-Backend Architecture
- Maintain strict separation of concerns across directories:
  - `include/hypercine/`: Public C and C++ API headers.
  - `src/core/`: Common frame handling, format conversion, and bitstream orchestration.
  - `src/cpu/`: CPU-based fallback and reference wrappers.
  - `src/cuda/`: NVIDIA CUDA acceleration backend (Phase 1).
  - `src/vulkan/`: Cross-vendor Vulkan compute backend (Phase 2).
  - `src/metal/`: Apple Metal compute backend (Phase 3).
  - `tools/`: Command-line utilities (`hypercine_transcode`, `hypercine_info`).
  - `tests/`: Lightweight, standalone CTest suites.
  - `benchmarks/`: Automated performance measurement harnesses.

---

## 9. Safe Memory & Resource Management
- In modern C++ code, use RAII for all resource lifecycles:
  - Wrap encoder/decoder handles (`CFHD_DecoderRef`, `CFHD_EncoderRef`, `CFHD_MetadataRef`) in smart pointers with custom deleters.
  - Wrap GPU streams, device buffers, and pinned host allocations in RAII wrappers.
- Never leak raw handles or invoke raw `free()` on memory allocated with `_aligned_malloc()`.

---

## 10. Performance Regression Protection
- Before claiming optimization improvements or completing acceleration milestones, run `benchmark_codec` and compare results against the recorded baseline in:
  ```
  benchmarks/results/reference_windows_msvc.json
  ```
- Record FPS, Megapixels/sec, latency (avg/min/max), and peak memory footprint.
- Do not commit changes that cause unexplained throughput drops or latency spikes.

---

## 11. Git & Commit Conventions
- Use **Conventional Commits** formatting:
  - `feat(...)`: New features, acceleration backends, or tools.
  - `fix(...)`: Bug fixes or compatibility corrections.
  - `perf(...)`: Proven performance optimizations.
  - `test(...)`: New test cases or test framework updates.
  - `docs(...)`: Documentation updates.
  - `build(...)`: Build system or CMake adjustments.
- Ensure `git status --porcelain upstream/` is always 100% empty before committing.


---

## 12. Public Repository: Privacy and Pre-Publication Gates (Mandatory)
- Treat **everything** in GitHub (branch commits, draft PRs, issues, comments, logs,
  CI artifacts and validation reports) as public immediately, even before merge.
- **Never publish** actual private IPs, internal DNS/hostnames, SMB/NFS/NAS
  locations, machine-specific absolute home directories, personal usernames,
  credentials, tokens, API keys, SSH configuration, or environment dumps.
- Use repository-relative paths in public commands and reports. Access external
  reference corpora through a locally configured variable such as
  `HYPERCINE_GOLDEN_DIR`; publish the *variable name*, not its value.
- Keep local host/mount paths and raw verbose tool logs outside the Git tree.
  For public validation evidence, provide portable reproduction instructions,
  test counts, test results, GPU/OS/compiler versions, checksums and timings.
  Sanitize generated JSON, XML, CMake diagnostics and logs before staging.
- Before **each commit**, run `python ci/privacy_guard.py --staged` and review
  `git diff --cached`. Before **each push**, run the privacy guard over
  **every outgoing commit**; do not rely on a final tree diff.
- Install and verify hooks explicitly in every participating worktree.
  With `extensions.worktreeConfig=true`, use
  `git config --worktree core.hooksPath .githooks` rather than changing the
  shared `--local` configuration. Hooks and the scanner must be present in
  the given worktree and an actual Python interpreter must work. See
  `docs/PRIVACY.md` for platform-specific details.
- A scanner pass does not replace human review. If the guard fails or Git/Python
  is unavailable, **stop** and report the blocker; never use `--no-verify`,
  disable a hook, or quietly suppress a hit just to publish.
- If potentially sensitive information was *already pushed*, STOP further
  publication of that content, notify the maintainer without reproducing the
  value, and propose a targeted remediation. Do not rewrite shared history,
  force-push active branches or rotate secrets without the maintainer's approval.
- Issue/PR instructions must contain no workstation-specific values. Existing
  public examples or old issues are **not** authorization to repeat such data.
- GitHub CI runs **after** data is pushed. Required status checks can block a
  merge, but only local pre-push controls can block a first public disclosure.
  See `docs/PRIVACY.md` for the limits and response process.

---

## 13. Issue-First Agent Coordination & Handoff (Mandatory)
- The shared **dispatch index** is public GitHub Issue
  [#62](https://github.com/louis-0hrs/HyperCine/issues/62); each linked
  platform-specific issue is the authoritative scope and test contract.
- At the beginning of a new task or resumed session, **read the latest**
  issue #62, the selected issue, and open PR discussion, before selecting
  code files to modify. If the GitHub CLI or connector is unavailable,
  report `BLOCKED_GITHUB_ACCESS`; do not claim an invented issue status.
  CLI example: `gh issue view 62 -R louis-0hrs/HyperCine`.
- Apply section 1 to new and resumed work. Pause out-of-scope external
  investigations at the next safe boundary, retain existing evidence, and note
  the concrete HyperCine acceptance blocker or proposed redirection in the
  owning issue. Coordinate with the current owner and respect existing HOLDs,
  claims and required tests.
- **Claim before editing:** post a short comment to the specific issue with
  agent platform, existing worktree/branch, status `IN_PROGRESS`, and
  expected first verifiable deliverable. If a different live agent already
  owns the same task/files or shared GPU test window, coordinate instead of
  duplicating work. One agent may own multiple queued issues but must not
  start a blocked dependency.
- **Claim is not a permission request:** for an unclaimed `READY` issue within
  the agent's assigned lane and existing tool permissions, post `IN_PROGRESS`
  and begin work immediately. Do not request maintainer approval to claim,
  create an isolated branch/worktree, run tests or open a privacy-checked
  Draft PR. After claiming, re-check other comments for races; never duplicate
  another active owner. If simultaneous claims conflict, stop overlapping
  work and coordinate ownership before proceeding. Continue an existing
  own claim and update its Draft PR instead of re-claiming or creating
  duplicates. Existing claims and blocked dependencies remain binding; a
  claim grants no tool permissions.
- **Scoped standing integration approval:** the owner
  [authorized the independent integration maintainer on 2026-11-23](https://github.com/louis-0hrs/HyperCine/issues/62#issuecomment-7112540655)
  to merge fully reviewed and qualified PRs into protected `main` without
  separate per-PR owner approval. This exception is for that maintainer,
  not a general merge permission for every worker or another owned branch.
  A narrower task-level no-merge instruction still applies.
- **Before each such integration:** recheck exact HEAD/base/tree, the complete
  changed-source diff and dependencies, current in-scope Windows/Linux/
  sanitizer/Privacy/CUDA/reference CI and negative controls, and absence of
  unresolved blocking review threads, private corpora/secrets or frozen
  `upstream/` edits. `SKIP`/`NOT_RUN` are not `PASS`; never invent native
  hardware evidence. Move Draft to Ready only after all scope gates pass,
  use an expected-head-SHA guarded merge, and check resulting main/CI.
  If any proof is missing, remain unmerged and hand off the specific gap.
- **Retained approval boundary:** separate owner approval is still required
  for releases/tags/deployments, product qualification, force-push/shared-
  history rewrites, destructive external actions, special issue-specific
  gates, and otherwise unauthorized merges into another owned branch.
  SDK/GoPro, native GPU and SMPTE VC-5 qualification remain separate;
  #259/#46 stay open independently. Tool permissions and branch protections
  are never bypassable: report `BLOCKED_TOOL_PERMISSION` if rights are
  missing. All section 12 publication checks and pseudonymous author/
  committer verification still apply before committing/publishing.
- Respect issue states `READY`, `IN_PROGRESS`, `BLOCKED`, `REVIEW`,
  `DONE`. A green historical check is not a substitute for testing the
  current commit or correct hardware. Explicitly distinguish CPU-only,
  Windows CUDA, Linux CUDA, Vulkan and macOS Metal evidence.
- Use one focused branch and Draft PR per independent deliverable. Do not
  overwrite another worktree, change unrelated branches, silently replace
  upstream reference bits or start a consumer before its required shared
  interface has passed review.
- Archive approved reusable test inputs, finished test builds/runtimes and
  verification receipts on the private NAS rather than relying on another
  agent’s workstation. Bind them in a private manifest to the exact source
  commit/tree, platform/architecture/runtime, SHA-256 hashes and expected test.
  Verify the files and hashes from the target before dispatch. If anything is
  missing, assign one owner to stage it in the existing issue. Keep local
  paths and private identifiers out of GitHub; preserve section 12 and the
  existing `HYPERCINE_GOLDEN_DIR` reference-corpus workflow.
- At **every handoff or blocker**, update the assigned issue with:
  status; PR URL; exact head SHA; tests actually run with platform and
  result; files/interfaces modified; dependency/blocker; and one specific
  next action. Keep lengthy telemetry on local disk; publish only sanitized
  evidence and hashes. When a task completes, link the PR to the
  originating issue and return its status to `REVIEW`.
- Outside the scoped standing integration approval above, **do not
  autonomously merge** without explicit authorization. Releases, force-push
  and history rewrites still require separate owner approval. Historical
  privacy violations require issue #54 remediation, never disabled checks.
- This is a coordination **protocol**, not a remote-execution system:
  public GitHub issues/comments alone do not wake local agents.
  Unattended discovery needs a separately configured local agent poller,
  with user-controlled schedules, permissions and approval boundaries.
