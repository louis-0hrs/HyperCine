# Issue 364: pinned Windows-reference corpus artifacts are read at an admitted extent

**TOOL-SAFETY RECEIPT ONLY** — not a codec, encoder, GoPro-SDK, SMPTE VC-5 or
conformance result. It records a bounded-read change in one validation tool and
the controls that were actually executed. No manifest, packet, table or pixel
comparison changed.

## Exact identities

Code head `0becf3f0fb9b74f5a52708cf84030291ce0b6a56`, tree
`e3b2e316b546e5016ac32faac66d8d6534700ba5`:

| Item | Value |
| --- | --- |
| Source base | `275957cfc5bbd2c0037dbb1c0cb8fed88c1630f3` (`origin/main`) |
| `tests/validate_windows_reference.py` | `4a6794c136c722db0bfeb1505221302d75d68ccf` |
| `tests/test_windows_reference_bounds.py` | `dab5c6e9b5d47102cabea8f3eebb4afbcc601de0` |
| `CMakeLists.txt` | `bac744cab42dd3a7066008c801c2af37ac24beb2` |
| `ci/run_standalone.py` | `c49f60dfb1dcb5c534a32d6f4b364483040906a0` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS, `git status --porcelain upstream/` empty) |

The blob hashes are read back from the commit with `git show <head>:<path>`.
Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10,
CMake/CTest 3.31.12, MSVC 19.44. CUDA, Vulkan and Metal are off; no GPU path is
involved.

## The defect this closes

`tests/validate_windows_reference.py` read every `--corpus-root` artifact with
`path.read_bytes()` before comparing it to the pinned digest:

- `verify_artifacts()` and `inspect_inventory()` buffered all manifest
  artifacts, including `sdk.cfhd` and `cuda.cfhd`, with no size bound.
- `inspect_inventory()` then re-read `sdk.cfhd` and `cuda.cfhd` with
  `read_bytes()` for `reference_sample.verify_sample()`.
- `main()` read the tier-A `sdk.cfhd` reference again with `read_bytes()`.

A replaced, grown, truncated or non-regular artifact (FIFO, device, directory)
therefore cost its declaration-independent size first, and the pinned length
was only consulted after the bytes were already in memory.

## The change

`read_pinned()` opens the artifact once with `O_NOFOLLOW | O_NONBLOCK`, checks
the descriptor is a regular file of exactly the manifest-declared
`byte_length`, accumulates the bytes in chunks of at most 1 MiB, and reads one
probe byte past the admitted extent that is never returned. The manifest is
verified against the repository pin in `load_manifest()` before any declared
length is admitted. A fixed 64 MiB `MAX_ARTIFACT_BYTES` ceiling refuses a
manifest-declared extent before the file is opened; the only supported
1920x1080 input is 8,294,400 BGRA bytes, so the ceiling leaves headroom.

Every refusal names the public manifest label (`sdk.cfhd`, `cuda.cfhd` or the
manifest-relative path) and never the caller's corpus pathname. The CLI's
existing fixed `FAIL: Windows reference validation rejected` message is
unchanged. `inspect_inventory()` and the tier-A reference now select the
manifest entry that `verify_artifacts()` already verified instead of rebuilding
a hard-coded directory name.

## Controls

`tests/test_windows_reference_bounds.py`, 19 tests (18 executed here, the
POSIX FIFO arm skipped on Windows):

- exact pin returns the bytes; a zero-length pin reads empty;
- shorter, grown, missing and directory artifacts are refused;
- invalid extents (`-1`, `MAX_ARTIFACT_BYTES+1`, `1.0`, `"5"`, `True`, `None`)
  are refused before `os.open` is called;
- the chunk cap and the one-byte probe are pinned with a recording stream,
  including a stream that returns more than it was asked for;
- truncation and growth after the size check are refused;
- `inspect_inventory()` and `verify_artifacts()` refuse a grown artifact and
  the oversized declared extent before opening;
- no refusal contains the caller's path;
- a source-shape control keeps all five external reads on `read_pinned()`.

## Executed here

Native Windows 11 `10.0.26100`, x86_64, Python 3.12.10, MSVC 19.44,
CMake/CTest 3.31.12; no GPU path.

- `python -B tests/test_windows_reference_bounds.py` → **18 pass, 1 skip**
  (the POSIX FIFO control); with `-B -O` the same.
- `tests/test_windows_reference.py` 10 pass; `test_report_provenance.py`
  7 pass; `test_reference_sample.py` 10 pass.
- `ci/test_standalone_gate.py` **46 pass** normally and under `-O`.
- Fresh strict SDK-free Release configure (`HYPERCINE_BUILD_STANDALONE=ON`,
  upstream off, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, benchmarks off)
  registers **183** tests: the 181 of `main` plus
  `windows_reference_bounds` and `windows_reference_bounds_optimized`.
- Targeted CTest: 2/2 pass, 1.79 s.
- One complete serial `ctest -C Release -j1 --output-on-failure`:
  **183/183 PASS, 0 failed**, 1960.50 s, exit 0. The two new registrations
  passed in under a second each.

### Mutation controls

Single-rule mutations in a disposable copy outside the repository; the
unmutated copy was green before and after each run:

| Mutation | Result |
| --- | --- |
| `read_pinned()` restored to `path.read_bytes()` | 14 RED |
| chunk cap removed (`stream.read(remaining)`) | 1 RED (chunk-cap control) |
| growth probe removed | 2 RED |
| over-return guard removed | 1 RED |
| `fstat` size check removed | 4 RED |

## Limits

- No private corpus replay: the synthetic controls prove the admission rule,
  but no `--corpus-root` execution is claimed here.
- The POSIX FIFO arm is unexecuted on this Windows host by design; a Linux run
  must supply it. No hosted CI result is claimed for this head.
- No PSNR, pixel, decoder, encoder, SDK, SMPTE VC-5 or interoperability result
  follows from this change. Other audited unbounded readers are separate
  slices; #364 remains open.

## Next action (one)

Independent review of the bounded-read change at head `0becf3f`, with the FIFO
arm supplied by a Linux execution and hosted CI treated as hosted evidence.
