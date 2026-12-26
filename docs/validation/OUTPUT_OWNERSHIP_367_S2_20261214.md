# Output ownership slice S2 — resolved `--work` contract, #367

Status: **test-only.** No production tool, CMake/CTest registration, workflow,
corpus or frozen `upstream/` change. The only source edit is one test in
`tests/test_p6_writer_parity.py`. Nothing here qualifies a codec, a pixel
result, GoPro interoperability or SMPTE VC-5 conformance.

Revised 2026-12-26 to address the integration review on Draft #549: each S2
shape now runs on its own physical work leaf against its own pre-mutation
inventory, the duplicate `parent-alias-root` coverage claim is removed, the
resolution-only mutation that stays green is recorded, and the S2 claim is
narrowed to the composite guard behavior.

## 1. What this slice answers

The S2 slice of the #367 plan asks for one pinned claim: the P6 parity tool
must refuse a `--work` destination that is equal to, nested in, or aliased to the
retained `--corpus` root, **including symlinked spelling**, so a
corpus-contained run can never be created or cleaned.

The equal and nested shapes were already asserted by `#516`'s
`test_work_equal_nested_and_alias_to_corpus_are_rejected` at the closed-loop
artifact level (`corpus`, `corpus/new-run`, `alias/new-run`). That existing
`alias/new-run` case already exercises a destination whose **parent** aliases
the corpus root, so S2 does not claim `parent-alias-root` as new coverage. The
physical identity fallback of the guard was asserted separately by
`test_physical_corpus_ancestor_guard_does_not_depend_on_spelling`, which mocks
the spelling helper out. Neither covers a destination whose **parent** aliases a
corpus subdirectory, nor a corpus spelled through its own alias while the
destination names the physical root. That is the gap this slice closes.

## 2. Host and modes

- Base `main` `4334d3aca9701347be7648d871ff2659557349c8` (merge of #537) in an
  isolated worktree on branch `test/issue367-resolved-root-20261214`.
- Windows 11 Pro `10.0.26100`, x86_64, 16 logical CPUs, CPython 3.12.10,
  FFmpeg/FFprobe 9.0.2.
- MSVC (VS 2022 Build Tools), Ninja generator, `Release`; configure with
  upstream OFF, standalone ON, tests ON, CUDA/Metal/Vulkan OFF,
  `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`.
- The P6 module needs no encoder binary; every fixture is a synthetic directory
  tree and the encoder child is mocked. The module was run normally and with
  `-B -O`.

## 3. The added control

`OutputOwnership.test_resolved_corpus_root_is_rejected_through_aliased_spellings`
in `tests/test_p6_writer_parity.py` adds two subtests. Each shape has its own
physical work leaf, its own report destination and its own pre-mutation corpus
SHA-256 inventory, so one case cannot create residue that another case sees:

| Subtest | `--corpus` | `--work` | Physical destination |
| --- | --- | --- | --- |
| `parent-alias-subdirectory` | physical root | `<alias-to-subdir>/parent-alias-subdirectory-run` | `<subdir>/parent-alias-subdirectory-run` |
| `corpus-alias-root` | `<alias-to-root>` | `corpus/corpus-alias-root-run` | `corpus/corpus-alias-root-run` |

Each subtest requires the exact refusal `work and corpus must be disjoint`
(`SystemExit`), the mocked encoder child not to be called, the corpus inventory
and sentinel to match that subtest's own pre-mutation snapshot, and the
physical work leaf to be absent after the refusal.

Measured on this corrected head: the focused suite
(`test_work_equal_nested_and_alias_to_corpus_are_rejected`,
`test_physical_corpus_ancestor_guard_does_not_depend_on_spelling`, and the new
control) **3 tests, 0 failures, 0 skips** in normal and `-B -O` mode. The whole
module registers **55 tests: 54 PASS, 1 SKIP** on Windows in normal and `-B -O`
mode; the independent Linux receipt records 55 PASS and 0 SKIP. The skip is the
documented Windows-only arm
`test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`
(`Windows open parent handles prevent rename substitution`).

### Mutation controls

Each mutation was applied alone in a disposable extraction of the corrected
tree, never in the branch. The three focused controls were run together and,
for M3, M4 and M-res, each new shape was additionally run alone in a fresh
fixture, in normal and `-B -O` mode. No mutant was rebuilt and no test file was
edited by hand.

| Mutation | What was weakened | Focused suite (3 tests) | Isolated new shapes (normal and `-O`) |
| --- | --- | --- | --- |
| M1 | only `within(work_path, root.path)` removed, other arms kept | **green** in both modes | not isolated (no shape turned red) |
| M2 | only `root.identity in parent.ancestors` removed | **1 FAIL** in both modes: `test_physical_corpus_ancestor_guard_does_not_depend_on_spelling` | not isolated (new shapes stay green via the spelling arm) |
| M3 | `work_path` taken from the unresolved requested spelling and identity arm removed | **4 FAIL** in both modes | `parent-alias-subdirectory` **FAIL** (`SystemExit not raised`); `corpus-alias-root` **green** in both modes |
| M4 | disjoint guard condition removed (assignment kept) | **5 FAIL** in both modes | `parent-alias-subdirectory` **FAIL**; `corpus-alias-root` **FAIL**, both `SystemExit not raised` in both modes |
| M-res | resolution-only: `work_path` taken from the unresolved requested spelling, identity arm kept | **green** in both modes | both shapes **green** in both modes |

**Finding against the plan text.** S2(d) states that removing only the
`within(work_path, root.path)` arm must turn the nested subtest RED. On this tree
it does not (M1): the reverse spelling arm and the corpus-identity arm each
refuse the same destination independently, so the mutation is not discriminating
here. The single-arm claim is therefore not met as written; it is not a defect in
the guard.

The resolution-only mutation (M-res) also stays green: replacing the resolved
`work_path = parent.path / requested_work.name` with the unresolved requested
spelling leaves every focused control passing because the identity arm (and,
for `corpus-alias-root`, the requested spelling itself) still refuses. S2 is
therefore a claim about the **composite guard behavior**, not about independent
coverage of a resolution or spelling arm.

Under M3 and M4 the destructive shape reproduces where the composite guard is
weakened: `parent-alias-subdirectory` is not refused and the run creates the
work leaf inside the retained corpus, which is the behavior #367 forbids. M3
does not reject every shape: `corpus-alias-root` is still refused because its
unresolved requested work path already lies under the resolved corpus path. In
the new control each subtest has a distinct physical work leaf and its own
snapshot, so the isolated outcomes above are not caused by another case's
residue.

## 4. Acceptance map for S2

| S2 bullet | Asserting control | Executed here |
| --- | --- | --- |
| resolved-root contract for `--work` incl. symlinked spelling | **new** `test_resolved_corpus_root_is_rejected_through_aliased_spellings` (2 new shapes: parent alias to a corpus subdirectory; corpus alias to physical root); `test_work_equal_nested_and_alias_to_corpus_are_rejected` (already covers equal, nested and parent-alias-root); `test_physical_corpus_ancestor_guard_does_not_depend_on_spelling` | PASS |
| an existing work file is never replaced | `test_existing_work_file_is_not_replaced` | PASS |
| no work leaf under the corpus after refusal, inventories unchanged | per-subtest pre-mutation snapshot plus the physical leaf absence assertion | PASS |
| a run happens only in a fresh directory outside the corpus | `test_valid_replay_preserves_corpus_and_uses_separate_inputs` | PASS |
| mutation controls | M1–M4 and M-res above | measured; M1 and M-res stay green; M3 rejects only `parent-alias-subdirectory` in isolation; M4 rejects both new shapes |

## 5. Strict standalone gate and exact-head evidence

At the prior head `ffe6e538c8c5e0b1c2e7c2b9487873291a10f146`,
`ctest --test-dir build -C Release --output-on-failure -j2` on the configured
`Release` standalone tree passed **184 registered, 184 passed, 0 failed**,
`Total Test time (real) = 1267.58 sec`; the two registered entries that run
the module, `p6_output_ownership_contract` and
`p6_output_ownership_optimized`, passed (14.45 s / 13.85 s); log SHA-256
`ac9e3a7cdd3eeb47fd98d0d6e457b1e89e4b021a832a96e8a24ea35b5861f312`.

Per the integration review, that full native campaign was not repeated for
this test/fixture-isolation and documentation correction alone. The exact-head
local receipts for the corrected head are the focused suite and whole-module
runs in §3 and the mutation matrix above; final hosted CI and reviewer
verification remain required for integration.

## 6. Limits

- Windows x86_64 CPython evidence only. No Linux, macOS, GPU or native-hardware
  run follows from this record, and the existing Linux receipts are not replaced.
- `test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`
  is **SKIP** on this host (POSIX rename-substitution arm), not PASS. A CTest
  entry that contains a skipped host-gated arm is still one passing entry; the
  skip is not counted as PASS in §3.
- The CLI-bound slices (S1, S5) are not claimed by this record.
- This record maps one slice to its controls. It does not close #367 on the
  owner's behalf and does not qualify a release.

## 7. Reproduction

From the repository root of this branch:

```
python -B tests/test_p6_writer_parity.py -v \
  OutputOwnership.test_resolved_corpus_root_is_rejected_through_aliased_spellings \
  OutputOwnership.test_work_equal_nested_and_alias_to_corpus_are_rejected \
  OutputOwnership.test_physical_corpus_ancestor_guard_does_not_depend_on_spelling
python -B tests/test_p6_writer_parity.py
python -B -O tests/test_p6_writer_parity.py
```

Mutation M1: replace `if (within(work_path, root.path) or within(root.path, work_path) or`
with `if (within(root.path, work_path) or` in `tools/p6_writer_parity.py`.
Mutation M2: drop the `or root.identity in parent.ancestors` line.
Mutation M3: use `work_path = requested_work` and drop the identity line.
Mutation M4: remove the guard's `if (...)` and its `raise SystemExit` while
keeping `work_path = parent.path / requested_work.name`.
Mutation M-res: use `work_path = requested_work` and keep the identity arm.
Apply each alone in a disposable copy. For per-shape isolation, keep only one
entry in the new control's `cases` tuple in the disposable copy and run that
single test method in a fresh fixture, in normal and `-B -O` mode.
