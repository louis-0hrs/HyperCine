# Linux leak-check scope — finding A13

Tracking: [#364](https://github.com/louis-0hrs/HyperCine/issues/364) (follow-up
register item "Linux leak-check coverage"), dispatch [#62](https://github.com/louis-0hrs/HyperCine/issues/62).
Pull request: [#465](https://github.com/louis-0hrs/HyperCine/pull/465).

This note records one bounded correction: the hosted sanitizer matrix disabled
LeakSanitizer for Linux with a macOS-only justification, and nothing in the
repository read or enforced the difference. It makes no conformance, pixel,
GoPro, SMPTE VC-5, product or native-GPU claim.

## The defect

`.github/workflows/ci-standalone.yml`, step *Full CTest, architecture and
external decode gate*:

- The step runs where `runner.os != 'macOS'`, so on a hosted runner it is the
  Linux x64 or the Windows entry of the matrix.
- Its `ASAN_OPTIONS` was the single unconditional value
  `detect_leaks=0:halt_on_error=1`, and the adjacent comment explained it with
  "AppleClang ASan on arm64 does not support LeakSanitizer".
- The matching measurement is in `ci/STANDALONE.md`: on a native AppleClang
  arm64 host, `detect_leaks=1` gave 4 of 25 passing because the runtime rejects
  the option there. That observation is about macOS, which this step never
  runs on.

So the workaround was correct for the macOS lane and wrong for the Linux one:
the `Linux x64 ASan UBSan` matrix entry has run its whole sanitizer suite with
leak detection switched off since that value was introduced. The status text
was never wrong about the sanitizer; it simply described the wrong platform.

## The correction

- `.github/workflows/ci-standalone.yml`: the option is scoped to the matrix
  entry, `detect_leaks=1:halt_on_error=1` for the sanitized entry and
  `detect_leaks=0:halt_on_error=1` for the others, and the comment names the
  platform it belongs to. Pins, permissions, timeouts and every other step of
  the workflow are untouched.
- `ci/leak_scope.py`: a stdlib-only verifier over the real workflow file. The
  job that runs the controls installs no YAML parser, so it reads the text and
  refuses, with a fixed code: `L0` the file is unreadable, `L1` the gate step
  is missing, duplicated or moved, `L2` the ASan options do not enable leak
  detection with a failing exit, `L3` the step could also run on macOS, `L4`
  the matrix no longer contains `Linux x64 ASan UBSan`, `L5` the step or its
  environment is spelled in a shape this reader does not model. Nothing is
  guessed; an unrecognized shape fails closed.
- `ci/test_ci_performance.py`: the previous assertion required the
  unconditional value, so it locked the defect in. It now requires the
  platform-scoped value, and six controls cover the real workflow plus one
  refusal per code.
- `ci/compute_policy/tests/reviewed_step_changes.json`: one reviewed
  whole-step inverse (`pr` 465, `source` `990b835`) so
  `test_native_job_steps_unchanged` still reproduces the frozen step digest.

## What was actually executed

### Local, Windows x86_64 (Windows 11 AMD64, 16 logical CPUs, MSVC 14.44.35207,
CMake 3.31.12, Ninja 1.13.2, Python 3.12.10, Git 2.56.0.windows.2)

- `ci/test_ci_performance.py`: **32/32 PASS** in normal, `-O` and script mode.
- `ci.compute_policy.tests.test_routing_scope`, `ci.test_workflow_event_matrix`,
  `ci.test_runner_capability`, `ci.test_ci_performance`, `ci.test_standalone_gate`:
  **159/159 PASS** in normal and `-O`.
- `ci/check_upstream_immutable.py`: **PASS** at frozen tree `837528ef…`.
- Discriminating control on the previous workflow: the two assertions that pin
  this contract are **RED** (`L2 ASAN_OPTIONS`, and the unconditional line
  present), and **GREEN** on this tree. The workflow file was restored
  byte-identically after the control.
- Full strict SDK-free standalone Release CTest at this tree: **173
  registered, 172 PASS, 1 failed, 0 CTest skips**, 1901.13 s. The failure is
  `test_vc5_synthetic_ledger_optimized`, whose `git status` call in
  `tools/vc5_synthetic_packet.py` exceeds its 3 s bound on this host under
  load; `git diff origin/main -- tools/ tests/ CMakeLists.txt` is empty, so
  that file and every C++ test are byte-identical to `main`, and re-running
  only that test in the same build tree passes in 87.31 s. It is the known
  #303/#456 identity-probe budget, not a result of this change, and it is not
  reported as a pass here.

### Hosted, `pull_request` at branch head `aae5380`

The `pull_request` runs check out GitHub's test merge
`30bcf84e2fa4adbf74bb8618a267886507921f8a`, whose parents are the current
`main` `9c3f8873ff0b35a90c4b0c3ddd74ec7b667c91f2` and this head
`aae5380edc0b08ed41b31aaaa33661bb821f4a64`, and whose tree
`87e2fcf3ab49476f60fd74cda234977752e9afcd` is identical to this head's tree.
The receipts below therefore belong to this change.

| Workflow | Job | Result |
| --- | --- | --- |
| [Standalone 48425974214](https://github.com/louis-0hrs/HyperCine/actions/runs/48425974214) | Windows MSVC x64 Release | **173/173 PASS**, 295.13 s, unsanitized entry |
| same | Linux x64 Release | **173/173 PASS**, 182.14 s, unsanitized entry |
| same | Linux x64 ASan UBSan | **173/173 PASS**, 624.73 s, logged `ASAN_OPTIONS: detect_leaks=1:halt_on_error=1` |
| [CPU Reference 48425973822](https://github.com/louis-0hrs/HyperCine/actions/runs/48425973822) | Windows MSVC CPU-only | 103 registered, **101 PASS, 2 explicit SKIP, 0 fail**, 315.29 s |
| [CUDA 48425974244](https://github.com/louis-0hrs/HyperCine/actions/runs/48425974244) | Linux compile-only, inventory gate | **SUCCESS** (compile and negative controls only) |
| [Routing 48425974217](https://github.com/louis-0hrs/HyperCine/actions/runs/48425974217) | Workflow routing contract | **SUCCESS**, `Ran 63 tests`, frozen step gate `Ran 18 tests` in both modes |
| [Privacy 48425973834](https://github.com/louis-0hrs/HyperCine/actions/runs/48425973834) | Publication privacy, installed Windows hooks | **SUCCESS**, 158 scanner and 102 hook tests |

The two CPU skips are `standalone_sdk_decode_3_packets` and
`ffmpeg_oracle_qualification`. They are reported as skips, never as passes.

The Linux x64 ASan/UBSan entry is the qualification this slice was for: with
leak detection enabled it reports 173 tests passed, so the hosted Linux
sanitizer suite is leak-clean at this tree. That is a hosted runtime result on
`ubuntu-24.04` with the workflow's sanitizer flags, not a claim about any other
compiler, platform or build.

## Integration correction after independent review

The original L4 check only found the sanitizer job name and an `ON` somewhere
in the matrix text. It did not bind them to the same entry. The combined
#461/#468/#465 integration parses each of the two actual `fromJSON` arrays and
requires one exact Linux Release tuple (`sanitize=OFF`) and one exact Linux
ASan/UBSan tuple (`sanitize=ON`) in each branch. Runner, system, architecture,
capability and build configuration are bound as well. Swapped flags, a disabled
normal branch, missing/duplicate/misassigned entries and duplicate JSON keys are
refused. Relevant YAML mapping, step and environment keys must be unique plain
keys; quoted aliases cannot override a value while evading the reader.

The hosted Linux sanitizer step now runs `ci/check_leak_runtime.py` before the
full suite, with the same inherited `ASAN_OPTIONS`. A tiny synthetic fixture
must exit zero when its allocation is freed, then exit nonzero with the actual
LeakSanitizer diagnostic for one intentionally leaked 37-byte allocation. Both
modes use the same executable and options. Compilation, runtime and retained
diagnostic output are bounded, and only a portable verdict is printed.

The runtime-control unit tests pass on the integration host. The actual native
smoke is **BLOCKED** there because LeakSanitizer rejects its ptraced process
environment, including the clean control. That refusal is retained; detection
is not disabled. The new hosted Linux sanitizer job must supply the actual
clean/leak receipt before this integration is accepted. The historical hosted
results above apply only to their named older source tree.

Action pins and the leak option are integrated together. Their whole-step
inverse registrations are kept in chronological order, followed by the new
runtime-call inverse; the frozen baseline digests are unchanged.

## Original #465 boundaries

- macOS AppleClang arm64 still rejects `detect_leaks=1`; local macOS leak
  checking remains **NOT_RUN** and unchanged, as `ci/STANDALONE.md` records.
  The macOS lane is not touched by this change.
- The Windows entry has no AddressSanitizer, so its `ASAN_OPTIONS` is unused
  there and no leak result is claimed for MSVC.
- No LeakSanitizer run was possible on the local Windows host, so the local
  receipt above is the build and CTest result only.
- No conformance, pixel, GoPro interoperability, SMPTE VC-5, product,
  performance or native-GPU evidence is added or implied. #259, #46, #303, #381,
  #383 and #321 keep their own owners and scopes.
- `upstream/` is unchanged (`git status --porcelain upstream/` empty); no
  workflow pin, permission, timeout, CTest registration, test budget, corpus or
  codec source is modified, and no release, Ready transition, merge, dispatch or
  rerun is performed.
