<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# RCA-195 band-0 producer relation — fail-closed source contract

This is slice S4 of the #195 plan. It covers the documented wrapper relation,
a validator, tests and their mandatory registration. It carries the six-file
proposal from #695 onto the current inventory. The implementation and the
separate typed overload from #578 are unchanged.

- `tools/rca195_band0_relation_contract.py` re-derives the guards below from
  `src/core/decode_task_graph.cpp` and `src/core/decode_task_graph.h`
  (whitespace-normalised, comment-stripped), models and enumerates the derived
  relation, and refuses a frozen reference-tree path in both the documentation
  record and the machine record. `--check` is the default and exits 1 on drift.
  `--self-test` checks each refusal reason.
- `tests/test_rca195_band0_relation.py` holds the committed-record, refusal,
  drift and subprocess controls.
- CTest `test_rca195_band0_relation_contract` runs that file. It is registered
  in `tests/decode_task_graph/CMakeLists.txt`, and the standalone gate inventory
  lists it as mandatory.

## Source anchors

Both wrapper files match the composed tree carrying the #144 two-stage
spatial-to-temporal chain, whose wavelet2 lowpass extends the plane key. The
S4 base was `a990379dd077346491017411a59445e32bd5f543` (tree
`931fcb6bc20fff0e3e4c757c42c07a63647112f3`); this receipt is refreshed for
the composed source. The structural pass
(`derive`) tolerates line movement. The committed check compares every row here
with the LF-normalized source and compares the current enumeration below with
the computed model. Historical results cannot satisfy either check.

| File | LF SHA-256 | Lines |
| --- | --- | ---: |
| `src/core/decode_task_graph.cpp` | `f38d1cccbc08a211b0cc8e06ceb95f9811cbdbc89cc33cc038322251308651bb` | 636 |
| `src/core/decode_task_graph.h` | `382ddfb6c915cbd8d0bc7dffbabcf4b06b978c8e366a2c8c925a828fe08e3434` | 533 |

## The relation derived from source

| Rule id | Function | Signature line | Guard lines |
| --- | --- | ---: | --- |
| `producer-existence` | `DecodeTaskGraph::validate()` | 40 | duplicate key 52, duplicate edge 64, producer lookup 65–66, missing producer 67, successor 68, cycle 79 |
| `producer-binding` | `DecodeTaskGraph::DecodeTaskGraph()` | 83 | validation 91, node construction 96, producer lookup 105–106, successor 110, producer slot 111 |
| `input-slot` | `input_published()` / `input()` (positional) | 380 / 385 | bounds and selected input 382–383 / 387–388 |
| `joint-admission` | `admitted_input()` | 351 | stop/error precedence 357, acquire-load 360, zero version 361, generation 364, payload and length 365–366, joint admission 371 |
| `plane-key` | `publish_plane()` | 245 | key from publication target 254, key guard 258, extent 270, budget 275, copy commit 279 |
| `plane-publication` | `publish_plane()` | 245 | state 251, version 252, field checks 253, extent 270, budget 275, copy commit 279 |
| `typed-plane` | `input_plane()` | 287 | generation 294, stop/error 295, producer slot 296, key comparison 299, `admitted_input()` 303, extent 308 |
| `producer-relation` | `TaskKey::operator==` | 49 | equality of channel, transform, level, frame and band |

What the graph admits today:

- **Producer existence.** `DecodeTaskGraph::validate()` looks every declared
  input key up against the complete `TaskKey` of every task; duplicate task
  keys, a repeated per-task input and a cycle are `InvalidGraph`. A band-0 input
  is therefore admitted only when a task with that exact `(channel, transform,
  level, frame, band)` exists. The check binds both complete `std::find_if`
  calls, their task and node ranges, the declared input key, absence checks,
  successors and the ordered source slots built by the constructor.
- **Joint admission.** `admitted_input()` returns a readable view only when the
  graph is not stopped, no error was recorded, the version is non-zero, the
  published generation matches, and address and length are jointly the
  graph-owned copy. The Python model uses object identity for shared storage.
  Equal byte values from a separate allocation cannot authorize a read.
- **Plane key.** `publish_plane()` accepts only channel <= 2, band <= 3,
  transform 0 and level 2, 4 or 5, and at level 2 only band 0 (the wavelet2
  lowpass). Levels 4 and 5 carry bands 0..3 for the spatial and temporal
  inputs. The parsed guard yields `max_channel=2`, `max_band=3`,
  `transform=0`, `levels=[2, 4, 5]`, `lowpass_level=2`, `lowpass_band=0`.
- **Typed read.** `input_plane()` binds generation, the full `TaskKey` tuple
  (channel, band, level, transform, frame), `admitted_input()` and the stored
  extent; another band's plane does not satisfy the edge. The untyped
  `input(index)` declaration at header line 208 is positional and does not
  check channel, band or extent.

## Enumerated relation

Plane-key space from the derived bounds (channel 0..3, transform 0..1,
level 0..6, frame 0..1, band 0..4): **560 examined, 54 admitted, 506
refused.** Admitted: level 5 and level 4 with bands 0..3, and level 2 with
band 0, for channels 0..2 and transform 0. Refused: level 2 with band >= 1,
channel 3, transform 1, bands >= 4 and every other level. All six derived examples hold:
high-level band 0 admitted, lowpass band 0 admitted, lowpass highpass refused,
foreign channel refused, foreign transform refused, band above bound refused.

Producer-relation model (`validate_topology`, 9 cases): **3 accepted, 6
rejected**. Accepted: a single producer with no edges; a consumer naming a
declared band-0 producer; a consumer declaring the lowpass input before band 0
by key. Rejected: an undeclared band-0 producer; another channel's band 0; a
repeated band-0 input; duplicate task keys; a band-0/lowpass cycle; an empty
graph. Joint-admission model: **1 admitted state, 11 refused single-field
variants** (stopped, error, zero version, foreign generation, null address,
zero bytes, empty owned bytes, foreign address, equal bytes with a different
owner, length mismatch, missing owned bytes).

## Mutations and self-test

`--self-test` copies the two sources and this record into a scratch tree,
accepts the control, then applies one mutation per case and requires the
contract to refuse it for its stated reason. The expected summary is
`RCA195-SELFTEST: PASS (39 cases refused for their stated reason)`.

| Scope | Cases | Coverage |
| --- | ---: | --- |
| Source | 28 | 7 producer-existence, 4 producer-binding, 1 producer-relation, 2 input-slot, 6 joint-admission, 4 plane-key, 2 plane-publication and 2 typed-plane |
| Documentation | 10 | Both hashes and both line counts, plane, producer and joint totals, reference path, host path and required marker |
| Machine record | 1 | Reference path |

The separate storage control admits a shared five-byte object, rejects an
equal copy and retains the length, version, generation, error and stop checks.
The parser checks specific source fragments. Compiled graph tests remain
necessary to check runtime behavior.

## Windows counterexample (2026-12-30)

MSVC 19.44 x64 Release, C++17, with two valid task callbacks and a nonzero
synthetic generation. The level-4 consumer requested `(0, 0, 5, 0, 0)`.
Only the producer's band changed between calls to `DecodeTaskGraph::validate`.

| Source | Band 0 declared | Only band 1 present |
| --- | --- | --- |
| Unmodified graph | admitted | InvalidGraph |
| Scratch copy with only the validation lookup changed to `std::find_if_not` | InvalidGraph | admitted |

The previous checker accepted the reversed lookup. The mutation stayed in
a disposable copy. The production graph and its checked source hashes are
unchanged. Current strict and hosted results belong to the exact PR head.

## Historical requalification (2026-12-28)

Merged head `7d90c40fc25a6dfde68209ec32aa41f570ef35ed` (tree
`88bc3178acbef096da9ba6ca021290c8f6c49d21`), base `main`
`d97fb04c2716221387b9a83358077e777574a808` (tree
`68aff876303a9ba587cf6a69c360007b3280c885`), as amended by this
documentation-only receipt commit. The first forward merge onto `a094c9fc`
(`88edeeff`, tree `7acdfcf2`) resolved the two standalone-gate conflicts
against the then-live inventory (160 mandatory specs, 70 command sources) and
re-derived the anchors above from the moved wrapper sources: main added only a
test-hook wait wrapper and its header declaration before `validate()`, which
shifts the anchors by a constant without changing any guard. While that head
was being pushed, `#790` merged as `59483d95` and added two target-bound
rgba4444 frame specs, so the second forward merge resolved the single
`ci/test_standalone_gate.py` conflict against the 162-spec inventory and kept
the single new #195 S4 spec: 163 mandatory specs and 71 command sources. Then
`#565` merged as `c40761c0` and added the target-bound
`filmscan3_writer_chunk_cap` spec, so the third forward merge resolved the
single `ci/test_standalone_gate.py` tuple conflict against the 163-spec
inventory and kept the single new #195 S4 spec: 164 mandatory specs and 71
command sources. While that head was being pushed, `#597` merged as `d97fb04c`
and added the target-bound `filmscan3_writer_overflow` spec, so the fourth
forward merge resolved the single `ci/test_standalone_gate.py` tuple conflict
against the 164-spec inventory and kept the single new #195 S4 spec: 165
mandatory specs and 71 command sources. The task-graph sources are unchanged
between `59483d95` and `d97fb04c`. Windows 11 Pro x86_64 CPU, CPython 3.12.10,
CMake 3.31.12, Ninja 1.13.2, MSVC 19.44; CUDA, Vulkan and Metal off.

| Command | Result |
| --- | --- |
| `python -B tools/rca195_band0_relation_contract.py --check` | `CONTRACT_VALID` (560 examined / 30 admitted / 530 refused; 9 producer cases; 10 refused joint-admission variants), exit 0 |
| `python -B tools/rca195_band0_relation_contract.py --self-test` | `RCA195-SELFTEST: PASS (19 cases refused for their stated reason)`, exit 0 |
| `python -B -m unittest tests.test_rca195_band0_relation` | 14 tests, OK, 4.824 s, exit 0 |
| `python -B -O -m unittest tests.test_rca195_band0_relation` | 14 tests, OK, 4.493 s, exit 0 |
| `python -B ci/test_standalone_gate.py` normal | 152 tests, OK, 63.422 s, exit 0 |
| `python -B -O ci/test_standalone_gate.py` | 152 tests, OK, 59.334 s, exit 0 |
| `python -B ci/check_upstream_immutable.py --repo .` | PASS, exit 0 |
| graph-only configure and build (`HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON`, tests ON, `HYPERCINE_BUILD_UPSTREAM=OFF`), then `ctest --output-on-failure` | 51/51 passed, 0 failed, 25.31 s, exit 0; `test_rca195_band0_relation_contract` is test 11 and passed in 3.33 s |

The full serial standalone gate and hosted checks on this head are recorded on
Draft #695; macOS native runs stay `NOT_RUN` here.

## Prior evidence (2026-12-26)

Merged head `7ae3b3bce089b6b177d1fe293e10b2b960abc23e` (tree
`d15bfd191cda8f9ebd2d5c94017b6039f2270985`), base `main`
`488fa42d66a8974ea0efe49e3f53976c356e77b5`. Windows 11 Pro x86_64 CPU,
CPython 3.12.10, CMake 3.31.12, Ninja 1.13.2, MSVC 19.44; CUDA, Vulkan and
Metal off.

| Command | Result |
| --- | --- |
| `python -B tools/rca195_band0_relation_contract.py --check` | `CONTRACT_VALID` (560 examined / 30 admitted / 530 refused; 9 producer cases; 10 refused joint-admission variants), exit 0 |
| `python -B tools/rca195_band0_relation_contract.py --self-test` | `RCA195-SELFTEST: PASS (19 cases refused for their stated reason)`, exit 0 |
| `python -B -m unittest tests.test_rca195_band0_relation` | 14 tests, OK, 3.923 s, exit 0 |
| `python -B -O -m unittest tests.test_rca195_band0_relation` | 14 tests, OK, 3.775 s, exit 0 |
| `python -B ci/test_standalone_gate.py` normal and `-O` | 141 tests OK each (52.664 s / 47.509 s), exit 0 |
| `python -B ci/check_upstream_immutable.py --repo .`; `python -B -m unittest ci.test_upstream_immutable` | PASS, exit 0; 40 tests OK (skipped=2), 102.874 s |
| graph-only configure and build (`HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON`, tests ON, `HYPERCINE_BUILD_UPSTREAM=OFF`) | 30 build steps, exit 0; `ctest -N` 43 tests |
| graph-only `ctest -R rca195_band0_relation_contract\|scheduler_band0_relation_195` | 5/5 passed, 3.98 s, exit 0 |
| graph-only `ctest --output-on-failure` | 43/43 passed, 0 failed, 21.80 s, exit 0 |
| standalone configure (standalone ON, tests ON, CUDA/Vulkan/Metal OFF, external decode required) and build | 171 targets, exit 0; `ctest -N` 224 tests; `test_rca195_band0_relation_contract` registered as test 177 |
| standalone `ctest -R '^(test_rca195_band0_relation_contract\|scheduler_band0_relation_195_workers_(1\|2\|4\|16)\|standalone_gate_guardrails)$'` | 6/6 passed, 53.46 s, exit 0 |

Hosted runs on that head (`head_sha`
`7ae3b3bce089b6b177d1fe293e10b2b960abc23e`; pull-request test merge
`520d9791d43340a9ba91c92da8f9fc1b11bbf118` has the same tree
`d15bfd191cda8f9ebd2d5c94017b6039f2270985`): all 11 check runs succeeded and the
one Windows hooks run skipped as expected on the push event. Standalone full
decode passed 224/224 with 0 failed and 0 skipped on Windows MSVC Release
(426.26 s), Linux x64 Release and Linux ASan/UBSan; Windows MSVC CPU-only
passed 135/135 including `test_rca195_band0_relation_contract`.

The registration lives in `tests/decode_task_graph/CMakeLists.txt`, which the
graph-only, regular and standalone configurations all process, so the test is
registered exactly once in each. The results in this section apply only to the
historical tree named above.

## Non-claims and NOT_RUN

No decoder, pixel, conformance, GoPro, GPU, Metal, CUDA, private corpus or
product/release result is claimed. The frozen reference tree is not modified.
The 2026-12-26 Windows run covered the focused standalone cases locally and
all 224 tests in hosted standalone CI. Native macOS remains `NOT_RUN` here.
