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
