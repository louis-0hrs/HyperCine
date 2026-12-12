# Bounded live-measurement fixture reads — #381, 2026-12-11

One input-handling increment for the compatibility qualification tool
(`tools/compat_qualification.py`). It closes one gap; it does not qualify a
codec, decoder or interoperability row.

## The gap

`inventory()` already read every committed fixture through
`bound_artifact()`, which checks the name, refuses a directory or symlink,
reads at the manifest's declared length plus one byte and binds the result to
the declared SHA-256. `live_measurements()` did not use that path: it read its
four packets with `(fixtures / group / name).read_bytes()`, so a
caller-supplied `--fixtures` tree — a directory, a FIFO, an empty, a truncated
or a grown packet — was buffered in full before any declaration was consulted.
The `--ffmpeg`/`--ffprobe` path was the one remaining unbounded fixture read in
the tool.

## What changed

- `LIVE_SAMPLES` names the four packets the live measurement consumes, so the
  emitter's selection and the admission cannot drift apart.
- `manifest_record()` returns the single manifest declaration for a named
  fixture and refuses a tree that declares none.
- `bound_sample(root, name)` reads one packet at its own declared extent via
  the existing `bound_artifact()`.
- `live_measurements()` admits all four packets **before** hashing or running
  the FFmpeg/ffprobe executables, then decodes the admitted bytes.

The inventory, matrix schema, admitted scope, backlog, digests, committed
matrix output and non-live paths are unchanged. The committed test matrix
(`compat_qualification_committed_matrix`) produces the same result.

## Controls

`tests/test_compat_qualification.py` gains `LiveSampleAdmission` (11 tests; the
POSIX FIFO arm is a host-gated skip on Windows). Each arm asserts the fixed
public reason, and the CLI arm asserts exit 2, the fixed message and that the
fixture root is absent from stdout/stderr with no traceback.

| Arm | Result |
| --- | --- |
| Declared packets read at their declared extent | PASS |
| Real committed packets read at their pinned digests | PASS |
| Grown 64 MiB sparse packet refused, `tracemalloc` peak < 8 MiB | PASS |
| Empty packet refused | PASS |
| Directory refused | PASS |
| Symlink refused (Windows reparse / POSIX `O_NOFOLLOW`) | PASS |
| Manifest that omits the packet refused | PASS |
| Inadmissible packet refused before the decoder is touched | PASS |
| Real CLI refuses with exit 2, no path, no traceback | PASS |
| Source contains no `read_bytes()` and does call `bound_sample()` | PASS |
| Writer-less FIFO refused without blocking | SKIP on Windows (POSIX only) |

The 64 MiB sparse file is far larger than the 8 MiB traced-memory ceiling, so
only a full read reaches it; the ceiling also sits above the interpreter's own
allocation noise at module import.

## Mutation control

In a disposable copy outside the repository, replacing `bound_sample()`'s body
with `(root / name).read_bytes()` turned five of the new arms RED
(`empty`, `grown`, `linked`, `manifest_without`, source-shape) and two into
errors (`directory`, `inadmissible-before-decoder`); the two positive arms and
the FIFO skip stayed green. Restoring the bounded read returned all arms to
green in normal and `-O` Python.

## Tests actually run

Native Windows 11 `10.0.26100`, x86_64, Python 3.12.10, MSVC 19.44,
CMake/CTest 3.31.12, CPU-only, no GPU path.

- `python -B tests/test_compat_qualification.py` **125 tests, 0 failures,
  19 skips**; `-B -O` the same. Skips are pre-existing host-gated arms plus the
  new POSIX FIFO arm.
- Mutation as above; restored copy green.
- Strict SDK-free Release configure (`HYPERCINE_BUILD_STANDALONE=ON`, upstream
  off, CUDA/Metal/Vulkan off, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`,
  benchmarks off) registers **179** tests; serial `ctest -C Release -j1
  --output-on-failure` at the final content gave **179/179 PASS, 0 failed,
  1893.60 s**, exit 0, no rerun and no exclusion. The two registered
  `compat_qualification_matrix` variants took 47.88 s and 48.05 s and the
  committed matrix 0.56 s.

Hosted results for this head are reported in the PR and the issue handoff,
not assumed here.

## Limits

Validation-tool resource and input-handling behaviour only. No codec, encoder,
decoder, pixel, SDK, SMPTE VC-5 or interoperability result is added or implied.
The extent is the existing per-artifact admission (`MAX_ARTIFACT_BYTES`, the
manifest declaration + 1 byte), not a measured memory limit. The FIFO arm is
unexecuted on this Windows host; a Linux run must supply it.
