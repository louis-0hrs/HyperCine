# Issue #16 Windows reference-gate stabilization — 2027-01-02

Bounded Windows x86_64 CPU slice for issue [#16](https://github.com/louis-0hrs/HyperCine/issues/16),
following the [P0 integration gate finding](https://github.com/louis-0hrs/HyperCine/issues/16#issuecomment-8308389000).
It separates nondeterministic original-encoder regeneration evidence from
deterministic decoder regression coverage in `test_decode_phase3b0`. No pin,
tolerance, fixture, production source or frozen `upstream/` file changes. No
product, SDK or SMPTE qualification is claimed.

## 1. Hosted failure addressed

The Windows CPU Reference job of
[run 53303562194, job 165074602518](https://github.com/louis-0hrs/HyperCine/actions/runs/53303562194/job/165074602518)
on `main` `85df5969dd06004a0bba15733e23f97f25b794a5` registered 202 tests
with 1 failed and 3 skipped. Only `test_decode_phase3b0` failed (1.04 s):

- `generated fixture YUV422-p10-ch3-spatial-prog-f1-bands30-fmt-1.cfhd bytes 3280 (pinned 3284)`
  with `chunks=30/30 prefix_bytes=780/780 first_changed=1 resized=1 first_resized=14 channel=1 subband=4 chunk_bytes=48/52 payload_bytes=40/44`;
- `generated fixture YUV422-p10-ch3-spatial-field-f1-bands30-fmt-1.cfhd bytes 3360 (pinned 3364)`
  with `chunks=30/30 prefix_bytes=776/776 first_changed=1 resized=1 first_resized=14 channel=1 subband=4 chunk_bytes=48/52 payload_bytes=40/44`.

The probe completed 297 requests. This is the upstream width-below-18 prefix
read recorded in `docs/UPSTREAM.md` quirks 10 and 18, not a decoder failure.

## 2. Exact identities and builds

Commit and tree identities were read back through the GitHub API and local
`git rev-parse`:

| Role | Commit | Tree |
| --- | --- | --- |
| Exact parent | `d2f862709b801d2ed5f91a22c9255a311669b900` | `dd53fec34d6f054e35f1ce3939bdbdc3e3d45c70` |
| Current main | `85df5969dd06004a0bba15733e23f97f25b794a5` | `ab32892b3c56cdae0ca9b77d52cd6993588e8cf3` |

The five-path delta between them is `CMakeLists.txt` (standalone test
registration lines only), `ci/run_standalone.py`, `ci/test_standalone_gate.py`,
`tests/test_cuda_output_dir_platform.py` and
`tests/validate_cuda_filmscan3_output_dir.py`. `tests/test_decode_phase3b0.cpp`,
the seven fixtures in `tests/fixtures/phase3b0` and `upstream/` are identical
at both commits. `git status --porcelain upstream/` was empty and
`python ci/check_upstream_immutable.py` returned exit 0.

Local evidence builds (unmodified probe at each commit, separate worktrees):

- Host: Windows 11 Pro 10.0.26100 x64, CPU-only; Python 3.12.10; CMake 3.31.12;
  Visual Studio 17 2022 generator; MSVC 19.44.35229.0 x64.
- Configure: `cmake -B build-cpu -S . -DHYPERCINE_ENABLE_CUDA=OFF`.
- Build: `cmake --build build-cpu --config Release --target test_decode_phase3b0 --parallel 3`.
- Built probe SHA-256: parent `1df790d1ce1d9a9a616ad042ec5bac30c339f100d475b860bed89167f15ddf61`,
  main `d26b60e3355a526a4f245527dae5e53875817502d9cdc8732b4b96c1a3ca0a05`.

Hosted reference build: Windows Server 2025, Visual Studio 18 2026 generator,
MSVC 19.52.37032.0, same configure and Release build flags. The local MSVC
version differs from hosted (19.44 versus 19.52); the hosted job log above is
the reference hosted execution.

## 3. Fresh-process outcome matrix (unmodified probe)

Each launch is a fresh process with fresh results directories and the
repository-relative fixture and root arguments. The parallel rows ran the
parent and main launchers at the same time with 6 workers each (up to 12 probe
processes); the serial rows ran one launch at a time per commit.

| Commit | Launches | Mode | Exit 0 | Exit 4 isolated conversion | Exit 1 fixture length | Documented length discrepancy events |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| parent `d2f86270` | 150 | 6 workers | 62 | 88 | 0 | 4 |
| parent `d2f86270` | 30 | serial | 20 | 10 | 0 | 0 |
| main `85df5969` | 150 | 6 workers | 48 | 102 | 0 | 4 |
| main `85df5969` | 30 | serial | 21 | 7 | 2 | 2 |

Every one of the 10 discrepancy events had the same signature and matched the
hosted log: only the two 64×64 FilmScan 1 YUY2 gradient rows, 3280 versus 3284
bytes progressive and 3360 versus 3364 interlaced, `chunks=30/30`,
`first_resized=14 channel=1 subband=4 chunk_bytes=48/52 payload_bytes=40/44`,
`prefix_bytes=780/780` progressive and `776/776` interlaced. The other five
pinned fixtures never diverged. The two completed serial main runs that exited
1 reported 297 attempts, 274 encoded, 23 not encoded, 7 profiles and 7
fixtures, and their only failure lines were the two generated-fixture length
lines; every other pinned matrix check passed.

The exit-4 class is separate and pre-existing: one of the 12 pinned conversion
fault requests runs in a child process that is expected to report explicit
status 73; the child instead crashed with raw status `0xc0000005` on the
`rg24_rgba`/`bgra_bayer` rows. It occurred at both parent and main alike
(190/300 in the parallel rows, 17/60 in the serial rows) and matches the
earlier local observation recorded for the #842 capture
(`docs/validation/ISSUE16_WINDOWS_SIZE_CAPTURE_20261230.md`, 17/65 launches at
`1d6ee115`). The hosted jobs completed 297 requests and did not show it. This
slice neither masks nor changes that class.

The parent and current-main distributions agree; the hosted failure is not
attributable to a #913 codec regression.

## 4. Fail-closed separation implemented on this slice

`tests/test_decode_phase3b0.cpp` now classifies the regenerated-fixture length
evidence instead of treating every length difference as one undifferentiated
red failure:

- `CheckGeneratedStructure` is a deterministic invariance check applied to
  every regenerated fixture: clean walk, zero trailer mismatches, pinned band
  count, band signature and highpass encodings.
- `ClassifyGeneratedFixture` returns `PASS` only for the exact pinned length.
  `DOCUMENTED_UPSTREAM_NONDETERMINISM` requires a clean generated walk and
  trailers, the pinned band count, signature and encodings, exactly one resized
  highpass band whose width is below 18, and that chunk and payload are each
  one word shorter than pinned. Every other difference is `FAIL`.
- `test_decode_phase3b0` remains the deterministic decoder regression gate:
  all existing checks stay, structure failures and `FAIL` length classes stay
  red, and a documented discrepancy prints explicit `NON_PASS:` lines and the
  `fixture-delta` line while recording `generation NON_PASS` in its summary.
- `test_decode_phase3b0_generation` is the new, separate original-encoder
  regeneration-evidence CTest (`--generation-evidence`). It exits 0 for exact
  pinned lengths, 77 for the documented discrepancy only (CTest
  `SKIP_RETURN_CODE 77`, reported as skipped and explicitly non-PASS, never
  pass), and 1 for any other divergence or probe failure.
  `decode_phase3b0_generation_evidence.json` records one `PASS`/`NON_PASS`
  verdict per pinned fixture.
- `CheckFixtureSizeControls` exercises the real classifier and structure check
  against synthetic mutations without decoding them: exact and payload-only
  changes are `PASS`; the verified band-14 one-word shrink is
  `DOCUMENTED_UPSTREAM_NONDETERMINISM` with the `NON_PASS:` line and unchanged
  structure; a two-word shrink, two resized bands, an appended trailer and a
  truncated tail are `FAIL`; a band quantization metadata change with the
  pinned byte length fails the deterministic structure check in addition to
  the length check. Genuine regressions therefore stay red.

Existing fixture pins, profile counts, parser rows and tolerances are
unchanged. The registration adds one default-lane Windows CTest in
`tests/CMakeLists.txt`; a fresh CPU-only configure registers 203 tests (202 at
main). `test_decode_phase3b0` is not part of the standalone gate, which returns
before `tests/CMakeLists.txt`, so no standalone inventory changes.

## 5. Verification on this slice

- MSVC 19.44 x64 Release CPU-only build of the edited `test_decode_phase3b0`
  succeeded; the lifecycle, outcome and fixture size/structure controls run on
  every probe invocation and passed.
- Fresh post-change deterministic launches (serial, Windows run): 40 launches
  produced 33 exit 0, 7 exit 4 isolated-conversion, and 0 exit 1. Two of the
  33 exit-0 runs hit the real documented discrepancy and reported
  `pinned pass generation NON_PASS` with the `NON_PASS:` lines for both
  FilmScan 1 fixtures: the deterministic gate stayed green while the oracle
  result was explicitly non-PASS. A 120-launch 6-worker batch produced 57 exit
  0, 63 exit 4 and 0 exit 1; one run printed the `NON_PASS:` lines and then
  exited 4 on the isolated-conversion class.
- Generation-mode launches: 140 serial launches produced 94 exit 0, 44 exit 4
  isolated-conversion and 2 exit 77 (runs 114 and 138). Both exit-77 runs
  reported `pinned pass generation NON_PASS`, `stage probe returned status=77`
  and the four `NON_PASS:` lines for both FilmScan 1 fixtures. CTest maps exit
  77 to skipped through `SKIP_RETURN_CODE 77`; that is explicitly non-PASS.
  The classifier and exit mapping are shared with the deterministic build;
  the final source also requires the seven pinned fixtures to contribute
  exactly seven generation evidence rows before any pass status is possible.
  On the final build (with the evidence-row invariant), a 60-launch serial
  deterministic batch gave 43 exit 0, 17 exit 4 isolated-conversion and 0
  exit 1; two exit-0 runs (50 and 53) carried the documented `NON_PASS:` lines.
  A 60-launch serial generation-mode batch of that build gave 41 exit 0, 19
  exit 4 and no exit 77; the exit-77 path was exercised in the preceding
  140-launch generation batch (runs 114 and 138).
- CTest registration: `test_decode_phase3b0` (#184) and
  `test_decode_phase3b0_generation` (#185) are registered in a fresh CPU-only
  configure (203 tests). A final local
  `ctest --test-dir build-cpu -C Release -R test_decode_phase3b0` run passed
  both (7.18 s and 7.22 s, 2/2). On this host the separate exit-4
  isolated-conversion class also occurred during earlier CTest attempts; it is
  the pre-existing class documented above, not a difference between the two
  tests.
- `python ci/check_upstream_immutable.py`: PASS (exit 0);
  `python -B ci/test_upstream_immutable.py`: 42 tests OK (2 skipped);
  `python ci/privacy_guard.py --staged`: PASS.
- Hosted checks on the Draft PR (CPU Reference, standalone, privacy) are
  reported and linked from the PR and the issue #16 handoff; they are not
  claimed in advance here.
