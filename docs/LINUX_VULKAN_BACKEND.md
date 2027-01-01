# Linux Vulkan Compute Backend (P1 slice)

This document covers the first **experimental Vulkan compute** slice for
HyperCine, added for issue #31. It is deliberately scoped to the smallest
provable unit: **headless device discovery**, the frozen **BGRA8 -> CG709
Y/Cr/Cb p10** color conversion, and the **L1 2-6 forward wavelet** (horizontal
and vertical). It is **not** a complete CineForm GPU encoder, and no CFHD
compatibility claim is derived from it. Everything beyond L1 (quantization,
entropy, framing, L2/L3) is P2 and out of scope here.

The backend mirrors the already-integrated SDK-free CPU path
(`src/cpu/filmscan3_frontend.cpp`, `src/cpu/wavelet_cpu.cpp`): the same integer
arithmetic is executed in GLSL compute shaders, and an independent harness
compares every sample against the CPU reference bit for bit - zero tolerance.

## Files

| Path | Role |
|------|------|
| `src/vulkan/shaders/color_cg709.comp` | BGRA8 -> CG709 Y/Cr/Cb p10 compute shader |
| `src/vulkan/shaders/wavelet_h26.comp` | 1D horizontal 2-6 forward wavelet |
| `src/vulkan/shaders/wavelet_v26.comp` | 1D vertical 2-6 forward wavelet |
| `src/vulkan/vulkan_frontend.cpp` | headless Vulkan backend (loader via `dlopen`) |
| `include/hypercine/vulkan_frontend.h` | portable public interface (no Vulkan headers) |
| `tools/vulkan_spirv_embed.cpp` | deterministic GLSL -> SPIR-V embedder |
| `src/vulkan/vulkan_admission.h` | internal, Vulkan-free admission/geometry guards (#419) |
| `src/vulkan/vulkan_admission.cpp` | the guards themselves; unit- and mutation-testable without a driver |
| `src/vulkan/vulkan_lifetime.h` | internal, Vulkan-free submission ownership/deferred-disposal ledger (#419) |
| `src/vulkan/vulkan_lifetime.cpp` | the completion policy; fake-driver testable without a device |
| `src/vulkan/vulkan_test_seam.h` | internal fault-injection seam + driver-object counters (#419) |
| `tests/test_vulkan_filmscan3.cpp` | CPU <-> Vulkan parity and benchmark harness |
| `tests/test_vulkan_admission.cpp` | deterministic admission controls (#419) |
| `tests/test_vulkan_resource_faults.cpp` | fault-injected resource lifetime (#419) |
| `tests/test_vulkan_lifetime.cpp` | submission ownership, device loss and deferred disposal arms (#419) |

## Build

`HYPERCINE_ENABLE_VULKAN` defaults to **OFF**. When OFF there is no new
dependency, no new target, and the Mac Metal and Windows/Linux CPU paths are
unchanged. When ON the frontend requires the SDK-free standalone build
(`HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_UPSTREAM=OFF`,
`HYPERCINE_ENABLE_CUDA=OFF`).

```sh
cmake -S . -B build-vulkan \
      -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
      -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_VULKAN=ON \
      -DHYPERCINE_BUILD_TESTS=ON
cmake --build build-vulkan --target test_vulkan_filmscan3 -j
```

### Shader compilation

SPIR-V is produced at build time by `tools/vulkan_spirv_embed`, which loads the
shaderc **runtime** library (`libshaderc.so.1`) through `dlopen`. This matters on
hosts that ship the shaderc runtime without the `glslang-tools` / `spirv-tools`
command-line packages and without root: the command-line frontends are then not
present, but the C API is. `find_package(Vulkan)` therefore reports
`missing components: glslc glslangValidator` on such a host - that is expected
and does **not** block the build. The Vulkan loader is likewise loaded at
runtime; `VK_NO_PROTOTYPES` removes every link-time Vulkan symbol.

The generated header embeds, per shader, the SPIR-V word array plus its length
and an FNV-1a-64 fingerprint, and the build writes
`generated/vulkan_spirv_manifest.txt`. The manifest is part of the validation
record so a reviewer can detect shader drift.

## Verified environment

Values recorded from the host that produced the results below; no local paths,
share names or hostnames are recorded here.

| Item | Value |
|------|-------|
| GPU | NVIDIA A2, compute capability 8.6, driver 550.163.01 |
| Vulkan instance | 1.4.309 (loader `libvulkan1` 1.4.309.0-1) |
| Physical device API | 1.3.277 (NVIDIA ICD) |
| shaderc runtime | `libshaderc1` 2025.2-1 |
| compiler | GCC 14.2.0 |
| cmake | 3.31.6 |
| libc | glibc 2.41 |

Discovery is honest about absence: if the loader or a compute-capable queue is
missing, `DiscoverDevice()` reports `available=false` with a reason, and the GPU
test fails closed (exit 1) rather than silently using the CPU.

## Bit-exactness contract

The shaders reproduce the CPU reference exactly, including every place where the
CPU code is deliberately non-obvious:

- **Logical vertical inversion**: output row `y` reads source row `height-1-y`.
- **Channel order** Y/Cr/Cb; **Cr and Cb come from the even-x sample only** -
  there is no pair averaging in the FilmScan3 profile.
- **Signed floor division** everywhere the CPU spells it out (`floor_div`,
  `floor_div8`); a signed right shift would be implementation-defined.
- **Saturating int16 and uint16 wrapping.** In `ReferenceChannel` the CPU narrows
  through `uint16_t` *before* the `*4` multiply, so the product wraps modulo
  65536. The shader must mask to 16 bits (`& 0xFFFF`) at the same point; the
  natural 32-bit `uint` would wrap at the wrong modulus. This was the single
  bug found during bring-up and is called out here so it is not reintroduced.
- **No shaderInt16 / 16-bit storage required.** Plane values are carried in
  `int32` and narrowed explicitly, which is provably equivalent for this
  arithmetic and avoids feature-gating on `shaderInt16`.

The wavelet shaders reproduce the lowpass pair sum (saturated), and the exact
left-border, interior and right-border 2-6 highpass taps with `FloorDivide8(sum
+ 4)` rounding.

## Test harness and results

`tests/test_vulkan_filmscan3.cpp` runs the same inputs through the CPU reference
and the GPU, and compares every Y/Cr/Cb sample and every unquantized L1
LL/LH/HL/HH value. On a mismatch it prints
`frame,plane,level,band,x,y,expected,actual` for the first difference and exits
non-zero. Patterns covered: flat, gradient, canonical, impulse, checker/edges,
seeded noise, and extreme signed int16. Both unpadded and padded strides are
exercised (the FilmScan3 BGRA stride must stay 16-byte aligned, matching the CPU
validator). Geometries include 128, 256 and 1920x1088 (the 1088 height carries
the odd L3 geometry already present in the 1080p reference).

`--gpu-required` makes a missing device a hard failure; without it a missing
device is a CTest skip (`SKIP_RETURN_CODE 77`). It is also a hard failure unless
the selected device is an explicit **physical GPU type**: only
`VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU` or
`VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU` with `software=0` satisfy a
GPU-required run. A CPU implementation (Mesa `llvmpipe`), a virtual GPU, an
other/unknown type, or any device flagged `software=1` is refused. The device
line prints the type explicitly (one unambiguous line per device-bearing run):

```
Vulkan device: NVIDIA A2 (vendor 0x10de, device 0x25b6, api 1.3.277, compute family 0)
Vulkan device type: discrete-gpu (software=0)
```

Forcing the software path is a one-variable experiment:

```sh
VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json ./test_vulkan_filmscan3 --gpu-required
#   Vulkan device type: cpu (software=1)
#   GPU REQUIRED run: FAIL (selected device is not GPU hardware)   -> exit 1
```

## Admission and resource lifetime (#419)

Three properties are enforced *before* the driver is asked to do anything, and
each is covered by a gate that runs without a GPU:

1. **Geometry and stride admission.** `src/vulkan/vulkan_admission.cpp` rejects a
   null or negative dimension, a null plane, an odd colour width, a stride below
   the row width, an input shorter than its last row, and any size whose checked
   32-bit→byte arithmetic would overflow. Reason codes are stable literals
   (`"chroma-stride-too-small"`, `"odd-color-width"`, `"size-overflow"`, ...).
   The device-storage limit (`maxStorageBufferRange`), the shaders' 8x8x1
   workgroup size and all three `maxComputeWorkGroupCount` axes are checked
   against the reported device limits. `plan_dispatch` computes the exact
   ceiling group counts once; admission returns that `DispatchGeometry` and
   `vkCmdDispatch` records the same value, so the recording path cannot
   recompute a different geometry. Zero work items are refused
   (`"zero-work-items"`), ceil overflow is `"dispatch-overflow"`, each
   non-zero axis limit has its own stable code
   (`"exceeds-max-compute-work-group-count-x"`, `"...-y"`, `"...-z"`), and a
   checked group count above `UINT32_MAX` is refused as
   `"dispatch-geometry-overflow"` even when the device limits are unknown,
   because `vkCmdDispatch` records `uint32_t` group counts.
2. **Per-buffer memory type.** `select_memory_type` intersects the process-wide
   host-visible/coherent requirement with *this buffer's*
   `VkMemoryRequirements::memoryTypeBits`. Previously one global type was chosen
   and used for every buffer, which is only correct by luck: a type can be legal
   for the first allocation and forbidden for the next one.
3. **Rollback on partial failure.** Every creation step releases exactly what it
   already created before rethrowing; a failed constructor runs the same teardown
   as a normal destructor.

### Ownership and deferred disposal (#419 review hold)

A guard that "refuses to free" is still a guard that can be wrong: the previous
version kept `submitted`/`idle` flags next to the handles, and although the
`run()` guard honoured them, the caller's pipeline and buffer guards ran their
destructors during unwinding and destroyed a pipeline, buffers and device memory
that could still have been executing. Teardown then called `vkDestroyDevice`
with live child pools.

Ownership is now explicit. `src/vulkan/vulkan_lifetime.{h,cpp}` is a Vulkan-free
ledger: every successful creation moves into it, and every destroy is issued
only through `Ledger::release()`/`Ledger::drain()`. Because the ledger owns the
completion state, the guards have nothing left to decide — a destructor that
runs during unwinding after an unresolved wait releases nothing, by construction.

The completion policy is the whole contract:

| Completion | What may be destroyed | Accounting |
|---|---|---|
| `Complete` | every object, child-first in explicit dependency order; tracked mappings are removed before any buffer or memory release | `disposed` |
| `DeviceLost` | explicit dependency-ordered child-first cleanup, including tracked mappings; caller-side release stays refused during unwinding | `disposed`; no implicit `lost` children |
| `Unknown` | nothing — no unmap and no driver call at all; the bundle is retained on purpose (deferred disposal) | `abandoned` |

The explicit order is not reverse creation order: command buffer before command
pool, descriptor set before descriptor pool, pipeline before pipeline layout,
pipeline layout/descriptor set layout/shader module before device, every buffer
before its device memory, query/descriptor/command pools before device, and
device before instance. A missing destroy entry point or a non-success
`vkFreeDescriptorSets` stops cleanup before any parent; the affected object and
everything not yet released are counted as `abandoned`, never as `disposed` or
`lost`. Pooling or freeing a buffer whose memory is still mapped is prevented:
`vkMapMemory` registers the mapping with the ledger, and `unmap` is called
exactly once before buffer/memory release in both `Complete` and confirmed
`DeviceLost`. A missing unmap entry point retains the bundle instead of freeing
it.

`vkQueueWaitIdle` is retried once. First diagnosis stays in `first_error`; a
separate monotonic completion observer is shared by `run()` and `teardown()`.
`DeviceLost` beats `Unknown` and `Complete` and is never weakened, so a
non-loss first wait followed by `VK_ERROR_DEVICE_LOST` on the retry is
`DeviceLost`, not `Unknown`. Teardown's last idle observation is not discarded
either: a teardown `VK_ERROR_DEVICE_LOST` takes the ordered lost cleanup, a
successful retry closes a retained `Unknown` bundle, and any other failure keeps
it retained with no driver call. A bare `Complete` observation does not reopen
`Unknown`; only a successful retry does. Both terminal states refuse further
work and are never reused, and the refusal names device loss rather than an
unresolved wait. Device loss is also terminal in the other direction — a later
`settle(Complete)` cannot demote it back to a usable session. Abandonment is
sticky after teardown, so a later idle observation cannot revive a retained
bundle. Teardown makes one last idle observation: if it succeeds the retained
bundle is released normally, otherwise it stays retained and counted. The device
destroy entry point is acquired immediately after `vkCreateDevice`, and the
instance is owned by an RAII guard before `new Impl()` can throw, so no early
failure leaves a live device or instance behind. Ledger capacity is reserved
before the first session child is created, so a later allocation cannot lose a
successfully created handle; a failed reservation creates no device child and
releases the already created instance through that guard.

### Fault controls

`tests/test_vulkan_resource_faults.cpp` installs one injected failure per driver
stage and asserts, for each: the request throws, no caller output was written,
the fault actually fired, and `created - destroyed` returns to its baseline. The
one exception is `vkQueueWaitIdle`, where a single reported failure is retried by
design and the request must still succeed with correct output. Three further
arms inject the driver's own `VK_ERROR_DEVICE_LOST` answer: at submit, at wait,
and as `[non-loss, DEVICE_LOST]` across the first wait and its retry
(`fail_next_result` plus `fail_retry_result`). The first request throws, writes
nothing and names device loss; the next request is refused before any driver
object is created; teardown explicitly disposes all nineteen session objects in
dependency order plus the construction probe, so the expected count is twenty
disposals with zero `lost` and zero `abandoned` when entry points are
available; and a freshly constructed session still does real work. A final arm
injects a failed ledger reservation (`Stage::ReserveLedger`): the frontend is
unavailable, no device child is created, both probe instances are released, and
nothing is retained. The binary prints its exact case count for each host run;
it requires a Vulkan device and otherwise skips with exit code 77. A host with no
Vulkan device therefore records SKIP, not PASS, for these arms. The same binary
also exercises the test-only dispatch-axis ceiling
(`force_next_dispatch_axis_limits`): it is thread-local and restriction-only,
so it can lower the actual `maxComputeWorkGroupCount` axes but never raise or
disable them, and a zero axis adds no restriction. A zero or above-real ceiling
leaves the actual limits in force, a below-real ceiling refuses before the
driver, and only the next session constructed on the same thread consumes the
tuple.

`tests/test_vulkan_lifetime.cpp` covers the arms that must never be provoked on a
live driver — a double wait failure and its teardown retry, device loss at submit
and at wait, persistent unknown completion, sticky abandonment, a missing device
destroy entry point, a failed `vkFreeDescriptorSets`, a missing unmap entry
point, ledger-owned mappings, ordered cleanup for `Complete` and `DeviceLost`, and
the production completion/pair/teardown observers — through a recording fake
`Sink`. It needs no Vulkan loader, so it cannot silently skip where the behaviour
matters.

```
lifetime cases: 71, failures: 0
RESULT: PASS
```

### Validation layer

The Khronos validation layer *is* available on the recorded host as a user-level
manifest, and it is now exercised rather than merely mentioned:

```sh
VK_INSTANCE_LAYERS=VK_LAYER_KHRONOS_validation ./test_vulkan_filmscan3   # 132 cases
VK_INSTANCE_LAYERS=VK_LAYER_KHRONOS_validation ./test_vulkan_resource_faults
```

Load-time confirmation that the layer is actually inserted
(`VK_LOADER_DEBUG=layer`): `Insert instance layer "VK_LAYER_KHRONOS_validation"
(/usr/lib/chromium/libVkLayer_khronos_validation.so)`. Result at the recorded
head: **zero** `VUID`/validation errors or warnings, both binaries, stdout and
stderr. Running it once immediately paid for itself: it reported
`VUID-vkFreeCommandBuffers-pCommandBuffers-00047` on the first version of the
rollback guard, which is the in-flight case described above.

Result on the recorded host:

```
color PASS .............. 36 / 36 cases
wavelet_h PASS .......... 42 / 42 cases
wavelet_v PASS .......... 42 / 42 cases
forward_level PASS ...... 12 / 12 cases (LL/LH/HL/HH)
RESULT: PASS (all samples bit-exact)
```

## Benchmark (informational only)

Measured with 1 warmup + 20 alternating CPU/GPU measurements at 1920x1088, same
host, same build. `gpu_kernel_ms` is the timestamped compute window only; it
excludes the host->device upload and device->host download, which are included in
`gpu_wall_ms`. **Vulkan compute P1 is not claimed to be faster end to end** -
buffers are host-visible for P1 (correctness first), so the transfer dominates
the wall time.

```
bench color 1920x1088 reps=21
  cpu_ms        median=373.720 mean=379.955 p95=399.975
  gpu_wall_ms   median=887.214 mean=889.113 p95=902.858   (upload+download+wait)
  gpu_kernel_ms median= 29.067 mean= 29.035 p95= 29.796   (timestamp window only)

bench wavelet_h26 1920x1088 reps=21
  cpu_ms        median= 33.419 mean= 34.243 p95= 38.105
  gpu_wall_ms   median=455.723 mean=460.204 p95=466.610
  gpu_kernel_ms median= 10.515 mean= 10.526 p95= 10.688
```

The kernel-only column shows the compute itself is fast; the wall column shows
the P1 transfer contract, which P2 (resident buffers) is intended to change.
These numbers are **not** comparable to the Mac Metal P1 figures - different
hardware, driver and buffer strategy.

## Shader build fingerprint

```
shader color_cg709  words 1968  fnv1a64 b382a2254df10ccb
shader wavelet_h26  words 2024  fnv1a64 2c3e3eae4d8e5abc
shader wavelet_v26  words 2022  fnv1a64 40fc48953eed6386
```

(Fingerprints depend on the shaderc version; the recorded values correspond to
`libshaderc1` 2025.2-1.)

## Sanitizer status

Host-side sanitizers: ASan+UBSan builds of the admission and fault controls are
run as part of the #419 evidence; see the issue for the exact commands and
results. **GPU-side tooling beyond validation was not run**: no
compute-sanitizer equivalent was applied to the shaders, so the GPU path is not
claimed to be sanitizer-clean at the device level, only CPU-parity-clean and
validation-layer-clean.

## Deliberate exclusions (not implemented here)

- L2/L3 wavelet levels, quantization, entropy coding, CFHD framing/writer.
- Golden / reference-corpus comparison. The P1 slice is validated against the
  in-repo CPU reference; byte-level CFHD claims require the P2 work and the
  reference corpus, and are explicitly out of scope.
- Performance claims. Only raw alternating measurements are recorded.
- Six quality profiles and any 4K/8K SDK-free codec promotion.

## Bring-up defects (for the record)

Two real defects were found and fixed while standing this up; both are useful
for anyone re-deriving a backend from the CPU reference:

1. **Invalid command recording**: `vkCmdResetQueryPool` was called *before*
   `vkBeginCommandBuffer`, which corrupted the driver heap. Reset is a
   recording-time command and must sit between begin and end.
2. **Wrong wrap modulus**: the color shader used 32-bit `uint` wrapping where the
   CPU reference wraps at 16 bits (see above).

Per-dispatch descriptor sets and command buffers are freed so the pools are
reused across the long parity run (otherwise the pool exhausts after 16
dispatches). Since #419 that release is guarded: it happens only once the queue
is known to be idle, never while a submission could still be pending.

3. **Global memory type vs per-buffer requirements**: the host-visible memory type
   was selected once for the process and reused for every buffer, ignoring each
   buffer's `memoryTypeBits`. Harmless on the recorded driver, wrong in general,
   and the reason `select_memory_type` exists.

## Opt-in inverse 2–6 arithmetic (#542)

The standalone build can also enable an **internal** inverse wavelet
stage with `HYPERCINE_ENABLE_VULKAN_INVERSE=ON` (default OFF, requires
`HYPERCINE_ENABLE_VULKAN=ON`). It takes one level of dequantized signed S16
`LL/LH/HL/HH` bands with equal active dimensions. The generic mode accepts
3×3 through 960×540. CFHD 5→4 accepts widths from 16 to 480 in steps
of eight and heights from 4 to 270.
The owning planes may have different row pitches, in multiples of eight S16
samples. Uploads ignore input padding; the returned doubled plane has zero
padding. The shader reproduces the scalar vertical and horizontal passes,
including arithmetic shifts at the edges and S16 saturation between passes.
Callers compose levels by supplying the previous result as the next LL.

The default spatial 2–6 arithmetic and the explicit CFHD wavelet 5→4
mode have different edge rules. They share the shader and each has a
separate scalar comparison. Both require a discrete or integrated GPU.
A CPU ICD is refused. This isolated stage leaves bitstream parsing,
decoder admission and the decoder scheduler unchanged. A Vulkan-OFF
build still needs neither Vulkan nor shaderc.

```sh
cmake -S . -B build-vulkan -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_ENABLE_VULKAN=ON \
  -DHYPERCINE_ENABLE_VULKAN_INVERSE=ON
cmake --build build-vulkan --config Release
ctest --test-dir build-vulkan -C Release -R '^vulkan_inverse_spatial26' --output-on-failure
# Single-config generators; use the Release subdirectory for multi-config builds.
./build-vulkan/test_vulkan_inverse_spatial --gpu-required
```

The main session checks 19 dispatches. Twelve generic cases use
`HyperCine_InverseSpatial2D_CPU` and check zero padding. The nine region
counts include zeros. The positive and negative counters cover only
nonzero active values from those twelve cases. Six CFHD cases
use the signed scalar 5→4 reference. One more generic comparison checks
the distinct LL endpoint on the same ramp. Passing `--gpu-required N`
selects device index N. Auxiliary quarantine and dispatch-limit sessions
reopen the selected ordinal and verify the device properties. Missing
hardware can skip the ordinary parity test. An explicit GPU requirement,
the invalid-input test and the no-device test cannot skip. Before parity,
the same binary also runs the lost-device and unresolved-wait quarantine
controls through the existing fault seam (or run only those with
`--quarantine-only`). They require any usable Vulkan frontend, including a
software device, and assert that `InverseSpatial26` refuses before creating a
buffer or pipeline or reaching the queue. This is a stage-level arithmetic
check, not external decoder or codec qualification.

## P2: resident buffers and batching (issue #420, after #545)

The P1 slice above allocates, uploads, dispatches, waits and downloads per call.
This slice adds an opt-in resident session: one device-local allocation per
geometry, and the whole color -> L1 horizontal -> L1 vertical chain for every
frame recorded into **one** command buffer with **one** queue submit and **one**
queue wait. No stage arithmetic is reimplemented; the existing
`color_cg709.comp`, `wavelet_h26.comp` and `wavelet_v26.comp` shaders run
unchanged, and every sample is still compared with the SDK-free CPU reference.

| Path | Role |
|------|------|
| `include/hypercine/vulkan_frontend.h` | portable `ResidentConfig` / `ResidentStats` / `HostDeviceCounters`, `VulkanFrontend::ResidentSession` |
| `src/vulkan/vulkan_frontend.cpp` | device-local allocation, staging copies, batched recording, counters |
| `tests/test_vulkan_resident.cpp` | CPU parity, input-domain accounting, resource refusals, measurement |

### API and honesty rules

- A session fixes `width` (even, >= 128), `height` (multiple of 8, >= 24) and
  `frames` (1..64) at construction. It refuses, with a precise reason and
  before allocating, a geometry over 8,294,400 pixels, a single buffer over the
  device's `maxStorageBufferRange`, or a device/staging total over the relevant
  heap. It checks all three dispatch geometries against the effective
  per-axis limits and records those same counts. For multiple frames the
  compact band stride (`width * height` bytes) must be divisible by the
  device's `minStorageBufferOffsetAlignment`. Every other storage stride
  is a multiple of that band stride. At 130×24 frame 1 in each band begins at
  byte 3,120, so a device requiring 256-byte alignment refuses this batch
  before allocation. Frame zero alone uses offset zero.
- Upload stride is in bytes. The last active BGRA row must fit the supplied
  extent. Download strides are in signed 16-bit elements, at least the
  width for Y and half the width for chroma and bands. Refusal leaves
  earlier uploads, destinations and counters intact. Downloads preserve
  padding. Rebuild C++ consumers after the frontend and `DeviceInfo`
  layout changes, including the selected enumeration index.
- `InputDomain::HostUploaded` copies each frame from the staging buffer into
  device-local memory inside the batch. `InputDomain::DeviceResident` performs no
  upload in the batch: the one-time `SeedResidentInput()` copy is a real submit
  and is counted separately.
- `ResidentStats` distinguishes `host_write_bytes` (host writes into the staging
  buffer), `host_transfer_bytes` (explicit host->device copies) and
  `host_read_bytes` (diagnostic read-back after the wait). `device_bytes` is the
  sum of the real `VkMemoryRequirements` sizes. `device_local` is true only when
  every resident allocation actually used a `DEVICE_LOCAL`, non-host-visible
  memory type allowed by that buffer's `memoryTypeBits`. llvmpipe reports false
  instead of claiming device-local storage.
- Diagnostic hashing (`download_color`, `download_bands`) is recorded in the same
  submission, so its cost appears in the batch timing instead of being hidden.
- Resident seed and batch submissions share the ordinary frontend's completion
  and ownership rules. A reported `VK_ERROR_DEVICE_LOST` disables new work,
  staging access and cached read-back on the owner and all of its resident
  sessions. The owner retains in-flight resources for ordered teardown. Other
  frontends are independent; resident handles cannot continue work after their
  owner is destroyed.

### Validation modes

`ctest --test-dir build -R '^vulkan_resident_parity$' --output-on-failure`
can run on either a hardware or software ICD. With no device the ordinary
test exits 77 and CTest reports a skip. The full standalone gate rejects
that incomplete result. For separate native evidence,
select the hardware ICD and run `./build/test_vulkan_resident --gpu-required`
(add `--bench` for the measurement rows). That mode reports the opened
frontend's device name, vendor/device IDs and type, requires a discrete or
integrated GPU and checks the actual device-local allocations in every row.
With only a software ICD it must exit 1, not pass or skip.
`vulkan_resource_faults` separately covers resident loss at submit, the initial
wait, its retry, and seed completion.

### Measured results

Host: NVIDIA A2, Vulkan 1.3.277, driver 550.163.1, `device_local=true`,
`maxStorageBufferRange` 4,294,967,295. Counter-check: llvmpipe (LLVM 19.1.7),
Vulkan 1.4.305, `device_local=false`, `maxStorageBufferRange` 134,217,728.
1080p is 1920x1088; every run below is from one real output, nothing estimated.

```
NVIDIA A2, 8 frames, 1920x1088
  P1 today                  wall 5815.198 ms  fps   1.376  dispatches 32  submits 32  waits 32
                            host_copies 104  upload 200,540,160 B  download 133,693,440 B
  resident host-uploaded  off  setup  80.100 ms  batch 113.301 ms  batch_fps  70.609  e2e  41.365 fps
                            dispatches 32  submits 1  waits 1  host_copies 16
                            host_writes 66,846,720 B  transfers_in_batch 66,846,720 B  reads 0
  resident device-resident off  setup  93.678 ms  batch   4.800 ms  batch_fps 1666.562  e2e  81.236 fps
                            dispatches 32  submits 1  waits 1  host_copies 16
                            host_writes 66,846,720 B  transfers_in_batch 0  reads 0
  resident host-uploaded  on   setup  59.315 ms  batch  84.385 ms  hash 2635.040 ms  e2e  2.879 fps
  resident device-resident on   setup 101.976 ms  batch  84.566 ms  hash 2641.757 ms  e2e  2.829 fps
  device_bytes 334,233,600  staging_bytes 267,386,880 (both domains, all rows)
```

```
llvmpipe, 8 frames, 1920x1088
  P1 today                  wall  674.626 ms  fps  11.858  submits 32  waits 32  host_copies 104
  resident host-uploaded  off  setup 120.202 ms  batch 191.698 ms  e2e 25.649 fps  transfers_in_batch 66,846,720 B
  resident device-resident off  setup 164.604 ms  batch 127.208 ms  e2e 27.415 fps  transfers_in_batch 0
  resident host-uploaded  on   setup 101.608 ms  batch 392.274 ms  hash 101.755 ms  e2e 13.431 fps
  resident device-resident on   setup 165.191 ms  batch 278.892 ms  hash 102.670 ms  e2e 14.632 fps
```

Reading these numbers honestly:

- Batching cuts 32 submits/32 waits to 1/1, and P1's 104 per-frame host copies
  to 16 for eight frames. The reported `batch` value, 4.800 ms for the
  device-resident row (32 dispatches), is the harness `batch_ms`: host wall
  time around one `RunBatch()` submit and its completion wait
  (`steady_clock`), not a GPU timestamp interval. The harness prints any GPU
  timestamp window separately as `gpu_batch_ms` (`gpu_batch_ns`, `-1` when
  timestamps are unavailable); this table does not report that field, so no
  GPU-time measurement is claimed here. The reported 81.2 fps is end to end:
  it includes the one-time upload/seed (`setup_ms`) and the batch (`batch_ms`),
  not the batch alone. **No zero-copy claim is derived**: the batch's
  `host_transfer_bytes` is 0 only once the input is already resident, and the
  seed that put it there is counted.
- With hashing off, `download_color` and `download_bands` are both disabled, so
  no diagnostic read-back occurs. The printed `hash` is then only the unchanged
  FNV-1a initial accumulator (`14650fb0739d0383`), not a digest of the output.
  The separate CPU-parity vectors download and compare color and band planes;
  they do not make that unchanged accumulator a measurement.
- With hashing on, the batch downloads color and all four bands and the harness
  hashes the four downloaded bands for every frame (the 1080p A2 measurement
  prints `d2bd17f0c83aeed8`). Diagnostic hashing costs 2.64 s per eight frames
  on the A2 and 0.10 s on llvmpipe (the harness narrows int32 device values to
  int16 host values sample by sample), so hashing-on FPS is reported separately
  and is not the product throughput. The separate CPU parity vectors compare
  downloaded color and band planes bit-exactly with reference data; they do not
  turn the unchanged hashing-off accumulator into a measurement.
- Refusals are real: on llvmpipe a 4096x2024 session needs 5 frames to exceed
  the 128 MiB storage range and is refused; on the A2 the same request would
  need 130 frames, beyond the 64-frame cap, and is reported **NOT_REACHABLE**
  rather than claimed as exercised.

### Negative control

Breaking the checked input-domain guarantee locally (making `RunBatch` copy from
the staging buffer for a `DeviceResident` session) turns the suite red with
`device-resident batch transferred 50,135,040 bytes from the host` for 1080p and
`1,572,864` for 256x256 (`RESULT: FAIL (5 problems)`, exit 1). Restoring the
guard returns the same run to `RESULT: PASS`, exit 0.

### Still not claimed

Validation layers are not installed on this host (`VkLayer_KHORIZON_validation`
absent), so shader validation remains NOT_RUN. Only NVIDIA and llvmpipe were
executed: no AMD, no other vendor, no vendor diversity. Product qualification,
FFmpeg/GoPro interoperability (#381), 4K/8K Vulkan promotion and the six-profile
packet contract of #545 are untouched; #545's stages are not modified here.
