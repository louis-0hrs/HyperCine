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

Source anchors revalidated against `main` `0212cedea51dd98b0049a1d8c3d1ebee6469cc15`
(tree `79e970f987358cc216aec4a69868011aaf4ec69b`). The two wrapper files below
match that base and are unchanged from the prior reviewed S4 head. No path
in the frozen reference tree is cited.

| File | LF SHA-256 | Lines |
| --- | --- | ---: |
| `src/core/decode_task_graph.cpp` | `8f8e2efebcbd4a823e0120ac8fe0b2fcf1a8740d44a822dfea9d24493141aa99` | 619 |
| `src/core/decode_task_graph.h` | `601b802b13c3e4bce7f5dcb2c040a8669d8e946d3daca625b09d9277eb2aad43` | 517 |

## The relation derived from source

| Rule id | Function | Signature line | Guard lines |
| --- | --- | ---: | --- |
| `producer-existence` | `DecodeTaskGraph::validate()` | 26 | duplicate key 38, duplicate edge 50, producer lookup 52, missing producer 53, cycle 65 |
| `joint-admission` | `admitted_input()` | 334 | stop/error precedence 340, acquire-load 343, zero version 344, generation 347, joint admission 354 |
| `plane-key` | `publish_plane()` | 231 | key guard 243, extent 254, budget 258, copy commit 262 |
| `plane-publication` | `publish_plane()` | 231 | state 237, version 238, field checks 239, extent 254, budget 258, copy commit 262 |
| `typed-plane` | `input_plane()` | 270 | generation 277, stop/error 278, key comparison 282, `admitted_input()` 286, extent 291 |
| `producer-relation` | `TaskKey::operator==` | 43 | equality of channel, transform, level, frame and band |

What the graph admits today:

- **Producer existence.** `DecodeTaskGraph::validate()` looks every declared
  input key up against the complete `TaskKey` of every task; duplicate task
  keys, a repeated per-task input and a cycle are `InvalidGraph`. A band-0 input
  is therefore admitted only when a task with that exact `(channel, transform,
  level, frame, band)` exists.
- **Joint admission.** `admitted_input()` returns a readable view only when the
  graph is not stopped, no error was recorded, the version is non-zero, the
  published generation matches, and address and length are jointly the
  graph-owned copy. Any one missing leaves the view empty.
- **Plane key.** `publish_plane()` accepts only channel <= 2, band <= 3,
  transform 0 and level 4 or 5, and at level 4 only band 0 (the wavelet4
  lowpass). The parsed guard yields `max_channel=2`, `max_band=3`,
  `transform=0`, `levels=[4, 5]`, `lowpass_level=4`, `lowpass_band=0`.
- **Typed read.** `input_plane()` binds generation, the full `TaskKey` tuple
  (channel, band, level, transform, frame), `admitted_input()` and the stored
  extent; another band's plane does not satisfy the edge. The untyped
  `input(index)` declaration at header line 202 is positional and does not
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
graph. Joint-admission model: **1 admitted state, 10 refused single-field
variants** (stopped, error, zero version, foreign generation, null address,
zero bytes, empty owned bytes, foreign address, length mismatch, missing owned
bytes).

## Mutations and self-test

`--self-test` copies the two sources and this record into a scratch tree,
accepts the control, then applies one mutation per case and requires the
contract to refuse it for its stated reason. 19 cases: 15 source mutations
(`producer-existence` 4, `producer-relation` 1, `joint-admission` 4,
`plane-key` 3, `plane-publication` 2, `typed-plane` 1), 3 documentation-record
mutations (frozen reference-tree path, unsanitized host path, required marker
dropped) and 1 machine-record mutation (frozen reference-tree path).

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
