# Issue 364: the frozen RGB444 sample is read at an admitted extent

**TOOL-SAFETY RECEIPT ONLY** — not a codec, encoder, GoPro-SDK, SMPTE VC-5 or
conformance result. It records a bounded-read change in two validation tools and
the controls that were actually executed. No packet, table or pixel comparison
changed.

## Exact identities

| Item | Value |
| --- | --- |
| Source base | `fb6dd6979186c95259c6d35dc3ed3acbd6793766` (`main`) |
| `tools/rgb444_p12_prescale_audit.py` | `48a3e18fe2d6e83f229f45a54bcbb26404fe3d1f099257102e0f564aa132da2b` |
| `tools/rgb444_prescale_probe.py` | `e1397563d7bcd06d91559a214ddf9e5ce79a57ad3aed85323735676f8df6d630` |
| `tests/test_rgb444_sample_bounds.py` | `a0d2d1ed67c2af6ec285861b5ed7864091ee13489880ab1cd11419907624e6ad` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS) |

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10,
CMake/CTest 3.31.12, MSVC 19.44. CUDA, Vulkan and Metal are off; no GPU path is
involved.

## The defect this closes

Both tools read the container with `args.avi.read_bytes()`:

- **Bounded by nothing.** The whole `--avi` is buffered before the pinned
  SHA-256 is compared, so a replaced or grown sample costs its full size first.
  The probe tool performed no `is_file()` check at all, so a FIFO, device or
  directory reached `read_bytes()` directly.
- **Path resolution, not a snapshot.** The digest and the interpretation both
  came from one pathname lookup, so the bytes that were hashed and the bytes that
  were parsed could be two different files under a concurrent replacement.

The audit tool's own `is_file()` check made a directory or FIFO fail earlier, but
that check is itself a pathname race and does not bound the size of a regular
file. The probe tool had neither check.

## The change

`read_sample(path)` opens the parent directory with the existing pinned
`tools/p6_output_paths.py` `Directory` primitive and reads the file relative to
that handle at `MAX_SAMPLE_BYTES` (32 MiB). The frozen sample is 9,558,660 B, so
the admitted extent leaves room for a replacement sample without admitting an
arbitrary file. The read is one bounded snapshot: `read_bounded` refuses a
non-regular descriptor, an empty file, a size above the extent, a file that
shrinks below the observed size and a file that grows past it.

Both `main()` functions convert the refusal into one fixed message — a path, a
size, an errno or a traceback is never printed, because the caller's file is not
public evidence. The pinned digest check, the 24-packet inventory, the 72 emitted
table entries, the frozen/declared table comparison and the explicit unresolved
GOP-1 index offset are unchanged.

## Controls actually executed

`tests/test_rgb444_sample_bounds.py`, synthetic files only, registered as
`rgb444_sample_read_bounds` and `rgb444_sample_read_bounds_optimized`:

| Control | What it checks | Result |
| --- | --- | --- |
| within budget | both tools return the exact bytes of a 4 KiB synthetic file | PASS |
| over budget | a sparse `MAX_SAMPLE_BYTES + 1` sample is refused, `tracemalloc` peak < 1 MiB (a whole-file read would allocate its extent) | PASS |
| empty file | an empty sample is refused | PASS |
| directory | a directory `--avi` is refused | PASS |
| CLI over budget | both tool entry points exit non-zero with no path, no `Traceback` | PASS |
| FIFO (POSIX) | a writer-less FIFO `--avi` is refused without waiting | SKIPPED on this host, not a PASS |
| real sample | `read_sample()` of the frozen sample reproduces `ce018f56…` | PASS |
| source shape | neither tool still calls `args.avi.read_bytes()` | PASS |

Eight executed and passing, one host-gated POSIX control skipped and reported as
a skip. The skip is not evidence of anything on Windows; it is recorded as
unexecuted, so the no-blocking arm remains unverified on this platform.

## Mutation control

A disposable copy of `tools/` and `tests/` outside the repository had
`read_sample()` replaced by `path.read_bytes()`, and the same module was run
there:

- `test_over_budget_is_refused_before_it_is_buffered` — RED: no refusal raised.
- `test_empty_file_is_refused` — RED: no refusal raised.
- `test_cli_refuses_an_over_budget_sample` — RED: the unbounded probe read the
  32 MiB sample and then raised `not a RIFF/AVI file` with a traceback.
- The within-budget, directory, real-sample and source-shape controls stayed
  GREEN, which is what a read-scope change should leave alone.

The restored copy was green in both normal and optimized Python.

## Test gate

Strict SDK-free Release configure: `HYPERCINE_BUILD_STANDALONE=ON`,
`HYPERCINE_BUILD_UPSTREAM=OFF`, CUDA/Metal/Vulkan off,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, benchmarks off. The configure registers
**181** tests, two more than the 179 the current `main` registers: the two new
controls are the only added registrations and no existing test was renamed or
removed.

One serial run, `-j1`, no reruns and no exclusions: **181/181 PASS, 0 failed,
0 skipped**, 1889.83 s, exit 0. The two new registrations took 1.81 s and
1.80 s and the pre-existing `rgb444_p12_prescale_audit` 0.50 s inside the
unchanged `TIMEOUT 120`. `compat_qualification_matrix` and its optimized
variant passed here at 44.16 s and 44.64 s; this was a serial run, so it is not
evidence about their behaviour in parallel.

## Hosted execution at `a1de6e17` (first push cycle)

All hosted jobs at this head passed; the standalone Linux job is the run that
executed the POSIX arm this Windows host could not:

| Job | Result |
| --- | --- |
| Standalone full decode (Linux x64 Release) | **181/181 PASS**, 0 failed, `skipped_count: 0`, 2 parallel jobs, 249.34 s |
| Standalone full decode (Linux x64 ASan UBSan) | PASS, 9 m 37 s |
| Standalone full decode (Windows MSVC x64 Release) | PASS, 5 m 28 s |
| Windows MSVC (CPU-Only Build & Tests) | PASS, 5 m 13 s |
| CUDA-ON inventory gate (negative controls) / Linux GCC CUDA-ON build | PASS, 7 s / 7 m 3 s |
| Publication privacy (all new commits) and Installed privacy hooks (Windows) | PASS; the push event's hook job is skipped by the workflow's own guard |
| Quality state (Linux x64 / Windows MSVC x64), RCA160 Python 3.9 / 3.12 | PASS |

On that Linux job `rgb444_sample_read_bounds` passed in 0.26 s and
`rgb444_sample_read_bounds_optimized` in 0.41 s, and the suite reported **zero
skips**, so the `mkfifo` arm ran there instead of being gated out. That is the
only place the no-blocking control has actually executed; the Windows host
still has no execution of it.

## Limits, plainly

This is a validation-tool resource and race change. It does not qualify a codec,
an encoder, a decoder, a pixel comparison or any interoperability claim, and it
says nothing about the frozen sample's content beyond its already-recorded
digest. The bound is a fixed extent chosen from the retained sample size, not a
measured memory limit, and it admits a sample up to 32 MiB. The POSIX FIFO
control was not executed on this Windows host; it executed once on the hosted
Linux job above and nowhere else. This is still a resource bound on two
validation tools, not a codec, pixel or conformance result. The pinned
`off_t`/stat contract and the `p6_output_paths` primitives remain the property
of their own lanes.

## Next action

Independent review of the bounded-read change and of the two added
registrations; the POSIX FIFO arm has one hosted Linux execution and no
independent one.
#37 and the frozen-reference audit stay open; no merge, release or conformance
claim is made here.
