# #75 S2 — FS3-Session in Frontend-Konvertierung, Wavelet, Quant, Entropie und Framing zerlegt

Datum: 2026-12-16. Lane: Windows x86_64 CPU/Python, scheduled `wochentags` run.
Slice: nur **S2** aus dem Slice-Plan vom 2026-12-13 auf
[#75](https://github.com/louis-0hrs/HyperCine/issues/75). Gestapelt auf dem
unveraenderten Draft [#613](https://github.com/louis-0hrs/HyperCine/pull/613)
(S1). Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, kein Merge, kein
Ready-Flip, kein Release.

## Identitaeten und Umfang

- Basis: S1-Head `215e928255bbc5f2fdc367257f2dd5169825f011`,
  Tree `605c49c5f4a2ca45c853b13199e1eccbdeec97bc` (Draft #613, Branch
  `measure/issue75-s1-benchmark-pool-20261216`); S1-Code-Commit
  `6e7d8317d0be6637074de848cc595c9f6c77aff7`.
- S2-Branch: `measure/issue75-s2-session-stages-20261216`.
- S2-Code-Commit: `10de2d65b5f230ae676a1df860d7bf47d9ed8fb1`,
  Tree `e3294f3df6cf992df71e5beab62e988a13fe6304`; Parent
  `215e928255bbc5f2fdc367257f2dd5169825f011`.
- Geaenderte Dateien (nur zwei, keine Produktionsdatei):
  - `benchmarks/benchmark_wavelet_simd.cpp` — Blob `9ee895d69ee76dc10b412b3ba2625eafcd937052`,
    SHA-256 `b6f7e51c7ad740456b865fd1b642f0657aa57b541c0c5c5e5bc5e27d33280e69`.
  - `tests/wavelet_simd_frontend.h` — Blob `ed043a5332a785fe79638399d20c451987da6e2f`,
    SHA-256 `355ece88ad4f6fe9f067886f9d64c36a7b9b354e43e3467ed4b82d4d76722dbc`.
- `git diff 215e928..<Code-Commit> -- src include upstream` ist leer
  (0 Bytes); keine Aenderung an Codec, oeffentlichem Header, CMake/CTest,
  Workflow, Corpus oder `upstream/`. `git status --porcelain upstream/` ist leer.

## Umsetzung (nur die beiden Dateien)

- `tests/wavelet_simd_frontend.h`: die Test-/Benchmark-Injektion
  `SimdFrontend` erhaelt eine **opt-in** Stage-Profilierung
  (`SimdFrontend(isa, profile)`, Default `profile=false`). Der bestehende
  Paket-Identitaetstest ruft weiter den Default-Pfad ohne zusaetzliche
  Uhren auf; `ProfileHost()` ist nur bei `profile=true` wirksam.
  `RecordHostTiming()` summiert `quant_ms`, `coefficient_hash_ms`,
  `entropy_ms`, `framing_ms`; `Convert()` und `Forward()` messen nur um die
  bestehende Arithmetik herum (keine Aenderung an `ConvertFilmScan3Bgra`,
  `ForwardHorizontal26`, `ForwardVertical26` oder der Prescale-Logik).
  Oeffentliche Akkumulatoren: `conversion_ms`, `wavelet_ms`, `host`.
- `benchmarks/benchmark_wavelet_simd.cpp`: `MeasureSession()` injiziert
  `SimdFrontend(isa, true)` fuer jede verfuegbare ISA, **auch fuer Scalar**
  (die drei ISAs laufen damit durch dieselbe Test-Mechanik; die
  Produktions-Dispatch bleibt unveraendert scalar). Parameter wie bisher:
  1920x1080, 16 Frames, 3 Warmups, `workers=1`, dieselbe deterministische
  BGRA-Fuellung. Pro getimtem Frame werden die Differenzen der sechs
  Akkumulatoren als Momentaufnahme vor/nach der Messung gebildet; die
  JSON-Zeile der Session behaelt alle S1-Felder und ergaenzt
  `convert_ms`, `wavelet_ms`, `quant_ms`, `coefficient_hash_ms`,
  `entropy_ms`, `framing_ms`, `stage_total_ms`, `stage_explained_ratio`,
  `identity_checks`, `first_timed_bytes`, `first_timed_coefficient_hash`.
  Die Stage-Zeilen (`horizontal`/`vertical`) behalten ihre Felder unveraendert.
- **Identitaetswaechter:** fuer jeden Session-Frame (3 Warmups + 16 getimte)
  encodiert ein nicht instrumentierter `FilmScan3Encoder` mit dem
  Produktions-Default dieselben geordneten Frames ausserhalb des getimten
  Fensters. Verglichen werden vollstaendige `sample`-Bytes, alle 30
  `coefficient_fnv64`, `quant`/`scale`-Tabellen und der Rate-State
  (`frame_index`, `fs_rate_limiter`, `previous_sample_bytes`,
  `fs_overbitrate`). Bei Abweichung bricht der Benchmark mit Fehler ab.
  Dadurch bleibt auch die Scalar-Session gegen den Default-Pfad abgesichert.
- **Stage-Bedeutung:** `convert` = Aufrufe von `Convert` (einmal pro Frame
  in `WaveletPyramid`); `wavelet` = alle neun `Forward`-Aufrufe pro Frame
  (3 Kanaele x 3 Level inkl. Prescale); `quant` = `QuantizeFilmScan3Block`
  (aus dem Encoder-Host-Timing); `coefficient_hash` = diagnostischer
  FNV-64-Seitenkanal (Default-Hashing an); `entropy` = `PackHighpass`;
  `framing` = Rest der `EncodePrepared`-Hostspanne nach Quant/Hash/Entropie
  (Writer-Tags, Lowpass, Metadaten usw.). `stage_total_ms` ist der Median der
  Per-Frame-Summen, nicht die Summe der Einzelmedians;
  `stage_explained_ratio = stage_total_ms / median_ms`.

## Build und strict standalone gate

Host: Windows 11 x86_64 Gast (VM), MSVC 19.44.35229.0, CMake 3.31.12,
Ninja, Python 3.12.10, FFmpeg 9.0.2 essentials. Konfiguration: Standalone,
Upstream OFF, Tests ON, Benchmarks ON, CUDA/Metal/Vulkan OFF,
`CMAKE_EXPORT_COMPILE_COMMANDS=ON`, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON \
  -DHYPERCINE_FFMPEG_EXECUTABLE=<ffmpeg> -DHYPERCINE_FFPROBE_EXECUTABLE=<ffprobe>
cmake --build build --parallel 8
python ci/run_standalone.py --build-dir build --system Windows --machine x86_64
```

Fokussierte Wavelet-Tests auf dem gemessenen Quellstand (alle getrackten
Dateien identisch mit Code-Commit `10de2d6`, vor dem Gate-Lauf):

```sh
ctest --test-dir build -C Release -R '^wavelet_simd' --output-on-failure
```

Ergebnis: **2/2 PASS**: `wavelet_simd_exact` 18.83 s, `wavelet_simd_packets`
7.31 s, 0 Failure, 0 Skip. `wavelet_simd_packets` prueft weiterhin den
eingefrorenen ersten Frame `tests/fixtures/macos-filmscan3/flat.cfhd` und
16 geordnete AVX2-Frames gegen Scalar.

Strict standalone gate (`ci/run_standalone.py`) auf dem gemessenen Quellstand
(alle getrackten Dateien identisch mit Code-Commit `10de2d6`; dieses
Receipt-Dokument war zum Gate-Zeitpunkt noch untracked):
**190 registriert, 190 PASS, 0 FAIL, 0 SKIP**, seriell
(`ctest_parallel_jobs: 1`), 2489.63 s; Runner-Status `PASS`:

```json
{"status": "PASS", "registered_tests": 190, "passed_tests": 190, "ctest_parallel_jobs": 1, "system": "Windows", "architecture": "x86_64", "scalar_original_stage_replay": "NOT_RUN", "windows_binaries": "NOT REQUIRED: versioned manifests/fixtures; optional NAS corpus is separate"}
```

`scalar_original_stage_replay` bleibt `NOT_RUN`. Kein Linux-, macOS-,
AVX-512-, CUDA-, Metal-, Vulkan-, SDK-, privater Corpus- oder
Hosted-CI-Lauf wird hier behauptet.

## Messung: Stage-Aufteilung der FS3-Session (`workers=1`)

Host: Windows x86_64 Gast, AMD EPYC 7601 32-Core Processor (16 logische
Threads), AVX2 vorhanden, AVX-512 nicht vorhanden (keine ISA-3-Zeile),
Clocks/Power OS-verwaltet, Affinity ungepinnt. Seed `0x1337BEEF`, 3 Warmups,
16 Session-Frames. Je zwei komplette, sequenzielle Laeufe fuer den
S1-Baseline-Bau (`215e928`) und den S2-Bau. Rohreports bleiben lokal
ausserhalb von Git.

### Session-Gesamtzeit (Baseline S1 vs. S2)

| Lauf | Bau | ISA | median ms | avg ms | min ms | max ms | stage_total ms | explained |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| run1 | S1 | 1 Scalar | 203.378 | 202.889 | 196.674 | 211.255 | — | — |
| run2 | S1 | 1 Scalar | 208.959 | 208.721 | 200.869 | 218.524 | — | — |
| run1 | S1 | 2 AVX2 | 173.150 | 175.199 | 165.697 | 206.718 | — | — |
| run2 | S1 | 2 AVX2 | 174.960 | 173.795 | 164.267 | 182.707 | — | — |
| run1 | S2 | 1 Scalar | 225.716 | 227.398 | 216.173 | 240.555 | 221.743 | 0.982394 |
| run2 | S2 | 1 Scalar | 202.819 | 207.462 | 192.488 | 232.725 | 198.948 | 0.980916 |
| run1 | S2 | 2 AVX2 | 198.564 | 198.521 | 185.943 | 219.968 | 194.283 | 0.978438 |
| run2 | S2 | 2 AVX2 | 180.973 | 181.061 | 172.630 | 199.905 | 176.867 | 0.977312 |

Mediane der beiden Wiederholungen: S1 Scalar 206.169 ms, S2 Scalar
214.268 ms (+3.9 %); S1 AVX2 174.055 ms, S2 AVX2 189.769 ms (+9.0 %). Die
Wiederholungen streuen auf diesem VM-Host deutlich (S2 Scalar 202.819 bis
225.716 ms; S1 Scalar 203.378 bis 208.959 ms; 4K-Stage-Zeilen streuen
ebenfalls, z. B. S1 horizontal Scalar 55.242 vs. 45.321 ms). Die Deltas sind
deshalb **keine** Performance-Aussage; `src/`/`include/` sind gegenueber der
Basis byte-identisch, und die Stage-Zeilen wurden nicht veraendert. Die
Stage-Aufteilung ist in den Anteilen ueber beide Wiederholungen stabil.

### Stage-Median und Anteil an der Session-Wandzeit

| ISA | Lauf | convert ms | wavelet ms | quant ms | hash ms | entropy ms | framing ms | total ms | explained |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 Scalar | run1 | 75.350 (33.4 %) | 84.326 (37.4 %) | 13.913 (6.2 %) | 13.825 (6.1 %) | 22.388 (9.9 %) | 12.121 (5.4 %) | 221.743 | 0.982394 |
| 1 Scalar | run2 | 69.501 (34.3 %) | 79.405 (39.2 %) | 12.143 (6.0 %) | 12.476 (6.2 %) | 19.937 (9.8 %) | 11.201 (5.5 %) | 198.948 | 0.980916 |
| 1 Scalar | Median | 72.426 (33.8 %) | 81.866 (38.2 %) | 13.028 (6.1 %) | 13.150 (6.1 %) | 21.163 (9.9 %) | 11.661 (5.4 %) | 210.346 | 98.2 % |
| 2 AVX2 | run1 | 81.341 (41.0 %) | 47.937 (24.1 %) | 14.736 (7.4 %) | 14.865 (7.5 %) | 23.441 (11.8 %) | 11.937 (6.0 %) | 194.283 | 0.978438 |
| 2 AVX2 | run2 | 72.870 (40.3 %) | 45.077 (24.9 %) | 13.435 (7.4 %) | 13.752 (7.6 %) | 21.737 (12.0 %) | 11.183 (6.2 %) | 176.867 | 0.977312 |
| 2 AVX2 | Median | 77.106 (40.6 %) | 46.507 (24.5 %) | 14.086 (7.4 %) | 14.309 (7.5 %) | 22.589 (11.9 %) | 11.560 (6.1 %) | 185.575 | 97.8 % |

`explained` ist `stage_explained_ratio` je Lauf bzw. der Median-Anteil
(`stage_total_ms / Session-Median`). Die Anteile sind auf die jeweilige
Session-Wandzeit bezogen; die Summe der Einzelmedians kann wegen der
Per-Frame-Summenbildung minimal von `stage_total_ms` abweichen.

### Benannter serieller Block

- **Scalar:** Der groesste Einzelblock ist der **Wavelet-Forward** mit
  37.4–39.2 % (Median 81.866 ms), dicht gefolgt von der
  **Frontend-Konvertierung** mit 33.4–34.3 % (Median 72.426 ms). Beide
  zusammen sind 70.8–73.5 % der Session-Wandzeit. Quant (6.0–6.2 %),
  Coefficient-Hash (6.1–6.2 %), Entropie (9.8–9.9 %) und Framing
  (5.4–5.5 %) sind zusammen der Rest. Die benannten Stages erklaeren
  98.1–98.2 % der Session; das Abbruchkriterium (>80 %) ist damit erfuellt.
- **AVX2:** Die **Frontend-Konvertierung** ist mit 40.3–41.0 % der groesste
  Einzelblock (Median 77.106 ms); der **Wavelet-Forward** sinkt auf
  24.1–24.9 % (Median 46.507 ms; Scalar-Median 81.866 ms, rund −43 %).
  Quant (7.4 %), Coefficient-Hash (7.5 %), Entropie (11.9 %) und Framing
  (6.1 %) bleiben klein. Die benannten Stages erklaeren 97.7–97.8 %; auch
  hier ist das >80-%-Kriterium erfuellt.
- **Einordnung:** Der AVX2-Gewinn liegt der Aufteilung nach im
  Wavelet-Stage (der Shader-/Kernel-Pfad wird beschleunigt), waehrend die
  Konvertierung in beiden Schedules denselben skalaren
  `ConvertFilmScan3Bgra`-Pfad nutzt und mit AVX2 der dominante serielle
  Block bleibt (~40 %). Naechster Kandidat ist daher die Konvertierung bzw.
  die in S3 geplante Streifen-/Kachelgeometrie der 4K-Stages; das ist nicht
  Teil dieses Slices.

## Identitaet: Paket, Koeffizienten, eingefrorener erster Frame

- In jeder Session-Zeile beider Laeufe: `identity_checks=19` (3 Warmups +
  16 getimte Frames), `first_timed_bytes=1817320`,
  `first_timed_coefficient_hash="56b3d8419c5893ea"` — identisch fuer Scalar
  und AVX2 und ueber beide Wiederholungen. Damit sind die getesteten
  Pakete/Koeffizienten gegenueber dem Produktions-Default unveraendert;
  zusaetzlich prueft der Encoder je Frame alle 30 FNV-64-Koeffizienten,
  Tabellen und den Rate-State.
- `ctest -R '^wavelet_simd'` auf exaktem Code-Commit: **2/2 PASS**, der
  eingefrorene erste Frame `tests/fixtures/macos-filmscan3/flat.cfhd` und die
  16 geordneten Voll-FS3-Frames AVX2 gegen Scalar bleiben unveraendert.
- Hinweis zur Instrumentierung: `ProfileHost` fuegt Uhren um jeden
  Quant-/Hash-/Entropie-Block hinzu; `convert`/`wavelet` enthalten die
  Frontend-Uhren. Diese Kosten sind in den Stage-Werten enthalten; der
  Rest (<2.3 %) liegt ausserhalb der benannten Buckets (Wrapper,
  Geometriepruefung, Writer-Restgrenzen usw.).

## Abgrenzung / NOT_RUN

- Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, keine Aenderung an
  [#69](https://github.com/louis-0hrs/HyperCine/issues/69), keine neuen
  Qualitaets-, Profil- oder Bit-Exaktheitsbehauptungen ueber die vorhandenen
  Tests hinaus.
- NICHT_RUN: Linux x86_64 Ausfuehrung (die frueheren 74,520/81,397 ms
  (Scalar) und 57,424/64,956 ms (AVX2) stammen aus der Linux-VM-Baseline
  vom 2026-12-13 und werden hier nicht als eigene Messung behauptet),
  macOS, ARM64 NEON, Xeon-v4/v2 Bare Metal, AVX-512, CUDA/Metal/Vulkan,
  Upstream-SDK, private Korpora, externes Decode, Hosted CI, Release und
  Produktqualifikation.
- S3–S6 des #75-Slice-Plans bleiben ausserhalb dieses Slices.
- Der offene S1-Punkt (w=1-Stabilitaet 2 % auf ruhigem Bare-Metal-Host)
  bleibt offen und wird hier nicht als PASS gezaehlt.
- Die lange Host-VM-Streuung macht die Gesamtzeiten fuer eine
  Geschwindigkeitsaussage ungeeignet; die Stage-Anteile sind die
  belastbare Beobachtung dieses Slices.
