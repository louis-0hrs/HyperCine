<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under the MIT License or Apache License, Version 2.0.
     See LICENSE-MIT and LICENSE-APACHE for details. -->
# Experimental OpenCL stage frontend

`HYPERCINE_ENABLE_OPENCL` is off by default. The optional internal stage
frontend uses the system OpenCL ICD, OpenCL 1.2 headers, a device with an
available OpenCL C 1.2 compiler, and an implementation supporting the required
integer and buffer operations. It is not a public codec API or a session
backend. On macOS the system OpenCL framework is used; on other systems the
OpenCL development headers and loader must be installed separately.

`DiscoverDevice` and the constructor select the first available GPU with a
compiler by default. If none exists they report unavailability or throw,
respectively. An explicit `false` argument permits any OpenCL device for
experiments; such a device must not be reported as a GPU unless `is_gpu` is
true. Selection does not fall back to scalar CPU execution. The device name,
platform, driver and OpenCL versions identify the actual selected device;
source revision identifies the embedded kernels. A constructor also builds
those kernels, so device discovery alone does not prove kernel execution.
`dispatch_count()` counts successfully enqueued kernels, including a dispatch
whose later readback fails.

The stage functions convert BGRA8 to CG709 Y/Cr/Cb, or apply the 2-6 horizontal
or vertical wavelet. Color input is top-down with inverted row addressing and
chroma sampled from even columns; output planes use the order Y, Cr, Cb. Wavelet
source and destination strides are in `int16_t` elements; BGRA input stride is
in bytes. Conversion needs an even width of at least 2 and positive height;
horizontal wavelet needs even width at least 6, and vertical wavelet needs even
height at least 6. Other dimensions must be positive. Each output stride must
cover the active row. The caller must provide valid non-overlapping output
storage for all active rows; raw plane pointers carry no allocation size, so
the frontend cannot validate the actual caller-owned allocation. BGRA input
has an explicit byte extent and must cover its last active row. Only active
output elements are changed; row padding is preserved. Invalid geometry,
strides, sizes, and unavailable resources are refused with exceptions before
successful output publication.

Intermediate planes are staged in 16-byte-aligned host allocations with
16-byte-padded row pitches and transferred to bounded device buffers. Caller
rows can have different pitches; only their active bytes are copied. Per-buffer allocation is limited by the device's maximum allocation,
one quarter of global device memory, 512 MiB and signed kernel-index bounds;
the combined input/output device buffers are additionally bounded to 512 MiB.
These are ceilings, not reservations; device allocation can still fail. Calls
are synchronous and read back all results before copying them to the caller.
If a blocking read reports an error, the frontend refuses further stage calls;
construct a new frontend to retry. The failed call does not publish any output,
and its staging storage is retained until frontend destruction. A test seam
simulates an unsuccessful final read enqueue after earlier reads complete; it
does not inject or qualify an actual driver failure.
No device-resident input, zero-copy, concurrent sharing of one frontend instance,
or allocation-free steady-state behavior is promised.

This is stage-level experimental functionality only. It does not select OpenCL
in an encoder session, implement the three-level writer, qualify any quality
profile, or establish GoPro, external-decoder or SMPTE interoperability. GPU
and software OpenCL results must be identified separately. Successful stage
comparisons establish correctness only for the tested device, driver, source,
geometry and input vectors; they are not performance claims.
