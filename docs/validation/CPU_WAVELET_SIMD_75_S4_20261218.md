# #75 S4 — Worker- und Affinitaetsmatrix je Roh-Stage (nur vCPU-Ebene)

Datum: 2026-12-18. Lane: Windows x86_64 CPU/Python, scheduled `wochentags` run.
Slice: nur **S4** aus dem Slice-Plan vom 2026-12-13 auf
[#75](https://github.com/louis-0hrs/HyperCine/issues/75). Gestapelt auf dem
unveraenderten Draft [#619](https://github.com/louis-0hrs/HyperCine/pull/619)
(S3). Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, kein Merge, kein
Ready-Flip, kein Release.

## Identitaeten und Umfang

- Basis: S3-Head `02a60a5da56d30435c82142f52d49c4f82bf696d`,
  Tree `79b50fb609d706e9a9f4518100ecfc28ac577a8c` (Draft #619, Branch
  `measure/issue75-s3-4k-strips-20261217`); Parent S2-Head
  `d5e016c4a859747b3da2b53f2361c9db4024acd4`,
  Tree `0387c231ab4bca8f13c2eafc16f194d499c03d40` (Draft #615);
  Stack-Basis S1-Head `215e928255bbc5f2fdc367257f2dd5169825f011`,
  Tree `605c49c5f4a2ca45c853b13199e1eccbdeec97bc` (Draft #613).
- S3-Code-Commit `1f8418004b1d8b0757ca0ae79c2affea6bab4f3d`,
  Tree `aebb4e6021bffa90e021bd11840fbd6f82fb0af4`; S3-Receipt-Commit
  `02a60a5`; `benchmarks/benchmark_wavelet_simd.cpp` auf diesem Stand
  Blob `7c34c2014b364a4b76659dfbda7d177f2610fbe4`, SHA-256
  `87113a3077fca58963e8063791164e23a24d35039369fe5756e9a0fd1f775024`
  (identisch mit dem S3-Code-Commit; in diesem Slice unveraendert).
- Aktuelles `origin/main` bei Beginn des Slices:
  `1828a469b77b46e8c9a7926b8b00c1eb51a74168`,
  Tree `38a3986eefa24032e77c56da64184031aa315513`.
- S4-Branch: `measure/issue75-s4-worker-affinity-20261218`. Dieser Slice
  fuegt **nur ein Dokument** hinzu:
  `docs/validation/CPU_WAVELET_SIMD_75_S4_20261218.md`. Keine Aenderung an
  `src/`, `include/`, `upstream/`, `benchmarks/`, `tests/`, CMake/CTest,
  Workflows oder Corpus; `git diff 02a60a5d..HEAD -- src include upstream`
  ist leer (0 Bytes), `git status --porcelain upstream/` ist leer.
- S1 Draft #613, S2 Draft #615, S3 Draft #619 und die Slices S5/S6 bleiben
  ausserhalb dieses Slices und werden nicht editiert.

## Host, Konfiguration und fokussierte Tests

Host: Windows 11 Pro x86_64 Gast (VM), Build 10.0.26100, AMD EPYC 7601
32-Core Processor, **16 logische Threads**; AVX2 vorhanden, AVX-512 nicht
vorhanden (keine ISA-3-Zeile); MSVC 19.44.35229.0, CMake/CTest 3.31.12,
Ninja 1.13.2, Python 3.12.10, FFmpeg 9.0.2 essentials.
Provenance: **`VM_GUEST_TOPOLOGY_ONLY`** — die VM meldet 16 logische
Threads; daraus wird keine Aussage ueber physische Sockets, NUMA-Nodes,
CCX-Domaenen, L3-Partitionierung oder vCPU-zu-pCPU-/Memory-Node-Placement
abgeleitet. Clocks/Power OS-verwaltet.

Konfiguration: Ninja Release, Standalone ON, Upstream OFF, Tests ON,
Benchmarks ON, CUDA/Metal/Vulkan OFF, `CMAKE_EXPORT_COMPILE_COMMANDS=ON`,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`.

```sh
cmake -S . -B <build> -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DHYPERCINE_FFMPEG_EXECUTABLE=<ffmpeg> \
  -DHYPERCINE_FFPROBE_EXECUTABLE=<ffprobe>
cmake --build <build> --parallel 8 --target benchmark_wavelet_simd \
  test_wavelet_simd test_wavelet_simd_packets
```

Configure Exit 0; Build Exit 0 (27 Ninja-Schritte);
`benchmark_wavelet_simd.exe` SHA-256
`627a11f7aac527bd178909369d9bfd9bea22d35767386f38770af5e323f67e24`.
Fokussierte Tests auf demselben Quellstand:

```sh
ctest --test-dir <build> -C Release -R '^wavelet_simd' --output-on-failure
```

Ergebnis: **2/2 PASS**, Exit 0 — `wavelet_simd_exact` 19.22 s,
`wavelet_simd_packets` 7.60 s (27.03 s gesamt), 0 Failure, 0 Skip. Der
eingefrorene erste Frame `tests/fixtures/macos-filmscan3/flat.cfhd` und die
16 geordneten AVX2-Frames gegen Scalar bleiben unveraendert. Ein voller
strict standalone gate wurde fuer diesen Dokument-only-Slice nicht neu
gefahren; S3 nennt 190/190 auf dem Code-Commit `1f84180` (S5 ist der
Gate-Slice).

## Messverfahren

- `benchmark_wavelet_simd <workers> 1`: Seed `0x1337BEEF`, 3 Warmups,
  31 getimte Frames je Roh-Stage (horizontal/vertical), 16 Frames je
  `test_injected_fs3_session`, `strips=1` (Default). Je Konfiguration zwei
  komplette, sequenzielle Laeufe; die Tabellen zeigen das Mittel der beiden
  Lauf-Mediane (in Klammern: Lauf-1-Median–Lauf-2-Median). Rohlogs bleiben
  lokal ausserhalb von Git.
- Worker-Matrix (ungepinnt): `workers` 1/2/4/8/12/16. Der Benchmark erzeugt
  den Worker-Pool einmal vor den Warmups; die getimten Aufrufe teilen die
  Zeilen-/Spaltenextente ueber die Worker und enthalten Dispatch/Wait.
- **Affinitaet (Windows-Ersatz fuer das geplante `taskset -c 0-11`):** Ein
  Wrapper setzt vor dem Start des Benchmarks die Prozess-Affinitaetsmaske mit
  `SetProcessAffinityMask`; das Kind erbt die Maske des Parents. Gelesen mit
  `GetProcessAffinityMask` (Werte in Hex): Systemmaske `0xffff` (16 logische
  Prozessoren); ungepinnt Parent/Kind `0xffff`/`0xffff`; gepinnt Request
  `0xfff` (erste 12 logische Prozessoren), Parent `0xfff`, Kind `0xfff`;
  nach jedem Lauf Rueckstellung auf `0xffff`. Keine Host-/VM-Einstellung, kein
  `numactl`-Aequivalent, nichts dauerhaft veraendert.

## Worker-Matrix (ungepinnt): Stage-Median in ms

Mittel der beiden Lauf-Mediane, in Klammern `Lauf1–Lauf2` (ms).

| ISA | Stage | Geometrie | w=1 | w=2 | w=4 | w=8 | w=12 | w=16 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 Scalar | horizontal | 1920x1080 | 12.500 (12.313–12.687) | 7.257 (7.084–7.430) | 4.014 (4.030–3.998) | 4.795 (4.779–4.812) | 3.439 (3.287–3.591) | 3.254 (3.043–3.464) |
| 1 Scalar | horizontal | 3840x2160 | 51.292 (49.289–53.296) | 27.351 (27.226–27.475) | 13.937 (13.682–14.191) | 8.012 (8.022–8.001) | 6.764 (6.312–7.216) | 6.452 (6.979–5.925) |
| 1 Scalar | vertical | 1920x1080 | 18.607 (18.081–19.132) | 10.333 (10.412–10.254) | 5.933 (5.573–6.293) | 4.334 (3.687–4.982) | 3.836 (3.039–4.632) | 3.416 (3.099–3.733) |
| 1 Scalar | vertical | 3840x2160 | 77.460 (76.737–78.184) | 39.591 (39.700–39.483) | 21.164 (21.426–20.901) | 11.571 (11.478–11.663) | 9.304 (8.394–10.214) | 8.696 (9.486–7.907) |
| 2 AVX2 | horizontal | 1920x1080 | 0.918 (0.909–0.926) | 1.600 (1.546–1.655) | 1.256 (1.319–1.193) | 1.080 (0.894–1.267) | 0.933 (0.880–0.985) | 1.163 (1.143–1.183) |
| 2 AVX2 | horizontal | 3840x2160 | 3.921 (3.853–3.989) | 3.185 (3.076–3.294) | 2.402 (2.794–2.010) | 2.254 (2.089–2.418) | 2.092 (2.027–2.158) | 2.204 (2.202–2.206) |
| 2 AVX2 | vertical | 1920x1080 | 1.135 (1.038–1.231) | 1.488 (1.306–1.669) | 1.473 (1.402–1.544) | 1.189 (1.034–1.343) | 1.201 (1.177–1.224) | 1.401 (1.363–1.438) |
| 2 AVX2 | vertical | 3840x2160 | 4.423 (4.275–4.571) | 4.740 (4.178–5.301) | 4.227 (4.296–4.158) | 4.092 (3.974–4.211) | 4.261 (4.242–4.281) | 4.331 (4.326–4.337) |

### Relative Aenderung gegen `workers=1` (Mittel der beiden Lauf-Mediane)

| ISA | Stage | Geometrie | w=2 | w=4 | w=8 | w=12 | w=16 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 Scalar | horizontal | 1920x1080 | -41.9 % | -67.9 % | -61.6 % | -72.5 % | -74.0 % |
| 1 Scalar | horizontal | 3840x2160 | -46.7 % | -72.8 % | -84.4 % | -86.8 % | -87.4 % |
| 1 Scalar | vertical | 1920x1080 | -44.5 % | -68.1 % | -76.7 % | -79.4 % | -81.6 % |
| 1 Scalar | vertical | 3840x2160 | -48.9 % | -72.7 % | -85.1 % | -88.0 % | -88.8 % |
| 2 AVX2 | horizontal | 1920x1080 | +74.4 % | +36.9 % | +17.7 % | +1.6 % | +26.7 % |
| 2 AVX2 | horizontal | 3840x2160 | -18.8 % | -38.7 % | -42.5 % | -46.6 % | -43.8 % |
| 2 AVX2 | vertical | 1920x1080 | +31.1 % | +29.8 % | +4.8 % | +5.8 % | +23.4 % |
| 2 AVX2 | vertical | 3840x2160 | +7.2 % | -4.4 % | -7.5 % | -3.7 % | -2.1 % |

### Worker-Auslastung (Mittel der beiden Laeufe)

`worker_utilization` = mittlere Worker-Busy-Zeit / (workers * Median);
`threads_created` war in allen Stage-Zeilen gleich `workers` (0 bei w=1).

| ISA | Stage | Geometrie | w=1 | w=4 | w=8 | w=12 | w=16 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 Scalar | horizontal | 1920x1080 | 0.991 | 0.838 | 0.416 | 0.431 | 0.408 |
| 1 Scalar | horizontal | 3840x2160 | 0.999 | 0.918 | 0.835 | 0.709 | 0.546 |
| 1 Scalar | vertical | 1920x1080 | 0.996 | 0.856 | 0.631 | 0.542 | 0.451 |
| 1 Scalar | vertical | 3840x2160 | 0.999 | 0.903 | 0.871 | 0.783 | 0.642 |
| 2 AVX2 | horizontal | 1920x1080 | 0.923 | 0.294 | 0.169 | 0.132 | 0.090 |
| 2 AVX2 | horizontal | 3840x2160 | 0.982 | 0.644 | 0.492 | 0.425 | 0.377 |
| 2 AVX2 | vertical | 1920x1080 | 0.942 | 0.480 | 0.366 | 0.294 | 0.194 |
| 2 AVX2 | vertical | 3840x2160 | 0.984 | 0.757 | 0.685 | 0.627 | 0.612 |

## FS3-Session-Zeile (ungepinnt)

Die Session-Zeile ist der test-injizierte `FilmScan3Encoder`-Pfad, kein
Produktions-Dispatch. `threads_created=0` in allen Zeilen; der `workers`-Wert
aendert die serielle Session-Messung nicht.

| ISA | Workers | run1 ms | run2 ms | Mittel ms | stage_total run1/run2 ms | threads | identity_checks |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 Scalar | 1 | 240.357 | 237.654 | 239.005 | 236.369/233.326 | 0/0 | 19/19 |
| 1 Scalar | 2 | 231.642 | 221.170 | 226.406 | 227.446/217.078 | 0/0 | 19/19 |
| 1 Scalar | 4 | 243.415 | 219.037 | 231.226 | 238.368/215.400 | 0/0 | 19/19 |
| 1 Scalar | 8 | 242.304 | 231.791 | 237.048 | 237.367/226.589 | 0/0 | 19/19 |
| 1 Scalar | 12 | 216.598 | 210.682 | 213.640 | 212.472/206.134 | 0/0 | 19/19 |
| 1 Scalar | 16 | 223.589 | 221.557 | 222.573 | 219.099/217.574 | 0/0 | 19/19 |
| 2 AVX2 | 1 | 187.796 | 187.181 | 187.488 | 183.574/183.376 | 0/0 | 19/19 |
| 2 AVX2 | 2 | 187.103 | 186.097 | 186.600 | 182.623/182.163 | 0/0 | 19/19 |
| 2 AVX2 | 4 | 190.217 | 181.084 | 185.651 | 185.687/177.235 | 0/0 | 19/19 |
| 2 AVX2 | 8 | 177.137 | 190.343 | 183.740 | 172.624/185.685 | 0/0 | 19/19 |
| 2 AVX2 | 12 | 189.022 | 180.935 | 184.978 | 185.360/176.527 | 0/0 | 19/19 |
| 2 AVX2 | 16 | 177.584 | 179.368 | 178.476 | 173.814/175.695 | 0/0 | 19/19 |

In allen 28 Session-Zeilen (14 Laeufe x 2 ISAs): `identity_checks=19`,
`first_timed_bytes=1817320`,
`first_timed_coefficient_hash="56b3d8419c5893ea"`,
`stage_explained_ratio` 0.974525–0.983408. Die Session-Instrumentierung ist
gegenueber S2 unveraendert.

## Affinitaet bei `workers=12`: ungepinnt vs. gepinnt (`0xfff`)

Mittel der beiden Lauf-Mediane, in Klammern `Lauf1–Lauf2` (ms).

| ISA | Stage | Geometrie | ungepinnt (0xffff) | gepinnt (0xfff) | Delta Mittel |
| --- | --- | --- | --- | --- | --- |
| 1 Scalar | horizontal | 1920x1080 | 3.439 (3.287–3.591) | 3.016 (2.647–3.385) | -12.3 % |
| 1 Scalar | horizontal | 3840x2160 | 6.764 (6.312–7.216) | 5.747 (5.431–6.062) | -15.0 % |
| 1 Scalar | vertical | 1920x1080 | 3.836 (3.039–4.632) | 2.870 (2.549–3.191) | -25.2 % |
| 1 Scalar | vertical | 3840x2160 | 9.304 (8.394–10.214) | 9.246 (10.214–8.277) | -0.6 % |
| 1 Scalar | test_injected_fs3_session | 1920x1080 | 213.640 (216.598–210.682) | 216.703 (215.244–218.162) | +1.4 % |
| 2 AVX2 | horizontal | 1920x1080 | 0.933 (0.880–0.985) | 0.993 (1.011–0.975) | +6.5 % |
| 2 AVX2 | horizontal | 3840x2160 | 2.092 (2.027–2.158) | 2.065 (2.187–1.942) | -1.3 % |
| 2 AVX2 | vertical | 1920x1080 | 1.201 (1.177–1.224) | 1.262 (1.304–1.220) | +5.1 % |
| 2 AVX2 | vertical | 3840x2160 | 4.261 (4.242–4.281) | 4.430 (4.233–4.628) | +4.0 % |
| 2 AVX2 | test_injected_fs3_session | 1920x1080 | 184.978 (189.022–180.935) | 182.536 (187.247–177.826) | -1.3 % |

## Identitaet: Hashes, Canaries, Session, Masken

- **FNV-64-Ausgabehashes (Low+High, aktive Region):**
  - 1080p horizontal `b08f898ce432e154`; 1080p vertikal `9ec2005f5ab44343`;
  - 4K horizontal `49090cba5c36a7f4`; 4K vertikal `929944c2751b3c4a`.
  Jeder Hash ist identisch ueber ISA 1/2, `workers` 1..16, ungepinnt/gepinnt
  und beide Laeufe (112 Stage-Zeilen = 14 Laeufe x 8) und entspricht den
  S3-Werten. Alle 112 Stage-Zeilen tragen `strip_reference_match:1` und
  `strip_canaries_intact:1`; alle 14 Laeufe enden mit Exit 0 und leerem
  stderr (0 Bytes).
- **Affinitaets-Readback:** Systemmaske `0xffff`; ungepinnt Kind `0xffff`,
  gepinnt Kind `0xfff`; nach jedem Lauf Parent wieder `0xffff` (Manifest
  unten). Der gepinnte Lauf setzt die Maske auf die ersten 12 von 16 logischen
  Prozessoren; das ist nur eine vCPU-Maske, keine Socket-/NUMA-Aussage.

### Lauf-Manifest (Rohlogs lokal ausserhalb von Git)

| Lauf | Kind-Maske | Wand s | stdout SHA-256 |
| --- | --- | --- | --- |
| unpinned-w1-run1 | `0xffff` | 23.859 | `77c6f5940206e1008fc79108a39e3ae49db0756596e53fcfaf1655fe51307087` |
| unpinned-w1-run2 | `0xffff` | 24.787 | `0ac237ee6fb727da52b834dd551cba5f527cb551bb8cdb4f9e754561d68e6fc6` |
| unpinned-w2-run1 | `0xffff` | 21.556 | `0e190a2f901e5809fe0fbe700530c6da811a6a726d23d5bc93f52d08812808ef` |
| unpinned-w2-run2 | `0xffff` | 21.534 | `6b88da7a81c6fee73b658946f0d5b0944bebebc72da10afa0d8e8d0ffa3058c3` |
| unpinned-w4-run1 | `0xffff` | 20.777 | `d97bcd14d1194c885ef1a7f8aa93ab1e35e70610f0ceefcef1c62e957bbddc38` |
| unpinned-w4-run2 | `0xffff` | 19.684 | `8a8639c91b712fb38cc8cb292d6e1b887577e3d11bd4261c63c41d5c4e0d54c0` |
| unpinned-w8-run1 | `0xffff` | 19.218 | `ceb1bd432c790d1ff057c943d0924016eb2f2b0b1cb54e8263ebeb1bed13ab0a` |
| unpinned-w8-run2 | `0xffff` | 19.673 | `4fd10bc319ae1f480b8f8595236f5d49bf247aa22839b56a0af953e04909f846` |
| unpinned-w12-run1 | `0xffff` | 18.867 | `00e71d70bedbecd85ef7fca5dcbdcc50611a5e342b7412f179d2cb69c6982c1a` |
| unpinned-w12-run2 | `0xffff` | 18.474 | `f4b2d7714f3c6058c36957cc34366388d0ecfd79c4b5430af7019e1ddbb18b58` |
| unpinned-w16-run1 | `0xffff` | 20.598 | `2a3110a87acdce436b5c3093160f4b75bb3fb9b928d48cedae325b7808948c45` |
| unpinned-w16-run2 | `0xffff` | 18.896 | `f3e0636a9a5f27cd0fcc608529ce5cba3c06bd9628fdced45ba548ceb9d3108f` |
| pinned12-w12-run1 | `0xfff` | 18.886 | `aa5bc9600dd9e12d0f91be73b360577acd7503676ccf25078140d7c9bc176879` |
| pinned12-w12-run2 | `0xfff` | 18.451 | `0c899495dd97fb0571fbde2cdc8ee27f6676b510e7dc590004e29ff61f2b9e0e` |

## Einordnung

- **Scalar skaliert mit Workern, mit abnehmender Auslastung:** 1080p
  horizontal 12.500 → 3.254 ms (w=16, −74.0 %); 4K horizontal 51.292 →
  6.452 ms (−87.4 %); 1080p vertikal 18.607 → 3.416 ms (−81.6 %); 4K
  vertikal 77.460 → 8.696 ms (−88.8 %). Der Gewinn
  konzentriert sich auf 4–12 Worker; w=16 ist gegenueber w=12 flach bzw.
  leicht schlechter. 1080p horizontal ist nicht monoton (w=4 4.014 ms,
  w=8 4.795 ms, w=12 3.439 ms, w=16 3.254 ms) — die kleinen Geometrien
  kippen frueher als 4K. Die Worker-Auslastung faellt bei Scalar 4K
  horizontal von 0.999 (w=1) auf 0.835 (w=8), 0.709 (w=12) und 0.546 (w=16);
  bei 1080p horizontal von 0.991 auf 0.408 (w=16). Die absolute Zeit
  sinkt trotzdem, weil die Restarbeit pro Worker kleiner wird.
- **AVX2 skaliert fast nicht mit Workern:** 1080p horizontal ist bei
  w=2..16 gleich oder schlechter als w=1 (w=2 +74.4 %, w=4 +36.9 %,
  w=8 +17.7 %, w=12 +1.6 %, w=16 +26.7 %); 1080p vertikal ebenso
  (+31.1/+29.8/+4.8/+5.8/+23.4 %). 4K horizontal gewinnt — 3.921 →
  2.402 ms (w=4, −38.7 %) → 2.092 ms (w=12, −46.6 %) → 2.204 ms (w=16,
  −43.8 %) — bei Auslastung 0.425 (w=12). 4K vertikal ist innerhalb der
  VM-Streuung flach (4.423 ms w=1; 4.092 ms w=8, −7.5 %; 4.261 ms w=12,
  −3.7 %; Bereiche ueberlappen ab w=4). Die Worker-Auslastung bei AVX2
  1080p horizontal fällt auf 0.132 (w=12) bzw. 0.090 (w=16); Dispatch/Wait
  dominiert dort.
- **FS3-Session bleibt seriell:** `threads_created=0`; die Mittel liegen
  bei Scalar 213.640–239.005 ms und AVX2 178.476–187.488 ms ueber
  `workers` 1..16 und bewegen sich in derselben VM-Streuung wie S2
  (dort 202.819–225.716 ms Scalar, 180.973–198.564 ms AVX2). Der Worker-
  Parameter aendert die Session nicht.
- **Affinitaet ist auf diesem Host nicht von der VM-Streuung trennbar:**
  Bei `workers=12` liegen die Deltas gepinnt gegen ungepinnt zwischen
  −25.2 % und +6.5 % (Scalar: −12.3/−15.0/−25.2/−0.6 %; AVX2:
  +6.5/−1.3/+5.1/+4.0 %; Session: +1.4/−1.3 %). Die Bereiche der beiden
  Laeufe ueberlappen oder beruehren sich, und die Lauf-zu-Lauf-Streuung
  (z. B. Scalar 4K vertikal ungepinnt 8.394–10.214 ms gegen gepinnt
  8.277–10.214 ms) ist von derselben Groessenordnung. Mit nur zwei Laeufen
  je Konfiguration wird daraus **keine** Affinitaetswirkung abgeleitet; das
  Abbruchkriterium „Pinning verschiebt die Absolutzahlen nur innerhalb der
  bekannten Drift" wird als erfuellt gemeldet, und zwar ohne
  NUMA-/Socket-/CCX-/L3-Deutung. Die Maske `0xfff` wurde nur als vCPU-Maske
  am Prozess/Kind nachgewiesen.
- **Vergleich zur Linux-Baseline:** Die 12-13-Linux-Werte (48 vCPU, z. B. 4K
  46.559/57.374 ms Scalar w=1 und 74.520 ms Session) bleiben zitierte
  Baseline; dieser Windows-VM-Host hat 16 LP und wird nicht als
  Geschwindigkeitsvergleich oder Worker-Deckel-Aussage verwendet. Ein
  8.0×-Deckel wird hier nicht gemessen.

## Abgrenzung / NOT_RUN

- Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, keine Aenderung an
  [#69](https://github.com/louis-0hrs/HyperCine/issues/69), keine neuen
  Qualitaets-, Profil- oder Bit-Exaktheitsbehauptungen ueber die vorhandenen
  Tests hinaus.
- NOT_RUN: Linux-x86_64-Ausfuehrung mit `taskset -c 0-11`; macOS; ARM64 NEON;
  Xeon-v4/v2 Bare Metal; physische Sockets/NUMA-Nodes/CCX/L3; AVX-512;
  `workers` 24/48; Streifen 2/4 oder anderer Streifencount zusammen mit der
  Worker-Matrix; S3-Streifengeometrie selbst (#619); S5-Gate-Begleitung;
  S6-Bare-Metal-Handoff; CUDA/Metal/Vulkan; Upstream-SDK; private Korpora;
  externes Decode; Hosted CI; Release und Produktqualifikation.
- S1 Draft [#613](https://github.com/louis-0hrs/HyperCine/pull/613),
  S2 Draft [#615](https://github.com/louis-0hrs/HyperCine/pull/615) und
  S3 Draft [#619](https://github.com/louis-0hrs/HyperCine/pull/619) bleiben
  unveraendert; S5/S6 sind nicht Teil dieses Slices.
- Der offene S1-Punkt (w=1-Stabilitaet 2 % auf ruhigem Bare-Metal-Host)
  bleibt offen; die VM-Streuung dieses Hosts bleibt eine Einschraenkung.
