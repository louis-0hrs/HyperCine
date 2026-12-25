# Backend capability matrix — issue #34, slice S1

Status: **current implementation**, measured on the session query in
`src/core/encoder_capability.cpp`. This page is the executable form of that
query, not a plan and not a product claim. `ctest -R backend_capability_matrix`
reads the two machine-readable blocks below and runs every row through
`CheckEncoderCapability` / `CheckNativePlaneCapability`. A row this page
declares as admitted has to be admitted by the library, and a row it declares as
refused has to come back with exactly the declared primary reason and without an
allocation permit. When the two disagree the test fails; neither side is repaired
by the test.

The rows are not a backend wish list. They describe what a caller may ask of this
revision and what it is told when the answer is no.

## How to read a row

`device backend geometry format quality verdict primary`

- `device` is the host the row was reasoned about. `cpu` is a CPU-only host;
  `metal` is a host with a Metal device and nonzero buffer/working-set limits and
  no other GPU; `all` is a host on which every backend is present with nonzero
  limits. A device profile is about presence and limits, never about which machine
  the test ran on.
- `backend` is the requested session backend, not the one that ended up running.
  A row is a request, and `effective_backend` is only asserted separately for
  admitted rows.
- `format` is the caller's storage domain: `bgra8` is interleaved byte storage
  with a byte stride and byte extent, `yuv422p10` is the three caller-owned
  int16 planes in Y, Cr, Cb order with sample strides.
- Admitted rows carry `ExperimentallySupported`: an experimental attempt may
  allocate. No row on this page is an original-SDK reference, a conformance
  result or a pixel-correctness result — `reference_qualified` stays false and
  `reasons.reference_missing` stays set on every row, including the admitted
  ones.

```capability-matrix
# device backend geometry format quality verdict primary
cpu cpu 128x24 bgra8 filmscan3 ADMITTED ExperimentallySupported
cpu cpu 1920x1080 bgra8 low ADMITTED ExperimentallySupported
cpu cpu 1920x1080 bgra8 filmscan2 ADMITTED ExperimentallySupported
cpu cpu 3840x2160 bgra8 filmscan3 ADMITTED ExperimentallySupported
cpu cpu 1920x1080 yuv422p10 filmscan3 ADMITTED ExperimentallySupported
all metal 1920x1080 bgra8 filmscan3 ADMITTED ExperimentallySupported
all cuda 3840x2160 bgra8 filmscan3 ADMITTED ExperimentallySupported
all metal 1920x1080 bgra8 filmscan2 REFUSED ProfileNotQualifiedForBackend
all cuda 1280x720 bgra8 high REFUSED ProfileNotQualifiedForBackend
cpu cpu 4096x2024 bgra8 filmscan3 REFUSED BackendNotQualifiedForGeometry
cpu cpu 7680x4320 bgra8 filmscan3 REFUSED BackendNotQualifiedForGeometry
cpu cpu 4096x4096 bgra8 filmscan3 REFUSED MemoryBudgetExceeded
all vulkan 1920x1080 bgra8 filmscan3 REFUSED BackendNotQualifiedForGeometry
metal metal 1920x1080 yuv422p10 filmscan3 REFUSED ValidButNotImplemented
all cuda 1920x1080 yuv422p10 filmscan3 REFUSED ValidButNotImplemented
```

The source-domain block states which storage domains the session contract can
address at all, independently of a geometry or a backend. `present` means the
domain is admitted on the CPU scalar session and `absent` means it is a known
source format the writer does not implement, so `ValidButNotImplemented` is the
answer. A domain the contract has no enum for does not get a row here at all: it
may only be listed as `absent`, and RGBA4444/alpha is the concrete case this
issue names.

```source-domains
# format presence
bgra8 present
yuv422p10 present
yuy2 absent
rgb48 absent
rgba4444 absent
```

## The refusals the issue names

Each of these is a required row above, so deleting it from this page fails the
test rather than quietly shrinking the claim:

| Request | Answer | Why it is not admitted |
| --- | --- | --- |
| `4096x2024` BGRA FilmScan3 on CPU | `BackendNotQualifiedForGeometry` | the shape is legal, passes the 8,294,400-pixel budget and the geometry validator, but this revision holds no CPU attempt record for it |
| `7680x4320` BGRA FilmScan3 on CPU | `BackendNotQualifiedForGeometry` | 8K is outside the qualified dimension envelope; the envelope flag is read independently of the validator's `length_error`, so 8K does not lose its reason to a budget message |
| native `yuv422p10` planes on Metal | `ValidButNotImplemented` | there is no planes frontend outside the CPU scalar session; reinterpreting the planes as BGRA is refused, not substituted |

`4096x4096` is the row that keeps the budget axis separate: both sides are
inside the qualified dimension envelope, and it is the pixel count that refuses
it, so it answers `MemoryBudgetExceeded` and not a geometry refusal. A taller
shape such as `3840x4320` would answer the geometry reason instead, because its
height is already outside the envelope — which is why this row is not used as the
budget case.

## Q & A that this page fixes

- **Six profiles on CPU, one on Metal/CUDA.** CPU scalar admits all six regular
  profiles. Metal and CUDA admit `filmscan3` only, because
  this tree holds session packet evidence for that profile there and no other. A
  second profile on a GPU backend is `ProfileNotQualifiedForBackend`, not a
  geometry refusal.
- **Vulkan is present but not qualified.** No Vulkan session record exists in this
  revision, so a Vulkan request is refused before any geometry qualification is
  claimed. `backend_not_present` is not what a present Vulkan device reports.
- **Native planes are a storage domain, not a BGRA buffer.** The two addressing
  contracts are not interchangeable, and one may not stand in for the other. The
  native query never falls back to the interleaved entry, and the interleaved entry
  refuses a native configuration instead of reinterpreting it.
- **Admission is not a quality or compatibility result.** These rows state
  admission only. They say nothing about PSNR, generation drift, encoder bytes or
  decoder compatibility — those live in #383, #381 and #11 respectively.

## Slice S2: query → selection, CPU-only

Slices S2.1–S2.5 bind these rows to the selection path: every row runs
through `CheckSessionSourceCapability` and `SelectBackend` with counted test
factories (the CPU scalar factory is real, the Metal/CUDA factories are
identity-bearing fakes that never execute a kernel), the three executable tests
are held in the standalone `REQUIRED` inventory, and the S2.5 check confirms
that two independent `SelectBackend` calls leave earlier result snapshots and
factory counts unchanged while a moved-from `EncoderSession` stays inactive.
This is a CPU-only admission contract check; the GPU rows remain contract
rows, not execution evidence.

## Deliberately not in this slice

No GPU execution, no Vulkan/Metal dispatch, no native pixel or conformance
result, no GoPro or SMPTE VC-5 qualification, no quality threshold and no
private corpus. The sibling slices of #34 (ASIC boundary, ownership/staging,
measurement, real backends) are separate and each needs its own evidence; a green
CPU row here is not one of them. `upstream/` and every encoder kernel are
untouched by this page.
