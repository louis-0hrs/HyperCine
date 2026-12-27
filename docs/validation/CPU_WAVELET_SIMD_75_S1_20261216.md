# #75 S1 — persistenter Worker-Pool, Worker-Busy-Attribution und Plattform-RSS

Datum: 2026-12-16. Lane: Windows x86_64 CPU/Python, scheduled `wochentags` run.
Slice: nur **S1** aus dem Slice-Plan vom 2026-12-13 auf
[#75](https://github.com/louis-0hrs/HyperCine/issues/75). Kein Produktionscodec,
keine `Auto`-Dispatch-Aenderung, kein Merge, kein Ready-Flip, kein Release.

## Identitaeten und Umfang

- Basis: `origin/main` `5778a97dbb4bd18b1e35cde7242a2210a20b6bbd`,
  Tree `d8be04fdbe7b318da1f1816975020c08b98be541`.
- Branch: `measure/issue75-s1-benchmark-pool-20261216`.
- Code-Commit: `6e7d8317d0be6637074de848cc595c9f6c77aff7`,
  Tree `5b7935271b9b04cad4f7c2a090a06647a338edad`.
- Geaenderte Dateien (nur Messwerkzeug, zwei Dateien, +176/-34):
  - `benchmarks/bench_host.h` — Blob `586af2f3218aa0b5669e3a6066b23465c6ef9120`,
    SHA-256 (LF-Git-Blob) `a9ef780efcd10b5d8dd91c4209b74c54c1fc5d9c0b47b8e072c2a0ad4c54e52a`.
  - `benchmarks/benchmark_wavelet_simd.cpp` — Blob `7df9e6c300ab6ebce6482759965053357951fc5b`,
    SHA-256 `80edef4dfec461233811cf0f44756bf3c6626be2a3c489420553f5c740154f9d`.
- `git diff 5778a97..6e7d831 -- src include upstream` ist leer (0 Bytes); keine
  Codec-, Header-, CMake-, Workflow-, Corpus- oder `upstream/`-Aenderung.

## Umsetzung

- `benchmarks/benchmark_wavelet_simd.cpp`: neuer persistenter `WorkerPool`.
  Fuer `workers > 1` werden die Worker-Threads einmal pro Konfiguration vor den
  Warmups erzeugt und ueber alle Warmups und Frames wiederverwendet; die
  `workers == 1`-Route ruft die Arbeit direkt im aufrufenden Thread ohne Pool
  auf. Die Aufteilung (`begin = n*worker/workers`, `end = n*(worker+1)/workers`)
  bleibt identisch.
- Jede JSON-Zeile behaelt alle bisherigen Felder und ergaenzt:
  `threads_created`, `worker_calls`, `worker_busy_ms` (Summe der Worker-Busy-Zeit
  je Aufruf, Median ueber Frames), `worker_busy_avg_ms`,
  `worker_busy_max_ms`, `worker_utilization` (`worker_busy_ms / (workers *
  median wall)`).
- `benchmarks/bench_host.h`: `PeakResidentBytes()` liefert auf Windows weiter
  `PeakWorkingSetSize`, auf Linux `VmHWM` aus `/proc/self/status` in Bytes und
  sonst `0` ("nicht verfuegbar", kein gemessener Nullwert). Der Benchmark
  verwendet diesen Helfer fuer `peak_process_bytes`.

## Build und strict standalone gate auf exaktem Commit

Host: Windows 11 x86_64 (Build 10.0.26100.9711), MSVC 19.44.35229.0,
CMake 3.31.12, Ninja, Python 3.12.10, FFmpeg 9.0.2 essentials. Konfiguration:
Standalone, Upstream OFF, Tests ON, Benchmarks ON, CUDA/Metal/Vulkan OFF,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`.

```sh
cmake -S . -B <build> -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build <build> --parallel 8
python ci/run_standalone.py --build-dir <build> --system Windows --machine x86_64
```

Ergebnis auf `6e7d831`: **190 registriert, 190 PASS, 0 FAIL, 0 SKIP**, seriell
(`ctest_parallel_jobs: 1`), 2478.00 s; Runner-Status `PASS`:

```json
{"status": "PASS", "registered_tests": 190, "passed_tests": 190, "ctest_parallel_jobs": 1, "system": "Windows", "architecture": "x86_64", "scalar_original_stage_replay": "NOT_RUN", "windows_binaries": "NOT REQUIRED: versioned manifests/fixtures; optional NAS corpus is separate"}
```

`scalar_original_stage_replay` bleibt `NOT_RUN`. Kein Linux-, macOS-, AVX-512-,
CUDA-, Metal-, Vulkan-, SDK-, privater Corpus- oder Hosted-CI-Lauf wird hier
behauptet.

## Messung

Host: Windows x86_64 Gast, AMD EPYC 7601, 16 logische Threads, AVX2 vorhanden,
AVX-512 nicht vorhanden (keine ISA-3-Zeilen). Clocks/Power OS-verwaltet,
Affinity ungepinnt. Seed `0x1337BEEF`, 3 Warmups, 31 Frames je Stage,
16 Frames je FS3-Session. Baseline ist derselbe Benchmark-Binary-Bau aus
`5778a97` (`origin/main`); neu ist `6e7d831`.

```sh
<baseline-build>/benchmark_wavelet_simd.exe <workers>
<new-build>/benchmark_wavelet_simd.exe <workers>
```

Fuer `workers = 12, 16, 24, 48` wurden je zwei komplette Laeufe sequenziell
gemessen; die Tabelle zeigt den Median der beiden Lauf-Mediane. Rohreports
bleiben lokal ausserhalb von Git.

| workers | stage | ISA | geometry | base median ms | new median ms | delta | threads created (base -> new) | new worker busy ms | new busy avg ms | new busy max ms | new utilization |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 12 | horizontal | 1 | 1920x1080 | 10.341 | 3.236 | -68.7% | 408 -> 12 | 15.913 | 1.326 | 2.434 | 0.420 |
| 12 | horizontal | 1 | 3840x2160 | 13.829 | 6.639 | -52.0% | 408 -> 12 | 54.880 | 4.573 | 6.082 | 0.701 |
| 12 | horizontal | 2 | 1920x1080 | 7.052 | 0.846 | -88.0% | 408 -> 12 | 1.313 | 0.109 | 0.196 | 0.129 |
| 12 | horizontal | 2 | 3840x2160 | 8.247 | 1.232 | -85.1% | 408 -> 12 | 4.918 | 0.410 | 0.680 | 0.330 |
| 12 | FS3 session | 1 | 1920x1080 | 233.469 | 211.048 | -9.6% | 0 -> 0 | 210.985 | 210.985 | 210.985 | 1.000 |
| 12 | FS3 session | 2 | 1920x1080 | 200.770 | 173.756 | -13.5% | 0 -> 0 | 173.697 | 173.697 | 173.697 | 1.000 |
| 12 | vertical | 1 | 1920x1080 | 11.005 | 2.694 | -75.5% | 408 -> 12 | 22.094 | 1.841 | 2.156 | 0.686 |
| 12 | vertical | 1 | 3840x2160 | 17.214 | 8.965 | -47.9% | 408 -> 12 | 82.387 | 6.866 | 8.415 | 0.772 |
| 12 | vertical | 2 | 1920x1080 | 7.357 | 1.178 | -84.0% | 408 -> 12 | 3.547 | 0.296 | 0.495 | 0.251 |
| 12 | vertical | 2 | 3840x2160 | 9.885 | 3.490 | -64.7% | 408 -> 12 | 26.337 | 2.195 | 3.010 | 0.628 |
| 16 | horizontal | 1 | 1920x1080 | 12.006 | 2.921 | -75.7% | 544 -> 16 | 16.730 | 1.046 | 2.099 | 0.358 |
| 16 | horizontal | 1 | 3840x2160 | 11.506 | 4.848 | -57.9% | 544 -> 16 | 53.703 | 3.356 | 4.269 | 0.693 |
| 16 | horizontal | 2 | 1920x1080 | 9.954 | 1.054 | -89.4% | 544 -> 16 | 1.502 | 0.094 | 0.216 | 0.089 |
| 16 | horizontal | 2 | 3840x2160 | 9.350 | 1.376 | -85.3% | 544 -> 16 | 6.191 | 0.387 | 0.699 | 0.281 |
| 16 | FS3 session | 1 | 1920x1080 | 211.515 | 199.522 | -5.7% | 0 -> 0 | 199.467 | 199.467 | 199.467 | 1.000 |
| 16 | FS3 session | 2 | 1920x1080 | 167.745 | 182.049 | +8.5% | 0 -> 0 | 181.988 | 181.988 | 181.988 | 1.000 |
| 16 | vertical | 1 | 1920x1080 | 9.806 | 2.360 | -75.9% | 544 -> 16 | 21.596 | 1.350 | 1.850 | 0.572 |
| 16 | vertical | 1 | 3840x2160 | 14.076 | 7.190 | -48.9% | 544 -> 16 | 84.991 | 5.312 | 6.448 | 0.739 |
| 16 | vertical | 2 | 1920x1080 | 12.730 | 1.102 | -91.3% | 544 -> 16 | 3.469 | 0.217 | 0.394 | 0.197 |
| 16 | vertical | 2 | 3840x2160 | 9.819 | 3.748 | -61.8% | 544 -> 16 | 36.489 | 2.281 | 3.264 | 0.609 |
| 24 | horizontal | 1 | 1920x1080 | 15.613 | 2.375 | -84.8% | 816 -> 24 | 19.649 | 0.819 | 1.545 | 0.345 |
| 24 | horizontal | 1 | 3840x2160 | 14.320 | 5.293 | -63.0% | 816 -> 24 | 54.650 | 2.277 | 3.000 | 0.430 |
| 24 | horizontal | 2 | 1920x1080 | 15.485 | 1.564 | -89.9% | 816 -> 24 | 1.865 | 0.078 | 0.199 | 0.050 |
| 24 | horizontal | 2 | 3840x2160 | 14.667 | 1.838 | -87.5% | 816 -> 24 | 10.073 | 0.420 | 0.893 | 0.228 |
| 24 | FS3 session | 1 | 1920x1080 | 208.170 | 207.463 | -0.3% | 0 -> 0 | 207.406 | 207.406 | 207.406 | 1.000 |
| 24 | FS3 session | 2 | 1920x1080 | 160.196 | 171.007 | +6.7% | 0 -> 0 | 170.950 | 170.950 | 170.950 | 1.000 |
| 24 | vertical | 1 | 1920x1080 | 15.678 | 2.542 | -83.8% | 816 -> 24 | 22.282 | 0.928 | 1.332 | 0.365 |
| 24 | vertical | 1 | 3840x2160 | 15.938 | 8.094 | -49.2% | 816 -> 24 | 87.103 | 3.629 | 4.880 | 0.448 |
| 24 | vertical | 2 | 1920x1080 | 19.079 | 1.523 | -92.0% | 816 -> 24 | 4.315 | 0.180 | 0.360 | 0.118 |
| 24 | vertical | 2 | 3840x2160 | 16.352 | 4.031 | -75.4% | 816 -> 24 | 43.020 | 1.792 | 3.182 | 0.445 |
| 48 | horizontal | 1 | 1920x1080 | 32.305 | 3.179 | -90.2% | 1632 -> 48 | 16.289 | 0.339 | 0.658 | 0.107 |
| 48 | horizontal | 1 | 3840x2160 | 28.695 | 5.481 | -80.9% | 1632 -> 48 | 59.191 | 1.233 | 1.955 | 0.225 |
| 48 | horizontal | 2 | 1920x1080 | 32.645 | 2.972 | -90.9% | 1632 -> 48 | 2.884 | 0.060 | 0.207 | 0.020 |
| 48 | horizontal | 2 | 3840x2160 | 28.439 | 2.958 | -89.6% | 1632 -> 48 | 7.936 | 0.165 | 0.403 | 0.056 |
| 48 | FS3 session | 1 | 1920x1080 | 235.793 | 250.354 | +6.2% | 0 -> 0 | 250.287 | 250.287 | 250.287 | 1.000 |
| 48 | FS3 session | 2 | 1920x1080 | 197.007 | 194.311 | -1.4% | 0 -> 0 | 194.248 | 194.248 | 194.248 | 1.000 |
| 48 | vertical | 1 | 1920x1080 | 30.185 | 3.171 | -89.5% | 1632 -> 48 | 26.144 | 0.545 | 0.779 | 0.171 |
| 48 | vertical | 1 | 3840x2160 | 27.827 | 8.376 | -69.9% | 1632 -> 48 | 96.685 | 2.014 | 3.514 | 0.240 |
| 48 | vertical | 2 | 1920x1080 | 34.005 | 3.045 | -91.0% | 1632 -> 48 | 7.184 | 0.150 | 0.350 | 0.049 |
| 48 | vertical | 2 | 3840x2160 | 31.254 | 3.151 | -89.9% | 1632 -> 48 | 28.607 | 0.596 | 0.941 | 0.189 |

Hinweise: `threads_created` ist beim neuen Bau die tatsaechlich je Konfiguration
erzeugte Helper-Zahl (`workers` fuer Stage-Zeilen mit `workers > 1`, `0` fuer
`workers == 1` und FS3-Sessions). Der Baseline-Wert ist aus dem Code abgeleitet
(`workers` Threads pro Aufruf x 34 Aufrufe je Stage-Konfiguration; Baseline
emittiert das Feld nicht). Die FS3-Session laeuft immer mit `workers = 1`; die
Abweichungen dort sind Hostrauschen und keine Harness-Aenderung.

Beobachtung der Attribution (keine Produktionsgeschwindigkeits-Behauptung):
Die Worker-Busy-Zeit zeigt bei kleinen 1080p-AVX2-Kernen, dass die
Beschaeftigung mit 12/16/24/48 Workern nur 0.129/0.089/0.050/0.020 betraegt
und `worker_busy_avg_ms` (0.109/0.094/0.078/0.060 ms) weit unter der
Wandzeit liegt. Die persistente Pool-Freigabe entfernt die
Thread-Erzeugungs-/Join-Kosten aus dem jeweiligen Aufruf; die Tabelle ist eine
lokale Windows-VM-Messung, kein Xeon-/Bare-Metal- oder Produktionsnachweis.

### `workers = 1`: Abbruchkriterium nicht als PASS belegt

Fuenf Wiederholungen je Bau wurden gepoolt (drei vorherige und zwei finale
Laeufe). Die Mediane der Wiederholungen sind:

| stage | ISA | geometry | base median ms (range) | new median ms (range) | delta of medians |
| --- | --- | --- | --- | --- | --- |
| horizontal | 1 | 1920x1080 | 12.991 (11.510-13.627) | 12.951 (12.631-13.183) | -0.3% |
| horizontal | 1 | 3840x2160 | 49.273 (44.135-52.128) | 52.355 (49.129-56.584) | +6.3% |
| horizontal | 2 | 1920x1080 | 0.882 (0.794-1.200) | 0.928 (0.877-1.123) | +5.2% |
| horizontal | 2 | 3840x2160 | 3.538 (3.452-3.999) | 4.220 (4.003-4.502) | +19.3% |
| FS3 session | 1 | 1920x1080 | 216.546 (184.111-220.581) | 214.914 (203.509-240.294) | -0.8% |
| FS3 session | 2 | 1920x1080 | 174.497 (160.623-186.503) | 178.902 (162.288-199.841) | +2.5% |
| vertical | 1 | 1920x1080 | 18.769 (17.853-19.746) | 18.471 (17.909-19.496) | -1.6% |
| vertical | 1 | 3840x2160 | 71.324 (64.461-76.958) | 71.978 (68.465-80.096) | +0.9% |
| vertical | 2 | 1920x1080 | 1.085 (0.799-1.214) | 1.143 (1.052-1.190) | +5.3% |
| vertical | 2 | 3840x2160 | 4.184 (3.848-4.355) | 4.571 (4.407-5.011) | +9.2% |

**Befund:** Das Plan-Kriterium "w=1-Mediane weichen um mehr als 2 % von der
Baseline ab" ist auf diesem virtualisierten Host **nicht bestanden /
NOT_VERIFIED**: schon Wiederholungen des unveraenderten Baseline-Baus streuen
deutlich mehr als 2 % (z. B. 1920x1080 AVX2 horizontal 0.794-1.200 ms, rund
51 % Spanne), und die Mediane liegen teils darueber. `src/` und `include/` sind
gegenueber der Basis byte-identisch, und der `workers == 1`-Pfad ruft wie die
Baseline direkt `ForwardHorizontal26`/`ForwardVertical26` ohne Thread-Erzeugung
auf; ein Kernel-Eingriff ist daraus nicht belegt. Gleichwohl wird die
w=1-Stabilitaet hier nicht als PASS gezaehlt. Naechste Aktion dafuer: ruhigerer
Bare-Metal-/isolierter Host-Lauf mit derselben Abnahme, bevor S1 in diesem
Punkt als abgeschlossen gilt.

## Abgrenzung / NOT_RUN

- Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, keine Aenderung an
  [#69](https://github.com/louis-0hrs/HyperCine/issues/69), keine neuen
  Qualitaets-, Profil- oder Bit-Exaktheitsbehauptungen. Die bestehenden
  Wavelet-Tests sind im strict standalone gate 190/190 PASS.
- NICHT_RUN: Linux x86_64 Ausfuehrung (der `VmHWM`-Helfer ist implementiert,
  aber hier nicht ausgefuehrt), macOS, ARM64 NEON, Xeon-v4/v2 Bare Metal,
  AVX-512, CUDA/Metal/Vulkan, Upstream-SDK, private Korpora, externes Decode,
  Hosted CI, Release und Produktqualifikation.
- S2-S6 des #75-Slice-Plans bleiben ausserhalb dieses Slices.
- Der Absatz "Measurements and limits" in `docs/CPU_WAVELET_SIMD.md` beschreibt
  den Stand vor S1 (Thread-Erzeugung/Join je Aufruf) und bleibt in diesem
  Receipt-Slice unveraendert.
