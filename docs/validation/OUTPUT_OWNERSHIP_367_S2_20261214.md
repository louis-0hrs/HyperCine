# Output ownership slice S2 — resolved `--work` contract, #367

Status: **test-only.** No production tool, CMake/CTest registration, workflow,
corpus or frozen `upstream/` change. The only source edit is one test in
`tests/test_p6_writer_parity.py`. Nothing here qualifies a codec, a pixel
result, GoPro interoperability or SMPTE VC-5 conformance.

## 1. What this slice answers

The S2 slice of the #367 plan asks for one pinned claim: the P6 parity tool
must refuse a `--work` destination that is equal to, nested in, or aliased to the
retained `--corpus` root, **including symlinked spelling**, so a
corpus-contained run can never be created or cleaned.

The equal and nested shapes were already asserted by `#516`'s
`test_work_equal_nested_and_alias_to_corpus_are_rejected` at the closed-loop
artifact level (`corpus`, `corpus/new-run`, `alias/new-run`); the physical
identity fallback of the guard was asserted separately by
`test_physical_corpus_ancestor_guard_does_not_depend_on_spelling`, which mocks
the spelling helper out. Neither covers the shape where the *resolved* corpus is
reached only through the destination's **parent**, or where the corpus itself is
spelled through an alias while the destination names the physical root. That is
the gap this slice closes.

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
in `tests/test_p6_writer_parity.py` adds three subtests, each with its own report
destination so one case cannot mask the next:

| Subtest | `--corpus` | `--work` | Resolved destination |
| --- | --- | --- | --- |
| `parent-alias-root` | physical root | `<alias-to-root>/new-run` | `corpus/new-run` |
| `parent-alias-subdirectory` | physical root | `<alias-to-subdir>/new-run` | `<subdir>/new-run` |
| `corpus-alias-root` | `<alias-to-root>` | `corpus/new-run` | `corpus/new-run` |

Each subtest requires the call to refuse, the corpus SHA-256 inventory and the
sentinel to be unchanged, and `new-run` to be absent from its resolved target.

Measured on this head: the focused suite
(`test_work_equal_nested_and_alias_to_corpus_are_rejected`,
`test_physical_corpus_ancestor_guard_does_not_depend_on_spelling`, and the new
control) **3 tests, 0 failures, 0 skips**; the whole module **55 tests,
0 failures, 1 skip** in normal and in `-B -O` mode. The skip is the documented
Windows-only arm `test_parent_symlink_substitution_during_work_creation_cannot_touch_corpus`
(`Windows open parent handles prevent rename substitution`).

### Mutation controls

Each mutation was applied alone in a disposable extraction of the measured tree,
never in the branch, and the focused suite was re-run there. No mutant was
rebuilt and no test file was edited by hand.

| Mutation | What was weakened | Result |
| --- | --- | --- |
| M1 | only `within(work_path, root.path)` removed, identity arm kept | **all focused tests green** |
| M2 | only `root.identity in parent.ancestors` removed | only `test_physical_corpus_ancestor_guard_does_not_depend_on_spelling` **FAIL** |
| M3 | `work_path` taken from the unresolved requested spelling and identity arm removed | canonical nested alias subtest **FAIL**; all three new subtests **FAIL**; `corpus/new-run` **created** |
| M4 | the whole disjoint guard removed | canonical nested subtest **FAIL**; all three new subtests **FAIL**; `corpus/new-run` **created** |

**Finding against the plan text.** S2(d) states that removing only the
`within(work_path, root.path)` arm must turn the nested subtest RED. On this tree
it does not (M1): the reverse spelling arm and the corpus-identity arm each
refuse the same destination independently, so the mutation is not discriminating
here. The single-arm claim is therefore not met as written; it is not a defect in
the guard. Under M3 and M4 the destructive shape reproduces exactly — with the
guard weakened, `corpus/new-run` is created and populated inside the retained
corpus, which is the behavior #367 forbids.

M3 also shows why the alias subtest of the existing test went RED: it re-enters
with the alias spelling but, once the guard is weak, the directory it creates is
the same `corpus/new-run`, so the later inventory assertion fails on the leftover
of the earlier case, not on its own refusal. In the new control each subtest
carries its own report destination, and the first two cases fail on their own
refusal assertion.

## 4. Acceptance map for S2

| S2 bullet | Asserting control | Executed here |
| --- | --- | --- |
| resolved-root contract for `--work` incl. symlinked spelling | **new** `test_resolved_corpus_root_is_rejected_through_aliased_spellings` (3 shapes); `test_work_equal_nested_and_alias_to_corpus_are_rejected`; `test_physical_corpus_ancestor_guard_does_not_depend_on_spelling` | PASS |
| an existing work file is never replaced | `test_existing_work_file_is_not_replaced` | PASS |
| no `new-run` under the corpus after refusal, inventories unchanged | `refused()` snapshot plus the `new-run` absence assertion in every subtest | PASS |
| a run happens only in a fresh directory outside the corpus | `test_valid_replay_preserves_corpus_and_uses_separate_inputs` | PASS |
| mutation controls | M1–M4 above | measured; M1 is non-discriminating and reported as a finding |

## 5. Strict standalone gate

`ctest --test-dir build -C Release --output-on-failure -j2` on the configured
`Release` standalone tree of this branch, with `TMPDIR` on a real disk:

- **184 registered, 184 passed, 0 failed**, `Total Test time (real) =
  1267.58 sec`.
- The two registered entries that run the module,
  `p6_output_ownership_contract` and `p6_output_ownership_optimized`, passed
  (14.45 s / 13.85 s).
- Log SHA-256 `ac9e3a7cdd3eeb47fd98d0d6e457b1e89e4b021a832a96e8a24ea35b5861f312`.

The gate ran on this worktree, including the added test and this record.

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

From the repository root of this branch, with a prepared standalone build:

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
Mutation M4: delete the guard and its `raise SystemExit`. Apply each alone in a
disposable copy; every other focused control must stay green.
