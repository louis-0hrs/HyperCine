<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Early frozen-reference verifier in the standalone gate — Issue #363 S2

## Result and source binding

**Local Windows x86_64 CPU/Python validation: PASS.** The complete Standalone
Release gate ran `184/184` CTests with zero failures, errors or skips in
`2532.84 s` as one serial job.

The worktree base is `63004f4d5d1639350bb2104f5afc08ae381cd06d` (`origin/main`
when the branch was created). Source commit
`2648596171c2e5bc4df1f4f2e328cb7b2596ecc1` adds the workflow step and the
ordering controls; `f853a02d4249153d0abf5d3d1f83e8a387cbc12b` binds the reviewed
whole-step inverse to that commit. The table fingerprints the three files that
carry the change at the measured source commit `2648596`, using canonical Git
blob bytes (`git show 2648596:<path>`).

| File | SHA-256 |
| --- | --- |
| `.github/workflows/ci-standalone.yml` | `9dad3f207fa5b6f5088b80922f3ac89affa81dc828c8eeabfbf9f7726d758b76` |
| `ci/compute_policy/tests/reviewed_step_changes.json` | `dc69d9f2be29d27c53b862d4eae5c3b27e0ed626740f17abd3b19fbec6984605` |
| `ci/test_standalone_gate.py` | `ea783f20880734dcc679375b56c36283aac86b86abe1c8dbae55b2217dec0496` |

`git diff origin/main..2648596 -- upstream/` is empty, and the direct verifier
reports **PASS** on `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`, the 222-file
root tree of original SDK commit `11574d0295771edccadd17af14af74a539f924c7`.

This documentation file was added after the measured run. The binding commit
`f853a02` also postdates the measured source and changes
`ci/compute_policy/tests/reviewed_step_changes.json`; the fingerprints above
describe the measured source tree at `2648596`, not later registry or
documentation commits.

## Change

`ci/run_standalone.py` already ran `ci/check_upstream_immutable.py` inside its
preflight — but only after Configure/Build had already been paid for. The non-Mac
matrix rows of the `standalone` job now run that same unchanged verifier as an
explicit step before `Configure SDK-free build`, guarded by
`runner.os != 'macOS'`. No verifier semantics, path, hash or expected tree were
changed, and the Mac row was not touched.

The frozen whole-step gate in `ci/compute_policy/tests/test_routing_scope.py`
freezes the job's step list against `reviewed_step_changes.json`. The new step is
registered there as one reviewed inverse (`before: null`, `index_after: 3`), so the
frozen digests still reproduce the reviewed baseline instead of being replaced.
The routing test is red in both directions: with the step and no registration it
fails at `unreviewed step`, and with the registration and no step it fails at the
same inversion.

## Discriminating controls

All synthetic and run normal and under `python -O` (53 tests each way). The
unchanged workflow is accepted, and the renderer of the unchanged steps is not
what turns a control red.

| Mutation | Before | After |
| --- | --- | --- |
| remove the early verifier step | accepted | **rejected** |
| move it after Configure SDK-free build / Build | accepted | **rejected** |
| duplicate it | accepted | **rejected** |
| guard changed to `true` or to `runner.os == 'macOS'` | accepted | **rejected** |
| command changed to a no-op | accepted | **rejected** |
| add `continue-on-error`, `shell` or `env` | accepted | **rejected** |

The controls parse by indentation on purpose: PyYAML is installed only for the
routing job, while `ci/test_standalone_gate.py` is registered in CTest on every
standalone lane, so a YAML import there would turn the gate red for a missing
optional dependency.

## Executed checks

| Scope | Result |
| --- | --- |
| `ci.test_standalone_gate` | 53/53 PASS; 53/53 under `-O` |
| `ci.compute_policy.tests.test_routing_scope` | 18/18 PASS; 18/18 under `-O` |
| `ci.test_workflow_event_matrix` | 56/56 PASS; 56/56 under `-O` |
| `ci.test_workflow_hardening` | 47/47 PASS; 47/47 under `-O` |
| `ci.test_runner_capability` | PASS, with its expected refusal line |
| `ci.test_ci_performance` | 41/41 PASS |
| `python ci/check_upstream_immutable.py --repo .` | PASS, tree `837528ef…` |
| Complete Standalone Release gate (Windows x86_64, serial) | **184/184 PASS**, 2532.84 s |
| `ci.test_privacy_guard` and `ci.test_privacy_ci` from `ci/` | **SKIP** (4 + 13 skipped); not run by this change, never a PASS |

## Limits

Windows x86_64 CPU-only, MSVC 19.44, CMake/CTest 3.31.12, Python 3.12.10,
Ninja generator, FFmpeg/ffprobe from a local tool prefix. Native Linux, native
macOS, CUDA compilation, GPU execution, Metal/Vulkan, ASan/UBSan and the private
original-codec corpus were **not executed** by this run.

Hosted GitHub Actions were **NOT_RUN**: no workflow can be started from this
host, so the new step's behaviour on the hosted Windows and Ubuntu runners is
still unobserved and no hosted check count exists. A local green suite is not a
hosted result. The Mac matrix row is unchanged but was not qualified here.

The verifier's own contract, the frozen expected tree and every existing hash are
unchanged, so this work makes no conformance, interoperability, bitstream-parity
or decoding claim. No `upstream/` file, expectation, baseline hash, workflow
outside `ci-standalone.yml` or C++ source was edited.

## Reproduction

From the repository root with CMake/CTest 3.25+, Ninja, MSVC and FFmpeg/ffprobe:

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_BUILD_TESTS=ON \
  -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build build --parallel 3
python ci/check_upstream_immutable.py --repo .
python ci/run_standalone.py --build-dir build --system Windows --machine x86_64
python -m unittest ci.test_standalone_gate ci.compute_policy.tests.test_routing_scope \
  ci.test_workflow_event_matrix ci.test_workflow_hardening
python -O -m unittest ci.test_standalone_gate ci.compute_policy.tests.test_routing_scope \
  ci.test_workflow_event_matrix ci.test_workflow_hardening
python ci/privacy_guard.py --staged
```
