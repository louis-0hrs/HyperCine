# Issue #13 S2: A2 Compute Sanitizer on the fail-closed decoder test

This covers the **fail-closed target only** under all four tools. It does not
qualify the decoder for promotion. The tested source was the unmodified PR #12
head `c4a5e913054819d73dc40d15fde4ffd9f104b5a4`, tree
`5e421eefe78002559c0dd0e229c8927ac3f8324e`. Its delta from code parent
`b11b3da4c6be4cc7005cf634162e3bd1b662f387` does not touch source, build inputs,
tests or fixtures. This evidence-only change does not alter those inputs either.

Main `0212cedea51dd98b0049a1d8c3d1ebee6469cc15` (tree
`79e970f987358cc216aec4a69868011aaf4ec69b`) did not contain the Phase 3B-2A
fail-closed or diagnostic control targets. Use the phase branch, not main, to
reproduce. The [December 23 #12 runs][dec23] and [#586][586] cover other targets;
this slice neither repeats them nor changes their receipts. [#754][754] binds
historical evidence, and [#755][755] archives it. This receipt is separate from
those paths.

## Reproduction

Linux x86_64, Debian 13, kernel 6.12.107; NVIDIA A2 (CC 8.6), driver
550.163.01; CUDA 12.4.131, Compute Sanitizer 2024.1.1.0; GCC 14.2.0 for C/C++
and GCC 13.3.0 as nvcc host compiler; CMake 3.31.6, Ninja 1.13. No other compute
process was present at each A2 preflight. Run serially on an idle A2; do not
stop other users' jobs. Use a fresh `out` directory with sufficient space.
From the pinned source root:

```bash
out=$(mktemp -d)
mkdir "$out/tmp"
export TMPDIR="$out/tmp" LC_ALL=C
b="$out/build"
cmake -S . -B "$out/graph" -G Ninja -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_BUILD_TESTS=OFF -DHYPERCINE_BUILD_BENCHMARKS=OFF
cmake -S . -B "$b" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DHYPERCINE_ENABLE_CUDA=ON -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF -DCMAKE_CUDA_ARCHITECTURES=86
ctest --test-dir "$b" -N
ninja -C "$b" -t targets all | grep -E '^test_decode_phase3b2a_failclosed:|^sanitizer_launch_control:'
cmake --build "$b" --parallel 10
```

Both configures and the 214-step build exited 0. `ctest -N` exited 0 and
listed 44 tests, including `test_decode_phase3b2a_failclosed`; the diagnostic
control is a build target, not a CTest entry. Upstream OFF was configure-only.

```bash
cs() {
  local name=$1 tool=$2 rc=0 expected=0
  shift 2
  local extra=()
  [[ $tool != memcheck ]] || extra=(--leak-check full)
  local peers log="$out/$name.tool" app="$out/$name.stdout"
  [[ ! -e $log && ! -e $app && ! -L $log && ! -L $app ]] || return 2
  [[ $name != control-violate ]] || expected=99
  peers=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader) || return 2
  if [[ -n "$peers" ]]; then echo 'GPU busy; stop here' >&2; return 75; fi
  timeout --kill-after=20s 600s compute-sanitizer --tool "$tool" "${extra[@]}" \
    --print-session-details --error-exitcode 99 --log-file "$log" \
    "$@" >"$app" 2>&1 || rc=$?
  printf '%s exit=%s\n' "$name" "$rc" || return 2
  if (( rc != expected )); then
    (( rc != 0 )) || return 1  # An undetected violation is a failure.
    return "$rc"
  fi
  [[ -f $log && -s $log && -f $app && -s $app ]] || return 1

  local line summary='' leak='' wrote=0 ordered=0 complete=0 passes=0 last=''
  while IFS= read -r line || [[ -n $line ]]; do
    case "$line" in
      '========= Invalid __global__ write of size 4 bytes') wrote=1 ;;
      '========= LEAK SUMMARY:'*) [[ -z $leak ]] || return 1; leak=$line ;;
      '========= '*' SUMMARY:'*) [[ -z $summary ]] || return 1; summary=$line ;;
    esac
  done <"$log" || return 1
  while IFS= read -r line || [[ -n $line ]]; do
    case "$line" in
      SKIP*|FAIL*) return 1 ;;
      'clean kernel launches=1 values_ordered=yes') ordered=1 ;;
      'control complete') complete=1 ;;
      'PASS '*)
        [[ $last != 'PASS all_failclosed_cases '* ]] || return 1
        (( ++passes ))
        last=$line ;;
    esac
  done <"$app" || return 1

  if [[ $name == control-violate ]]; then
    local positive='^========= ERROR SUMMARY: [1-9][0-9]* errors?$'
    # Retain this diagnostic's leak total separately from the clean runs.
    local totals='^========= LEAK SUMMARY: [0-9]+ bytes leaked in [0-9]+ allocations?$'
    (( ordered && wrote )) && [[ $summary =~ $positive && $leak =~ $totals ]] || return 1
    return 0
  fi
  (( ! wrote )) || return 1
  if [[ $tool == racecheck ]]; then
    [[ $summary == '========= RACECHECK SUMMARY: 0 hazards displayed (0 errors, 0 warnings)' ]] || return 1
  else
    [[ $summary == '========= ERROR SUMMARY: 0 errors' ]] || return 1
  fi
  if [[ $tool == memcheck ]]; then
    [[ $leak == '========= LEAK SUMMARY: 0 bytes leaked in 0 allocations' ]] || return 1
  fi
  if [[ $name == control-clean ]]; then
    (( ordered && complete )) || return 1
  else
    (( passes == 22 )) || return 1
    [[ $last == 'PASS all_failclosed_cases (19 negative cases exercised)' ]] || return 1
  fi
}
cs control-clean memcheck "$b/tests/sanitizer_launch_control" --clean || exit $?
# Run --violate only inside compute-sanitizer.
cs control-violate memcheck "$b/tests/sanitizer_launch_control" --violate || exit $?
for tool in memcheck initcheck racecheck synccheck; do
  cs "failclosed-$tool" "$tool" "$b/tests/test_decode_phase3b2a_failclosed" "$PWD" || exit $?
done
# With the A2 still available:
ctest --test-dir "$b" --output-on-failure
```

## Results

| Tool on `test_decode_phase3b2a_failclosed` | Exit | Report | Test's negative-case count |
| --- | ---: | --- | ---: |
| memcheck + full leak check | 0 | 0 errors; 0 bytes leaked in 0 allocations | 19 |
| initcheck | 0 | 0 errors | 19 |
| racecheck | 0 | 0 hazards displayed (0 errors, 0 warnings) | 19 |
| synccheck | 0 | 0 errors | 19 |

Each target log has a Linux/CUDA 12.4/driver 550.163.01 session header, a
summary, and a separate application transcript with the same 22 `PASS` lines
(including the final 19-case count). No target skipped. The test verifies BGRA
hash parity on a successful decode and checks ticket rejection, first-error
preservation, stale-ready rejection and slot recovery across injected GOP-1
and progressive FIELDPLUS failures. There were no sanitizer suppressions,
kernel filters or launch limits.

Memcheck's clean control exited 0, verified ordered GPU output and reported
zero errors/leaks. The bad control exited 99 with `Invalid __global__ write of
size 4 bytes`, 34 total errors and 128 bytes in one leaked allocation on the
aborted diagnostic path. This leak is not from the decoder. The control proves
memcheck detects the injected write, not that every other tool can detect every
class of fault. See the [sanitized transcript](DECODE_ISSUE13_A2_FAILCLOSED.txt).

The complete, unmodified CUDA Release CTest suite exited 0: **44 passed, 0
failed, 0 skipped** in 974.48 seconds. The suite's fail-closed test also
passed without Compute Sanitizer. This is native regression evidence, not
an extra sanitizer cell or an exact-head Windows result.

## Fail-closed regression control

In a detached, disposable worktree of the same tested commit, change only the
DAG color submission guard in `src/cuda/decode_phase2e_pipeline.cu`, just before
the `ev_color_stop` event record: replace `NoteCudaFailure(color_error)` with
`NoteCudaFailure(cudaGetLastError())`. Configure it with the same Release
options, but build `test_decode_phase3b2a_failclosed` only. From each source
root, run its own binary as follows, without Compute Sanitizer, on the idle A2:

```bash
timeout --kill-after=20s 120s "$b/tests/test_decode_phase3b2a_failclosed" "$PWD"
```

The mutation build exited 0; its binary exited 1 with `FAIL DAG submission
failure must not publish a ticket`. Running the separate, unmodified binary
again exited 0 with all 19 negative cases. The mutation was never present in
the test or publication tree. This tests that the regression detects a lost
submission error; the memcheck control independently tests instrumentation.

## Limits and next step

The failure injection is deterministic, not a real driver or hardware fault.
No host ASan, Windows/WDDM, `sm_52`, private corpus or external-oracle parity
was exercised. No dedicated repeated Phase-3B0 heap investigation was run;
passing it once in the CUDA suite neither reproduces nor resolves the
historical Windows heap-corruption failure. The known frozen-SDK oracle
out-of-allocation read is also outside this device-sanitizer result. Keep #13
and #12/#16 promotion on hold. Next Linux slice: scoped host ASan with its
own detection control; keep Windows exact-head heap follow-up separate.

[dec23]: https://github.com/louis-0hrs/HyperCine/pull/12#issuecomment-7983611780
[586]: https://github.com/louis-0hrs/HyperCine/pull/586
[754]: https://github.com/louis-0hrs/HyperCine/pull/754
[755]: https://github.com/louis-0hrs/HyperCine/pull/755
