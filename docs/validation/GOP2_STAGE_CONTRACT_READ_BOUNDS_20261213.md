# Phase-B stage-contract document admission — 2026-12-13

One input-handling increment for the Phase-B stage-contract tool
(`tools/gop2_stage_contract.py`). It closes one gap; it does not qualify a
codec, decoder, native observer or interoperability row.

## The gap

The tool reads five kinds of caller-supplied JSON through
`json.loads(path.read_text())`:

- `--stages`/`stage_observations.json` and `--candidate`/`stage_comparison.json`,
  the two documents the whole seal/verify contract compares against,
- the `--observer` private-observer index, whose `sources[]` are then digested,
- `--stages`/`phaseb_index.json` on the verify path,
- every per-artifact `.json` sidecar and the `<name>.sha256` sidecar line.

`read_text()` buffers whatever the path holds, so a directory, a FIFO, a symlink,
an empty, a truncated or a grown document was read in full before any
declaration was consulted, and the parse error named the traceback rather than
the input. `tools/compat_qualification.py` got the same admission in #494; this
tool never had it, so the ceiling claim was true for one validation tool and
false for its Phase-B sibling.

## What changed

- `DOCUMENT_LIMIT` (16 MiB) and `SIDECAR_LIMIT` (256 KiB) are the declared
  extents: the two committed phaseb indices are ~160 KiB each, the committed
  Phase-B index is a few hundred KiB, and a per-artifact sidecar is a few KiB.
- `bounded_bytes(path, name, limit)` refuses a non-regular path **before**
  opening it (`os.stat(..., follow_symlinks=False)`, then
  `os.open(..., O_NOFOLLOW)`), refuses a declared size above the ceiling, reads
  at most ceiling+1 bytes, refuses a file that grew past the ceiling while it was
  read, and re-checks the descriptor with `fstat`.
- `bound_document()` parses the admitted bytes and turns a decode/parse failure
  into one fixed reason; `bound_sidecar()` decodes the admitted sidecar line.
- `seal()` and `verify()` use those three helpers instead of `read_text()`, so
  every Phase-B input is admitted before the parser, the observer `sources[]`
  digest loop or the byte comparison sees it.

The contract itself is unchanged: the 57 original stages, 90 comparisons, the
mismatch total, the PASS/`OWNER_REVIEW_REQUIRED` gate, the index schema, the
sidecar format and every committed document stay identical. The tool contains no
`read_text()` call any more.

## Controls

`tests/test_gop2_stage_contract.py` gains `BoundedDocumentTests` (8 tests; the
POSIX FIFO arm is a host-gated skip on Windows). Each arm asserts the fixed
public reason and, for the CLI-shaped refusals, that no path and no traceback
escapes.

| Arm | Result |
| --- | --- |
| Committed phaseb index read at its declared extent equals the plain parse | PASS |
| Grown 16 MiB+1 sparse document refused, `tracemalloc` peak < 8 MiB | PASS |
| Empty and truncated document refused with the fixed reason | PASS |
| Directory and missing document refused | PASS |
| Symlinked document refused (`O_NOFOLLOW`, `follow_symlinks=False`) | PASS |
| Writer-less FIFO refused without blocking | PASS on Linux |
| Sidecar accepted at its line shape, non-ASCII and over-ceiling refused | PASS |
| Tool source contains no `json.loads((args.…` / `'.json').read_text()` | PASS |

The 16 MiB+1 sparse document is far larger than the 8 MiB traced-memory
ceiling, so only a full read reaches it.

## Mutation control

In a disposable copy outside the repository, replacing `bound_document()`'s
`bounded_bytes()` call with `path.read_bytes()` turned three arms RED and one
into an error: `grown` (the 16 MiB document was buffered and the ceiling
reason was lost), `symlinked`, `sidecar` (its ceiling no longer applies),
`directory` (errors instead of refusing). The `empty`/`truncated`,
`committed-document` and source-shape arms stayed green, which is expected
because the bounded and the unbounded read agree on a well-formed small file.
The FIFO arm **hangs** under the mutation — a writer-less FIFO blocks the
reader forever — which is the defect this admission removes; it was therefore
dropped from the mutant copy and run only against the fixed tool.

## Tests actually run

Native Linux x86_64 `6.12.107+deb13-amd64`, Python 3.13.5 (GCC 14.2.0),
CMake/CTest 3.31.6, 48 logical CPUs, CPU-only, no GPU path.

- `python3 -B tests/test_gop2_stage_contract.py` **25 tests, 0 failures,
  0 skips** (0.28 s); `-B -O` the same 25 (0.29 s); `-W error::ResourceWarning`
  clean. The 17 pre-existing arms are unchanged.

This is local Linux CPU/Python evidence only. No hosted CI, native GPU, macOS,
Windows, codec, observer or conformance result is inferred from it.
