# Apple M2 Pro research archive

## 22 December 2026 · native 10-bit 4:2:2

The [public extract](evidence/m2-pro-20261222.json) contains the observations needed to recalculate the tables. Its LF-normalized SHA-256 is `c908e3339b6c57a30d1ad5e9bad7f06a9382c7a9201c59139e6ffd43e6bd8642`. The archived source revision is `606734523c8e11b15712e948b1f5066bfb18088b`, tree `63ba3356fdaf73248f4614040d65c60f180b70d5`.

The original manifests were checked against 26 speed files, 41 quality files and 47 extension files. The extract retains those manifest hashes, binary and source hashes, ordered frame hashes and the hash of each original quality result. It omits original paths, media, binaries and private runner details. Public checks reproduce the arithmetic and verify the extract. Independent verification of the private originals or a new hardware run requires additional access.

- [4K speed](m2-speed.md) uses 128 batch entries. Boundary A measures native CPU CFHD encode with diagnostic coefficient hashing off, or VideoToolbox ProRes hardware encode and separate hardware decode. The latter requires both hardware flags. Boundary C includes container write and readback with verification. It establishes no hardware selection. Trial zero is a six-frame warmup. Each of four measured trials uses one 24-frame batch, except native VideoToolbox which uses four. Divide completed frames by summed duration per trial and take the median of four rates. The [speed receipt](https://github.com/louis-0hrs/HyperCine/issues/45#issuecomment-8004994912) identifies the native scope.
- [1080p30 quality](m2-quality.md) uses 40 original rows. The [quality receipt](https://github.com/louis-0hrs/HyperCine/issues/39#issuecomment-7948804283) records the verified P210 repack, 66 synthetic frames, BT.709 limited input and planar 10-bit readback. Smoke has 30 frames. Fine texture, gradient and mixed have 12 each. Payload Mbit/s is the sum of packet bytes times 240 divided by frame count and one million. Per-plane PSNR uses total squared error, peak 1023 and the full plane sample count. Chroma has half as many samples as luma. SSIM is the archived mean using disjoint 8×8 blocks. No cross-codec quality equivalence is assumed.

## Experimental · BGRA8 FilmScan 1

The [Metal study](https://github.com/louis-0hrs/HyperCine/issues/45#issuecomment-8024483036) used base `bbe8ad5a60f1f9a36f9bee1b1f0e01c9bd250929` with a local 35-line benchmark change. This is a separate historical report from an unmerged build. The input was 3840×2160 BGRA8 with seed `0x1337beef`. CPU and Metal alternated order. The first four frames per scenario were excluded. The report records 112/112 matching packets and no cross-mode hash, size or rate-limiter differences. DiagnosticOff timings below are median and nearest-rank p95 in milliseconds.

| Scenario | Metal median / p95 | CPU median / p95 |
| --- | --- | --- |
| FlatMidGray | 16.07 / 17.23 | 39.49 / 40.28 |
| HorizontalGradient | 16.90 / 17.86 | 39.99 / 41.42 |
| DeterministicNoise | 95.96 / 96.13 | 118.32 / 118.40 |
| Mixed | 18.03 / 61.26 | 40.39 / 83.45 |

The [later optimization draft](https://github.com/louis-0hrs/HyperCine/pull/736) remains a separate research item. These figures apply only to the measured build and BGRA input.
