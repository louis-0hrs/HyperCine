# Issue #34 S5 — native CUDA backend proof, fail-closed

Date: 2026-12-25. Lane: Windows x86_64 CPU/MSVC+Python and native NVIDIA Tesla
M4 / CUDA 12.8 (scheduled `wochentags` run). Scope: slice **S5** ("Genau ein
echter GPU-Backend-Beleg (CUDA), fail-closed") of the 2026-12-13 slice plan on
issue #34. This adds one GPU-required native backend-proof gate and its source
mirror guard; it changes no production codec, admission or selection rule, no
CPU baseline, no workflow and no frozen `upstream/`. S4 Draft #728 and S6 Draft
#727 are untouched.

## Exact identities

- Slice-plan anchor: issue #34 comment
  [7679452842](https://github.com/louis-0hrs/HyperCine/issues/34#issuecomment-7679452842).
- Base `main`: `dd2f9ddc228239050ef39e8495741867cb1f77eb`, tree
  `9d1a95b6bba7f5bb2382f11b0ca66b1ac2fc5aa1`.
- Code commit: `09ffa1dc3519ea26a6e22229471d8e687177ca2e`, tree
  `2e26dff7bb51ba57e6875b80eab4376f0e13fc88`; author and committer
  `hypercine-agent <248477380+louis-0hrs@users.noreply.github.com>`.
  Three files, `+418/-0`:

| File | Blob | LF SHA-256 |
| --- | --- | --- |
| `CMakeLists.txt` | `3bbc209dee9de780d2df569d7bec226a64a1eda6` | `43259865b49737cb309681dd5ca8c272da9c72ed2e5e9f76a2f655a5f8659319` |
| `ci/test_standalone_gate.py` | `7deeca020ee333e09d90953019cf524de2436418` | `12262416165a47ee66787778e1fe4bc7e51d175e505b775ea83edaf55cb85b61` |
| `tests/encoder_capability/test_encoder_cuda_backend_proof.cpp` | `671a7a95909e77e4ea20eea90c7c0371882c5798` | `b78ad5a0e8d399db024f55eed72d154046daec928da6030d9765f60eb07f2b6f` |

`git diff dd2f9ddc..09ffa1dc -- upstream/` is empty and
`git status --porcelain upstream/` is empty. `ci/check_upstream_immutable.py`
passes on the clean code commit. No build output, packet dump or private path
is committed.

## Host, build and device identity

Native Windows 11 Pro x86_64; MSVC 19.44.35229.0; CMake 3.31.12; Ninja 1.13.2;
CPython 3.12.10; CUDA 12.8.93 (`nvcc` 12.8, `sm_52`). The local pinned FFmpeg
and ffprobe 9.0.2 were supplied through the cache/environment variables
`HYPERCINE_FFMPEG_EXECUTABLE` and `HYPERCINE_FFPROBE_EXECUTABLE` (values not
published).

The slice's example configure names `-DHYPERCINE_BUILD_UPSTREAM=ON`; in this
tree `HYPERCINE_BUILD_STANDALONE=ON` forbids upstream and returns before the
upstream test tree, while `encoder_backend_selection` and `encoder_capability`
exist only in the SDK-free standalone block. The native selection/session proof
therefore runs in the supported SDK-free standalone CUDA configuration:

```
cmake -S . -B <build-cuda> -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF \
  -DHYPERCINE_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=52 \
  -DCMAKE_CUDA_COMPILER=<CUDA-12.8>/bin/nvcc.exe
```

Configure exit 0; build exit 0. GPU-required binary SHA-256
`84f651c995d8750672c5da50d475c7e8bfd35195f6ab57bcc6a0edffb2892a45` at the
tested code commit (rebuilt after the mutation controls restored the tree).

Runtime device identity printed by the gate:

```
CUDA_IDENTITY device=Tesla M4 compute=5.2 multiprocessors=8 memory_bytes=3953131520 driver_version=13000 runtime_version=12080 pci_domain=0 pci_bus=0 pci_device=7
```

`HyperCine_GetCUDADeviceInfo()` agrees with `cudaGetDeviceProperties(0)` on
name, compute capability, multiprocessor count and total memory, and with
`cudaDriverGetVersion()`/`cudaRuntimeGetVersion()` on driver/runtime version;
`ProbeCudaEncoderDevice()` agrees on total memory and reports the backend
available and observed.

## What the new gate proves

`encoder_cuda_backend_proof` is registered only under `HYPERCINE_ENABLE_CUDA`,
inside the standalone CUDA block, with labels
`cuda;gpu-required;encoder;backend-proof`, `RUN_SERIAL TRUE`, `TIMEOUT 900` and
no `SKIP_RETURN_CODE`. A host with the toolkit but no usable GPU fails instead
of skipping. It is not part of the CPU-only `REQUIRED` strict inventory.

The test prints and asserts:

- Six qualified CUDA geometries through real `SelectBackend` and the real
  `CudaSessionFrontend` factory: 128x24, 256x256, 1280x720, 1920x1080,
  2048x1080 and 3840x2160; maximum qualified geometry is **3840x2160**.
- Unqualified 4096x2024 is refused as `BackendNotQualifiedForGeometry`; over-
  budget 4096x4096 is refused as `MemoryBudgetExceeded`; neither reaches a
  factory or allocates.
- Required-GPU refusal without silent CPU fallback for an absent device, an
  observed-but-unavailable device and a probed device whose availability is
  cleared: `BackendNotPresent`, `fallback=none`, `frontend=none`; the typed
  `EncoderSession` error agrees.
- Explicit opt-in CPU fallback for an absent device records
  `ScalarFallbackReason::BackendNotPresent` and produces a packet, tables,
  state and 30 coefficient hashes equal to an explicit scalar encode; without
  opt-in the same request is refused.
- Present-GPU unqualified 4096x2024 with opt-in fallback remains refused and
  records `ScalarFallbackReason::BackendNotQualified`; a present GPU with any
  of the five non-FilmScan3 profiles never falls back even with opt-in
  (`ProfileNotQualifiedForBackend`; CPU profile control admitted).
- Real CUDA dispatch compared against an independent explicit-scalar session at
  128x24 and at the maximum 3840x2160 geometry: 6 spatial launches, complete
  packet, tables, state and 30 coefficient hashes equal.

Observed output:

```
CUDA_MAX_GEOMETRY qualified=6 geometry=3840x2160
CUDA_GEOMETRY_REFUSED geometry=4096x2024 primary=BackendNotQualifiedForGeometry fallback=none frontend=none
CUDA_GEOMETRY_REFUSED geometry=4096x4096 primary=MemoryBudgetExceeded fallback=none frontend=none
CUDA_REQUIRED_GPU_ABORT case=absent primary=BackendNotPresent fallback=none frontend=none
CUDA_REQUIRED_GPU_ABORT case=observed_only primary=BackendNotPresent fallback=none frontend=none
CUDA_REQUIRED_GPU_ABORT case=probed_but_unavailable primary=BackendNotPresent fallback=none frontend=none
CUDA_FALLBACK_OPT_IN reason=BackendNotPresent effective=cpu packet_equal=yes required_without_opt_in=CapabilityRefused
CUDA_FALLBACK_REFUSED reason=BackendNotQualifiedForGeometry fallback_recorded=BackendNotQualified frontend=none
CUDA_PROFILE_NO_FALLBACK profiles=5 primary=ProfileNotQualifiedForBackend fallback=none cpu_control=admitted
CUDA_DISPATCH geometry=128x24 spatial_launches=6 packet_bytes=4304 cpu_packet_equal=yes tables_state_hash30_equal=yes
CUDA_DISPATCH geometry=3840x2160 spatial_launches=6 packet_bytes=4620328 cpu_packet_equal=yes tables_state_hash30_equal=yes
PASS CUDA backend proof: real device/driver identity, max 3840x2160, required-GPU abort, opt-in fallback reason, real dispatch
```

## Tests actually run

All local commands ran on the clean code commit `09ffa1dc` on the Windows host
above; no CTest or Python test was run from another tree while the serial gate
was active.

- New gate through CTest: `ctest -C Release -V -R "^encoder_cuda_backend_proof$"`
  -> **1/1 passed**, 2.67 s, exit 0.
- CUDA/capability subset on the CUDA-ON tree with FFmpeg/ffprobe environment:
  `ctest -C Release -R "cuda|encoder_capability" --output-on-failure` ->
  **15/15 passed**, 0 failed, 373.97 s, exit 0 (`encoder_cuda_backend_proof`
  2.75 s; `encoder_cuda_session_packets` 12.03 s;
  `encoder_cuda_profile_matrix` 124.70 s; `encoder_capability_contract` 8.37 s;
  `test_cuda_host_compiler_contract` 160.07 s). First run of the subset without
  the FFmpeg environment variables was 14/15: the unmodified
  `cuda_filmscan3_multigeometry_sequence` failed only with
  `ffmpeg/ffprobe required for this geometry` for 1920x1080 and 3840x2160;
  the focused rerun with the pinned FFmpeg variables passed **1/1** (48.59 s)
  and the clean 15/15 run above followed. No code or timeout was changed.
- CPU-only SDK-free standalone tree (CUDA OFF, 158 build steps, exit 0):
  `ctest -N` registers **208** tests and does **not** register
  `encoder_cuda_backend_proof`. The fail-closed controls
  `ctest -C Release -R "cuda_output_dir_platform_contract|test_cuda_host_compiler_contract"`
  -> **2/2 passed**, 143.70 s, exit 0 (`cuda_output_dir_platform_contract`
  0.80 s, `test_cuda_host_compiler_contract` 142.81 s).
- Standalone gate self-tests: `python -B ci/test_standalone_gate.py` -> **72
  tests OK**, 22.658 s; `python -O -B ci/test_standalone_gate.py` -> **72 tests
  OK**, 22.159 s. Both include the new CUDA-block/GPU-required mirror test.
- `python -B ci/test_upstream_immutable.py` -> **40 tests OK, 2 skipped**,
  108.532 s; `python -B ci/check_upstream_immutable.py` PASS; `git status
  --porcelain upstream/` empty; staged privacy guard passed and the staged diff
  was reviewed before the code commit.
- Full strict serial CPU standalone gate on `09ffa1dc` in the CPU-only build
  tree: `python -B ci/run_standalone.py --build-dir <build-cpu> --system
  Windows --machine x86_64` (default `HYPERCINE_STANDALONE_CTEST_JOBS=1`) ->
  **208 registered / 208 passed / 0 failed**, `100% tests passed, 0 tests
  failed out of 208`, total test time 2735.37 s, `EXIT=0`;
  `standalone_gate_guardrails` 19.64 s. `standalone-gate.json`:
  `status PASS`, `registered_tests 208`, `passed_tests 208`,
  `ctest_parallel_jobs 1`, `scalar_original_stage_replay NOT_RUN`;
  `standalone-results.xml` has 208 testcases, 0 failure/error/skipped.
  Local log SHA-256
  `b4f83987a2e185b91630389eb260376e8a6f50c844884903eb287d569470e842`;
  `standalone-gate.json` SHA-256
  `18e2363d6d4731636b81a2445929065f256674ae73f0261b41e3dc5e015365a8`;
  `standalone-results.xml` SHA-256
  `6f0ed47686da77df1b9894505779e19eb8d52b417b3a9f3e805ffa136d653fc2`;
  `registered-tests.json` SHA-256
  `ab931bc1d3e8425d11f58241afcf9ce47541f922d6b7b4df9013cd3fd7ec4174`.

## Causal mutation controls

Each control edited one source in the clean worktree, rebuilt only what
Ninja required, ran the intended test to a named failure, restored with
`git checkout -- <file>` and verified `git diff --quiet` and clean HEAD before
proceeding. The final restored build re-ran the proof gate exit 0.

1. Remove the opt-in condition in `SelectBackend`
   (`config.allow_cpu_scalar_fallback &&` -> `true &&` in
   `src/core/encoder_backend_selection.cpp`): proof test exit 1,
   `FAIL 4096x2024: selection was not refused cleanly`. Restored.
2. Replace the recorded fallback-reason ternary with
   `ScalarFallbackReason::None`: proof test exit 1, `FAIL present-GPU
   unqualified geometry lost its recorded fallback refusal`. Restored.
3. Remove `gpu-required` from the new CTest's labels in `CMakeLists.txt`:
   `python -B -m unittest
   ci.test_standalone_gate.StandaloneGateTests.test_cuda_backend_proof_is_gpu_required_and_guarded`
   exit 1, `AssertionError: 'gpu-required' not found`. Restored.

## Evidence boundaries

`PASS` here means the native Tesla M4 on this host admitted the existing six
CUDA experimental geometries, refused unqualified/over-budget requests and
required-GPU fallback paths fail-closed, and produced complete packets equal to
explicit scalar at 128x24 and 3840x2160. It is **not** an original-SDK packet
or pixel comparison, not a VC-5/SMPTE conformance claim, not a product
qualification, and not a Linux-GPU, macOS/Metal or Vulkan result. Those lanes
remain `NOT_RUN`; 8K/12K/17K and performance claims remain out of scope.
Independent exact-head review and the maintainer readiness/merge decision are
the next actions.
