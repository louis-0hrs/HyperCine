# Vulkan lifetime cleanup — S1 receipt (#419)

Status: implementation slice **S1** from the 2026-12-16 slice plan on issue
#419. It updates the existing Draft #423 by one fast-forward commit; no merge,
Ready transition, release, rebase, force-push, workflow or corpus change. Native
GPU qualification remains a separate boundary.

## 1. Identities and scope

- Plan basis `origin/main`: `aaf8292250cdb62da7822db1c375884367999d02`.
- Current `origin/main` read after the gate:
  `a3f633f6c9588fce88ac4e179a1285ce2b572334`.
- Existing Draft #423 base/previous head:
  `7435c8503359d92e01853ed22b7fecb4f492a69e`, tree
  `07f6babec581eb6035216705dde1c036e6227640`.
- Tested commit:
  `54c9e75718e0c06e06be95a85c52aaadda199feb`, tree
  `7f352a3ce6f874e3214334a83f49d391acce9a59`, parent `7435c850`.
- Seven changed paths:

  | Path | Git blob |
  | --- | --- |
  | `docs/LINUX_VULKAN_BACKEND.md` | `09b861528f3010b4259e8fd46bc6c5d91ddf760f` |
  | `src/vulkan/vulkan_frontend.cpp` | `42494784850dfa9426b435dfbfba1f0f3959e982` |
  | `src/vulkan/vulkan_lifetime.cpp` | `38f8d8e74aa1455875ffdddec347c92b4856f433` |
  | `src/vulkan/vulkan_lifetime.h` | `10df0adfeac8f6ff1721730488c2a7c0f3eb3f7b` |
  | `src/vulkan/vulkan_test_seam.h` | `d48c025c4779a76e8e1b1f6e1251ee6f514e3a4c` |
  | `tests/test_vulkan_lifetime.cpp` | `932181436246d4abbad925db3ac350e98956c42a` |
  | `tests/test_vulkan_resource_faults.cpp` | `ea5a31fde2c738d1b760e53ccb5ba22764e3d16c` |

- No `upstream/` change, no CMake/CTest registration change, no workflow or
  corpus change. `git diff 7435c850..HEAD -- upstream/` is empty.

## 2. What changed

1. **Ordered lost cleanup.** `Ledger::drain()` no longer treats a confirmed
   device loss as device-and-instance-only. `Complete` and `DeviceLost` both use
   an explicit dependency order: command buffer before command pool, descriptor
   set before descriptor pool, pipeline before pipeline layout, pipeline
   layout/descriptor set layout/shader module before device, each buffer before
   its device memory, query/descriptor/command pools before device, and device
   before instance. With available entry points the 19-object session arm
   disposes all 19 objects once, with `lost == 0` and `abandoned == 0`; a
   caller-side `release()` stays refused under `DeviceLost`.
2. **Ledger-owned mappings.** A successful `vkMapMemory` registers the memory
   mapping in the ledger. Release and drain call the sink's `unmap` exactly once
   before any buffer or memory release, for `Complete` and confirmed
   `DeviceLost` alike; `Unknown` performs no unmap. A missing unmap entry point
   retains the bundle instead of freeing memory under a live mapping.
3. **Missing or failed cleanup reporting.** The sink now reports per object
   whether the entry point exists and whether the destroy/free call actually ran
   and succeeded (`vkFreeDescriptorSets` non-success is a failure). A missing
   entry point or failed call stops cleanup before any parent; the affected
   object and everything not yet released are counted as `abandoned`, never as
   `disposed` or `lost`.
4. **Completion separated from first diagnosis.** `first_error` stays the first
   diagnosis. A monotonic `CompletionObserver` is shared by `run()` and
   `teardown()` through the production helpers
   `observe_result`/`observe_failed_pair_result`/`observe_teardown_result`:
   `DeviceLost` beats `Unknown` and `Complete`; a bare `Complete` does not
   reopen `Unknown`; teardown's `VK_ERROR_DEVICE_LOST` is not discarded;
   successful retry closes `Unknown`; abandonment is sticky after teardown.
5. **Reserved ledger capacity.** Capacity is reserved after the session
   instance exists and before the first device child (`vkCreateDevice`) is
   created. A failed reservation (`Stage::ReserveLedger` or allocation
   failure) creates no device child and releases the already created instance
   through the existing instance owner guard. `record()` does not allocate after
   a successful reservation.
6. **Controls.** The fake lifetime test was extended with ordered cleanup,
   mapping, missing-entry/failed-free, and production-observer arms. The
   real-device fault test now expects twenty disposals (nineteen session objects
   plus the discovery probe) with zero `lost`/`abandoned`; it adds the
   `[non-loss, DEVICE_LOST]` second-wait arm via `fail_retry_result` and the
   failed-reservation arm.

## 3. Focused results

Environment: Windows x86_64, MSVC 19.44.35207.0, CMake 3.31.12, Ninja 1.13.2,
Release, standalone ON, upstream OFF, benchmarks OFF, CUDA/Metal OFF, Vulkan ON,
required external FFmpeg decode ON. Configure exited 0; build exited 0
(`[153/153]` Ninja steps on the full tree).

On tested commit `54c9e757`:

- `test_vulkan_lifetime.exe`: **71 cases, 0 failures, RESULT: PASS**, exit 0.
  This is a Vulkan-free fake-dispatch binary; it does not skip on this host.
- `test_vulkan_admission.exe`: **55 cases, 0 failures, RESULT: PASS**, exit 0.
- Focused CTest
  `vulkan_(admission_controls|lifetime_ownership|resource_faults|filmscan3_cpu_parity)`:
  **4 registered, 2 Passed, 2 Skipped, 0 failed**, exit 0, 2.43 s.
  - Passed: `vulkan_admission_controls`, `vulkan_lifetime_ownership`.
  - Skipped: `vulkan_filmscan3_cpu_parity` (exit 77) and
    `vulkan_resource_faults` (exit 77). This Windows host has no Vulkan
    physical device: the direct fault binary printed
    `SKIP (no Vulkan device: no Vulkan physical devices)`. The new real-device
    rows (`20` disposals, `[non-loss, DEVICE_LOST]`, reserve failure) are
    therefore **NOT_RUN** here; SKIP is not PASS.

## 4. Mutation controls

Each mutant was built from a disposable `git archive 54c9e75` copy outside the
lane with a separate build directory; the lane itself was not edited. All five
mutants were killed by `test_vulkan_lifetime`:

| Mutant | Result on mutant |
| --- | --- |
| M1: restore Lost device/instance-only cleanup | exit 1, 8 failures; first `B: explicit child-first cleanup disposes all 19` (`calls=2 disposed=2 lost=17`) |
| M2: reverse to parent-first order | exit 1, 17 failures; first `A: children disposed before the device and instance` (instance first, then device) |
| M3: discard second wait loss, pass first non-loss forward | exit 1, 2 failures; first `P: non-loss then DEVICE_LOST is DeviceLost` |
| M4: ignore teardown DeviceLost | exit 1, 4 failures; first `P: teardown DEVICE_LOST is not discarded` |
| M5: count missing entry point as disposed | exit 1, 3 failures; first `N: missing entry point stops before any parent` |

After the controls the lane had `git status --porcelain` empty and the same
changed-blob hashes listed in section 1.

## 5. Full standalone gate

Command: serial `ctest --output-on-failure` in the out-of-checkout Release
build directory. Result on tested commit `54c9e757`:

- **173 registered, 169 passed, 2 failed (Timeout), 2 skipped**, exit 8,
  `Total Test time (real) = 1916.72 sec`. This is **not** a fully green gate;
  the two timeouts are counted as failed, not as PASS.
- Passed inside the serial gate: `vulkan_admission_controls` (#66) and
  `vulkan_lifetime_ownership` (#68).
- Skipped: `vulkan_filmscan3_cpu_parity` (#65) and
  `vulkan_resource_faults` (#67), both exit 77 for the no-Vulkan-device host.
- Failed: `test_vc5_synthetic_ledger` (#14, Timeout 120.11 s) and
  `test_vc5_synthetic_ledger_optimized` (#15, Timeout 120.06 s), both under
  `validation;vc5-structure`. They are Python VC-5 structure contracts outside
  the changed Vulkan files. Direct reruns after the gate passed (`Ran 9 tests`,
  `OK`) in **120.777 s** normal and **119.899 s** optimized Python, just over
  their unchanged 120 s CTest `TIMEOUT` property; the official CTest result
  remains Timeout/FAIL on this host.
- Gate log SHA-256:
  `74f5c94dce82ec66bd550f47b06b971cdf910b9991dc0f802e976a0278abda2d`.

## 6. Limits

- Windows x86_64 CPU-only lane. No Vulkan physical device was present, so
  `vulkan_resource_faults` and `vulkan_filmscan3_cpu_parity` are SKIP/NOT_RUN,
  not PASS. Linux/A2 execution, Validation Layer rows, ASan/UBSan, AMD, native
  macOS and real device-loss injection remain unverified here.
- No merge, Ready transition, release, workflow dispatch or hosted CI claim.
  Draft #423 remains Draft; #419 remains open for the remaining review items.
