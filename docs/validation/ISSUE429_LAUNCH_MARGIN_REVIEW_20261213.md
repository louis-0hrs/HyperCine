# Issue 429: independent re-measurement of the launch-timing receipt after #441

**REVIEW / MEASUREMENT EVIDENCE** — production deadlines, output caps, cleanup
semantics, failure classifications and `tools/compat_process.py` are unchanged.
No budget is proposed. This document re-measures the merged receipt
`ISSUE429_WINDOWS_LAUNCH_TIMING_20261212.md` on the tree that followed it and
records where that receipt still describes current `main` and where it does not.
It is not a hosted CI result and not a containment repair.

## Exact identities

SHA-256 digests in this table are over CRLF-normalised bytes, matching a Windows
checkout; over the repository's LF blobs the digests differ.

| Item | Value |
| --- | --- |
| Reviewed receipt | `docs/validation/ISSUE429_WINDOWS_LAUNCH_TIMING_20261212.md`, blob `ee8a1317`, SHA-256 `e08aae37` |
| Receipt's measured base | `6a3924844fa2455bc271f6e6ddffca64faf7b366`, tree `5f34b819` |
| Current `main` at measurement | `0f75e87fd92638422b6c1c1da916acd33f28131e`, tree `ab888f7a` |
| `tests/test_compat_qualification.py` | base blob `b27b48d`, SHA-256 `28ada70b` (identical to the reviewed receipt's stated hash); main blob `778204c`, SHA-256 `38844d65` |
| `tools/compat_process.py` | base blob `49a2412`; main blob `cdb2f69`, SHA-256 `94bede98` |
| Merged after the receipt | `bbeb8eb`, tree `41abbf3` (`#383`/`#441`) |
| Frozen `upstream/` | `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8` on both trees |

Host: Windows 11 Pro `10.0.26100`, x86_64, AMD EPYC 7601, 16 logical CPUs,
Python 3.12.10 in normal mode. The probe is **not part of this repository**: it
imports the two maintained files from an isolated worktree of each tree and
starts independent busy Python workers, which is the reviewed receipt's own
protocol (N = 0 nominal, N = 128 = 8x oversubscription). Both trees were measured
in the same session and hour, so the comparison below is an A/B under identical
conditions. The host carried unrelated work at about 25% CPU before the sweeps;
the nominal point is therefore not an idle host, which makes it a less
favourable condition than the reviewed receipt's.

## Re-measured as stated

| Reviewed claim | This measurement | Verdict |
| --- | --- | --- |
| Scalar `run_bounded(sys.executable, timeout=5)`, slowest nominal launch 323.4 ms | 20 launches (10 attempts, `str` and `Path` forms), all PASS, 219–313 ms; 10 cold-start probes 250–297 ms | CONFIRMED |
| The same at 8x oversubscription: slowest 2652.0 ms, 53% of the budget | 20 launches at 128 workers, all PASS, 1578–2531 ms, worst 51% of the budget | CONFIRMED, `NOT_REPRODUCED` stands |
| `test_inherited_pipe_descendant` costs 5.80 s at nominal | 3/3 PASS, 5.828 / 5.859 / 5.922 s | CONFIRMED |
| `test_closed_pipe_descendant_cleanup` at nominal: 12/12 PASS, about 2.06 s | 8/8 PASS, test-process wall 2.78–3.16 s | CONFIRMED |
| Witness command at nominal: median 591.5 ms, "8.4x margin" | base `6a39248`: **0.562–0.594 s** | CONFIRMED **for that base only** |
| The same witness command on current `main` | **1.406–1.485 s**, readiness and total coincide within noise | **2.37–2.64x the reviewed figure** |

The witness discrepancy is causal rather than host noise: in the same session the
base tree reproduces 0.56–0.59 s while current `main` needs 1.41–1.49 s, and
`bbeb8eb` rewrote the shared `DescendantWitness` handshake that this fixture
uses after the receipt merged. On current `main` the nominal margin is
**3.37–3.56x**, not 8.4x. The scalar, inherited-pipe and nominal closed-pipe
margins of the reviewed receipt still hold.

## The reproduced failure class on both trees

`test_closed_pipe_descendant_cleanup`, 8 attempts at 128 workers:

| Tree | Result | Attempt wall | Failure classes |
| --- | --- | ---: | --- |
| `6a39248` (reviewed base) | **8/8 PASS** | 14.0–25.0 s | none |
| `0f75e87` (current `main`) | **8/8 FAIL** | 17.6–23.8 s | 7 exceptions + 1 assertion failure |

The reviewed receipt's 2 of 8 failures did **not** reproduce at its own base
here — 0 of 8 failed under the same load — so that base rate is not reproduced
and 0 of 8 does not establish that the class cannot occur at the base. It was
every attempt on current `main`. A separate 3-attempt capture on `main` shows
both maintained signatures, captured rather than inferred:

```
compat_process.ToolFailure: tool timeout
  (tools/compat_process.py, _run_windows)
AssertionError: 'descendant readiness handshake failed' is not None : descendant readiness missing
  (tests/test_compat_qualification.py, assert_contained)
```

## Decision input for Draft #449

The reviewed mechanism conclusion holds: the pre-readiness phase — the pair of
cold interpreter starts — is essentially the whole command cost. On current
`main`, readiness and total coincide; on the base, total is readiness plus about
30 ms. The same measurement removes the expectation that anchoring alone buys
robustness:

| Witness command at 128 workers | Attempts | Range | Above the unchanged 5 s `RUN_TIMEOUT` |
| --- | ---: | ---: | ---: |
| `6a39248` (reviewed base) | 6 | 3.17–6.30 s | 1 of 6 |
| `0f75e87` (current `main`) | 6 | 5.20–6.55 s | 6 of 6 |

On current `main`, launch-anchored readiness alone already exceeds the
five-second deadline in every sample, before any window-anchoring question.
Anchoring the fixture's windows at `command()` therefore cannot fix the dominant
`tool timeout` class: the deadline that fires is the one the test passes to
`run_bounded`, which anchoring does not move. Anchoring can still fix the
narrower `descendant readiness missing` class, where the construction-to-launch
gap consumed the readiness window; that class is real on `main` (3 of 11
attempts) and is the one #449 addresses, but it is not the class that now fails
nearly every loaded attempt.

Two further facts about #449 itself: its head `ddfa34b` is based on `a116816`,
before `bbeb8eb`'s rewrite of the same file, and its branch contains none of the
merged instance-identity, exit-observation or stop-channel machinery
(`instance_token`/`observe_process_exit` occurrences: 0 on `ddfa34b`, 12 each on
`main`). A rebase that dropped those would reintroduce the recycled-identifier
and masked-failure defects `#441` fixed, so the anchoring change needs a rebase
onto current `main` before any merge decision.

## Build and gate evidence on this tree

- Fresh strict SDK-free Ninja configure of this branch: exit 0 (58.6 s configure, 1.3 s generate), MSVC `19.44.35207`, CMake 3.31.12, `HYPERCINE_BUILD_UPSTREAM=OFF`, `HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_TESTS=ON`, `HYPERCINE_BUILD_BENCHMARKS=OFF`, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, CUDA/Vulkan/Metal off.
- Release build: exit 0, 137 of 137 targets.
- `ci/run_standalone.py --system Windows --machine x86_64`: `{"status": "PASS", "registered_tests": 181, "passed_tests": 181, "ctest_parallel_jobs": 1}`, 2086.82 s, 0 failed, no CTest skips.
- `ci/check_upstream_immutable.py`: PASS, frozen tree `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`; `git status --porcelain upstream/` empty.
- Publication privacy guard: passed for the staged change; pseudonymous author and committer.

## What this document does and does not establish

- Established: the reviewed scalar, inherited-pipe and nominal closed-pipe numbers
  reproduce on this host; its witness-cost figure and the margin derived from it
  describe base `6a39248` only and are stale by 2.37–2.64x on current `main`; the
  closed-pipe control fails every attempt at 8x oversubscription on `main` with
  two maintained signatures; launch-anchored readiness alone already exceeds the
  five-second budget there.
- Preserved: the original #425 first failure and the #426 first failures are
  untouched; nothing was rerun to green, and the 2-of-8 base class is reported as
  not reproduced rather than as a contradiction.
- Not established: no hosted CI, sanitizer, macOS/Linux, native GPU, corpus,
  codec, VC-5, GoPro or pixel result. One Windows host, synthetic pure-Python
  load. The 128-worker point is a stress condition, not a normal operating point,
  so no new budget, deadline or exclusion is proposed by this document.

## Next action

The owners of this receipt and of #449 decide with these numbers whether the
positive descendant budgets change. The reproducer's minimum requirement is that
#449 is rebased onto current `main` with `#441`'s machinery intact before any
merge decision, because anchoring alone does not restore the control under this
load and its branch is stale against the file it edits.
