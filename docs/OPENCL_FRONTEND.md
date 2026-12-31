<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->
# Experimental OpenCL encoder frontend

`HYPERCINE_ENABLE_OPENCL` is off by default and requires the SDK-free standalone
build (`HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_UPSTREAM=OFF`). The
optional internal stage frontend uses a runtime-resolved OpenCL ICD, an OpenCL
1.2 device with an available OpenCL C compiler, and an implementation supporting
the required integer and buffer operations. Its private adapter in
`src/opencl/filmscan3_opencl.h` exercises the shared standalone encoder.
Public session selection and profile admission are unchanged.

## Why it is SDK-free

The OpenCL SDK is not a build dependency:

* no Khronos `<CL/*.h>` header is included; the stable ABI subset is declared
  privately in `src/opencl/opencl_api.h`;
* no OpenCL library is linked; the ICD loader is resolved at runtime
  (`LoadLibraryA("OpenCL.dll")` on Windows, `dlopen("libOpenCL.so.1")` on Linux,
  the system framework or `libOpenCL.dylib` on macOS);
* `tests/test_opencl_sdk_free.py` checks the built parity binary's PE import
  table or dynamic section and the source tree, so the claim is tested rather
  than described.

A host without any OpenCL implementation still configures, builds and links.
Discovery then reports the concrete reason, the optional run exits 77, and the
registered `--gpu-required` run fails closed.

## Device policy and discovery

`hypercine::opencl::DevicePolicy` has three values; none falls back to the
scalar CPU codec:

* `GpuOnly` (the default for `DiscoverDevice` and the frontend constructor)
  requires an available device with `CL_DEVICE_TYPE_GPU`, `CL_DEVICE_AVAILABLE`
  and `CL_DEVICE_COMPILER_AVAILABLE`;
* `PreferGpu` tries GPU devices first, then any other available device with a
  compiler;
* `CpuOnly` accepts only a CPU OpenCL device and refuses when none exists.

`DeviceInfo` reports the selected platform/device indices and names, driver,
device and OpenCL C versions, device type, vendor ID, compute units, memory
sizes and work-group limit. `is_gpu` is true only for a device whose reported
type includes `CL_DEVICE_TYPE_GPU`. The registered CTest passes
`--gpu-required` and therefore uses `GpuOnly`; the same binary without the flag
uses `PreferGpu` and exits 77 when no device exists.

## Stages, exactness and storage

The stage functions convert BGRA8 to CG709 Y/Cr/Cb p10, or apply the 2-6
horizontal or vertical forward wavelet. Color input is top-down with inverted
row addressing and chroma sampled from even columns; output planes use the
order Y, Cr, Cb. Wavelet source and destination strides are in `int16_t`
elements; BGRA input stride is in bytes. Conversion needs an even width of at
least 2 and positive height; horizontal wavelet needs even width at least 6, and
vertical wavelet needs even height at least 6. Other dimensions must be positive.
Each output stride must cover the active row. The caller must provide valid
non-overlapping output storage for all active rows; raw plane pointers carry no
allocation size, so the frontend cannot validate the actual caller-owned
allocation. BGRA input has an explicit byte extent and must cover its last active
row. Only active output elements are changed; row padding is preserved.

Arithmetic is integer only and reproduces the SDK-free CPU reference
(`ConvertFilmScan3Bgra`, `HyperCine_ForwardHorizontal26_CPU`,
`HyperCine_ForwardVertical26_CPU` and all three levels of `ForwardLevel`)
bit for bit. Unusable geometry, pointers or strides throw
`std::invalid_argument`; extent, pointer-extent or bounded-budget exhaustion
throws `std::length_error`; OpenCL failures throw `std::runtime_error`.

Intermediate planes are staged in 16-byte-aligned host allocations with
16-byte-padded row pitches and transferred to bounded device buffers. Per-buffer
allocation is limited by the device's maximum allocation, one quarter of global
device memory, 512 MiB and signed kernel-index bounds; the combined input/output
device buffers are additionally bounded to 512 MiB. These are ceilings, not
reservations; device allocation can still fail.

Calls are synchronous and read back all results before copying them to the
caller. If a blocking read reports an error, the frontend refuses further stage
calls; construct a new frontend to retry. The failed call does not publish any
output, and its host staging storage is retained until frontend destruction. A
test seam simulates an unsuccessful final read enqueue after earlier reads
complete for each of the three stages. On Apple, readback uses a blocking
read-only map, a copy into private staging, an unmap and a queue finish.
This avoids a retained copy pipeline seen with `clEnqueueReadBuffer` on
the tested Apple driver. A second seam checks cleanup between the copy and
the final unmap. Other platforms retain the blocking buffer read.
Neither injection qualifies an actual driver failure.
No device-resident input, zero-copy, concurrent sharing of one
frontend instance, or allocation-free steady-state behavior is promised.

## Three levels and the shared CFHD writer

`FilmScanFrontend` binds a validated geometry. BGRA calls use the existing
aligned storage contract. Native host planes use Y, Cr, Cb in that order,
with active samples in the encoder's inclusive range 0–1024. The adapter
validates shape, pitch, extent and sample values before submitting work.
The host plane dimension and pixel budgets remain in force. UHD luma
exactly fills the 8,294,400-element budget. A 7680×4320 frame exceeds it.

The shared `WaveletPyramid` passes the preceding LL band to the next level.
Horizontal prescales are 0, 2 and 0. At level 2 the lowpass rounds each
original pair sum once. The highpass rounds each signed tap separately,
including the one-sided edge filters. Both use `floor((v + 3) / 4)`
in signed 32-bit arithmetic. Vertical filtering is unscaled. Each level
requires three kernel dispatches per channel, giving 27 per native frame
and 28 with BGRA conversion. The synchronous stages use host round trips.

The parity test binds the adapter through the internal `FrontendAccess`
interface. The existing host encoder owns rate state, tables, quantization,
entropy coding and packet framing. Each of Low, Medium, High, FilmScan 1,
2 and 3 gets its own encoder state. A failed read leaves the encoder state
intact and the OpenCL instance unusable. Reuse must fail before dispatch.

## Diagnostics and resource accounting

`KernelFingerprint()` reports `fnv1a64` over the exact kernel source plus the
device, type, driver and build options; `BuildLog()` returns the driver's
trimmed build log (possibly empty). `resources()` reports measured live/created
buffer counts, live/peak bytes, dispatches and successful reads. Live buffer
counts and bytes return to zero after each call, including a call whose read
fails. `dispatch_count()`, `successful_read_count()`, `injected_failure_count()`
and `poisoned()` expose the same counters and failure state used by the controls.

The kernel fingerprint uses the standard 64-bit FNV-1a offset basis
`14695981039346656037`. The initial stage-only implementation omitted the
last digit of that constant. Its historical source tags are not directly
comparable. Packet bytes and coefficient hashes do not use this diagnostic.

## Verification

`opencl_filmscan3_gpu_parity` compares color and all 36 bands per input
domain, including propagated LL and row padding. At 128×24, 256×256 and
1920×1080 it also compares 24 complete packets per geometry, including
quantizers, scales, 30 full coefficient hashes and committed state.
The additional `--uhd` flag requires a GPU and adds 3840×2160.
See the [Apple silicon receipt](validation/OPENCL_APPLE_20261229.md)
for commands, device identity, failure controls and decoder limits.

Results apply to the tested device and driver. Record software OpenCL
separately. Hardware parity gives no production admission, application
qualification, VC-5 conformance or performance guarantee. A host without
an OpenCL device reports native parity as NOT_RUN.

## Historical stage-only verification on Windows (2026-12-29)

Windows x64, MSVC Release, Ninja, SDK-free standalone configuration with
`CMAKE_DISABLE_FIND_PACKAGE_OpenCL=TRUE`: configuration succeeded, the focused
CTest entries passed 2/2 (`opencl_filmscan3_gpu_parity` 10.55 s;
`opencl_sdk_free_contract` 1.33 s), and the parity binary passed on an NVIDIA
Tesla M4 through the `NVIDIA CUDA` OpenCL platform, driver 582.78 (GPU policy,
344 dispatches, 1,088 buffers created, peak 16,711,680 bytes, live 0 after all
calls). Mutating the Y colour coefficient 1499 to 1500 in the kernel source made
the GPU parity run fail, and the restored source passed again. The SDK-free
contract test rejected a planted `#include <CL/cl.h>` header and a binary copy
whose import name was changed to `OPENCL64.dll`. Other vendors, drivers, native
plane sessions and quality profiles remain NOT_RUN. The full standalone gate
result is recorded in the Draft PR receipt.
