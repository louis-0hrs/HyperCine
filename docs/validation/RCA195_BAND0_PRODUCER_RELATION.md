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
- CTest `test_rca195_band0_relation_contract` runs that file from
  `hypercine_register_sdk_free_contracts()`; the standalone gate inventory
  lists it as mandatory.

## Source anchors

Base `main` `0f355eeb38d6fc674c9846d4287db37e8a73dc91` (tree
`1525d7325ed99b484e7a42b8e6743a35c5f3cf54`). Only these two wrapper files
are read; no path in the frozen reference tree is cited.

| File | LF SHA-256 | Lines |
| --- | --- | ---: |
| `src/core/decode_task_graph.cpp` | `2600c5ef8eb437e6ff7ccc5a7ca71d5d916194d540dc2e9acf17a1679b6e5ada` | 547 |
| `src/core/decode_task_graph.h` | `c53d65727eda76be288110cdbdb78dd6ae9ca08dedab9d87481fbdd0d7a79207` | 467 |

## The relation derived from source

| Rule id | Function | Signature line | Guard lines |
| --- | --- | ---: | --- |
| `producer-existence` | `DecodeTaskGraph::validate()` | 26 | duplicate key 38, duplicate edge 50, producer lookup 52, missing producer 53, cycle 65 |
| `joint-admission` | `admitted_input()` | 324 | stop/error precedence 330, acquire-load 333, zero version 334, generation 337, joint admission 344 |
| `plane-key` | `publish_plane()` | 221 | key guard 233, extent 244, budget 248, copy commit 252 |
| `plane-publication` | `publish_plane()` | 221 | state 227, version 228, field checks 229, extent 244, budget 248, copy commit 252 |
| `typed-plane` | `input_plane()` | 260 | generation 267, stop/error 268, key comparison 272, `admitted_input()` 276, extent 281 |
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

## Evidence on this head

Windows 11 Pro x86_64 CPU, CPython 3.12.10, CMake 3.31.12, Ninja 1.13.2,
MSVC 19.44; CUDA, Vulkan and Metal off; base `main`
`0f355eeb38d6fc674c9846d4287db37e8a73dc91`.

| Command | Result |
| --- | --- |
| `python -B tools/rca195_band0_relation_contract.py --check` | `CONTRACT_VALID` (560 examined / 30 admitted / 530 refused; 9 producer cases; 10 refused joint-admission variants), exit 0 |
| `python -B tools/rca195_band0_relation_contract.py --self-test` | `RCA195-SELFTEST: PASS (19 cases refused for their stated reason)`, exit 0 |
| `python -B -m unittest tests.test_rca195_band0_relation` | 14 tests, OK, 4.185 s, exit 0 |
| `python -B -O -m unittest tests.test_rca195_band0_relation` | 14 tests, OK, 4.114 s, exit 0 |
| `python -B ci/test_standalone_gate.py` normal and `-O` | 65 tests OK each, exit 0 |
| `ci/check_upstream_immutable.py`; `ci.test_upstream_immutable` | PASS, exit 0; 40 tests OK (skipped=2), 110.132 s |
| graph-only configure and build (`HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY=ON`, tests ON, upstream OFF) | 28/28 build steps, exit 0; `ctest -N` 39 tests |
| `ctest -R rca195_band0_relation_contract --output-on-failure` | 1/1 Passed, 4.68 s, exit 0 |
| graph-only `ctest --output-on-failure` | 39/39 passed, 0 failed, 28.25 s, exit 0 |

The registration lives in `tests/decode_task_graph/CMakeLists.txt`, which the
graph-only, regular and standalone configurations all process, so the test is
registered exactly once in each. The regular standalone gate and the hosted
workflows were not run here; they stay `NOT_RUN`.

## Non-claims and NOT_RUN

No decoder, pixel, conformance, GoPro, GPU, Metal, CUDA, private corpus or
product/release result is claimed. The frozen reference tree is not modified.
`NOT_RUN`: the full standalone gate, hosted CI at handoff, Linux and macOS
native runs, and S1's typed overload (still in Drafts #538/#578).
