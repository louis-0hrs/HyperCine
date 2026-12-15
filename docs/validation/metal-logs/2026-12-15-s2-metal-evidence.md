# S2 — Native Metal Release run on exact `main` (2026-12-15)

Evidence for Issue #7, slice S2. No source-code change.

## Test identity

- Tested commit: `78655aac22294a61b28abaf75c389a8b1d9bd0aa` (`origin/main`, 2026-12-15)
- Tree: `75073426f5f5cb88ece63414d2e85e4dab8bee30`
- External lane `HyperCine-7-s2-20261215` (fresh clone, `git checkout --detach origin/main`)
- Device: Apple M2 Pro, 16 GPU cores, Metal 4, arm64; macOS 26.5.2 (25F84); 16 GB RAM
- Toolchain: Apple clang 21.0.0 (`clang-2100.1.1.101`), CMake 3.31.5, Ninja, Python 3.9.6
- External decode: FFmpeg/ffprobe 7.0 (user-local install, `cfhd` decoder present)

## Commands and results

Configure (2026-12-15T08:34:59Z–08:35:01Z), exit 0:

```sh
cmake -S . -B build-metal -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_METAL=ON -DHYPERCINE_ENABLE_CUDA=OFF \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
```

Build, exit 0, 11 s wall time:

```sh
cmake --build build-metal --parallel 4
```

CTest, exit 0, 518 s wall time; **194/194 PASS, 0 FAIL, 0 SKIP**; `Total Test time (real) = 518.22 sec`:

```sh
ctest --test-dir build-metal -C Release --output-on-failure --no-tests=error
```

The CTest log contains no `Skipped`, `Not Run`, `Disabled`, or `Failed` test
lines; the only `failed` text is the summary `0 tests failed out of 194`.
Full-suite `gpu-required` label summary: 10 tests, 89.61 sec*proc. The
five-test targeted rerun below reports 5 tests, 59.22 sec*proc.

## GPU-required gates

All five required Metal gates ran on the real device (`Apple M2 Pro`) and passed.
A targeted verbose rerun of exactly these five tests also exited 0 (5/5 PASS,
59.23 s):

```sh
ctest --test-dir build-metal -C Release -V \
  -R '^(encoder_metal_session_packets|encoder_metal_profile_matrix|filmscan3_metal_required|filmscan3_metal_4k_encoder|filmscan3_metal_4k_ffmpeg_gate)$'
```

- `#72 encoder_metal_session_packets` — Passed (1.70 s full suite; 1.37 s verbose).
  Log: `Required Metal device: Apple M2 Pro`; `PASS unified Metal` at
  128x24, 256x256, 1280x720, 1920x1080, 2048x1080 and 3840x2160, plus
  `PASS six qualified geometries and two concurrent opposite-policy ordered sessions`.
- `#73 encoder_metal_profile_matrix` — Passed (16.28 s full suite; 15.93 s verbose).
  Log: `GPU_EXECUTION backend=metal wavelet_dispatches=6480 frames_executed=240`;
  `PASS metal profile matrix 6/6 cpu-vs-metal frames=20 sdk=not_compared`.
- `#74 filmscan3_metal_required` — Passed (8.51 s full suite; 8.17 s verbose).
  Log: `Required Metal device: Apple M2 Pro`; `Metal device: Apple M2 Pro;
  audited frames=104 levels=936`; `PASS exact full-storage planes, 3 wavelet
  levels, borders/prescale, packets, repeated encode/reset`.
- `#77 filmscan3_metal_4k_encoder` — Passed (7.45 s full suite; 7.11 s verbose).
  Log: `Required Metal device: Apple M2 Pro`; `PASS 4K frame 0: complete CFHD
  sample identical, 19829252 bytes, 30/30 coefficient hashes, 36 quant + 36 scale
  entries, limiter 4`; `PASS 16 consecutive 4K frames`.
- `#131 filmscan3_metal_4k_ffmpeg_gate` — Passed (27.14 s full suite; 26.63 s verbose).
  Log: `PASS 4K CPU/Metal comparison: 16 complete packets, state, 36 quant/scale
  and 30 bands`; `PASS positive 4K: encoder, 16 decoded frames, 3840x2160
  yuv422p10le, 33177600 bytes/frame`; `PASS 4K FFmpeg gate (required native
  Metal stage audit)`.

## Scope and limits

- These are CPU==Metal internal results on the listed SHA. The profile matrix
  reports `sdk=not_compared`; original Windows SDK/CUDA corpus parity remains
  Issue #23 work and is not claimed here.
- The external decode used the local FFmpeg/ffprobe 7.0 build, not the n8.0 build
  named in older evidence.
- Raw logs remain outside the repository, in the lane's evidence directory
  `hypercine-7-s2-evidence-20261215` (not committed to Git): `configure.log`,
  `build.log`, `ctest-release.log`, `ctest-metal-required-verbose.log`.
- Production admission is unchanged: Metal remains FilmScan3-only.
