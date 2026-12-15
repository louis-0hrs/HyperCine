<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->
# Extreme geometry — measured enclosing sample chunk (issue 48, slice S3)

This receipt records what the **actual** FilmScan3 writer emits for admitted
geometries. It is the S3 slice of the 2026-12-14 slice plan, which the S2 claim
explicitly left untaken. S1 stays a baseline receipt without production code,
and S2 (admission/refusal cost) is a separate change; neither is edited here.

## What is and is not measured

Measured on this host, from bytes the encoder emits:

* the enclosing sample chunk `0x2200` of a real `FilmScan3Encoder::Encode`
  frame, located by decoding its own size tag and requiring the count to
  describe exactly the remaining bytes;
* the measured payload of flat, ramp and seeded-noise frames at
  `128x24`, `640x360`, `1920x1080` and `3840x2160` (4K is the admitted
  maximum, `3840*2160 = 8,294,400` px);
* the relation between the measured payload, the writer's geometric capacity
  `8*pixels+16384` and the wire sample-chunk cap `(2^24-1)*4 = 67,108,860`.

Not measured here, and not implied by this receipt:

* 12K/17K frames, GoPro or any external bitstream, the original SDK, FFmpeg or
  any other parser, GPU backends, container/MXF handling;
* transform, entropy or decoded-pixel correctness, PSNR or any codec claim;
* whether an SDK build can emit an oversized sample. That remains
  `BLOCKED`/`UNQUALIFIED` rather than passing through this test.

The tag arithmetic was previously asserted only against a model of the header
(`tests/geometry_extreme/test_audit.py`); this receipt is about emitted bytes.

## Host and configuration

| Item | Value |
| --- | --- |
| System | Windows 11 x86_64 |
| Compiler | MSVC 19.44.35229 (Visual Studio 2022 Build Tools), C++17 |
| Build | CMake Release, Ninja, `HYPERCINE_BUILD_STANDALONE=ON`, `HYPERCINE_BUILD_UPSTREAM=OFF`, `HYPERCINE_ENABLE_CUDA=OFF`, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` |
| Base | `main` `b0d12406c814f9e058c5d17baaab517dd6269f5d` |
| Input | deterministic synthetic BGRA8, seed `0x1337BEEF` (xorshift32), no `random_device` |
| Session | `FilmScan3Encoder(FilmScan3Geometry)` (the geometric bound, `sample_capacity_bytes = 0`), one frame per fresh encoder |

## Measurement

`tests/test_filmscan3_writer_chunk_cap.cpp`, payload bytes of the enclosing
`0x2200` sample chunk:

| Geometry | flat | ramp | noise | wire cap | headroom (noise) |
| --- | --- | --- | --- | --- | --- |
| 128x24 | 3,016 | 3,016 | 13,636 | 67,108,860 | 67,095,224 |
| 640x360 | 19,468 | 26,084 | 811,536 | 67,108,860 | 66,297,324 |
| 1920x1080 | 153,076 | 211,296 | 7,278,400 | 67,108,860 | 59,830,460 |
| 3840x2160 | 604,072 | not run | 29,105,232 | 67,108,860 | 38,003,628 |

Worst measured case: **29,105,232 bytes at 3840x2160 noise, 43.37 % of the
wire cap**, leaving 38,003,628 bytes of headroom. The 4K ramp was skipped to
bound runtime; noise is the worst pattern and flat the cheapest, so the skipped
row cannot exceed the noise row by construction of this table's purpose.

## What the numbers establish, and what they do not

* The emitted sample chunk uses the 24-bit four-byte word count: every measured
  payload is a whole number of four-byte words and equals the count encoded in
  its tag.
* For every admitted geometry the writer's geometric capacity is below the wire
  cap: `8*pixels+16384 = 67,108,860` only at 8,386,560 px, which is above the
  admitted pixel budget of 8,294,400 px. At the admitted maximum the capacity
  is 66,371,584 bytes, 737,276 bytes below the wire cap.
* The wire cap is therefore **not reachable through an admitted frame's own
  geometric bound**, and the measured worst case does not come close to it:
  the binding limit at admission is the pixel budget itself, not either wire
  or geometric chunk ceiling.
* This says nothing about 12K/17K. Those geometries are refused here before
  allocation (pixel budget), so the 64 MiB question for real 12K/17K
  bitstreams stays open; a green test is not evidence that such a chunk is
  either emitted or parsed correctly.

The run that produced this table: **`CHUNK-CAP PASS checks=78 failures=0`**,
`exit=0`.

## Controls in the test

* the documented tag example decodes to the wire cap, one word less decodes one
  four-byte unit less, and a different key is rejected;
* a truncated sample and a retagged sample are both refused by the locator, so
  it is not a scan that accepts anything;
* noise payloads are at least four times the flat payload at every geometry,
  so the expensive case is genuinely exercised;
* the worst measured payload is asserted below half the wire cap.

## Mutation controls (run here, disposable edits, source restored)

Two single-point edits of the real writer make this test fail, so the measurement
is bound to the emitted bytes and not to a coincidence of the scan:

| Mutation in `src/core/filmscan3_encoder.cpp` | Result |
| --- | --- |
| `End`: 24-bit word count off by one (`+1`) | **FAIL** `checks=45 failures=16`, `exit=1` — the count no longer describes the tail, and no enclosing chunk is found |
| `End(sample, 0x2300)` instead of `0x2200` | **FAIL** `checks=45 failures=16`, `exit=1` — the key no longer matches, so the sample chunk is not located |

**One mutation survives, and that is the point of this receipt.** Widening the
wire-cap guard in `End` (`0xffffff` → `0x1ffffff`) leaves the test green
(`checks=78 failures=0`), because no admitted geometry reaches the cap: the
admitted maximum payload measured here is 43.37 % of it. This test therefore
does **not** bind the writer's overflow refusal — it measures payloads and the
tag arithmetic. The overflow refusal stays covered by construction only, and is
not claimed as tested here.

After each mutation the file was restored and `sha256sum src/core/filmscan3_encoder.cpp`
matched the pre-mutation `3a9cf2562eaf2e211fd2c55c9d324c7b6dbe5c4cddcd21d673985a5e351a00a9`;
`git status --porcelain src/ upstream/` was empty.

The first local gate shared its build directory with another local run, so the
whole gate was repeated on this published commit `3c34397` in a separate worktree
with its own build directory and the same configure. That isolated serial run
gave **185 registered, 185 passed, 0 failed, 0 skipped in 2491.65 s**, with
`filmscan3_writer_chunk_cap` passing inside it in 3.16 s; the three mutation
results reproduced there unchanged (`checks=45 failures=16` exit 1 twice,
`checks=78 failures=0` exit 0 for the survivor), with the same source hash after
every restore and a clean `git status`.

Registered as `filmscan3_writer_chunk_cap` and added to the strict standalone
gate's required inventory, so losing the registration fails the gate rather
than silently removing the measurement.
