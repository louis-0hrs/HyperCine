# OpenCL compute frontend (P1 stage slice, issue #421)

Optional, **SDK-free** OpenCL compute frontend for the legacy CFHD encoding
stages. Disabled by default. The CPU encoder remains the default and remains
buildable with OpenCL off.

## What this slice contains

* headless platform/device discovery (`hypercine::opencl::DiscoverDevice`),
* the frozen BGRA8 -> CG709 Y/Cr/Cb p10 color conversion,
* the 2-6 forward horizontal and vertical wavelet stages,
* a real-kernel parity test against the SDK-free CPU reference at 128x24,
  256x256 and 1920x1088, with padded strides and guard zones,
* a test that the built binary has **no link-time OpenCL dependency**.

It does **not** contain quantization, entropy, sample/packet writing, a
three-level session, the six quality profiles, native-plane session admission or
external decoder qualification. Those remain under #259 and the profile work
described in #421. No capability is claimed for hardware that was not tested.

## Why it is SDK-free

The OpenCL SDK is not a build dependency:

* no `<CL/cl.h>` (or any other Khronos header) is included; the stable subset of
  the C ABI is declared privately in `src/opencl/opencl_api.h`;
* no OpenCL library is linked; the ICD loader is resolved with
  `dlopen("libOpenCL.so.1")` / `libOpenCL.dylib` / `OpenCL.dll` at runtime;
* `tests/test_opencl_sdk_free.py` checks the built binary's dynamic section and
  the source tree, so the claim is tested rather than described.

A host without any OpenCL implementation still builds and links. Discovery then
reports the concrete reason, and an explicitly required run fails closed.

## Build

```sh
cmake -S . -B build -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DHYPERCINE_BUILD_STANDALONE=ON \
      -DHYPERCINE_BUILD_UPSTREAM=OFF \
      -DHYPERCINE_ENABLE_OPENCL=ON
cmake --build build --parallel 8
ctest --test-dir build --output-on-failure -R '^(opencl_|opencl_filmscan3_gpu_parity)'
```

`HYPERCINE_ENABLE_OPENCL=OFF` (default) registers no OpenCL target, source or
test, and the portable core never sees this code.

## Required device features

* a platform exposing one GPU or CPU device with `CL_DEVICE_AVAILABLE` and
  `CL_DEVICE_COMPILER_AVAILABLE` true (the kernels are built at runtime);
* OpenCL 1.2 or newer C compiler (`-cl-std=CL1.2` build option);
* an ICD loader that exports the OpenCL 1.2 entry points. `clCreateCommandQueue`
  or `clCreateCommandQueueWithProperties` must be present; a loader without
  either is refused;
* no display, surface or graphics interop is used.

A missing device, an unsupported requested class (`GpuOnly`/`CpuOnly`), a build
failure or a dispatch failure throws with the stage name and the numeric CL
error; there is no CPU fallback inside `OpenClFrontend`.

## Exactness and storage contract

Every stage is integer-only and reproduces the SDK-free CPU reference bit for
bit:

| Stage | Reference |
| --- | --- |
| `ConvertBgra` | `ConvertFilmScan3Bgra` (frozen CG709, signed floors, 16-bit wrap) |
| `ForwardHorizontal26` | `HyperCine_ForwardHorizontal26_CPU` |
| `ForwardVertical26` | `HyperCine_ForwardVertical26_CPU` |
| H+V composition | `ForwardLevel(plane, 0)` LL/LH/HL/HH |

Inputs and outputs use explicit element strides. Only active `width` x `height`
elements are read or written; row padding and guard zones are untouched. An
extent that exceeds `kMaxPlaneElements` (or the device's
`CL_DEVICE_MAX_MEM_ALLOC_SIZE`) is refused before allocation, not truncated.
Results are staged on the host and copied to the caller only after all readbacks
succeed, so a failed readback cannot leave one plane updated and another stale.

## Diagnostics

`KernelFingerprint()` reports `fnv1a64` over the exact kernel source plus the
device, driver and build options. `BuildLog()` returns the driver's build log.
`resources()` reports measured buffer counts, live/peak bytes, dispatches and
readbacks; live counts return to zero after each call.

## Verification limits

The parity test proves arithmetic equality on the device that ran it. It does not
qualify other vendors, drivers, native-plane/session admission, the six quality
profiles, packet/table/state parity, external decoder compatibility or VC-5.
Those are separate gates and are reported as NOT_RUN where they were not run.
