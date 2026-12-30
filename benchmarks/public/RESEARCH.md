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

## 29 December 2026 · Apple M2 Pro CPU sessions

[Paired results](neon-sessions.md) · [All 48 rows](neon-sessions.csv) · [Source CSV](../results/macos_neon_sessions_20261229.csv) · [Measurement and reproduction](../../docs/validation/NEON_SESSIONS_20261229.md)

The [#827 study](https://github.com/louis-0hrs/HyperCine/pull/827) measured the codec at `6bf75e2ba50d20efe3f81acffce8ffce4e281085` plus the two benchmark files pinned in its report. The later publication commit `6071a8c2ab2762523ab720809a3028b8d46e4e2e` contains those files and the aggregate CSV. The session harness header has SHA-256 `b727cf1834efeb49d6c6830b5e34fe65d2137fb326891962817fca261485a28b`. The measured Release executable has SHA-256 `38a3ed641fd671bf58e09c3b8a4fdff76971225e92db28e72bd4ac0ca49a9420`.

Each process ran 12 combinations of geometry and quality. Within each, the scalar and NEON paths selected both CG709 and forward wavelets. Both used the same arm64 NEON block quantizer and host writer. The benchmark checked the selected wavelet dispatches and compared packets, tables and state before reporting. A trace digest covers 36 ordered packet fingerprints including warmup. It identifies the original sequence for replay. It cannot establish independent pixel accuracy.

One caller timed synchronous BGRA8 encode calls with default workers. The state persisted over four warmup frames and 32 measured frames, cycling through four synthetic patterns. The timed interval includes the selected coefficient diagnostics, conversion, wavelets, quantization, entropy, framing and state update. Setup, generation and comparison were outside the timer. FPS uses 96 calls divided by their summed time across three processes. Median uses the midpoint and p95 uses nearest rank. Peak RSS is the maximum across the processes with all modes present. It cannot be attributed to an individual mode.

The adapter reads the existing aggregate directly and pins its LF-normalized SHA-256 `3eac0fce162464f5b121d2216a171ec21b9964f0b4479d06ce791d0866bbbeda`. It validates each window and mode, four equal traces per geometry and quality, 12 distinct trace groups, latency order and a common feasible rate for the independently rounded FPS, MP/s and mean ms. The CSV preserves all original fields and adds a comparison class. Each geometry, profile and coefficient policy has its own class, giving 24 scalar/NEON pairs. The table keeps reported outliers.

The three original reports were checked privately against their published digests and reproduced the 48 rows. Public verification starts at the aggregate. Three processes, a short synthetic sequence, no input-frame hashes and no independent decode of the timed packets keep this in research. Comparisons are limited to the paired CPU runs within each geometry, quality and diagnostics setting. This import adds no new hardware measurement.

## 28 December 2026 · Apple M2 Pro 4K encode, repeated Metal study

The [evidence copy](evidence/macos-metal-20261228.json) is the artifact added by the draft PR #808 (`docs(metal): measure 4K encoder timing and memory across nine runs`) at the time this database was extended. Its LF-normalized SHA-256 is `117664df91bd7c2582ac1ad19c9d389f5bac84188eeda603dcc8c5609461f1bc`. The artifact names measured source commit `c40761c08c0f94d2ee0a9fa33b27e655fef0cec6`, tree `8ba3c8668e9ed4bdd2122a2f53067ac06395cec6`; both match `main` at import time. The receipt's `benchmark_cpp_sha256` matches `benchmarks/benchmark_metal_p2.cpp` at that source commit. The receipt's `benchmark_codec_sha256` is not a tracked source blob and was not bound to a source file during import.

The study used one Apple M2 Pro, macOS 26.5.2 arm64, AppleClang 21.0.0.21000101, CMake 3.31.5 and Ninja, Release. It ran three orders of serial, overlap and hash-off passes (nine runs in total) over synthetic BGRA inputs. All 1,704 CPU/Metal packet pairs matched, including 1,008 at 3840×2160. The standalone build passed 270/270 tests with no skips. The four UHD pattern rows are imported into [metal-4k.md](metal-4k.md); the hash-off and overlap-slot receipts are kept in [metal-4k-controls.md](metal-4k-controls.md) under their own classes. The receipt also carries five 1080p scenarios (ids 0–4, from the same benchmark binary); the projection validates their geometry, pattern, frame and warm window, ordered hash digests and CPU/Metal rates against the receipt, but they are not exported to the 4K table. Warm statistics exclude frames 0 through 3. FPS is recalculated from the warm mean and checked against the receipt; MP/s uses the recorded geometry.

Limits: this is a research artifact from a PR that was still open at import time, not a qualified record and not a cross-device ranking. It covers one host, one device, synthetic content and local regression measurements. The overlap slot is not single-frame end-to-end latency. The receipt's own older historical P5 table in `docs/MACOS_METAL_4K_P5.md` was not imported because its exact local measurement commit was never recorded; the 28 December artifact supplies that missing pin.

## 25 December 2026 · Tesla M4 kernel-only forward wavelet pyramid

The [evidence copy](evidence/tesla-m4-20261225.json) is an exact copy of the merged receipt `docs/validation/ISSUE34_S7_MEDIA_MEASUREMENT_20261225.json` from code commit `2eb642b5b3181f2a78bab681e08b8b7683fa9c8f` (tree `f85484f3f442a7842730ad46ba4f58285c68afb2`) and receipt commit `f242e842`; those commits are in `main`. Its LF-normalized SHA-256 is `b6da900896977d7b629485e7a589ba387277348b70ab9cdd9424eee2183fa861`.

The host was Windows 11 x86_64, AMD EPYC 7601 (16 hardware threads), MSVC 19.44.35229.0, CMake 3.31.12, CUDA 12.8.93. The device was an NVIDIA Tesla M4, compute capability 5.2, 8 multiprocessors, 3,953,131,520 bytes of global memory. The operation was a three-level, three-channel 2-6 forward wavelet pyramid, int16, prescale zero, identity quantization. It is kernel-only: no entropy, framing, packet creation or decode. CUDA `total_ms` is host wall time around `HyperCine_GpuSlotLaunch(async=1)` plus `HyperCine_GpuSlotSync`; the CPU path is the scalar reference pyramid. The 12 rows in [wavelet-kernel.md](wavelet-kernel.md) cover four geometries and three separate contracts: CUDA pinned, CUDA pageable and host CPU scalar. Host and device lanes stay separate, as do pinned and pageable memory paths. The harness's `Selected` value is context from its own measured selection, not a cross-device ranking.

Limits: single-host harness measurements on one Tesla M4. Not a product performance claim, original-SDK parity, VC-5 conformance or Linux/Metal evidence. `wait_ms` is a host measurement and is not additive with the event spans.

## Not imported

The following candidates were checked and left out to avoid padding the database with incomparable or incomplete evidence:

- **Decode Phase 3B-0 (`benchmarks/results/decode_phase3b0_*.json`, merged with #16).** Capability, profile and bitstream surveys; no timing table, so it is not a throughput record. It remains decode-only capability evidence.
- **Decode Phase 3B-2R (#795, open).** FIELDPLUS/GOP-2 reference model and correctness fixtures; no encoder/decode timing table.
- **Metal profile matrix (#805, open).** Packet, quantizer, coefficient-hash and dispatch-equality checks for six profiles at 1080p and 4K; no wall-clock timing table.
- **CPU wavelet SIMD #75 S1–S5 (`docs/validation/CPU_WAVELET_SIMD_75_*.md`, merged).** Source-bound microbenchmark documentation for Windows scalar/AVX2 stages and session profiling, but the documents explicitly decline a performance claim because the shared VM's run-to-run spread is large. They are markdown receipts rather than a reviewed machine-readable projection. The older `benchmarks/results/cpu_wavelet_simd_windows*.json` files pre-date #558 and are isolated-kernel microbenchmarks, not end-to-end encode records.
- **Quality matrix (`docs/validation/ISSUE383_HYPERCINE_QUALITY_MATRIX_20261227.json`).** Quality/control measurements, no throughput contract; it stays a separate quality study.
- **Metal workspace and memory receipts (`docs/validation/metal-4k-workspace-20261223.json` and the memory rows in the P5 report).** Memory accounting only. They are not encode throughput tables and the P5 historical timings lack the exact local measurement commit.
- **Older Phase 3A.1/3A.2 benchmark archives.** Superseded by the qualified Phase 3A.2c artifact already imported; the database does not duplicate superseded records.
