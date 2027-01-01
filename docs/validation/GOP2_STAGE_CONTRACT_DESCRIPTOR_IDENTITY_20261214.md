# Phase-B descriptor identity — 2026-12-14

Independent Windows review of the bounded Phase-B document admission in
[#529](https://github.com/louis-0hrs/HyperCine/pull/529), plus one bounded
correction for the window that review exposed. One input-handling increment:
no codec, decoder, observer, native or interoperability claim.

## Subject of the review

PR head `ea8fc23e6f1d4e62f24e2cff9a5909f36d04dc12`, tree
`b37bafa302de597c733f672c48e14f18b0596200`, base `main` `1b2d4f6`. Host:
Windows 11 x86_64, Python 3.12.10, CPU-only, no GPU path.

The handoff in #364 asked for exactly two platform-specific facts: the FIFO arm
must stay a gated skip, and the symlink arm must exercise the reparse-point
refusal instead of `O_NOFOLLOW`. Both were measured directly, not inferred
from the Linux receipt.

## What the Windows review measured

`python -B tests/test_gop2_stage_contract.py` **25 run, 0 failures, 1 skip**
(0.70 s); `-O` the same (0.57 s); `-W error::ResourceWarning` the same
(0.51 s). The skip is `test_fifo_is_refused_without_blocking`, reported as
`POSIX FIFO only` by its platform gate. The 17 pre-existing contract arms all
stay green.

| Probe | Result |
| --- | --- |
| `O_NOFOLLOW` present on this host | **no** (`O_BINARY` yes) |
| `os.stat(link, follow_symlinks=False)` for a file symlink | `S_ISLNK` true, `S_ISREG` false |
| Symlinked document | refused with the fixed regular-file reason |
| Symlink refusal reaches `os.open()` (guarded call) | **no** - the pre-open stat refuses it |
| Directory / junction (`mklink /J`) lstat | `S_IFDIR`, refused before `os.open()` |
| `NUL` device name | refused with the fixed regular-file reason |
| Mutation `bounded_bytes()` -> `read_bytes()` | **3 failures + 1 error**: grown, sidecar, symlinked RED; directory raises `PermissionError` instead of refusing; empty/truncated, committed-document and source-shape stay green |

The mutation result matches the Linux receipt exactly. The symlink arm proves
the refusal is the reparse-point (lstat) refusal and not an `O_NOFOLLOW`
open: the guard fails the arm if `os.open()` is reached, and it is not.

## The gap this correction closes

`O_NOFOLLOW` does not exist on Windows, so `getattr(os, 'O_NOFOLLOW', 0)` is
`0` there and the descriptor open follows whatever the path names at that
moment. Between the pre-open stat and that open, a writer that replaces the
admitted path with a symlink or a different regular file is followed;
`fstat()` then sees a regular file and its bytes are admitted under the
admitted name.

Deterministic probe: a fault-injected `os.open()` that unlinks the path and
writes a different regular document before opening it made
`bound_document()` return the **replacement** document's parsed content. On
Linux the same replacement is refused by `O_NOFOLLOW`.

The correction compares the descriptor's `(st_dev, st_ino)` with the pre-open
`os.stat(..., follow_symlinks=False)` result and refuses a mismatch with one
fixed reason, `... changed while it was being admitted`. It closes the
substitution on every platform, including Windows where the open flags cannot.

Unchanged: both ceilings, every other fixed refusal reason, the 57-stage /
90-comparison contract, the mismatch total, the PASS/`OWNER_REVIEW_REQUIRED`
gate, the index schema, the sidecar format and every committed document.

## Controls

`tests/test_gop2_stage_contract.py` gains one arm,
`test_document_replaced_before_the_open_is_refused`: a deterministic
fault-injected open replaces the admitted file with a different, still valid
document and requires the fixed identity reason.

- **26 run, 0 failures, 1 platform skip** in normal, `-O` and
  `-W error::ResourceWarning` on this Windows host.
- Mutation of the new rule only (identity comparison removed) in a disposable
  copy: **exactly this arm RED**, the other 25 green - so the arm is sensitive
  to the rule it protects, not to the surrounding harness.
- The mutation of the #529 admission (`bounded_bytes()` -> `read_bytes()`) is
  unchanged: 3 arms RED and one error on Windows, as on Linux.

## Limits

- The comparison is not an atomic open. A writer that replaces the path and
  restores the original file between the descriptor open and the comparison is
  not detected. Windows has no portable Python equivalent of
  `FILE_FLAG_OPEN_REPARSE_POINT`; closing that window needs a native handle
  path, which is not part of this correction.
- Static symlinks, junctions, directories and device names remain refused
  before any open; the FIFO refusal remains a POSIX-only arm and is a gated
  skip on Windows, not a pass.
- Local Windows CPU/Python evidence only. No hosted CI, native GPU, macOS,
  codec, observer or conformance result is claimed or inferred.

## Tests actually run

- `python -B tests/test_gop2_stage_contract.py` - 26 run, 0 failures,
  1 platform skip.
- `python -O -B tests/test_gop2_stage_contract.py` - same.
- `python -W error::ResourceWarning -B tests/test_gop2_stage_contract.py` -
  same.
- Full strict standalone CTest via `ci/run_standalone.py` on this tree:
  **181 registered, 181 passed**, 0 failures, 0 errors, 0 skips, serial
  (`ctest_parallel_jobs` 1), 2196.82 s. `scalar_original_stage_replay` stays
  `NOT_RUN`; the optional NAS corpus and every Windows-binary path remain
  separate and unclaimed.
