# Issue #34 S4 — surface/ownership seam receipt

Date: 2026-12-24 (UTC). Lane: Windows x86_64 CPU/Python (scheduled
`wochentags` run). Scope: only **S4** from the 2026-12-13 slice plan on
[issue #34](https://github.com/louis-0hrs/HyperCine/issues/34): the internal
typed surface/ownership seam without SDK headers. This document records the
measured receipt; it adds no codec, GPU or public-API rule.

## Exact identities

- Base `main` / branch creation point: `5179ac72da776a35b9171cc4d56ea5d062d1294b`,
  tree `c71b548d9d78b2d4e713013d56f1e98bdf1b853c`.
- Branch: `test/issue34-s4-surface-ownership-20261224`.
- Code commit (tested head): `9a452674d3423609499c030038ba7a07005db126`, tree
  `511842ccfb4d8d2096595241275bfd8c0c3549b1`; one commit, eight files,
  +1070/−1; author and committer `hypercine-agent`.
- `git diff 5179ac7..9a45267 -- include/` is empty;
  `git diff 5179ac7..9a45267 -- src/cuda/ src/metal/ src/vulkan/` is empty;
  `git diff 5179ac7..9a45267 -- upstream/` is empty and
  `git status --porcelain upstream/` is empty.
- Files (SHA-256 over the working file / Git blob at `9a45267`):
  - `CMakeLists.txt`: `6129fe41e9a22a4fe440bb0b5e8a1655eb9e8b845c734e67e79d1d19fcda1ee5`
    / `6d37888341d548399eb6031db2707d6d15ef2044`
  - `ci/run_standalone.py`: `8d19e4e3dea5abf08316c6606b5c4934a0a9e52b5d4ecc446f9e12075266a068`
    / `2b8e4f10e1f5e388fac707db0412ec1d83815cf7`
  - `ci/test_standalone_gate.py`: `9a0efab957c3c436248d3c1aed9e4493a6ec2b0eca64af4bc62754d55edff24f`
    / `f1db76aaab9ddf40a8b864db55fb2762c9354020`
  - `docs/architecture/MEDIA_SURFACE_OWNERSHIP.md` (new): `5c845e5b3547c04eb32bc231997148365aa2e0dd5b1b2933670194daf4a8eb6b`
    / `1658e47405ab17131d3f1094ee4da0fbe9c29226`
  - `src/core/media_surface.h` (new): `f902a6ca77cf59e34aec0cf35d56e17e03c6992bb83d1dc0e8a462d28697ac5d`
    / `d108e2b6b39d70e4718448258f00610c47be6fa6`
  - `src/core/media_surface.cpp` (new): `090d3826b735596d5a90c883a66630fe6f06c60682151982385cbf5bb87de846`
    / `6256d67249214671e651b03e61c3a9108d7775b7`
  - `tests/encoder_capability/test_media_surface_contract.cpp` (new):
    `7d97e2f298ce1a14063bd96f6d31c68293515951a0ac7e933f69b0f3fca3ee76`
    / `bd24bef3d323c6662263e13a9063032ef42ec99c`
  - `tests/test_media_surface_include_boundary.py` (new): `31ef549929c84e1a7d0ced9bb73422828dd87ae01aa399a8aa6853fd0b1b4093`
    / `7f40d72d95368afcaeab4ef999f73325a01cd2ba`

## What was delivered

1. `src/core/media_surface.h` / `src/core/media_surface.cpp` (compiled into
   `hypercine_standalone`) add the internal SDK-free seam:
   - `FrameSurfaceDescriptor` plus `ValidateSurfaceDescriptor` and
     `DeviceIdentity` / `ConfirmedDeviceIdentity` / `SameConfirmedDevice`.
     A device identity matches only when both sides are confirmed and agree on
     backend, vendor id, device id and driver version; two identical
     unconfirmed identities never match.
   - Move-only `SurfaceHandle` with deleted copy operations, private owner
     token and captured release function; `Adopt` validates the descriptor and
     refuses a null owner or release function.
   - For internal detail, `PlanSurfaceHandoff(source, destination)` returns
     `DirectHostAccess` for host→host, `ZeroCopySameDevice` only on a confirmed
     same-device match, and a named `ExplicitStagingCopy` (`host-to-device-staging`,
     `device-to-host-staging`, `device-to-device-staging`,
     `unconfirmed-device-staging`) for every other compatible handoff. Format
     mismatch, geometry mismatch, insufficient destination extent and invalid
     descriptors are `Refused`.
   - `SurfaceHandoffLog::Record` rejects an unnamed or zero-byte staging copy
     and a non-copy plan that names a staging buffer;
     `PlanAndRecordSurfaceHandoff` plans and records in one step, including
     refusals.
   No device probe, device allocation or copy kernel is implemented.
2. `docs/architecture/MEDIA_SURFACE_OWNERSHIP.md` documents the descriptor,
   ownership handle, handoff decision matrix, logging rule and include
   boundary.
3. `tests/encoder_capability/test_media_surface_contract.cpp` (5 contract
   groups: descriptor validation, device identity rules, move-only handle
   ownership, handoff matrix incl. determinism, logging) and
   `tests/test_media_surface_include_boundary.py` (7 tests: scan of every
   `include/hypercine/` header and the seam sources for SDK includes, no
   public exposure of seam identifiers, comment-ignoring planted
   `<cuda.h>`/`<d3d12.h>`/`Metal/Metal.h`/`libavcodec/avcodec.h` controls,
   planted header in a scratch public tree, doc binding) are registered as
   `media_surface_contract`, `media_surface_include_boundary_contract` and
   `media_surface_include_boundary_contract_optimized` in the standalone
   `REQUIRED` inventory and `REQUIRED_COMMAND_SPECS` (143 bindings), and
   mirrored in `ci/test_standalone_gate.py` (count assertion and
   required-registration guard).
4. No public header, CUDA/Metal/Vulkan source, kernel, benchmark, workflow or
   frozen `upstream/` change.

## Tests on exact head `9a45267` / tree `511842c`

Windows 11 Pro x86_64, 16 logical CPUs, CPython 3.12.10, MSVC 19.44,
CMake/CTest 3.31.12, Ninja 1.13.2, FFmpeg 9.0.2; Release; build directory
outside the repository at a short path.

- Standalone configure (`HYPERCINE_BUILD_STANDALONE=ON`, upstream OFF, tests ON,
  benchmarks OFF, CUDA/Metal/Vulkan OFF, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`
  with the locally configured FFmpeg/ffprobe named by the variables not
  published here, `CMAKE_EXPORT_COMPILE_COMMANDS=ON`): configure exit 0, build
  exit 0, 210 CTests registered.
- Python contracts on the working tree: new boundary contract 7/7 OK in normal
  and `-O` mode; `ci/test_standalone_gate.py` 72 tests OK.
- Focused CTest `-R media_surface`: **3/3 passed**, 0 failed
  (`media_surface_include_boundary_contract` 0.95 s,
  `_optimized` 0.92 s, `media_surface_contract` 0.29 s).
- Full serial strict standalone gate via `ci/run_standalone.py --build-dir
  <outside> --system Windows --machine x86_64`: **PASS, 210 registered / 210
  passed / 0 failed / 0 skipped**, `ctest_parallel_jobs: 1`, total
  2745.58 s, exit 0. `scalar_original_stage_replay: NOT_RUN`;
  `windows_binaries: NOT REQUIRED` (versioned manifests/fixtures, optional
  corpus separate). In that run `media_surface_include_boundary_contract`
  1.24 s, `_optimized` 0.99 s, `media_surface_contract` 0.27 s.
- Additional SDK-mode configure (`HYPERCINE_BUILD_STANDALONE=OFF`,
  `HYPERCINE_BUILD_UPSTREAM=ON`, tests ON, benchmarks OFF, CUDA/Metal/Vulkan
  OFF, 122 CTests registered): `public_header_c` 0.17 s,
  `public_header_cpp` 0.12 s and `upstream_off_configure_contract` 127.97 s
  passed, 3/3. `cpu_isa_include_boundary_contract` is registered only for
  Linux x86 GCC/Clang and is therefore **NOT_RUN** on this Windows host, not
  PASS.
- Five negative controls applied to the real files and reverted
  SHA-256-identical:
  1. `ConfirmedDeviceIdentity` ignoring `confirmed` → contract failed
     (`unconfirmed CUDA identity confirmed`).
  2. `SameConfirmedDevice` ignoring confirmation → failed
     (`unconfirmed identity matched a confirmed device`).
  3. `SurfaceHandoffLog::Record` accepting an unnamed staging copy → failed
     (`unnamed staging copy was accepted`).
  4. boundary scanner dropping `cuda`/`vulkan` tokens → 2 failures in the
     planted-match and public-header tests.
  5. document dropping `unconfirmed-device-staging` → doc-binding test failed.

Safe log hashes (SHA-256): strict gate log
`c08ae6081dddf404d1944b654b232e46244333aa5e4db83c277345ddf127fa98`;
focused CTest log
`5aadeefbb1d500399b100c51ca485cd6799ba441c9f50d98e982f687d54f4005`;
SDK-mode CTest log
`4131976d082920bddc72a0bad116576e45e0fde70bcaef994b2ae0584cfc81c2`.

## Limits and next action

This slice is a planning and ownership seam only: it executes no GPU
operation, measures no timing (S7), opens no CUDA/Metal/Vulkan backend (S5),
and makes no product, quality or SMPTE VC-5/GoPro claim. Host attention:
independent exact-head review of the Draft PR at `9a45267` / `511842c` plus
this docs-only receipt; keep Draft, no merge or Ready transition before that
review.

## Review fix — F1/F2 on head `3f80a41`

Date: 2026-12-24 (UTC). Lane: Windows x86_64 CPU/Python (scheduled
`wochentags` run; continuing the IN_PROGRESS claim at
[issue #34 comment 8026181136](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-8026181136)).
This section responds only to the independent review of `0f23eef` at
[PR #728 review 6492803472](https://github.com/louis-0hrs/HyperCine/pull/728#pullrequestreview-6492803472).
The sections above remain the historical author receipt for `9a45267` /
`0f23eef`.

### Exact identities

- Base `main` / merge base: unchanged at
  `5179ac72da776a35b9171cc4d56ea5d062d1294b`; branch
  `test/issue34-s4-surface-ownership-20261224`.
- Reviewed parent: `0f23eefb4fb703f6bea9b8d48151ea74eb3fd802`, tree
  `9b029e21d40c6a513b4664c9805f9921b66dd394`.
- Fix commit (exact tested head):
  `3f80a41a055ab8a69d3c2776b583b9705b02e91c`, tree
  `09c096c6b8f3c75f7a30f444c2c5d22ca2cae074`; one commit, four files,
  +183/−24; author and committer `hypercine-agent`.
- `git diff 5179ac7..3f80a41 -- upstream/ include/ src/cuda/ src/metal/
  src/vulkan/` is empty and `git status --porcelain upstream/` is empty.
- Changed files (SHA-256 over the working file / Git blob at `3f80a41`):
  - `src/core/media_surface.cpp`: `deb3ddae70de470d9c09134ce67ad339fe857732115002bf093dea4c31e78b6a`
    / `347e2a67da20e64daf322c6a3b56a2e83b85a891`
  - `src/core/media_surface.h`: `d48bd371526c2e45e2c6cfc8b08570917a3d9cded4efc4941bd92249e908e6ef`
    / `f4cd58e2b5868c941ba9c6e2262c0ace0fe46f86`
  - `tests/encoder_capability/test_media_surface_contract.cpp`:
    `28669261a839ff45eea501fc09ee85e3844bff28732799223e5acbb13d2c9dfe`
    / `e4332b9ad3f976c917953ec71fa0b2ae58027e71`
  - `docs/architecture/MEDIA_SURFACE_OWNERSHIP.md`:
    `84a57222bb2f782337dfda11dc13d7be9796a6c1297484a556a75e9d346644a7`
    / `b50d6d41886e5e9f06cba30fcaea48a8b0da5876`

### Findings addressed

- **F1.** `ValidateSurfaceDescriptor` now accepts a `DeviceBuffer` only for
  `SurfaceBackend::Metal`, `Cuda` or `Vulkan` and returns
  `unknown surface device backend` for any other value; `ConfirmedDeviceIdentity`
  switches over the same three backends and returns false for `Cpu` and for any
  out-of-range value. `SameConfirmedDevice` therefore never matches two
  fabricated unknown-backend identities. New contract cases refuse backend
  values `0` and `99` with `confirmed=true` and `confirmed=false`, accept valid
  `Metal`/`Vulkan` descriptors and confirmed `Metal`/`Cuda`/`Vulkan` identities,
  and assert the planner returns `Refused / InvalidSurface` (never
  `ZeroCopySameDevice`) for unknown-backend self-handoffs and cross handoffs.
- **Non-blocking log observation closed.** `SurfaceHandoffLog::Record` now
  rejects an unknown handoff kind or reason (`std::logic_error`) instead of
  recording a forged plan as a non-copy decision; contract cases refuse forged
  `kind=99` and `reason=99` and assert the log is unchanged.
- **F2.** The contract now pins width-only (`1920x1080` → `1280x1080`) and
  height-only (`1920x1080` → `1920x720`) geometry mismatches with a destination
  extent equal to the source, plus a device height-only mismatch; and a
  live-target move assignment that must release the overwritten owner exactly
  once (release count 2 → 3), retain the incoming owner (next `Reset` → 4),
  and not release again on a second `Reset` or destruction.
- `docs/architecture/MEDIA_SURFACE_OWNERSHIP.md` states the explicit backend
  list, the log enum rule and the direct-include scope of the scanner.

### Tests on exact head `3f80a41` / tree `09c096c`

Windows 11 Pro x86_64, 16 logical CPUs, CPython 3.12.10, MSVC 19.44,
CMake/CTest 3.31.12, Ninja 1.13.2, FFmpeg 9.0.2; Release; build directory
outside the repository at a short path.

- Full standalone build: exit 0, 210 CTests registered.
- `test_media_surface_contract.exe`: `MEDIA-SURFACE PASS checks=5`, exit 0.
- Python boundary contract on the working tree: **7/7 OK** normal (1.106 s)
  and **7/7 OK** `-O` (0.571 s).
- `ci/test_standalone_gate.py`: **72 tests OK** (22.909 s).
- Focused CTest `-R media_surface`: **3/3 passed**, 0 failed (2.81 s total).
- Full serial strict standalone gate via `ci/run_standalone.py --build-dir
  <outside> --system Windows --machine x86_64`: **PASS, 210 registered / 210
  passed / 0 failed / 0 skipped**, `ctest_parallel_jobs: 1`, total
  2645.03 s, exit 0. In that run
  `media_surface_include_boundary_contract` 1.03 s, `_optimized` 0.92 s and
  `media_surface_contract` 0.28 s. `scalar_original_stage_replay: NOT_RUN`;
  `windows_binaries: NOT REQUIRED` (versioned manifests/fixtures, optional
  corpus separate).
- Nine red/restore mutation controls at `3f80a41` (each file restored
  byte-identically; `media_surface.cpp` SHA-256 after restore
  `deb3ddae...78b6a`, baseline contract PASS again):
  1. N1 `ConfirmedDeviceIdentity` back to `confirmed && backend != Cpu` → RED
     (`unknown backend 99 with confirmed=true accepted as confirmed device`).
  2. N2 `ValidateSurfaceDescriptor` accepts any non-CPU backend → RED
     (`confirmed device buffer with unknown backend 99 accepted`).
  3. N3 `Record` drops unknown-kind rejection → RED
     (`unknown handoff kind 99 was accepted`).
  4. N4 `Record` drops unknown-reason rejection → RED
     (`unknown handoff reason 99 was accepted`).
  5. M7 height comparison removed (previous survivor) → RED
     (`height-only geometry mismatch: wrong kind`).
  6. M8 `Reset()` removed from move assignment (previous survivor) → RED
     (`move assignment over a live handle did not release the overwritten owner once`).
  7. M16 width comparison removed → RED
     (`width-only geometry mismatch: wrong kind`).
  8. M17 `SameConfirmedDevice` drops identity confirmation → RED
     (`two identical confirmed unknown-backend 99 identities matched`).
  9. M18 `Record` accepts an unnamed staging copy → RED
     (`unnamed staging copy was accepted`).

Safe log hashes (SHA-256): strict gate log
`47d259b9d0b35e8a81c8ab48e21302aafd77ee058f657fc5377069df685a6c49`;
mutation log
`6529bbbd68ff8bdaf0d5e41ed2268c34e9e9938314f82ced043fa0209e369b00`;
full build log
`f601ae3e49d5135240cbd1f02c69a02febf91d0392af9b6feb31ff02169b4030`.

### Limits and next action

The fix changes only the internal seam source, its contract and the
architecture doc. The SDK-mode configure trio re-run at `9a45267` was not
re-run for this internal source-only fix; Linux, macOS, CUDA/Metal/Vulkan and
the private corpus are NOT_RUN. This remains a planning and ownership seam
only, with no product, quality or SMPTE VC-5/GoPro claim. Next action:
independent exact-head review of Draft #728 at this head (fix `3f80a41` plus
this docs-only receipt); keep Draft, no merge or Ready transition.

## Forward-merge onto current main — head `ea36dd3`

Date: 2026-12-24 (UTC), same lane. After the fix and receipt push, GitHub
reported Draft #728 `CONFLICTING` because `main` had advanced from the branch
base. `origin/main` was forward-merged into the branch; the S4 source,
contract and architecture doc are byte-identical to `3f80a41`.

### Exact identities

- Merge commit: `ea36dd31aa2db51326ae8128df9149640e7ebd3f`, tree
  `312bc433d34896c4e61930331f1736d66f846299`; parents
  `d35b4007fd615042ec109c88e16b800e1a826e81` (previous branch head) and
  `1858d465adfa8b030f4ed5763f4883689408128d` (current `origin/main`);
  author and committer `hypercine-agent`.
- The only conflict was the `REQUIRED_COMMAND_SPECS` count in
  `ci/test_standalone_gate.py`; the resolved count is **144** (`main`'s 141
  bindings plus the three S4 `media_surface` bindings).
  `CMakeLists.txt` and `ci/run_standalone.py` auto-merged with both
  `filmscan3_cg709_neon` and the `media_surface` registrations present.
- S4 blobs unchanged from `3f80a41`:
  `src/core/media_surface.cpp` `347e2a67da20e64daf322c6a3b56a2e83b85a891`,
  `src/core/media_surface.h` `f4cd58e2b5868c941ba9c6e2262c0ace0fe46f86`,
  `tests/encoder_capability/test_media_surface_contract.cpp`
  `e4332b9ad3f976c917953ec71fa0b2ae58027e71`,
  `docs/architecture/MEDIA_SURFACE_OWNERSHIP.md`
  `b50d6d41886e5e9f06cba30fcaea48a8b0da5876`.
- `git diff 5179ac7..ea36dd3 -- upstream/ include/ src/cuda/ src/metal/
  src/vulkan/` is empty and `git status --porcelain upstream/` is empty.

### Tests on merged head `ea36dd3` / tree `312bc43`

Same Windows host and toolchain as above; 211 CTests registered.

- Full standalone build exit 0; `ctest -N` Total Tests: 211.
- Python boundary contract: **7/7 OK** normal (0.590 s) and **7/7 OK** `-O`
  (0.614 s).
- `ci/test_standalone_gate.py`: **72 tests OK** (22.989 s); binding count 144.
- Focused CTest `-R media_surface`: **3/3 passed**, 0 failed (2.50 s total).
- Full serial strict standalone gate via `ci/run_standalone.py --build-dir
  <outside> --system Windows --machine x86_64`: **PASS, 211 registered / 211
  passed / 0 failed / 0 skipped**, `ctest_parallel_jobs: 1`, total
  2599.41 s, exit 0. In that run
  `media_surface_include_boundary_contract` 0.95 s, `_optimized` 0.87 s,
  `media_surface_contract` 0.24 s and `filmscan3_cg709_neon` 0.34 s.
  `scalar_original_stage_replay: NOT_RUN`; `windows_binaries: NOT REQUIRED`.
- The nine red/restore mutation controls (N1–N4, M7, M8, M16–M18) were
  re-run on the merged head against the byte-identical S4 sources and all
  went red with the same diagnostic lines; `media_surface.cpp` was restored
  SHA-256 `deb3ddae...78b6a` identical, baseline `MEDIA-SURFACE PASS checks=5`.

Safe log hashes (SHA-256): merged-head strict gate log
`4b35ae0e2dc70cf782723d35cc71e520b83ebf04f2be6edad8c702e242849b03`;
merge-head full build log
`e896306870cda5da8921e17a74c364d706f06c1a43d717d0dc1a8f42e92003fc`;
mutation log (unchanged)
`6529bbbd68ff8bdaf0d5e41ed2268c34e9e9938314f82ced043fa0209e369b00`.

### Limits and next action

Same limits as the fix section: internal seam only, no GPU execution, no
product, quality or SMPTE VC-5/GoPro claim; SDK-mode trio, Linux, macOS,
CUDA/Metal/Vulkan and private corpus are NOT_RUN. Next action: independent
exact-head review of Draft #728 at this final head (fix `3f80a41`, receipt
`d35b400`, forward-merge `ea36dd3`, and this docs update); keep Draft, no
merge or Ready transition.

## Delta review fix — allocation/access-domain identity

Date: 2026-12-24 (UTC). Lane: Windows x86_64 CPU/Python (scheduled
`wochentags` run; issue #34 claim comment
[8037712269](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-8037712269)).
Scope: only the open blocking finding on Draft #728 from the independent
integration review delta at `d35b4007fd615042ec109c88e16b800e1a826e81`
([review 6494535281](https://github.com/louis-0hrs/HyperCine/pull/728#pullrequestreview-6494535281)):
`DeviceIdentity` carried only backend/vendor/device/driver metadata and
`SameConfirmedDevice` equated those descriptive attributes, so two distinct
physical adapters of the same model/driver or incompatible logical contexts on
one adapter planned `ZeroCopySameDevice`. The later head `5c0ed84` was a
docs-only receipt and forward-merge of main; it did not change that defect.

### Exact identities

- Fix commit (tested head): `dd3a732271fd2b5d33d6e0df075e37b90962b0d2`, tree
  `1f510c4ae1e22c8bcd456681acc83d19e84c4f93`; parent
  `5c0ed84a7fc3d76022634ffcd1fb1a4c29861717`; five files, +275/−35; author and
  committer `hypercine-agent`. Normal fast-forward push `5c0ed84..dd3a732`.
- `git diff 5c0ed84..dd3a732 -- include/ src/cuda/ src/metal/ src/vulkan/
  upstream/` is empty; `git status --porcelain upstream/` is empty.
- Files at `dd3a732` (LF-normalised SHA-256 / Git blob):
  - `src/core/media_surface.h`: `c5490a2b5142a00138fcca203b4cfbd8066e83639639d8df1adf3538cf940910`
    / `7c11bf233d5990a6c23e3c8b18485b97ec62ed16`
  - `src/core/media_surface.cpp`: `100d5d227ac28a370155ddc2079e96563ab9ee10eca57b7ec9bdbd21fbf2a099`
    / `58f3dcbed38febb80659fbb3085b4ddef27ba10b`
  - `tests/encoder_capability/test_media_surface_contract.cpp`:
    `b3fa1ad7fc7334443a13beb6ac294a0b39cebcaaf63ffeb393a354b1a6f06c10`
    / `05bf741627379fade4dc277384c4d2c0da6af3d6`
  - `tests/test_media_surface_include_boundary.py`:
    `8ca8fe41f2d8cc78940c2593ae14ece8e4e7add91d9496bf30b920363b9e4aed`
    / `a6ad8e646c6be8f5d15e80e6fd55946ea7eb4f22`
  - `docs/architecture/MEDIA_SURFACE_OWNERSHIP.md`:
    `7a6416ad3505ca565077e6cfaf312c3927752df1039ab3737fc152963dc9451c`
    / `407d52abaccc733474267b5276ce152a0214371d`
- No CMake/CTest registration or `REQUIRED_COMMAND_SPECS` change (211 CTests,
  144 bindings unchanged); the registry composition with #727 remains a
  separate forward-integration step.

### What changed

- New opaque, non-default `SurfaceAccessDomain { instance_token,
  context_token }` in `DeviceIdentity::access_domain`. Default (`{0,0}`) and
  partially filled tokens are invalid. Runtime-issued tokens are documented as
  nonzero opaque values unique per live physical instance and compatible
  logical context, never pointers or machine-specific identifiers, never
  persisted/published/logged; re-created contexts receive fresh tokens so
  stale and new tokens never match.
- New predicates `ValidSurfaceAccessDomain` and
  `CompatibleSurfaceAccessDomains`. `SameConfirmedDevice` now requires
  confirmed sides, matching descriptive backend/vendor/device/driver attributes
  and the same valid access domain; metadata agreement alone returns false.
- `PlanSurfaceHandoff` order is unconfirmed → descriptive attribute mismatch
  (`device-to-device-staging`) → access domain (`access-domain-staging`,
  new reason `AccessDomainStaging`) → zero-copy. Distinct instance tokens on
  identical metadata, the same instance with an incompatible logical context,
  and missing/partial identity despite `confirmed=true` all return the named
  staging copy and never `ZeroCopySameDevice`.
- `ValidateSurfaceDescriptor` refuses a host-linear descriptor that carries
  any access-domain token; a device buffer with a missing/partial domain stays
  valid and stages.
- The Python boundary contract now also guards the seam identifier
  `SurfaceAccessDomain` against public headers and binds the new document
  terms (`access-domain-staging`, `SurfaceAccessDomain`,
  `ValidSurfaceAccessDomain`, `CompatibleSurfaceAccessDomains`).

### Tests on exact head `dd3a732` / tree `1f510c4`

Same Windows host and toolchain as above; 211 CTests registered.

- `test_media_surface_contract.exe`: `MEDIA-SURFACE PASS checks=6`, exit 0
  (six contract groups: descriptor validation, device identity rules, access
  domain rules, handle ownership, handoff matrix, logging).
- Focused CTest `-R media_surface`: **3/3 passed**, 0 failed (3.92 s).
- Python boundary contract: **7/7 OK** normal (0.742 s) and **7/7 OK** `-O`
  (0.537 s).
- `ci/test_standalone_gate.py`: **72 tests OK** normal (23.444 s) and
  **72 tests OK** `-O` (22.263 s).
- Full serial strict standalone gate via `ci/run_standalone.py --build-dir
  <outside> --system Windows --machine x86_64`: **PASS, 211 registered / 211
  passed**, `ctest_parallel_jobs: 1`, total 2773.63 s, exit 0; in that run
  `media_surface_include_boundary_contract` 1.14 s, `_optimized` 1.04 s,
  `media_surface_contract` 0.27 s. `scalar_original_stage_replay: NOT_RUN`;
  `windows_binaries: NOT REQUIRED`.

### Causal mutation controls

Eleven single-rule mutants on `src/core/media_surface.cpp`, each rebuilt,
run, and restored; the file was restored byte-identically (SHA-256
`100d5d227ac28a370155ddc2079e96563ab9ee10eca57b7ec9bdbd21fbf2a099`), baseline
`MEDIA-SURFACE PASS checks=6`. All eleven are red:

- D1 planner removes the access-domain comparison (zero-copy on metadata only)
  → `identical metadata distinct instance token: wrong kind`
- D2 `CompatibleSurfaceAccessDomains` allows the default/invalid domain →
  `two default access domains matched`
- D3 drops the instance token comparison → `distinct instance tokens matched`
- D4 drops the logical context comparison → `incompatible logical contexts on
  the same instance matched`
- D5 `SameConfirmedDevice` drops the access-domain requirement → `identical
  metadata with a distinct instance token matched`
- D6 `ValidSurfaceAccessDomain` accepts the default domain → `default access
  domain accepted as valid`
- D7 host validation drops the access-domain refusal → `host-linear surface
  with a device access domain accepted`
- P1 `ConfirmedDeviceIdentity` drops the confirmed check (prior N1) →
  `unconfirmed CUDA identity confirmed`
- P2 planner drops the height comparison (prior M7) → `height-only geometry
  mismatch: wrong kind`
- P3 `SurfaceHandle::operator=` drops `Reset()` (prior M8) → `move assignment
  over a live handle did not release the overwritten owner once`
- P4 `Record` accepts an unnamed staging copy (prior M18) → `unnamed staging
  copy was accepted`

### Hosted checks on `dd3a732`

PR #728 remains OPEN/Draft, `MERGEABLE`/`CLEAN`; remote branch head /
`headRefOid` `dd3a732271fd2b5d33d6e0df075e37b90962b0d2`. The pull-request test
merge is `aad528bd933e7af129e5274f9bd313076ce61798` (parents
`dd2f9ddc228239050ef39e8495741867cb1f77eb` current `main` and `dd3a732`; tree
`fa70cf4a2cddd49e3e15d040e4ac3b2ce5182356`), which is not identical to the
head tree `1f510c4` because `main` advanced independently; the hosted runs
therefore execute current `main` plus this head. Checks: **14 success, 0
failed, 0 pending, 1 expected push-event skip** (`Installed privacy hooks
(Windows)`). Standalone full decode: Linux x64 ASan UBSan 211/211 passed, 0
failed/skipped (728.69 s), Linux x64 Release 211/211 (331.55 s), Windows MSVC
x64 Release 211/211; CPU Reference Windows 123/123; CUDA-ON Linux compile-only,
Linux CUDA-ON full build, CUDA-ON inventory, Quality state Linux/Windows,
RCA160 Python 3.9/3.12 and Publication privacy all SUCCESS.

Safe log hashes (SHA-256): strict gate log
`56b9f93e6574351f11f88615a018d032f71c689fa6e4e7d74ac5231991bd9052`;
mutation log
`fbe87fd7a4c31c3a34fabecf7e12296962d4b7b2a8a3ded138b4ff8b715755a4`;
full build log
`674b39f4427b82582ea33d216e97b72c37b7e3763576956a1381d15d5822ab99`.

### Limits and next action

Internal seam only, synthetic identities only; no GPU execution, device
probe, allocation or copy; no product, decoder, conformance or SMPTE VC-5 /
GoPro claim. Local SDK-mode configure trio and Linux/macOS native runs are
NOT_RUN; the ASan/UBSan evidence is the hosted Linux x64 ASan UBSan full
standalone job. Next action: independent exact-head review of Draft #728 at
the final head after this receipt commit on branch
`test/issue34-s4-surface-ownership-20261224`; keep Draft, no merge or Ready
transition.
