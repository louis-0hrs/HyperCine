# Issue #16 · Windows Phase 3B-0 regenerated-fixture size capture (2026-12-30)

Investigation receipt for the local Windows capture requested in
[#16 comment 8204665625](https://github.com/louis-0hrs/HyperCine/issues/16#issuecomment-8204665625)
and the
[coordinated capture follow-up](https://github.com/louis-0hrs/HyperCine/issues/16#issuecomment-8205368387).
Scope: reproduce the regenerated FilmScan 1 fixture shortfall of
`test_decode_phase3b0`, retain the affected samples privately across fresh
launches, and compare source hashes, metadata extents, subband lengths and the
first differing subband against the committed fixtures. No probe edit, pin
change, gate relaxation, fixture or `upstream/` change.

## Identity

| Item | Value |
| --- | --- |
| Base `main` commit | `7278ad8918d481e88a4a6ab6808c55995d379c8f` |
| Base tree | `3f3ce740394a95f66e432a9cdac20e3bd2326b09` |
| `tests/test_decode_phase3b0.cpp` blob | `2b6487b514313fa4886a001d187fbe53546da30d` |
| `tests/seh_guard.c` blob | `770aedee87c415dce8d021316888f4c59873c4de` |
| `tests/CMakeLists.txt` blob | `a1755cfe176ab1ca24ad9a2f6f441fa9a4d30d02` |
| `tests/fixtures/phase3b0` tree | `30b19a801f5ad1686ecfc0d4c2fab5afef86b475` |
| `benchmarks/results/decode_phase3b0_encoder_probe.json` blob | `8dd6ff5f65bfd7893fc832f043c39816fd624519` |
| Archived probe JSON SHA-256 | `c008283806faeae789e8047d03beede8b60ad6968ded8a1920de7b7829e69018` |

Host and build: Windows 11 x86_64 CPU-only, MSVC 19.44 x64 Release,
CMake 3.31.12, Ninja 1.13.2, default SDK lane (`HYPERCINE_ENABLE_CUDA=OFF`,
`HYPERCINE_BUILD_UPSTREAM=ON`, `HYPERCINE_BUILD_TESTS=ON`,
`HYPERCINE_BUILD_BENCHMARKS=OFF`). No GPU, no corpus, no CI rerun.

The probe blob equals the `#828` failing checkout's probe
(`2b6487b514313fa4886a001d187fbe53546da30d`), and the frozen `upstream/` tree
is the one both hosted failing jobs used.

## Method

1. **Unmodified probe.** Built `test_decode_phase3b0` from the base tree and
   launched the executable in 41 fresh processes, each with its own results
   directory, the committed fixture directory and the base tree as arguments.
2. **Private dump copy.** As a second series of 24 fresh launches, an
   uncommitted copy of the probe source (base blob plus one hook in `Run()`,
   removed before this receipt was written) wrote the normalized sample bytes
   (`a.sample`, after `NormalizeMetadata`, exactly what `sample_bytes` and
   `sample_hash` measure) for six FilmScan 1 64×64 gradient rows to a private
   directory, together with the probe's `bytes`, `sample_hash` and
   `source_hash`. The row plan, encoder inputs, pins and gates were unchanged;
   `tests/CMakeLists.txt` was temporarily extended with a second target for
   that copy and restored afterwards. The hook was placed immediately after
   `a.sample_hash = HashBytes(a.sample.data(), a.sample.size());`:

   ```cpp
   if (const char* cap = std::getenv("HYPERCINE_CAP_DIR")) {
       static const char* kCapIds[] = {
           "yuy2_yuv_prog_64_filmscan1_gradient", "yuy2_yuv_intl_64_filmscan1_gradient",
           "2vuy_yuv_prog_64_filmscan1_gradient", "yu64_yuv_prog_64_filmscan1_gradient",
           "yu64_yuv_intl_64_filmscan1_gradient", "ct_yuv_prog_64_filmscan1_gradient"};
       for (const char* cid : kCapIds) if (a.id == cid) {
           std::filesystem::create_directories(cap);
           const std::string base = std::string(cap) + "/" + a.id;
           std::ofstream fb(base + ".cfhd", std::ios::binary);
           fb.write(reinterpret_cast<const char*>(a.sample.data()), std::streamsize(a.sample.size()));
           fb.close();
           std::ofstream fm(base + ".json");
           fm << "{\"id\":\"" << a.id << "\",\"bytes\":" << a.sample_bytes
              << ",\"sample_hash\":\"" << a.sample_hash << "\",\"source_hash\":\""
              << a.source_hash << "\"}\n";
       }
   }
   ```

3. **Structure comparison.** A stdlib-only private parser re-implemented the
   probe's tag walk (same index, subband-size and chunk skipping rules, plus
   channel/level/band/subband/width/height/quantization/encoding/coding-flag
   state) and compared header bytes, per-chunk lengths, per-chunk contents and
   the sample hash (FNV-1a 64, the probe's `HashBytes`) between launches and
   against the committed fixtures. Retained raw samples and per-launch result
   directories remained on the private host; only hashes, lengths and extents
   are published here.

## Results

### 1. Launch outcomes (65 fresh launches)

| Series | Launches | Exit 0 | Exit 4 (isolated conversion) | Printed the fixture size failure |
| --- | ---: | ---: | ---: | ---: |
| Unmodified probe | 41 | 32 | 9 | 2 |
| Private dump copy | 24 | 16 | 8 | 1 |
| **Total** | **65** | **48** | **17** | **3** |

The fixture size failure was reproduced on this host in **3 of 65 launches**
(about 4.6 %). In each of the three, the probe printed both failures and then
stopped later in the same launch at an isolated-conversion row (exit 4):

```text
FAIL: generated fixture YUV422-p10-ch3-spatial-prog-f1-bands30-fmt-1.cfhd bytes 3280 (pinned 3284)
FAIL: generated fixture YUV422-p10-ch3-spatial-field-f1-bands30-fmt-1.cfhd bytes 3360 (pinned 3364)
```

The second failing class seen on this host is different from a size delta: in
17 launches an isolated conversion child exited with raw status `0xc0000005`
instead of the probe's explicit `73` (`kObservedEncodeFault`). The 17 rows
were 11 `bgra_bayer_64_*` rows and 6 `rg24_rgba_64_*` rows (all qualities).
That class is retained here as an observation and was not investigated.
All 65 launches passed the pinned fixture checks before entering the request
loop. Only the 48 completed launches reached and passed the post-loop profile,
parser matrix, YU64, interlaced reconfirmation and completion checks. Those
checks were **NOT_RUN** in the 17 interrupted launches, including the three
that had already printed both regenerated-size failures.

### 2. Rows shortened in a failing launch

In all three local failing launches the same rows visible before the later
interruption were 4 bytes shorter than their archived sizes:

| Row | Observed | Pinned |
| --- | ---: | ---: |
| `yuy2_yuv_prog_64_filmscan1_gradient` | 3280 | 3284 |
| `yuy2_yuv_601_64_filmscan1_gradient` | 3280 | 3284 |
| `2vuy_yuv_prog_64_filmscan1_gradient` | 3280 | 3284 |
| `yu64_yuv_prog_64_filmscan1_gradient` | 3280 | 3284 |
| `ct_yuv_prog_64_filmscan1_gradient` | 3280 | 3284 |
| `yuy2_yuv_intl_64_filmscan1_gradient` | 3360 | 3364 |
| `yu64_yuv_intl_64_filmscan1_gradient` | 3360 | 3364 |

Two further rows in the hosted log audit (`yuy2_rgb` and the FilmScan 3 noise
row) lie after the local interruption point and were not reached in the local
failing launches.

### 3. Source bytes, fixture-row hashes and metadata extents

* For each of the six captured rows, `source_hash` was identical in all 24
  dump-copy launches and equal to the archived probe JSON's `source_hash` for
  that row (for example `a13b32dde7191100` for both YUY2 rows,
  `f62d2f59dad7bf00` for 2VUY and CT, `41860dde9d3fb200` for YU64). Source
  bytes were not the changing variable.
* Even at the pinned size, regenerated samples are not byte-identical run to
  run: across the 16 complete passing dump-copy launches the progressive
  fixture row produced **11 distinct `sample_hash` values** at 3284 bytes, and
  the interlaced row **11 distinct values** at 3364 bytes. Each committed
  fixture hash (`22e6e32f60daa579` progressive, `7aa6e151c0620073` interlaced)
  was reproduced in one of those 16 launches. This matches the probe's
  documented note that the upstream forward transform draws `rand()` noise.
* Metadata extent (byte offset of the first subband-size chunk) was 780 bytes
  for every progressive row and 776 bytes for every interlaced row, in all 24
  dump-copy launches, in the short launch and in the committed fixtures.

### 4. Where the 4 bytes are: the short launch against the fixtures

The one short dump-copy launch (`cap24`) was compared with the committed
`YUV422-p10-ch3-spatial-prog-f1-bands30-fmt-1.cfhd` (3284 bytes) and
`YUV422-p10-ch3-spatial-field-f1-bands30-fmt-1.cfhd` (3364 bytes), and with a
passing dump-copy launch for the other four rows. All six rows gave the same
structure:

* **Progressive header.** In the progressive fixture comparison the only
  difference outside the sample index table was at byte 99. The word count
  in `SAMPLE_SIZE` at byte 98 was `0x031B` (795 long words) in the short
  sample and `0x031C` (796) in the fixture. The second index entry starts
  at byte 12. Its low word at byte 14 held `0x0348` and `0x034C`
  respectively. Both lengths track the four-byte difference. The pinned
  interlaced fixture has different values at those offsets, `0x0330`
  for `SAMPLE_SIZE` and `0x0358` for the index entry.
* **Subband chunks.** Both samples contain 30 subband-size chunks. 29 of 30
  chunk lengths are equal; exactly **one** chunk length differs: the walker's
  chunk index 14, **48 bytes in the short launch against 52 bytes** (outer
  optional `CODEC_TAG_SUBBAND_SIZE` value 12 against 13). Its context tags are
  identical in both samples: `CHANNEL 1`, `WAVELET_LEVEL 2`, `BAND_NUMBER 1`,
  `BAND_CODING_FLAGS 1`, `BAND_WIDTH 8`, `BAND_HEIGHT 16`, `BAND_SUBBAND 4`,
  `BAND_ENCODING 3`, `BAND_QUANTIZATION 6`. Index 14 is the fourth
  highpass chunk of channel 1, fifth counting its lowpass at index 10.
  The inner `BAND_HEADER` tag (value 0) matches; the payload is not a prefix
  or suffix of the longer one (it differs from its first payload byte, chunk
  offset 8).
* **Packing formats.** In the short launch all six captured rows — YUY2,
  2VUY, YU64 and CT progressive, YUY2 and YU64 interlaced — showed the same
  single shortened chunk at index 14 (progressive 3280, interlaced 3360), and
  within one launch the 48-byte chunk bytes were identical across all six
  rows, as were the 52-byte chunk bytes in passing launches. The affected
  band's fragment is therefore independent of the input packing format in
  this sample.

### 5. Size variability across the 16 complete passing launches

The 16 complete passing dump-copy launches wrote the full regenerated probe
JSON (297 rows). Comparing `sample_bytes` row by row:

* **271 rows** had one constant size equal to the archived probe JSON.
* **20 rows** alternated between two sizes 4 bytes apart, in two
  launch-correlated groups:
  * 17 rows (all 64×64 FilmScan 2 and FilmScan 3 gradient rows of the YUV422
    axes plus `bgra_yuv_64_low_gradient`) were at the archived size in 6
    launches and 4 bytes larger in 10 launches: 3332/3336 for the FilmScan 2
    and 3 rows (`yuy2_yuv_intl_*` 3412/3416 and `yu64_yuv_intl_*`
    3416/3420 for the larger variants) and 3268/3272 for
    `bgra_yuv_64_low_gradient`.
  * 3 rows (`rg24_yuv_64_low_gradient`, `yuy2_yuv_gop2_64_low_gradient`,
    `yuy2_yuv_intl_gop2_64_low_gradient`) were 4 bytes larger in 2 of the 16
    launches.
* **6 small rows** (`bgra_rgb_48x48`, `bgra_rgba_48x48`,
  `yuy2_yuv_prog_48x48`, `yuy2_yuv_intl_48x48`, `yuy2_yuv_prog_32x32`,
  `yuy2_yuv_intl_32x32`) took 6 to 12 distinct sizes across the 16 launches
  (for example `yuy2_yuv_prog_32x32` spanned 3128 to 3252 bytes against a
  pinned 3216).

The seven pinned fixture rows (64×64 FilmScan 1) were at their pinned size in
every passing launch; the short event was a separate, rarer launch-level
condition. The one short dump-copy launch also sat in the "archived size"
class of the 17-row group, a class that six passing launches also occupied,
so no link between the two observations is established here.

## Interpretation and boundaries

The capture locates the shortfall: it is a container-length difference carried
by exactly one entropy band chunk (channel 1, level 2, band 1, 8×16, q6,
encoding 3, flags 1) in every affected row of that launch, with identical
source hashes and metadata extents. The same single-chunk shortening reproduces
the hosted `#828`/`#830` size failure signature (both fixture rows, −4 bytes).

Not established here:

* the causal stage or mechanism inside the frozen encoder; the capture only
  shows launch-level (process-level) correlation and does not attribute it;
* decoder output or pixel correctness for the short samples (the local short
  launches stopped at a later isolated-conversion row before the probe wrote
  its post-loop JSON, so no decoded-output comparison was recorded);
* the `0xc0000005` isolated-conversion class (17 of 65 launches);
* any other host, OS build, compiler or GPU lane.

Reproduction outline (portable): configure the default SDK lane with CMake and
Ninja in Release (`-DHYPERCINE_ENABLE_CUDA=OFF`), build the
`test_decode_phase3b0` target, and launch
`tests/test_decode_phase3b0.exe <fresh-results-dir> tests/fixtures/phase3b0 .`
repeatedly in fresh processes; watch stderr for
`FAIL: generated fixture ... bytes ... (pinned ...)`. For the byte-level
comparison apply the hook shown above in an uncommitted copy of the probe and
compare the captured `.cfhd` files with a tag-walk parser equivalent to
`WalkSample`.

No merge, Ready transition, release, production code, fixture, pin, gate or
frozen `upstream/` change is part of this receipt.
