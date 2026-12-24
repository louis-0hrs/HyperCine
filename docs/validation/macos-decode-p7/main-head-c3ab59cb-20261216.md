<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# P7.A revalidation at main `c3ab59cb` — 2026-12-16

Issue [#47](https://github.com/louis-0hrs/HyperCine/issues/47).
Base: `c3ab59cb50878fcacbcfc2ea6bdbd9797ef37078`, tree
`7d959d4f9a69b194bac766325d7363e4e9f030c6` (2026-12-16 12:02:07Z,
`docs(audit): qualify leak and CI controls on exact SHA (#602)`).
Lane: Windows x86_64 CPU/Python, scheduled `wochentags` run, 2026-12-16;
branch `docs/issue47-p7a-revalidation-20261216`, full (non-shallow) worktree,
`git status --porcelain` empty before and after the measurements.
Mode: read-only revalidation and documentation only. This is **P7.A**, not
P7.B: no decoder API, decoder facade, Metal path or native CPU decoder is
added or claimed. P7.B remains gated by #13/#16 (OPEN) and a matched
original-SDK pixel fixture; #14 is CLOSED and alone does not release P7.B;
#45 stays OPEN.

## Frozen inputs and delta since #83

| Input | Identity at this base |
| --- | --- |
| `upstream/Example/videos/CFHDsample422.AVI` | SHA-256 `18baa60e401a9ebddddb5691d1c23c48ab1e26bc6f6cbc1aaa5b00869a2ccb44` |
| `docs/validation/macos-decode-p7/public-sdk-fixture.json` | 876 lines, blob `2c552e8273963851021be1628ff3f75565430a80` |
| `docs/validation/macos-decode-p7/json-review.md` | 37 lines, blob `c2506f92618117705c2cdde769030b5771d62454` |
| `docs/MACOS_DECODER_READINESS_P7.md` | 157 lines, blob `f094240e9a99299c01e17d7f741fcf16b36e6cce` |
| `tests/macos_decode_portability/CMakeLists.txt` | 20 lines, blob `dc4fbc5ebab9fc1aa4f9a4f64095f96050dbc473` |
| `tests/macos_decode_portability/baseline.py` | 145 lines, blob `df35ea40df4bc846993590d3ea49befe83e36f4d` |
| `tests/macos_decode_portability/test_baseline.py` | 31 lines, blob `bd5467c624a72f7fd71a2476f77475b59acc7d69` |
| `tests/macos_decode_portability/test_json_contract.py` | 99 lines, blob `89a77d4dbfcd67959650feadbeae9f9d8c072311` |

The AVI, fixture, `json-review.md` and readiness document are byte-identical
since #83: `git diff --exit-code 7520246 HEAD -- docs/validation/macos-decode-p7/public-sdk-fixture.json docs/validation/macos-decode-p7/json-review.md docs/MACOS_DECODER_READINESS_P7.md upstream/Example/videos/CFHDsample422.AVI`
exits 0. `7520246403f406194aa9f9325eb967b76bfbb2a7` is the #83 receipt commit
(`test(decoder): integrate P7.A independent public FFmpeg reference audit (#83)`),
landed on `main` as that commit; `json-review.md:6` names source head
`fd844fd058e0d79d4eabd39769e453c65ea78ba3`.

Within these paths, the only change since #83 is #392, commit
`5df6cfed9b31c93679076213b1bd9e0fba3695be` (2026-11-15,
`test(p7): integrate public FFmpeg decoder audit into standalone gate`).
`git diff --stat 7520246..c3ab59cb -- docs/validation/macos-decode-p7 tests/macos_decode_portability docs/MACOS_DECODER_READINESS_P7.md`
reports 3 files, 23 insertions, 5 deletions, all under
`tests/macos_decode_portability/`; the fixture and prose documents did not
change:

- `tests/macos_decode_portability/CMakeLists.txt:4-13` now works both as a
  standalone project and when included by the root build, reusing the outer
  gate's `HYPERCINE_FFMPEG_EXECUTABLE`/`HYPERCINE_FFPROBE_EXECUTABLE`.
  `CMakeLists.txt:1154-1163` registers the subdirectory under the
  external-decode gate.
- `tests/macos_decode_portability/baseline.py:138-139` catches `RecursionError`
  during JSON parsing and maps it to the sanitized failure message.
- `tests/macos_decode_portability/test_json_contract.py:71-81` adds two JSON
  negative controls (deep nesting and sanitized recursion failure).

These test edits are the complete delta from the #83 audit inside these paths
and must not be silently overwritten or presented as P7.B work. The same #392
commit also touched `CMakeLists.txt`, `ci/run_standalone.py` and
`ci/test_standalone_gate.py`, outside the path scope above.

## Fixture facts verified from the manifest

- Stream: CFHD (`codec_tag_string` CFHD), 1920×1080, `yuv422p10le`, 24
  frames, container rate `24000/1001`. The probe returned neither a
  `field_order` value nor a stream `timecode` tag. The manifest's
  `metadata_limits` states that packet tags are not parsed, the rate is the
  container stream rate and GOP/quality/field semantics are not established by
  this probe.
- 24 compressed packets (`public-sdk-fixture.json:18`) and 24 ordered decoded
  frames (`:218`, `frame_count` `:217`), with 23 distinct decoded frame
  hashes: the actual repeated frame is preserved.
- Frame size 8,294,400 bytes and full decoded sequence 199,065,600 bytes;
  tight FFmpeg raw plane pitches 3840/1920/1920 bytes (`:225`, `:232`, `:239`);
  maximum observed endpoint sample 943, within unsigned 10-bit range (≤ 1023).
  These pitches are **FFmpeg raw-output pitches**, not CFHD packet stride
  fields.
- `fixture_sha256` (`:5`) equals the AVI SHA-256 above.
- `sdk_pixel_parity` (`:874`) remains
  `PENDING_MATCHED_ORIGINAL_SDK_OUTPUT`; no original-SDK pixel comparison is
  added here.

## Revalidation at this head — Windows x86_64 CPU/Python, 2026-12-16

Host: Windows 11 x86_64 (10.0.26100.9711), Python 3.12.10, CMake 3.31.12,
Ninja 1.13.2, FFmpeg/ffprobe 9.0.2-essentials_build-www.gyan.dev (FFmpeg
executable SHA-256 `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec`).
The manifest's `ffmpeg_version` (n8.0, macOS) is provenance and may differ;
the five binding components are `schema`, `fixture_sha256`, `stream`,
`packets` and `output`.

| Check | Expected | Measured here |
| --- | --- | --- |
| `git rev-parse HEAD`, `git status --porcelain` | base; empty | base; 0 lines |
| AVI SHA-256 | `18baa60e…a2ccb44` | identical |
| Manifest extract | `24 24 24 18baa… 3840 PENDING_MATCHED_ORIGINAL_SDK_OUTPUT` | identical |
| `cmake -S tests/macos_decode_portability -B <outside-repo> -DFFMPEG_EXECUTABLE=… -DFFPROBE_EXECUTABLE=…` | exit 0 | exit 0 |
| P7 audit CTest (`p7_plane_contract`, `p7_json_contract`, `p7_public_sdk_fixture`) | exit 0, 3/3 PASS | exit 0, 3/3 PASS, 10.34 s (0.48 / 1.02 / 8.79 s) |
| `python -B -m unittest discover -s tests/macos_decode_portability -p 'test_*.py' -v` | exit 0, 10 tests OK | exit 0, 10 tests OK, 0.386 s |
| Root standalone configure (`Visual Studio 17 2022` x64, standalone ON, upstream OFF, CUDA/Metal/Vulkan OFF, external decode required) | exit 0 | exit 0, 60.7 s |
| `ctest -N` on that configure | 190 registered | 190 registered |
| Full standalone CTest, `-C Release`, `--parallel 8` | exit 0, 190 registered | 189 PASS + 1 TIMEOUT (`upstream_immutable_guardrails`, 120.09 s, failed), exit 8 |
| Standalone rerun of `upstream_immutable_guardrails` on the same tree | exit 0 | PASS, 40 tests OK (2 skipped), 112.08 s against the 120 s limit |
| Full standalone CTest, `-C Release`, serial | exit 0, 190 registered | exit 0, **190/190 PASS**, 0 failed, 2451.31 s (40.9 min) |

No `TMPDIR`/`TMP`/`TEMP` override was used. The 8-way parallel invocation
is recorded as a failed run: the 120.09 s timeout is a failed test, not a
skip or a pass. The same test passed in isolation in 112.08 s against its
120 s limit, and the serial full invocation passed it in 93.04 s as part of
190/190; the timeout is therefore a host-load timing effect on a test that
runs close to its 120 s limit under parallel load on this host, not a P7
delta failure (the P7 delta is test-only, and all three P7 tests passed in
every invocation). The serial invocation on the unmodified tree is the gate
result quoted here. In the serial run the P7 tests passed in 0.48 / 1.07 /
9.09 s.

Test names `p7_plane_contract`, `p7_json_contract` and
`p7_public_sdk_fixture` are registered at
`tests/macos_decode_portability/CMakeLists.txt:15-20`; the audit is also
invoked from the root gate at `CMakeLists.txt:1163`.

## Negative and mutation controls

- **Unit negatives** are part of the 10 OK tests above:
  `p7_plane_contract` covers truncation, extra data, geometry, precision and
  type/endpoint checks; `p7_json_contract` covers integer/float type aliasing,
  duplicate keys at every depth, wrong root, NaN/Infinity, deep nesting,
  malformed tool JSON and sanitized recursion failure.
- **Manifest mutations** were made in throwaway copies outside the repository;
  the repository tree was not modified. Each run used
  `baseline.py --ffmpeg … --ffprobe … --verify <scratch>`:
  - `packets` 24→23: exit 1;
  - one packet `data_hash` changed: exit 1;
  - `output.frames[0].planes[0].pitch_bytes` 3840→3838: exit 1.

  Every run printed only the sanitized line
  `FAIL: oracle unavailable, invalid fixture, decode error or baseline mismatch`.
  `git status --porcelain` stayed empty after the mutations.

## NOT_RUN and gates

- **macOS/ARM64: NOT_RUN.** No native Apple ARM64 host, Apple Clang, new
  FFmpeg n8.0 macOS run, Metal execution, native HyperCine CPU decoder or
  original-SDK pixel comparison was run here. Historical macOS numbers in
  `docs/MACOS_DECODER_READINESS_P7.md` and the #83 receipt are citations,
  not remeasured results. This report's measurements are Windows x86_64 only.
- **P7.B, S3 and S4 are not started.** No decoder implementation, facade or
  host-frame contract is added. S1 (this document) precedes S2 (Draft PR
  [#585](https://github.com/louis-0hrs/HyperCine/pull/585), open at
  `be274830923eae6f2765480f7d7cff225d3ae619`).
- **Gates:** #13 OPEN, #16 OPEN, #45 OPEN, #47 OPEN; #14 CLOSED and alone
  insufficient for P7.B.
- No merge, Ready transition, release, hosted CI run, label or title change.

## Abort criteria

- Fixture SHA, 24/24 packet/frame counts, schema, geometry or pitch differs
  without a documented environment reason, or any P7 test fails: stop,
  document the deviation, do not change the baseline, do not claim green.
- A required statement can only be proven on macOS/ARM64: write `NOT_RUN`;
  make no native decoder or SDK claim.
- A mutation stays green: report a test gap, do not accept the slice.
- The delta since #83 cannot be explained by the #392 commit, or the document
  would have to modify fixture, tests or source: report only and stop the
  slice.

Order unchanged: **S1 (this document) → S2 (PR #585) → gates #13/#14/#16 →
S3 → CPU-PASS → S4**. S3/S4 are not started here.
