<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Reference decode evidence read — bounded extent (Issue #364)

## Result

`tests/reference_decode/contract.py` no longer bounds the caller-supplied
evidence file with a size observed before the read. The document is read
through one descriptor-bound extent, and the parser sees exactly the bytes that
read admitted. Test-only scope: no decoder, corpus, pixel, GoPro or VC-5
qualification follows from this receipt.

## What was wrong

`main()` compared `args.evidence.stat().st_size` to a 1 MiB diagnostic bound
and then called `args.evidence.read_text(encoding='utf-8')`. The stat is not a
read bound: a file that grows or is replaced between that check and the read was
read in full, and the parser consumed bytes no bound had admitted. The same
pattern is listed as `reference_decode/contract.py` in the unbounded-readers row
of `docs/SAFETY_CONTINUATION_20261112.md`.

## What is now true

- `read_extent(stream, maximum)` reads at most `maximum` bytes in 64 KiB
  chunks, accumulates short reads, treats only an empty read as EOF, and refuses
  one byte beyond the extent.
- `evidence_text(path)` opens the path once, requires a regular descriptor and
  passes that descriptor to `read_extent` with `MAX_EVIDENCE_BYTES`. There is
  no second path lookup between the bound and the parse.
- The CLI contract is unchanged: the same exit codes, the same
  `INVALID_EVIDENCE` document, the same report fields and the unchanged
  150-observation / 30-process / 5-call bounds.

## Controls and causal mutants

Six controls in `tests/reference_decode/test_contract.py`
(`BoundedEvidenceRead`): an exact-extent document passes, one byte more is
refused without being parsed, short reads are accumulated, a truncated document
never passes, repeated reads return the same admitted bytes, and a non-regular
path is refused (a directory opens on POSIX and fails the descriptor mode;
Windows already refuses the open).

Three single-rule mutants of the committed tool, each run against that class in
normal Python with the serial gate not running:

| Mutant | Actual result |
| --- | --- |
| Growth probe removed | `exact extent` (one byte more), `repeated reads` and `short reads` fail |
| Short read treated as EOF | `short reads` fails |
| Single read without extent probe | `exact extent`, `repeated reads` and `short reads` fail |

The tool was restored byte-identically after each mutant: the CRLF working-tree
copy had SHA-256 `ec09ac49…` before and after.

## Executed on this host

Windows 11 `10.0.26100` AMD64, MSVC 19.44.35207, CMake/CTest 3.31.12,
Python 3.12.10, FFmpeg/ffprobe 9.0.2, CUDA/Vulkan/Metal off.

- `tests/reference_decode/test_contract.py`: **21/21 OK** in normal Python and
  **21/21 OK** under `-O`.
- Fresh strict standalone configure (upstream off, external decode required):
  **173 registered**.
- Complete strict SDK-free serial CTest (`-j1`) on the clean committed tree:
  **173/173 passed, 0 failed, 0 skipped**, 1895.46 s, exit 0. The
  `reference_decode_contract` entry ran its 21 tests in 5.109 s.

An earlier serial attempt on this branch was stopped before it reported any
result and is not counted as evidence. The mutants above ran only while no
CTest run was active.

## Boundaries

The other five readers named in that row — `observe_ffmpeg_1080.py::bound`,
`validate_rgb444_rg48.py::checked_artifact`,
`test_upstream_off_contract.py::_archive_references`,
`validate_filmscan3_geometry.py` and `validate_filmscan3.py::compare_run` —
are untouched here and keep their own lanes. No native decoder run, private
corpus, decoded pixel, GoPro interoperability, SMPTE VC-5 conformance, GPU,
macOS/Linux native or performance result is claimed. Frozen `upstream/` is
unchanged at `837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8`.

## Identities

Base `main` `a627ca3fef5210912a7fbc59add5f9ecbb9a27ea`, commit
`2f300af5238d81036b186cf7279bbc682df7599e`, tree
`9af91ecd7f4f53df4faab57cce059ee8d9dbb9b4`.

Digests are of the committed blob content (`git show HEAD:<path>`), not of a
CRLF working-tree copy.

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `tests/reference_decode/contract.py` | 8931 | `e9ad32198e59b821fae45e1656bf50c86e6d2e11eeca45c4429c29d4177abab7` |
| `tests/reference_decode/test_contract.py` | 12098 | `306ccfa7fb923501cf5c851226108383e48ed3ed20a43bda57905fd69aa36ecf` |
| `docs/REFERENCE_DECODE_CONTRACT.md` | 6316 | `24833a1fa93b06c109f7fd36d3dbc517a7e4e410ab7dd54112e1d4c5220453e2` |
| `docs/SAFETY_CONTINUATION_20261112.md` | 11744 | `3770ab666fc7c0f9d9971c5c69252d7f660d65c0d5062857b657f940618d1268` |
