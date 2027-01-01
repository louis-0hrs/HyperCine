# HyperCine #48 — S4 writer-overflow refusal at the 64-MiB chunk

**Date:** 2026-12-16
**Lane:** Windows x86_64 CPU/MSVC + Python, scheduled `wochentags` run
**Issue:** [#48](https://github.com/louis-0hrs/HyperCine/issues/48), slice S4 of the
2026-12-16 slice plan (issue comment of 01:59:05Z)
**Base:** `origin/main` `a19abc13109c6510ba04b8e5f1ff92849104c64c`
(the slice plan was measured at `3802f18`, two docs merges earlier)
**Branch:** `test/issue48-writer-overflow-20261216`
**Tested commit:** `72ca92914a8158d035070d8ad77145187909a18c`,
tree `40e5e0f44ee2d6ec6d130933a871c1fb8ad51cb9`
**Published head:** this document adds a docs-only commit after the tested commit;
the branch and PR link are in the #48 review comment.

## Goal and closed gap

S3 measured real admitted payloads but left the 24-bit word-count guard
`if(words>0xffffff) throw length_error("CFHD chunk overflow")` unbound: the
mutant `0xffffff` -> `0x1ffffff` survived S3. S4 binds the real `Writer` at the
64-MiB chunk boundary.

## Scope and files

- **New internal header `src/core/filmscan3_writer.h`** (not installed, no public
  ABI): `Writer` moved unchanged from the anonymous namespace in
  `src/core/filmscan3_encoder.cpp` to `hypercine::standalone::detail::Writer`.
  The class body is byte-identical (38 lines); constructor default `16384`,
  `Check`, `U16`, `Tag`, `Patch`, `Append`, `Begin`, `End` and `Record` are
  unchanged.
- **`src/core/filmscan3_encoder.cpp`:** includes `filmscan3_writer.h`, adds
  `using detail::Writer;` and removes the local class definition. `Writer s(...)`
  and every encode path remain unchanged; no codec, entropy, rate-state,
  validation or quality-profile change.
- **New test `tests/test_filmscan3_writer_overflow.cpp`** uses the real `Writer`,
  not a copy of its arithmetic. `CMakeLists.txt` registers executable
  `test_filmscan3_writer_overflow` and CTest `filmscan3_writer_overflow` with
  `LABELS "geometry;chunk-cap"` and `TIMEOUT 300`.
- **`ci/run_standalone.py`:** `'filmscan3_writer_overflow'` added to `REQUIRED`,
  so a disappeared registration fails the standalone inventory check.
- **Not touched:** public headers under `include/hypercine/`, admission,
  geometry, memory model, `src/cpu/filmscan3_frontend.cpp`, `src/core/encoder_capability.cpp`,
  `src/core/filmscan3_memory.*` (source of the model constants), Metal/CUDA/Vulkan,
  workflows, frozen `upstream/`, S2 `tests/test_extreme_geometry_refusal.cpp` and
  S3 `tests/test_filmscan3_writer_chunk_cap.cpp` / its branch. No merge, Ready
  transition, release or `projects/repo-loop/spend.jsonl` entry.

## Measured behavior

The test opens `Begin(0x2200)`, appends content in 64-KiB blocks, and closes
`End(at, 0x2200)`. Measured rows (all 35 checks pass, 0 failures):

| Words | Content bytes | Writer capacity | Chunk incl. 4-byte tag | Result | Tag |
| --- | ---: | ---: | ---: | --- | --- |
| `0` | 0 | 4 | 4 | `End` OK | `DE 00 00 00` |
| `0xfffffe` | 67,108,856 | 67,108,860 | 67,108,860 | `End` OK | `DD 01 FF FE` |
| `0xffffff` | 67,108,860 | 67,108,864 | 67,108,864 = 64 MiB | `End` OK | `DD 01 FF FF` |
| `0x1000000` | 67,108,864 | 67,108,868 | 67,108,868 | `std::length_error("CFHD chunk overflow")` | `22 00 00 00`, unpatched |

- Block split asserted: `0xfffffe` = 1023 x 65,536 + 65,528; `0xffffff` =
  1023 x 65,536 + 65,532; `0x1000000` = 1024 x 65,536.
- Literal/model consistency checks pass:
  `kFilmScan3WriterChunkWordLimit == 0xffffff`,
  `kFilmScan3WriterChunkByteLimit == 67108860`,
  `kFilmScan3WriterChunkByteLimit == kFilmScan3WriterChunkWordLimit * 4`,
  `(0xffffff + 1) * 4 == 64 MiB`.
- For `0x1000000`, the thrown `End` leaves `Writer::bytes` byte-identical to its
  pre-`End` snapshot: no patch and no further write after the refusal.
- Focused test `filmscan3_writer_overflow`: PASS, 35 checks, focused CTest
  1.55 s, direct run 1.54 s with sampled peak working set **138,670,080 bytes
  (132.2 MiB)**, under the 256-MiB budget.
- `filmscan3_api` PASS in 19.48 s; its deterministic 1080p reference sample is
  still **185,648 bytes**, so the extraction changed no emitted bytes.
- `filmscan3_memory` PASS in 0.28 s.

## Mutation controls

Each mutation was built and run, then the source was restored from a preserved
copy. After every restore the SHA-256 of `src/core/filmscan3_writer.h`
(`3f1cef2dbd3675317046b177f2dc19004957e338a23bed45b8ac5333d213c3f2`),
`src/core/filmscan3_memory.h`
(`a867d43ea30c11bb3f8916f78e0528022ba11f049b9da62bb9aa33c96fb5ebca`) and
`src/core/filmscan3_encoder.cpp`
(`26c3a7e8ecb54938bcd5c8afb663113a861e0bae15ed844a2dc054574ef73d9d`)
matched, and `git diff --` for the three files was empty.

| # | Mutation | Result |
| --- | --- | --- |
| 1 | `if(words>0xffffff)` -> `if(words>=0xffffff)` | RED, 4 failures (`0xffffff` x3, exact 64-MiB capacity) |
| 2 | `0xffffff` -> `0x1ffffff` in the same guard | RED, 4 failures (`0x1000000` x4) |
| 3 | `Check`: `extra>capacity_-bytes.size()` -> `extra>=...` | RED, 20 failures (all rows plus exact 64-MiB capacity) |
| 4 | `kFilmScan3WriterChunkWordLimit` -> `0x1ffffffu` | RED, 2 failures (word-limit and byte-limit literals) |

After all restores the focused test was rebuilt green: 35 checks, 0 failures.

## Gate and full-suite evidence

- Full strict standalone gate at tested commit `72ca92914a8158d035070d8ad77145187909a18c`
  (clean tree, Windows x86_64 Release, `-G Ninja`, serial `--parallel 1`,
  `python ci/run_standalone.py --build-dir <build> --system Windows --machine x86_64`):
  **190 registered, 190 passed, 0 failed, 0 skipped**, total 2514.76 s; JSON
  status `PASS`, `scalar_original_stage_replay: NOT_RUN`,
  `windows_binaries: NOT REQUIRED`.
- Gate entries: `filmscan3_writer_overflow` PASS 1.55 s; `filmscan3_api` PASS
  18.18 s (1080p reference still 185,648 bytes); `filmscan3_memory` PASS 0.15 s.
- Hosted CI at this head is not claimed; PR CI starts after the push.

## Reachability and exclusion vectors

The 64-MiB boundary is **not reachable through the public FilmScan3 path**:
`kMaxPlaneElements = 8,294,400` px (`include/hypercine/standalone.h:47`), so the
maximum geometric capacity `8*p + 16384 = 66,371,584` bytes is 737,276 bytes below
the 67,108,860-byte wire content and 737,280 bytes below the 64-MiB chunk with
tag. The crossover `8*p + 16384 > 67,108,860` is at `p = 8,386,560` px, 92,160 px
above the pixel budget; `8,386,559` gives 67,108,856 bytes and `8,386,560` gives
67,108,864 bytes (64 MiB).

| Geometry | Pixels | `8*pixels + 16384` | Classification |
| --- | ---: | ---: | --- |
| 12288x8040 (12K) | 98,795,520 | 790,380,544 | above budget and wire cap; `std::length_error` (S2) |
| 17520x8040 (17K native) | 140,860,800 | 1,126,902,784 | 17520 % 128 = 112; format refusal (S2) |
| 17536x8040 (17K aligned) | 140,989,440 | 1,127,931,904 | above budget and wire cap; `std::length_error` (S2) |

These rows are reachability/exclusion vectors, not new admission or RSS
measurements. In this lane the model values are 12K `sample_cap=790,380,544` and
17K `1,126,902,784`, with `writer_fit=0`; no 12K/17K frame, plane or `Writer`
was constructed for them.

**NOT_RUN / not claimed:** real 12K/17K encodes or bitstreams; new 12K/17K
admission or RSS; S3 payload re-measurement; `Writer::Record` metadata overflow;
FFmpeg/SDK parser or oracle; Metal/CUDA/Vulkan/GPU execution; native macOS;
sanitizers; hosted CI; compression/image-quality/conformance; crossing the
64-MiB boundary through an admitted frame; `projects/repo-loop/spend.jsonl`;
merge, release or Ready transition.
