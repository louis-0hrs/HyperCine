# FFmpeg compatibility/smoke consolidation — #412 / #445 / #494 / #546 (#381)

Date 2026-12-31. Draft candidate on branch
`measure/issue381-ffmpeg902-windows-20261214` (PR #546), re-merged with
`main`. No merge, ready transition, release or force-push.

## Scope

Compatibility and smoke input-handling only. This is **not a quality oracle**:
it makes no visual or encoding-quality judgment, and it is not a codec, SDK,
GoPro, VC-5, GPU or corpus qualification. The FFmpeg harness labels a pinned
reference comparison `QUALIFIED`; that is its smoke-contract label for exact
reference bytes, not a quality verdict.

## Consolidated open parts

- **#412**: per-category geometric byte budgets for the twelve admitted fixture
  names in `tests/qualify_ffmpeg_oracle.py`, a bounded read of
  `declared_bytes + 1`, and regular-file-only checks before and on the opened
  handle.
- **#445**: manifest open through the pinned `tools/p6_output_paths.py`
  `Directory` primitives (descriptor-relative, nonblocking, no-follow, regular
  file), keeping the 16 KiB manifest budget and fixed failure text.
- **#494**: live decoder measurement admits the four `LIVE_SAMPLES` packets at
  their own manifest-declared extent via `bound_sample()`/`bound_artifact()`
  before any decoder executable is touched.
- **#546**: Windows FFmpeg 9.0.2 host record, its cross-record guard suite,
  `recorded_output()` for the recorded command, and the two CTest/CI
  registrations.
- **Integration fix**: `ci/test_standalone_gate.py`'s synthetic runner document
  includes the two #546 CTest names, matching the registrations already in
  `CMakeLists.txt` and `ci/run_standalone.py`.

No security or protection rule was relaxed; the existing exact-length,
SHA-256, privacy-safe diagnostic, process-budget and executable-admission
checks are unchanged. `upstream/` is untouched.

## Evidence on the consolidated tree

Host: Debian 13 x86_64, Python 3.13.5. FFmpeg/ffprobe were taken from the
CMake-resolved paths (`HYPERCINE_FFMPEG_EXECUTABLE=/usr/bin/ffmpeg`,
`HYPERCINE_FFPROBE_EXECUTABLE=/usr/bin/ffprobe`): FFmpeg
`7.1.5-0+deb13u1` (`e8a8d46f…`), ffprobe (`cefc5f81…`).

| Check | Result |
| :-- | :-- |
| `python3 -B tests/test_ffmpeg_oracle_qualification.py` | 45 tests OK, 0 skips (20.107 s) |
| same with `-B -O` | 45 tests OK, 0 skips (51.915 s) |
| `python3 -B tests/test_compat_qualification.py` | 173 tests OK, 6 skips (74.145 s) |
| same with `-B -O` | 173 tests OK, 6 skips (81.596 s) |
| `python3 -B tests/test_compat_windows_matrix.py` (and `-O`) | 15/15 each |
| `python3 -B ci/test_standalone_gate.py` | 190 tests OK |
| Standalone configure + build | exit 0; **304** tests registered |
| Focused `ctest -R 'ffmpeg_oracle\|compat_qualification\|standalone_gate_guardrails'` | **8/8 passed**, 73.15 s |

Live smoke, direct invocation with the CMake-resolved FFmpeg pair:

- `tests/qualify_ffmpeg_oracle.py`: exit 0, `state=QUALIFIED`,
  `decoder_build=7.1.5-0+deb13u1`, `packets=3 repeats=5`,
  `executable_identity=measured`; all three packets `distinct=1
  reference_match=True`; controls `cross_packet=REJECTED` and
  `mutated_packet=PIXELS_DIFFER`.
- `tools/compat_qualification.py --fixtures tests/fixtures --ffmpeg /usr/bin/ffmpeg
  --ffprobe /usr/bin/ffprobe --out <temp>`: exit 0. Against the committed
  `tests/compatibility/matrix.json`, all 18 comparison metric tuples and all
  row statuses are equal; 24 leaves differ, only 11 `decoder.version`, 11
  `decoder.binary_sha256`, `measurement_context.host` and `.command`.
  `--verify` exits 0 on both the committed matrix and the Windows host record.

## Mutation controls (byte-identical restore, SHA-256 verified)

| Mutant | Observation |
| :-- | :-- |
| `load_bound()` read restored to `read_bytes()` | `BoundedFixtureInputTest`: 2 failures + 1 error; sparse peak 536,876,119 B vs 262,144 B ceiling |
| `load_manifest()` restored to plain `open()` | FIFO manifest arm fails after the 10 s join: "a FIFO manifest blocked the read" |
| `bound_sample()` body restored to `read_bytes()` | `LiveSampleAdmission`: 6 failures + 2 errors |
| one record `max_error` raised by 1 | guard exits 1: `comparison metrics mismatch` |

## Not claimed

No Windows, macOS, ASan/UBSan, CUDA/GPU or hosted-CI run; no real camera
corpus; no visual-quality verdict; the full 304-test CTest matrix was not run
here (only the focused set above); no merge, ready transition or release. The
original host receipts on PRs #412, #445, #494 and #546 remain the reference
for their own runs.
