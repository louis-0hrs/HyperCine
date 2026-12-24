# Media surface and ownership seam (#34 S4)

Status: internal, SDK-free seam delivered by slice S4 of the
[#34 slice plan](https://github.com/louis-0hrs/HyperCine/issues/34). It is not
a public ABI, not a product qualification and does not execute a GPU backend,
allocation or copy. No `include/hypercine/` header changes, and no
`src/cuda/`, `src/metal/` or `src/vulkan/` file is touched.

## Purpose

A frame buffer may live in host-linear memory or in backend-resident device
memory. Before this seam there was no internal type that said which, who owns
it, or whether handing it from a producer to a consumer needs a copy. This
slice adds exactly that vocabulary plus a fail-closed planner:

- `src/core/media_surface.h` — typed `FrameSurfaceDescriptor`, `DeviceIdentity`,
  the move-only `SurfaceHandle` owner, the handoff planner and the handoff log.
- `src/core/media_surface.cpp` — implementation compiled into
  `hypercine_standalone`; pure planning and ownership bookkeeping.
- `tests/encoder_capability/test_media_surface_contract.cpp` — executable
  contract (`media_surface_contract`).
- `tests/test_media_surface_include_boundary.py` — include-boundary and
  document-binding contract (`media_surface_include_boundary_contract`, normal
  and `-O`).

## Typed descriptor

`FrameSurfaceDescriptor` carries geometry (`width`, `height`), the source
domain (`SourcePixelFormat` from `encoder_session_config.h`, reusing the
session vocabulary rather than inventing a second one), `SurfaceStorage` and
`byte_extent`. `DeviceIdentity` records a backend, `confirmed`, vendor id,
device id and driver version.

Descriptor rules (`ValidateSurfaceDescriptor`):

- Geometry must be positive and `byte_extent` must be nonzero.
- A `DeviceBuffer` requires one of the known non-CPU backends (`Metal`, `Cuda`
  or `Vulkan`). An out-of-range backend value is refused even when `confirmed`
  is true. A device buffer may be unconfirmed; the planner then treats it as
  unknown and stages it.
- A `HostLinear` surface must carry the default CPU/unconfirmed identity. A
  host-linear descriptor that claims a device is ambiguous and is refused.
- Unknown enum values are refused, including unknown pixel formats, storage
  kinds and device backends.

`ConfirmedDeviceIdentity` is true only for `confirmed` with a `Metal`, `Cuda`
or `Vulkan` backend; the CPU backend and any out-of-range backend value are
never confirmed. `SameConfirmedDevice` compares backend, vendor id, device id
and driver version and is false whenever either side is unconfirmed, including
two copies of the same default/unconfirmed value or two identical fabricated
out-of-range backend values. A build flag or a caller's guess is not a probe.

## Ownership handle

`SurfaceHandle` is move-only: copy construction and copy assignment are
deleted, so no second handle can alias ownership of the same storage. Moving
transfers the descriptor and the owner token and leaves the source empty with
a default descriptor; the release function runs exactly once on `Reset()`,
move assignment over a live handle, or destruction. `Adopt` validates the
descriptor and refuses a null owner or a null release function.

The owning token is private and is only ever passed back to the release
function captured at adoption. Callers never receive a raw `void*` alias that
they could reinterpret as host or device memory; the descriptor's storage kind
is the only way to ask where the bytes live.

## Handoff decision matrix

`PlanSurfaceHandoff(source, destination)` treats `destination` as the surface
the consumer expects. Validation runs first: an invalid descriptor is
`Refused / InvalidSurface`; a format difference is `Refused / FormatMismatch`
(no silent BGRA/planes domain substitution); a geometry difference is
`Refused / GeometryMismatch` (no crop or rescale); and a destination with a
smaller `byte_extent` is `Refused / InsufficientDestinationExtent`.

| Source | Destination | Kind | Reason | Staging name |
| --- | --- | --- | --- | --- |
| HostLinear | HostLinear | `DirectHostAccess` | `CpuReadsHostLinear` | — |
| HostLinear | DeviceBuffer | `ExplicitStagingCopy` | `HostToDeviceStaging` | `host-to-device-staging` |
| DeviceBuffer | HostLinear | `ExplicitStagingCopy` | `DeviceToHostStaging` | `device-to-host-staging` |
| DeviceBuffer | DeviceBuffer, confirmed same device | `ZeroCopySameDevice` | `ConfirmedSameDevice` | — |
| DeviceBuffer | DeviceBuffer, confirmed different device/backend/driver | `ExplicitStagingCopy` | `CrossDeviceStaging` | `device-to-device-staging` |
| DeviceBuffer | DeviceBuffer, either side unconfirmed | `ExplicitStagingCopy` | `UnconfirmedDeviceStaging` | `unconfirmed-device-staging` |

Zero-copy is therefore possible only on a confirmed same-device match.
Everything else compatible is an explicit, named staging copy carrying the
source byte count; nothing is an implicit copy and nothing silently converts.

## Logging rule

`SurfaceHandoffLog::Record` refuses an `ExplicitStagingCopy` with an empty
staging name or zero staged bytes, refuses a non-copy plan that names a
staging buffer, and refuses a plan with an unknown handoff kind or reason so a
forged plan cannot be recorded as a non-copy decision.
`PlanAndRecordSurfaceHandoff` plans and records in one call so a copy decision
cannot be returned to a consumer without a log entry; refusals are recorded
too, so every decision is visible. `StagingCopyCount()` counts only actual
copies and `Last()` returns the most recent record.

## Include boundary

The seam is internal and SDK-free. No public header under `include/hypercine/`
includes a CUDA, Metal, Vulkan, Direct3D, DXGI, Windows, FFmpeg, VA-API, AMF,
VideoToolbox, OpenCL or SYCL header, and none exposes the seam identifiers.
`include/hypercine/vulkan_frontend.h` remains the SDK-free model: it mentions
`<vulkan/vulkan.h>` only in prose and includes no Vulkan header. The Python
contract scans real headers and seam sources, ignores comments, and proves
itself with planted `<cuda.h>`, `<d3d12.h>`, `Metal/Metal.h` and
`libavcodec/avcodec.h` includes plus a planted header in a scratch copy of the
public tree. The scan covers the `*.h` headers under `include/hypercine/` and
inspects their include directives directly; transitive SDK inclusion through an
intermediate project header is outside this scanner's scope. The existing
`public_header_c`, `public_header_cpp`, `cpu_isa_include_boundary_contract`
and `upstream_off_configure_contract` gates remain unchanged and are re-run as
part of S4 evidence.

## Out of scope

No device probe, no device allocation, no copy kernel, no timing measurement
(S7), no real GPU qualification (S5), no change to the capability matrix,
admission rules or encoder session selection.
