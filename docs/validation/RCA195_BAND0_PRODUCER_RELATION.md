<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# RCA-195 band-0 producer relation — fail-closed source contract

Status: **docs, contract validator and test only (slice S4 of the 2026-12-13
#195 plan).** No production source, codec, CMake build logic, workflow, frozen
reference tree or other slice is changed. The relation is re-derived from the
task-graph source instead of being asserted. The proposed typed untyped-path
overload of Drafts #538/#578 is not part of this slice and is not claimed.

- `tools/rca195_band0_relation_contract.py` re-derives the guards below from
  `src/core/decode_task_graph.cpp` and `src/core/decode_task_graph.h`
  (whitespace-normalised, comment-stripped), models and enumerates the derived
  relation, and refuses a frozen reference-tree path in both the documentation
  record and the machine record. `--check` is the default and exits 1 on drift;
  `--self-test` proves each mutation is refused for its stated reason.
- `tests/test_rca195_band0_relation.py` holds the committed-record, refusal,
  drift and subprocess controls.
- CTest `test_rca195_band0_relation_contract` runs that file; it is registered
  in `tests/decode_task_graph/CMakeLists.txt`, and the standalone gate inventory
  lists it as mandatory.

## Source anchors

Source anchors revalidated against `main` `a990379dd077346491017411a59445e32bd5f543`
(tree `931fcb6bc20fff0e3e4c757c42c07a63647112f3`). The two wrapper files below
are byte-identical at that base and at `d97fb04c`; main added no task-graph
change since then. No path in the frozen reference tree is cited.

| File | LF SHA-256 | Lines |
| --- | --- | ---: |
| `src/core/decode_task_graph.cpp` | `dc4db2a0fdc17b923f366498a98a8cb8ae34d55ed10d6014091584168b8598b6` | 633 |
| `src/core/decode_task_graph.h` | `521cf83510e7a89107fb4be62f6cb881642049eb8248830f2f658d8230294a62` | 523 |

## The relation derived from source

| Rule id | Function | Signature line | Guard lines |
| --- | --- | ---: | --- |
| `producer-existence` | `DecodeTaskGraph::validate()` | 40 | duplicate key 52, duplicate edge 64, producer lookup 66, missing producer 67, cycle 79 |
| `joint-admission` | `admitted_input()` | 348 | stop/error precedence 354, acquire-load 357, zero version 358, generation 361, joint admission 368 |
| `plane-key` | `publish_plane()` | 245 | key guard 257, extent 268, budget 272, copy commit 276 |
| `plane-publication` | `publish_plane()` | 245 | state 251, version 252, field checks 253, extent 268, budget 272, copy commit 276 |
| `typed-plane` | `input_plane()` | 284 | generation 291, stop/error 292, key comparison 296, `admitted_input()` 300, extent 305 |
| `producer-relation` | `TaskKey::operator==` | 49 | equality of channel, transform, level, frame and band |

What the graph admits today:

- **Producer existence.** `DecodeTaskGraph::validate()` looks every declared
  input key up against the complete `TaskKey` of every task; duplicate task
  keys, a repeated per-task input and a cycle are `InvalidGraph`. A band-0 input
  is therefore admitted only when a task with that exact `(channel, transform,
  level, frame, band)` exists.
- **Joint admission.** `admitted_input()` returns a readable view only when the
  graph is not stopped, no error was recorded, the version is non-zero, the
  published generation matches, and address and length are jointly the
  graph-owned copy. The address check is storage identity
  (`data == owned_bytes.data()`), not byte-content equality: a distinct buffer
  with equal bytes is a foreign address. Any one missing leaves the view empty.
- **Plane key.** `publish_plane()` accepts only channel <= 2, band <= 3,
  transform 0 and level 4 or 5, and at level 4 only band 0 (the wavelet4
  lowpass). The parsed guard yields `max_channel=2`, `max_band=3`,
  `transform=0`, `levels=[4, 5]`, `lowpass_level=4`, `lowpass_band=0`.
- **Typed read.** `input_plane()` binds generation, the full `TaskKey` tuple
  (channel, band, level, transform, frame), `admitted_input()` and the stored
  extent; another band's plane does not satisfy the edge. The untyped
  `input(index)` declaration at header line 208 is positional and does not
  check channel, band or extent.

## Enumerated relation

Plane-key space from the derived bounds (channel 0..3, transform 0..1,
level 0..6, frame 0..1, band 0..4): **560 examined, 30 admitted, 530
refused.** Admitted: level 5 with bands 0..3 and level 4 with band 0, for
channels 0..2 and transform 0. Refused: level 4 with band >= 1, channel 3,
transform 1, bands >= 4 and every other level. All six derived examples hold:
high-level band 0 admitted, lowpass band 0 admitted, lowpass highpass refused,
foreign channel refused, foreign transform refused, band above bound refused.

Producer-relation model (`validate_topology`, 9 cases): **3 accepted, 6
rejected**. Accepted: a single producer with no edges; a consumer naming a
declared band-0 producer; a consumer declaring the lowpass input before band 0
by key. Rejected: an undeclared band-0 producer; another channel's band 0; a
repeated band-0 input; duplicate task keys; a band-0/lowpass cycle; an empty
graph. Joint-admission model: **1 admitted state, 11 refused single-field
variants** (stopped, error, zero version, foreign generation, null address,
zero bytes, empty owned bytes, foreign address, a same-content buffer with a
different owner, length mismatch, missing owned bytes).

## Mutations and self-test

`--self-test` copies the two sources and this record into a scratch tree,
accepts the control, then applies one mutation per case and requires the
contract to refuse it for its stated reason. 26 cases: 20 source mutations
(`producer-existence` 7, `producer-relation` 1, `joint-admission` 4,
`plane-key` 4, `plane-publication` 2, `typed-plane` 2), 5 documentation-record
mutations (frozen reference-tree path, unsanitized host path, required marker
dropped, enumeration totals changed, stale source receipt) and 1 machine-record
mutation (frozen reference-tree path). The complete producer lookup, the
successor edge registration, the consuming task's edge operands, the
publication key binding from `target.task.key` and the selected node from
`sources[input]` are bound, so an inverted lookup, a constant source index or a
publication key taken from another node is refused on its own.

## Current-base requalification (2026-12-30)

Merged head `4abc9b44d1cae9f49db203bb0554470851788866` (tree
`29a41d17a94456bae8cc43fdaba1c1ba74ee0961`), contract head
`2e2e3c89cdcea9569347ae34b99b6e9779454527` (tree
`684091714eeaf9403bbd7eb321af0beca1a6323c`), base `main`
`a990379dd077346491017411a59445e32bd5f543` (tree
`931fcb6bc20fff0e3e4c757c42c07a63647112f3`), as amended by this
documentation-only receipt commit. The forward merge kept main's standalone-gate
inventory and added the single mandatory #195 S4 entry: 176 mandatory specs,
119 source tokens, 117 path tokens, 75 command source paths (70 Python, 5 JSON),
81 unique paths. No production source, codec, CMake build logic, workflow or
frozen reference tree is changed. Linux x86_64, GCC 14.2.0, CPython 3.13.5,
CMake with Ninja; CUDA, Vulkan and Metal off.

| Command | Result |
| --- | --- |
| `python3 -B tools/rca195_band0_relation_contract.py --check` | `CONTRACT_VALID` (560 examined / 30 admitted / 530 refused; 9 producer cases / 3 accepted / 6 rejected; 1 admitted state / 11 refused joint-admission variants), exit 0 |
| `python3 -B tools/rca195_band0_relation_contract.py --self-test` | `RCA195-SELFTEST: PASS (26 cases refused for their stated reason)`, exit 0 |
| `python3 -B -m unittest tests.test_rca195_band0_relation` and `-O` | 17 tests OK each, exit 0 |
| `python3 -B ci/test_standalone_gate.py` normal and `-O` | 173 tests OK each, exit 0 |
| graph-only configure/build (`HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON`, tests ON, `HYPERCINE_BUILD_UPSTREAM=OFF`), then `ctest --output-on-failure` | 52/52 passed, 0 failed, exit 0; `test_rca195_band0_relation_contract` passed |
| standalone configure/build (standalone ON, tests ON, benchmarks OFF, external decode required), focused `ctest -R 'test_rca195_band0_relation_contract\|standalone_gate_guardrails\|scheduler_band0_relation_195'` | 270 tests registered; 6/6 passed, 0 failed, exit 0 (`test_rca195_band0_relation_contract` passed in 1.05 s) |

The contract now binds the complete producer lookup, the successor edge
registration, the consuming task's edge operands, the publication key binding
from `target.task.key`, the selected node from `sources[input]`, the input
bound, and the payload loads. The joint-admission model compares storage
identity, not byte content. The derived enumeration totals and the current
source receipt (both source hashes and line counts) are compared with the
documentation record; a stale count or stale hash is refused. Mutation controls
cover an inverted lookup, a constant source index, a publication key taken from
another node and the other five new source cases; all 26 cases are refused for
their stated reason. Hosted checks for this head are recorded on Draft #695.

## Current-base requalification (2026-12-28)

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
registered exactly once in each. For current-base results, see the exact-head
requalification receipt on Draft #695.

## Non-claims and NOT_RUN

No decoder, pixel, conformance, GoPro, GPU, Metal, CUDA, private corpus or
product/release result is claimed. The frozen reference tree is not modified.
`NOT_RUN` on this Windows host: the full serial standalone gate (only the
focused standalone-config tests ran locally; hosted standalone covered the full
224) and macOS native runs. S1’s typed overload landed separately via #578
and is not an S4 change.
