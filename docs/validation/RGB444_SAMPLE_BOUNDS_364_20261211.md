# Issue 364: the frozen RGB444 sample is read at an admitted extent

**TOOL-SAFETY RECEIPT ONLY** — not a codec, encoder, GoPro-SDK, SMPTE VC-5 or
conformance result. It records a bounded-read change in two validation tools and
the controls that were actually executed. No packet, table or pixel comparison
changed.

## Exact identities

First cycle, code head `a1de6e1755736b4dc1a28a3e8251526a8186c0d4`:

| Item | Value |
| --- | --- |
| Source base | `fb6dd6979186c95259c6d35dc3ed3acbd6793766` (`main`) |
| `tools/rgb444_p12_prescale_audit.py` | `48a3e18fe2d6e83f229f45a54bcbb26404fe3d1f099257102e0f564aa132da2b` |
| `tools/rgb444_prescale_probe.py` | `e1397563d7bcd06d91559a214ddf9e5ce79a57ad3aed85323735676f8df6d630` |
| `tests/test_rgb444_sample_bounds.py` | `a0d2d1ed67c2af6ec285861b5ed7864091ee13489880ab1cd11419907624e6ad` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS) |

Second cycle (the review correction), code head `32483d7`:

| Item | Value |
| --- | --- |
| Source base | `15691807856df29a61ba796106a569705d1b1b1a` (first cycle's docs head) |
| Commit / tree | `32483d7e9cc1c6f87db67ed2b1b2047340ce4a9b` / `9adb4ae44605483cd4479bd046ae99fd2568780f` |
| `tools/rgb444_p12_prescale_audit.py` (`git show HEAD:`) | `3a07da7ebfa36d7dd065e1e45e515ddcbcb1cba3d97b50a395b0c9a33787bd2b` |
| `tools/rgb444_prescale_probe.py` (`git show HEAD:`) | `5bfb72b1bbe9f1bba14d8c3e9e36a1ce01e280fcbea0f1f9955b4c176a6fabb3` |
| `tests/test_rgb444_sample_bounds.py` | `670c420674dd4972e2386687c38f0c489be7e9686b55adbe1252889221f11838` |
| Frozen `upstream/` tree | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` (`ci/check_upstream_immutable.py` PASS, `git status --porcelain upstream/` empty) |

This clone has `core.autocrlf=true`, so the two tool blobs are checked out
with CRLF: the worktree copies hash as `dcd41157…` and `e1397563…`, and
Python's universal newlines make the two spellings identical program text. The
test module is LF in both. The byte hashes above are the ones read back from
the commit.

Host: Windows 11 Pro `10.0.26100`, 16 logical CPUs, Python 3.12.10,
CMake/CTest 3.31.12, MSVC 19.44. CUDA, Vulkan and Metal are off; no GPU path is
involved.

## The defect this closes

Both tools read the container with `args.avi.read_bytes()` before this PR:

- **Bounded by nothing.** The whole `--avi` was buffered before the pinned
  SHA-256 was compared, so a replaced or grown sample cost its full size first.
  The probe tool performed no `is_file()` check at all, so a FIFO, device or
  directory reached `read_bytes()` directly.
- **Anchored to a pathname, not to a descriptor.** The digest and the
  interpretation did come from *one* in-memory buffer, so the first cycle's
  sentence about two pathname lookups was wrong: they could not diverge. What
  was missing is an admission — a regular descriptor taken from an opened parent
  handle, a size bound before the bytes are buffered, and a refusal that does
  not name the caller's file.

The audit tool's own `is_file()` check made a directory or FIFO fail earlier,
but that check was a second pathname lookup, it did not bound a regular file's
size, and for a missing file it printed `sample not found: <path>`, echoing the
caller's path. The first cycle's blanket "no path is printed" claim was
therefore false for the audit's missing `--avi`; its CLI control only ran the
over-budget case, which does reach the guarded read. The probe tool had neither
check.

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

## The review correction

The independent review of the first cycle found the conflicting precheck that
the paragraph above still left in place:

1. `rgb444_p12_prescale_audit.py` still evaluated the caller's `--avi` in its
   `is_file()` admission loop and called `fail(f"{label} not found: {path}")`.
   A missing file therefore printed the caller's path, and a directory or FIFO
   failed in that loop instead of in the guarded read. The loop now names only
   the two frozen sources, which are public repository names, and every failed
   sample admission goes through the fixed refusal.
2. The module's CLI controls only checked a non-zero exit and the absence of
   the path, and only for the over-budget case on the audit tool. They now
   assert each entry point's exact fixed stderr for missing, empty, over
   budget, directory, symlink and (POSIX) writer-less FIFO, with no path and no
   traceback.

The caller's pathname now appears exactly once in each tool, in
`read_sample(args.avi)`; a source-level control enforces that count instead of
the vacuous `args.avi.is_file()` literal, which the pre-fix code never
contained either.

## Controls at `a1de6e17` (first cycle)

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
unexecuted, so the no-blocking arm remains unverified on this platform. The
"source shape" row was vacuous: it looked for the literal `args.avi.is_file()`,
which the pre-fix code never contained because it bound `args.avi` through a
loop tuple. The second cycle replaces it with a count.

## Controls in the second cycle (review correction)

Thirteen controls, twelve executed and passing, one host-gated POSIX skip:

| Control | What it checks | Result |
| --- | --- | --- |
| within budget | each of the two wrappers returns the exact bytes of a 4 KiB synthetic file | PASS |
| over budget | each wrapper refuses a sparse `MAX_SAMPLE_BYTES + 1` sample, `tracemalloc` peak < 1 MiB | PASS |
| empty file | each wrapper refuses an empty sample | PASS |
| directory | each wrapper refuses a directory `--avi` | PASS |
| missing file | each wrapper refuses a path that does not exist | PASS |
| symlink | each wrapper refuses a symlink to a regular file (the `Directory` contract; a host without `os.symlink` reports a skip) | PASS on this host |
| entry points, four inadmissible samples | both CLIs print their exact fixed stderr for missing, empty, over budget and directory, with no caller path and no `Traceback` | PASS |
| entry points, symlink | both CLIs print the same fixed stderr for a symlink | PASS |
| FIFO (POSIX) | both CLIs print the same fixed stderr for a writer-less FIFO without waiting | SKIPPED on this host, not a PASS |
| child deadline budget | twelve child processes at `CHILD_TIMEOUT 12 s` stay below the `TIMEOUT 180` the module's registration declares (144 s), read from `CMakeLists.txt` | PASS |
| one place only | the caller's pathname occurs exactly once in each tool, in `read_sample(args.avi)` | PASS |
| real sample | `read_sample()` of the frozen sample reproduces `ce018f56…` | PASS |
| budget admits the frozen sample | the retained sample is below both tools' 32 MiB extent | PASS |

## Mutation controls

All mutations were applied in a disposable copy of `tools/`, `tests/`,
`CMakeLists.txt`, `upstream/Codec`, the frozen sample and
`src/cpu/rgb444_transform.cpp` outside the repository, and the same module was
run there.

1. `read_sample()` replaced by `path.read_bytes()` in **both** wrappers —
   twelve controls RED, one skip: the module-level over-budget, empty and
   symlink arms of both wrappers, and the CLI over-budget, empty and symlink
   arms of both entry points. The within-budget, missing, directory,
   real-sample, budget and source-count controls stayed GREEN.
2. Only the **audit** wrapper unbounded — exactly six RED, all attributed to
   `rgb444_p12_prescale_audit`: its module-level over-budget, empty and
   symlink arms and its CLI over-budget, empty and symlink arms. The probe's
   arms stayed GREEN.
3. Only the **probe** wrapper unbounded — the symmetric six RED, all
   attributed to `rgb444_prescale_probe`; the audit's arms stayed GREEN.
4. The audit's original `is_file()` admission tuple restored, with
   `fail(f"{label} not found: {path}")` — three RED: its CLI missing and
   directory arms, where the caller's path was printed, and the
   one-place count, which then saw `args.avi` twice. The probe stayed GREEN.

The restored copy was green in both normal and optimized Python, and the
restored tools reproduced the pinned digest and the 24-packet inventory.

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

### Second cycle

The configure stage is unchanged and still registers **181** tests; this cycle
modified no registration.

- Run 1, full serial `-j1`, no exclusions: **180/181 PASS, 1 failed**,
  `test_vc5_synthetic_ledger`, 2001.10 s. That module's generator
  (`tools/vc5_synthetic_packet.py`) calls
  `git status --porcelain --untracked-files=normal` with a 3-second timeout;
  the call raised `subprocess.CalledProcessError` inside `cli_artifacts()`, so
  the generator exited 1. Its optimized registration passed in the same run
  (100.10 s), and the module passed standalone immediately afterwards, 10/10
  in 90.57 s. Recorded as a host-timing flake in the ledger lane, not
  suppressed and not claimed as related to this change; #429 covers that
  class of scheduler-sensitive deadline.
- Run 2, the same full serial `-j1` command at this content and without
  exclusions: **181/181 PASS, 0 failed**, 1980.20 s, exit 0. Both ledger
  registrations passed here (91.41 s and 85.91 s), `rgb444_sample_read_bounds`
  in 5.08 s, `rgb444_sample_read_bounds_optimized` in 5.82 s and the
  pre-existing `rgb444_p12_prescale_audit` in 0.57 s, all inside the
  unchanged `TIMEOUT 180`.

Run 2 is the gate this receipt relies on; run 1 is reported because excluding
it would hide a red result.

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

## Hosted execution in the second cycle

Code head `32483d7`; GitHub tested the merge checkout `a01a412` (this branch
merged with `main` `38c4fda`). Every job passed:

| Job | Result |
| --- | --- |
| Standalone full decode (Linux x64 Release) | **181/181 PASS**, 0 failed, `skipped_count: 0`, 2 parallel jobs, 185.50 s (wall 186.36 s) |
| Standalone full decode (Linux x64 ASan UBSan) | PASS |
| Standalone full decode (Windows MSVC x64 Release) | PASS, 5 m 3 s |
| Windows MSVC (CPU-Only Build & Tests) | PASS |
| Linux GCC (CUDA-ON full build, no GPU) / CUDA-ON inventory gate | PASS / PASS |
| Publication privacy (all new commits) / Installed privacy hooks (Windows) | PASS / PASS; the push event's hook job is skipped by the workflow's own guard |
| Quality state (Linux x64 / Windows MSVC x64), RCA160 Python 3.9 / 3.12 | PASS |

On the Linux job `rgb444_sample_read_bounds` passed in 0.46 s and
`rgb444_sample_read_bounds_optimized` in 0.55 s, with `skipped_count: 0`, so
the `mkfifo` arm executed there for the third and fourth time in this PR's
history — again under a hosted job. `rgb444_p12_prescale_audit` passed in
0.06 s in the same run.

## Limits, plainly

This is a validation-tool resource and race change. It does not qualify a codec,
an encoder, a decoder, a pixel comparison or any interoperability claim, and it
says nothing about the frozen sample's content beyond its already-recorded
digest. The bound is a fixed extent chosen from the retained sample size, not a
measured memory limit, and it admits a sample up to 32 MiB. The POSIX FIFO
control was not executed on this Windows host; it executed only inside the
hosted Linux jobs above and nowhere else, and each of those was a hosted run at
2 parallel jobs, not an independent one. This is still a resource bound on two
validation tools, not a codec, pixel or conformance result. The pinned
`off_t`/stat contract and the `p6_output_paths` primitives remain the property
of their own lanes.

The second cycle does not widen any of this. Its symlink arm is a Windows
reparse-point refusal and a POSIX `O_NOFOLLOW` refusal, not a guarantee about
every Windows reparse type or about substitute drives. The fixed refusal is a
single message without the caller's path; it is not an attempt to make the
tool's exit status, its timing or its memory use reproducible. The
`test_vc5_synthetic_ledger` failure in run 1 is diagnosed from its traceback
and from the generator's 3-second `git status` timeout; it was not fixed here,
because that lane belongs to its own owner.

## Next action

Independent review of the review correction at the second cycle's code head:
the audit's precheck removal, the exact-stderr CLI controls, the one-place
count and the child-deadline budget. The POSIX FIFO arm in the second cycle
has only hosted Linux executions and no independent one, and this Windows host
still reports it as a skip.
#37 and the frozen-reference audit stay open; no merge, release or conformance
claim is made here.
